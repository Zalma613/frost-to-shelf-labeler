import { parseExpiry, findDates } from "../static/js/dateparse.js";
const t = new Date("2026-12-21");
const cases = [["EXP 08.11.2027","2027-11-08"],["Min. eltarthato: 08.11.27","2027-11-08"],["2027.11.08.","2027-11-08"],["31/12/2027","2027-12-31"],["Gyartva 01.06.2026 Lejar 01.12.2027","2027-12-01"],["O8.11.2027","2027-11-08"],["08 NOV 2027","2027-11-08"],["081120 27",null],["30.02.2027",null],["12.2027",null],["08.11.1999",null],["EAN 5995197000436",null],["5 995 197",null]];
let bad=0; for (const [i,e] of cases){const r=parseExpiry(i,t); if(r!==e){bad++;console.log("FAIL",i,r,e);}}
if (bad) process.exit(1);
import { analyzeExpiry } from "../static/js/dateparse.js";
const checks = [
  ["LOT 120635", (r) => r.date === null],
  ["FF/08.11.27", (r) => r.date === "2027-11-08" && !r.ambiguous],
  ["EXP 2027.03.01 PROD 2026.11.01", (r) => r.date === "2027-03-01" && r.ambiguous && r.dates.length === 2],
  ["2041.01.01", (r) => r.date === null],
  ["FF 1081127", (r) => r.date === "2027-11-08"],
  ["1081127", (r) => r.date === null],
  ["LOT : K1012\nFE/081127", (r) => r.date === "2027-11-08"],
];
for (const [i, ok] of checks) { const r = analyzeExpiry(i, t); if (!ok(r)) { bad++; console.log("FAIL2", i, JSON.stringify(r)); } }
if (bad) process.exit(1);
