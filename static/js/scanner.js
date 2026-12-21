// Kamerás vonalkód-olvasás. Elsődlegesen a böngésző beépített BarcodeDetector-a
// (Chrome Android), ha az nincs, a helyben tárolt html5-qrcode könyvtár. Nincs CDN, internet nélkül is működik.

const FORMATS = ["ean_13", "ean_8", "code_128", "upc_a", "upc_e", "itf", "code_39", "data_matrix", "qr_code"];
const H5_URL = "/static/vendor/html5-qrcode.min.js";

let overlay, video, stream, rafId, h5, resolveFn;

function ensureOverlay() {
  if (overlay) return;
  overlay = document.createElement("div");
  overlay.className = "scan-overlay hidden";
  overlay.innerHTML = `
    <div class="scan-box">
      <div class="scan-view"><video playsinline muted></video><div id="h5reader"></div><div class="scan-line"></div></div>
      <label class="scan-zoom hidden"><span>Nagyítás</span><input type="range" class="scan-zoom-range" aria-label="Nagyítás"></label>
      <p class="scan-hint">Vonalkód a kép közepére, kb. 10–20 cm-ről</p>
      <button type="button" class="btn btn-ghost scan-cancel">Mégse</button>
    </div>`;
  document.body.appendChild(overlay);
  video = overlay.querySelector("video");
  overlay.querySelector(".scan-zoom-range").addEventListener("input", (e) => {
    const t = currentTrack();
    if (t) t.applyConstraints({ advanced: [{ zoom: Number(e.target.value) }] }).catch(() => {});
  });
  overlay.querySelector(".scan-cancel").addEventListener("click", () => finish(null));
}

function currentTrack() {
  if (stream) return stream.getVideoTracks()[0];
  const v = overlay?.querySelector("#h5reader video");
  return v?.srcObject?.getVideoTracks?.()[0] || null;
}

/** Folyamatos fókusz és (ha a kamera tudja) nagyítás-csúszka: apró vonalkódnál közelebb húzható a kép. */
function setupTrack() {
  const t = currentTrack();
  const zoomBox = overlay.querySelector(".scan-zoom");
  zoomBox.classList.add("hidden");
  if (!t || !t.getCapabilities) return;
  const caps = t.getCapabilities();
  if (caps.focusMode?.includes?.("continuous")) t.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(() => {});
  if (caps.zoom && caps.zoom.max > caps.zoom.min) {
    const r = zoomBox.querySelector("input");
    r.min = caps.zoom.min; r.max = caps.zoom.max; r.step = caps.zoom.step || 0.1;
    const start = Math.min(caps.zoom.max, Math.max(caps.zoom.min, caps.zoom.min * 1.5));
    r.value = start;
    t.applyConstraints({ advanced: [{ zoom: start }] }).catch(() => {});
    zoomBox.classList.remove("hidden");
  }
}

function loadScript(src) {
  return new Promise((res, rej) => {
    if ([...document.scripts].some((s) => s.src === src)) return res();
    const s = document.createElement("script");
    s.src = src; s.onload = res; s.onerror = () => rej(new Error("A vonalkód-olvasó könyvtár nem tölthető be ."));
    document.head.appendChild(s);
  });
}

async function stop() {
  cancelAnimationFrame(rafId);
  if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
  if (h5) { try { await h5.stop(); } catch { /* már leállt */ } try { h5.clear(); } catch { /* */ } h5 = null; }
  if (video) video.srcObject = null;
}

async function finish(value) {
  await stop();
  overlay.classList.add("hidden");
  if (value && navigator.vibrate) navigator.vibrate(80);
  const r = resolveFn; resolveFn = null;
  if (r) r(value);
}

async function useNative() {
  const supported = await window.BarcodeDetector.getSupportedFormats();
  const detector = new window.BarcodeDetector({ formats: FORMATS.filter((f) => supported.includes(f)) });
  video.style.display = "block";
  overlay.querySelector("#h5reader").style.display = "none";
  stream = await navigator.mediaDevices.getUserMedia({
    video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } }, audio: false,
  });
  video.srcObject = stream;
  await video.play();
  setupTrack();
  const tick = async () => {
    if (!resolveFn) return;
    try {
      const codes = await detector.detect(video);
      if (codes.length) return finish(codes[0].rawValue);
    } catch { /* következő képkocka */ }
    rafId = requestAnimationFrame(tick);
  };
  tick();
}

async function useHtml5() {
  await loadScript(H5_URL);
  video.style.display = "none";
  const el = overlay.querySelector("#h5reader");
  el.style.display = "block";
  const F = window.Html5QrcodeSupportedFormats;
  h5 = new window.Html5Qrcode("h5reader", {
    formatsToSupport: [F.EAN_13, F.EAN_8, F.CODE_128, F.UPC_A, F.UPC_E, F.ITF, F.CODE_39, F.DATA_MATRIX, F.QR_CODE],
    verbose: false,
  });
  // Hátsó kamerát kérünk, de ha nincs ilyen (laptop, asztali gép), bármelyik kamera jó. Nagyobb felbontás = jobb vonalkódolvasás.
  const cfg = {
    fps: 15,   // nincs qrbox: a teljes kép elemzése, így a kisebb vonalkód is megtalálható
    videoConstraints: { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } },
    experimentalFeatures: { useBarCodeDetectorIfSupported: true },
  };
  const onOk = (text) => finish(text);
  try {
    await h5.start({ facingMode: { ideal: "environment" } }, cfg, onOk, () => {});
  } catch (e) {
    if (!/NotFound|OverconstrainedError|Overconstrained/i.test(String(e?.name || e))) throw e;
    const cams = await window.Html5Qrcode.getCameras();     // az ajánlott kamera nem elérhető: az első kamerát próbáljuk
    if (!cams.length) throw e;
    const { facingMode, ...vc } = cfg.videoConstraints;
    await h5.start(cams[cams.length - 1].id, { ...cfg, videoConstraints: vc }, onOk, () => {});
  }
  setupTrack();
}

/** Az olvasó hibái gyakran sima szövegek (nem Error): érthető magyar üzenetet adunk belőlük. */
function cameraError(e) {
  const raw = String(e?.message || e?.name || e || "");
  const name = String(e?.name || raw);
  let msg;
  if (/NotAllowed|Permission|denied/i.test(name + raw)) msg = "Nincs kamera-engedély. Engedélyezd a böngésző címsorában a kamerát, majd próbáld újra.";
  else if (/NotFound|no camera|Requested device/i.test(name + raw)) msg = "Nem találok kamerát ezen az eszközön. Írd be a vonalkódot kézzel, vagy használj kézi olvasót.";
  else if (/NotReadable|TrackStart|in use/i.test(name + raw)) msg = "A kamerát egy másik program használja. Zárd be, és próbáld újra.";
  else if (/könyvtár/.test(raw)) msg = raw;
  else msg = `A kamera nem indult el (${raw || "ismeretlen hiba"}). Írd be a vonalkódot kézzel.`;
  return new Error(msg);
}

/** Megnyitja a kamerát; a beolvasott kódot (vagy null-t) adja vissza. */
export async function scanBarcode() {
  ensureOverlay();
  if (!window.isSecureContext) {
    throw new Error("A kamerához HTTPS vagy localhost kell (lásd README).");
  }
  overlay.classList.remove("hidden");
  const p = new Promise((res) => { resolveFn = res; });
  try {
    if ("BarcodeDetector" in window) await useNative(); else await useHtml5();
  } catch (e) {
    await finish(null);
    throw cameraError(e);
  }
  return p;
}
