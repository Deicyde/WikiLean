// The end-to-end test's one rule about where it may point: a loopback origin it
// starts itself, given explicitly, and never production.
export const PRODUCTION_HOST = "wikilean.jackmccarthy.org";

export function requireLoopbackBase(value: string | undefined): URL {
  if (!value) {
    throw new Error("the end-to-end test needs --base-url http://127.0.0.1:<port> (the local server it starts)");
  }
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error(`--base-url is not a URL: ${value}`);
  }
  const host = url.hostname.toLowerCase().replace(/\.$/, "");
  if (host === PRODUCTION_HOST || host.endsWith(`.${PRODUCTION_HOST}`) || value.toLowerCase().includes(PRODUCTION_HOST)) {
    throw new Error(`refusing ${value}: the end-to-end test never points at production`);
  }
  if (url.protocol !== "http:" || host !== "127.0.0.1" || !url.port || url.pathname !== "/" || url.search || url.hash
      || url.username || url.password) {
    throw new Error(`refusing ${value}: the end-to-end test takes only http://127.0.0.1:<port>`);
  }
  return url;
}
