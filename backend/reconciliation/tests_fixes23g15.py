"""إضافة/استيراد بنود الكشف يقفلان المطابقة ويعيدان فحص المسودة.

نسخة قديمة الحالة (قُرئت مسودة ثم اكتملت المطابقة بطلب آخر) يجب
ألا تحفظ بنودًا داخل مطابقة مقفلة — لا يدويًا ولا بالاستيراد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from modules.tests import make_company
from treasury.models import TreasuryAccount

from .models import BankReconciliation, StatementLine
from .services import (
    add_statement_line,
    complete_reconciliation,
    create_reconciliation,
    import_statement_csv,
)

MAPPING = {"date": "التاريخ", "description": "البيان", "amount": "المبلغ", "reference": "المرجع"}


class StaleReconAddImportTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )
        today = datetime.date.today()
        self.year, self.month = today.year, today.month
        # دفتري 1000 = كشف 1000 بلا بنود: فرق صفر، قابلة للإكمال.
        self.recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=self.year,
            month=self.month,
            statement_balance=Decimal("1000"),
            created_by=self.user,
        )
        # نسخة قديمة: قُرئت وهي مسودة قبل إكمال طلب آخر لها.
        self.stale = BankReconciliation.objects.get(pk=self.recon.pk)
        complete_reconciliation(self.recon, user=self.user)
        self.assertEqual(self.stale.status, BankReconciliation.Status.DRAFT)

    def test_stale_manual_add_rejected_after_completion(self):
        with self.assertRaisesMessage(ValueError, "مكتملة ومقفلة"):
            add_statement_line(
                recon=self.stale,
                line_date=datetime.date(self.year, self.month, 5),
                description="إيداع متأخر",
                amount=Decimal("500"),
                user=self.user,
            )
        self.assertEqual(StatementLine.objects.count(), 0)

    def test_stale_import_rejected_after_completion(self):
        csv_text = f"التاريخ,البيان,المبلغ,المرجع\n{self.year}-{self.month:02d}-05,إيداع متأخر,500,REF1\n"
        with self.assertRaisesMessage(ValueError, "مكتملة ومقفلة"):
            import_statement_csv(self.stale, csv_text, mapping=MAPPING, user=self.user)
        self.assertEqual(StatementLine.objects.count(), 0)
