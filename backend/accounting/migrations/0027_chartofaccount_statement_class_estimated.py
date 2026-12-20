"""علامة «تصنيف تقديري»، وإصلاح قاعدة كود الأصول غير المتداولة.

**القاطع هو الكود وحده** (1400/1410). **أي قاعدة اسم** — في الأصول أو
الخصوم — **تعلّم فقط ولا تحرّك تصنيفًا**: التصنيف المخزَّن من هجرة 0026
يبقى كما هو، فيظهر الحساب في «تصنيف تقديري — أكّده» وينبّه في الميزانية.
**صفر حركة أرقام في الترقية**، ولا يُمسّ حساب عدّله المستخدم بنفسه.
"""

from django.db import migrations, models

NON_CURRENT_WORDS = ("طويلة الأجل", "طويل الأجل", "غير متداول")
CURRENT_WORDS = ("قصيرة الأجل", "قصير الأجل", "متداول")
FINANCING_WORDS = ("مرابحة", "إجارة منتهية بالتمليك", "صكوك", "تسهيلات", "تمويل", "قرض", "قروض")
NON_CURRENT_ASSET_CODES = {"1400", "1410"}


def _chain(code, parent_of):
    node, seen = code, set()
    while node and node not in seen:
        seen.add(node)
        yield node
        node = parent_of.get(node)


def _has(text, words):
    return any(word in (text or "") for word in words)


def derive(kind, names, codes):
    """(التصنيف، هل هو تقديري) بالقواعد الموسّعة — بلا تحريك رقم."""
    joined = " ".join(name or "" for name in names)
    if kind == "asset":
        if any(code in NON_CURRENT_ASSET_CODES for code in codes):
            return "NON_CURRENT_ASSET", False
        if _has(joined, NON_CURRENT_WORDS):
            return "CURRENT_ASSET", True
        return "CURRENT_ASSET", False
    if kind == "liability":
        # القاعدة القديمة (0026) هي مرجع التصنيف؛ وكل قاعدة اسم تعلّم فقط.
        old = "NON_CURRENT_LIABILITY" if _has(joined, ("قرض", "قروض")) else "CURRENT_LIABILITY"
        if _has(joined, NON_CURRENT_WORDS) or _has(joined, CURRENT_WORDS) or _has(joined, FINANCING_WORDS):
            return old, True
        return old, False
    if kind == "equity":
        return "EQUITY", False
    if kind == "revenue":
        return "REVENUE", False
    return "EXPENSE", False


def _class_of_0026(kind, names, codes):
    """ناتج قاعدة 0026 بالحرف — مقياس «هل الحساب اتلمس بإيد؟»."""
    joined = " ".join(name or "" for name in names)
    if kind == "asset":
        return "NON_CURRENT_ASSET" if any(code in NON_CURRENT_ASSET_CODES for code in codes) else "CURRENT_ASSET"
    if kind == "liability":
        return "NON_CURRENT_LIABILITY" if _has(joined, ("قرض", "قروض")) else "CURRENT_LIABILITY"
    if kind == "equity":
        return "EQUITY"
    if kind == "revenue":
        return "REVENUE"
    return "EXPENSE"


def reclassify(apps, schema_editor):
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    rows = list(
        ChartOfAccount.objects.all().values(
            "pk", "code", "kind", "name_ar", "parent__code", "company_id", "statement_class"
        )
    )
    parent_of = {(r["company_id"], r["code"]): r["parent__code"] for r in rows}
    name_of = {(r["company_id"], r["code"]): (r["name_ar"] or "") for r in rows}
    for row in rows:
        company_id, code, kind = row["company_id"], row["code"], row["kind"]
        parents = {c: p for (cid, c), p in parent_of.items() if cid == company_id}
        chain = list(_chain(code, parents))
        names = [name_of.get((company_id, node), "") for node in chain]
        value, estimated = derive(kind, names, chain)
        current = row["statement_class"]
        if current is None:
            # بلا تصنيف مخزَّن: القاعدة القديمة تعمل في التقارير — العلامة وحدها.
            ChartOfAccount.objects.filter(pk=row["pk"]).update(statement_class_estimated=estimated)
            continue
        if current != _class_of_0026(kind, names, chain):
            # تصنيف اختاره المستخدم بنفسه — لا يُمسّ.
            continue
        ChartOfAccount.objects.filter(pk=row["pk"]).update(
            statement_class=value, statement_class_estimated=estimated
        )


def unflag(apps, schema_editor):
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    ChartOfAccount.objects.update(statement_class_estimated=False)


class Migration(migrations.Migration):
    dependencies = [("accounting", "0026_chartofaccount_statement_class")]

    operations = [
        migrations.AddField(
            model_name="chartofaccount",
            name="statement_class_estimated",
            field=models.BooleanField(
                default=False,
                help_text="التصنيف مستنتج من اسم الحساب — يحتاج تأكيدًا من المستخدم.",
                verbose_name="تصنيف تقديري",
            ),
        ),
        migrations.RunPython(reclassify, unflag),
    ]
