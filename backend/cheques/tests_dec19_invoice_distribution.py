"""توزيع الشيك/السند على عدة فواتير + «مسددة بشيك» في صفحة الفاتورة.

يغطي:
- خطة توزيع على الشيك لا ترحّل أي قيد، وتُحفظ وتظهر في الـAPI.
- التحصيل/الصرف ينفّذ الخطة أولًا، والباقي يبقى على الحساب (لا FIFO صامت).
- الشيك القديم بلا خطة يبقى على سلوك FIFO نفسه.
- الشيك المربوط بفاتورة والتحصيل على فاتورة أخرى: الربط لا يُكتب فوقه
  ويُعلَم التنبيه.
- سند قبض بلا أي فاتورة (عميل لا مستحق عليه) يمرّ ولا يُرفض.
- سند قبض أكبر من المستحق بتوزيع يدوي: الباقي رصيد دائن.
- صفحة الفاتورة ترجّع «بماذا سُدِّدت» بمصدره ورقمه وتاريخه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account
from cheques.models import Cheque, ChequeAllocation
from cheques.services import clear_cheque, create_cheque
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.models import PaymentAllocation, PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.costing import receive_stock
from purchasing.models import SupplierAdvance
from retail.models import (
    CustomerAdvance,
    CustomerReceipt,
    Product,
    ReceiptAllocation,
    SalesInvoice,
    SalesInvoiceLine,
)
from retail.services import (
    create_customer_receipt,
    reverse_customer_receipt,
    invoice_remaining_for_allocation,
    post_sales_invoice,
)
from retail.tests import make_company
from treasury.models import TreasuryAccount


class ChequeDistributionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل توزيع", opening_balance=0)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد توزيع", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف توزيع",
            sku="DIST-1",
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
            source_id="dist",
        )
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            name="بنك التوزيع",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            branch=cls.branch,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    # -- أدوات -----------------------------------------------------------------

    def _sales_invoice(self, number, amount, days_ago=5):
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

    def _purchase_invoice(self, number, amount, days_ago=5):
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

    def _cheque(self, number, amount, kind=Cheque.Kind.RECEIVED, allocations=None, related_invoice_id=None):
        return create_cheque(
            company=self.company,
            kind=kind,
            # بند ٢٢٧: الشيك الوارد بلا خطة يُعلن تخصيصه لرصيد العميل.
            allocate_to_balance=kind == Cheque.Kind.RECEIVED,
            cheque_number=number,
            bank_name="بنك التوزيع",
            amount=Decimal(amount),
            issue_date=self.today - datetime.timedelta(days=1),
            due_date=self.today - datetime.timedelta(days=1),
            customer=self.customer if kind == Cheque.Kind.RECEIVED else None,
            supplier=self.supplier if kind == Cheque.Kind.ISSUED else None,
            related_invoice_id=related_invoice_id,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=allocations,
        )

    # -- ١) الخطة لا ترحّل قيدًا ------------------------------------------------

    def test_plan_is_stored_without_any_journal_entry(self):
        inv_a = self._sales_invoice("S-A", "600")
        inv_b = self._sales_invoice("S-B", "600")
        entries_before = JournalEntry.objects.filter(company=self.company).count()

        cheque = self._cheque(
            "PLAN-1",
            "1000",
            allocations=[{"invoice": inv_a.pk, "amount": "600"}, {"invoice": inv_b.pk, "amount": "400"}],
        )

        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), entries_before)
        self.assertEqual(cheque.status, Cheque.Status.PENDING)
        self.assertIsNone(cheque.journal_entry_id)
        rows = list(ChequeAllocation.objects.filter(cheque=cheque).order_by("id"))
        self.assertEqual(
            [(row.invoice_id, row.amount) for row in rows],
            [(inv_a.pk, Decimal("600.00")), (inv_b.pk, Decimal("400.00"))],
        )
        # الفاتورة الأساسية = أول سطر في الخطة (للحقل القديم related_invoice_id).
        # أما النص القديم related_invoice_number فلا يُكتب فيه جديد — التوزيع هو المصدر.
        self.assertEqual(cheque.related_invoice_id, inv_a.pk)
        self.assertEqual(cheque.related_invoice_number, "")

    def test_plan_total_above_cheque_amount_is_rejected(self):
        inv = self._sales_invoice("S-OVER", "600")
        with self.assertRaisesMessage(ValueError, "أكبر من مبلغ الشيك"):
            self._cheque("PLAN-2", "500", allocations=[{"invoice": inv.pk, "amount": "600"}])

    def test_plan_invoice_of_another_customer_is_rejected(self):
        other = create_customer_with_opening(company=self.company, name="عميل آخر", opening_balance=0)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=other,
            number="S-OTHER",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        with self.assertRaisesMessage(ValueError, "لا تخص العميل"):
            self._cheque("PLAN-3", "100", allocations=[{"invoice": invoice.pk, "amount": "100"}])

    def test_api_returns_the_plan_with_invoice_numbers(self):
        inv_a = self._sales_invoice("S-API-A", "300")
        inv_b = self._sales_invoice("S-API-B", "300")
        cheque = self._cheque(
            "PLAN-4",
            "600",
            allocations=[{"invoice": inv_a.pk, "amount": "300"}, {"invoice": inv_b.pk, "amount": "300"}],
        )
        res = self.client.get(f"/api/cheques/cheques/{cheque.pk}/")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(
            [(row["invoice_id"], row["invoice_number"], row["amount"]) for row in res.data["allocations"]],
            [(inv_a.pk, "S-API-A", "300.00"), (inv_b.pk, "S-API-B", "300.00")],
        )

    # -- ٢) التحصيل ينفّذ الخطة ------------------------------------------------

    def test_clear_applies_the_plan_then_leaves_the_rest_on_account(self):
        inv_a = self._sales_invoice("S-PLAN-A", "300", days_ago=60)
        inv_b = self._sales_invoice("S-PLAN-B", "500", days_ago=30)
        cheque = self._cheque("PLAN-5", "1000", allocations=[{"invoice": inv_b.pk, "amount": "300"}])

        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()

        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        receipt = CustomerReceipt.objects.get(pk=cheque.clearance_receipt_id)
        self.assertEqual(receipt.amount, Decimal("1000.00"))
        allocations = ReceiptAllocation.objects.filter(receipt=receipt)
        # التوزيع اليدوي نُفِّذ كما هو: ٣٠٠ على الفاتورة المختارة فقط.
        self.assertEqual([(row.invoice_id, row.amount) for row in allocations], [(inv_b.pk, Decimal("300.00"))])
        # الفاتورة الأقدم لم تُلمس (لا FIFO صامت)، والباقي ٧٠٠ على الحساب.
        self.assertEqual(invoice_remaining_for_allocation(self.company, inv_a), Decimal("300.00"))
        self.assertEqual(invoice_remaining_for_allocation(self.company, inv_b), Decimal("200.00"))
        # القيد واحد بحجم النقد كله: مدين البنك ١٠٠٠ / دائن الذمم ١٠٠٠.
        self.assertEqual(cheque.journal_entry_id, receipt.treasury_transaction.journal_entry_id)

    def test_issued_cheque_plan_allocates_purchase_invoices(self):
        inv = self._purchase_invoice("P-PLAN", "400")
        cheque = self._cheque(
            "PLAN-6", "400", kind=Cheque.Kind.ISSUED, allocations=[{"invoice": inv.pk, "amount": "400"}]
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, confirm_negative_treasury=True)
        cheque.refresh_from_db()
        rows = PaymentAllocation.objects.filter(payment__pk=cheque.clearance_payment_id)
        self.assertEqual([(row.invoice_id, row.amount) for row in rows], [(inv.pk, Decimal("400.00"))])

    def test_legacy_cheque_without_plan_keeps_fifo(self):
        older = self._sales_invoice("S-OLD", "500", days_ago=90)
        newer = self._sales_invoice("S-NEW", "500", days_ago=5)
        cheque = self._cheque("PLAN-7", "500")
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()
        rows = ReceiptAllocation.objects.filter(receipt__pk=cheque.clearance_receipt_id)
        self.assertEqual([row.invoice_id for row in rows], [older.pk])
        self.assertEqual(invoice_remaining_for_allocation(self.company, newer), Decimal("500.00"))

    # -- ٣) عدم تطابق الربط -----------------------------------------------------

    def test_link_mismatch_is_flagged_not_silently_overwritten(self):
        inv_a = self._sales_invoice("S-LINK-A", "300", days_ago=10)
        inv_b = self._sales_invoice("S-LINK-B", "300", days_ago=5)
        cheque = self._cheque("PLAN-8", "300", related_invoice_id=inv_a.pk)
        clear_cheque(cheque, user=self.user, allocations=[{"invoice": inv_b.pk, "amount": "300"}])
        cheque.refresh_from_db()
        self.assertEqual(cheque.related_invoice_id, inv_a.pk)
        # النص القديم لا يُملأ آليًا بعد اليوم؛ العرض يعتمد على المعرّف/التوزيع.
        self.assertEqual(cheque.related_invoice_number, "")
        self.assertTrue(cheque.invoice_link_mismatch)
        # البيع على الفاتورة B وقع فعلًا؛ التحذير للعرض لا يغيّر الحساب.
        self.assertEqual(invoice_remaining_for_allocation(self.company, inv_b), Decimal("0"))

    def test_link_matches_when_allocation_hits_the_linked_invoice(self):
        inv = self._sales_invoice("S-LINK-OK", "300", days_ago=10)
        cheque = self._cheque("PLAN-9", "300", related_invoice_id=inv.pk)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()
        self.assertFalse(cheque.invoice_link_mismatch)

    def test_legacy_text_only_invoice_number_still_displays(self):
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="PLAN-10",
            bank_name="بنك التوزيع",
            amount=Decimal("100"),
            issue_date=self.today,
            due_date=self.today,
            customer=self.customer,
            related_invoice_number="قديم-٩",
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )
        res = self.client.get(f"/api/cheques/cheques/{cheque.pk}/")
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data["related_invoice_number"], "قديم-٩")
        self.assertIsNone(res.data["related_invoice_id"])
        self.assertEqual(res.data["allocations"], [])

    # -- ٤) سند القبض بلا فاتورة ------------------------------------------------

    def test_receipt_without_any_invoice_is_accepted(self):
        customer = create_customer_with_opening(company=self.company, name="عميل بلا فواتير", opening_balance=0)
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.bank,
            amount=Decimal("1500"),
            created_by=self.user,
            manual_allocations=True,
        )
        self.assertEqual(receipt.amount, Decimal("1500.00"))
        self.assertFalse(receipt.allocations.exists())
        self.assertIsNotNone(receipt.treasury_transaction.journal_entry_id)

    def test_receipt_above_outstanding_with_manual_distribution_posts(self):
        invoice = self._sales_invoice("S-ADV", "500")
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("800"),
            allocations=[{"invoice": invoice.pk, "amount": "500"}],
            created_by=self.user,
            manual_allocations=True,
        )
        self.assertEqual(receipt.amount, Decimal("800.00"))
        self.assertEqual(
            [(row.invoice_id, row.amount) for row in receipt.allocations.all()],
            [(invoice.pk, Decimal("500.00"))],
        )
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("0"))

    def test_partial_distribution_without_manual_is_still_rejected(self):
        # بلا علم التوزيع اليدوي تبقى القاعدة القديمة: المجموع = المبلغ تمامًا.
        invoice = self._sales_invoice("S-GUARD", "500")
        with self.assertRaisesMessage(ValueError, "يجب أن يساوي مبلغ الإيصال"):
            create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                treasury_account=self.bank,
                amount=Decimal("800"),
                allocations=[{"invoice": invoice.pk, "amount": "500"}],
                created_by=self.user,
            )

    # -- ٥) صفحة الفاتورة: بماذا سُدِّدت ---------------------------------------

    # -- ٨) عكس الإيصال/الدفعة يعكس الدفعة المقدمة المولودة منهما ---------

    def _gl(self, code):
        """رصيد حساب من القيود المرحّلة (مدين − دائن)."""
        from accounting.services import get_account

        account = get_account(self.company, code)
        rows = JournalLine.objects.filter(entry__company=self.company, account=account)
        debit = sum((row.debit for row in rows), Decimal("0"))
        credit = sum((row.credit for row in rows), Decimal("0"))
        return (debit - credit).quantize(Decimal("0.01"))

    def test_reversing_a_receipt_reverses_its_customer_advance(self):
        invoice = self._sales_invoice("S-REV-ADV", "100", days_ago=10)
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("100"),
            allocations=[{"invoice": invoice.pk, "amount": "40"}],
            created_by=self.user,
            manual_allocations=True,
        )
        advance = CustomerAdvance.objects.get(company=self.company, customer=self.customer)
        self.assertEqual(advance.amount, Decimal("60.00"))
        self.assertEqual(advance.status, CustomerAdvance.Status.OPEN)
        # بعد الإيصال: 1100 = 100 (فاتورة) − 100 (تحصيل) + 60 (إعادة تصنيف)
        # = 60 مدين (متبقي الفاتورة)، و2140 دائن 60 (الالتزام مقابلها).
        self.assertEqual(self._gl("1100"), Decimal("60.00"))
        self.assertEqual(self._gl("2140"), Decimal("-60.00"))

        reverse_customer_receipt(receipt, created_by=self.user)

        advance.refresh_from_db()
        self.assertEqual(advance.status, CustomerAdvance.Status.REVERSED)
        # العكس يرجّع الصورة كاملة: الفاتورة مفتوحة 100 (1100 مدين 100)،
        # ولا التزام مقدم (2140 صفر)، والدفعة المقدمة لم تبقَ قابلة للاستهلاك.
        self.assertEqual(self._gl("1100"), Decimal("100.00"))
        self.assertEqual(self._gl("2140"), Decimal("0.00"))
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("100.00"))

    def test_reversing_a_supplier_payment_reverses_its_supplier_advance(self):
        invoice = self._purchase_invoice("P-REV-ADV", "100", days_ago=10)
        cheque = self._cheque(
            "REV-CHQ", "100", kind=Cheque.Kind.ISSUED, allocations=[{"invoice": invoice.pk, "amount": "40"}]
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, confirm_negative_treasury=True)
        cheque.refresh_from_db()
        advance = SupplierAdvance.objects.get(company=self.company, supplier=self.supplier)
        self.assertEqual(advance.amount, Decimal("60.00"))

        # المسار الواقعي: ارتداد الشيك يعكس دفعة المورّد ومنها السلفة.
        from cheques.services import bounce_cheque

        bounce_cheque(cheque, user=self.user, reason="ارتداد للاختبار")

        advance.refresh_from_db()
        self.assertEqual(advance.status, SupplierAdvance.Status.REVERSED)
        # السلفة انعكست (1190 صفر)، والذمة رجعت كاملة للفاتورة (2000 دائن 100).
        self.assertEqual(self._gl("1190"), Decimal("0.00"))
        self.assertEqual(self._gl("2000"), Decimal("-100.00"))

    # -- ٦) الشيك القديم المربوط: توزيع فارغ صريح لا يعني «بلا تخصيص» ------

    def test_linked_cheque_cleared_with_empty_allocation_settles_its_invoice(self):
        invoice = self._sales_invoice("S-LEGACY", "400", days_ago=30)
        cheque = self._cheque("LEG-1", "400", related_invoice_id=invoice.pk)
        # الشاشة القديمة ترسل قائمة فارغة صريحة.
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, allocations=[])
        cheque.refresh_from_db()
        rows = ReceiptAllocation.objects.filter(receipt__pk=cheque.clearance_receipt_id)
        self.assertEqual([(row.invoice_id, row.amount) for row in rows], [(invoice.pk, Decimal("400.00"))])
        self.assertEqual(invoice_remaining_for_allocation(self.company, invoice), Decimal("0"))

    # -- ٧) الباقي غير الموزَّع يصير دفعة مقدمة مستندية ---------------------

    def test_unallocated_receipt_part_becomes_a_customer_advance(self):
        invoice = self._sales_invoice("S-ADV-2", "300", days_ago=10)
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("1000"),
            allocations=[{"invoice": invoice.pk, "amount": "300"}],
            created_by=self.user,
            manual_allocations=True,
        )
        advance = CustomerAdvance.objects.get(company=self.company, customer=self.customer)
        self.assertEqual(advance.amount, Decimal("700.00"))
        self.assertEqual(advance.remaining_amount, Decimal("700.00"))
        self.assertIn(receipt.number, advance.notes)
        # إعادة تصنيف بلا حركة نقدية: قيد واحد إضافي على 2140.
        self.assertTrue(
            JournalEntry.objects.filter(company=self.company, description__contains=advance.number).exists()
        )

    def test_unallocated_supplier_payment_part_becomes_a_supplier_advance(self):
        invoice = self._purchase_invoice("P-ADV", "300", days_ago=10)
        cheque = self._cheque(
            "ADV-CHQ", "900", kind=Cheque.Kind.ISSUED, allocations=[{"invoice": invoice.pk, "amount": "300"}]
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, confirm_negative_treasury=True)
        advance = SupplierAdvance.objects.get(company=self.company, supplier=self.supplier)
        self.assertEqual(advance.amount, Decimal("600.00"))

    def test_sales_invoice_detail_shows_cheque_source_and_date(self):
        invoice = self._sales_invoice("S-DETAIL", "700")
        cheque = self._cheque("PLAN-11", "700", allocations=[{"invoice": invoice.pk, "amount": "700"}])
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()

        res = self.client.get(f"/api/retail/invoices/{invoice.pk}/")
        self.assertEqual(res.status_code, 200, res.content)
        rows = res.data["allocations"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "cheque")
        self.assertEqual(rows[0]["source_id"], cheque.pk)
        self.assertEqual(rows[0]["number"], "PLAN-11")
        self.assertEqual(rows[0]["amount"], "700.00")
        self.assertEqual(rows[0]["date"], str(self.today))
        self.assertEqual(str(res.data["remaining_amount"]), "0.00")
        self.assertIsNotNone(res.data["journal_number"])

    def test_sales_invoice_detail_shows_cash_receipt_source(self):
        invoice = self._sales_invoice("S-CASH", "400")
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            amount=Decimal("400"),
            allocations=[{"invoice": invoice.pk, "amount": "400"}],
            created_by=self.user,
            manual_allocations=True,
        )
        res = self.client.get(f"/api/retail/invoices/{invoice.pk}/")
        self.assertEqual(res.status_code, 200, res.content)
        rows = res.data["allocations"]
        self.assertEqual(
            [(row["source"], row["number"], row["date"]) for row in rows],
            [("receipt", receipt.number, str(self.today))],
        )

    def test_purchase_invoice_detail_shows_issued_cheque_source(self):
        invoice = self._purchase_invoice("P-DETAIL", "900")
        cheque = self._cheque(
            "PLAN-12", "900", kind=Cheque.Kind.ISSUED, allocations=[{"invoice": invoice.pk, "amount": "900"}]
        )
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, confirm_negative_treasury=True)
        cheque.refresh_from_db()

        res = self.client.get(f"/api/purchasing/invoices/{invoice.pk}/")
        self.assertEqual(res.status_code, 200, res.content)
        rows = res.data["allocations"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "cheque")
        self.assertEqual(rows[0]["number"], "PLAN-12")
        self.assertEqual(rows[0]["amount"], "900.00")
        self.assertEqual(rows[0]["date"], str(self.today))
