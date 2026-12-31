"""دفعات صرف متعددة على دورة المرتبات (صرف جزئي) — قرار أحمد ٢٨/١٢/٢٠٢٦."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("hr", "0062_salary_increase_employee_values"),
        # ربط محدد لا __latest__: هذا الترحيل ينشئ موديلًا بمفاتيح إلى
        # journalentry (accounting) وtreasuryaccount/treasurytransaction
        # (treasury)، وكلها منشأة في 0001_initial. الاعتماد على __latest__
        # يجعل أي ترحيل محاسبة جديد يُفشل `migrate` على نسخة عميل طبّقت
        # هذا الترحيل بالفعل (InconsistentMigrationHistory).
        ("treasury", "0001_initial"),
        ("accounting", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="PayrollCyclePayment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("amount", models.DecimalField(decimal_places=4, max_digits=18, verbose_name="المبلغ")),
                ("payment_date", models.DateField(verbose_name="تاريخ الصرف")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "cycle",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="payments", to="hr.payrollcycle"
                    ),
                ),
                (
                    "journal_entry",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="payroll_cycle_payment",
                        to="accounting.journalentry",
                    ),
                ),
                (
                    "treasury_account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="payroll_cycle_payments",
                        to="treasury.treasuryaccount",
                    ),
                ),
                (
                    "treasury_transaction",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="payroll_cycle_payment",
                        to="treasury.treasurytransaction",
                    ),
                ),
                (
                    "reversal_transaction",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="payroll_cycle_payment_reversal",
                        to="treasury.treasurytransaction",
                    ),
                ),
            ],
            options={
                "ordering": ("payment_date", "id"),
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("amount__gt", 0)), name="ck_hr_payroll_cycle_payment_amount"
                    )
                ],
            },
        ),
    ]
