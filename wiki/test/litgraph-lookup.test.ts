import { gzipSync } from "node:zlib";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LITGRAPH_URL, litgraphReaderHref } from "../src/litgraph.js";
import { litgraphDestination } from "../src/litgraph-lookup.js";
import { blockNetwork, get, setup } from "./helpers/harness.js";
import { bindArticles, fixtureArticle, MATHLIB_REPO, WIDGET_PAGEID } from "./helpers/articles.js";

blockNetwork();
afterEach(() => vi.unstubAllGlobals());

const release = "86a562d519eb0153";
const root = LITGRAPH_URL + "data/release/";
const index = root + release + "/n/";
const page = { pageid: 612, title: "Arithmetic mean" };
const location = fixtureArticle().passages[0].locations[0];
const lookup = "/articles/litgraph/" + WIDGET_PAGEID;
const node = LITGRAPH_URL + "#/n/";

function mockGraph(...shards: Array<Response | string>) {
  const fetcher = vi.fn(async (url: string, _options: RequestInit) => {
    if (url === root + "current.json") return Response.json({ release });
    if (url === root + release + "/manifest.json") return Response.json({ id: release, format: 1, bits: { n: 13 } });
    const id = shards.shift();
    if (typeof id !== "string") return id ?? new Response(null, { status: 404 });
    const cards = id ? { [id]: { id, kind: id.split(":")[0] } } : {};
    return new Response(new Uint8Array(gzipSync(JSON.stringify(cards))));
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

describe("LitGraph lookup", () => {
  it("uses the explorer's CRC32 shards, with an exact page preferred over its title", async () => {
    const request = mockGraph("page:enwiki:51955");
    expect(await litgraphDestination({ pageid: 51955, title: "Distribution (mathematical analysis)" }))
      .toBe(node + "page:enwiki:51955");
    expect(request.mock.calls.map(([url]) => url)).toEqual([
      root + "current.json", root + release + "/manifest.json", index + "0dfc.json.gz",
    ]);
  });

  it("resolves the title graph if the page ID is absent and accepts already decompressed shards", async () => {
    const title = "page:enwiki-title:Arithmetic_mean";
    const request = mockGraph("", Response.json({ [title]: { id: title, kind: "page" } }));
    expect(await litgraphDestination(page)).toBe(node + title);
    expect(request.mock.calls.slice(2).map(([url]) => url)).toEqual([index + "1a5f.json.gz", index + "0cae.json.gz"]);
  });

  it("uses a verified library when the declaration has no graph", async () => {
    const request = mockGraph("", "lib:Mathlib");
    expect(await litgraphDestination(page, { repo: MATHLIB_REPO, declaration: "AddCircle.coe_add_period" }))
      .toBe(node + "lib:Mathlib");
    expect(request.mock.calls.slice(2).map(([url]) => url)).toEqual([index + "1f3b.json.gz", index + "0f45.json.gz"]);
  });

  it("never constructs an unverified node and encodes search terms as a single parameter", async () => {
    const request = mockGraph(Response.json({ "page:enwiki:612": { id: "page:enwiki:90", kind: "page" } }), "");
    expect(await litgraphDestination({ ...page, title: "A + B & C#π" })).toBe(LITGRAPH_URL + "#/s?q=A+%2B+B+%26+C%23%CF%80");
    expect(request).toHaveBeenCalledTimes(4);
    const signal = request.mock.calls[0][1].signal;
    expect(signal).toBeInstanceOf(AbortSignal);
    for (const [, options] of request.mock.calls) {
      expect(options.signal).toBe(signal);
      expect(options.redirect).toBe("manual");
    }
  });

  it("uses search on bad, unreachable or oversized indexes and never follows a foreign release path", async () => {
    const fallback = LITGRAPH_URL + "#/s?q=Arithmetic+mean";
    const request = mockGraph();
    request.mockResolvedValueOnce(Response.json({ release: "../../other" }))
      .mockResolvedValueOnce(Response.redirect("https://example.org/"))
      .mockRejectedValueOnce(new Error("timeout"))
      .mockResolvedValueOnce(new Response(new Uint8Array(gzipSync(JSON.stringify({ release, s: " ".repeat(5000) })))))
      .mockResolvedValueOnce(new Response(JSON.stringify({ release, s: " ".repeat(5000) })));
    for (let i = 0; i < 5; ++i) expect(await litgraphDestination(page)).toBe(fallback);
    expect(request.mock.calls.map(([url]) => url)).toEqual(Array(5).fill(root + "current.json"));
  });

  it("links by a published location key and ignores client-supplied destinations", async () => {
    const h = setup();
    bindArticles(h.env);
    const declaration = "decl:Mathlib:Widget.exists_spanning_gadget";
    const request = mockGraph(declaration);
    const path = litgraphReaderHref(WIDGET_PAGEID, location.location_key);
    expect(path).toBe(lookup + "?location=" + location.location_key);
    const res = await get(h.env, path + "&url=https://example.org/&declaration=x&title=y");
    expect(res.status).toBe(302);
    expect(res.headers.get("location")).toBe(node + declaration);
    expect(res.headers.get("cache-control")).toBe("no-store");
    expect(request).toHaveBeenCalledTimes(3);
    for (const [url] of request.mock.calls) expect(url.startsWith(root)).toBe(true);
  });

  it("never probes on page views, unknown pages, invalid locations or a spent article read budget", async () => {
    const h = setup();
    bindArticles(h.env);
    const request = mockGraph();
    expect(litgraphReaderHref(0)).toBeNull();
    expect(litgraphReaderHref(WIDGET_PAGEID, "missing")).toBeNull();
    expect((await get(h.env, "/articles/" + WIDGET_PAGEID)).status).toBe(200);
    for (const path of ["/articles/litgraph/9999999", "/articles/litgraph/foo", lookup + "?location=",
      lookup + "?location=https://example.org/", lookup + "?location=" + "f".repeat(64)]) {
      expect((await get(h.env, path)).status, path).toBe(404);
    }
    const limit = vi.fn(async () => ({ success: false }));
    Object.assign(h.env, { MCP_LIMITER: { limit } });
    expect((await get(h.env, lookup, { ip: "192.0.2.1" })).status).toBe(429);
    expect(limit).toHaveBeenCalledWith({ key: "articles-read:192.0.2.1" });
    expect(request).not.toHaveBeenCalled();
  });
});
