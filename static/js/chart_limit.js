const MIN_SYMMETRIC_BOUND = 5;
const BOUND_PAD_RATIO = 1.2;

export function initLimitChart(containerEl, onHoverSlotTs) {
  const chart = window.echarts.init(containerEl, null, { renderer: "canvas" });
  chart.group = "krx";

  let axisSlotTsMap = [];
  let hasBaseOption = false;

  const seriesMeta = [
    { name: "KP 涨停", color: "rgba(248, 113, 113, 0.90)", radius: [2, 2, 0, 0] },
    { name: "KQ 涨停", color: "rgba(220, 38, 38, 0.72)", radius: [2, 2, 0, 0] },
    { name: "KP 跌停", color: "rgba(52, 211, 153, 0.90)", radius: [0, 0, 2, 2] },
    { name: "KQ 跌停", color: "rgba(16, 185, 129, 0.68)", radius: [0, 0, 2, 2] },
  ];

  function ensureBaseOption() {
    if (hasBaseOption) return;
    chart.setOption({
      animation: false,
      grid: { left: 46, right: 18, top: 38, bottom: 26 },
      legend: {
        top: 2,
        textStyle: { color: "#cbd5e1", fontSize: 11 },
        data: seriesMeta.map((m) => m.name),
      },
      tooltip: {
        trigger: "axis",
        transitionDuration: 0,
        backgroundColor: "#111827",
        borderColor: "#334155",
        textStyle: { color: "#e2e8f0", fontSize: 12 },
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
        axisLine: { lineStyle: { color: "#334155" } },
        axisLabel: { color: "#94a3b8", fontFamily: "monospace", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        min: -MIN_SYMMETRIC_BOUND,
        max: MIN_SYMMETRIC_BOUND,
        minInterval: 1,
        axisLabel: {
          color: "#94a3b8",
          fontFamily: "monospace",
          fontSize: 11,
          formatter: (val) => String(Math.abs(val)),
        },
        splitLine: { lineStyle: { color: "#1e2532" } },
      },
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

  chart.on("updateAxisPointer", (ev) => {
    const axisVal = ev.axesInfo && ev.axesInfo[0] ? ev.axesInfo[0].value : null;
    if (typeof axisVal === "number" && axisSlotTsMap[axisVal] !== undefined) {
      onHoverSlotTs(axisSlotTsMap[axisVal]);
    }
  });
  containerEl.addEventListener("mouseleave", () => onHoverSlotTs(null));

  function update(ticks, tier) {
    if (!ticks || ticks.length === 0) {
      axisSlotTsMap = [];
      hasBaseOption = false;
      chart.clear();
      return;
    }

    ensureBaseOption();

    const categories = [];
    const kpUp = [];
    const kqUp = [];
    const kpLo = [];
    const kqLo = [];
    const nextSlotMap = [];
    let maxExtreme = 0;

    const startTs = ticks[0].slot_ts;
    const endTs = ticks[ticks.length - 1].slot_ts;
    const bySlot = new Map(ticks.map((t) => [t.slot_ts, t]));

    for (let ts = startTs; ts <= endTs; ts += tier) {
      const d = bySlot.get(ts);
      if (d) {
        categories.push(d.kst_time);
        kpUp.push(d.kp_up);
        kqUp.push(d.kq_up);
        kpLo.push(-d.kp_lo);
        kqLo.push(-d.kq_lo);
        maxExtreme = Math.max(maxExtreme, d.kp_up + d.kq_up, d.kp_lo + d.kq_lo);
        nextSlotMap.push(d.slot_ts);
      } else {
        const dt = new Date(ts * 1000);
        categories.push(
          dt.toLocaleTimeString("en-GB", { timeZone: "Asia/Seoul", hour12: false })
        );
        kpUp.push(null);
        kqUp.push(null);
        kpLo.push(null);
        kqLo.push(null);
        nextSlotMap.push(null);
      }
    }

    axisSlotTsMap = nextSlotMap;
    const yBound = Math.max(MIN_SYMMETRIC_BOUND, Math.ceil(maxExtreme * BOUND_PAD_RATIO));

    chart.setOption({
      xAxis: { data: categories },
      yAxis: { min: -yBound, max: yBound },
      series: [{ data: kpUp }, { data: kqUp }, { data: kpLo }, { data: kqLo }],
    });
  }

  return { chart, update };
}
