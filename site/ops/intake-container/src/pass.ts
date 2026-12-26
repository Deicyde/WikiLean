// The passes' locks and health records, kept apart from the Container class so the tests
// can drive them without a container runtime. A Durable Object instance owns a pass's lock
// (at most one pass at a time) and its last outcome in its storage: the validation pass in
// the instance `intake`, under the keys it always had, and the publish pass in the instance
// `publish`, under keys of its own, so the two never share a lock, a record or a container.

export interface Health {
  last_run_at: string | null;
  last_outcome: string | null;
  last_ok_at: string | null;
}

// What a scheduled tick did. Only `started` means a pass is running. `off` and `not_due`
// are the publish pass's alone: its switch is off, or it ran less than its interval ago.
export type Tick = "started" | "busy" | "misconfigured" | "start_failed" | "off" | "not_due";

// Outcomes a finished pass is recorded with: `ok` (exit 0), `exit_<n>` (the pass's own
// non-zero exit), `timeout` (killed at the deadline), `start_failed`, `misconfigured`
// (no PIPELINE_TOKEN or base URL), or `lost` (the pass ended and nobody saw how: no
// stop event by the deadline, or a stop found only after the object restarted). The publish
// pass also has `first_publish_from_mac` (exit 4): the set waiting is the first onto a store
// with none, which stamps every existing article, so it runs from the Mac; `publish_running`
// (exit 5): an unfinished publish whose lease is current, which the pass leaves alone; and
// `over_replace_limit` (exit 6): a publish replacing more objects than the container may.
export type Outcome = "ok" | `exit_${number}` | "timeout" | "start_failed" | "misconfigured" | "lost"
  | "first_publish_from_mac" | "publish_running" | "over_replace_limit";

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
  // The publish pass's (README.md, "The publish pass"): the switch and the R2 token are
  // secrets, the account id and the bucket plain vars.
  WIKILEAN_AUTO_PUBLISH?: string;
  WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID?: string;
  WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY?: string;
  WIKILEAN_ARTICLES_ACCOUNT_ID?: string;
  WIKILEAN_ARTICLES_BUCKET?: string;
  // A plain var: the most existing store objects one publish in the container may replace.
  WIKILEAN_PUBLISH_MAX_REPLACED?: string;
}

// What a pass is: where its lock and record live, what it logs as, the container's
// environment it starts with (null when a setting is missing), and how an exit reads.
export interface PassKind {
  label: string;
  lock: string;
  health: string;
  env(config: Config): Record<string, string> | null;
  outcome(exitCode: number): Outcome;
  // A pass that runs only when its switch is on (the publish pass); the validation pass has none.
  enabled?(config: Config): boolean;
  missing: string;
}

// The secrets a config can hold, for redact(): never in a log line, whatever the runtime says.
export function secretsOf(config: Config): (string | undefined)[] {
  return [config.PIPELINE_TOKEN, config.WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID, config.WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY];
}

// The validation pass, exactly as it always ran: the token and the base URL, nothing else.
export const VALIDATE: PassKind = {
  label: "intake",
  lock: "lock",
  health: "health",
  env: config => (config.PIPELINE_TOKEN && config.WIKILEAN_BASE_URL
    ? { PIPELINE_TOKEN: config.PIPELINE_TOKEN, WIKILEAN_BASE_URL: config.WIKILEAN_BASE_URL }
    : null),
  outcome: code => outcomeOf(code),
  missing: "PIPELINE_TOKEN or WIKILEAN_BASE_URL is not set; no pass started",
};

// The entrypoint's and auto_publish.py's exit for a missing setting (and for an image whose
// pinned files have no auto_publish.py yet): recorded as misconfigured, not exit_78.
export const EXIT_MISCONFIGURED = 78;
// auto_publish.py's exit for the first set onto a store with none (the stamping publish):
// nothing written, and the operator runs it from the Mac.
export const EXIT_FIRST_PUBLISH = 4;
// Its exit for an unfinished publish whose lease is current (another publisher may still be
// writing): nothing written. The lease ends inside PASS_KILL_SECONDS, so the next pass after
// a killed one finds it passed.
export const EXIT_PUBLISH_RUNNING = 5;
// Its exit for a publish that replaces more than WIKILEAN_PUBLISH_MAX_REPLACED objects:
// nothing written.
export const EXIT_REPLACE_LIMIT = 6;
// The default of that limit when the plain var is unset (auto_publish.py's own default too).
export const PUBLISH_MAX_REPLACED = "12";
// auto_publish.py's own bound on a pass: the most it takes (more, and it exits misconfigured).
// Its lease ends at most 10 s after that (LEASE_SLACK_SECONDS), inside PASS_KILL_SECONDS.
export const PUBLISH_SECONDS = "140";

