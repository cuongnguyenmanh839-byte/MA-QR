/*
 * ============================================================================
 * HỆ THỐNG ĐIỂM DANH SINH VIÊN TỰ ĐỘNG SỬ DỤNG MÃ QR CODE - ICTU
 * Firmware điều khiển phần cứng trên Arduino Uno (USB Serial)
 * ============================================================================
 * Sơ đồ đấu nối phần cứng (Arduino Uno):
 *   - LED Xanh (Green LED)  : Chân D7 -> Điện trở 220Ω -> Anode (+) -> Cathode (-) -> GND
 *   - LED Vàng (Yellow LED) : Chân D6 -> Điện trở 220Ω -> Anode (+) -> Cathode (-) -> GND
 *   - LED Đỏ   (Red LED)    : Chân D5 -> Điện trở 220Ω -> Anode (+) -> Cathode (-) -> GND
 *   - Còi Buzzer            : Chân D4 -> Chân (+) Buzzer -> Chân (-) Buzzer -> GND
 *
 * Giao tiếp USB Serial:
 *   - Tốc độ Baud: 9600 bps
 *   - Kết thúc lệnh bằng ký tự xuống dòng ('\n')
 *
 * Tập lệnh hỗ trợ từ máy tính / Raspberry Pi (Python):
 *   - PING        : Kiểm tra kết nối -> trả về "PONG:ICTU_QR_UNO"
 *   - ON_TIME     : Điểm danh đúng giờ (LED Xanh D7 sáng + 1 tiếng bíp ngắn)
 *   - LATE        : Điểm danh đi muộn (LED Vàng D6 sáng/nhấp nháy + 2 tiếng bíp)
 *   - DUPLICATE   : Đã điểm danh trước đó (LED Vàng D6 nhấp nháy nhanh + 2 bíp ngắn)
 *   - INVALID     : Mã QR không hợp lệ (LED Đỏ D5 sáng dài + 1 tiếng bíp cảnh báo)
 *   - TEST_GREEN  : Kiểm tra LED Xanh (D7)
 *   - TEST_YELLOW : Kiểm tra LED Vàng (D6)
 *   - TEST_RED    : Kiểm tra LED Đỏ (D5)
 *   - TEST_BUZZER : Kiểm tra Còi Buzzer (D4)
 *   - OFF         : Tắt toàn bộ LED và Còi
 * ============================================================================
 */

const int LED_GREEN_PIN  = 7;
const int LED_YELLOW_PIN = 6;
const int LED_RED_PIN    = 5;
const int BUZZER_PIN     = 4;

// Đặt true nếu dùng còi thụ động (Passive Buzzer - phát được nhiều cao độ)
// Đặt false nếu dùng còi chủ động (Active Buzzer - chỉ cần cấp mức HIGH)
const bool USE_PASSIVE_BUZZER = true;

String serialBuffer = "";

void buzzerOn(unsigned int freq, unsigned long durationMs) {
  if (USE_PASSIVE_BUZZER) {
    tone(BUZZER_PIN, freq, durationMs);
    delay(durationMs);
    noTone(BUZZER_PIN);
  } else {
    digitalWrite(BUZZER_PIN, HIGH);
    delay(durationMs);
    digitalWrite(BUZZER_PIN, LOW);
  }
}

void turnAllOff() {
  digitalWrite(LED_GREEN_PIN, LOW);
  digitalWrite(LED_YELLOW_PIN, LOW);
  digitalWrite(LED_RED_PIN, LOW);
  noTone(BUZZER_PIN);
  digitalWrite(BUZZER_PIN, LOW);
}

void signalOnTime() {
  turnAllOff();
  digitalWrite(LED_GREEN_PIN, HIGH);
  buzzerOn(1400, 180);
  delay(1200);
  digitalWrite(LED_GREEN_PIN, LOW);
}

void signalLate() {
  turnAllOff();
  for (int i = 0; i < 2; i++) {
    digitalWrite(LED_YELLOW_PIN, HIGH);
    buzzerOn(900, 180);
    delay(140);
    digitalWrite(LED_YELLOW_PIN, LOW);
    delay(120);
  }
  digitalWrite(LED_YELLOW_PIN, HIGH);
  delay(700);
  digitalWrite(LED_YELLOW_PIN, LOW);
}

