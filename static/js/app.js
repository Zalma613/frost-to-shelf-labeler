import { renderLabel, toPrintCanvas, canvasToRows, loadLogo } from "./label.js";
import { NiimbotBle } from "./niimbot.js";
import { scanBarcode } from "./scanner.js";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

const state = {
  settings: {}, products: [], logs: [], view: "home",
  confirm: null, learnBarcode: null, learnExpiry: null, editing: null, customQty: 1,
};
const printer = new NiimbotBle();

// ---------------------------------------------------------------------------
// Segédek
// ---------------------------------------------------------------------------
const pin = () => sessionStorage.getItem("adminPin") || "";

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (pin()) headers["X-Admin-Pin"] = pin();
  let body = opts.body;
  if (body && !(body instanceof FormData)) { headers["Content-Type"] = "application/json"; body = JSON.stringify(body); }
  const res = await fetch(path, { method: opts.method || "GET", headers, body });
  if (!res.ok) {
    let msg = `A szerver hibát jelzett (${res.status}).`;
    try {
      const j = await res.json();
      msg = Array.isArray(j.detail) ? j.detail.map((d) => d.msg.replace(/^Value error, /, "")).join("; ") : (j.detail || msg);
    } catch { /* nem JSON */ }
    const err = new Error(msg); err.status = res.status; throw err;
  }
  return res.status === 204 ? null : res.json();
}

let toastTimer;
function toast(msg, kind = "ok") {
  const t = $("#toast");
  t.className = `toast ${kind}`;
  $("use", t).setAttribute("href", kind === "err" ? "#i-alert" : "#i-check");
  $(".toast-text", t).textContent = msg;
  void t.offsetWidth;            // az animáció újraindításához
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), kind === "err" ? 6500 : 3200);
}
function shake(el) { el.classList.remove("shake"); void el.offsetWidth; el.classList.add("shake"); }
function bump(el) { el.classList.remove("bump"); void el.offsetWidth; el.classList.add("bump"); }

const MONTHS = ["jan.", "febr.", "márc.", "ápr.", "máj.", "jún.", "júl.", "aug.", "szept.", "okt.", "nov.", "dec."];
const p2 = (n) => String(n).padStart(2, "0");
const hm = (d) => `${p2(d.getHours())}:${p2(d.getMinutes())}`;
const sameDay = (a, b) => a.toDateString() === b.toDateString();
function fmtShort(iso, ref = new Date()) {
  if (!iso) return "–";
  const d = new Date(iso);
  if (sameDay(d, ref)) return `ma ${hm(d)}`;
  const tomorrow = new Date(ref); tomorrow.setDate(ref.getDate() + 1);
  if (sameDay(d, tomorrow)) return `holnap ${hm(d)}`;
  return `${MONTHS[d.getMonth()]} ${d.getDate()}. ${hm(d)}`;
}
function fmtFull(iso) {
  if (!iso) return "–";
  const d = new Date(iso);
  return `${d.getFullYear()}.${p2(d.getMonth() + 1)}.${p2(d.getDate())}. ${hm(d)}`;
}
function shelfText(p) {
  return [p.shelf_life_days ? `${p.shelf_life_days} nap` : "", p.shelf_life_hours ? `${p.shelf_life_hours} óra` : ""].filter(Boolean).join(" ") || "–";
}
const todayIso = () => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 10); };

// ---------------------------------------------------------------------------
// Navigáció
// ---------------------------------------------------------------------------
const TAB_OF = { confirm: "home", learn: "home", custom: "home", product: "admin" };
const TAB_INDEX = { home: 0, log: 1, admin: 2 };

