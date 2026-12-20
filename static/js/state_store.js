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

  function notify(kind = "update", payload = null) {
    for (const fn of listeners) {
      fn(state, kind, payload);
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
      notify("mode");
    },
    setTier(tier) {
      state.tier = tier;
      state.hoverSlotTs = null;
      notify("tier");
    },
    setArchiveDates(dates) {
      state.archiveDates = Array.isArray(dates) ? dates : [];
      if (!state.selectedArchiveDate && state.archiveDates.length > 0) {
        state.selectedArchiveDate = state.archiveDates[0];
      }
      notify("archives");
    },
    setSelectedArchiveDate(dateStr) {
      state.selectedArchiveDate = dateStr;
      state.hoverSlotTs = null;
      notify("archive_date");
    },
    applySnapshot(payload) {
      state.tradeDate = payload.trade_date || null;
      state.sessionStatus = payload.session_status || "IDLE";
      state.statusReason = payload.reason || null;
      state.nextSlotTs = payload.next_slot_ts || null;
      state.lastLatencyMs = payload.last_latency_ms ?? null;
      state.ticks = Array.isArray(payload.ticks) ? payload.ticks.slice() : [];
      state.hoverSlotTs = null;
      notify("snapshot");
    },
    appendOrReplaceTick(tick) {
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
      notify("tick", tick);
    },
    applyStatusEvent(payload) {
      state.sessionStatus = payload.session_status || state.sessionStatus;
      state.statusReason = payload.reason || null;
      if (payload.next_slot_ts !== undefined) {
        state.nextSlotTs = payload.next_slot_ts;
      }
      notify("status");
    },
    applyReplaySlice(tradeDate, sliceTicks) {
      state.tradeDate = tradeDate || null;
      state.sessionStatus = "REPLAY";
      state.statusReason = null;
      state.nextSlotTs = null;
      state.ticks = Array.isArray(sliceTicks) ? sliceTicks.slice() : [];
      state.lastLatencyMs =
        state.ticks.length > 0 ? state.ticks[state.ticks.length - 1].latency_ms : null;
      state.hoverSlotTs = null;
      notify("replay");
    },
    appendReplayTicks(deltaTicks) {
      if (!Array.isArray(deltaTicks) || deltaTicks.length === 0) return;
      state.ticks = state.ticks.concat(deltaTicks);
      state.lastLatencyMs = deltaTicks[deltaTicks.length - 1].latency_ms ?? state.lastLatencyMs;
      notify("replay_step", deltaTicks);
    },
    applyReplayArchive(payload) {
      this.applyReplaySlice(payload.trade_date || null, payload.ticks || []);
    },
    setHoverSlotTs(slotTs) {
      if (state.hoverSlotTs === slotTs) return;
      state.hoverSlotTs = slotTs;
      notify("hover");
    },
  };
}
