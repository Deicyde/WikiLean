// The Worker and its Durable Object with the real @cloudflare/containers class over a
// stand-in runtime (test/helpers/runtime.ts): what a cron tick starts, what ends a
// pass, what /health shows, and that the token reaches the container and nothing else.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as entry from "../src/index.js";
import worker, { type IntakeValidator } from "../src/index.js";
import { INSTANCE, PASS_KILL_SECONDS } from "../src/pass.js";
import { BASE, TOKEN, harness } from "./helpers/runtime.js";

const ctx = () => {
  const pending: Promise<unknown>[] = [];
  return { pending, waitUntil: (p: Promise<unknown>) => { pending.push(p); }, passThroughOnException() {} } as unknown as
    ExecutionContext & { pending: Promise<unknown>[] };
};

async function cron(h: ReturnType<typeof harness>) {
  const c = ctx();
  await worker.scheduled({} as ScheduledController, h.env, c);
  await Promise.all(c.pending);
}

async function health(h: ReturnType<typeof harness>) {
  const res = await worker.fetch(new Request("https://intake.example.invalid/health"), h.env);
  expect(res.status).toBe(200);
  expect(res.headers.get("Cache-Control")).toBe("no-store");
  return { text: await res.clone().text(), body: await res.json() as Record<string, unknown> };
}

// The pass ends: the container exits and the Durable Object's next alarm sees it.
async function exit(h: ReturnType<typeof harness>, code: number) {
  h.container.exit(code);
  await new Promise(resolve => setTimeout(resolve, 0));
  await (h.object() as IntakeValidator).alarm();
}

let lines: string[];
beforeEach(() => {
  lines = [];
  for (const level of ["log", "info", "warn", "error", "debug"] as const) {
    vi.spyOn(console, level).mockImplementation((...args: unknown[]) => {
      lines.push(args.map(a => (a instanceof Error ? `${a.name}: ${a.message}\n${a.stack}` : typeof a === "string" ? a : JSON.stringify(a))).join(" "));
    });
  }
});
afterEach(() => {
  // Whatever a test did, nothing it logged carries the token.
  expect(lines.join("\n")).not.toContain(TOKEN);
  vi.restoreAllMocks();
});

describe("a cron tick", () => {
  it("starts one pass in the named instance with the token and the base URL", async () => {
    const h = harness();
    await cron(h);
    expect(h.names).toEqual([INSTANCE]);
    expect(h.container.starts).toEqual([{ enableInternet: true, env: { PIPELINE_TOKEN: TOKEN, WIKILEAN_BASE_URL: BASE } }]);
    expect(lines).toContain("intake: tick: started");
  });

  it("does not start a second pass while one runs", async () => {
    const h = harness();
    await cron(h);
    await cron(h);
    await Promise.all([cron(h), cron(h), cron(h)]);
    expect(h.container.starts).toHaveLength(1);
    expect(lines.filter(l => l === "intake: tick: busy")).toHaveLength(4);
  });

  it("overlapping first ticks still start exactly one pass", async () => {
    const h = harness();
    await Promise.all(Array.from({ length: 6 }, () => cron(h)));
    expect(h.container.starts).toHaveLength(1);
    // One pass, not six joined into one start by the library: the lock said busy.
    expect(lines.filter(l => l === "intake: tick: started")).toHaveLength(1);
    expect(lines.filter(l => l === "intake: tick: busy")).toHaveLength(5);
  });

  it("records the pass's exit and lets the next tick start the next pass", async () => {
    const h = harness();
    await cron(h);
    await exit(h, 0);
    const first = (await health(h)).body;
    expect(first.last_outcome).toBe("ok");
    expect(first.last_ok_at).toBe(first.last_run_at);
    await cron(h);
    expect(h.container.starts).toHaveLength(2);
    await exit(h, 2);
    // Whatever ended the pass, the container is destroyed after it.
    expect(h.container.destroyed).toBeGreaterThanOrEqual(1);
    const second = (await health(h)).body;
    expect(second.last_outcome).toBe("exit_2");
    expect(second.last_ok_at).toBe(first.last_ok_at);
  });

  it("kills a pass at the inactivity timeout and records it", async () => {
    const h = harness();
    await cron(h);
    expect((h.object() as unknown as { sleepAfter: unknown }).sleepAfter).toBe(PASS_KILL_SECONDS);
    await (h.object() as IntakeValidator).onActivityExpired();
    expect(h.container.destroyed).toBe(1);
    expect(h.container.running).toBe(false);
    await (h.object() as IntakeValidator).alarm();
    expect((await health(h)).body.last_outcome).toBe("timeout");
  });

  it("records a pass whose container died while the object restarted as lost, not ok", async () => {
    // A deploy or an eviction mid-pass: storage still says running and the lock is held,
    // but the new object instance finds no container. The library then reports exit 0.
    const h = harness();
    h.state.storage.data.set("__CF_CONTAINER_STATE", { status: "running", lastChange: Date.now() - 20_000 });
    h.state.storage.data.set("lock", { started_at: Date.now() - 20_000, running: true });
    const object = h.object() as IntakeValidator;
    await new Promise(resolve => setTimeout(resolve, 10));
    await object.alarm();
    const body = (await health(h)).body;
    expect(body.last_outcome).toBe("lost");
    expect(body.last_ok_at).toBeNull();
    await cron(h);
    expect(h.container.starts).toHaveLength(1);
  });

  it("starts nothing without the secret", async () => {
    const h = harness({ token: null });
    await cron(h);
    expect(h.container.starts).toHaveLength(0);
    expect((await health(h)).body.last_outcome).toBe("misconfigured");
  });
});

describe("the entry module", () => {
  // workerd takes every export of the entry module for a handler or a class, and refuses
  // to start on anything else (wrangler dev found an exported constant).
  it("exports only the handler and the Durable Object class", () => {
    expect(Object.keys(entry).sort()).toEqual(["IntakeValidator", "default"]);
    expect(typeof entry.IntakeValidator).toBe("function");
  });
});

describe("the Worker's routes", () => {
  it("GET /health shows the three fields and nothing secret", async () => {
    const h = harness();
    expect((await health(h)).body).toEqual({ last_run_at: null, last_outcome: null, last_ok_at: null });
    await cron(h);
    await exit(h, 0);
    const { text, body } = await health(h);
    expect(Object.keys(body).sort()).toEqual(["last_ok_at", "last_outcome", "last_run_at"]);
    expect(text).not.toContain(TOKEN);
    expect(text).not.toContain(BASE);
  });

  it("answers 404 to everything else, and no route starts a pass", async () => {
    const h = harness();
    for (const [method, path] of [["GET", "/"], ["POST", "/health"], ["GET", "/health/"], ["GET", "/__scheduled"],
      ["POST", "/__scheduled"], ["GET", "/run"], ["POST", "/"], ["GET", "/lock"], ["PUT", "/health"]]) {
      const res = await worker.fetch(new Request(`https://intake.example.invalid${path}`, { method }), h.env);
      expect(res.status, `${method} ${path}`).toBe(404);
      expect(await res.text()).not.toContain(TOKEN);
    }
    expect(h.container.starts).toHaveLength(0);
  });
});
