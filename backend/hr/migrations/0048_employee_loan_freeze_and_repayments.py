"""تجميد خصم السلفة من المرتب + سداد مباشر خارج المرتب.

رقم الترحيل 0048: 0047 محجوز لـ`salaryincreasedecision_apply_mode_and_more`
(#797)، والاعتماد عليه صريح حتى يبقى في الـapp ورق واحد.

- EmployeeLoan: is_frozen/frozen_at/frozen_reason/unfrozen_at — التجميد
  يوقف الخصم من المرتب وحده، والسلفة تبقى نشطة ورصيدها قائمًا.
- LoanRepayment: سداد مباشر (خزينة/بنك) بتوزيعه على الأقساط، وبحقل عكس
  لحركة الخزينة حتى يُعكس السداد من شاشة السلفة لا من الخزينة.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("treasury", "0001_initial"),
        ("hr", "0047_salaryincreasedecision_apply_mode_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="employeeloan",
            name="is_frozen",
            field=models.BooleanField(default=False, verbose_name="تجميد الخصم من المرتب"),
        ),
        migrations.AddField(
            model_name="employeeloan",
            name="frozen_at",
            field=models.DateField(blank=True, null=True, verbose_name="تاريخ التجميد"),
        ),
        migrations.AddField(
            model_name="employeeloan",
            name="frozen_reason",
            field=models.CharField(blank=True, max_length=255, verbose_name="سبب التجميد"),
        ),
        migrations.AddField(
            model_name="employeeloan",
            name="unfrozen_at",
            field=models.DateField(blank=True, null=True, verbose_name="تاريخ فك التجميد"),
        ),
        migrations.AddField(
            model_name="loaninstallment",
            name="override_amount",
            field=models.DecimalField(
                blank=True, decimal_places=4, max_digits=18, null=True, verbose_name="مبلغ القسط لهذه الدورة"
            ),
        ),
        migrations.AddField(
            model_name="loaninstallment",
            name="override_reason",
            field=models.CharField(blank=True, max_length=255, verbose_name="سبب تعديل القسط"),
        ),
        migrations.AddField(
            model_name="loaninstallment",
            name="override_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="loaninstallment",
            name="override_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="loan_installment_overrides",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.CreateModel(
            name="LoanRepayment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("amount", models.DecimalField(decimal_places=4, max_digits=18, verbose_name="المبلغ")),
                ("payment_date", models.DateField(verbose_name="تاريخ السداد")),
                ("reversed_at", models.DateTimeField(blank=True, null=True)),
                (
                    "allocation",
                    models.JSONField(blank=True, default=list, verbose_name="توزيع السداد على الأقساط"),
                ),
                ("notes", models.CharField(blank=True, max_length=255, verbose_name="ملاحظات")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="employee_loan_repayments",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "loan",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="repayments",
                        to="hr.employeeloan",
                    ),
                ),
                (
                    "reversal_transaction",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="reversed_employee_loan_repayment",
                        to="treasury.treasurytransaction",
                    ),
                ),
                (
                    "treasury_transaction",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="employee_loan_repayment",
                        to="treasury.treasurytransaction",
                    ),
                ),
            ],
            options={"ordering": ("payment_date", "id")},
        ),
    ]