function show(view) {
  state.view = view;
  $$(".view").forEach((v) => {
    const on = v.id === `view-${view}`;
    v.classList.toggle("hidden", !on);
    if (on && !reduceMotion) { v.classList.remove("enter"); void v.offsetWidth; v.classList.add("enter"); }
  });
  const tab = TAB_OF[view] || view;
  $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tab));
  $(".seg-indicator").style.transform = `translateX(${TAB_INDEX[tab] * 100}%)`;
  window.scrollTo({ top: 0, behavior: "instant" });
  if (view === "home") setTimeout(() => $("#manualCode").focus({ preventScroll: true }), 60);
  if (view === "log") loadLog();
  if (view === "admin") openAdmin();
}
$$(".tab").forEach((t) => t.addEventListener("click", () => show(t.dataset.tab)));
$$(".js-back").forEach((b) => b.addEventListener("click", () => show("home")));
$$(".js-back-admin").forEach((b) => b.addEventListener("click", () => show("admin")));

// ---------------------------------------------------------------------------
// Nyomtató
// ---------------------------------------------------------------------------
function updatePrinterBtn(just = false) {
  const b = $("#printerBtn"), mode = state.settings.print_mode;
  let st = "neutral", label = "Nyomtató";
  if (mode === "bluetooth") {
    st = printer.busy ? "busy" : printer.connected ? "on" : "off";
    label = printer.busy ? "Nyomtat…" : printer.connected ? "B1 csatlakozva" : "Csatlakoztatás";
  } else {
    label = { usb: "USB-nyomtató", ble_server: "Szerver Bluetooth", none: "Nyomtatás kikapcsolva" }[mode] || label;
  }
  b.dataset.state = st;
  b.classList.toggle("just", just);
  $(".label", b).textContent = label;
}
printer.addEventListener("change", () => updatePrinterBtn(printer.connected));

$("#printerBtn").addEventListener("click", async () => {
  if (state.settings.print_mode !== "bluetooth") { toast("A nyomtató csatlakozási módja a Termékek → Beállítások alatt változtatható.", "ok"); return; }
  if (printer.connected) { if (confirm("Leválasztod a nyomtatót?")) printer.disconnect(); return; }
  try { await printer.connect(); toast("Nyomtató csatlakoztatva"); }
  catch (e) { if (e.name !== "NotFoundError") toast(e.message, "err"); }
});

/** Koppintásból hívandó, mielőtt bármi lassú történik (a Bluetooth-választó miatt). */
async function ensurePrinterReady() {
  if (state.settings.print_mode !== "bluetooth" || printer.connected) return;
  if (await printer.reconnect()) return;
  await printer.connect();
}

/** Kinyomtatja a sorokat; onProgress 0..1. false = a nyomtatás ki van kapcsolva. */
async function printLines(lines, qty, onProgress = () => {}) {
  const s = state.settings;
  if (s.print_mode === "none") return false;
  const pc = toPrintCanvas(renderLabel(document.createElement("canvas"), lines, s), s);
  if (s.print_mode === "bluetooth") {
    updatePrinterBtn();
    try { await printer.print(canvasToRows(pc), qty, Number(s.print_density || 3), onProgress); }
    finally { updatePrinterBtn(); }
  } else {
    onProgress(0.3);
    await api("/api/print-image", { method: "POST", body: { image: pc.toDataURL("image/png"), quantity: qty } });
    onProgress(1);
  }
  return true;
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
  const quick = state.products.filter((p) => p.is_quick_button);
  $("#quickGrid").innerHTML = quick.length ? quick.map((p) => {
    const shelfH = (p.shelf_life_days || 0) * 24 + (p.shelf_life_hours || 0);
    const thawPct = Math.max(4, Math.min(60, (p.thaw_hours / Math.max(1, p.thaw_hours + shelfH)) * 100));
    return `<button type="button" class="tile" data-pid="${p.id}">
      <span class="tile-name">${esc(p.name)}</span><span class="tile-seq">#${p.seq_next}</span>
      <span class="tile-bar" aria-hidden="true"><span class="thaw" style="width:${p.thaw_hours ? thawPct : 0}%"></span><span class="shelf"></span></span>
      <span class="tile-meta"><span>${p.thaw_hours ? `${p.thaw_hours} ó kiolvad` : "azonnal kész"}</span><span>${esc(shelfText(p))}</span></span>
    </button>`;
  }).join("") : `<div class="empty">Még nincs gyorsgomb. A Termékek fülön bármelyik terméknél bekapcsolható.</div>`;
}
$("#quickGrid").addEventListener("click", (e) => {
  const b = e.target.closest("[data-pid]");
  if (b) openConfirm(state.products.find((p) => p.id === Number(b.dataset.pid)));
});

