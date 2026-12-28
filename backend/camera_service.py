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
    Dịch vụ USB Webcam trên Raspberry Pi tối ưu kiến trúc 2 luồng tách biệt (siêu mượt, không giật lag):
      - Luồng 1 (_capture_loop): Chỉ đọc khung hình từ /dev/video0 (buffersize=1),
        vẽ khung ngắm nhẹ và mã hóa MJPEG 640x360 mượt ~20-25 FPS.
      - Luồng 2 (_qr_worker_loop): Chạy bất đồng bộ riêng biệt để giải mã QR bằng pyzbar
        (ưu tiên vùng trung tâm trước để tăng tốc 4 lần), hoàn toàn không làm khựng luồng video.
    """

    def __init__(self, on_qr_detected: Callable[[str, bytes], None], device_index: int = 0) -> None:
        self._lock = threading.RLock()
        self._frame_event = threading.Event()
        self._on_qr_detected = on_qr_detected
        self.device_index = device_index
        self.running = False
        self.camera_ready = False
        self.last_error = ""
        self.resolution = ""

        self._cap_thread: Optional[threading.Thread] = None
        self._qr_thread: Optional[threading.Thread] = None
        self._latest_raw_frame: Optional[np.ndarray] = None
        self._latest_display_jpeg: Optional[bytes] = None
        self._last_qr_text = ""
        self._last_qr_time = 0.0
        self._last_box_until = 0.0
        self._last_box_pts: Optional[np.ndarray] = None
        self._clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

    def start(self, device_index: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            if device_index is not None:
                self.device_index = int(device_index)
            if self.running and self._cap_thread and self._cap_thread.is_alive():
                return self.get_status()

            self.running = True
            self.last_error = ""
            self._cap_thread = threading.Thread(target=self._capture_loop, daemon=True)
            self._qr_thread = threading.Thread(target=self._qr_worker_loop, daemon=True)
            self._cap_thread.start()
            self._qr_thread.start()

        for _ in range(25):
            if self.camera_ready or self.last_error:
                break
            time.sleep(0.1)
        return self.get_status()

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            self.running = False
            self.camera_ready = False
            self._latest_raw_frame = None
            self._latest_display_jpeg = None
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
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                cap.set(cv2.CAP_PROP_FPS, 25)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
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

    def _capture_loop(self) -> None:
        """Luồng đọc & phát video siêu mượt — không chạy giải mã QR trong luồng này."""
        cap = self._open_capture()
        if cap is None:
            with self._lock:
                self.camera_ready = False
                self.running = False
                self.last_error = "Không mở được USB Webcam (/dev/video0). Hãy kiểm tra cáp USB Camera trên Raspberry Pi."
            return

        with self._lock:
            self.camera_ready = True
            self.last_error = ""

        try:
            while self.running:
                ok, frame = cap.read()
                if not ok or frame is None:
                    time.sleep(0.03)
                    continue

                # Lưu tham chiếu khung hình gốc để luồng QR & chụp ảnh sử dụng (không encode JPEG thừa)
                with self._lock:
                    self._latest_raw_frame = frame

                # Thu nhỏ về 640px ngang cho luồng MJPEG cực nhẹ & mượt
                h, w = frame.shape[:2]
                if w > 640:
                    disp = cv2.resize(frame, (640, int(h * 640 / w)), interpolation=cv2.INTER_NEAREST)
                else:
                    disp = frame.copy()

                disp = self._draw_overlay(disp, scale_x=disp.shape[1] / w, scale_y=disp.shape[0] / h)
                ok_disp, disp_buf = cv2.imencode(".jpg", disp, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
                if ok_disp:
                    with self._lock:
                        self._latest_display_jpeg = disp_buf.tobytes()
                    self._frame_event.set()
        finally:
            cap.release()
            with self._lock:
                self.camera_ready = False

    def _qr_worker_loop(self) -> None:
        """Luồng nền tách biệt chuyên giải mã QR — giữ video luôn mượt tuyệt đối."""
        cv_detector = cv2.QRCodeDetector()
        cycle = 0
        while self.running:
            with self._lock:
                raw = self._latest_raw_frame
            if raw is None:
                time.sleep(0.1)
                continue

            frame = raw.copy()
            cycle += 1
            qr_text, pts = self._decode_qr_fast(frame, cv_detector, deep_pass=(cycle % 3 == 0))
            now = time.time()

            if qr_text:
                if pts is not None and len(pts) > 0:
                    with self._lock:
                        self._last_box_pts = pts
                        self._last_box_until = now + 1.5

                if qr_text != self._last_qr_text or (now - self._last_qr_time) >= 4.0:
                    self._last_qr_text = qr_text
                    self._last_qr_time = now
                    h, w = frame.shape[:2]
                    snap = cv2.resize(frame, (640, int(h * 640 / w))) if w > 640 else frame
                    ok_s, s_buf = cv2.imencode(".jpg", snap, [int(cv2.IMWRITE_JPEG_QUALITY), 84])
                    snap_bytes = s_buf.tobytes() if ok_s else b""
                    threading.Thread(
                        target=self._safe_trigger_callback,
                        args=(qr_text, snap_bytes),
                        daemon=True,
                    ).start()

            time.sleep(0.12)

    def _decode_qr_fast(
        self, frame: np.ndarray, cv_detector: cv2.QRCodeDetector, deep_pass: bool = False
    ) -> Tuple[str, Optional[np.ndarray]]:
        h, w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        if pyzbar_decode is not None:
            # 1. Quét nhanh vùng trung tâm (nơi có khung ngắm) trước -> nhanh gấp 3-4 lần
            rx0, ry0 = int(w * 0.18), int(h * 0.12)
            rx1, ry1 = int(w * 0.82), int(h * 0.88)
            roi = gray[ry0:ry1, rx0:rx1]

            res = pyzbar_decode(roi, symbols=[ZBarSymbol.QRCODE])
            if res:
                txt, pts = self._extract_pyzbar(res[0], offset=(rx0, ry0))
                if txt:
                    return txt, pts

            # 2. Nếu chưa thấy, tăng tương phản/độ nét vùng trung tâm (xử lý màn hình điện thoại)
            enhanced = self._clahe.apply(roi)
            res = pyzbar_decode(enhanced, symbols=[ZBarSymbol.QRCODE])
            if res:
                txt, pts = self._extract_pyzbar(res[0], offset=(rx0, ry0))
                if txt:
                    return txt, pts

            # 3. Chu kỳ sâu hơn: quét toàn khung hình + Otsu nếu QR nằm lệch mép
            if deep_pass:
                res = pyzbar_decode(gray, symbols=[ZBarSymbol.QRCODE])
                if res:
                    return self._extract_pyzbar(res[0])
                _, otsu = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
                res = pyzbar_decode(otsu, symbols=[ZBarSymbol.QRCODE])
                if res:
                    return self._extract_pyzbar(res[0], offset=(rx0, ry0))
        else:
            try:
                qr_text, points, _ = cv_detector.detectAndDecode(gray)
                if qr_text:
                    pts = points[0].astype(int) if (points is not None and len(points) > 0) else None
                    return qr_text.strip(), pts
            except Exception:
                pass

        return "", None

    @staticmethod
    def _extract_pyzbar(obj, offset: Tuple[int, int] = (0, 0)) -> Tuple[str, Optional[np.ndarray]]:
        text = obj.data.decode("utf-8", errors="ignore").strip()
        pts = None
        if getattr(obj, "polygon", None):
            ox, oy = offset
            pts = np.array([[p.x + ox, p.y + oy] for p in obj.polygon], dtype=np.int32)
        return text, pts

    def _safe_trigger_callback(self, qr_text: str, snap_bytes: bytes) -> None:
        try:
            self._on_qr_detected(qr_text, snap_bytes)
        except Exception:
            pass

    def _draw_overlay(self, frame: np.ndarray, scale_x: float = 1.0, scale_y: float = 1.0) -> np.ndarray:
        h, w = frame.shape[:2]
        box_size = int(min(w, h) * 0.58)
        x0 = (w - box_size) // 2
        y0 = (h - box_size) // 2
        x1 = x0 + box_size
        y1 = y0 + box_size
        clen = 26
        color = (233, 165, 14)
        t = 3

        cv2.line(frame, (x0, y0), (x0 + clen, y0), color, t)
        cv2.line(frame, (x0, y0), (x0, y0 + clen), color, t)
        cv2.line(frame, (x1, y0), (x1 - clen, y0), color, t)
        cv2.line(frame, (x1, y0), (x1, y0 + clen), color, t)
        cv2.line(frame, (x0, y1), (x0 + clen, y1), color, t)
        cv2.line(frame, (x0, y1), (x0, y1 - clen), color, t)
        cv2.line(frame, (x1, y1), (x1 - clen, y1), color, t)
        cv2.line(frame, (x1, y1), (x1, y1 - clen), color, t)

        if self._last_box_pts is not None and time.time() < self._last_box_until:
            scaled = self._last_box_pts.astype(np.float32)
            scaled[:, 0] *= scale_x
            scaled[:, 1] *= scale_y
            cv2.polylines(frame, [scaled.astype(np.int32).reshape((-1, 1, 2))], True, (74, 222, 128), 3)
        return frame

    def capture_snapshot_jpeg(self) -> Optional[bytes]:
        with self._lock:
            raw = self._latest_raw_frame
        if raw is None:
            return None
        h, w = raw.shape[:2]
        snap = cv2.resize(raw, (640, int(h * 640 / w))) if w > 640 else raw
        ok, buf = cv2.imencode(".jpg", snap, [int(cv2.IMWRITE_JPEG_QUALITY), 84])
        return buf.tobytes() if ok else None

    def mjpeg_generator(self) -> Generator[bytes, None, None]:
        if not self.running:
            self.start()

        while True:
            self._frame_event.wait(timeout=0.1)
            self._frame_event.clear()
            with self._lock:
                frame = self._latest_display_jpeg
                err = self.last_error
            if frame is None:
                frame = self._make_placeholder_jpeg(err or "Dang mo Camera Raspberry Pi...")
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            )

    def _make_placeholder_jpeg(self, text: str) -> bytes:
        img = np.zeros((360, 640, 3), dtype=np.uint8)
        img[:] = (44, 25, 10)
        cv2.putText(img, text[:48], (42, 185), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (235, 220, 190), 2, cv2.LINE_AA)
        _, buf = cv2.imencode(".jpg", img)
        return buf.tobytes()

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "ready": self.camera_ready,
                "device": f"/dev/video{self.device_index}",
                "resolution": self.resolution or "1280x720",
                "decoder": "pyzbar Async (2-thread)" if pyzbar_decode is not None else "OpenCV Async",
                "last_error": self.last_error,
            }
