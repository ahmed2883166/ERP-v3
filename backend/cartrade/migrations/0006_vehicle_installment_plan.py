# بند ٥٣: تقسيط بيع العربية — جدول أقساط على فاتورة البيع وسداد كل قسط.
#
# الفاتورة تبقى كما هي (ذمة 1100 بكامل سعر البيع)؛ الجدول يقسّمها على تواريخ
# استحقاق، وكل قسط يُحصَّل بإيصال عميل مخصَّص على الفاتورة، وفائدته تُثبت
# إيرادًا عند التحصيل (مدين 1100 / دائن 4230) ثم يقفلها الإيصال نفسه.

import decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0037_statement_class_plural_labels"),
        ("cartrade", "0005_vehicle_status_returned"),
        ("core", "0033_company_fiscal_year_start_month"),
        ("partners", "0005_customer_opening_date_supplier_opening_date"),
        ("retail", "0079_stocktransfer_reversal"),
        ("treasury", "0016_treasury_daily_closing"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="VehicleInstallmentPlan",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.CharField(blank=True, max_length=32)),
                ("plan_date", models.DateField(verbose_name="تاريخ الجدول")),
                (
                    "down_payment",
                    models.DecimalField(decimal_places=2, default=decimal.Decimal("0"), max_digits=18),
                ),
                (
                    "principal_amount",
                    models.DecimalField(decimal_places=2, max_digits=18, verbose_name="أصل التمويل"),
                ),
                (
                    "finance_charge",
                    models.DecimalField(
                        decimal_places=2, default=decimal.Decimal("0"), max_digits=18, verbose_name="إجمالي الفائدة"
                    ),
                ),
                (
                    "interest_rate",
                    models.DecimalField(
                        decimal_places=4,
                        default=decimal.Decimal("0"),
                        max_digits=7,
                        verbose_name="نسبة الفائدة السنوية %",
                    ),
                ),
                (
                    "interest_method",
                    models.CharField(
                        choices=[
                            ("NONE", "بدون فائدة"),
                            ("FLAT", "فائدة ثابتة على أصل التمويل"),
                            ("DECLINING", "فائدة على الرصيد المتناقص"),
                        ],
                        default="NONE",
                        max_length=16,
                    ),
                ),
                ("installments_count", models.PositiveIntegerField(verbose_name="عدد الأقساط")),
                ("frequency_months", models.PositiveSmallIntegerField(default=1, verbose_name="كل كم شهر")),
                ("first_due_date", models.DateField(verbose_name="استحقاق أول قسط")),
                (
                    "status",
                    models.CharField(
                        choices=[("ACTIVE", "فعّال"), ("CLOSED", "مسدد بالكامل"), ("CANCELLED", "ملغى")],
                        default="ACTIVE",
                        max_length=16,
                    ),
                ),
                ("notes", models.TextField(blank=True)),
                (
                    "charge_entry",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="accounting.journalentry",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_installment_plans",
                        to="core.branch",
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_installment_plans",
                        to="core.company",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "customer",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_installment_plans",
                        to="partners.customer",
                    ),
                ),
                (
                    "invoice",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_installment_plan",
                        to="retail.salesinvoice",
                    ),
                ),
                (
                    "vehicle",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="installment_plans",
                        to="cartrade.vehicle",
                    ),
                ),
            ],
            options={
                "ordering": ["-plan_date", "-id"],
                "indexes": [models.Index(fields=["company", "branch", "status"], name="cartrade_plan_company_idx")],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("down_payment__gte", 0)), name="cartrade_plan_down_gte0"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("principal_amount__gt", 0)), name="cartrade_plan_principal_gt0"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("finance_charge__gte", 0)), name="cartrade_plan_charge_gte0"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("installments_count__gt", 0)), name="cartrade_plan_count_gt0"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("frequency_months__gt", 0)), name="cartrade_plan_freq_gt0"
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="VehicleInstallment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("sequence", models.PositiveIntegerField(verbose_name="تسلسل القسط")),
                ("due_date", models.DateField(verbose_name="تاريخ الاستحقاق")),
                (
                    "principal_amount",
                    models.DecimalField(decimal_places=2, max_digits=18, verbose_name="قيمة القسط من الأصل"),
                ),
                (
                    "interest_amount",
                    models.DecimalField(
                        decimal_places=2, default=decimal.Decimal("0"), max_digits=18, verbose_name="فائدة القسط"
                    ),
                ),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18, verbose_name="إجمالي القسط")),
                (
                    "paid_principal",
                    models.DecimalField(decimal_places=2, default=decimal.Decimal("0"), max_digits=18),
                ),
                (
                    "paid_interest",
                    models.DecimalField(decimal_places=2, default=decimal.Decimal("0"), max_digits=18),
                ),
                ("paid_at", models.DateField(blank=True, null=True, verbose_name="تاريخ آخر سداد")),
                (
                    "status",
                    models.CharField(
                        choices=[("PENDING", "غير مسدد"), ("PARTIAL", "مسدد جزئيًا"), ("PAID", "مسدد")],
                        default="PENDING",
                        max_length=16,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "plan",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="installments",
                        to="cartrade.vehicleinstallmentplan",
                    ),
                ),
            ],
            options={
                "ordering": ["plan", "sequence"],
                "constraints": [
                    models.UniqueConstraint(fields=("plan", "sequence"), name="cartrade_installment_seq_uniq"),
                    models.CheckConstraint(
                        condition=models.Q(("amount__gt", 0)), name="cartrade_installment_amount_gt0"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("paid_principal__gte", 0), ("paid_interest__gte", 0)),
                        name="cartrade_installment_paid_gte0",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="VehicleInstallmentPayment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("payment_date", models.DateField(verbose_name="تاريخ السداد")),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18)),
                (
                    "principal_amount",
                    models.DecimalField(decimal_places=2, default=decimal.Decimal("0"), max_digits=18),
                ),
                (
                    "interest_amount",
                    models.DecimalField(decimal_places=2, default=decimal.Decimal("0"), max_digits=18),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "installment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="payments",
                        to="cartrade.vehicleinstallment",
                    ),
                ),
                (
                    "interest_txn",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="treasury.treasurytransaction",
                    ),
                ),
                (
                    "receipt",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="retail.customerreceipt",
                    ),
                ),
                (
                    "treasury_account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="treasury.treasuryaccount",
                    ),
                ),
            ],
            options={
                "ordering": ["-payment_date", "-id"],
                "constraints": [
                    models.CheckConstraint(condition=models.Q(("amount__gt", 0)), name="cartrade_installment_pay_gt0")
                ],
            },
        ),
    ]
