// TESTS §2 · escenarios 1–17, 20 y 21 (pantalla Hoy, acciones, deshacer, envío y recarga).
const { test, expect, open, card, menu, settled, shot, isMobile, TODAY, NEXT } = require("./fixtures");

const BASE = [
  { key: "mit", title: "Preparar presupuesto", day: "today", mit_of: TODAY, effort: "L" },
  { key: "call", title: "Llamar al proveedor", day: "today", due: TODAY },
  { key: "contract", title: "Revisar contrato", day: "today" },
  { key: "toner", title: "Comprar tóner", day: "today", status: "completed", completed_on: TODAY },
  { key: "archive", title: "Ordenar el archivo", day: "waiting", waiting_since: "2027-01-09" },
  { key: "web", title: "Pedir presupuesto web", day: "waiting", waiting_since: "2027-01-12" },
  { key: "report", title: "Informe trimestral", due: "2027-01-20" },
  { key: "ana", title: "Respuesta de Ana", status: "blocked", delegated_to: "Ana", follow_up: "2027-01-15" },
  { key: "plan", title: "Plan de la semana", day: "tomorrow" },
];

const waitingList = (page) => page.locator("#waiting-list");
const todayList = (page) => page.locator("#today-list");

async function writes(ctl) {
  return (await ctl.pages()).writes;
}

async function row(ctl, title) {
  return (await ctl.pages()).tasks.find((t) => t.title === title);
}

test.beforeEach(async ({ ctl }) => {
  await ctl.fail("off");
  await ctl.seed({ tasks: BASE });
});

test("1 · Hoy: MIT, Programadas, Resto y plegables con resumen", async ({ page }, testInfo) => {
  await open(page);
  await expect(page.locator("#mit-list .card.mit")).toContainText("Preparar presupuesto");
  await expect(page.locator("#sched-list")).toContainText("Llamar al proveedor");
  await expect(todayList(page).locator(".card").first()).toContainText("Revisar contrato");
  await expect(todayList(page).locator(".card.done")).toContainText("Comprar tóner");
  await expect(page.locator('details[data-key="delegated"] summary')).toHaveText(/Delegadas y agendadas · 2 · próxima: vie,? 15 ene/);
  await expect(page.locator('details[data-key="waiting"] summary')).toHaveText(/En espera · 2 · \+1 esta semana/);
  await expect(page.locator('details[data-key="done"] summary')).toContainText("Hechas esta semana");
  await expect(page.locator("#decide-list")).toContainText("Ordenar el archivo");
  await shot(page, testInfo, "01-hoy");
});

test("2 · Añadir rápido: Intro → En espera; botón Hoy → Hoy", async ({ page, ctl }) => {
  await open(page);
  const input = page.locator("#quick-input");
  await input.fill("Escribir al banco");
  await input.press("Enter");
  await expect(input).toHaveValue("");
  await expect(input).toBeFocused();
  await expect(waitingList(page)).toContainText("Escribir al banco");
  await input.fill("Revisar facturas");
  await page.locator("#quick-today").click();
  await expect(input).toHaveValue("");
  await expect(todayList(page)).toContainText("Revisar facturas");
  await settled(page);
  expect((await row(ctl, "Escribir al banco")).day).toBe("waiting");
  expect((await row(ctl, "Revisar facturas")).day).toBe("today");
});

test("3 · Completar y deshacer en 2 s → nada llega al almacén", async ({ page, ctl }) => {
  await open(page);
  await card(page, "Revisar contrato").getByRole("checkbox").click();
  await expect(card(page, "Revisar contrato")).toHaveClass(/done/);
  await page.locator("#undo-btn").click();
  await expect(card(page, "Revisar contrato")).not.toHaveClass(/done/);
  await page.waitForTimeout(3000);
  expect(await writes(ctl)).toEqual([]);
});

test("4 · Completar y esperar → llega; recargar → sigue completada", async ({ page, ctl }, testInfo) => {
  await open(page);
  // En iPhone, un toque real (un «clic» de ratón dejaría el puntero encima del aviso de deshacer).
  const box = card(page, "Revisar contrato").getByRole("checkbox");
  if (isMobile(testInfo)) await box.tap();
  else await box.click();
  await expect(page.locator("#status-text")).toContainText("Guardando 1 cambio");
  await settled(page);
  const r = await row(ctl, "Revisar contrato");
  expect(r.status).toBe("completed");
  expect(r.completed_on).toBe(TODAY);
  await page.reload();
  await expect(card(page, "Revisar contrato")).toHaveClass(/done/);
  await expect(card(page, "Revisar contrato").getByRole("checkbox")).toHaveAttribute("aria-checked", "true");
});

