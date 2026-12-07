export function createStateStore(initialTier, baseIntervalSec) {
  if (!Number.isInteger(initialTier) || initialTier <= 0) {
    throw new Error(`Invalid initialTier: ${initialTier}`);
  }
  if (!Number.isInteger(baseIntervalSec) || baseIntervalSec <= 0) {
    throw new Error(`Invalid baseIntervalSec: ${baseIntervalSec}`);
  }
  const state = {
    mode: "live",
    tier: initialTier,
    baseIntervalSec,
    archiveDates: [],
    selectedArchiveDate: "",
    tradeDate: null,
    sessionStatus: "IDLE",
    statusReason: null,
    nextSlotTs: null,
    lastLatencyMs: null,
    ticks: [],
    hoverSlotTs: null,
  };

  const listeners = new Set();

  function notify() {
    for (const fn of listeners) {
      fn(state);
    }
  }

  return {
    getState() {
      return state;
    },
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    setMode(mode) {
      state.mode = mode;
      state.hoverSlotTs = null;
      notify();
    },
    setTier(tier) {
      state.tier = tier;
      state.hoverSlotTs = null;
      notify();
    },
    setArchiveDates(dates) {
      state.archiveDates = Array.isArray(dates) ? dates : [];
      if (!state.selectedArchiveDate && state.archiveDates.length > 0) {
        state.selectedArchiveDate = state.archiveDates[0];
      }
      notify();
    },
    setSelectedArchiveDate(dateStr) {
      state.selectedArchiveDate = dateStr;
      state.hoverSlotTs = null;
      notify();
    },
    applySnapshot(payload) {
      state.tradeDate = payload.trade_date || null;
      state.sessionStatus = payload.session_status || "IDLE";
      state.statusReason = payload.reason || null;
      state.nextSlotTs = payload.next_slot_ts || null;
      state.lastLatencyMs = payload.last_latency_ms ?? null;
      state.ticks = Array.isArray(payload.ticks) ? payload.ticks.slice() : [];
      state.hoverSlotTs = null;
      notify();
    },
    appendOrReplaceTick(tick) {
      // Assign a brand-new array reference so chart subscribers always detect incremental SSE ticks
      const nextTicks = state.ticks.slice();
      const idx = nextTicks.findIndex((item) => item.slot_ts === tick.slot_ts);
      if (idx >= 0) {
        nextTicks[idx] = tick;
      } else {
        nextTicks.push(tick);
        nextTicks.sort((a, b) => a.slot_ts - b.slot_ts);
      }
      state.ticks = nextTicks;
      state.lastLatencyMs = tick.latency_ms ?? state.lastLatencyMs;
      state.nextSlotTs = tick.slot_ts + state.tier;
      // Deliberately preserve state.hoverSlotTs so user's active inspection does not bounce to tail
      notify();
    },
    applyStatusEvent(payload) {
      state.sessionStatus = payload.session_status || state.sessionStatus;
      state.statusReason = payload.reason || null;
      if (payload.next_slot_ts !== undefined) {
        state.nextSlotTs = payload.next_slot_ts;
      }
      notify();
    },
    applyReplayArchive(payload) {
      state.tradeDate = payload.trade_date || null;
      state.sessionStatus = "REPLAY";
      state.statusReason = null;
      state.nextSlotTs = null;
      state.ticks = Array.isArray(payload.ticks) ? payload.ticks.slice() : [];
      state.lastLatencyMs =
        state.ticks.length > 0 ? state.ticks[state.ticks.length - 1].latency_ms : null;
      state.hoverSlotTs = null;
      notify();
    },
    setHoverSlotTs(slotTs) {
      if (state.hoverSlotTs === slotTs) return;
      state.hoverSlotTs = slotTs;
      notify();
    },
  };
}
