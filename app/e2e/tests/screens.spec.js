// TESTS §2 · escenarios 22 (Inbox), 23 (Historial), 24 (Ajustes), 25 (atajos) y 28 (Tenla como app).
const { test, expect, open, card, settled, shot, isMobile, TODAY, NEXT } = require("./fixtures");

test.beforeEach(async ({ ctl }) => {
  await ctl.fail("off");
});

test("22 · Inbox → tarea: crea en En espera enlazada; la nota sigue", async ({ page, ctl }, testInfo) => {
  await ctl.seed({ inbox: [{ key: "n1", title: "Ideas para la reunión", notes: "Llevar números del trimestre", status: "to_triage" },
    { title: "Archivada", status: "archived" }] });
  await open(page);
  await page.locator('[data-tab="inbox"]').first().click();
  await expect(page.locator("#notes")).toContainText("Ideas para la reunión");
  await expect(page.locator("#notes")).not.toContainText("Archivada");
  await page.locator(".note", { hasText: "Ideas para la reunión" }).click();
  const scope = isMobile(testInfo) ? page.locator("dialog[open]") : page.locator("#note-detail");
  await expect(scope).toContainText("Llevar números del trimestre");
  await scope.getByLabel("Título").fill("Preparar números Q1");
  await scope.getByLabel("Esfuerzo").selectOption("M");
  await shot(page, testInfo, "22-inbox");
  await scope.getByRole("button", { name: "Crear tarea" }).click();
  await settled(page);
  const p = await ctl.pages();
  const t = p.tasks.find((x) => x.title === "Preparar números Q1");
  const n = p.inbox.find((x) => x.title === "Ideas para la reunión");
  expect([t.day, t.effort, t.inbox_source, t.waiting_since]).toEqual(["waiting", "M", n.id, TODAY]);
  expect(n.status).toBe("to_triage");
  await expect(page.locator("#notes")).toContainText("Ideas para la reunión");
  await page.locator('[data-tab="today"]').first().click();
  await expect(page.locator("#waiting-list")).toContainText("Preparar números Q1");
});

test("22b · Inbox: capturar una nota nueva", async ({ page, ctl }) => {
  await ctl.seed({});
  await open(page);
  await page.locator('[data-tab="inbox"]').first().click();
  await page.locator("#capture-fold summary").click();
  await page.locator("#note-title").fill("Nota rápida");
  await page.getByRole("button", { name: "Añadir" }).click();
  await expect(page.locator("#notes")).toContainText("Nota rápida");
  expect((await ctl.pages()).inbox.map((n) => n.title)).toEqual(["Nota rápida"]);
});

test("23 · Historial: 4 ↔ 2 semanas (recordado); Próximas; en móvil, Próximas arriba", async ({ page, ctl }, testInfo) => {
  await ctl.seed({ tasks: [
    { title: "MIT del lunes", status: "completed", completed_on: "2027-01-11", mit_of: "2027-01-11" },
    { title: "Hecha el sábado", status: "completed", completed_on: "2027-01-09" },
    { title: "Hace tres semanas", status: "completed", completed_on: "2026-12-22" },
    { title: "Agendada viernes", due: "2027-01-15" },
    { title: "Delegada a Luis", status: "blocked", delegated_to: "Luis", follow_up: "2027-01-16" },
    { title: "Pendiente de hoy", day: "today" },
    { title: "Para mañana", day: "tomorrow" },
    { title: "Muy aplazada", day: "waiting", postponed: 4 },
  ] });
  await open(page);
  await page.locator('[data-tab="history"]').first().click();
  await expect(page.locator(".h-cell").first()).toBeVisible();
  await expect(page.locator(".h-done", { hasText: "MIT del lunes" })).toContainText("MIT");
  await expect(page.locator(".h-done", { hasText: "Hecha el sábado" })).toContainText("sáb");
  await expect(page.locator("main")).toContainText("Hace tres semanas");
  const up = page.locator(".h-week.upcoming");
  await expect(page.locator(".h-up", { hasText: "Agendada viernes" })).toBeVisible();
  await expect(page.locator(".h-up", { hasText: "Delegada a Luis" })).toContainText("→ Luis");
  await expect(page.locator(".h-up", { hasText: "Pendiente de hoy" })).toContainText("Pendiente");
  await expect(page.locator(".h-up", { hasText: "Para mañana" })).toBeVisible();
  await expect(page.locator(".dragged")).toContainText("Muy aplazada");
  if (isMobile(testInfo)) {
    // En móvil, Próximas va al principio.
    const first = page.locator("main .h-week").first();
    await expect(first).toHaveClass(/upcoming/);
    await expect(first).toContainText("Agendada viernes");
  } else {
    await expect(up.first()).toContainText("Próximas");
    await expect(page.locator(".h-week").first()).toHaveClass(/upcoming/);
  }
  await shot(page, testInfo, "23-historial");
  await page.getByRole("radio", { name: "2 semanas" }).click();
  await expect(page.getByRole("radio", { name: "2 semanas" })).toHaveAttribute("aria-checked", "true");
  await expect(page.locator("main")).not.toContainText("Hace tres semanas");
  await page.reload();
  await page.locator('[data-tab="history"]').first().click();
  await expect(page.getByRole("radio", { name: "2 semanas" })).toHaveAttribute("aria-checked", "true");
});

