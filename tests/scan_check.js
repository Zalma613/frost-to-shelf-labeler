// Böngészős ellenőrzés: a valódi (iPhone-ról készült) fotón a vonalkódnak le kell olvasódnia. Használat: node scan_check.js <port>
const { chromium } = require('playwright');
const fs = require('fs'), path = require('path');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage();
  const data = 'data:image/jpeg;base64,' + fs.readFileSync(path.join(__dirname, 'scan', 'gs1_screen_photo.jpg')).toString('base64');
  await p.goto(`http://127.0.0.1:${process.argv[2]}/static/index.html`);
  const r = await p.evaluate(async (d) => {
    const m = await import('/static/js/scanner.js');
    const img = new Image(); img.src = d; await img.decode();
    const c = document.createElement('canvas'); c.width = img.naturalWidth; c.height = img.naturalHeight; c.getContext('2d').drawImage(img, 0, 0);
    return await m.scanImageForTest(c, 8000);
  }, data);
  await b.close();
  if (r !== '01059980031671321727111610263202001') { console.error('olvasás:', r); process.exit(1); }
})();