async function handleCode(raw) {
  if (!raw) return;
  try {
    const r = await api("/api/parse-barcode", { method: "POST", body: { code: raw } });
    if (r.product) openConfirm(r.product, { barcode: r.code, factoryExpiry: r.factory_expiry });
    else openLearn(r.code, r.factory_expiry);
  } catch (e) { toast(e.message, "err"); }
}
$("#scanBtn").addEventListener("click", async () => {
  try { const code = await scanBarcode(); if (code) handleCode(code); }
  catch (e) { toast(e.message, "err"); }
});
$("#manualForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = $("#manualCode").value.trim(); $("#manualCode").value = "";
  handleCode(v);
});

// ---------------------------------------------------------------------------
// Megerősítés
// ---------------------------------------------------------------------------
async function openConfirm(product, { barcode = null, factoryExpiry = null } = {}) {
  if (!product) return;
  let preview;
  try { preview = await api("/api/thaw/preview", { method: "POST", body: { product_id: product.id } }); }
  catch (e) { toast(e.message, "err"); return; }
  state.confirm = { product: preview.product, preview, qty: 1, labelLines: preview.label_lines, edited: false, barcode, nameOverride: null };
  $("#cName").textContent = product.name;
  $("#cSeq").textContent = `#${preview.thaw_code}`;
  $("#cNameInput").value = product.name; $("#cNameInput").classList.add("hidden");
  $("#cRemoved").textContent = fmtShort(preview.removed_at);
  $("#cThawed").textContent = fmtShort(preview.thawed_at);
  $("#cConsume").textContent = fmtShort(preview.consume_until);
  $("#cExpiry").value = factoryExpiry || "";
  $("#cExpReq").classList.toggle("hidden", !product.require_factory_expiry);
  $("#cQty").textContent = "1";
  $("#cLinesEdit").classList.add("hidden");
  $("#view-confirm .printer-stage").classList.remove("printing");
  resetSaveBtn();
  show("confirm");
  drawConfirm();
}
function drawConfirm() { renderLabel($("#cCanvas"), state.confirm.labelLines, state.settings); }
function resetSaveBtn() { const b = $("#cSave"); b.disabled = false; setBtnProgress(b, 0, "Mentés és nyomtatás"); }

$("#cRename").addEventListener("click", () => {
  const i = $("#cNameInput"); i.classList.toggle("hidden"); if (!i.classList.contains("hidden")) { i.focus(); i.select(); }
});
$("#cNameInput").addEventListener("input", (e) => {
  state.confirm.nameOverride = e.target.value.trim() || null;
  $("#cName").textContent = e.target.value.trim() || state.confirm.product.name;
});
$("#cCanvas").addEventListener("click", () => {
  const box = $("#cLinesEdit");
  box.classList.toggle("hidden");
  $$("input", box).forEach((inp, i) => { inp.value = state.confirm.labelLines[i] || ""; });
  if (!box.classList.contains("hidden")) $("input", box).focus();
});
$$("#cLinesEdit input").forEach((inp) => inp.addEventListener("input", () => {
  state.confirm.labelLines = $$("#cLinesEdit input").map((i) => i.value);
  state.confirm.edited = true; drawConfirm();
}));
$("#cLinesReset").addEventListener("click", () => {
  state.confirm.labelLines = state.confirm.preview.label_lines; state.confirm.edited = false;
  $$("#cLinesEdit input").forEach((inp, i) => { inp.value = state.confirm.labelLines[i] || ""; });
  drawConfirm();
});
$$("[data-qty]").forEach((b) => b.addEventListener("click", () => {
  state.confirm.qty = Math.max(1, Math.min(99, state.confirm.qty + Number(b.dataset.qty)));
  $("#cQty").textContent = state.confirm.qty; bump($("#cQty"));
}));

