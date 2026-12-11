// End-to-end: the image against wiki/'s browser harness (wiki/e2e/server.ts, the
// submissions API on a local in-memory D1, PIPELINE_TOKEN "test-pipeline-token").
//
//   npm run test:e2e -- --base-url http://127.0.0.1:4273 [--image <built image>]
//                       [--engine podman|docker] [--python <CPython 3.12.13+>]
//
// It builds the image (unless --image names one), starts the harness on the base URL's
// port, and seeds the same submissions twice, under two agents: an accepted one, two
// rejected ones of different kinds, and one the checker itself fails on (an unusable
// temporary directory, injected the same way on both sides). The container validates
// the first copy; intake_worker.py, run outside it from a full git archive of
// VALIDATOR_COMMIT, validates the second. Their verdicts must be byte-identical once the two fields that name the job
// (its agent and its arrival time) are set aside. Then the same for two statement sets
// (one accepted, one refused for a URL in a statement), cut from an extraction package by
// VALIDATOR_COMMIT's own scripts/articles/statement_set_fixture.py and published to a
// second harness, wiki/test/helpers/contrib-server.ts (the claims API and a stand-in for
// the bucket), on the base port + 20: the image must fetch the package and run
// verify_statements.py. Loopback only: the base URL is
// required and production is refused (guard.ts).
import { spawn, spawnSync, type SpawnSyncReturns } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import { requireLoopbackBase } from "./guard.ts";

const HERE = resolve(import.meta.dirname, "..");
const ROOT = resolve(HERE, "../../..");
const WIKI = resolve(ROOT, "wiki");
const CONTRIB_SERVER = resolve(WIKI, "test/helpers/contrib-server.ts");
const FIXTURE = resolve(ROOT, "scripts/pipeline/fixtures/recordset");
const PIN = readFileSync(resolve(HERE, "VALIDATOR_COMMIT"), "utf8").trim();
const TOKEN = "test-pipeline-token"; // wiki/test/helpers/fixture.ts; never a real credential
const SCHEMA = "wikilean.submission-upload/1";

const { values: opts } = parseArgs({
  options: {
    "base-url": { type: "string" },
    image: { type: "string" },
    engine: { type: "string" },
    python: { type: "string" },
  },
});
const base = requireLoopbackBase(opts["base-url"] ?? process.env.INTAKE_E2E_BASE_URL);
const BASE = base.origin;
// The statement-set harness (contrib-server.ts listens on 127.0.0.1), past the browser
// harness's own ports (the base port to the base port + 8, wiki/e2e/server.ts).
const STATEMENTS_PORT = Number(base.port) + 20;
const STATEMENTS_BASE = `http://127.0.0.1:${STATEMENTS_PORT}`;
const engine = opts.engine ?? process.env.CONTAINER_ENGINE ??
  (spawnSync("podman", ["--version"]).status === 0 ? "podman" : "docker");
const python = opts.python ?? process.env.INTAKE_E2E_PYTHON ?? "python3";

const sha = (data: string | Buffer) => createHash("sha256").update(data).digest("hex");
function log(line: string) { console.log(`e2e: ${line}`); }
function fail(message: string): never { throw new Error(message); }
function check(ok: unknown, message: string) { if (!ok) fail(message); }
function run(cmd: string, args: string[], options: Parameters<typeof spawnSync>[2] = {}): SpawnSyncReturns<string> {
  const result = spawnSync(cmd, args, { encoding: "utf8", maxBuffer: 64 * 1024 * 1024, ...options }) as SpawnSyncReturns<string>;
  if (result.error) throw result.error;
  return result;
}

