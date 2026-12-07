from django.db import migrations, models
import django.db.models.deletion

COUNTER_FIELDS = [
    "journal_counter",
    "invoice_counter",
    "purchase_order_counter",
    "purchase_invoice_counter",
    "purchase_return_counter",
    "supplier_payment_counter",
    "sales_return_counter",
    "quotation_counter",
    "sales_order_counter",
    "transfer_counter",
    "adjustment_counter",
    "receipt_counter",
    "billing_counter",
    "subcontractor_contract_counter",
    "subcontractor_payment_counter",
    "subcontractor_certificate_counter",
    "material_issue_counter",
    "direct_expense_counter",
    "billing_collection_counter",
    "asset_counter",
    "visit_counter",
    "medical_invoice_counter",
    "insurance_claim_counter",
    "delivery_counter",
    "count_counter",
    "rfq_counter",
]

# أنواع لم يكن لها عدّاد على Company: تُبذر من أكبر رقم مستند قائم
# حتى لا يتكرر رقم بعد الترقية. (جدول، نوع، بادئة)
LEGACY_DOC_TYPES = [
    ("logistics_waybill", "waybill_counter", "WB"),
    ("logistics_ownersettlement", "owner_settlement_counter", "OS"),
    ("retail_customeradvance", "customer_advance_counter", "ADV"),
]


def seed_sequences(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    Sequence = apps.get_model("core", "Sequence")
    rows = []
    for company in Company.objects.all().iterator():
        for field in COUNTER_FIELDS:
            rows.append(Sequence(company_id=company.pk, doc_type=field, value=getattr(company, field) or 0))
    Sequence.objects.bulk_create(rows, ignore_conflicts=True)

    connection = schema_editor.connection
    existing_tables = set(connection.introspection.table_names())
    maxima = {}
    with connection.cursor() as cursor:
        for table, doc_type, prefix in LEGACY_DOC_TYPES:
            if table not in existing_tables:
                continue
            cursor.execute(f'SELECT company_id, number FROM "{table}"')  # noqa: S608 - اسم جدول ثابت
            for company_id, number in cursor.fetchall():
                if not number or not str(number).startswith(f"{prefix}-"):
                    continue
                try:
                    value = int(str(number).rsplit("-", 1)[-1])
                except ValueError:
                    continue
                key = (company_id, doc_type)
                maxima[key] = max(maxima.get(key, 0), value)
    for (company_id, doc_type), value in maxima.items():
        Sequence.objects.update_or_create(company_id=company_id, doc_type=doc_type, defaults={"value": value})


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0011_company_subcontractor_certificate_counter"),
    ]

    operations = [
        migrations.CreateModel(
            name="Sequence",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("doc_type", models.CharField(max_length=64, verbose_name="نوع المستند")),
                ("value", models.PositiveIntegerField(default=0, verbose_name="القيمة")),
                (
                    "company",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="sequences",
                        to="core.company",
                        verbose_name="الشركة",
                    ),
                ),
            ],
            options={
                "verbose_name": "عدّاد ترقيم",
                "verbose_name_plural": "عدّادات الترقيم",
                "ordering": ["company", "doc_type"],
                "constraints": [
                    models.UniqueConstraint(fields=("company", "doc_type"), name="core_sequence_company_doc_type_uniq")
                ],
            },
        ),
        migrations.RunPython(seed_sequences, migrations.RunPython.noop),
    ]
