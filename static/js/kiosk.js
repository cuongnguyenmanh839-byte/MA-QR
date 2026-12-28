/* ==========================================================================
   ICTU KIOSK MODE - LIVE CAMERA + AUTO PHOTO CAPTURE + SSE SYNC
   ========================================================================== */

let kioskQr = null;
let kioskCamActive = false;
let kioskSoundEnabled = true;
let activeSessionCode = null;
let lastQrText = "";
let lastQrTime = 0;
let kioskStudents = [];

const STATUS_VN = {
  ON_TIME: { text: "ĐIỂM DANH THÀNH CÔNG — ĐÚNG GIỜ", short: "Đúng giờ", cls: "on_time" },
  LATE: { text: "ĐIỂM DANH ĐI MUỘN", short: "Đi muộn", cls: "late" },
  DUPLICATE: { text: "SINH VIÊN ĐÃ ĐIỂM DANH TRƯỚC ĐÓ", short: "Đã điểm danh", cls: "duplicate" },
  INVALID: { text: "MÃ QR KHÔNG HỢP LỆ", short: "Không hợp lệ", cls: "invalid" },
};

document.addEventListener("DOMContentLoaded", () => {
  startKioskClock();
  loadKioskInitialState();
  connectSseSync();
  setInterval(syncKioskStatus, 6000);
});

function startKioskClock() {
  const el = document.getElementById("kioskClock");
  const tick = () => {
    el.textContent = new Date().toLocaleTimeString("vi-VN", { hour12: false });
  };
  tick();
  setInterval(tick, 1000);
}

async function loadKioskInitialState() {
  await Promise.all([syncKioskStatus(), loadKioskStudents()]);
  loadKioskRecent();
}

async function syncKioskStatus() {
  try {
    const res = await fetch("/api/system/status");
    const data = await res.json();
    updateSessionBar(data.active_session);
    updateUnoIndicators(data.arduino);
    updateWifiPill(data.network);
  } catch (_) {}
}

function updateWifiPill(net) {
  if (!net) return;
  const dot = document.getElementById("kioskWifiDot");
  const txt = document.getElementById("kioskWifiText");
  if (!dot || !txt) return;
  dot.className = `dot ${net.connected ? "green" : "amber"}`;
  txt.textContent = net.connected
    ? `Wi-Fi: ${net.ssid} • ${net.web_url}`
    : "Chưa kết nối Wi-Fi (Chờ IP...)";
}

async function loadKioskStudents() {
  try {
    const res = await fetch("/api/students");
    const data = await res.json();
    kioskStudents = data.students || [];
    const sel = document.getElementById("kioskDemoStudent");
    if (sel) {
      sel.innerHTML = kioskStudents
        .map((s) => `<option value="${s.student_id}">${s.student_id} - ${s.full_name}</option>`)
        .join("");
    }
    const dl = document.getElementById("kioskStudentDatalist");
    if (dl) {
      dl.innerHTML = kioskStudents
        .map((s) => `<option value="${s.student_id}">${s.full_name} (${s.class_name})</option>`)
        .join("");
    }
  } catch (_) {}
}

function updateSessionBar(sess) {
  if (!sess) {
    document.getElementById("kioskSessionCourse").textContent = "Chưa có buổi học kích hoạt";
    document.getElementById("kioskSessionMeta").textContent = "";
    activeSessionCode = null;
    return;
  }
  activeSessionCode = sess.session_code;
  document.getElementById("kioskSessionCourse").textContent = `${sess.course_name} (${sess.class_name})`;
  document.getElementById("kioskSessionMeta").textContent =
    `Mã buổi: ${sess.session_code} • Phòng ${sess.room} • Bắt đầu ${sess.start_time} (Đúng giờ ≤ ${sess.on_time_limit_minutes} phút)`;
}

