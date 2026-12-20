import { initIncrementalLineChart } from "./chart_line_kernel.js?v=20261220a";

export function initAdvDecChart(containerEl, onHoverSlotTs) {
  const kernel = initIncrementalLineChart({
    containerEl,
    onHoverSlotTs,
    seriesConfigs: [
      {
        name: "Adv",
        color: "#f87171",
        width: 2.1,
        extract: (t) => t.adv,
      },
      {
        name: "Dec",
        color: "#10b981",
        width: 2.1,
        extract: (t) => t.dec,
      },
    ],
  });

  return {
    chart: kernel.chart,
    update: (ticks, tier) => kernel.resetAndLoad(ticks, tier),
    appendTicks: (deltaTicks, tier, allTicksFallback) =>
      kernel.appendTicks(deltaTicks, tier, allTicksFallback),
  };
}
