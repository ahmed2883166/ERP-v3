import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./audit",
  timeout: 120_000,
  fullyParallel: true,
  workers: 6,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:5177",
    channel: "chrome",
    screenshot: "off",
  },
  webServer: {
    command: "npx vite preview --host 127.0.0.1 --port 5177 --strictPort",
    url: "http://127.0.0.1:5177",
    reuseExistingServer: true,
    timeout: 300_000,
    stdout: "pipe",
    stderr: "pipe",
  },
});