// ---- the submissions, built as the Worker tests build them -------------------------------
function fixtureFiles(): Record<string, string> {
  const files: Record<string, string> = {};
  for (const item of readdirSync(FIXTURE, { recursive: true, withFileTypes: true })) {
    if (item.isFile()) {
      const path = resolve(item.parentPath, item.name).slice(FIXTURE.length + 1);
      files[path] = readFileSync(resolve(FIXTURE, path), "utf8");
    }
  }
  return files;
}
interface Case { name: string; body: string; seal: string; expect: "accepted" | "rejected" | "failed"; code: string; broken?: boolean }
function envelope(files: Record<string, string>) {
  return { body: JSON.stringify({ schema: SCHEMA, files }), seal: sha(files["SEAL.json"]) };
}
function cases(): Case[] {
  const valid = fixtureFiles();
  // The seal names a skill_commit that is not a commit (scripts/articles/test_submission_transport.py).
  const badSeal = { ...valid };
  badSeal["SEAL.json"] = JSON.stringify({ ...JSON.parse(valid["SEAL.json"]), skill_commit: "not-a-commit" });
  // A record the Literature Links checker refuses, under a seal that hashes it correctly.
  const badRecord = { ...valid };
  const path = Object.keys(valid).filter(p => p.startsWith("records/")).sort()[0];
  badRecord[path] = '{"status":"invented"}\n';
  const seal = JSON.parse(valid["SEAL.json"]);
  seal.files[path] = sha(badRecord[path]);
  badRecord["SEAL.json"] = JSON.stringify(seal);
  return [
    { name: "valid", ...envelope(valid), expect: "accepted", code: "verified" },
    { name: "bad seal", ...envelope(badSeal), expect: "rejected", code: "seal" },
    { name: "bad record", ...envelope(badRecord), expect: "rejected", code: "record_set" },
    // The same valid set, while the checker cannot make its temporary directory.
    { name: "checker failure", ...envelope({ ...valid, "SEAL.json": valid["SEAL.json"] + " " }), expect: "failed", code: "validator_error", broken: true },
  ];
}

// The statement-set cases, cut by VALIDATOR_COMMIT's own fixture script from its full tree.
interface StatementFixture { dir: string; bucket: string; manifest: string; register: string; cases: Case[] }
function statementFixture(full: string): StatementFixture {
  const dir = mkdtempSync(join(tmpdir(), "intake-e2e-statements-"));
  const made = run(python, ["-B", "-E", "-s", "scripts/articles/statement_set_fixture.py", "--out", join(dir, "out")],
    { cwd: full, env: { PATH: process.env.PATH ?? "/usr/bin:/bin" } });
  check(made.status === 0, `statement_set_fixture.py exited ${made.status}:\n${made.stdout}${made.stderr}`);
  const out = join(dir, "out");
  const fixture = JSON.parse(readFileSync(join(out, "cases.json"), "utf8")) as
    { cases: { name: string; files: Record<string, string>; expect: Case["expect"]; code: string }[] };
  return {
    dir, bucket: join(out, "bucket"), manifest: join(out, "MANIFEST.json"),
    register: readFileSync(join(out, "register.json"), "utf8"),
    cases: fixture.cases.map(c => ({ name: c.name, ...envelope(c.files), expect: c.expect, code: c.code })),
  };
}

// ---- the harness ---------------------------------------------------------------------------
async function startHarness(): Promise<() => Promise<void>> {
  const tsx = resolve(WIKI, "node_modules/.bin/tsx");
  const child = spawn(tsx, ["e2e/server.ts"], {
    cwd: WIKI, env: { ...process.env, WIKILEAN_E2E_PORT: base.port }, stdio: ["ignore", "pipe", "pipe"],
  });
  let output = "";
  await new Promise<void>((ready, failed) => {
    const timer = setTimeout(() => failed(new Error(`the harness did not start:\n${output}`)), 60_000);
    const listen = (chunk: Buffer) => {
      output += chunk.toString();
      if (output.includes(`WikiLean browser harness listening on ${BASE}`)) { clearTimeout(timer); ready(); }
    };
    child.stdout.on("data", listen);
    child.stderr.on("data", listen);
    child.on("exit", code => { clearTimeout(timer); failed(new Error(`the harness exited ${code}:\n${output}`)); });
  });
  return async () => {
    child.removeAllListeners("exit");
    const exited = new Promise(done => child.once("exit", done));
    child.kill("SIGTERM");
    await exited;
  };
}

