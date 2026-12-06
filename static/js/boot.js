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

  const onChartHover = (slotTs) => store.setHoverSlotTs(slotTs);
  const mainView = initMainChart(document.getElementById("mainChartContainer"), onChartHover);
  const limitView = initLimitChart(document.getElementById("limitChartContainer"), onChartHover);
  const advDecView = initAdvDecChart(document.getElementById("advDecChartContainer"), onChartHover);
  window.echarts.connect("krx");

  window.addEventListener("resize", () => {
    mainView.chart.resize();
    limitView.chart.resize();
    advDecView.chart.resize();
  });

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
