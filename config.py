import os


class Config:
    """Cấu hình chung cho Hệ thống Điểm danh Sinh viên QR Code - ICTU."""

    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    DATA_DIR = os.path.join(BASE_DIR, "data")
    LOGO_PATH = os.path.join(BASE_DIR, "static", "img", "ictu-logo.png")
    LOCAL_FALLBACK_DB = os.path.join(DATA_DIR, "local_mongo_snapshot.json")

    # MongoDB configuration
    MONGO_URI = os.environ.get("MONGO_URI", "mongodb://localhost:27017/")
    MONGO_DB_NAME = os.environ.get("MONGO_DB_NAME", "ictu_qr_attendance")
    MONGO_TIMEOUT_MS = int(os.environ.get("MONGO_TIMEOUT_MS", "2000"))

    # QR Security Secret (dùng để tạo chữ ký xác thực mã QR chống giả mạo)
    QR_SECRET_KEY = os.environ.get("QR_SECRET_KEY", "ICTU-QR-ATTENDANCE-2026-SECRET")

    # Arduino Uno Serial default settings
    SERIAL_BAUDRATE = int(os.environ.get("SERIAL_BAUDRATE", "9600"))
    SERIAL_TIMEOUT = float(os.environ.get("SERIAL_TIMEOUT", "1.0"))

    # Flask server settings
    HOST = os.environ.get("FLASK_HOST", "0.0.0.0")
    PORT = int(os.environ.get("FLASK_PORT", "5000"))
    DEBUG = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
