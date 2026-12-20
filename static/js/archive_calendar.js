const WEEKDAY_LABELS = ["日", "一", "二", "三", "四", "五", "六"];

function parseIsoDate(dateStr) {
  if (typeof dateStr !== "string") return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateStr.trim());
  if (!match) return null;
  const year = Number(match[1]);
  const monthIndex = Number(match[2]) - 1;
  const day = Number(match[3]);
  const probe = new Date(Date.UTC(year, monthIndex, day));
  if (
    probe.getUTCFullYear() !== year ||
    probe.getUTCMonth() !== monthIndex ||
    probe.getUTCDate() !== day
  ) {
    return null;
  }
  return { year, monthIndex, day };
}

function formatIsoDate(year, monthIndex, day) {
  const mm = String(monthIndex + 1).padStart(2, "0");
  const dd = String(day).padStart(2, "0");
  return `${year}-${mm}-${dd}`;
}

function buildMonthGrid(year, monthIndex) {
  const firstWeekday = new Date(Date.UTC(year, monthIndex, 1)).getUTCDay();
  const gridStartTs = Date.UTC(year, monthIndex, 1 - firstWeekday);
  const cells = [];
  for (let i = 0; i < 42; i += 1) {
    const dt = new Date(gridStartTs + i * 86400000);
    const cellYear = dt.getUTCFullYear();
    const cellMonth = dt.getUTCMonth();
    const cellDay = dt.getUTCDate();
    cells.push({
      iso: formatIsoDate(cellYear, cellMonth, cellDay),
      day: cellDay,
      inCurrentMonth: cellYear === year && cellMonth === monthIndex,
    });
  }
  return cells;
}

export function createArchiveCalendar({ triggerBtn, labelEl, popoverEl, onSelectDate }) {
  if (!triggerBtn || !labelEl || !popoverEl) {
    throw new Error("createArchiveCalendar requires valid triggerBtn, labelEl, and popoverEl");
  }

  let availableDates = [];
  let availableSet = new Set();
  let selectedDate = "";
  let enabled = false;
  let isOpen = false;

  const now = new Date();
  let viewYear = now.getFullYear();
  let viewMonth = now.getMonth();

  function syncMonthToAnchor() {
    const anchor = parseIsoDate(selectedDate) || parseIsoDate(availableDates[0] || "");
    if (anchor) {
      viewYear = anchor.year;
      viewMonth = anchor.monthIndex;
    }
  }

  function shiftMonth(delta) {
    const shifted = new Date(Date.UTC(viewYear, viewMonth + delta, 1));
    viewYear = shifted.getUTCFullYear();
    viewMonth = shifted.getUTCMonth();
    renderPopover();
  }

  function closePopover() {
    if (!isOpen) return;
    isOpen = false;
    popoverEl.classList.add("hidden");
    triggerBtn.setAttribute("aria-expanded", "false");
  }

  function openPopover() {
    if (!enabled || availableDates.length === 0) return;
    syncMonthToAnchor();
    isOpen = true;
    renderPopover();
    popoverEl.classList.remove("hidden");
    triggerBtn.setAttribute("aria-expanded", "true");
  }

  function syncTriggerUi() {
    const hasDates = availableDates.length > 0;
    triggerBtn.disabled = !enabled || !hasDates;
    if (!hasDates) {
      labelEl.textContent = "暂无历史归档";
    } else if (selectedDate) {
      labelEl.textContent = selectedDate;
    } else {
      labelEl.textContent = "选择日期";
    }
    if (!enabled || !hasDates) {
      closePopover();
    }
  }

  function renderPopover() {
    popoverEl.innerHTML = "";

    const header = document.createElement("div");
    header.className = "cal-header";

    const prevBtn = document.createElement("button");
    prevBtn.type = "button";
    prevBtn.className = "cal-nav-btn";
    prevBtn.setAttribute("aria-label", "上个月");
    prevBtn.textContent = "←";
    prevBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      shiftMonth(-1);
    });

    const title = document.createElement("div");
    title.className = "cal-title mono";
    title.textContent = `${viewYear}年 ${String(viewMonth + 1).padStart(2, "0")}月`;

    const nextBtn = document.createElement("button");
    nextBtn.type = "button";
    nextBtn.className = "cal-nav-btn";
    nextBtn.setAttribute("aria-label", "下个月");
    nextBtn.textContent = "→";
    nextBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      shiftMonth(1);
    });

    header.append(prevBtn, title, nextBtn);
    popoverEl.appendChild(header);

    const weekdaysRow = document.createElement("div");
    weekdaysRow.className = "cal-weekdays";
    for (const label of WEEKDAY_LABELS) {
      const wd = document.createElement("span");
      wd.textContent = label;
      weekdaysRow.appendChild(wd);
    }
    popoverEl.appendChild(weekdaysRow);

    const grid = document.createElement("div");
    grid.className = "cal-grid tabular-nums";
    for (const cell of buildMonthGrid(viewYear, viewMonth)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = String(cell.day);
      btn.dataset.date = cell.iso;

      const hasArchive = availableSet.has(cell.iso);
      const isSelected = cell.iso === selectedDate;
      btn.className = "cal-day mono";
      if (!cell.inCurrentMonth) btn.classList.add("cal-day-outside");

      if (hasArchive) {
        btn.classList.add("cal-day-available");
        if (isSelected) btn.classList.add("cal-day-selected");
        btn.title = `${cell.iso}（有历史归档）`;
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          selectedDate = cell.iso;
          syncTriggerUi();
          closePopover();
          if (typeof onSelectDate === "function") {
            onSelectDate(cell.iso);
          }
        });
      } else {
        btn.classList.add("cal-day-disabled");
        btn.disabled = true;
      }
      grid.appendChild(btn);
    }
    popoverEl.appendChild(grid);

    const footer = document.createElement("div");
    footer.className = "cal-footer";
    const countInfo = document.createElement("span");
    countInfo.className = "muted";
    countInfo.textContent = `共 ${availableDates.length} 个归档日`;
    footer.appendChild(countInfo);

    if (availableDates.length > 0) {
      const latestBtn = document.createElement("button");
      latestBtn.type = "button";
      latestBtn.className = "cal-latest-btn mono";
      latestBtn.textContent = `最新 ${availableDates[0]}`;
      latestBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const latestDate = availableDates[0];
        selectedDate = latestDate;
        syncMonthToAnchor();
        syncTriggerUi();
        closePopover();
        if (typeof onSelectDate === "function") {
          onSelectDate(latestDate);
        }
      });
      footer.appendChild(latestBtn);
    }
    popoverEl.appendChild(footer);
  }

  triggerBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    if (triggerBtn.disabled) return;
    if (isOpen) {
      closePopover();
    } else {
      openPopover();
    }
  });

  document.addEventListener("click", (ev) => {
    if (!isOpen) return;
    if (!popoverEl.contains(ev.target) && !triggerBtn.contains(ev.target)) {
      closePopover();
    }
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && isOpen) {
      closePopover();
      triggerBtn.focus();
    }
  });

  return {
    setState(nextState) {
      availableDates = Array.isArray(nextState.dates) ? nextState.dates.slice() : [];
      availableSet = new Set(availableDates);
      selectedDate = nextState.selectedDate || "";
      enabled = Boolean(nextState.enabled);
      syncTriggerUi();
      if (isOpen) {
        renderPopover();
      }
    },
    close: closePopover,
  };
}
