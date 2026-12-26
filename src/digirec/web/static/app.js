// digiRecStation progressive ES module UI — zero build step, Google-style light theme

const csrfMeta = document.querySelector('meta[name="csrf-token"]');
let csrfToken = csrfMeta ? csrfMeta.getAttribute("content") : "";

function getCookie(name) {
  const m = document.cookie.match(new RegExp("(^| )" + name + "=([^;]+)"));
  return m ? decodeURIComponent(m[2]) : "";
}

async function apiFetch(url, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = { ...(options.headers || {}) };
  if (method !== "GET" && method !== "HEAD") {
    const token = getCookie("digirec_csrf") || csrfToken;
    if (token) headers["X-CSRF-Token"] = token;
    if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
  }
  const resp = await fetch(url, { ...options, headers });
  if (resp.status === 401) {
    window.location.href = "/login";
    throw new Error("Authentication required");
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || data.message || `HTTP ${resp.status}`);
  }
  return data;
}

function fmtBytes(bytes) {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let idx = 0;
  let val = Number(bytes);
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

function fmtDuration(secs) {
  if (secs === null || secs === undefined || Number.isNaN(Number(secs))) return "--";
  const s = Math.max(0, Math.floor(Number(secs)));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m ${String(rem).padStart(2, "0")}s`;
  return `${m}m ${String(rem).padStart(2, "0")}s`;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// Theme toggle (white/light primary background by default)
const themeBtn = document.getElementById("theme-toggle");
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("digirec_theme_v2", theme);
  if (themeBtn) themeBtn.textContent = theme === "dark" ? "Light Mode" : "Dark Mode";
}
applyTheme(localStorage.getItem("digirec_theme_v2") || "light");
themeBtn?.addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme");
  applyTheme(cur === "dark" ? "light" : "dark");
});

// Tabs
const tabButtons = document.querySelectorAll(".tab-btn");
const tabPanels = document.querySelectorAll(".tab-panel");
function activateTab(tabName) {
  tabButtons.forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
  tabPanels.forEach((p) => p.classList.toggle("hidden", p.id !== `tab-${tabName}`));
  if (tabName === "heatmap") refreshHeatmapCurrentView();
  if (tabName === "files") loadFiles();
  if (tabName === "devices") loadDevices();
  if (tabName === "params") loadConfig();
}
tabButtons.forEach((btn) => btn.addEventListener("click", () => activateTab(btn.dataset.tab)));

// Global toast / banner
const actionBanner = document.getElementById("action-banner");
function showBanner(msg, kind = "ok") {
  if (!actionBanner) return;
  actionBanner.textContent = msg;
  actionBanner.className = `banner ${kind}`;
  actionBanner.classList.remove("hidden");
  setTimeout(() => actionBanner.classList.add("hidden"), 6000);
}

// Confirmation modal
const modal = document.getElementById("confirm-modal");
const modalTitle = document.getElementById("modal-title");
const modalBody = document.getElementById("modal-body");
const modalConfirm = document.getElementById("modal-confirm");
const modalCancel = document.getElementById("modal-cancel");
let pendingModalCb = null;

function askConfirm(title, body, onConfirm) {
  modalTitle.textContent = title;
  modalBody.textContent = body;
  pendingModalCb = onConfirm;
  modal.classList.remove("hidden");
}
modalCancel?.addEventListener("click", () => {
  modal.classList.add("hidden");
  pendingModalCb = null;
});
modalConfirm?.addEventListener("click", async () => {
  const cb = pendingModalCb;
  modal.classList.add("hidden");
  pendingModalCb = null;
  if (cb) await cb();
});

// Status & SSE updates
function renderStatus(data) {
  const rec = data.recorder || {};
  const sys = data.system || {};
  const plat = data.platform || {};

  const pill = document.getElementById("rec-state-pill");
  const pillText = document.getElementById("rec-state-text");
  const st = rec.state || "offline";
  pillText.textContent = st.replace(/_/g, " ");
  if (st === "recording") pill.className = "pill ok";
  else if (st === "waiting_for_device" || st === "paused" || st === "retrying") pill.className = "pill warn";
  else pill.className = "pill err";

  const errBanner = document.getElementById("error-banner");
  const sigUnavailable = rec.audio_input_state === "unavailable";
  if (rec.last_error || rec.heartbeat_stale || !sys.storage_writable || sigUnavailable) {
    const msgs = [];
    if (sigUnavailable) msgs.push(rec.audio_input_reason || "No audio coming from device (mic muted or battery dead).");
    if (rec.last_error) msgs.push(rec.last_error);
    if (rec.heartbeat_stale && st !== "stopped") msgs.push("Recorder heartbeat is stale.");
    if (!sys.storage_writable) msgs.push(`Storage directory not writable: ${sys.storage_dir}`);
    errBanner.textContent = msgs.join(" | ");
    errBanner.classList.remove("hidden");
  } else {
    errBanner.classList.add("hidden");
  }

  document.getElementById("stat-chunk-file").textContent = rec.current_file
    ? rec.current_file.split("/").pop()
    : "Idle";
  const elapsed = rec.chunk_elapsed_secs || 0;
  const maxS = rec.chunk_max_secs || 1800;
  document.getElementById("stat-chunk-time").textContent = `${fmtDuration(elapsed)} / ${fmtDuration(maxS)} (${fmtBytes(rec.bytes_written)})`;
  document.getElementById("chunk-progress").style.width = `${Math.min(100, (elapsed / Math.max(1, maxS)) * 100)}%`;

  document.getElementById("stat-device").textContent = rec.device_name || rec.device_id || "None";
  document.getElementById("stat-backend").textContent = `${rec.backend || plat.active_audio_stack || "--"} • ${rec.sample_rate || "--"} Hz ${rec.audio_format || ""}`;

  const sigPill = document.getElementById("stat-signal-pill");
  if (sigPill) {
    const inState = rec.audio_input_state || "idle";
    if (inState === "unavailable") {
      sigPill.className = "pill err";
      sigPill.textContent = `Signal: Unavailable (${Math.round(rec.current_unavailable_secs || 0)}s)`;
    } else if (inState === "silent") {
      sigPill.className = "pill warn";
      sigPill.textContent = `Signal: Silence (${Math.round(rec.current_silence_secs || 0)}s • ${Number(rec.audio_level_db ?? -96).toFixed(0)} dBFS)`;
    } else if (inState === "active" && st === "recording") {
      sigPill.className = "pill ok";
      sigPill.textContent = `Signal: Active (${Number(rec.audio_level_db ?? -96).toFixed(0)} dBFS)`;
    } else {
      sigPill.className = "pill";
      sigPill.textContent = "Signal: Idle";
    }
  }

  const pctAvail = Math.max(0, 100 - Number(sys.disk_used_percent || 0)).toFixed(1);
  document.getElementById("stat-disk").textContent = `${fmtBytes(sys.disk_free_bytes)} free (${pctAvail}% avail)`;
  document.getElementById("stat-hours").textContent = `Est. ~${sys.estimated_remaining_hours ?? "--"} h remaining`;

  const tempStr = sys.cpu_temp_c !== null && sys.cpu_temp_c !== undefined ? ` • ${sys.cpu_temp_c}°C` : "";
  document.getElementById("stat-host").textContent = `${plat.os_id || "linux"} (${plat.arch || ""})${tempStr}`;
  document.getElementById("stat-hb").textContent = `RAM avail: ${sys.mem_available_mb ?? "--"}/${sys.mem_total_mb ?? "--"} MB • Load: ${sys.load_1m ?? "--"}`;

  if (typeof rec.rms_norm === "number") {
    updateVuUi(rec.rms_norm, rec.audio_level_db);
  }
}

function updateVuUi(rmsNorm, dbFs) {
  const pct = Math.min(100, Math.max(0, Math.round(Math.sqrt(Math.max(0, rmsNorm)) * 100)));
  const fill = document.getElementById("vu-bar-fill");
  const label = document.getElementById("vu-db-label");
  if (fill) fill.style.width = `${pct}%`;
  if (label) label.textContent = `${Number(dbFs ?? -96).toFixed(1)} dBFS`;
}

let statusSource = null;
function startStatusStream() {
  apiFetch("/api/status").then(renderStatus).catch(() => {});
  if (typeof EventSource !== "undefined") {
    if (statusSource) statusSource.close();
    statusSource = new EventSource("/api/status/stream");
    statusSource.onmessage = (evt) => {
      try {
        renderStatus(JSON.parse(evt.data));
      } catch (_) {}
    };
    statusSource.onerror = () => {
      setTimeout(() => startStatusStream(), 4000);
    };
  }
}

// =========================================================================
// GitHub-Style Monthwise & 24-Hour Recording Activity Heatmap
// =========================================================================
const hmState = {
  mode: "year", // "year" | "month"
  year: new Date().getFullYear(),
  month: new Date().getMonth() + 1,
  selectedDate: null,
  selectedHour: null,
  dayCache: null,
};

function playRecordingByRelPath(relPath, filename) {
  const encoded = encodeURIComponent(relPath).replace(/%2F/g, "/");
  audioEl.src = `/api/files/stream/${encoded}`;
  playerTitle.textContent = filename || relPath;
  playerBar.classList.remove("hidden");
  audioEl.play().catch(() => {});
}

function refreshHeatmapCurrentView() {
  if (hmState.mode === "month") {
    loadMonthHeatmap(hmState.year, hmState.month, hmState.selectedDate, hmState.selectedHour);
  } else {
    loadYearHeatmap(hmState.year);
  }
}

async function loadYearHeatmap(year) {
  hmState.mode = "year";
  document.getElementById("hm-year-view").classList.remove("hidden");
  document.getElementById("hm-month-view").classList.add("hidden");
  document.getElementById("hm-heading").textContent = `Recording Activity (${year})`;
  document.getElementById("hm-subtitle").textContent =
    "Click any month to inspect 24-hour recording availability by day and hour.";

  try {
    const data = await apiFetch(`/api/heatmap/year?year=${encodeURIComponent(year)}`);
    hmState.year = data.year;
    renderYearHeatmap(data);
  } catch (err) {
    showBanner(`Failed to load activity heatmap: ${err.message}`, "err");
  }
}

function renderYearHeatmap(data) {
  const silWin = data.silence_min_duration_secs || 60;
  const silLbl = document.getElementById("hm-legend-silence-lbl");
  if (silLbl) silLbl.textContent = `Silence (≥${silWin}s)`;

  const sel = document.getElementById("hm-year-select");
  const years = data.available_years && data.available_years.length ? data.available_years : [data.year];
  sel.innerHTML = years
    .map((y) => `<option value="${y}" ${y === data.year ? "selected" : ""}>${y}</option>`)
    .join("");

  document.getElementById("hm-year-summary").innerHTML = `
    <span class="pill ok">${data.total_hours.toFixed(2)} h recorded</span>
    <span class="pill">${data.active_days} active day(s)</span>
    <span class="pill">${data.total_chunks} chunk(s)</span>
  `;

  const grid = document.getElementById("hm-months-grid");
  grid.innerHTML = (data.months || [])
    .map((m) => {
      const blanks = Array.from({ length: m.first_weekday_sunday0 || 0 })
        .map(() => `<span class="hm-day-empty" aria-hidden="true"></span>`)
        .join("");
      const cells = (m.days || [])
        .map((d) => {
          const silCls = d.all_silence ? "hm-all-silence hm-has-silence" : (d.has_silence ? "hm-has-silence" : "");
          const unavailCls = d.has_unavailable ? "hm-has-unavailable" : "";
          const silNote = d.has_silence ? ` • Silence: ${d.silence_minutes.toFixed(1)}m` : "";
          const unavailNote = d.has_unavailable ? ` • ⚠ Signal unavailable: ${(d.no_audio_seconds / 60).toFixed(1)}m` : "";
          const tip = `${d.date}: ${d.minutes.toFixed(1)} min (${d.chunks} chunk${d.chunks === 1 ? "" : "s"})${silNote}${unavailNote}`;
          const badge = d.has_unavailable ? `<span class="hm-unavail-badge">!</span>` : "";
          return `<button type="button" class="hm-day-btn hm-lvl-${d.level} ${silCls} ${unavailCls}" data-month="${m.month}" data-date="${d.date}" title="${escapeHtml(tip)}" aria-label="${escapeHtml(tip)}">${badge}</button>`;
        })
        .join("");

      return `
        <article class="hm-month-card">
          <div class="hm-month-head" data-open-month="${m.month}" role="button" tabindex="0" title="Open ${escapeHtml(m.name)} ${data.year} 24-hour view">
            <div>
              <div class="hm-month-title">${escapeHtml(m.name)}</div>
              <div class="hm-month-meta">${m.total_hours.toFixed(2)}h &bull; ${m.active_days}d</div>
            </div>
            <span class="pill hm-files-pill">${m.total_chunks} files</span>
          </div>
          <div class="hm-cal-wrap">
            <div class="hm-dow-col" aria-hidden="true">
              <span>S</span><span></span><span>T</span><span></span><span>T</span><span></span><span>S</span>
            </div>
            <div class="hm-week-grid">
              ${blanks}${cells}
            </div>
          </div>
        </article>
      `;
    })
    .join("");

  grid.querySelectorAll("[data-open-month]").forEach((el) => {
    const open = () => loadMonthHeatmap(data.year, Number(el.dataset.openMonth), null, null);
    el.addEventListener("click", open);
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        open();
      }
    });
  });

  grid.querySelectorAll("button[data-date]").forEach((btn) => {
    btn.addEventListener("click", () => {
      loadMonthHeatmap(data.year, Number(btn.dataset.month), btn.dataset.date, null);
    });
  });
}

async function loadMonthHeatmap(year, month, focusDate = null, focusHour = null) {
  hmState.mode = "month";
  hmState.year = year;
  hmState.month = month;
  hmState.selectedDate = focusDate;
  hmState.selectedHour = focusHour;

  document.getElementById("hm-year-view").classList.add("hidden");
  document.getElementById("hm-month-view").classList.remove("hidden");

  try {
    const data = await apiFetch(`/api/heatmap/month?year=${year}&month=${month}`);
    renderMonthHeatmap(data);
    // Pick explicit focusDate or first active day in that month (or 1st of month)
    const active = (data.days || []).find((d) => d.total_seconds > 0);
    const autoDate = focusDate || (active ? active.date : data.days?.[0]?.date || null);
    if (autoDate) {
      await loadDayDetail(autoDate, focusHour);
    } else {
      document.getElementById("hm-day-detail").classList.add("hidden");
    }
  } catch (err) {
    showBanner(`Failed to load month heatmap: ${err.message}`, "err");
  }
}

function renderMonthHeatmap(data) {
  document.getElementById("hm-heading").textContent = `${data.month_name} ${data.year} — 24-Hour Availability`;
  document.getElementById("hm-subtitle").textContent =
    "Rows show days of the month; columns show hours (00–23). Click any day or hour cell to inspect recordings.";
  document.getElementById("hm-month-title").textContent = `${data.month_name} ${data.year}`;

  document.getElementById("hm-month-summary").innerHTML = `
    <span class="pill ok">${data.total_hours.toFixed(2)} h recorded</span>
    <span class="pill">${data.active_days} / ${data.days_in_month} active days</span>
    <span class="pill">${data.total_chunks} chunk(s)</span>
  `;

  const hoursHdr = Array.from({ length: 24 }, (_, h) => `<div>${String(h).padStart(2, "0")}</div>`).join("");
  const rowsHtml = (data.days || [])
    .map((dayObj) => {
      const isSelRow = hmState.selectedDate === dayObj.date ? "selected" : "";
      const hourCells = (dayObj.hours || [])
        .map((hr) => {
          const isSelHr =
            hmState.selectedDate === dayObj.date && hmState.selectedHour === hr.hour ? "selected-hour" : "";
          const silCls = hr.all_silence ? "hm-all-silence hm-has-silence" : (hr.has_silence ? "hm-has-silence" : "");
          const unavailCls = hr.has_unavailable ? "hm-has-unavailable" : "";
          const silNote = hr.has_silence ? ` • Silence: ${hr.silence_minutes.toFixed(1)}m` : "";
          const unavailNote = hr.has_unavailable ? ` • ⚠ Unavailable: ${(hr.no_audio_seconds / 60).toFixed(1)}m` : "";
          const tip = `${dayObj.date} ${String(hr.hour).padStart(2, "0")}:00–${String((hr.hour + 1) % 24).padStart(2, "0")}:00 • ${hr.minutes.toFixed(1)} min (${hr.chunks} chunk${hr.chunks === 1 ? "" : "s"})${silNote}${unavailNote}`;
          const badge = hr.has_unavailable ? `<span class="hm-unavail-badge">!</span>` : "";
          return `<button type="button" class="hm-hour-cell hm-lvl-${hr.level} ${silCls} ${unavailCls} ${isSelHr}" data-day="${dayObj.date}" data-hour="${hr.hour}" title="${escapeHtml(tip)}" aria-label="${escapeHtml(tip)}">${badge}</button>`;
        })
        .join("");
      const dayLabel = `${String(dayObj.day).padStart(2, "0")} ${dayObj.weekday}`;
      const totStr = dayObj.total_seconds > 0 ? `${(dayObj.total_seconds / 60).toFixed(0)}m` : "--";
      return `
        <div class="hm-matrix-row ${isSelRow}" data-matrix-row="${dayObj.date}">
          <button type="button" class="hm-row-day-btn" data-select-day="${dayObj.date}">${escapeHtml(dayLabel)}</button>
          ${hourCells}
          <div class="hm-row-total">${totStr}</div>
        </div>
      `;
    })
    .join("");

  const matrix = document.getElementById("hm-matrix");
  matrix.innerHTML = `
    <div class="hm-matrix-row hm-matrix-head">
      <div style="text-align:left;padding-left:6px">Day</div>
      ${hoursHdr}
      <div style="text-align:right;padding-right:4px">Total</div>
    </div>
    ${rowsHtml}
  `;

  matrix.querySelectorAll("[data-select-day]").forEach((btn) => {
    btn.addEventListener("click", () => loadDayDetail(btn.dataset.selectDay, null));
  });
  matrix.querySelectorAll("button[data-day][data-hour]").forEach((btn) => {
    btn.addEventListener("click", () => loadDayDetail(btn.dataset.day, Number(btn.dataset.hour)));
  });
}

async function loadDayDetail(dateStr, selectedHour = null) {
  hmState.selectedDate = dateStr;
  hmState.selectedHour = selectedHour;

  // Highlight selected row & cell in matrix without refetching month
  document.querySelectorAll("[data-matrix-row]").forEach((row) => {
    row.classList.toggle("selected", row.dataset.matrixRow === dateStr);
  });
  document.querySelectorAll(".hm-hour-cell").forEach((cell) => {
    cell.classList.toggle(
      "selected-hour",
      selectedHour !== null && cell.dataset.day === dateStr && Number(cell.dataset.hour) === selectedHour
    );
  });

  try {
    const data = await apiFetch(`/api/heatmap/day?date=${encodeURIComponent(dateStr)}`);
    hmState.dayCache = data;
    renderDayDetail(data, selectedHour);
  } catch (err) {
    showBanner(`Failed to load day breakdown: ${err.message}`, "err");
  }
}

function renderDayDetail(data, selectedHour = null) {
  const box = document.getElementById("hm-day-detail");
  box.classList.remove("hidden");

  document.getElementById("hm-day-title").textContent = `${data.date} (${data.weekday}) — 24-Hour Recording Timeline`;
  document.getElementById("hm-day-meta").textContent =
    `${data.total_hours.toFixed(2)} h (${fmtDuration(data.total_seconds)}) across ${data.total_chunks} recording(s)`;

  const barsEl = document.getElementById("hm-day-bars");
  barsEl.innerHTML = (data.hours || [])
    .map((h) => {
      const pct = Math.min(100, Math.round((h.minutes / 60.0) * 100));
      const activeCls = selectedHour === h.hour ? "active" : "";
      const silNote = h.has_silence ? ` • Silence ${h.silence_minutes.toFixed(1)}m` : "";
      const unavailNote = h.has_unavailable ? ` • ⚠ Signal unavailable` : "";
      const tip = `${h.label}: ${h.minutes.toFixed(1)} min (${h.files.length} file${h.files.length === 1 ? "" : "s"})${silNote}${unavailNote}`;
      const silDot = h.has_silence ? `<span title="Contains silence" style="color:var(--ok);font-weight:900;font-size:11px;line-height:1">&bull;</span>` : `<span style="font-size:11px;line-height:1;visibility:hidden">&bull;</span>`;
      const unavailMark = h.has_unavailable ? `<span title="Signal unavailable" style="color:var(--err);font-weight:900;font-size:10px;line-height:1">!</span>` : "";
      const fillCls = h.all_silence ? "hm-all-silence" : `hm-lvl-${h.level}`;
      return `
        <div class="hm-bar-col ${activeCls}" data-bar-hour="${h.hour}" role="button" tabindex="0" title="${escapeHtml(tip)}">
          <div style="display:flex;gap:2px;align-items:center">${silDot}${unavailMark}</div>
          <div class="hm-bar-track ${h.has_unavailable ? "hm-has-unavailable" : ""}">
            <div class="hm-bar-fill ${fillCls}" style="height:${h.seconds > 0 ? Math.max(8, pct) : 0}%"></div>
          </div>
          <span class="hm-bar-lbl">${String(h.hour).padStart(2, "0")}</span>
        </div>
      `;
    })
    .join("");

  barsEl.querySelectorAll("[data-bar-hour]").forEach((col) => {
    const pick = () => {
      const hr = Number(col.dataset.barHour);
      hmState.selectedHour = hmState.selectedHour === hr ? null : hr;
      renderDayDetail(data, hmState.selectedHour);
      document.querySelectorAll(".hm-hour-cell").forEach((cell) => {
        cell.classList.toggle(
          "selected-hour",
          hmState.selectedHour !== null &&
            cell.dataset.day === data.date &&
            Number(cell.dataset.hour) === hmState.selectedHour
        );
      });
    };
    col.addEventListener("click", pick);
    col.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        pick();
      }
    });
  });

  // Render matching files for selected hour (or all active hours of that day)
  const filesEl = document.getElementById("hm-day-files");
  const targetHours =
    selectedHour !== null
      ? (data.hours || []).filter((h) => h.hour === selectedHour)
      : (data.hours || []).filter((h) => h.files && h.files.length > 0);

  if (targetHours.length === 0) {
    filesEl.innerHTML =
      selectedHour !== null
        ? `<p class="muted" style="margin:6px 0 0">No recordings available during ${String(selectedHour).padStart(2, "0")}:00–${String((selectedHour + 1) % 24).padStart(2, "0")}:00.</p>`
        : `<p class="muted" style="margin:6px 0 0">No recordings available on ${escapeHtml(data.date)}.</p>`;
    return;
  }

  const seenRows = targetHours.flatMap((h) =>
    h.files.map((f) => ({ hourLabel: h.label, ...f }))
  );

  filesEl.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>Hour Slot</th><th>Recording</th><th>Window</th><th>In Hour</th><th>Actions</th></tr>
        </thead>
        <tbody>
          ${seenRows
            .map(
              (r) => `
            <tr>
              <td class="mono">${escapeHtml(r.hourLabel)}</td>
              <td>
                <span class="mono">${escapeHtml(r.filename)}</span>
                <span class="pill">${escapeHtml(r.format.toUpperCase())}</span>
                ${r.has_silence ? `<span class="pill warn" title="Contains silence window">• Silence ${fmtDuration(r.silence_total_secs)}</span>` : ""}
                ${r.has_unavailable ? `<span class="pill err" title="No audio signal detected">! Unavailable ${fmtDuration(r.no_audio_total_secs)}</span>` : ""}
              </td>
              <td class="mono">${escapeHtml(r.start_time)} &ndash; ${escapeHtml(r.end_time)}</td>
              <td>${fmtDuration(r.overlap_secs)}</td>
              <td>
                <div style="display:flex;gap:6px">
                  <button class="btn sm primary" data-hm-play="${escapeHtml(r.rel_path)}" data-hm-name="${escapeHtml(r.filename)}">Play</button>
                  <a class="btn sm" href="/api/files/download/${encodeURIComponent(r.rel_path).replace(/%2F/g, "/")}">Download</a>
                </div>
              </td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>
  `;

  filesEl.querySelectorAll("button[data-hm-play]").forEach((b) => {
    b.addEventListener("click", () => playRecordingByRelPath(b.dataset.hmPlay, b.dataset.hmName));
  });
}

document.getElementById("hm-year-prev")?.addEventListener("click", () => loadYearHeatmap(hmState.year - 1));
document.getElementById("hm-year-next")?.addEventListener("click", () => loadYearHeatmap(hmState.year + 1));
document.getElementById("hm-year-select")?.addEventListener("change", (e) => loadYearHeatmap(Number(e.target.value)));
document.getElementById("hm-refresh-btn")?.addEventListener("click", () => refreshHeatmapCurrentView());
document.getElementById("hm-analyze-btn")?.addEventListener("click", async (e) => {
  const btn = e.target;
  btn.disabled = true;
  btn.textContent = "Scanning...";
  try {
    const res = await apiFetch("/api/heatmap/analyze", { method: "POST" });
    showBanner(`Scanned ${res.analyzed_files} file(s): ${res.files_with_silence} with silence, ${res.files_with_unavailable} with dead signal.`, "ok");
    refreshHeatmapCurrentView();
  } catch (err) {
    showBanner(`Scan failed: ${err.message}`, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Scan Silence";
  }
});
document.getElementById("hm-back-year")?.addEventListener("click", () => loadYearHeatmap(hmState.year));
document.getElementById("hm-month-prev")?.addEventListener("click", () => {
  const m = hmState.month === 1 ? 12 : hmState.month - 1;
  const y = hmState.month === 1 ? hmState.year - 1 : hmState.year;
  loadMonthHeatmap(y, m, null, null);
});
document.getElementById("hm-month-next")?.addEventListener("click", () => {
  const m = hmState.month === 12 ? 1 : hmState.month + 1;
  const y = hmState.month === 12 ? hmState.year + 1 : hmState.year;
  loadMonthHeatmap(y, m, null, null);
});
document.getElementById("hm-open-recordings-btn")?.addEventListener("click", () => {
  if (!hmState.selectedDate) return;
  document.getElementById("filter-from").value = hmState.selectedDate;
  document.getElementById("filter-to").value = hmState.selectedDate;
  activateTab("files");
});

// =========================================================================
// Live Audio Stream (WebSocket PCM -> Web Audio API, zero recording impact)
// =========================================================================
let liveWs = null;
let audioCtx = null;
let gainNode = null;
let nextPlayTime = 0;
let liveSampleRate = 48000;
let liveChannels = 1;
let liveBitDepth = 16;
let livePlaying = false;
let liveMuted = false;

const liveToggleBtn = document.getElementById("live-toggle-btn");
const liveMuteBtn = document.getElementById("live-mute-btn");
const liveGainInput = document.getElementById("live-gain");
const liveConnBadge = document.getElementById("live-conn-badge");
const liveCodecInfo = document.getElementById("live-codec-info");

function setLiveStateBadge(text, cls) {
  if (!liveConnBadge) return;
  liveConnBadge.textContent = text;
  liveConnBadge.className = `pill ${cls}`;
}

function schedulePcmBytes(arrayBuf) {
  if (!livePlaying || !audioCtx || liveMuted) return;
  let floatData;
  if (liveBitDepth === 16) {
    const view = new Int16Array(arrayBuf);
    floatData = new Float32Array(view.length);
    for (let i = 0; i < view.length; i += 1) floatData[i] = view[i] / 32768.0;
  } else if (liveBitDepth === 32) {
    const view = new Int32Array(arrayBuf);
    floatData = new Float32Array(view.length);
    for (let i = 0; i < view.length; i += 1) floatData[i] = view[i] / 2147483648.0;
  } else {
    const bytes = new Uint8Array(arrayBuf);
    const n = Math.floor(bytes.length / 3);
    floatData = new Float32Array(n);
    for (let i = 0; i < n; i += 1) {
      let v = bytes[i * 3] | (bytes[i * 3 + 1] << 8) | (bytes[i * 3 + 2] << 16);
      if (v & 0x800000) v |= ~0xffffff;
      floatData[i] = v / 8388608.0;
    }
  }
  const frames = Math.floor(floatData.length / liveChannels);
  if (frames <= 0) return;

  const audioBuf = audioCtx.createBuffer(liveChannels, frames, liveSampleRate);
  for (let ch = 0; ch < liveChannels; ch += 1) {
    const channelData = audioBuf.getChannelData(ch);
    for (let f = 0; f < frames; f += 1) {
      channelData[f] = floatData[f * liveChannels + ch];
    }
  }
  const src = audioCtx.createBufferSource();
  src.buffer = audioBuf;
  src.connect(gainNode);

  const now = audioCtx.currentTime;
  if (nextPlayTime < now || nextPlayTime > now + 0.6) {
    nextPlayTime = now + 0.08;
  }
  src.start(nextPlayTime);
  nextPlayTime += audioBuf.duration;
}

function connectLiveWs() {
  if (liveWs) {
    liveWs.close();
    liveWs = null;
  }
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  setLiveStateBadge("Connecting...", "warn");
  liveWs = new WebSocket(`${proto}://${window.location.host}/ws/live`);
  liveWs.binaryType = "arraybuffer";

  liveWs.onopen = () => setLiveStateBadge("Connected", "ok");
  liveWs.onmessage = (evt) => {
    if (typeof evt.data === "string") {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "format") {
          liveSampleRate = msg.sample_rate || 48000;
          liveChannels = msg.channels || 1;
          liveBitDepth = msg.bit_depth || 16;
          if (liveCodecInfo) {
            liveCodecInfo.textContent = `PCM ${liveSampleRate} Hz • ${liveBitDepth}-bit • ${liveChannels}ch`;
          }
          setLiveStateBadge("Streaming", "ok");
        } else if (msg.type === "vu") {
          updateVuUi(msg.rms, msg.db);
        } else if (msg.type === "status") {
          setLiveStateBadge(msg.state === "idle" ? "Recorder Idle" : "Reconnecting...", "warn");
        }
      } catch (_) {}
      return;
    }
    schedulePcmBytes(evt.data);
  };
  liveWs.onclose = () => {
    if (livePlaying) {
      setLiveStateBadge("Reconnecting...", "warn");
      setTimeout(() => {
        if (livePlaying) connectLiveWs();
      }, 2000);
    } else {
      setLiveStateBadge("Disconnected", "err");
    }
  };
  liveWs.onerror = () => setLiveStateBadge("Stream Error", "err");
}

