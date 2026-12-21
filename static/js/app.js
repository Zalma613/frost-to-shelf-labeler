import { renderLabel, toPrintCanvas, canvasToRows, loadLogo } from "./label.js";
import { NiimbotBle } from "./niimbot.js";
import { scanBarcode } from "./scanner.js";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = {
  settings: {}, products: [], view: "home", prevView: "home",
  confirm: null,       // { product, preview, qty, labelLines, edited, barcode, nameOverride }
  learnBarcode: null, learnExpiry: null, editing: null, customQty: 1,
};
const printer = new NiimbotBle();

// ---------------------------------------------------------------------------
// Segédek
// ---------------------------------------------------------------------------
function pin() { return sessionStorage.getItem("adminPin") || ""; }

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (pin()) headers["X-Admin-Pin"] = pin();
  let body = opts.body;
  if (body && !(body instanceof FormData)) { headers["Content-Type"] = "application/json"; body = JSON.stringify(body); }
  const res = await fetch(path, { method: opts.method || "GET", headers, body });
  if (!res.ok) {
    let msg = `Hiba (${res.status})`;
    try {
      const j = await res.json();
      msg = Array.isArray(j.detail) ? j.detail.map((d) => d.msg.replace(/^Value error, /, "")).join("; ") : (j.detail || msg);
    } catch { /* nem JSON */ }
    const err = new Error(msg); err.status = res.status; throw err;
  }
  return res.status === 204 ? null : res.json();
}

let toastTimer;
function toast(msg, kind = "") {
  const t = $("#toast");
  t.textContent = msg; t.className = `toast ${kind}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), kind === "err" ? 6000 : 3000);
}
function busy(on, text = "Nyomtatás…") { $("#busy").classList.toggle("hidden", !on); $("#busyText").textContent = text; }

const fmtDT = (iso) => {
  if (!iso) return "–";
  const d = new Date(iso);
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}.${p(d.getMonth() + 1)}.${p(d.getDate())}. ${p(d.getHours())}:${p(d.getMinutes())}`;
};
const ruleText = (p) => {
  const parts = [];
  if (p.thaw_hours) parts.push(`+${p.thaw_hours} ó kiolv.`);
  const sl = [p.shelf_life_days ? `${p.shelf_life_days} nap` : "", p.shelf_life_hours ? `${p.shelf_life_hours} óra` : ""].filter(Boolean).join(" ");
  if (sl) parts.push(`+${sl}`);
  return parts.join(", ") || "azonnal";
};
const todayIso = () => { const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 10); };

// ---------------------------------------------------------------------------
// Navigáció
// ---------------------------------------------------------------------------
function show(view) {
  if (view !== state.view) state.prevView = state.view;
  state.view = view;
  $$(".view").forEach((v) => v.classList.toggle("hidden", v.id !== `view-${view}`));
  const tab = { confirm: "home", learn: "home", custom: "home", product: "admin" }[view] || view;
  $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tab));
  window.scrollTo(0, 0);
  if (view === "home") setTimeout(() => $("#manualCode").focus({ preventScroll: true }), 50);
  if (view === "log") loadLog();
  if (view === "admin") openAdmin();
}
$$(".tab").forEach((t) => t.addEventListener("click", () => show(t.dataset.tab)));
$$(".js-back").forEach((b) => b.addEventListener("click", () => show("home")));

// ---------------------------------------------------------------------------
// Nyomtató
// ---------------------------------------------------------------------------
function updatePrinterBtn() {
  const b = $("#printerBtn"), mode = state.settings.print_mode;
  if (mode === "bluetooth") {
    b.className = `printer-btn ${printer.connected ? "on" : "off"}`;
    b.querySelector("span").textContent = printer.connected ? "B1 csatlakozva" : "Csatlakozás";
  } else {
    b.className = "printer-btn neutral";
    b.querySelector("span").textContent = { usb: "USB (szerver)", ble_server: "BT (szerver)", none: "Nincs nyomtatás" }[mode] || "Nyomtató";
  }
}
printer.addEventListener("change", updatePrinterBtn);

