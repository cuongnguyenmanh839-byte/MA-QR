#!/usr/bin/env bash
# Script khởi động 1 chạm cho Hệ thống Điểm danh QR Code - ICTU
# Tham số tùy chọn:
#   ./start_project.sh        -> Khởi động server & mở Giao diện Quản trị Web
#   ./start_project.sh kiosk  -> Khởi động server & mở Màn hình Điểm danh Rời (Kiosk toàn màn hình)

set -e
PROJECT_DIR="/home/pi/Desktop/Qr"
MODE="${1:-web}"
LOG_FILE="$PROJECT_DIR/data/server.log"

export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
export DISPLAY="${DISPLAY:-:0}"

mkdir -p "$PROJECT_DIR/data"

# 1. Kiểm tra server đã chạy trên cổng 5000 chưa; nếu chưa thì khởi động nền
if ! curl -fsS http://127.0.0.1:5000/api/system/status >/dev/null 2>&1; then
  cd "$PROJECT_DIR"
  nohup "$PROJECT_DIR/.venv/bin/python" "$PROJECT_DIR/app.py" >"$LOG_FILE" 2>&1 &
  # Đợi server sẵn sàng (tối đa 12 giây)
  for _ in $(seq 1 24); do
    if curl -fsS http://127.0.0.1:5000/api/system/status >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
fi

# 2. Mở giao diện tương ứng bằng Chromium
if [ "$MODE" = "kiosk" ]; then
  nohup chromium \
    --kiosk \
    --noerrdialogs \
    --disable-infobars \
    --check-for-update-interval=31536000 \
    --autoplay-policy=no-user-gesture-required \
    "http://localhost:5000/kiosk" >/dev/null 2>&1 &
else
  nohup chromium "http://localhost:5000" >/dev/null 2>&1 &
fi
