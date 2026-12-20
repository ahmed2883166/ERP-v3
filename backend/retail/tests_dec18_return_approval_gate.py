"""M-035 (نصف المرتجعات): مرتجع البيع داخل بوابة الاعتماد المالي.

قبل الإصلاح كان المرتجع خارج البوابة كليًا: `FinancialApprovalRequest.DocType`
لا يحوي نوعًا للمرتجع و`resolve_document` بلا فرع له، فلا يمكن أصلًا إنشاء
طلب اعتماد على مرتجع — فمرتجع برد نقدي 100,000 كان يمرّ بلا أي اعتماد.

الإصلاح: نوع `SALES_RETURN` + resolver + بوابة داخل `post_sales_return`،
وحدوده من سياسة خصم فاتورة البيع نفسها (المرتجع عكس البيع، بلا إعداد جديد):
المبلغ المحكوم هو الأكبر بين خصم المرتجع والرد النقدي المحسوب عند الترحيل،
والاعتماد لازم من غير منشئ المرتجع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from approvals.models import DiscountApprovalPolicy, FinancialApprovalRequest
from core.models import User
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine, SalesReturn, SalesReturnLine
from retail.services import post_sales_invoice, post_sales_return
from retail.tests import make_company
from treasury.models import TreasuryAccount
from accounting.services import get_account


class SalesReturnApprovalGateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل مرتجع", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="صندوق المرتجعات",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف مرتجع",
            sku="RET-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="FIFO",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("40"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="ret-1",
        )
        # مستخدم ثانٍ يعتمد بدل المنشئ.
        roles = seed_default_roles(cls.company)
        cls.approver = User.objects.create_user(
            username="return-approver",
            password="pass12345",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.approver, roles["accountant"], cls.company, cls.branch)

    def setUp(self):
        DiscountApprovalPolicy.objects.create(
            company=self.company,
            sales_max_discount_amount=Decimal("500"),
            is_active=True,
        )

    def _invoice(self, qty="10", payment_method=SalesInvoice.PaymentMethod.CASH):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=payment_method,
            treasury_account=self.cash if payment_method == SalesInvoice.PaymentMethod.CASH else None,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        return post_sales_invoice(invoice, created_by=self.user)

    def _return(self, invoice, qty, *, refund_cash=True, discount=Decimal("0")):
        ret = SalesReturn.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            sales_invoice=invoice,
            return_date=datetime.date.today(),
            treasury_account=self.cash if refund_cash else None,
            created_by=self.user,
        )
        SalesReturnLine.objects.create(
            sales_return=ret,
            product=self.product,
            invoice_line=invoice.lines.first(),
            quantity=Decimal(qty),
            unit_price=Decimal("100"),
            discount_amount=discount,
            tax_rate=Decimal("0"),
        )
        return ret

    def _approval(self, ret, *, requested_amount, approved_by, status=None, discount_amount=None, discount_pct=None):
        return FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=FinancialApprovalRequest.DocType.SALES_RETURN,
            document_id=ret.pk,
            document_number=ret.display_number,
            requested_amount=Decimal(requested_amount),
            discount_pct=None if discount_pct is None else Decimal(discount_pct),
            discount_amount=None if discount_amount is None else Decimal(discount_amount),
            reason="تجاوز حد الرد النقدي",
            status=status or FinancialApprovalRequest.Status.APPROVED,
            requested_by=self.approver,
            approved_by=approved_by,
        )

    # ── الرد النقدي ────────────────────────────────────────────────
    def test_cash_refund_above_policy_cap_is_blocked(self):
        """مرتجع برد نقدي 1,000 وحد الشركة 500: يتحظر بلا اعتماد."""
        invoice = self._invoice(qty="10")
        ret = self._return(invoice, "10")

        with self.assertRaises(ValueError) as ctx:
            post_sales_return(ret, created_by=self.user)

        self.assertIn("اعتماد", str(ctx.exception))
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.DRAFT)

    def test_cash_refund_below_policy_cap_passes(self):
        invoice = self._invoice(qty="10")
        ret = self._return(invoice, "2")

        post_sales_return(ret, created_by=self.user)

        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)
        self.assertEqual(ret.refund_cash_amount, Decimal("200"))

    def test_cash_refund_above_cap_passes_with_independent_approval(self):
        invoice = self._invoice(qty="10")
        ret = self._return(invoice, "10")
        self._approval(ret, requested_amount="1000", approved_by=self.approver, discount_amount="1000")

        post_sales_return(ret, created_by=self.user)

        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)

    def test_creator_own_approval_does_not_cover(self):
        """اعتماد المنشئ لنفسه — ولو أنشأ الطلب غيره — لا يُحتسب تغطية."""
        invoice = self._invoice(qty="10")
        ret = self._return(invoice, "10")
        self._approval(ret, requested_amount="1000", approved_by=self.user)

        with self.assertRaises(ValueError) as ctx:
            post_sales_return(ret, created_by=self.user)

        self.assertIn("اعتماد", str(ctx.exception))

    # ── الخصم ─────────────────────────────────────────────────────
    def test_discount_above_cap_is_blocked_without_approval(self):
        """مرتجع بخصم 600 على 1,000 فوق حد 500: يتحظر ولو مفيش رد نقدي."""
        invoice = self._invoice(qty="10")
        ret = self._return(invoice, "10", refund_cash=False, discount=Decimal("600"))

        with self.assertRaises(ValueError) as ctx:
            post_sales_return(ret, created_by=self.user)

        self.assertIn("خصم", str(ctx.exception))
        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.DRAFT)

    def test_approval_covering_discount_allows_posting(self):
        invoice = self._invoice(qty="10")
        ret = self._return(invoice, "10", refund_cash=False, discount=Decimal("600"))
        self._approval(
            ret, requested_amount="1000", approved_by=self.approver, discount_amount="600", discount_pct="60"
        )

        post_sales_return(ret, created_by=self.user)

        ret.refresh_from_db()
        self.assertEqual(ret.status, SalesReturn.Status.POSTED)

    # ── البوابة نفسها ─────────────────────────────────────────────
    def test_open_request_blocks_posting_even_below_cap(self):
        """طلب مفتوح على المستند يحظر التنفيذ — نفس قاعدة بقية الأنواع."""
        invoice = self._invoice(qty="10")
        ret = self._return(invoice, "2")
        self._approval(
            ret,
            requested_amount="200",
            approved_by=None,
            status=FinancialApprovalRequest.Status.PENDING,
        )

        with self.assertRaises(ValueError) as ctx:
            post_sales_return(ret, created_by=self.user)

        self.assertIn("اعتماد", str(ctx.exception))
