import { renderLabel, toPrintCanvas, canvasToRows } from "./label.js";
import { NiimbotBle } from "./niimbot.js";
import { scanBarcode, scanExpiry, takeLastFrame, takeLastDate, takeLastCandidates, readExpiry } from "./scanner.js";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

const state = {
  settings: {}, products: [], logs: [], view: "home",
  dirty: { settings: false, form: false, doc: false }, confirm: null, learnBarcode: null, learnExpiry: null, editing: null, customQty: 1,
};
const printer = new NiimbotBle();

// ---------------------------------------------------------------------------
// Segédek
// ---------------------------------------------------------------------------
const pin = () => sessionStorage.getItem("adminPin") || "";

// Új verzió jelzése: a szerver kódjának hash-e változik frissítéskor (nem töltünk újra magunktól)
let knownVersion = null;
async function checkVersion() {
  try {
    const v = (await (await fetch("/api/version", { cache: "no-store" })).json()).version;
    if (knownVersion === null) knownVersion = v;
    else if (v !== knownVersion) $("#updateBar").classList.remove("hidden");
  } catch { /* offline: a másik jelzés kezeli */ }
}
$("#updateBar").addEventListener("click", async () => {
  if (isDirty() && (await ask({ title: "Mentetlen munka", text: "Elvesznek a mentetlen módosítások.", buttons: ["Maradok", "Frissítek"], kind: "err", danger: 1, cancel: 0 })) !== 1) return;
  location.reload();
});
setInterval(checkVersion, 5 * 60 * 1000);

// Szerver-elérhetőség: hálózati hibánál piros sáv, amíg a /api/settings ping újra sikeres nem lesz (10 s-onként)
let offline = false, offlineTimer = null;
function setOffline(on) {
  if (on === offline) return;
  offline = on;
  $("#offlineBar").classList.toggle("hidden", !on);
  clearInterval(offlineTimer);
  if (on) offlineTimer = setInterval(() => { fetch("/api/settings").then((r) => { if (r.ok) setOffline(false); }).catch(() => {}); }, 10000);
}

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (pin()) headers["X-Admin-Pin"] = pin();
  let body = opts.body;
  if (body && !(body instanceof FormData)) { headers["Content-Type"] = "application/json"; body = JSON.stringify(body); }
  let res;
  try { res = await fetch(path, { method: opts.method || "GET", headers, body }); }
  catch (e) {
    if (e instanceof TypeError) { setOffline(true); throw new Error("Nincs kapcsolat a szerverrel."); }
    throw e;
  }
  if (offline) setOffline(false);
  if (!res.ok) {
    let msg = `A szerver hibát jelzett (${res.status}).`, data = null;
    try {
      const j = data = await res.json();
      msg = Array.isArray(j.detail) ? j.detail.map((d) => d.msg.replace(/^Value error, /, "")).join("; ") : (j.detail || msg);
    } catch { /* nem JSON */ }
    const err = new Error(msg); err.status = res.status; err.data = data; throw err;
  }
  return res.status === 204 ? null : res.json();
}

let toastTimer;
function toast(msg, kind = "ok") {
  const t = $("#toast");
  t.className = `toast ${kind}`;
  $("use", t).setAttribute("href", kind === "err" ? "#i-alert" : "#i-check");
  $(".toast-text", t).textContent = msg || "Hiba történt. Próbáld újra.";
  void t.offsetWidth;            // az animáció újraindításához
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), kind === "err" ? 6500 : 3200);
}
/** Néhány másodpercig látszó „Visszavonás” sáv. onUndo hibáját a hívó kezeli (toast). */
let undoTimer = null, undoFn = null;
const UNDO_MS = 8000;
function hideUndo() { clearTimeout(undoTimer); undoFn = null; $("#undoBar").classList.remove("show"); }
function undoToast(msg, onUndo) {
  const bar = $("#undoBar");
  $(".undo-text", bar).textContent = msg;
  bar.style.setProperty("--undo-ms", `${UNDO_MS}ms`);
  bar.classList.remove("show"); void bar.offsetWidth; bar.classList.add("show");
  undoFn = onUndo;
  clearTimeout(undoTimer);
  undoTimer = setTimeout(hideUndo, UNDO_MS);
}
$("#undoBar .undo-btn").addEventListener("click", async () => {
  const fn = undoFn; hideUndo();
  if (!fn) return;
  try { await fn(); } catch (e) { toast(e?.message || String(e), "err"); }
});

function shake(el) {
  el.classList.remove("shake"); void el.offsetWidth; el.classList.add("shake");
  if (el.matches?.(".input")) { el.classList.add("invalid"); el.addEventListener("input", () => el.classList.remove("invalid"), { once: true }); }
}
function setNum(el, text) {
  text = String(text);
  const old = el.dataset.v || "";
  el.dataset.v = text;
  if (reduceMotion || !old || old === text) { el.textContent = text; return; }
  el.innerHTML = [...text].map((ch, i) => (ch !== old[i] || text.length !== old.length)
    ? `<span class="pop" style="--d:${i * 35}ms">${esc(ch)}</span>` : esc(ch)).join("");
}
function bump(el) { el.classList.remove("bump"); void el.offsetWidth; el.classList.add("bump"); }

const MONTHS = ["jan.", "febr.", "márc.", "ápr.", "máj.", "jún.", "júl.", "aug.", "szept.", "okt.", "nov.", "dec."];
const p2 = (n) => String(n).padStart(2, "0");
// Az idők a szerver (Europe/Budapest) szerint jelennek meg, akkor is, ha a tablet időzónája más.
const TZ_FMT = new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Budapest", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
function bp(d) {
  const o = {}; for (const x of TZ_FMT.formatToParts(d)) o[x.type] = Number(x.value);
  return o;
}
const hm = (d) => { const o = bp(d); return `${p2(o.hour)}:${p2(o.minute)}`; };
const dayKey = (d) => { const o = bp(d); return o.year * 10000 + o.month * 100 + o.day; };
const sameDay = (a, b) => dayKey(a) === dayKey(b);
function fmtShort(iso, ref = new Date()) {
  if (!iso) return "–";
  const d = new Date(iso);
  if (sameDay(d, ref)) return `ma ${hm(d)}`;
  if (sameDay(d, new Date(ref.getTime() + 864e5))) return `holnap ${hm(d)}`;
  const o = bp(d);
  return `${MONTHS[o.month - 1]} ${o.day}. ${hm(d)}`;
}
function fmtFull(iso) {
  if (!iso) return "–";
  const d = new Date(iso);
  const o = bp(d);
  return `${o.year}.${p2(o.month)}.${p2(o.day)}. ${hm(d)}`;
}
function shelfText(p) {
  return [p.shelf_life_days ? `${p.shelf_life_days} nap` : "", p.shelf_life_hours ? `${p.shelf_life_hours} óra` : ""].filter(Boolean).join(" ") || "–";
}
const todayIso = () => { const o = bp(new Date()); return `${o.year}-${p2(o.month)}-${p2(o.day)}`; };

// ---------------------------------------------------------------------------
// Navigáció
// ---------------------------------------------------------------------------
const TAB_OF = { confirm: "home", learn: "home", custom: "home", product: "admin", doc: "log" };
const TAB_INDEX = { home: 0, log: 1, admin: 2, settings: 3 };

/** Van-e mentetlen munka az aktuális nézetben? (U5) */
function isDirty() {
  const c = state.confirm;
  if (state.view === "confirm" && c && !c.done) return c.edited || !!c.nameOverride || ($("#cExpiry").value || "") !== (c.expiry0 || "");
  if (state.view === "settings") return state.dirty.settings;
  if (state.view === "doc") return state.dirty.doc;
  if (state.view === "product" || state.view === "learn") return state.dirty.form;
  return false;
}
function show(view) {
  if (state.view !== view && isDirty()) {
    ask({ title: "Elveted a változtatásokat?", text: "Mentetlen módosítás van ezen a képernyőn.", buttons: ["Maradok", "Elvetem"], kind: "err", danger: 1, cancel: 0 })
      .then((i) => { if (i === 1) { state.dirty.settings = state.dirty.form = state.dirty.doc = false; go(view); } });
    return;
  }
  go(view);
}
function go(view) {
  state.view = view;
  $$(".view").forEach((v) => {
    const on = v.id === `view-${view}`;
    v.classList.toggle("hidden", !on);
    if (on && !reduceMotion) { v.classList.remove("enter"); void v.offsetWidth; v.classList.add("enter"); }
  });
  const tab = TAB_OF[view] || view;
  $$(".tab").forEach((t) => { const on = t.dataset.tab === tab; t.classList.toggle("active", on); t.setAttribute("aria-selected", on); t.tabIndex = on ? 0 : -1; });
  $(".seg-indicator").style.transform = `translateX(${TAB_INDEX[tab] * 100}%)`;
  window.scrollTo({ top: 0, behavior: "instant" });
  if (view === "home") loadToday();
  // érintőképernyőn ne ugorjon fel a billentyűzet; asztali gépen (kézi olvasó) marad az automatikus fókusz
  if (view === "home" && matchMedia("(pointer: fine)").matches) setTimeout(() => $("#manualCode").focus({ preventScroll: true }), 60);
  if (view === "log") loadLog();
  if (view === "admin") openGate("admin", () => renderProdList());
  if (view === "settings") openGate("settings", fillSettingsForm);
}
$$(".tab").forEach((t) => t.addEventListener("click", () => show(t.dataset.tab)));
$(".seg-nav").addEventListener("keydown", (e) => {        // bal/jobb nyíl: tabváltás
  if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
  const tabs = $$(".tab"), i = tabs.indexOf(document.activeElement);
  if (i < 0) return;
  const next = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
  next.focus(); show(next.dataset.tab); e.preventDefault();
});
$$(".js-home").forEach((b) => b.addEventListener("click", () => show("home")));
$$(".js-back").forEach((b) => b.addEventListener("click", () => show("home")));
$$(".js-back-admin").forEach((b) => b.addEventListener("click", () => show("admin")));

// ---------------------------------------------------------------------------
// Nyomtató
// ---------------------------------------------------------------------------
// A telefon (vagy bármely nem a szerveren futó böngésző) nem nyomtat: minden nyomtatás a szerver gépén történik.
const isServerPc = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
const browserBt = () => state.settings.print_mode === "bluetooth" && isServerPc;
function updatePrinterBtn(just = false) {
  const b = $("#printerBtn"), mode = state.settings.print_mode;
  let st = "neutral", label = "Nyomtató";
  if (browserBt()) {
    st = printer.busy ? "busy" : printer.connected ? "on" : "off";
    label = printer.busy ? "Nyomtat…" : printer.connected ? "B1 csatlakozva" : "Csatlakoztatás";
  } else {
    label = { usb: "USB-nyomtató", ble_server: "Szerver Bluetooth", bluetooth: "Szerver Bluetooth", a4: "A4 lap", none: "Nyomtatás kikapcsolva" }[mode] || label;
    const ps = state.printerStatus;      // szerveroldali nyomtatás: a szerver jelzi, ha nem elérhető
    if (ps && ps.mode === mode && ps.state !== "na") { st = ps.state; label = ps.state === "off" ? `Nyomtató: ${ps.text || "nincs kapcsolat"}` : label; }
  }
  b.dataset.state = st;
  b.classList.toggle("just", just);
  $(".label", b).textContent = label;
}
printer.addEventListener("change", () => updatePrinterBtn(printer.connected));

