import base64
import csv
import io
import os
import socket
import subprocess
import uuid
import zipfile
from datetime import datetime
from typing import Any, Dict

from functools import wraps
from bson import ObjectId
from flask import Flask, Response, jsonify, redirect, render_template, request, send_file, session, stream_with_context, url_for
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from pymongo import DESCENDING
from pymongo.errors import DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash

from backend.camera_service import PiCameraService
from backend.database import DatabaseManager
from backend.event_bus import EventBus
from backend.qr_service import (
    build_qr_payload,
    generate_qr_image_bytes,
    generate_student_card_bytes,
    verify_qr_payload,
)
from backend.seed_data import seed_initial_data
from backend.serial_controller import ArduinoSerialController
from config import Config

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "ICTU-ATTENDANCE-SESSION-SECRET-2026")

UPLOAD_PHOTO_DIR = os.path.join(Config.BASE_DIR, "static", "uploads", "attendance")
os.makedirs(UPLOAD_PHOTO_DIR, exist_ok=True)

db = DatabaseManager()
seed_initial_data(db)
arduino = ArduinoSerialController()
event_bus = EventBus()


def _on_pi_camera_qr(qr_text: str, snap_bytes: bytes) -> None:
    process_attendance_scan(
        raw_qr=qr_text,
        session_code=None,
        scan_method="PI_CAMERA",
        photo_bytes=snap_bytes,
    )


pi_camera = PiCameraService(on_qr_detected=_on_pi_camera_qr, device_index=0)


def serialize_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(doc)
    if "_id" in out:
        out["id"] = str(out["_id"])
        del out["_id"]
    return out


def record_qr_generation(
    student: Dict[str, Any],
    action: str,
    action_label: str,
    format_type: str,
    created_by: str = "Quản trị viên",
    note: str = "",
) -> Dict[str, Any]:
    """Lưu lịch sử tạo / cấp lại / tải mã QR sinh viên vào MongoDB."""
    now = datetime.now()
    doc = {
        "student_id": student.get("student_id", ""),
        "full_name": student.get("full_name", ""),
        "class_name": student.get("class_name", ""),
        "faculty": student.get("faculty", ""),
        "qr_payload": student.get("qr_payload", build_qr_payload(student.get("student_id", ""))),
        "action": action,
        "action_label": action_label,
        "format_type": format_type,
        "created_by": created_by,
        "created_date": now.strftime("%Y-%m-%d"),
        "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "note": note,
    }
    db.qr_generation_logs.insert_one(doc)
    db.persist_if_local()
    return serialize_doc(doc)


def get_active_session(session_code: str | None = None) -> Dict[str, Any] | None:
    if session_code:
        doc = db.sessions.find_one({"session_code": session_code.strip().upper()})
        if doc:
            return doc
    doc = db.sessions.find_one({"status": "ACTIVE"}, sort=[("created_at", DESCENDING)])
    if doc:
        return doc
    return db.sessions.find_one({}, sort=[("created_at", DESCENDING)])


def build_history_query(args) -> Dict[str, Any]:
    query: Dict[str, Any] = {}
    session_code = (args.get("session_code") or "").strip()
    status = (args.get("status") or "").strip().upper()
    class_name = (args.get("class_name") or "").strip()
    date_from = (args.get("date_from") or "").strip()
    date_to = (args.get("date_to") or "").strip()
    keyword = (args.get("q") or "").strip()

    if session_code:
        query["session_code"] = session_code
    if status:
        query["status"] = status
    if class_name:
        query["class_name"] = class_name
    if date_from or date_to:
        date_cond: Dict[str, Any] = {}
        if date_from:
            date_cond["$gte"] = date_from
        if date_to:
            date_cond["$lte"] = date_to
        query["scan_date"] = date_cond
    if keyword:
        query["$or"] = [
            {"student_id": {"$regex": keyword, "$options": "i"}},
            {"full_name": {"$regex": keyword, "$options": "i"}},
            {"course_name": {"$regex": keyword, "$options": "i"}},
            {"session_code": {"$regex": keyword, "$options": "i"}},
            {"note": {"$regex": keyword, "$options": "i"}},
        ]
    return query


def save_attendance_photo_bytes(img_bytes: bytes | None, student_id: str, ext: str = "jpg") -> str:
    """Lưu trực tiếp bytes ảnh JPEG/PNG chụp từ Pi Camera."""
    if not img_bytes or len(img_bytes) < 500 or len(img_bytes) > 5 * 1024 * 1024:
        return ""
    try:
        safe_sid = "".join(ch for ch in (student_id or "UNKNOWN") if ch.isalnum())[:24] or "UNKNOWN"
        filename = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_sid}_{uuid.uuid4().hex[:6]}.{ext}"
        full_path = os.path.join(UPLOAD_PHOTO_DIR, filename)
        with open(full_path, "wb") as f:
            f.write(img_bytes)
        return f"/static/uploads/attendance/{filename}"
    except Exception:
        return ""


def save_attendance_photo(photo_base64: str | None, student_id: str) -> str:
    """Lưu ảnh chụp minh chứng (base64) khi sinh viên quét mã QR."""
    if not photo_base64 or not isinstance(photo_base64, str):
        return ""
    try:
        raw = photo_base64.strip()
        ext = "jpg"
        if raw.startswith("data:image/"):
            header, raw = raw.split(",", 1)
            if "png" in header.lower():
                ext = "png"
        img_bytes = base64.b64decode(raw)
        return save_attendance_photo_bytes(img_bytes, student_id, ext=ext)
    except Exception:
        return ""


def get_current_user() -> Dict[str, Any] | None:
    u = session.get("user")
    if not u or not isinstance(u, dict):
        return None
    return u


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not get_current_user():
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "error": "Vui lòng đăng nhập để tiếp tục."}), 401
            return redirect(url_for("login_page"))
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({"ok": False, "error": "Vui lòng đăng nhập để thực hiện thao tác này."}), 401
        if user.get("role") != "ADMIN":
            return jsonify({"ok": False, "error": "Chỉ tài khoản Quản trị viên (ADMIN) mới có quyền thực hiện thao tác này."}), 403
        return fn(*args, **kwargs)
    return wrapper


@app.route("/login")
def login_page():
    if get_current_user():
        return redirect(url_for("index"))
    return render_template("login.html")