async function startStatementsHarness(fixture: StatementFixture): Promise<() => Promise<void>> {
  const tsx = resolve(WIKI, "node_modules/.bin/tsx");
  const child = spawn(tsx, [CONTRIB_SERVER], {
    cwd: ROOT, stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, WIKILEAN_PORT: String(STATEMENTS_PORT), WIKILEAN_CONTRIB_DIR: fixture.bucket,
      WIKILEAN_BUNDLE_MANIFEST: fixture.manifest },
  });
  let output = "";
  await new Promise<void>((ready, failed) => {
    const timer = setTimeout(() => failed(new Error(`the statement-set harness did not start:\n${output}`)), 60_000);
    const listen = (chunk: Buffer) => {
      output += chunk.toString();
      if (output.includes(`"origin":"${STATEMENTS_BASE}"`)) { clearTimeout(timer); ready(); }
    };
    child.stdout.on("data", listen);
    child.stderr.on("data", listen);
    child.on("exit", code => { clearTimeout(timer); failed(new Error(`the statement-set harness exited ${code}:\n${output}`)); });
  });
  return async () => {
    child.removeAllListeners("exit");
    const exited = new Promise(done => child.once("exit", done));
    child.kill("SIGTERM");
    await exited;
  };
}

async function api(path: string, init: RequestInit & { bearer?: string; user?: string; origin?: string } = {}) {
  const headers = new Headers(init.headers);
  if (init.bearer) headers.set("Authorization", `Bearer ${init.bearer}`);
  if (init.user) headers.set("Cookie", `wl_dev_user=${init.user}`);
  if (init.body) headers.set("Content-Type", "application/json");
  const res = await fetch((init.origin ?? BASE) + path, { ...init, headers, redirect: "manual" });
  const text = await res.text();
  return { status: res.status, json: () => JSON.parse(text) };
}

async function newAgent(name: string, origin = BASE): Promise<string> {
  const res = await api("/api/agents", { method: "POST", user: "u-human", body: JSON.stringify({ name }), origin });
  check(res.status === 201, `could not mint an agent: HTTP ${res.status}`);
  return res.json().token;
}

async function submit(agent: string, item: Case, origin = BASE): Promise<string> {
  const res = await api("/api/submissions", {
    method: "POST", bearer: agent, body: item.body, origin,
    headers: { "Content-Digest": sha(item.body), "Idempotency-Key": item.seal },
  });
  check(res.status === 202, `${item.name}: upload answered HTTP ${res.status}`);
  return res.json().submission.id;
}

interface Receipt { id: string; state: string; agent_id: string; received_at: number; verdict: Record<string, unknown> | null }
async function receipt(agent: string, id: string, origin = BASE): Promise<Receipt> {
  const res = await api(`/api/submissions/${id}`, { bearer: agent, origin });
  check(res.status === 200, `receipt ${id}: HTTP ${res.status}`);
  return res.json().submission;
}

// The verdict with the two job fields replaced by placeholders, after checking they are the job's.
function canonical(r: Receipt): string {
  check(r.verdict, `${r.id} has no verdict`);
  const verdict = structuredClone(r.verdict!);
  const submission = verdict.submission as Record<string, unknown> | undefined;
  if (submission) {
    const received = new Date(r.received_at).toISOString().replace(/\.\d{3}Z$/, "Z");
    check(submission.machine_id === r.agent_id, `${r.id}: machine_id is not the job's agent`);
    check(submission.received_at === received, `${r.id}: received_at is not the job's`);
    submission.machine_id = "<agent>";
    submission.received_at = "<received_at>";
  }
  return JSON.stringify({ state: r.state, verdict });
}

// ---- the two validators --------------------------------------------------------------------
function containerPass(image: string, broken: boolean, origin = BASE): { status: number; output: string; seconds: number } {
  const started = performance.now();
  const result = run(engine, ["run", "--rm", "--network", "host", "-e", "PIPELINE_TOKEN", "-e", "WIKILEAN_BASE_URL",
    // A read-only root and no temporary filesystem: the checker cannot make its directory.
    // (podman mounts a writable /tmp on a read-only root unless told not to).
    ...(broken ? ["--read-only", ...(engine.endsWith("podman") ? ["--read-only-tmpfs=false"] : [])] : []), image], {
    env: { ...process.env, PIPELINE_TOKEN: TOKEN, WIKILEAN_BASE_URL: origin },
  });
  return { status: result.status ?? -1, output: result.stdout + result.stderr, seconds: (performance.now() - started) / 1000 };
}

