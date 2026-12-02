const { test, expect, open, shot } = require("./fixtures");

test("arranca y pinta Hoy", async ({ page, ctl }, testInfo) => {
  await ctl.seed({
    tasks: [
      { title: "Preparar presupuesto", day: "today", mit_of: "2027-01-13", effort: "L" },
      { title: "Llamar al proveedor", day: "today", due: "2027-01-13" },
      { title: "Revisar contrato", day: "today" },
      { title: "Comprar tóner", day: "today", status: "completed", completed_on: "2027-01-13" },
      { title: "Ordenar el archivo", day: "waiting", waiting_since: "2027-01-05" },
      { title: "Pedir presupuesto web", day: "waiting", waiting_since: "2027-01-12" },
      { title: "Informe trimestral", due: "2027-01-20" },
      { title: "Respuesta de Ana", status: "blocked", delegated_to: "Ana", follow_up: "2027-01-15" },
      { title: "Plan de la semana", day: "tomorrow" },
    ],
  });
  await open(page);
  await expect(page.locator(".card.mit")).toContainText("Preparar presupuesto");
  await shot(page, testInfo, "00-smoke");
});
