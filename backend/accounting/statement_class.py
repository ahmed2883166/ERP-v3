"""قاعدة تصنيف الحساب في القوائم، وعلامة «تقديري».

**القاطع هو الكود وحده** (شجرة 1400/1410 للأصول غير المتداولة). **أي
قاعدة اسم** — «طويلة الأجل»، «غير متداول»، «قصيرة الأجل»، أو كلمة تمويل
(مرابحة، إجارة منتهية بالتمليك، صكوك، تسهيلات، تمويل، قرض) — **تقديرية:
تعلّم الحساب ولا تحرّك تصنيفه**. الترقية لا تغيّر رقمًا في ميزانية عميل،
والمستخدم يرى التنبيه ويؤكد بنفسه، وعندها فقط يتحرك التصنيف.
"""

# كلمات تجعل التصنيف قاطعًا لا تقديريًا.
NON_CURRENT_WORDS = ("طويلة الأجل", "طويل الأجل", "غير متداول")
CURRENT_WORDS = ("قصيرة الأجل", "قصير الأجل", "متداول")
# كلمات تمويل: تصنيفها تقديري (قد تكون قصيرة الأجل).
FINANCING_WORDS = ("مرابحة", "إجارة منتهية بالتمليك", "صكوك", "تسهيلات", "تمويل", "قرض", "قروض")
# شجرة الأصول غير المتداولة في دليل الحسابات الافتراضي.
NON_CURRENT_ASSET_CODES = frozenset({"1400", "1410"})


def _has(name: str, words) -> bool:
    return any(word in (name or "") for word in words)


def derive_statement_class(kind: str, names, codes):
    """(التصنيف، هل هو تقديري) من نوع الحساب وسلسلة أسماءه وأكواده.

    names وcodes تشملان الحساب نفسه وأباه صاعدًا إلى الجذر.
    """
    joined = " ".join(name or "" for name in names)
    if kind == "asset":
        # قاعدة الكود قاطعة: 1400/1410 غير متداول دائمًا.
        if any(code in NON_CURRENT_ASSET_CODES for code in codes):
            return "NON_CURRENT_ASSET", False
        # القاعدة الاسمية **تقديرية**: الاسم قد يقول «غير متداول» وهو
        # فعلًا كذلك، وقد يكون وصفًا قديمًا. فلا تحرّك رقمًا عند الترقية:
        # تصنيف القاعدة القديمة يبقى، والعلامة تظهر حتى يؤكدها المستخدم.
        if _has(joined, NON_CURRENT_WORDS):
            return "CURRENT_ASSET", True
        return "CURRENT_ASSET", False
    if kind == "liability":
        # القاعدة القديمة (هجرة 0026) هي مرجع التصنيف: «قرض/قروض» غير
        # متداول، وغيره متداول. **كل قاعدة اسم** (كلمة مدة أو كلمة تمويل)
        # تعلّم فقط ولا تحرّك تصنيفًا: الترقية لا تغيّر رقم عميل، والمستخدم
        # هو من يحرّك التصنيف حين يأكده. القاطع هو الكود وحده.
        old = "NON_CURRENT_LIABILITY" if _has(joined, ("قرض", "قروض")) else "CURRENT_LIABILITY"
        if _has(joined, NON_CURRENT_WORDS) or _has(joined, CURRENT_WORDS) or _has(joined, FINANCING_WORDS):
            return old, True
        return old, False
    if kind == "equity":
        return "EQUITY", False
    if kind == "revenue":
        return "REVENUE", False
    return "EXPENSE", False