@app.route("/api/auth/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip().lower()
    password = data.get("password") or ""
    if not username or not password:
        return jsonify({"ok": False, "error": "Vui lòng nhập đầy đủ Tên đăng nhập và Mật khẩu."}), 400

    user_doc = db.users.find_one({"username": username})
    if not user_doc or not check_password_hash(user_doc.get("password_hash", ""), password):
        return jsonify({"ok": False, "error": "Tên đăng nhập hoặc mật khẩu không chính xác."}), 401
    if not user_doc.get("active", True):
        return jsonify({"ok": False, "error": "Tài khoản này đang bị tạm khóa. Liên hệ Admin."}), 403

    user_info = {
        "username": user_doc["username"],
        "full_name": user_doc.get("full_name", user_doc["username"]),
        "role": user_doc.get("role", "USER"),
        "department": user_doc.get("department", ""),
    }
    session["user"] = user_info
    return jsonify({"ok": True, "user": user_info})


@app.route("/api/auth/logout", methods=["POST"])
def api_logout():
    session.pop("user", None)
    return jsonify({"ok": True})


@app.route("/api/auth/me", methods=["GET"])
def api_me():
    user = get_current_user()
    return jsonify({"authenticated": bool(user), "user": user})


@app.route("/")
@login_required
def index():
    return render_template("index.html", current_user=get_current_user())


@app.route("/kiosk")
def kiosk_view():
    """Giao diện Màn hình Điểm danh Rời (Kiosk) gắn liền camera, đồng bộ thời gian thực với Web."""
    return render_template("kiosk.html")


def get_lan_ip() -> str:
    """Lấy địa chỉ IP mạng LAN/Wi-Fi của Raspberry Pi để thiết bị khác truy cập được."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            out = subprocess.check_output(["hostname", "-I"], text=True, timeout=1.5).strip()
            for token in out.split():
                if "." in token and not token.startswith("127."):
                    return token
        except Exception:
            pass
        return "127.0.0.1"


PORT_80_ACTIVE = False


def get_wifi_info() -> Dict[str, Any]:
    """Lấy tên Wi-Fi (SSID) và địa chỉ IP hiện tại của Raspberry Pi."""
    ssid = ""
    try:
        ssid = subprocess.check_output(["iwgetid", "-r"], text=True, timeout=1.5).strip()
    except Exception:
        pass
    if not ssid:
        try:
            out = subprocess.check_output(
                ["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"], text=True, timeout=1.5
            )
            for line in out.splitlines():
                if line.startswith("yes:"):
                    ssid = line.split(":", 1)[1].strip()
                    break
        except Exception:
            pass

    ip = get_lan_ip()
    connected = ip != "127.0.0.1"
    base = f"http://{ip}" if PORT_80_ACTIVE else f"http://{ip}:{Config.PORT}"
    return {
        "connected": connected,
        "ssid": ssid or ("Mạng LAN" if connected else "Chưa có Wi-Fi"),
        "ip": ip,
        "port": 80 if PORT_80_ACTIVE else Config.PORT,
        "port_80_active": PORT_80_ACTIVE,
        "web_url": base,
        "kiosk_url": f"{base}/kiosk",
        "student_qr_url": f"{base}/student-qr",
    }


@app.route("/student-qr")
def student_qr_portal():
    """Cổng sinh viên tra cứu & hiển thị nhanh mã QR trên điện thoại khi quên mang thẻ giấy."""
    return render_template("student_qr.html")


@app.route("/api/student-qr/portal-info")
def student_qr_portal_info():
    net = get_wifi_info()
    return jsonify({"ok": True, "url": net["student_qr_url"], "lan_ip": net["ip"]})


@app.route("/api/student-qr/portal-qr")
def student_qr_portal_qr():
    """Tạo ảnh mã QR chứa link http://<IP-Pi>/student-qr để sinh viên quét bằng điện thoại."""
    import qrcode

    net = get_wifi_info()
    url = net["student_qr_url"]
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#003E73", back_color="#FFFFFF").convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png")


@app.route("/api/student-qr/lookup", methods=["POST"])
def student_qr_lookup():
    data = request.get_json(silent=True) or {}
    keyword = (data.get("student_id") or "").strip()
    if not keyword:
        return jsonify({"ok": False, "error": "Vui lòng nhập Mã sinh viên (MSSV) hoặc Họ tên."}), 400

    # Tìm chính xác theo MSSV trước, sau đó tìm gần đúng theo MSSV hoặc Họ tên
    student = db.students.find_one({"student_id": keyword.upper()})
    if not student:
        student = db.students.find_one(
            {
                "$or": [
                    {"student_id": {"$regex": keyword, "$options": "i"}},
                    {"full_name": {"$regex": keyword, "$options": "i"}},
                ]
            }
        )
    if not student:
        return jsonify({"ok": False, "error": f"Không tìm thấy sinh viên khớp với '{keyword}' trong hệ thống."}), 404

    sid = student["student_id"]
    record_qr_generation(
        student,
        action="MOBILE_LOOKUP",
        action_label="Lấy mã QR qua điện thoại",
        format_type="Hiển thị QR di động",
        created_by=f"SV {sid}",
        note="Sinh viên quên thẻ giấy — mở mã QR trên điện thoại để quét",
    )
    return jsonify(
        {
            "ok": True,
            "student": serialize_doc(student),
            "qr_url": f"/api/students/{sid}/qr",
            "card_url": f"/api/students/{sid}/card",
        }
    )


@app.route("/api/events/stream")
def events_stream():
    """Luồng SSE đồng bộ thời gian thực giữa Màn hình rời (/kiosk) và Web quản trị (/)."""
    return Response(
        stream_with_context(event_bus.stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.route("/api/system/status")
def system_status():
    active_sess = get_active_session()
    return jsonify(
        {
            "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "database": db.get_status(),
            "arduino": arduino.get_status(),
            "camera": pi_camera.get_status(),
            "network": get_wifi_info(),
            "active_session": serialize_doc(active_sess) if active_sess else None,
        }
    )


@app.route("/api/system/network")
def system_network():
    return jsonify({"ok": True, "network": get_wifi_info()})


# ============================================================================
# API CAMERA RASPBERRY PI (MJPEG STREAM + AUTO QR) & MỞ MÀN HÌNH RỜI PI
# ============================================================================
@app.route("/api/camera/stream")
def camera_stream():
    """Luồng video MJPEG trực tiếp từ USB Webcam trên Raspberry Pi."""
    return Response(
        stream_with_context(pi_camera.mjpeg_generator()),
        mimetype="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.route("/api/camera/status")
def camera_status():
    return jsonify(pi_camera.get_status())


@app.route("/api/camera/start", methods=["POST"])
def camera_start():
    data = request.get_json(silent=True) or {}
    dev_idx = data.get("device_index")
    status = pi_camera.start(device_index=dev_idx)
    return jsonify({"ok": status["ready"], "camera": status})


@app.route("/api/camera/stop", methods=["POST"])
def camera_stop():
    status = pi_camera.stop()
    return jsonify({"ok": True, "camera": status})


@app.route("/api/kiosk/launch-pi", methods=["POST"])
def launch_pi_kiosk_screen():
    """Mở trực tiếp giao diện Kiosk toàn màn hình trên màn hình rời gắn liền Raspberry Pi."""
    script_path = os.path.join(Config.BASE_DIR, "open_kiosk_pi.sh")
    try:
        subprocess.Popen(["bash", script_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return jsonify({"ok": True, "message": "Đã gửi lệnh mở Màn hình Điểm danh Rời (Kiosk) trên màn hình Raspberry Pi!"})
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Không thể mở trình duyệt trên Pi: {exc}"}), 500


@app.route("/api/kiosk/exit-pi", methods=["POST"])
def exit_pi_kiosk_screen():
    """Thoát khỏi trình duyệt Kiosk toàn màn hình để quay lại màn hình Desktop Raspberry Pi."""
    try:
        subprocess.Popen(
            ["bash", "-c", "pkill -f 'chromium.*--kiosk' || pkill -f 'chromium.*5000/kiosk' || true"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return jsonify({"ok": True, "message": "Đã đóng màn hình Kiosk và quay về Desktop Raspberry Pi."})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/database/reconnect", methods=["POST"])
def database_reconnect():
    data = request.get_json(silent=True) or {}
    uri = (data.get("uri") or "").strip() or None
    status = db.connect(uri=uri)
    seed_initial_data(db)
    return jsonify({"ok": True, "database": status})


# ============================================================================
# API QUẢN LÝ SINH VIÊN & TẠO MÃ QR
# ============================================================================
@app.route("/api/students", methods=["GET"])
def list_students():
    keyword = (request.args.get("q") or "").strip()
    class_name = (request.args.get("class_name") or "").strip()
    query: Dict[str, Any] = {}
    if class_name:
        query["class_name"] = class_name
    if keyword:
        query["$or"] = [
            {"student_id": {"$regex": keyword, "$options": "i"}},
            {"full_name": {"$regex": keyword, "$options": "i"}},
            {"class_name": {"$regex": keyword, "$options": "i"}},
            {"faculty": {"$regex": keyword, "$options": "i"}},
            {"email": {"$regex": keyword, "$options": "i"}},
        ]

    docs = list(db.students.find(query).sort("student_id", 1))
    all_logs = list(db.attendance_logs.find({"status": {"$in": ["ON_TIME", "LATE"]}}))
    counts: Dict[str, Dict[str, int]] = {}
    for lg in all_logs:
        sid = lg.get("student_id", "")
        counts.setdefault(sid, {"on_time": 0, "late": 0})
        if lg.get("status") == "ON_TIME":
            counts[sid]["on_time"] += 1
        elif lg.get("status") == "LATE":
            counts[sid]["late"] += 1

    students = []
    for d in docs:
        item = serialize_doc(d)
        c = counts.get(item["student_id"], {"on_time": 0, "late": 0})
        item["on_time_count"] = c["on_time"]
        item["late_count"] = c["late"]
        item["total_present"] = c["on_time"] + c["late"]
        students.append(item)

    classes = sorted({s.get("class_name", "") for s in db.students.find({}) if s.get("class_name")})
    return jsonify({"students": students, "classes": classes, "total": len(students)})


@app.route("/api/students", methods=["POST"])
@admin_required
def create_student():
    data = request.get_json(silent=True) or {}
    student_id = (data.get("student_id") or "").strip().upper()
    full_name = (data.get("full_name") or "").strip()
    class_name = (data.get("class_name") or "").strip()
    faculty = (data.get("faculty") or "Công nghệ thông tin").strip()
    email = (data.get("email") or "").strip()
    phone = (data.get("phone") or "").strip()

    if not student_id or not full_name or not class_name:
        return jsonify({"ok": False, "error": "Vui lòng nhập đầy đủ MSSV, Họ tên và Lớp."}), 400

    doc = {
        "student_id": student_id,
        "full_name": full_name,
        "class_name": class_name,
        "faculty": faculty,
        "email": email,
        "phone": phone,
        "qr_payload": build_qr_payload(student_id),
        "active": True,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        db.students.insert_one(doc)
        record_qr_generation(
            doc,
            action="CREATE",
            action_label="Tạo mã QR mới",
            format_type="QR + Thẻ sinh viên ICTU",
            note="Khởi tạo mã QR định danh khi thêm sinh viên mới",
        )
        db.persist_if_local()
    except DuplicateKeyError:
        return jsonify({"ok": False, "error": f"Mã sinh viên {student_id} đã tồn tại trong hệ thống."}), 409

    return jsonify({"ok": True, "student": serialize_doc(doc)}), 201


@app.route("/api/students/export-qr-zip")
def export_students_qr_zip():
    """Xuất hàng loạt Thẻ QR ICTU (.png) của cả lớp hoặc toàn trường thành file .zip."""
    class_name = (request.args.get("class_name") or "").strip()
    query: Dict[str, Any] = {"class_name": class_name} if class_name else {}
    students = list(db.students.find(query).sort("student_id", 1))
    if not students:
        return jsonify({"ok": False, "error": "Không có sinh viên nào để xuất mã QR."}), 404

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for st in students:
            card_bytes = generate_student_card_bytes(st)
            safe_cls = (st.get("class_name") or "ICTU").replace(" ", "_")
            zf.writestr(f"{safe_cls}/TheQR_{st['student_id']}.png", card_bytes)
            record_qr_generation(
                st,
                action="DOWNLOAD_CARD",
                action_label="Tải thẻ QR (Hàng loạt)",
                format_type="ZIP (Thẻ QR ICTU)",
                note=f"Xuất hàng loạt thẻ QR lớp {st.get('class_name', '')}",
            )
    buf.seek(0)
    tag = class_name.replace(" ", "_") if class_name else "TatCa"
    filename = f"ICTU_TheQR_{tag}_{datetime.now().strftime('%Y%m%d_%H%M')}.zip"
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name=filename)


@app.route("/api/students/import-template")
def download_students_import_template():
    """Tải file CSV mẫu để nhập nhanh danh sách sinh viên."""
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow(["student_id", "full_name", "class_name", "faculty", "email", "phone"])
    writer.writerow(["DTC225480201021", "Nguyễn Hoàng Long", "CNTT K21A", "Công nghệ thông tin", "long.nh@ictu.edu.vn", "0912345621"])
    writer.writerow(["DTC225480201022", "Phạm Minh Châu", "KTPM K21B", "Kỹ thuật phần mềm", "chau.pm@ictu.edu.vn", "0912345622"])
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=ICTU_MauNhapSinhVien.csv"},
    )


@app.route("/api/students/import-csv", methods=["POST"])
def import_students_csv():
    """Nhập hàng loạt sinh viên từ file CSV và tự động sinh mã QR + lưu lịch sử tạo QR."""
    file = request.files.get("file")
    if not file:
        return jsonify({"ok": False, "error": "Vui lòng chọn file CSV."}), 400
    try:
        raw_text = file.read().decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(raw_text))
    except Exception as exc:
        return jsonify({"ok": False, "error": f"Không đọc được file CSV: {exc}"}), 400

    added = 0
    skipped = 0
    for row in reader:
        sid = (row.get("student_id") or row.get("MSSV") or "").strip().upper()
        name = (row.get("full_name") or row.get("HoTen") or "").strip()
        cls = (row.get("class_name") or row.get("Lop") or "").strip()
        if not sid or not name or not cls:
            skipped += 1
            continue
        doc = {
            "student_id": sid,
            "full_name": name,
            "class_name": cls,
            "faculty": (row.get("faculty") or row.get("Khoa") or "Công nghệ thông tin").strip(),
            "email": (row.get("email") or "").strip(),
            "phone": (row.get("phone") or "").strip(),
            "qr_payload": build_qr_payload(sid),
            "active": True,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        try:
            db.students.insert_one(doc)
            record_qr_generation(
                doc,
                action="CREATE",
                action_label="Tạo mã QR mới (Import CSV)",
                format_type="QR + Thẻ sinh viên ICTU",
                note="Tự động cấp mã QR khi nhập danh sách CSV",
            )
            added += 1
        except DuplicateKeyError:
            skipped += 1
    db.persist_if_local()
    return jsonify({"ok": True, "added": added, "skipped": skipped})


@app.route("/api/students/<student_id>", methods=["PUT"])
def update_student(student_id: str):
    sid = student_id.strip().upper()
    data = request.get_json(silent=True) or {}
    existing = db.students.find_one({"student_id": sid})
    if not existing:
        return jsonify({"ok": False, "error": "Không tìm thấy sinh viên."}), 404

    updates = {
        "full_name": (data.get("full_name") or existing["full_name"]).strip(),
        "class_name": (data.get("class_name") or existing["class_name"]).strip(),
        "faculty": (data.get("faculty") or existing.get("faculty", "")).strip(),
        "email": (data.get("email") if data.get("email") is not None else existing.get("email", "")).strip(),
        "phone": (data.get("phone") if data.get("phone") is not None else existing.get("phone", "")).strip(),
    }
    db.students.update_one({"student_id": sid}, {"$set": updates})
    db.persist_if_local()
    updated = db.students.find_one({"student_id": sid})
    return jsonify({"ok": True, "student": serialize_doc(updated)})


@app.route("/api/students/<student_id>", methods=["DELETE"])
@admin_required
def delete_student(student_id: str):
    sid = student_id.strip().upper()
    res = db.students.delete_one({"student_id": sid})
    if res.deleted_count == 0:
        return jsonify({"ok": False, "error": "Không tìm thấy sinh viên cần xóa."}), 404
    db.persist_if_local()
    return jsonify({"ok": True, "deleted": sid})


@app.route("/api/students/<student_id>/qr")
def student_qr_image(student_id: str):
    sid = student_id.strip().upper()
    student = db.students.find_one({"student_id": sid})
    if not student:
        return jsonify({"ok": False, "error": "Không tìm thấy sinh viên."}), 404
    png_bytes = generate_qr_image_bytes(sid, with_logo=True)
    as_attach = request.args.get("download") == "1"
    if as_attach:
        record_qr_generation(
            student,
            action="DOWNLOAD_QR",
            action_label="Tải ảnh mã QR",
            format_type="PNG (Mã QR có logo ICTU)",
            note="Người dùng tải ảnh mã QR từ giao diện",
        )
    return send_file(
        io.BytesIO(png_bytes),
        mimetype="image/png",
        as_attachment=as_attach,
        download_name=f"QR_{sid}.png",
    )


@app.route("/api/students/<student_id>/card")
def student_qr_card(student_id: str):
    sid = student_id.strip().upper()
    student = db.students.find_one({"student_id": sid})
    if not student:
        return jsonify({"ok": False, "error": "Không tìm thấy sinh viên."}), 404
    png_bytes = generate_student_card_bytes(student)
    as_attach = request.args.get("download") == "1"
    if as_attach:
        record_qr_generation(
            student,
            action="DOWNLOAD_CARD",
            action_label="Tải thẻ QR ICTU",
            format_type="PNG (Thẻ QR ICTU)",
            note="Người dùng tải Thẻ điểm danh QR ICTU",
        )
    return send_file(
        io.BytesIO(png_bytes),
        mimetype="image/png",
        as_attachment=as_attach,
        download_name=f"TheQR_ICTU_{sid}.png",
    )


@app.route("/api/students/<student_id>/regenerate-qr", methods=["POST"])
def regenerate_student_qr(student_id: str):
    sid = student_id.strip().upper()
    student = db.students.find_one({"student_id": sid})
    if not student:
        return jsonify({"ok": False, "error": "Không tìm thấy sinh viên."}), 404
    data = request.get_json(silent=True) or {}
    note = (data.get("note") or "Tạo / cấp lại mã QR định danh theo yêu cầu").strip()
    payload = build_qr_payload(sid)
    db.students.update_one({"student_id": sid}, {"$set": {"qr_payload": payload}})
    student["qr_payload"] = payload
    log_entry = record_qr_generation(
        student,
        action="REGENERATE",
        action_label="Cấp lại mã QR",
        format_type="QR + Thẻ sinh viên ICTU",
        note=note,
    )
    return jsonify({"ok": True, "student": serialize_doc(student), "qr_log": log_entry})


# ============================================================================
# API LỊCH SỬ TẠO & CẤP MÃ QR SINH VIÊN
# ============================================================================
def build_qr_history_query(args) -> Dict[str, Any]:
    query: Dict[str, Any] = {}
    action = (args.get("action") or "").strip().upper()
    class_name = (args.get("class_name") or "").strip()
    date_from = (args.get("date_from") or "").strip()
    date_to = (args.get("date_to") or "").strip()
    keyword = (args.get("q") or "").strip()

    if action:
        query["action"] = action
    if class_name:
        query["class_name"] = class_name
    if date_from or date_to:
        date_cond: Dict[str, Any] = {}
        if date_from:
            date_cond["$gte"] = date_from
        if date_to:
            date_cond["$lte"] = date_to
        query["created_date"] = date_cond
    if keyword:
        query["$or"] = [
            {"student_id": {"$regex": keyword, "$options": "i"}},
            {"full_name": {"$regex": keyword, "$options": "i"}},
            {"class_name": {"$regex": keyword, "$options": "i"}},
            {"qr_payload": {"$regex": keyword, "$options": "i"}},
            {"note": {"$regex": keyword, "$options": "i"}},
        ]
    return query


@app.route("/api/qr-history", methods=["GET"])
def get_qr_history():
    query = build_qr_history_query(request.args)
    limit = min(int(request.args.get("limit") or 200), 1000)
    docs = list(db.qr_generation_logs.find(query).sort("created_at", DESCENDING).limit(limit))
    logs = [serialize_doc(d) for d in docs]
    summary = {
        "total": len(logs),
        "create": sum(1 for x in logs if x.get("action") == "CREATE"),
        "regenerate": sum(1 for x in logs if x.get("action") == "REGENERATE"),
        "download_card": sum(1 for x in logs if x.get("action") == "DOWNLOAD_CARD"),
        "download_qr": sum(1 for x in logs if x.get("action") == "DOWNLOAD_QR"),
    }
    return jsonify({"logs": logs, "summary": summary})


@app.route("/api/qr-history/<log_id>", methods=["DELETE"])
@admin_required
def delete_qr_history_log(log_id: str):
    deleted = 0
    try:
        res = db.qr_generation_logs.delete_one({"_id": ObjectId(log_id)})
        deleted = res.deleted_count
    except Exception:
        pass
    if deleted == 0:
        res = db.qr_generation_logs.delete_one({"_id": log_id})
        deleted = res.deleted_count
    if deleted == 0:
        return jsonify({"ok": False, "error": "Không tìm thấy bản ghi lịch sử tạo QR."}), 404
    db.persist_if_local()
    return jsonify({"ok": True})


@app.route("/api/qr-history/export/csv")
def export_qr_history_csv():
    query = build_qr_history_query(request.args)
    docs = list(db.qr_generation_logs.find(query).sort("created_at", DESCENDING))
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow(
        ["STT", "Thời gian tạo", "MSSV", "Họ và tên", "Lớp", "Khoa", "Thao tác", "Định dạng", "Chuỗi xác thực QR", "Người thực hiện", "Ghi chú"]
    )
    for idx, d in enumerate(docs, start=1):
        writer.writerow(
            [
                idx,
                d.get("created_at", ""),
                d.get("student_id", ""),
                d.get("full_name", ""),
                d.get("class_name", ""),
                d.get("faculty", ""),
                d.get("action_label", d.get("action", "")),
                d.get("format_type", ""),
                d.get("qr_payload", ""),
                d.get("created_by", ""),
                d.get("note", ""),
            ]
        )
    filename = f"ICTU_LichSuTaoQR_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ============================================================================
# API QUẢN LÝ BUỔI HỌC / PHIÊN ĐIỂM DANH
# ============================================================================
@app.route("/api/sessions", methods=["GET"])
def list_sessions():
    docs = list(db.sessions.find({}).sort("created_at", DESCENDING))
    sessions = []
    for d in docs:
        item = serialize_doc(d)
        code = item["session_code"]
        item["on_time_count"] = db.attendance_logs.count_documents({"session_code": code, "status": "ON_TIME"})
        item["late_count"] = db.attendance_logs.count_documents({"session_code": code, "status": "LATE"})
        item["invalid_count"] = db.attendance_logs.count_documents({"session_code": code, "status": "INVALID"})
        item["total_present"] = item["on_time_count"] + item["late_count"]
        sessions.append(item)
    return jsonify({"sessions": sessions})


@app.route("/api/sessions", methods=["POST"])
def create_session():
    data = request.get_json(silent=True) or {}
    now = datetime.now()
    session_code = (data.get("session_code") or f"ICTU-{now.strftime('%m%d-%H%M')}").strip().upper()
    course_name = (data.get("course_name") or "").strip()
    class_name = (data.get("class_name") or "").strip()
    lecturer = (data.get("lecturer") or "Giảng viên ICTU").strip()
    room = (data.get("room") or "C5-302").strip()
    date_str = (data.get("date") or now.strftime("%Y-%m-%d")).strip()
    start_time = (data.get("start_time") or now.strftime("%H:%M")).strip()
    on_time_limit = int(data.get("on_time_limit_minutes") or 15)
    late_limit = int(data.get("late_limit_minutes") or 60)
    activate_now = bool(data.get("activate_now", True))

    if not course_name or not class_name:
        return jsonify({"ok": False, "error": "Vui lòng nhập Tên học phần và Lớp học."}), 400

    if activate_now:
        db.sessions.update_many({"status": "ACTIVE"}, {"$set": {"status": "CLOSED"}})

    doc = {
        "session_code": session_code,
        "course_name": course_name,
        "class_name": class_name,
        "lecturer": lecturer,
        "room": room,
        "date": date_str,
        "start_time": start_time,
        "on_time_limit_minutes": on_time_limit,
        "late_limit_minutes": late_limit,
        "status": "ACTIVE" if activate_now else "CLOSED",
        "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        db.sessions.insert_one(doc)
        db.persist_if_local()
    except DuplicateKeyError:
        return jsonify({"ok": False, "error": f"Mã buổi học {session_code} đã tồn tại."}), 409

    serialized = serialize_doc(doc)
    if activate_now:
        event_bus.publish("session_updated", {"active_session": serialized})
    return jsonify({"ok": True, "session": serialized}), 201


@app.route("/api/sessions/<session_code>/activate", methods=["POST"])
def activate_session(session_code: str):
    code = session_code.strip().upper()
    sess = db.sessions.find_one({"session_code": code})
    if not sess:
        return jsonify({"ok": False, "error": "Không tìm thấy buổi học."}), 404
    db.sessions.update_many({"status": "ACTIVE"}, {"$set": {"status": "CLOSED"}})
    db.sessions.update_one({"session_code": code}, {"$set": {"status": "ACTIVE"}})
    db.persist_if_local()
    updated = db.sessions.find_one({"session_code": code})
    serialized = serialize_doc(updated)
    event_bus.publish("session_updated", {"active_session": serialized})
    return jsonify({"ok": True, "session": serialized})


@app.route("/api/sessions/<session_code>/close", methods=["POST"])
def close_session(session_code: str):
    code = session_code.strip().upper()
    res = db.sessions.update_one({"session_code": code}, {"$set": {"status": "CLOSED"}})
    if res.matched_count == 0:
        return jsonify({"ok": False, "error": "Không tìm thấy buổi học."}), 404
    db.persist_if_local()
    active_sess = get_active_session()
    event_bus.publish("session_updated", {"active_session": serialize_doc(active_sess) if active_sess else None})
    return jsonify({"ok": True})


@app.route("/api/sessions/<session_code>/roster", methods=["GET"])
def session_roster(session_code: str):
    """
    Đối chiếu danh sách lớp với lịch sử điểm danh của buổi học để xác định chính xác:
    - Sinh viên Có mặt đúng giờ
    - Sinh viên Đi muộn
    - Sinh viên VẮNG MẶT (chưa quét mã QR)
    """
    code = session_code.strip().upper()
    sess = db.sessions.find_one({"session_code": code})
    if not sess:
        return jsonify({"ok": False, "error": "Không tìm thấy buổi học."}), 404

    class_name = sess.get("class_name", "")
    class_students = list(db.students.find({"class_name": class_name}).sort("student_id", 1))
    # Nếu lớp không khớp hoàn toàn, lấy thêm các sinh viên đã quét trong buổi
    logs = list(
        db.attendance_logs.find(
            {"session_code": code, "status": {"$in": ["ON_TIME", "LATE"]}}
        ).sort("scan_time", 1)
    )
    scanned_map: Dict[str, Dict[str, Any]] = {}
    for lg in logs:
        sid = lg.get("student_id", "")
        if sid and sid not in scanned_map:
            scanned_map[sid] = serialize_doc(lg)

    present_on_time = []
    present_late = []
    absent_students = []
    seen_ids = set()

    for st in class_students:
        sid = st["student_id"]
        seen_ids.add(sid)
        st_info = serialize_doc(st)
        if sid in scanned_map:
            lg = scanned_map[sid]
            entry = {**st_info, "scan_clock": lg.get("scan_clock"), "late_minutes": lg.get("late_minutes", 0), "photo_url": lg.get("photo_url", ""), "status": lg.get("status")}
            if lg.get("status") == "ON_TIME":
                present_on_time.append(entry)
            else:
                present_late.append(entry)
        else:
            absent_students.append(st_info)

    # Bổ sung sinh viên lớp khác (nếu có) đã quét vào buổi học này
    for sid, lg in scanned_map.items():
        if sid not in seen_ids:
            entry = {
                "student_id": sid,
                "full_name": lg.get("full_name", ""),
                "class_name": lg.get("class_name", ""),
                "scan_clock": lg.get("scan_clock"),
                "late_minutes": lg.get("late_minutes", 0),
                "photo_url": lg.get("photo_url", ""),
                "status": lg.get("status"),
            }
            if lg.get("status") == "ON_TIME":
                present_on_time.append(entry)
            else:
                present_late.append(entry)

    total_roster = len(present_on_time) + len(present_late) + len(absent_students)
    present_total = len(present_on_time) + len(present_late)
    rate = round((present_total / total_roster) * 100, 1) if total_roster else 0.0

    return jsonify(
        {
            "ok": True,
            "session": serialize_doc(sess),
            "summary": {
                "total_roster": total_roster,
                "on_time": len(present_on_time),
                "late": len(present_late),
                "absent": len(absent_students),
                "attendance_rate": rate,
            },
            "present_on_time": present_on_time,
            "present_late": present_late,
            "absent_students": absent_students,
        }
    )


# ============================================================================
# API QUÉT & XÁC THỰC MÃ QR ĐIỂM DANH + ĐIỀU KHIỂN ARDUINO UNO
# ============================================================================
def process_attendance_scan(
    raw_qr: str,
    session_code: str | None = None,
    scan_method: str = "PI_CAMERA",
    simulate_late_minutes: int | None = None,
    photo_base64: str | None = None,
    photo_bytes: bytes | None = None,
) -> tuple[Dict[str, Any], int]:
    """Xử lý trọn vẹn quy trình xác thực QR, chụp ảnh minh chứng, lưu MongoDB, báo Arduino Uno & phát SSE."""
    session = get_active_session(session_code)
    if not session:
        return {"ok": False, "error": "Chưa có buổi học nào được tạo để điểm danh."}, 400

    now = datetime.now()
    scan_date = now.strftime("%Y-%m-%d")
    scan_clock = now.strftime("%H:%M:%S")
    scan_time = f"{scan_date} {scan_clock}"

    # Bước 1: Xác thực định dạng & chữ ký mã QR
    is_valid, student_id, err_reason = verify_qr_payload(raw_qr)
    if photo_bytes:
        photo_url = save_attendance_photo_bytes(photo_bytes, student_id or "INVALID")
    else:
        photo_url = save_attendance_photo(photo_base64, student_id or "INVALID")

    if not is_valid:
        hw_res = arduino.send_signal("INVALID")
        log_doc = {
            "session_code": session["session_code"],
            "course_name": session["course_name"],
            "student_id": student_id or "UNKNOWN",
            "full_name": "Mã QR không hợp lệ",
            "class_name": "---",
            "scan_time": scan_time,
            "scan_date": scan_date,
            "scan_clock": scan_clock,
            "status": "INVALID",
            "late_minutes": 0,
            "scan_method": scan_method,
            "photo_url": photo_url,
            "arduino_signal": "INVALID",
            "arduino_delivered": hw_res.get("delivered", False),
            "note": err_reason,
        }
        db.attendance_logs.insert_one(log_doc)
        db.persist_if_local()
        res_payload = {
            "ok": False,
            "status": "INVALID",
            "message": err_reason,
            "log": serialize_doc(log_doc),
            "arduino": hw_res,
        }
        event_bus.publish("attendance_scan", res_payload)
        return res_payload, 200

    # Bước 2: Kiểm tra sinh viên trong CSDL MongoDB
    student = db.students.find_one({"student_id": student_id})
    if not student:
        hw_res = arduino.send_signal("INVALID")
        msg = f"Không tìm thấy sinh viên {student_id} trong cơ sở dữ liệu."
        log_doc = {
            "session_code": session["session_code"],
            "course_name": session["course_name"],
            "student_id": student_id,
            "full_name": "Không có trong danh sách",
            "class_name": "---",
            "scan_time": scan_time,
            "scan_date": scan_date,
            "scan_clock": scan_clock,
            "status": "INVALID",
            "late_minutes": 0,
            "scan_method": scan_method,
            "photo_url": photo_url,
            "arduino_signal": "INVALID",
            "arduino_delivered": hw_res.get("delivered", False),
            "note": msg,
        }
        db.attendance_logs.insert_one(log_doc)
        db.persist_if_local()
        res_payload = {
            "ok": False,
            "status": "INVALID",
            "message": msg,
            "log": serialize_doc(log_doc),
            "arduino": hw_res,
        }
        event_bus.publish("attendance_scan", res_payload)
        return res_payload, 200

    # Bước 3: Kiểm tra đã điểm danh trong buổi học này chưa
    already = db.attendance_logs.find_one(
        {
            "session_code": session["session_code"],
            "student_id": student_id,
            "status": {"$in": ["ON_TIME", "LATE"]},
        }
    )
    if already:
        hw_res = arduino.send_signal("DUPLICATE")
        msg = f"Sinh viên {student['full_name']} ({student_id}) đã điểm danh lúc {already['scan_clock']}."
        log_doc = {
            "session_code": session["session_code"],
            "course_name": session["course_name"],
            "student_id": student_id,
            "full_name": student["full_name"],
            "class_name": student["class_name"],
            "scan_time": scan_time,
            "scan_date": scan_date,
            "scan_clock": scan_clock,
            "status": "DUPLICATE",
            "late_minutes": 0,
            "scan_method": scan_method,
            "photo_url": photo_url,
            "arduino_signal": "DUPLICATE",
            "arduino_delivered": hw_res.get("delivered", False),
            "note": msg,
        }
        db.attendance_logs.insert_one(log_doc)
        db.persist_if_local()
        res_payload = {
            "ok": True,
            "status": "DUPLICATE",
            "message": msg,
            "student": serialize_doc(student),
            "log": serialize_doc(log_doc),
            "arduino": hw_res,
        }
        event_bus.publish("attendance_scan", res_payload)
        return res_payload, 200

    # Bước 4: Tính toán thời gian điểm danh (Đúng giờ hay Đi muộn)
    on_time_limit = int(session.get("on_time_limit_minutes", 15))
    try:
        session_start_dt = datetime.strptime(
            f"{session['date']} {session['start_time']}", "%Y-%m-%d %H:%M"
        )
        diff_minutes = int((now - session_start_dt).total_seconds() // 60)
    except ValueError:
        diff_minutes = 0

    if simulate_late_minutes is not None:
        diff_minutes = int(simulate_late_minutes)

    if diff_minutes <= on_time_limit:
        status = "ON_TIME"
        late_minutes = 0
        msg = f"Điểm danh thành công (Đúng giờ): {student['full_name']} - {student_id}"
    else:
        status = "LATE"
        late_minutes = max(1, diff_minutes)
        msg = f"Điểm danh đi muộn ({late_minutes} phút): {student['full_name']} - {student_id}"

    # Bước 5: Gửi tín hiệu điều khiển LED & Còi tới Arduino Uno
    hw_res = arduino.send_signal(status)

    # Bước 6: Lưu lịch sử điểm danh (kèm ảnh chụp minh chứng nếu có) vào MongoDB
    log_doc = {
        "session_code": session["session_code"],
        "course_name": session["course_name"],
        "student_id": student_id,
        "full_name": student["full_name"],
        "class_name": student["class_name"],
        "scan_time": scan_time,
        "scan_date": scan_date,
        "scan_clock": scan_clock,
        "status": status,
        "late_minutes": late_minutes,
        "scan_method": scan_method,
        "photo_url": photo_url,
        "arduino_signal": status,
        "arduino_delivered": hw_res.get("delivered", False),
        "note": "Điểm danh đúng giờ" if status == "ON_TIME" else f"Điểm danh muộn {late_minutes} phút",
    }
    db.attendance_logs.insert_one(log_doc)
    db.persist_if_local()

    res_payload = {
        "ok": True,
        "status": status,
        "message": msg,
        "student": serialize_doc(student),
        "log": serialize_doc(log_doc),
        "arduino": hw_res,
    }
    event_bus.publish("attendance_scan", res_payload)
    return res_payload, 200


@app.route("/api/attendance/scan", methods=["POST"])
def scan_attendance():
    data = request.get_json(silent=True) or {}
    raw_qr = (data.get("qr_data") or "").strip()
    session_code = (data.get("session_code") or "").strip() or None
    scan_method = (data.get("scan_method") or "CAMERA").strip().upper()
    simulate_late_minutes = data.get("simulate_late_minutes")
    photo_base64 = data.get("photo_base64")
    use_pi_snapshot = bool(data.get("use_pi_snapshot", False))

    snap_bytes = pi_camera.capture_snapshot_jpeg() if (use_pi_snapshot and not photo_base64) else None
    res_payload, code = process_attendance_scan(
        raw_qr=raw_qr,
        session_code=session_code,
        scan_method=scan_method,
        simulate_late_minutes=simulate_late_minutes,
        photo_base64=photo_base64,
        photo_bytes=snap_bytes,
    )
    return jsonify(res_payload), code


@app.route("/api/attendance/fallback-checkin", methods=["POST"])
def fallback_checkin_without_qr():
    """
    Điểm danh dự phòng khi sinh viên QUÊN THẺ QR:
    - Nhập MSSV + Lý do (Quên thẻ QR / Hỏng thẻ / Chưa có thẻ)
    - Tự động chụp ảnh khuôn mặt trực tiếp từ Camera Raspberry Pi để chống điểm danh hộ
    - Vẫn kiểm tra trùng lặp, tính Đúng giờ / Đi muộn, kích hoạt LED/Còi Arduino Uno & đồng bộ SSE
    """
    data = request.get_json(silent=True) or {}
    sid = (data.get("student_id") or "").strip().upper()
    reason = (data.get("reason") or "Quên mang thẻ QR").strip()
    session_code = (data.get("session_code") or "").strip() or None

    if not sid:
        return jsonify({"ok": False, "error": "Vui lòng nhập Mã sinh viên (MSSV)."}), 400

    student = db.students.find_one({"student_id": sid})
    if not student:
        hw_res = arduino.send_signal("INVALID")
        return jsonify(
            {
                "ok": False,
                "status": "INVALID",
                "error": f"Không tìm thấy sinh viên có MSSV {sid} trong danh sách.",
                "arduino": hw_res,
            }
        ), 404

    snap_bytes = pi_camera.capture_snapshot_jpeg()
    res_payload, code = process_attendance_scan(
        raw_qr=student.get("qr_payload", build_qr_payload(sid)),
        session_code=session_code,
        scan_method="FALLBACK_MSSV",
        photo_bytes=snap_bytes,
    )

    # Cập nhật ghi chú rõ ràng lý do quên thẻ QR vào bản ghi vừa tạo
    if res_payload.get("log", {}).get("id"):
        log_id = res_payload["log"]["id"]
        extra_note = f"[Quên thẻ QR: {reason}] {res_payload['log'].get('note', '')}".strip()
        res_payload["log"]["note"] = extra_note
        try:
            db.attendance_logs.update_one({"_id": ObjectId(log_id)}, {"$set": {"note": extra_note}})
        except Exception:
            db.attendance_logs.update_one({"_id": log_id}, {"$set": {"note": extra_note}})
        db.persist_if_local()

    return jsonify(res_payload), code


# ============================================================================
# API LỊCH SỬ ĐIỂM DANH, THỐNG KÊ & XUẤT BÁO CÁO EXCEL/CSV
# ============================================================================
@app.route("/api/attendance/history", methods=["GET"])
def get_attendance_history():
    query = build_history_query(request.args)
    limit = min(int(request.args.get("limit") or 200), 1000)
    docs = list(db.attendance_logs.find(query).sort("scan_time", DESCENDING).limit(limit))
    logs = [serialize_doc(d) for d in docs]

    summary = {
        "total": len(logs),
        "on_time": sum(1 for x in logs if x["status"] == "ON_TIME"),
        "late": sum(1 for x in logs if x["status"] == "LATE"),
        "duplicate": sum(1 for x in logs if x["status"] == "DUPLICATE"),
        "invalid": sum(1 for x in logs if x["status"] == "INVALID"),
    }
    return jsonify({"logs": logs, "summary": summary})


@app.route("/api/attendance/history/<log_id>", methods=["DELETE"])
@admin_required
def delete_history_log(log_id: str):
    deleted = 0
    try:
        res = db.attendance_logs.delete_one({"_id": ObjectId(log_id)})
        deleted = res.deleted_count
    except Exception:
        pass
    if deleted == 0:
        res = db.attendance_logs.delete_one({"_id": log_id})
        deleted = res.deleted_count
    if deleted == 0:
        return jsonify({"ok": False, "error": "Không tìm thấy bản ghi lịch sử."}), 404
    db.persist_if_local()
    event_bus.publish("attendance_reset", {"log_id": log_id})
    return jsonify({"ok": True})


@app.route("/api/attendance/session/<session_code>/student/<student_id>", methods=["DELETE"])
@admin_required
def reset_student_session_attendance(session_code: str, student_id: str):
    """Xóa lượt điểm danh của 1 sinh viên trong buổi học để sinh viên quét điểm danh lại."""
    code = session_code.strip().upper()
    sid = student_id.strip().upper()
    res = db.attendance_logs.delete_many({"session_code": code, "student_id": sid})
    db.persist_if_local()
    event_bus.publish("attendance_reset", {"session_code": code, "student_id": sid})
    return jsonify({"ok": True, "deleted_count": res.deleted_count, "message": f"Đã xóa {res.deleted_count} lượt quét của {sid} trong buổi {code}. Sinh viên có thể quét lại ngay!"})


@app.route("/api/attendance/session/<session_code>/reset", methods=["DELETE"])
@admin_required
def reset_entire_session_attendance(session_code: str):
    """Xóa toàn bộ lượt điểm danh của 1 buổi học để điểm danh lại từ đầu."""
    code = session_code.strip().upper()
    res = db.attendance_logs.delete_many({"session_code": code})
    db.persist_if_local()
    event_bus.publish("attendance_reset", {"session_code": code})
    return jsonify({"ok": True, "deleted_count": res.deleted_count, "message": f"Đã xóa toàn bộ {res.deleted_count} lượt điểm danh của buổi {code}."})


# ============================================================================
# API CÀI ĐẶT THỜI GIAN ĐIỂM DANH (ADMIN)
# ============================================================================
@app.route("/api/settings/time", methods=["GET"])
@login_required
def get_time_settings():
    cfg = db.settings.find_one({"key": "attendance_config"}) or {
        "default_on_time_limit_minutes": 15,
        "default_late_limit_minutes": 60,
        "capture_photo_enabled": True,
    }
    active_sess = get_active_session()
    sessions_list = [serialize_doc(s) for s in db.sessions.find({}).sort("created_at", DESCENDING)]
    return jsonify(
        {
            "ok": True,
            "config": serialize_doc(cfg),
            "active_session": serialize_doc(active_sess) if active_sess else None,
            "sessions": sessions_list,
        }
    )


@app.route("/api/settings/time", methods=["PUT"])
@admin_required
def update_time_settings():
    data = request.get_json(silent=True) or {}
    user = get_current_user() or {}
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 1. Cập nhật thời gian cho buổi học được chọn (hoặc buổi đang mở)
    session_code = (data.get("session_code") or "").strip().upper()
    updated_sess = None
    if session_code:
        sess_updates: Dict[str, Any] = {}
        if data.get("date"):
            sess_updates["date"] = str(data["date"]).strip()
        if data.get("start_time"):
            sess_updates["start_time"] = str(data["start_time"]).strip()
        if data.get("on_time_limit_minutes") is not None:
            sess_updates["on_time_limit_minutes"] = max(1, int(data["on_time_limit_minutes"]))
        if data.get("late_limit_minutes") is not None:
            sess_updates["late_limit_minutes"] = max(1, int(data["late_limit_minutes"]))
        if sess_updates:
            db.sessions.update_one({"session_code": session_code}, {"$set": sess_updates})
            doc = db.sessions.find_one({"session_code": session_code})
            if doc:
                updated_sess = serialize_doc(doc)

    # 2. Cập nhật cấu hình mặc định hệ thống
    cfg_updates = {
        "default_on_time_limit_minutes": max(1, int(data.get("default_on_time_limit_minutes") or 15)),
        "default_late_limit_minutes": max(1, int(data.get("default_late_limit_minutes") or 60)),
        "capture_photo_enabled": bool(data.get("capture_photo_enabled", True)),
        "updated_at": now_str,
        "updated_by": user.get("username", "admin"),
    }
    db.settings.update_one({"key": "attendance_config"}, {"$set": cfg_updates}, upsert=True)
    db.persist_if_local()

    active_sess = get_active_session()
    event_bus.publish("session_updated", {"active_session": serialize_doc(active_sess) if active_sess else None})

    return jsonify(
        {
            "ok": True,
            "message": "Đã lưu cài đặt thời gian điểm danh & đồng bộ ngay xuống Màn hình Rời!",
            "session": updated_sess,
            "config": cfg_updates,
        }
    )


# ============================================================================
# API QUẢN LÝ TÀI KHOẢN & PHÂN QUYỀN (ADMIN / USER)
# ============================================================================
@app.route("/api/users", methods=["GET"])
@admin_required
def list_users():
    docs = list(db.users.find({}).sort("created_at", 1))
    users = []
    for d in docs:
        item = serialize_doc(d)
        item.pop("password_hash", None)
        users.append(item)
    return jsonify({"ok": True, "users": users})


@app.route("/api/users", methods=["POST"])
@admin_required
def create_user():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip().lower()
    password = data.get("password") or ""
    full_name = (data.get("full_name") or "").strip()
    role = (data.get("role") or "USER").strip().upper()
    department = (data.get("department") or "ICTU").strip()

    if not username or not password or not full_name:
        return jsonify({"ok": False, "error": "Vui lòng nhập đầy đủ Tên đăng nhập, Mật khẩu và Họ tên."}), 400
    if len(password) < 4:
        return jsonify({"ok": False, "error": "Mật khẩu phải có ít nhất 4 ký tự."}), 400
    if role not in ("ADMIN", "USER"):
        role = "USER"

    doc = {
        "username": username,
        "password_hash": generate_password_hash(password),
        "full_name": full_name,
        "role": role,
        "department": department,
        "active": True,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        db.users.insert_one(doc)
        db.persist_if_local()
    except DuplicateKeyError:
        return jsonify({"ok": False, "error": f"Tên đăng nhập '{username}' đã tồn tại."}), 409

    out = serialize_doc(doc)
    out.pop("password_hash", None)
    return jsonify({"ok": True, "user": out}), 201


@app.route("/api/users/<username>", methods=["PUT"])
@admin_required
def update_user(username: str):
    uname = username.strip().lower()
    existing = db.users.find_one({"username": uname})
    if not existing:
        return jsonify({"ok": False, "error": "Không tìm thấy tài khoản."}), 404

    data = request.get_json(silent=True) or {}
    cur = get_current_user() or {}
    updates: Dict[str, Any] = {}
    if data.get("full_name"):
        updates["full_name"] = str(data["full_name"]).strip()
    if data.get("department") is not None:
        updates["department"] = str(data["department"]).strip()
    if data.get("role") in ("ADMIN", "USER"):
        if uname == cur.get("username") and data["role"] != "ADMIN":
            return jsonify({"ok": False, "error": "Không thể tự hạ quyền tài khoản Admin đang đăng nhập."}), 400
        updates["role"] = data["role"]
    if "active" in data:
        if uname == cur.get("username") and not bool(data["active"]):
            return jsonify({"ok": False, "error": "Không thể tự khóa tài khoản đang đăng nhập."}), 400
        updates["active"] = bool(data["active"])
    if data.get("password"):
        if len(str(data["password"])) < 4:
            return jsonify({"ok": False, "error": "Mật khẩu mới phải có ít nhất 4 ký tự."}), 400
        updates["password_hash"] = generate_password_hash(str(data["password"]))

    if updates:
        db.users.update_one({"username": uname}, {"$set": updates})
        db.persist_if_local()
    updated = serialize_doc(db.users.find_one({"username": uname}))
    updated.pop("password_hash", None)
    return jsonify({"ok": True, "user": updated})


@app.route("/api/users/<username>", methods=["DELETE"])
@admin_required
def delete_user(username: str):
    uname = username.strip().lower()
    cur = get_current_user() or {}
    if uname == cur.get("username"):
        return jsonify({"ok": False, "error": "Không thể xóa tài khoản đang đăng nhập."}), 400
    res = db.users.delete_one({"username": uname})
    if res.deleted_count == 0:
        return jsonify({"ok": False, "error": "Không tìm thấy tài khoản."}), 404
    db.persist_if_local()
    return jsonify({"ok": True, "deleted": uname})


@app.route("/api/attendance/export/csv")
def export_history_csv():
    query = build_history_query(request.args)
    docs = list(db.attendance_logs.find(query).sort("scan_time", DESCENDING))

    output = io.StringIO()
    output.write("\ufeff")  # UTF-8 BOM cho Excel đọc tiếng Việt chuẩn
    writer = csv.writer(output)
    writer.writerow(
        ["STT", "Thời gian quét", "Mã buổi", "Học phần", "MSSV", "Họ và tên", "Lớp", "Trạng thái", "Muộn (phút)", "Phương thức", "Tín hiệu Uno", "Ghi chú"]
    )
    status_vn = {
        "ON_TIME": "Đúng giờ",
        "LATE": "Đi muộn",
        "DUPLICATE": "Đã điểm danh",
        "INVALID": "Không hợp lệ",
    }
    for idx, d in enumerate(docs, start=1):
        writer.writerow(
            [
                idx,
                d.get("scan_time", ""),
                d.get("session_code", ""),
                d.get("course_name", ""),
                d.get("student_id", ""),
                d.get("full_name", ""),
                d.get("class_name", ""),
                status_vn.get(d.get("status", ""), d.get("status", "")),
                d.get("late_minutes", 0),
                d.get("scan_method", ""),
                d.get("arduino_signal", ""),
                d.get("note", ""),
            ]
        )

    filename = f"ICTU_LichSuDiemDanh_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.route("/api/attendance/export/excel")
def export_history_excel():
    query = build_history_query(request.args)
    docs = list(db.attendance_logs.find(query).sort("scan_time", DESCENDING))

    wb = Workbook()
    ws = wb.active
    ws.title = "LichSuDiemDanh"

    # Tiêu đề ICTU
    ws.merge_cells("A1:L1")
    ws["A1"] = "TRƯỜNG ĐẠI HỌC CÔNG NGHỆ THÔNG TIN VÀ TRUYỀN THÔNG (ICTU)"
    ws["A1"].font = Font(name="Arial", size=13, bold=True, color="FFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor="0066B3")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    ws.merge_cells("A2:L2")
    ws["A2"] = f"BÁO CÁO LỊCH SỬ ĐIỂM DANH SINH VIÊN TỰ ĐỘNG BẰNG MÃ QR CODE (Xuất lúc {datetime.now().strftime('%d/%m/%Y %H:%M')})"
    ws["A2"].font = Font(name="Arial", size=11, bold=True, color="004C8C")
    ws["A2"].fill = PatternFill("solid", fgColor="EBF4FC")
    ws["A2"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 22

    headers = [
        "STT", "Thời gian quét", "Mã buổi", "Học phần", "MSSV", "Họ và tên",
        "Lớp", "Trạng thái", "Muộn (phút)", "Phương thức", "Tín hiệu Uno", "Ghi chú",
    ]
    ws.append([])
    ws.append(headers)

    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill("solid", fgColor="004C8C")
    header_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")

    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=4, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border
    ws.row_dimensions[4].height = 22

    status_vn = {
        "ON_TIME": ("Đúng giờ", "DCFCE7", "166534"),
        "LATE": ("Đi muộn", "FEF3C7", "92400E"),
        "DUPLICATE": ("Đã điểm danh", "E0F2FE", "075985"),
        "INVALID": ("Không hợp lệ", "FEE2E2", "991B1B"),
    }

    for idx, d in enumerate(docs, start=1):
        st_code = d.get("status", "")
        st_label, bg_hex, fg_hex = status_vn.get(st_code, (st_code, "FFFFFF", "0F172A"))
        row_vals = [
            idx,
            d.get("scan_time", ""),
            d.get("session_code", ""),
            d.get("course_name", ""),
            d.get("student_id", ""),
            d.get("full_name", ""),
            d.get("class_name", ""),
            st_label,
            d.get("late_minutes", 0),
            d.get("scan_method", ""),
            d.get("arduino_signal", ""),
            d.get("note", ""),
        ]
        ws.append(row_vals)
        r = 4 + idx
        for c_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=r, column=c_idx)
            cell.border = border
            cell.font = Font(name="Arial", size=10)
            if c_idx in (1, 3, 5, 7, 8, 9, 10, 11):
                cell.alignment = Alignment(horizontal="center", vertical="center")
            if c_idx == 8:
                cell.fill = PatternFill("solid", fgColor=bg_hex)
                cell.font = Font(name="Arial", size=10, bold=True, color=fg_hex)

    col_widths = [6, 20, 15, 28, 18, 24, 14, 15, 13, 14, 14, 34]
    for i, width in enumerate(col_widths, start=1):
        col_letter = chr(ord("A") + i - 1)
        ws.column_dimensions[col_letter].width = width

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"ICTU_LichSuDiemDanh_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(
        buf,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name=filename,
    )


@app.route("/api/stats/overview")
def stats_overview():
    total_students = db.students.count_documents({})
    total_sessions = db.sessions.count_documents({})
    logs = list(db.attendance_logs.find({}).sort("scan_time", DESCENDING))

    on_time = sum(1 for x in logs if x.get("status") == "ON_TIME")
    late = sum(1 for x in logs if x.get("status") == "LATE")
    duplicate = sum(1 for x in logs if x.get("status") == "DUPLICATE")
    invalid = sum(1 for x in logs if x.get("status") == "INVALID")
    valid_total = on_time + late
    on_time_rate = round((on_time / valid_total) * 100, 1) if valid_total else 0.0

    # Thống kê theo ngày
    by_date: Dict[str, Dict[str, int]] = {}
    for x in logs:
        d = x.get("scan_date", "")
        if not d:
            continue
        by_date.setdefault(d, {"on_time": 0, "late": 0, "invalid": 0})
        st = x.get("status")
        if st == "ON_TIME":
            by_date[d]["on_time"] += 1
        elif st == "LATE":
            by_date[d]["late"] += 1
        elif st == "INVALID":
            by_date[d]["invalid"] += 1

    sorted_dates = sorted(by_date.keys())[-7:]
    daily_trend = [
        {
            "date": d,
            "on_time": by_date[d]["on_time"],
            "late": by_date[d]["late"],
            "invalid": by_date[d]["invalid"],
        }
        for d in sorted_dates
    ]

    # Thống kê theo lớp
    by_class: Dict[str, Dict[str, int]] = {}
    for x in logs:
        cls = x.get("class_name", "")
        if not cls or cls == "---":
            continue
        by_class.setdefault(cls, {"on_time": 0, "late": 0})
        if x.get("status") == "ON_TIME":
            by_class[cls]["on_time"] += 1
        elif x.get("status") == "LATE":
            by_class[cls]["late"] += 1

    class_stats = [
        {"class_name": k, "on_time": v["on_time"], "late": v["late"]}
        for k, v in sorted(by_class.items())
    ]

    return jsonify(
        {
            "kpis": {
                "total_students": total_students,
                "total_sessions": total_sessions,
                "total_logs": len(logs),
                "on_time": on_time,
                "late": late,
                "duplicate": duplicate,
                "invalid": invalid,
                "on_time_rate": on_time_rate,
            },
            "daily_trend": daily_trend,
            "class_stats": class_stats,
            "recent_logs": [serialize_doc(x) for x in logs[:8]],
        }
    )


# ============================================================================
# API KẾT NỐI & ĐIỀU KHIỂN ARDUINO UNO (USB SERIAL)
# ============================================================================
@app.route("/api/arduino/status", methods=["GET"])
def arduino_status():
    return jsonify(arduino.get_status())


@app.route("/api/arduino/ports", methods=["GET"])
def arduino_ports():
    return jsonify({"ports": arduino.list_ports()})


@app.route("/api/arduino/connect", methods=["POST"])
def arduino_connect():
    data = request.get_json(silent=True) or {}
    port = (data.get("port") or "").strip()
    baudrate = int(data.get("baudrate") or Config.SERIAL_BAUDRATE)
    status = arduino.connect(port=port, baudrate=baudrate)
    event_bus.publish("arduino_updated", {"arduino": status})
    return jsonify({"ok": status["connected"], "arduino": status})


@app.route("/api/arduino/disconnect", methods=["POST"])
def arduino_disconnect():
    status = arduino.disconnect()
    event_bus.publish("arduino_updated", {"arduino": status})
    return jsonify({"ok": True, "arduino": status})


@app.route("/api/arduino/auto-connect", methods=["POST"])
def arduino_auto_connect():
    data = request.get_json(silent=True) or {}
    baudrate = int(data.get("baudrate") or Config.SERIAL_BAUDRATE)
    res = arduino.auto_detect_and_connect(baudrate=baudrate, quiet=False)
    event_bus.publish("arduino_updated", {"arduino": res.get("arduino")})
    return jsonify(res)


@app.route("/api/arduino/auto-connect/toggle", methods=["POST"])
def arduino_auto_connect_toggle():
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get("enabled", True))
    status = arduino.set_auto_connect(enabled)
    event_bus.publish("arduino_updated", {"arduino": status})
    return jsonify({"ok": True, "arduino": status})


@app.route("/api/arduino/test", methods=["POST"])
def arduino_test():
    data = request.get_json(silent=True) or {}
    command = (data.get("command") or "PING").strip().upper()
    res = arduino.send_signal(command)
    event_bus.publish("arduino_updated", {"arduino": res.get("status")})
    return jsonify(res)


def _start_port80_listener_if_permitted() -> None:
    """Tự động mở thêm cổng 80 nếu Python đã được cấp quyền (chỉ cần gõ IP không cần :5000)."""
    global PORT_80_ACTIVE
    if Config.PORT == 80:
        PORT_80_ACTIVE = True
        return
    try:
        from werkzeug.serving import make_server
        import threading

        srv80 = make_server(Config.HOST, 80, app, threaded=True)
        PORT_80_ACTIVE = True
        t = threading.Thread(target=srv80.serve_forever, daemon=True)
        t.start()
        print(" * Port 80 active: có thể truy cập trực tiếp bằng địa chỉ IP (không cần :5000)")
    except OSError:
        PORT_80_ACTIVE = False


if __name__ == "__main__":
    # Tự động khởi động USB Webcam trên Raspberry Pi để cả màn hình rời và Web hiển thị ngay
    pi_camera.start()
    _start_port80_listener_if_permitted()
    app.run(host=Config.HOST, port=Config.PORT, debug=Config.DEBUG, threaded=True)