// VALIDATOR_COMMIT twice: the whole tree, which the outside validator runs from (as the
// Actions workflow does, so a checker that reads a file the image lacks shows up as a
// difference), and only the files the Dockerfile copies, which the image must hold exactly.
function pinnedSources(): { full: string; subset: string } {
  if (run("git", ["-C", ROOT, "cat-file", "-e", `${PIN}^{commit}`]).status !== 0) {
    log(`fetching ${PIN} for the outside run`);
    check(run("git", ["-C", ROOT, "fetch", "-q", "--depth=1", "https://github.com/Deicyde/WikiLean.git", PIN]).status === 0,
      `cannot fetch VALIDATOR_COMMIT ${PIN}`);
  }
  const dir = mkdtempSync(join(tmpdir(), "intake-e2e-pin-"));
  const extract = run("sh", ["-c", 'set -e; mkdir "$3/full" "$3/subset"; git -C "$1" archive --format=tar "$2" | tar -x -C "$3/full"; ' +
    'git -C "$1" archive --format=tar "$2" ":(glob)scripts/articles/*.py" ":(glob)scripts/pipeline/*.py" ' +
    '":(glob)scripts/pipeline/gate/*.py" ":(glob)scripts/pipeline/contribute/*.py" ":(glob)scripts/pipeline/run/*.py" ' +
    '":(glob)site/*.py" ' +
    'wiki/src/vendor/literature-links | tar -x -C "$3/subset"',
    "sh", ROOT, PIN, dir]);
  check(extract.status === 0, `cannot extract VALIDATOR_COMMIT's sources: ${extract.stderr}`);
  return { full: join(dir, "full"), subset: join(dir, "subset") };
}

const INJECT = `import runpy, sys, tempfile
tempfile.tempdir = "/nonexistent/intake-e2e"
sys.path.insert(0, "scripts/articles")
sys.argv = ["scripts/articles/intake_worker.py", "--once", "--base-url", sys.argv[1]]
runpy.run_path("scripts/articles/intake_worker.py", run_name="__main__")
`;
function outsidePass(dir: string, broken: boolean, origin = BASE): string {
  let output = "";
  for (let i = 0; i < 10; i++) {
    const args = broken ? ["-B", "-E", "-s", "-c", INJECT, origin] : ["-B", "-E", "-s", "scripts/articles/intake_worker.py", "--once", "--base-url", origin];
    const result = run(python, args, { cwd: dir, env: { PATH: process.env.PATH ?? "/usr/bin:/bin", PIPELINE_TOKEN: TOKEN } });
    output += result.stdout + result.stderr;
    check(result.status === 0, `intake_worker.py outside the container exited ${result.status}:\n${output}`);
    if (result.stdout.includes('"idle": true')) return output;
  }
  fail(`the outside validator never went idle:\n${output}`);
}

