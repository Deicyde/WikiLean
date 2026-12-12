import { describe, expect, it } from "vitest";
import {
  PASS_DEADLINE_MS, PUBLISH, PassControl, exitedEarly, outcomeOf, publishEveryMs, redact, type Config, type Runner, type Store,
} from "../src/pass.js";

const TOKEN = "pass-test-token-abcdef";
const CONFIG = { PIPELINE_TOKEN: TOKEN, WIKILEAN_BASE_URL: "https://wikilean.example.invalid" };

function store(): Store & { data: Map<string, unknown> } {
  const data = new Map<string, unknown>();
  return {
    data,
    // Every call yields, so a check-and-set without the gate would interleave.
    async get<T>(key: string) { await Promise.resolve(); return structuredClone(data.get(key)) as T | undefined; },
    async put<T>(key: string, value: T) { await Promise.resolve(); data.set(key, structuredClone(value)); },
    async delete(key: string) { await Promise.resolve(); return data.delete(key); },
  };
}

function runner(): Runner & { live: boolean; starts: Record<string, string>[]; kills: number; fail?: unknown } {
  const r = {
    live: false, starts: [] as Record<string, string>[], kills: 0, fail: undefined as unknown,
    running: () => r.live,
    async start(env: Record<string, string>) {
      await new Promise(resolve => setTimeout(resolve, 5));
      if (r.fail !== undefined) throw r.fail;
      r.live = true; r.starts.push(env);
    },
    async kill() { r.kills++; r.live = false; },
  };
  return r;
}

function mutex() {
  let gate: Promise<unknown> = Promise.resolve();
  return <T>(fn: () => Promise<T>): Promise<T> => {
    const run = gate.then(fn);
    gate = run.catch(() => undefined);
    return run;
  };
}

function control(opts: { exclusive?: <T>(fn: () => Promise<T>) => Promise<T>; publish?: boolean; s?: ReturnType<typeof store> } = {}) {
  const s = opts.s ?? store(), r = runner(), logs: string[] = [];
  let now = Date.parse("2026-12-10T12:00:00Z");
  const c = new PassControl(s, r, opts.exclusive ?? mutex(), () => now, line => logs.push(line),
    ...(opts.publish ? [PUBLISH] : []));
  return { s, r, c, logs, advance: (ms: number) => { now += ms; }, at: () => new Date(now).toISOString() };
}

