import { createStateStore } from "./state_store.js";
import { fetchArchiveDates, fetchArchivedDay, fetchHealthInfo } from "./rest_client.js";
import { createStreamClient } from "./stream_client.js";
import { renderCountdown, renderKpiAndStatus } from "./kpi_panel.js";
import { initMainChart } from "./chart_main.js";
import { initLimitChart } from "./chart_limit.js";
import { initAdvDecChart } from "./chart_advdec.js";

async function bootstrap() {
  const health = await fetchHealthInfo();
  const initialTier = health.default_tier || 15;

  const store = createStateStore(initialTier);
  const stream = createStreamClient(store);

  const mainEl = document.getElementById("mainChartContainer");
  const limitEl = document.getElementById("limitChartContainer");
  const advDecEl = document.getElementById("advDecChartContainer");

  const onChartHover = (slotTs) => store.setHoverSlotTs(slotTs);
  const mainView = initMainChart(mainEl, onChartHover);
  const limitView = initLimitChart(limitEl, onChartHover);
  const advDecView = initAdvDecChart(advDecEl, onChartHover);
  window.echarts.connect("krx");

  const chartViews = [
    { el: mainEl, chart: mainView.chart },
    { el: limitEl, chart: limitView.chart },
    { el: advDecEl, chart: advDecView.chart },
  ];
  let resizeRafId = 0;

  const syncAllChartSizes = () => {
    let anyResized = false;
    for (const { el, chart } of chartViews) {
      const w = el.clientWidth;
      const h = el.clientHeight;
      if (w > 0 && h > 0 && (chart.getWidth() !== w || chart.getHeight() !== h)) {
        // Call resize() without fixed dimensions so ECharts never locks a stale _opts.width
        chart.resize();
        anyResized = true;
      }
    }
    return anyResized;
  };

  // Defer resize outside ResizeObserver delivery via requestAnimationFrame to avoid
  // Chromium ResizeObserver loop suppression when ECharts toggles wrapper display during resize
  const scheduleChartResize = () => {
    if (resizeRafId) {
      window.cancelAnimationFrame(resizeRafId);
    }
    resizeRafId = window.requestAnimationFrame(() => {
      resizeRafId = 0;
      if (syncAllChartSizes()) {
        // Re-check one frame later in case sibling grid tracks shifted after canvas update
        resizeRafId = window.requestAnimationFrame(() => {
          resizeRafId = 0;
          syncAllChartSizes();
        });
      }
    });
  };

  if (typeof window.ResizeObserver === "function") {
    const observer = new window.ResizeObserver(() => {
      scheduleChartResize();
    });
    for (const { el } of chartViews) {
      observer.observe(el);
    }
  }

  window.addEventListener("resize", scheduleChartResize);

  let lastRenderedTicksRef = null;
  let lastRenderedTier = null;

  store.subscribe((state) => {
    renderKpiAndStatus(state);
    renderCountdown(state);
    // Only invoke ECharts setOption when underlying series array or tier changes;
    // hover movement ONLY updates DOM KPI text, preventing any callback bounce loop
    if (state.ticks !== lastRenderedTicksRef || state.tier !== lastRenderedTier) {
      lastRenderedTicksRef = state.ticks;
      lastRenderedTier = state.tier;
      syncAllChartSizes();
      mainView.update(state.ticks, state.tier);
      limitView.update(state.ticks, state.tier);
      advDecView.update(state.ticks, state.tier);
    }
  });

  const archiveSelect = document.getElementById("archiveSelect");
  const reconnectBtn = document.getElementById("reconnectBtn");

  async function refreshArchiveDropdown() {
    const dates = await fetchArchiveDates();
    store.setArchiveDates(dates);
    archiveSelect.innerHTML = "";
    if (dates.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "暂无历史归档";
      archiveSelect.appendChild(opt);
      return;
    }
    for (const d of dates) {
      const opt = document.createElement("option");
      opt.value = d;
      opt.textContent = d;
      archiveSelect.appendChild(opt);
    }
    archiveSelect.value = store.getState().selectedArchiveDate;
  }

  async function loadCurrentReplay() {
    const st = store.getState();
    if (!st.selectedArchiveDate) {
      store.applyReplayArchive({ trade_date: null, ticks: [] });
      return;
    }
    const payload = await fetchArchivedDay(st.selectedArchiveDate, st.tier);
    store.applyReplayArchive(payload);
  }

  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const mode = btn.dataset.mode;
      document.querySelectorAll(".mode-btn").forEach((b) => b.classList.toggle("active", b === btn));
      store.setMode(mode);

      if (mode === "live") {
        archiveSelect.disabled = true;
        reconnectBtn.disabled = false;
        stream.connect(store.getState().tier);
      } else {
        stream.disconnect();
        reconnectBtn.disabled = true;
        await refreshArchiveDropdown();
        archiveSelect.disabled = store.getState().archiveDates.length === 0;
        await loadCurrentReplay();
      }
    });
  });

  document.querySelectorAll(".tier-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const tier = Number(btn.dataset.tier);
      document.querySelectorAll(".tier-btn").forEach((b) => b.classList.toggle("active", b === btn));
      store.setTier(tier);
      if (store.getState().mode === "live") {
        stream.connect(tier);
      } else {
        await loadCurrentReplay();
      }
    });
  });

  archiveSelect.addEventListener("change", async (ev) => {
    store.setSelectedArchiveDate(ev.target.value);
    if (store.getState().mode === "replay") {
      await loadCurrentReplay();
    }
  });

  reconnectBtn.addEventListener("click", () => {
    if (store.getState().mode === "live") {
      stream.connect(store.getState().tier);
    }
  });

  setInterval(() => {
    renderCountdown(store.getState());
  }, 1000);

  await refreshArchiveDropdown();
  stream.connect(initialTier);
}

bootstrap().catch((err) => {
  const tag = document.getElementById("freshTag");
  if (tag) tag.textContent = `前端启动异常: ${err.message}`;
});