test("24 · Ajustes: zona, calendario, días libres y repetitiva se reflejan en el tablero", async ({ page, ctl }, testInfo) => {
  await ctl.seed({ tasks: [{ title: "Algo", day: "today" }] });
  await open(page);
  await page.locator('[data-tab="settings"]').first().click();
  await expect(page.getByLabel("Zona horaria")).toHaveValue("Europe/Madrid");
  await page.getByLabel("Zona horaria").selectOption("Europe/Lisbon");
  await page.getByLabel("País").selectOption("PT");
  await page.getByRole("button", { name: "Añadir" }).first().click();
  await expect(page.locator(".set-list").first()).toContainText("PT");
  const offs = page.locator(".block", { hasText: "Días libres" });
  await offs.getByLabel("Desde").fill(NEXT);
  await offs.getByLabel("Hasta").fill("2027-01-15");
  await offs.getByLabel("Etiqueta").fill("Puente");
  await offs.getByRole("button", { name: "Añadir" }).click();
  const rec = page.locator(".block", { hasText: "Repetitivas" });
  await rec.getByLabel("Título").fill("Revisar correo");
  await rec.getByRole("button", { name: "Añadir" }).click();
  await shot(page, testInfo, "24-ajustes");
  await page.getByRole("button", { name: "Guardar" }).click();
  await expect(page.locator(".field-msg")).toHaveText("Ajustes guardados.");
  // El siguiente laborable salta el puente: el lunes.
  await expect(page.locator('[data-tab="tomorrow"] .tab-label').first()).toHaveText("Lunes");
  const board = (await ctl.api("GET", "/api/board")).body;
  expect(board.next).toBe("2027-01-18");
  expect(board.off_dates).toContain(NEXT);
  const s = (await ctl.api("GET", "/api/settings")).body.settings;
  expect(s.tz).toBe("Europe/Lisbon");
  expect(s.calendars).toEqual([{ country: "ES", subdiv: "MD" }, { country: "PT", subdiv: null }]);
  expect(s.recurring.map((r) => r.title)).toEqual(["Revisar correo"]);
});

test("25 · Atajos H, M, N, C, I en PC; no actúan mientras se escribe", async ({ page, ctl }, testInfo) => {
  test.skip(isMobile(testInfo), "atajos de teclado solo en PC");
  await ctl.seed({ tasks: [{ title: "Algo", day: "today" }] });
  await open(page);
  await page.keyboard.press("m");
  await expect(page.locator("body")).toHaveAttribute("data-screen", "tomorrow");
  await page.keyboard.press("i");
  await expect(page.locator("body")).toHaveAttribute("data-screen", "inbox");
  await page.keyboard.press("h");
  await expect(page.locator("body")).toHaveAttribute("data-screen", "today");
  await page.keyboard.press("n");
  await expect(page.locator("#quick-input")).toBeFocused();
  await page.keyboard.type("hmic");
  await expect(page.locator("#quick-input")).toHaveValue("hmic");
  await expect(page.locator("body")).toHaveAttribute("data-screen", "today");
  await page.locator("#quick-input").fill("");
  await page.locator("main").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("c");
  await expect(page.locator("body")).toHaveAttribute("data-screen", "close");
});

test("28 · iPhone: aviso «Tenla como app» y «Entendido» lo oculta para siempre", async ({ page, ctl }, testInfo) => {
  test.skip(!isMobile(testInfo), "solo Safari de iPhone/iPad");
  await ctl.seed({});
  await open(page);
  await expect(page.locator("#install")).toContainText("Tenla como app");
  await page.getByRole("button", { name: "Entendido" }).click();
  await expect(page.locator("#install")).toHaveCount(0);
  await page.reload();
  await expect(page.locator("#status-text")).toContainText("Última sincronización");
  await expect(page.locator("#install")).toHaveCount(0);
});
