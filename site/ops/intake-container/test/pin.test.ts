// What the image and the Worker are pinned to, held against the rest of the repository:
// the validator commit and its requirements match the Actions workflow's, every base
// image is pinned by digest, every npm dependency exactly, and the config is the one
// the README documents.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { PUBLISH_MAX_REPLACED } from "../src/pass.js";

const HERE = resolve(import.meta.dirname, "..");
const ROOT = resolve(HERE, "../../..");
const read = (path: string) => readFileSync(resolve(HERE, path), "utf8");
const readRoot = (path: string) => readFileSync(resolve(ROOT, path), "utf8");
const jsonc = (text: string) => JSON.parse(text.split("\n").filter(line => !line.trim().startsWith("//")).join("\n"));

describe("the validator pin", () => {
  const pin = read("VALIDATOR_COMMIT");

  it("is one full commit on one line", () => {
    expect(pin).toMatch(/^[0-9a-f]{40}\n$/);
  });

  it("equals the Actions workflow's VALIDATOR_COMMIT", () => {
    const pins = [...readRoot(".github/workflows/intake-validator.yml").matchAll(/^\s*VALIDATOR_COMMIT:\s*([0-9a-f]+)\s*$/gm)];
    expect(pins).toHaveLength(1);
    expect(pins[0][1]).toBe(pin.trim());
  });

  it("is read from the file by the Dockerfile, never from a build argument", () => {
    const dockerfile = read("Dockerfile");
    expect(dockerfile).toContain("COPY VALIDATOR_COMMIT /pin");
    expect(dockerfile).not.toMatch(/^\s*ARG\b/m);
    expect(dockerfile).not.toMatch(/(?<![0-9a-f])[0-9a-f]{40}(?![0-9a-f])/); // no second copy of a commit
    expect(dockerfile).toContain('test "$head" = "$pin"');
  });

  it("installs the workflow's own hash-pinned requirements, byte for byte", () => {
    expect(read("requirements.txt")).toBe(readRoot(".github/intake-validator/requirements.txt"));
    expect(read("Dockerfile")).toMatch(/pip install --no-deps --require-hashes --requirement \/tmp\/requirements\.txt/);
  });
});

describe("the image", () => {
  const dockerfile = read("Dockerfile");
  const froms = [...dockerfile.matchAll(/^FROM\s+(\S+)/gm)].map(m => m[1]);

  it("pins every base image by digest", () => {
    expect(froms).toHaveLength(2);
    for (const from of froms) expect(from).toMatch(/^docker\.io\/[a-z0-9/._-]+:[\w.-]+@sha256:[0-9a-f]{64}$/);
  });

  it("runs CPython 3.12, as a non-root user", () => {
    expect(froms[1]).toMatch(/^docker\.io\/library\/python:3\.12\.\d+-slim/);
    expect(dockerfile).toContain("build_store.interpreter_problem()");
    const users = [...dockerfile.matchAll(/^USER\s+(\S+)/gm)].map(m => m[1]);
    expect(users).toEqual(["10001:10001"]);
  });

  it("takes the token only at run time", () => {
    expect(dockerfile).not.toContain("PIPELINE_TOKEN");
  });
});

