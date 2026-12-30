"""بند ١٨ + بند ٢٨ (٢٥ كانون الأول): قفل الشيك بعد الترحيل، ومعاملة الاستبدال.

من إعادة الفحص على e54aa31d:
- ١٨ (بند ٢٥ الأصلي): تعديل مبلغ شيك مرحَّل يُقبل في مسار ويُرفض في آخر،
  والمستند يبقى بمبلغ وقيده بمبلغ آخر.
- ٢٨ (جديد): ``replace_cheque`` بلا ``@transaction.atomic`` وفيها
  ``select_for_update`` — استدعاؤها مباشرة خارج معاملة يرمي
  ``TransactionManagementError`` ويترك أرصدة ملوّثة.

الاختبارات هنا بالأرقام نفسها: شيك وارد مؤجل 50,000 مخصص 1,000.
"""

import datetime
from decimal import Decimal

from django.db import transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from cheques.models import Cheque
from cheques.services import (
    assert_amount_edit_allowed,
    assert_post_dated_terms_edit_allowed,
    has_allocation_plan,
    bounce_cheque,
    clear_cheque,
    create_cheque,
    has_posted_financial_effect,
    replace_cheque,
)
from core.services import create_fiscal_year
from modules.tests import make_company
from partners.services import create_customer_with_opening
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import post_sales_invoice
from treasury.models import TreasuryAccount


def _base(company, today):
    branch = company.branches.filter(is_main=True).first()
    bank = TreasuryAccount.objects.create(
        company=company,
        branch=branch,
        name="بنك بند ١٨",
        kind=TreasuryAccount.Kind.BANK,
        account=get_account(company, "1010"),
        opening_balance=Decimal("500000"),
        current_balance=Decimal("500000"),
    )
    product = Product.objects.create(
        company=company,
        name="صنف بند ١٨",
        sku="P-CHQ-1828",
        purchase_price=Decimal("50"),
        sale_price=Decimal("100"),
        tax_rate=Decimal("0"),
    )
    receive_stock(
        company=company,
        branch=branch,
        product=product,
        quantity=Decimal("5000"),
        unit_cost=Decimal("50"),
        source_type="test",
        source_id="chq-1828",
    )
    return branch, bank, product


def _customer(company, name):
    return create_customer_with_opening(company=company, name=name, opening_balance=0)


def _invoice(company, branch, product, customer, user, number, amount, today):
    invoice = SalesInvoice.objects.create(
        company=company,
        branch=branch,
        customer=customer,
        number=number,
        invoice_date=today - datetime.timedelta(days=15),
        payment_method=SalesInvoice.PaymentMethod.CREDIT,
        status=SalesInvoice.Status.APPROVED,
    )
    SalesInvoiceLine.objects.create(
        invoice=invoice,
        product=product,
        quantity=amount / Decimal("100"),
        unit_price=Decimal("100"),
        tax_rate=Decimal("0"),
    )
    post_sales_invoice(invoice, created_by=user)
    invoice.refresh_from_db()
    return invoice


class PostedEffectLockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        create_fiscal_year(cls.company, cls.today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.branch, cls.bank, cls.product = _base(cls.company, cls.today)

    def setUp(self):
        # كائن الشركة مشترك (setUpTestData): اختبار يُطفئ مفتاح الشيك المؤجل
        # يعيده من القاعدة قبل الاختبار التالي، وإلا ورثه في الذاكرة.
        type(self).company.refresh_from_db()

    def _post_dated(self, customer, number, amount, allocations):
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
            allocate_to_balance=False,
        )

    def test_partial_plan_posted_cheque_amount_is_locked_by_api(self):
        """شيك مؤجل 50,000 مخصص 1,000: تعديل المبلغ لـ99,999 يُرفض."""
        customer = _customer(self.company, "عميل جزئي")
        invoice = _invoice(
            self.company, self.branch, self.product, customer, self.user, "SI-1828-P", Decimal("1000"), self.today
        )
        cheque = self._post_dated(customer, "CH-1828-1", "50000", [{"invoice": invoice.pk, "amount": "1000"}])
        self.assertIsNotNone(cheque.post_dated_receipt_entry_id)
        self.assertTrue(has_posted_financial_effect(cheque))

        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.patch(f"/api/cheques/cheques/{cheque.pk}/", {"amount": "99999"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        cheque.refresh_from_db()
        self.assertEqual(cheque.amount, Decimal("50000.00"))
        # القيد كما هو — لا فرق بين المستند وقيده.
        self.assertEqual(
            cheque.post_dated_receipt_entry.lines.filter(account__code="1100").first().credit, Decimal("50000.00")
        )

    def test_plan_locks_the_amount_even_without_any_posted_entry(self):
        """قرار ٢٥ كانون الأول: خطة التوزيع وحدها تقفل المبلغ والطرف والتاريخ."""
        customer = _customer(self.company, "عميل خطة")
        invoice = _invoice(
            self.company, self.branch, self.product, customer, self.user, "SI-1828-PL", Decimal("1000"), self.today
        )
        cheque = self._post_dated(customer, "CH-1828-PL", "50000", [{"invoice": invoice.pk, "amount": "1000"}])
        self.assertTrue(has_allocation_plan(cheque))
        with self.assertRaisesMessage(ValueError, "موزَّع على فواتير"):
            assert_amount_edit_allowed(cheque, Decimal("99999"))
        with self.assertRaisesMessage(ValueError, "موزَّع على فواتير"):
            assert_post_dated_terms_edit_allowed(cheque, field_label="طرف الشيك", plan_lock=True)

    def test_cleared_cheque_amount_is_locked_even_outside_the_post_dated_path(self):
        """أثر آخر غير المؤجل (تحصيل) يقفل المبلغ كذلك.

        شيك عادي (مفتاح المؤجل مطفأ) حُصّل صار له قيد تحصيل قائم؛ تعديل
        مبلغه بعده يترك مستندًا يخالف قيده. الحارس القديم كان يفحص قيد
        الشيك المؤجل وحده فيمرّ.
        """
        self.company.post_dated_cheques_enabled = False
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        customer = _customer(self.company, "عميل تحصيل")
        _invoice(self.company, self.branch, self.product, customer, self.user, "SI-1828-C", Decimal("6000"), self.today)
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CH-1828-2",
            bank_name="بنك مصر",
            amount=Decimal("6000"),
            issue_date=self.today,
            due_date=self.today,
            customer=customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocate_to_balance=True,
        )
        self.assertFalse(has_posted_financial_effect(cheque))
        assert_amount_edit_allowed(cheque, Decimal("7000"))  # وعد بلا أثر: يُعدَّل

        clear_cheque(cheque, user=self.user, treasury_account=self.bank, clear_date=self.today)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertTrue(has_posted_financial_effect(cheque))
        with self.assertRaisesMessage(ValueError, "أثر محاسبي"):
            assert_amount_edit_allowed(cheque, Decimal("7000"))


class ReplaceChequeAtomicTests(TransactionTestCase):
    # قاعدة التست تُفرَّغ بعد كل TransactionTestCase؛ بلا هذا العلم تفقد
    # بيانات الهجرات (حزم البلد والأكواد الضريبية) فيفشل أي كلاس بعدها
    # في نفس القاعدة — أي أن نتيجة الشارد تعتمد على ترتيب التستات.
    serialized_rollback = True

    """بند ٢٨: استدعاء ``replace_cheque`` مباشرة في autocommit لا ينهار."""

    def setUp(self):
        self.company, self.user = make_company()
        self.today = datetime.date.today()
        create_fiscal_year(self.company, self.today.year)
        create_fiscal_year(self.company, self.today.year + 1)
        self.company.post_dated_cheques_enabled = True
        self.company.save(update_fields=["post_dated_cheques_enabled"])
        self.branch, self.bank, self.product = _base(self.company, self.today)

    def test_direct_service_call_replaces_a_bounced_cheque(self):
        customer = _customer(self.company, "عميل استبدال مباشر")
        invoice = _invoice(
            self.company, self.branch, self.product, customer, self.user, "SI-1828-R", Decimal("40000"), self.today
        )
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            cheque_number="CH-1828-3",
            bank_name="بنك مصر",
            amount=Decimal("40000"),
            issue_date=self.today,
            due_date=self.today + datetime.timedelta(days=15),
            customer=customer,
            treasury_account=self.bank,
            branch=self.branch,
            created_by=self.user,
            allocations=[{"invoice": invoice.pk, "amount": "40000"}],
            allocate_to_balance=False,
        )
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        # استدعاء مباشر بلا معاملة محيطة — كان يرمي TransactionManagementError.
        self.assertTrue(transaction.get_autocommit())
        replacement = replace_cheque(cheque, cheque_number="CH-1828-4", amount=Decimal("35000"), user=self.user)
        self.assertEqual(replacement.amount, Decimal("35000.00"))
        self.assertEqual(replacement.replaces_id, cheque.pk)
