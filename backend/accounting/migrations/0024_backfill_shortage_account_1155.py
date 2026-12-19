"""بذر 1155 «عجز عهدة محمَّل على الموظف» في دليل كل شركة قائمة.

التقارير تصنّف 1155 ضمن الأصول المتداولة (باتش 0045)، لكن الحساب لم يكن في
`DEFAULT_CHART`، فشركة أنشئت قبل إضافته تُرجع `ValueError` عند بناء الميزانية.
لا يُنشأ الحساب وقت التقرير (التقرير لا يكتب في الدليل)، بل هنا مرة واحدة
لكل شركة، و`get_or_create` فلا يمسّ شركة عندها الحساب أصلاً.
"""

from django.db import migrations

CODE = "1155"
NAME_AR = "عجز عهدة محمَّل على الموظف"
KIND = "asset"


def backfill_1155(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    for company_id in Company.objects.values_list("id", flat=True).iterator():
        ChartOfAccount.objects.get_or_create(
            company_id=company_id,
            code=CODE,
            defaults={"name_ar": NAME_AR, "kind": KIND, "control_role": CODE},
        )


def drop_1155(apps, schema_editor):
    """التراجع لا يحذف شيئًا — عمدًا.

    التمييز بين حساب بذره هذا الميجريشن وحساب جاء من `DEFAULT_CHART` أو
    أُنشئ يدويًا بالشكل نفسه غير ممكن بالبيانات المتاحة: الاسم والدور
    متطابقان، وأي شركة أُنشئت بعد الميجريشن تحمل حسابًا مطابقًا تمامًا.
    الحذف بالشبه يمحو حسابًا محاسبيًا ليس من حق الميجريشن، وحذف حساب
    محاسبي أخطر من تراجع لا يفعل شيئًا. من يريد إزالة الحساب يحذفه صراحة
    بعد مراجعة سطور قيوده.
    """


class Migration(migrations.Migration):
    dependencies = [("accounting", "0021_chartofaccount_control_role")]
    operations = [migrations.RunPython(backfill_1155, drop_1155)]