$("#printerBtn").addEventListener("click", async () => {
  if (state.settings.print_mode !== "bluetooth") { toast("A nyomtatási mód az Admin → Beállítások alatt állítható."); return; }
  if (printer.connected) { if (confirm("Leválasztod a nyomtatót?")) printer.disconnect(); return; }
  try { await printer.connect(); toast("Nyomtató csatlakoztatva ✔", "ok"); }
  catch (e) { if (e.name !== "NotFoundError") toast(e.message, "err"); }
});

/** Felhasználói koppintásból hívandó, mielőtt bármi lassú történik (BT eszközválasztó miatt). */
async function ensurePrinterReady() {
  if (state.settings.print_mode !== "bluetooth" || printer.connected) return;
  if (await printer.reconnect()) return;
  await printer.connect();
}

async function printLines(lines, qty) {
  const s = state.settings;
  if (s.print_mode === "none") return false;
  const pc = toPrintCanvas(renderLabel(document.createElement("canvas"), lines, s), s);
  if (s.print_mode === "bluetooth") {
    busy(true, "Nyomtatás…");
    try {
      await printer.print(canvasToRows(pc), qty, Number(s.print_density || 3),
        (p) => { $("#busyText").textContent = `Nyomtatás… ${Math.round(p * 100)}%`; });
    } finally { busy(false); }
  } else {
    busy(true, "Nyomtatás (szerver)…");
    try { await api("/api/print-image", { method: "POST", body: { image: pc.toDataURL("image/png"), quantity: qty } }); }
    finally { busy(false); }
  }
  return true;
}

// ---------------------------------------------------------------------------
// Főképernyő
// ---------------------------------------------------------------------------
async function loadProducts() {
  state.products = await api("/api/products");
  const quick = state.products.filter((p) => p.is_quick_button);
  $("#quickGrid").innerHTML = quick.length
    ? quick.map((p) => `<button type="button" class="quick-btn" data-pid="${p.id}">${esc(p.name)}<small>${esc(ruleText(p))}</small></button>`).join("")
    : `<p class="empty">Nincs gyorsgomb. Az Admin fülön bármely terméknél bekapcsolható.</p>`;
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
// Megerősítő kártya
// ---------------------------------------------------------------------------
async function openConfirm(product, { barcode = null, factoryExpiry = null } = {}) {
  if (!product) return;
  try {
    const preview = await api("/api/thaw/preview", { method: "POST", body: { product_id: product.id } });
    state.confirm = { product, preview, qty: 1, labelLines: preview.label_lines, edited: false, barcode, nameOverride: null };
  } catch (e) { toast(e.message, "err"); return; }
  const c = state.confirm;
  $("#cName").textContent = product.name;
  $("#cNameInput").value = product.name; $("#cNameInput").classList.add("hidden");
  $("#cRemoved").textContent = fmtDT(c.preview.removed_at);
  $("#cThawed").textContent = fmtDT(c.preview.thawed_at);
  $("#cConsume").textContent = fmtDT(c.preview.consume_until);
  $("#cExpiry").value = factoryExpiry || "";
  $("#cExpReq").classList.toggle("hidden", !product.require_factory_expiry);
  $("#cQty").textContent = "1";
  $("#cLinesEdit").classList.add("hidden");
  drawConfirm();
  show("confirm");
}
function drawConfirm() { renderLabel($("#cCanvas"), state.confirm.labelLines, state.settings); }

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
  $("#cQty").textContent = state.confirm.qty;
}));

