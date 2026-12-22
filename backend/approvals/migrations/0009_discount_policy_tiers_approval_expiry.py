"""سياسة الخصم: طبقة اعتماد المدير + حد خصم السطر + صلاحية الاعتماد.

- sales_manager_discount_*: فوق هذا الحد لا يعتمده إلا حامل
  approvals:approve_high.
- line_max_discount_pct: حد خصم السطر (فارغ = نفس حد المستند).
- approval_validity_mode / approval_validity_hours: مدة صلاحية الاعتماد.
- FinancialApprovalRequest.valid_until: نهاية صلاحية الاعتماد المعتمد.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("approvals", "0008_discount_policy_pending_changes"),
    ]

    operations = [
        migrations.AddField(
            model_name="discountapprovalpolicy",
            name="sales_manager_discount_pct",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=5,
                null=True,
                verbose_name="حد نسبة خصم البيع لاعتماد المدير %",
            ),
        ),
        migrations.AddField(
            model_name="discountapprovalpolicy",
            name="sales_manager_discount_amount",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=15,
                null=True,
                verbose_name="حد مبلغ خصم البيع لاعتماد المدير",
            ),
        ),
        migrations.AddField(
            model_name="discountapprovalpolicy",
            name="line_max_discount_pct",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=5,
                null=True,
                verbose_name="حد نسبة خصم السطر %",
            ),
        ),
        migrations.AddField(
            model_name="discountapprovalpolicy",
            name="approval_validity_mode",
            field=models.CharField(
                choices=[("NONE", "بلا انتهاء"), ("HOURS", "عدد ساعات"), ("SAME_DAY", "حتى نهاية اليوم")],
                default="NONE",
                max_length=12,
                verbose_name="صلاحية الاعتماد",
            ),
        ),
        migrations.AddField(
            model_name="discountapprovalpolicy",
            name="approval_validity_hours",
            field=models.PositiveSmallIntegerField(blank=True, null=True, verbose_name="عدد ساعات صلاحية الاعتماد"),
        ),
        migrations.AddField(
            model_name="financialapprovalrequest",
            name="valid_until",
            field=models.DateTimeField(blank=True, null=True, verbose_name="الاعتماد صالح حتى"),
        ),
    ]
