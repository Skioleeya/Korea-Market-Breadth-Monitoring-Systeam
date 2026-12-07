const AUTO_PAD_RATIO = 0.12;
const TARGET_TICKS = 5;
const CURVE_SEPARATION_FACTOR = 1.8;
const NICE_FACTORS = [1, 2, 2.5, 3, 4, 5, 8, 10];

function pickNiceStep(rawStep, { floor = false } = {}) {
  if (rawStep <= 0) return 1;
  const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
  const norm = rawStep / mag;
  if (floor) {
    let chosen = 1;
    for (const f of NICE_FACTORS) {
      if (f <= norm + 1e-9) chosen = f;
    }
    return Number((chosen * mag).toFixed(6));
  }
  const found = NICE_FACTORS.find((f) => f >= norm - 1e-9) || 10;
  return Number((found * mag).toFixed(6));
}

export function computeNiceBounds(values, { floorMin = null, minSpan = 1 }) {
  if (!values || values.length === 0) {
    return floorMin !== null
      ? { min: floorMin, max: floorMin + minSpan, step: undefined }
      : { min: -minSpan, max: minSpan, step: undefined };
  }
  const rawMin = Math.min(...values);
  const rawMax = Math.max(...values);
  const rawSpan = Math.max(minSpan, rawMax - rawMin);
  const pad = rawSpan * AUTO_PAD_RATIO;

  let targetMin = rawMin - pad;
  const targetMax = rawMax + pad;
  if (floorMin !== null) targetMin = Math.max(floorMin, targetMin);

  const step = pickNiceStep(Math.max(minSpan, targetMax - targetMin) / TARGET_TICKS);
  let niceMin = Number((Math.floor(targetMin / step) * step).toFixed(6));
  const niceMax = Number((Math.ceil(targetMax / step) * step).toFixed(6));
  if (floorMin !== null) niceMin = Math.max(floorMin, niceMin);
  return {
    min: niceMin,
    max: niceMax <= niceMin ? Number((niceMin + step).toFixed(6)) : niceMax,
    step: undefined,
  };
}

// Compute paired linear bounds that keep Net = 0 and A/D Ratio = 1 on the same
// horizontal gridline while guaranteeing both full curves fit without clipping.
export function computeAlignedAutoBounds(netValues, adValues) {
  if (!netValues.length || !adValues.length) {
    return [
      computeNiceBounds(netValues, { floorMin: null, minSpan: 20 }),
      computeNiceBounds(adValues, { floorMin: 0, minSpan: 0.2 }),
    ];
  }
  const netPad = Math.max(20, Math.max(...netValues) - Math.min(...netValues)) * AUTO_PAD_RATIO;
  const lBelow = Math.max(20, -(Math.min(0, ...netValues) - netPad));
  const lAbove = Math.max(20, Math.max(0, ...netValues) + netPad);

  const adPad = Math.max(0.2, Math.max(...adValues) - Math.min(...adValues)) * AUTO_PAD_RATIO;
  const rBelow = Math.min(1, Math.max(0.05, 1 - Math.max(0, Math.min(1, ...adValues) - adPad)));
  const rAbove = Math.max(0.05, Math.max(1, ...adValues) + adPad - 1);

  const stepL = pickNiceStep((lBelow + lAbove) / TARGET_TICKS);
  const nBelow = Math.max(1, Math.ceil(lBelow / stepL));
  let nAbove = Math.max(1, Math.ceil(lAbove / stepL));

  const lMaxData = Math.max(0, ...netValues);
  const lMinData = Math.max(0, -Math.min(0, ...netValues));
  const rMaxData = Math.max(0, Math.max(1, ...adValues) - 1);
  const rMinData = Math.max(0, 1 - Math.min(1, ...adValues));
  const collinearAbove = lMaxData > 0 && rMaxData > 0 ? stepL * (rMaxData / lMaxData) : 0;
  const collinearBelow = lMinData > 0 && rMinData > 0 ? stepL * (rMinData / lMinData) : 0;
  const sepTargetStepR = Math.max(collinearAbove, collinearBelow) * CURVE_SEPARATION_FACTOR;

  const minContainStepR = Math.max(rBelow / nBelow, rAbove / nAbove);
  const maxStepRForNonNeg = 1 / nBelow;
  // Widen right axis step when feasible within R_min >= 0 so Net & A/D lines stay separated
  const desiredStepR =
    sepTargetStepR <= maxStepRForNonNeg
      ? Math.max(minContainStepR, sepTargetStepR)
      : Math.max(minContainStepR, pickNiceStep(maxStepRForNonNeg, { floor: true }));

  let stepR = pickNiceStep(desiredStepR);
  if (nBelow * stepR > 1 + 1e-9) {
    stepR = pickNiceStep(maxStepRForNonNeg, { floor: true });
    if (rAbove / nAbove > stepR) {
      nAbove = Math.max(nAbove, Math.ceil(rAbove / stepR));
    }
  }

  return [
    {
      min: Number((-nBelow * stepL).toFixed(6)),
      max: Number((nAbove * stepL).toFixed(6)),
      step: stepL,
    },
    {
      min: Number(Math.max(0, 1 - nBelow * stepR).toFixed(6)),
      max: Number((1 + nAbove * stepR).toFixed(6)),
      step: stepR,
    },
  ];
}

export function formatAxisNumber(val, span) {
  const decimals = span < 0.5 ? 3 : span < 20 ? 2 : 0;
  const rounded = Number(Number(val).toFixed(decimals));
  return decimals === 0 ? rounded.toLocaleString("en-US") : rounded.toString();
}