function updateUnoIndicators(uno) {
  if (!uno) return;
  const dot = document.getElementById("kioskUnoDot");
  const txt = document.getElementById("kioskUnoText");
  dot.className = `dot ${uno.connected ? "green" : "amber"}`;
  txt.textContent = uno.connected
    ? `Uno: ${uno.port}`
    : uno.auto_connect_enabled
    ? "Uno: Tự động dò COM"
    : "Uno: Mô phỏng";

  const hw = uno.hardware_state || {};
  document.getElementById("kioskLedGreen")?.classList.toggle("active", Boolean(hw.led_green));
  document.getElementById("kioskLedYellow")?.classList.toggle("active", Boolean(hw.led_yellow));
  document.getElementById("kioskLedRed")?.classList.toggle("active", Boolean(hw.led_red));
  document.getElementById("kioskBuzzer")?.classList.toggle("active", Boolean(hw.buzzer));
}

function connectSseSync() {
  const pillText = document.getElementById("kioskSyncText");
  const es = new EventSource("/api/events/stream");
  es.onopen = () => {
    pillText.textContent = "Đồng bộ Web: Trực tuyến";
  };
  es.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.type === "session_updated") {
        updateSessionBar(msg.data.active_session);
        loadKioskRecent();
      } else if (msg.type === "attendance_reset") {
        loadKioskRecent();
      } else if (msg.type === "arduino_updated") {
        updateUnoIndicators(msg.data.arduino);
      } else if (msg.type === "attendance_scan") {
        triggerShutterFlash();
        playToneForStatus(msg.data.status);
        renderKioskResult(msg.data);
        if (msg.data.arduino && msg.data.arduino.status) {
          updateUnoIndicators(msg.data.arduino.status);
        }
        loadKioskRecent();
      }
    } catch (_) {}
  };
  es.onerror = () => {
    pillText.textContent = "Đang kết nối lại Web...";
  };
}

// ==========================================================================
// RASPBERRY PI USB CAMERA (MJPEG STREAM + AUTO OPENCV QR + PHOTO CAPTURE)
// ==========================================================================
async function startKioskCamera() {
  try {
    await fetch("/api/camera/start", { method: "POST" });
    const img = document.getElementById("kioskPiStream");
    img.src = `/api/camera/stream?t=${Date.now()}`;
    img.classList.remove("hidden");
    kioskCamActive = true;
    document.getElementById("kioskCamIdle").classList.add("hidden");
    document.getElementById("btnKioskStart").classList.add("hidden");
    document.getElementById("btnKioskStop").classList.remove("hidden");
    document.getElementById("camLiveBadge").classList.add("live");
    document.getElementById("camLiveText").textContent = "CAMERA RASPBERRY PI TRỰC TIẾP";
  } catch (err) {
    alert(`Không bật được Camera Raspberry Pi: ${err}`);
  }
}

async function stopKioskCamera() {
  try {
    await fetch("/api/camera/stop", { method: "POST" });
  } catch (_) {}
  const img = document.getElementById("kioskPiStream");
  img.src = "";
  img.classList.add("hidden");
  kioskCamActive = false;
  document.getElementById("kioskCamIdle").classList.remove("hidden");
  document.getElementById("btnKioskStart").classList.remove("hidden");
  document.getElementById("btnKioskStop").classList.add("hidden");
  document.getElementById("camLiveBadge").classList.remove("live");
  document.getElementById("camLiveText").textContent = "CAMERA TẠM DỪNG";
}

function triggerShutterFlash() {
  const el = document.getElementById("shutterFlash");
  el.classList.add("flash");
  setTimeout(() => el.classList.remove("flash"), 150);
}

async function scanKioskImage(event) {
  const file = event.target.files?.[0];
  if (!file) return;
  try {
    const scanner = new Html5Qrcode("kiosk-qr-reader");
    const decoded = await scanner.scanFile(file, true);
    await scanner.clear();
    await submitKioskScan(decoded, "KIOSK_IMG", true);
  } catch (_) {
    alert("Không đọc được mã QR trong ảnh đã chọn.");
  } finally {
    event.target.value = "";
  }
}

