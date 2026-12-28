import threading
import time
from typing import Any, Callable, Dict, Generator, Optional, Tuple

import cv2
import numpy as np

try:
    from pyzbar.pyzbar import ZBarSymbol, decode as pyzbar_decode
except ImportError:
    pyzbar_decode = None
    ZBarSymbol = None


class PiCameraService:
    """
    Dịch vụ quản lý USB Webcam / Camera gắn trực tiếp trên Raspberry Pi.
    - Mở trực tiếp /dev/video0 ở độ phân giải HD (1280x720) để mã QR cực sắc nét.
    - Dùng pyzbar + tiền xử lý tăng nét/tương phản (CLAHE + Unsharp + Otsu)
      kết hợp fallback OpenCV QRCodeDetector để quét siêu nhạy cả màn hình điện thoại lẫn thẻ giấy.
    - Stream MJPEG mượt đồng thời ra cả Web Quản trị (/) và Màn hình Rời (/kiosk).
    - Tự động chụp ảnh minh chứng sắc nét khi quét thành công.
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
        self._clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))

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

        for _ in range(25):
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
                # Ưu tiên MJPG + 1280x720 để tốc độ khung hình cao và QR sắc nét
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                cap.set(cv2.CAP_PROP_FPS, 20)
                cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
                ok, frame = cap.read()
                if not ok or frame is None:
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                    ok, frame = cap.read()
                if ok and frame is not None:
                    self.device_index = idx
                    h, w = frame.shape[:2]
                    self.resolution = f"{w}x{h}"
                    return cap
                cap.release()
        return None

    def _decode_qr_fast(
        self, frame: np.ndarray, cv_detector: cv2.QRCodeDetector
    ) -> Tuple[str, Optional[np.ndarray]]:
        """
        Giải mã QR đa tầng siêu nhạy:
        1. pyzbar trên ảnh xám gốc (nhanh & chính xác nhất)
        2. pyzbar trên ảnh tăng nét + tăng tương phản CLAHE (xử lý màn hình điện thoại hơi mờ/chói)
        3. pyzbar trên ảnh nhị phân Otsu
        4. Dự phòng OpenCV QRCodeDetector
        """
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        if pyzbar_decode is not None:
            # Tầng 1: Grayscale gốc
            res = pyzbar_decode(gray, symbols=[ZBarSymbol.QRCODE])
            if res:
                return self._extract_pyzbar(res[0])

            # Tầng 2: Tăng nét + CLAHE (rất hiệu quả cho QR trên màn hình điện thoại)
            enhanced = self._clahe.apply(gray)
            sharpened = cv2.addWeighted(enhanced, 1.65, cv2.GaussianBlur(enhanced, (0, 0), 1.8), -0.65, 0)
            res = pyzbar_decode(sharpened, symbols=[ZBarSymbol.QRCODE])
            if res:
                return self._extract_pyzbar(res[0])

            # Tầng 3: Ngưỡng nhị phân Otsu
            _, otsu = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            res = pyzbar_decode(otsu, symbols=[ZBarSymbol.QRCODE])
            if res:
                return self._extract_pyzbar(res[0])

        # Tầng 4: Fallback OpenCV QRCodeDetector
        try:
            qr_text, points, _ = cv_detector.detectAndDecode(gray)
            if qr_text:
                pts = points[0].astype(int) if (points is not None and len(points) > 0) else None
                return qr_text.strip(), pts
        except Exception:
            pass

        return "", None

    @staticmethod
    def _extract_pyzbar(obj) -> Tuple[str, Optional[np.ndarray]]:
        text = obj.data.decode("utf-8", errors="ignore").strip()
        pts = None
        if getattr(obj, "polygon", None):
            pts = np.array([[p.x, p.y] for p in obj.polygon], dtype=np.int32)
        return text, pts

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
                    time.sleep(0.06)
                    continue

                frame_counter += 1
                clean_frame = frame.copy()

                # Quét QR mỗi 2 khung hình để vừa siêu nhạy vừa mát CPU Raspberry Pi
                if frame_counter % 2 == 0:
                    qr_text, pts = self._decode_qr_fast(clean_frame, detector)
                    now = time.time()
                    if qr_text:
                        if pts is not None and len(pts) > 0:
                            self._last_box_pts = pts
                            self._last_box_until = now + 1.6

                        if qr_text != self._last_qr_text or (now - self._last_qr_time) >= 4.0:
                            self._last_qr_text = qr_text
                            self._last_qr_time = now
                            # Resize ảnh chụp minh chứng gọn đẹp (720px ngang)
                            h, w = clean_frame.shape[:2]
                            snap_img = cv2.resize(clean_frame, (720, int(h * 720 / w))) if w > 720 else clean_frame
                            ok_snap, snap_buf = cv2.imencode(".jpg", snap_img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                            snap_bytes = snap_buf.tobytes() if ok_snap else b""
                            threading.Thread(
                                target=self._safe_trigger_callback,
                                args=(qr_text, snap_bytes),
                                daemon=True,
                            ).start()

                # Resize khung hiển thị stream xuống 800px ngang cho mượt trình duyệt
                display_frame = self._draw_overlay(frame)
                dh, dw = display_frame.shape[:2]
                if dw > 800:
                    display_frame = cv2.resize(display_frame, (800, int(dh * 800 / dw)))

                ok_disp, disp_buf = cv2.imencode(".jpg", display_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 76])
                ok_clean, clean_buf = cv2.imencode(".jpg", clean_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])

                with self._lock:
                    if ok_disp:
                        self._latest_display_jpeg = disp_buf.tobytes()
                    if ok_clean:
                        self._latest_clean_jpeg = clean_buf.tobytes()

                time.sleep(0.025)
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
        box_size = int(min(w, h) * 0.56)
        x0 = (w - box_size) // 2
        y0 = (h - box_size) // 2
        x1 = x0 + box_size
        y1 = y0 + box_size
        clen = max(28, box_size // 8)
        color = (233, 165, 14)  # Sky blue BGR
        t = 4 if w >= 1000 else 3

        cv2.line(frame, (x0, y0), (x0 + clen, y0), color, t)
        cv2.line(frame, (x0, y0), (x0, y0 + clen), color, t)
        cv2.line(frame, (x1, y0), (x1 - clen, y0), color, t)
        cv2.line(frame, (x1, y0), (x1, y0 + clen), color, t)
        cv2.line(frame, (x0, y1), (x0 + clen, y1), color, t)
        cv2.line(frame, (x0, y1), (x0, y1 - clen), color, t)
        cv2.line(frame, (x1, y1), (x1 - clen, y1), color, t)
        cv2.line(frame, (x1, y1), (x1, y1 - clen), color, t)

        if self._last_box_pts is not None and time.time() < self._last_box_until:
            pts = self._last_box_pts.reshape((-1, 1, 2))
            cv2.polylines(frame, [pts], True, (74, 222, 128), t + 1)
        return frame

    def capture_snapshot_jpeg(self) -> Optional[bytes]:
        with self._lock:
            return self._latest_clean_jpeg

    def mjpeg_generator(self) -> Generator[bytes, None, None]:
        if not self.running:
            self.start()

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
            time.sleep(0.045)

    def _make_placeholder_jpeg(self, text: str) -> bytes:
        img = np.zeros((480, 640, 3), dtype=np.uint8)
        img[:] = (44, 25, 10)
        cv2.putText(img, text[:48], (42, 245), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (235, 220, 190), 2, cv2.LINE_AA)
        _, buf = cv2.imencode(".jpg", img)
        return buf.tobytes()

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "ready": self.camera_ready,
                "device": f"/dev/video{self.device_index}",
                "resolution": self.resolution or "1280x720",
                "decoder": "pyzbar + OpenCV" if pyzbar_decode is not None else "OpenCV",
                "last_error": self.last_error,
            }
