# Hệ thống Điểm danh Sinh viên Tự động sử dụng Mã QR Code (ICTU)

Dự án thiết kế và xây dựng hệ thống điểm danh sinh viên tự động sử dụng **Mã QR Code**, kết hợp **Python (Flask)**, **Cơ sở dữ liệu MongoDB**, và **Vi điều khiển Arduino Uno** (giao tiếp USB Serial điều khiển **LED Xanh**, **LED Đỏ** và **Còi Buzzer**).

Giao diện được thiết kế đồng bộ theo tông màu xanh dương học thuật và logo của **Trường Đại học Công nghệ Thông tin và Truyền thông (ICTU)**.

---

## 1. Cấu trúc thư mục dự án

```text
Qr/
├── app.py                              # Máy chủ Flask & toàn bộ REST API
├── config.py                           # Cấu hình MongoDB, Serial, QR Secret
├── requirements.txt                    # Danh sách thư viện Python
├── run.sh                              # Script khởi chạy nhanh
├── arduino/
│   └── qr_attendance_uno/
│       └── qr_attendance_uno.ino       # Firmware Arduino Uno (LED Xanh, LED Đỏ, Còi Buzzer)
├── backend/
│   ├── database.py                     # Quản lý MongoDB (tự động fallback lưu JSON nếu chưa chạy mongod)
│   ├── qr_service.py                   # Tạo & xác thực mã QR ký số HMAC-SHA256, xuất thẻ QR ICTU
│   ├── serial_controller.py            # Điều khiển cổng USB Serial kết nối Arduino Uno
│   └── seed_data.py                    # Dữ liệu mẫu sinh viên ICTU, buổi học & lịch sử nhiều ngày
├── templates/
│   └── index.html                      # Giao diện web đầy đủ chức năng
└── static/
    ├── img/ictu-logo.png               # Logo trường ICTU
    ├── css/style.css                   # Giao diện tông màu xanh ICTU hài hòa
    ├── js/app.js                       # Xử lý giao diện, Camera QR, Biểu đồ, Serial Monitor
    └── vendor/                         # Thư viện offline (Chart.js, html5-qrcode)
```

---

## 2. Chức năng chính

1. **Tổng quan & Thống kê**:
   - Thẻ KPI tổng sinh viên, số lượt đúng giờ, đi muộn, cảnh báo/không hợp lệ và tỷ lệ đúng giờ.
   - Biểu đồ cột theo ngày và biểu đồ tròn tỷ lệ trạng thái điểm danh.
2. **Điểm danh QR trực tiếp**:
   - Quét mã QR trực tiếp bằng **Camera (Webcam)**, tải **ảnh chứa mã QR**, nhập tay hoặc dùng bộ **mô phỏng quét nhanh**.
   - Xác thực định dạng & chữ ký **HMAC-SHA256** chống giả mạo mã QR.
   - Tự động đối chiếu thời gian bắt đầu buổi học để phân loại: **Đúng giờ (`ON_TIME`)**, **Đi muộn (`LATE`)**, **Đã điểm danh (`DUPLICATE`)**, **Không hợp lệ (`INVALID`)**.
3. **Quản lý Sinh viên & Cấp mã QR riêng**:
   - Thêm, sửa, xóa, tìm kiếm, lọc theo lớp.
   - Tự động sinh mã QR có logo ICTU ở giữa và **Thẻ Điểm danh QR ICTU** để xem trước / tải ảnh PNG.
4. **Quản lý Buổi học / Ca điểm danh**:
   - Tạo buổi học, thiết lập giờ bắt đầu và thời gian cho phép đúng giờ (ví dụ: 15 phút), kích hoạt hoặc đóng buổi học.
5. **Lịch sử điểm danh đầy đủ & Xuất báo cáo**:
   - Lọc theo từ khóa, buổi học, trạng thái, khoảng ngày.
   - Xuất file **Excel (`.xlsx`)** có định dạng tiêu đề ICTU và màu trạng thái, hoặc xuất **CSV**.
6. **Kết nối Arduino Uno & Kiểm tra phần cứng**:
   - Hiển thị **trạng thái kết nối Arduino Uno** ngay trên thanh tiêu đề, thanh bên và tab phần cứng.
   - Quét cổng USB Serial (`COM`, `/dev/ttyACM0`, `/dev/ttyUSB0`), chọn tốc độ Baud (`9600`), kết nối / ngắt kết nối, gửi lệnh kiểm tra **LED Xanh**, **LED Đỏ**, **Còi Buzzer**, xem nhật ký `TX/RX` trực tiếp.

---

## 3. Sơ đồ đấu nối phần cứng Arduino Uno

| Linh kiện | Chân Arduino Uno | Ghi chú đấu nối |
| :--- | :--- | :--- |
| **LED Xanh lá** | `D8` và `GND` | Nối tiếp điện trở hạn dòng `220Ω` với chân Anode (`+`) |
| **LED Đỏ** | `D9` và `GND` | Nối tiếp điện trở hạn dòng `220Ω` với chân Anode (`+`) |
| **Còi Buzzer 5V** | `D10` và `GND` | Chân `+` nối `D10`, chân `-` nối `GND` |
| **Cáp USB-B** | Cổng USB máy tính | Giao tiếp USB Serial tốc độ `9600 bps` |

### Nạp chương trình cho Arduino Uno:
1. Mở file `arduino/qr_attendance_uno/qr_attendance_uno.ino` bằng **Arduino IDE**.
2. Chọn Board: **Arduino Uno** và chọn đúng cổng **Port**.
3. Nhấn **Upload** để nạp firmware.
4. Trên giao diện web, mở mục **Kết nối Arduino Uno** → nhấn **Quét cổng** → chọn cổng Arduino → nhấn **Kết nối Arduino Uno**.

---

## 4. Hướng dẫn cài đặt và khởi chạy

### Cách 1: Chạy nhanh (đã cài sẵn môi trường `.venv`)
```bash
cd /home/pi/Desktop/Qr
chmod +x run.sh
./run.sh
```

### Cách 2: Cài đặt trên máy mới
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Sau khi khởi chạy, mở trình duyệt tại địa chỉ:
- **http://localhost:5000**

> **Lưu ý về MongoDB**: Nếu máy tính đã cài và bật dịch vụ `mongod` (`mongodb://localhost:27017/`), hệ thống tự động kết nối trực tiếp tới MongoDB Server. Nếu chưa cài `mongod`, hệ thống tự động chuyển sang chế độ tương thích MongoDB lưu cục bộ (`data/local_mongo_snapshot.json`) để vẫn chạy đầy đủ mọi chức năng.