void signalDuplicate() {
  turnAllOff();
  for (int i = 0; i < 2; i++) {
    digitalWrite(LED_YELLOW_PIN, HIGH);
    digitalWrite(LED_RED_PIN, HIGH);
    buzzerOn(650, 120);
    delay(100);
    digitalWrite(LED_YELLOW_PIN, LOW);
    digitalWrite(LED_RED_PIN, LOW);
    delay(100);
  }
}

void signalInvalid() {
  turnAllOff();
  digitalWrite(LED_RED_PIN, HIGH);
  buzzerOn(380, 650);
  delay(950);
  digitalWrite(LED_RED_PIN, LOW);
}

void signalTestGreen() {
  turnAllOff();
  digitalWrite(LED_GREEN_PIN, HIGH);
  buzzerOn(1300, 120);
  delay(1000);
  digitalWrite(LED_GREEN_PIN, LOW);
}

void signalTestYellow() {
  turnAllOff();
  digitalWrite(LED_YELLOW_PIN, HIGH);
  buzzerOn(950, 120);
  delay(1000);
  digitalWrite(LED_YELLOW_PIN, LOW);
}

void signalTestRed() {
  turnAllOff();
  digitalWrite(LED_RED_PIN, HIGH);
  buzzerOn(500, 120);
  delay(1000);
  digitalWrite(LED_RED_PIN, LOW);
}

void signalTestBuzzer() {
  turnAllOff();
  buzzerOn(1000, 140);
  delay(100);
  buzzerOn(1500, 180);
}

void processCommand(String cmd) {
  cmd.trim();
  cmd.toUpperCase();
  if (cmd.length() == 0) return;

  if (cmd == "PING") {
    Serial.println("PONG:ICTU_QR_UNO");
  } else if (cmd == "ON_TIME") {
    Serial.println("ACK:ON_TIME");
    signalOnTime();
  } else if (cmd == "LATE") {
    Serial.println("ACK:LATE");
    signalLate();
  } else if (cmd == "DUPLICATE") {
    Serial.println("ACK:DUPLICATE");
    signalDuplicate();
  } else if (cmd == "INVALID") {
    Serial.println("ACK:INVALID");
    signalInvalid();
  } else if (cmd == "TEST_GREEN") {
    Serial.println("ACK:TEST_GREEN");
    signalTestGreen();
  } else if (cmd == "TEST_YELLOW") {
    Serial.println("ACK:TEST_YELLOW");
    signalTestYellow();
  } else if (cmd == "TEST_RED") {
    Serial.println("ACK:TEST_RED");
    signalTestRed();
  } else if (cmd == "TEST_BUZZER") {
    Serial.println("ACK:TEST_BUZZER");
    signalTestBuzzer();
  } else if (cmd == "OFF") {
    turnAllOff();
    Serial.println("ACK:OFF");
  } else {
    Serial.print("ERR:UNKNOWN_CMD:");
    Serial.println(cmd);
  }
}

void setup() {
  pinMode(LED_GREEN_PIN, OUTPUT);
  pinMode(LED_YELLOW_PIN, OUTPUT);
  pinMode(LED_RED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  turnAllOff();

  Serial.begin(9600);
  while (!Serial) {
    ; // Đợi cổng Serial sẵn sàng
  }

  // Hiệu ứng khởi động lần lượt 3 đèn Xanh -> Vàng -> Đỏ + Còi
  digitalWrite(LED_GREEN_PIN, HIGH);
  delay(160);
  digitalWrite(LED_GREEN_PIN, LOW);
  digitalWrite(LED_YELLOW_PIN, HIGH);
  delay(160);
  digitalWrite(LED_YELLOW_PIN, LOW);
  digitalWrite(LED_RED_PIN, HIGH);
  delay(160);
  digitalWrite(LED_RED_PIN, LOW);
  buzzerOn(1300, 120);

  Serial.println("READY:ICTU_QR_UNO");
}

void loop() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      if (serialBuffer.length() > 0) {
        processCommand(serialBuffer);
        serialBuffer = "";
      }
    } else {
      if (serialBuffer.length() < 64) {
        serialBuffer += c;
      }
    }
  }
}