export const PUBLISH: PassKind = {
  label: "intake: publish",
  lock: "publish_lock",
  health: "publish_health",
  enabled: config => config.WIKILEAN_AUTO_PUBLISH === "on",
  env: config => {
    const needed = [config.PIPELINE_TOKEN, config.WIKILEAN_BASE_URL, config.WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID,
      config.WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY, config.WIKILEAN_ARTICLES_ACCOUNT_ID, config.WIKILEAN_ARTICLES_BUCKET];
    if (needed.some(value => !value)) return null;
    return {
      WIKILEAN_PASS: "publish",
      WIKILEAN_AUTO_PUBLISH: "on",
      PIPELINE_TOKEN: config.PIPELINE_TOKEN!,
      WIKILEAN_BASE_URL: config.WIKILEAN_BASE_URL!,
      WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID: config.WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID!,
      WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY: config.WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY!,
      WIKILEAN_ARTICLES_ACCOUNT_ID: config.WIKILEAN_ARTICLES_ACCOUNT_ID!,
      WIKILEAN_ARTICLES_BUCKET: config.WIKILEAN_ARTICLES_BUCKET!,
      WIKILEAN_PUBLISH_SECONDS: PUBLISH_SECONDS,
      WIKILEAN_PUBLISH_MAX_REPLACED: /^[1-9][0-9]?$/.test(config.WIKILEAN_PUBLISH_MAX_REPLACED ?? "")
        ? config.WIKILEAN_PUBLISH_MAX_REPLACED! : PUBLISH_MAX_REPLACED,
    };
  },
  outcome: code => (code === EXIT_MISCONFIGURED ? "misconfigured"
    : code === EXIT_FIRST_PUBLISH ? "first_publish_from_mac"
    : code === EXIT_PUBLISH_RUNNING ? "publish_running"
    : code === EXIT_REPLACE_LIMIT ? "over_replace_limit" : outcomeOf(code)),
  missing: "a setting of the publish pass is not set (PIPELINE_TOKEN, the R2 token, the account id or the bucket); no pass started",
};

// How often the publish pass may start, from the plain var WIKILEAN_AUTO_PUBLISH_MINUTES:
// a whole number of minutes from 1 to 60, else the default 5.
export const PUBLISH_EVERY_MINUTES = 5;
export function publishEveryMs(raw: string | undefined): number {
  const minutes = raw !== undefined && /^[0-9]{1,2}$/.test(raw) ? Number(raw) : NaN;
  return (minutes >= 1 && minutes <= 60 ? minutes : PUBLISH_EVERY_MINUTES) * 60_000;
}

