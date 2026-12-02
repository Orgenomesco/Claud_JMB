// Registro de uso sin contenido (SPEC §9): nunca títulos, notas, nombres ni ids.

const queue = [];
let sid = "";
let started = false;

function randomSid() {
  const a = new Uint8Array(8);
  crypto.getRandomValues(a);
  return Array.from(a, (b) => b.toString(16).padStart(2, "0")).join("");
}

const deviceKind = () => (window.matchMedia("(min-width: 900px)").matches ? "pc" : "mobile");
const osName = () => {
  const ua = navigator.userAgent;
  if (/iPhone|iPad|iPod/.test(ua)) return "iOS";
  if (/Android/.test(ua)) return "Android";
  if (/Mac OS X/.test(ua)) return "macOS";
  if (/Windows/.test(ua)) return "Windows";
  return "other";
};
export const isStandalone = () =>
  (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) || navigator.standalone === true;

export function track(ev, fields = {}) {
  if (!started) return;
  queue.push({ ev, sid, ts: Date.now(), ...fields });
  if (queue.length >= 150) flush();
}

export function flush(keepalive = false) {
  if (!queue.length) return;
  const events = queue.splice(0, 200);
  fetch("/api/events", {
    method: "POST",
    credentials: "same-origin",
    keepalive,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ events }),
  }).catch(() => {
    /* el registro de uso nunca molesta */
  });
}

export function startTracking(counts = {}) {
  if (started) return;
  started = true;
  sid = randomSid();
  track("session", {
    dev: deviceKind(), os: osName(), vw: window.innerWidth, vh: window.innerHeight,
    standalone: isStandalone(), ...counts,
  });
  setInterval(() => flush(false), 15000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") flush(true);
  });
  // Clics: el control lo describe su atributo data-ev; posición en % de la pantalla.
  document.addEventListener("click", (e) => {
    const el = e.target.closest("[data-ev]");
    track("click", {
      el: el ? el.getAttribute("data-ev") : "none",
      scr: document.body.dataset.screen || "",
      dev: deviceKind(),
      x: Math.round((e.clientX / window.innerWidth) * 1000) / 10,
      y: Math.round((e.clientY / window.innerHeight) * 1000) / 10,
    });
  }, { capture: true });
}