/** Szerveroldali nyomtató (USB / szerver Bluetooth) elérhetősége: a nyomtatás előtt látszik a fejlécben. */
let statusBusy = false;
async function refreshPrinterStatus() {
  const mode = state.settings.print_mode;
  if (statusBusy || browserBt() || !["usb", "ble_server", "bluetooth"].includes(mode)) { state.printerStatus = null; updatePrinterBtn(); return; }
  statusBusy = true;
  try {
    const r = await api("/api/printer/status");
    const was = state.printerStatus?.state;
    state.printerStatus = { ...r, mode };
    if (was === "off" && r.state === "ok") updatePrinterBtn(true);
  } catch { /* a „Nincs kapcsolat” sáv már jelzi */ }
  finally { statusBusy = false; updatePrinterBtn(); }
}
setInterval(() => { if (!document.hidden && ["home", "confirm"].includes(state.view)) refreshPrinterStatus(); }, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshPrinterStatus(); });

$("#printerBtn").addEventListener("click", async () => {
  if (!browserBt()) { toast("A nyomtatás módját a Beállítások fülön állíthatod.", "ok"); return; }
  if (printer.connected) {
    if ((await ask({ title: "Leválasztod a nyomtatót?", text: "", buttons: ["Mégse", "Leválasztom"], danger: 1, cancel: 0 })) === 1) printer.disconnect();
    return;
  }
  try { await printer.connect(); toast("Nyomtató csatlakoztatva"); }
  catch (e) { if (e.name !== "NotFoundError") toast(e?.message || String(e), "err"); }
});

/** Koppintásból hívandó, mielőtt bármi lassú történik (a Bluetooth-választó miatt). */
async function ensurePrinterReady() {
  if (!browserBt() || printer.connected) return;
  if (await printer.reconnect()) return;
  await printer.connect();
}

// --- A4 matricalap: a szerver állítja össze és nyomtatja a gépén; a következő szabad helyet is a szerver tárolja ---
const a4Next = () => (parseInt(state.settings.a4_next || "0", 10) || 0) + 1;
function a4Show() { const el = $("#a4Next"); if (el) el.textContent = String(a4Next()); }
$("#a4Reset")?.addEventListener("click", async () => {
  try { const r = await withPin(() => api("/api/print-a4/reset", { method: "POST" }), "A lapszámláló nullázásához vezetői PIN kell."); state.settings.a4_next = String(r.a4_next); a4Show(); }
  catch (e) { toast(e?.message || String(e), "err"); }
});

/** Kinyomtatja a sorokat; onProgress 0..1. false = a nyomtatás ki van kapcsolva. */
async function printLines(lines, qty, onProgress = () => {}, target = {}) {
  const s = state.settings;
  if (s.print_mode === "none") return false;
  if (s.print_mode === "a4") {
    onProgress(0.3);
    const cv = renderLabel(document.createElement("canvas"), lines, s);
    const r = await api("/api/print-a4", { method: "POST", body: { image: cv.toDataURL("image/png"), quantity: qty, ...target } });
    state.settings.a4_next = String(r.a4_next); a4Show();
    onProgress(1);
    return r.message || true;          // A4: a lap a nyomtatási sorba került (a tényleges nyomtatást nem tudjuk ellenőrizni)
  }
  const pc = toPrintCanvas(renderLabel(document.createElement("canvas"), lines, s), s);
  if (browserBt()) {
    updatePrinterBtn();
    try { await printer.print(canvasToRows(pc), qty, Number(s.print_density || 3), onProgress); }
    finally { updatePrinterBtn(); }
  } else {
    onProgress(0.3);
    await api("/api/print-image", { method: "POST", body: { image: pc.toDataURL("image/png"), quantity: qty, ...target } });
    onProgress(1);
  }
  return true;
}

function swapIcon(btn, id) {
  const use = $("use", btn);
  if (!use || use.getAttribute("href") === id) return;
  const svg = use.closest("svg");
  if (reduceMotion) { use.setAttribute("href", id); return; }
  svg.classList.add("swap-out");
  setTimeout(() => { use.setAttribute("href", id); svg.classList.remove("swap-out"); svg.classList.add("swap-in"); setTimeout(() => svg.classList.remove("swap-in"), 260); }, 140);
}
function setBtnProgress(btn, p, text) {
  $(".progress", btn).style.width = `${Math.round(p * 100)}%`;
  if (text) $(".btn-text", btn).textContent = text;
}

// ---------------------------------------------------------------------------
// Főképernyő
// ---------------------------------------------------------------------------
async function loadProducts() {
  state.products = await api("/api/products");
  // kedvencek elöl: az elmúlt 30 nap kiolvasztásai szerint (azonos számnál az eredeti sorrend marad)
  const quick = state.products.filter((p) => p.is_quick_button)
    .map((p, i) => [p, i]).sort((a, b) => (b[0].use_count || 0) - (a[0].use_count || 0) || a[1] - b[1]).map((x) => x[0]);
  loadRecent();
  $("#quickGrid").innerHTML = quick.length ? quick.map((p, i) =>
    `<button type="button" class="chip" data-pid="${p.id}" style="--i:${i}" title="${esc(p.name)}: ${p.thaw_hours ? `${p.thaw_hours} ó` : "azonnal"} → ${esc(shelfText(p))}">${esc(p.name)}</button>`
  ).join("") : `<div class="empty">Nincs gyorsgomb. A Termékek fülön kapcsolhatod be.</div>`;
}
/** „Mint legutóbb”: az elmúlt 2 nap kiolvasztásai (termék + darabszám); egy koppintás a megerősítő képernyőre visz. */
async function loadRecent() {
  try {
    state.recent = await api("/api/logs/recent?days=2");
  } catch { state.recent = []; }
  $("#recentBox").classList.toggle("hidden", !state.recent.length);
  $("#recentGrid").innerHTML = state.recent.map((r, i) =>
    `<button type="button" class="chip" data-recent="${i}" style="--i:${i}" title="Legutóbb: ${fmtShort(r.last_at)}">${esc(r.product_name)}<span class="chip-n">× ${r.quantity}</span></button>`).join("");
}
$("#recentGrid").addEventListener("click", (e) => {
  const b = e.target.closest("[data-recent]");
  const r = b && state.recent[Number(b.dataset.recent)];
  const p = r && state.products.find((x) => x.id === r.product_id);
  if (p) openConfirm(p, { qty: r.quantity }); else if (r) toast("Ez a termék már nem létezik.", "err");
});
$("#quickGrid").addEventListener("click", (e) => {
  const b = e.target.closest("[data-pid]");
  if (b) openConfirm(state.products.find((p) => p.id === Number(b.dataset.pid)));
});

async function handleCode(raw) {
  if (!raw) return;
  try {
    const r = await api("/api/parse-barcode", { method: "POST", body: { code: raw } });
    if (r.product) {
      // kapcsolható (alapból ki): beolvasás után darabszám-kérdés, egyébként közvetlenül a megerősítő képernyő
      let qty = 1;
      if (state.settings.ask_qty_on_scan === "1") {
        const pick = await ask({ title: "Mennyit veszel ki?", text: r.product.name, buttons: ["Tovább", "Mégse"],
          input: { type: "number", inputmode: "numeric", placeholder: "Darab", value: "1", min: 1, max: 99 } });
        if (pick !== 0) return;
        qty = Math.max(1, Math.min(99, Math.floor(Number(askValue)) || 1));
      }
      openConfirm(r.product, { barcode: r.code, factoryExpiry: r.factory_expiry, uncertain: r.expiry_uncertain, qty });
    }
    else openLearn(r.code, r.factory_expiry);
  } catch (e) { toast(e?.message || String(e), "err"); }
}
$("#scanBtn").addEventListener("click", async () => {
  try { const code = await scanBarcode(); if (code) handleCode(code); }
  catch (e) { toast(e?.message || String(e), "err"); }
});
// Kézi (billentyűzet-emulációs) olvasó: ha nem beviteli mezőben gyors egymásutánban számjegyek jönnek, majd Enter, az vonalkód.
(() => {
  let buf = "", last = 0;
  document.addEventListener("keydown", (e) => {
    if (state.view !== "home" || e.ctrlKey || e.altKey || e.metaKey || document.querySelector("dialog[open]")) return;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "")) return;
    const now = performance.now();
    if (now - last > 100) buf = "";
    last = now;
    if (/^[0-9A-Za-z]$/.test(e.key)) buf += e.key;
    else if (e.key === "Enter" && buf.length >= 6) { e.preventDefault(); const code = buf; buf = ""; handleCode(code); }
  });
})();
$("#manualForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = $("#manualCode").value.trim(); $("#manualCode").value = "";
  handleCode(v);
});

