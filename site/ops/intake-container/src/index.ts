// wikilean-intake (README.md): every minute, one validation pass of
// scripts/articles/intake_worker.py at the pinned VALIDATOR_COMMIT, in a Cloudflare
// Container. One named Durable Object instance owns the container, the lock that keeps
// overlapping crons from running two passes, and the health record GET /health shows.
// The Worker answers nothing else: no route starts a pass or reads any other state.
import { Container, getContainer } from "@cloudflare/containers";
import { INSTANCE, PASS_KILL_SECONDS, PassControl, outcomeOf, redact, type Health, type Tick } from "./pass.js";

export interface Env {
  VALIDATOR: DurableObjectNamespace<IntakeValidator>;
  WIKILEAN_BASE_URL: string;
  // Secret (docs/SECRETS.md); never in wrangler.jsonc, never logged, never in /health.
  PIPELINE_TOKEN?: string;
}

export class IntakeValidator extends Container<Env> {
  // No request ever reaches the container, so nothing renews its activity: this is a
  // hard bound on one pass, counted from its start (onActivityExpired below).
  sleepAfter = PASS_KILL_SECONDS;
  enableInternet = true;

  private readonly control = new PassControl(
    this.ctx.storage,
    {
      running: () => this.ctx.container?.running ?? false,
      start: envVars => this.start({ envVars }),
      kill: () => this.destroy(),
    },
    fn => this.ctx.blockConcurrencyWhile(fn),
  );

  tick(): Promise<Tick> {
    return this.control.tick({ PIPELINE_TOKEN: this.env.PIPELINE_TOKEN, WIKILEAN_BASE_URL: this.env.WIKILEAN_BASE_URL });
  }

  health(): Promise<Health> {
    return this.control.health();
  }

  override async onStop({ exitCode }: { exitCode: number }): Promise<void> {
    // Only a stop the monitor saw carries a real exit code; a stop found later (the
    // object restarted while the container went away) is reported as 0 by the library.
    const { status } = await this.getState();
    await this.control.stopped(status === "stopped_with_code" ? outcomeOf(exitCode) : "lost");
  }

  override async onActivityExpired(): Promise<void> {
    if (!this.ctx.container?.running) return;
    console.log(`intake: the pass ran past ${PASS_KILL_SECONDS}s; killing it`);
    await this.control.finish("timeout");
  }

  // The library's default rethrows; a log line is enough, and the pass's outcome is
  // recorded by tick() or onStop. `undefined` is a clean exit seen early (pass.ts).
  override onError(error: unknown): void {
    if (error === undefined) return;
    const message = error instanceof Error ? `${error.name}: ${error.message}` : "unknown error";
    console.error(`intake: container error (${redact(message, [this.env.PIPELINE_TOKEN])})`);
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const { pathname } = new URL(request.url);
    if (pathname === "/health" && (request.method === "GET" || request.method === "HEAD")) {
      const health = await getContainer(env.VALIDATOR, INSTANCE).health();
      return Response.json(health, { headers: { "Cache-Control": "no-store" } });
    }
    return new Response("not found\n", { status: 404, headers: { "Content-Type": "text/plain; charset=utf-8" } });
  },

  async scheduled(_controller: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    ctx.waitUntil(getContainer(env.VALIDATOR, INSTANCE).tick().then(
      tick => console.log(`intake: tick: ${tick}`),
      error => console.error(`intake: tick failed (${redact(String(error), [env.PIPELINE_TOKEN])})`),
    ));
  },
} satisfies ExportedHandler<Env>;
