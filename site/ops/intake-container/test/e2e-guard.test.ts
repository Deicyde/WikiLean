import { describe, expect, it } from "vitest";
import { requireLoopbackBase } from "../e2e/guard.js";

describe("the end-to-end test's base URL", () => {
  it("is required", () => {
    expect(() => requireLoopbackBase(undefined)).toThrow(/needs --base-url/);
    expect(() => requireLoopbackBase("")).toThrow(/needs --base-url/);
  });

  it("is never production, however it is spelled", () => {
    for (const value of ["https://wikilean.jackmccarthy.org", "https://WIKILEAN.jackmccarthy.org/", "http://wikilean.jackmccarthy.org.:80",
      "https://x.wikilean.jackmccarthy.org", "http://127.0.0.1:4173/?next=wikilean.jackmccarthy.org"]) {
      expect(() => requireLoopbackBase(value), value).toThrow(/refusing/);
    }
  });

  it("is a loopback http origin with a port, and nothing else", () => {
    for (const value of ["http://localhost:4173", "https://127.0.0.1:4173", "http://127.0.0.1", "http://10.0.0.1:4173",
      "http://127.0.0.1:4173/api", "http://user:pw@127.0.0.1:4173", "not a url"]) {
      expect(() => requireLoopbackBase(value), value).toThrow();
    }
    expect(requireLoopbackBase("http://127.0.0.1:4273").origin).toBe("http://127.0.0.1:4273");
  });
});
