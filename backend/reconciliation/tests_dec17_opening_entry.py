"""قيد افتتاح الحساب داخل شهر أول مطابقة (بند ٢/١٢ — تقرير ١٧ ديسمبر).

حساب بنكي أُنشئ داخل الشهر (قيد افتتاح 50,000 بتاريخ 5) ثم قبض 10,000:
قيد الافتتاح كان يظهر بندًا دفتريًا غير مطابَق = إيداع بالطريق 50,000،
فلا يصل الفرق صفرًا أبدًا. الافتتاح رصيد بداية لا بند مطابقة.
"""

import calendar
import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import get_account, get_or_create_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from reconciliation.services import (
    add_statement_line,
    complete_reconciliation,
    compute_summary,
    create_reconciliation,
    match_statement_line,
)
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

YEAR, MONTH = 2026, 3


# «النهاردة» مثبتة على آخر يوم في الشهر الحالي: إيصالات التست مؤرَّخة بأيام
# ٥/٢٨ من الشهر الجاري، وفي أول الشهر تكون مستقبلية فيرفضها حارس «لا مستند
# بتاريخ لم يأت بعد». التثبيت لا يغيّر أي رقم متوقع.
_TODAY = datetime.date.today()
_MONTH_END = datetime.date(_TODAY.year, _TODAY.month, calendar.monthrange(_TODAY.year, _TODAY.month)[1])


@override_settings(TEST_TODAY=_MONTH_END)
class OpeningEntryInFirstReconciliationTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # عبور رأس السنة: قيد الافتتاح مؤرَّخ في الشهر الجاري/السنة السابقة.
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الاختبار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        # قيد افتتاح الحساب — كما ينشئه مسار إنشاء الحساب.
        post_journal(
            company=self.company,
            entry_date=datetime.date(YEAR, MONTH, 5),
            description="رصيد افتتاحي — بنك الاختبار",
            lines=[
                {"account": get_account(self.company, "1010"), "debit": Decimal("50000"), "credit": Decimal("0")},
                {
                    "account": get_or_create_account(self.company, "3000"),
                    "debit": Decimal("0"),
                    "credit": Decimal("50000"),
                },
            ],
            source_type="treasury_opening",
            source_id=str(self.bank.pk),
            created_by=self.user,
        )
        self.bank.current_balance = Decimal("50000")
        self.bank.save(update_fields=["current_balance"])

    def test_opening_entry_is_not_a_reconciling_item(self):
        receipt = post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind="RECEIPT",
            amount=Decimal("10000"),
            transaction_date=datetime.date(YEAR, MONTH, 10),
            description="قبض",
            created_by=self.user,
        )
        recon = create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=YEAR,
            month=MONTH,
            statement_balance=Decimal("60000"),
            created_by=self.user,
        )
        summary = compute_summary(recon)
        self.assertEqual(summary["book_balance"], Decimal("60000"))
        # بند واحد فقط قابل للمطابقة: القبض (لا قيد الافتتاح).
        self.assertEqual([i["entry_id"] for i in summary["book_items"]], [receipt.journal_entry_id])
        line = add_statement_line(
            recon=recon,
            line_date=datetime.date(YEAR, MONTH, 10),
            description="إيداع",
            amount=Decimal("10000"),
            user=self.user,
        )
        match_statement_line(recon=recon, line=line, journal_entry=receipt.journal_entry, user=self.user)
        summary = compute_summary(recon)
        self.assertEqual(summary["deposits_in_transit"], Decimal("0"))
        self.assertEqual(summary["difference"], Decimal("0"))
        complete_reconciliation(recon, user=self.user)
        recon.refresh_from_db()
        self.assertEqual(recon.status, "COMPLETED")
