// Shared primary navigation for the reader and the public information pages.
export function siteNav(current = "", separator = "\n"): string {
  return [["/articles", "Articles"], ["/brain", "Brain"], ["/contribute", "Contribute"], ["/about", "About"]]
    .map(([href, label]) => `<a class="wl-navlink" href="${href}"${current === href ? ' aria-current="page"' : ""}>${label}</a>`)
    .join(separator);
}

// /wikifunctions had no link from any page audited, while being the only page of the site
// that asked to be indexed (the UX audit of 2026-12-02, quick win 9).
export const SITE_TOOLS = `<a href="/recent-changes">Recent changes</a> · <a href="/stats">Stats</a> · <a href="/concepts">Concept data</a> · <a href="/wikifunctions">Wikifunctions</a> · <a href="/mcp">Agent API</a>`;