// ---------------------------------------------------------------------------
// Megerősítés
// ---------------------------------------------------------------------------
async function openConfirm(product, { barcode = null, factoryExpiry = null, uncertain = false, qty = 1, nameOverride = null } = {}) {
  if (!product) return;
  let preview;
  try { preview = await api("/api/thaw/preview", { method: "POST", body: { product_id: product.id, factory_expiry: factoryExpiry || null } }); }
  catch (e) { toast(e?.message || String(e), "err"); return; }
  state.confirm = { product: preview.product, preview, qty, expiry0: factoryExpiry || "", done: false, uncertain, labelLines: preview.label_lines, edited: false, barcode, nameOverride };
  $("#cName").textContent = nameOverride || product.name;
  $("#cSeq").textContent = `#${preview.thaw_code}`;
  $("#cNameInput").value = nameOverride || product.name; $("#cNameInput").classList.toggle("hidden", !nameOverride);
  $("#cNameErr").classList.add("hidden");
  if (nameOverride) {   // a szerkesztetlen matricán az átírt név is látszik
    state.confirm.curName = nameOverride;
    state.confirm.labelLines = state.confirm.labelLines.map((l, i) => (i === 0 ? l.replace(product.name, nameOverride) : l));
  }
  $("#cPending").classList.toggle("hidden", preview.product.approved !== false);
  $("#cExpiry").value = factoryExpiry || "";
  clearTimeout(expTimer); expTimer = null;
  showPreviewTimes();
  setSuggest(null);
  if (product.require_factory_expiry && !factoryExpiry && barcode) autoExpiry(product);   // beolvasás után a lejáratot is magától keresi
  $("#cExpReq").classList.toggle("hidden", !product.require_factory_expiry);
  $("#cExpWarn").classList.toggle("hidden", !uncertain);
  $("#cQty").textContent = String(qty); $("#cQty").dataset.v = String(qty);
  $("#cLinesEdit").classList.add("hidden");
  $("#view-confirm .printer-stage").classList.remove("printing");
  resetSaveBtn();
  show("confirm");
  drawConfirm();
  $("#cCanvas").scrollIntoView({ block: "nearest" });
  if (preview.expiry_error) toast(preview.expiry_error, "err");
}
function showPreviewTimes() {
  const p = state.confirm.preview;
  $("#cRemoved").textContent = fmtShort(p.removed_at);
  $("#cThawed").textContent = fmtShort(p.label_thawed_at || p.thawed_at);
  $("#cConsume").textContent = fmtShort(p.label_consume_until || p.consume_until);
  $("#cExpCap").classList.toggle("hidden", !p.capped_by_factory || !!p.expiry_error);
  $("#cExpErr").classList.toggle("hidden", !p.expiry_error);
  $("#cExpErr").textContent = p.expiry_error || "";
}
/** A gyári lejárat rövidítheti a határidőt: minden változása után új előnézet kell a szervertől. */
let expTimer = null, expReq = 0;
function expiryChanged() { clearTimeout(expTimer); expTimer = setTimeout(refreshPreview, 200); }
async function refreshPreview() {
  clearTimeout(expTimer); expTimer = null;
  const c = state.confirm, req = ++expReq;
  if (!c || c.done) return;
  let p;
  try { p = await api("/api/thaw/preview", { method: "POST", body: { product_id: c.product.id, factory_expiry: $("#cExpiry").value || null } }); }
  catch (e) { toast(e?.message || String(e), "err"); return; }
  if (req !== expReq || c !== state.confirm || c.done) return;
  const old = c.preview, name = c.curName || c.product.name;
  const named = (lines) => lines.map((l, i) => (i === 0 ? l.replace(c.product.name, name) : l));
  const before = named(old.label_lines), after = named(p.label_lines);
  if (c.edited && before.length !== after.length) { c.edited = false; toast("A matrica szövege visszaállt az eredetire.", "err"); }
  if (!c.edited) c.labelLines = after;
  else {     // a kézzel átírt szöveg marad, csak a dátum és a sorszám frissül benne
    const gy = (x) => (x.factory_expiry ? `${x.factory_expiry.replaceAll("-", ".")}.` : "");
    const pairs = [[old.fog, p.fog], [gy(old), gy(p)], [`#${old.thaw_code}`, `#${p.thaw_code}`]].filter(([a, b]) => a && b);
    c.labelLines = c.labelLines.map((l, i) => (l === before[i] ? after[i] : pairs.reduce((s, [a, b]) => s.replace(a, b), l)));
  }
  c.preview = p;
  $("#cSeq").textContent = `#${p.thaw_code}`;
  showPreviewTimes(); drawConfirm();
  if (!$("#cLinesEdit").classList.contains("hidden")) {
    $$("#cLinesEdit input").forEach((inp, i) => { inp.value = c.labelLines[i] || ""; });
    lockDateLines();
  }
}
// A kamerával olvasott lejárat csak javaslat: a mentés előtt meg kell erősíteni.
function setSuggest(date, cands = null) {
  if (state.confirm) state.confirm.expiryPending = !!date;
  $("#cExpSuggest").classList.toggle("hidden", !date);
  const many = date && cands && cands.length > 1;
  if (date) $("#cExpSugText").textContent = many ? "Több dátum is látszik, válaszd ki a lejáratot:" : `Lejárat: ${date.replaceAll("-", ".")}.`;
  const box = $("#cExpCands");
  box.classList.toggle("hidden", !many);
  box.innerHTML = many ? cands.map((d) => `<button type="button" class="btn btn-quiet btn-sm${d === date ? " on" : ""}" data-cand="${esc(d)}">${esc(d.replaceAll("-", "."))}.</button>`).join("") : "";
}
function suggestExpiry(date, cands = null) { $("#cExpiry").value = date; setSuggest(date, cands); expiryChanged(); }
$("#cExpCands").addEventListener("click", (e) => {
  const b = e.target.closest("[data-cand]");
  if (!b) return;
  $("#cExpiry").value = b.dataset.cand;
  $$("#cExpCands [data-cand]").forEach((x) => x.classList.toggle("on", x === b));
  expiryChanged();
});
$("#cExpYes").addEventListener("click", () => setSuggest(null));
$("#cExpNo").addEventListener("click", () => { $("#cExpiry").value = ""; setSuggest(null); expiryChanged(); });
$("#cExpiry").addEventListener("input", () => { setSuggest(null); expiryChanged(); });
$("#cExpScan").addEventListener("click", async () => {
  try { const d = await scanExpiry(); if (d) suggestExpiry(d, takeLastCandidates()); } catch (e) { toast(e?.message || String(e), "err"); }
});

// Beolvasás után megnyitja a kamerát a lejárathoz (Mégse-vel kihagyható).
async function autoExpiry(product) {
  const still = () => state.confirm?.product.id === product.id && !state.confirm.done && !$("#cExpiry").value;
  takeLastFrame();
  const found = takeLastDate();       // ha a vonalkód olvasása közben a lejárat is látszott, nem nyitjuk meg újra a kamerát
  if (found && still()) { suggestExpiry(found, takeLastCandidates()); return; }
  if (!still()) return;
  try { const d = await scanExpiry(); if (d && still()) suggestExpiry(d, takeLastCandidates()); } catch (e) { toast(e?.message || String(e), "err"); }
}

function drawConfirm() { renderLabel($("#cCanvas"), state.confirm.labelLines, state.settings); }
function resetSaveBtn() { const b = $("#cSave"); b.disabled = false; $("use", b).setAttribute("href", "#i-print"); setBtnProgress(b, 0, "Mentés és nyomtatás"); }

