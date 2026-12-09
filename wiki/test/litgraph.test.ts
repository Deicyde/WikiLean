// Links into LitGraph (src/litgraph.ts): LitGraph's library registry, the lower-case
// gh:<owner>/<repo> fallback for any other GitHub repository, no link for any other host,
// and enc1, which keeps ":", "/" and "@" readable, writes a space as "+" and so keeps a
// literal "+" as %2B.

import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { enc1, LITGRAPH_URL, litgraphDeclHref, litgraphLibraryToken, litgraphPageHref } from "../src/litgraph.js";

const NODE = `${LITGRAPH_URL}#/n/`;

// The reader's repositories and their tokens in LitGraph's registry, 9 Dec 2026.
const READER_TOKENS: Record<string, string> = JSON.parse(
  readFileSync(new URL("./fixtures/litgraph-reader-tokens.json", import.meta.url), "utf8"),
);

describe("enc1", () => {
  it("is encodeURIComponent with :, /, @ restored and a space as +", () => {
    expect(enc1("decl:gh:owner/repo:a@b")).toBe("decl:gh:owner/repo:a@b");
    expect(enc1("a b")).toBe("a+b");
    expect(enc1("a+b")).toBe("a%2Bb");
    expect(enc1("x'.y")).toBe("x'.y");
    expect(enc1("α→β")).toBe("%CE%B1%E2%86%92%CE%B2");
    expect(enc1("#?&=")).toBe("%23%3F%26%3D");
  });
});

describe("the library token", () => {
  it("resolves each of the reader's 48 repositories to its registry token", () => {
    expect(Object.keys(READER_TOKENS)).toHaveLength(48);
    for (const [repo, token] of Object.entries(READER_TOKENS)) {
      expect(litgraphLibraryToken(repo), repo).toBe(token);
    }
  });

  it("names the Lean-style libraries of the registry", () => {
    expect(litgraphLibraryToken("https://github.com/leanprover-community/mathlib4")).toBe("Mathlib");
    expect(litgraphLibraryToken("https://github.com/leanprover/lean4")).toBe("Init");
    expect(litgraphLibraryToken("https://github.com/leanprover-community/batteries")).toBe("Batteries");
    expect(litgraphLibraryToken("https://github.com/TauCetiProject/TauCeti")).toBe("TauCeti");
    expect(litgraphLibraryToken("https://github.com/google-deepmind/formal-conjectures")).toBe("FormalConjectures");
    expect(litgraphLibraryToken("https://github.com/google-deepmind/formal-papers")).toBe("PaperLib");
    expect(litgraphLibraryToken("https://github.com/facebookresearch/atlas-lean")).toBe("Atlas");
    expect(litgraphLibraryToken("https://github.com/AlexKontorovich/PrimeNumberTheoremAnd")).toBe("PrimeNumberTheoremAnd");
    expect(litgraphLibraryToken("https://github.com/YaelDillies/Toric")).toBe("Toric");
    expect(litgraphLibraryToken("https://github.com/LeanMachineLearning/LMLExplore")).toBe("LMLExplore");
    expect(litgraphLibraryToken("https://github.com/leanprover-community/aesop/")).toBe("Aesop");
    expect(litgraphLibraryToken("https://github.com/leanprover-community/riemann-hypothesis.git")).toBe("RiemannHypothesis");
  });

  it("keeps the registry's case for a registered gh: library", () => {
    expect(litgraphLibraryToken("https://github.com/FormalFrontier/adic-modules")).toBe("gh:FormalFrontier/adic-modules");
    expect(litgraphLibraryToken("https://github.com/formalfrontier/adic-modules")).toBe("gh:FormalFrontier/adic-modules");
  });

  it("hits the registry whatever the URL's case, trailing slash or .git", () => {
    expect(litgraphLibraryToken("https://github.com/LeanProver-Community/Mathlib4.git/")).toBe("Mathlib");
    expect(litgraphLibraryToken("https://github.com/LEANPROVER-COMMUNITY/MATHLIB4/")).toBe("Mathlib");
    expect(litgraphLibraryToken(" https://github.com/FORMALFRONTIER/Adic-Modules.GIT ")).toBe("gh:FormalFrontier/adic-modules");
  });

  it("is gh:<owner>/<repo> in lower case for an unregistered GitHub repository", () => {
    expect(litgraphLibraryToken("https://github.com/FormalFrontier/WidgetTheory")).toBe("gh:formalfrontier/widgettheory");
    expect(litgraphLibraryToken("https://github.com/FormalFrontier/WidgetTheory.git")).toBe("gh:formalfrontier/widgettheory");
    expect(litgraphLibraryToken("https://github.com/someone/lib/")).toBe("gh:someone/lib");
  });

  it("is null for any other repository", () => {
    expect(litgraphLibraryToken("https://gitlab.com/someone/lib")).toBeNull();
    expect(litgraphLibraryToken("http://github.com/someone/lib")).toBeNull();
    expect(litgraphLibraryToken("https://github.com/someone")).toBeNull();
    expect(litgraphLibraryToken("https://github.com/someone/lib/tree/main")).toBeNull();
    expect(litgraphLibraryToken("https://github.com/../..")).toBeNull();
    expect(litgraphLibraryToken("")).toBeNull();
  });
});

