# سياسة اعتماد الخصومات + طلبات الاعتماد المالي العامة.
from decimal import Decimal

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("core", "0008_company_count_counter_company_delivery_counter_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="DiscountApprovalPolicy",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "sales_max_discount_pct",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=5, null=True, verbose_name="حد نسبة خصم فاتورة البيع %"
                    ),
                ),
                (
                    "sales_max_discount_amount",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=15, null=True, verbose_name="حد مبلغ خصم فاتورة البيع"
                    ),
                ),
                (
                    "purchase_max_discount_pct",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=5,
                        null=True,
                        verbose_name="حد نسبة خصم فاتورة الشراء %",
                    ),
                ),
                (
                    "purchase_max_discount_amount",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=15, null=True, verbose_name="حد مبلغ خصم فاتورة الشراء"
                    ),
                ),
                (
                    "order_max_discount_pct",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=5, null=True, verbose_name="حد نسبة خصم أمر الشراء %"
                    ),
                ),
                (
                    "order_max_discount_amount",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=15, null=True, verbose_name="حد مبلغ خصم أمر الشراء"
                    ),
                ),
                (
                    "payment_max_discount_pct",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=5, null=True, verbose_name="حد نسبة خصم الدفعة %"
                    ),
                ),
                (
                    "payment_max_discount_amount",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=15, null=True, verbose_name="حد مبلغ خصم الدفعة"
                    ),
                ),
                ("is_active", models.BooleanField(default=True, verbose_name="مفعّلة")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="آخر تعديل")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="تاريخ الإنشاء")),
                (
                    "company",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="discount_policy",
                        to="core.company",
                        verbose_name="الشركة",
                    ),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="آخر من عدّلها",
                    ),
                ),
            ],
            options={
                "verbose_name": "سياسة اعتماد الخصومات",
                "verbose_name_plural": "سياسات اعتماد الخصومات",
            },
        ),
        migrations.CreateModel(
            name="FinancialApprovalRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "doc_type",
                    models.CharField(
                        choices=[
                            ("SALES_INVOICE", "فاتورة بيع"),
                            ("PURCHASE_INVOICE", "فاتورة شراء"),
                            ("PURCHASE_ORDER", "أمر شراء"),
                            ("SUPPLIER_PAYMENT", "دفعة مورّد"),
                            ("TREASURY_MOVEMENT", "حركة خزينة"),
                            ("ASSET_PURCHASE", "شراء أصول"),
                        ],
                        max_length=24,
                        verbose_name="نوع المستند",
                    ),
                ),
                ("document_id", models.PositiveIntegerField(verbose_name="معرّف المستند")),
                ("document_number", models.CharField(max_length=64, verbose_name="رقم المستند")),
                (
                    "requested_amount",
                    models.DecimalField(
                        decimal_places=2, default=Decimal("0"), max_digits=15, verbose_name="المبلغ المطلوب"
                    ),
                ),
                (
                    "discount_pct",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=5, null=True, verbose_name="نسبة الخصم % وقت الطلب"
                    ),
                ),
                (
                    "discount_amount",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=15, null=True, verbose_name="مبلغ الخصم وقت الطلب"
                    ),
                ),
                ("reason", models.TextField(verbose_name="سبب طلب الاعتماد")),
                ("snapshot", models.JSONField(blank=True, default=dict, verbose_name="لقطة المستند")),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("DRAFT", "مسودة"),
                            ("PENDING", "بانتظار الاعتماد"),
                            ("APPROVED", "معتمد"),
                            ("REJECTED", "مرفوض"),
                        ],
                        default="DRAFT",
                        max_length=16,
                        verbose_name="الحالة",
                    ),
                ),
                ("rejection_reason", models.TextField(blank=True, verbose_name="سبب الرفض")),
                ("approved_at", models.DateTimeField(blank=True, null=True, verbose_name="وقت القرار")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="تاريخ الإنشاء")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="آخر تحديث")),
                (
                    "approved_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="approval_requests_decided",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="اعتمده",
                    ),
                ),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="approval_requests",
                        to="core.company",
                        verbose_name="الشركة",
                    ),
                ),
                (
                    "requested_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="approval_requests_made",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="طلبه",
                    ),
                ),
            ],
            options={
                "verbose_name": "طلب اعتماد مالي",
                "verbose_name_plural": "طلبات الاعتماد المالي",
                "ordering": ["-created_at"],
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("status__in", ["DRAFT", "PENDING"])),
                        fields=("company", "doc_type", "document_id"),
                        name="uq_approval_request_open_per_document",
                    )
                ],
            },
        ),
    ]
