// Utilidades: DOM, fechas en español (no las del navegador) y almacenamiento local seguro.

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/** Crea un elemento. ``attrs`` admite ``class``, ``text``, ``html`` (solo para iconos propios), ``on*`` y ``data-*``. */
export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k === "html") el.innerHTML = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, String(v));
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const LOCALE = "es-ES";
const fmtShort = new Intl.DateTimeFormat(LOCALE, { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
const fmtDay = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", timeZone: "UTC" });
const fmtLong = new Intl.DateTimeFormat(LOCALE, { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });

export const parseDate = (iso) => new Date(iso + "T00:00:00Z");
export const isoOf = (d) => d.toISOString().slice(0, 10);
export const addDays = (iso, n) => {
  const d = parseDate(iso);
  d.setUTCDate(d.getUTCDate() + n);
  return isoOf(d);
};
export const weekday = (iso) => (parseDate(iso).getUTCDay() + 6) % 7; // lunes = 0
export const mondayOf = (iso) => addDays(iso, -weekday(iso));
const clean = (s) => s.replace(/\./g, "");
export const fmtDate = (iso) => (iso ? clean(fmtShort.format(parseDate(iso))) : "");
export const fmtDayMonth = (iso) => (iso ? clean(fmtDay.format(parseDate(iso))) : "");
export const fmtLongDate = (iso) => {
  const s = fmtLong.format(parseDate(iso));
  return s.charAt(0).toUpperCase() + s.slice(1);
};
export const hhmm = (d = new Date()) =>
  `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;

/** Fecha relativa corta para etiquetas: «hoy», «mañana» o «mié 15 ene». */
export function relDate(iso, today) {
  if (!iso) return "";
  if (iso === today) return "hoy";
  if (iso === addDays(today, 1)) return "mañana";
  return fmtDate(iso);
}

export const store = {
  get(key, fallback = null) {
    try {
      const v = window.localStorage.getItem("planner:" + key);
      return v === null ? fallback : JSON.parse(v);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      window.localStorage.setItem("planner:" + key, JSON.stringify(value));
    } catch {
      /* navegación privada o almacenamiento bloqueado: se sigue sin recordar */
    }
  },
};

export const isTyping = (el) =>
  !!el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName));

export const prefersReducedMotion = () =>
  window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

export const isDesktop = () => window.matchMedia("(min-width: 900px)").matches;
