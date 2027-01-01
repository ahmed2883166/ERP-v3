"""خريطة سداد فواتير البيع بتاريخ التقرير: إيصال عُكس لاحقًا يبقى ظاهرًا.

نظير إصلاح خريطة المشتريات (٣١ ديسمبر) على جانب العميل: `sales_invoice_payment_map`
و`_payment_map_prefetch` كانا يقرآن الإيصالات بفعاليّة القيد «الآن»
(`effective_linked_journal_q`)، والفواتير والمرتجعات بـ`status=POSTED`.
عكس إيصال في ديسمبر كان يُسقطه من خريطة نوفمبر: تظهر فاتورة نوفمبر كأنها
غير محصّلة، ويختلف المستحق عن رصيد 1100 في الدفتر في ذلك التاريخ.

الإصلاح: الإيصالات الفعّالة حتى تاريخ تُقرأ من حركتها المؤرخة
(`journal_reversal_flips` + `entry_active_as_of`) — نفس قاعدة الكشف — والفواتير
والمرتجعات من `_invoice_active_as_of_q`.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase, override_settings

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import CustomerReceipt, Product, SalesInvoice, SalesInvoiceLine, Stock
from retail.services import (
    approve_sales_invoice,
    create_customer_receipt,
    post_sales_invoice,
    reverse_customer_receipt,
    sales_invoice_payment_map,
    submit_sales_invoice,
)
from retail.tests import make_approver
from reports.services import ar_aging
from treasury.models import TreasuryAccount

INVOICE_DATE = datetime.date(2026, 11, 1)
RECEIPT_DATE = datetime.date(2026, 11, 5)
BEFORE_REVERSAL = datetime.date(2026, 11, 30)
AFTER_REVERSAL = datetime.date(2026, 12, 31)


class ReceiptReversedAsOfTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="ar-map-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2026)
        self.approver = make_approver(self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل خريطة", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف خريطة",
            sku="AR-MAP-1",
            purchase_price=Decimal("40"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("100"))
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-MAP-1",
            invoice_date=INVOICE_DATE,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
        )
        SalesInvoiceLine.objects.create(
            invoice=self.invoice,
            product=self.product,
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        submit_sales_invoice(self.invoice, user=self.user)
        approve_sales_invoice(self.invoice, user=self.approver)
        post_sales_invoice(self.invoice, created_by=self.user)
        self.invoice.refresh_from_db()

    def _receipt(self, amount="200"):
        return create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.cash,
            amount=Decimal(amount),
            receipt_date=RECEIPT_DATE,
            allocations=[{"invoice": self.invoice.pk, "amount": Decimal(amount)}],
            created_by=self.user,
        )

    def _map_row(self, as_of_date):
        payload = sales_invoice_payment_map(self.company, [self.invoice], as_of_date=as_of_date)
        return payload[self.invoice.pk]

    def _ledger_1100(self, as_of_date):
        agg = JournalLine.objects.filter(
            account=get_account(self.company, "1100"),
            entry__status__in=EFFECTIVE_STATUSES,
            entry__entry_date__lte=as_of_date,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (agg["debit"] or Decimal("0")) - (agg["credit"] or Decimal("0"))

    # «النهاردة» مثبتة ٢٠٢٦-١٢-٢٠: تاريخ العكس هو يوم التشغيل، وبلا تثبيت
    # يقع في ٢٠٢٧ فلا يظهر العكس في خريطة ٣١ ديسمبر ٢٠٢٦.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
    def test_receipt_reversed_in_december_still_settles_the_november_map(self):
        receipt = self._receipt("200")
        self.assertEqual(Decimal(str(self._map_row(BEFORE_REVERSAL)["remaining_amount"])), Decimal("0.00"))
        self.assertEqual(self._ledger_1100(BEFORE_REVERSAL), Decimal("0.00"))

        reverse_customer_receipt(receipt, created_by=self.user)
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, CustomerReceipt.Status.REVERSED)

        november = self._map_row(BEFORE_REVERSAL)
        self.assertEqual(
            Decimal(str(november["paid_amount"])),
            Decimal("200.00"),
            "الإيصال كان قائمًا في نوفمبر — العكس في ديسمبر لا يمحوه",
        )
        self.assertEqual(Decimal(str(november["remaining_amount"])), Decimal("0.00"))
        self.assertEqual(
            Decimal(str(self._map_row(AFTER_REVERSAL)["remaining_amount"])),
            Decimal("200.00"),
            "بعد العكس تعود الفاتورة مفتوحة",
        )

    # «النهاردة» مثبتة ٢٠٢٦-١٢-٢٠: تاريخ العكس هو يوم التشغيل، وبلا تثبيت
    # يقع في ٢٠٢٧ فلا يظهر العكس في خريطة ٣١ ديسمبر ٢٠٢٦.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
    def test_november_aging_matches_the_ledger_for_that_date(self):
        """حارس تطابق: صافي أعمار نوفمبر = رصيد 1100 حتى ذلك التاريخ، قبل
        عكس الإيصال وبعده. (الفرق الذي يظهره العيب في خريطة السداد يغطيه
        الاختبار الأول: أعمار الشهر تُبنى من الإيصالات بتاريخها في مسار
        آخر، فالخريطة وحدها هي التي كانت تسقط الإيصال.)"""
        receipt = self._receipt("200")
        self.assertEqual(Decimal(str(ar_aging(self.company, BEFORE_REVERSAL)["net_total"])), Decimal("0.00"))
        reverse_customer_receipt(receipt, created_by=self.user)

        november = ar_aging(self.company, BEFORE_REVERSAL)
        self.assertEqual(Decimal(str(november["net_total"])), self._ledger_1100(BEFORE_REVERSAL))
        self.assertEqual(Decimal(str(november["net_total"])), Decimal("0.00"))
        after = ar_aging(self.company, AFTER_REVERSAL)
        self.assertEqual(Decimal(str(after["net_total"])), Decimal("200.00"))
        self.assertEqual(Decimal(str(after["net_total"])), self._ledger_1100(AFTER_REVERSAL))
