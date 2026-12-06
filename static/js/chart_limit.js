export function initLimitChart(containerEl, onHoverSlotTs) {
  const chart = window.echarts.init(containerEl, null, { renderer: "canvas" });
  chart.group = "krx";

  let axisSlotTsMap = [];
  let hasBaseOption = false;

  function ensureBaseOption() {
    if (hasBaseOption) return;
    chart.setOption({
      animation: false,
      grid: { left: 46, right: 18, top: 30, bottom: 26 },
      legend: {
        top: 0,
        textStyle: { color: "#cbd5e1", fontSize: 11 },
        data: ["KP 涨停", "KQ 涨停", "KP 跌停", "KQ 跌停"],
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
        axisLabel: { color: "#94a3b8", fontFamily: "monospace", fontSize: 11 },
        splitLine: { lineStyle: { color: "#1e2532" } },
      },
      series: [
        {
          name: "KQ 涨停",
          type: "bar",
          stack: "limits",
          barMaxWidth: 10,
          itemStyle: { color: "#991b1b" },
          data: [],
        },
        {
          name: "KP 涨停",
          type: "bar",
          stack: "limits",
          barMaxWidth: 10,
          itemStyle: { color: "#e06c75" },
          data: [],
        },
        {
          name: "KQ 跌停",
          type: "bar",
          stack: "limits",
          barMaxWidth: 10,
          itemStyle: { color: "#065f46" },
          data: [],
        },
        {
          name: "KP 跌停",
          type: "bar",
          stack: "limits",
          barMaxWidth: 10,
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
    const kpUp = [];
    const kqUp = [];
    const kpLo = [];
    const kqLo = [];
    const nextSlotMap = [];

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
    chart.setOption({
      xAxis: { data: categories },
      series: [{ data: kqUp }, { data: kpUp }, { data: kqLo }, { data: kpLo }],
    });
  }

  return { chart, update };
}