// ---- the image itself ----------------------------------------------------------------------
function imageChecks(image: string, dir: string) {
  const user = run(engine, ["run", "--rm", "--entrypoint", "id", image, "-u"]);
  check(user.status === 0 && user.stdout.trim() === "10001", `the container runs as uid ${user.stdout.trim()}, not 10001`);
  const config = run(engine, ["image", "inspect", image, "--format", "{{json .Config.Env}}"]).stdout;
  check(!config.includes("PIPELINE_TOKEN") && !config.includes(TOKEN), "the image's environment names the token");
  // Every validator file in the image is the pin's, and nothing else is there (bar the
  // __pycache__/ bytecode the image compiles from them).
  const listing = run(engine, ["run", "--rm", "--entrypoint", "python", image, "-B", "-c",
    "import hashlib,os\nfor r,ds,fs in os.walk('/opt/validator'):\n ds[:]=[d for d in ds if d!='__pycache__']\n for f in fs:\n  p=os.path.join(r,f); print(hashlib.sha256(open(p,'rb').read()).hexdigest(), os.path.relpath(p,'/opt/validator'))"]);
  check(listing.status === 0, `cannot list the image's validator: ${listing.stderr}`);
  const inImage = listing.stdout.trim().split("\n").sort();
  const expected: string[] = [`${sha(PIN + "\n")} VALIDATOR_COMMIT`];
  for (const item of readdirSync(dir, { recursive: true, withFileTypes: true })) {
    if (item.isFile()) {
      const path = resolve(item.parentPath, item.name).slice(dir.length + 1);
      expected.push(`${sha(readFileSync(resolve(dir, path)))} ${path}`);
    }
  }
  expected.sort();
  const onlyImage = inImage.filter(l => !expected.includes(l)), onlyPin = expected.filter(l => !inImage.includes(l));
  check(!onlyImage.length && !onlyPin.length,
    `the image's /opt/validator is not VALIDATOR_COMMIT's files:\n only in the image: ${onlyImage.join(", ")}\n only at the pin: ${onlyPin.join(", ")}`);
  // The publish pass (README.md): with the switch off it reads and writes nothing, so it needs no
  // network; switched on with no setting it is misconfigured (78); and at a pin without
  // auto_publish.py (a merge before the re-pin) it exits 78 whatever the switch says.
  const publisher = existsSync(resolve(dir, "scripts/articles/auto_publish.py"));
  const off = run(engine, ["run", "--rm", "--network", "none", "-e", "WIKILEAN_PASS=publish", image]);
  const on = run(engine, ["run", "--rm", "--network", "none", "-e", "WIKILEAN_PASS=publish", "-e", "WIKILEAN_AUTO_PUBLISH=on", image]);
  check(publisher ? off.status === 0 && off.stdout.includes("auto-publish: off") : off.status === 78,
    `the publish pass with the switch off exited ${off.status}:\n${off.stdout}${off.stderr}`);
  check(on.status === 78 && (publisher ? on.stdout.includes("misconfigured") : on.stdout.includes("has no scripts/articles/auto_publish.py")),
    `the publish pass with no setting exited ${on.status}:\n${on.stdout}${on.stderr}`);
  log(`publish pass: ${publisher ? "the publisher is in the image: off with the switch off, misconfigured without its settings"
    : "the pin has no publisher: exit 78 (misconfigured)"}`);
  const pip = run(engine, ["run", "--rm", "--entrypoint", "python", image, "-m", "pip", "freeze", "--all"]).stdout;
  return { files: inImage.length, pip: pip.trim().split("\n").filter(l => !/^(pip|setuptools|wheel)==/.test(l)) };
}

