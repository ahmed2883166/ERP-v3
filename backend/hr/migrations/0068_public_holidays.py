"""العطلات الرسمية وبدل العطلات (قرار أحمد ٢٨/١٢/٢٠٢٦).

جدول عطلات (تاريخ · اسم · مدفوعة/لا) + دورة بدل عطلات بسطور لقطة،
تُسحب في دورة المرتبات مرة واحدة مثل دورة المكافآت.
"""

# 0068 — العطلات الرسمية (تاريخ · اسم · مدفوعة/لا) + دورات بدل العطلات وسطورها.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("hr", "0065_salary_increase_limits"),
    ]

    operations = [
        migrations.CreateModel(
            name="PublicHoliday",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("date", models.DateField(verbose_name="التاريخ")),
                ("name_ar", models.CharField(max_length=160, verbose_name="اسم العطلة")),
                (
                    "is_paid",
                    models.BooleanField(
                        default=True, help_text="المدفوعة فقط تدخل بدل العطلات لمن حضرها.", verbose_name="مدفوعة"
                    ),
                ),
                ("notes", models.CharField(blank=True, default="", max_length=300, verbose_name="ملاحظات")),
                ("is_active", models.BooleanField(default=True, verbose_name="نشطة")),
                (
                    "company",
                    models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="core.company"),
                ),
            ],
            options={"ordering": ("-date", "pk")},
        ),
        migrations.AddConstraint(
            model_name="publicholiday",
            constraint=models.UniqueConstraint(fields=("company", "date", "name_ar"), name="uq_hr_public_holiday"),
        ),
        migrations.AddIndex(
            model_name="publicholiday",
            index=models.Index(fields=["company", "date"], name="hr_public_holiday_date_idx"),
        ),
        migrations.CreateModel(
            name="HolidayAllowanceRun",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=200, verbose_name="عنوان الدورة")),
                ("period_start", models.DateField(verbose_name="بداية الفترة")),
                ("period_end", models.DateField(verbose_name="نهاية الفترة")),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("draft", "مسودة"),
                            ("approved", "معتمدة — بانتظار دورة مرتبات"),
                            ("included", "أُدرجت في المرتبات"),
                            ("cancelled", "ملغاة"),
                        ],
                        default="draft",
                        max_length=12,
                        verbose_name="الحالة",
                    ),
                ),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "approved_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="holiday_allowance_runs_approved",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="core.company"),
                ),
                (
                    "component",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="holiday_allowance_runs",
                        to="hr.payrollcomponent",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="holiday_allowance_runs_created",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="المنشئ",
                    ),
                ),
                (
                    "payroll_cycle",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="holiday_allowance_runs",
                        to="hr.payrollcycle",
                    ),
                ),
            ],
            options={"ordering": ("-created_at",)},
        ),
        migrations.AddConstraint(
            model_name="holidayallowancerun",
            constraint=models.CheckConstraint(
                condition=models.Q(("period_end__gte", models.F("period_start"))), name="ck_hr_holiday_run_period"
            ),
        ),
        migrations.CreateModel(
            name="HolidayAllowanceLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("holiday_days", models.PositiveIntegerField(default=0, verbose_name="أيام العطلات التي حضرها")),
                (
                    "basic_salary_snapshot",
                    models.DecimalField(
                        blank=True, decimal_places=4, max_digits=18, null=True, verbose_name="الأساسي وقت الدورة"
                    ),
                ),
                (
                    "daily_rate",
                    models.DecimalField(
                        blank=True, decimal_places=4, max_digits=18, null=True, verbose_name="أجر اليوم وقت الدورة"
                    ),
                ),
                ("amount", models.DecimalField(decimal_places=4, max_digits=18, verbose_name="المبلغ")),
                ("included_at", models.DateTimeField(blank=True, null=True)),
                (
                    "employee",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="holiday_allowance_lines",
                        to="hr.employee",
                    ),
                ),
                (
                    "included_cycle",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="holiday_allowance_lines",
                        to="hr.payrollcycle",
                    ),
                ),
                (
                    "run",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="lines", to="hr.holidayallowancerun"
                    ),
                ),
            ],
            options={"ordering": ("employee__code",)},
        ),
        migrations.AddConstraint(
            model_name="holidayallowanceline",
            constraint=models.UniqueConstraint(fields=("run", "employee"), name="uq_hr_holiday_allowance_line"),
        ),
        migrations.AddConstraint(
            model_name="holidayallowanceline",
            constraint=models.CheckConstraint(
                condition=models.Q(("amount__gt", 0)), name="ck_hr_holiday_allowance_line_amount"
            ),
        ),
    ]