// The entrypoint stops taking jobs after 45 s; one job in flight then can still spend
// up to three 30 s requests. The publish pass's lease ends at most 150 s after its publisher
// starts, which is a few seconds after the container does. The container's own inactivity
// timeout (index.ts, sleepAfter) kills a pass of either kind at PASS_KILL_SECONDS, about 12 s
// after that; a lock older than PASS_DEADLINE_MS, 15 s later again (the lock is taken before the
// container starts), is stale whatever the runtime says. Neither is near a limit of
// Cloudflare's: a container has no maximum runtime, and a Durable Object's alarm, in which the
// library waits for the timeout, may run for 15 minutes.
export const PASS_KILL_SECONDS = 165;
// The one Durable Object instance every tick and every health read goes to. (Not
// exported from index.ts: workerd takes every export of the entry module for a handler.)
export const INSTANCE = "intake";
// The publish pass's own instance, with its own storage and its own container.
export const PUBLISH_INSTANCE = "publish";
export const PASS_DEADLINE_MS = 180_000;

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
    private readonly kind: PassKind = VALIDATE,
  ) {}

  // Whether this pass holds its lock: which of an instance's passes a container event is for.
  async holdsLock(): Promise<boolean> {
    return (await this.store.get<Lock>(this.kind.lock)) !== undefined;
  }

  // everyMs: start no sooner than this after the last start (the publish pass's interval).
  async tick(config: Config, everyMs?: number): Promise<Tick> {
    if (this.kind.enabled && !this.kind.enabled(config)) return "off";
    const env = this.kind.env(config);
    const claimed = await this.exclusive(async (): Promise<"claimed" | "busy" | "misconfigured" | "not_due"> => {
      const lock = await this.store.get<Lock>(this.kind.lock);
      if (lock) {
        if (this.now() - lock.started_at < PASS_DEADLINE_MS) return "busy";
        if (this.runner.running()) {
          this.log(`${this.kind.label}: the pass outlived its deadline; killing it`);
          await this.finish("timeout");
          return "busy";
        }
        await this.finish("lost");
      } else if (this.runner.running()) {
        // A pass whose lock was already settled (a timeout) and whose container is still
        // going down. The next tick starts the next pass.
        return "busy";
      }
      if (everyMs !== undefined) {
        const last = await this.store.get<number>(`${this.kind.lock}_last_start`);
        if (last !== undefined && this.now() - last >= 0 && this.now() - last < everyMs) return "not_due";
      }
      if (!env) {
        await this.record("misconfigured");
        return "misconfigured";
      }
      await this.store.put<Lock>(this.kind.lock, { started_at: this.now() });
      if (everyMs !== undefined) await this.store.put<number>(`${this.kind.lock}_last_start`, this.now());
      return "claimed";
    });
    if (claimed !== "claimed") {
      if (claimed === "misconfigured") this.log(`${this.kind.label}: ${this.kind.missing}`);
      return claimed;
    }
    try {
      await this.runner.start(env!);
    } catch (error) {
      const code = exitedEarly(error);
      if (code !== null) {
        await this.finish(this.kind.outcome(code));
        return "started";
      }
      const message = error instanceof Error ? `${error.name}: ${error.message}` : "unknown error";
      this.log(`${this.kind.label}: the container did not start (${redact(message, secretsOf(config))})`);
      await this.finish("start_failed");
      return "start_failed";
    }
    const lock = await this.store.get<Lock>(this.kind.lock);
    if (lock) await this.store.put<Lock>(this.kind.lock, { ...lock, running: true });
    this.log(`${this.kind.label}: pass started`);
    return "started";
  }

  // The container's stop event. It ends the running pass; while a pass is still starting
  // it is a late event of an earlier container (one killed at its deadline), and must
  // neither end nor kill the new one.
  async stopped(outcome: Outcome): Promise<void> {
    const lock = await this.store.get<Lock>(this.kind.lock);
    if (lock && !lock.running) {
      this.log(`${this.kind.label}: a stop event (${outcome}) while a pass is starting; not that pass's, ignored`);
      return;
    }
    await this.finish(outcome);
  }

  // The pass ended (its stop event, its deadline, or start() saw it end). Only the pass
  // that holds the lock is recorded, once: a stop event after a timeout changes nothing.
  // Whatever ended it, the container is then destroyed (best effort, and a no-op once it
  // has exited), so nothing of a pass outlives its record; the next pass is the next tick's.
  async finish(outcome: Outcome): Promise<void> {
    const lock = await this.store.get<Lock>(this.kind.lock);
    if (lock) {
      await this.record(outcome);
      await this.store.delete(this.kind.lock);
      this.log(`${this.kind.label}: pass finished: ${outcome}`);
    }
    try {
      await this.runner.kill();
    } catch (error) {
      this.log(`${this.kind.label}: could not destroy the container (${error instanceof Error ? error.name : "unknown error"})`);
    }
  }

  // The exit code of a stop this pass's monitor saw, read as this pass reads it.
  outcomeOf(exitCode: number): Outcome {
    return this.kind.outcome(exitCode);
  }

  async health(): Promise<Health> {
    const stored = await this.store.get<Health>(this.kind.health);
    return { ...EMPTY, ...stored };
  }

  private async record(outcome: Outcome): Promise<void> {
    const at = new Date(this.now()).toISOString();
    const previous = await this.health();
    await this.store.put<Health>(this.kind.health, {
      last_run_at: at,
      last_outcome: outcome,
      last_ok_at: outcome === "ok" ? at : previous.last_ok_at,
    });
  }
}
