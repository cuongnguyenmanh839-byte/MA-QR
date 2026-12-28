import threading
import time
from collections import deque
from datetime import datetime
from typing import Any, Dict, List, Optional

import serial
import serial.tools.list_ports

from config import Config


class ArduinoSerialController:
    """
    Bộ điều khiển giao tiếp USB Serial với Arduino Uno.
    Hỗ trợ:
      - Tự động nhận diện cổng COM / ttyACM / ttyUSB của Arduino Uno và tự động kết nối
      - Tự động phát hiện rút cáp USB và kết nối lại khi cắm lại mạch
      - Kết nối / ngắt kết nối thủ công, kiểm tra phản hồi PING -> PONG
      - Gửi lệnh điều khiển LED Xanh, LED Đỏ, Còi Buzzer theo trạng thái điểm danh
      - Lưu trạng thái mô phỏng phần cứng thời gian thực & nhật ký gói tin Serial
    """

    VALID_COMMANDS = {
        "PING",
        "ON_TIME",
        "LATE",
        "DUPLICATE",
        "INVALID",
        "TEST_GREEN",
        "TEST_YELLOW",
        "TEST_RED",
        "TEST_BUZZER",
        "OFF",
    }

    # USB Vendor ID phổ biến của Arduino Uno chính hãng & bản dùng chip nạp CH340/CP2102/FTDI
    ARDUINO_VIDS = {
        0x2341,  # Arduino LLC (Uno R3 chính hãng)
        0x2A03,  # Arduino Srl
        0x1A86,  # QinHeng Electronics (CH340/CH341 Uno clone)
        0x10C4,  # Silicon Labs (CP210x)
        0x0403,  # FTDI
    }

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._serial: Optional[serial.Serial] = None
        self.connected: bool = False
        self.port: str = ""
        self.port_description: str = ""
        self.baudrate: int = Config.SERIAL_BAUDRATE
        self.firmware_info: str = ""
        self.last_error: str = ""
        self.connected_at: str = ""
        self.connection_source: str = ""  # "AUTO" | "MANUAL"

        # Trạng thái tự động nhận diện cổng COM & kết nối Uno
        self.auto_connect_enabled: bool = True
        self.auto_scanning: bool = False
        self.last_scan_at: str = ""
        self.detected_ports_count: int = 0
        self._last_auto_attempt_ports: set[str] = set()

        # Trạng thái hiển thị phần cứng (LED Xanh D7, LED Vàng D6, LED Đỏ D5, Còi D4)
        self.hardware_state: Dict[str, Any] = {
            "led_green": False,
            "led_yellow": False,
            "led_red": False,
            "buzzer": False,
            "last_command": "OFF",
            "last_response": "",
            "last_updated": "",
            "signal_label": "Chờ tín hiệu điểm danh",
        }
        self._logs: deque = deque(maxlen=80)
        self._add_log("INFO", "Khởi tạo module điều khiển Arduino Uno (USB Serial).")
        self._add_log("INFO", "Đã bật chế độ tự động nhận diện cổng COM/USB Arduino Uno.")

        # Luồng nền tự động dò cổng COM và kết nối Arduino Uno
        self._watcher_thread = threading.Thread(target=self._auto_connect_loop, daemon=True)
        self._watcher_thread.start()

    def _now_str(self) -> str:
        return datetime.now().strftime("%H:%M:%S")

    def _add_log(self, direction: str, message: str) -> None:
        self._logs.appendleft(
            {
                "time": self._now_str(),
                "direction": direction,  # TX | RX | INFO | WARN | ERR | AUTO
                "message": message,
            }
        )

    def list_ports(self) -> List[Dict[str, Any]]:
        """Liệt kê tất cả cổng USB Serial / COM hiện có trên máy tính và nhận diện Arduino Uno."""
        ports = []
        for p in serial.tools.list_ports.comports():
            desc = p.description or "USB Serial Device"
            hwid = p.hwid or ""
            manufacturer = getattr(p, "manufacturer", "") or ""
            vid = getattr(p, "vid", None)
            pid = getattr(p, "pid", None)

            combined = f"{desc} {hwid} {manufacturer} {p.device}".lower()
            is_vid_match = vid in self.ARDUINO_VIDS if vid is not None else False
            is_name_match = any(
                key in combined
                for key in ("arduino", "uno", "ch340", "ch341", "cp210", "ftdi", "ttyacm", "ttyusb", "usb-serial", "usb serial")
            )
            # Bỏ qua cổng UART hệ thống mặc định trên Raspberry Pi (ttyAMA0) khỏi danh sách nhận diện Uno
            is_builtin_uart = "ttyama" in p.device.lower() or "ttys" in p.device.lower()
            is_arduino = (is_vid_match or is_name_match) and not is_builtin_uart

            ports.append(
                {
                    "device": p.device,
                    "description": desc,
                    "manufacturer": manufacturer,
                    "hwid": hwid,
                    "vid": f"0x{vid:04X}" if vid is not None else "",
                    "pid": f"0x{pid:04X}" if pid is not None else "",
                    "is_arduino_likely": is_arduino,
                    "connected": self.connected and self.port == p.device,
                }
            )
        ports.sort(key=lambda item: (not item["is_arduino_likely"], item["device"]))
        self.detected_ports_count = len(ports)
        self.last_scan_at = self._now_str()
        return ports

    def _auto_connect_loop(self) -> None:
        """Luồng nền tự động theo dõi cổng COM/USB: cắm Uno là tự nhận, rút cáp là tự báo."""
        time.sleep(1.0)
        while True:
            try:
                if self.connected:
                    # Kiểm tra xem cổng USB còn tồn tại trên hệ thống không
                    available_devices = {p.device for p in serial.tools.list_ports.comports()}
                    with self._lock:
                        if self.port and self.port not in available_devices:
                            old_port = self.port
                            self.disconnect(silent=True, keep_auto=True)
                            self._add_log("WARN", f"Phát hiện ngắt cáp USB tại {old_port}. Đang chờ tự động kết nối lại...")
                elif self.auto_connect_enabled:
                    self.auto_detect_and_connect(quiet=True)
            except Exception:
                pass
            time.sleep(3.0)

    def set_auto_connect(self, enabled: bool) -> Dict[str, Any]:
        with self._lock:
            self.auto_connect_enabled = bool(enabled)
            self._last_auto_attempt_ports.clear()
            state_txt = "BẬT" if self.auto_connect_enabled else "TẮT"
            self._add_log("AUTO", f"Chế độ tự động nhận diện cổng COM/USB: {state_txt}.")
        if self.auto_connect_enabled and not self.connected:
            self.auto_detect_and_connect(quiet=True)
        return self.get_status()

    def auto_detect_and_connect(
        self, baudrate: int = Config.SERIAL_BAUDRATE, quiet: bool = False
    ) -> Dict[str, Any]:
        """
        Tự động quét tất cả cổng COM / ttyACM / ttyUSB, ưu tiên cổng Arduino Uno,
        mở kết nối và gửi lệnh PING để xác nhận firmware.
        """
        with self._lock:
            if self.connected:
                return {
                    "ok": True,
                    "message": f"Arduino Uno đã kết nối sẵn tại cổng {self.port}.",
                    "port": self.port,
                    "ports": self.list_ports(),
                    "arduino": self.get_status(),
                }
            self.auto_scanning = True

        try:
            ports = self.list_ports()
            candidates = [p for p in ports if p["is_arduino_likely"]]

            if not candidates:
                self._last_auto_attempt_ports.clear()
                msg = "Chưa phát hiện cổng COM/USB của Arduino Uno. Hãy cắm cáp USB Arduino Uno vào máy tính."
                if not quiet:
                    self._add_log("AUTO", msg)
                return {
                    "ok": False,
                    "message": msg,
                    "port": "",
                    "ports": ports,
                    "arduino": self.get_status(),
                }

            for cand in candidates:
                dev = cand["device"]
                if quiet and dev in self._last_auto_attempt_ports:
                    continue

                self._add_log("AUTO", f"Phát hiện cổng khả nghi Arduino Uno: {dev} ({cand['description']}). Đang thử kết nối...")
                status = self.connect(
                    port=dev,
                    baudrate=baudrate,
                    source="AUTO",
                    port_description=cand["description"],
                )
                if status["connected"]:
                    self._last_auto_attempt_ports.clear()
                    return {
                        "ok": True,
                        "message": f"Tự động kết nối thành công Arduino Uno tại cổng {dev}!",
                        "port": dev,
                        "ports": self.list_ports(),
                        "arduino": status,
                    }
                else:
                    self._last_auto_attempt_ports.add(dev)

            msg = "Đã quét cổng khả dụng nhưng chưa thể mở kết nối Arduino Uno."
            if not quiet:
                self._add_log("WARN", msg)
            return {
                "ok": False,
                "message": msg,
                "port": "",
                "ports": ports,
                "arduino": self.get_status(),
            }
        finally:
            with self._lock:
                self.auto_scanning = False

    def connect(
        self,
        port: str,
        baudrate: int = Config.SERIAL_BAUDRATE,
        source: str = "MANUAL",
        port_description: str = "",
    ) -> Dict[str, Any]:
        """Mở kết nối USB Serial tới Arduino Uno."""
        with self._lock:
            self.disconnect(silent=True, keep_auto=True)
            if not port:
                self.last_error = "Vui lòng chọn cổng Serial (ví dụ: /dev/ttyACM0, /dev/ttyUSB0, COM3)."
                self._add_log("ERR", self.last_error)
                return self.get_status()

            try:
                ser = serial.Serial(
                    port=port,
                    baudrate=int(baudrate),
                    timeout=Config.SERIAL_TIMEOUT,
                    write_timeout=Config.SERIAL_TIMEOUT,
                )
                # Arduino Uno thường tự reset khi mở cổng Serial -> chờ ngắn
                time.sleep(1.6)
                ser.reset_input_buffer()

                self._serial = ser
                self.connected = True
                self.port = port
                self.port_description = port_description or port
                self.baudrate = int(baudrate)
                self.connection_source = source
                self.last_error = ""
                self.connected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self._add_log("INFO", f"Đã mở cổng {port} ({self.baudrate} bps) [{source}].")

                # Gửi PING để xác nhận firmware Arduino Uno
                reply = self._write_and_read("PING")
                if reply:
                    self.firmware_info = reply
                else:
                    self.firmware_info = "Đã kết nối cổng Serial (chưa nhận phản hồi PONG)"

                return self.get_status()
            except Exception as exc:
                self.connected = False
                self._serial = None
                self.port = ""
                self.port_description = ""
                self.firmware_info = ""
                self.connection_source = ""
                self.last_error = f"Không thể kết nối cổng {port}: {exc}"
                self._add_log("ERR", self.last_error)
                return self.get_status()

    def disconnect(self, silent: bool = False, keep_auto: bool = False) -> Dict[str, Any]:
        """Đóng kết nối Serial an toàn."""
        with self._lock:
            old_port = self.port
            if self._serial is not None:
                try:
                    if self._serial.is_open:
                        self._serial.close()
                except Exception:
                    pass
            self._serial = None
            self.connected = False
            self.port = ""
            self.port_description = ""
            self.firmware_info = ""
            self.connected_at = ""
            self.connection_source = ""
            if not keep_auto:
                # Nếu người dùng chủ động bấm Ngắt kết nối thì tạm tắt auto-connect để không tự kết nối lại ngay
                self.auto_connect_enabled = False
            if not silent and old_port:
                self._add_log("INFO", f"Đã ngắt kết nối Arduino Uno tại cổng {old_port}.")
            return self.get_status()

    def _write_and_read(self, command: str) -> str:
        if not self.connected or self._serial is None or not self._serial.is_open:
            return ""
        try:
            payload = (command.strip().upper() + "\n").encode("utf-8")
            self._serial.write(payload)
            self._serial.flush()
            self._add_log("TX", command.strip().upper())

            line = self._serial.readline().decode("utf-8", errors="ignore").strip()
            if line:
                self._add_log("RX", line)
            return line
        except Exception as exc:
            self.last_error = f"Lỗi truyền Serial: {exc}"
            self._add_log("ERR", self.last_error)
            self.disconnect(silent=True, keep_auto=True)
            return ""

    def _update_visual_state(self, command: str, response: str) -> None:
        mapping = {
            "ON_TIME": (True, False, False, True, "Đúng giờ: LED Xanh (D7) sáng + 1 bíp ngắn"),
            "LATE": (False, True, False, True, "Đi muộn: LED Vàng (D6) sáng + 2 bíp"),
            "DUPLICATE": (False, True, True, True, "Đã điểm danh: LED Vàng & Đỏ nhấp nháy + 2 bíp ngắn"),
            "INVALID": (False, False, True, True, "Không hợp lệ: LED Đỏ (D5) sáng dài + còi cảnh báo"),
            "TEST_GREEN": (True, False, False, True, "Kiểm tra: LED Xanh (D7) sáng + 1 bíp"),
            "TEST_YELLOW": (False, True, False, True, "Kiểm tra: LED Vàng (D6) sáng + 1 bíp"),
            "TEST_RED": (False, False, True, True, "Kiểm tra: LED Đỏ (D5) sáng + 1 bíp"),
            "TEST_BUZZER": (False, False, False, True, "Kiểm tra: Còi Buzzer (D4) phát 2 âm thanh"),
            "OFF": (False, False, False, False, "Đã tắt toàn bộ LED & Còi"),
            "PING": (
                self.hardware_state["led_green"],
                self.hardware_state.get("led_yellow", False),
                self.hardware_state["led_red"],
                self.hardware_state["buzzer"],
                "Đã kiểm tra kết nối Arduino Uno (PING)",
            ),
        }
        green, yellow, red, buzzer, label = mapping.get(command, (False, False, False, False, command))
        self.hardware_state = {
            "led_green": green,
            "led_yellow": yellow,
            "led_red": red,
            "buzzer": buzzer,
            "last_command": command,
            "last_response": response,
            "last_updated": self._now_str(),
            "signal_label": label,
        }

    def send_signal(self, command: str) -> Dict[str, Any]:
        """Gửi lệnh điều khiển LED & Còi tới Arduino Uno (hoặc chạy mô phỏng nếu chưa cắm mạch)."""
        cmd = command.strip().upper()
        if cmd not in self.VALID_COMMANDS:
            return {
                "ok": False,
                "delivered": False,
                "error": f"Lệnh không hợp lệ: {cmd}",
                "status": self.get_status(),
            }

        with self._lock:
            if self.connected and self._serial is not None and self._serial.is_open:
                reply = self._write_and_read(cmd)
                self._update_visual_state(cmd, reply or "SENT")
                return {
                    "ok": True,
                    "delivered": True,
                    "mode": "hardware",
                    "command": cmd,
                    "response": reply or "SENT",
                    "status": self.get_status(),
                }
            else:
                self._add_log("WARN", f"[Mô phỏng] Chưa kết nối Uno -> mô phỏng lệnh {cmd}")
                self._update_visual_state(cmd, "SIMULATED")
                return {
                    "ok": True,
                    "delivered": False,
                    "mode": "simulation",
                    "command": cmd,
                    "response": "SIMULATED (Chưa kết nối Arduino Uno)",
                    "status": self.get_status(),
                }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            if self.connected and (self._serial is None or not self._serial.is_open):
                self.connected = False
                self.port = ""

            if self.connected:
                status_text = f"Đã kết nối ({self.port})"
                mode = "HARDWARE"
            elif self.auto_connect_enabled:
                status_text = "Đang chờ tự động nhận diện cổng COM/USB"
                mode = "AUTO_WAITING"
            else:
                status_text = "Chưa kết nối (Chế độ mô phỏng)"
                mode = "SIMULATION"

            return {
                "connected": self.connected,
                "mode": mode,
                "status_text": status_text,
                "port": self.port,
                "port_description": self.port_description,
                "baudrate": self.baudrate,
                "connection_source": self.connection_source,
                "firmware_info": self.firmware_info,
                "connected_at": self.connected_at,
                "last_error": self.last_error,
                "auto_connect_enabled": self.auto_connect_enabled,
                "auto_scanning": self.auto_scanning,
                "last_scan_at": self.last_scan_at,
                "detected_ports_count": self.detected_ports_count,
                "hardware_state": dict(self.hardware_state),
                "pins": {
                    "led_green": "D7",
                    "led_yellow": "D6",
                    "led_red": "D5",
                    "buzzer": "D4",
                },
                "logs": list(self._logs),
            }