$("#cSave").addEventListener("click", async () => {
  const c = state.confirm, btn = $("#cSave");
  if (c.product.require_factory_expiry && !$("#cExpiry").value) {
    toast("Ennél a terméknél add meg a gyári lejáratot.", "err"); shake($("#cExpiry")); $("#cExpiry").focus(); return;
  }
  try { await ensurePrinterReady(); }
  catch (e) {
    if (e.name === "NotFoundError") return;
    if (!confirm(`A nyomtató nem érhető el: ${e.message}\n\nMentsem nyomtatás nélkül? A matrica később a Napló fülön kinyomtatható.`)) return;
  }

  btn.disabled = true;
  setBtnProgress(btn, 0.08, "Mentés…");
  let res;
  try {
    res = await api("/api/thaw", { method: "POST", body: {
      product_id: c.product.id, quantity: c.qty, factory_expiry: $("#cExpiry").value || null,
      name_override: c.nameOverride, barcode: c.barcode,
      label_lines: c.edited ? c.labelLines : null, preview_code: c.preview.thaw_code,
    } });
  } catch (e) { resetSaveBtn(); toast(e.message, "err"); return; }

  // a végleges sorszámmal rajzoljuk újra, és „kifut” a matrica a résből
  state.confirm.labelLines = res.label_lines; drawConfirm();
  $("#cSeq").textContent = `#${res.log.thaw_code}`;
  const stage = $("#view-confirm .printer-stage");
  stage.classList.remove("printing"); void stage.offsetWidth; stage.classList.add("printing");

  let printed = false, printErr = null;
  try {
    setBtnProgress(btn, 0.15, "Nyomtatás…");
    printed = await printLines(res.label_lines, c.qty, (p) => setBtnProgress(btn, 0.15 + p * 0.85, `Nyomtatás… ${Math.round(p * 100)}%`));
  } catch (e) { printErr = e; }

  const docErr = res.documents?.errors?.length ? ` A napló fájlba írása nem sikerült: ${res.documents.errors.join(" ")}` : "";
  if (printErr) {
    toast(`#${res.log.thaw_code} mentve, de a nyomtatás nem sikerült: ${printErr.message} A Napló fülön újranyomtathatod.${docErr}`, "err");
  } else {
    setBtnProgress(btn, 1, printed ? "Kinyomtatva" : "Mentve");
    toast(`${res.log.product_name} #${res.log.thaw_code} ${printed ? "mentve és kinyomtatva" : "mentve"}.${docErr}`, docErr ? "err" : "ok");
    if (!reduceMotion) await sleep(700);
  }
  await loadProducts();
  show("home");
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
      <div class="row-wrap"><input class="input grow" name="barcode" value="${v("barcode")}" placeholder="Üresen hagyható">
      ${learn ? "" : `<button type="button" class="icon-btn js-scan-field" aria-label="Vonalkód beolvasása"><svg class="ico"><use href="#i-scan"/></svg></button>`}</div></label>
    <label class="switch"><input type="checkbox" name="is_quick_button" ${chk("is_quick_button", learn)}><span class="track"></span>Gyorsgomb a kezdőképernyőn</label>
    <label class="switch"><input type="checkbox" name="require_factory_expiry" ${chk("require_factory_expiry")}><span class="track"></span>Gyári lejárat kötelező</label>
    ${learn ? "" : `
    <label class="field"><span>Következő sorszám</span><input class="input" name="seq_next" type="number" min="1" max="999999" value="${v("seq_next", 1)}"></label>
    <label class="field"><span>Sorrend a listában</span><input class="input" name="sort_order" type="number" value="${v("sort_order", 0)}"></label>
    <label class="field full"><span>Saját matricaszöveg (nem kötelező)</span>
      <input class="input" name="custom_label_text" maxlength="300" value="${v("custom_label_text")}" placeholder="#{kod} | Fog: {fog}">
      <small class="muted">Helyőrzők: {kod} {nev} {kategoria} {fog} {kiolv} {kivet} {gyari} {db}. Új sor: |</small></label>
    <label class="field full"><span>Külön Word/Excel sablon (nem kötelező)</span><input class="input" name="template_name" value="${v("template_name")}" placeholder="pl. kifli → templates/kifli.xlsx"></label>`}
    <datalist id="catList">${[...new Set(state.products.map((x) => x.category))].map((c) => `<option value="${esc(c)}">`).join("")}</datalist>
    <button type="submit" class="btn btn-go full">${learn ? "Mentés és tovább a kiolvasztáshoz" : "Mentés"}</button>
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
  };
  if (f.get("seq_next")) out.seq_next = num("seq_next", 1);
  return out;
}