$("#cRename").addEventListener("click", () => {
  const i = $("#cNameInput"); i.classList.toggle("hidden");
  if (!i.classList.contains("hidden")) { i.focus(); i.select(); }
});
// A szerver ugyanezt ellenőrzi (egyszerűsítve); itt csak azonnali visszajelzés.
const NAME_DATE_RE = /\d{4}\s*[.\-/]\s*\d{1,2}|\d{1,2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*\d{4}|\d{1,2}:\d{2}|\d{1,2}\.\s?\d{1,2}\./;
$("#cNameInput").addEventListener("input", (e) => {
  const c = state.confirm, name = e.target.value.trim();
  const bad = NAME_DATE_RE.test(name);
  $("#cNameErr").classList.toggle("hidden", !bad);
  e.target.setAttribute("aria-invalid", bad ? "true" : "false");
  if (bad) { shake(e.target); return; }     // az előnézet és a mentendő név a legutóbbi érvényes marad
  c.nameOverride = name || null;
  $("#cName").textContent = name || c.product.name;
  // szerkesztetlen matricán az átírt név a matricára is rákerül (a szerver ugyanígy építi a sorokat)
  if (!c.edited) {
    const prev = c.curName || c.product.name, next = name || c.product.name;
    c.labelLines = c.labelLines.map((l, i) => (i === 0 ? l.replace(prev, next) : l));
    c.curName = next;
    drawConfirm();
  }
});
/** A határidőt (és gyári lejáratot) tartalmazó sor nem írható át a matricán. */
function lockDateLines() {
  const c = state.confirm, fog = c.preview.fog, gy = $("#cExpiry").value ? $("#cExpiry").value.replaceAll("-", ".") + "." : "";
  let locked = false;
  $$("#cLinesEdit input").forEach((inp) => {
    const ro = !!inp.value && ((fog && inp.value.includes(fog)) || (gy && inp.value.includes(gy)));
    inp.readOnly = ro; locked ||= ro;
  });
  // a szerver által épített sorokon túli mezők le vannak tiltva (új sor nem adható a matricához)
  const n = Math.max(1, c.preview.label_lines.length);
  $$("#cLinesEdit input").forEach((inp, i) => { inp.disabled = i >= n; });
  $("#cLinesNote").classList.toggle("hidden", !locked);
}
$("#cCanvas").addEventListener("click", () => {
  const box = $("#cLinesEdit");
  box.classList.toggle("hidden");
  $$("input", box).forEach((inp, i) => { inp.value = state.confirm.labelLines[i] || ""; });
  lockDateLines();
  if (!box.classList.contains("hidden")) $("input:not([readonly])", box)?.focus();
});
$$("#cLinesEdit input").forEach((inp) => inp.addEventListener("input", () => {
  state.confirm.labelLines = $$("#cLinesEdit input").map((i) => i.value);
  state.confirm.edited = true; drawConfirm();
}));
$("#cLinesReset").addEventListener("click", () => {
  state.confirm.labelLines = state.confirm.preview.label_lines; state.confirm.edited = false;
  $$("#cLinesEdit input").forEach((inp, i) => { inp.value = state.confirm.labelLines[i] || ""; });
  lockDateLines();
  drawConfirm();
});
$$("[data-qty]").forEach((b) => b.addEventListener("click", () => {
  state.confirm.qty = Math.max(1, Math.min(99, state.confirm.qty + Number(b.dataset.qty)));
  setNum($("#cQty"), state.confirm.qty);
}));

/** Saját párbeszédablak a böngésző confirm() helyett. Visszaadja a választott gomb indexét. */
let askValue = "";
function ask({ title, text, buttons, kind = "ok", input = null, danger = null, cancel = null }) {
  return new Promise((resolve) => {
    const d = document.createElement("dialog");
    d.className = `modal ${kind}`;
    d.innerHTML = `<svg class="ico modal-ico"><use href="${kind === "err" ? "#i-alert" : "#i-check"}"/></svg>
      <h2>${esc(title)}</h2><p>${esc(text || "")}</p>
      ${input ? `<input class="input ${input.type ? "pin " : ""}modal-input" type="${input.type || "text"}" ${input.maxlength ? `maxlength="${input.maxlength}"` : ""} inputmode="${input.inputmode || "text"}" placeholder="${esc(input.placeholder || "")}" value="${esc(input.value || "")}" ${input.min != null ? `min="${input.min}" max="${input.max}"` : ""} aria-label="${esc(input.placeholder || title)}">` : ""}
      <div class="modal-actions">${buttons.map((b, i) => `<button type="button" class="btn ${i === danger ? "btn-danger" : i === (danger === 0 ? 1 : 0) ? "btn-go" : "btn-quiet"}" data-i="${i}">${esc(b)}</button>`).join("")}</div>`;
    let done = false;
    const close = (i) => { if (done) return; done = true; askValue = $(".modal-input", d)?.value || ""; d.close(); d.remove(); resolve(i); };
    d.addEventListener("click", (e) => { const b = e.target.closest("[data-i]"); if (b) close(Number(b.dataset.i)); });
    d.addEventListener("cancel", (e) => { e.preventDefault(); close(cancel ?? buttons.length - 1); });
    document.body.appendChild(d);
    d.showModal();
    ($(".modal-input", d) || $("[data-i]", d)).focus();
  });
}

/** Nyitott naplófájl: a módosítás elmentve, a Word/Excel a következő kiolvasztáskor magától frissül. */
const docLater = (r) => (r.documents?.errors?.length ? ". A havi fájl most nem írható (nyitva van?), a következő kiolvasztáskor frissül." : "");

$("#cSave").addEventListener("click", async () => {
  const c = state.confirm, btn = $("#cSave");
  if (c.product.require_factory_expiry && !$("#cExpiry").value) {
    toast("Add meg a gyári lejáratot.", "err"); shake($("#cExpiry")); $("#cExpiry").focus(); return;
  }
  if (c.expiryPending) { toast("Erősítsd meg a lejáratot.", "err"); shake($("#cExpSuggest")); return; }
  if (expTimer) await refreshPreview();       // az épp beírt lejárat még nem ért vissza a szervertől
  if (c.preview.expiry_error) { toast(c.preview.expiry_error, "err"); shake($("#cExpiry")); return; }
  if (!$("#cNameErr").classList.contains("hidden")) { toast("A név nem tartalmazhat dátumot.", "err"); $("#cNameInput").focus(); return; }
  let skipPrint = false;
  try { await ensurePrinterReady(); }
  catch (e) {
    const why = e.name === "NotFoundError" ? "Nincs nyomtató kiválasztva." : e.message;
    const choice = await ask({ title: "A nyomtató nem érhető el", text: `${why} Mentsem nyomtatás nélkül?`, buttons: ["Mentés nyomtatás nélkül", "Mégse"], kind: "err" });
    if (choice !== 0) return;
    skipPrint = true;
  }

  btn.disabled = true;
  setBtnProgress(btn, 0.08, "Mentés…");
  const expiry = $("#cExpiry").value || null;
  let res;
  try {
    res = await api("/api/thaw", { method: "POST", body: {
      product_id: c.product.id, quantity: c.qty, factory_expiry: expiry,
      name_override: c.nameOverride, barcode: c.barcode,
      label_lines: c.edited ? c.labelLines : null, preview_code: c.preview.thaw_code, preview_fog: c.preview.fog,
    } });
  } catch (e) {
    resetSaveBtn();
    if (e.status === 409 && e.data?.preview) {
      await ask({ title: "Változott az adat", text: e.message, buttons: ["Rendben"], kind: "err" });
      await openConfirm(c.product, { barcode: c.barcode, factoryExpiry: expiry, qty: c.qty, uncertain: c.uncertain, nameOverride: c.nameOverride });   // csak a szerkesztett sorok vesznek el
      return;
    }
    toast(e?.message || String(e), "err"); return;
  }

  c.done = true;     // elmentve: a nézet elhagyásakor nincs elveszhető munka
  // a végleges sorszámmal rajzoljuk újra, és „kifut” a matrica a résből
  state.confirm.labelLines = res.label_lines; drawConfirm();
  $("#cSeq").textContent = `#${res.log.thaw_code}`;
  const stage = $("#view-confirm .printer-stage");
  stage.classList.remove("printing"); void stage.offsetWidth; stage.classList.add("printing");

  const docErr = res.documents?.errors?.length ? ` Napló: ${res.documents.errors.join(" ")}` : "";
  const label = `${res.log.product_name} #${res.log.thaw_code}`;
  let outcome;
  for (;;) {                                   // hibánál újrapróbálható
    let printed = false, printErr = null;
    try {
      setBtnProgress(btn, 0.15, "Nyomtatás…");
      printed = skipPrint ? false : await printLines(res.label_lines, c.qty, (p) => setBtnProgress(btn, 0.15 + p * 0.85, `Nyomtatás… ${Math.round(p * 100)}%`), { log_id: res.log.id });
    } catch (e) { printErr = e; }
    if (!printErr) {
      setBtnProgress(btn, 1, printed ? "Elküldve" : "Mentve"); swapIcon(btn, "#i-check");
      outcome = await ask({
        title: printed ? (printed === true ? "Nyomtatás elküldve" : "Lap a nyomtatási sorban") : "Mentve",
        text: `${label}${printed ? "" : skipPrint ? " (nyomtatás nélkül, a Naplóból nyomtatható)" : " (a nyomtatás ki van kapcsolva)"}.${typeof printed === "string" ? ` ${printed}` : ""}${res.log.capped_by_factory ? " A gyári lejárat miatt rövidebb a határidő." : ""}${docErr}`,
        buttons: ["Még egy ilyet", "Főmenü"], kind: docErr ? "err" : "ok" });
      break;
    }
    const again = await ask({ title: "Mentve, de nem nyomtatott", text: `${label}: ${printErr.message}`, buttons: ["Újrapróbálom", "Főmenü"], kind: "err" });
    if (again !== 0) { outcome = 1; break; }
  }
  await loadProducts();
  if (outcome === 0) {
    const fresh = state.products.find((p) => p.id === c.product.id) || c.product;
    await openConfirm(fresh, { barcode: c.barcode, factoryExpiry: expiry });
  } else show("home");
  undoToast(`Rögzítve: ${label}`, async () => {
    const reasons = ["Rossz termék", "Rossz darabszám", "Teszt", "Egyéb"];
    const pick = await ask({ title: "Miért vonod vissza?", text: `${label} a naplóban visszavontként marad meg.`, buttons: [...reasons, "Mégse"], kind: "err", cancel: reasons.length });
    if (pick >= reasons.length) return;
    const r = await api(`/api/logs/${res.log.id}/undo`, { method: "POST", body: { token: res.undo_token, reason: reasons[pick] } });
    toast(`${label} visszavonva. Ha van kinyomtatott matricája, dobd ki${docLater(r)}`, docLater(r) ? "err" : "ok");
    await loadProducts(); loadToday();
    if (state.view === "confirm" && state.confirm?.product.id === c.product.id) await openConfirm(state.products.find((p) => p.id === c.product.id) || c.product, { barcode: c.barcode, factoryExpiry: expiry, qty: c.qty });
  });
});

// ---------------------------------------------------------------------------
// Termék űrlap (új vonalkód + admin)
// ---------------------------------------------------------------------------
function productFormHtml(p, { learn = false } = {}) {
  const v = (k, d = "") => esc(p?.[k] ?? d);
  const chk = (k, d = false) => ((p?.[k] ?? d) ? "checked" : "");
  const base = p?.shelf_life_base || "thawed";
  return `
    <label class="field full"><span>Termék neve</span><input class="input" name="name" required maxlength="100" value="${v("name")}" placeholder="pl. Hotdog kifli"></label>
    <label class="field"><span>Kiolvadási idő (óra)</span><input class="input" name="thaw_hours" type="number" min="0" max="240" step="0.25" value="${v("thaw_hours", 8)}"></label>
    <div class="field"><span>Fogyasztható</span>
      <div class="row-wrap"><input class="input" name="shelf_life_days" type="number" min="0" max="730" value="${v("shelf_life_days", 10)}" style="max-width:96px" aria-label="nap"> nap
      <input class="input" name="shelf_life_hours" type="number" min="0" max="8760" value="${v("shelf_life_hours", 0)}" style="max-width:96px" aria-label="óra"> óra</div></div>
    <div class="field full"><span>A fogyaszthatóság számítása</span>
      <div class="seg">
        <label><input type="radio" name="shelf_life_base" value="thawed" ${base === "thawed" ? "checked" : ""}><span>A kiolvadástól</span></label>
        <label><input type="radio" name="shelf_life_base" value="removed" ${base === "removed" ? "checked" : ""}><span>A kivételtől</span></label>
      </div></div>
    <label class="field"><span>Kategória</span><input class="input" name="category" list="catList" value="${v("category", "Egyéb")}"></label>
    <label class="field"><span>Vonalkód</span>
      <div class="row-wrap"><input class="input grow" name="barcode" value="${v("barcode")}" placeholder="Nem kötelező">
      ${learn ? "" : `<button type="button" class="icon-btn js-scan-field" aria-label="Vonalkód beolvasása"><svg class="ico"><use href="#i-scan"/></svg></button>`}</div></label>
    <label class="switch"><input type="checkbox" name="is_quick_button" ${chk("is_quick_button", learn)}><span class="track"></span>Gyorsgomb a kezdőképernyőn</label>
    <label class="switch"><input type="checkbox" name="require_factory_expiry" ${chk("require_factory_expiry")}><span class="track"></span>Gyári lejárat kötelező</label>
    ${learn ? "" : `
    <label class="field"><span>Következő sorszám</span><input class="input" name="seq_next" type="number" min="1" max="999999" value="${v("seq_next", 1)}" data-orig="${v("seq_next", 1)}"></label>
    <label class="field"><span>Napló-csoport</span><select class="input" name="log_group">${[["", "—"], ["wrap", "Pizza wrap"], ["kolbasz", "Grillkolbász"], ["kifli", "Kifli / panini"], ...(p?.log_group && !["wrap", "kolbasz", "kifli"].includes(p.log_group) ? [[p.log_group, p.log_group]] : [])].map(([k, t]) => `<option value="${k}" ${v("log_group") === k ? "selected" : ""}>${t}</option>`).join("")}</select></label>
    <label class="field"><span>Betűjel a naplóban</span><input class="input" name="log_prefix" maxlength="10" value="${v("log_prefix")}" placeholder="pl. K, XXL M, F"></label>
    <label class="field"><span>Sorrend a listában</span><input class="input" name="sort_order" type="number" value="${v("sort_order", 0)}"></label>
    <label class="field full"><span>Saját matricaszöveg</span>
      <input class="input" name="custom_label_text" maxlength="300" value="${v("custom_label_text")}" placeholder="#{kod} | {nev} | {fog}">
      <small class="muted">Helyőrzők: {kod} {nev} {kategoria} {fog} {kiolv} {kivet} {gyari} {db} · új sor: |</small></label>
    <label class="field full"><span>Külön napló-sablon</span><input class="input" name="template_name" value="${v("template_name")}" placeholder="pl. kifli"></label>`}
    <datalist id="catList">${[...new Set(state.products.map((x) => x.category))].map((c) => `<option value="${esc(c)}">`).join("")}</datalist>
    <button type="submit" class="btn btn-go full">${learn ? "Mentés és tovább" : p?.approved === false ? "Mentés és jóváhagyás" : "Mentés"}</button>
    ${!learn && p?.id ? `<button type="button" class="btn btn-danger full js-delete">Termék törlése</button>` : ""}`;
}

function readProductForm(form) {
  const f = new FormData(form);
  const num = (k, d = 0) => (f.get(k) === null || f.get(k) === "" ? d : Number(f.get(k)));
  const out = {
    name: f.get("name"), category: f.get("category") || "Egyéb", barcode: f.get("barcode") || null,
    thaw_hours: num("thaw_hours"), shelf_life_days: num("shelf_life_days"), shelf_life_hours: num("shelf_life_hours"),
    shelf_life_base: f.get("shelf_life_base") || "thawed",
    is_quick_button: f.get("is_quick_button") === "on", require_factory_expiry: f.get("require_factory_expiry") === "on",
    custom_label_text: f.get("custom_label_text") || null, template_name: f.get("template_name") || null,
    sort_order: num("sort_order"),
    log_group: f.get("log_group") || null, log_prefix: f.get("log_prefix") || null,
  };
  // a sorszám csak akkor megy a kérésbe, ha a felhasználó tényleg átírta (különben felülírná a közben nőtt számlálót)
  const sn = form.elements.seq_next;
  if (sn && sn.value && sn.value !== sn.dataset.orig) {
    out.seq_next = num("seq_next", 1); out.seq_next_expected = Number(sn.dataset.orig);
  }
  return out;
}

$("#productForm").addEventListener("input", () => { state.dirty.form = true; });
$("#learnForm").addEventListener("input", () => { state.dirty.form = true; });
function openLearn(code, factoryExpiry) {
  state.dirty.form = false;
  state.learnBarcode = code; state.learnExpiry = factoryExpiry;
  $("#learnForm").innerHTML = productFormHtml({ barcode: code }, { learn: true });
  show("learn");
  setTimeout(() => $("#learnForm").elements.name.focus(), 60);
}
$("#learnForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const p = await api("/api/products", { method: "POST", body: readProductForm(e.target) });
    state.dirty.form = false;
    await loadProducts();
    toast(p.approved ? `${p.name} felvéve` : `${p.name} felvéve, jóváhagyásra vár`);
    openConfirm(p, { barcode: state.learnBarcode, factoryExpiry: state.learnExpiry });
  } catch (err) { toast(err.message, "err"); }
});

