"""رمز QR للمستند المطبوع — صورة SVG جاهزة للعرض في الورقة.

الفاتورة الإلكترونية المصرية/السعودية تُطبع برمز QR يحمل حمولة TLV
مشفّرة base64 (انظر integrations.services.build_qr_payload). الورقة
تُعرض في المتصفح، فالصورة تُرسل كـdata URI بلا مسار ملف ولا خدمة خارجية.

الترميز هنا بلا Pillow: qrcode.image.svg يرسم مسار SVG نصيًا (نفس أسلوب
core.mfa.qr_svg لرمز تسجيل جهاز المصادقة).
"""

import base64
import io


def qr_svg_data_uri(payload: str) -> str:
    """صورة QR لحمولة نصية كـdata URI (SVG) — تُدرَج في <img> مباشرة."""
    if not payload:
        return ""
    import qrcode
    import qrcode.image.svg

    image = qrcode.make(payload, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    buffer = io.BytesIO()
    image.save(buffer)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"
