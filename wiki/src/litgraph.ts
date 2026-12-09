// Links into LitGraph (https://litgraph.jackmccarthy.org/), the separate site that
// joins WikiLean's links with papers, Lean libraries, reference databases and
// Wikidata in one graph. Since the maintainer's decision of 2026-12-09 it is the
// graph view WikiLean points at: the site nav, the home and About pages, and the
// formalization reader's article and declaration links (docs/ROADMAP.md).
//
// A LitGraph node is addressed in the URL fragment, #/n/<node id>. Node ids are
// encoded by enc1: encodeURIComponent with ":", "/" and "@" left readable and a
// space written "+", the way LitGraph decodes it (so a literal "+" stays %2B).

export const LITGRAPH_URL = "https://litgraph.jackmccarthy.org/";

export function enc1(s: string): string {
  return encodeURIComponent(s)
    .replace(/%3A/g, ":")
    .replace(/%2F/g, "/")
    .replace(/%40/g, "@")
    .replace(/%20/g, "+");
}

const nodeHref = (id: string) => `${LITGRAPH_URL}#/n/${enc1(id)}`;

// LitGraph's own name for a library, by repository. Keys are the repository URL
// lowercased with any trailing "/" and ".git" removed (libraries.ts repoKey).
const LIBRARY_TOKENS = new Map<string, string>([
  ["https://github.com/alexkontorovich/primenumbertheoremand", "PrimeNumberTheoremAnd"],
  ["https://github.com/facebookresearch/atlas-lean", "Atlas"],
  ["https://github.com/google-deepmind/formal-conjectures", "FormalConjectures"],
  ["https://github.com/google-deepmind/formal-papers", "PaperLib"],
  ["https://github.com/leanmachinelearning/lmlexplore", "LMLExplore"],
  ["https://github.com/leanprover-community/aesop", "Aesop"],
  ["https://github.com/leanprover-community/batteries", "Batteries"],
  ["https://github.com/leanprover-community/mathlib4", "Mathlib"],
  ["https://github.com/leanprover-community/riemann-hypothesis", "RiemannHypothesis"],
  ["https://github.com/leanprover/lean4", "Init"],
  ["https://github.com/taucetiproject/tauceti", "TauCeti"],
  ["https://github.com/yaeldillies/toric", "Toric"],
]);

const GITHUB_RE = /^https:\/\/github\.com\/([A-Za-z0-9_.-]{1,100})\/([A-Za-z0-9_.-]{1,100})$/;
const dotSegment = (part: string) => part === "." || part === "..";

// The library token of a repository: the table above, else gh:<owner>/<repo> for
// any other github.com repository (in the repository URL's own case), else null.
export function litgraphLibraryToken(repo: string): string | null {
  const clean = String(repo ?? "").trim().replace(/\/+$/, "").replace(/\.git$/i, "");
  const seeded = LIBRARY_TOKENS.get(clean.toLowerCase());
  if (seeded) return seeded;
  const match = GITHUB_RE.exec(clean);
  if (!match || dotSegment(match[1]) || dotSegment(match[2])) return null;
  return `gh:${match[1]}/${match[2]}`;
}

// The article's node: its English Wikipedia page.
export function litgraphPageHref(pageid: number): string {
  return nodeHref(`page:enwiki:${pageid}`);
}

// A declaration's node, or null when its library has no token or it has no name.
export function litgraphDeclHref(repo: string, declaration: string): string | null {
  const token = litgraphLibraryToken(repo);
  const name = String(declaration ?? "");
  if (!token || !name.trim()) return null;
  return nodeHref(`decl:${token}:${name}`);
}
