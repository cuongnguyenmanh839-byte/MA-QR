import json
import os
import threading
from datetime import datetime
from typing import Any, Dict

import mongomock
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import PyMongoError

from config import Config


class DatabaseManager:
    """
    Quản lý kết nối cơ sở dữ liệu MongoDB.
    - Ưu tiên kết nối MongoDB thật (pymongo) theo MONGO_URI.
    - Nếu máy chưa chạy dịch vụ mongod, tự động chuyển sang chế độ tương thích
      MongoDB nội bộ (mongomock + lưu file JSON) để hệ thống vẫn hoạt động và
      lưu trữ lịch sử đầy đủ.
    """

    COLLECTIONS = ("students", "sessions", "attendance_logs", "qr_generation_logs", "users", "settings")

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.client: Any = None
        self.db: Any = None
        self.mode: str = "disconnected"  # "mongodb" | "local_fallback"
        self.uri: str = Config.MONGO_URI
        self.db_name: str = Config.MONGO_DB_NAME
        self.last_error: str = ""
        self.connect()

    def connect(self, uri: str | None = None) -> Dict[str, Any]:
        with self._lock:
            if uri:
                self.uri = uri
            try:
                client = MongoClient(
                    self.uri,
                    serverSelectionTimeoutMS=Config.MONGO_TIMEOUT_MS,
                )
                client.admin.command("ping")
                self.client = client
                self.db = client[self.db_name]
                self.mode = "mongodb"
                self.last_error = ""
                self._ensure_indexes()
                return self.get_status()
            except Exception as exc:
                self.last_error = str(exc)
                self.client = mongomock.MongoClient()
                self.db = self.client[self.db_name]
                self.mode = "local_fallback"
                self._ensure_indexes()
                self._load_local_snapshot()
                return self.get_status()

    def _ensure_indexes(self) -> None:
        try:
            self.db.students.create_index([("student_id", ASCENDING)], unique=True)
            self.db.sessions.create_index([("session_code", ASCENDING)], unique=True)
            self.db.attendance_logs.create_index([("scan_time", DESCENDING)])
            self.db.attendance_logs.create_index([("session_code", ASCENDING), ("student_id", ASCENDING)])
            self.db.qr_generation_logs.create_index([("created_at", DESCENDING)])
            self.db.qr_generation_logs.create_index([("student_id", ASCENDING)])
            self.db.users.create_index([("username", ASCENDING)], unique=True)
        except PyMongoError:
            pass

    def _load_local_snapshot(self) -> None:
        if not os.path.exists(Config.LOCAL_FALLBACK_DB):
            return
        try:
            with open(Config.LOCAL_FALLBACK_DB, "r", encoding="utf-8") as f:
                snapshot = json.load(f)
            for col_name in self.COLLECTIONS:
                docs = snapshot.get(col_name, [])
                if docs:
                    self.db[col_name].delete_many({})
                    self.db[col_name].insert_many(docs)
        except Exception:
            pass

    def persist_if_local(self) -> None:
        """Lưu snapshot ra đĩa khi đang chạy ở chế độ Local MongoDB Fallback."""
        if self.mode != "local_fallback":
            return
        with self._lock:
            os.makedirs(Config.DATA_DIR, exist_ok=True)
            snapshot = {}
            for col_name in self.COLLECTIONS:
                docs = []
                for doc in self.db[col_name].find({}):
                    clean = dict(doc)
                    if "_id" in clean:
                        clean["_id"] = str(clean["_id"])
                    docs.append(clean)
                snapshot[col_name] = docs
            with open(Config.LOCAL_FALLBACK_DB, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, ensure_ascii=False, indent=2)

    @property
    def students(self):
        return self.db.students

    @property
    def sessions(self):
        return self.db.sessions

    @property
    def attendance_logs(self):
        return self.db.attendance_logs

    @property
    def qr_generation_logs(self):
        return self.db.qr_generation_logs

    @property
    def users(self):
        return self.db.users

    @property
    def settings(self):
        return self.db.settings

    def get_status(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "connected_to_mongodb": self.mode == "mongodb",
            "label": "MongoDB Server" if self.mode == "mongodb" else "Local MongoDB (Tương thích)",
            "uri": self.uri,
            "db_name": self.db_name,
            "last_error": self.last_error,
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
