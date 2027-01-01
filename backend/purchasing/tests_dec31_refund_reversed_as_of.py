"""خريطة سداد فواتير الشراء بتاريخ التقرير: استرداد عُكس لاحقًا يبقى ظاهرًا.

العيب (بلاغ المالك، ٣١ ديسمبر): `_purchase_payment_map_parts` و
`_purchase_payment_map_prefetch` يفلتران `status=POSTED`، وخدمة
`reverse_supplier_refund` تنقل حالة الاسترداد إلى REVERSED. فاسترداد نقدي
مرحّل ثم معكوس في ديسمبر كان يختفي من خريطة تاريخ يسبق العكس، فيظهر «فائض
سداد» وهمي في ذلك التاريخ بمبلغ الاسترداد.

الإصلاح: المستند الفعّال حتى تاريخ يُقرأ من حركته المؤرخة (قلبات سلسلة
العكس) لا من حالته الحالية — نفس قاعدة `_invoice_active_as_of_q`، لكن
بتاريخ العكس نفسه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from django.db.models import Sum

from accounting.models import JournalLine
from accounting.services import EFFECTIVE_STATUSES, get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import SupplierRefund
from procurement.services import post_supplier_refund, reverse_supplier_refund
from purchasing.models import PurchaseInvoice, PurchaseReturn
from purchasing.services import purchase_invoice_payment_map, supplier_outstanding
from reports.services import ap_aging
from retail.models import Product
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

INVOICE_DATE = datetime.date(2026, 11, 1)
REFUND_DATE = datetime.date(2026, 11, 10)
# تاريخ العكس هو تاريخ اليوم (reverse_journal بلا تاريخ يمرَّر يقيد اليوم)،
# فالتقرير «قبل العكس» بتاريخ ٣٠ نوفمبر.
BEFORE_REVERSAL = datetime.date(2026, 11, 30)
AFTER_REVERSAL = datetime.date(2026, 12, 31)


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=f"admin-{company.pk}", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class RefundReversedAsOfTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        create_fiscal_year(cls.company, 2026)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد استرداد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف استرداد",
            sku="SUP-REF-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="صندوق استرداد",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل الصندوق",
            created_by=self.user,
        )

    def _posted_invoice(self):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": str(INVOICE_DATE),
            "lines": [{"product": self.product.pk, "quantity": "2", "unit_cost": "100", "tax_rate": "0"}],
        }
        resp = self.client.post("/api/purchasing/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseInvoice.objects.get(pk=invoice_id)

    def _pay(self, invoice, amount):
        resp = self.client.post(
            "/api/purchasing/payments/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "treasury_account": self.cash.pk,
                "payment_date": str(INVOICE_DATE),
                "amount": amount,
                "allocations_input": [{"invoice": invoice.pk, "amount": amount}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _posted_return(self, invoice):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "purchase_invoice": invoice.pk,
            "return_date": str(INVOICE_DATE),
            "lines": [
                {
                    "product": self.product.pk,
                    "invoice_line": invoice.lines.first().pk,
                    "quantity": "2",
                    "unit_cost": "100",
                    "tax_rate": "0",
                }
            ],
        }
        resp = self.client.post("/api/purchasing/returns/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return_id = resp.data["id"]
        resp = self.client.post(f"/api/purchasing/returns/{return_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return PurchaseReturn.objects.get(pk=return_id)

    def _refund(self, purchase_return, amount="200"):
        refund = SupplierRefund.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_return=purchase_return,
            method=SupplierRefund.Method.CASH,
            treasury_account=self.cash,
            refund_date=REFUND_DATE,
            amount=Decimal(amount),
        )
        return post_supplier_refund(refund, user=self.user)

    def _excess(self, as_of_date):
        payload = purchase_invoice_payment_map(
            self.company,
            [self.invoice],
            as_of_date=as_of_date,
        )
        return Decimal(str(payload[self.invoice.pk]["excess_amount"]))

    # «النهاردة» مثبتة داخل ٢٠٢٦: تاريخ العكس هو يوم التشغيل، وبلا تثبيت
    # يقع العكس في ٢٠٢٧ فلا يظهر في خريطة ٣١ ديسمبر ٢٠٢٦.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
    def test_refund_reversed_later_still_shows_in_the_earlier_map(self):
        self.invoice = self._posted_invoice()
        self._pay(self.invoice, "200")
        purchase_return = self._posted_return(self.invoice)
        refund = self._refund(purchase_return, "200")

        self.assertEqual(self._excess(BEFORE_REVERSAL), Decimal("0.00"), "الاسترداد مرحّل: لا فائض سداد")

        reverse_supplier_refund(refund, user=self.user)
        refund.refresh_from_db()
        self.assertEqual(refund.status, SupplierRefund.Status.REVERSED)

        self.assertEqual(
            self._excess(BEFORE_REVERSAL),
            Decimal("0.00"),
            "عكس الاسترداد لاحقًا لا يعيد فائضًا وهميًا إلى خريطة تاريخ يسبقه",
        )
        self.assertEqual(self._excess(AFTER_REVERSAL), Decimal("200.00"), "بعد العكس يعود الرصيد المدين للمورّد")
        # المستحق الحالي يطابق الدفتر بعد العكس (المرتجع مدين 200 بلا استرداد).
        self.assertEqual(supplier_outstanding(self.company, self.supplier), Decimal("-200.00"))

    def _ledger_2000(self, as_of_date):
        """رصيد 2000 في الدفتر حتى تاريخ (دائن − مدين = المستحق للمورّد)."""
        agg = JournalLine.objects.filter(
            account=get_account(self.company, "2000"),
            entry__status__in=EFFECTIVE_STATUSES,
            entry__entry_date__lte=as_of_date,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (agg["credit"] or Decimal("0")) - (agg["debit"] or Decimal("0"))

    # «النهاردة» مثبتة داخل ٢٠٢٦: تاريخ العكس هو يوم التشغيل، وبلا تثبيت
    # يقع العكس في ٢٠٢٧ فلا يظهر في خريطة ٣١ ديسمبر ٢٠٢٦.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
    def test_aging_before_the_reversal_matches_the_ledger_for_that_date(self):
        self.invoice = self._posted_invoice()
        self._pay(self.invoice, "200")
        purchase_return = self._posted_return(self.invoice)
        refund = self._refund(purchase_return, "200")

        # يناير/نوفمبر: الاسترداد قائم — 2000 صفر والمستحق صفر.
        self.assertEqual(self._ledger_2000(BEFORE_REVERSAL), Decimal("0.00"))
        before = ap_aging(self.company, BEFORE_REVERSAL)
        self.assertEqual(Decimal(str(before["net_total"])), Decimal("0.00"), "المستحق الصافي = الدفتر")
        self.assertEqual(Decimal(str(before["advances"])), Decimal("0.00"), "لا مقدمات/فائض وهمي")

        reverse_supplier_refund(refund, user=self.user)

        # بعد العكس: الدفتر مدين 200 (رصيد لنا عند المورّد) — والتقرير يتابعه.
        self.assertEqual(self._ledger_2000(AFTER_REVERSAL), Decimal("-200.00"))
        after = ap_aging(self.company, AFTER_REVERSAL)
        self.assertEqual(Decimal(str(after["net_total"])), Decimal("-200.00"))
        # وتقرير التاريخ السابق للعكس لا يتغيّر بعد العكس.
        again = ap_aging(self.company, BEFORE_REVERSAL)
        self.assertEqual(Decimal(str(again["net_total"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(again["net_total"])), self._ledger_2000(BEFORE_REVERSAL))
