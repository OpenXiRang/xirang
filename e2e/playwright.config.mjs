import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: ".",
  testMatch: "*.spec.mjs",
  workers: 1,
  timeout: 300_000,
  retries: 0,
  use: {
    headless: true,
    viewport: { width: 1440, height: 900 },
    locale: "en-US",
    colorScheme: "light",
  },
});
