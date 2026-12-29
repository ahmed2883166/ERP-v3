"""بند ٤: حساب العملاء/الموردين الرقابي من إعدادات الشركة بدل 1100/2000.

قاعدة المالك (٩ ديسمبر): لا كود حساب محفور في الخدمات، والحساب يأتي من ربط
الشركة. الحسابان الرقابيان كانا استثناءً محفورًا في ٢٧ موضعًا؛ صارا ربطين في
`AccountingSettings` مع رجوع للكود القياسي 1100/2000، فلا يتغير سلوك شركة
قائمة ولا يتأثر قيد واحد.

الاختبارات:
  (أ) شركة بلا إعداد: القيد على 1100/2000 حرفيًا كما كان.
  (ب) شركة بإعداد مختلف: القيد على الحساب المربوط.
  (ج) ربط بحساب شركة أخرى: رفض برسالة تسمّي السبب.
  (د) نفس المستند مرتين: لا تخصيص مزدوج على حساب المراقبة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings, ChartOfAccount, JournalEntry
from accounting.services import (
    CUSTOMER_CONTROL_CODE,
    SUPPLIER_CONTROL_CODE,
    customer_control_account,
    get_account,
    supplier_control_account,
)
from accounting.services import seed_default_chart
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.tests import make_company
from partners.services import create_customer_with_opening, create_supplier_with_opening


def _settings(company) -> AccountingSettings:
    settings_row, _ = AccountingSettings.objects.get_or_create(company=company)
    return settings_row


def _entry_for(company, source_type, source_id) -> JournalEntry:
    return JournalEntry.objects.get(company=company, source_type=source_type, source_id=str(source_id))


class DefaultControlAccountsTests(TestCase):
    """(أ) شركة بلا إعداد — نفس الأكواد والقيد مطابق حرفيًا."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        create_fiscal_year(cls.company, datetime.date.today().year)

    def setUp(self):
        settings_row = _settings(self.company)
        settings_row.customer_control_account = None
        settings_row.supplier_control_account = None
        settings_row.save(update_fields=["customer_control_account", "supplier_control_account"])

    def test_customer_control_falls_back_to_1100(self):
        self.assertEqual(customer_control_account(self.company).code, CUSTOMER_CONTROL_CODE)

    def test_supplier_control_falls_back_to_2000(self):
        self.assertEqual(supplier_control_account(self.company).code, SUPPLIER_CONTROL_CODE)

    def test_customer_opening_entry_is_unchanged(self):
        customer = create_customer_with_opening(
            company=self.company, name="عميل افتراضي", opening_balance=Decimal("500")
        )
        entry = _entry_for(self.company, "customer_opening", customer.pk)
        lines = {(line.account.code, line.debit, line.credit) for line in entry.lines.select_related("account")}
        self.assertEqual(
            lines,
            {
                ("1100", Decimal("500.00"), Decimal("0.00")),
                ("3100", Decimal("0.00"), Decimal("500.00")),
            },
        )

    def test_supplier_opening_entry_is_unchanged(self):
        supplier = create_supplier_with_opening(
            company=self.company, name="مورد افتراضي", opening_balance=Decimal("300")
        )
        entry = _entry_for(self.company, "supplier_opening", supplier.pk)
        lines = {(line.account.code, line.debit, line.credit) for line in entry.lines.select_related("account")}
        self.assertEqual(
            lines,
            {
                ("2000", Decimal("0.00"), Decimal("300.00")),
                ("3100", Decimal("300.00"), Decimal("0.00")),
            },
        )


