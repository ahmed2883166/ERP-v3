"""تقارير «بتاريخ» لا تتأثر بحركة بعد تاريخ التقرير — فئة العيوب (٤).

العيب (٣١ ديسمبر): تقرير أعمار الذمم يختار الدفعات المقدمة بتاريخ ≤ تاريخ
التقرير، لكنه يطرح منها الحقول **الحالية** (`recognized_amount`،
`allocated_amount`، `refunded_amount`). فتخصيص يقع في يناير يُنقص تقرير
ديسمبر، واعتراف أو رد لاحق يظهر بأثر رجعي.

الاختبار يثبت أن تقرير ١٠ ديسمبر يعرض الدفعة كاملة رغم تخصيص ٢٠ ديسمبر،
وأن تقرير ٣١ ديسمبر يعرض المتبقي، وأن الميزانية بتاريخ سابق لا تتغير
بحركة لاحقة.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account, post_journal
from core.services import create_fiscal_year
from django.test import TestCase
from partners.models import Customer
from reports.services import ar_aging, balance_sheet
from retail.services import allocate_customer_advance, create_customer_advance
from retail.tests import make_company
from treasury.models import TreasuryAccount


class AsOfReportsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        for year in (2025, 2026):
            try:
                create_fiscal_year(cls.company, year)
            except Exception:  # noqa: BLE001
                pass
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك التقارير",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        cls.customer = Customer.objects.create(company=cls.company, name="عميل تقرير")

    def _advance(self):
        return create_customer_advance(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("1000"),
            advance_date=datetime.date(2026, 12, 1),
            created_by=self.user,
            tax_rate=Decimal("0"),
        )

    def _invoice(self, total):
        from retail.models import Product, SalesInvoice, SalesInvoiceLine

        product = Product.objects.create(
            company=self.company,
            name="خدمة تقرير",
            sku=f"R-{total}",
            purchase_price=Decimal("0"),
            sale_price=Decimal(total),
            tax_rate=Decimal("0"),
            is_service=True,
        )
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date(2026, 12, 5),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            subtotal=Decimal(total),
            tax_total=Decimal("0"),
            total=Decimal(total),
            status=SalesInvoice.Status.POSTED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=Decimal("1"),
            unit_price=Decimal(total),
            tax_rate=Decimal("0"),
            line_total=Decimal(total),
        )
        return invoice

    def _advance_2140_row(self, as_of):
        report = ar_aging(self.company, as_of)
        for row in report["customers"]:
            if row["customer_id"] == self.customer.pk:
                return Decimal(str(row["advance_2140"]))
        return Decimal("0")

    def test_december_report_shows_full_advance_before_the_january_allocation(self):
        """تخصيص ٢٠ ديسمبر لا يمسّ تقرير ١٠ ديسمبر: ١٬٠٠٠ كاملة."""
        advance = self._advance()
        invoice = self._invoice("2000")
        allocate_customer_advance(
            advance,
            invoice=invoice,
            amount=Decimal("400"),
            allocation_date=datetime.date(2026, 12, 20),
            created_by=self.user,
        )
        self.assertEqual(self._advance_2140_row(datetime.date(2026, 12, 10)), Decimal("1000.00"))

    def test_report_after_the_allocation_shows_the_remaining_balance(self):
        """نفس الدفعة بعد ٢٠ ديسمبر: ٦٠٠ — الأثر يظهر في تاريخه لا قبله."""
        advance = self._advance()
        invoice = self._invoice("2000")
        allocate_customer_advance(
            advance,
            invoice=invoice,
            amount=Decimal("400"),
            allocation_date=datetime.date(2026, 12, 20),
            created_by=self.user,
        )
        self.assertEqual(self._advance_2140_row(datetime.date(2026, 12, 31)), Decimal("600.00"))

    def test_balance_sheet_as_of_is_not_changed_by_a_later_movement(self):
        """حركة ٢٠ ديسمبر لا تغيّر ميزانية ١٠ ديسمبر."""
        as_of = datetime.date(2026, 12, 10)
        before = balance_sheet(self.company, as_of)
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 12, 20),
            description="مصروف متأخر",
            lines=[
                {"account": get_account(self.company, "5100"), "debit": Decimal("250"), "credit": Decimal("0")},
                {"account": self.bank.account, "debit": Decimal("0"), "credit": Decimal("250")},
            ],
            source_type="manual",
            source_id="as-of-test",
            created_by=self.user,
            branch=self.branch,
        )
        after = balance_sheet(self.company, as_of)
        # مفاتيح balance_sheet الفعلية: assets / liabilities / equity.
        self.assertEqual(before["assets"], after["assets"])
        self.assertEqual(before["liabilities"], after["liabilities"])
        self.assertEqual(before["equity"], after["equity"])


class ChequeAgingAsOfTests(TestCase):
    """تقرير أعمار الشيكات بتاريخ: تحصيل لاحق لا يمسّ تقريرًا سابقًا."""

    @classmethod
    def setUpTestData(cls):
        from cheques.models import Cheque

        cls.company, cls.branch, cls.user = make_company()
        cls.customer = Customer.objects.create(company=cls.company, name="عميل شيكات التقرير")
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك أعمار الشيكات",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        from cheques.services import create_cheque

        cls.cheque = create_cheque(
            company=cls.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="AG-1",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=datetime.date(2026, 12, 1),
            due_date=datetime.date(2026, 12, 15),
            customer=cls.customer,
            allocate_to_balance=True,
            branch=cls.branch,
            created_by=cls.user,
        )

    def _clear(self):
        from cheques.services import clear_cheque

        clear_cheque(
            self.cheque,
            user=self.user,
            treasury_account=self.bank,
            clear_date=datetime.date(2026, 12, 20),
            confirm_negative_treasury=True,
        )

    def test_cheque_open_at_earlier_date_stays_open_after_later_clearance(self):
        from cheques.services import cheque_aging

        before = cheque_aging(self.company, as_of_date=datetime.date(2026, 12, 10))
        self.assertEqual(Decimal(str(before["grand_total"])), Decimal("1000.00"))
        self._clear()
        after = cheque_aging(self.company, as_of_date=datetime.date(2026, 12, 10))
        self.assertEqual(Decimal(str(after["grand_total"])), Decimal("1000.00"))
        self.assertEqual(after["open_count"], 1)

    def test_report_after_clearance_shows_it_closed(self):
        from cheques.services import cheque_aging

        self._clear()
        after = cheque_aging(self.company, as_of_date=datetime.date(2026, 12, 31))
        self.assertEqual(Decimal(str(after["grand_total"])), Decimal("0.00"))
        self.assertEqual(after["open_count"], 0)
