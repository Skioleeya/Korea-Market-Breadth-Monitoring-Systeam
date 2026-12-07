const fmtInt = (n) => Number(n).toLocaleString("en-US");
const fmtSignedInt = (n) => (n >= 0 ? "+" : "") + Number(n).toLocaleString("en-US");
const fmtPct = (r) => (r >= 0 ? "+" : "") + (Number(r) * 100).toFixed(1) + "%";

function applyPillTone(el, tone) {
  el.classList.remove("pill-ok", "pill-warn", "pill-err", "pill-neutral");
  el.classList.add(tone);
}

function statusPillTone(sessionStatus) {
  if (sessionStatus === "LIVE") return "pill-ok";
  if (sessionStatus === "STALE" || sessionStatus === "WAKING" || sessionStatus === "CLOSING") {
    return "pill-warn";
  }
  if (sessionStatus === "HALTED") return "pill-err";
  return "pill-neutral";
}

export function renderKpiAndStatus(state) {
  const sessionPill = document.getElementById("sessionPill");
  const sessionText = document.getElementById("sessionStatusText");
  const latencyPill = document.getElementById("latencyPill");
  const latencyText = document.getElementById("connStatusText");
  const freshTag = document.getElementById("freshTag");

  const statusLabel = state.sessionStatus === "LIVE" ? "LIVE · FRESH" : state.sessionStatus;
  sessionText.textContent = statusLabel;
  applyPillTone(sessionPill, statusPillTone(state.sessionStatus));

  if (state.lastLatencyMs !== null && state.lastLatencyMs !== undefined) {
    latencyText.textContent = `200 · ${state.lastLatencyMs}ms`;
    applyPillTone(latencyPill, state.sessionStatus === "HALTED" ? "pill-err" : "pill-ok");
  } else {
    latencyText.textContent = "-- ms";
    applyPillTone(latencyPill, "pill-neutral");
  }

  const datePrefix = state.tradeDate ? `${state.tradeDate} · ` : "";
  const reasonSuffix = state.statusReason ? ` · ${state.statusReason}` : "";
  freshTag.textContent = `${datePrefix}[${state.sessionStatus}] · 档位 ${state.tier}s${reasonSuffix}`;

  const ticks = state.ticks;
  if (!ticks || ticks.length === 0) {
    document.getElementById("clockReadout").textContent = "KST --:--:--";
    document.getElementById("totalSampleText").textContent = "--";
    document.getElementById("steadyCountText").textContent = "--";
    document.getElementById("kpiRegime").textContent = "--";
    document.getElementById("kpiRatio").textContent = "--";
    document.getElementById("kpiAdv").textContent = "--";
    document.getElementById("kpiDec").textContent = "--";
    document.getElementById("kpiDelta5m").textContent = "--";
    document.getElementById("kpiNet").textContent = "--";
    document.getElementById("kpiUpper").textContent = "--";
    document.getElementById("kpiLower").textContent = "--";
    document.getElementById("kpiAdRatio").textContent = "--";
    document.getElementById("hoverReadoutMain").textContent = "暂无当日点位数据";
    document.getElementById("limitSubReadout").textContent = "涨跌停分层";
    document.getElementById("adSubReadout").textContent = "涨跌对比";
    return;
  }

  let cur = ticks[ticks.length - 1];
  if (state.hoverSlotTs !== null && state.hoverSlotTs !== undefined) {
    const hovered = ticks.find((item) => item.slot_ts === state.hoverSlotTs);
    if (hovered) {
      cur = hovered;
    }
  }

  document.getElementById("clockReadout").textContent = `KST ${cur.kst_time}`;
  document.getElementById("totalSampleText").textContent = fmtInt(cur.total);
  document.getElementById("steadyCountText").textContent = fmtInt(cur.steady);

  const regEl = document.getElementById("kpiRegime");
  regEl.textContent = cur.regime;
  regEl.style.color =
    cur.regime === "Bull" ? "#f87171" : cur.regime === "Bear" ? "#10b981" : "#facc15";

  const ratioEl = document.getElementById("kpiRatio");
  ratioEl.textContent = fmtPct(cur.ratio);
  ratioEl.style.color = cur.ratio >= 0 ? "#f87171" : "#10b981";

  document.getElementById("kpiAdv").textContent = fmtInt(cur.adv);
  document.getElementById("kpiDec").textContent = fmtInt(cur.dec);

  const d5El = document.getElementById("kpiDelta5m");
  if (cur.delta_5m === null || cur.delta_5m === undefined) {
    d5El.textContent = "N/A";
    d5El.style.color = "#e4e4e7";
  } else {
    d5El.textContent = fmtSignedInt(cur.delta_5m);
    d5El.style.color = cur.delta_5m >= 0 ? "#f87171" : "#10b981";
  }

  const netEl = document.getElementById("kpiNet");
  netEl.textContent = fmtSignedInt(cur.net);
  netEl.style.color = cur.net >= 0 ? "#f87171" : "#10b981";

  const upperTotal = cur.kp_up + cur.kq_up;
  const lowerTotal = cur.kp_lo + cur.kq_lo;
  document.getElementById("kpiUpper").textContent = fmtInt(upperTotal);
  document.getElementById("kpiLower").textContent = fmtInt(lowerTotal);

  const adEl = document.getElementById("kpiAdRatio");
  adEl.textContent = cur.ad_ratio === null || cur.ad_ratio === undefined ? "N/A" : cur.ad_ratio.toFixed(2);

  document.getElementById("hoverReadoutMain").textContent =
    `${cur.kst_time} | Net ${fmtSignedInt(cur.net)} | KOSPI ${fmtPct(cur.kp_ratio)} | ` +
    `KOSDAQ ${fmtPct(cur.kq_ratio)} | 剪刀差 ${fmtPct(cur.spread_kp_kq)}`;
  document.getElementById("limitSubReadout").textContent =
    `涨停 ${upperTotal} (KP ${cur.kp_up} · KQ ${cur.kq_up}) | 跌停 ${lowerTotal} (KP ${cur.kp_lo} · KQ ${cur.kq_lo})`;
  document.getElementById("adSubReadout").textContent =
    `Adv ${fmtInt(cur.adv)} vs Dec ${fmtInt(cur.dec)} (${cur.units_captured}/${state.tier / state.baseIntervalSec}u)`;
}

export function renderCountdown(state) {
  const el = document.getElementById("nextPollText");
  if (state.mode !== "live") {
    el.textContent = `回测归档: ${state.selectedArchiveDate || "--"}`;
    return;
  }
  if (!state.nextSlotTs || (state.sessionStatus !== "LIVE" && state.sessionStatus !== "STALE" && state.sessionStatus !== "CLOSING")) {
    el.textContent = `会话状态: ${state.sessionStatus}`;
    return;
  }
  const nowSec = Math.floor(Date.now() / 1000);
  const remain = Math.max(0, state.nextSlotTs - nowSec);
  el.textContent = `下次时隙: ${remain}s`;
}
