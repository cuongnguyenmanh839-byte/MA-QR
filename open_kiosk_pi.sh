#!/usr/bin/env bash
# Mở giao diện Màn hình Điểm danh Rời (Kiosk) toàn màn hình ngay trên màn hình gắn liền Raspberry Pi
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export WAYLAND_DISPLAY="wayland-0"
export DISPLAY=":0"

URL="http://localhost:5000/kiosk"
echo "Đang mở Màn hình Điểm danh Rời (Kiosk) tại $URL trên màn hình Raspberry Pi..."

nohup chromium \
  --kiosk \
  --noerrdialogs \
  --disable-infobars \
  --check-for-update-interval=31536000 \
  --autoplay-policy=no-user-gesture-required \
  "$URL" >/dev/null 2>&1 &