async function main() {
  log(`base ${BASE}, engine ${engine}, validator ${PIN}`);
  let image = opts.image;
  const timings: Record<string, number> = {};
  if (!image) {
    image = "localhost/wikilean-intake:e2e";
    const started = performance.now();
    const built = run(engine, ["build", "-t", image, HERE], { stdio: ["ignore", "inherit", "inherit"] });
    check(built.status === 0, `the image did not build (exit ${built.status})`);
    timings.build_seconds = (performance.now() - started) / 1000;
  }
  const size = Number(run(engine, ["image", "inspect", image, "--format", "{{.Size}}"]).stdout.trim());
  const pinned = pinnedSources();
  const stop = await startHarness();
  try {
    const agreed = await api("/api/agents/agreement", { method: "POST", user: "u-human", body: JSON.stringify({ cc0: true }) });
    check(agreed.status === 200, `the CC0 agreement answered HTTP ${agreed.status}`);
    const image_ = imageChecks(image, pinned.subset);
    const all = cases();
    const sides: Record<"container" | "outside", { agent: string; ids: string[]; logs: string }> = {
      container: { agent: await newAgent("Container e2e"), ids: [], logs: "" },
      outside: { agent: await newAgent("Outside e2e"), ids: [], logs: "" },
    };
    for (const side of ["container", "outside"] as const) {
      const s = sides[side];
      // The working cases first, then the failure on its own, so only it meets the broken checker.
      for (const item of all.filter(c => !c.broken)) s.ids.push(await submit(s.agent, item));
      if (side === "container") {
        const pass = containerPass(image, false);
        s.logs += pass.output;
        check(pass.status === 0, `the container pass exited ${pass.status}:\n${pass.output}`);
        timings.pass_seconds = pass.seconds;
      } else {
        s.logs += outsidePass(pinned.full, false);
      }
      for (const item of all.filter(c => c.broken)) s.ids.push(await submit(s.agent, item));
      if (side === "container") {
        const pass = containerPass(image, true);
        s.logs += pass.output;
        check(pass.status === 0, `the broken container pass exited ${pass.status}:\n${pass.output}`);
      } else {
        s.logs += outsidePass(pinned.full, true);
      }
    }
    // An idle pass: the cost of one cron tick when nothing is queued.
    const idle = containerPass(image, false);
    check(idle.status === 0 && idle.output.includes('"idle": true'), `the idle pass did not report idle:\n${idle.output}`);
    timings.idle_pass_seconds = idle.seconds;
    sides.container.logs += idle.output;

    const results = [];
    for (const [i, item] of all.entries()) {
      const inside = await receipt(sides.container.agent, sides.container.ids[i]);
      const outside = await receipt(sides.outside.agent, sides.outside.ids[i]);
      check(inside.state === item.expect && inside.verdict?.code === item.code,
        `${item.name}: the container gave ${inside.state}/${inside.verdict?.code}, expected ${item.expect}/${item.code}`);
      check(canonical(inside) === canonical(outside),
        `${item.name}: the verdicts differ\n container: ${canonical(inside)}\n outside:   ${canonical(outside)}`);
      results.push({ case: item.name, state: inside.state, verdict: inside.verdict, identical_outside: true });
    }
    // The statement sets: the package published, both sets sent under two agents, the
    // container validating one copy and the outside validator the other.
    const statements = statementFixture(pinned.full);
    const stopStatements = await startStatementsHarness(statements);
    try {
      const published = await api("/api/packages", { method: "POST", bearer: TOKEN, body: statements.register, origin: STATEMENTS_BASE });
      check(published.status === 201 || published.status === 200, `publishing the extraction package answered HTTP ${published.status}`);
      const agents = { container: await newAgent("Container e2e", STATEMENTS_BASE), outside: await newAgent("Outside e2e", STATEMENTS_BASE) };
      const ids: Record<"container" | "outside", string[]> = { container: [], outside: [] };
      for (const side of ["container", "outside"] as const) {
        for (const item of statements.cases) ids[side].push(await submit(agents[side], item, STATEMENTS_BASE));
        if (side === "container") {
          const pass = containerPass(image, false, STATEMENTS_BASE);
          sides.container.logs += pass.output;
          check(pass.status === 0, `the statement-set container pass exited ${pass.status}:\n${pass.output}`);
        } else {
          sides.outside.logs += outsidePass(pinned.full, false, STATEMENTS_BASE);
        }
      }
      for (const [i, item] of statements.cases.entries()) {
        const inside = await receipt(agents.container, ids.container[i], STATEMENTS_BASE);
        const outside = await receipt(agents.outside, ids.outside[i], STATEMENTS_BASE);
        check(inside.state === item.expect && inside.verdict?.code === item.code,
          `${item.name}: the container gave ${inside.state}/${inside.verdict?.code}, expected ${item.expect}/${item.code}`);
        check(inside.verdict?.verifier === "scripts/articles/verify_statements.py/1",
          `${item.name}: the verdict's verifier is ${inside.verdict?.verifier}, not verify_statements.py`);
        check(canonical(inside) === canonical(outside),
          `${item.name}: the verdicts differ\n container: ${canonical(inside)}\n outside:   ${canonical(outside)}`);
        results.push({ case: item.name, state: inside.state, verdict: inside.verdict, identical_outside: true });
      }
    } finally {
      await stopStatements();
      rmSync(statements.dir, { recursive: true, force: true });
    }
    check(!sides.container.logs.includes(TOKEN), "the container's log carries the token");
    const summary = { base: BASE, engine, validator_commit: PIN, image, image_bytes: size, image_files: image_.files,
      pip: image_.pip, timings, results, container_log: sides.container.logs.trim().split("\n") };
    if (process.env.INTAKE_E2E_SUMMARY) writeFileSync(process.env.INTAKE_E2E_SUMMARY, JSON.stringify(summary, null, 2) + "\n");
    for (const r of results) log(`${r.case}: ${r.state} ${JSON.stringify(r.verdict)}`);
    log(`image ${(size / 1e6).toFixed(1)} MB; pass ${timings.pass_seconds.toFixed(2)} s; idle pass ${timings.idle_pass_seconds.toFixed(2)} s`);
    log("ok: the container's verdicts are the outside validator's");
  } finally {
    await stop();
    rmSync(resolve(pinned.full, ".."), { recursive: true, force: true });
  }
}

main().catch(error => {
  console.error(`e2e: FAILED: ${error instanceof Error ? error.message : String(error)}`);
  process.exit(1);
});
