// E2E (TESTS §2): perfiles iPhone y PC contra el servidor en modo de prueba.
// iPhone usa WebKit cuando está instalado (E2E_WEBKIT=1); si no, Chromium emulando el iPhone.
const { defineConfig, devices } = require("@playwright/test");
const path = require("path");

const PORT = Number(process.env.E2E_PORT || 8799);
const useWebkit = process.env.E2E_WEBKIT === "1";
const python = process.env.E2E_PYTHON || path.join(__dirname, "..", ".venv", "bin", "python");

module.exports = defineConfig({
  testDir: "./tests",
  timeout: 45_000,
  expect: { timeout: 6_000 },
  fullyParallel: false,
  workers: 1, // un solo servidor con estado compartido
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: "off",
    locale: "es-ES",
    timezoneId: "Europe/Madrid",
  },
  projects: [
    {
      name: "iphone",
      use: useWebkit
        ? { ...devices["iPhone 13"], viewport: { width: 390, height: 844 } }
        : { ...devices["iPhone 13"], browserName: "chromium", viewport: { width: 390, height: 844 } },
    },
    {
      name: "pc",
      use: { browserName: "chromium", viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1 },
    },
  ],
  webServer: {
    command: `${python} -m planner.testserver --port ${PORT}`,
    cwd: path.join(__dirname, ".."),
    url: `http://127.0.0.1:${PORT}/livez`,
    reuseExistingServer: !process.env.CI,
    env: { PLANNER_TEST_MODE: "1", PLANNER_ENV: "test" },
    timeout: 30_000,
  },
});
