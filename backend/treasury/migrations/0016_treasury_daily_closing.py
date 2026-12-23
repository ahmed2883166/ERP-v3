import django.db.models.deletion
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0037_statement_class_plural_labels"),
        ("core", "0032_company_manual_journal_approval_threshold"),
        ("treasury", "0015_fx_counterpart_book_amount"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TreasuryDailyClosing",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("closing_date", models.DateField(verbose_name="تاريخ الإقفال")),
                (
                    "status",
                    models.CharField(
                        choices=[("POSTED", "مقفول"), ("REVERSED", "معكوس")],
                        default="POSTED",
                        max_length=12,
                        verbose_name="الحالة",
                    ),
                ),
                (
                    "opening_balance",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="الرصيد الافتتاحي"
                    ),
                ),
                (
                    "receipts_total",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="إجمالي القبض"
                    ),
                ),
                (
                    "payments_total",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="إجمالي الصرف"
                    ),
                ),
                (
                    "transfers_in_total",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="تحويلات واردة"
                    ),
                ),
                (
                    "transfers_out_total",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="تحويلات صادرة"
                    ),
                ),
                (
                    "fx_adjustments_total",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="فروق إعادة تقييم العملة"
                    ),
                ),
                (
                    "other_adjustments",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="تسويات أخرى على الحساب"
                    ),
                ),
                (
                    "expected_balance",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="الرصيد المتوقع"
                    ),
                ),
                (
                    "counted_balance",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="المبلغ المعدود"
                    ),
                ),
                (
                    "difference",
                    models.DecimalField(decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="الفرق"),
                ),
                ("difference_reason", models.CharField(blank=True, max_length=500, verbose_name="سبب الفرق")),
                ("notes", models.CharField(blank=True, max_length=500, verbose_name="ملاحظات")),
                ("reversed_at", models.DateTimeField(blank=True, null=True, verbose_name="تاريخ العكس")),
                ("reversal_reason", models.CharField(blank=True, max_length=500, verbose_name="سبب العكس")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="تاريخ الإنشاء")),
                (
                    "branch",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="treasury_daily_closings",
                        to="core.branch",
                        verbose_name="الفرع",
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="treasury_daily_closings",
                        to="core.company",
                        verbose_name="الشركة",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="أنشأه",
                    ),
                ),
                (
                    "journal_entry",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="treasury_daily_closing",
                        to="accounting.journalentry",
                        verbose_name="قيد فرق الإقفال",
                    ),
                ),
                (
                    "reversal_entry",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="treasury_daily_closing_reversal",
                        to="accounting.journalentry",
                        verbose_name="قيد عكس الإقفال",
                    ),
                ),
                (
                    "treasury_account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="daily_closings",
                        to="treasury.treasuryaccount",
                        verbose_name="حساب الخزينة",
                    ),
                ),
            ],
            options={
                "verbose_name": "إقفال يومي لخزينة",
                "verbose_name_plural": "الإقفالات اليومية للخزائن",
                "ordering": ["-closing_date", "-id"],
                "indexes": [
                    models.Index(
                        fields=["company", "treasury_account", "closing_date"],
                        name="treasury_tr_company_9f0c2a_idx",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("status", "POSTED")),
                        fields=("treasury_account", "closing_date"),
                        name="uniq_treasury_daily_closing_posted_day",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("counted_balance__gte", 0)),
                        name="ck_treasury_daily_closing_counted_non_negative",
                    ),
                ],
            },
        ),
    ]