// ---------------------------------------------------------------------------
// Egyedi matrica
// ---------------------------------------------------------------------------
const customLines = () => [$("#xL1").value, $("#xL2").value, $("#xL3").value];
const drawCustom = () => renderLabel($("#xCanvas"), customLines(), state.settings);
$("#customBtn").addEventListener("click", () => {
  state.customQty = 1; $("#xQty").textContent = "1"; $("#xQty").dataset.v = "1";
  setBtnProgress($("#xPrint"), 0, "Nyomtatás");
  show("custom"); drawCustom(); setTimeout(() => $("#xL1").focus(), 60);
});
["#xL1", "#xL2", "#xL3"].forEach((s) => $(s).addEventListener("input", drawCustom));
$$("[data-xqty]").forEach((b) => b.addEventListener("click", () => {
  state.customQty = Math.max(1, Math.min(99, state.customQty + Number(b.dataset.xqty)));
  setNum($("#xQty"), state.customQty);
}));
/** Vezetői PIN-t igénylő hívás: 401 esetén PIN-t kér, és egyszer újrapróbálja. */
async function withPin(call, why = "Egyedi matrica nyomtatásához PIN kell.") {
  try { return await call(); }
  catch (e) {
    if (e.status !== 401) throw e;
    const r = await ask({ title: "Vezetői PIN", text: why, buttons: ["Belépés", "Mégse"], input: { type: "password", inputmode: "numeric", placeholder: "PIN-kód" } });
    if (r !== 0) { const err = new Error("Megszakítva."); err.name = "NotFoundError"; throw err; }
    sessionStorage.setItem("adminPin", askValue);
    try { return await call(); } catch (e2) { if (e2.status === 401) sessionStorage.removeItem("adminPin"); throw e2; }
  }
}
$("#xPrint").addEventListener("click", async () => {
  const btn = $("#xPrint");
  if (!customLines().some((l) => l.trim())) { toast("Írj be legalább egy sort.", "err"); shake($("#xL1")); return; }
  try {
    await ensurePrinterReady();
    // naplózás (vezetői PIN-nel) még a nyomtatás előtt; a szerver elutasítja a határidős szöveget
    const saved = await withPin(() => api("/api/custom-print", { method: "POST", body: { lines: customLines(), quantity: state.customQty } }));
    btn.disabled = true;
    const stage = $("#view-custom .printer-stage");
    stage.classList.remove("printing"); void stage.offsetWidth; stage.classList.add("printing");
    const ok = await printLines(saved.lines, state.customQty, (p) => setBtnProgress(btn, p, `Nyomtatás… ${Math.round(p * 100)}%`), { custom_print_id: saved.id });
    toast(typeof ok === "string" ? ok : ok ? "Kinyomtatva" : "A nyomtatás ki van kapcsolva.", ok ? "ok" : "err");
  } catch (e) { if (e.name !== "NotFoundError") toast(e?.message || String(e), "err"); }
  btn.disabled = false; setBtnProgress(btn, 0, "Nyomtatás");
});

// ---------------------------------------------------------------------------
// Napló
// ---------------------------------------------------------------------------
/** Közelgő / lejárt határidő: 3 órán belül „hamarosan”, utána „lejárt”. */
function dueState(iso) {
  const mins = Math.round((new Date(iso) - Date.now()) / 60000);
  if (mins <= 0) return { cls: "expired", text: "Lejárt" };
  if (mins <= 180) return { cls: "soon", text: mins >= 60 ? `${Math.floor(mins / 60)} ó ${mins % 60} p` : `${mins} perc` };
  return null;
}
const logRow = (l) => { const due = l.label_consume_until || l.consume_until, ds = l.voided_at ? null : dueState(due); return `
      <div class="row${ds ? ` due-${ds.cls}` : ""}${l.voided_at ? " voided" : ""}" data-log="${l.id}">
        <span class="code">#${esc(l.thaw_code)}</span>
        <span class="grow"><b><span class="log-name">${esc(l.product_name)}</span>${l.quantity > 1 ? `<span class="badge">${l.quantity} db</span>` : ""}${l.voided_at ? `<span class="badge">visszavonva ${hm(new Date(l.voided_at))}</span>` : ""}</b>
          <span class="meta">Kivéve ${fmtShort(l.removed_at)} · kiolvad ${fmtShort(l.label_thawed_at || l.thawed_at)}${l.waste_qty ? ` · selejt ${l.waste_qty} db` : ""}</span><br>
          <span class="meta">Fogy.: <span class="due-txt">${fmtFull(due)}</span>${ds ? `<span class="due-chip ${ds.cls}">${ds.text}</span>` : ""}${l.factory_expiry ? ` · gyári: ${esc(l.factory_expiry.replaceAll("-", "."))}.` : ""}</span>
          ${l.note ? `<br><span class="meta">Megjegyzés: ${esc(l.note)}</span>` : ""}</span>
        <span class="row-btns"><button type="button" class="icon-btn" data-note="${l.id}" aria-label="Megjegyzés: ${esc(l.product_name)} #${esc(l.thaw_code)}"><svg class="ico"><use href="#i-pen"/></svg></button>
        ${l.voided_at ? "" : `<button type="button" class="icon-btn" data-reprint="${l.id}" aria-label="Újranyomtatás: ${esc(l.product_name)} #${esc(l.thaw_code)}"><svg class="ico"><use href="#i-print"/></svg></button>`}</span>
      </div>`; };
const activeRow = (l) => logRow(l).replace(/<\/div>\s*$/, `
        <div class="row-actions">
          <button type="button" class="btn btn-quiet btn-sm" data-close="used" data-id="${l.id}">Elfogyott</button>
          <button type="button" class="btn btn-danger btn-sm" data-close="discarded" data-id="${l.id}">Kidobva</button>
        </div></div>`);
