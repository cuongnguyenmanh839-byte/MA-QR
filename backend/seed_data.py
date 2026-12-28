from datetime import datetime, timedelta

from werkzeug.security import generate_password_hash

from backend.database import DatabaseManager
from backend.qr_service import build_qr_payload


def seed_initial_data(db: DatabaseManager) -> None:
    """
    Khởi tạo dữ liệu mẫu sinh viên ICTU, buổi học, lịch sử điểm danh,
    lịch sử tạo QR và tài khoản phân quyền (Admin / User).
    """
    _seed_users_and_settings_if_empty(db)
    if db.students.count_documents({}) > 0:
        _seed_qr_generation_history_if_empty(db)
        return

    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    yesterday_str = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    two_days_ago_str = (now - timedelta(days=2)).strftime("%Y-%m-%d")
    three_days_ago_str = (now - timedelta(days=3)).strftime("%Y-%m-%d")

    sample_students = [
        ("DTC225480201001", "Nguyễn Minh Quân", "CNTT K21A", "Công nghệ thông tin", "quan.nm@ictu.edu.vn", "0912345601"),
        ("DTC225480201002", "Trần Thị Thu Trang", "CNTT K21A", "Công nghệ thông tin", "trang.ttt@ictu.edu.vn", "0912345602"),
        ("DTC225480201003", "Lê Hoàng Nam", "CNTT K21A", "Công nghệ thông tin", "nam.lh@ictu.edu.vn", "0912345603"),
        ("DTC225480201004", "Phạm Gia Bảo", "CNTT K21A", "Công nghệ thông tin", "bao.pg@ictu.edu.vn", "0912345604"),
        ("DTC225480201005", "Hoàng Thị Mai Anh", "CNTT K21A", "Công nghệ thông tin", "anh.htm@ictu.edu.vn", "0912345605"),
        ("DTC225480201006", "Đỗ Đức Mạnh", "KTPM K21B", "Kỹ thuật phần mềm", "manh.dd@ictu.edu.vn", "0912345606"),
        ("DTC225480201007", "Vũ Ngọc Diệp", "KTPM K21B", "Kỹ thuật phần mềm", "diep.vn@ictu.edu.vn", "0912345607"),
        ("DTC225480201008", "Bùi Quang Huy", "KTPM K21B", "Kỹ thuật phần mềm", "huy.bq@ictu.edu.vn", "0912345608"),
        ("DTC225480201009", "Ngô Phương Thảo", "ATTT K21A", "An toàn thông tin", "thao.np@ictu.edu.vn", "0912345609"),
        ("DTC225480201010", "Đặng Tiến Đạt", "ATTT K21A", "An toàn thông tin", "dat.dt@ictu.edu.vn", "0912345610"),
        ("DTC225480201011", "Lý Hải Yến", "KHMT K21A", "Khoa học máy tính", "yen.lh@ictu.edu.vn", "0912345611"),
        ("DTC225480201012", "Tạ Công Minh", "KHMT K21A", "Khoa học máy tính", "minh.tc@ictu.edu.vn", "0912345612"),
    ]

    student_docs = []
    for sid, name, cls, faculty, email, phone in sample_students:
        student_docs.append(
            {
                "student_id": sid,
                "full_name": name,
                "class_name": cls,
                "faculty": faculty,
                "email": email,
                "phone": phone,
                "qr_payload": build_qr_payload(sid),
                "active": True,
                "created_at": (now - timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    db.students.insert_many(student_docs)

    # Tạo 4 buổi học (1 buổi đang mở hôm nay + 3 buổi lịch sử gần đây)
    active_start = (now - timedelta(minutes=5)).strftime("%H:%M")
    sessions = [
        {
            "session_code": "ICTU-IOT-04",
            "course_name": "Hệ thống nhúng & IoT ứng dụng",
            "class_name": "CNTT K21A",
            "lecturer": "TS. Nguyễn Văn Hùng",
            "room": "C5-302",
            "date": today_str,
            "start_time": active_start,
            "on_time_limit_minutes": 15,
            "late_limit_minutes": 60,
            "status": "ACTIVE",
            "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        },
        {
            "session_code": "ICTU-PY-03",
            "course_name": "Lập trình Python nâng cao",
            "class_name": "KTPM K21B",
            "lecturer": "ThS. Trần Minh Đức",
            "room": "C1-204",
            "date": yesterday_str,
            "start_time": "07:30",
            "on_time_limit_minutes": 15,
            "late_limit_minutes": 45,
            "status": "CLOSED",
            "created_at": f"{yesterday_str} 07:15:00",
        },
        {
            "session_code": "ICTU-DB-02",
            "course_name": "Cơ sở dữ liệu NoSQL & MongoDB",
            "class_name": "ATTT K21A",
            "lecturer": "ThS. Lê Thu Hà",
            "room": "C2-401",
            "date": two_days_ago_str,
            "start_time": "13:30",
            "on_time_limit_minutes": 15,
            "late_limit_minutes": 45,
            "status": "CLOSED",
            "created_at": f"{two_days_ago_str} 13:15:00",
        },
        {
            "session_code": "ICTU-AI-01",
            "course_name": "Thị giác máy tính & Xử lý ảnh",
            "class_name": "KHMT K21A",
            "lecturer": "TS. Phạm Quốc Việt",
            "room": "C5-501",
            "date": three_days_ago_str,
            "start_time": "09:30",
            "on_time_limit_minutes": 15,
            "late_limit_minutes": 45,
            "status": "CLOSED",
            "created_at": f"{three_days_ago_str} 09:15:00",
        },
    ]
    db.sessions.insert_many(sessions)

    # Tạo dữ liệu lịch sử điểm danh phong phú qua nhiều ngày
    student_map = {s["student_id"]: s for s in student_docs}

    def make_log(session_code, course_name, sid, scan_date, scan_clock, status, late_min, method="CAMERA", note=""):
        st = student_map.get(sid)
        return {
            "session_code": session_code,
            "course_name": course_name,
            "student_id": sid if st else "UNKNOWN",
            "full_name": st["full_name"] if st else "Mã QR không hợp lệ",
            "class_name": st["class_name"] if st else "---",
            "scan_time": f"{scan_date} {scan_clock}",
            "scan_date": scan_date,
            "scan_clock": scan_clock,
            "status": status,
            "late_minutes": late_min,
            "scan_method": method,
            "arduino_signal": status,
            "arduino_delivered": True,
            "note": note,
        }

    history_logs = [
        # Hôm nay (ICTU-IOT-04) - vài sinh viên đã quét sẵn
        make_log("ICTU-IOT-04", "Hệ thống nhúng & IoT ứng dụng", "DTC225480201001", today_str, (now - timedelta(minutes=4)).strftime("%H:%M:%S"), "ON_TIME", 0, "CAMERA", "Điểm danh hợp lệ (Đúng giờ)"),
        make_log("ICTU-IOT-04", "Hệ thống nhúng & IoT ứng dụng", "DTC225480201002", today_str, (now - timedelta(minutes=3)).strftime("%H:%M:%S"), "ON_TIME", 0, "CAMERA", "Điểm danh hợp lệ (Đúng giờ)"),
        make_log("ICTU-IOT-04", "Hệ thống nhúng & IoT ứng dụng", "DTC225480201003", today_str, (now - timedelta(minutes=2)).strftime("%H:%M:%S"), "LATE", 18, "CAMERA", "Điểm danh muộn 18 phút"),

        # Hôm qua (ICTU-PY-03)
        make_log("ICTU-PY-03", "Lập trình Python nâng cao", "DTC225480201001", yesterday_str, "07:24:12", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-PY-03", "Lập trình Python nâng cao", "DTC225480201002", yesterday_str, "07:26:45", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-PY-03", "Lập trình Python nâng cao", "DTC225480201004", yesterday_str, "07:29:03", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-PY-03", "Lập trình Python nâng cao", "DTC225480201006", yesterday_str, "07:33:19", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-PY-03", "Lập trình Python nâng cao", "DTC225480201007", yesterday_str, "07:49:10", "LATE", 19, "CAMERA", "Điểm danh muộn 19 phút"),
        make_log("ICTU-PY-03", "Lập trình Python nâng cao", "DTC225480201008", yesterday_str, "07:54:22", "LATE", 24, "CAMERA", "Điểm danh muộn 24 phút"),
        make_log("ICTU-PY-03", "Lập trình Python nâng cao", "DTC225480201006", yesterday_str, "07:55:01", "DUPLICATE", 0, "CAMERA", "Sinh viên đã điểm danh trong buổi học này"),
        make_log("ICTU-PY-03", "Lập trình Python nâng cao", "INVALID_QR", yesterday_str, "07:57:30", "INVALID", 0, "CAMERA", "Chữ ký xác thực mã QR không hợp lệ"),

        # 2 ngày trước (ICTU-DB-02)
        make_log("ICTU-DB-02", "Cơ sở dữ liệu NoSQL & MongoDB", "DTC225480201005", two_days_ago_str, "13:21:14", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-DB-02", "Cơ sở dữ liệu NoSQL & MongoDB", "DTC225480201009", two_days_ago_str, "13:25:40", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-DB-02", "Cơ sở dữ liệu NoSQL & MongoDB", "DTC225480201010", two_days_ago_str, "13:28:55", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-DB-02", "Cơ sở dữ liệu NoSQL & MongoDB", "DTC225480201011", two_days_ago_str, "13:34:18", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-DB-02", "Cơ sở dữ liệu NoSQL & MongoDB", "DTC225480201012", two_days_ago_str, "13:52:09", "LATE", 22, "CAMERA", "Điểm danh muộn 22 phút"),
        make_log("ICTU-DB-02", "Cơ sở dữ liệu NoSQL & MongoDB", "DTC225480201003", two_days_ago_str, "13:58:41", "LATE", 28, "CAMERA", "Điểm danh muộn 28 phút"),

        # 3 ngày trước (ICTU-AI-01)
        make_log("ICTU-AI-01", "Thị giác máy tính & Xử lý ảnh", "DTC225480201001", three_days_ago_str, "09:20:05", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-AI-01", "Thị giác máy tính & Xử lý ảnh", "DTC225480201004", three_days_ago_str, "09:23:17", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-AI-01", "Thị giác máy tính & Xử lý ảnh", "DTC225480201007", three_days_ago_str, "09:27:49", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-AI-01", "Thị giác máy tính & Xử lý ảnh", "DTC225480201011", three_days_ago_str, "09:31:02", "ON_TIME", 0, "CAMERA", "Điểm danh đúng giờ"),
        make_log("ICTU-AI-01", "Thị giác máy tính & Xử lý ảnh", "DTC225480201012", three_days_ago_str, "09:49:33", "LATE", 19, "CAMERA", "Điểm danh muộn 19 phút"),
        make_log("ICTU-AI-01", "Thị giác máy tính & Xử lý ảnh", "INVALID_QR", three_days_ago_str, "09:53:12", "INVALID", 0, "IMAGE", "Định dạng mã QR không thuộc hệ thống ICTU"),
    ]
    db.attendance_logs.insert_many(history_logs)
    _seed_qr_generation_history_if_empty(db)
    db.persist_if_local()


def _seed_qr_generation_history_if_empty(db: DatabaseManager) -> None:
    """Khởi tạo dữ liệu lịch sử tạo mã QR cho các sinh viên hiện có nếu chưa có bản ghi nào."""
    if db.qr_generation_logs.count_documents({}) > 0:
        return

    now = datetime.now()
    students = list(db.students.find({}).sort("student_id", 1))
    if not students:
        return

    qr_logs = []
    for idx, st in enumerate(students):
        created_dt = now - timedelta(days=5, minutes=(len(students) - idx) * 3)
        qr_logs.append(
            {
                "student_id": st["student_id"],
                "full_name": st["full_name"],
                "class_name": st["class_name"],
                "faculty": st.get("faculty", "Công nghệ thông tin"),
                "qr_payload": st.get("qr_payload", build_qr_payload(st["student_id"])),
                "action": "CREATE",
                "action_label": "Tạo mã QR mới",
                "format_type": "QR + Thẻ sinh viên ICTU",
                "created_by": "Hệ thống (Khởi tạo)",
                "created_date": created_dt.strftime("%Y-%m-%d"),
                "created_at": created_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "note": "Cấp mã QR định danh ký số HMAC-SHA256 ban đầu",
            }
        )

    # Thêm một vài bản ghi tải thẻ & cấp lại mã QR gần đây
    if len(students) >= 3:
        t1 = now - timedelta(days=1, hours=2)
        t2 = now - timedelta(hours=3, minutes=15)
        t3 = now - timedelta(minutes=35)
        qr_logs.extend(
            [
                {
                    "student_id": students[0]["student_id"],
                    "full_name": students[0]["full_name"],
                    "class_name": students[0]["class_name"],
                    "faculty": students[0].get("faculty", ""),
                    "qr_payload": students[0]["qr_payload"],
                    "action": "DOWNLOAD_CARD",
                    "action_label": "Tải thẻ QR ICTU",
                    "format_type": "PNG (Thẻ QR ICTU)",
                    "created_by": "Quản trị viên",
                    "created_date": t1.strftime("%Y-%m-%d"),
                    "created_at": t1.strftime("%Y-%m-%d %H:%M:%S"),
                    "note": "Xuất thẻ điểm danh QR để in cho sinh viên",
                },
                {
                    "student_id": students[1]["student_id"],
                    "full_name": students[1]["full_name"],
                    "class_name": students[1]["class_name"],
                    "faculty": students[1].get("faculty", ""),
                    "qr_payload": students[1]["qr_payload"],
                    "action": "DOWNLOAD_QR",
                    "action_label": "Tải ảnh mã QR",
                    "format_type": "PNG (Mã QR có logo ICTU)",
                    "created_by": "Quản trị viên",
                    "created_date": t2.strftime("%Y-%m-%d"),
                    "created_at": t2.strftime("%Y-%m-%d %H:%M:%S"),
                    "note": "Tải file ảnh mã QR riêng",
                },
                {
                    "student_id": students[2]["student_id"],
                    "full_name": students[2]["full_name"],
                    "class_name": students[2]["class_name"],
                    "faculty": students[2].get("faculty", ""),
                    "qr_payload": students[2]["qr_payload"],
                    "action": "REGENERATE",
                    "action_label": "Cấp lại mã QR",
                    "format_type": "QR + Thẻ sinh viên ICTU",
                    "created_by": "Quản trị viên",
                    "created_date": t3.strftime("%Y-%m-%d"),
                    "created_at": t3.strftime("%Y-%m-%d %H:%M:%S"),
                    "note": "Tạo lại ảnh thẻ QR mới theo yêu cầu sinh viên",
                },
            ]
        )

    db.qr_generation_logs.insert_many(qr_logs)
    db.persist_if_local()


def _seed_users_and_settings_if_empty(db: DatabaseManager) -> None:
    """Khởi tạo tài khoản phân quyền Admin / User và cấu hình thời gian mặc định."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    changed = False

    if db.users.count_documents({}) == 0:
        db.users.insert_many(
            [
                {
                    "username": "admin",
                    "password_hash": generate_password_hash("admin123"),
                    "full_name": "Quản trị viên Hệ thống (Admin)",
                    "role": "ADMIN",
                    "department": "Phòng Đào tạo — ICTU",
                    "active": True,
                    "created_at": now_str,
                },
                {
                    "username": "giangvien",
                    "password_hash": generate_password_hash("123456"),
                    "full_name": "Giảng viên Điểm danh (User)",
                    "role": "USER",
                    "department": "Khoa Công nghệ thông tin",
                    "active": True,
                    "created_at": now_str,
                },
            ]
        )
        changed = True

    if db.settings.count_documents({"key": "attendance_config"}) == 0:
        db.settings.insert_one(
            {
                "key": "attendance_config",
                "default_on_time_limit_minutes": 15,
                "default_late_limit_minutes": 60,
                "capture_photo_enabled": True,
                "updated_at": now_str,
                "updated_by": "admin",
            }
        )
        changed = True

    if changed:
        db.persist_if_local()
