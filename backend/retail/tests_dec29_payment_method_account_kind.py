"""دفعة البيع: طريقة الدفع تطابق نوع حساب الخزينة، والوردية تصنّف بالحساب.

العيب (مراجعة أحمد): فاتورة مختلطة بـ١٠٠٠ — سطر «بنك» ٣٠٠ مربوط بحساب خزينة
**نقدي**، وسطر «نقدي» ٧٠٠. النظام كان يقبلها: حساب الدرج يزيد ١٠٠٠، وتقرير
الوردية يحتسب ٧٠٠ فقط (لأنه كان يصنّف بطريقة الدفع) → فرق ٣٠٠ عند الإغلاق.

الحل من الجهتين:
١) التحقق عند الإدخال: «نقدي» لا يقبل إلا حسابًا نقديًا، و«بنك» لا يقبل إلا
   حساب بنك — برسالة تسمّي الطريقة والحساب.
٢) التصنيف في إغلاق الوردية بحساب الخزينة نفسه لا بطريقة الدفع، فما دخل
   الدرج هو ما زاد رصيد حسابه.
"""

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_or_create_account, seed_default_chart
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import PosSession, Product, SalesInvoice, SalesPayment
from retail.services import close_pos_session, post_sales_invoice
from treasury.models import TreasuryAccount

User = get_user_model()


class PaymentMethodAccountKindTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        activate_activity(cls.company, "retail")
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.user = User.objects.create_user(
            username="cashier", password="pass1234", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.user, roles["admin"], cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل وردية", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="درج",
            kind=TreasuryAccount.Kind.CASH,
            account=get_or_create_account(cls.company, "1000"),
            current_balance=Decimal("1000"),
            branch=cls.branch,
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_or_create_account(cls.company, "1020"),
            current_balance=Decimal("0"),
            branch=cls.branch,
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف وردية",
            sku="PAYMETHOD-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="paymethod",
        )
        cls.today = datetime.date.today()

    def _invoice(self, number, status=SalesInvoice.Status.DRAFT, method=SalesInvoice.PaymentMethod.MIXED):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today,
            payment_method=method,
            status=status,
        )
        invoice.lines.create(
            product=self.product, quantity=Decimal("10"), unit_price=Decimal("100"), tax_rate=Decimal("0")
        )
        return invoice

    def test_bank_payment_on_a_cash_account_is_rejected(self):
        invoice = self._invoice("SI-KIND-1")
        with self.assertRaises(ValueError) as caught:
            SalesPayment.objects.create(
                invoice=invoice,
                treasury_account=self.cash,
                method=SalesPayment.Method.BANK,
                amount=Decimal("300"),
                payment_date=self.today,
            )
        message = str(caught.exception)
        self.assertIn("تحويل بنكي", message)
        self.assertIn("نقدية", message)
        self.assertEqual(SalesPayment.objects.filter(invoice=invoice).count(), 0)

    def test_cash_payment_on_a_bank_account_is_rejected(self):
        invoice = self._invoice("SI-KIND-2")
        with self.assertRaises(ValueError):
            SalesPayment.objects.create(
                invoice=invoice,
                treasury_account=self.bank,
                method=SalesPayment.Method.CASH,
                amount=Decimal("300"),
                payment_date=self.today,
            )

    def test_matching_pairs_are_accepted(self):
        invoice = self._invoice("SI-KIND-3")
        SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.cash,
            method=SalesPayment.Method.CASH,
            amount=Decimal("700"),
            payment_date=self.today,
        )
        SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.bank,
            method=SalesPayment.Method.BANK,
            amount=Decimal("300"),
            payment_date=self.today,
        )
        self.assertEqual(SalesPayment.objects.filter(invoice=invoice).count(), 2)

    def test_api_rejects_a_mismatched_payment_under_the_payments_key(self):
        """الواجهة تقرأ الخطأ تحت سطر الدفع: لازم يرجع ٤٠٠ على مفتاح `payments`."""
        client = APIClient()
        client.force_authenticate(user=self.user)
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "MIXED",
            "invoice_date": str(self.today),
            "lines": [{"product": self.product.pk, "quantity": "10", "price": "100"}],
            "payments": [
                {"treasury_account": self.cash.pk, "method": "BANK", "amount": "300", "payment_date": str(self.today)},
                {"treasury_account": self.cash.pk, "method": "CASH", "amount": "700", "payment_date": str(self.today)},
            ],
        }
        response = client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        payload = response.data
        self.assertIn("payments", payload, payload)
        message = str(payload["payments"])
        self.assertIn("تحويل بنكي", message)
        self.assertEqual(SalesInvoice.objects.filter(number__startswith="SI").exclude(pk=None).count(), 0)

    def test_session_expected_cash_matches_the_drawer_movement(self):
        """فاتورة مختلطة صحيحة: ٧٠٠ نقدي على الدرج + ٣٠٠ بنك على البنك."""
        session = PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal("1000"),
        )
        invoice = self._invoice("SI-KIND-4")
        SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.cash,
            method=SalesPayment.Method.CASH,
            amount=Decimal("700"),
            payment_date=self.today,
        )
        SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.bank,
            method=SalesPayment.Method.BANK,
            amount=Decimal("300"),
            payment_date=self.today,
        )
        post_sales_invoice(invoice, created_by=self.user)

        close_pos_session(session, counted_cash=Decimal("1700"), closed_by=self.user)
        session.refresh_from_db()

        # المتوقع = افتتاحي ١٠٠٠ + ٧٠٠ نقدي؛ والبنك ٣٠٠ لا يدخل الدرج.
        self.assertEqual(Decimal(session.expected_cash), Decimal("1700.00"))
        self.assertEqual(Decimal(session.cash_difference), Decimal("0.00"))
        self.cash.refresh_from_db()
        self.assertEqual(
            Decimal(self.cash.current_balance),
            Decimal("1700.00"),
            "رصيد الدرج لا يطابق نقدية الوردية المتوقعة",
        )

    def test_session_counts_any_payment_that_lands_on_the_drawer_account(self):
        """بيانات قديمة كُتبت طريقتها خطأً: التصنيف بالحساب يمنع الفرق الوهمي."""
        session = PosSession.objects.create(
            company=self.company,
            branch=self.branch,
            treasury_account=self.cash,
            opening_balance=Decimal("1000"),
        )
        invoice = self._invoice("SI-KIND-5")
        SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.cash,
            method=SalesPayment.Method.CASH,
            amount=Decimal("700"),
            payment_date=self.today,
        )
        legacy = SalesPayment.objects.create(
            invoice=invoice,
            treasury_account=self.bank,
            method=SalesPayment.Method.BANK,
            amount=Decimal("300"),
            payment_date=self.today,
        )
        post_sales_invoice(invoice, created_by=self.user)
        # محاكاة سطر قديم كُتب «بنك» على حساب الدرج (قبل التحقق الجديد).
        SalesPayment.objects.filter(pk=legacy.pk).update(treasury_account=self.cash, method=SalesPayment.Method.BANK)

        close_pos_session(session, counted_cash=Decimal("2000"), closed_by=self.user)
        session.refresh_from_db()
        self.assertEqual(
            Decimal(session.expected_cash),
            Decimal("2000.00"),
            "دفعة دخلت حساب الدرج لم تُحتسب في نقدية الوردية",
        )
        self.assertEqual(Decimal(session.cash_difference), Decimal("0.00"))
