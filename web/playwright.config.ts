import { defineConfig, devices } from "@playwright/test";

const PORT = 3100;

// API는 테스트마다 가로채므로 화면만 띄운다.
export default defineConfig({
  testDir: "e2e",
  forbidOnly: Boolean(process.env.CI),
  reporter: "list",
  use: {
    baseURL: `http://localhost:${PORT}`,
    locale: "ko-KR",
    launchOptions: {
      executablePath: process.env.CHROMIUM_PATH,
      // 이 값이 없으면 한글 파일 이름이 "download"로 바뀐다.
      env: { ...(process.env as Record<string, string>), LC_ALL: "C.UTF-8" },
    },
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "phone", use: { ...devices["Pixel 7"] } },
  ],
  webServer: {
    command: "node .next/standalone/server.js",
    env: { PORT: String(PORT) },
    url: `http://localhost:${PORT}`,
    reuseExistingServer: false,
  },
});
