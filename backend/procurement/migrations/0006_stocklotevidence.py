from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("procurement", "0005_procurement_counter_seed"),
        ("retail", "0050_salesreturn_refund_cash_amount"),
        ("warehouses", "0006_warehousetransfer_reverses"),
        ("core", "0028_company_require_cost_center"),
    ]

    operations = [
        migrations.CreateModel(
            name="StockLotEvidence",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("RECEIPT", "فتح أصل استلام"),
                            ("SALE", "خروج بيع منسوب"),
                            ("UNPROVEN", "حركة أفقدت الإثبات"),
                            ("AMBIGUOUS_SALE", "بيع بلا أصل مثبت"),
                        ],
                        max_length=20,
                        verbose_name="نوع الحدث",
                    ),
                ),
                ("origin_key", models.CharField(blank=True, default="", max_length=160, verbose_name="أصل الاستلام")),
                ("quantity", models.DecimalField(decimal_places=3, default=0, max_digits=14, verbose_name="الكمية")),
                ("reason", models.CharField(blank=True, default="", max_length=255, verbose_name="سبب فقد الإثبات")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="تاريخ الإنشاء")),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name="stock_lot_evidence", to="core.branch"
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="stock_lot_evidence",
                        to="core.company",
                    ),
                ),
                (
                    "movement",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="lot_evidence",
                        to="retail.stockmovement",
                    ),
                ),
                (
                    "product",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="stock_lot_evidence",
                        to="retail.product",
                    ),
                ),
                (
                    "warehouse",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="stock_lot_evidence",
                        to="warehouses.warehouse",
                    ),
                ),
            ],
            options={
                "verbose_name": "دليل شريحة استلام",
                "verbose_name_plural": "أدلة شرائح الاستلام",
                "ordering": ["id"],
                "indexes": [
                    models.Index(
                        fields=["company", "branch", "product", "warehouse", "kind"], name="proc_lotevidence_lookup_idx"
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("movement", "origin_key"), name="procurement_stocklotevidence_movement_origin_uniq"
                    )
                ],
            },
        ),
    ]
