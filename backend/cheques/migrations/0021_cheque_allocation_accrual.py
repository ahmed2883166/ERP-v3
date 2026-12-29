"""توزيع الشيك على استحقاق مصروف — نوع المستند وقيد الاستحقاق.

الشيك الصادر كان يوزَّع على فواتير شراء فقط؛ المصروف المستحق يُدفع من
شاشة المستحقات نقدًا/بنكًا. هذا الترحيل يسمح بسطر توزيع على استحقاق:

- ``document_type`` افتراضيًا ``INVOICE`` لكل السطور القائمة (بلا هجرة بيانات).
- ``invoice_id`` يصبح اختياريًا (سطر الاستحقاق بلا فاتورة).
- ``accrual`` قيد خارجي اختياري على ``accruals.Accrual``.
- قيد التفرّد على الفاتورة يبقى للأسطر التي لها فاتورة، ويُضاف قيد مثيل
  للاستحقاق.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accruals", "0010_accrual_idempotency"),
        ("cheques", "0020_cheque_under_collection_entry"),
    ]

    operations = [
        migrations.AddField(
            model_name="chequeallocation",
            name="document_type",
            field=models.CharField(
                choices=[("INVOICE", "فاتورة"), ("ACCRUAL", "استحقاق مصروف")],
                default="INVOICE",
                max_length=16,
                verbose_name="نوع المستند",
            ),
        ),
        migrations.AddField(
            model_name="chequeallocation",
            name="accrual",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="cheque_allocations",
                to="accruals.accrual",
                verbose_name="الاستحقاق",
            ),
        ),
        migrations.AlterField(
            model_name="chequeallocation",
            name="invoice_id",
            field=models.PositiveIntegerField(blank=True, null=True, verbose_name="معرّف الفاتورة"),
        ),
        migrations.RemoveConstraint(
            model_name="chequeallocation",
            name="uq_cheque_allocation_invoice",
        ),
        migrations.AddConstraint(
            model_name="chequeallocation",
            constraint=models.UniqueConstraint(
                condition=models.Q(invoice_id__isnull=False),
                fields=("cheque", "invoice_id"),
                name="uq_cheque_allocation_invoice",
            ),
        ),
        migrations.AddConstraint(
            model_name="chequeallocation",
            constraint=models.UniqueConstraint(
                condition=models.Q(accrual__isnull=False),
                fields=("cheque", "accrual"),
                name="uq_cheque_allocation_accrual",
            ),
        ),
    ]