describe("the pass lock", () => {
  it("starts one pass and answers busy while it runs", async () => {
    const { r, c } = control();
    expect(await c.tick(CONFIG)).toBe("started");
    expect(r.starts).toEqual([CONFIG]);
    expect(await c.tick(CONFIG)).toBe("busy");
    expect(r.starts).toHaveLength(1);
  });

  it("never runs two passes when ticks overlap", async () => {
    const { r, c } = control();
    const ticks = await Promise.all(Array.from({ length: 8 }, () => c.tick(CONFIG)));
    expect(ticks.filter(t => t === "started")).toHaveLength(1);
    expect(ticks.filter(t => t === "busy")).toHaveLength(7);
    expect(r.starts).toHaveLength(1);
  });

  it("is busy while the container is still starting, before it reports running", async () => {
    const { r, c } = control();
    const first = c.tick(CONFIG);
    await new Promise(resolve => setTimeout(resolve, 1));
    expect(r.live).toBe(false);
    expect(await c.tick(CONFIG)).toBe("busy");
    expect(await first).toBe("started");
    expect(r.starts).toHaveLength(1);
  });

  it("releases the lock when the pass ends, so the next tick starts the next pass", async () => {
    const { r, c } = control();
    await c.tick(CONFIG);
    r.live = false;
    await c.finish("ok");
    expect(await c.tick(CONFIG)).toBe("started");
    expect(r.starts).toHaveLength(2);
  });

  it("kills a pass that outlives the deadline and records a timeout", async () => {
    const { r, c, advance, at } = control();
    await c.tick(CONFIG);
    advance(PASS_DEADLINE_MS - 1);
    expect(await c.tick(CONFIG)).toBe("busy");
    expect(r.kills).toBe(0);
    advance(1);
    expect(await c.tick(CONFIG)).toBe("busy");
    expect(r.kills).toBe(1);
    expect(await c.health()).toEqual({ last_run_at: at(), last_outcome: "timeout", last_ok_at: null });
    // The stop event that follows the kill changes nothing.
    await c.finish("exit_137");
    expect((await c.health()).last_outcome).toBe("timeout");
    expect(await c.tick(CONFIG)).toBe("started");
  });

  it("ignores a late stop event while the next pass is starting", async () => {
    const { r, c, advance } = control();
    await c.tick(CONFIG);
    advance(PASS_DEADLINE_MS);
    await c.tick(CONFIG); // the first pass is killed at its deadline
    let release!: () => void;
    const starting = new Promise<void>(resolve => { release = resolve; });
    const start = r.start;
    r.start = async env => { await starting; await start(env); };
    const second = c.tick(CONFIG);
    await new Promise(resolve => setTimeout(resolve, 1));
    // The killed container's stop event arrives now: it is not the second pass's.
    await c.stopped("exit_137");
    expect((await c.health()).last_outcome).toBe("timeout");
    const kills = r.kills;
    release();
    expect(await second).toBe("started");
    expect(r.kills).toBe(kills);
    expect(await c.tick(CONFIG)).toBe("busy");
    // Once it runs, its own stop event ends it.
    r.live = false;
    await c.stopped("ok");
    expect((await c.health()).last_outcome).toBe("ok");
  });

  it("destroys the container whatever ended the pass", async () => {
    const { r, c } = control();
    await c.tick(CONFIG);
    await c.finish("exit_2");
    expect(r.kills).toBe(1);
    r.fail = new Error("Container did not start after 8000ms");
    expect(await c.tick(CONFIG)).toBe("start_failed");
    expect(r.kills).toBe(2);
    r.kill = async () => { throw new Error("already gone"); };
    await c.finish("ok"); // a destroy that fails is logged, not thrown
  });

  it("records a pass that ended without a stop event as lost, after the deadline", async () => {
    const { r, c, advance } = control();
    await c.tick(CONFIG);
    r.live = false;
    advance(PASS_DEADLINE_MS);
    expect(await c.tick(CONFIG)).toBe("started");
    expect((await c.health()).last_outcome).toBe("lost");
  });

  it("waits for a container still going down after a timeout", async () => {
    const { r, c } = control();
    r.live = true;
    expect(await c.tick(CONFIG)).toBe("busy");
    expect(r.starts).toHaveLength(0);
  });

  it("starts nothing without the token or the base URL", async () => {
    for (const config of [{ WIKILEAN_BASE_URL: CONFIG.WIKILEAN_BASE_URL }, { PIPELINE_TOKEN: TOKEN }, {}]) {
      const { r, c, s } = control();
      expect(await c.tick(config)).toBe("misconfigured");
      expect(r.starts).toHaveLength(0);
      expect(s.data.has("lock")).toBe(false);
      expect((await c.health()).last_outcome).toBe("misconfigured");
    }
  });

  it("records a start failure, releases the lock and keeps the token out of the log", async () => {
    const { r, c, s, logs } = control();
    r.fail = new Error(`runtime refused env PIPELINE_TOKEN=${TOKEN}`);
    expect(await c.tick(CONFIG)).toBe("start_failed");
    expect(s.data.has("lock")).toBe(false);
    expect((await c.health()).last_outcome).toBe("start_failed");
    expect(logs.join("\n")).toContain("[redacted]");
    expect(logs.join("\n")).not.toContain(TOKEN);
  });

  it("records a pass that ended before start() returned by its exit code", async () => {
    for (const [fail, outcome] of [[undefined, "ok"], [new Error("Container exited with unexpected exit code: 2"), "exit_2"]] as const) {
      const { r, c, s } = control();
      // A thrown `undefined` is how the library reports a clean early exit.
      r.start = async () => { throw fail; };
      expect(await c.tick(CONFIG)).toBe("started");
      expect(s.data.has("lock")).toBe(false);
      expect((await c.health()).last_outcome).toBe(outcome);
    }
  });
});

