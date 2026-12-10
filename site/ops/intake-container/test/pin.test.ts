// What the image and the Worker are pinned to, held against the rest of the repository:
// the validator commit and its requirements match the Actions workflow's, every base
// image is pinned by digest, every npm dependency exactly, and the config is the one
// the README documents.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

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
    expect(config.containers).toEqual([{ class_name: "IntakeValidator", image: "./Dockerfile", instance_type: "basic", max_instances: 1 }]);
    expect(config.durable_objects).toEqual({ bindings: [{ name: "VALIDATOR", class_name: "IntakeValidator" }] });
    expect(config.migrations).toEqual([{ tag: "v1", new_sqlite_classes: ["IntakeValidator"] }]);
    expect(config.observability).toEqual({ enabled: true });
    expect(config.compatibility_date).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it("holds the base URL as a plain var and no secret", () => {
    expect(config.vars).toEqual({ WIKILEAN_BASE_URL: "https://wikilean.jackmccarthy.org" });
    expect(read("wrangler.jsonc")).not.toMatch(/PIPELINE_TOKEN\s*["=:]/);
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
