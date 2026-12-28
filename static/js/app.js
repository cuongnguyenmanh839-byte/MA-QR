/* ==========================================================================
   ICTU QR ATTENDANCE SYSTEM - FRONTEND CONTROLLER
   ========================================================================== */

const TAB_META = {
  dashboard: {
    title: "Tổng quan & Thống kê",
    subtitle: "Hệ thống điểm danh sinh viên tự động sử dụng mã QR Code & Arduino Uno",
  },
  scanner: {
    title: "Điểm danh QR trực tiếp",
    subtitle: "Quét mã QR bằng Camera, xác thực chữ ký số, kiểm tra thời gian & kích hoạt Arduino Uno",
  },
  students: {
    title: "Quản lý Sinh viên & Mã QR",
    subtitle: "Quản lý danh sách sinh viên, tạo và tải thẻ mã QR định danh riêng cho từng sinh viên",
  },
  "qr-history": {
    title: "Lịch sử tạo mã QR sinh viên",
    subtitle: "Lưu vết toàn bộ quá trình tạo mới, cấp lại và tải thẻ mã QR sinh viên trên hệ thống",
  },
  sessions: {
    title: "Buổi học & Ca điểm danh",
    subtitle: "Cấu hình thời gian bắt đầu, giới hạn đúng giờ và kích hoạt phiên điểm danh",
  },
  history: {
    title: "Lịch sử điểm danh",
    subtitle: "Tra cứu, lọc lịch sử điểm danh chi tiết và xuất báo cáo Excel / CSV",
  },
  "time-settings": {
    title: "Cài đặt Thời gian điểm danh",
    subtitle: "Thiết lập giờ bắt đầu, ngưỡng Đúng giờ / Đi muộn cho từng buổi học và đồng bộ xuống Màn hình Rời",
  },
  users: {
    title: "Quản lý Tài khoản & Phân quyền",
    subtitle: "Cấp tài khoản đăng nhập và phân quyền Admin (Toàn quyền) / User (Giảng viên)",
  },
  hardware: {
    title: "Trạng thái kết nối Arduino Uno",
    subtitle: "Tự động nhận diện cổng COM/USB Serial, điều khiển LED Xanh, LED Đỏ, Còi Buzzer và MongoDB",
  },
};

const STATUS_LABELS = {
  ON_TIME: { text: "Đúng giờ", cls: "on_time" },
  LATE: { text: "Đi muộn", cls: "late" },
  DUPLICATE: { text: "Đã điểm danh", cls: "duplicate" },
  INVALID: { text: "Không hợp lệ", cls: "invalid" },
};

let dailyChart = null;
let statusChart = null;
let html5QrCode = null;
let cameraRunning = false;
let lastScannedQr = "";
let lastScannedAt = 0;
let cachedStudents = [];
let cachedSessions = [];
let cachedUsers = [];
let currentUser = null;

// ==========================================================================
// INITIALIZATION
// ==========================================================================
document.addEventListener("DOMContentLoaded", async () => {
  await loadCurrentUser();
  initNavigation();
  startClock();
  refreshAllData();
  connectAdminSse();
  setInterval(syncSystemStatus, 6000);
});

async function loadCurrentUser() {
  try {
    const res = await apiFetch("/api/auth/me");
    if (!res.authenticated) {
      window.location.href = "/login";
      return;
    }
    currentUser = res.user;
    const isAdmin = currentUser && currentUser.role === "ADMIN";
    document.querySelectorAll(".admin-only").forEach((el) => {
      el.classList.toggle("hidden", !isAdmin);
    });
  } catch (_) {}
}

async function logoutAccount() {
  await apiFetch("/api/auth/logout", { method: "POST" });
  window.location.href = "/login";
}

function connectAdminSse() {
  const syncText = document.getElementById("topSyncText");
  try {
    const es = new EventSource("/api/events/stream");
    es.onopen = () => {
      if (syncText) syncText.textContent = "Đồng bộ trực tiếp";
    };
    es.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "attendance_scan") {
          renderScanResult(msg.data);
          if (msg.data.arduino && msg.data.arduino.status) {
            renderArduinoWidgets(msg.data.arduino.status);
          }
          loadDashboard();
          loadSessionLiveFeed();
          loadHistory();
          loadSessions();
        } else if (msg.type === "session_updated") {
          syncSystemStatus();
          loadSessions();
        } else if (msg.type === "attendance_reset") {
          loadDashboard();
          loadSessionLiveFeed();
          loadHistory();
          loadSessions();
        } else if (msg.type === "arduino_updated") {
          if (msg.data.arduino) renderArduinoWidgets(msg.data.arduino);
        }
      } catch (_) {}
    };
    es.onerror = () => {
      if (syncText) syncText.textContent = "Đang kết nối lại...";
    };
  } catch (_) {}
}

function openPhotoModal(photoUrl, caption) {
  if (!photoUrl) return;
  document.getElementById("photoModalTitle").textContent = caption || "Ảnh minh chứng điểm danh";
  document.getElementById("photoModalImg").src = photoUrl;
  openModal("photoModal");
}

function renderPhotoThumb(photoUrl, fullName) {
  if (photoUrl) {
    return `<img src="${escapeHtml(photoUrl)}" class="photo-thumb" alt="Ảnh" onclick="openPhotoModal('${escapeHtml(photoUrl)}', '${escapeHtml(fullName)}')" title="Nhấn để phóng to ảnh minh chứng" />`;
  }
  return `<span class="photo-none">--</span>`;
}

function initNavigation() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchTab(btn.dataset.tab);
      if (window.innerWidth <= 1024) {
        document.querySelector(".app-shell")?.classList.remove("sidebar-open");
      }
    });
  });
}

function toggleSidebar() {
  const shell = document.querySelector(".app-shell");
  if (!shell) return;
  if (window.innerWidth <= 1024) {
    shell.classList.toggle("sidebar-open");
  } else {
    shell.classList.toggle("sidebar-collapsed");
  }
}

