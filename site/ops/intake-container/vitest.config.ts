import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// Plain Node, as wiki/ tests are: `cloudflare:workers` is a stand-in (test/helpers),
// and @cloudflare/containers is transformed so its import of it resolves there.
export default defineConfig({
  resolve: {
    alias: { "cloudflare:workers": fileURLToPath(new URL("./test/helpers/cloudflare-workers.ts", import.meta.url)) },
  },
  test: {
    include: ["test/**/*.test.ts"],
    server: { deps: { inline: ["@cloudflare/containers"] } },
    cache: false,
    fsModuleCache: false,
  },
});