function kioskQuickDemo(mode) {
  const sid = document.getElementById("kioskDemoStudent")?.value;
  const st = kioskStudents.find((x) => x.student_id === sid);
  if (!st) return;
  triggerShutterFlash();
  submitKioskScan(st.qr_payload, "PI_CAMERA", true, mode === "LATE" ? 20 : 0);
}

async function submitKioskScan(qrData, scanMethod, usePiSnapshot = true, simulateLate = null) {
  const payload = {
    qr_data: qrData,
    session_code: activeSessionCode,
    scan_method: scanMethod,
    use_pi_snapshot: Boolean(usePiSnapshot),
  };
  if (simulateLate !== null) payload.simulate_late_minutes = simulateLate;

  try {
    const res = await fetch("/api/attendance/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    playToneForStatus(data.status);
    renderKioskResult(data);
    if (data.arduino && data.arduino.status) {
      updateUnoIndicators(data.arduino.status);
    }
    loadKioskRecent();
  } catch (err) {
    console.error("submitKioskScan error:", err);
  }
}

function renderKioskResult(data) {
  const st = data.status || "INVALID";
  const info = STATUS_VN[st] || STATUS_VN.INVALID;
  const log = data.log || {};

  const card = document.getElementById("kioskResultCard");
  card.className = `kiosk-result-card ${info.cls}`;

  const badge = document.getElementById("kioskResultBadge");
  badge.className = `krc-badge ${info.cls}`;
  badge.textContent = info.text;

  document.getElementById("kioskResultClock").textContent = log.scan_clock || new Date().toLocaleTimeString("vi-VN", { hour12: false });
  document.getElementById("kioskResultName").textContent = log.full_name || "Không xác định";
  document.getElementById("kioskResultMsg").textContent = data.message || "";

  const meta = document.getElementById("kioskResultMeta");
  meta.classList.remove("hidden");
  document.getElementById("krStudentId").textContent = log.student_id || "-";
  document.getElementById("krStudentClass").textContent = log.class_name || "-";
  document.getElementById("krMethod").textContent = log.scan_method || "-";
  document.getElementById("krSignal").textContent = log.arduino_signal || "-";

  const img = document.getElementById("kioskCapturedPhoto");
  const empty = document.getElementById("kioskPhotoEmpty");
  if (log.photo_url) {
    img.src = log.photo_url;
    img.classList.remove("hidden");
    empty.classList.add("hidden");
  } else {
    img.classList.add("hidden");
    empty.classList.remove("hidden");
  }
}

async function loadKioskRecent() {
  const url = activeSessionCode
    ? `/api/attendance/history?session_code=${encodeURIComponent(activeSessionCode)}&limit=12`
    : "/api/attendance/history?limit=12";
  try {
    const res = await fetch(url);
    const data = await res.json();
    const s = data.summary || {};
    document.getElementById("kioskCountOnTime").textContent = s.on_time || 0;
    document.getElementById("kioskCountLate").textContent = s.late || 0;
    document.getElementById("kioskCountTotal").textContent = (s.on_time || 0) + (s.late || 0);

    const list = document.getElementById("kioskRecentList");
    if (!data.logs.length) {
      list.innerHTML = `<div style="text-align:center;color:#64748b;font-size:13px;padding:18px;">Chưa có sinh viên điểm danh trong buổi này</div>`;
      return;
    }

    list.innerHTML = data.logs
      .slice(0, 8)
      .map((lg) => {
        const info = STATUS_VN[lg.status] || { short: lg.status, cls: "neutral" };
        const initials = (lg.full_name || "SV").split(" ").slice(-1)[0].slice(0, 2).toUpperCase();
        const thumb = lg.photo_url
          ? `<img src="${lg.photo_url}" class="kfc-thumb" alt="Ảnh" />`
          : `<div class="kfc-thumb-placeholder">${initials}</div>`;
        return `
          <div class="kfc-item">
            <div class="kfc-item-left">
              ${thumb}
              <div>
                <div style="font-weight:700;font-size:13.5px;">${lg.full_name}</div>
                <div style="font-size:11.5px;color:#64748b;">${lg.student_id} • ${lg.scan_clock}</div>
              </div>
            </div>
            <span class="krc-badge ${info.cls}" style="font-size:11px;padding:3px 9px;">${info.short}</span>
          </div>`;
      })
      .join("");
  } catch (_) {}
}

function openFallbackModal() {
  document.getElementById("kioskFallbackMssv").value = "";
  document.getElementById("kioskFallbackErr").classList.add("hidden");
  document.getElementById("kioskFallbackModal").classList.remove("hidden");
  setTimeout(() => document.getElementById("kioskFallbackMssv").focus(), 60);
}

function closeFallbackModal() {
  document.getElementById("kioskFallbackModal").classList.add("hidden");
}

async function openMobileQrModal() {
  document.getElementById("kioskPortalQrImg").src = `/api/student-qr/portal-qr?t=${Date.now()}`;
  document.getElementById("kioskMobileQrModal").classList.remove("hidden");
  try {
    const res = await fetch("/api/student-qr/portal-info");
    const data = await res.json();
    document.getElementById("kioskPortalUrlText").textContent = data.url || "";
  } catch (_) {}
}

function closeMobileQrModal() {
  document.getElementById("kioskMobileQrModal").classList.add("hidden");
}

async function submitKioskFallback(event) {
  event.preventDefault();
  const sid = document.getElementById("kioskFallbackMssv").value.trim().toUpperCase();
  const reason = document.getElementById("kioskFallbackReason").value;
  const errEl = document.getElementById("kioskFallbackErr");
  errEl.classList.add("hidden");

  try {
    triggerShutterFlash();
    const res = await fetch("/api/attendance/fallback-checkin", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        student_id: sid,
        reason,
        session_code: activeSessionCode,
      }),
    });
    const data = await res.json();
    if (!res.ok && !data.log) {
      errEl.textContent = data.error || "Không tìm thấy mã sinh viên này.";
      errEl.classList.remove("hidden");
      playToneForStatus("INVALID");
      return;
    }
    closeFallbackModal();
    playToneForStatus(data.status);
    renderKioskResult(data);
    if (data.arduino && data.arduino.status) {
      updateUnoIndicators(data.arduino.status);
    }
    loadKioskRecent();
  } catch (err) {
    errEl.textContent = "Lỗi kết nối máy chủ.";
    errEl.classList.remove("hidden");
  }
}

