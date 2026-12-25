"""شيك واحد يوزَّع على أكتر من فاتورة — الدليل على اكتمال التوزيع (Dec 22, 2026).

الشاشة تعرض «توزيع الشيك على فواتير (اختياري)»، والموديل فيه جدول
`ChequeAllocation` (شيك ← فاتورة ← مبلغ). هذا الملف يثبت بالحساب:

١) شيك ١٠٠٠ موزَّع ٤٠٠/٣٠٠/٣٠٠ على ثلاث فواتير مرحّلة:
   - التسجيل لا يرحّل أي قيد (خطة فقط).
   - التحصيل ينفّذ الخطة: كل فاتورة متبقيها صفر، والأعمار (AR) تبقى صفرًا.
   - القيد واحد: مدين البنك ١٠٠٠ / دائن ذمم العميل ١١٠٠ ١٠٠٠.
٢) مجموع توزيع أكبر من مبلغ الشيك (١٠٠١ على شيك ١٠٠٠) مرفوض.
٣) توزيع أكبر من متبقي فاتورة بعينها مرفوض عند التحصيل (بعد أن كان الشيك
   قد سُجّل بخطة، لأن المتبقي قد يتغير بين التسجيل والتحصيل).
٤) نفس المسار للشيك الصادر على فواتير الشراء (AP يصفر).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from cheques.models import Cheque, ChequeAllocation
from cheques.services import clear_cheque, create_cheque
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PaymentAllocation, PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from reports.services import ap_aging, ar_aging
from retail.costing import receive_stock
from retail.models import Product, ReceiptAllocation, SalesInvoice, SalesInvoiceLine
from retail.services import invoice_remaining_for_allocation, post_sales_invoice
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequeMultiInvoiceDistributionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل توزيع متعدد", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد توزيع متعدد", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف توزيع متعدد",
            sku="DIST-MULTI-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("50"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="dist-multi",
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك التوزيع المتعدد",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )

    # -- أدوات -----------------------------------------------------------------

    def _sales_invoice(self, number, amount, days_ago):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=days_ago),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _purchase_invoice(self, number, amount, days_ago):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=days_ago),
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal(amount),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(invoice, user=self.user)
        invoice.refresh_from_db()
        return invoice

    def _cheque(self, number, amount, *, kind=Cheque.Kind.RECEIVED, allocations=None):
        return create_cheque(
            company=self.company,
            kind=kind,
            cheque_number=number,
            bank_name="بنك التوزيع المتعدد",
            amount=Decimal(amount),
            issue_date=self.today - datetime.timedelta(days=2),
            due_date=self.today - datetime.timedelta(days=1),
            customer=self.customer if kind == Cheque.Kind.RECEIVED else None,
            supplier=self.supplier if kind == Cheque.Kind.ISSUED else None,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=allocations,
        )

    def _lines_by_account(self, entry):
        """{كود الحساب: (مدين, دائن)} لقيد واحد."""
        totals = {}
        for line in entry.lines.select_related("account"):
            debit, credit = totals.get(line.account.code, (Decimal("0"), Decimal("0")))
            totals[line.account.code] = (debit + line.debit, credit + line.credit)
        return totals

    # -- ١) شيك ١٠٠٠ على ٤٠٠/٣٠٠/٣٠٠: الأعمار تصفر ---------------------------

    def test_cheque_1000_over_three_invoices_zeroes_ar_aging(self):
        first = self._sales_invoice("DIST-400", "400", days_ago=90)
        second = self._sales_invoice("DIST-300A", "300", days_ago=45)
        third = self._sales_invoice("DIST-300B", "300", days_ago=10)
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["total"]), Decimal("1000.00"))

        cheque = self._cheque(
            "MULTI-AR-1",
            "1000",
            allocations=[
                {"invoice": first.pk, "amount": "400"},
                {"invoice": second.pk, "amount": "300"},
                {"invoice": third.pk, "amount": "300"},
            ],
        )
        # التسجيل خطة فقط: لا قيد ولا حالة محصّلة.
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.journal_entry_id)
        self.assertEqual(
            [(row.invoice_id, row.amount) for row in ChequeAllocation.objects.filter(cheque=cheque).order_by("id")],
            [(first.pk, Decimal("400.00")), (second.pk, Decimal("300.00")), (third.pk, Decimal("300.00"))],
        )
        # قبل التحصيل الأعمار كما هي.
        self.assertEqual(Decimal(ar_aging(self.company, self.today)["total"]), Decimal("1000.00"))

        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()

        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        # كل فاتورة اتخصم منها المبلغ الموزَّع عليها بالضبط.
        for invoice, expected in ((first, "0"), (second, "0"), (third, "0")):
            self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal(expected))
        receipt_allocations = list(
            ReceiptAllocation.objects.filter(receipt__pk=cheque.clearance_receipt_id).order_by("invoice_id")
        )
        self.assertEqual(
            sorted((row.invoice_id, row.amount) for row in receipt_allocations),
            sorted(
                [
                    (first.pk, Decimal("400.00")),
                    (second.pk, Decimal("300.00")),
                    (third.pk, Decimal("300.00")),
                ]
            ),
        )
        # الأعمار تصفر بالكامل — لا يبقى شيء على العميل من هذه الفواتير.
        aging = ar_aging(self.company, self.today)
        self.assertEqual(Decimal(aging["total"]), Decimal("0.00"))
        for bucket in ("current", "1_30", "31_60", "61_90", "over_90"):
            self.assertEqual(Decimal(aging["buckets"][bucket]), Decimal("0.00"), bucket)
        self.assertEqual(Decimal(aging["overdue"]), Decimal("0.00"))
        # القيد واحد على مستوى ذمم العميل: مدين البنك ١٠١٠ / دائن ١١٠٠ بمبلغ الشيك.
        lines = self._lines_by_account(cheque.journal_entry)
        self.assertEqual(lines["1010"], (Decimal("1000.00"), Decimal("0.00")))
        self.assertEqual(lines["1100"], (Decimal("0.00"), Decimal("1000.00")))
        self.assertEqual(sum(debit for debit, _ in lines.values()), Decimal("1000.00"))
        self.assertEqual(sum(credit for _, credit in lines.values()), Decimal("1000.00"))

    # -- ٢) مجموع أكبر من مبلغ الشيك مرفوض ------------------------------------

    def test_plan_total_above_cheque_amount_is_rejected(self):
        first = self._sales_invoice("OVER-400", "400", days_ago=30)
        second = self._sales_invoice("OVER-300", "300", days_ago=20)
        third = self._sales_invoice("OVER-301", "301", days_ago=10)
        with self.assertRaisesMessage(ValueError, "أكبر من مبلغ الشيك"):
            self._cheque(
                "MULTI-OVER",
                "1000",
                allocations=[
                    {"invoice": first.pk, "amount": "400"},
                    {"invoice": second.pk, "amount": "300"},
                    {"invoice": third.pk, "amount": "301"},
                ],
            )
        # لا شيك ولا صفوف خطة بقيت بعد الرفض (المعاملة واحدة).
        self.assertFalse(Cheque.objects.filter(cheque_number="MULTI-OVER").exists())

    # -- ٣) توزيع أكبر من متبقي فاتورة مرفوض عند التحصيل ----------------------

    def test_allocation_above_single_invoice_remaining_is_rejected_at_clearance(self):
        small = self._sales_invoice("SMALL-300", "300", days_ago=30)
        other = self._sales_invoice("BIG-700", "700", days_ago=10)
        # المجموع ١٠٠٠ = مبلغ الشيك، لكن ٤٠٠ على فاتورة متبقيها ٣٠٠ فقط.
        cheque = self._cheque(
            "MULTI-SMALL",
            "1000",
            allocations=[
                {"invoice": small.pk, "amount": "400"},
                {"invoice": other.pk, "amount": "600"},
            ],
        )
        with self.assertRaisesMessage(ValueError, "يتجاوز متبقيها"):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.clearance_receipt_id)
        # لم تُمس أي فاتورة: الفشل قبل أي قيد أو تخصيص.
        self.assertEqual(invoice_remaining_for_allocation(self.company, small), Decimal("300.00"))
        self.assertEqual(invoice_remaining_for_allocation(self.company, other), Decimal("700.00"))

    # -- ٤) الشيك الصادر على فواتير الشراء ------------------------------------

    def test_issued_cheque_1000_over_three_purchase_invoices_zeroes_ap_aging(self):
        first = self._purchase_invoice("DIST-P-400", "400", days_ago=60)
        second = self._purchase_invoice("DIST-P-300A", "300", days_ago=30)
        third = self._purchase_invoice("DIST-P-300B", "300", days_ago=5)
        cheque = self._cheque(
            "MULTI-AP-1",
            "1000",
            kind=Cheque.Kind.ISSUED,
            allocations=[
                {"invoice": first.pk, "amount": "400"},
                {"invoice": second.pk, "amount": "300"},
                {"invoice": third.pk, "amount": "300"},
            ],
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, confirm_negative_treasury=True)
        cheque.refresh_from_db()

        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        rows = PaymentAllocation.objects.filter(payment__pk=cheque.clearance_payment_id)
        self.assertEqual(
            sorted((row.invoice_id, row.amount) for row in rows),
            sorted(
                [
                    (first.pk, Decimal("400.00")),
                    (second.pk, Decimal("300.00")),
                    (third.pk, Decimal("300.00")),
                ]
            ),
        )
        self.assertEqual(Decimal(ap_aging(self.company, self.today)["total"]), Decimal("0.00"))
        lines = self._lines_by_account(cheque.journal_entry)
        self.assertEqual(lines["2000"], (Decimal("1000.00"), Decimal("0.00")))
        self.assertEqual(lines["1010"], (Decimal("0.00"), Decimal("1000.00")))
