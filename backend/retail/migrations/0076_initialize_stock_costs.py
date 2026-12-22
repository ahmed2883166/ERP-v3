"""تهيئة تكلفة المخزون من الحركات التاريخية — هجرة بيانات بنماذج تاريخية.

كانت التهيئة داخل هجرة العمود (0065) تستدعي النموذج الحيّ، فيفشل الترحيل
على أي قاعدة فيها أصناف ومخزون: الاستعلام يختار أعمدة أُضيفت بعد 0065
(`base_unit` وأمثالها) فترد القاعدة «column does not exist». القاعدة
الفارغة تمر لأن الحلقة لا تصل إلى استعلام المخزون أصلًا.

التهيئة هنا بعد آخر هجرة مخطط في retail، وبـ`apps.get_model` التاريخي،
فالأعمدة المختارة هي الموجودة فعلًا في القاعدة عند هذه النقطة.
"""

from django.db import migrations


def initialize(apps, schema_editor):
    from retail.cost_initialization import initialize_stock_costs

    initialize_stock_costs(apps=apps)


class Migration(migrations.Migration):
    dependencies = [
        # آخر هجرة مخطط في retail: النماذج التاريخية هنا مكتملة الأعمدة.
        ("retail", "0075_salesinvoiceadjustment_calc_type_and_more"),
        # default_cost_method على الشركة (يقرأه resolve_cost_method).
        ("core", "0002_company_adjustment_counter_and_more"),
    ]

    operations = [
        migrations.RunPython(initialize, migrations.RunPython.noop),
    ]
