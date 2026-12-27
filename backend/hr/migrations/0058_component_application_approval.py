# اعتماد كشف البند المنفصل: حالة «معتمد» + قيد الاستحقاق.
#
# كان الكشف المنفصل يُصرف مباشرة (مُطبَّق ← مصروف)، والمصروف يتسجل عند
# الدفع وحده: لا استحقاق عند الاعتماد ولا التزام وسيط. أحمد (٢٧ ديسمبر
# ٢٠٢٦): «المكافآت بره قيد المرتب يبقى قيد لوحده: استحقاق تم دفع».
#
# لا backfill: الكشوف المصروفة قبل الترحيل تبقى كما هي (مصروفها مسجل عند
# الدفع)، والاعتماد يسري على الكشوف الجديدة والقائمة غير المصروفة.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0039_claims_provision_expense_6490"),
        ("hr", "0057_employee_component_lifecycle"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="componentapplication",
            name="status",
            field=models.CharField(
                choices=[("applied", "مُطبَّق"), ("approved", "معتمد"), ("paid", "مصروف")],
                default="applied",
                max_length=10,
                verbose_name="الحالة",
            ),
        ),
        migrations.AddField(
            model_name="componentapplication",
            name="accrual_journal",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="component_application_accrual",
                to="accounting.journalentry",
                verbose_name="قيد استحقاق الكشف",
            ),
        ),
        migrations.AddField(
            model_name="componentapplication",
            name="approved_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="component_applications_approved",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="componentapplication",
            name="approved_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="تاريخ الاعتماد"),
        ),
    ]