describe("the Worker's configuration", () => {
  const config = jsonc(read("wrangler.jsonc"));

  it("is the documented one", () => {
    expect(config.name).toBe("wikilean-intake");
    expect(config.triggers).toEqual({ crons: ["* * * * *"] });
    // Two instances: the validation pass's and the publish pass's, each its own container.
    expect(config.containers).toEqual([{ class_name: "IntakeValidator", image: "./Dockerfile", instance_type: "basic", max_instances: 2 }]);
    expect(config.durable_objects).toEqual({ bindings: [{ name: "VALIDATOR", class_name: "IntakeValidator" }] });
    expect(config.migrations).toEqual([{ tag: "v1", new_sqlite_classes: ["IntakeValidator"] }]);
    expect(config.observability).toEqual({ enabled: true });
    expect(config.compatibility_date).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it("holds the base URL, the account, the bucket and the interval as plain vars, and no secret", () => {
    expect(config.vars).toEqual({
      WIKILEAN_BASE_URL: "https://wikilean.jackmccarthy.org",
      WIKILEAN_ARTICLES_ACCOUNT_ID: "02e868c47ebe2b175a0609df94e857e6",
      WIKILEAN_ARTICLES_BUCKET: "wikilean-articles",
      WIKILEAN_AUTO_PUBLISH_MINUTES: "5",
      WIKILEAN_PUBLISH_MAX_REPLACED: "12",
    });
    // the replace limit's default is the same in the var, the Worker and the publisher
    expect(PUBLISH_MAX_REPLACED).toBe(config.vars.WIKILEAN_PUBLISH_MAX_REPLACED);
    expect(readRoot("scripts/articles/auto_publish.py")).toContain(
      `DEFAULT_MAX_REPLACED = ${config.vars.WIKILEAN_PUBLISH_MAX_REPLACED}\n`);
    // A var named like a secret would replace that secret on the next deploy (Cloudflare,
    // "Move a value between a variable and a secret"): the switch above all, which must
    // survive every Workers Builds redeploy from main.
    for (const secret of ["PIPELINE_TOKEN", "WIKILEAN_AUTO_PUBLISH", "WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID",
      "WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY"]) {
      expect(Object.keys(config.vars)).not.toContain(secret);
      expect(read("wrangler.jsonc")).not.toMatch(new RegExp(`"${secret}"\\s*:`));
    }
    expect(config.keep_vars).toBeUndefined();
  });

  it("is the account id the site's own wrangler.jsonc already names", () => {
    const site = /^\s*"account_id":\s*"([0-9a-f]{32})",?\s*$/m.exec(readRoot("wiki/wrangler.jsonc"));
    expect(site?.[1]).toBe(config.vars.WIKILEAN_ARTICLES_ACCOUNT_ID);
  });
});

describe("npm dependencies", () => {
  it("are pinned exactly and locked", () => {
    const pkg = JSON.parse(read("package.json"));
    const lock = JSON.parse(read("package-lock.json"));
    const all = { ...pkg.dependencies, ...pkg.devDependencies } as Record<string, string>;
    expect(all["@cloudflare/containers"]).toBeDefined();
    for (const [name, version] of Object.entries(all)) {
      expect(version, name).toMatch(/^\d+\.\d+\.\d+$/);
      expect(lock.packages[`node_modules/${name}`]?.version, name).toBe(version);
    }
  });
});

describe("the publish pass in the image", () => {
  const entrypoint = read("entrypoint.sh");

  it("is chosen by WIKILEAN_PASS, and an image without the publisher exits 78", () => {
    expect(entrypoint).toContain('if [ "${WIKILEAN_PASS:-}" = publish ]; then');
    expect(entrypoint).toContain("[ ! -f scripts/articles/auto_publish.py ]");
    expect(entrypoint).toMatch(/exit 78\n/);
    // No setting, and no secret, on the command line: the publisher reads its environment.
    expect(entrypoint).toContain("exec python -B -E -s scripts/articles/auto_publish.py pass\n");
  });

  it("leaves the validation pass's loop as it was", () => {
    const validation = entrypoint.slice(entrypoint.indexOf('if [ -z "${PIPELINE_TOKEN:-}" ]'));
    expect(validation).toContain("scripts/articles/intake_worker.py --once --base-url \"$WIKILEAN_BASE_URL\"");
    expect(validation).not.toContain("auto_publish");
  });

  it("takes no R2 credential or switch at build time", () => {
    for (const name of ["WIKILEAN_AUTO_PUBLISH", "WIKILEAN_ARTICLES_R2"]) expect(read("Dockerfile")).not.toContain(name);
  });
});
