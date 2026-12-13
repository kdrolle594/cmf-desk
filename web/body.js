// Units and body measures for the Health section. Pure functions, so tests can run them in node.
// Everything is stored in metric (cm, kg, km); imperial is only how it's shown and typed.

export const KM_PER_MI = 1.609344, CM_PER_IN = 2.54, KG_PER_LB = 0.45359237;

export const dist = (km, units) => (units === "imperial"
  ? `${(km / KM_PER_MI).toFixed(2)} mi` : `${km.toFixed(2)} km`);
export const distNum = (km, units) => (units === "imperial" ? km / KM_PER_MI : km).toFixed(2);
export const distUnit = (units) => (units === "imperial" ? "mi" : "km");

export const cmToFtIn = (cm) => {
  const inches = Math.round(cm / CM_PER_IN);
  return [Math.floor(inches / 12), inches % 12];
};
export const ftInToCm = (ft, inch) => ((+ft || 0) * 12 + (+inch || 0)) * CM_PER_IN;
export const kgToLb = (kg) => kg / KG_PER_LB;
export const lbToKg = (lb) => lb * KG_PER_LB;
export const cmToIn = (cm) => cm / CM_PER_IN;
export const inToCm = (inch) => inch * CM_PER_IN;

// WHO adult BMI bands.
const BMI_BANDS = [[18.5, "Underweight", "warn"], [25, "Healthy weight", ""], [30, "Overweight", "warn"],
                   [Infinity, "Obese", "warn"]];
// NICE (UK) waist-to-height bands for adults.
const WHTR_BANDS = [[0.4, "Below the healthy range", "warn"], [0.5, "Healthy", ""],
                    [0.6, "Increased health risk", "warn"], [Infinity, "High health risk", "warn"]];
const band = (bands, v) => bands.find(([hi]) => v < hi);

// profile: {height_cm, weight_kg, age, waist_cm}; any may be null.
// Returns {bmi, bmiBand, bmiTone, whtr, whtrBand, whtrTone, main, adult, missing}.
export function bodyStats(p) {
  const h = p.height_cm, w = p.weight_kg, waist = p.waist_cm, age = p.age;
  const out = { bmi: null, bmiBand: null, bmiTone: "", whtr: null, whtrBand: null, whtrTone: "",
    adult: age == null ? null : age >= 18, main: null, missing: [] };
  if (!h) out.missing.push("height");
  if (!w) out.missing.push("weight");
  if (age == null) out.missing.push("age");
  if (h && w) {
    out.bmi = Math.round((w / (h / 100) ** 2) * 10) / 10;
    // Adult bands don't fit under-18s, who need age and sex charts.
    if (out.adult !== false) [, out.bmiBand, out.bmiTone] = band(BMI_BANDS, out.bmi);
  }
  if (h && waist) {
    out.whtr = Math.round((waist / h) * 100) / 100;
    if (out.adult !== false) [, out.whtrBand, out.whtrTone] = band(WHTR_BANDS, out.whtr);
  }
  out.main = out.whtr != null ? "whtr" : out.bmi != null ? "bmi" : null;
  return out;
}
