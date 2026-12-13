// Run by tests/test_web_js.py. Units and body measures (BMI, waist-to-height ratio).
import * as b from "../../web/body.js";

const fail = (m) => { console.error(m); process.exit(1); };
const eq = (a, c, m) => { if (JSON.stringify(a) !== JSON.stringify(c)) fail(`${m}: ${JSON.stringify(a)} != ${JSON.stringify(c)}`); };

eq(b.dist(10, "metric"), "10.00 km", "km");
eq(b.dist(10, "imperial"), "6.21 mi", "miles");
eq(b.distNum(1.609344, "imperial"), "1.00", "one mile");
eq(b.distUnit("imperial"), "mi", "mile unit");
eq(b.cmToFtIn(177.8), [5, 10], "5 ft 10 in");
eq(Math.round(b.ftInToCm(5, 10) * 10) / 10, 177.8, "ft and in to cm");
eq(Math.round(b.kgToLb(70)), 154, "kg to lb");
eq(Math.round(b.lbToKg(154) * 10) / 10, 69.9, "lb to kg");

let s = b.bodyStats({ height_cm: 175, weight_kg: 72, age: 30, waist_cm: 80 });
eq([s.bmi, s.bmiBand, s.whtr, s.whtrBand, s.main], [23.5, "Healthy weight", 0.46, "Healthy", "whtr"], "healthy adult");
s = b.bodyStats({ height_cm: 170, weight_kg: 95, age: 45, waist_cm: null });
eq([s.bmi, s.bmiBand, s.bmiTone, s.whtr, s.main], [32.9, "Obese", "warn", null, "bmi"], "BMI only without waist");
s = b.bodyStats({ height_cm: 180, weight_kg: 90, age: 40, waist_cm: 110 });
eq([s.whtr, s.whtrBand], [0.61, "High health risk"], "high waist-to-height");
s = b.bodyStats({ height_cm: 160, weight_kg: 45, age: 40, waist_cm: 62 });
eq([s.bmiBand, s.whtrBand], ["Underweight", "Below the healthy range"], "low bands");
s = b.bodyStats({ height_cm: 160, weight_kg: 50, age: 15, waist_cm: 65 });
eq([s.adult, s.bmi, s.bmiBand, s.whtrBand], [false, 19.5, null, null], "no adult bands under 18");
s = b.bodyStats({ height_cm: null, weight_kg: 70, age: null, waist_cm: null });
eq([s.main, s.missing], [null, ["height", "age"]], "missing values");
console.log("ok");