function openLearn(code, factoryExpiry) {
  state.learnBarcode = code; state.learnExpiry = factoryExpiry;
  $("#learnForm").innerHTML = productFormHtml({ barcode: code }, { learn: true });
  show("learn");
  setTimeout(() => $("#learnForm").elements.name.focus(), 60);
}
$("#learnForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const p = await api("/api/products", { method: "POST", body: readProductForm(e.target) });
    await loadProducts();
    toast(`${p.name} felvéve`);
    openConfirm(p, { barcode: state.learnBarcode, factoryExpiry: state.learnExpiry });
  } catch (err) { toast(err.message, "err"); }
});

// ---------------------------------------------------------------------------
// Egyedi matrica
// ---------------------------------------------------------------------------
const customLines = () => [$("#xL1").value, $("#xL2").value, $("#xL3").value];
const drawCustom = () => renderLabel($("#xCanvas"), customLines(), state.settings);
$("#customBtn").addEventListener("click", () => {
  state.customQty = 1; $("#xQty").textContent = "1";
  setBtnProgress($("#xPrint"), 0, "Nyomtatás");
  show("custom"); drawCustom(); setTimeout(() => $("#xL1").focus(), 60);
});
["#xL1", "#xL2", "#xL3"].forEach((s) => $(s).addEventListener("input", drawCustom));
$$("[data-xqty]").forEach((b) => b.addEventListener("click", () => {
  state.customQty = Math.max(1, Math.min(99, state.customQty + Number(b.dataset.xqty)));
  $("#xQty").textContent = state.customQty; bump($("#xQty"));
}));
$("#xPrint").addEventListener("click", async () => {
  const btn = $("#xPrint");
  if (!customLines().some((l) => l.trim())) { toast("Írj be legalább egy sort.", "err"); shake($("#xL1")); return; }
  try {
    await ensurePrinterReady();
    btn.disabled = true;
    const stage = $("#view-custom .printer-stage");
    stage.classList.remove("printing"); void stage.offsetWidth; stage.classList.add("printing");
    const ok = await printLines(customLines(), state.customQty, (p) => setBtnProgress(btn, p, `Nyomtatás… ${Math.round(p * 100)}%`));
    toast(ok ? "Kinyomtatva" : "A nyomtatás ki van kapcsolva a beállításokban.", ok ? "ok" : "err");
  } catch (e) { if (e.name !== "NotFoundError") toast(e.message, "err"); }
  btn.disabled = false; setBtnProgress(btn, 0, "Nyomtatás");
});