$("#cSave").addEventListener("click", async () => {
  const c = state.confirm;
  if (c.product.require_factory_expiry && !$("#cExpiry").value) { toast("Add meg a gyári lejáratot!", "err"); $("#cExpiry").focus(); return; }
  try { await ensurePrinterReady(); }
  catch (e) { if (!confirm(`A nyomtató nem érhető el (${e.message}).\nMentsem nyomtatás nélkül? (Később a Napló fülön újranyomtatható.)`)) return; }

  const btn = $("#cSave"); btn.disabled = true;
  let res;
  try {
    busy(true, "Mentés…");
    res = await api("/api/thaw", { method: "POST", body: {
      product_id: c.product.id, quantity: c.qty, factory_expiry: $("#cExpiry").value || null,
      name_override: c.nameOverride, barcode: c.barcode,
      label_lines: c.edited ? c.labelLines : null, preview_code: c.preview.thaw_code,
    } });
  } catch (e) { busy(false); btn.disabled = false; toast(e.message, "err"); return; }
  busy(false);

  let printed = false, printErr = null;
  try { printed = await printLines(res.label_lines, c.qty); } catch (e) { printErr = e; }
  btn.disabled = false;

  const docErr = res.documents?.errors?.length ? ` ⚠ Napló: ${res.documents.errors.join(" ")}` : "";
  if (printErr) toast(`Mentve (#${res.log.thaw_code}), de a nyomtatás nem sikerült: ${printErr.message}. Napló fülön újranyomtatható.${docErr}`, "err");
  else toast(`✔ Mentve: #${res.log.thaw_code}${printed ? " – nyomtatva" : ""}${docErr}`, docErr ? "err" : "ok");
  show("home");
});

// ---------------------------------------------------------------------------
// Termék űrlap (tanítás + admin)
// ---------------------------------------------------------------------------
function productFormHtml(p, { learn = false } = {}) {
  const v = (k, d = "") => esc(p?.[k] ?? d);
  const chk = (k, d = false) => ((p?.[k] ?? d) ? "checked" : "");
  const base = p?.shelf_life_base || "thawed";
  return `
    <label class="field full"><span>Termék neve *</span><input name="name" required maxlength="100" value="${v("name")}" placeholder="pl. Hotdog kifli"></label>
    <label class="field"><span>Kategória / naplócsoport</span><input name="category" list="catList" value="${v("category", "Egyéb")}"></label>
    <label class="field"><span>Vonalkód</span>
      <div class="row-wrap"><input name="barcode" class="grow" value="${v("barcode")}" placeholder="(üres = csak gyorsgomb)">
      ${learn ? "" : `<button type="button" class="btn btn-ghost btn-sm js-scan-field">📷</button>`}</div></label>
    <label class="field"><span>Kiolvadási idő (óra)</span><input name="thaw_hours" type="number" min="0" max="240" step="0.25" value="${v("thaw_hours", 8)}"></label>
    <div class="field"><span>Fogyasztható (nap + óra)</span>
      <div class="row-wrap"><input name="shelf_life_days" type="number" min="0" max="730" value="${v("shelf_life_days", 10)}" style="max-width:110px"> nap
      <input name="shelf_life_hours" type="number" min="0" max="8760" value="${v("shelf_life_hours", 0)}" style="max-width:110px"> óra</div></div>
    <div class="field full"><span>A fogyaszthatóságot számolja…</span>
      <div class="seg">
        <label><input type="radio" name="shelf_life_base" value="thawed" ${base === "thawed" ? "checked" : ""}><span>Kiolvadástól</span></label>
        <label><input type="radio" name="shelf_life_base" value="removed" ${base === "removed" ? "checked" : ""}><span>Kivételtől</span></label>
      </div></div>
    <label class="check"><input type="checkbox" name="is_quick_button" ${chk("is_quick_button", learn)}> Gyorsgomb a főképernyőn</label>
    <label class="check"><input type="checkbox" name="require_factory_expiry" ${chk("require_factory_expiry")}> Gyári lejárat kötelező</label>
    ${learn ? "" : `
    <label class="field full"><span>Egyedi matricaszöveg (opcionális)</span>
      <input name="custom_label_text" maxlength="300" value="${v("custom_label_text")}" placeholder="pl. #{kod} | {nev} | Fog: {fog}">
      <small class="muted">Helyőrzők: {kod} {nev} {kategoria} {fog} {kiolv} {kivet} {gyari} {db} – sorok elválasztása: |</small></label>
    <label class="field"><span>Külön Word/Excel sablon (opcionális)</span><input name="template_name" value="${v("template_name")}" placeholder="pl. kifli (= templates/kifli.xlsx)"></label>
    <label class="field"><span>Sorrend</span><input name="sort_order" type="number" value="${v("sort_order", 0)}"></label>`}
    <datalist id="catList">${[...new Set(state.products.map((x) => x.category))].map((c) => `<option value="${esc(c)}">`).join("")}</datalist>
    <button type="submit" class="btn btn-success btn-lg full">💾 ${learn ? "Mentés és tovább a kiolvasztáshoz" : "Mentés"}</button>
    ${!learn && p?.id ? `<button type="button" class="btn btn-danger full js-delete">🗑 Termék törlése</button>` : ""}
    <button type="button" class="btn btn-ghost full js-cancel">Mégse</button>`;
}