liveToggleBtn?.addEventListener("click", async () => {
  if (!livePlaying) {
    if (!audioCtx) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      audioCtx = new Ctx();
      gainNode = audioCtx.createGain();
      gainNode.gain.value = Number(liveGainInput?.value || 1);
      gainNode.connect(audioCtx.destination);
    }
    if (audioCtx.state === "suspended") await audioCtx.resume();
    livePlaying = true;
    liveToggleBtn.textContent = "Stop Live Listen";
    connectLiveWs();
  } else {
    livePlaying = false;
    liveToggleBtn.textContent = "Start Live Listen";
    if (liveWs) liveWs.close();
    setLiveStateBadge("Stopped", "warn");
  }
});

liveMuteBtn?.addEventListener("click", () => {
  liveMuted = !liveMuted;
  liveMuteBtn.textContent = liveMuted ? "Unmute" : "Mute";
  if (gainNode) gainNode.gain.value = liveMuted ? 0 : Number(liveGainInput?.value || 1);
});

liveGainInput?.addEventListener("input", () => {
  if (gainNode && !liveMuted) gainNode.gain.value = Number(liveGainInput.value);
});

// =========================================================================
// File Browser & Range-Supported Media Player
// =========================================================================
let currentSubdir = "";
let currentPage = 1;
const playerBar = document.getElementById("player-bar");
const audioEl = document.getElementById("media-audio");
const playerTitle = document.getElementById("player-title");

