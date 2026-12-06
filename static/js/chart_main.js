export function initMainChart(containerEl, onHoverSlotTs) {
  const chart = window.echarts.init(containerEl, null, { renderer: "canvas" });
  chart.group = "krx";

  let axisSlotTsMap = [];
  let hasBaseOption = false;

  function ensureBaseOption() {
    if (hasBaseOption) return;
    chart.setOption({
      animation: false,
      grid: { left: 60, right: 60, top: 34, bottom: 28 },
      legend: {
        top: 2,
        textStyle: { color: "#cbd5e1", fontSize: 11 },
        data: ["Net Column", "Net Breadth", "KOSPI Ratio", "KOSDAQ Ratio"],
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
      yAxis: [
        {
          type: "value",
          name: "Net",
          min: -2600,
          max: 2600,
          nameTextStyle: { color: "#94a3b8", fontSize: 11 },
          axisLabel: { color: "#94a3b8", fontFamily: "monospace", fontSize: 11 },
          splitLine: { lineStyle: { color: "#1e2532" } },
        },
        {
          type: "value",
          name: "Ratio %",
          min: -100,
          max: 100,
          nameTextStyle: { color: "#94a3b8", fontSize: 11 },
          axisLabel: {
            color: "#94a3b8",
            fontFamily: "monospace",
            fontSize: 11,
            formatter: "{value}%",
          },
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
          name: "KOSPI Ratio",
          type: "line",
          yAxisIndex: 1,
          showSymbol: false,
          connectNulls: false,
          lineStyle: { color: "#38bdf8", width: 1.8 },
          itemStyle: { color: "#38bdf8" },
          data: [],
        },
        {
          name: "KOSDAQ Ratio",
          type: "line",
          yAxisIndex: 1,
          showSymbol: false,
          connectNulls: false,
          lineStyle: { color: "#c084fc", width: 1.8, type: "dashed" },
          itemStyle: { color: "#c084fc" },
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
    const barValues = [];
    const netLine = [];
    const kpLine = [];
    const kqLine = [];
    const nextSlotMap = [];

    const startTs = ticks[0].slot_ts;
    const endTs = ticks[ticks.length - 1].slot_ts;
    const bySlot = new Map(ticks.map((t) => [t.slot_ts, t]));

    for (let ts = startTs; ts <= endTs; ts += tier) {
      const d = bySlot.get(ts);
      if (d) {
        categories.push(d.kst_time);
        barValues.push({
          value: d.net,
          itemStyle: { color: d.net >= 0 ? "rgba(153,27,27,0.78)" : "rgba(6,95,70,0.78)" },
        });
        netLine.push(d.net);
        kpLine.push(Number((d.kp_ratio * 100).toFixed(2)));
        kqLine.push(Number((d.kq_ratio * 100).toFixed(2)));
        nextSlotMap.push(d.slot_ts);
      } else {
        const dt = new Date(ts * 1000);
        categories.push(
          dt.toLocaleTimeString("en-GB", { timeZone: "Asia/Seoul", hour12: false })
        );
        barValues.push(null);
        netLine.push(null);
        kpLine.push(null);
        kqLine.push(null);
        nextSlotMap.push(null);
      }
    }

    axisSlotTsMap = nextSlotMap;
    // Fixed full-market Net bound (2600 covers entire KRX universe) prevents Y-axis rescaling bounce
    const maxObserved = Math.max(2600, ...ticks.map((t) => Math.abs(t.net)));
    const yBound = maxObserved > 2600 ? Math.ceil(maxObserved / 500) * 500 : 2600;

    // Merge update (no notMerge=true) preserves active crosshair, legend toggle state, and tooltip
    chart.setOption({
      xAxis: { data: categories },
      yAxis: [{ min: -yBound, max: yBound }, {}],
      series: [{ data: barValues }, { data: netLine }, { data: kpLine }, { data: kqLine }],
    });
  }

  return { chart, update };
}