function readProductForm(form) {
  const f = new FormData(form);
  const num = (k, d = 0) => (f.get(k) === null || f.get(k) === "" ? d : Number(f.get(k)));
  return {
    name: f.get("name"), category: f.get("category") || "Egyéb", barcode: f.get("barcode") || null,
    thaw_hours: num("thaw_hours"), shelf_life_days: num("shelf_life_days"), shelf_life_hours: num("shelf_life_hours"),
    shelf_life_base: f.get("shelf_life_base") || "thawed",
    is_quick_button: f.get("is_quick_button") === "on", require_factory_expiry: f.get("require_factory_expiry") === "on",
    custom_label_text: f.get("custom_label_text") || null, template_name: f.get("template_name") || null,
    sort_order: num("sort_order"),
  };
}

function openLearn(code, factoryExpiry) {
  state.learnBarcode = code; state.learnExpiry = factoryExpiry;
  const form = $("#learnForm");
  form.innerHTML = productFormHtml({ barcode: code }, { learn: true });
  $(".js-cancel", form).addEventListener("click", () => show("home"));
  show("learn");
  setTimeout(() => form.elements.name.focus(), 50);
}
$("#learnForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const p = await api("/api/products", { method: "POST", body: readProductForm(e.target) });
    await loadProducts();
    toast(`Új termék mentve: ${p.name}`, "ok");
    openConfirm(p, { barcode: state.learnBarcode, factoryExpiry: state.learnExpiry });
  } catch (err) { toast(err.message, "err"); }
});

// ---------------------------------------------------------------------------
// Egyedi matrica
// ---------------------------------------------------------------------------
const customLines = () => [$("#xL1").value, $("#xL2").value, $("#xL3").value];
const drawCustom = () => renderLabel($("#xCanvas"), customLines(), state.settings);
$("#customBtn").addEventListener("click", () => { state.customQty = 1; $("#xQty").textContent = "1"; drawCustom(); show("custom"); });
["#xL1", "#xL2", "#xL3"].forEach((s) => $(s).addEventListener("input", drawCustom));
$$("[data-xqty]").forEach((b) => b.addEventListener("click", () => {
  state.customQty = Math.max(1, Math.min(99, state.customQty + Number(b.dataset.xqty)));
  $("#xQty").textContent = state.customQty;
}));
$("#xPrint").addEventListener("click", async () => {
  if (!customLines().some((l) => l.trim())) { toast("Írj be legalább egy sort!", "err"); return; }
  try {
    await ensurePrinterReady();
    if (await printLines(customLines(), state.customQty)) toast("✔ Nyomtatva", "ok");
    else toast("A nyomtatás ki van kapcsolva a beállításokban.", "err");
  } catch (e) { if (e.name !== "NotFoundError") toast(e.message, "err"); }
});

