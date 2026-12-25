"""وحدات القياس ومعامل التحويل (طلب أحمد ٢٠ ديسمبر ٢٠٢٦: «مفيش في البرنامج القياس»).

- `UnitOfMeasure`: وحدات الشركة (كرتونة، قطعة، كيلو…) — شاشة «وحدات القياس».
- `ProductUnit`: وحدة بديلة للصنف بمعامل تحويل إلى وحدته الأساسية.
- `Product.base_unit`: الوحدة الأساسية للصنف (فارغة = الوحدة النصية `unit`
  كما كانت، فلا يتغيّر شيء في الأصناف القديمة).
- `SalesInvoiceLine` / `SalesReturnLine`: الوحدة ومعاملها لقطةً على السطر.

بيانات الأصناف الحالية: الترحيل ينشئ وحدة لكل قيمة نصية موجودة في
`Product.unit` داخل كل شركة ويربطها كوحدة أساسية — بيانات وصفية فقط،
والمعامل ١، فلا يتغيّر رقم في أي مستند أو رصيد أو قيد.
"""

import decimal

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


def seed_units_from_products(apps, schema_editor):
    """وحدة أساسية مسجّلة لكل صنف من وحدته النصية الحالية (بلا تغيير أرقام)."""
    Product = apps.get_model("retail", "Product")
    UnitOfMeasure = apps.get_model("retail", "UnitOfMeasure")
    rows = (
        Product.objects.exclude(unit__isnull=True)
        .exclude(unit="")
        .values_list("company_id", "unit")
        .distinct()
        .order_by("company_id", "unit")
    )
    created = {}
    for company_id, name in rows:
        name = (name or "").strip()
        if not name:
            continue
        key = (company_id, name)
        if key not in created:
            unit, _is_new = UnitOfMeasure.objects.get_or_create(company_id=company_id, name=name)
            created[key] = unit.pk
    for product in Product.objects.filter(base_unit__isnull=True).only("pk", "company_id", "unit"):
        name = (product.unit or "").strip()
        if not name:
            continue
        unit_id = created.get((product.company_id, name))
        if unit_id is None:
            continue
        Product.objects.filter(pk=product.pk).update(base_unit_id=unit_id)


def unseed(apps, schema_editor):
    """عكس الترحيل: فصل الوحدة الأساسية عن الأصناف (الوحدات نفسها تبقى)."""
    Product = apps.get_model("retail", "Product")
    Product.objects.update(base_unit=None)


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0032_company_manual_journal_approval_threshold"),
        # 0067 لا 0068: هجرة إطفاء الإيراد المقدم في الطابور تأخذ 0068،
        # وهذا الترحيل لا يعتمد عليها (جداول مستقلة) فيبقى الاثنان صالحين
        # أياً كان ترتيب تطبيقهما.
        ("retail", "0067_backfill_standard_cost_periods"),
    ]

    operations = [
        migrations.CreateModel(
            name="UnitOfMeasure",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=64, verbose_name="الاسم")),
                ("is_active", models.BooleanField(default=True, verbose_name="نشط")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="تاريخ الإنشاء")),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="units_of_measure",
                        to="core.company",
                        verbose_name="الشركة",
                    ),
                ),
            ],
            options={
                "verbose_name": "وحدة قياس",
                "verbose_name_plural": "وحدات القياس",
                "ordering": ["name"],
                "unique_together": {("company", "name")},
            },
        ),
        migrations.CreateModel(
            name="ProductUnit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "factor",
                    models.DecimalField(
                        decimal_places=6,
                        max_digits=18,
                        validators=[django.core.validators.MinValueValidator(decimal.Decimal("0.000001"))],
                        verbose_name="المعامل (كم وحدة أساسية في هذه الوحدة)",
                    ),
                ),
                (
                    "purchase_price",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                        validators=[django.core.validators.MinValueValidator(decimal.Decimal("0"))],
                        verbose_name="سعر الشراء",
                    ),
                ),
                (
                    "sale_price",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                        validators=[django.core.validators.MinValueValidator(decimal.Decimal("0"))],
                        verbose_name="سعر البيع",
                    ),
                ),
                ("barcode", models.CharField(blank=True, max_length=64, null=True, verbose_name="باركود الوحدة")),
                ("is_active", models.BooleanField(default=True, verbose_name="نشط")),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="units",
                        to="retail.product",
                        verbose_name="الصنف",
                    ),
                ),
                (
                    "unit",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="product_units",
                        to="retail.unitofmeasure",
                        verbose_name="الوحدة",
                    ),
                ),
            ],
            options={
                "verbose_name": "وحدة بديلة للصنف",
                "verbose_name_plural": "وحدات الصنف البديلة",
                "ordering": ["product", "factor"],
                "unique_together": {("product", "unit")},
            },
        ),
        migrations.AddConstraint(
            model_name="productunit",
            constraint=models.CheckConstraint(
                condition=models.Q(("factor__gt", 0)), name="ck_product_unit_factor_positive"
            ),
        ),
        migrations.AddField(
            model_name="product",
            name="base_unit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="base_products",
                to="retail.unitofmeasure",
                verbose_name="الوحدة الأساسية",
            ),
        ),
        migrations.AddField(
            model_name="salesinvoiceline",
            name="unit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="retail.unitofmeasure",
                verbose_name="الوحدة",
            ),
        ),
        migrations.AddField(
            model_name="salesinvoiceline",
            name="unit_factor",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=None,
                max_digits=18,
                null=True,
                verbose_name="معامل الوحدة إلى الوحدة الأساسية",
            ),
        ),
        migrations.AddField(
            model_name="salesreturnline",
            name="unit",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="retail.unitofmeasure",
                verbose_name="الوحدة",
            ),
        ),
        migrations.AddField(
            model_name="salesreturnline",
            name="unit_factor",
            field=models.DecimalField(
                blank=True,
                decimal_places=6,
                default=None,
                max_digits=18,
                null=True,
                verbose_name="معامل الوحدة إلى الوحدة الأساسية",
            ),
        ),
        migrations.RunPython(seed_units_from_products, unseed),
    ]
