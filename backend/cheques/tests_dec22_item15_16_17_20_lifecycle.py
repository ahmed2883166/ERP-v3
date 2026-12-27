"""بنود ١٥/١٦/١٧/٢٠ (متوسط) — حراس دورة حياة الشيك.

من التقرير النهائي (رأس a186f2c3):
- ١٥: استبدال شيك مرتد مخصص بمبلغ مختلف مرفوض بلا تسوية نقدية للفرق
  (مرتد توزيعه 40,000 يُستبدل بشيك 35,000).
- ١٦: ربط/تخصيص شيك وارد على فاتورة مسددة بالكامل يُقبل بقيد شبحي.
- ١٧: إعادة إيداع شيك مرتد لا تعيد الورقة لأوراق القبض.
- ٢٠: مبلغ شيك وارد مرحَّل قابل للتعديل قبل التحصيل دون تعديل قيده.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import effective_journal_lines, get_account
from cheques.models import Cheque
from cheques.services import bounce_cheque, create_cheque, deposit_cheque, replace_cheque
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from treasury.models import TreasuryAccount


def gl_balance(company, code):
    lines = effective_journal_lines(company).filter(account__code=code)
    return sum((row.debit - row.credit for row in lines), Decimal("0"))


class ChequeLifecycleGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك الشيكات",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("500000"),
            current_balance=Decimal("500000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف شيكات",
            sku="P-CHQ-LIFE",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("5000"),
            unit_cost=Decimal("50"),
            source_type="test",
            source_id="chq-life",
        )

    def _customer(self, name):
        return create_customer_with_opening(company=self.company, name=name, opening_balance=0)

    def _invoice(self, customer, number, amount):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number=number,
            invoice_date=self.today - datetime.timedelta(days=15),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=amount / Decimal("100"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        return invoice

    def _cheque(self, customer, number, amount, allocations=None, allocate_to_balance=True):
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=15),
            customer=customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=allocations,
            allocate_to_balance=allocate_to_balance,
        )

    def _notes_code(self):
        from accounting.services import accounting_settings

        return accounting_settings(self.company).notes_receivable_account.code

    # ————— بند ١٦: تخصيص على فاتورة مسددة بالكامل —————

    def test_allocation_to_fully_paid_invoice_is_refused(self):
        customer = self._customer("عميل مسددة")
        invoice = self._invoice(customer, "SI-CHQ-PAID", Decimal("6000"))
        create_customer_receipt(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.bank,
            amount=Decimal("6000"),
            created_by=self.user,
        )
        notes_code = self._notes_code()
        before = gl_balance(self.company, notes_code)
        with self.assertRaises(ValueError):
            self._cheque(
                customer,
                "CH-PAID-1",
                "6000",
                allocations=[{"invoice": invoice.pk, "amount": "6000"}],
                allocate_to_balance=False,
            )
        self.assertEqual(gl_balance(self.company, notes_code), before)

    # ————— بند ١٥: استبدال شيك مرتد بمبلغ مختلف —————

    def test_replacement_with_smaller_amount_keeps_a_plan_that_fits(self):
        customer = self._customer("عميل استبدال")
        invoice = self._invoice(customer, "SI-CHQ-REPL", Decimal("40000"))
        cheque = self._cheque(
            customer,
            "CH-REPL-1",
            "40000",
            allocations=[{"invoice": invoice.pk, "amount": "40000"}],
            allocate_to_balance=False,
        )
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

        replacement = replace_cheque(
            cheque,
            cheque_number="CH-REPL-2",
            amount=Decimal("35000"),
            user=self.user,
        )
        self.assertEqual(replacement.amount, Decimal("35000.00"))
        total = sum((row.amount for row in replacement.allocations.all()), Decimal("0"))
        self.assertLessEqual(total, Decimal("35000.00"))

    # ————— بند ١٧: إعادة إيداع الشيك المرتد —————

    def test_redeposit_restores_notes_receivable(self):
        customer = self._customer("عميل إعادة إيداع")
        invoice = self._invoice(customer, "SI-CHQ-REDEP", Decimal("18000"))
        cheque = self._cheque(
            customer,
            "CH-REDEP-1",
            "18000",
            allocations=[{"invoice": invoice.pk, "amount": "18000"}],
            allocate_to_balance=False,
        )
        # استلام الشيك المؤجل رحّل مدين أوراق قبض / دائن 1100.
        notes_code = self._notes_code()
        self.assertGreater(gl_balance(self.company, notes_code), Decimal("0"))
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(gl_balance(self.company, notes_code), Decimal("0.00"))

        deposit_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        # بعد إعادة الإيداع الورقة بالبنك: قيد الاستلام يُرحَّل من جديد (مدين
        # أوراق قبض / دائن 1100) ثم ينقله قيد الإيداع إلى «شيكات برسم التحصيل»
        # (مدين 1130 / دائن أوراق قبض) — فيعود رصيد أوراق القبض صفرًا والورقة
        # تقف في 1130 حتى تُحصَّل. (قبل العُرف المحاسبي كانت أوراق القبض
        # تُدان بالمبلغ لأن الإيداع لم يكن يرحّل شيئًا.)
        self.assertEqual(gl_balance(self.company, notes_code), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "1130"), Decimal("18000.00"))

    # ————— بند ٢٠: تعديل مبلغ شيك مرحَّل —————

    def test_posted_cheque_amount_cannot_be_edited_by_api(self):
        customer = self._customer("عميل تعديل")
        invoice = self._invoice(customer, "SI-CHQ-EDIT", Decimal("50000"))
        cheque = self._cheque(
            customer,
            "CH-EDIT-1",
            "50000",
            allocations=[{"invoice": invoice.pk, "amount": "50000"}],
            allocate_to_balance=False,
        )
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.patch(f"/api/cheques/cheques/{cheque.pk}/", {"amount": "99999"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.amount, Decimal("50000.00"))