async function loadFiles(page = currentPage) {
  currentPage = page;
  const q = document.getElementById("filter-q").value.trim();
  const fmt = document.getElementById("filter-fmt").value;
  const integrity = document.getElementById("filter-integrity").value;
  const dateFrom = document.getElementById("filter-from").value;
  const dateTo = document.getElementById("filter-to").value;
  const sort = document.getElementById("filter-sort").value;

  const params = new URLSearchParams({
    subdir: currentSubdir,
    q,
    fmt,
    integrity,
    date_from: dateFrom,
    date_to: dateTo,
    sort,
    page: String(page),
  });
  if (configuredPageSize) {
    params.set("page_size", String(configuredPageSize));
  }

  try {
    const data = await apiFetch(`/api/files?${params.toString()}`);
    renderFiles(data);
  } catch (err) {
    showBanner(`Failed to load recordings: ${err.message}`, "err");
  }
}

function renderFiles(data) {
  const dirBar = document.getElementById("dir-breadcrumbs");
  let crumbs = `<button class="btn sm" data-subdir="">Root (${escapeHtml(data.storage_dir)})</button>`;
  if (data.subdir) {
    crumbs += ` / <span class="mono">${escapeHtml(data.subdir)}</span>`;
  }
  (data.subdirectories || []).forEach((sd) => {
    crumbs += ` <button class="btn sm" data-subdir="${escapeHtml(sd)}">📁 ${escapeHtml(sd)}</button>`;
  });
  dirBar.innerHTML = crumbs;
  dirBar.querySelectorAll("button[data-subdir]").forEach((btn) => {
    btn.addEventListener("click", () => {
      currentSubdir = btn.dataset.subdir;
      loadFiles(1);
    });
  });

  const tbody = document.getElementById("files-tbody");
  if (!data.items || data.items.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="muted">No recordings found matching filters.</td></tr>`;
    document.getElementById("files-pagination").textContent = "0 items";
    return;
  }

  tbody.innerHTML = data.items
    .map((f) => {
      const badgeCls =
        f.integrity === "valid" || f.integrity === "repaired" || f.is_active
          ? "ok"
          : f.integrity === "corrupt_header"
            ? "err"
            : "warn";
      const repairBtn = f.repairable && !f.is_active
        ? `<button class="btn sm primary" data-repair="${escapeHtml(f.rel_path)}">Repair Header</button>`
        : "";
      const activeTag = f.is_active ? `<span class="pill ok">LIVE</span>` : "";
      return `
        <tr>
          <td>
            <div class="mono">${escapeHtml(f.filename)} ${activeTag}</div>
            <div class="muted" style="font-size:0.8em">${escapeHtml(f.started_at || f.mtime || "")} ${f.device_name ? "• " + escapeHtml(f.device_name) : ""}</div>
          </td>
          <td>${fmtDuration(f.duration_secs)}</td>
          <td>${fmtBytes(f.size_bytes)}</td>
          <td>${escapeHtml(f.format?.toUpperCase())} ${f.sample_rate ? `• ${f.sample_rate}Hz` : ""} ${f.channels ? `• ${f.channels}ch` : ""}</td>
          <td><span class="pill ${badgeCls}">${escapeHtml(f.integrity)}</span></td>
          <td>
            <div style="display:flex;gap:5px;flex-wrap:wrap">
              <button class="btn sm" data-play="${escapeHtml(f.rel_path)}" data-name="${escapeHtml(f.filename)}">Play</button>
              <a class="btn sm" href="/api/files/download/${encodeURIComponent(f.rel_path).replace(/%2F/g, "/")}">Download</a>
              ${repairBtn}
              ${!f.is_active ? `<button class="btn sm danger" data-del="${escapeHtml(f.rel_path)}" data-name="${escapeHtml(f.filename)}">Delete</button>` : ""}
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll("button[data-play]").forEach((b) =>
    b.addEventListener("click", () => playRecordingByRelPath(b.dataset.play, b.dataset.name))
  );

  tbody.querySelectorAll("button[data-repair]").forEach((b) =>
    b.addEventListener("click", async () => {
      const encoded = encodeURIComponent(b.dataset.repair).replace(/%2F/g, "/");
      try {
        const res = await apiFetch(`/api/files/repair/${encoded}`, { method: "POST" });
        showBanner(res.repair?.detail || "WAV header repaired.", "ok");
        loadFiles();
      } catch (err) {
        showBanner(`Repair failed: ${err.message}`, "err");
      }
    })
  );

  tbody.querySelectorAll("button[data-del]").forEach((b) =>
    b.addEventListener("click", () => {
      askConfirm(
        "Delete Recording",
        `Permanently delete "${b.dataset.name}"? This cannot be undone.`,
        async () => {
          const encoded = encodeURIComponent(b.dataset.del).replace(/%2F/g, "/");
          try {
            await apiFetch(`/api/files/${encoded}`, { method: "DELETE" });
            showBanner(`Deleted ${b.dataset.name}`, "ok");
            loadFiles();
          } catch (err) {
            showBanner(`Delete failed: ${err.message}`, "err");
          }
        }
      );
    })
  );

  const totalPages = Math.max(1, Math.ceil(data.total / data.page_size));
  document.getElementById("files-pagination").innerHTML = `
    <span class="muted">Page ${data.page} of ${totalPages} (${data.total} recordings)</span>
    <button class="btn sm" id="pg-prev" ${data.page <= 1 ? "disabled" : ""}>Prev</button>
    <button class="btn sm" id="pg-next" ${data.page >= totalPages ? "disabled" : ""}>Next</button>
  `;
  document.getElementById("pg-prev")?.addEventListener("click", () => loadFiles(data.page - 1));
  document.getElementById("pg-next")?.addEventListener("click", () => loadFiles(data.page + 1));
}

document.getElementById("filter-apply")?.addEventListener("click", () => loadFiles(1));
document.getElementById("filter-clear")?.addEventListener("click", () => {
  document.getElementById("filter-q").value = "";
  document.getElementById("filter-fmt").value = "";
  document.getElementById("filter-integrity").value = "";
  document.getElementById("filter-from").value = "";
  document.getElementById("filter-to").value = "";
  loadFiles(1);
});
document.getElementById("player-back-10")?.addEventListener("click", () => {
  audioEl.currentTime = Math.max(0, (audioEl.currentTime || 0) - 10);
});
document.getElementById("player-fwd-10")?.addEventListener("click", () => {
  audioEl.currentTime = (audioEl.currentTime || 0) + 10;
});
document.getElementById("player-speed")?.addEventListener("change", (e) => {
  audioEl.playbackRate = Number(e.target.value || 1);
});

// =========================================================================
// Audio Device Manager + Bluetooth Pairing
// =========================================================================
async function loadDevices() {
  try {
    const data = await apiFetch("/api/devices");
    renderDevices(data);
  } catch (err) {
    showBanner(`Device discovery error: ${err.message}`, "err");
  }
}

function renderDevices(data) {
  document.getElementById("dev-stack-badge").textContent = `Audio Stack: ${data.audio_stack}`;
  document.getElementById("dev-pref-display").textContent = data.preferred_device || "auto";
  document.getElementById("dev-fb-display").textContent = data.fallback_device || "none";
  const autoBtn = document.getElementById("btn-set-auto-device");
  if (autoBtn) {
    autoBtn.classList.toggle("primary", (data.preferred_device || "auto") === "auto");
  }

  const list = document.getElementById("devices-tbody");
  list.innerHTML = (data.devices || [])
    .map((d) => {
      const isPref = d.id === data.preferred_device;
      const isFb = d.id === data.fallback_device;
      return `
        <tr>
          <td>
            <strong>${escapeHtml(d.name)}</strong>
            ${isPref ? '<span class="pill ok">Primary</span>' : ""}
            ${isFb ? '<span class="pill warn">Fallback</span>' : ""}
            <div class="mono muted">${escapeHtml(d.id)}</div>
            <div class="muted" style="font-size:0.8em">${escapeHtml(d.description)}</div>
          </td>
          <td>${escapeHtml(d.backend)}</td>
          <td><span class="pill ${d.online ? "ok" : "err"}">${d.online ? "Online" : "Offline"}</span></td>
          <td>
            <div style="display:flex;gap:5px;flex-wrap:wrap">
              <button class="btn sm primary" data-set-pref="${escapeHtml(d.id)}">Set Primary</button>
              <button class="btn sm" data-set-fb="${escapeHtml(d.id)}">Set Fallback</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  list.querySelectorAll("button[data-set-pref]").forEach((b) =>
    b.addEventListener("click", async () => {
      try {
        await apiFetch("/api/devices/preferred", {
          method: "POST",
          body: JSON.stringify({
            preferred_device: b.dataset.setPref,
            fallback_device: data.fallback_device,
          }),
        });
        showBanner(`Primary capture device set to ${b.dataset.setPref}`, "ok");
        loadDevices();
      } catch (err) {
        showBanner(err.message, "err");
      }
    })
  );

  list.querySelectorAll("button[data-set-fb]").forEach((b) =>
    b.addEventListener("click", async () => {
      try {
        await apiFetch("/api/devices/preferred", {
          method: "POST",
          body: JSON.stringify({
            preferred_device: data.preferred_device,
            fallback_device: b.dataset.setFb,
          }),
        });
        showBanner(`Fallback capture device set to ${b.dataset.setFb}`, "ok");
        loadDevices();
      } catch (err) {
        showBanner(err.message, "err");
      }
    })
  );

  renderBluetooth(data.bluetooth);
}

function renderBluetooth(bt) {
  const box = document.getElementById("bt-status-msg");
  const tbody = document.getElementById("bt-tbody");
  if (!bt || !bt.available) {
    box.textContent = bt?.message || "Bluetooth unavailable on this host.";
    box.className = "banner warn";
    tbody.innerHTML = "";
    return;
  }
  box.textContent = bt.message || "Bluetooth ready.";
  box.className = bt.ok ? "banner ok" : "banner warn";

  if (!bt.devices || bt.devices.length === 0) {
    tbody.innerHTML = `<tr><td colspan="3" class="muted">No Bluetooth devices discovered yet. Click Scan.</td></tr>`;
    return;
  }
  tbody.innerHTML = bt.devices
    .map(
      (dev) => `
      <tr>
        <td><strong>${escapeHtml(dev.name)}</strong><div class="mono muted">${escapeHtml(dev.mac)}</div></td>
        <td>
          ${dev.paired ? '<span class="pill ok">Paired</span>' : '<span class="pill">Unpaired</span>'}
          ${dev.connected ? '<span class="pill ok">Connected</span>' : ""}
        </td>
        <td>
          <div style="display:flex;gap:5px;flex-wrap:wrap">
            <button class="btn sm primary" data-bt-pair="${escapeHtml(dev.mac)}">Pair & Connect</button>
            ${dev.connected ? `<button class="btn sm" data-bt-disc="${escapeHtml(dev.mac)}">Disconnect</button>` : ""}
          </div>
        </td>
      </tr>`
    )
    .join("");

  tbody.querySelectorAll("button[data-bt-pair]").forEach((b) =>
    b.addEventListener("click", async () => {
      b.disabled = true;
      b.textContent = "Pairing...";
      try {
        const res = await apiFetch("/api/devices/bluetooth/pair", {
          method: "POST",
          body: JSON.stringify({ mac: b.dataset.btPair, set_as_preferred: false }),
        });
        showBanner(res.message, res.ok ? "ok" : "err");
        loadDevices();
      } catch (err) {
        showBanner(err.message, "err");
      }
    })
  );

  tbody.querySelectorAll("button[data-bt-disc]").forEach((b) =>
    b.addEventListener("click", async () => {
      try {
        const res = await apiFetch("/api/devices/bluetooth/disconnect", {
          method: "POST",
          body: JSON.stringify({ mac: b.dataset.btDisc }),
        });
        showBanner(res.message, res.ok ? "ok" : "err");
        loadDevices();
      } catch (err) {
        showBanner(err.message, "err");
      }
    })
  );
}

document.getElementById("btn-set-auto-device")?.addEventListener("click", async () => {
  try {
    await apiFetch("/api/devices/preferred", {
      method: "POST",
      body: JSON.stringify({ preferred_device: "auto" }),
    });
    showBanner("Primary capture device set to auto (any connected mic).", "ok");
    loadDevices();
  } catch (err) {
    showBanner(err.message, "err");
  }
});

document.getElementById("bt-scan-btn")?.addEventListener("click", async (e) => {
  const btn = e.target;
  btn.disabled = true;
  btn.textContent = configuredBtScanSecs ? `Scanning (${configuredBtScanSecs}s)...` : "Scanning...";
  try {
    const body = configuredBtScanSecs ? { duration_secs: configuredBtScanSecs } : {};
    const res = await apiFetch("/api/devices/bluetooth/scan", {
      method: "POST",
      body: JSON.stringify(body),
    });
    renderBluetooth(res);
    showBanner(res.message, res.ok ? "ok" : "warn");
  } catch (err) {
    showBanner(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Scan Bluetooth";
  }
});

document.getElementById("usb-register-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const label = document.getElementById("usb-label").value.trim();
  const vid_pid = document.getElementById("usb-vidpid").value.trim();
  const card_id = document.getElementById("usb-cardid").value.trim() || null;
  const set_as_preferred = document.getElementById("usb-set-pref").checked;
  try {
    const res = await apiFetch("/api/devices/register", {
      method: "POST",
      body: JSON.stringify({ label, vid_pid, card_id, set_as_preferred }),
    });
    showBanner(res.udev_message || "Device registered.", res.udev_applied ? "ok" : "warn");
    loadDevices();
  } catch (err) {
    showBanner(err.message, "err");
  }
});

// =========================================================================
// Parameters Editor
// =========================================================================
let formatInfoMap = {};
let configuredPageSize = null;
let configuredBtScanSecs = null;

function parseThresholdTriple(rawText, fallback) {
  const parts = String(rawText || "")
    .split(",")
    .map((s) => Number(s.trim()))
    .filter((n) => Number.isFinite(n));
  if (parts.length !== 3 || parts.some((n) => n < 1 || !Number.isInteger(n))) {
    throw new Error("Thresholds must be 3 positive integers separated by commas (e.g. 60, 240, 600)");
  }
  if (!(parts[0] < parts[1] && parts[1] < parts[2])) {
    throw new Error("Thresholds must be strictly increasing (low < medium < high)");
  }
  return parts.length === 3 ? parts : fallback;
}

function updateFormatNote() {
  const fmt = document.getElementById("cfg-format").value;
  const noteEl = document.getElementById("format-power-note");
  const info = formatInfoMap[fmt];
  if (info && noteEl) {
    noteEl.textContent = `${info.resilience.toUpperCase()} POWER-LOSS RESILIENCE: ${info.note}`;
    noteEl.className = info.resilience === "best" || info.resilience === "good" ? "banner ok" : "banner warn";
  }
}
document.getElementById("cfg-format")?.addEventListener("change", updateFormatNote);

async function loadConfig() {
  try {
    const data = await apiFetch("/api/config");
    const c = data.config;
    const r = c.recorder;
    const q = r.quality;
    const dash = c.dashboard || {};
    const hm = c.heatmap || {};
    const logCfg = c.logging || {};
    formatInfoMap = data.format_info || {};

    configuredPageSize = dash.default_page_size ?? null;
    configuredBtScanSecs = dash.bluetooth_scan_secs ?? null;

    document.getElementById("cfg-max-duration").value = r.max_duration_mins;
    document.getElementById("cfg-heartbeat").value = r.heartbeat_secs;
    document.getElementById("cfg-storage").value = r.storage_dir;
    document.getElementById("cfg-retention").value = r.retention_min_free_mb;
    document.getElementById("cfg-auto-record").checked = Boolean(r.auto_record_on_plugin);
    document.getElementById("cfg-auto-prune").checked = Boolean(r.auto_prune_oldest);
    document.getElementById("cfg-backend").value = r.backend_preference;
    document.getElementById("cfg-apply-mode").value = r.apply_mode;
    const act = r.activity || {};
    document.getElementById("cfg-silence-secs").value = act.silence_min_duration_secs ?? 60;
    document.getElementById("cfg-silence-db").value = act.silence_threshold_db ?? -48;
    document.getElementById("cfg-no-audio-secs").value = act.no_audio_timeout_secs ?? 15;
    document.getElementById("cfg-dead-db").value = act.dead_signal_threshold_db ?? -78;

    document.getElementById("cfg-sample-rate").value = String(q.sample_rate);
    document.getElementById("cfg-bit-depth").value = String(q.bit_depth);
    document.getElementById("cfg-bitrate").value = q.bitrate_kbps;
    document.getElementById("cfg-channels").value = String(q.channels);
    document.getElementById("cfg-format").value = q.audio_format;
    document.getElementById("cfg-live-bitrate").value = q.live_stream_bitrate_kbps;

    // Advanced parameters
    document.getElementById("cfg-filename-prefix").value = r.filename_prefix || "recording";
    document.getElementById("cfg-retention-max-age").value =
      r.retention_max_age_days ? String(r.retention_max_age_days) : "";
    document.getElementById("cfg-organize-date").checked = Boolean(r.organize_by_date_dir);
    document.getElementById("cfg-flac-level").value = q.flac_compression_level ?? 4;
    document.getElementById("cfg-alsa-plughw").value = r.alsa_use_plughw || "auto";
    document.getElementById("cfg-startup-delay").value = r.startup_delay_secs ?? 2.0;
    document.getElementById("cfg-device-poll").value = r.device_poll_secs ?? 2.0;
    document.getElementById("cfg-backoff-init").value = r.retry_backoff_initial_secs ?? 1.0;
    document.getElementById("cfg-backoff-max").value = r.retry_backoff_max_secs ?? 10.0;
    document.getElementById("cfg-live-frames").value = r.live_max_client_frames ?? 24;
    document.getElementById("cfg-dead-lsb").value = act.dead_peak_lsb_threshold ?? 4;
    document.getElementById("cfg-break-grace").value = act.break_grace_secs ?? 0.6;
    document.getElementById("cfg-hm-day-thresholds").value =
      (hm.day_level_thresholds_mins || [60, 240, 600]).join(", ");
    document.getElementById("cfg-hm-hour-thresholds").value =
      (hm.hour_level_thresholds_mins || [15, 30, 45]).join(", ");
    document.getElementById("cfg-hm-auto-analyze").checked = hm.auto_analyze_on_day_click !== false;
    document.getElementById("cfg-page-size").value = dash.default_page_size ?? 30;
    document.getElementById("cfg-bt-scan-secs").value = dash.bluetooth_scan_secs ?? 5;
    document.getElementById("cfg-sse-interval").value = dash.sse_interval_secs ?? 1.0;
    document.getElementById("cfg-platform-ttl").value = dash.platform_cache_ttl_secs ?? 30.0;
    document.getElementById("cfg-allow-delete").checked = dash.allow_delete !== false;
    document.getElementById("cfg-session-ttl").value = dash.session_ttl_hours ?? 168;
    document.getElementById("cfg-log-level").value = logCfg.level || "INFO";
    document.getElementById("cfg-log-json").checked = Boolean(logCfg.json_logs);

    document.getElementById("cfg-auth-enabled").checked = Boolean(dash.auth_enabled);
    document.getElementById("cfg-auth-mode").value = dash.auth_mode;
    document.getElementById("cfg-auth-user").value = dash.auth_username;
    document.getElementById("cfg-api-token").value = dash.api_token || "";
    updateFormatNote();
  } catch (err) {
    showBanner(`Failed to load settings: ${err.message}`, "err");
  }
}

async function saveParameters(applyNow) {
  const newPass = document.getElementById("cfg-auth-pass").value;
  let dayThresh;
  let hourThresh;
  try {
    dayThresh = parseThresholdTriple(document.getElementById("cfg-hm-day-thresholds").value, [60, 240, 600]);
    hourThresh = parseThresholdTriple(document.getElementById("cfg-hm-hour-thresholds").value, [15, 30, 45]);
  } catch (err) {
    showBanner(err.message, "err");
    return;
  }

  const maxAgeRaw = document.getElementById("cfg-retention-max-age").value.trim();
  const payload = {
    max_duration_mins: Number(document.getElementById("cfg-max-duration").value),
    heartbeat_secs: Number(document.getElementById("cfg-heartbeat").value),
    storage_dir: document.getElementById("cfg-storage").value.trim(),
    filename_prefix: document.getElementById("cfg-filename-prefix").value.trim() || "recording",
    organize_by_date_dir: document.getElementById("cfg-organize-date").checked,
    retention_min_free_mb: Number(document.getElementById("cfg-retention").value),
    retention_max_age_days: maxAgeRaw ? Number(maxAgeRaw) : null,
    clear_retention_max_age: !maxAgeRaw,
    auto_record_on_plugin: document.getElementById("cfg-auto-record").checked,
    auto_prune_oldest: document.getElementById("cfg-auto-prune").checked,
    backend_preference: document.getElementById("cfg-backend").value,
    alsa_use_plughw: document.getElementById("cfg-alsa-plughw").value,
    apply_mode: document.getElementById("cfg-apply-mode").value,
    startup_delay_secs: Number(document.getElementById("cfg-startup-delay").value),
    device_poll_secs: Number(document.getElementById("cfg-device-poll").value),
    retry_backoff_initial_secs: Number(document.getElementById("cfg-backoff-init").value),
    retry_backoff_max_secs: Number(document.getElementById("cfg-backoff-max").value),
    live_max_client_frames: Number(document.getElementById("cfg-live-frames").value),
    apply_now: applyNow,
    quality: {
      sample_rate: Number(document.getElementById("cfg-sample-rate").value),
      bit_depth: Number(document.getElementById("cfg-bit-depth").value),
      bitrate_kbps: Number(document.getElementById("cfg-bitrate").value),
      channels: Number(document.getElementById("cfg-channels").value),
      audio_format: document.getElementById("cfg-format").value,
      flac_compression_level: Number(document.getElementById("cfg-flac-level").value),
      live_stream_bitrate_kbps: Number(document.getElementById("cfg-live-bitrate").value),
    },
    activity: {
      silence_min_duration_secs: Number(document.getElementById("cfg-silence-secs").value),
      silence_threshold_db: Number(document.getElementById("cfg-silence-db").value),
      no_audio_timeout_secs: Number(document.getElementById("cfg-no-audio-secs").value),
      dead_signal_threshold_db: Number(document.getElementById("cfg-dead-db").value),
      dead_peak_lsb_threshold: Number(document.getElementById("cfg-dead-lsb").value),
      break_grace_secs: Number(document.getElementById("cfg-break-grace").value),
    },
    heatmap: {
      auto_analyze_on_day_click: document.getElementById("cfg-hm-auto-analyze").checked,
      day_level_thresholds_mins: dayThresh,
      hour_level_thresholds_mins: hourThresh,
    },
    logging: {
      level: document.getElementById("cfg-log-level").value,
      json_logs: document.getElementById("cfg-log-json").checked,
    },
    default_page_size: Number(document.getElementById("cfg-page-size").value),
    bluetooth_scan_secs: Number(document.getElementById("cfg-bt-scan-secs").value),
    sse_interval_secs: Number(document.getElementById("cfg-sse-interval").value),
    platform_cache_ttl_secs: Number(document.getElementById("cfg-platform-ttl").value),
    allow_delete: document.getElementById("cfg-allow-delete").checked,
    session_ttl_hours: Number(document.getElementById("cfg-session-ttl").value),
    auth_enabled: document.getElementById("cfg-auth-enabled").checked,
    auth_mode: document.getElementById("cfg-auth-mode").value,
    auth_username: document.getElementById("cfg-auth-user").value.trim(),
  };
  if (newPass) payload.new_password = newPass;

  try {
    const res = await apiFetch("/api/config", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    configuredPageSize = res.config?.dashboard?.default_page_size ?? configuredPageSize;
    configuredBtScanSecs = res.config?.dashboard?.bluetooth_scan_secs ?? configuredBtScanSecs;
    document.getElementById("cfg-auth-pass").value = "";
    showBanner(
      applyNow
        ? "Settings saved and active recording chunk restarted cleanly."
        : "Settings saved (applied on next chunk rollover).",
      "ok"
    );
    document.getElementById("cfg-api-token").value = res.config?.dashboard?.api_token || "";
  } catch (err) {
    showBanner(`Save failed: ${err.message}`, "err");
  }
}

document.getElementById("params-form")?.addEventListener("submit", (e) => {
  e.preventDefault();
  saveParameters(false);
});
document.getElementById("btn-save-restart-chunk")?.addEventListener("click", () => {
  askConfirm(
    "Apply & Restart Chunk Now",
    "This will finalize the current recording file and immediately start a new chunk with the updated settings.",
    () => saveParameters(true)
  );
});
document.getElementById("btn-rotate-token")?.addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/config", {
      method: "PUT",
      body: JSON.stringify({ rotate_api_token: true }),
    });
    document.getElementById("cfg-api-token").value = res.config?.dashboard?.api_token || "";
    showBanner("API token rotated.", "ok");
  } catch (err) {
    showBanner(err.message, "err");
  }
});
document.getElementById("btn-logout")?.addEventListener("click", async () => {
  await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  window.location.href = "/login";
});

// Boot
startStatusStream();
loadYearHeatmap(hmState.year);
