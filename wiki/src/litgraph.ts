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

// A node's href, or null when its id cannot be encoded (encodeURIComponent throws
// URIError on a lone UTF-16 surrogate, and a link is not worth a failed page).
function nodeHref(id: string): string | null {
  try {
    return `${LITGRAPH_URL}#/n/${enc1(id)}`;
  } catch {
    return null;
  }
}

// LitGraph's own name for a library, by repository: LitGraph's library registry
// (libraries.json and libraries.d), 9 Dec 2026. Keys are the repository URL
// lowercased with any trailing "/" and ".git" removed (libraries.ts repoKey);
// values are the registry's token in the registry's case.
const LIBRARY_TOKENS = new Map<string, string>([
  ["https://github.com/alexkontorovich/primenumbertheoremand", "PrimeNumberTheoremAnd"],
  ["https://github.com/anthropics/fermats-last-theorem", "gh:anthropics/fermats-last-theorem"],
  ["https://github.com/axiommath/cfsg", "gh:AxiomMath/CFSG"],
  ["https://github.com/axiommath/stacks", "gh:AxiomMath/Stacks"],
  ["https://github.com/calr3/ternary-goldbach", "TernaryGoldbach"],
  ["https://github.com/cameronfreer/exchangeability", "gh:cameronfreer/exchangeability"],
  ["https://github.com/cslib-community/cslib-frontier", "gh:cslib-community/cslib-frontier"],
  ["https://github.com/deicyde/ternary-goldbach-companion", "TGCompanion"],
  ["https://github.com/facebookresearch/atlas-lean", "Atlas"],
  ["https://github.com/formalfrontier/adic-modules", "gh:FormalFrontier/adic-modules"],
  ["https://github.com/formalfrontier/algebraic-direct-limits", "gh:FormalFrontier/algebraic-direct-limits"],
  ["https://github.com/formalfrontier/algebraic-groups", "gh:FormalFrontier/algebraic-groups"],
  ["https://github.com/formalfrontier/coherent-modules", "gh:FormalFrontier/coherent-modules"],
  ["https://github.com/formalfrontier/complex-analysis", "gh:FormalFrontier/complex-analysis"],
  ["https://github.com/formalfrontier/continuous-group-cohomology", "gh:FormalFrontier/continuous-group-cohomology"],
  ["https://github.com/formalfrontier/dedekind-ideal-arithmetic", "gh:FormalFrontier/dedekind-ideal-arithmetic"],
  ["https://github.com/formalfrontier/finite-etale-algebras", "gh:FormalFrontier/finite-etale-algebras"],
  ["https://github.com/formalfrontier/finite-group-tate-cohomology", "gh:FormalFrontier/finite-group-tate-cohomology"],
  ["https://github.com/formalfrontier/formal-power-series", "gh:FormalFrontier/formal-power-series"],
  ["https://github.com/formalfrontier/fundamental-groupoids", "gh:FormalFrontier/fundamental-groupoids"],
  ["https://github.com/formalfrontier/general-linear-groups", "gh:FormalFrontier/general-linear-groups"],
  ["https://github.com/formalfrontier/graded-rings", "gh:FormalFrontier/graded-rings"],
  ["https://github.com/formalfrontier/group-rings", "gh:FormalFrontier/group-rings"],
  ["https://github.com/formalfrontier/group-theory", "gh:FormalFrontier/group-theory"],
  ["https://github.com/formalfrontier/homological-algebra", "gh:FormalFrontier/homological-algebra"],
  ["https://github.com/formalfrontier/ideal-completion", "gh:FormalFrontier/ideal-completion"],
  ["https://github.com/formalfrontier/integral-closure", "gh:FormalFrontier/integral-closure"],
  ["https://github.com/formalfrontier/iwasawa-modules", "gh:FormalFrontier/iwasawa-modules"],
  ["https://github.com/formalfrontier/metrization", "gh:FormalFrontier/metrization"],
  ["https://github.com/formalfrontier/minimal-primes", "gh:FormalFrontier/minimal-primes"],
  ["https://github.com/formalfrontier/morphism-properties", "gh:FormalFrontier/morphism-properties"],
  ["https://github.com/formalfrontier/multivariate-polynomials", "gh:FormalFrontier/multivariate-polynomials"],
  ["https://github.com/formalfrontier/norm-forms", "gh:FormalFrontier/norm-forms"],
  ["https://github.com/formalfrontier/polynomial-root-stability", "gh:FormalFrontier/polynomial-root-stability"],
  ["https://github.com/formalfrontier/profinite-groups", "gh:FormalFrontier/profinite-groups"],
  ["https://github.com/formalfrontier/projective-modules", "gh:FormalFrontier/projective-modules"],
  ["https://github.com/formalfrontier/projective-space", "gh:FormalFrontier/projective-space"],
  ["https://github.com/formalfrontier/quadratic-algebras", "gh:FormalFrontier/quadratic-algebras"],
  ["https://github.com/formalfrontier/restricted-product-duality", "gh:FormalFrontier/restricted-product-duality"],
  ["https://github.com/formalfrontier/ringed-spaces", "gh:FormalFrontier/ringed-spaces"],
  ["https://github.com/formalfrontier/scheme-properties", "gh:FormalFrontier/scheme-properties"],
  ["https://github.com/formalfrontier/sequence-growth", "gh:FormalFrontier/sequence-growth"],
  ["https://github.com/formalfrontier/sheaf-cohomology", "gh:FormalFrontier/sheaf-cohomology"],
  ["https://github.com/formalfrontier/simplicial-objects", "gh:FormalFrontier/simplicial-objects"],
  ["https://github.com/formalfrontier/simplicial-rings", "gh:FormalFrontier/simplicial-rings"],
  ["https://github.com/formalfrontier/smooth-regularity", "gh:FormalFrontier/smooth-regularity"],
  ["https://github.com/formalfrontier/spectral-stone-duality", "gh:FormalFrontier/spectral-stone-duality"],
  ["https://github.com/formalfrontier/sphere-topology", "gh:FormalFrontier/sphere-topology"],
  ["https://github.com/formalfrontier/stable-range", "gh:FormalFrontier/stable-range"],
  ["https://github.com/formalfrontier/supernatural-numbers", "gh:FormalFrontier/supernatural-numbers"],
  ["https://github.com/formalfrontier/toric-ideals", "gh:FormalFrontier/toric-ideals"],
  ["https://github.com/formalfrontier/valuation-integers", "gh:FormalFrontier/valuation-integers"],
  ["https://github.com/formalfrontier/vector-bundles", "gh:FormalFrontier/vector-bundles"],
  ["https://github.com/formalizedformallogic/foundation", "gh:FormalizedFormalLogic/Foundation"],
  ["https://github.com/fpvandoorn/carleson", "gh:fpvandoorn/carleson"],
  ["https://github.com/google-deepmind/formal-conjectures", "FormalConjectures"],
  ["https://github.com/google-deepmind/formal-papers", "PaperLib"],
  ["https://github.com/google-deepmind/formal-papers-1500s", "gh:google-deepmind/formal-papers-1500s"],
  ["https://github.com/google-deepmind/formal-papers-1600s", "gh:google-deepmind/formal-papers-1600s"],
  ["https://github.com/google-deepmind/formal-papers-1700s", "gh:google-deepmind/formal-papers-1700s"],
  ["https://github.com/google-deepmind/formal-papers-1800s", "gh:google-deepmind/formal-papers-1800s"],
  ["https://github.com/google-deepmind/formal-papers-1900s", "gh:google-deepmind/formal-papers-1900s"],
  ["https://github.com/google-deepmind/formal-papers-1910s", "gh:google-deepmind/formal-papers-1910s"],
  ["https://github.com/google-deepmind/formal-papers-1920s", "gh:google-deepmind/formal-papers-1920s"],
  ["https://github.com/google-deepmind/formal-papers-1930s", "gh:google-deepmind/formal-papers-1930s"],
  ["https://github.com/google-deepmind/formal-papers-1940s", "gh:google-deepmind/formal-papers-1940s"],
  ["https://github.com/google-deepmind/formal-papers-1950s", "gh:google-deepmind/formal-papers-1950s"],
  ["https://github.com/google-deepmind/formal-papers-1960s", "gh:google-deepmind/formal-papers-1960s"],
  ["https://github.com/google-deepmind/formal-papers-1970s", "gh:google-deepmind/formal-papers-1970s"],
  ["https://github.com/google-deepmind/formal-papers-1980s", "gh:google-deepmind/formal-papers-1980s"],
  ["https://github.com/google-deepmind/formal-papers-1990s", "gh:google-deepmind/formal-papers-1990s"],
  ["https://github.com/google-deepmind/formal-papers-2000", "gh:google-deepmind/formal-papers-2000"],
  ["https://github.com/google-deepmind/formal-papers-2001", "gh:google-deepmind/formal-papers-2001"],
  ["https://github.com/google-deepmind/formal-papers-2002", "gh:google-deepmind/formal-papers-2002"],
  ["https://github.com/google-deepmind/formal-papers-2003", "gh:google-deepmind/formal-papers-2003"],
  ["https://github.com/google-deepmind/formal-papers-2004", "gh:google-deepmind/formal-papers-2004"],
  ["https://github.com/google-deepmind/formal-papers-2005", "gh:google-deepmind/formal-papers-2005"],
  ["https://github.com/google-deepmind/formal-papers-2006", "gh:google-deepmind/formal-papers-2006"],
  ["https://github.com/google-deepmind/formal-papers-2007", "gh:google-deepmind/formal-papers-2007"],
  ["https://github.com/google-deepmind/formal-papers-2008", "gh:google-deepmind/formal-papers-2008"],
  ["https://github.com/google-deepmind/formal-papers-2009", "gh:google-deepmind/formal-papers-2009"],
  ["https://github.com/google-deepmind/formal-papers-2010", "gh:google-deepmind/formal-papers-2010"],
  ["https://github.com/google-deepmind/formal-papers-2011", "gh:google-deepmind/formal-papers-2011"],
  ["https://github.com/google-deepmind/formal-papers-2012", "gh:google-deepmind/formal-papers-2012"],
  ["https://github.com/google-deepmind/formal-papers-2013", "gh:google-deepmind/formal-papers-2013"],
  ["https://github.com/google-deepmind/formal-papers-2014", "gh:google-deepmind/formal-papers-2014"],
  ["https://github.com/google-deepmind/formal-papers-2015", "gh:google-deepmind/formal-papers-2015"],
  ["https://github.com/google-deepmind/formal-papers-2016", "gh:google-deepmind/formal-papers-2016"],
  ["https://github.com/google-deepmind/formal-papers-2017", "gh:google-deepmind/formal-papers-2017"],
  ["https://github.com/google-deepmind/formal-papers-2018", "gh:google-deepmind/formal-papers-2018"],
  ["https://github.com/google-deepmind/formal-papers-2019", "gh:google-deepmind/formal-papers-2019"],
  ["https://github.com/google-deepmind/formal-papers-2020", "gh:google-deepmind/formal-papers-2020"],
  ["https://github.com/google-deepmind/formal-papers-2021", "gh:google-deepmind/formal-papers-2021"],
  ["https://github.com/google-deepmind/formal-papers-2022", "gh:google-deepmind/formal-papers-2022"],
  ["https://github.com/google-deepmind/formal-papers-2023", "gh:google-deepmind/formal-papers-2023"],
  ["https://github.com/google-deepmind/formal-papers-2024", "gh:google-deepmind/formal-papers-2024"],
  ["https://github.com/google-deepmind/formal-papers-2025", "gh:google-deepmind/formal-papers-2025"],
  ["https://github.com/google-deepmind/formal-papers-2026", "gh:google-deepmind/formal-papers-2026"],
  ["https://github.com/google-deepmind/formal-papers-pre1500", "gh:google-deepmind/formal-papers-pre1500"],
  ["https://github.com/imperialcollegelondon/flt", "gh:ImperialCollegeLondon/FLT"],
  ["https://github.com/jcreedcmu/noperthedron", "gh:jcreedcmu/Noperthedron"],
  ["https://github.com/kbuzzard/classfieldtheory", "gh:kbuzzard/ClassFieldTheory"],
  ["https://github.com/lean-dojo/blowupzoo", "BlowupZoo"],
  ["https://github.com/lean-dojo/pdeatlas", "PDEAtlas"],
  ["https://github.com/leanmachinelearning/lmlexplore", "LMLExplore"],
  ["https://github.com/leanpool/lean-pool", "gh:LeanPool/lean-pool"],
  ["https://github.com/leanprover-community/aesop", "Aesop"],
  ["https://github.com/leanprover-community/batteries", "Batteries"],
  ["https://github.com/leanprover-community/con-nf", "gh:leanprover-community/con-nf"],
  ["https://github.com/leanprover-community/mathlib4", "Mathlib"],
  ["https://github.com/leanprover-community/physlib", "gh:leanprover-community/physlib"],
  ["https://github.com/leanprover-community/riemann-hypothesis", "RiemannHypothesis"],
  ["https://github.com/leanprover-community/sphere-eversion", "gh:leanprover-community/sphere-eversion"],
  ["https://github.com/leanprover/cslib", "gh:leanprover/cslib"],
  ["https://github.com/leanprover/lean4", "Init"],
  ["https://github.com/math-inc/sphere-packing-lean", "gh:math-inc/Sphere-Packing-Lean"],
  ["https://github.com/math-inc/strongpnt", "gh:math-inc/strongpnt"],
  ["https://github.com/mcoiculescu/eulerblowuppublic", "TorusEuler"],
  ["https://github.com/mo271/formalbook", "gh:mo271/FormalBook"],
  ["https://github.com/onderjan/blazing-smtlib", "BSmtLibSpec"],
  ["https://github.com/openai/math", "gh:openai/math"],
  ["https://github.com/remydegenne/bandit-rate", "BanditRate"],
  ["https://github.com/remydegenne/brownian-motion", "gh:RemyDegenne/brownian-motion"],
  ["https://github.com/remydegenne/chase2026tight", "Chase2026Tight"],
  ["https://github.com/remydegenne/degenne2023existence", "Degenne2023Existence"],
  ["https://github.com/remydegenne/essakine2026tight", "Essakine2026Tight"],
  ["https://github.com/remydegenne/garivier2016optimal", "Garivier2016Optimal"],
  ["https://github.com/remydegenne/grunwald2024safe", "Grunwald2024Safe"],
  ["https://github.com/remydegenne/ito2026adversarial", "Ito2026Adversarial"],
  ["https://github.com/remydegenne/larsson2025numeraire", "Larsson2025Numeraire"],
  ["https://github.com/remydegenne/maiti2026power", "Maiti2026Power"],
  ["https://github.com/remydegenne/maynardzhang2026complexity", "MaynardZhang2026Complexity"],
  ["https://github.com/remydegenne/ramdas2026complete", "Ramdas2026Complete"],
  ["https://github.com/remydegenne/schlisselberg2026hidden", "Schlisselberg2026Hidden"],
  ["https://github.com/remydegenne/testing-lower-bounds", "gh:RemyDegenne/testing-lower-bounds"],
  ["https://github.com/remydegenne/vovk2021evalues", "Vovk2021EValues"],
  ["https://github.com/remydegenne/wang2022false", "Wang2022False"],
  ["https://github.com/remydegenne/wang2026almost", "Wang2026Almost"],
  ["https://github.com/remydegenne/yagouti2026response", "AlphaRAR"],
  ["https://github.com/riccardobrasca/kummercriterion", "gh:riccardobrasca/KummerCriterion"],
  ["https://github.com/rkirov/linear-algebra-done-right-lean", "LinearAlgebraDoneRightLean"],
  ["https://github.com/taucetiproject/tauceti", "TauCeti"],
  ["https://github.com/teorth/analysis", "gh:teorth/analysis"],
  ["https://github.com/teorth/equational_theories", "gh:teorth/equational_theories"],
  ["https://github.com/teorth/pfr", "gh:teorth/pfr"],
  ["https://github.com/thefundamentaltheor3m/sphere-packing-lean", "gh:thefundamentaltheor3m/Sphere-Packing-Lean"],
  ["https://github.com/tristanbuckmaster/navier-stokes", "NavierStokesBlowup"],
  ["https://github.com/troyjlee/tcs-formalizations", "TCSFormalizations"],
  ["https://github.com/verified-zkevm/arklib", "gh:Verified-zkEVM/ArkLib"],
  ["https://github.com/verified-zkevm/comppoly", "gh:Verified-zkEVM/CompPoly"],
  ["https://github.com/vidick/mipre-formalization", "gh:vidick/MIPRE-formalization"],
  ["https://github.com/yaeldillies/apap", "gh:YaelDillies/apap"],
  ["https://github.com/yaeldillies/toric", "Toric"],
  ["https://github.com/yang-mills-group/openai-ym-20261028", "OpenAIYM"],
]);

