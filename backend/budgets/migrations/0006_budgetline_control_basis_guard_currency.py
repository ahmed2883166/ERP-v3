# دفعة 3 (بنود متوسطة): أساس رقابة تراكمي/سنوي (م-7)، حارس اختياري
# لطبيعات أخرى (م-9)، موازنة سالبة عكسية (م-13)، عملة وسعر مخطط (م-15).
# كل الحقول افتراضها سلوك قائم: شهري/تلقائي/بلا سالب/عملة الشركة.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("budgets", "0005_budget_plan_approval"),
        ("core", "0032_company_manual_journal_approval_threshold"),
    ]

    operations = [
        migrations.AddField(
            model_name="budgetline",
            name="control_basis",
            field=models.CharField(
                choices=[
                    ("monthly", "شهري"),
                    ("cumulative", "تراكمي من أول السنة"),
                    ("annual", "سنوي"),
                ],
                default="monthly",
                max_length=16,
                verbose_name="أساس الرقابة",
            ),
        ),
        migrations.AddField(
            model_name="budgetline",
            name="guard_mode",
            field=models.CharField(
                choices=[
                    ("auto", "تلقائي (مصروف وأصول)"),
                    ("on", "مفعَّل"),
                    ("off", "موقوف"),
                ],
                default="auto",
                max_length=8,
                verbose_name="حارس الموازنة",
            ),
        ),
        migrations.AddField(
            model_name="budgetline",
            name="allow_negative",
            field=models.BooleanField(default=False, verbose_name="موازنة سالبة (حساب عكسي)"),
        ),
        migrations.AddField(
            model_name="budgetline",
            name="currency",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="budget_lines",
                to="core.currency",
                verbose_name="عملة الموازنة",
            ),
        ),
        migrations.AddField(
            model_name="budgetline",
            name="amount_fc",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=15, null=True, verbose_name="المبلغ بعملة الموازنة"
            ),
        ),
        migrations.AddField(
            model_name="budgetline",
            name="planned_rate",
            field=models.DecimalField(
                blank=True, decimal_places=6, max_digits=14, null=True, verbose_name="سعر الصرف المخطط"
            ),
        ),
        # لقطة الاعتماد (م-1) تحمل نفس حقول الرقابة: الحارس والتقرير
        # يقرآنها بعد الاعتماد، فبلا هذه الحقول يكسر الأساس السنوي
        # والحارس الاختياري وتفكيك العملة أو يرجع لافتراضي.
        migrations.AddField(
            model_name="budgetapprovedline",
            name="control_basis",
            field=models.CharField(
                choices=[
                    ("monthly", "شهري"),
                    ("cumulative", "تراكمي من أول السنة"),
                    ("annual", "سنوي"),
                ],
                default="monthly",
                max_length=16,
                verbose_name="أساس الرقابة",
            ),
        ),
        migrations.AddField(
            model_name="budgetapprovedline",
            name="guard_mode",
            field=models.CharField(
                choices=[
                    ("auto", "تلقائي (مصروف وأصول)"),
                    ("on", "مفعَّل"),
                    ("off", "موقوف"),
                ],
                default="auto",
                max_length=8,
                verbose_name="حارس الموازنة",
            ),
        ),
        migrations.AddField(
            model_name="budgetapprovedline",
            name="allow_negative",
            field=models.BooleanField(default=False, verbose_name="موازنة سالبة (حساب عكسي)"),
        ),
        migrations.AddField(
            model_name="budgetapprovedline",
            name="currency",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="budget_approved_lines",
                to="core.currency",
                verbose_name="عملة الموازنة",
            ),
        ),
        migrations.AddField(
            model_name="budgetapprovedline",
            name="amount_fc",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=15, null=True, verbose_name="المبلغ بعملة الموازنة"
            ),
        ),
        migrations.AddField(
            model_name="budgetapprovedline",
            name="planned_rate",
            field=models.DecimalField(
                blank=True, decimal_places=6, max_digits=14, null=True, verbose_name="سعر الصرف المخطط"
            ),
        ),
    ]
