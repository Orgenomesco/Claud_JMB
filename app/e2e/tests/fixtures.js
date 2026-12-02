// Utilidades comunes de las E2E: sembrar datos, autenticarse, controlar el almacén falso y vigilar la consola.
const base = require("@playwright/test");
const fs = require("fs");
const path = require("path");

const NOW = "2027-01-13T10:00:00+01:00"; // miércoles; P = martes 12, N = jueves 14
const TODAY = "2027-01-13";
const NEXT = "2027-01-14";
const SENTINEL = "Centinela Privado 9q";

const ctlHeaders = (baseURL) => ({ Origin: baseURL.replace(/\/$/, ""), "Sec-Fetch-Site": "same-origin" });

const test = base.test.extend({
  ctl: async ({ request, baseURL }, use) => {
    const post = (p, data) => request.post(p, { data, headers: ctlHeaders(baseURL) }).then((r) => r.json());
    await use({
      // Por defecto, el job de hoy ya terminó (el servidor de prueba no tiene job).
      seed: (data = {}) => post("/_ctl/seed", {
        now: NOW, ...data,
        state: { job: { date: TODAY, done: true, steps: [] }, ...(data.state || {}) },
      }),
      fail: (mode, status = 503, times = 1) => post("/_ctl/fail", { mode, status, times }),
      clock: (at) => post("/_ctl/clock", { at }),
      pages: () => request.get("/_ctl/pages").then((r) => r.json()),
      events: () => request.get("/_ctl/events").then((r) => r.json()),
      token: () => request.get("/_ctl/token").then((r) => r.json()),
      api: async (method, p, data) => {
        const { token } = await request.get("/_ctl/token").then((r) => r.json());
        const r = await request.fetch(p, { method, data, headers: { ...ctlHeaders(baseURL), "Cf-Access-Jwt-Assertion": token } });
        return { status: r.status(), body: await r.json().catch(() => null) };
      },
    });
  },

  page: async ({ page, context, baseURL, ctl }, use, testInfo) => {
    const { token } = await ctl.token();
    await context.addCookies([{ name: "CF_Authorization", value: token, url: baseURL }]);
    const problems = [];
    page.on("console", (m) => { if (m.type() === "error") problems.push("console: " + m.text()); });
    page.on("pageerror", (e) => problems.push("pageerror: " + e.message));
    page.on("request", (r) => {
      const u = new URL(r.url());
      if (!["127.0.0.1", "localhost"].includes(u.hostname) && u.protocol !== "data:") problems.push("external: " + r.url());
    });
    page.problems = problems;
    await use(page);
    // TESTS §2.30: sin errores en la consola ni peticiones a dominios externos.
    const allowed = (testInfo.annotations.find((a) => a.type === "allow-errors") || {}).description;
    const real = problems.filter((p) => !(allowed && p.includes(allowed)));
    base.expect(real, real.join("\n")).toEqual([]);
  },
});

const expect = base.expect;

async function open(page, hash = "") {
  await page.goto("/" + hash);
  await expect(page.locator("#status-text")).toContainText("Última sincronización");
}

const card = (page, title) => page.locator(".card", { has: page.locator(".card-title", { hasText: title }) }).first();

async function menu(page, title, item) {
  await card(page, title).getByRole("button", { name: /^Acciones/ }).click();
  const dlg = page.locator("dialog[open]");
  await dlg.locator(".menu-item", { hasText: item }).first().click();
}

/** Espera a que no quede nada por guardar. */
async function settled(page) {
  await expect(page.locator("#status-text")).toContainText("Última sincronización", { timeout: 10_000 });
}

async function shot(page, testInfo, name) {
  const dir = path.join(__dirname, "..", "screenshots", testInfo.project.name);
  fs.mkdirSync(dir, { recursive: true });
  await page.screenshot({ path: path.join(dir, name + ".png"), fullPage: true });
}

const isMobile = (testInfo) => testInfo.project.name === "iphone";

module.exports = { test, expect, open, card, menu, settled, shot, isMobile, NOW, TODAY, NEXT, SENTINEL };
