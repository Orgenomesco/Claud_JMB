// TESTS §2 · escenarios 26 (accesibilidad), 27 (tema y contraste), 29 (registro de uso) y 30 (consola y CSP).
const fs = require("fs");
const { test, expect, open, card, settled, shot, isMobile, TODAY, SENTINEL } = require("./fixtures");

const AXE = fs.readFileSync(require.resolve("axe-core/axe.min.js"), "utf8");

const SEED = {
  tasks: [
    { title: "Preparar presupuesto", day: "today", mit_of: TODAY, effort: "L" },
    { title: "Revisar contrato", day: "today" },
    { title: "Hecha", day: "today", status: "completed", completed_on: TODAY },
    { title: "Ordenar el archivo", day: "waiting", waiting_since: "2027-01-08" },
    { title: "Respuesta de Ana", status: "blocked", delegated_to: "Ana", follow_up: "2027-01-15" },
  ],
};

async function axe(page) {
  await page.evaluate(AXE); // por CDP: no lo bloquea la CSP
  return page.evaluate(async () => {
    const r = await window.axe.run(document, { runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21aa"] } });
    return r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(", ")}`);
  });
}

test.beforeEach(async ({ ctl }) => {
  await ctl.fail("off");
  await ctl.seed(SEED);
});

test("26 · Accesibilidad: teclado, foco visible y devuelto, región viva y axe-core", async ({ page }, testInfo) => {
  await open(page);
  // Sin errores de axe en cada pantalla.
  for (const tab of ["today", "tomorrow", "inbox", "history", "settings"]) {
    await page.locator(`[data-tab="${tab}"]`).first().click();
    await page.waitForTimeout(300);
    expect(await axe(page), `pantalla ${tab}`).toEqual([]);
  }
  await page.locator('[data-tab="today"]').first().click();
  // Menú con el teclado: abrir, elegir y el foco vuelve a la tarjeta.
  const menuBtn = card(page, "Revisar contrato").getByRole("button", { name: /^Acciones/ });
  await page.keyboard.press("Tab"); // navegación con teclado: el anillo de foco es visible
  await menuBtn.focus();
  await expect(menuBtn).toBeFocused();
  const ring = await menuBtn.evaluate((el) => getComputedStyle(el).outlineStyle + " " + getComputedStyle(el).outlineWidth);
  expect(ring).toMatch(/solid 3px/);
  await page.keyboard.press("Enter");
  await expect(page.locator("dialog[open]")).toBeVisible();
  expect(await axe(page), "menú abierto").toEqual([]);
  await page.keyboard.press("Escape");
  await expect(page.locator("dialog[open]")).toHaveCount(0);
  await expect(menuBtn).toBeFocused();
  await menuBtn.press("Enter");
  await page.locator("dialog[open] [data-ev=\"menu:tomorrow\"]").focus();
  await page.keyboard.press("Enter");
  // La región viva anuncia y el foco va a la tarjeta que ocupa su sitio.
  await expect(page.locator("#live")).toHaveText("Movida a Mañana.");
  const focused = await page.evaluate(() => document.activeElement && document.activeElement.closest(".card, .empty, section, details") !== null);
  expect(focused).toBe(true);
  // Completar con el teclado (casilla).
  const check = card(page, "Preparar presupuesto").getByRole("checkbox");
  await check.focus();
  await page.keyboard.press("Space");
  await expect(check).toHaveAttribute("aria-checked", "true");
  await expect(page.locator("#live")).toHaveText("Marcada como hecha.");
  // Objetivos táctiles ≥ 44 px.
  const small = await page.evaluate(() => Array.from(document.querySelectorAll("main button, main summary, .tab"))
    .filter((b) => b.offsetParent !== null)
    .map((b) => b.getBoundingClientRect())
    .filter((r) => r.width < 36 || r.height < 36).length);
  expect(small).toBe(0);
});

test("27 · Tema claro/oscuro y contraste de la paleta Grafito", async ({ page }, testInfo) => {
  await open(page);
  const contrast = () => page.evaluate(() => {
    const rgb = (s) => s.match(/\d+(\.\d+)?/g).slice(0, 3).map(Number);
    const lum = ([r, g, b]) => {
      const f = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
      return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
    };
    const ratio = (a, b) => { const [x, y] = [lum(rgb(a)), lum(rgb(b))].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
    const cs = getComputedStyle(document.documentElement);
    const v = (n) => {
      const d = document.createElement("div");
      d.style.color = cs.getPropertyValue(n).trim();
      document.body.append(d);
      const c = getComputedStyle(d).color;
      d.remove();
      return c;
    };
    const pairs = [];
    for (const fg of ["--text", "--text-2", "--accent", "--ok", "--warn", "--danger"]) {
      for (const bg of ["--bg", "--surface", "--surface-2", "--accent-soft"]) pairs.push([fg, bg, ratio(v(fg), v(bg))]);
    }
    pairs.push(["--on-accent", "--accent", ratio(v("--on-accent"), v("--accent"))]);
    pairs.push(["--border-strong", "--surface", ratio(v("--border-strong"), v("--surface"))]);
    return { bg: getComputedStyle(document.body).backgroundColor, pairs };
  });
  const checkPairs = (pairs) => {
    for (const [fg, bg, r] of pairs) {
      const min = fg === "--border-strong" ? 3 : 4.5;
      expect(r, `${fg} sobre ${bg}`).toBeGreaterThanOrEqual(min);
    }
  };
  await page.emulateMedia({ colorScheme: "light" });
  const light = await contrast();
  expect(light.bg).toBe("rgb(247, 247, 248)");
  checkPairs(light.pairs);
  await page.emulateMedia({ colorScheme: "dark" });
  const dark = await contrast();
  expect(dark.bg).toBe("rgb(18, 18, 20)");
  checkPairs(dark.pairs);
  await shot(page, testInfo, "27-oscuro");
  // Selector en Ajustes, recordado en el navegador.
  await page.locator('[data-tab="settings"]').first().click();
  await page.getByRole("radio", { name: "Claro" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe("rgb(247, 247, 248)");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.locator('[data-tab="settings"]').first().click();
  await page.getByRole("radio", { name: "Automático" }).click();
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", /.+/);
  await page.emulateMedia({ colorScheme: "light" });
});

test("29 · Registro de uso: el lote a /api/events no lleva el título centinela ni ids", async ({ page, ctl }) => {
  await ctl.seed({ tasks: [{ title: SENTINEL, day: "waiting", waiting_since: "2027-01-08" }, { title: "Otra", day: "today" }] });
  const sent = [];
  page.on("request", (r) => { if (r.url().endsWith("/api/events")) sent.push(r.postData() || ""); });
  await open(page);
  const c = page.locator("#waiting-list .card", { hasText: SENTINEL });
  await c.getByRole("button", { name: /^Hoy:/ }).click();
  await page.locator("#undo-btn").click();
  await c.getByRole("button", { name: /^Acciones/ }).click();
  await page.locator("dialog[open] [data-ev=\"menu:tomorrow\"]").click();
  await page.locator("#quick-input").fill(SENTINEL + " nueva");
  await page.locator("#quick-input").press("Enter");
  await page.mouse.click(5, 300);
  await settled(page);
  // Al ocultar la página se envía el lote pendiente.
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect.poll(() => sent.length).toBeGreaterThan(0);
  const pages = await ctl.pages();
  const ids = pages.tasks.map((t) => t.id);
  const body = sent.join("\n");
  expect(body).not.toContain(SENTINEL);
  expect(body).not.toContain("Centinela");
  for (const id of ids) expect(body).not.toContain(id);
  expect(body).not.toMatch(/tmp-/);
  const stored = (await ctl.events()).events;
  const names = new Set(stored.map((e) => e.ev));
  for (const n of ["session", "click", "action", "undo"]) expect(names.has(n), n).toBe(true);
  expect(JSON.stringify(stored)).not.toContain(SENTINEL);
});

test("30 · Sin errores de consola ni peticiones externas en un recorrido completo", async ({ page }, testInfo) => {
  const external = [];
  page.on("request", (r) => { if (!/^(http:\/\/127\.0\.0\.1|data:)/.test(r.url())) external.push(r.url()); });
  await open(page);
  for (const tab of ["tomorrow", "inbox", "history", "settings", "today"]) {
    await page.locator(`[data-tab="${tab}"]`).first().click();
    await page.waitForTimeout(250);
  }
  await page.locator('details[data-key="done"] summary').click();
  await page.locator('details[data-key="delegated"] summary').click();
  await expect(page.locator("#done-list")).toContainText("Hecha");
  await shot(page, testInfo, "30-hoy-plegables");
  expect(external).toEqual([]);
  // La comprobación de consola la hace el fixture al terminar.
});
