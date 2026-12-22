"""سيناريو الشيكات الكامل على main الحالي — تأكيد إغلاق بند ٢ (حرج).

بند ٢ من تقرير سيناريو التجارة الخارجية (2026-12-22، رأس a186f2c3) شكّ في
KeyError يُسقط مستحق/إيصال عميل وقوائم العملاء والتنبيهات عند وجود شيك مؤجل
لعميل آخر. رأس التقرير (08:39) أقدم من دمج #713 (73588823، 14:54) الذي حصر
تسويات الشيك المؤجل في عميل المسار.

هذا الملف يشغّل مصفوفة الشيكات على الكود الحالي: وارد مؤجل على الرصيد،
وارد مؤجل على فاتورة، محصَّل، مودَع ثم مرتد ثم معاد تقديمه ثم محصَّل، وصادر
مؤجل لمورّد — مع كل مسارات القراءة التي كانت تنهار (مستحق العميل، أعمار
العملاء والموردين، كشف الحساب، وقوائم API).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from cheques.models import Cheque
from cheques.services import (
    bounce_cheque,
    clear_cheque,
    create_cheque,
    deposit_cheque,
)
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening, create_supplier_with_opening
from purchasing.services import supplier_outstanding
from reports.services import ap_aging, ar_aging, partner_statement
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, customer_outstanding, post_sales_invoice
from treasury.models import TreasuryAccount


class ChequeScenarioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        from accounting.services import get_account

        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك سيناريو الشيكات",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("100000"),
            current_balance=Decimal("100000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف الشيكات",
            sku="P-CHQ-SC",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("500"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="chq-scenario",
        )

    # ---- بناء ----

    def _customer(self, name, opening=0):
        return create_customer_with_opening(company=self.company, name=name, opening_balance=opening)

    def _supplier(self, name, opening=0):
        return create_supplier_with_opening(company=self.company, name=name, opening_balance=opening)

    def _invoice(self, customer, number, amount):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=10),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(amount) / Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _received(self, number, amount, *, customer=None, allocations=None, balance=False):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=balance,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            customer=customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=allocations,
        )

    def _issued(self, number, amount, *, supplier=None, balance=False):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.ISSUED,
            allocate_to_balance=balance,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today,
            due_date=self.today,
            supplier=supplier,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
        )

    def _assert_reads_are_clean(self, customer=None):
        """كل مسارات القراءة التي كانت 500 — بلا استثناء و200 على الـAPI."""
        as_of = self.today
        ar_aging(self.company, as_of)
        ap_aging(self.company, as_of)
        if customer is not None:
            customer_outstanding(self.company, customer)
            partner_statement(
                self.company, "customer", customer, as_of - datetime.timedelta(days=60), as_of
            )
        client = APIClient()
        client.force_authenticate(user=self.user)
        self.assertEqual(client.get("/api/partners/customers/").status_code, 200)
        self.assertEqual(client.get("/api/partners/suppliers/").status_code, 200)
        self.assertEqual(client.get("/api/alerts/list/").status_code, 200)
        self.assertEqual(client.get("/api/reports/ar-aging/").status_code, 200)

    # ---- السيناريوهات ----

    def test_post_dated_cheque_on_another_customer_balance_does_not_break_reads(self):
        other = self._customer("عميل ب — شيك مؤجل")
        self._received("CH-SC-1", "15000", customer=other, balance=True)
        customer = self._customer("عميل أ — فاتورة")
        self._invoice(customer, "SI-SC-1", Decimal("10000"))

        self.assertEqual(customer_outstanding(self.company, customer), Decimal("10000.00"))
        self.assertEqual(customer_outstanding(self.company, other), Decimal("-15000.00"))
        self._assert_reads_are_clean(customer)

    def test_collected_post_dated_cheque_on_another_customer_balance(self):
        other = self._customer("عميل ب — محصَّل")
        cheque = self._received("CH-SC-2", "3000", customer=other, balance=True)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

        customer = self._customer("عميل أ — محصَّل")
        self._invoice(customer, "SI-SC-2", Decimal("10000"))
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("10000.00"))
        self._assert_reads_are_clean(customer)

    def test_deposit_bounce_re_present_then_collect(self):
        other = self._customer("عميل ج — مرتد")
        cheque = self._received("CH-SC-3", "4000", customer=other, balance=True)
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)

        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ", bounce_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

        customer = self._customer("عميل أ — بعد الارتداد")
        self._invoice(customer, "SI-SC-3", Decimal("10000"))
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("10000.00"))
        self._assert_reads_are_clean(customer)

        # إعادة تقديم: إيداع ثم تحصيل.
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(customer_outstanding(self.company, other), Decimal("-4000.00"))
        self._assert_reads_are_clean(customer)

    def test_receipt_for_one_customer_with_foreign_post_dated_cheque(self):
        other = self._customer("عميل د — شيك رصيد")
        self._received("CH-SC-4", "2500", customer=other, balance=True)
        customer = self._customer("عميل أ — إيصال")
        self._invoice(customer, "SI-SC-4", Decimal("9000"))
        receipt = create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.bank,
            amount=Decimal("1500"),
            created_by=self.user,
        )
        self.assertEqual(receipt.amount, Decimal("1500.00"))
        self.assertEqual(customer_outstanding(self.company, customer), Decimal("7500.00"))
        self._assert_reads_are_clean(customer)

    def test_issued_post_dated_cheque_for_a_supplier_keeps_supplier_reads_clean(self):
        supplier = self._supplier("مورّد أ — صادر مؤجل")
        cheque = self._issued("CH-SC-5", "6000", supplier=supplier, balance=True)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        supplier_outstanding(self.company, supplier)
        self._assert_reads_are_clean()
