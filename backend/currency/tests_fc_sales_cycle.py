"""دورة مبيعات أجنبية كاملة: فاتورة دولار → إعادة تقييم → تحصيل جزئي
→ فرق محقق → إعادة تقييم المتبقي → تحصيل كامل — مع مطابقة كشف العميل
مع 1100 بعد كل عملية."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account
from core.models import User
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_open_invoices
from partners.services import create_customer_with_opening
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, seed_default_roles
from reports.services import partner_statement
from retail.costing import receive_stock
from retail.models import Product
from treasury.models import TreasuryAccount

from .tests import make_company


def past_today(days=30):
    """تاريخ مرجعي في الماضي بدل اليوم.

    حارس التاريخ المستقبلي يرفض أي مستند بتاريخ بعد اليوم، وهذه الوحدة تبني
    سيناريوها من اليوم + أيام (تحصيل بعد يومين، دفع بعد ثلاثة)، فتقع في
    المستقبل. الإزاحة ثابتة فتحفظ المسافات بين التواريخ كما هي."""
    return datetime.date.today() - datetime.timedelta(days=days)


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((r.debit - r.credit for r in rows), Decimal("0"))


class FcSalesFullCycleTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.usd = get_or_create_currency("USD")
        self.day0 = past_today()
        self.customer = create_customer_with_opening(company=self.company, name="عميل دولار", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
        )
        receive_stock(
            company=self.company, branch=self.branch, product=self.product, quantity=10, unit_cost=Decimal("50")
        )
        roles = seed_default_roles(self.company)
        self.approver = User.objects.create_user(
            username="approver",
            password="<redacted>",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.approver, roles["accountant"], self.company, self.branch)
        # دور المحاسب الافتراضي لم يعد يمنح currency:manage (تقليم 0013) — تُمنح
        # لدور المعتمِد هنا مرة واحدة لإعداد الملف، لا في كل اختبار.
        RolePermission.objects.get_or_create(
            role=roles["accountant"],
            permission=Permission.objects.get(module__code="currency", action="manage"),
        )
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.day0, rate=Decimal("40"))

    def _rate(self, day, rate):
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=day, rate=Decimal(rate))

    def _statement_balance(self, date_to):
        result = partner_statement(self.company, "customer", self.customer, self.day0, date_to)
        return Decimal(str(result["closing_balance"]))

    def _assert_match(self, date_to):
        self.assertEqual(self._statement_balance(date_to), gl(self.company, "1100"))

    def _post_usd_invoice(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": str(self.day0),
            "currency": self.usd.pk,
            "lines": [{"product": self.product.pk, "quantity": "1", "price": "100"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        self.assertEqual(resp.data["total"], "4000.00")
        self.assertEqual(resp.data["total_fc"], "100.00")
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return invoice_id

    def _receipt(self, invoice_id, amount_base, amount_fc, day):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "treasury_account": self.cash.pk,
            "receipt_date": str(day),
            "amount": amount_base,
            "allocations_input": [{"invoice": invoice_id, "amount": amount_base, "amount_fc": amount_fc}],
        }
        resp = self.client.post("/api/retail/customer-receipts/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_usd_invoice_revalue_partial_collect_revalue_collect(self):
        invoice_id = self._post_usd_invoice()
        # فاتورة 100$ @40 = 4000.
        self.assertEqual(gl(self.company, "1100"), Decimal("4000"))
        self._assert_match(self.day0)
        # إعادة تقييم @42: الذمة 4200، وربح فرق 200 على 4710.
        day1 = self.day0 + datetime.timedelta(days=1)
        self._rate(day1, "42")
        revalue_open_invoices(self.company, self.usd, day1, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("4200"))
        self.assertEqual(gl(self.company, "4720"), Decimal("-200"))
        self._assert_match(day1)
        # تحصيل جزئي 50$ @43 = نقد 2150؛ القيمة الدفترية المسددة
        # 50×42 = 2100، وفرق محقق 50 ربحًا.
        day2 = self.day0 + datetime.timedelta(days=2)
        self._rate(day2, "43")
        self._receipt(invoice_id, "2150", "50", day2)
        self.assertEqual(gl(self.company, "1100"), Decimal("2100"))
        # محقق: 50 من التحصيل + 100 نصيب الجزء المسدد من إعادة التقييم
        # (يُنقل من 4720 عند السداد). المتبقي غير المحقق 100 في 4720.
        self.assertEqual(gl(self.company, "4710"), Decimal("-150"))
        self.assertEqual(gl(self.company, "4720"), Decimal("-100"))
        self._assert_match(day2)
        # إعادة تقييم المتبقي @44: 50$ × 44 = 2200، وربح فرق 100.
        day3 = self.day0 + datetime.timedelta(days=3)
        self._rate(day3, "44")
        revalue_open_invoices(self.company, self.usd, day3, user=self.user)
        self.assertEqual(gl(self.company, "1100"), Decimal("2200"))
        # إعادة تقييم المتبقي غير محققة: 4720 يصبح 200، والمحقق 150 كما هو.
        self.assertEqual(gl(self.company, "4710"), Decimal("-150"))
        self.assertEqual(gl(self.company, "4720"), Decimal("-200"))
        self._assert_match(day3)
        # تحصيل الرصيد كاملًا 50$ @45 = نقد 2250؛ القيمة الدفترية
        # 2200، وفرق محقق 50 ربحًا. الذمة صفر والكشف صفر.
        day4 = self.day0 + datetime.timedelta(days=4)
        self._rate(day4, "45")
        self._receipt(invoice_id, "2250", "50", day4)
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl(self.company, "4710"), Decimal("-400"))
        # لا يبقى غير محقق بعد إغلاق الفاتورة.
        self.assertEqual(gl(self.company, "4720"), Decimal("0"))
        self._assert_match(day4)
