from django.db import migrations


class Migration(migrations.Migration):
    """فهرسان لأحمال الدفتر الكبير (500 ألف قيد): تغطية تجميعات السطور
    (index-only) وفرز قائمة القيود بالتاريخ بلا فرز ضخم."""

    dependencies = [("accounting", "0011_journalline_check_constraints")]

    operations = [
        migrations.RunSQL(
            sql=[
                "CREATE INDEX IF NOT EXISTS acc_jl_entry_cover_idx ON accounting_journalline (entry_id) INCLUDE (account_id, debit, credit)",
                "CREATE INDEX IF NOT EXISTS acc_je_company_date_idx ON accounting_journalentry (company_id, entry_date DESC, id DESC)",
            ],
            reverse_sql=[
                "DROP INDEX IF EXISTS acc_jl_entry_cover_idx",
                "DROP INDEX IF EXISTS acc_je_company_date_idx",
            ],
        ),
    ]
