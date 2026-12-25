"""تصنيف القوائم على الحساب، وترحيل القيم بالقواعد القديمة بالحرف.

الترحيل يملأ `statement_class` بنفس ما كانت تحسبه التقارير قبل الحقل:
أصل تابع لشجرة 1400/1410 غير متداول، وأي أصل آخر متداول، وخصم اسمه
(أو اسم أحد آبائه) يحمل «قرض»/«قروض» غير متداول، وأي خصم آخر متداول،
وحقوق الملكية/الإيراد/المصروف بنوعها. فلا يتغير رقم في أي تقرير حتى
يُعدّل الحساب يدويًا.
"""

from django.db import migrations, models


def _chain(code, parent_of):
    node, seen = code, set()
    while node and node not in seen:
        seen.add(node)
        yield node
        node = parent_of.get(node)


def backfill_statement_class(apps, schema_editor):
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    rows = list(ChartOfAccount.objects.all().values("pk", "code", "kind", "name_ar", "parent__code", "company_id"))
    parent_of = {(r["company_id"], r["code"]): r["parent__code"] for r in rows}
    name_of = {(r["company_id"], r["code"]): (r["name_ar"] or "") for r in rows}
    updates = []
    for row in rows:
        company_id, code, kind = row["company_id"], row["code"], row["kind"]
        chain = list(_chain(code, {c: p for (cid, c), p in parent_of.items() if cid == company_id}))
        if kind == "asset":
            value = "NON_CURRENT_ASSET" if {"1400", "1410"} & set(chain) else "CURRENT_ASSET"
        elif kind == "liability":
            named_loan = any(
                ("قرض" in name_of.get((company_id, node), "") or "قروض" in name_of.get((company_id, node), ""))
                for node in chain
            )
            value = "NON_CURRENT_LIABILITY" if named_loan else "CURRENT_LIABILITY"
        elif kind == "equity":
            value = "EQUITY"
        elif kind == "revenue":
            value = "REVENUE"
        else:
            value = "EXPENSE"
        row["statement_class"] = value
        updates.append(row)
    for row in updates:
        ChartOfAccount.objects.filter(pk=row["pk"]).update(statement_class=row["statement_class"])


def clear_statement_class(apps, schema_editor):
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    ChartOfAccount.objects.update(statement_class=None)


class Migration(migrations.Migration):
    dependencies = [("accounting", "0025_merge_20261219_0810")]

    operations = [
        migrations.AddField(
            model_name="chartofaccount",
            name="statement_class",
            field=models.CharField(
                blank=True,
                choices=[
                    ("CURRENT_ASSET", "أصل متداول"),
                    ("NON_CURRENT_ASSET", "أصل غير متداول"),
                    ("CURRENT_LIABILITY", "خصم متداول"),
                    ("NON_CURRENT_LIABILITY", "خصم غير متداول"),
                    ("EQUITY", "حقوق ملكية"),
                    ("REVENUE", "إيراد"),
                    ("EXPENSE", "مصروف"),
                ],
                max_length=32,
                null=True,
                verbose_name="تصنيف القوائم",
            ),
        ),
        migrations.RunPython(backfill_statement_class, clear_statement_class),
    ]
