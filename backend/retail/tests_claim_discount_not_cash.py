"""خصم المطالبة سداد غير نقدي: لا يُقرأ «مدفوعًا» في خريطة سداد الفواتير.

قبل الإصلاح: مبلغ الخصم كان يُضاف إلى نفس `stored` الذي يُبنى منه
`paid_amount`، ففاتورة اتسددت بمقاصة تظهر مدفوعة بالكامل وصفر نقد دخل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from partners.models import Supplier
from retail.models import SalesInvoice
from retail.services import sales_invoice_payment_map
from retail.tests import invoice_fixtures, submit_and_approve_invoice


class ClaimDiscountIsNotCashTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        invoice_fixtures(cls)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.approver.refresh_from_db()
        self.product.refresh_from_db()

    def _posted_invoice(self, quantity="10"):
        # كمية 10 × سعر 1000 = 10,000 (رصيد الصنف 10 قطع)
        resp = self.client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": str(datetime.date.today()),
                "lines": [{"product": self.product.pk, "quantity": quantity, "price": "1000"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        posted = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return SalesInvoice.objects.get(pk=invoice_id)

    def _discount_claim(self, invoice, amount="4000"):
        """تسوية مطالبة بطريقة DISCOUNT على الفاتورة (مدين ٢١٢٠ / دائن ١١٠٠)."""
        from accounting.services import get_account, post_journal
        from logistics.models import OwnerClaim, OwnerClaimSettlement

        owner = Supplier.objects.create(company=self.company, name="صاحب عربية")
        claim = OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=owner,
            amount=Decimal(amount),
            reason="عجز حمولة",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            destination=OwnerClaim.Destination.SHIPPER,
            claim_date=datetime.date.today(),
            status=OwnerClaim.Status.APPROVED,
            amount_applied=Decimal(amount),
        )
        journal = post_journal(
            company=self.company,
            entry_date=datetime.date.today(),
            description="تسوية مطالبة بخصم على فاتورة",
            lines=[
                {"account": get_account(self.company, "2120"), "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.user,
            branch=self.branch,
        )
        return OwnerClaimSettlement.objects.create(
            company=self.company,
            owner=owner,
            claim=claim,
            method=OwnerClaimSettlement.Method.DISCOUNT,
            amount=Decimal(amount),
            settlement_date=datetime.date.today(),
            sales_invoice=invoice,
            status=OwnerClaimSettlement.Status.POSTED,
            journal_entry=journal,
        )

    def test_discount_is_separate_from_paid_and_reduces_remaining(self):
        invoice = self._posted_invoice()
        self._discount_claim(invoice)
        row = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]
        self.assertEqual(row["discount_amount"], Decimal("4000.00"))
        self.assertEqual(row["paid_amount"], Decimal("0.00"))
        self.assertEqual(row["remaining_amount"], Decimal("6000.00"))
        self.assertNotEqual(row["payment_status"], "PAID")

    def test_discount_never_creates_excess(self):
        invoice = self._posted_invoice()
        self._discount_claim(invoice, amount="10000")
        row = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]
        self.assertEqual(row["excess_amount"], Decimal("0.00"))
        self.assertEqual(row["remaining_amount"], Decimal("0.00"))

    def test_discount_moves_no_cash(self):
        """الخصم لا يحرّك خزينة ولا ينشئ إيصالًا: صفر نقد دخل من الفاتورة.

        ملاحظة مقصودة: كشف حساب العميل (`partner_statement`) لا يعرض تسوية
        المطالبة أصلًا، فرصيده يفضل 10,000 بينما 1100 في الدفتر 6,000 —
        فرق بين الكشف والدليل، بند منفصل (يحتاج نوع حركة جديد في الكشف)
        وليس تسريب نقد.
        """
        from treasury.models import TreasuryTransaction

        invoice = self._posted_invoice()
        before = TreasuryTransaction.objects.count()
        self._discount_claim(invoice)
        self.assertEqual(TreasuryTransaction.objects.count(), before)
        row = sales_invoice_payment_map(self.company, [invoice])[invoice.pk]
        self.assertEqual(row["paid_amount"], Decimal("0.00"))

    def test_prefetched_path_reports_the_same_numbers(self):
        """مسار قائمة الفواتير (المحمّل مسبقًا) لازم يرجّع نفس أرقام الشاشة.

        بلا هذا التست يمرّ الإصلاح بينما `_payment_map_prefetch` لا يرجّع
        `discounts`، فالقائمة تعرض «غير مسددة 10,000» وصفحة الفاتورة 6,000.
        """
        from retail.services import _payment_map_prefetch

        invoice = self._posted_invoice()
        self._discount_claim(invoice)
        prefetched = _payment_map_prefetch(self.company, {self.customer.pk})
        self.assertIn("discounts", prefetched)
        row = sales_invoice_payment_map(self.company, [invoice], prefetched=prefetched)[invoice.pk]
        self.assertEqual(row["discount_amount"], Decimal("4000.00"))
        self.assertEqual(row["paid_amount"], Decimal("0.00"))
        self.assertEqual(row["remaining_amount"], Decimal("6000.00"))

    def test_invoice_serializer_sends_discount_amount(self):
        """القائمة (serializer) لازم ترجّع discount_amount، وإلا الشاشة بلا رقم."""
        from retail.serializers import SalesInvoiceSerializer

        invoice = self._posted_invoice()
        self._discount_claim(invoice)
        data = SalesInvoiceSerializer(invoice, context={"request": None}).data
        self.assertEqual(Decimal(data["discount_amount"]), Decimal("4000.00"))
        self.assertEqual(Decimal(data["paid_amount"]), Decimal("0.00"))
        self.assertEqual(Decimal(data["remaining_amount"]), Decimal("6000.00"))

    def test_statement_matches_the_ledger_after_a_discount(self):
        """كشف العميل ينزل بمقدار المقاصة ويطابق 1100 (10,000 − 4,000)."""
        from reports.services import partner_statement

        invoice = self._posted_invoice()
        self._discount_claim(invoice)
        statement = partner_statement(
            self.company, "customer", self.customer, invoice.invoice_date, invoice.invoice_date
        )
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("6000.00"))
        self.assertIn("مقاصة مطالبة", [line["doc_type"] for line in statement["lines"]])

    def test_statement_reopens_the_invoice_when_the_discount_is_reversed(self):
        """عكس المقاصة يرجّع الكشف إلى 10,000: القيد المعكوس يُلغي الحركة."""
        from accounting.services import reverse_journal
        from logistics.models import OwnerClaimSettlement
        from reports.services import partner_statement

        invoice = self._posted_invoice()
        settlement = self._discount_claim(invoice)
        reverse_journal(settlement.journal_entry, created_by=self.user, entry_date=settlement.settlement_date)
        settlement.status = OwnerClaimSettlement.Status.REVERSED
        settlement.save(update_fields=["status"])
        statement = partner_statement(
            self.company, "customer", self.customer, invoice.invoice_date, invoice.invoice_date
        )
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("10000.00"))

    def test_statement_opening_carries_the_discount_for_a_later_period(self):
        """فترة تبدأ بعد المقاصة: الافتتاحي والختامي 6,000 لا 10,000."""
        from reports.services import partner_statement

        invoice = self._posted_invoice()
        self._discount_claim(invoice)
        later = invoice.invoice_date + datetime.timedelta(days=5)
        statement = partner_statement(self.company, "customer", self.customer, later, later)
        self.assertEqual(Decimal(statement["opening_balance"]), Decimal("6000.00"))
        self.assertEqual(Decimal(statement["closing_balance"]), Decimal("6000.00"))