describe("the health record", () => {
  it("starts empty, with exactly its three fields", async () => {
    const { c } = control();
    expect(await c.health()).toEqual({ last_run_at: null, last_outcome: null, last_ok_at: null });
  });

  it("keeps the last good pass's time through a failed one", async () => {
    const { r, c, advance, at } = control();
    await c.tick(CONFIG);
    advance(20_000);
    r.live = false;
    await c.finish(outcomeOf(0));
    const ok = at();
    expect(await c.health()).toEqual({ last_run_at: ok, last_outcome: "ok", last_ok_at: ok });
    advance(40_000);
    await c.tick(CONFIG);
    advance(10_000);
    r.live = false;
    await c.finish(outcomeOf(2));
    expect(await c.health()).toEqual({ last_run_at: at(), last_outcome: "exit_2", last_ok_at: ok });
  });

  it("records each pass once", async () => {
    const { c, advance } = control();
    await c.tick(CONFIG);
    await c.finish("ok");
    const first = await c.health();
    advance(1000);
    await c.finish("exit_1");
    expect(await c.health()).toEqual(first);
  });
});

describe("helpers", () => {
  it("reads the library's early-exit rejections", () => {
    expect(exitedEarly(undefined)).toBe(0);
    expect(exitedEarly(new Error("Container exited with unexpected exit code: 3"))).toBe(3);
    expect(exitedEarly(new Error("Container did not start after 8000ms"))).toBeNull();
    expect(exitedEarly("exit code: 3")).toBeNull();
  });

  it("redacts every copy of a secret and bounds the text", () => {
    expect(redact(`a ${TOKEN} b ${TOKEN}`, [TOKEN, undefined])).toBe("a [redacted] b [redacted]");
    expect(redact("x".repeat(2000), [])).toHaveLength(500);
  });
});

const R2_ID = "pass-test-r2-key-id-0001";
const R2_SECRET = "pass-test-r2-secret-0002";
const PUBLISH_CONFIG: Config = {
  ...CONFIG, WIKILEAN_AUTO_PUBLISH: "on", WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID: R2_ID,
  WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY: R2_SECRET, WIKILEAN_ARTICLES_ACCOUNT_ID: "0".repeat(32),
  WIKILEAN_ARTICLES_BUCKET: "wikilean-articles",
};
const EVERY = publishEveryMs(undefined);