function switchTab(tabId) {
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabId);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabId}`);
  });

  const meta = TAB_META[tabId] || TAB_META.dashboard;
  document.getElementById("pageTitle").textContent = meta.title;
  document.getElementById("pageSubtitle").textContent = meta.subtitle;

  if (tabId === "dashboard") loadDashboard();
  if (tabId === "scanner") {
    loadSessions();
    loadStudents();
    loadSessionLiveFeed();
    loadHardwareStatus();
  }
  if (tabId === "students") loadStudents();
  if (tabId === "qr-history") {
    loadStudents();
    loadQrHistory();
  }
  if (tabId === "sessions") loadSessions();
  if (tabId === "history") {
    loadSessions();
    loadHistory();
  }
  if (tabId === "time-settings") {
    loadTimeSettings();
  }
  if (tabId === "users") {
    loadUsers();
  }
  if (tabId === "hardware") {
    loadSerialPorts();
    loadHardwareStatus();
    syncSystemStatus();
  }
}

function startClock() {
  const el = document.getElementById("liveClock");
  const update = () => {
    const now = new Date();
    el.textContent = now.toLocaleTimeString("vi-VN", { hour12: false }) + " | " + now.toLocaleDateString("vi-VN");
  };
  update();
  setInterval(update, 1000);
}

async function refreshAllData() {
  await Promise.all([
    syncSystemStatus(),
    loadDashboard(),
    loadStudents(),
    loadQrHistory(),
    loadSessions(),
    loadHistory(),
    loadSerialPorts(),
  ]);
}

// ==========================================================================
// HELPERS & TOAST
// ==========================================================================
async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json();
  if (!res.ok && data.ok !== false) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

function showToast(message, type = "info") {
  const container = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderStatusBadge(status) {
  const info = STATUS_LABELS[status] || { text: status, cls: "neutral" };
  return `<span class="badge ${info.cls}">${info.text}</span>`;
}

function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}

function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}

// ==========================================================================
// SYSTEM STATUS (ARDUINO UNO + MONGODB + ACTIVE SESSION)
// ==========================================================================
async function syncSystemStatus() {
  try {
    const data = await apiFetch("/api/system/status");
    renderArduinoWidgets(data.arduino);
    renderDatabaseWidgets(data.database);
    renderNetworkWidgets(data.network);

    const activeSess = data.active_session;
    const topSessText = document.getElementById("topSessionText");
    if (activeSess) {
      topSessText.textContent = `Buổi: ${activeSess.session_code} (${activeSess.class_name})`;
    } else {
      topSessText.textContent = "Chưa có buổi học";
    }
  } catch (err) {
    console.error("syncSystemStatus error:", err);
  }
}

let currentLanWebUrl = "";

function renderNetworkWidgets(net) {
  if (!net) return;
  currentLanWebUrl = net.web_url || "";
  const dot = document.getElementById("sidebarWifiDot");
  const ssidEl = document.getElementById("sidebarWifiSsid");
  const urlEl = document.getElementById("sidebarWifiUrl");
  if (dot) dot.className = `status-dot ${net.connected ? "online" : "sim"}`;
  if (ssidEl) ssidEl.textContent = net.connected ? `Wi-Fi: ${net.ssid}` : "Chưa có Wi-Fi";
  if (urlEl) urlEl.textContent = net.connected ? net.web_url : "Chờ kết nối mạng...";
}

function copyLanUrl() {
  if (!currentLanWebUrl) return;
  if (navigator.clipboard) {
    navigator.clipboard.writeText(currentLanWebUrl).catch(() => {});
  }
  showToast(`Địa chỉ truy cập cùng Wi-Fi: ${currentLanWebUrl} (đã sao chép)`, "success");
}

function renderArduinoWidgets(uno) {
  if (!uno) return;
  const connected = Boolean(uno.connected);
  const autoEnabled = Boolean(uno.auto_connect_enabled);

  // Sidebar widget
  const sDot = document.getElementById("sidebarUnoDot");
  const sText = document.getElementById("sidebarUnoText");
  sDot.className = `status-dot ${connected ? "online" : "sim"}`;
  sText.textContent = connected
    ? `Đã kết nối: ${uno.port}`
    : autoEnabled
    ? "Tự động dò cổng COM..."
    : "Chưa kết nối (Mô phỏng)";

  // Topbar pill
  const tPill = document.getElementById("topUnoPill");
  const tDot = document.getElementById("topUnoDot");
  const tText = document.getElementById("topUnoText");
  tPill.className = `pill pill-uno ${connected ? "connected" : "simulation"}`;
  tDot.className = `pill-dot ${connected ? "green" : "amber"}`;
  tText.textContent = connected
    ? `Uno: Đã kết nối (${uno.port})`
    : autoEnabled
    ? "Uno: Đang tự động dò COM"
    : "Uno: Chưa kết nối (Mô phỏng)";

  // Scanner tab indicator
  const scMode = document.getElementById("scannerUnoModeText");
  if (scMode) {
    scMode.textContent = connected
      ? `Đang kết nối phần cứng thật tại ${uno.port} (${uno.baudrate} bps)`
      : autoEnabled
      ? "Đang tự động nhận diện cổng COM/USB — cắm Arduino Uno để tự kết nối"
      : "Chưa cắm Arduino Uno — đang hiển thị mô phỏng LED & Còi trực quan";
  }

  // Hardware tab hero banner
  const hero = document.getElementById("unoHeroBanner");
  if (hero) {
    hero.className = `uno-hero-banner ${connected ? "connected" : autoEnabled ? "auto-waiting" : "simulation"}`;
    document.getElementById("unoHeroTitle").textContent = connected
      ? `Arduino Uno đã kết nối thành công (${uno.port})`
      : autoEnabled
      ? "Đang tự động chờ nhận diện cổng COM / USB Arduino Uno..."
      : "Chưa kết nối Arduino Uno (Chế độ mô phỏng)";
    document.getElementById("unoHeroSub").textContent = connected
      ? `Giao tiếp USB Serial ổn định (${uno.baudrate} bps) • Phản hồi: ${uno.firmware_info || "OK"} • Nguồn kết nối: ${uno.connection_source === "AUTO" ? "Tự động nhận diện" : "Thủ công"}`
      : autoEnabled
      ? `Hệ thống tự động quét cổng COM/ttyACM/ttyUSB mỗi 3 giây (lần quét gần nhất: ${uno.last_scan_at || "--:--:--"}). Chỉ cần cắm cáp USB Arduino Uno là tự động kết nối.`
      : "Bật công tắc 'Tự động nhận diện cổng COM' hoặc chọn cổng thủ công bên dưới để kết nối.";

    const toggleEl = document.getElementById("autoConnectToggle");
    if (toggleEl) toggleEl.checked = autoEnabled;
  }

  // Hardware tab details
  const badge = document.getElementById("hwStatusBadge");
  if (badge) {
    badge.className = `badge ${connected ? "connected" : autoEnabled ? "info" : "simulation"}`;
    badge.textContent = connected ? "ĐÃ KẾT NỐI" : autoEnabled ? "TỰ ĐỘNG DÒ COM" : "CHẾ ĐỘ MÔ PHỎNG";
    document.getElementById("hwConnText").textContent = uno.status_text;
    document.getElementById("hwPortText").textContent = uno.port || "Chưa phát hiện cổng Uno";
    const srcEl = document.getElementById("hwSourceText");
    if (srcEl) {
      srcEl.textContent = connected
        ? uno.connection_source === "AUTO"
          ? "Tự động nhận diện cổng COM"
          : "Kết nối thủ công"
        : autoEnabled
        ? "Tự động nhận diện (Đang bật)"
        : "Thủ công (Đang tắt tự động)";
    }
    document.getElementById("hwBaudText").textContent = `${uno.baudrate} bps`;
    document.getElementById("hwFirmwareText").textContent = uno.firmware_info || "Chưa có phản hồi";
    document.getElementById("hwConnAtText").textContent = uno.connected_at || (uno.last_scan_at ? `Quét lúc ${uno.last_scan_at}` : "---");

    const errBox = document.getElementById("hwErrorBox");
    if (uno.last_error && !connected) {
      errBox.textContent = uno.last_error;
      errBox.classList.remove("hidden");
    } else {
      errBox.classList.add("hidden");
    }
  }

  // Visual LED / Buzzer state (both Scanner & Hardware tabs)
  const hw = uno.hardware_state || {};
  [
    ["scanLedGreen", hw.led_green],
    ["scanLedYellow", hw.led_yellow],
    ["scanLedRed", hw.led_red],
    ["scanBuzzer", hw.buzzer],
    ["hwLedGreen", hw.led_green],
    ["hwLedYellow", hw.led_yellow],
    ["hwLedRed", hw.led_red],
    ["hwBuzzer", hw.buzzer],
  ].forEach(([id, isOn]) => {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("active", Boolean(isOn));
  });

  const capText = hw.signal_label
    ? `${hw.signal_label}${hw.last_updated ? ` (${hw.last_updated})` : ""}`
    : "Chờ tín hiệu điều khiển";
  const scCap = document.getElementById("scannerSignalCaption");
  const hwCap = document.getElementById("hwSignalCaption");
  if (scCap) scCap.textContent = capText;
  if (hwCap) hwCap.textContent = capText;

  // Serial console logs
  const consoleEl = document.getElementById("serialConsole");
  if (consoleEl && Array.isArray(uno.logs)) {
    consoleEl.innerHTML = uno.logs
      .map(
        (lg) => `
        <div class="serial-line">
          <span class="serial-time">[${escapeHtml(lg.time)}]</span>
          <span class="serial-dir ${escapeHtml(lg.direction)}">${escapeHtml(lg.direction)}</span>
          <span>${escapeHtml(lg.message)}</span>
        </div>`
      )
      .join("");
  }
}

function renderDatabaseWidgets(dbInfo) {
  if (!dbInfo) return;
  const isMongo = Boolean(dbInfo.connected_to_mongodb);

  const sDot = document.getElementById("sidebarDbDot");
  const sText = document.getElementById("sidebarDbText");
  sDot.className = `status-dot ${isMongo ? "online" : "sim"}`;
  sText.textContent = isMongo ? `MongoDB (${dbInfo.db_name})` : "Local MongoDB (JSON)";

  const badge = document.getElementById("dbStatusBadge");
  const desc = document.getElementById("dbStatusDesc");
  const uriInput = document.getElementById("mongoUriInput");
  if (badge) {
    badge.className = `badge ${isMongo ? "connected" : "info"}`;
    badge.textContent = isMongo ? "MONGODB ONLINE" : "LOCAL FALLBACK";
    desc.textContent = isMongo
      ? `Đang lưu trực tiếp vào MongoDB (${dbInfo.db_name})`
      : "Dịch vụ mongod chưa chạy — đang dùng chế độ tương thích MongoDB lưu cục bộ";
    if (uriInput && !uriInput.value) {
      uriInput.value = dbInfo.uri || "mongodb://localhost:27017/";
    }
  }
}

// ==========================================================================
// TAB 1: DASHBOARD & CHARTS
// ==========================================================================
async function loadDashboard() {
  try {
    const data = await apiFetch("/api/stats/overview");
    const k = data.kpis;
    document.getElementById("kpiStudents").textContent = k.total_students;
    document.getElementById("kpiOnTime").textContent = k.on_time;
    document.getElementById("kpiOnTimeRate").textContent = `${k.on_time_rate}%`;
    document.getElementById("kpiLate").textContent = k.late;
    document.getElementById("kpiInvalid").textContent = k.invalid;
    document.getElementById("kpiDuplicate").textContent = k.duplicate;

    renderCharts(data.daily_trend, k);

    const tbody = document.getElementById("recentLogsBody");
    if (!data.recent_logs.length) {
      tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;color:#64748b;">Chưa có dữ liệu điểm danh</td></tr>`;
      return;
    }
    tbody.innerHTML = data.recent_logs
      .map(
        (lg) => `
        <tr>
          <td>${renderPhotoThumb(lg.photo_url, `${lg.full_name} (${lg.student_id})`)}</td>
          <td><strong>${escapeHtml(lg.scan_time)}</strong></td>
          <td><code>${escapeHtml(lg.session_code)}</code><div style="font-size:11.5px;color:#64748b;">${escapeHtml(lg.course_name)}</div></td>
          <td><code>${escapeHtml(lg.student_id)}</code></td>
          <td><strong>${escapeHtml(lg.full_name)}</strong></td>
          <td>${escapeHtml(lg.class_name)}</td>
          <td>${renderStatusBadge(lg.status)}</td>
          <td><code>${escapeHtml(lg.arduino_signal || "-")}</code></td>
        </tr>`
      )
      .join("");
  } catch (err) {
    console.error("loadDashboard error:", err);
  }
}

