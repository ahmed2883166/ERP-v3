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
# «الجزء المتداول» صريح في أنه متداول حتى لو الاسم يذكر «طويلة الأجل»
# (الجزء المتداول من القروض طويلة الأجل). لا تُستخدم «متداول» وحدها هنا
# لأنها تدخل في «غير متداول».
CURRENT_PORTION_WORDS = ("قصير الأجل", "قصيرة الأجل", "قصير الاجل", "قصيرة الاجل", "الجزء المتداول", "جزء متداول")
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
        # كلمة المدة «قصيرة/قصير الأجل» أو «متداول» تجعل الالتزام متداولًا
        # حتى لو حمل الاسم كلمة «قرض»: الجزء المتداول من قرض طويل الأجل
        # التزام متداول بمعيار المحاسبة، وكانت القاعدة القديمة تصنّفه غير
        # متداول لمجرد كلمة «قرض» فيتشوّه رأس المال العامل ونسب السيولة.
        if _has(joined, CURRENT_PORTION_WORDS):
            return "CURRENT_LIABILITY", True
        old = "NON_CURRENT_LIABILITY" if _has(joined, ("قرض", "قروض")) else "CURRENT_LIABILITY"
        if _has(joined, NON_CURRENT_WORDS) or _has(joined, FINANCING_WORDS):
            return old, True
        return old, False
    if kind == "equity":
        return "EQUITY", False
    if kind == "revenue":
        return "REVENUE", False
    return "EXPENSE", False


def suggested_statement_class(kind: str, names, codes=None):
    """تصنيف مقترح للتأكيد الجماعي الموجّه (ق-5)، أو None بلا اقتراح.

    وضعان بحسب المستدعي (دمج دفعتين):
    - بلا `codes` (تأكيد «المقترح» الجماعي وتقرير الميزانية، دفعة ٢):
      الاقتراح من كلمات المدة الصريحة فقط («طويلة الأجل»/«غير متداول»
      أو «قصيرة الأجل»/«متداول»). كلمة تمويل وحدها («تمويل بنكي») لا
      تقترح شيئًا — قد تكون قصيرة الأجل — فيختارها المستخدم بنفسه،
      فلا يتحرك رقم بتأكيد جماعي بلا دليل مدة صريح.
    - مع `codes` (عرض المقترح بجانب الحساب في دليل الحسابات، دفعة ٣):
      مقترح كامل للمراجعة والتعديل قبل التأكيد: شجرة 1400/1410 أو
      «طويلة الأجل»/تمويل → غير متداول، و«قصيرة الأجل» → متداول،
      والافتراضي متداول. لا يُطبَّق إلا بتأكيد صريح من المستخدم.
    """
    joined = " ".join(name or "" for name in names)
    if codes is None:
        non_current = _has(joined, NON_CURRENT_WORDS)
        # «غير متداول» يحمل «متداول» داخله: غير المتداول يُفحص أولًا،
        # وكلمة «متداول» وحدها لا تُعدّ قصيرة الأجل إن جاءت ضمنه.
        current = _has(joined, ("قصيرة الأجل", "قصير الأجل")) or ("متداول" in joined and "غير متداول" not in joined)
        if non_current == current:
            return None
        if kind == "asset":
            return "NON_CURRENT_ASSET" if non_current else "CURRENT_ASSET"
        if kind == "liability":
            return "NON_CURRENT_LIABILITY" if non_current else "CURRENT_LIABILITY"
        return None
    if kind == "asset":
        if any(code in NON_CURRENT_ASSET_CODES for code in codes) or _has(joined, NON_CURRENT_WORDS):
            return "NON_CURRENT_ASSET"
        return "CURRENT_ASSET"
    if kind == "liability":
        if _has(joined, CURRENT_WORDS) and not _has(joined, NON_CURRENT_WORDS):
            return "CURRENT_LIABILITY"
        if _has(joined, NON_CURRENT_WORDS) or _has(joined, FINANCING_WORDS):
            return "NON_CURRENT_LIABILITY"
        return "CURRENT_LIABILITY"
    return derive_statement_class(kind, names, codes)[0]
