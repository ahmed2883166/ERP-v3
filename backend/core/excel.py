"""أدوات Excel المشتركة: تحييد الصيغ في الخلايا النصية.

حقن الصيغ (formula injection): خلية تبدأ بـ «=» أو «+» أو «-» أو «@» يقرأها
Excel صيغةً وينفّذها عند فتح الملف. اسم عميل أو بند مصروف أو ملاحظة بهذا
الشكل يحوّل تقريرًا بريئًا إلى أداة تنفيذ على جهاز من يفتحه (روابط خارجية،
DDE، أوامر). لذلك كل تصدير Excel يمرّ بالتحييد هنا: النص يبقى نصًا ويُكتب
بلا تنفيذ. تقارير CSV عندها حارسها الخاص في reports/export_engine.
"""

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def is_formula_like(value) -> bool:
    """هل القيمة نص يبدأ بحرف يُفسَّر كصيغة في Excel؟"""
    return isinstance(value, str) and bool(value) and value[0] in FORMULA_PREFIXES


def neutralise_formula_cells(cells) -> None:
    """تثبيت الخلايا النصية التي تبدأ بحرف صيغة كنص صريح (بلا تنفيذ).

    يُستدعى بعد كتابة الصف: data_type = "s" يجعل openpyxl يكتب القيمة نصًا
    حتى لو بدأت بـ«=»، فتظهر في Excel كما هي ولا تُنفَّذ.
    """
    for cell in cells:
        if is_formula_like(cell.value):
            cell.data_type = "s"
