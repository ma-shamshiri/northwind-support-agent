import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";

// Unit and component tests. Vitest compiles TSX itself, so no React plugin is needed;
// the "@/" alias mirrors tsconfig.json.
export default defineConfig({
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
  },
});