// ==========================================================================
// AUDIO FEEDBACK & FULLSCREEN
// ==========================================================================
function toggleSound() {
  kioskSoundEnabled = !kioskSoundEnabled;
  document.getElementById("iconSoundOn").classList.toggle("hidden", !kioskSoundEnabled);
  document.getElementById("iconSoundOff").classList.toggle("hidden", kioskSoundEnabled);
}

function toggleFullscreen() {
  if (!document.fullscreenElement) {
    document.documentElement.requestFullscreen?.();
  } else {
    document.exitFullscreen?.();
  }
}

async function exitKioskToDesktop() {
  if (!confirm("Thoát giao diện toàn màn hình Kiosk để quay về màn hình Desktop Raspberry Pi?")) return;
  try {
    if (document.fullscreenElement) {
      await document.exitFullscreen?.();
    }
    await fetch("/api/kiosk/exit-pi", { method: "POST" });
    window.close();
  } catch (_) {
    window.location.href = "/";
  }
}

function playToneForStatus(status) {
  if (!kioskSoundEnabled) return;
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const ctx = new AudioCtx();
    const beep = (freq, start, dur) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.16, start);
      gain.gain.exponentialRampToValueAtTime(0.001, start + dur);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(start);
      osc.stop(start + dur);
    };
    const now = ctx.currentTime;
    if (status === "ON_TIME") {
      beep(1175, now, 0.14);
      beep(1568, now + 0.13, 0.22);
    } else if (status === "LATE") {
      beep(880, now, 0.16);
      beep(880, now + 0.22, 0.16);
    } else {
      beep(340, now, 0.42);
    }
  } catch (_) {}
}
