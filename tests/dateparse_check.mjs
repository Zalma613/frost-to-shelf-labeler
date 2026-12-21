import { parseExpiry, findDates } from "../static/js/dateparse.js";
const t = new Date("2026-12-21");
const cases = [["EXP 08.11.2027","2027-11-08"],["Min. eltarthato: 08.11.27","2027-11-08"],["2027.11.08.","2027-11-08"],["31/12/2027","2027-12-31"],["Gyartva 01.06.2026 Lejar 01.12.2027","2027-12-01"],["O8.11.2027","2027-11-08"],["08 NOV 2027","2027-11-08"],["081120 27",null],["30.02.2027",null],["12.2027",null],["08.11.1999",null],["EAN 5995197000436",null],["5 995 197",null]];
let bad=0; for (const [i,e] of cases){const r=parseExpiry(i,t); if(r!==e){bad++;console.log("FAIL",i,r,e);}}
if (bad) process.exit(1);
