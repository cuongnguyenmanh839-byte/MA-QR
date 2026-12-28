#!/usr/bin/env bash
# Cấp quyền 1 lần duy nhất để Python mở được cổng 80 (gõ thẳng IP như 192.168.1.5 không cần :5000)
set -e
PY_BIN="$(readlink -f /home/pi/Desktop/Qr/.venv/bin/python)"
echo "Đang cấp quyền mở cổng 80 cho: $PY_BIN"
sudo setcap 'cap_net_bind_service=+ep' "$PY_BIN"
echo "Hoàn tất! Đang khởi động lại máy chủ ICTU..."
pkill -f "Qr/app[.]py" 2>/dev/null || true
sleep 1
nohup /home/pi/Desktop/Qr/.venv/bin/python /home/pi/Desktop/Qr/app.py >/home/pi/Desktop/Qr/data/server.log 2>&1 &
sleep 2
echo "Đã xong! Từ giờ bạn chỉ cần gõ thẳng địa chỉ IP (VD: http://192.168.1.5) là vào được ngay!"
