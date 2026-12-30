"""٣٠ ديسمبر — ضريبة فاتورة البيع والمرتجع والدفعات المقدمة على الحساب المربوط.

العيب (دفعة ٢١٠٠، تقرير مراجعة ٢٩/١٢): `retail.services` كانت تُقيّد ضريبة
المخرجات على ٢١٠٠ المحفور في سبعة مسارات (فاتورة بيع، مرتجع، قبض دفعة
مقدمة، تخصيصها، ردّها)، بينما إقرار الضريبة يُقرأ من ربط الشركة
(`input_vat_account`). شركة ربطت ضريبتها على حساب آخر كانت ضريبة مبيعاتها
تُرحّل على حساب لا يقرأه الإقرار.

القاعدة: `vat_account(company)` — الربط أولًا، و٢١٠٠ سقوط أخير.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings, ChartOfAccount, JournalEntry
from accounting.services import get_account
from core.services import create_fiscal_year
from partners.models import Customer
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import compute_invoice_totals, post_sales_invoice
from retail.tests import make_company


class RetailVatLinkTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        create_fiscal_year(cls.company, datetime.date.today().year)
        cls.customer = Customer.objects.create(company=cls.company, name="عميل ضريبة")
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف ضريبة",
            sku="VAT-1",
            sale_price=Decimal("100"),
            purchase_price=Decimal("50"),
            tax_rate=Decimal("14"),
        )
        receive_stock(
            company=cls.company,
            branch=cls.branch,
            product=cls.product,
            quantity=Decimal("10"),
            unit_cost=Decimal("50"),
        )

    def _link_vat(self):
        account = ChartOfAccount.objects.create(
            company=self.company, code="2196", name_ar="ضريبة مبيعات مربوطة", kind=ChartOfAccount.Kind.LIABILITY
        )
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.input_vat_account = account
        settings_row.save(update_fields=["input_vat_account"])
        return account

    def _invoice(self):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("14"),
        )
        # الإجماليات (ومنها الضريبة) تُحسب بالخدمة لا بالحفظ المباشر.
        compute_invoice_totals(invoice)
        invoice.save()
        return invoice

    def _rows(self, invoice):
        entry = JournalEntry.objects.get(company=self.company, source_type="sales_invoice", source_id=str(invoice.pk))
        return {line.account.code: (line.debit, line.credit) for line in entry.lines.select_related("account")}

    def test_sales_invoice_tax_goes_to_the_linked_vat_account(self):
        self._link_vat()
        invoice = self._invoice()

        post_sales_invoice(invoice, created_by=self.user)

        rows = self._rows(invoice)
        self.assertEqual(rows.get("2196"), (Decimal("0.00"), Decimal("14.00")))
        self.assertNotIn("2100", rows)

    def test_sales_invoice_tax_falls_back_to_2100_without_a_link(self):
        invoice = self._invoice()

        post_sales_invoice(invoice, created_by=self.user)

        rows = self._rows(invoice)
        self.assertEqual(rows.get("2100"), (Decimal("0.00"), Decimal("14.00")))
        self.assertEqual(get_account(self.company, "2100").code, "2100")