class MappedControlAccountsTests(TestCase):
    """(ب) شركة بإعداد مختلف — القيد على الحساب المربوط، والمبلغ والاتجاه كما هما."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        create_fiscal_year(cls.company, datetime.date.today().year)
        cls.customer_account = ChartOfAccount.objects.create(
            company=cls.company,
            code="1101",
            name_ar="عملاء — حساب رقابي مخصص",
            kind=ChartOfAccount.Kind.ASSET,
        )
        cls.supplier_account = ChartOfAccount.objects.create(
            company=cls.company,
            code="2001",
            name_ar="موردون — حساب رقابي مخصص",
            kind=ChartOfAccount.Kind.LIABILITY,
        )
        settings_row = _settings(cls.company)
        settings_row.customer_control_account = cls.customer_account
        settings_row.supplier_control_account = cls.supplier_account
        settings_row.save(update_fields=["customer_control_account", "supplier_control_account"])

    def test_resolvers_return_the_mapped_accounts(self):
        self.assertEqual(customer_control_account(self.company).pk, self.customer_account.pk)
        self.assertEqual(supplier_control_account(self.company).pk, self.supplier_account.pk)

    def test_customer_opening_posts_to_the_mapped_account(self):
        customer = create_customer_with_opening(company=self.company, name="عميل مربوط", opening_balance=Decimal("900"))
        entry = _entry_for(self.company, "customer_opening", customer.pk)
        lines = {(line.account.code, line.debit, line.credit) for line in entry.lines.select_related("account")}
        self.assertEqual(
            lines,
            {
                ("1101", Decimal("900.00"), Decimal("0.00")),
                ("3100", Decimal("0.00"), Decimal("900.00")),
            },
        )
        # ولا سطر على الكود القياسي: الربط يحلّ محله ولا يُضاف إليه.
        self.assertFalse(entry.lines.filter(account__code=CUSTOMER_CONTROL_CODE).exists())

    def test_supplier_opening_posts_to_the_mapped_account(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورد مربوط", opening_balance=Decimal("400"))
        entry = _entry_for(self.company, "supplier_opening", supplier.pk)
        lines = {(line.account.code, line.debit, line.credit) for line in entry.lines.select_related("account")}
        self.assertEqual(
            lines,
            {
                ("2001", Decimal("0.00"), Decimal("400.00")),
                ("3100", Decimal("400.00"), Decimal("0.00")),
            },
        )
        self.assertFalse(entry.lines.filter(account__code=SUPPLIER_CONTROL_CODE).exists())


class InvalidMappingTests(TestCase):
    """(ج) ربط بحساب شركة أخرى — رفض برسالة واضحة، بلا قيد."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        create_fiscal_year(cls.company, datetime.date.today().year)
        cls.other_company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(cls.other_company)
        cls.foreign_account = get_account(cls.other_company, CUSTOMER_CONTROL_CODE)

    def setUp(self):
        settings_row = _settings(self.company)
        settings_row.customer_control_account = None
        settings_row.save(update_fields=["customer_control_account"])
        # update يتجاوز clean(): نختبر حارس القراءة نفسه، لا حارس الحفظ.
        AccountingSettings.objects.filter(company=self.company).update(customer_control_account=self.foreign_account)

    def test_resolver_refuses_an_account_of_another_company(self):
        with self.assertRaises(ValueError) as caught:
            customer_control_account(self.company)
        message = str(caught.exception)
        self.assertIn("شركة أخرى", message)
        self.assertIn("حساب العملاء الرقابي", message)

    def test_posting_refuses_before_creating_any_entry(self):
        with self.assertRaises(ValueError):
            create_customer_with_opening(company=self.company, name="عميل مرفوض", opening_balance=Decimal("100"))
        self.assertFalse(JournalEntry.objects.filter(company=self.company, source_type="customer_opening").exists())


class DuplicateDocumentTests(TestCase):
    """(د) نفس المستند مرتين — قيد واحد على حساب المراقبة، لا تخصيص مزدوج."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        today = datetime.date.today()
        create_fiscal_year(cls.company, today.year)
        create_fiscal_year(cls.company, today.year + 1)
        cls.company.post_dated_cheques_enabled = True
        cls.company.save(update_fields=["post_dated_cheques_enabled"])
        cls.branch = cls.company.branches.filter(is_main=True).first()
        settings_row = _settings(cls.company)
        settings_row.notes_receivable_account = get_account(cls.company, "1120")
        settings_row.save(update_fields=["notes_receivable_account"])
        from treasury.models import TreasuryAccount

        cls.bank = TreasuryAccount.objects.create(
            company=cls.company,
            branch=cls.branch,
            name="بنك بند ٤",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(cls.company, "1010"),
            opening_balance=Decimal("50000"),
            current_balance=Decimal("50000"),
        )
        # رصيد افتتاحي حتى يُخصَّص الشيك على ذمة العميل (لا إيراد مقدم).
        cls.customer = create_customer_with_opening(
            company=cls.company, name="عميل شيك مؤجل", opening_balance=Decimal("5000")
        )

    def test_posting_the_same_cheque_twice_does_not_double_allocate(self):
        from cheques.models import Cheque
        from cheques.post_dated import post_receipt
        from cheques.services import create_cheque

        today = datetime.date.today()
        cheque = create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number="PD-DUP-1",
            bank_name="بنك مصر",
            amount=Decimal("1000"),
            issue_date=today,
            due_date=today + datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
        )
        # create_cheque قد يرحّل قيد الاستلام بنفسه؛ الاستدعاء الثاني والثالث
        # لا يضيفان قيدًا ولا تخصيصًا جديدًا على حساب المراقبة.
        post_receipt(cheque, user=self.user)
        self.assertIsNone(post_receipt(cheque, user=self.user))
        self.assertIsNone(post_receipt(cheque, user=self.user))

        from django.db.models import Sum

        account = customer_control_account(self.company)
        entries = JournalEntry.objects.filter(
            company=self.company, source_type="cheque_post_dated", source_id=str(cheque.pk)
        )
        self.assertEqual(entries.count(), 1)
        credit = entries.first().lines.filter(account=account).aggregate(total=Sum("credit"))["total"]
        self.assertEqual(Decimal(credit or "0"), Decimal("1000.00"))
