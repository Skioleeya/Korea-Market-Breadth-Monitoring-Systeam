import { formatKstClock } from "./kst_minute_bucket.js?v=20261220a";

const AXIS_FONT_FAMILY =
  '-apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif';
const BASE_AXIS_LABEL = {
  color: "#f4f4f5",
  fontFamily: AXIS_FONT_FAMILY,
  fontWeight: 600,
  fontSize: 13,
  margin: 8,
};

function clampInt(value, min, max) {
  return Math.max(min, Math.min(max, Math.round(value)));
}

export function initIncrementalLineChart({
  containerEl,
  onHoverSlotTs,
  seriesConfigs,
}) {
  if (!containerEl || !Array.isArray(seriesConfigs) || seriesConfigs.length === 0) {
    throw new Error("initIncrementalLineChart requires containerEl and non-empty seriesConfigs");
  }

  const chart = window.echarts.init(containerEl, null, { renderer: "canvas" });
  chart.group = "krx";

  let categories = [];
  let axisSlotTsMap = [];
  let slotIndexMap = new Map();
  let seriesBuffers = seriesConfigs.map(() => []);
  let lastSlotTs = null;
  let activeTier = null;
  let activeTradeDate = null;
  let hasBaseOption = false;
  let isApplyingOption = false;
  let zoomState = { mode: "full", startValue: 0, endValue: 0, span: 0 };

  function resetBuffers() {
    categories = [];
    axisSlotTsMap = [];
    slotIndexMap = new Map();
    seriesBuffers = seriesConfigs.map(() => []);
    lastSlotTs = null;
    activeTier = null;
    activeTradeDate = null;
    zoomState = { mode: "full", startValue: 0, endValue: 0, span: 0 };
  }

  function clearChart() {
    resetBuffers();
    hasBaseOption = false;
    chart.clear();
  }

  function ensureBaseOption() {
    if (hasBaseOption) return;
    isApplyingOption = true;
    try {
      chart.setOption({
        animation: false,
        grid: { left: 58, right: 24, top: 36, bottom: 30 },
        legend: {
          top: 2,
          textStyle: { color: "#f4f4f5", fontSize: 12.5, fontWeight: 600 },
          data: seriesConfigs.map((cfg) => cfg.name),
        },
        tooltip: {
          trigger: "axis",
          transitionDuration: 0,
          backgroundColor: "#0c0c0e",
          borderColor: "#28282d",
          textStyle: { color: "#ffffff", fontSize: 12.5 },
        },
        xAxis: {
          type: "category",
          data: [],
          axisLine: { lineStyle: { color: "#3f3f46" } },
          axisLabel: { ...BASE_AXIS_LABEL, hideOverlap: true },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: { ...BASE_AXIS_LABEL },
          splitLine: { lineStyle: { color: "#222228" } },
        },
        dataZoom: [
          {
            id: "xInside",
            type: "inside",
            xAxisIndex: 0,
            filterMode: "none",
            zoomOnMouseWheel: true,
            moveOnMouseMove: true,
            moveOnMouseWheel: false,
          },
        ],
        series: seriesConfigs.map((cfg) => ({
          name: cfg.name,
          type: "line",
          showSymbol: false,
          connectNulls: false,
          lineStyle: { color: cfg.color, width: cfg.width },
          itemStyle: { color: cfg.color },
          data: [],
        })),
      });
      hasBaseOption = true;
    } finally {
      isApplyingOption = false;
    }
  }

  function pushSlot(slotTs, kstTime, tickOrNull) {
    const idx = categories.length;
    categories.push(kstTime);
    axisSlotTsMap.push(tickOrNull ? slotTs : null);
    slotIndexMap.set(slotTs, idx);
    for (let i = 0; i < seriesConfigs.length; i += 1) {
      seriesBuffers[i].push(tickOrNull ? seriesConfigs[i].extract(tickOrNull) : null);
    }
  }

  function writeTickAtIndex(idx, tick) {
    categories[idx] = tick.kst_time;
    axisSlotTsMap[idx] = tick.slot_ts;
    for (let i = 0; i < seriesConfigs.length; i += 1) {
      seriesBuffers[i][idx] = seriesConfigs[i].extract(tick);
    }
  }

  function integrateTick(tick, tier) {
    if (lastSlotTs === null) {
      pushSlot(tick.slot_ts, tick.kst_time, tick);
      lastSlotTs = tick.slot_ts;
      return true;
    }
    if (tick.slot_ts > lastSlotTs) {
      for (let ts = lastSlotTs + tier; ts < tick.slot_ts; ts += tier) {
        pushSlot(ts, formatKstClock(ts), null);
      }
      pushSlot(tick.slot_ts, tick.kst_time, tick);
      lastSlotTs = tick.slot_ts;
      return true;
    }
    const existingIdx = slotIndexMap.get(tick.slot_ts);
    if (existingIdx !== undefined) {
      writeTickAtIndex(existingIdx, tick);
      return true;
    }
    return false;
  }

  function computeNextDataZoom() {
    const len = categories.length;
    if (len === 0) return [{ id: "xInside", startValue: 0, endValue: 0 }];
    const maxIdx = len - 1;
    let startVal = 0;
    let endVal = maxIdx;
    if (zoomState.mode === "follow_tail") {
      endVal = maxIdx;
      startVal = Math.max(0, endVal - zoomState.span);
    } else if (zoomState.mode === "locked") {
      startVal = clampInt(zoomState.startValue, 0, maxIdx);
      endVal = clampInt(zoomState.endValue, startVal, maxIdx);
    }
    zoomState.startValue = startVal;
    zoomState.endValue = endVal;
    zoomState.span = endVal - startVal;
    return [{ id: "xInside", startValue: startVal, endValue: endVal }];
  }

  function commitOption() {
    isApplyingOption = true;
    try {
      chart.setOption({
        xAxis: { data: categories },
        dataZoom: computeNextDataZoom(),
        series: seriesBuffers.map((buf) => ({ data: buf })),
      });
    } finally {
      isApplyingOption = false;
    }
  }

  function captureZoomStateFromChart() {
    const len = categories.length;
    if (isApplyingOption || !hasBaseOption || len === 0) return;
    const opt = chart.getOption();
    const dzList = opt && Array.isArray(opt.dataZoom) ? opt.dataZoom : null;
    if (!dzList || dzList.length === 0) return;
    const dz = dzList[0];
    const maxIdx = len - 1;
    let rawStart = dz.startValue;
    let rawEnd = dz.endValue;
    if (typeof rawStart !== "number" || typeof rawEnd !== "number") {
      rawStart = ((typeof dz.start === "number" ? dz.start : 0) / 100) * maxIdx;
      rawEnd = ((typeof dz.end === "number" ? dz.end : 100) / 100) * maxIdx;
    }
    const s = clampInt(rawStart, 0, maxIdx);
    const e = clampInt(rawEnd, s, maxIdx);
    if (s === 0 && e >= maxIdx) {
      zoomState = { mode: "full", startValue: 0, endValue: maxIdx, span: maxIdx };
    } else if (e >= maxIdx) {
      zoomState = { mode: "follow_tail", startValue: s, endValue: e, span: e - s };
    } else {
      zoomState = { mode: "locked", startValue: s, endValue: e, span: e - s };
    }
  }

  chart.on("datazoom", captureZoomStateFromChart);
  chart.on("updateAxisPointer", (ev) => {
    const axisVal = ev.axesInfo && ev.axesInfo[0] ? ev.axesInfo[0].value : null;
    if (typeof axisVal === "number" && axisSlotTsMap[axisVal] !== undefined) {
      onHoverSlotTs(axisSlotTsMap[axisVal]);
    }
  });
  containerEl.addEventListener("mouseleave", () => onHoverSlotTs(null));
  containerEl.addEventListener("dblclick", () => {
    if (!hasBaseOption || categories.length === 0) return;
    const maxIdx = categories.length - 1;
    zoomState = { mode: "full", startValue: 0, endValue: maxIdx, span: maxIdx };
    chart.dispatchAction({ type: "dataZoom", dataZoomIndex: 0, start: 0, end: 100 });
  });

  function resetAndLoad(ticks, tier) {
    if (!Array.isArray(ticks) || ticks.length === 0) {
      clearChart();
      return;
    }
    resetBuffers();
    ensureBaseOption();
    activeTier = tier;
    activeTradeDate = ticks[0].trade_date || null;
    for (const tick of ticks) {
      integrateTick(tick, tier);
    }
    const maxIdx = Math.max(0, categories.length - 1);
    zoomState = { mode: "full", startValue: 0, endValue: maxIdx, span: maxIdx };
    commitOption();
  }

  function appendTicks(deltaTicks, tier, allTicksFallback = []) {
    if (!Array.isArray(deltaTicks) || deltaTicks.length === 0) return;
    const first = deltaTicks[0];
    if (
      !hasBaseOption ||
      activeTier !== tier ||
      (activeTradeDate !== null && first.trade_date !== activeTradeDate)
    ) {
      resetAndLoad(allTicksFallback.length > 0 ? allTicksFallback : deltaTicks, tier);
      return;
    }
    for (const tick of deltaTicks) {
      if (!integrateTick(tick, tier)) {
        resetAndLoad(allTicksFallback, tier);
        return;
      }
    }
    commitOption();
  }

  return { chart, resetAndLoad, appendTicks };
}