test("5 · Mover por el menú a Mañana; la pestaña Mañana la muestra", async ({ page, ctl }) => {
  await open(page);
  await menu(page, "Revisar contrato", "Mañana");
  await expect(todayList(page)).not.toContainText("Revisar contrato");
  await page.locator('[data-tab="tomorrow"]').first().click();
  await expect(page.locator("#tm-list")).toContainText("Revisar contrato");
  await expect(page.locator("#tm-title")).toHaveText("Mañana");
  await settled(page);
  expect((await row(ctl, "Revisar contrato")).day).toBe("tomorrow");
});

test("6 · Arrastrar de En espera a Hoy", async ({ page, ctl }, testInfo) => {
  // Pocas tareas: origen y destino caben a la vez en la pantalla del iPhone (un dedo no toca fuera).
  await ctl.seed({ tasks: [
    { title: "Revisar contrato", day: "today" },
    { title: "Pedir presupuesto web", day: "waiting", waiting_since: "2027-01-12" },
  ] });
  await open(page);
  const src = card(page, "Pedir presupuesto web");
  const target = todayList(page).locator(".card").first();
  await src.scrollIntoViewIfNeeded();
  const to = await target.boundingBox();
  // En táctil se arrastra desde el asa; con ratón, desde la tarjeta.
  const fromBox = await src.locator(isMobile(testInfo) ? ".grip" : ".card-title").boundingBox();
  expect(to.y).toBeGreaterThanOrEqual(0);
  if (isMobile(testInfo)) {
    // Mantener pulsado (> 220 ms) y arrastrar con el dedo.
    const cdp = await page.context().newCDPSession(page);
    const p0 = { x: fromBox.x + fromBox.width / 2, y: fromBox.y + fromBox.height / 2, id: 1 };
    const p1 = { x: to.x + 60, y: to.y + to.height - 6 };
    await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [p0] });
    // Mantener pulsado hasta que la tarjeta se «levanta» (pasado el retardo de 220 ms).
    await expect(page.locator(".card.drag-chosen")).toHaveCount(1, { timeout: 3000 });
    for (let i = 1; i <= 12; i++) {
      const p = { id: 1, x: p0.x + ((p1.x - p0.x) * i) / 12, y: p0.y + ((p1.y - p0.y) * i) / 12 };
      await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [p] });
      await page.waitForTimeout(30);
    }
    // Detenerse sobre el destino hasta que el hueco esté en Hoy (la lista se anima 150 ms).
    await expect(todayList(page).locator(".drag-ghost")).toHaveCount(1, { timeout: 3000 });
    await page.waitForTimeout(250);
    await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  } else {
    await page.mouse.move(fromBox.x + 20, fromBox.y + fromBox.height / 2);
    await page.mouse.down();
    await page.mouse.move(fromBox.x + 30, fromBox.y + 10, { steps: 4 });
    await page.mouse.move(to.x + 60, to.y + to.height - 6, { steps: 15 });
    await expect(todayList(page).locator(".drag-ghost")).toHaveCount(1, { timeout: 3000 });
    await page.waitForTimeout(250);
    await page.mouse.move(to.x + 62, to.y + to.height - 5);
    await page.mouse.up();
  }
  await expect(todayList(page)).toContainText("Pedir presupuesto web");
  await settled(page);
  expect((await row(ctl, "Pedir presupuesto web")).day).toBe("today");
});

test("7 · Botón «Hoy» de una tarjeta de En espera", async ({ page, ctl }) => {
  await open(page);
  await card(page, "Pedir presupuesto web").getByRole("button", { name: "Hoy: Pedir presupuesto web" }).click();
  await expect(todayList(page)).toContainText("Pedir presupuesto web");
  await settled(page);
  const r = await row(ctl, "Pedir presupuesto web");
  expect(r.day).toBe("today");
  expect(r.waiting_since).toBeNull();
});

test("8 · Decidir: 4 días → señal; «Hacer» la pasa a Mañana", async ({ page, ctl }) => {
  await ctl.seed({ tasks: [{ title: "Llamar al gestor", day: "waiting", waiting_since: "2027-01-09" },
    { title: "Reciente", day: "waiting", waiting_since: "2027-01-12" }] });
  await open(page);
  const c = page.locator("#decide-list .card");
  await expect(c).toHaveCount(1);
  await expect(c).toContainText("Decidir · 4 d");
  await c.getByRole("button", { name: "Hacer" }).click();
  await expect(page.locator("#decide-list .card")).toHaveCount(0);
  await settled(page);
  expect((await row(ctl, "Llamar al gestor")).day).toBe("tomorrow");
});