describe("the links", () => {
  it("an article is its English Wikipedia page", () => {
    expect(litgraphPageHref(1001)).toBe(`${NODE}page:enwiki:1001`);
  });

  it("a declaration is decl:<token>:<its full name>", () => {
    expect(litgraphDeclHref("https://github.com/leanprover-community/mathlib4", "Nat.Prime.two_le"))
      .toBe(`${NODE}decl:Mathlib:Nat.Prime.two_le`);
    expect(litgraphDeclHref("https://github.com/leanprover/lean4", "Nat.add_comm"))
      .toBe(`${NODE}decl:Init:Nat.add_comm`);
    expect(litgraphDeclHref("https://github.com/FormalFrontier/adic-modules", "AdicModules.foo"))
      .toBe(`${NODE}decl:gh:FormalFrontier/adic-modules:AdicModules.foo`);
    // An unregistered repository's token is lower case; the declaration keeps its own case.
    expect(litgraphDeclHref("https://github.com/FormalFrontier/WidgetTheory", "WidgetTheory.spanning_gadget_exists"))
      .toBe(`${NODE}decl:gh:formalfrontier/widgettheory:WidgetTheory.spanning_gadget_exists`);
    expect(litgraphDeclHref("https://gitlab.com/someone/lib", "Foo.bar")).toBeNull();
    expect(litgraphDeclHref("https://github.com/leanprover-community/mathlib4", "")).toBeNull();
  });

  it("encodes +, keeps ' and ., and percent-encodes Unicode", () => {
    const mathlib = "https://github.com/leanprover-community/mathlib4";
    expect(litgraphDeclHref(mathlib, "«term_+_»")).toBe(`${NODE}decl:Mathlib:%C2%ABterm_%2B_%C2%BB`);
    expect(litgraphDeclHref(mathlib, "Nat.le_of_lt_succ'")).toBe(`${NODE}decl:Mathlib:Nat.le_of_lt_succ'`);
    expect(litgraphDeclHref(mathlib, "Real.π_gt_three")).toBe(`${NODE}decl:Mathlib:Real.%CF%80_gt_three`);
    expect(litgraphDeclHref(mathlib, "MeasureTheory.Measure.ae")).toBe(`${NODE}decl:Mathlib:MeasureTheory.Measure.ae`);
  });

  it("is null, never a throw, for a name encodeURIComponent cannot encode", () => {
    const mathlib = "https://github.com/leanprover-community/mathlib4";
    expect(() => enc1("Foo.\uD800")).toThrow(URIError);
    expect(litgraphDeclHref(mathlib, "Foo.\uD800bar")).toBeNull();
    expect(litgraphDeclHref(mathlib, "Foo.\uDC00")).toBeNull();
    // A well-formed pair is fine.
    expect(litgraphDeclHref(mathlib, "Foo.\uD835\uDD38")).toBe(`${NODE}decl:Mathlib:Foo.%F0%9D%94%B8`);
  });
});
