// digiRecStation progressive ES module UI — zero build step, low RAM footprint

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

// Theme toggle
const themeBtn = document.getElementById("theme-toggle");
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("digirec_theme", theme);
  if (themeBtn) themeBtn.textContent = theme === "light" ? "Dark Mode" : "Light Mode";
}
applyTheme(localStorage.getItem("digirec_theme") || "dark");
themeBtn?.addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme");
  applyTheme(cur === "light" ? "dark" : "light");
});

// Tabs
const tabButtons = document.querySelectorAll(".tab-btn");
const tabPanels = document.querySelectorAll(".tab-panel");
function activateTab(tabName) {
  tabButtons.forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
  tabPanels.forEach((p) => p.classList.toggle("hidden", p.id !== `tab-${tabName}`));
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
  if (rec.last_error || rec.heartbeat_stale || !sys.storage_writable) {
    const msgs = [];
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

  document.getElementById("stat-disk").textContent = `${fmtBytes(sys.disk_free_bytes)} free (${100 - (sys.disk_used_percent || 0)}% avail)`;
  document.getElementById("stat-hours").textContent = `Est. ~${sys.estimated_remaining_hours ?? "--"} h remaining`;

  const tempStr = sys.cpu_temp_c !== null && sys.cpu_temp_c !== undefined ? ` • ${sys.cpu_temp_c}°C` : "";
  document.getElementById("stat-host").textContent = `${plat.os_id || "linux"} (${plat.arch || ""})${tempStr}`;
  document.getElementById("stat-hb").textContent = `RAM avail: ${sys.mem_available_mb ?? "--"}/${sys.mem_total_mb ?? "--"} MB • Load: ${sys.load_1m ?? "--"}`;

  // Update VU meter even if live audio preview is muted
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
    // 24-bit packed LE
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
    page_size: "30",
  });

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
        f.integrity === "valid" || f.integrity === "repaired"
          ? "ok"
          : f.integrity === "corrupt_header"
            ? "err"
            : "warn";
      const repairBtn = f.repairable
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
    b.addEventListener("click", () => {
      const encoded = encodeURIComponent(b.dataset.play).replace(/%2F/g, "/");
      audioEl.src = `/api/files/stream/${encoded}`;
      playerTitle.textContent = b.dataset.name;
      playerBar.classList.remove("hidden");
      audioEl.play().catch(() => {});
    })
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
  document.getElementById("dev-pref-display").textContent = data.preferred_device || "none";
  document.getElementById("dev-fb-display").textContent = data.fallback_device || "none";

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

document.getElementById("bt-scan-btn")?.addEventListener("click", async (e) => {
  const btn = e.target;
  btn.disabled = true;
  btn.textContent = "Scanning (5s)...";
  try {
    const res = await apiFetch("/api/devices/bluetooth/scan", {
      method: "POST",
      body: JSON.stringify({ duration_secs: 5 }),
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
    formatInfoMap = data.format_info || {};

    document.getElementById("cfg-max-duration").value = r.max_duration_mins;
    document.getElementById("cfg-heartbeat").value = r.heartbeat_secs;
    document.getElementById("cfg-storage").value = r.storage_dir;
    document.getElementById("cfg-retention").value = r.retention_min_free_mb;
    document.getElementById("cfg-auto-record").checked = Boolean(r.auto_record_on_plugin);
    document.getElementById("cfg-auto-prune").checked = Boolean(r.auto_prune_oldest);
    document.getElementById("cfg-backend").value = r.backend_preference;
    document.getElementById("cfg-apply-mode").value = r.apply_mode;

    document.getElementById("cfg-sample-rate").value = String(q.sample_rate);
    document.getElementById("cfg-bit-depth").value = String(q.bit_depth);
    document.getElementById("cfg-bitrate").value = q.bitrate_kbps;
    document.getElementById("cfg-channels").value = String(q.channels);
    document.getElementById("cfg-format").value = q.audio_format;
    document.getElementById("cfg-live-bitrate").value = q.live_stream_bitrate_kbps;

    document.getElementById("cfg-auth-enabled").checked = Boolean(c.dashboard.auth_enabled);
    document.getElementById("cfg-auth-mode").value = c.dashboard.auth_mode;
    document.getElementById("cfg-auth-user").value = c.dashboard.auth_username;
    document.getElementById("cfg-api-token").value = c.dashboard.api_token || "";
    updateFormatNote();
  } catch (err) {
    showBanner(`Failed to load settings: ${err.message}`, "err");
  }
}

async function saveParameters(applyNow) {
  const newPass = document.getElementById("cfg-auth-pass").value;
  const payload = {
    max_duration_mins: Number(document.getElementById("cfg-max-duration").value),
    heartbeat_secs: Number(document.getElementById("cfg-heartbeat").value),
    storage_dir: document.getElementById("cfg-storage").value.trim(),
    retention_min_free_mb: Number(document.getElementById("cfg-retention").value),
    auto_record_on_plugin: document.getElementById("cfg-auto-record").checked,
    auto_prune_oldest: document.getElementById("cfg-auto-prune").checked,
    backend_preference: document.getElementById("cfg-backend").value,
    apply_mode: document.getElementById("cfg-apply-mode").value,
    apply_now: applyNow,
    quality: {
      sample_rate: Number(document.getElementById("cfg-sample-rate").value),
      bit_depth: Number(document.getElementById("cfg-bit-depth").value),
      bitrate_kbps: Number(document.getElementById("cfg-bitrate").value),
      channels: Number(document.getElementById("cfg-channels").value),
      audio_format: document.getElementById("cfg-format").value,
      live_stream_bitrate_kbps: Number(document.getElementById("cfg-live-bitrate").value),
    },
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
loadFiles(1);