test("9 · Agendar dentro de 3 días → sale de En espera y aparece en Delegadas y agendadas", async ({ page, ctl }) => {
  await open(page);
  await menu(page, "Pedir presupuesto web", "Agendar");
  const dlg = page.locator("dialog[open]");
  await dlg.locator('input[type="date"]').fill("2027-01-16");
  await dlg.getByRole("button", { name: "Guardar" }).click();
  await expect(waitingList(page)).not.toContainText("Pedir presupuesto web");
  const deleg = page.locator('details[data-key="delegated"]');
  await deleg.locator("summary").click();
  await expect(page.locator("#deleg-list")).toContainText("Pedir presupuesto web");
  await expect(deleg.locator("summary")).toContainText("Delegadas y agendadas · 3");
  await settled(page);
  const r = await row(ctl, "Pedir presupuesto web");
  expect(r.due).toBe("2027-01-16");
  expect(r.day).toBeNull();
});

test("10 · Delegar → plegable con la persona y la fecha", async ({ page, ctl }) => {
  await open(page);
  await menu(page, "Revisar contrato", "Delegar");
  const dlg = page.locator("dialog[open]");
  await dlg.getByLabel("Persona").fill("Lucía");
  await dlg.getByLabel("Seguimiento").fill("2027-01-18");
  await dlg.getByRole("button", { name: "Guardar" }).click();
  await page.locator('details[data-key="delegated"] summary').click();
  const c = page.locator("#deleg-list .card", { hasText: "Revisar contrato" });
  await expect(c).toContainText("Lucía · 18 ene");
  await settled(page);
  const r = await row(ctl, "Revisar contrato");
  expect([r.status, r.delegated_to, r.follow_up]).toEqual(["blocked", "Lucía", "2027-01-18"]);
});

test("11 · MIT: elegir otra para la misma fecha → solo una", async ({ page, ctl }) => {
  await open(page);
  await menu(page, "Revisar contrato", "MIT de hoy");
  await expect(page.locator("#mit-list .card")).toHaveCount(1);
  await expect(page.locator("#mit-list")).toContainText("Revisar contrato");
  await expect(todayList(page)).toContainText("Preparar presupuesto");
  await settled(page);
  const pages = await ctl.pages();
  const mits = pages.tasks.filter((t) => t.mit_of === TODAY && t.status !== "archived");
  expect(mits.map((t) => t.title)).toEqual(["Revisar contrato"]);
});

test("12 · Editar título y fecha → la tarjeta no cambia de columna", async ({ page, ctl }) => {
  await open(page);
  await menu(page, "Pedir presupuesto web", "Editar");
  const dlg = page.locator("dialog[open]");
  await dlg.getByLabel("Título").fill("Pedir presupuesto de la web");
  await dlg.getByLabel("Fecha límite").fill(TODAY);
  await dlg.getByRole("button", { name: "Guardar" }).click();
  await expect(waitingList(page)).toContainText("Pedir presupuesto de la web");
  await settled(page);
  const r = await row(ctl, "Pedir presupuesto de la web");
  expect([r.day, r.due]).toEqual(["waiting", TODAY]);
  await page.reload();
  await expect(waitingList(page)).toContainText("Pedir presupuesto de la web");
});

test("13 · Borrar pide un segundo toque; después desaparece y queda archivada", async ({ page, ctl }) => {
  await open(page);
  await card(page, "Revisar contrato").getByRole("button", { name: /^Acciones/ }).click();
  const del = page.locator("dialog[open] .menu-item", { hasText: "Borrar" });
  await del.click();
  await expect(page.locator("dialog[open]")).toBeVisible();
  await expect(page.locator("dialog[open] .menu-item.armed")).toHaveText("Toca otra vez para borrar");
  await expect(todayList(page)).toContainText("Revisar contrato");
  await page.locator("dialog[open] .menu-item.armed").click();
  await expect(todayList(page)).not.toContainText("Revisar contrato");
  await settled(page);
  expect((await row(ctl, "Revisar contrato")).status).toBe("archived");
});

test("14 · Acción sobre una tarea recién creada → se aplica a la real", async ({ page, ctl }) => {
  await open(page);
  await page.locator("#quick-input").fill("Tarea nueva");
  await page.locator("#quick-input").press("Enter");
  await card(page, "Tarea nueva").getByRole("button", { name: "Hoy: Tarea nueva" }).click();
  await expect(todayList(page)).toContainText("Tarea nueva");
  await settled(page);
  const w = await writes(ctl);
  expect(w.map((x) => x.op)).toEqual(["create", "update"]);
  expect(w[1].id).toBe(w[0].id);
  expect((await row(ctl, "Tarea nueva")).day).toBe("today");
});

test("15 · Fallo del almacén → la tarjeta vuelve y sale un aviso de una línea", async ({ page, ctl }) => {
  test.info().annotations.push({ type: "allow-errors", description: "502" });
  await open(page);
  await ctl.fail("always", 503);
  await card(page, "Pedir presupuesto web").getByRole("button", { name: "Hoy: Pedir presupuesto web" }).click();
  await expect(todayList(page)).toContainText("Pedir presupuesto web");
  await expect(page.locator("#notice")).toBeVisible({ timeout: 8000 });
  await expect(page.locator("#notice")).toHaveText("El almacén no responde; se ha vuelto atrás.");
  await ctl.fail("off");
  await expect(waitingList(page)).toContainText("Pedir presupuesto web");
  await expect(todayList(page)).not.toContainText("Pedir presupuesto web");
});

