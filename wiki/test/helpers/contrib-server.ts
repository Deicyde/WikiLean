// Loopback-only fixture for a whole contributor round: the claims API, intake and the
// receipts, the real Worker over the real migrations. scripts/pipeline/contribute/
// test_extract_loopback.py drives it (an extraction package claimed, cut, sealed, sent and
// accepted), and so does the one real round on a maintainer's machine.
//
//   WIKILEAN_CONTRIB_DIR      a directory standing in for the bucket wikilean-contrib:
//                             packages/v1/<sha>.json is read from it as the Worker reads R2
//   WIKILEAN_BUNDLE_MANIFEST  an index bundle's MANIFEST.json, registered live, so a
//                             package naming it (and its universe) can be published
//   WIKILEAN_PORT             the port (default: any free one)
//
// The claims lever is open and u-human has accepted CC0. No production credentials, no
// external fetch (every fetch throws), no model call: the round's model calls are the
// driver's, outside this process.
import { createHash } from "node:crypto";
import { existsSync, readFileSync, statSync } from "node:fs";
import { resolve } from "node:path";
import { serve } from "@hono/node-server";
import { app } from "../../src/index.js";
import { CC0_AGREEMENT_VERSION } from "../../src/articles-overlay.js";
import { setup } from "./fixture.js";

const dir = process.env.WIKILEAN_CONTRIB_DIR;
const manifestPath = process.env.WIKILEAN_BUNDLE_MANIFEST;
if (!dir || !manifestPath) throw new Error("set WIKILEAN_CONTRIB_DIR and WIKILEAN_BUNDLE_MANIFEST");
const harness = setup();
harness.db.prepare("INSERT INTO user_agreements (user_id,cc0_version,accepted_at) VALUES (?,?,?)")
  .run("u-human", CC0_AGREEMENT_VERSION, Date.now());
harness.db.prepare("UPDATE site_settings SET value='open' WHERE key='claims'").run();

const raw = readFileSync(manifestPath);
const manifest = JSON.parse(raw.toString("utf8")) as {
  bundle?: string; universe: { universe_sha256: string }; index?: { path?: string; sha256?: string };
};
harness.db.prepare(
  "INSERT INTO index_bundles (manifest_sha256,bundle,universe_sha256,index_path,index_sha256,manifest_bytes,bytes," +
  "files_json,restricted_json,state,registered_at) VALUES (?,?,?,?,?,?,?,?,?,'live',?)",
).run(createHash("sha256").update(raw).digest("hex"), manifest.bundle ?? "loopback/v1", manifest.universe.universe_sha256,
  manifest.index?.path ?? "index/decl-index.jsonl", manifest.index?.sha256 ?? "0".repeat(64), raw.length, raw.length,
  "{}", "[]", Date.now());

// The bucket: read-only, as the Worker's binding is; the driver writes the directory.
function object(key: string) {
  const path = resolve(dir!, key);
  if (!path.startsWith(resolve(dir!) + "/") || !existsSync(path)) return null;
  return { key, size: statSync(path).size, path };
}
(harness.env as unknown as { CONTRIB: unknown }).CONTRIB = {
  async head(key: string) {
    const found = object(key);
    return found ? { key, size: found.size } : null;
  },
  async get(key: string) {
    const found = object(key);
    return found ? { key, size: found.size, body: new Blob([readFileSync(found.path)]).stream() } : null;
  },
};

globalThis.fetch = async () => { throw new Error("unexpected external request in the contributor fixture"); };
const port = Number.parseInt(process.env.WIKILEAN_PORT ?? "0", 10);
const server = serve({ hostname: "127.0.0.1", port, fetch: request => app.fetch(request, harness.env) }, info => {
  console.log(JSON.stringify({ origin: `http://127.0.0.1:${info.port}` }));
});
process.on("SIGTERM", () => server.close(() => process.exit(0)));
