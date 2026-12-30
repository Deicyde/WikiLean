// A fragment never reaches LitGraph's HTTP server. Even a missing node returns
// the explorer with status 200. Check its published card index on click only,
// using the same release selector, CRC32 shard and gzip handling as the explorer.
import { enc1, LITGRAPH_URL, litgraphLibraryToken } from "./litgraph.js";
import type { ArticlesArticle, ArticlesLocation } from "./articles.js";

const ROOT = LITGRAPH_URL + "data/release/";
const TABLE = Uint32Array.from({ length: 256 }, (_, i) => {
  let c = i;
  for (let bit = 0; bit < 8; bit++) c = (c >>> 1) ^ (c & 1 ? 0xedb88320 : 0);
  return c;
});

function shard(id: string, bits: number): string {
  let crc = 0xffffffff;
  for (const byte of new TextEncoder().encode(id)) crc = TABLE[(crc ^ byte) & 0xff] ^ (crc >>> 8);
  return ((~crc) & ((1 << bits) - 1)).toString(16).padStart(Math.ceil(bits / 4), "0");
}

async function bytes(stream: ReadableStream<Uint8Array>, limit: number): Promise<Uint8Array<ArrayBuffer>> {
  const reader = stream.getReader();
  const parts: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > limit) {
      await reader.cancel();
      throw new Error("LitGraph response too large");
    }
    parts.push(value);
  }
  const out = new Uint8Array(size);
  let offset = 0;
  for (const part of parts) { out.set(part, offset); offset += part.byteLength; }
  return out;
}

async function read(path: string, limit: number, signal: AbortSignal): Promise<Record<string, unknown>> {
  const res = await fetch(ROOT + path, { redirect: "manual", signal });
  if (!res.ok || !res.body) throw new Error("LitGraph unavailable");
  let data = await bytes(res.body, limit);
  if (data[0] === 0x1f && data[1] === 0x8b) {
    const unzipped = new Response(data).body!.pipeThrough(new DecompressionStream("gzip"));
    data = await bytes(unzipped, limit);
  }
  return JSON.parse(new TextDecoder().decode(data));
}

// Only local article data supplies a title, repository and declaration. Neither
// a client URL nor the foreign manifest can choose a host, path or redirect.
export async function litgraphDestination(
  article: Pick<ArticlesArticle, "pageid" | "title">,
  loc?: Pick<ArticlesLocation, "repo" | "declaration">,
): Promise<string> {
  const token = loc && litgraphLibraryToken(loc.repo);
  const title = String(article.title || "").trim();
  const candidates = loc && token
    ? [`decl:${token}:${loc.declaration}`, `lib:${token}`]
    : [`page:enwiki:${article.pageid}`, `page:enwiki-title:${title.replace(/ /g, "_")}`];
  // One deadline for the selector, manifest and at most two small node shards.
  try {
    const signal = AbortSignal.timeout(3500);
    const { release } = await read("current.json", 4096, signal);
    if (typeof release !== "string" || !/^[a-f0-9]{16}$/.test(release)) throw new Error("Unknown release");
    const manifest = await read(`${release}/manifest.json`, 512 * 1024, signal);
    const bits = (manifest.bits as { n?: number } | null)?.n;
    if (manifest.id !== release || manifest.format !== 1 || !bits || !Number.isInteger(bits) || bits < 1 || bits > 20) {
      throw new Error("Unknown node index");
    }
    for (const id of candidates) {
      const cards = await read(`${release}/n/${shard(id, bits)}.json.gz`, 2 * 1024 * 1024, signal);
      const card = cards[id] as { id?: string; kind?: string } | null;
      if (card?.id === id && card.kind === id.split(":")[0]) return LITGRAPH_URL + "#/n/" + enc1(id);
    }
  } catch {
    // The graph may be between releases. Don't invent a node for a missing card.
  }
  try {
    return LITGRAPH_URL + "#/s?q=" + enc1(loc?.declaration || title);
  } catch {
    return LITGRAPH_URL;
  }
}
