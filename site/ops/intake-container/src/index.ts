// wikilean-intake (README.md): every minute, one validation pass of
// scripts/articles/intake_worker.py at the pinned VALIDATOR_COMMIT, in a Cloudflare
// Container. One named Durable Object instance owns the container, the lock that keeps
// overlapping crons from running two passes, and the health record GET /health shows.
// While the switch WIKILEAN_AUTO_PUBLISH is "on", a second instance runs the publish pass
// (scripts/articles/auto_publish.py) at most every few minutes, with its own lock, record
// and container; with the switch off the Worker does not touch that instance's container.
// The Worker answers nothing else: no route starts a pass or reads any other state.
import { Container, getContainer } from "@cloudflare/containers";
import {
  INSTANCE, PASS_KILL_SECONDS, PUBLISH, PUBLISH_INSTANCE, PassControl, publishEveryMs, redact, secretsOf,
  type Config, type Health, type Tick,
} from "./pass.js";

export interface Env {
  VALIDATOR: DurableObjectNamespace<IntakeValidator>;
  WIKILEAN_BASE_URL: string;
  // Plain vars (wrangler.jsonc): the publish pass's account, bucket and interval.
  WIKILEAN_ARTICLES_ACCOUNT_ID?: string;
  WIKILEAN_ARTICLES_BUCKET?: string;
  WIKILEAN_AUTO_PUBLISH_MINUTES?: string;
  WIKILEAN_PUBLISH_MAX_REPLACED?: string;
  // Secrets (docs/SECRETS.md); never in wrangler.jsonc, never logged, never in /health.
  PIPELINE_TOKEN?: string;
  WIKILEAN_AUTO_PUBLISH?: string;
  WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID?: string;
  WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY?: string;
}

// The publish pass's fields of /health: whether the switch is on, and its own record.
export interface PublishHealth {
  publish_switch: "on" | "off";
  publish_last_run_at: string | null;
  publish_last_outcome: string | null;
  publish_last_ok_at: string | null;
}

function config(env: Env): Config {
  return {
    PIPELINE_TOKEN: env.PIPELINE_TOKEN, WIKILEAN_BASE_URL: env.WIKILEAN_BASE_URL,
    WIKILEAN_AUTO_PUBLISH: env.WIKILEAN_AUTO_PUBLISH,
    WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID: env.WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID,
    WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY: env.WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY,
    WIKILEAN_ARTICLES_ACCOUNT_ID: env.WIKILEAN_ARTICLES_ACCOUNT_ID, WIKILEAN_ARTICLES_BUCKET: env.WIKILEAN_ARTICLES_BUCKET,
    WIKILEAN_PUBLISH_MAX_REPLACED: env.WIKILEAN_PUBLISH_MAX_REPLACED,
  };
}

export class IntakeValidator extends Container<Env> {
  // No request ever reaches the container, so nothing renews its activity: this is a
  // hard bound on one pass, counted from its start (onActivityExpired below).
  sleepAfter = PASS_KILL_SECONDS;
  enableInternet = true;

  private readonly runner = {
    running: () => this.ctx.container?.running ?? false,
    start: (envVars: Record<string, string>) => this.start({ envVars }),
    kill: () => this.destroy(),
  };
  private readonly exclusive = <T>(fn: () => Promise<T>) => this.ctx.blockConcurrencyWhile(fn);
  private readonly control = new PassControl(this.ctx.storage, this.runner, this.exclusive);
  private readonly publisher = new PassControl(this.ctx.storage, this.runner, this.exclusive, Date.now,
    line => console.log(line), PUBLISH);

  tick(): Promise<Tick> {
    return this.control.tick({ PIPELINE_TOKEN: this.env.PIPELINE_TOKEN, WIKILEAN_BASE_URL: this.env.WIKILEAN_BASE_URL });
  }

  publishTick(): Promise<Tick> {
    return this.publisher.tick(config(this.env), publishEveryMs(this.env.WIKILEAN_AUTO_PUBLISH_MINUTES));
  }

  health(): Promise<Health> {
    return this.control.health();
  }

  publishHealth(): Promise<Health> {
    return this.publisher.health();
  }

  // The pass a container event belongs to: the one holding its lock, else the validation
  // pass, which handled every event before the publish pass existed.
  private async owner(): Promise<PassControl> {
    return (await this.publisher.holdsLock()) ? this.publisher : this.control;
  }

  override async onStop({ exitCode }: { exitCode: number }): Promise<void> {
    // Only a stop the monitor saw carries a real exit code; a stop found later (the
    // object restarted while the container went away) is reported as 0 by the library.
    const { status } = await this.getState();
    const owner = await this.owner();
    await owner.stopped(status === "stopped_with_code" ? owner.outcomeOf(exitCode) : "lost");
  }

  override async onActivityExpired(): Promise<void> {
    if (!this.ctx.container?.running) return;
    console.log(`intake: the pass ran past ${PASS_KILL_SECONDS}s; killing it`);
    await (await this.owner()).finish("timeout");
  }

  // The library's default rethrows; a log line is enough, and the pass's outcome is
  // recorded by tick() or onStop. `undefined` is a clean exit seen early (pass.ts).
  override onError(error: unknown): void {
    if (error === undefined) return;
    const message = error instanceof Error ? `${error.name}: ${error.message}` : "unknown error";
    console.error(`intake: container error (${redact(message, secretsOf(config(this.env)))})`);
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const { pathname } = new URL(request.url);
    if (pathname === "/health" && (request.method === "GET" || request.method === "HEAD")) {
      const health: Health & Partial<PublishHealth> = await getContainer(env.VALIDATOR, INSTANCE).health();
      const on = PUBLISH.enabled!(config(env));
      const published = await getContainer(env.VALIDATOR, PUBLISH_INSTANCE).publishHealth();
      // The publish fields appear once the switch has been on: until then /health is what it was.
      if (on || published.last_run_at !== null) {
        Object.assign(health, {
          publish_switch: on ? "on" : "off", publish_last_run_at: published.last_run_at,
          publish_last_outcome: published.last_outcome, publish_last_ok_at: published.last_ok_at,
        } satisfies PublishHealth);
      }
      return Response.json(health, { headers: { "Cache-Control": "no-store" } });
    }
    return new Response("not found\n", { status: 404, headers: { "Content-Type": "text/plain; charset=utf-8" } });
  },

  async scheduled(_controller: ScheduledController, env: Env, ctx: ExecutionContext): Promise<void> {
    const secrets = secretsOf(config(env));
    ctx.waitUntil(getContainer(env.VALIDATOR, INSTANCE).tick().then(
      tick => console.log(`intake: tick: ${tick}`),
      error => console.error(`intake: tick failed (${redact(String(error), secrets)})`),
    ));
    // The switch is read here, per tick: off (or missing), and the publish instance is not woken.
    if (!PUBLISH.enabled!(config(env))) return;
    ctx.waitUntil(getContainer(env.VALIDATOR, PUBLISH_INSTANCE).publishTick().then(
      tick => console.log(`intake: publish tick: ${tick}`),
      error => console.error(`intake: publish tick failed (${redact(String(error), secrets)})`),
    ));
  },
} satisfies ExportedHandler<Env>;
