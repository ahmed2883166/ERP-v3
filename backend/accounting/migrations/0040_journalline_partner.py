"""طرف السطر: عميل أو مورّد على سطر القيد نفسه.

قبل هذا العمود كان الطرف يُقرأ من المستند الأصلي عند العرض فقط، فالقيد
اليدوي بلا طرف أبدًا، وكشف الطرف لا يُقرأ من الدفتر. هنا يصير الطرف
وصفًا على السطر (لا حسابًا: لا مبلغ ولا قاعدة ترحيل تتغيّر).

العمودان لا عمود واحد لأن العميل والمورّد جدولان مستقلان في دليل
الأطراف، وقيد «طرف واحد للسطر» يمنع الاثنين معًا.

والهجرة تعبّئ القيود القائمة من مستنداتها للأنواع المعروفة الطرف
(فاتورة بيع/شراء، إيصال عميل، دفعة مورّد، وتعديل رصيد افتتاحي) — نفس
خريطة `accounting.journal_sources.LINE_PARTNER_SOURCES` التي يعتمدها
الترحيل الجديد، فلا تختلف القيود القديمة عن الجديدة.
"""

import django.db.models.deletion
from django.db import migrations, models

# (نوع المصدر، نموذج المستند، حقل معرّف الطرف في المستند، حقل السطر)
BACKFILL_SOURCES = (
    ("sales_invoice", "retail", "SalesInvoice", "customer_id", "customer"),
    ("purchase_invoice", "purchasing", "PurchaseInvoice", "supplier_id", "supplier"),
    ("customer_receipt", "retail", "CustomerReceipt", "customer_id", "customer"),
    ("supplier_payment", "purchasing", "SupplierPayment", "supplier_id", "supplier"),
    # تعديل الرصيد الافتتاحي: source_id هو معرّف الشريك نفسه.
    ("customer_opening_adjustment", "partners", "Customer", "id", "customer"),
    ("supplier_opening_adjustment", "partners", "Supplier", "id", "supplier"),
    ("sales_return", "retail", "SalesReturn", "customer_id", "customer"),
    ("purchase_return", "purchasing", "PurchaseReturn", "supplier_id", "supplier"),
    ("customer_advance", "retail", "CustomerAdvance", "customer_id", "customer"),
)


def backfill_partners(apps, schema_editor):
    JournalEntry = apps.get_model("accounting", "JournalEntry")
    JournalLine = apps.get_model("accounting", "JournalLine")
    for source_type, app_label, model_name, id_field, line_field in BACKFILL_SOURCES:
        document_ids = [
            int(value)
            for value in JournalEntry.objects.filter(source_type=source_type).values_list("source_id", flat=True)
            if str(value or "").strip().isdigit()
        ]
        if not document_ids:
            continue
        Document = apps.get_model(app_label, model_name)
        partner_by_document = dict(Document.objects.filter(pk__in=document_ids).values_list("pk", id_field))
        for document_pk, partner_pk in partner_by_document.items():
            if not partner_pk:
                continue
            JournalLine.objects.filter(
                entry__source_type=source_type,
                entry__source_id=str(document_pk),
            ).update(**{f"{line_field}_id": partner_pk})

    # الشيك: طرفه بحسب اتجاهه — وارد من عميل، صادر لمورّد. الحقلان على
    # الشيك نفسه، فتُقرأ القيود من نوع المصدر «cheque» مرة واحدة لكل اتجاه.
    cheque_ids = [
        int(value)
        for value in JournalEntry.objects.filter(source_type="cheque").values_list("source_id", flat=True)
        if str(value or "").strip().isdigit()
    ]
    if cheque_ids:
        Cheque = apps.get_model("cheques", "Cheque")
        for cheque_pk, customer_pk, supplier_pk in Cheque.objects.filter(pk__in=cheque_ids).values_list(
            "pk", "customer_id", "supplier_id"
        ):
            field = "customer" if customer_pk else ("supplier" if supplier_pk else "")
            partner_pk = customer_pk or supplier_pk
            if not field or not partner_pk:
                continue
            JournalLine.objects.filter(
                entry__source_type="cheque",
                entry__source_id=str(cheque_pk),
            ).update(**{f"{field}_id": partner_pk})


def clear_partners(apps, schema_editor):
    """رجوع: الأعمدة تُحذف في الهجرة العكسية نفسها، فلا عمل إضافي."""


class Migration(migrations.Migration):
    dependencies = [
        ("accounting", "0039_claims_provision_expense_6490"),
        ("partners", "0005_customer_opening_date_supplier_opening_date"),
        ("cheques", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="journalline",
            name="customer",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="journal_lines",
                to="partners.customer",
                verbose_name="العميل",
            ),
        ),
        migrations.AddField(
            model_name="journalline",
            name="supplier",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="journal_lines",
                to="partners.supplier",
                verbose_name="المورّد",
            ),
        ),
        migrations.AddIndex(
            model_name="journalline",
            index=models.Index(fields=["customer", "entry"], name="acc_jl_customer_entry_idx"),
        ),
        migrations.AddIndex(
            model_name="journalline",
            index=models.Index(fields=["supplier", "entry"], name="acc_jl_supplier_entry_idx"),
        ),
        migrations.AddConstraint(
            model_name="journalline",
            constraint=models.CheckConstraint(
                condition=models.Q(customer__isnull=True) | models.Q(supplier__isnull=True),
                name="ck_journalline_single_partner",
            ),
        ),
        migrations.RunPython(backfill_partners, clear_partners),
    ]