// ---------------------------------------------------------------------------
// Napló & Export
// ---------------------------------------------------------------------------
async function loadLog() {
  if (!$("#logDay").value) $("#logDay").value = todayIso();
  if (!$("#exportMonth").value) $("#exportMonth").value = todayIso().slice(0, 7);
  updateExportLinks();
  try {
    const logs = await api(`/api/logs?day=${$("#logDay").value}`);
    $("#logList").innerHTML = logs.length ? logs.map((l) => `
      <div class="item">
        <div class="grow"><b>#${esc(l.thaw_code)} · ${esc(l.product_name)} ${l.quantity > 1 ? `<span class="badge">${l.quantity} db</span>` : ""}</b>
          <div class="meta">Kivétel ${fmtDT(l.removed_at)} · Kiolvad ${fmtDT(l.thawed_at)} · <b style="display:inline">Fog: ${fmtDT(l.consume_until)}</b>
          ${l.factory_expiry ? ` · Gyári: ${esc(l.factory_expiry.replaceAll("-", "."))}.` : ""}</div></div>
        <button type="button" class="btn btn-ghost btn-sm" data-reprint="${l.id}">🖨️ Újranyomtatás</button>
      </div>`).join("") : `<p class="empty">Nincs kiolvasztás ezen a napon.</p>`;
    state.logs = logs;
    const docs = await api("/api/documents");
    $("#docFiles").innerHTML = docs.files.slice(0, 12).map((f) =>
      `<a class="item" href="/api/documents/file/${encodeURIComponent(f.name)}" download><span class="grow"><b>${esc(f.name)}</b><span class="meta">módosítva ${esc(f.modified.replace("T", " "))}</span></span>⬇</a>`).join("");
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
  $(id).addEventListener("click", async (e) => {   // érthető hibaüzenet, ha még nincs fájl
    e.preventDefault();
    const res = await fetch($(id).href);
    if (!res.ok) { toast((await res.json().catch(() => ({}))).detail || "Nincs fájl.", "err"); return; }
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
    if (await printLines(l.label_lines, l.quantity)) toast(`✔ Újranyomtatva: #${l.thaw_code}`, "ok");
  } catch (err) { if (err.name !== "NotFoundError") toast(err.message, "err"); }
});
$("#rebuildBtn").addEventListener("click", async () => {
  const m = $("#exportMonth").value;
  if (!confirm(`A(z) ${m} havi Word/Excel napló újra lesz építve az adatbázisból (a régi fájl a backup mappába kerül). Mehet?`)) return;
  try {
    if (!(await adminUnlocked())) { show("admin"); return; }
    const r = await api("/api/documents/rebuild", { method: "POST", body: { month: m } });
    toast(r.errors.length ? r.errors.join(" ") : `✔ Újraépítve: ${r.written.join(", ") || "nincs adat"}`, r.errors.length ? "err" : "ok");
    loadLog();
  } catch (e) { toast(e.message, "err"); }
});

// ---------------------------------------------------------------------------
// Admin
// ---------------------------------------------------------------------------
async function adminUnlocked() {
  if (state.settings.admin_pin_set !== "1") return true;
  try { await api("/api/admin/check", { method: "POST" }); return true; } catch { return false; }
}
async function openAdmin() {
  const ok = await adminUnlocked();
  $("#adminLock").classList.toggle("hidden", ok);
  $("#adminBody").classList.toggle("hidden", !ok);
  if (ok) { renderProdList(); fillSettingsForm(); } else setTimeout(() => $("#pinInput").focus(), 50);
}
$("#pinBtn").addEventListener("click", async () => {
  sessionStorage.setItem("adminPin", $("#pinInput").value);
  $("#pinInput").value = "";
  if (await adminUnlocked()) openAdmin(); else { sessionStorage.removeItem("adminPin"); toast("Hibás PIN", "err"); }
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
    <button type="button" class="item" data-edit="${p.id}" style="border:0;text-align:left;cursor:pointer;font:inherit">
      <span class="grow"><b>${esc(p.name)}${p.is_quick_button ? '<span class="badge">gyorsgomb</span>' : ""}</b>
      <span class="meta">${esc(p.category)} · ${esc(ruleText(p))} (${p.shelf_life_base === "removed" ? "kivételtől" : "kiolvadástól"})${p.barcode ? ` · ${esc(p.barcode)}` : ""}</span></span>✏️
    </button>`).join("") : `<p class="empty">Nincs találat.</p>`;
}
$("#prodSearch").addEventListener("input", renderProdList);
$("#prodList").addEventListener("click", (e) => {
  const b = e.target.closest("[data-edit]");
  if (b) openProduct(state.products.find((p) => p.id === Number(b.dataset.edit)));
});
$("#newProdBtn").addEventListener("click", () => openProduct(null));

function openProduct(p) {
  state.editing = p;
  $("#pTitle").textContent = p ? `Termék szerkesztése: ${p.name}` : "Új termék";
  const form = $("#productForm");
  form.innerHTML = productFormHtml(p);
  $(".js-cancel", form).addEventListener("click", () => show("admin"));
  $(".js-delete", form)?.addEventListener("click", async () => {
    if (!confirm(`Biztosan törlöd: ${p.name}? (A korábbi naplóbejegyzések megmaradnak.)`)) return;
    try { await api(`/api/products/${p.id}`, { method: "DELETE" }); await loadProducts(); toast("Törölve", "ok"); show("admin"); }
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
    toast("✔ Mentve", "ok");
    show("admin");
  } catch (err) { toast(err.message, "err"); }
});

// --- Beállítások ---
const SAMPLE = ["#4", "Fog: 2026.12.31. 15:20"];
function settingsFromForm() {
  const f = $("#settingsForm"), out = {};
  for (const el of f.elements) {
    if (!el.name || el.name === "label_size") continue;
    if (el.type === "checkbox") out[el.name] = el.checked ? "1" : "0";
    else out[el.name] = el.value;
  }
  return out;
}
function drawSettingsPreview() {
  renderLabel($("#sCanvas"), SAMPLE, { ...state.settings, ...settingsFromForm() });
  $("#wmStrengthVal").textContent = $("#settingsForm").elements.watermark_strength.value;
  $("#wmSizeVal").textContent = $("#settingsForm").elements.watermark_size.value;
}
async function fillSettingsForm() {
  const f = $("#settingsForm"), s = state.settings;
  try {
    const ports = await api("/api/printer/ports");
    f.elements.serial_port.innerHTML = `<option value="">– válassz –</option>` +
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
  $("#logoPreview").classList.toggle("hidden", s.has_logo !== "1");
  if (s.has_logo === "1") $("#logoPreview").src = `/api/logo?t=${Date.now()}`;
  const docs = await api("/api/documents").catch(() => ({ templates: [] }));
  $("#tplList").textContent = docs.templates.length ? `Feltöltve: ${docs.templates.join(", ")}` : "Még nincs saját sablon (az alapsablon készül el automatikusan).";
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
    updatePrinterBtn(); toast("✔ Beállítások mentve", "ok");
  } catch (err) { toast(err.message, "err"); }
});
$("#logoFile").addEventListener("change", async (e) => {
  const file = e.target.files[0]; if (!file) return;
  const fd = new FormData(); fd.append("file", file);
  try {
    await api("/api/logo", { method: "POST", body: fd });
    state.settings.has_logo = "1"; await loadLogo("1");
    $("#settingsForm").elements.watermark_enabled.checked = true;
    toast("✔ Logó feltöltve – ne felejtsd el menteni a beállításokat", "ok");
    fillSettingsForm();
  } catch (err) { toast(err.message, "err"); }
  e.target.value = "";
});
$("#logoDelete").addEventListener("click", async () => {
  try { await api("/api/logo", { method: "DELETE" }); state.settings.has_logo = "0"; await loadLogo("0"); fillSettingsForm(); }
  catch (err) { toast(err.message, "err"); }
});
$("#tplFile").addEventListener("change", async (e) => {
  const file = e.target.files[0]; if (!file) return;
  const fd = new FormData(); fd.append("file", file);
  try { await api("/api/templates", { method: "POST", body: fd }); toast("✔ Sablon feltöltve (a következő hónaptól, vagy „újraépítés” után érvényes)", "ok"); fillSettingsForm(); }
  catch (err) { toast(err.message, "err"); }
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