async function setVisibility(page, state) {
  await page.evaluate((s) => {
    Object.defineProperty(document, "visibilityState", { value: s, configurable: true });
    Object.defineProperty(document, "hidden", { value: s === "hidden", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  }, state);
}

test("16 · Ocultar con cambios pendientes → lote ordenado; al volver, coincide", async ({ page, ctl }) => {
  await open(page);
  await card(page, "Revisar contrato").getByRole("checkbox").click();
  await menu(page, "Pedir presupuesto web", "Mañana");
  await page.locator("#quick-input").fill("Creada antes de salir");
  await page.locator("#quick-input").press("Enter");
  expect(await writes(ctl)).toEqual([]);
  await setVisibility(page, "hidden");
  await expect.poll(async () => (await writes(ctl)).length).toBe(3);
  const w = await writes(ctl);
  expect(w.map((x) => [x.op, x.op === "create" ? x.fields.day : x.fields.status || x.fields.day])).toEqual([
    ["update", "completed"], ["update", "tomorrow"], ["create", "waiting"],
  ]);
  await setVisibility(page, "visible");
  await settled(page);
  await expect(card(page, "Revisar contrato")).toHaveClass(/done/);
  await expect(waitingList(page)).toContainText("Creada antes de salir");
  await expect(waitingList(page)).not.toContainText("Pedir presupuesto web");
});

test("17 · Recarga periódica sin perder lo que se escribe", async ({ page, ctl }) => {
  await page.clock.install({ time: new Date("2027-01-13T10:00:00+01:00") });
  await open(page);
  const input = page.locator("#quick-input");
  await input.fill("Texto a medias");
  await ctl.api("POST", "/api/tasks", { title: "Llegó desde otro dispositivo", to: "today" });
  await page.clock.runFor(61_000);
  await expect(todayList(page)).toContainText("Llegó desde otro dispositivo");
  await expect(input).toHaveValue("Texto a medias");
  await expect(input).toBeFocused();
});

test("20 · «Para empezar»: sale con Hoy vacío y se va al pasar una a Hoy; no sale con el día cerrado", async ({ page, ctl }) => {
  const tasks = [
    { title: "Uno", day: "waiting", waiting_since: TODAY },
    { title: "Dos", day: "waiting", waiting_since: TODAY },
    { title: "Tres", day: "waiting", waiting_since: TODAY },
    { title: "Cuatro", day: "waiting", waiting_since: TODAY },
  ];
  await ctl.seed({ tasks });
  await open(page);
  await expect(page.locator("#starter")).toBeVisible();
  await expect(page.locator("#starter-list .card")).toHaveCount(3);
  await page.locator("#starter-list .card").first().getByRole("button", { name: /^Hoy:/ }).click();
  await expect(page.locator("#starter")).toBeHidden();
  await ctl.seed({ tasks, state: { closed: TODAY } });
  await page.reload();
  await expect(page.locator("#status-text")).toContainText("Última sincronización");
  await expect(page.locator("#starter")).toBeHidden();
});

test("21 · Aviso «No cerraste el día anterior»: Traer a Hoy / Dejarlas en En espera (recordado)", async ({ page, ctl }) => {
  const seed = {
    tasks: [
      { key: "a", title: "Pendiente de ayer", day: "waiting", waiting_since: "2027-01-12", postponed: 1 },
      { key: "b", title: "Otra de ayer", day: "waiting", waiting_since: "2027-01-12", postponed: 1 },
    ],
    state: { carried: { date: TODAY, ids: ["a", "b"], done: true } },
  };
  await ctl.seed(seed);
  await open(page);
  const banner = page.locator("#carried .banner");
  await expect(banner).toContainText("No cerraste el día anterior");
  await banner.getByRole("button", { name: "Traer a Hoy" }).click();
  await expect(todayList(page)).toContainText("Pendiente de ayer");
  await expect(todayList(page)).toContainText("Otra de ayer");
  await expect(page.locator("#carried .banner")).toHaveCount(0);
  await settled(page);
  await ctl.seed(seed);
  await page.reload();
  await page.locator("#carried .banner").getByRole("button", { name: "Dejarlas en En espera" }).click();
  await expect(page.locator("#carried .banner")).toHaveCount(0);
  await page.reload();
  await expect(page.locator("#status-text")).toContainText("Última sincronización");
  await expect(page.locator("#carried .banner")).toHaveCount(0);
});