describe("the publish pass", () => {
  it("does nothing at all while the switch is off, whatever else is set", async () => {
    for (const value of [undefined, "", "off", "On", "true", "on "]) {
      const { r, c, s } = control({ publish: true });
      expect(await c.tick({ ...PUBLISH_CONFIG, WIKILEAN_AUTO_PUBLISH: value }, EVERY)).toBe("off");
      expect(r.starts).toHaveLength(0);
      expect(s.data.size).toBe(0);
    }
  });

  it("starts with exactly its settings, in the environment", async () => {
    const { r, c } = control({ publish: true });
    expect(await c.tick(PUBLISH_CONFIG, EVERY)).toBe("started");
    expect(r.starts).toEqual([{
      WIKILEAN_PASS: "publish", WIKILEAN_AUTO_PUBLISH: "on", PIPELINE_TOKEN: TOKEN,
      WIKILEAN_BASE_URL: CONFIG.WIKILEAN_BASE_URL, WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID: R2_ID,
      WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY: R2_SECRET, WIKILEAN_ARTICLES_ACCOUNT_ID: "0".repeat(32),
      WIKILEAN_ARTICLES_BUCKET: "wikilean-articles", WIKILEAN_PUBLISH_SECONDS: "100",
      WIKILEAN_PUBLISH_MAX_REPLACED: "12",
    }]);
  });

  it("passes its replace limit from the plain var, else the default 12", async () => {
    for (const [raw, want] of [["5", "5"], ["30", "30"], [undefined, "12"], ["", "12"], ["x", "12"], ["0", "12"], ["123", "12"]] as const) {
      const { r, c } = control({ publish: true });
      expect(await c.tick({ ...PUBLISH_CONFIG, WIKILEAN_PUBLISH_MAX_REPLACED: raw }, EVERY)).toBe("started");
      expect(r.starts[0].WIKILEAN_PUBLISH_MAX_REPLACED).toBe(want);
    }
  });

  it("runs at most once every interval, counted from its last start", async () => {
    const { r, c, advance } = control({ publish: true });
    expect(await c.tick(PUBLISH_CONFIG, EVERY)).toBe("started");
    r.live = false;
    await c.finish("ok");
    advance(EVERY - 1);
    expect(await c.tick(PUBLISH_CONFIG, EVERY)).toBe("not_due");
    advance(1);
    expect(await c.tick(PUBLISH_CONFIG, EVERY)).toBe("started");
    expect(r.starts).toHaveLength(2);
    expect(publishEveryMs("15")).toBe(15 * 60_000);
    for (const raw of ["0", "61", "x", "", "5m"]) expect(publishEveryMs(raw)).toBe(5 * 60_000);
  });

  it("has its own lock and record, apart from the validation pass's", async () => {
    const shared = store();
    const validation = control({ s: shared }), publish = control({ publish: true, s: shared });
    expect(await validation.c.tick(CONFIG)).toBe("started");
    // a validation pass holds "lock"; the publish pass is not busy for it, nor it for the publish pass
    expect(await publish.c.tick(PUBLISH_CONFIG, EVERY)).toBe("started");
    expect(await validation.c.tick(CONFIG)).toBe("busy");
    expect([...shared.data.keys()].sort()).toEqual(["lock", "publish_lock", "publish_lock_last_start"]);
    await publish.c.finish(publish.c.outcomeOf(78));
    expect((await publish.c.health()).last_outcome).toBe("misconfigured");
    expect((await validation.c.health()).last_outcome).toBeNull();
    expect(await validation.c.holdsLock()).toBe(true);
    expect(await publish.c.holdsLock()).toBe(false);
    // and the validation pass reads exit 78 as it always did
    expect(validation.c.outcomeOf(78)).toBe("exit_78");
    // exit 4: the first publish runs from the Mac; the validation pass has no such exit
    expect(publish.c.outcomeOf(4)).toBe("first_publish_from_mac");
    expect(validation.c.outcomeOf(4)).toBe("exit_4");
    // exit 5: a publish holds its lease; exit 6: over the replace limit. Each its own outcome.
    expect(publish.c.outcomeOf(5)).toBe("publish_running");
    expect(publish.c.outcomeOf(6)).toBe("over_replace_limit");
    expect(validation.c.outcomeOf(5)).toBe("exit_5");
  });

  it("starts nothing without its R2 token, account or bucket, and records misconfigured", async () => {
    for (const drop of ["WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID", "WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY",
      "WIKILEAN_ARTICLES_ACCOUNT_ID", "WIKILEAN_ARTICLES_BUCKET", "PIPELINE_TOKEN"] as const) {
      const { r, c } = control({ publish: true });
      expect(await c.tick({ ...PUBLISH_CONFIG, [drop]: undefined }, EVERY)).toBe("misconfigured");
      expect(r.starts).toHaveLength(0);
      expect((await c.health()).last_outcome).toBe("misconfigured");
    }
  });

  it("keeps every secret out of its log", async () => {
    const { r, c, logs } = control({ publish: true });
    r.fail = new Error(`runtime refused ${TOKEN} ${R2_ID} ${R2_SECRET}`);
    expect(await c.tick(PUBLISH_CONFIG, EVERY)).toBe("start_failed");
    const text = logs.join("\n");
    for (const secret of [TOKEN, R2_ID, R2_SECRET]) expect(text).not.toContain(secret);
    expect(text).toContain("intake: publish: the container did not start");
  });
});
