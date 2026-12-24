# بند ٥٤: مبادلة — استلام عربية العميل القديمة جزءًا من تمن الجديدة.
#
# القديمة تُشترى بفاتورة شراء من العميل (مورّد فرد) فتدخل المخزون بتكلفتها،
# وذمتها على 2000 تُقاصّ ذمة فاتورة البيع على 1100 بقيمة المبادلة، وتمويلها
# (لو وجد) يُسدَّد للمرتهن بدفعة مورّد موثقة.

import decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0037_statement_class_plural_labels"),
        ("cartrade", "0006_vehicle_installment_plan"),
        ("core", "0033_company_fiscal_year_start_month"),
        ("partners", "0005_customer_opening_date_supplier_opening_date"),
        ("purchasing", "0031_purchase_invoice_discount"),
        ("retail", "0079_stocktransfer_reversal"),
        ("treasury", "0016_treasury_daily_closing"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="VehicleTradeIn",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("appraisal_date", models.DateField(verbose_name="تاريخ التقييم")),
                ("appraised_value", models.DecimalField(decimal_places=2, max_digits=18, verbose_name="قيمة التقييم")),
                ("appraiser", models.CharField(blank=True, max_length=150, verbose_name="المقيّم")),
                ("appraisal_notes", models.TextField(blank=True, verbose_name="ملاحظات التقييم")),
                ("trade_in_value", models.DecimalField(decimal_places=2, max_digits=18, verbose_name="قيمة المبادلة")),
                (
                    "above_appraisal_approved",
                    models.BooleanField(default=False, verbose_name="اعتماد قيمة أعلى من التقييم"),
                ),
                (
                    "lien_amount",
                    models.DecimalField(
                        decimal_places=2,
                        default=decimal.Decimal("0"),
                        max_digits=18,
                        verbose_name="تمويل/رهن على القديمة",
                    ),
                ),
                ("lien_holder", models.CharField(blank=True, max_length=200, verbose_name="جهة التمويل/المرتهن")),
                (
                    "status",
                    models.CharField(
                        choices=[("POSTED", "مرحّل"), ("REVERSED", "معكوس")], default="POSTED", max_length=16
                    ),
                ),
                ("notes", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_trade_ins",
                        to="core.branch",
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_trade_ins",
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
                        related_name="cartrade_trade_ins",
                        to="partners.customer",
                    ),
                ),
                (
                    "lien_payment",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="treasury.treasurytransaction",
                    ),
                ),
                (
                    "new_vehicle",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="trade_ins_given",
                        to="cartrade.vehicle",
                    ),
                ),
                (
                    "old_vehicle",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="trade_in",
                        to="cartrade.vehicle",
                    ),
                ),
                (
                    "purchase_invoice",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="purchasing.purchaseinvoice",
                    ),
                ),
                (
                    "sale_invoice",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_trade_in",
                        to="retail.salesinvoice",
                    ),
                ),
                (
                    "settlement_entry",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="accounting.journalentry",
                    ),
                ),
                (
                    "supplier",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="partners.supplier",
                    ),
                ),
            ],
            options={
                "ordering": ["-appraisal_date", "-id"],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("appraised_value__gt", 0)), name="cartrade_tradein_appraisal_gt0"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("trade_in_value__gt", 0)), name="cartrade_tradein_value_gt0"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("lien_amount__gte", 0)), name="cartrade_tradein_lien_gte0"
                    ),
                ],
            },
        ),
    ]
