import hashlib
import hmac
import io
import os
from typing import Tuple

import qrcode
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from config import Config


def generate_signature(student_id: str) -> str:
    """Tạo chữ ký HMAC-SHA256 rút gọn (12 ký tự hex) cho mã sinh viên."""
    normalized = student_id.strip().upper()
    digest = hmac.new(
        Config.QR_SECRET_KEY.encode("utf-8"),
        f"ICTU:QR:v1:{normalized}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return digest[:12].upper()


def build_qr_payload(student_id: str) -> str:
    """Tạo chuỗi nội dung mã QR chuẩn hóa cho sinh viên ICTU."""
    normalized = student_id.strip().upper()
    sig = generate_signature(normalized)
    return f"ICTU|V1|{normalized}|{sig}"


def verify_qr_payload(raw_data: str) -> Tuple[bool, str, str]:
    """
    Xác thực chuỗi mã QR được quét.
    Trả về: (is_valid, student_id, error_message)
    """
    if not raw_data or not isinstance(raw_data, str):
        return False, "", "Mã QR trống hoặc không đọc được."

    text = raw_data.strip()
    parts = text.split("|")
    if len(parts) != 4 or parts[0].upper() != "ICTU" or parts[1].upper() != "V1":
        return False, "", "Định dạng mã QR không thuộc hệ thống ICTU."

    student_id = parts[2].strip().upper()
    provided_sig = parts[3].strip().upper()
    expected_sig = generate_signature(student_id)

    if not hmac.compare_digest(provided_sig, expected_sig):
        return False, student_id, "Chữ ký xác thực mã QR không hợp lệ (nghi ngờ giả mạo)."

    return True, student_id, ""


def _load_font(size: int, bold: bool = False):
    """Tải font hỗ trợ tiếng Việt có sẵn trên hệ thống Linux/Windows."""
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf" if bold else "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _make_circular_logo(size: int, border_px: int = 6) -> Image.Image | None:
    """Cắt logo ICTU theo mặt nạ hình tròn mượt (không còn viền góc vuông trắng)."""
    if not os.path.exists(Config.LOGO_PATH):
        return None
    try:
        raw = Image.open(Config.LOGO_PATH).convert("RGBA")
        # Render ở độ phân giải gấp 2 để khử răng cưa hình tròn
        hi = size * 2
        inner_hi = (size - border_px * 2) * 2
        logo_resized = raw.resize((inner_hi, inner_hi), Image.Resampling.LANCZOS)

        # Tạo mask tròn cắt gọn logo
        logo_mask = Image.new("L", (inner_hi, inner_hi), 0)
        ImageDraw.Draw(logo_mask).ellipse((0, 0, inner_hi - 1, inner_hi - 1), fill=255)

        badge = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(badge)
        bdraw.ellipse((0, 0, hi - 1, hi - 1), fill=(255, 255, 255, 255))

        offset = (hi - inner_hi) // 2
        badge.paste(logo_resized, (offset, offset), logo_mask)
        return badge.resize((size, size), Image.Resampling.LANCZOS)
    except Exception:
        return None


def _draw_linear_gradient(img: Image.Image, box: Tuple[int, int, int, int], c1: Tuple[int, int, int], c2: Tuple[int, int, int]) -> None:
    x0, y0, x1, y1 = box
    w = max(1, x1 - x0)
    h = max(1, y1 - y0)
    grad = Image.new("RGB", (w, h))
    gdraw = ImageDraw.Draw(grad)
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(c1[0] + (c2[0] - c1[0]) * t)
        g = int(c1[1] + (c2[1] - c1[1]) * t)
        b = int(c1[2] + (c2[2] - c1[2]) * t)
        gdraw.line([(0, y), (w, y)], fill=(r, g, b))
    img.paste(grad, (x0, y0))


def generate_qr_image_bytes(student_id: str, with_logo: bool = True) -> bytes:
    """Tạo ảnh PNG mã QR độ tương phản cao, viền quiet-zone chuẩn để Camera quét cực nhạy."""
    payload = build_qr_payload(student_id)
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=12,
        border=4,
    )
    qr.add_data(payload)
    qr.make(fit=True)

    qr_img = qr.make_image(fill_color="#001F3F", back_color="#FFFFFF").convert("RGBA")

    if with_logo:
        qr_w, qr_h = qr_img.size
        badge_size = int(min(qr_w, qr_h) * 0.19)
        badge = _make_circular_logo(badge_size, border_px=max(4, badge_size // 12))
        if badge is not None:
            pos = ((qr_w - badge_size) // 2, (qr_h - badge_size) // 2)
            qr_img.paste(badge, pos, badge)

    output = io.BytesIO()
    qr_img.convert("RGB").save(output, format="PNG")
    return output.getvalue()


def generate_student_card_bytes(student: dict) -> bytes:
    """
    Thiết kế Thẻ Điểm danh QR Thông minh ICTU cao cấp (660x940 px):
    - Header gradient xanh ICTU kèm đường cong trang trí hiện đại
    - Logo ICTU cắt tròn mượt với vòng viền trắng (không có góc vuông)
    - Khung mã QR nổi có bóng đổ mềm và 4 góc định vị màu xanh ICTU
    - Bố cục thông tin sinh viên dạng thẻ pill cân đối, sang trọng, chuẩn in ấn
    """
    card_w, card_h = 660, 940
    card = Image.new("RGBA", (card_w, card_h), (247, 250, 254, 255))

    # 1. Header gradient xanh đậm -> xanh ICTU
    header_h = 205
    header_rgb = Image.new("RGB", (card_w, header_h))
    _draw_linear_gradient(header_rgb, (0, 0, card_w, header_h), (0, 56, 108), (0, 114, 198))
    card.paste(header_rgb.convert("RGBA"), (0, 0))

    # Đường cong trang trí mềm mại gói gọn trong vùng header
    header_overlay = Image.new("RGBA", (card_w, header_h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(header_overlay)
    odraw.ellipse((card_w - 230, -90, card_w + 140, 240), fill=(56, 189, 248, 42))
    odraw.ellipse((card_w - 150, -40, card_w + 180, 270), fill=(255, 255, 255, 22))
    odraw.ellipse((-110, 120, 180, 320), fill=(255, 255, 255, 16))
    header_composed = Image.alpha_composite(header_rgb.convert("RGBA"), header_overlay)
    card.paste(header_composed, (0, 0))

    draw = ImageDraw.Draw(card)

    # Khe đeo dây thẻ (lanyard slot)
    slot_w, slot_h = 92, 14
    draw.rounded_rectangle(
        [((card_w - slot_w) // 2, 16), ((card_w + slot_w) // 2, 16 + slot_h)],
        radius=7,
        fill=(0, 38, 76, 255),
        outline=(125, 211, 252, 255),
        width=1,
    )

    # Logo ICTU hình tròn mượt (không còn góc vuông!)
    logo_badge = _make_circular_logo(98, border_px=5)
    if logo_badge is not None:
        card.paste(logo_badge, (36, 58), logo_badge)

    font_school = _load_font(15, bold=True)
    font_title = _load_font(26, bold=True)
    font_pill = _load_font(12, bold=True)
    font_name = _load_font(29, bold=True)
    font_label = _load_font(12, bold=True)
    font_val = _load_font(18, bold=True)
    font_footer_title = _load_font(13, bold=True)
    font_code = _load_font(15, bold=True)
    font_note = _load_font(13, bold=False)

    draw.text((154, 60), "ĐẠI HỌC CNTT & TRUYỀN THÔNG — ICTU", fill=(186, 230, 253, 255), font=font_school)
    draw.text((154, 86), "THẺ ĐIỂM DANH QR", fill=(255, 255, 255, 255), font=font_title)

    # Pill badge tự đo chiều rộng chính xác, độ tương phản sắc nét
    pill_text = "HỆ THỐNG ĐIỂM DANH TỰ ĐỘNG SMART-ID"
    pbbox = draw.textbbox((0, 0), pill_text, font=font_pill)
    ptw = pbbox[2] - pbbox[0]
    pill_x0, pill_y0 = 154, 128
    pill_x1, pill_y1 = pill_x0 + ptw + 28, pill_y0 + 28
    draw.rounded_rectangle(
        [(pill_x0, pill_y0), (pill_x1, pill_y1)],
        radius=14,
        fill=(0, 56, 108, 255),
        outline=(125, 211, 252, 255),
        width=1,
    )
    draw.text((pill_x0 + 14, pill_y0 + 7), pill_text, fill=(224, 242, 254, 255), font=font_pill)

    # Đường nhấn mảnh sky-blue phân tách header
    draw.rectangle([(0, header_h), (card_w, header_h + 6)], fill=(14, 165, 233, 255))

    # 2. Khung QR Code nổi có bóng đổ mềm
    qr_box_size = 382
    qr_box_x = (card_w - qr_box_size) // 2
    qr_box_y = 236

    shadow = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    sdraw.rounded_rectangle(
        [(qr_box_x, qr_box_y + 8), (qr_box_x + qr_box_size, qr_box_y + qr_box_size + 8)],
        radius=26,
        fill=(0, 56, 108, 38),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(14))
    card = Image.alpha_composite(card, shadow)
    draw = ImageDraw.Draw(card)

    draw.rounded_rectangle(
        [(qr_box_x, qr_box_y), (qr_box_x + qr_box_size, qr_box_y + qr_box_size)],
        radius=24,
        fill=(255, 255, 255, 255),
        outline=(210, 228, 246, 255),
        width=2,
    )

    # 4 góc định vị màu xanh ICTU hiện đại
    bracket_len = 28
    b_pad = 16
    b_color = (0, 102, 179, 255)
    bw = 4
    bx0, by0 = qr_box_x + b_pad, qr_box_y + b_pad
    bx1, by1 = qr_box_x + qr_box_size - b_pad, qr_box_y + qr_box_size - b_pad
    # Top-left
    draw.line([(bx0, by0), (bx0 + bracket_len, by0)], fill=b_color, width=bw)
    draw.line([(bx0, by0), (bx0, by0 + bracket_len)], fill=b_color, width=bw)
    # Top-right
    draw.line([(bx1 - bracket_len, by0), (bx1, by0)], fill=b_color, width=bw)
    draw.line([(bx1, by0), (bx1, by0 + bracket_len)], fill=b_color, width=bw)
    # Bottom-left
    draw.line([(bx0, by1), (bx0 + bracket_len, by1)], fill=b_color, width=bw)
    draw.line([(bx0, by1 - bracket_len), (bx0, by1)], fill=b_color, width=bw)
    # Bottom-right
    draw.line([(bx1 - bracket_len, by1), (bx1, by1)], fill=b_color, width=bw)
    draw.line([(bx1, by1 - bracket_len), (bx1, by1)], fill=b_color, width=bw)

    # Dán ảnh mã QR vào giữa khung
    qr_bytes = generate_qr_image_bytes(student["student_id"], with_logo=True)
    qr_img = Image.open(io.BytesIO(qr_bytes)).resize((324, 324), Image.Resampling.LANCZOS)
    card.paste(qr_img, (qr_box_x + (qr_box_size - 324) // 2, qr_box_y + (qr_box_size - 324) // 2))

    # 3. Thông tin sinh viên
    full_name = student.get("full_name", "")
    student_id = student.get("student_id", "")
    class_name = student.get("class_name", "")
    faculty = student.get("faculty", "Công nghệ thông tin")

    def draw_centered(y: int, text: str, font, fill):
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        draw.text(((card_w - tw) // 2, y), text, fill=fill, font=font)

    draw_centered(642, full_name.upper(), font_name, (15, 23, 42, 255))
    # Gạch nhấn xanh dưới tên
    draw.rounded_rectangle([(card_w // 2 - 42, 684), (card_w // 2 + 42, 689)], radius=3, fill=(0, 102, 179, 255))

    # 2 ô thông tin MSSV & Lớp
    pad_x = 46
    gap = 16
    col_w = (card_w - pad_x * 2 - gap) // 2
    row1_y = 708
    row1_h = 62

    # Box MSSV
    draw.rounded_rectangle([(pad_x, row1_y), (pad_x + col_w, row1_y + row1_h)], radius=12, fill=(255, 255, 255, 255), outline=(214, 229, 245, 255), width=2)
    draw.text((pad_x + 16, row1_y + 10), "MÃ SINH VIÊN (MSSV)", fill=(100, 116, 139, 255), font=font_label)
    draw.text((pad_x + 16, row1_y + 30), student_id, fill=(0, 102, 179, 255), font=font_val)

    # Box Lớp
    col2_x = pad_x + col_w + gap
    draw.rounded_rectangle([(col2_x, row1_y), (col2_x + col_w, row1_y + row1_h)], radius=12, fill=(255, 255, 255, 255), outline=(214, 229, 245, 255), width=2)
    draw.text((col2_x + 16, row1_y + 10), "LỚP HỌC PHẦN", fill=(100, 116, 139, 255), font=font_label)
    draw.text((col2_x + 16, row1_y + 30), class_name, fill=(15, 23, 42, 255), font=font_val)

    # Box Khoa (full width)
    row2_y = 782
    row2_h = 54
    draw.rounded_rectangle([(pad_x, row2_y), (card_w - pad_x, row2_y + row2_h)], radius=12, fill=(235, 244, 252, 255), outline=(196, 221, 246, 255), width=1)
    draw_centered(row2_y + 17, f"KHOA: {faculty.upper()}", font_footer_title, (0, 76, 140, 255))

    # 4. Chân thẻ xanh navy sang trọng
    footer_y = 854
    draw.rectangle([(0, footer_y), (card_w, card_h)], fill=(0, 56, 108, 255))
    payload_str = student.get("qr_payload", build_qr_payload(student_id))
    draw_centered(footer_y + 16, f"MÃ XÁC THỰC HMAC-SHA256:  {payload_str}", font_code, (186, 230, 253, 255))
    draw_centered(footer_y + 46, "Vui lòng đưa mã QR trước Camera khi vào lớp • Trường ĐH CNTT & Truyền thông", font_note, (203, 213, 225, 255))

    # Viền mảnh ngoài cùng của thẻ
    draw.rectangle([(0, 0), (card_w - 1, card_h - 1)], outline=(198, 216, 236, 255), width=2)

    output = io.BytesIO()
    card.convert("RGB").save(output, format="PNG")
    return output.getvalue()
