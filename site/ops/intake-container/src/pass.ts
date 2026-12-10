// The validation pass's lock and health record, kept apart from the Container class so
// the tests can drive them without a container runtime. One Durable Object instance owns
// both: its storage holds the lock (at most one pass at a time) and the last outcome.

export interface Health {
  last_run_at: string | null;
  last_outcome: string | null;
  last_ok_at: string | null;
}

// What a scheduled tick did. Only `started` means a pass is running.
export type Tick = "started" | "busy" | "misconfigured" | "start_failed";

// Outcomes a finished pass is recorded with: `ok` (exit 0), `exit_<n>` (the pass's own
// non-zero exit), `timeout` (killed at the deadline), `start_failed`, `misconfigured`
// (no PIPELINE_TOKEN or base URL), or `lost` (the pass ended and nobody saw how: no
// stop event by the deadline, or a stop found only after the object restarted).
export type Outcome = "ok" | `exit_${number}` | "timeout" | "start_failed" | "misconfigured" | "lost";

export interface Store {
  get<T>(key: string): Promise<T | undefined>;
  put<T>(key: string, value: T): Promise<void>;
  delete(key: string): Promise<boolean>;
}

export interface Runner {
  running(): boolean;
  start(env: Record<string, string>): Promise<void>;
  kill(): Promise<void>;
}

export interface Config {
  PIPELINE_TOKEN?: string;
  WIKILEAN_BASE_URL?: string;
}

// The entrypoint stops taking jobs after 45 s; one job in flight then can still spend
// up to three 30 s requests. The container's own inactivity timeout (index.ts,
// sleepAfter) kills a pass at PASS_KILL_SECONDS; a lock older than PASS_DEADLINE_MS is
// stale whatever the runtime says.
export const PASS_KILL_SECONDS = 150;
// The one Durable Object instance every tick and every health read goes to. (Not
// exported from index.ts: workerd takes every export of the entry module for a handler.)
export const INSTANCE = "intake";
export const PASS_DEADLINE_MS = 180_000;
const LOCK = "lock";
const HEALTH = "health";

interface Lock {
  started_at: number;
  // Set once start() has returned. Until then a stop event cannot be this pass's: the
  // library reports this pass's own early exit through start() itself (exitedEarly).
  running?: boolean;
}

const EMPTY: Health = { last_run_at: null, last_outcome: null, last_ok_at: null };

export function outcomeOf(exitCode: number): Outcome {
  return exitCode === 0 ? "ok" : `exit_${exitCode}`;
}

// A pass can end before @cloudflare/containers' start-up probe first looks, and start()
// then rejects though the pass ran: with nothing at all after a clean exit, or with the
// runtime's unexpected-exit error. Their exit code, or null for a real start failure.
export function exitedEarly(error: unknown): number | null {
  if (error === undefined) return 0;
  const match = error instanceof Error ? /container exited with unexpected exit code: (\d+)/i.exec(error.message) : null;
  return match ? Number(match[1]) : null;
}

// Error text from the runtime, with any secret it could carry removed. Nothing the
// runtime says is expected to contain the token; this is the second line.
export function redact(text: string, secrets: (string | undefined)[]): string {
  let out = text;
  for (const secret of secrets) if (secret) out = out.split(secret).join("[redacted]");
  return out.slice(0, 500);
}

export class PassControl {
  constructor(
    private readonly store: Store,
    private readonly runner: Runner,
    // Runs the check-and-set of the lock with nothing else interleaved (the Durable
    // Object's blockConcurrencyWhile). Storage awaits alone already hold the input gate;
    // this makes the guarantee explicit rather than incidental.
    private readonly exclusive: <T>(fn: () => Promise<T>) => Promise<T>,
    private readonly now: () => number = Date.now,
    private readonly log: (line: string) => void = line => console.log(line),
  ) {}

  async tick(config: Config): Promise<Tick> {
    const claimed = await this.exclusive(async (): Promise<"claimed" | "busy" | "misconfigured"> => {
      const lock = await this.store.get<Lock>(LOCK);
      if (lock) {
        if (this.now() - lock.started_at < PASS_DEADLINE_MS) return "busy";
        if (this.runner.running()) {
          this.log("intake: the pass outlived its deadline; killing it");
          await this.finish("timeout");
          return "busy";
        }
        await this.finish("lost");
      } else if (this.runner.running()) {
        // A pass whose lock was already settled (a timeout) and whose container is still
        // going down. The next tick starts the next pass.
        return "busy";
      }
      if (!config.PIPELINE_TOKEN || !config.WIKILEAN_BASE_URL) {
        await this.record("misconfigured");
        return "misconfigured";
      }
      await this.store.put<Lock>(LOCK, { started_at: this.now() });
      return "claimed";
    });
    if (claimed !== "claimed") {
      if (claimed === "misconfigured") this.log("intake: PIPELINE_TOKEN or WIKILEAN_BASE_URL is not set; no pass started");
      return claimed;
    }
    try {
      await this.runner.start({
        PIPELINE_TOKEN: config.PIPELINE_TOKEN!,
        WIKILEAN_BASE_URL: config.WIKILEAN_BASE_URL!,
      });
    } catch (error) {
      const code = exitedEarly(error);
      if (code !== null) {
        await this.finish(outcomeOf(code));
        return "started";
      }
      const message = error instanceof Error ? `${error.name}: ${error.message}` : "unknown error";
      this.log(`intake: the container did not start (${redact(message, [config.PIPELINE_TOKEN])})`);
      await this.finish("start_failed");
      return "start_failed";
    }
    const lock = await this.store.get<Lock>(LOCK);
    if (lock) await this.store.put<Lock>(LOCK, { ...lock, running: true });
    this.log("intake: pass started");
    return "started";
  }

  // The container's stop event. It ends the running pass; while a pass is still starting
  // it is a late event of an earlier container (one killed at its deadline), and must
  // neither end nor kill the new one.
  async stopped(outcome: Outcome): Promise<void> {
    const lock = await this.store.get<Lock>(LOCK);
    if (lock && !lock.running) {
      this.log(`intake: a stop event (${outcome}) while a pass is starting; not that pass's, ignored`);
      return;
    }
    await this.finish(outcome);
  }

  // The pass ended (its stop event, its deadline, or start() saw it end). Only the pass
  // that holds the lock is recorded, once: a stop event after a timeout changes nothing.
  // Whatever ended it, the container is then destroyed (best effort, and a no-op once it
  // has exited), so nothing of a pass outlives its record; the next pass is the next tick's.
  async finish(outcome: Outcome): Promise<void> {
    const lock = await this.store.get<Lock>(LOCK);
    if (lock) {
      await this.record(outcome);
      await this.store.delete(LOCK);
      this.log(`intake: pass finished: ${outcome}`);
    }
    try {
      await this.runner.kill();
    } catch (error) {
      this.log(`intake: could not destroy the container (${error instanceof Error ? error.name : "unknown error"})`);
    }
  }

  async health(): Promise<Health> {
    const stored = await this.store.get<Health>(HEALTH);
    return { ...EMPTY, ...stored };
  }

  private async record(outcome: Outcome): Promise<void> {
    const at = new Date(this.now()).toISOString();
    const previous = await this.health();
    await this.store.put<Health>(HEALTH, {
      last_run_at: at,
      last_outcome: outcome,
      last_ok_at: outcome === "ok" ? at : previous.last_ok_at,
    });
  }
}
