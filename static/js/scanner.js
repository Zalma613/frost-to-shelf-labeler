// Kamerás vonalkód-olvasás. Elsődlegesen a böngésző beépített BarcodeDetector-a
// (Chrome Android – internet nélkül is működik), ha az nincs, a html5-qrcode könyvtár (CDN).

const FORMATS = ["ean_13", "ean_8", "code_128", "upc_a", "upc_e", "itf", "code_39", "data_matrix", "qr_code"];
const H5_URL = "https://unpkg.com/html5-qrcode@2.3.8/html5-qrcode.min.js";

let overlay, video, stream, rafId, h5, resolveFn;

function ensureOverlay() {
  if (overlay) return;
  overlay = document.createElement("div");
  overlay.className = "scan-overlay hidden";
  overlay.innerHTML = `
    <div class="scan-box">
      <div class="scan-view"><video playsinline muted></video><div id="h5reader"></div><div class="scan-line"></div></div>
      <p class="scan-hint">Tartsd a vonalkódot a keretbe</p>
      <button type="button" class="btn btn-ghost btn-lg scan-cancel">✖ Mégse</button>
    </div>`;
  document.body.appendChild(overlay);
  video = overlay.querySelector("video");
  overlay.querySelector(".scan-cancel").addEventListener("click", () => finish(null));
}

function loadScript(src) {
  return new Promise((res, rej) => {
    if ([...document.scripts].some((s) => s.src === src)) return res();
    const s = document.createElement("script");
    s.src = src; s.onload = res; s.onerror = () => rej(new Error("A vonalkód-olvasó könyvtár nem tölthető be (nincs internet?)."));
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
    video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false,
  });
  video.srcObject = stream;
  await video.play();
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
  await h5.start({ facingMode: "environment" }, { fps: 12, qrbox: { width: 300, height: 160 } },
    (text) => finish(text), () => {});
}

/** Megnyitja a kamerát; a beolvasott kódot (vagy null-t) adja vissza. */
export async function scanBarcode() {
  ensureOverlay();
  if (!window.isSecureContext) {
    throw new Error("A kamerához HTTPS vagy localhost cím kell. Lásd README → HTTPS.");
  }
  overlay.classList.remove("hidden");
  const p = new Promise((res) => { resolveFn = res; });
  try {
    if ("BarcodeDetector" in window) await useNative(); else await useHtml5();
  } catch (e) {
    await finish(null);
    throw e;
  }
  return p;
}
