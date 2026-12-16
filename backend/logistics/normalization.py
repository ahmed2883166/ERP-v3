"""تطبيع اسم البلد قبل تخزينه ومقارنته.

اسم البلد الواحد يُكتب بصور مختلفة: مسافة زائدة أو مكررة، حالة أحرف
لاتينية مختلفة، همزة على الألف (أ/إ/آ) أو ألف مجردة، تاء مربوطة أو هاء،
ياء بألف مقصورة، تشكيل، تطويل، أو أرقام عربية. كل هذه الصور بلد واحد،
فيُطبَّع الاسم ويُخزَّن في `City.normalized_name`، والقيد الفريد على
(الشركة، الاسم المطبَّع) يمنع إضافته مرتين.
"""

import unicodedata

_ARABIC_EQUIVALENTS = {
    "أ": "ا",
    "إ": "ا",
    "آ": "ا",
    "ٱ": "ا",
    "ة": "ه",
    "ى": "ي",
    "ئ": "ي",
    "ؤ": "و",
}
_DIGITS = {ord("٠") + i: str(i) for i in range(10)}
_DIGITS.update({ord("۰") + i: str(i) for i in range(10)})
_TATWEEL = "\u0640"
_EDGE_PUNCTUATION = " .,،-ـ:؛;"


def _strip_tashkeel(text: str) -> str:
    """يزيل التشكيل وعلامات الضبط (فتحة، ضمة، شدة، تنوين، سكون...)."""
    kept = []
    for ch in text:
        if unicodedata.combining(ch):
            continue
        code = ord(ch)
        if 0x0610 <= code <= 0x061A or 0x064B <= code <= 0x065F or code == 0x0670:
            continue
        if 0x06D6 <= code <= 0x06ED:
            continue
        kept.append(ch)
    return "".join(kept)


def clean_city_name(value) -> str:
    """الاسم كما يُخزَّن ويُعرض: بلا تطويل وبمسافات مفردة."""
    text = unicodedata.normalize("NFKC", str(value or "").replace(_TATWEEL, ""))
    return " ".join(text.split())


def normalize_city_name(value) -> str:
    """الاسم المطبَّع للمقارنة: لا يفرّق بين صور كتابة البلد الواحد."""
    text = clean_city_name(value)
    text = _strip_tashkeel(text)
    text = "".join(_ARABIC_EQUIVALENTS.get(ch, ch) for ch in text)
    text = text.translate(_DIGITS)
    text = " ".join(text.split())
    text = text.strip(_EDGE_PUNCTUATION)
    return text.casefold()