// ---------------------------------------------------------------------------
// Napló
// ---------------------------------------------------------------------------
async function loadLog() {
  if (!$("#logDay").value) $("#logDay").value = todayIso();
  if (!$("#exportMonth").value) $("#exportMonth").value = todayIso().slice(0, 7);
  updateExportLinks();
  try {
    const logs = await api(`/api/logs?day=${$("#logDay").value}`);
    state.logs = logs;
    $("#logList").innerHTML = logs.length ? logs.map((l) => `
      <div class="row">
        <span class="code">#${esc(l.thaw_code)}</span>
        <span class="grow"><b>${esc(l.product_name)}${l.quantity > 1 ? `<span class="badge">${l.quantity} db</span>` : ""}</b>
          <span class="meta">Kivéve ${fmtShort(l.removed_at)} · kiolvad ${fmtShort(l.thawed_at)}</span><br>
          <span class="meta">Fogyasztható: <span class="due-txt">${fmtFull(l.consume_until)}</span>${l.factory_expiry ? ` · gyári lejárat ${esc(l.factory_expiry.replaceAll("-", "."))}.` : ""}</span></span>
        <button type="button" class="icon-btn" data-reprint="${l.id}" aria-label="Újranyomtatás: ${esc(l.product_name)} #${esc(l.thaw_code)}"><svg class="ico"><use href="#i-print"/></svg></button>
      </div>`).join("") : `<div class="empty">Ezen a napon nem volt kiolvasztás.</div>`;
    const docs = await api("/api/documents");
    $("#docFiles").innerHTML = docs.files.slice(0, 8).map((f) =>
      `<a class="row" href="/api/documents/file/${encodeURIComponent(f.name)}" download>
        <span class="grow"><b>${esc(f.name)}</b><span class="meta">Utoljára módosítva: ${esc(f.modified.replace("T", " "))}</span></span>
        <svg class="ico"><use href="#i-down"/></svg></a>`).join("");
  } catch (e) { toast(e.message, "err"); }
}
function updateExportLinks() {
  const m = $("#exportMonth").value;
  $("#dlDocx").href = `/api/export-docx?month=${m}`;
  $("#dlXlsx").href = `/api/export-xlsx?month=${m}`;
}
$("#logDay").addEventListener("change", loadLog);
$("#exportMonth").addEventListener("change", updateExportLinks);
for (const id of ["#dlDocx", "#dlXlsx"]) {
  $(id).addEventListener("click", async (e) => {
    e.preventDefault();
    const res = await fetch($(id).href);
    if (!res.ok) { toast((await res.json().catch(() => ({}))).detail || "Ehhez a hónaphoz még nincs napló.", "err"); return; }
    const blob = await res.blob();
    const name = (res.headers.get("content-disposition") || "").match(/filename="?([^";]+)"?/)?.[1] || "haccp";
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  });
}
$("#logList").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-reprint]");
  if (!b) return;
  const l = state.logs.find((x) => x.id === Number(b.dataset.reprint));
  try {
    await ensurePrinterReady();
    b.disabled = true;
    if (await printLines(l.label_lines, l.quantity)) toast(`#${l.thaw_code} újranyomtatva`);
    else toast("A nyomtatás ki van kapcsolva a beállításokban.", "err");
  } catch (err) { if (err.name !== "NotFoundError") toast(err.message, "err"); }
  b.disabled = false;
});
$("#rebuildBtn").addEventListener("click", async () => {
  const m = $("#exportMonth").value;
  if (!confirm(`A(z) ${m} havi Word és Excel napló újra elkészül az adatbázisból, az előző változat a backup mappába kerül. Folytatod?`)) return;
  if (!(await adminUnlocked())) { toast("Ehhez vezetői belépés kell.", "err"); show("admin"); return; }
  try {
    const r = await api("/api/documents/rebuild", { method: "POST", body: { month: m } });
    toast(r.errors.length ? r.errors.join(" ") : `Újraépítve: ${r.written.join(", ") || "ebben a hónapban nincs adat"}`, r.errors.length ? "err" : "ok");
    loadLog();
  } catch (e) { toast(e.message, "err"); }
});