function animateNum(el, to) {
  const from = Number(el.dataset.v || 0); el.dataset.v = String(to);
  if (reduceMotion || from === to) { el.textContent = String(to); return; }
  const t0 = performance.now(), dur = 550;
  const step = (t) => { const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3); el.textContent = String(Math.round(from + (to - from) * e)); if (k < 1) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
const homeCard = (l, i) => {
  const iso = l.label_consume_until || l.consume_until, d = new Date(iso), ds = dueState(iso), o = bp(d);
  const big = sameDay(d, new Date()) ? hm(d) : `${p2(o.month)}.${p2(o.day)}.`, sub = sameDay(d, new Date()) ? "fogyasztható" : `${hm(d)}-ig`;
  return `<div class="card${ds ? ` ${ds.cls}` : ""}" data-card="${l.id}" style="--i:${i}">
    <div><div class="card-name">${esc(l.product_name)}${l.quantity > 1 ? `<span class="badge">${l.quantity} db</span>` : ""}</div>
      <span class="card-sub">#${esc(l.thaw_code)} · kivéve ${hm(new Date(l.removed_at))}${ds ? ` · ${ds.text}` : ""}${l.waste_qty ? ` · selejt ${l.waste_qty} db` : ""}</span></div>
    <div class="card-time"><b>${big}</b><small>${sub}</small></div>
    <div class="card-actions"><div>
      <button type="button" class="btn btn-quiet" data-close="used" data-id="${l.id}">Elfogyott</button>
      <button type="button" class="btn btn-quiet" data-waste="${l.id}">Selejt</button>
      <button type="button" class="btn btn-danger" data-close="discarded" data-id="${l.id}">Kidobva</button>
      <button type="button" class="icon-btn" data-reprint="${l.id}" aria-label="Újranyomtatás: ${esc(l.product_name)} #${esc(l.thaw_code)}"><svg class="ico"><use href="#i-print"/></svg></button>
    </div></div>
  </div>`;
};
async function loadToday() {
  try {
    state.todayLogs = await api("/api/logs/active");
    const n = state.todayLogs.length, due = state.todayLogs.filter((l) => dueState(l.label_consume_until || l.consume_until)).length;
    animateNum($("#todayCount"), n);
    $("#todaySub").textContent = due ? `${due} lejár hamarosan` : "";
    $("#todayList").innerHTML = n ? state.todayLogs.map(homeCard).join("") : `<div class="cards-empty">Nincs kiolvasztott tétel.</div>`;
  } catch { /* a főképernyő enélkül is használható */ }
}
async function loadSummary() {
  try {
    const r = await api(`/api/summary?month=${$("#exportMonth").value}`);
    animateNum($("#sumEvents"), r.events); animateNum($("#sumWaste"), r.waste); animateNum($("#sumDiscarded"), r.discarded);
    $("#sumProducts").innerHTML = r.products.length ? r.products.map((p, i) =>
      `<div class="sum-row" style="--i:${i}"><span>${esc(p.name)}</span><span>${p.events} × · ${p.labels} db${p.waste ? ` · selejt ${p.waste}` : ""}</span></div>`).join("")
      : `<div class="muted">Ebben a hónapban nincs kiolvasztás.</div>`;
  } catch { /* az összesítő nélkül is használható */ }
}
async function loadLog() {
  if (!$("#logDay").value) $("#logDay").value = todayIso();
  if (!$("#exportMonth").value) $("#exportMonth").value = todayIso().slice(0, 7);
  updateExportLinks(); loadSummary();
  try {
    const logs = await api(`/api/logs?day=${$("#logDay").value}`);
    state.logs = logs;
    $("#logList").innerHTML = logs.length ? logs.map(logRow).join("") : `<div class="empty">Nincs kiolvasztás ezen a napon.</div>`;
    const cp = await api(`/api/custom-prints?day=${$("#logDay").value}`);
    $("#customLog").classList.toggle("hidden", !cp.length);
    $("#customLogList").innerHTML = cp.map((c) => `<div class="row"><span class="grow"><b>${esc(c.lines.join(" · "))}</b>
      <span class="meta">${fmtFull(c.printed_at)} · ${c.quantity} db</span></span></div>`).join("");
    const changes = await api(`/api/audit?day=${$("#logDay").value}`);
    $("#auditLog").classList.toggle("hidden", !changes.length);
    $("#auditList").innerHTML = changes.map((a) => `<div class="row"><span class="grow"><b>${esc(a.detail)}</b>
      <span class="meta">${fmtFull(a.at)} · ${esc(a.actor)}</span></span></div>`).join("");
    const docs = await api("/api/documents");
    $("#docFiles").innerHTML = docs.files.slice(0, 8).map((f) =>
      `<button type="button" class="row" ${f.name.endsWith(".docx") ? `data-word="log" data-name="${esc(f.name)}"` : `data-file="${esc(f.name)}"`}>
        <span class="grow"><b>${esc(f.name)}</b><span class="meta">${f.name.endsWith(".docx") ? "Megnyitás · " : ""}Utoljára módosítva: ${esc(f.modified.replace("T", " "))}</span></span>
        <svg class="ico"><use href="${f.name.endsWith(".docx") ? "#i-log" : "#i-down"}"/></svg></button>`).join("");
    loadPapers();
  } catch (e) { toast(e?.message || String(e), "err"); }
}
/** A tétel eseménysora (lezárás, visszanyitás, selejt, érvénytelenítés) kibontáskor. */
async function showEvents(el, id) {
  let box = $(".events", el);
  if (box) { box.remove(); return; }
  box = document.createElement("div"); box.className = "events"; el.appendChild(box);
  try {
    const ev = await api(`/api/logs/${id}/events`);
    box.innerHTML = ev.map((x) => `<div class="ev"><span class="meta">${fmtFull(x.at)} · ${esc(x.actor)}</span> ${esc(x.detail)}</div>`).join("")
      || `<div class="ev meta">Nincs módosítás.</div>`;
    if (!ev.length && el.matches(".card")) box.remove();
  } catch (e) { box.textContent = e?.message || String(e); }
}
$("#logList").addEventListener("click", (e) => {
  const row = e.target.closest(".row[data-log]");
  if (row && !e.target.closest("button")) showEvents(row, row.dataset.log);
});
function updateExportLinks() {
  const m = $("#exportMonth").value;
  $("#dlDocx").href = `/api/export-docx?month=${m}`;
  $("#dlXlsx").href = `/api/export-xlsx?month=${m}`;
}
$("#logDay").addEventListener("change", loadLog);
$("#exportMonth").addEventListener("change", () => { updateExportLinks(); loadSummary(); });
/** Havi napló letöltése: vezetői PIN-t kér, ha kell (fetch + blob, így a PIN-fejléc is megy). */
async function downloadFile(url, fallbackName = "haccp") {
  try {
    const res = await withPin(async () => {
      const r = await fetch(url, { headers: pin() ? { "X-Admin-Pin": pin() } : {} });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        const err = new Error(j.detail || "Ehhez a hónaphoz nincs napló."); err.status = r.status; throw err;
      }
      return r;
    }, "A napló letöltéséhez PIN kell.");
    const blob = await res.blob();
    const name = (res.headers.get("content-disposition") || "").match(/filename="?([^";]+)"?/)?.[1] || fallbackName;
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  } catch (e) { if (e.name !== "NotFoundError") toast(e?.message || String(e), "err"); }
}
for (const id of ["#dlDocx", "#dlXlsx"]) {
  $(id).addEventListener("click", (e) => { e.preventDefault(); downloadFile($(id).href); });
}
$("#docFiles").addEventListener("click", (e) => {
  const w = e.target.closest("[data-word]");
  if (w) { openWord(w.dataset.word, w.dataset.name); return; }
  const b = e.target.closest("[data-file]");
  if (b) downloadFile(`/api/documents/file/${encodeURIComponent(b.dataset.file)}`, b.dataset.file);
});
// ---------------------------------------------------------------------------
// Word papírok: feltöltés, megnyitás, szerkesztés a böngészőben
// ---------------------------------------------------------------------------
let wordDoc = null;   // { kind, name, rev, blocks }
async function loadPapers() {
  try {
    const list = await withPin(() => api("/api/word/papers"), "A Word papírokhoz PIN kell.");
    $("#paperList").innerHTML = list.length ? list.map((f) =>
      `<button type="button" class="row" data-word="paper" data-name="${esc(f.name)}"><span class="grow"><b>${esc(f.name)}</b>
        <span class="meta">Utoljára módosítva: ${esc(f.modified.replace("T", " "))}</span></span><svg class="ico"><use href="#i-log"/></svg></button>`).join("")
      : `<div class="empty">Még nincs feltöltött papír.</div>`;
  } catch (e) { if (e.name !== "NotFoundError") $("#paperList").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}
$("#paperList").addEventListener("click", (e) => {
  const w = e.target.closest("[data-word]");
  if (w) openWord(w.dataset.word, w.dataset.name);
});
$("#paperFile").addEventListener("change", async (e) => {
  const f = e.target.files[0]; e.target.value = "";
  if (!f) return;
  try {
    const fd = new FormData(); fd.append("file", f);
    const r = await withPin(() => api("/api/word/papers", { method: "POST", body: fd }), "A feltöltéshez PIN kell.");
    toast("Feltöltve"); await loadPapers(); openWord("paper", r.name);
  } catch (err) { if (err.name !== "NotFoundError") toast(err.message, "err"); }
});
async function openWord(kind, name) {
  try {
    const d = await withPin(() => api(`/api/word/${kind}/${encodeURIComponent(name)}`), "A dokumentum megnyitásához PIN kell.");
    wordDoc = { kind, name: d.name, rev: d.rev, blocks: d.blocks };
    renderWord(); state.dirty.doc = false; $("#docSave").disabled = true;
    $("#docDel").classList.toggle("hidden", kind !== "paper");
    show("doc");
  } catch (err) { if (err.name !== "NotFoundError") toast(err.message, "err"); }
}
function editable(text, cls = "") {
  return `<div class="${cls}" contenteditable="${CE_MODE}" spellcheck="false" role="textbox" aria-multiline="true">${esc(text)}</div>`;
}
const CE_MODE = (() => { try { const d = document.createElement("div"); d.contentEditable = "plaintext-only"; return d.contentEditable === "plaintext-only" ? "plaintext-only" : "true"; } catch { return "true"; } })();
function renderWord() {
  const locked = wordDoc.kind === "log";         // a havi napló táblázata csak olvasható, a körülötte lévő szöveg írható
  $("#docTitle").textContent = wordDoc.name;
  $("#docNote").classList.toggle("hidden", !locked);
  $("#docBody").innerHTML = wordDoc.blocks.map((b, bi) => {
    if (b.t === "p") return `<div data-b="${bi}" class="dp-p">${editable(b.text, b.heading ? "dp-h" : "")}</div>`;
    return `<table data-b="${bi}"><tbody>${b.rows.map((r, ri) =>
      `<tr data-src="${r.src ?? ""}" ${ri === 0 ? 'class="first"' : ""}>${r.cells.map((c) =>
        locked ? `<td>${esc(c)}</td>` : `<td contenteditable="${CE_MODE}" spellcheck="false">${esc(c)}</td>`).join("")}${locked ? "</tr>" : `<td class="dp-act"><button type="button" data-delrow aria-label="Sor törlése">×</button></td></tr>`}`).join("")}</tbody></table>
      ${locked ? "" : `<button type="button" class="btn btn-quiet btn-sm dp-add" data-addrow="${bi}">+ Új sor</button>`}`;
  }).join("");
}
function readWord() {
  return wordDoc.blocks.map((b, bi) => {
    if (b.t === "p") return { t: "p", text: $(`[data-b="${bi}"] [contenteditable]`, $("#docBody")).innerText.replace(/\n+$/, "").replace(/\n/g, " ") };
    if (wordDoc.kind === "log") return b;
    return { t: "table", rows: [...$$(`table[data-b="${bi}"] tr`, $("#docBody"))].map((tr) => ({
      src: tr.dataset.src === "" ? null : Number(tr.dataset.src),
      cells: [...tr.querySelectorAll("td[contenteditable]")].map((td) => td.innerText.replace(/\n+$/, "")) })) };
  });
}
$("#docBody").addEventListener("input", () => { state.dirty.doc = true; $("#docSave").disabled = false; });
$("#docBody").addEventListener("click", (e) => {
  const del = e.target.closest("[data-delrow]");
  const add = e.target.closest("[data-addrow]");
  if (!del && !add) return;
  wordDoc.blocks = readWord();                      // a már beírt szöveg nem veszhet el az újrarajzoláskor
  if (del) {
    const tr = del.closest("tr"), bi = Number(tr.closest("table").dataset.b), ri = [...tr.parentNode.children].indexOf(tr);
    if (wordDoc.blocks[bi].rows.length <= 1) { toast("Legalább egy sor maradjon.", "err"); return; }
    wordDoc.blocks[bi].rows.splice(ri, 1);
  } else {
    const bi = Number(add.dataset.addrow), rows = wordDoc.blocks[bi].rows;
    rows.push({ src: null, cells: rows[rows.length - 1].cells.map(() => "") });
  }
  renderWord(); state.dirty.doc = true; $("#docSave").disabled = false;
});
$("#docSave").addEventListener("click", async () => {
  const btn = $("#docSave"); btn.disabled = true;
  try {
    const d = await withPin(() => api(`/api/word/${wordDoc.kind}/${encodeURIComponent(wordDoc.name)}`,
      { method: "PUT", body: { rev: wordDoc.rev, blocks: readWord() } }), "A mentéshez PIN kell.");
    wordDoc.rev = d.rev; wordDoc.blocks = d.blocks; renderWord(); state.dirty.doc = false;
    toast("Elmentve (az előző változat a backup mappában)");
  } catch (err) { btn.disabled = false; if (err.name !== "NotFoundError") toast(err.message, "err"); }
});
$("#docBack").addEventListener("click", () => show("log"));
$("#docDl").addEventListener("click", () => downloadFile(wordDoc.kind === "log"
  ? `/api/documents/file/${encodeURIComponent(wordDoc.name)}` : `/api/word/paper-file/${encodeURIComponent(wordDoc.name)}`, wordDoc.name));
$("#docDel").addEventListener("click", async () => {
  if ((await ask({ title: "Papír törlése", text: `${wordDoc.name} a backup mappába kerül.`, buttons: ["Mégse", "Törlés"], kind: "err", danger: 1, cancel: 0 })) !== 1) return;
  try { await api(`/api/word/paper/${encodeURIComponent(wordDoc.name)}`, { method: "DELETE" }); state.dirty.doc = false; toast("Törölve"); show("log"); }
  catch (err) { toast(err.message, "err"); }
});
window.addEventListener("beforeunload", (e) => { if (state.view === "doc" && state.dirty.doc) e.preventDefault(); });

$("#todayList").addEventListener("click", async (e) => {
  const w = e.target.closest("[data-waste]");
  if (w) {
    const l = state.todayLogs.find((x) => x.id === Number(w.dataset.waste));
    const pick = await ask({ title: "Selejt", text: `${l.product_name} #${l.thaw_code}`, buttons: ["Mentés", "Mégse"],
      input: { type: "number", inputmode: "numeric", placeholder: "Hány darab?", value: String(l.waste_qty ?? ""), min: 0, max: l.quantity } });
    if (pick !== 0) return;
    const n = askValue === "" ? null : Math.max(0, Math.floor(Number(askValue)) || 0);
    if (n != null && n > l.quantity) { toast(`A selejt nem lehet több, mint a kiolvasztott darabszám (${l.quantity}).`, "err"); return; }
    const prevWaste = l.waste_qty ?? null;
    try {
      await api(`/api/logs/${l.id}/waste`, { method: "POST", body: { waste_qty: n } });
      undoToast(n ? `Selejt: ${n} db` : "Selejt törölve", async () => {
        await api(`/api/logs/${l.id}/waste`, { method: "POST", body: { waste_qty: prevWaste } });
        toast("Selejt visszavonva"); loadToday();
      });
    }
    catch (err) { toast(err.message, "err"); }
    loadToday(); return;
  }
  const b = e.target.closest("[data-close]");
  if (!b) {
    const card = e.target.closest(".card");
    if (card && !e.target.closest("button")) { card.classList.toggle("open"); if (card.dataset.card) showEvents(card, card.dataset.card); }
    return;
  }
  const l = state.todayLogs.find((x) => x.id === Number(b.dataset.id));
  const used = b.dataset.close === "used";
  const late = used && dueState(l.label_consume_until || l.consume_until)?.cls === "expired";
  const ok = await ask(late ? {
    title: "Még a lejárat előtt elfogyott?", text: `${l.product_name} #${l.thaw_code} már lejárt. Ha maradt belőle, a „Kidobva” gombbal zárd le.`,
    buttons: ["Igen, előtte", "Mégse"], kind: "err", cancel: 1 } : {
    title: used ? "Elfogyott?" : "Kidobva?", text: `${l.product_name} #${l.thaw_code} lekerül a pultról.`,
    buttons: used ? ["Elfogyott", "Mégse"] : ["Mégse", "Kidobva"], kind: used ? "ok" : "err", danger: used ? null : 1, cancel: used ? 1 : 0 });
  if ((used && ok !== 0) || (!used && ok !== 1)) return;
  try {
    await api(`/api/logs/${l.id}/close`, { method: "POST", body: { status: b.dataset.close, used_in_time: late } });
    undoToast(`${used ? "Elfogyott" : "Kidobva"}: ${l.product_name} #${l.thaw_code}`, async () => {
      await api(`/api/logs/${l.id}/reopen`, { method: "POST" });
      toast("Visszavonva, újra a pulton"); loadToday();
    });
    const card = b.closest(".card");
    if (card && !reduceMotion) { card.classList.add("leaving"); await new Promise((r) => setTimeout(r, 280)); }
  } catch (err) { toast(err.message, "err"); }
  loadToday();
});
[$("#logList"), $("#todayList")].forEach((list) => list.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-reprint]");
  if (!b) return;
  const l = [...state.logs, ...(state.todayLogs || [])].find((x) => x.id === Number(b.dataset.reprint));
  try {
    await ensurePrinterReady();
    b.disabled = true;
    if (await printLines(l.label_lines, l.quantity, () => {}, { log_id: l.id })) toast(`#${l.thaw_code} újranyomtatva`);
    else toast("A nyomtatás ki van kapcsolva.", "err");
  } catch (err) { if (err.name !== "NotFoundError") toast(err.message, "err"); }
  b.disabled = false;
}));
$("#logList").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-note]");
  if (!b) return;
  const l = state.logs.find((x) => x.id === Number(b.dataset.note));
  const pick = await ask({ title: "Megjegyzés", text: `${l.product_name} #${l.thaw_code}. A havi Word- és Excel-naplóba is bekerül.`,
    buttons: ["Mentés", "Mégse"], input: { placeholder: "Pl. a gyári lejárat helyesen …", value: l.note || "", maxlength: 200 } });
  if (pick !== 0) return;
  const note = askValue;
  try {
    const r = await withPin(() => api(`/api/logs/${l.id}/note`, { method: "POST", body: { note } }), "A megjegyzéshez PIN kell.");
    toast(`Megjegyzés mentve${docLater(r)}`, docLater(r) ? "err" : "ok");
    loadLog();
  } catch (err) { if (err.name !== "NotFoundError") toast(err.message, "err"); }
});
$("#rebuildBtn").addEventListener("click", async () => {
  const m = $("#exportMonth").value;
  if ((await ask({ title: "Napló újraépítése", text: `A(z) ${m} havi napló a sablonból és az adatbázisból újraépül. A táblázaton kívül beírt szöveg is alaphelyzetbe áll (az előző fájl a backup mappába kerül).`, buttons: ["Mégse", "Újraépítem"], kind: "err", danger: 1, cancel: 0 })) !== 1) return;
  if (!(await adminUnlocked())) { toast("Vezetői belépés kell.", "err"); show("admin"); return; }
  try {
    const r = await api("/api/documents/rebuild", { method: "POST", body: { month: m } });
    toast(r.errors.length ? r.errors.join(" ") : `Újraépítve: ${r.written.join(", ") || "ebben a hónapban nincs adat"}`, r.errors.length ? "err" : "ok");
    loadLog();
  } catch (e) { toast(e?.message || String(e), "err"); }
});

