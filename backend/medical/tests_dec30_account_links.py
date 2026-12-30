"""٣٠ ديسمبر — حسابات القطاع الطبي من ربط الشركة وحساب الصنف.

العيب (تقرير مراجعة ٢٩/١٢، الصف ٨): `medical.services._accounts` كانت
تحمل ١٢٠٠/٥٠٠٠/٢١٠٠ محفورة:
  - ١٢٠٠/٥٠٠٠: صرف الروشتة كان يقيد إجمالي التكلفة على ٥٠٠٠/١٢٠٠ مهما
    كان حساب الصنف أو فئته، فصنف في فئة «مخزون مواد طبية» بحساب مخصص
    تذهب تكلفته إلى الجذر — COGS أقل والمخزون المخصص صفر.
  - ٢١٠٠: ضريبة فاتورة الزيارة كانت تُقيَّد على ٢١٠٠ رغم وجود
    `input_vat_account` في إعدادات المحاسبة.

القاعدة المطبقة: الربط أولًا (الربط ← الكود القياسي)، وحساب الصنف
(منتج ← فئة ← ١٢٠٠/٥٠٠٠) في مسار التكلفة.
"""

from decimal import Decimal

from accounting.models import AccountingSettings, ChartOfAccount, JournalEntry
from accounting.services import get_account
from medical.models import MedicalInvoiceAdjustmentItem, VisitInvoice
from medical.services import _accounts, dispense_prescription, post_visit_invoice, reverse_visit_invoice
from medical.tests import MedicalBase


def entry_lines(company, source_type, source_id):
    """سطور قيد مصدره معروف كـ{كود الحساب: (مدين، دائن)}."""
    entry = JournalEntry.objects.get(company=company, source_type=source_type, source_id=str(source_id))
    return {line.account.code: (line.debit, line.credit) for line in entry.lines.select_related("account")}


class MedicalAccountLinkTests(MedicalBase):
    def setUp(self):
        super().setUp()
        self.custom_inventory = ChartOfAccount.objects.create(
            company=self.company,
            code="1299",
            name_ar="مخزون مواد طبية",
            kind=ChartOfAccount.Kind.ASSET,
        )
        self.custom_cogs = ChartOfAccount.objects.create(
            company=self.company,
            code="5099",
            name_ar="تكلفة أدوية مصروفة",
            kind=ChartOfAccount.Kind.EXPENSE,
        )
        self.custom_vat = ChartOfAccount.objects.create(
            company=self.company,
            code="2199",
            name_ar="ضريبة قيمة مضافة مربوطة",
            kind=ChartOfAccount.Kind.LIABILITY,
        )

    def _product_with_accounts(self, sku="MED-CUSTOM"):
        product = self._make_product(sku=sku, cost="50")
        product.inventory_account = self.custom_inventory
        product.cogs_account = self.custom_cogs
        product.save(update_fields=["inventory_account", "cogs_account"])
        return product

    def _link_vat(self, account):
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.input_vat_account = account
        settings_row.save(update_fields=["input_vat_account"])

    def test_dispense_charges_the_product_cost_and_inventory_accounts(self):
        """دواء بحسابي مخزون وتكلفة مخصصين: القيد عليهما لا على ١٢٠٠/٥٠٠٠."""
        visit = self._make_visit()
        product = self._product_with_accounts()
        rx = self._make_prescription(visit["id"], product, qty="2")

        dispense_prescription(rx["id"], company=self.company, actor=self.user)

        lines = entry_lines(self.company, "prescription_dispense", rx["id"])
        self.assertEqual(lines.get("5099"), (Decimal("100.00"), Decimal("0.00")))
        self.assertEqual(lines.get("1299"), (Decimal("0.00"), Decimal("100.00")))
        self.assertNotIn("5000", lines)
        self.assertNotIn("1200", lines)

    def test_dispense_without_product_mapping_keeps_the_standard_codes(self):
        """صنف بلا حساب مخصص: السقوط على ٥٠٠٠/١٢٠٠ كما كان — بلا تغيير سلوك."""
        visit = self._make_visit()
        product = self._make_product(sku="MED-PLAIN", cost="50")
        rx = self._make_prescription(visit["id"], product, qty="2")

        dispense_prescription(rx["id"], company=self.company, actor=self.user)

        lines = entry_lines(self.company, "prescription_dispense", rx["id"])
        self.assertEqual(lines.get("5000"), (Decimal("100.00"), Decimal("0.00")))
        self.assertEqual(lines.get("1200"), (Decimal("0.00"), Decimal("100.00")))

    def _taxed_invoice(self):
        """فاتورة زيارة بضريبة ١٤٪ من بند إضافة مرن (٢٠٠ ← ضريبة ٢٨)."""
        MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient_id=self.patient["id"],
            name="مستلزمات",
            kind=MedicalInvoiceAdjustmentItem.Kind.ADDITION,
            calc_type=MedicalInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("200"),
            account=get_account(self.company, "4310"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="200")
        row = VisitInvoice.objects.get(pk=invoice["id"])
        self.assertEqual(row.tax_total, Decimal("28.00"))
        post_visit_invoice(row.pk, company=self.company, actor=self.user)
        return row

    def test_visit_invoice_tax_uses_the_linked_vat_account(self):
        """ضريبة الفاتورة على الحساب المربوط، و٢١٠٠ يبقى صفرًا."""
        self._link_vat(self.custom_vat)
        row = self._taxed_invoice()

        lines = entry_lines(self.company, "visit_invoice", row.pk)
        self.assertEqual(lines.get("2199"), (Decimal("0.00"), Decimal("28.00")))
        self.assertNotIn("2100", lines)

    def test_visit_invoice_tax_falls_back_to_2100_without_a_link(self):
        row = self._taxed_invoice()

        lines = entry_lines(self.company, "visit_invoice", row.pk)
        self.assertEqual(lines.get("2100"), (Decimal("0.00"), Decimal("28.00")))

    def test_medicine_writeoff_credits_the_product_cogs_account(self):
        """شطب الدواء المصروف بعد عكس الفاتورة يعكس تكلفة الصنف لا ٥٠٠٠."""
        visit = self._make_visit()
        product = self._product_with_accounts(sku="MED-WRITEOFF")
        rx = self._make_prescription(visit["id"], product, qty="2")
        dispense_prescription(rx["id"], company=self.company, actor=self.user)
        invoice = self._make_invoice(visit["id"], fee="200")
        post_visit_invoice(invoice["id"], company=self.company, actor=self.user)

        reverse_visit_invoice(
            invoice["id"],
            company=self.company,
            actor=self.user,
            write_off_dispensed_medicine=True,
            write_off_reason="اختبار عكس فاتورة بعد الصرف",
        )

        lines = entry_lines(self.company, "medicine_writeoff", visit["id"])
        self.assertEqual(lines.get("5700"), (Decimal("100.00"), Decimal("0.00")))
        self.assertEqual(lines.get("5099"), (Decimal("0.00"), Decimal("100.00")))
        self.assertNotIn("5000", lines)

    def test_accounts_helper_reads_the_vat_link(self):
        """`_accounts` مصدر واحد: الربط، وإلا ٢١٠٠."""
        self.assertEqual(_accounts(self.company)["tax"].pk, get_account(self.company, "2100").pk)
        self._link_vat(self.custom_vat)
        self.assertEqual(_accounts(self.company)["tax"].pk, self.custom_vat.pk)
