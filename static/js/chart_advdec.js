export function initAdvDecChart(containerEl, onHoverSlotTs) {
  const chart = window.echarts.init(containerEl, null, { renderer: "canvas" });
  chart.group = "krx";

  let axisSlotTsMap = [];
  let hasBaseOption = false;

  function ensureBaseOption() {
    if (hasBaseOption) return;
    chart.setOption({
      animation: false,
      grid: { left: 50, right: 18, top: 30, bottom: 26 },
      legend: {
        top: 0,
        textStyle: { color: "#cbd5e1", fontSize: 11 },
        data: ["Adv", "Dec"],
      },
      tooltip: {
        trigger: "axis",
        transitionDuration: 0,
        backgroundColor: "#111827",
        borderColor: "#334155",
        textStyle: { color: "#e2e8f0", fontSize: 12 },
      },
      xAxis: {
        type: "category",
        data: [],
        axisLine: { lineStyle: { color: "#334155" } },
        axisLabel: { color: "#94a3b8", fontFamily: "monospace", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 2700,
        axisLabel: { color: "#94a3b8", fontFamily: "monospace", fontSize: 11 },
        splitLine: { lineStyle: { color: "#1e2532" } },
      },
      series: [
        {
          name: "Adv",
          type: "line",
          showSymbol: false,
          connectNulls: false,
          lineStyle: { color: "#f87171", width: 2.1 },
          itemStyle: { color: "#f87171" },
          data: [],
        },
        {
          name: "Dec",
          type: "line",
          showSymbol: false,
          connectNulls: false,
          lineStyle: { color: "#10b981", width: 2.1 },
          itemStyle: { color: "#10b981" },
          data: [],
        },
      ],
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
    const advSeries = [];
    const decSeries = [];
    const nextSlotMap = [];

    const startTs = ticks[0].slot_ts;
    const endTs = ticks[ticks.length - 1].slot_ts;
    const bySlot = new Map(ticks.map((t) => [t.slot_ts, t]));

    for (let ts = startTs; ts <= endTs; ts += tier) {
      const d = bySlot.get(ts);
      if (d) {
        categories.push(d.kst_time);
        advSeries.push(d.adv);
        decSeries.push(d.dec);
        nextSlotMap.push(d.slot_ts);
      } else {
        const dt = new Date(ts * 1000);
        categories.push(
          dt.toLocaleTimeString("en-GB", { timeZone: "Asia/Seoul", hour12: false })
        );
        advSeries.push(null);
        decSeries.push(null);
        nextSlotMap.push(null);
      }
    }

    axisSlotTsMap = nextSlotMap;
    const maxCount = Math.max(2700, ...ticks.map((t) => Math.max(t.adv, t.dec)));
    const yMax = maxCount > 2700 ? Math.ceil(maxCount / 300) * 300 : 2700;

    chart.setOption({
      xAxis: { data: categories },
      yAxis: { max: yMax },
      series: [{ data: advSeries }, { data: decSeries }],
    });
  }

  return { chart, update };
}
