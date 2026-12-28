import threading
import time
from typing import Any, Callable, Dict, Generator, Optional

import cv2
import numpy as np


class PiCameraService:
    """
    Dịch vụ quản lý USB Webcam / Camera gắn trực tiếp trên Raspberry Pi bằng OpenCV.
    - Mở trực tiếp /dev/video0 trên Pi (không bị trình duyệt chặn quyền HTTPS).
    - Stream MJPEG mượt đồng thời ra cả Web Quản trị (/) và Màn hình Rời (/kiosk).
    - Tự động nhận diện & giải mã mã QR thời gian thực bằng cv2.QRCodeDetector.
    - Tự động chụp ảnh minh chứng sắc nét (không dính khung vẽ) khi quét thành công.
    """

    def __init__(self, on_qr_detected: Callable[[str, bytes], None], device_index: int = 0) -> None:
        self._lock = threading.RLock()
        self._on_qr_detected = on_qr_detected
        self.device_index = device_index
        self.running = False
        self.camera_ready = False
        self.last_error = ""
        self.resolution = ""

        self._thread: Optional[threading.Thread] = None
        self._latest_display_jpeg: Optional[bytes] = None
        self._latest_clean_jpeg: Optional[bytes] = None
        self._last_qr_text = ""
        self._last_qr_time = 0.0
        self._last_box_until = 0.0
        self._last_box_pts: Optional[np.ndarray] = None
        self._last_box_label = ""

    def start(self, device_index: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            if device_index is not None:
                self.device_index = int(device_index)
            if self.running and self._thread and self._thread.is_alive():
                return self.get_status()

            self.running = True
            self.last_error = ""
            self._thread = threading.Thread(target=self._capture_loop, daemon=True)
            self._thread.start()

        # Đợi ngắn để kiểm tra mở camera thành công hay chưa
        for _ in range(20):
            if self.camera_ready or self.last_error:
                break
            time.sleep(0.1)
        return self.get_status()

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            self.running = False
            self.camera_ready = False
            self._latest_display_jpeg = None
            self._latest_clean_jpeg = None
        return self.get_status()

    def _open_capture(self) -> Optional[cv2.VideoCapture]:
        # Thử mở theo chỉ số cấu hình, ưu tiên V4L2 trên Linux/Raspberry Pi
        indices = [self.device_index, 0, 1, 2]
        tried = set()
        for idx in indices:
            if idx in tried:
                continue
            tried.add(idx)
            cap = cv2.VideoCapture(idx, cv2.CAP_V4L2)
            if not cap.isOpened():
                cap.release()
                cap = cv2.VideoCapture(idx)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                cap.set(cv2.CAP_PROP_FPS, 20)
                ok, frame = cap.read()
                if ok and frame is not None:
                    self.device_index = idx
                    h, w = frame.shape[:2]
                    self.resolution = f"{w}x{h}"
                    return cap
                cap.release()
        return None

    def _capture_loop(self) -> None:
        cap = self._open_capture()
        if cap is None:
            with self._lock:
                self.camera_ready = False
                self.running = False
                self.last_error = "Không mở được USB Webcam (/dev/video0). Hãy kiểm tra cáp USB Camera trên Raspberry Pi."
            return

        detector = cv2.QRCodeDetector()
        with self._lock:
            self.camera_ready = True
            self.last_error = ""

        frame_counter = 0
        try:
            while self.running:
                ok, frame = cap.read()
                if not ok or frame is None:
                    time.sleep(0.08)
                    continue

                frame_counter += 1
                clean_frame = frame.copy()

                # Quét QR mỗi 2 khung hình để tiết kiệm CPU Raspberry Pi nhưng vẫn cực nhạy
                if frame_counter % 2 == 0:
                    try:
                        qr_text, points, _ = detector.detectAndDecode(clean_frame)
                    except Exception:
                        qr_text, points = "", None

                    now = time.time()
                    if qr_text:
                        qr_text = qr_text.strip()
                        if points is not None and len(points) > 0:
                            self._last_box_pts = points[0].astype(int)
                            self._last_box_until = now + 1.5
                            self._last_box_label = "DA NHAN DIEN QR"

                        if qr_text != self._last_qr_text or (now - self._last_qr_time) >= 4.0:
                            self._last_qr_text = qr_text
                            self._last_qr_time = now
                            ok_snap, snap_buf = cv2.imencode(".jpg", clean_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                            snap_bytes = snap_buf.tobytes() if ok_snap else b""
                            threading.Thread(
                                target=self._safe_trigger_callback,
                                args=(qr_text, snap_bytes),
                                daemon=True,
                            ).start()

                # Vẽ khung ngắm QR hiện đại trên luồng hiển thị
                display_frame = self._draw_overlay(frame)

                ok_disp, disp_buf = cv2.imencode(".jpg", display_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
                ok_clean, clean_buf = cv2.imencode(".jpg", clean_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])

                with self._lock:
                    if ok_disp:
                        self._latest_display_jpeg = disp_buf.tobytes()
                    if ok_clean:
                        self._latest_clean_jpeg = clean_buf.tobytes()

                time.sleep(0.03)
        finally:
            cap.release()
            with self._lock:
                self.camera_ready = False

    def _safe_trigger_callback(self, qr_text: str, snap_bytes: bytes) -> None:
        try:
            self._on_qr_detected(qr_text, snap_bytes)
        except Exception:
            pass

    def _draw_overlay(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        # Vẽ 4 góc khung ngắm ở giữa màn hình
        box_size = int(min(w, h) * 0.56)
        x0 = (w - box_size) // 2
        y0 = (h - box_size) // 2
        x1 = x0 + box_size
        y1 = y0 + box_size
        clen = 28
        color = (233, 165, 14)  # Sky blue BGR (#0EA5E9)
        t = 3

        cv2.line(frame, (x0, y0), (x0 + clen, y0), color, t)
        cv2.line(frame, (x0, y0), (x0, y0 + clen), color, t)
        cv2.line(frame, (x1, y0), (x1 - clen, y0), color, t)
        cv2.line(frame, (x1, y0), (x1, y0 + clen), color, t)
        cv2.line(frame, (x0, y1), (x0 + clen, y1), color, t)
        cv2.line(frame, (x0, y1), (x0, y1 - clen), color, t)
        cv2.line(frame, (x1, y1), (x1 - clen, y1), color, t)
        cv2.line(frame, (x1, y1), (x1, y1 - clen), color, t)

        # Vẽ khung xanh lá bao quanh mã QR vừa phát hiện
        if self._last_box_pts is not None and time.time() < self._last_box_until:
            pts = self._last_box_pts.reshape((-1, 1, 2))
            cv2.polylines(frame, [pts], True, (74, 222, 128), 3)
        return frame

    def capture_snapshot_jpeg(self) -> Optional[bytes]:
        with self._lock:
            return self._latest_clean_jpeg

    def mjpeg_generator(self) -> Generator[bytes, None, None]:
        """Trả về luồng MJPEG cho thẻ <img src='/api/camera/stream'>."""
        if not self.running:
            self.start()

        placeholder = self._make_placeholder_jpeg("Dang khoi dong USB Camera Raspberry Pi...")
        while True:
            with self._lock:
                frame = self._latest_display_jpeg
                err = self.last_error
            if frame is None:
                frame = self._make_placeholder_jpeg(err or "Dang mo Camera Raspberry Pi...")
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            )
            time.sleep(0.05)

    def _make_placeholder_jpeg(self, text: str) -> bytes:
        img = np.zeros((480, 640, 3), dtype=np.uint8)
        img[:] = (44, 25, 10)  # Deep navy BGR
        cv2.putText(img, text[:48], (42, 245), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (235, 220, 190), 2, cv2.LINE_AA)
        _, buf = cv2.imencode(".jpg", img)
        return buf.tobytes()

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "ready": self.camera_ready,
                "device": f"/dev/video{self.device_index}",
                "resolution": self.resolution or "640x480",
                "last_error": self.last_error,
            }