// ---------------------------------------------------------------------------
// Termékek / Admin
// ---------------------------------------------------------------------------
async function adminUnlocked() {
  if (state.settings.admin_pin_set !== "1") return true;
  try { await api("/api/admin/check", { method: "POST" }); return true; } catch { return false; }
}
const gates = { admin: null, settings: null };
async function openGate(name, onOpen) {
  gates[name] = onOpen;
  const lock = $(`#${name}Lock`), noPin = state.settings.admin_pin_set !== "1" && state.settings.pin_setup_done !== "1";
  lock.classList.toggle("setup", noPin);               // első indításkor kötelező PIN-t beállítani
  const ok = noPin ? false : await adminUnlocked();
  $(`#${name}Lock`).classList.toggle("hidden", ok);
  $(`#${name === "admin" ? "adminBody" : "settingsBody"}`).classList.toggle("hidden", !ok);
  if (ok) onOpen(); else setTimeout(() => $(`#${name}Lock .js-pin`).focus(), 60);
}
$$(".lock").forEach((lock) => {
  const login = document.createElement("div");
  login.className = "lock-login";
  login.append(...lock.childNodes);
  lock.append(login);
  lock.insertAdjacentHTML("beforeend", `<div class="lock-setup">
    <svg class="ico ico-lg"><use href="#i-lock"/></svg>
    <h2>Állíts be vezetői PIN-t</h2><p class="muted">Legalább 4 számjegy. Nélküle nem érhető el a termékkezelés és a beállítások.</p>
    <input type="password" inputmode="numeric" class="input pin js-pin1" placeholder="Új PIN" autocomplete="new-password" aria-label="Új PIN">
    <input type="password" inputmode="numeric" class="input pin js-pin2" placeholder="PIN újra" autocomplete="new-password" aria-label="PIN újra">
    <button type="button" class="btn btn-go wide js-pin-save">PIN mentése</button></div>`);
  $(".js-pin-save", lock).addEventListener("click", async () => {
    const p1 = $(".js-pin1", lock).value, p2 = $(".js-pin2", lock).value;
    if (!/^\d{4,32}$/.test(p1)) { shake($(".js-pin1", lock)); toast("A PIN legalább 4 számjegy legyen.", "err"); return; }
    if (p1 !== p2) { shake($(".js-pin2", lock)); toast("A két PIN nem egyezik.", "err"); return; }
    try {
      state.settings = await api("/api/settings", { method: "PUT", body: { values: { admin_pin: p1 } } });
      sessionStorage.setItem("adminPin", p1);
      $(".js-pin1", lock).value = $(".js-pin2", lock).value = "";
      toast("PIN beállítva");
      openGate(lock.id.replace("Lock", ""), gates[lock.id.replace("Lock", "")]);
    } catch (e) { toast(e?.message || String(e), "err"); }
  });
  const name = lock.id.replace("Lock", ""), input = $(".js-pin", lock);
  $(".js-pin-ok", lock).addEventListener("click", async () => {
    sessionStorage.setItem("adminPin", input.value);
    input.value = "";
    if (await adminUnlocked()) openGate(name, gates[name]);
    else { sessionStorage.removeItem("adminPin"); shake(input); toast("Hibás PIN-kód.", "err"); }
  });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") $(".js-pin-ok", lock).click(); });
});

