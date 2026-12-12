// A stand-in for what the Workers runtime gives the IntakeValidator Durable Object: its
// storage (a Map) and its container (a flag, a start call log, and a monitor promise
// the test settles to end the pass), plus a namespace that hands out the one instance.
import { IntakeValidator, type Env } from "../../src/index.js";

export class FakeContainer {
  running = false;
  starts: { env?: Record<string, string>; enableInternet?: boolean }[] = [];
  destroyed = 0;
  private settle?: { resolve: () => void; reject: (error: Error) => void };
  private monitored?: Promise<void>;

  start(options: { env?: Record<string, string>; enableInternet?: boolean } = {}): void {
    if (this.running) throw new Error("start() cannot be called on a container that is already running.");
    this.running = true;
    this.starts.push(options);
    this.monitored = new Promise((resolve, reject) => { this.settle = { resolve, reject }; });
  }
  monitor(): Promise<void> {
    return this.monitored ?? Promise.resolve();
  }
  async destroy(): Promise<void> {
    this.destroyed++;
    this.exit(137);
  }
  signal(): void {}
  getTcpPort() {
    return { fetch: async () => { throw new Error("The container is not listening on port 33"); } };
  }
  // The pass's own exit, as the runtime reports it.
  exit(code: number): void {
    if (!this.running) return;
    this.running = false;
    if (code === 0) this.settle?.resolve();
    else this.settle?.reject(new Error(`Container exited with unexpected exit code: ${code}`));
  }
}

export function fakeState(container: FakeContainer) {
  const data = new Map<string, unknown>();
  // Every storage call yields a turn, so the lock's check-and-set is only atomic
  // through blockConcurrencyWhile (the runtime's input gate is not modelled).
  const turn = () => new Promise(resolve => setTimeout(resolve, 0));
  const storage = {
    data,
    async get(key: string) { await turn(); return structuredClone(data.get(key)); },
    async put(key: string, value: unknown) { await turn(); data.set(key, structuredClone(value)); },
    async delete(key: string) { return data.delete(key); },
    kv: { get: (key: string) => data.get(`kv:${key}`), put: (key: string, value: unknown) => data.set(`kv:${key}`, value) },
    sql: { exec: () => [][Symbol.iterator]() },
    async setAlarm() {}, async deleteAlarm() {}, async getAlarm() { return null; }, async sync() {},
  };
  // One gate at a time, as the runtime's blockConcurrencyWhile.
  let gate: Promise<unknown> = Promise.resolve();
  const blockConcurrencyWhile = <T>(fn: () => Promise<T>): Promise<T> => {
    const run = gate.then(fn);
    gate = run.catch(() => undefined);
    return run;
  };
  return { storage, container, blockConcurrencyWhile, id: { toString: () => "intake" }, waitUntil() {} };
}

export const TOKEN = "unit-test-pipeline-token-0123456789";
export const BASE = "https://wikilean.example.invalid";
// The publish pass's synthetic R2 token: it opens nothing.
export const R2_KEY_ID = "unit-test-r2-key-id-0123456789";
export const R2_SECRET = "unit-test-r2-secret-abcdefghijklmnopqrstuvwxyz";
export const ACCOUNT = "0123456789abcdef0123456789abcdef";
export const BUCKET = "wikilean-articles";

// Each named instance its own storage and container, as the runtime gives them: `intake`
// (the validation pass) and `publish` (the publish pass).
export function harness(opts: { token?: string | null; publish?: "on" | string | null; r2?: boolean; minutes?: string;
  maxReplaced?: string } = {}) {
  const env = {
    WIKILEAN_BASE_URL: BASE, ...(opts.token === null ? {} : { PIPELINE_TOKEN: opts.token ?? TOKEN }),
    WIKILEAN_ARTICLES_ACCOUNT_ID: ACCOUNT, WIKILEAN_ARTICLES_BUCKET: BUCKET,
    ...(opts.minutes === undefined ? {} : { WIKILEAN_AUTO_PUBLISH_MINUTES: opts.minutes }),
    ...(opts.maxReplaced === undefined ? {} : { WIKILEAN_PUBLISH_MAX_REPLACED: opts.maxReplaced }),
    ...(opts.publish == null ? {} : { WIKILEAN_AUTO_PUBLISH: opts.publish }),
    ...(opts.r2 === false ? {} : { WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID: R2_KEY_ID, WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY: R2_SECRET }),
  } as Env;
  const names: string[] = [];
  const instances = new Map<string, { container: FakeContainer; state: ReturnType<typeof fakeState>; instance?: IntakeValidator }>();
  const slot = (name: string) => {
    let entry = instances.get(name);
    if (!entry) {
      const container = new FakeContainer();
      entry = { container, state: fakeState(container) };
      instances.set(name, entry);
    }
    return entry;
  };
  env.VALIDATOR = {
    idFromName: (name: string) => { names.push(name); return { name }; },
    get: (id: { name: string }) => {
      const entry = slot(id.name);
      entry.instance ??= new IntakeValidator(entry.state as never, env);
      return entry.instance;
    },
  } as unknown as Env["VALIDATOR"];
  const intake = slot("intake"), publish = slot("publish");
  const object = () => env.VALIDATOR.get(env.VALIDATOR.idFromName("intake")) as unknown as IntakeValidator;
  const publishObject = () => env.VALIDATOR.get(env.VALIDATOR.idFromName("publish")) as unknown as IntakeValidator;
  return {
    env, container: intake.container, state: intake.state, names, object,
    publish: { container: publish.container, state: publish.state, object: publishObject },
  };
}
