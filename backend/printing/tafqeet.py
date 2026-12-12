"""تفقيط المبالغ: تحويل رقم إلى كلمات عربية مع اسم العملة.

يُستخدم في ترويسة كل مستند مطبوع («المبلغ بالحروف») وفي قسيمة الراتب،
فلا يُطبع مستند بمبلغ رقمي وحده. القواعد المتبعة هي قواعد تمييز العدد:

- 1 و2: «واحد جنيه مصري» / «جنيهان مصريان» (المثنى بلا عدد قبله).
- 3 إلى 10: جمع («ثلاثة جنيهات مصرية»).
- 11 إلى 99: مفرد منصوب («أحد عشر جنيهًا مصريًا»).
- 100 وأكثر: المفرد («مائة جنيه مصري»).

الأجزاء تُربط بـ«و» بلا مسافة بعدها («خمسة وعشرون»)، والأرقام الكبيرة
تُقسم مجموعات ثلاثية (ألف/مليون/مليار) وتُربط بـ«و» كذلك.
"""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")

# أكبر مبلغ يقبله التفقيط: 999,999,999,999.99 (مليار ناقص قرش).
MAX_AMOUNT = Decimal("999999999999.99")

_ONES = ("", "واحد", "اثنان", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة", "ثمانية", "تسعة")
_TEENS = (
    "عشرة",
    "أحد عشر",
    "اثنا عشر",
    "ثلاثة عشر",
    "أربعة عشر",
    "خمسة عشر",
    "ستة عشر",
    "سبعة عشر",
    "ثمانية عشر",
    "تسعة عشر",
)
_TENS = ("", "", "عشرون", "ثلاثون", "أربعون", "خمسون", "ستون", "سبعون", "ثمانون", "تسعون")
_HUNDREDS = ("", "مائة", "مائتان", "ثلاثمائة", "أربعمائة", "خمسمائة", "ستمائة", "سبعمائة", "ثمانمائة", "تسعمائة")

# (المفرد، المثنى، الجمع، المفرد المنصوب) لكل مجموعة ثلاثية.
_SCALES = (
    None,
    ("ألف", "ألفان", "آلاف", "ألفًا"),
    ("مليون", "مليونان", "ملايين", "مليونًا"),
    ("مليار", "ملياران", "مليارات", "مليارًا"),
)

# صيغ العملات المعروفة في النظام (انظر core/services.get_or_create_currency).
# عملة غير معروفة تُنطق باسمها العربي كما هو في كل الحالات.
CURRENCY_FORMS = {
    "EGP": {
        "name": "جنيه مصري",
        "dual": "جنيهان مصريان",
        "plural": "جنيهات مصرية",
        "acc": "جنيهًا مصريًا",
        "sub": {"name": "قرش", "dual": "قرشان", "plural": "قروش", "acc": "قرشًا"},
    },
    "SAR": {
        "name": "ريال سعودي",
        "dual": "ريالان سعوديان",
        "plural": "ريالات سعودية",
        "acc": "ريالًا سعوديًا",
        "sub": {"name": "هللة", "dual": "هللتان", "plural": "هللات", "acc": "هللة"},
    },
    "AED": {
        "name": "درهم إماراتي",
        "dual": "درهمان إماراتيان",
        "plural": "دراهم إماراتية",
        "acc": "درهمًا إماراتيًا",
        "sub": {"name": "فلس", "dual": "فلسان", "plural": "فلوس", "acc": "فلسًا"},
    },
    "KWD": {
        "name": "دينار كويتي",
        "dual": "ديناران كويتيان",
        "plural": "دنانير كويتية",
        "acc": "دينارًا كويتيًا",
        "sub": {"name": "فلس", "dual": "فلسان", "plural": "فلوس", "acc": "فلسًا"},
    },
    "USD": {
        "name": "دولار أمريكي",
        "dual": "دولاران أمريكيان",
        "plural": "دولارات أمريكية",
        "acc": "دولارًا أمريكيًا",
        "sub": {"name": "سنت", "dual": "سنتان", "plural": "سنتات", "acc": "سنتًا"},
    },
    "EUR": {
        "name": "يورو",
        "dual": "يوروان",
        "plural": "يوروات",
        "acc": "يورو",
        "sub": {"name": "سنت", "dual": "سنتان", "plural": "سنتات", "acc": "سنتًا"},
    },
}


def _three(n: int) -> str:
    """1..999 ككلمات بلا اسم معدود."""
    parts = []
    hundreds, rest = divmod(n, 100)
    if hundreds:
        parts.append(_HUNDREDS[hundreds])
    if rest:
        if rest < 10:
            parts.append(_ONES[rest])
        elif rest < 20:
            parts.append(_TEENS[rest - 10])
        else:
            tens, ones = divmod(rest, 10)
            if ones:
                parts.append(f"{_ONES[ones]} و{_TENS[tens]}")
            else:
                parts.append(_TENS[tens])
    return " و".join(parts)


def _group(count: int, scale, followed_by_noun: bool = False) -> str:
    """مجموعة ثلاثية مع اسمها (ألف/مليون/مليار)، أو بلا اسم للمجموعة الأولى.

    followed_by_noun: هذه آخر مجموعة ويتبعها اسم معدود (العملة)، فتُنطق
    كلمة العدد بالإضافة بلا تنوين («اثنا عشر ألف جنيه») لا «ألفًا».
    """
    if scale is None:
        return _three(count)
    singular, dual, plural, accusative = scale
    if count == 1:
        return singular
    if count == 2:
        return dual
    head = _three(count)
    # «مائتا ألف» بالإضافة عند المائتين تمامًا.
    if count % 100 == 0 and count // 100 == 2:
        head = "مائتا"
    last_two = count % 100
    if 3 <= last_two <= 10:
        form = plural
    elif 11 <= last_two <= 99:
        form = singular if followed_by_noun else accusative
    else:
        form = singular
    return f"{head} {form}"


def integer_words(value: int, followed_by_noun: bool = False) -> str:
    """العدد الصحيح ككلمات عربية (بلا اسم معدود)، حتى 999,999,999,999.

    followed_by_noun: يتبع العدد اسم معدود (اسم العملة)، فيُضاف إليه العدد
    بلا تنوين («اثنا عشر ألف جنيه»).
    """
    if value < 0:
        return "سالب " + integer_words(-value, followed_by_noun)
    if value == 0:
        return "صفر"
    if value > int(MAX_AMOUNT):
        raise ValueError("المبلغ أكبر من الحد المدعوم للتفقيط.")
    groups = []
    scale_index = 0
    while value:
        value, count = divmod(value, 1000)
        if count:
            groups.append(_group(count, _SCALES[scale_index], followed_by_noun and not groups))
        scale_index += 1
    return " و".join(reversed(groups))


def _phrase(count: int, forms: dict) -> str:
    """العدد مع اسم معدوده بصيغة تمييز العدد."""
    if count == 0:
        return f"صفر {forms['name']}"
    if count == 1:
        return f"واحد {forms['name']}"
    last_two = count % 100
    if last_two == 2:
        return forms["dual"]
    if 3 <= last_two <= 10:
        return f"{integer_words(count, followed_by_noun=True)} {forms['plural']}"
    if 11 <= last_two <= 99:
        return f"{integer_words(count, followed_by_noun=True)} {forms['acc']}"
    return f"{integer_words(count, followed_by_noun=True)} {forms['name']}"


def currency_forms(currency=None) -> dict:
    """صيغ العملة (ووحدتها الفرعية) من كود العملة أو كائن Currency."""
    code = ""
    name = ""
    if currency is not None:
        if isinstance(currency, str):
            code = currency.upper()
        else:
            code = (getattr(currency, "code", "") or "").upper()
            name = getattr(currency, "name_ar", "") or ""
    forms = CURRENCY_FORMS.get(code)
    if forms is not None:
        return forms
    label = name or code or "وحدة"
    generic = {"name": label, "dual": label, "plural": label, "acc": label}
    generic["sub"] = {"name": "من المائة", "dual": "من المائة", "plural": "من المائة", "acc": "من المائة"}
    return generic


def amount_in_words(amount, currency=None) -> str:
    """تفقيط مبلغ: «فقط خمسة وأربعون ألفًا وثلاثمائة جنيه مصري لا غير»."""
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("المبلغ غير صالح للتفقيط.") from exc
    value = value.quantize(CENT, rounding=ROUND_HALF_UP)
    if abs(value) > MAX_AMOUNT:
        raise ValueError("المبلغ أكبر من الحد المدعوم للتفقيط.")
    negative = value < 0
    value = abs(value)
    whole = int(value)
    fraction = int((value - whole) * 100)
    forms = currency_forms(currency)
    parts = [_phrase(whole, forms)]
    if fraction:
        parts.append(_phrase(fraction, forms["sub"]))
    prefix = "سالب " if negative else "فقط "
    return prefix + " و".join(parts) + " لا غير"
