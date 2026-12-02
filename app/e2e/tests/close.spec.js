// TESTS §2 · escenarios 18 y 19 (cerrar el día).
const { test, expect, open, card, settled, shot, isMobile, TODAY, NEXT } = require("./fixtures");

const SEED = {
  tasks: [
    { title: "Terminar informe", day: "today" },
    { title: "Llamar a Marta", day: "today" },
    { title: "Borrar esto", day: "today" },
    { title: "Hecha hoy", day: "today", status: "completed", completed_on: TODAY, mit_of: TODAY },
    { title: "Vence mañana", day: "waiting", waiting_since: "2027-01-11", due: NEXT },
    { title: "Algo en espera", day: "waiting", waiting_since: "2027-01-12" },
  ],
};

async function rows(ctl) {
  const p = await ctl.pages();
  return Object.fromEntries(p.tasks.map((t) => [t.title, t]));
}

test.beforeEach(async ({ ctl }) => {
  await ctl.fail("off");
  await ctl.seed(SEED);
});

test("18 · Cerrar el día completo", async ({ page, ctl }, testInfo) => {
  await open(page);
  await page.getByRole("button", { name: "Cerrar el día" }).click();
  // Abrir el cierre mete en Mañana lo que vence el siguiente laborable.
  if (isMobile(testInfo)) {
    await expect(page.locator(".steps li.on")).toHaveText("Queda de hoy");
    const left = page.locator("#close-left");
    await expect(left.locator(".close-row")).toHaveCount(3);
    // Por defecto todo va a En espera.
    await expect(left.locator('.seg-btn[aria-checked="true"]')).toHaveText(["En espera", "En espera", "En espera"]);
    await left.locator(".close-row", { hasText: "Llamar a Marta" }).getByRole("radio", { name: "Mañana" }).click();
    await left.locator(".close-row", { hasText: "Borrar esto" }).getByRole("radio", { name: "Borrar" }).click();
    await shot(page, testInfo, "18-cerrar-paso1");
    await page.getByRole("button", { name: "Siguiente" }).click();
    await expect(page.locator(".steps li.on")).toHaveText("Mañana");
    const tm = page.locator("#close-tomorrow");
    await expect(tm).toContainText("Vence mañana");
    await expect(tm).toContainText("Llamar a Marta");
    await tm.locator(".close-row", { hasText: "Llamar a Marta" }).getByRole("button", { name: /MIT de mañana/ }).click();
    await expect(page.locator(".close-col .mit-slot")).toContainText("Llamar a Marta");
    await shot(page, testInfo, "18-cerrar-paso2");
    await page.getByRole("button", { name: "Siguiente" }).click();
    await expect(page.locator(".week-mits")).toContainText("Hecha hoy");
    await shot(page, testInfo, "18-cerrar-paso3");
    await page.locator("#close-confirm").click();
  } else {
    const left = page.locator("#close-left");
    await expect(left.locator(".close-row")).toHaveCount(3);
    await expect(page.locator("#close-tomorrow")).toContainText("Vence mañana");
    // Arrastrar «Llamar a Marta» a Mañana y «Borrar esto» a la zona de borrar.
    const drag = async (title, target) => {
      const from = await left.locator(".close-row", { hasText: title }).locator(".card-title").boundingBox();
      const to = await page.locator(target).boundingBox();
      await page.mouse.move(from.x + 10, from.y + from.height / 2);
      await page.mouse.down();
      await page.mouse.move(from.x + 20, from.y + 10, { steps: 4 });
      await page.mouse.move(to.x + to.width / 2, to.y + to.height - 8, { steps: 15 });
      await page.waitForTimeout(250); // detenerse sobre el destino (la lista se anima)
      await page.mouse.move(to.x + to.width / 2 + 2, to.y + to.height - 7);
      await page.mouse.up();
    };
    await drag("Llamar a Marta", "#close-tomorrow");
    await expect(page.locator("#close-tomorrow")).toContainText("Llamar a Marta");
    await drag("Borrar esto", "#close-delete");
    await expect(left).not.toContainText("Borrar esto");
    await page.locator("#close-tomorrow .close-row", { hasText: "Llamar a Marta" }).getByRole("button", { name: /MIT de mañana/ }).click();
    await expect(page.locator(".close-col .mit-slot")).toContainText("Llamar a Marta");
    await expect(page.locator(".week-mits")).toContainText("Hecha hoy");
    await shot(page, testInfo, "18-cerrar-pc");
    await page.locator("#close-confirm").click();
  }
  await expect(page.locator(".close-final")).toContainText("Día cerrado");
  await shot(page, testInfo, "18-cerrar-final");
  const r = await rows(ctl);
  expect([r["Terminar informe"].day, r["Terminar informe"].postponed, r["Terminar informe"].waiting_since]).toEqual(["waiting", 1, TODAY]);
  expect([r["Llamar a Marta"].day, r["Llamar a Marta"].mit_of]).toEqual(["tomorrow", NEXT]);
  expect(r["Borrar esto"].status).toBe("archived");
  expect(r["Vence mañana"].day).toBe("tomorrow");
  expect(r["Hecha hoy"].day).toBe("today");
  await page.getByRole("button", { name: "Hoy" }).last().click();
  await expect(page.locator("#today-date")).toContainText("Día cerrado");
  await expect(page.locator("#starter")).toBeHidden();
});

test("19 · Cerrar con el día lógico ya cambiado → aviso y vuelta a Hoy", async ({ page, ctl }) => {
  test.info().annotations.push({ type: "allow-errors", description: "409" });
  await open(page);
  await page.getByRole("button", { name: "Cerrar el día" }).click();
  await expect(page.locator("#close-confirm").or(page.getByRole("button", { name: "Siguiente" }))).toBeVisible();
  await ctl.clock("2027-01-14T00:01:00+01:00"); // ya es jueves
  if (await page.getByRole("button", { name: "Siguiente" }).isVisible()) {
    await page.getByRole("button", { name: "Siguiente" }).click();
    await page.getByRole("button", { name: "Siguiente" }).click();
  }
  await page.locator("#close-confirm").click();
  await expect(page.locator("#notice")).toHaveText("El día ya ha cambiado; vuelves a Hoy.");
  await expect(page.locator("#today-date")).toContainText("Jueves, 14 de enero");
  const r = await rows(ctl);
  expect(r["Terminar informe"].day).toBe("today");
  expect(r["Terminar informe"].postponed).toBe(0);
});
