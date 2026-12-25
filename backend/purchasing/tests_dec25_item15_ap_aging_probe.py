"""بند ١٥ (عالٍ جزئي) — تضييق مستهدف: أعمار الموردين مقابل رصيد 2000 شهرًا بشهر.

السيناريو من التقرير النهائي (رأس e54aa31d): فروق بين أعمار الموردين
ورصيد 2000 قدرها −191.52 (2020) و−820.80 (2022) و−1,000 (2024) مع سطر
«فرق يحتاج تسوية» كل سنة. التقرير نفسه قال إن افتتاحي مورّد وحده في شركة
نظيفة صحيح، فالجذر في حركات السيناريو.

هذا التست يبني سنة حركة على شركة نظيفة — فواتير شراء (منها بخصم منبع
5%)، مرتجع مربوط بفاتورته، وسداد جزئي — ويقارن صافي الأعمار برصيد 2000
آخر كل شهر. أي فرق يظهر برقمه في الفشل.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from django.test import TestCase
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseReturn, PurchaseReturnLine
from purchasing.services import create_supplier_payment, post_purchase_invoice, post_purchase_return
from purchasing.tests import make_company
from reports.services import ap_aging
from retail.models import Product
from treasury.models import TreasuryAccount

D = Decimal


class ApAgingLedgerMonthlyProbeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد التضييق", opening_balance=0)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف التضييق",
            sku="AP-15",
            purchase_price=D("50"),
            sale_price=D("100"),
            cost_method="AVG",
            tax_rate=D("0"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=D("100000"),
        )

    def _invoice(self, day, qty="10", unit_cost="50", wht_rate="0"):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=day,
            wht_rate=D(wht_rate),
        )
        invoice.lines.create(
            product=self.product,
            quantity=D(qty),
            unit_cost=D(unit_cost),
            tax_rate=D("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def _ledger_2000(self, as_of):
        from accounting.services import effective_journal_lines

        lines = effective_journal_lines(self.company).filter(account__code="2000", entry__entry_date__lte=as_of)
        return sum((line.credit - line.debit for line in lines), D("0")).quantize(D("0.01"))

    def _aging_net(self, as_of):
        aging = ap_aging(self.company, as_of, branch=self.branch)
        rows = aging.get("suppliers") or []
        return sum((D(str(row.get("net_total", row.get("total")) or 0)) for row in rows), D("0")).quantize(D("0.01"))

    def test_monthly_aging_matches_ledger_across_a_year_of_movements(self):
        jan = self._invoice(datetime.date(2026, 1, 10), qty="100", wht_rate="5")  # 5,000 − خصم منبع 250
        feb = self._invoice(datetime.date(2026, 2, 5), qty="200")  # 10,000
        # مرتجع مربوط بفاتورة فبراير: 2 وحدة = 1,000
        ret = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_invoice=feb,
            return_date=datetime.date(2026, 3, 10),
        )
        PurchaseReturnLine.objects.create(
            purchase_return=ret,
            product=self.product,
            invoice_line=feb.lines.get(),
            quantity=D("20"),
            unit_cost=D("50"),
            tax_rate=D("0"),
        )
        post_purchase_return(ret, user=self.user)
        # سداد جزئي على فاتورة يناير
        create_supplier_payment(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            treasury_account=self.cash,
            payment_date=datetime.date(2026, 4, 15),
            amount=D("2000"),
            user=self.user,
            allocations=[{"invoice": jan.pk, "amount": "2000"}],
            confirm_negative_treasury=True,
        )

        diffs = []
        for month_end in (
            datetime.date(2026, 1, 31),
            datetime.date(2026, 2, 28),
            datetime.date(2026, 3, 31),
            datetime.date(2026, 4, 30),
            datetime.date(2026, 5, 31),
            datetime.date(2026, 6, 30),
        ):
            ledger = self._ledger_2000(month_end)
            aging = self._aging_net(month_end)
            if ledger != aging:
                diffs.append((str(month_end), str(ledger), str(aging), str(aging - ledger)))
        self.assertEqual(diffs, [], f"فروق أعمار الموردين مقابل 2000: {diffs}")
