import { formatKstClock } from "./kst_minute_bucket.js?v=20261220a";

const MIN_SYMMETRIC_BOUND = 5;
const BOUND_PAD_RATIO = 1.2;
const AXIS_FONT_FAMILY =
  '-apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif';

export function initLimitChart(containerEl, onHoverSlotTs) {
  const chart = window.echarts.init(containerEl, null, { renderer: "canvas" });
  chart.group = "krx";

  let categories = [];
  let kpUp = [];
  let kqUp = [];
  let kpLo = [];
  let kqLo = [];
  let axisSlotTsMap = [];
  let slotIndexMap = new Map();
  let lastSlotTs = null;
  let activeTier = null;
  let activeTradeDate = null;
  let maxExtreme = 0;
  let hasBaseOption = false;

  const seriesMeta = [
    { name: "KP 涨停", color: "rgba(248, 113, 113, 0.90)", radius: [2, 2, 0, 0] },
    { name: "KQ 涨停", color: "rgba(220, 38, 38, 0.72)", radius: [2, 2, 0, 0] },
    { name: "KP 跌停", color: "rgba(52, 211, 153, 0.90)", radius: [0, 0, 2, 2] },
    { name: "KQ 跌停", color: "rgba(16, 185, 129, 0.68)", radius: [0, 0, 2, 2] },
  ];

  function resetBuffers() {
    categories = [];
    kpUp = [];
    kqUp = [];
    kpLo = [];
    kqLo = [];
    axisSlotTsMap = [];
    slotIndexMap = new Map();
    lastSlotTs = null;
    activeTier = null;
    activeTradeDate = null;
    maxExtreme = 0;
  }

  function ensureBaseOption() {
    if (hasBaseOption) return;
    chart.setOption({
      animation: false,
      grid: { left: 48, right: 20, top: 46, bottom: 30 },
      legend: {
        top: 2,
        type: "scroll",
        itemWidth: 12,
        itemHeight: 10,
        itemGap: 8,
        textStyle: { color: "#f4f4f5", fontSize: 11.5, fontWeight: 600 },
        data: seriesMeta.map((m) => m.name),
      },
      tooltip: {
        trigger: "axis",
        transitionDuration: 0,
        backgroundColor: "#0c0c0e",
        borderColor: "#28282d",
        textStyle: { color: "#ffffff", fontSize: 12.5 },
        formatter(params) {
          if (!Array.isArray(params) || params.length === 0) return "";
          const header = params[0].axisValueLabel || "";
          const lines = params.map((p) => {
            if (p.value === null || p.value === undefined) {
              return `${p.marker} ${p.seriesName}: -`;
            }
            return `${p.marker} ${p.seriesName}: <b>${Math.abs(Number(p.value))}</b>`;
          });
          return [header, ...lines].join("<br/>");
        },
      },
      xAxis: {
        type: "category",
        data: [],
        axisLine: { lineStyle: { color: "#3f3f46" } },
        axisLabel: {
          color: "#f4f4f5",
          fontFamily: AXIS_FONT_FAMILY,
          fontWeight: 600,
          fontSize: 13,
          margin: 8,
          hideOverlap: true,
        },
      },
      yAxis: {
        type: "value",
        min: -MIN_SYMMETRIC_BOUND,
        max: MIN_SYMMETRIC_BOUND,
        minInterval: 1,
        axisLabel: {
          color: "#f4f4f5",
          fontFamily: AXIS_FONT_FAMILY,
          fontWeight: 600,
          fontSize: 13,
          margin: 8,
          formatter: (val) => String(Math.abs(val)),
        },
        splitLine: { lineStyle: { color: "#222228" } },
      },
      dataZoom: [
        {
          id: "limitInside",
          type: "inside",
          xAxisIndex: 0,
          filterMode: "none",
          zoomOnMouseWheel: true,
          moveOnMouseMove: true,
          moveOnMouseWheel: false,
        },
      ],
      series: seriesMeta.map((m, idx) => ({
        name: m.name,
        type: "bar",
        stack: "limits",
        barMaxWidth: 8,
        barCategoryGap: "28%",
        itemStyle: { color: m.color, borderRadius: m.radius },
        markLine:
          idx === 0
            ? {
                silent: true,
                symbol: "none",
                lineStyle: { color: "#475569", width: 1.2 },
                label: { show: false },
                data: [{ yAxis: 0 }],
              }
            : undefined,
        data: [],
      })),
    });
    hasBaseOption = true;
  }

  function pushSlot(slotTs, label, tickOrNull) {
    const idx = categories.length;
    categories.push(label);
    slotIndexMap.set(slotTs, idx);
    if (tickOrNull) {
      kpUp.push(tickOrNull.kp_up);
      kqUp.push(tickOrNull.kq_up);
      kpLo.push(-tickOrNull.kp_lo);
      kqLo.push(-tickOrNull.kq_lo);
      maxExtreme = Math.max(
        maxExtreme,
        tickOrNull.kp_up + tickOrNull.kq_up,
        tickOrNull.kp_lo + tickOrNull.kq_lo
      );
      axisSlotTsMap.push(slotTs);
    } else {
      kpUp.push(null);
      kqUp.push(null);
      kpLo.push(null);
      kqLo.push(null);
      axisSlotTsMap.push(null);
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
      categories[existingIdx] = tick.kst_time;
      kpUp[existingIdx] = tick.kp_up;
      kqUp[existingIdx] = tick.kq_up;
      kpLo[existingIdx] = -tick.kp_lo;
      kqLo[existingIdx] = -tick.kq_lo;
      axisSlotTsMap[existingIdx] = tick.slot_ts;
      maxExtreme = Math.max(maxExtreme, tick.kp_up + tick.kq_up, tick.kp_lo + tick.kq_lo);
      return true;
    }
    return false;
  }

  function commitOption() {
    const yBound = Math.max(MIN_SYMMETRIC_BOUND, Math.ceil(maxExtreme * BOUND_PAD_RATIO));
    chart.setOption({
      xAxis: { data: categories },
      yAxis: { min: -yBound, max: yBound },
      series: [{ data: kpUp }, { data: kqUp }, { data: kpLo }, { data: kqLo }],
    });
  }

  chart.on("updateAxisPointer", (ev) => {
    const axisVal = ev.axesInfo && ev.axesInfo[0] ? ev.axesInfo[0].value : null;
    if (typeof axisVal === "number" && axisSlotTsMap[axisVal] !== undefined) {
      onHoverSlotTs(axisSlotTsMap[axisVal]);
    }
  });
  containerEl.addEventListener("mouseleave", () => onHoverSlotTs(null));
  containerEl.addEventListener("dblclick", () => {
    if (!hasBaseOption || categories.length === 0) return;
    chart.dispatchAction({ type: "dataZoom", dataZoomIndex: 0, start: 0, end: 100 });
  });

  function update(ticks, tier) {
    if (!ticks || ticks.length === 0) {
      resetBuffers();
      hasBaseOption = false;
      chart.clear();
      return;
    }
    resetBuffers();
    ensureBaseOption();
    activeTier = tier;
    activeTradeDate = ticks[0].trade_date || null;
    for (const tick of ticks) {
      integrateTick(tick, tier);
    }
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
      update(allTicksFallback.length > 0 ? allTicksFallback : deltaTicks, tier);
      return;
    }
    for (const tick of deltaTicks) {
      if (!integrateTick(tick, tier)) {
        update(allTicksFallback, tier);
        return;
      }
    }
    commitOption();
  }

  return { chart, update, appendTicks };
}
