import { defineConfig } from "@playwright/test";
if (!process.env.DESK_TEST_PASSWORD || !process.env.IT_DESK_BACKEND)
  throw new Error("请从 backend 运行 python -m tests.desktop");
export default defineConfig({
  testDir: "tests",
  timeout: 60000,
  expect: { timeout: 10000 },
  workers: 1,
  reporter: "list",
  use: {
    baseURL: "http://127.0.0.1:4178",
    channel: process.env.DESK_BROWSER || "msedge",
    viewport: { width: 1440, height: 900 },
  },
  webServer: {
    command:
      "node node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port 4178 --strictPort",
    url: "http://127.0.0.1:4178",
  },
});
