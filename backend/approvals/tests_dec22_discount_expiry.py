"""سياسة الخصم: حد الاعتماد + طبقة المدير + حد السطر + صلاحية الاعتماد.

يغطي ما أُضيف في 22 ديسمبر 2026:
- الخصم داخل الحد يمرّ، وفوقه بلا اعتماد يُرفض برسالة عربية واضحة.
- اعتماد سارٍ يغطي، واعتماد انتهت صلاحيته لا يغطي (ويعود الرفض صريحًا).
- خصم السطر يُقاس على السطر نفسه لا على إجمالي المستند.
- خصم فوق حد المدير لا يعتمده إلا حامل approvals:approve_high.
"""

import datetime
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from approvals.models import DiscountApprovalPolicy, FinancialApprovalRequest
from approvals.services import (
    approval_validity_window,
    approve_approval_request,
    check_discount_policy,
    create_approval_request,
    discount_approval_exists,
    discount_approval_level,
    enforce_discount_cap,
    sales_invoice_discount,
    submit_approval_request,
)
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.tests import make_approver, make_company

DOC = FinancialApprovalRequest.DocType


class DiscountPolicyBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company, name="صنف", sku="EXP-1", sale_price=Decimal("100"), cost_method="FIFO"
        )
        # سطر ثانٍ بمنتج آخر: القيد يمنع تكرار الصنف في الفاتورة الواحدة.
        cls.product2 = Product.objects.create(
            company=cls.company, name="صنف ٢", sku="EXP-2", sale_price=Decimal("100"), cost_method="FIFO"
        )

    def policy(self, **kwargs):
        defaults = {
            "company": self.company,
            "sales_max_discount_pct": Decimal("10"),
            "sales_max_discount_amount": Decimal("1000"),
            "is_active": True,
        }
        defaults.update(kwargs)
        return DiscountApprovalPolicy.objects.create(**defaults)

    def invoice(
        self,
        *,
        quantity="10",
        price="100",
        line_discount="0",
        header="0",
        extra_line_discount=None,
        extra_quantity="10",
    ):
        """فاتورة مسودة بإجمالي محسوب؛ extra_line_discount لسطر ثانٍ كبير."""
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CASH,
            discount_total=Decimal(header),
            discount_total_fc=Decimal(header),
        )
        line_total = Decimal(quantity) * Decimal(price) - Decimal(line_discount)
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal(price),
            tax_rate=Decimal("0"),
            discount_amount=Decimal(line_discount),
            line_total=line_total,
        )
        subtotal = line_total
        if extra_line_discount is not None:
            SalesInvoiceLine.objects.create(
                invoice=invoice,
                product=self.product2,
                quantity=Decimal(extra_quantity),
                unit_price=Decimal("100"),
                tax_rate=Decimal("0"),
                discount_amount=Decimal(extra_line_discount),
                line_total=Decimal(extra_quantity) * Decimal("100") - Decimal(extra_line_discount),
            )
            subtotal += Decimal(extra_quantity) * Decimal("100") - Decimal(extra_line_discount)
        invoice.subtotal = subtotal
        invoice.subtotal_fc = subtotal
        invoice.total = subtotal - Decimal(header)
        invoice.save(update_fields=["subtotal", "subtotal_fc", "total"])
        return invoice

    def approved_request(self, invoice, *, pct, amount, valid_until=None):
        return FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=invoice.pk,
            document_number=invoice.number,
            requested_amount=invoice.total,
            discount_pct=Decimal(pct),
            discount_amount=Decimal(amount),
            reason="خصم عميل كبير",
            status=FinancialApprovalRequest.Status.APPROVED,
            requested_by=self.user,
            approved_by=self.approver,
            approved_at=timezone.now(),
            valid_until=valid_until,
        )


