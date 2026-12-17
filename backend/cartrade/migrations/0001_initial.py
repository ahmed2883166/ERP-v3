"""موديول تجارة السيارات — الجداول الأولى (العربية صنف مخزون بسيريال)."""

import decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("core", "0027_company_owner"),
        ("retail", "0047_salesreturn_fx_fields"),
        ("purchasing", "0021_supplieradvance_ledger_account"),
        ("procurement", "0005_procurement_counter_seed"),
        ("partners", "0004_customer_payment_terms_days_and_more"),
        ("treasury", "0010_treasuryfxrevaluationadjustment"),
        ("accounting", "0021_chartofaccount_control_role"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Vehicle",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("chassis_number", models.CharField(max_length=128, verbose_name="رقم الشاسيه/السيريال")),
                ("engine_number", models.CharField(blank=True, max_length=64)),
                ("make", models.CharField(max_length=100)),
                ("model_name", models.CharField(blank=True, max_length=100)),
                ("year", models.PositiveIntegerField(blank=True, null=True)),
                ("color", models.CharField(blank=True, max_length=50)),
                ("odometer_km", models.PositiveIntegerField(default=0)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("AVAILABLE", "متاحة"),
                            ("RESERVED", "محجوزة"),
                            ("SOLD", "مباعة"),
                            ("CANCELLED", "ملغاة"),
                        ],
                        default="AVAILABLE",
                        max_length=16,
                    ),
                ),
                (
                    "sale_price_asked",
                    models.DecimalField(decimal_places=2, default=decimal.Decimal("0"), max_digits=18),
                ),
                ("notes", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="cartrade_vehicles", to="core.branch"
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="cartrade_vehicles", to="core.company"
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_vehicles_created",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_vehicles",
                        to="retail.product",
                    ),
                ),
                (
                    "purchase_invoice_line",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_vehicles",
                        to="purchasing.purchaseinvoiceline",
                    ),
                ),
                (
                    "sale_invoice_line",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_vehicles",
                        to="retail.salesinvoiceline",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
                "indexes": [
                    models.Index(fields=["company", "branch", "status"], name="cartrade_ve_company_5011a1_idx")
                ],
            },
        ),
        migrations.CreateModel(
            name="VehicleExpense",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.CharField(blank=True, max_length=32)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("LOADING", "تحميل"),
                            ("TRANSPORT", "نقل"),
                            ("LICENSE", "ترخيص"),
                            ("REPAIR", "إصلاح"),
                            ("BODYWORK", "سمكرة ودهان"),
                            ("INSURANCE", "تأمين"),
                            ("OTHER", "أخرى"),
                        ],
                        default="OTHER",
                        max_length=16,
                    ),
                ),
                ("amount", models.DecimalField(decimal_places=2, max_digits=18)),
                ("expense_date", models.DateField()),
                ("description", models.CharField(blank=True, max_length=500)),
                (
                    "status",
                    models.CharField(
                        choices=[("DRAFT", "مسودة"), ("POSTED", "مرحّل"), ("REVERSED", "معكوس")],
                        default="DRAFT",
                        max_length=16,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="cartrade_expenses", to="core.branch"
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="cartrade_expenses", to="core.company"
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
                    "landed_cost_document",
                    models.OneToOneField(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_expense",
                        to="procurement.landedcostdocument",
                    ),
                ),
                (
                    "supplier",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_expenses",
                        to="partners.supplier",
                    ),
                ),
                (
                    "vehicle",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="expenses", to="cartrade.vehicle"
                    ),
                ),
            ],
            options={"ordering": ["-expense_date", "-id"]},
        ),
        migrations.CreateModel(
            name="VehicleReservation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.CharField(blank=True, max_length=32)),
                ("deposit_amount", models.DecimalField(decimal_places=2, max_digits=18)),
                ("reserved_until", models.DateField()),
                (
                    "status",
                    models.CharField(
                        choices=[("ACTIVE", "فعّال"), ("CANCELLED", "ملغى"), ("CONVERTED", "محول لبيع")],
                        default="ACTIVE",
                        max_length=16,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_reservations",
                        to="core.branch",
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_reservations",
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
                        related_name="cartrade_reservations",
                        to="partners.customer",
                    ),
                ),
                (
                    "deposit_application_entry",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="accounting.journalentry",
                    ),
                ),
                (
                    "journal_entry",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="accounting.journalentry",
                    ),
                ),
                (
                    "reversal_entry",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="accounting.journalentry",
                    ),
                ),
                (
                    "reversal_transaction",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="treasury.treasurytransaction",
                    ),
                ),
                (
                    "treasury_account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_reservations",
                        to="treasury.treasuryaccount",
                    ),
                ),
                (
                    "treasury_transaction",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="treasury.treasurytransaction",
                    ),
                ),
                (
                    "vehicle",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="reservations", to="cartrade.vehicle"
                    ),
                ),
            ],
            options={"ordering": ["-reserved_until", "-id"]},
        ),
        migrations.CreateModel(
            name="VehicleSupplier",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("is_individual", models.BooleanField(default=True)),
                ("national_id", models.CharField(blank=True, max_length=64)),
                ("auto_created", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_suppliers",
                        to="core.company",
                    ),
                ),
                (
                    "supplier",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cartrade_profile",
                        to="partners.supplier",
                    ),
                ),
            ],
            options={"ordering": ["-id"]},
        ),
        migrations.AddConstraint(
            model_name="vehicle",
            constraint=models.UniqueConstraint(
                fields=("company", "chassis_number"), name="cartrade_chassis_company_uniq"
            ),
        ),
        migrations.AddConstraint(
            model_name="vehicle",
            constraint=models.CheckConstraint(
                condition=~models.Q(chassis_number=""), name="cartrade_chassis_not_empty"
            ),
        ),
        migrations.AddConstraint(
            model_name="vehicle",
            constraint=models.CheckConstraint(condition=models.Q(sale_price_asked__gte=0), name="cartrade_asked_gte0"),
        ),
        migrations.AddConstraint(
            model_name="vehicleexpense",
            constraint=models.CheckConstraint(condition=models.Q(amount__gt=0), name="cartrade_expense_gt0"),
        ),
        migrations.AddConstraint(
            model_name="vehiclereservation",
            constraint=models.CheckConstraint(condition=models.Q(deposit_amount__gt=0), name="cartrade_deposit_gt0"),
        ),
        migrations.AddConstraint(
            model_name="vehiclereservation",
            constraint=models.UniqueConstraint(
                condition=models.Q(status="ACTIVE"), fields=("vehicle",), name="cartrade_one_active_reservation"
            ),
        ),
        migrations.AddConstraint(
            model_name="vehiclesupplier",
            constraint=models.UniqueConstraint(fields=("company", "supplier"), name="cartrade_supplier_uniq"),
        ),
    ]