function renderProdList() {
  const q = $("#prodSearch").value.trim().toLowerCase();
  const items = state.products.filter((p) => !q || [p.name, p.barcode, p.category].some((x) => (x || "").toLowerCase().includes(q)))
    .sort((a, b) => a.approved - b.approved);       // a jóváhagyásra várók elöl
  $("#prodList").innerHTML = items.length ? items.map((p) => `
    <button type="button" class="row" data-edit="${p.id}">
      <span class="grow"><b>${esc(p.name)}${p.approved ? "" : '<span class="due-chip soon">jóváhagyásra vár</span>'}${p.is_quick_button ? '<span class="badge">gyorsgomb</span>' : ""}</b>
      <span class="meta">${esc(p.category)} · ${p.thaw_hours} ó kiolvad · ${esc(shelfText(p))} a ${p.shelf_life_base === "removed" ? "kivételtől" : "kiolvadástól"}${p.barcode ? ` · ${esc(p.barcode)}` : ""}</span></span>
      <span class="meta faint">következő: #${p.seq_next}</span>
      <svg class="ico"><use href="#i-pen"/></svg>
    </button>`).join("") : `<div class="empty">Nincs találat.</div>`;
}
$("#prodSearch").addEventListener("input", renderProdList);
$("#prodList").addEventListener("click", (e) => {
  const b = e.target.closest("[data-edit]");
  if (b) openProduct(state.products.find((p) => p.id === Number(b.dataset.edit)));
});
$("#newProdBtn").addEventListener("click", () => openProduct(null));

function openProduct(p) {
  state.dirty.form = false;
  state.editing = p;
  $("#pTitle").textContent = p ? p.name : "Új termék";
  const form = $("#productForm");
  form.innerHTML = productFormHtml(p);
  $(".js-delete", form)?.addEventListener("click", async () => {
    if ((await ask({ title: "Termék törlése", text: `${p.name}: a korábbi napló megmarad.`, buttons: ["Mégse", "Törlöm"], kind: "err", danger: 1, cancel: 0 })) !== 1) return;
    try { await api(`/api/products/${p.id}`, { method: "DELETE" }); state.dirty.form = false; await loadProducts(); toast(`${p.name} törölve`); show("admin"); }
    catch (e) { toast(e?.message || String(e), "err"); }
  });
  $(".js-scan-field", form)?.addEventListener("click", async () => {
    try { const c = await scanBarcode(); if (c) form.elements.barcode.value = c; } catch (e) { toast(e?.message || String(e), "err"); }
  });
  show("product");
}
$("#productForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = readProductForm(e.target);
  if (state.editing && body.seq_next && body.seq_next < body.seq_next_expected
      && (await ask({ title: "Sorszám csökkentése", text: "Ez duplikált kódokat okozhat. Biztos?", buttons: ["Mégse", "Csökkentem"], kind: "err", danger: 1, cancel: 0 })) !== 1) return;
  try {
    if (state.editing) await api(`/api/products/${state.editing.id}`, { method: "PUT", body });
    else await api("/api/products", { method: "POST", body });
    state.dirty.form = false;
    await loadProducts();
    toast(`${body.name} mentve`);
    show("admin");
  } catch (err) { toast(err.message, "err"); }
});

// --- Beállítások ---
const SAMPLE = ["#4 Hotdog kifli", "Fogyasztható / Consume by", "2026.12.31. 15:00"];
function settingsFromForm() {
  const out = {};
  for (const el of $("#settingsForm").elements) {
    if (!el.name || el.name === "label_size") continue;
    out[el.name] = el.type === "checkbox" ? (el.checked ? "1" : "0") : el.value;
  }
  return out;
}
const SAMPLE_FIELDS = { kod: "4", nev: "Hotdog kifli", kategoria: "Kifli", fog: "2026.12.31. 15:00", kiolv: "2026.12.21. 15:00", kivet: "2026.12.21. 07:00", gyari: "2027.01.15.", db: "1" };
function sampleLines(tpl) {
  const t = (tpl || "").trim();
  if (!t) return SAMPLE;
  return t.replaceAll("|", "\n").replace(/\{(\w+)\}/g, (m, k) => SAMPLE_FIELDS[k] ?? m)
    .split("\n").map((l) => l.trim()).filter(Boolean).slice(0, 4);
}
function drawSettingsPreview() {
  const v = settingsFromForm();
  renderLabel($("#sCanvas"), sampleLines(v.label_template), { ...state.settings, ...v });
}
$("#scanDebug").checked = localStorage.getItem("scanDebug") === "1";
$("#scanDebug").addEventListener("change", (e) => localStorage.setItem("scanDebug", e.target.checked ? "1" : "0"));
$("#tplReset").addEventListener("click", () => { $("#settingsForm").elements.label_template.value = ""; drawSettingsPreview(); });
async function drawQr(cv, text) {
  const { default: qrcode } = await import("/static/vendor/qrcode.mjs");
  const qr = qrcode(0, "M"); qr.addData(text); qr.make();
  const n = qr.getModuleCount(), quiet = 4, scale = Math.floor(cv.width / (n + quiet * 2)), size = (n + quiet * 2) * scale;
  const g = cv.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, cv.width, cv.height); g.fillStyle = "#000";
  const off = Math.floor((cv.width - size) / 2) + quiet * scale;
  for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (qr.isDark(r, c)) g.fillRect(off + c * scale, off + r * scale, scale, scale);
}
async function loadConnectQr() {
  const cv = $("#qrCanvas"), txt = $("#qrUrl");
  try {
    const { urls } = await api("/api/connect-info");
    if (!urls.length) { cv.classList.add("hidden"); txt.textContent = "Nem sikerült megállapítani a gép hálózati címét."; return; }
    await drawQr(cv, urls[0]);
    cv.classList.remove("hidden");
    txt.textContent = urls.join("  ·  ");
    $("#qrHttp").classList.toggle("hidden", urls[0].startsWith("https:"));
    $("#certLink").classList.toggle("hidden", !urls[0].startsWith("https:"));
  } catch { cv.classList.add("hidden"); txt.textContent = "A cím most nem érhető el."; }
}
/** A szerver gépén (laptop) a főképernyőn is látszik a QR-kód: a telefonnal beolvasva megnyílik az alkalmazás. */
async function loadHomeQr() {
  if (!isServerPc) return;
  try {
    const { urls } = await api("/api/connect-info");
    if (!urls.length) return;
    await drawQr($("#homeQrCanvas"), urls[0]);
    $("#homeQrUrl").textContent = urls[0];
    $("#homeQr").classList.remove("hidden");
  } catch { /* nincs QR, a Beállítások fülön is elérhető */ }
}
async function fillSettingsForm() {
  loadConnectQr();
  const f = $("#settingsForm"), s = state.settings;
  try {
    const ports = await api("/api/printer/ports");
    f.elements.serial_port.innerHTML = `<option value="">Válassz portot</option>` +
      ports.map((p) => `<option value="${esc(p.device)}">${esc(p.device)} – ${esc(p.description)}</option>`).join("") +
      (s.serial_port && !ports.some((p) => p.device === s.serial_port) ? `<option value="${esc(s.serial_port)}">${esc(s.serial_port)}</option>` : "");
  } catch { /* nincs pyserial */ }
  for (const el of f.elements) {
    if (!el.name || !(el.name in s)) continue;
    if (el.type === "checkbox") el.checked = s[el.name] === "1"; else el.value = s[el.name];
  }
  f.elements.admin_pin.value = "";
  f.elements.admin_pin_clear.checked = false;
  f.elements.admin_pin_clear.closest("label").classList.toggle("hidden", s.admin_pin_set !== "1");
  const size = `${s.label_width_mm}x${s.label_height_mm}`;
  f.elements.label_size.value = [...f.elements.label_size.options].some((o) => o.value === size) ? size : "custom";
  const docs = await api("/api/documents").catch(() => ({ templates: [] }));
  $("#tplList").textContent = docs.templates.length ? `Feltöltve: ${docs.templates.join(", ")}` : "Nincs saját sablon, az alapsablon készül.";
  syncSettingsVisibility();
  drawSettingsPreview();
  state.dirty.settings = false;
}
/** Csak a kiválasztott nyomtatási módhoz tartozó mezők látszanak; a méret csak „Egyéni” esetén írható. */
function syncSettingsVisibility() {
  a4Show();
  const f = $("#settingsForm"), mode = f.elements.print_mode.value;
  $$("[data-show]", f).forEach((el) => el.classList.toggle("hidden", !el.dataset.show.split(" ").includes(mode)));
  const custom = f.elements.label_size.value === "custom";
  $$("[data-size]", f).forEach((el) => { el.readOnly = !custom; });
}
$("#settingsForm").addEventListener("input", (e) => {
  state.dirty.settings = true;
  if (e.target.name === "label_size" && e.target.value !== "custom") {
    const [w, h] = e.target.value.split("x");
    e.target.form.elements.label_width_mm.value = w; e.target.form.elements.label_height_mm.value = h;
  }
  syncSettingsVisibility();
  drawSettingsPreview();
});
$("#settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = settingsFromForm();
  const newPin = values.admin_pin; delete values.admin_pin;
  if (newPin) values.admin_pin = newPin;
  if (values.admin_pin_clear === "1") {
    const ok = await ask({ title: "PIN kikapcsolása", text: "PIN nélkül bárki elérheti a beállításokat és a termékeket. Biztos?", buttons: ["Mégse", "Kikapcsolom"], kind: "err", danger: 1, cancel: 0 });
    if (ok !== 1) return;
  }
  try {
    state.settings = await api("/api/settings", { method: "PUT", body: { values } });
    printer.namePrefix = state.settings.ble_name || "B1";
    if (newPin) sessionStorage.setItem("adminPin", newPin);
    if (values.admin_pin_clear === "1") sessionStorage.removeItem("adminPin");
    state.dirty.settings = false;
    updatePrinterBtn(); refreshPrinterStatus(); await loadProducts();
    toast("Beállítások mentve");
  } catch (err) { toast(err.message, "err"); }
});
$("#tplFile").addEventListener("change", async (e) => {
  const file = e.target.files[0]; if (!file) return;
  const fd = new FormData(); fd.append("file", file);
  try {
    await api("/api/templates", { method: "POST", body: fd });
    toast(`${file.name} feltöltve.`); fillSettingsForm();
  } catch (err) { toast(err.message, "err"); }
  e.target.value = "";
});

// a „hamarosan / lejárt” jelzések percenként frissülnek
setInterval(() => { if (state.view === "home" && !document.hidden) loadToday(); }, 60000);

// ---------------------------------------------------------------------------
// Indulás
// ---------------------------------------------------------------------------
(async function init() {
  try {
    state.settings = await api("/api/settings");
    printer.namePrefix = state.settings.ble_name || "B1";
    checkVersion();
    await loadProducts();
  } catch (e) { toast(`Nincs kapcsolat a szerverrel: ${e.message}`, "err"); }
  updatePrinterBtn(); refreshPrinterStatus();
  loadHomeQr();
  if (browserBt()) printer.reconnect().catch(() => {});
  show("home");
})();
