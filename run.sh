#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
echo "=========================================================="
echo "  ICTU - HỆ THỐNG ĐIỂM DANH SINH VIÊN TỰ ĐỘNG QR CODE"
echo "  Truy cập giao diện tại: http://localhost:5000"
echo "=========================================================="
./.venv/bin/python app.py
