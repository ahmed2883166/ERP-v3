"""ضريبة المدخلات والخصم من المنبع يتبعان ربط الحسابات المحاسبية.

العيب (مراجعة أحمد): ترحيل فاتورة الشراء كان يستخدم 2100 و2130 المحفورين
رغم وجود `input_vat_account` و`withholding_tax_account` في إعدادات
المحاسبة (و`contracting` بيستخدمهما صح). النتيجة: شركة ربطت حساباتها
تجد ضريبة المدخلات والخصم من المنبع على الحساب القياسي لا المربوط.

القاعدة الآن: الربط أولًا، والكود القياسي سقوط أخير عند غياب الربط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import accounting_settings, get_account
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from purchasing.tests import make_company
from retail.models import Product
from tax.services import seed_tax_codes


def _free_code(company, start):
    """أول كود غير مستخدم في دليل الشركة بدءًا من `start`."""
    code = int(start)
    while ChartOfAccount.objects.filter(company=company, code=str(code)).exists():
        code += 1
    return str(code)


class LinkedVatAndWithholdingAccountsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.today = datetime.date.today()
        create_fiscal_year(cls.company, cls.today.year)
        cls.supplier = create_supplier_with_opening(company=cls.company, name="مورّد ربط", opening_balance=0)
        cls.code_sched = {c.code: c for c in seed_tax_codes(cls.company)}["VAT-5-SCHEDULE"]
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف ربط",
            sku="LINK-VAT-1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("200"),
            cost_method="AVG",
        )
        # كود حر: 2105 موجود في دليل الحسابات المبذور، والتست يحتاج حسابًا
        # مخصصًا مربوطًا لا نسخة من الحساب القياسي.
        cls.custom_vat = ChartOfAccount.objects.create(
            company=cls.company,
            code=_free_code(cls.company, "2105"),
            name_ar="ضريبة مدخلات مخصصة",
            kind=ChartOfAccount.Kind.LIABILITY,
        )
        cls.custom_wht = ChartOfAccount.objects.create(
            company=cls.company,
            code=_free_code(cls.company, "2135"),
            name_ar="خصم منبع مخصص",
            kind=ChartOfAccount.Kind.LIABILITY,
        )

    def setUp(self):
        self.product.refresh_from_db()
        self.supplier.refresh_from_db()

    def _invoice(self, number):
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number=number,
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("10"),
            tax_code=self.code_sched,
        )
        return invoice

    def _entry(self, invoice):
        return JournalEntry.objects.get(company=self.company, source_type="purchase_invoice", source_id=str(invoice.pk))

    def _debit_on(self, entry, account_id):
        return sum((line.debit for line in entry.lines.all() if line.account_id == account_id), Decimal("0"))

    def _credit_on(self, entry, account_id):
        return sum((line.credit for line in entry.lines.all() if line.account_id == account_id), Decimal("0"))

    def test_linked_accounts_are_used_when_configured(self):
        settings_row = accounting_settings(self.company)
        settings_row.input_vat_account = self.custom_vat
        settings_row.withholding_tax_account = self.custom_wht
        settings_row.save(update_fields=["input_vat_account", "withholding_tax_account"])

        invoice = self._invoice("PI-LINK-1")
        invoice.wht_amount = Decimal("50")
        invoice.save(update_fields=["wht_amount"])
        post_purchase_invoice(invoice, user=self.user)
        entry = self._entry(invoice)

        self.assertEqual(self._debit_on(entry, self.custom_vat.pk), Decimal("100.00"), "ضريبة المدخلات لم تذهب للربط")
        self.assertEqual(self._debit_on(entry, get_account(self.company, "2100").pk), Decimal("0.00"))
        self.assertEqual(self._credit_on(entry, self.custom_wht.pk), Decimal("50.00"), "الخصم من المنبع لم يذهب للربط")
        self.assertEqual(self._credit_on(entry, get_account(self.company, "2130").pk), Decimal("0.00"))
        debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit, "القيد غير متوازن بعد تغيير حسابات الضريبة")

    def test_standard_codes_remain_the_fallback_without_a_link(self):
        settings_row = accounting_settings(self.company)
        settings_row.input_vat_account = None
        settings_row.withholding_tax_account = None
        settings_row.save(update_fields=["input_vat_account", "withholding_tax_account"])

        invoice = self._invoice("PI-LINK-2")
        invoice.wht_amount = Decimal("50")
        invoice.save(update_fields=["wht_amount"])
        post_purchase_invoice(invoice, user=self.user)
        entry = self._entry(invoice)

        self.assertEqual(self._debit_on(entry, get_account(self.company, "2100").pk), Decimal("100.00"))
        self.assertEqual(self._credit_on(entry, get_account(self.company, "2130").pk), Decimal("50.00"))