// ---------------------------------------------------------------------------
// Termékek / Admin
// ---------------------------------------------------------------------------
async function adminUnlocked() {
  if (state.settings.admin_pin_set !== "1") return true;
  try { await api("/api/admin/check", { method: "POST" }); return true; } catch { return false; }
}
async function openAdmin() {
  const ok = await adminUnlocked();
  $("#adminLock").classList.toggle("hidden", ok);
  $("#adminBody").classList.toggle("hidden", !ok);
  if (ok) { renderProdList(); fillSettingsForm(); } else setTimeout(() => $("#pinInput").focus(), 60);
}
$("#pinBtn").addEventListener("click", async () => {
  sessionStorage.setItem("adminPin", $("#pinInput").value);
  $("#pinInput").value = "";
  if (await adminUnlocked()) openAdmin();
  else { sessionStorage.removeItem("adminPin"); shake($("#pinInput")); toast("Hibás PIN-kód.", "err"); }
});
$("#pinInput").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#pinBtn").click(); });

$$(".subtab").forEach((t) => t.addEventListener("click", () => {
  $$(".subtab").forEach((x) => x.classList.toggle("active", x === t));
  $("#sub-products").classList.toggle("hidden", t.dataset.sub !== "products");
  $("#sub-settings").classList.toggle("hidden", t.dataset.sub !== "settings");
}));

function renderProdList() {
  const q = $("#prodSearch").value.trim().toLowerCase();
  const items = state.products.filter((p) => !q || [p.name, p.barcode, p.category].some((x) => (x || "").toLowerCase().includes(q)));
  $("#prodList").innerHTML = items.length ? items.map((p) => `
    <button type="button" class="row" data-edit="${p.id}">
      <span class="code">#${p.seq_next}</span>
      <span class="grow"><b>${esc(p.name)}${p.is_quick_button ? '<span class="badge">gyorsgomb</span>' : ""}</b>
      <span class="meta">${esc(p.category)} · ${p.thaw_hours} ó kiolvad · ${esc(shelfText(p))} a ${p.shelf_life_base === "removed" ? "kivételtől" : "kiolvadástól"}${p.barcode ? ` · ${esc(p.barcode)}` : ""}</span></span>
      <svg class="ico"><use href="#i-pen"/></svg>
    </button>`).join("") : `<div class="empty">Nincs ilyen termék. Az „Új termék” gombbal felveheted.</div>`;
}
$("#prodSearch").addEventListener("input", renderProdList);
$("#prodList").addEventListener("click", (e) => {
  const b = e.target.closest("[data-edit]");
  if (b) openProduct(state.products.find((p) => p.id === Number(b.dataset.edit)));
});
$("#newProdBtn").addEventListener("click", () => openProduct(null));

function openProduct(p) {
  state.editing = p;
  $("#pTitle").textContent = p ? p.name : "Új termék";
  const form = $("#productForm");
  form.innerHTML = productFormHtml(p);
  $(".js-delete", form)?.addEventListener("click", async () => {
    if (!confirm(`Törlöd ezt a terméket: ${p.name}? A korábbi naplóbejegyzések megmaradnak.`)) return;
    try { await api(`/api/products/${p.id}`, { method: "DELETE" }); await loadProducts(); toast(`${p.name} törölve`); show("admin"); }
    catch (e) { toast(e.message, "err"); }
  });
  $(".js-scan-field", form)?.addEventListener("click", async () => {
    try { const c = await scanBarcode(); if (c) form.elements.barcode.value = c; } catch (e) { toast(e.message, "err"); }
  });
  show("product");
}
$("#productForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = readProductForm(e.target);
  try {
    if (state.editing) await api(`/api/products/${state.editing.id}`, { method: "PUT", body });
    else await api("/api/products", { method: "POST", body });
    await loadProducts();
    toast(`${body.name} mentve`);
    show("admin");
  } catch (err) { toast(err.message, "err"); }
});