class DiscountCapTests(DiscountPolicyBase):
    def test_discount_within_cap_passes(self):
        self.policy()
        invoice = self.invoice(line_discount="100")  # 100 من 1000 = 10%
        pct, amount = sales_invoice_discount(invoice)
        self.assertEqual(pct, Decimal("10.00"))
        blocked, reason = check_discount_policy(self.company, DOC.SALES_INVOICE, pct, amount)
        self.assertFalse(blocked)
        self.assertIsNone(reason)
        enforce_discount_cap(invoice, DOC.SALES_INVOICE)  # لا يرفع

    def test_discount_above_cap_without_approval_is_rejected(self):
        self.policy()
        invoice = self.invoice(line_discount="200")  # 20%
        pct, amount = sales_invoice_discount(invoice)
        blocked, reason = check_discount_policy(self.company, DOC.SALES_INVOICE, pct, amount)
        self.assertTrue(blocked)
        self.assertIn("تتجاوز الحد المسموح", reason)
        with self.assertRaisesMessage(ValueError, "تتجاوز الحد المسموح"):
            enforce_discount_cap(invoice, DOC.SALES_INVOICE)

    def test_discount_above_cap_with_live_approval_passes(self):
        self.policy()
        invoice = self.invoice(line_discount="200")
        pct, amount = sales_invoice_discount(invoice)
        self.approved_request(invoice, pct=pct, amount=amount, valid_until=timezone.now() + timedelta(hours=2))
        enforce_discount_cap(invoice, DOC.SALES_INVOICE)  # لا يرفع

    def test_expired_approval_does_not_cover_the_discount(self):
        self.policy(approval_validity_mode=DiscountApprovalPolicy.ValidityMode.HOURS, approval_validity_hours=2)
        invoice = self.invoice(line_discount="200")
        pct, amount = sales_invoice_discount(invoice)
        self.approved_request(invoice, pct=pct, amount=amount, valid_until=timezone.now() - timedelta(minutes=1))
        self.assertFalse(discount_approval_exists(self.company, DOC.SALES_INVOICE, invoice.pk, pct, amount))
        with self.assertRaisesMessage(ValueError, "انتهت صلاحيته"):
            enforce_discount_cap(invoice, DOC.SALES_INVOICE)

    def test_line_discount_above_line_cap_needs_approval_even_when_document_is_within(self):
        """سطر بخصم ٩٠٪ وإجمالي المستند ٤.٥٪: النسبة العامة تخفي الخصم الكبير."""
        self.policy(line_max_discount_pct=Decimal("20"))
        invoice = self.invoice(
            quantity="1", price="100", line_discount="90", extra_line_discount="0", extra_quantity="100"
        )
        pct, amount = sales_invoice_discount(invoice)
        self.assertEqual(pct, Decimal("0.90"))  # 90 / 10,100 — داخل حد المستند
        blocked, reason = check_discount_policy(self.company, DOC.SALES_INVOICE, pct, amount, Decimal("90.00"))
        self.assertTrue(blocked)
        self.assertIn("حد خصم السطر", reason)
        with self.assertRaisesMessage(ValueError, "حد خصم السطر"):
            enforce_discount_cap(invoice, DOC.SALES_INVOICE)


class ManagerTierTests(DiscountPolicyBase):
    def test_levels_between_direct_cap_and_manager_cap(self):
        self.policy(sales_manager_discount_pct=Decimal("25"))
        self.assertEqual(discount_approval_level(self.company, DOC.SALES_INVOICE, Decimal("5"), Decimal("0")), "WITHIN")
        self.assertEqual(
            discount_approval_level(self.company, DOC.SALES_INVOICE, Decimal("20"), Decimal("0")), "APPROVER"
        )
        self.assertEqual(
            discount_approval_level(self.company, DOC.SALES_INVOICE, Decimal("30"), Decimal("0")), "MANAGER"
        )

    def test_manager_tier_rejects_approver_without_approve_high(self):
        self.policy(sales_manager_discount_pct=Decimal("25"))
        invoice = self.invoice(line_discount="300")  # 30%
        request = create_approval_request(
            self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=invoice.pk,
            user=self.user,
            reason="خصم ٣٠٪ لعميل كبير",
        )
        submit_approval_request(request, user=self.user)
        with self.assertRaisesMessage(PermissionDenied, "اعتماد فوق حد المدير"):
            approve_approval_request(request, user=self.approver)

    def test_manager_tier_accepts_approver_with_approve_high(self):
        self.policy(sales_manager_discount_pct=Decimal("25"))
        invoice = self.invoice(line_discount="300")
        request = create_approval_request(
            self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=invoice.pk,
            user=self.approver,
            reason="خصم ٣٠٪ لعميل كبير",
        )
        submit_approval_request(request, user=self.approver)
        approved = approve_approval_request(request, user=self.user)  # admin يملك approve_high
        self.assertEqual(approved.status, FinancialApprovalRequest.Status.APPROVED)


class ApprovalValidityTests(DiscountPolicyBase):
    def test_hours_mode_sets_window_from_policy(self):
        policy = self.policy(
            approval_validity_mode=DiscountApprovalPolicy.ValidityMode.HOURS, approval_validity_hours=3
        )
        now = timezone.now()
        self.assertEqual(approval_validity_window(policy, now), now + timedelta(hours=3))

    def test_same_day_mode_ends_at_next_midnight(self):
        policy = self.policy(approval_validity_mode=DiscountApprovalPolicy.ValidityMode.SAME_DAY)
        now = timezone.localtime(timezone.now()).replace(hour=10, minute=0, second=0, microsecond=0)
        window = approval_validity_window(policy, now)
        self.assertEqual(window.hour, 0)
        self.assertEqual(window.date(), (now + timedelta(days=1)).date())

    def test_none_mode_never_expires(self):
        policy = self.policy()
        self.assertIsNone(approval_validity_window(policy))

    def test_approve_sets_valid_until_and_expiry_removes_coverage(self):
        self.policy(approval_validity_mode=DiscountApprovalPolicy.ValidityMode.HOURS, approval_validity_hours=1)
        invoice = self.invoice(line_discount="200")
        request = create_approval_request(
            self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=invoice.pk,
            user=self.user,
            reason="خصم ٢٠٪",
        )
        submit_approval_request(request, user=self.user)
        approved = approve_approval_request(request, user=self.approver)
        self.assertIsNotNone(approved.valid_until)
        pct, amount = sales_invoice_discount(invoice)
        self.assertTrue(discount_approval_exists(self.company, DOC.SALES_INVOICE, invoice.pk, pct, amount))
        later = timezone.now() + timedelta(hours=2)
        self.assertFalse(discount_approval_exists(self.company, DOC.SALES_INVOICE, invoice.pk, pct, amount, at=later))
