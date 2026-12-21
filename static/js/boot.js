import { createStateStore } from "./state_store.js?v=20261220a";
import {
  fetchArchiveDates,
  fetchArchivedDay,
  fetchHealthInfo,
  logoutSession,
} from "./rest_client.js?v=20261220a";
import { createStreamClient } from "./stream_client.js?v=20261220a";
import { renderCountdown, renderKpiAndStatus } from "./kpi_panel.js?v=20261220d";
import { initMainChart } from "./chart_main.js?v=20261220a";
import { initLimitChart } from "./chart_limit.js?v=20261220d";
import { initAdvDecChart } from "./chart_advdec.js?v=20261220a";
import { createArchiveCalendar } from "./archive_calendar.js?v=20261220a";
import { createReplayPlayer } from "./replay_player.js?v=20261220a";
import { MAIN_CHART_BUCKET_SEC } from "./kst_minute_bucket.js?v=20261220a";

async function bootstrap() {
  const health = await fetchHealthInfo();
  if (!Number.isInteger(health.default_tier) || !Number.isInteger(health.base_interval_sec)) {
    throw new Error("健康接口缺少有效的 default_tier 或 base_interval_sec");
  }
  const initialTier = health.default_tier;
  const baseIntervalSec = health.base_interval_sec;

  document.querySelectorAll(".tier-btn").forEach((b) => {
    b.classList.toggle("active", Number(b.dataset.tier) === initialTier);
  });

  const store = createStateStore(initialTier, baseIntervalSec);
  const stream = createStreamClient(store);

  const mainEl = document.getElementById("mainChartContainer");
  const limitEl = document.getElementById("limitChartContainer");
  const advDecEl = document.getElementById("advDecChartContainer");

  const onChartHover = (slotTs) => store.setHoverSlotTs(slotTs);
  const mainView = initMainChart(mainEl, onChartHover);
  const limitView = initLimitChart(limitEl, onChartHover);
  const advDecView = initAdvDecChart(advDecEl, onChartHover);

  const syncChartGroupLink = (tier) => {
    mainView.chart.group = tier === MAIN_CHART_BUCKET_SEC ? "krx" : "krx_main";
    limitView.chart.group = "krx";
    advDecView.chart.group = "krx";
    window.echarts.connect("krx");
  };
  syncChartGroupLink(initialTier);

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
        chart.resize();
        anyResized = true;
      }
    }
    return anyResized;
  };

  const scheduleChartResize = () => {
    if (resizeRafId) window.cancelAnimationFrame(resizeRafId);
    resizeRafId = window.requestAnimationFrame(() => {
      resizeRafId = 0;
      if (syncAllChartSizes()) {
        resizeRafId = window.requestAnimationFrame(() => {
          resizeRafId = 0;
          syncAllChartSizes();
        });
      }
    });
  };

  if (typeof window.ResizeObserver === "function") {
    const observer = new window.ResizeObserver(() => scheduleChartResize());
    for (const { el } of chartViews) observer.observe(el);
  }
  window.addEventListener("resize", scheduleChartResize);

  let lastRenderedTicksRef = null;
  let lastRenderedTier = null;
  let lastRenderedSessionStatus = null;
  let lastRenderedNextSlotTs = null;

  store.subscribe((state, kind, payload) => {
    renderKpiAndStatus(state);
    renderCountdown(state);
    const seriesChanged =
      state.ticks !== lastRenderedTicksRef || state.tier !== lastRenderedTier;
    const mainTimingChanged =
      state.sessionStatus !== lastRenderedSessionStatus ||
      state.nextSlotTs !== lastRenderedNextSlotTs;

    if (seriesChanged || mainTimingChanged) {
      if (state.tier !== lastRenderedTier) {
        syncChartGroupLink(state.tier);
        for (const { chart } of chartViews) {
          chart.dispatchAction({ type: "hideTip" });
        }
      }
      if (seriesChanged) {
        syncAllChartSizes();
        if (kind === "tick" && payload) {
          limitView.appendTicks([payload], state.tier, state.ticks);
          advDecView.appendTicks([payload], state.tier, state.ticks);
        } else if (kind === "replay_step" && Array.isArray(payload)) {
          limitView.appendTicks(payload, state.tier, state.ticks);
          advDecView.appendTicks(payload, state.tier, state.ticks);
        } else {
          limitView.update(state.ticks, state.tier);
          advDecView.update(state.ticks, state.tier);
        }
      }
      mainView.update(state.ticks, state.tier, {
        sessionStatus: state.sessionStatus,
        baseIntervalSec: state.baseIntervalSec,
        nextSlotTs: state.nextSlotTs,
      });
      lastRenderedTicksRef = state.ticks;
      lastRenderedTier = state.tier;
      lastRenderedSessionStatus = state.sessionStatus;
      lastRenderedNextSlotTs = state.nextSlotTs;
    }
  });

  const reconnectBtn = document.getElementById("reconnectBtn");
  const logoutBtn = document.getElementById("logoutBtn");
  let lastLoadedReplayDate = null;

  const replayPlayer = createReplayPlayer({
    barEl: document.getElementById("replayControlBar"),
    playBtn: document.getElementById("replayPlayBtn"),
    stepBtn: document.getElementById("replayStepBtn"),
    restartBtn: document.getElementById("replayRestartBtn"),
    fullBtn: document.getElementById("replayFullBtn"),
    scrubberEl: document.getElementById("replayScrubber"),
    cursorTextEl: document.getElementById("replayCursorText"),
    speedBtns: Array.from(document.querySelectorAll(".speed-btn")),
    onSlice: (tradeDate, sliceTicks) => store.applyReplaySlice(tradeDate, sliceTicks),
    onAppend: (deltaTicks) => store.appendReplayTicks(deltaTicks),
  });

  const archiveCalendar = createArchiveCalendar({
    triggerBtn: document.getElementById("archiveCalBtn"),
    labelEl: document.getElementById("archiveCalLabel"),
    popoverEl: document.getElementById("archiveCalPopover"),
    onSelectDate: async (dateStr) => {
      store.setSelectedArchiveDate(dateStr);
      if (store.getState().mode === "replay") {
        await loadCurrentReplay({ preservePosition: false });
      }
    },
  });

  function syncCalendarUi() {
    const st = store.getState();
    archiveCalendar.setState({
      dates: st.archiveDates,
      selectedDate: st.selectedArchiveDate,
      enabled: st.mode === "replay",
    });
  }

  async function refreshArchiveDates() {
    const dates = await fetchArchiveDates();
    store.setArchiveDates(dates);
    syncCalendarUi();
  }

  async function loadCurrentReplay({ preservePosition = false } = {}) {
    const st = store.getState();
    if (!st.selectedArchiveDate) {
      lastLoadedReplayDate = null;
      replayPlayer.loadArchive(null, []);
      return;
    }
    const prevSlotTs =
      preservePosition && lastLoadedReplayDate === st.selectedArchiveDate && !replayPlayer.isAtEnd()
        ? replayPlayer.currentSlotTs()
        : null;
    const payload = await fetchArchivedDay(st.selectedArchiveDate, st.tier);
    lastLoadedReplayDate = st.selectedArchiveDate;
    replayPlayer.loadArchive(payload.trade_date || st.selectedArchiveDate, payload.ticks || [], {
      targetSlotTs: prevSlotTs,
      preservePosition: prevSlotTs !== null,
    });
  }

  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const mode = btn.dataset.mode;
      document.querySelectorAll(".mode-btn").forEach((b) => b.classList.toggle("active", b === btn));
      store.setMode(mode);

      if (mode === "live") {
        lastLoadedReplayDate = null;
        replayPlayer.setActive(false);
        reconnectBtn.disabled = false;
        syncCalendarUi();
        stream.connect(store.getState().tier);
      } else {
        stream.disconnect();
        reconnectBtn.disabled = true;
        replayPlayer.setActive(true);
        await refreshArchiveDates();
        await loadCurrentReplay({ preservePosition: false });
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
        await loadCurrentReplay({ preservePosition: true });
      }
    });
  });

  reconnectBtn.addEventListener("click", () => {
    if (store.getState().mode === "live") {
      stream.connect(store.getState().tier);
    }
  });

  if (logoutBtn) {
    logoutBtn.addEventListener("click", async () => {
      await logoutSession();
    });
  }

  setInterval(() => {
    renderCountdown(store.getState());
  }, 1000);

  await refreshArchiveDates();
  stream.connect(initialTier);
}

bootstrap().catch((err) => {
  const tag = document.getElementById("freshTag");
  if (tag) tag.textContent = `前端启动异常: ${err.message}`;
});