function renderCharts(dailyTrend, kpis) {
  const ctxDaily = document.getElementById("dailyChart");
  if (dailyChart) dailyChart.destroy();

  dailyChart = new Chart(ctxDaily, {
    type: "bar",
    data: {
      labels: dailyTrend.map((d) => d.date),
      datasets: [
        {
          label: "Đúng giờ",
          data: dailyTrend.map((d) => d.on_time),
          backgroundColor: "#0066B3",
          borderRadius: 6,
        },
        {
          label: "Đi muộn",
          data: dailyTrend.map((d) => d.late),
          backgroundColor: "#F59E0B",
          borderRadius: 6,
        },
        {
          label: "Không hợp lệ",
          data: dailyTrend.map((d) => d.invalid),
          backgroundColor: "#EF4444",
          borderRadius: 6,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { position: "bottom" } },
      scales: {
        y: { beginAtZero: true, ticks: { stepSize: 1 } },
      },
    },
  });

  const ctxStatus = document.getElementById("statusChart");
  if (statusChart) statusChart.destroy();

  statusChart = new Chart(ctxStatus, {
    type: "doughnut",
    data: {
      labels: ["Đúng giờ", "Đi muộn", "Đã điểm danh", "Không hợp lệ"],
      datasets: [
        {
          data: [kpis.on_time, kpis.late, kpis.duplicate, kpis.invalid],
          backgroundColor: ["#16A34A", "#F59E0B", "#0284C7", "#DC2626"],
          borderWidth: 2,
          borderColor: "#ffffff",
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      cutout: "62%",
      plugins: { legend: { position: "bottom" } },
    },
  });
}

// ==========================================================================
// TAB 2: LIVE RASPBERRY PI USB CAMERA & QR SCANNER
// ==========================================================================
async function launchPiKioskScreen() {
  try {
    const res = await apiFetch("/api/kiosk/launch-pi", { method: "POST" });
    if (res.ok) {
      showToast(res.message || "Đã mở giao diện Kiosk trên màn hình gắn liền Raspberry Pi!", "success");
    } else {
      showToast(res.error || "Không thể mở màn hình Pi.", "danger");
    }
  } catch (err) {
    showToast(`Lỗi mở màn hình Pi: ${err.message}`, "danger");
  }
}

async function startCameraScanner() {
  try {
    const res = await apiFetch("/api/camera/start", { method: "POST" });
    const img = document.getElementById("adminPiStream");
    if (img) {
      img.src = `/api/camera/stream?t=${Date.now()}`;
      img.classList.remove("hidden");
    }
    cameraRunning = true;
    document.getElementById("cameraPlaceholder").classList.add("hidden");
    document.getElementById("btnStartCam").classList.add("hidden");
    document.getElementById("btnStopCam").classList.remove("hidden");
    showToast(res.ok ? "Đã bật USB Camera Raspberry Pi (/dev/video0)." : "Đang thử khởi động Camera Pi...", res.ok ? "success" : "warning");
  } catch (err) {
    showToast(`Không thể mở Camera Pi: ${err.message}`, "danger");
  }
}

async function stopCameraScanner() {
  try {
    await apiFetch("/api/camera/stop", { method: "POST" });
  } catch (_) {}
  const img = document.getElementById("adminPiStream");
  if (img) {
    img.src = "";
    img.classList.add("hidden");
  }
  cameraRunning = false;
  document.getElementById("cameraPlaceholder").classList.remove("hidden");
  document.getElementById("btnStartCam").classList.remove("hidden");
  document.getElementById("btnStopCam").classList.add("hidden");
  showToast("Đã tạm dừng Camera Raspberry Pi.", "info");
}

async function scanFromImageFile(event) {
  const file = event.target.files?.[0];
  if (!file) return;
  try {
    const scanner = new Html5Qrcode("qr-reader");
    const decodedText = await scanner.scanFile(file, true);
    await scanner.clear();
    await submitQrScan(decodedText, "IMAGE");
  } catch (err) {
    showToast("Không nhận diện được mã QR trong ảnh đã chọn.", "danger");
  } finally {
    event.target.value = "";
  }
}

function submitManualQr() {
  const input = document.getElementById("manualQrInput");
  const raw = input.value.trim();
  if (!raw) {
    showToast("Vui lòng nhập hoặc dán chuỗi mã QR.", "warning");
    return;
  }
  submitQrScan(raw, "MANUAL");
  input.value = "";
}

function quickTestScan(mode) {
  const select = document.getElementById("quickStudentSelect");
  const studentId = select.value;
  const student = cachedStudents.find((s) => s.student_id === studentId);

  if (mode === "INVALID") {
    submitQrScan("ICTU|V1|FAKE999999|INVALID00000", "QUICK_TEST", null, null, true);
    return;
  }
  if (!student) {
    showToast("Chưa có sinh viên để kiểm thử.", "warning");
    return;
  }
  const simLate = mode === "LATE" ? 22 : 0;
  submitQrScan(student.qr_payload, "QUICK_TEST", simLate, null, true);
}

async function submitQrScan(qrData, scanMethod = "CAMERA", simulateLateMinutes = null, photoBase64 = null, usePiSnapshot = true) {
  const sessionCode = document.getElementById("scannerSessionSelect").value || null;
  try {
    const body = {
      qr_data: qrData,
      session_code: sessionCode,
      scan_method: scanMethod,
      use_pi_snapshot: Boolean(usePiSnapshot),
    };
    if (simulateLateMinutes !== null) {
      body.simulate_late_minutes = simulateLateMinutes;
    }
    if (photoBase64) {
      body.photo_base64 = photoBase64;
    }

    const res = await apiFetch("/api/attendance/scan", {
      method: "POST",
      body: JSON.stringify(body),
    });

    renderScanResult(res);
    if (res.arduino && res.arduino.status) {
      renderArduinoWidgets(res.arduino.status);
    }
    loadSessionLiveFeed();
    loadDashboard();
  } catch (err) {
    showToast(`Lỗi xác thực QR: ${err.message}`, "danger");
  }
}

function renderScanResult(res) {
  const st = (res.status || "INVALID").toLowerCase();
  const card = document.getElementById("scanResultCard");
  const badge = document.getElementById("scanResultBadge");
  const title = document.getElementById("scanResultTitle");
  const msg = document.getElementById("scanResultMsg");
  const meta = document.getElementById("scanResultMeta");
  const photoWrap = document.getElementById("scanPhotoWrap");
  const photoImg = document.getElementById("scanCapturedImg");

  card.className = `card result-card state-${st}`;
  const info = STATUS_LABELS[res.status] || { text: res.status, cls: "invalid" };
  badge.className = `result-badge ${info.cls}`;
  badge.textContent = info.text.toUpperCase();

  const log = res.log || {};
  title.textContent = log.full_name || "Kết quả quét mã QR";
  msg.textContent = res.message || "";

  if (photoWrap && photoImg) {
    if (log.photo_url) {
      photoImg.src = log.photo_url;
      photoWrap.classList.remove("hidden");
    } else {
      photoWrap.classList.add("hidden");
    }
  }

  if (log.student_id) {
    meta.classList.remove("hidden");
    document.getElementById("resStudentId").textContent = log.student_id;
    document.getElementById("resStudentName").textContent = log.full_name;
    document.getElementById("resStudentClass").textContent = log.class_name;
    document.getElementById("resScanClock").textContent = log.scan_clock;
  }

  const toastType =
    res.status === "ON_TIME" ? "success" : res.status === "LATE" ? "warning" : res.status === "DUPLICATE" ? "info" : "danger";
  showToast(res.message || "Đã xử lý mã QR", toastType);
}

function onScannerSessionChange() {
  const code = document.getElementById("scannerSessionSelect").value;
  const sess = cachedSessions.find((s) => s.session_code === code);
  if (sess) {
    document.getElementById("scannerSessionTitle").textContent =
      `${sess.course_name} — ${sess.class_name} (Bắt đầu ${sess.start_time}, đúng giờ ≤ ${sess.on_time_limit_minutes}p)`;
  }
  loadSessionLiveFeed();
}

async function loadSessionLiveFeed() {
  const code = document.getElementById("scannerSessionSelect").value;
  const url = code ? `/api/attendance/history?session_code=${encodeURIComponent(code)}&limit=10` : "/api/attendance/history?limit=10";
  try {
    const data = await apiFetch(url);
    const feed = document.getElementById("sessionLiveFeed");
    if (!data.logs.length) {
      feed.innerHTML = `<div style="color:#64748b;font-size:13px;text-align:center;padding:12px;">Chưa có lượt quét nào trong buổi này</div>`;
      return;
    }
    const isAdmin = currentUser && currentUser.role === "ADMIN";
    feed.innerHTML = data.logs
      .map(
        (lg) => `
        <div class="mini-feed-item">
          <div>
            <strong>${escapeHtml(lg.full_name)}</strong>
            <div style="font-size:11.5px;color:#64748b;">${escapeHtml(lg.student_id)} • ${escapeHtml(lg.scan_clock)}</div>
          </div>
          <div style="display:flex;align-items:center;gap:6px;">
            ${renderStatusBadge(lg.status)}
            ${
              isAdmin && lg.student_id && lg.student_id !== "UNKNOWN"
                ? `<button class="btn btn-outline btn-sm" style="padding:3px 7px;font-size:11px;" title="Xóa lượt quét này để sinh viên điểm danh lại" onclick="resetStudentInSession('${escapeHtml(lg.session_code)}','${escapeHtml(lg.student_id)}')">Điểm danh lại</button>`
                : ""
            }
          </div>
        </div>`
      )
      .join("");
  } catch (_) {}
}

// ==========================================================================
// TAB 3: STUDENTS & QR CARDS
// ==========================================================================
async function loadStudents() {
  const q = document.getElementById("studentSearch")?.value.trim() || "";
  const cls = document.getElementById("studentClassFilter")?.value || "";
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (cls) params.set("class_name", cls);

  try {
    const data = await apiFetch(`/api/students?${params.toString()}`);
    cachedStudents = data.students;

    // Populate class filter
    const classSel = document.getElementById("studentClassFilter");
    if (classSel) {
      const current = classSel.value;
      classSel.innerHTML =
        `<option value="">Tất cả các lớp</option>` +
        data.classes.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("");
      classSel.value = current;
    }

    // Populate quick test student dropdown & QR history generator dropdown
    const studentOptionsHtml = data.students
      .map((s) => `<option value="${escapeHtml(s.student_id)}">${escapeHtml(s.student_id)} - ${escapeHtml(s.full_name)} (${escapeHtml(s.class_name)})</option>`)
      .join("");
    ["quickStudentSelect", "qrGenStudentSelect"].forEach((selId) => {
      const sel = document.getElementById(selId);
      if (sel) {
        const cur = sel.value;
        sel.innerHTML = studentOptionsHtml;
        if (cur) sel.value = cur;
      }
    });
    const dl = document.getElementById("adminStudentDatalist");
    if (dl) {
      dl.innerHTML = data.students
        .map((s) => `<option value="${escapeHtml(s.student_id)}">${escapeHtml(s.full_name)} (${escapeHtml(s.class_name)})</option>`)
        .join("");
    }

    const tbody = document.getElementById("studentsTableBody");
    if (!data.students.length) {
      tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:#64748b;">Không tìm thấy sinh viên nào</td></tr>`;
      return;
    }

    tbody.innerHTML = data.students
      .map(
        (s) => `
        <tr>
          <td><code>${escapeHtml(s.student_id)}</code></td>
          <td><strong>${escapeHtml(s.full_name)}</strong></td>
          <td>${escapeHtml(s.class_name)}</td>
          <td>${escapeHtml(s.faculty)}</td>
          <td>
            <div>${escapeHtml(s.email || "-")}</div>
            <div style="font-size:11.5px;color:#64748b;">${escapeHtml(s.phone || "")}</div>
          </td>
          <td>
            <span class="badge on_time">Đúng: ${s.on_time_count}</span>
            <span class="badge late">Muộn: ${s.late_count}</span>
          </td>
          <td class="text-right">
            <div class="btn-group" style="justify-content:flex-end;">
              <button class="btn btn-primary btn-sm" onclick="viewQrCard('${escapeHtml(s.student_id)}')">Xem thẻ QR</button>
              <button class="btn btn-outline btn-sm" onclick="openEditStudent('${escapeHtml(s.student_id)}')">Sửa</button>
              <button class="btn btn-ghost-danger btn-sm" onclick="deleteStudent('${escapeHtml(s.student_id)}')">Xóa</button>
            </div>
          </td>
        </tr>`
      )
      .join("");
  } catch (err) {
    console.error("loadStudents error:", err);
  }
}

function openStudentModal() {
  document.getElementById("studentModalTitle").textContent = "Thêm sinh viên mới";
  document.getElementById("stuEditMode").value = "0";
  document.getElementById("stuId").value = "";
  document.getElementById("stuId").disabled = false;
  document.getElementById("stuName").value = "";
  document.getElementById("stuClass").value = "CNTT K21A";
  document.getElementById("stuFaculty").value = "Công nghệ thông tin";
  document.getElementById("stuEmail").value = "";
  document.getElementById("stuPhone").value = "";
  openModal("studentModal");
}

function openEditStudent(studentId) {
  const s = cachedStudents.find((x) => x.student_id === studentId);
  if (!s) return;
  document.getElementById("studentModalTitle").textContent = `Cập nhật sinh viên ${s.student_id}`;
  document.getElementById("stuEditMode").value = "1";
  document.getElementById("stuId").value = s.student_id;
  document.getElementById("stuId").disabled = true;
  document.getElementById("stuName").value = s.full_name;
  document.getElementById("stuClass").value = s.class_name;
  document.getElementById("stuFaculty").value = s.faculty || "";
  document.getElementById("stuEmail").value = s.email || "";
  document.getElementById("stuPhone").value = s.phone || "";
  openModal("studentModal");
}

async function saveStudent(event) {
  event.preventDefault();
  const isEdit = document.getElementById("stuEditMode").value === "1";
  const payload = {
    student_id: document.getElementById("stuId").value.trim().toUpperCase(),
    full_name: document.getElementById("stuName").value.trim(),
    class_name: document.getElementById("stuClass").value.trim(),
    faculty: document.getElementById("stuFaculty").value.trim(),
    email: document.getElementById("stuEmail").value.trim(),
    phone: document.getElementById("stuPhone").value.trim(),
  };

  try {
    const url = isEdit ? `/api/students/${encodeURIComponent(payload.student_id)}` : "/api/students";
    const method = isEdit ? "PUT" : "POST";
    const res = await apiFetch(url, { method, body: JSON.stringify(payload) });
    if (!res.ok) {
      showToast(res.error || "Không thể lưu thông tin sinh viên.", "danger");
      return;
    }
    closeModal("studentModal");
    showToast(isEdit ? "Đã cập nhật thông tin sinh viên." : "Đã thêm sinh viên và lưu lịch sử tạo mã QR thành công!", "success");
    await loadStudents();
    loadQrHistory();
    loadDashboard();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function deleteStudent(studentId) {
  if (!confirm(`Bạn có chắc muốn xóa sinh viên ${studentId}?`)) return;
  try {
    const res = await apiFetch(`/api/students/${encodeURIComponent(studentId)}`, { method: "DELETE" });
    if (res.ok) {
      showToast(`Đã xóa sinh viên ${studentId}.`, "info");
      loadStudents();
      loadDashboard();
    }
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function importStudentsCsv(event) {
  const file = event.target.files?.[0];
  if (!file) return;
  const formData = new FormData();
  formData.append("file", file);
  try {
    const res = await fetch("/api/students/import-csv", { method: "POST", body: formData });
    const data = await res.json();
    if (!data.ok) {
      showToast(data.error || "Nhập CSV thất bại.", "danger");
    } else {
      showToast(`Đã nhập ${data.added} sinh viên mới (bỏ qua ${data.skipped} dòng trùng/lỗi) và tạo mã QR tự động!`, "success");
      await loadStudents();
      loadQrHistory();
      loadDashboard();
    }
  } catch (err) {
    showToast(`Lỗi nhập CSV: ${err.message}`, "danger");
  } finally {
    event.target.value = "";
  }
}

function exportStudentsQrZip() {
  const cls = document.getElementById("studentClassFilter")?.value || "";
  const url = cls ? `/api/students/export-qr-zip?class_name=${encodeURIComponent(cls)}` : "/api/students/export-qr-zip";
  window.location.href = url;
  setTimeout(loadQrHistory, 1200);
}

function viewQrCard(studentId) {
  const s = cachedStudents.find((x) => x.student_id === studentId);
  if (!s) return;
  document.getElementById("qrModalTitle").textContent = `Thẻ QR: ${s.full_name} (${s.student_id})`;
  document.getElementById("qrCardPreviewImg").src = `/api/students/${encodeURIComponent(studentId)}/card?t=${Date.now()}`;
  document.getElementById("qrPayloadCode").textContent = s.qr_payload;
  const rawBtn = document.getElementById("btnDownloadRawQr");
  const cardBtn = document.getElementById("btnDownloadCardQr");
  rawBtn.href = `/api/students/${encodeURIComponent(studentId)}/qr?download=1`;
  cardBtn.href = `/api/students/${encodeURIComponent(studentId)}/card?download=1`;
  rawBtn.onclick = () => setTimeout(loadQrHistory, 900);
  cardBtn.onclick = () => setTimeout(loadQrHistory, 900);
  openModal("qrModal");
}

// ==========================================================================
// TAB 3B: QR GENERATION HISTORY
// ==========================================================================
const QR_ACTION_BADGES = {
  CREATE: { text: "Tạo mã QR mới", cls: "on_time" },
  REGENERATE: { text: "Cấp lại mã QR", cls: "late" },
  DOWNLOAD_CARD: { text: "Tải thẻ QR ICTU", cls: "info" },
  DOWNLOAD_QR: { text: "Tải ảnh mã QR", cls: "duplicate" },
  MOBILE_LOOKUP: { text: "Lấy QR qua điện thoại", cls: "info" },
};

function openAdminFallbackModal() {
  document.getElementById("adminFallbackMssv").value = "";
  openModal("adminFallbackModal");
  setTimeout(() => document.getElementById("adminFallbackMssv").focus(), 60);
}

async function submitAdminFallback(event) {
  event.preventDefault();
  const sid = document.getElementById("adminFallbackMssv").value.trim().toUpperCase();
  const reason = document.getElementById("adminFallbackReason").value;
  const sessionCode = document.getElementById("scannerSessionSelect")?.value || null;
  try {
    const res = await apiFetch("/api/attendance/fallback-checkin", {
      method: "POST",
      body: JSON.stringify({ student_id: sid, reason, session_code: sessionCode }),
    });
    if (!res.ok && !res.log) {
      showToast(res.error || "Không tìm thấy sinh viên.", "danger");
      return;
    }
    closeModal("adminFallbackModal");
    renderScanResult(res);
    if (res.arduino && res.arduino.status) renderArduinoWidgets(res.arduino.status);
    loadSessionLiveFeed();
    loadDashboard();
    loadHistory();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

function getQrHistoryParams() {
  const params = new URLSearchParams();
  const q = document.getElementById("qrHistSearch")?.value.trim();
  const action = document.getElementById("qrHistActionFilter")?.value;
  const dFrom = document.getElementById("qrHistDateFrom")?.value;
  const dTo = document.getElementById("qrHistDateTo")?.value;
  if (q) params.set("q", q);
  if (action) params.set("action", action);
  if (dFrom) params.set("date_from", dFrom);
  if (dTo) params.set("date_to", dTo);
  return params;
}

async function loadQrHistory() {
  const tbody = document.getElementById("qrHistoryTableBody");
  if (!tbody) return;
  const params = getQrHistoryParams();
  try {
    const data = await apiFetch(`/api/qr-history?${params.toString()}`);
    const s = data.summary;
    const strip = document.getElementById("qrHistorySummaryStrip");
    if (strip) {
      strip.innerHTML = `
        <span class="summary-chip">Tổng lịch sử QR: <strong>${s.total}</strong></span>
        <span class="badge on_time">Tạo mới: ${s.create}</span>
        <span class="badge late">Cấp lại: ${s.regenerate}</span>
        <span class="badge info">Tải thẻ QR: ${s.download_card}</span>
        <span class="badge duplicate">Tải ảnh QR: ${s.download_qr}</span>
      `;
    }

    if (!data.logs.length) {
      tbody.innerHTML = `<tr><td colspan="9" style="text-align:center;color:#64748b;">Chưa có bản ghi lịch sử tạo mã QR nào</td></tr>`;
      return;
    }

    tbody.innerHTML = data.logs
      .map((lg) => {
        const ab = QR_ACTION_BADGES[lg.action] || { text: lg.action_label || lg.action, cls: "neutral" };
        return `
          <tr>
            <td><strong>${escapeHtml(lg.created_at)}</strong></td>
            <td><code>${escapeHtml(lg.student_id)}</code></td>
            <td><strong>${escapeHtml(lg.full_name)}</strong></td>
            <td>${escapeHtml(lg.class_name)}</td>
            <td><span class="badge ${ab.cls}">${escapeHtml(ab.text)}</span></td>
            <td style="font-size:12.5px;">${escapeHtml(lg.format_type || "-")}</td>
            <td><code style="font-size:11.5px;">${escapeHtml(lg.qr_payload)}</code></td>
            <td style="font-size:12.5px;color:#475569;">${escapeHtml(lg.note || "")}</td>
            <td class="text-right">
              <div class="btn-group" style="justify-content:flex-end;">
                <button class="btn btn-outline btn-sm" onclick="viewQrCard('${escapeHtml(lg.student_id)}')">Xem thẻ</button>
                <button class="btn btn-ghost-danger btn-sm" title="Xóa bản ghi" onclick="deleteQrHistoryLog('${escapeHtml(lg.id)}')">✕</button>
              </div>
            </td>
          </tr>`;
      })
      .join("");
  } catch (err) {
    console.error("loadQrHistory error:", err);
  }
}

async function regenerateQrForSelected() {
  const sid = document.getElementById("qrGenStudentSelect")?.value;
  const note = document.getElementById("qrGenNoteInput")?.value.trim() || "";
  if (!sid) {
    showToast("Vui lòng chọn sinh viên cần cấp lại mã QR.", "warning");
    return;
  }
  try {
    const res = await apiFetch(`/api/students/${encodeURIComponent(sid)}/regenerate-qr`, {
      method: "POST",
      body: JSON.stringify({ note: note || "Cấp lại mã QR mới từ trang Lịch sử tạo QR" }),
    });
    if (res.ok) {
      document.getElementById("qrGenNoteInput").value = "";
      showToast(`Đã tạo / cấp lại mã QR và lưu lịch sử cho ${sid}!`, "success");
      await loadQrHistory();
      viewQrCard(sid);
    }
  } catch (err) {
    showToast(err.message, "danger");
  }
}

function resetQrHistoryFilters() {
  document.getElementById("qrHistSearch").value = "";
  document.getElementById("qrHistActionFilter").value = "";
  document.getElementById("qrHistDateFrom").value = "";
  document.getElementById("qrHistDateTo").value = "";
  loadQrHistory();
}

async function deleteQrHistoryLog(logId) {
  if (!confirm("Xóa bản ghi lịch sử tạo mã QR này?")) return;
  await apiFetch(`/api/qr-history/${encodeURIComponent(logId)}`, { method: "DELETE" });
  showToast("Đã xóa bản ghi lịch sử tạo QR.", "info");
  loadQrHistory();
}

function exportQrHistoryCsv() {
  const params = getQrHistoryParams();
  window.location.href = `/api/qr-history/export/csv?${params.toString()}`;
}

// ==========================================================================
// TAB 4: SESSIONS
// ==========================================================================
async function loadSessions() {
  try {
    const data = await apiFetch("/api/sessions");
    cachedSessions = data.sessions;

    // Update session selectors (Scanner + History)
    const scanSel = document.getElementById("scannerSessionSelect");
    const histSel = document.getElementById("histSessionFilter");

    if (scanSel) {
      const prev = scanSel.value;
      scanSel.innerHTML = data.sessions
        .map(
          (s) =>
            `<option value="${escapeHtml(s.session_code)}">${escapeHtml(s.session_code)} - ${escapeHtml(s.course_name)} (${s.status === "ACTIVE" ? "Đang mở" : "Đã đóng"})</option>`
        )
        .join("");
      const active = data.sessions.find((s) => s.status === "ACTIVE");
      scanSel.value = prev && data.sessions.some((s) => s.session_code === prev) ? prev : active ? active.session_code : data.sessions[0]?.session_code || "";
      onScannerSessionChange();
    }

    if (histSel) {
      const prevH = histSel.value;
      histSel.innerHTML =
        `<option value="">Tất cả buổi học</option>` +
        data.sessions
          .map((s) => `<option value="${escapeHtml(s.session_code)}">${escapeHtml(s.session_code)} - ${escapeHtml(s.course_name)}</option>`)
          .join("");
      histSel.value = prevH;
    }

    const tbody = document.getElementById("sessionsTableBody");
    if (!tbody) return;
    tbody.innerHTML = data.sessions
      .map(
        (s) => `
        <tr>
          <td><code>${escapeHtml(s.session_code)}</code></td>
          <td><strong>${escapeHtml(s.course_name)}</strong><div style="font-size:11.5px;color:#64748b;">GV: ${escapeHtml(s.lecturer)}</div></td>
          <td>${escapeHtml(s.class_name)}<div style="font-size:11.5px;color:#64748b;">Phòng: ${escapeHtml(s.room)}</div></td>
          <td><strong>${escapeHtml(s.date)}</strong><div style="font-size:12px;color:#0066b3;">Bắt đầu: ${escapeHtml(s.start_time)}</div></td>
          <td>≤ ${s.on_time_limit_minutes} phút</td>
          <td>
            <span class="badge on_time">Đúng: ${s.on_time_count}</span>
            <span class="badge late">Muộn: ${s.late_count}</span>
          </td>
          <td><span class="badge ${s.status === "ACTIVE" ? "active" : "closed"}">${s.status === "ACTIVE" ? "ĐANG MỞ" : "ĐÃ ĐÓNG"}</span></td>
          <td class="text-right">
            <div class="btn-group" style="justify-content:flex-end;">
              <button class="btn btn-outline btn-sm" onclick="openSessionRoster('${escapeHtml(s.session_code)}')">Có mặt / Vắng</button>
              ${
                s.status === "ACTIVE"
                  ? `<button class="btn btn-outline btn-sm" onclick="closeSession('${escapeHtml(s.session_code)}')">Đóng buổi</button>`
                  : `<button class="btn btn-primary btn-sm" onclick="activateSession('${escapeHtml(s.session_code)}')">Kích hoạt</button>`
              }
            </div>
          </td>
        </tr>`
      )
      .join("");
  } catch (err) {
    console.error("loadSessions error:", err);
  }
}

function openSessionModal() {
  const now = new Date();
  document.getElementById("sessCode").value = "";
  document.getElementById("sessCourse").value = "";
  document.getElementById("sessClass").value = "CNTT K21A";
  document.getElementById("sessLecturer").value = "TS. Nguyễn Văn Hùng";
  document.getElementById("sessRoom").value = "C5-302";
  document.getElementById("sessDate").value = now.toISOString().slice(0, 10);
  document.getElementById("sessStartTime").value = now.toTimeString().slice(0, 5);
  document.getElementById("sessOnTimeLimit").value = 15;
  document.getElementById("sessActivateNow").checked = true;
  openModal("sessionModal");
}

async function saveSession(event) {
  event.preventDefault();
  const payload = {
    session_code: document.getElementById("sessCode").value.trim(),
    course_name: document.getElementById("sessCourse").value.trim(),
    class_name: document.getElementById("sessClass").value.trim(),
    lecturer: document.getElementById("sessLecturer").value.trim(),
    room: document.getElementById("sessRoom").value.trim(),
    date: document.getElementById("sessDate").value,
    start_time: document.getElementById("sessStartTime").value,
    on_time_limit_minutes: Number(document.getElementById("sessOnTimeLimit").value || 15),
    activate_now: document.getElementById("sessActivateNow").checked,
  };
  try {
    const res = await apiFetch("/api/sessions", { method: "POST", body: JSON.stringify(payload) });
    if (!res.ok) {
      showToast(res.error || "Không thể tạo buổi học.", "danger");
      return;
    }
    closeModal("sessionModal");
    showToast(`Đã tạo buổi học ${res.session.session_code}.`, "success");
    await loadSessions();
    syncSystemStatus();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function activateSession(code) {
  await apiFetch(`/api/sessions/${encodeURIComponent(code)}/activate`, { method: "POST" });
  showToast(`Đã kích hoạt buổi học ${code} để điểm danh.`, "success");
  await loadSessions();
  syncSystemStatus();
}

async function closeSession(code) {
  await apiFetch(`/api/sessions/${encodeURIComponent(code)}/close`, { method: "POST" });
  showToast(`Đã đóng buổi học ${code}.`, "info");
  await loadSessions();
  syncSystemStatus();
}

async function openSessionRoster(code) {
  try {
    const data = await apiFetch(`/api/sessions/${encodeURIComponent(code)}/roster`);
    const sess = data.session;
    const sum = data.summary;
    document.getElementById("rosterModalTitle").textContent = `Chuyên cần: ${sess.course_name} (${sess.session_code})`;
    document.getElementById("rosterModalSub").textContent = `Lớp ${sess.class_name} • Ngày ${sess.date} • Giờ bắt đầu ${sess.start_time}`;
    document.getElementById("rosterSummaryStrip").innerHTML = `
      <span class="summary-chip">Sĩ số đối chiếu: <strong>${sum.total_roster}</strong></span>
      <span class="badge on_time">Đúng giờ: ${sum.on_time}</span>
      <span class="badge late">Đi muộn: ${sum.late}</span>
      <span class="badge invalid">Vắng mặt: ${sum.absent}</span>
      <span class="badge info">Tỷ lệ chuyên cần: ${sum.attendance_rate}%</span>
    `;

    const presentAll = [...data.present_on_time, ...data.present_late];
    const pList = document.getElementById("rosterPresentList");
    pList.innerHTML = presentAll.length
      ? presentAll
          .map(
            (st) => `
            <div class="roster-item">
              <div style="display:flex;align-items:center;gap:10px;">
                ${renderPhotoThumb(st.photo_url, st.full_name)}
                <div>
                  <strong>${escapeHtml(st.full_name)}</strong>
                  <div style="font-size:11.5px;color:#64748b;">${escapeHtml(st.student_id)} • Quét lúc ${escapeHtml(st.scan_clock)}</div>
                </div>
              </div>
              ${renderStatusBadge(st.status)}
            </div>`
          )
          .join("")
      : `<div style="color:#64748b;font-size:13px;padding:12px;">Chưa có sinh viên nào điểm danh.</div>`;

    const aList = document.getElementById("rosterAbsentList");
    aList.innerHTML = data.absent_students.length
      ? data.absent_students
          .map(
            (st) => `
            <div class="roster-item">
              <div>
                <strong>${escapeHtml(st.full_name)}</strong>
                <div style="font-size:11.5px;color:#64748b;">${escapeHtml(st.student_id)} • ${escapeHtml(st.class_name)}</div>
              </div>
              <button class="btn btn-outline btn-sm" onclick="markMakeupAttendance('${escapeHtml(st.qr_payload)}', '${escapeHtml(code)}')">Điểm danh bù</button>
            </div>`
          )
          .join("")
      : `<div style="color:#16a34a;font-size:13px;font-weight:600;padding:12px;">Tuyệt vời! 100% sinh viên lớp đã có mặt.</div>`;

    openModal("rosterModal");
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function markMakeupAttendance(qrPayload, sessionCode) {
  await apiFetch("/api/attendance/scan", {
    method: "POST",
    body: JSON.stringify({
      qr_data: qrPayload,
      session_code: sessionCode,
      scan_method: "MANUAL",
      simulate_late_minutes: 0,
    }),
  });
  showToast("Đã ghi nhận điểm danh bù thành công.", "success");
  openSessionRoster(sessionCode);
  loadSessions();
  loadDashboard();
}

// ==========================================================================
// TAB 5: FULL ATTENDANCE HISTORY & EXPORT
// ==========================================================================
function getHistoryQueryParams() {
  const params = new URLSearchParams();
  const q = document.getElementById("histSearch")?.value.trim();
  const sess = document.getElementById("histSessionFilter")?.value;
  const st = document.getElementById("histStatusFilter")?.value;
  const dFrom = document.getElementById("histDateFrom")?.value;
  const dTo = document.getElementById("histDateTo")?.value;
  if (q) params.set("q", q);
  if (sess) params.set("session_code", sess);
  if (st) params.set("status", st);
  if (dFrom) params.set("date_from", dFrom);
  if (dTo) params.set("date_to", dTo);
  return params;
}

async function loadHistory() {
  const params = getHistoryQueryParams();
  try {
    const data = await apiFetch(`/api/attendance/history?${params.toString()}`);
    const s = data.summary;
    document.getElementById("historySummaryStrip").innerHTML = `
      <span class="summary-chip">Tổng bản ghi: <strong>${s.total}</strong></span>
      <span class="badge on_time">Đúng giờ: ${s.on_time}</span>
      <span class="badge late">Đi muộn: ${s.late}</span>
      <span class="badge duplicate">Đã điểm danh: ${s.duplicate}</span>
      <span class="badge invalid">Không hợp lệ: ${s.invalid}</span>
    `;

    const tbody = document.getElementById("historyTableBody");
    if (!data.logs.length) {
      tbody.innerHTML = `<tr><td colspan="12" style="text-align:center;color:#64748b;">Không có bản ghi lịch sử nào phù hợp bộ lọc</td></tr>`;
      return;
    }

    tbody.innerHTML = data.logs
      .map(
        (lg) => `
        <tr>
          <td>${renderPhotoThumb(lg.photo_url, `${lg.full_name} (${lg.student_id})`)}</td>
          <td><strong>${escapeHtml(lg.scan_time)}</strong></td>
          <td><code>${escapeHtml(lg.session_code)}</code><div style="font-size:11.5px;color:#64748b;">${escapeHtml(lg.course_name)}</div></td>
          <td><code>${escapeHtml(lg.student_id)}</code></td>
          <td><strong>${escapeHtml(lg.full_name)}</strong></td>
          <td>${escapeHtml(lg.class_name)}</td>
          <td>${renderStatusBadge(lg.status)}</td>
          <td>${lg.late_minutes > 0 ? `+${lg.late_minutes}p` : "-"}</td>
          <td><code>${escapeHtml(lg.scan_method)}</code></td>
          <td><code>${escapeHtml(lg.arduino_signal || "-")}</code></td>
          <td style="font-size:12.5px;color:#475569;">${escapeHtml(lg.note || "")}</td>
          <td><button class="btn btn-ghost-danger btn-sm" title="Xóa bản ghi" onclick="deleteHistoryLog('${escapeHtml(lg.id)}')">✕</button></td>
        </tr>`
      )
      .join("");
  } catch (err) {
    console.error("loadHistory error:", err);
  }
}

function resetHistoryFilters() {
  document.getElementById("histSearch").value = "";
  document.getElementById("histSessionFilter").value = "";
  document.getElementById("histStatusFilter").value = "";
  document.getElementById("histDateFrom").value = "";
  document.getElementById("histDateTo").value = "";
  loadHistory();
}

async function deleteHistoryLog(logId) {
  if (!confirm("Xóa bản ghi lịch sử điểm danh này?")) return;
  await apiFetch(`/api/attendance/history/${encodeURIComponent(logId)}`, { method: "DELETE" });
  showToast("Đã xóa bản ghi lịch sử.", "info");
  loadHistory();
  loadDashboard();
}

function exportHistory(type) {
  const params = getHistoryQueryParams();
  const endpoint = type === "excel" ? "/api/attendance/export/excel" : "/api/attendance/export/csv";
  window.location.href = `${endpoint}?${params.toString()}`;
}

// ==========================================================================
// TAB 6: ARDUINO UNO USB SERIAL & MONGODB
// ==========================================================================
async function loadSerialPorts() {
  try {
    const data = await apiFetch("/api/arduino/ports");
    const select = document.getElementById("serialPortSelect");
    const tbody = document.getElementById("detectedPortsBody");

    if (select) {
      if (!data.ports.length) {
        select.innerHTML = `<option value="">-- Không tìm thấy cổng COM / USB Serial --</option>`;
      } else {
        select.innerHTML = data.ports
          .map(
            (p) =>
              `<option value="${escapeHtml(p.device)}">${p.is_arduino_likely ? "⭐ [Uno] " : ""}${escapeHtml(p.device)} — ${escapeHtml(p.description)}</option>`
          )
          .join("");
      }
    }

    if (tbody) {
      if (!data.ports.length) {
        tbody.innerHTML = `<tr><td colspan="4" style="text-align:center;color:#64748b;">Chưa phát hiện cổng COM/USB nào. Hãy cắm cáp USB Arduino Uno vào máy tính.</td></tr>`;
      } else {
        tbody.innerHTML = data.ports
          .map(
            (p) => `
            <tr>
              <td><code>${escapeHtml(p.device)}</code></td>
              <td>
                <strong>${escapeHtml(p.description)}</strong>
                ${p.vid ? `<div style="font-size:11px;color:#64748b;">VID: ${escapeHtml(p.vid)} / PID: ${escapeHtml(p.pid)}</div>` : ""}
              </td>
              <td>
                ${
                  p.connected
                    ? `<span class="badge connected">Đang kết nối</span>`
                    : p.is_arduino_likely
                    ? `<span class="badge info">⭐ Arduino Uno</span>`
                    : `<span class="badge neutral">Cổng khác</span>`
                }
              </td>
              <td class="text-right">
                ${
                  p.connected
                    ? `<button class="btn btn-outline btn-sm" onclick="disconnectArduino()">Ngắt</button>`
                    : `<button class="btn btn-primary btn-sm" onclick="connectPortDirect('${escapeHtml(p.device)}')">Kết nối</button>`
                }
              </td>
            </tr>`
          )
          .join("");
      }
    }
  } catch (err) {
    console.error("loadSerialPorts error:", err);
  }
}

async function autoConnectArduino() {
  const baudrate = Number(document.getElementById("serialBaudSelect")?.value || 9600);
  showToast("Đang tự động quét cổng COM/USB để kết nối Arduino Uno...", "info");
  try {
    const res = await apiFetch("/api/arduino/auto-connect", {
      method: "POST",
      body: JSON.stringify({ baudrate }),
    });
    if (res.arduino) renderArduinoWidgets(res.arduino);
    await loadSerialPorts();
    showToast(res.message || (res.ok ? "Đã kết nối Arduino Uno!" : "Chưa tìm thấy Arduino Uno."), res.ok ? "success" : "warning");
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function toggleAutoConnect(enabled) {
  try {
    const res = await apiFetch("/api/arduino/auto-connect/toggle", {
      method: "POST",
      body: JSON.stringify({ enabled: Boolean(enabled) }),
    });
    if (res.arduino) renderArduinoWidgets(res.arduino);
    showToast(
      enabled
        ? "Đã BẬT chế độ tự động nhận diện cổng COM & kết nối Arduino Uno."
        : "Đã TẮT chế độ tự động nhận diện cổng COM.",
      "info"
    );
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function connectPortDirect(port) {
  const select = document.getElementById("serialPortSelect");
  if (select) select.value = port;
  await connectArduino();
  await loadSerialPorts();
}

async function loadHardwareStatus() {
  try {
    const uno = await apiFetch("/api/arduino/status");
    renderArduinoWidgets(uno);
  } catch (_) {}
}

async function connectArduino() {
  const port = document.getElementById("serialPortSelect").value;
  const baudrate = Number(document.getElementById("serialBaudSelect").value || 9600);
  if (!port) {
    showToast("Không phát hiện cổng USB Arduino Uno. Hãy cắm cáp USB và nhấn Quét cổng.", "warning");
    return;
  }
  showToast(`Đang kết nối Arduino Uno tại ${port}...`, "info");
  try {
    const res = await apiFetch("/api/arduino/connect", {
      method: "POST",
      body: JSON.stringify({ port, baudrate }),
    });
    renderArduinoWidgets(res.arduino);
    if (res.ok) {
      showToast(`Đã kết nối thành công Arduino Uno (${port})!`, "success");
    } else {
      showToast(res.arduino.last_error || "Không thể kết nối Arduino Uno.", "danger");
    }
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function disconnectArduino() {
  const res = await apiFetch("/api/arduino/disconnect", { method: "POST" });
  renderArduinoWidgets(res.arduino);
  showToast("Đã ngắt kết nối Arduino Uno.", "info");
}

async function sendHardwareCommand(command) {
  try {
    const res = await apiFetch("/api/arduino/test", {
      method: "POST",
      body: JSON.stringify({ command }),
    });
    if (res.status) renderArduinoWidgets(res.status);
    const modeLabel = res.delivered ? "Arduino Uno" : "Mô phỏng";
    showToast(`[${modeLabel}] Đã gửi lệnh ${command}`, res.delivered ? "success" : "info");
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function reconnectMongo() {
  const uri = document.getElementById("mongoUriInput").value.trim();
  try {
    const res = await apiFetch("/api/database/reconnect", {
      method: "POST",
      body: JSON.stringify({ uri }),
    });
    renderDatabaseWidgets(res.database);
    showToast(
      res.database.connected_to_mongodb
        ? "Đã kết nối thành công tới MongoDB Server!"
        : "MongoDB chưa khả dụng — đang sử dụng chế độ Local MongoDB tương thích.",
      res.database.connected_to_mongodb ? "success" : "warning"
    );
  } catch (err) {
    showToast(err.message, "danger");
  }
}

// ==========================================================================
// RESET / XÓA LƯỢT ĐIỂM DANH ĐỂ ĐIỂM DANH LẠI
// ==========================================================================
async function resetStudentInSession(sessionCode, studentId) {
  if (!confirm(`Xóa lượt điểm danh của ${studentId} trong buổi ${sessionCode} để điểm danh lại?`)) return;
  try {
    const res = await apiFetch(`/api/attendance/session/${encodeURIComponent(sessionCode)}/student/${encodeURIComponent(studentId)}`, {
      method: "DELETE",
    });
    if (res.ok) {
      showToast(res.message || "Đã xóa lượt quét. Sinh viên có thể quét lại ngay!", "success");
      loadSessionLiveFeed();
      loadDashboard();
      loadHistory();
      loadSessions();
    } else {
      showToast(res.error || "Không có quyền thực hiện.", "danger");
    }
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function resetCurrentSessionAttendance() {
  const code = document.getElementById("scannerSessionSelect")?.value;
  if (!code) return;
  if (!confirm(`Xóa TOÀN BỘ lượt điểm danh của buổi ${code} để điểm danh lại từ đầu?`)) return;
  try {
    const res = await apiFetch(`/api/attendance/session/${encodeURIComponent(code)}/reset`, { method: "DELETE" });
    if (res.ok) {
      showToast(res.message, "success");
      loadSessionLiveFeed();
      loadDashboard();
      loadHistory();
      loadSessions();
    } else {
      showToast(res.error || "Không có quyền thực hiện.", "danger");
    }
  } catch (err) {
    showToast(err.message, "danger");
  }
}

// ==========================================================================
// TAB 5B: CÀI ĐẶT THỜI GIAN ĐIỂM DANH (ADMIN)
// ==========================================================================
let timeSettingsSessions = [];

async function loadTimeSettings() {
  try {
    const data = await apiFetch("/api/settings/time");
    timeSettingsSessions = data.sessions || [];
    const sel = document.getElementById("tsSessionSelect");
    if (sel) {
      sel.innerHTML = timeSettingsSessions
        .map(
          (s) =>
            `<option value="${escapeHtml(s.session_code)}">${escapeHtml(s.session_code)} — ${escapeHtml(s.course_name)} (${escapeHtml(s.class_name)})${s.status === "ACTIVE" ? " [ĐANG MỞ]" : ""}</option>`
        )
        .join("");
      if (data.active_session) {
        sel.value = data.active_session.session_code;
      }
      onTimeSettingSessionSelect();
    }

    const cfg = data.config || {};
    document.getElementById("tsDefaultOnTime").value = cfg.default_on_time_limit_minutes || 15;
    document.getElementById("tsDefaultLate").value = cfg.default_late_limit_minutes || 60;
    document.getElementById("tsCapturePhoto").checked = cfg.capture_photo_enabled !== false;
    document.getElementById("tsUpdatedAt").textContent = cfg.updated_at || "---";
    document.getElementById("tsUpdatedBy").textContent = cfg.updated_by || "admin";
  } catch (err) {
    showToast(err.message, "danger");
  }
}

function onTimeSettingSessionSelect() {
  const code = document.getElementById("tsSessionSelect")?.value;
  const sess = timeSettingsSessions.find((s) => s.session_code === code);
  if (!sess) return;
  document.getElementById("tsDate").value = sess.date || "";
  document.getElementById("tsStartTime").value = sess.start_time || "";
  document.getElementById("tsOnTimeLimit").value = sess.on_time_limit_minutes || 15;
  document.getElementById("tsLateLimit").value = sess.late_limit_minutes || 60;
}

function setStartTimeToNow() {
  const now = new Date();
  document.getElementById("tsDate").value = now.toISOString().slice(0, 10);
  document.getElementById("tsStartTime").value = now.toTimeString().slice(0, 5);
  showToast("Đã đặt ngày & giờ bắt đầu bằng thời điểm hiện tại. Nhấn Lưu để áp dụng!", "info");
}

async function saveTimeSettings(event) {
  event.preventDefault();
  const payload = {
    session_code: document.getElementById("tsSessionSelect").value,
    date: document.getElementById("tsDate").value,
    start_time: document.getElementById("tsStartTime").value,
    on_time_limit_minutes: Number(document.getElementById("tsOnTimeLimit").value || 15),
    late_limit_minutes: Number(document.getElementById("tsLateLimit").value || 60),
    default_on_time_limit_minutes: Number(document.getElementById("tsDefaultOnTime").value || 15),
    default_late_limit_minutes: Number(document.getElementById("tsDefaultLate").value || 60),
    capture_photo_enabled: document.getElementById("tsCapturePhoto").checked,
  };
  try {
    const res = await apiFetch("/api/settings/time", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      showToast(res.error || "Không thể lưu cài đặt.", "danger");
      return;
    }
    showToast(res.message, "success");
    await loadTimeSettings();
    loadSessions();
    syncSystemStatus();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function resetSelectedTimeSession() {
  const code = document.getElementById("tsSessionSelect")?.value;
  if (!code) return;
  if (!confirm(`Xóa toàn bộ lượt điểm danh của buổi ${code} để điểm danh lại từ đầu?`)) return;
  const res = await apiFetch(`/api/attendance/session/${encodeURIComponent(code)}/reset`, { method: "DELETE" });
  if (res.ok) {
    showToast(res.message, "success");
    loadDashboard();
    loadSessions();
    loadHistory();
  }
}

// ==========================================================================
// TAB 5C: QUẢN LÝ TÀI KHOẢN & PHÂN QUYỀN (ADMIN / USER)
// ==========================================================================
async function loadUsers() {
  const tbody = document.getElementById("usersTableBody");
  if (!tbody) return;
  try {
    const data = await apiFetch("/api/users");
    cachedUsers = data.users || [];
    tbody.innerHTML = cachedUsers
      .map(
        (u) => `
        <tr>
          <td><code>${escapeHtml(u.username)}</code></td>
          <td><strong>${escapeHtml(u.full_name)}</strong></td>
          <td>${escapeHtml(u.department || "-")}</td>
          <td><span class="badge ${u.role === "ADMIN" ? "on_time" : "info"}">${escapeHtml(u.role)}</span></td>
          <td><span class="badge ${u.active ? "connected" : "invalid"}">${u.active ? "Đang hoạt động" : "Đang khóa"}</span></td>
          <td style="font-size:12px;color:#64748b;">${escapeHtml(u.created_at || "")}</td>
          <td class="text-right">
            <div class="btn-group" style="justify-content:flex-end;">
              <button class="btn btn-outline btn-sm" onclick="openEditUser('${escapeHtml(u.username)}')">Sửa / Đổi quyền</button>
              <button class="btn btn-outline btn-sm" onclick="toggleUserActive('${escapeHtml(u.username)}', ${!u.active})">${u.active ? "Khóa" : "Mở khóa"}</button>
              ${
                currentUser && u.username === currentUser.username
                  ? ""
                  : `<button class="btn btn-ghost-danger btn-sm" onclick="deleteUserAccount('${escapeHtml(u.username)}')">Xóa</button>`
              }
            </div>
          </td>
        </tr>`
      )
      .join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:#dc2626;">${escapeHtml(err.message)}</td></tr>`;
  }
}

function openUserModal() {
  document.getElementById("userModalTitle").textContent = "Tạo tài khoản mới";
  document.getElementById("usrEditMode").value = "0";
  document.getElementById("usrUsername").value = "";
  document.getElementById("usrUsername").disabled = false;
  document.getElementById("usrFullName").value = "";
  document.getElementById("usrPassword").value = "";
  document.getElementById("usrPassword").required = true;
  document.getElementById("usrPassHint").textContent = "*";
  document.getElementById("usrRole").value = "USER";
  document.getElementById("usrDept").value = "Khoa Công nghệ thông tin";
  openModal("userModal");
}

function openEditUser(username) {
  const u = cachedUsers.find((x) => x.username === username);
  if (!u) return;
  document.getElementById("userModalTitle").textContent = `Cập nhật tài khoản: ${u.username}`;
  document.getElementById("usrEditMode").value = "1";
  document.getElementById("usrUsername").value = u.username;
  document.getElementById("usrUsername").disabled = true;
  document.getElementById("usrFullName").value = u.full_name;
  document.getElementById("usrPassword").value = "";
  document.getElementById("usrPassword").required = false;
  document.getElementById("usrPassHint").textContent = "(để trống nếu không đổi)";
  document.getElementById("usrRole").value = u.role;
  document.getElementById("usrDept").value = u.department || "";
  openModal("userModal");
}

async function saveUserAccount(event) {
  event.preventDefault();
  const isEdit = document.getElementById("usrEditMode").value === "1";
  const username = document.getElementById("usrUsername").value.trim().toLowerCase();
  const payload = {
    username,
    full_name: document.getElementById("usrFullName").value.trim(),
    role: document.getElementById("usrRole").value,
    department: document.getElementById("usrDept").value.trim(),
  };
  const pwd = document.getElementById("usrPassword").value;
  if (pwd) payload.password = pwd;

  try {
    const url = isEdit ? `/api/users/${encodeURIComponent(username)}` : "/api/users";
    const method = isEdit ? "PUT" : "POST";
    const res = await apiFetch(url, { method, body: JSON.stringify(payload) });
    if (!res.ok) {
      showToast(res.error || "Không thể lưu tài khoản.", "danger");
      return;
    }
    closeModal("userModal");
    showToast(isEdit ? `Đã cập nhật tài khoản ${username}.` : `Đã tạo tài khoản ${username} (${payload.role}).`, "success");
    loadUsers();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function toggleUserActive(username, nextActive) {
  try {
    const res = await apiFetch(`/api/users/${encodeURIComponent(username)}`, {
      method: "PUT",
      body: JSON.stringify({ active: nextActive }),
    });
    if (!res.ok) {
      showToast(res.error || "Không thể thay đổi trạng thái.", "danger");
      return;
    }
    showToast(nextActive ? `Đã mở khóa tài khoản ${username}.` : `Đã khóa tài khoản ${username}.`, "info");
    loadUsers();
  } catch (err) {
    showToast(err.message, "danger");
  }
}

async function deleteUserAccount(username) {
  if (!confirm(`Xóa vĩnh viễn tài khoản '${username}'?`)) return;
  try {
    const res = await apiFetch(`/api/users/${encodeURIComponent(username)}`, { method: "DELETE" });
    if (res.ok) {
      showToast(`Đã xóa tài khoản ${username}.`, "info");
      loadUsers();
    } else {
      showToast(res.error || "Không thể xóa tài khoản.", "danger");
    }
  } catch (err) {
    showToast(err.message, "danger");
  }
}