const GITHUB_RE = /^https:\/\/github\.com\/([A-Za-z0-9_.-]{1,100})\/([A-Za-z0-9_.-]{1,100})$/;
const dotSegment = (part: string) => part === "." || part === "..";

// The library token of a repository: the registry above, else gh:<owner>/<repo>
// in lower case for any other github.com repository, else null.
export function litgraphLibraryToken(repo: string): string | null {
  const clean = String(repo ?? "").trim().replace(/\/+$/, "").replace(/\.git$/i, "");
  const registered = LIBRARY_TOKENS.get(clean.toLowerCase());
  if (registered) return registered;
  const match = GITHUB_RE.exec(clean);
  if (!match || dotSegment(match[1]) || dotSegment(match[2])) return null;
  return `gh:${match[1]}/${match[2]}`.toLowerCase();
}

// The article's node: its English Wikipedia page.
export function litgraphPageHref(pageid: number): string | null {
  return nodeHref(`page:enwiki:${pageid}`);
}

// A declaration's node, or null when its library has no token, it has no name or
// the name cannot be encoded.
export function litgraphDeclHref(repo: string, declaration: string): string | null {
  const token = litgraphLibraryToken(repo);
  const name = String(declaration ?? "");
  if (!token || !name.trim()) return null;
  return nodeHref(`decl:${token}:${name}`);
}

// The reader links to a lookup, not an unverified fragment. A missing location
// key must never turn a declaration link into the article's link.
export function litgraphReaderHref(pageid: number, location?: string): string | null {
  if (!Number.isSafeInteger(pageid) || pageid < 1 || pageid > 2 ** 31) return null;
  const base = `/articles/litgraph/${pageid}`;
  if (location === undefined) return base;
  return /^[0-9a-f]{64}$/.test(location) ? `${base}?location=${location}` : null;
}
