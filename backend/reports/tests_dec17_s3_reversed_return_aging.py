"""بند ٣/٣ من تقرير ١٧ ديسمبر — أعمار عملاء مرتجع معكوس.

فاتورة آجلة 10,000 (يناير) + مرتجع آجل بلا فاتورة مربوطة 4,000 (فبراير)
ثم عكس المرتجع في مارس: ذمم فبراير يجب أن تساوي 1100 في الأستاذ (6,000)
لا 10,000 — المرتجع كان فعّالًا قبل تاريخ عكسه. الانفصال 4,000 في
الاتجاهين: أعمار قبل العكس أعلى من الدفتر بـ4,000، وما بعد العكس مطابق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart, trial_balance
from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesReturn, Stock
from retail.tests import make_approver, submit_and_approve_invoice
from treasury.models import TreasuryAccount

from .services import ar_aging

INVOICE_DAY = datetime.date(2026, 1, 5)
RETURN_DAY = datetime.date(2026, 2, 10)
BEFORE_REVERSAL = datetime.date(2026, 2, 28)
AFTER_REVERSAL = datetime.date(2026, 12, 31)


def _gl(company, code, as_of):
    rows = trial_balance(company, date_to=as_of)["rows"]
    for row in rows:
        if row["code"] == code:
            return Decimal(str(row["debit"] or 0)) - Decimal(str(row["credit"] or 0))
    return Decimal("0")


class ReversedUnlinkedReturnAgingTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin-aging-s3",
            password="x",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.approver = make_approver(self.company, self.branch)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أعمار",
            sku="SKU-AGING-S3",
            purchase_price=Decimal("100"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
            cost_method="FIFO",
        )
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("1000"))
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _posted_invoice(self):
        customer = create_customer_with_opening(company=self.company, name="عميل مرتجع معكوس", opening_balance=0)
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": INVOICE_DAY.isoformat(),
                "lines": [{"product": self.product.pk, "quantity": "100", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return customer

    def _unlinked_return(self, customer):
        resp = self.client.post(
            "/api/retail/returns/",
            {
                "branch": self.branch.pk,
                "customer": customer.pk,
                "return_date": RETURN_DAY.isoformat(),
                "lines": [{"product": self.product.pk, "quantity": "40", "unit_price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        sales_return = SalesReturn.objects.get(pk=resp.data["id"])
        # سياسة #560: المرتجع بلا تكلفة أصلية على سطر الفاتورة يحتاج تكلفة
        # مدخلة — التكلفة الحالية لا تُستخدم بديلًا في أي مسار مرتجع. الحقل
        # للقراءة فقط في الـAPI، فتُضبط على السطر مباشرة في التجهيز.
        sales_return.lines.update(unit_cost=Decimal("100"))
        return sales_return

    # «النهاردة» مثبتة ٢٠٢٦-١٢-٢٠: تاريخ العكس هو يوم التشغيل، وبلا تثبيت يقع
    # في ٢٠٢٧ فلا يظهر أثره في تقرير ٣١ ديسمبر ٢٠٢٦.
    @override_settings(TEST_TODAY=datetime.date(2026, 12, 20))
    def test_reversed_unlinked_return_agrees_with_the_ledger_before_and_after(self):
        customer = self._posted_invoice()
        sales_return = self._unlinked_return(customer)

        resp = self.client.post(f"/api/retail/returns/{sales_return.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(_gl(self.company, "1100", BEFORE_REVERSAL), Decimal("6000.00"))

        # قبل العكس: المرتجع فعّال، والأعمار تطابق الأستاذ.
        self.assertEqual(Decimal(ar_aging(self.company, BEFORE_REVERSAL)["total"]), Decimal("6000.00"))

        resp = self.client.post(f"/api/retail/returns/{sales_return.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        sales_return.refresh_from_db()
        self.assertEqual(sales_return.status, SalesReturn.Status.REVERSED)
        self.assertEqual(_gl(self.company, "1100", BEFORE_REVERSAL), Decimal("6000.00"))

        # بعد العكس: الذمة عادت 10,000، والأعمار تطابق الأستاذ في الاتجاهين.
        self.assertEqual(Decimal(ar_aging(self.company, AFTER_REVERSAL)["total"]), Decimal("10000.00"))
        self.assertEqual(_gl(self.company, "1100", AFTER_REVERSAL), Decimal("10000.00"))

        # الفرق التاريخي 4,000 هو مبلغ المرتجع نفسه — لا أكثر ولا أقل.
        self.assertEqual(
            Decimal(ar_aging(self.company, BEFORE_REVERSAL)["total"]) - _gl(self.company, "1100", BEFORE_REVERSAL),
            Decimal("0.00"),
        )
