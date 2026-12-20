import {
  computeAlignedAutoBounds,
  computeNiceBounds,
  formatAxisNumber,
} from "./chart_axis_scale.js?v=20261220a";
import {
  aggregateToKstMinuteTimeline,
  areTickListsIdentical,
} from "./kst_minute_bucket.js?v=20261220a";

const GRID_LEFT = 64;
const GRID_RIGHT = 64;
const GRID_TOP = 34;
const GRID_BOTTOM = 28;
const ZOOM_IN_FACTOR = 0.85;
const ZOOM_OUT_FACTOR = 1.18;

export function initMainChart(containerEl, onHoverSlotTs) {
  const chart = window.echarts.init(containerEl, null, { renderer: "canvas" });
  chart.group = "krx";

  const axisStates = [
    { name: "Net", floorMin: null, minSpan: 20, minZoomSpan: 10, autoFit: true, min: null, max: null },
    { name: "A/D Ratio", floorMin: 0, minSpan: 0.2, minZoomSpan: 0.05, autoFit: true, min: null, max: null },
  ];
  let autoBounds = [
    { min: -100, max: 100 },
    { min: 0, max: 2 },
  ];
  let axisSlotTsMap = [];
  let hasBaseOption = false;
  let dragState = null;
  let prevClosedTicks = [];

  function buildYAxisPatch() {
    return axisStates.map((st, idx) => {
      const useAuto = st.autoFit || st.min === null || st.max === null;
      const bounds = useAuto ? autoBounds[idx] : st;
      const span = Math.max(st.minZoomSpan, bounds.max - bounds.min);
      return {
        min: bounds.min,
        max: bounds.max,
        interval: useAuto && bounds.step ? bounds.step : null,
        axisLabel: {
          formatter: (v) => formatAxisNumber(v, span),
        },
      };
    });
  }

  function applyAxisBoundsOption() {
    if (!hasBaseOption) return;
    chart.setOption({ yAxis: buildYAxisPatch() });
  }

  let lastNetSamples = [];
  let lastAdSamples = [];

  function refreshAutoBounds() {
    if (axisStates[0].autoFit && axisStates[1].autoFit) {
      autoBounds = computeAlignedAutoBounds(lastNetSamples, lastAdSamples);
    } else {
      autoBounds = [
        computeNiceBounds(lastNetSamples, axisStates[0]),
        computeNiceBounds(lastAdSamples, axisStates[1]),
      ];
    }
    for (let idx = 0; idx < axisStates.length; idx += 1) {
      if (axisStates[idx].autoFit) {
        axisStates[idx].min = autoBounds[idx].min;
        axisStates[idx].max = autoBounds[idx].max;
      }
    }
  }
  function ensureBaseOption() {
    if (hasBaseOption) return;
    chart.setOption({
      animation: false,
      grid: { left: GRID_LEFT, right: GRID_RIGHT, top: GRID_TOP, bottom: GRID_BOTTOM },
      legend: {
        top: 2,
        textStyle: { color: "#f4f4f5", fontSize: 12.5, fontWeight: 600 },
        data: ["Net Column", "Net Breadth", "A/D Ratio"],
      },
      tooltip: {
        trigger: "axis",
        transitionDuration: 0,
        backgroundColor: "#0c0c0e",
        borderColor: "#28282d",
        textStyle: { color: "#ffffff", fontSize: 12 },
        formatter(params) {
          if (!Array.isArray(params) || params.length === 0) return "";
          const header = params[0].axisValueLabel || "";
          const lines = params.map((p) => {
            if (p.value === null || p.value === undefined) {
              return `${p.marker} ${p.seriesName}: -`;
            }
            const txt =
              p.seriesName === "A/D Ratio"
                ? Number(p.value).toFixed(2)
                : Number(p.value).toLocaleString("en-US");
            return `${p.marker} ${p.seriesName}: <b>${txt}</b>`;
          });
          return [header, ...lines].join("<br/>");
        },
      },
      xAxis: {
        type: "category",
        data: [],
        axisLine: { lineStyle: { color: "#3f3f46" } },
        axisLabel: { color: "#f4f4f5", fontFamily: "monospace", fontSize: 13, fontWeight: 600 },
      },
      yAxis: [
        {
          type: "value",
          name: "Net",
          scale: true,
          nameTextStyle: { color: "#f4f4f5", fontSize: 12.5, fontWeight: 600 },
          axisLabel: { color: "#f4f4f5", fontFamily: "monospace", fontSize: 13, fontWeight: 600 },
          splitLine: { lineStyle: { color: "#222228" } },
        },
        {
          type: "value",
          name: "A/D Ratio",
          scale: true,
          nameTextStyle: { color: "#f4f4f5", fontSize: 12.5, fontWeight: 600 },
          axisLabel: { color: "#f4f4f5", fontFamily: "monospace", fontSize: 13, fontWeight: 600 },
          splitLine: { show: false },
        },
      ],
      series: [
        { name: "Net Column", type: "bar", yAxisIndex: 0, barMaxWidth: 12, data: [] },
        {
          name: "Net Breadth",
          type: "line",
          yAxisIndex: 0,
          showSymbol: false,
          connectNulls: false,
          lineStyle: { color: "#facc15", width: 2.2 },
          itemStyle: { color: "#facc15" },
          data: [],
        },
        {
          name: "A/D Ratio",
          type: "line",
          yAxisIndex: 1,
          showSymbol: false,
          connectNulls: false,
          lineStyle: { color: "#38bdf8", width: 1.8 },
          itemStyle: { color: "#38bdf8" },
          data: [],
        },
      ],
    });
    hasBaseOption = true;
  }

  function resolvePointerZone(clientX, clientY) {
    const rect = containerEl.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    const plotBottom = rect.height - GRID_BOTTOM;
    const plotHeight = plotBottom - GRID_TOP;
    if (plotHeight <= 0 || y < GRID_TOP || y > plotBottom || x < 0 || x > rect.width) {
      return null;
    }
    const targetIndices =
      x < GRID_LEFT ? [0] : x > rect.width - GRID_RIGHT ? [1] : [0, 1];
    const ratioFromBottom = Math.max(0, Math.min(1, (plotBottom - y) / plotHeight));
    return { targetIndices, y, plotHeight, ratioFromBottom };
  }

  function ensureAxisManualRange(idx) {
    const st = axisStates[idx];
    if (st.min === null || st.max === null || st.autoFit) {
      st.min = autoBounds[idx].min;
      st.max = autoBounds[idx].max;
    }
    st.autoFit = false;
  }

  function zoomAxisByFactor(idx, factor, ratioFromBottom) {
    const st = axisStates[idx];
    ensureAxisManualRange(idx);
    const oldSpan = Math.max(st.minZoomSpan, st.max - st.min);
    const anchor = st.min + ratioFromBottom * oldSpan;
    const newSpan = Math.max(st.minZoomSpan, oldSpan * factor);
    let newMin = anchor - ratioFromBottom * newSpan;
    if (st.floorMin !== null && newMin < st.floorMin) {
      newMin = st.floorMin;
    }
    st.min = Number(newMin.toFixed(6));
    st.max = Number((newMin + newSpan).toFixed(6));
  }

  containerEl.addEventListener(
    "wheel",
    (ev) => {
      if (!hasBaseOption || ev.deltaY === 0) return;
      const zone = resolvePointerZone(ev.clientX, ev.clientY);
      if (!zone) return;
      ev.preventDefault();
      const factor = ev.deltaY < 0 ? ZOOM_IN_FACTOR : ZOOM_OUT_FACTOR;
      for (const idx of zone.targetIndices) {
        zoomAxisByFactor(idx, factor, zone.ratioFromBottom);
      }
      applyAxisBoundsOption();
    },
    { passive: false }
  );

  containerEl.addEventListener("mousedown", (ev) => {
    if (!hasBaseOption || ev.button !== 0) return;
    const zone = resolvePointerZone(ev.clientX, ev.clientY);
    if (!zone) return;
    dragState = {
      targetIndices: zone.targetIndices,
      startY: zone.y,
      plotHeight: zone.plotHeight,
      snapshots: zone.targetIndices.map((idx) => {
        ensureAxisManualRange(idx);
        return { idx, min: axisStates[idx].min, max: axisStates[idx].max };
      }),
    };
  });

  const handleWindowMouseMove = (ev) => {
    if (!dragState) return;
    const rect = containerEl.getBoundingClientRect();
    const dy = ev.clientY - rect.top - dragState.startY;
    for (const snap of dragState.snapshots) {
      const st = axisStates[snap.idx];
      const span = snap.max - snap.min;
      const deltaVal = (dy / dragState.plotHeight) * span;
      let newMin = snap.min + deltaVal;
      if (st.floorMin !== null && newMin < st.floorMin) {
        newMin = st.floorMin;
      }
      st.min = Number(newMin.toFixed(6));
      st.max = Number((newMin + span).toFixed(6));
    }
    applyAxisBoundsOption();
  };

  const clearDragState = () => {
    dragState = null;
  };

  window.addEventListener("mousemove", handleWindowMouseMove);
  window.addEventListener("mouseup", clearDragState);

  containerEl.addEventListener("mousemove", (ev) => {
    if (dragState) {
      containerEl.style.cursor = "grabbing";
      return;
    }
    const zone = resolvePointerZone(ev.clientX, ev.clientY);
    containerEl.style.cursor = zone && zone.targetIndices.length === 1 ? "ns-resize" : "";
  });

  containerEl.addEventListener("dblclick", (ev) => {
    if (!hasBaseOption) return;
    const zone = resolvePointerZone(ev.clientX, ev.clientY);
    if (!zone) return;
    for (const idx of zone.targetIndices) {
      axisStates[idx].autoFit = true;
    }
    refreshAutoBounds();
    applyAxisBoundsOption();
  });

  chart.on("updateAxisPointer", (ev) => {
    const axisVal = ev.axesInfo && ev.axesInfo[0] ? ev.axesInfo[0].value : null;
    if (typeof axisVal === "number" && axisSlotTsMap[axisVal] !== undefined) {
      onHoverSlotTs(axisSlotTsMap[axisVal]);
    }
  });
  containerEl.addEventListener("mouseleave", () => {
    containerEl.style.cursor = "";
    onHoverSlotTs(null);
  });

  function resetMainChart() {
    axisSlotTsMap = [];
    lastNetSamples = [];
    lastAdSamples = [];
    prevClosedTicks = [];
    hasBaseOption = false;
    for (const st of axisStates) {
      st.autoFit = true;
      st.min = null;
      st.max = null;
    }
    chart.clear();
  }

  function update(ticks, tier, meta) {
    if (!ticks || ticks.length === 0) {
      resetMainChart();
      return;
    }

    const { timelineSlots, closedTicks } = aggregateToKstMinuteTimeline(ticks, tier, meta);
    if (closedTicks.length === 0) {
      resetMainChart();
      return;
    }
    if (hasBaseOption && areTickListsIdentical(prevClosedTicks, closedTicks)) {
      return;
    }

    ensureBaseOption();

    const categories = [];
    const barValues = [];
    const netLine = [];
    const adLine = [];
    const netSamples = [];
    const adSamples = [];
    const nextSlotMap = [];

    for (const slot of timelineSlots) {
      categories.push(slot.label);
      const d = slot.tick;
      if (d) {
        barValues.push({
          value: d.net,
          itemStyle: { color: d.net >= 0 ? "rgba(153,27,27,0.78)" : "rgba(6,95,70,0.78)" },
        });
        netLine.push(d.net);
        netSamples.push(d.net);
        const adVal = d.ad_ratio ?? null;
        adLine.push(adVal);
        if (adVal !== null) {
          adSamples.push(adVal);
        }
        nextSlotMap.push(d.slot_ts);
      } else {
        barValues.push(null);
        netLine.push(null);
        adLine.push(null);
        nextSlotMap.push(null);
      }
    }

    const MIN_MAIN_CHART_SLOTS = 30;
    while (categories.length < MIN_MAIN_CHART_SLOTS) {
      categories.push("");
      barValues.push(null);
      netLine.push(null);
      adLine.push(null);
      nextSlotMap.push(null);
    }

    prevClosedTicks = closedTicks;
    axisSlotTsMap = nextSlotMap;
    lastNetSamples = netSamples;
    lastAdSamples = adSamples;
    refreshAutoBounds();

    // Merge update preserves active crosshair, legend toggle state, tooltip, and manual Y-axis zoom
    chart.setOption({
      xAxis: { data: categories },
      yAxis: buildYAxisPatch(),
      series: [{ data: barValues }, { data: netLine }, { data: adLine }],
    });
  }

  return { chart, update };
}