// --- Beállítások ---
const SAMPLE = ["#4", "Fog: 2026.12.31. 15:00"];
function settingsFromForm() {
  const out = {};
  for (const el of $("#settingsForm").elements) {
    if (!el.name || el.name === "label_size") continue;
    out[el.name] = el.type === "checkbox" ? (el.checked ? "1" : "0") : el.value;
  }
  return out;
}
function drawSettingsPreview() {
  const f = $("#settingsForm").elements;
  renderLabel($("#sCanvas"), SAMPLE, { ...state.settings, ...settingsFromForm() });
  $("#wmStrengthVal").textContent = f.watermark_strength.value;
  $("#wmSizeVal").textContent = f.watermark_size.value;
}
async function fillSettingsForm() {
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
  const size = `${s.label_width_mm}x${s.label_height_mm}`;
  f.elements.label_size.value = [...f.elements.label_size.options].some((o) => o.value === size) ? size : "custom";
  $("#logoPreview").src = `/api/logo?t=${Date.now()}`;
  $("#logoDelete").classList.toggle("hidden", s.logo_custom !== "1");
  const docs = await api("/api/documents").catch(() => ({ templates: [] }));
  $("#tplList").textContent = docs.templates.length ? `Feltöltve: ${docs.templates.join(", ")}` : "Még nincs saját sablon, addig az egyszerű alapsablon készül.";
  drawSettingsPreview();
}
$("#settingsForm").addEventListener("input", (e) => {
  if (e.target.name === "label_size" && e.target.value !== "custom") {
    const [w, h] = e.target.value.split("x");
    e.target.form.elements.label_width_mm.value = w; e.target.form.elements.label_height_mm.value = h;
  }
  drawSettingsPreview();
});
$("#settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const values = settingsFromForm();
  const newPin = values.admin_pin; delete values.admin_pin;
  if (newPin) values.admin_pin = newPin;
  try {
    state.settings = await api("/api/settings", { method: "PUT", body: { values } });
    if (newPin) sessionStorage.setItem("adminPin", newPin);
    updatePrinterBtn(); await loadProducts();
    toast("Beállítások mentve");
  } catch (err) { toast(err.message, "err"); }
});
async function uploadLogo(file) {
  const fd = new FormData(); fd.append("file", file);
  await api("/api/logo", { method: "POST", body: fd });
}
$("#logoFile").addEventListener("change", async (e) => {
  const file = e.target.files[0]; if (!file) return;
  try {
    await uploadLogo(file);
    state.settings = await api("/api/settings"); await loadLogo(state.settings.has_logo);
    toast("Logó lecserélve"); fillSettingsForm();
  } catch (err) { toast(err.message, "err"); }
  e.target.value = "";
});
$("#logoDelete").addEventListener("click", async () => {
  try {
    await api("/api/logo", { method: "DELETE" });
    state.settings = await api("/api/settings"); await loadLogo(state.settings.has_logo);
    toast("Újra a róka-logó van a matricán"); fillSettingsForm();
  } catch (err) { toast(err.message, "err"); }
});
$("#tplFile").addEventListener("change", async (e) => {
  const file = e.target.files[0]; if (!file) return;
  const fd = new FormData(); fd.append("file", file);
  try {
    await api("/api/templates", { method: "POST", body: fd });
    toast(`${file.name} feltöltve. A következő hónaptól, vagy „Napló újraépítése” után ezt használja.`); fillSettingsForm();
  } catch (err) { toast(err.message, "err"); }
  e.target.value = "";
});

// ---------------------------------------------------------------------------
// Indulás
// ---------------------------------------------------------------------------
(async function init() {
  try {
    state.settings = await api("/api/settings");
    await loadLogo(state.settings.has_logo);
    await loadProducts();
  } catch (e) { toast(`A szerver nem érhető el: ${e.message}`, "err"); }
  updatePrinterBtn();
  if (state.settings.print_mode === "bluetooth") printer.reconnect().catch(() => {});
  show("home");
})();
