export const SPEED_PRESETS = {
  1: { batchSize: 1, intervalMs: 1000 },
  5: { batchSize: 1, intervalMs: 200 },
  20: { batchSize: 1, intervalMs: 50 },
  60: { batchSize: 3, intervalMs: 50 },
};

function findCursorAtOrBeforeSlot(ticks, targetSlotTs) {
  let match = 0;
  for (let i = 0; i < ticks.length; i += 1) {
    if (ticks[i].slot_ts <= targetSlotTs) {
      match = i;
    } else {
      break;
    }
  }
  return match;
}

export function createReplayPlayer({
  barEl,
  playBtn,
  stepBtn,
  restartBtn,
  fullBtn,
  scrubberEl,
  cursorTextEl,
  speedBtns,
  onSlice,
  onAppend,
}) {
  let active = false;
  let playing = false;
  let speed = 5;
  let timerId = null;
  let tradeDate = null;
  let ticks = [];
  let cursor = 0;

  function syncUi() {
    barEl.classList.toggle("hidden", !active);
    const hasTicks = ticks.length > 0;
    const atEnd = !hasTicks || cursor >= ticks.length - 1;

    playBtn.disabled = !active || !hasTicks;
    playBtn.textContent = playing ? "⏸ 暂停" : "▶ 播放";
    stepBtn.disabled = !active || atEnd;
    restartBtn.disabled = !active || !hasTicks;
    fullBtn.disabled = !active || atEnd;

    scrubberEl.disabled = !active || ticks.length <= 1;
    scrubberEl.max = hasTicks ? String(ticks.length - 1) : "0";
    scrubberEl.value = hasTicks ? String(cursor) : "0";

    if (!hasTicks) {
      cursorTextEl.textContent = "KST --:--:-- (0/0)";
    } else {
      const curTick = ticks[cursor];
      cursorTextEl.textContent = `KST ${curTick.kst_time} (${cursor + 1}/${ticks.length})`;
    }

    for (const btn of speedBtns) {
      btn.classList.toggle("active", Number(btn.dataset.speed) === speed);
    }
  }

  function clearTimer() {
    if (timerId !== null) {
      window.clearInterval(timerId);
      timerId = null;
    }
  }

  function pause() {
    clearTimer();
    if (!playing) {
      syncUi();
      return;
    }
    playing = false;
    syncUi();
  }

  function advanceBy(stepCount) {
    if (!active || ticks.length === 0 || cursor >= ticks.length - 1) {
      pause();
      return;
    }
    const nextCursor = Math.min(ticks.length - 1, cursor + stepCount);
    const delta = ticks.slice(cursor + 1, nextCursor + 1);
    cursor = nextCursor;
    onAppend(delta);
    if (cursor >= ticks.length - 1) {
      pause();
    } else {
      syncUi();
    }
  }

  function play() {
    if (!active || ticks.length === 0 || playing) return;
    if (cursor >= ticks.length - 1) {
      cursor = 0;
      onSlice(tradeDate, ticks.slice(0, 1));
    }
    if (ticks.length <= 1) {
      syncUi();
      return;
    }
    const preset = SPEED_PRESETS[speed] || SPEED_PRESETS[5];
    playing = true;
    syncUi();
    clearTimer();
    timerId = window.setInterval(() => advanceBy(preset.batchSize), preset.intervalMs);
  }

  function jumpTo(targetIndex) {
    pause();
    if (!active || ticks.length === 0) return;
    const clamped = Math.max(0, Math.min(ticks.length - 1, Math.round(targetIndex)));
    cursor = clamped;
    onSlice(tradeDate, ticks.slice(0, cursor + 1));
    syncUi();
  }

  function setSpeed(nextSpeed) {
    if (!Object.prototype.hasOwnProperty.call(SPEED_PRESETS, nextSpeed)) return;
    speed = nextSpeed;
    if (playing) {
      clearTimer();
      const preset = SPEED_PRESETS[speed];
      timerId = window.setInterval(() => advanceBy(preset.batchSize), preset.intervalMs);
    }
    syncUi();
  }

  function loadArchive(
    nextTradeDate,
    nextTicks,
    { targetSlotTs = null, preservePosition = false } = {}
  ) {
    pause();
    tradeDate = nextTradeDate || null;
    ticks = Array.isArray(nextTicks) ? nextTicks.slice() : [];
    if (ticks.length === 0) {
      cursor = 0;
      onSlice(tradeDate, []);
      syncUi();
      return;
    }
    cursor =
      preservePosition && targetSlotTs !== null
        ? findCursorAtOrBeforeSlot(ticks, targetSlotTs)
        : ticks.length - 1;
    onSlice(tradeDate, ticks.slice(0, cursor + 1));
    syncUi();
  }

  function setActive(nextActive) {
    active = Boolean(nextActive);
    if (!active) {
      pause();
      tradeDate = null;
      ticks = [];
      cursor = 0;
    }
    syncUi();
  }

  playBtn.addEventListener("click", () => {
    if (playing) {
      pause();
    } else {
      play();
    }
  });
  stepBtn.addEventListener("click", () => {
    pause();
    advanceBy(1);
  });
  restartBtn.addEventListener("click", () => jumpTo(0));
  fullBtn.addEventListener("click", () => jumpTo(ticks.length - 1));
  scrubberEl.addEventListener("input", () => jumpTo(Number(scrubberEl.value)));
  for (const btn of speedBtns) {
    btn.addEventListener("click", () => setSpeed(Number(btn.dataset.speed)));
  }

  syncUi();

  return {
    setActive,
    loadArchive,
    pause,
    play,
    jumpTo,
    currentSlotTs: () => (ticks[cursor] ? ticks[cursor].slot_ts : null),
    isAtEnd: () => ticks.length === 0 || cursor >= ticks.length - 1,
  };
}
