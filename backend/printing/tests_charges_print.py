"""طباعة بنود الإضافة والخصم على فاتورة البيع.

الورقة تحمل بنود الإضافة/الخصم سطورًا مستقلة (الاسم، النوع، المبلغ، الضريبة)
بعد جدول الأصناف وقبل الإجماليات، ويساوي مجموع سطورها الإجمالي المطبوع
بالحرف: الإجمالي الفرعي للأصناف + صافي البنود − الخصم + الضريبة = الإجمالي.
فاتورة بلا بنود لا يُطبع لها القسم أصلًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from core.services import get_or_create_currency
from logistics.models import TransportInvoiceAdjustment, TransportInvoiceAdjustmentItem
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, SalesInvoiceAdjustmentItem
from retail.services import compute_invoice_totals
from retail.tests import make_company

URL = "/api/printing/documents/sales_invoice/{pk}/"

TOTALS_FIELDS = (
    "subtotal",
    "discount_total",
    "tax_total",
    "total",
    "subtotal_fc",
    "discount_total_fc",
    "tax_total_fc",
    "total_fc",
    "wht_amount",
    "wht_amount_fc",
)


def money(text: str) -> Decimal:
    """قيمة السطر المطبوع («1,442.00») كرقم للمقارنة."""
    return Decimal(text.replace(",", ""))


class SalesInvoiceChargesPrintTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل الطباعة", opening_balance=0)
        cls.service = Product.objects.create(
            company=cls.company, name="خدمة", sku="PRN1", sale_price=Decimal("10000"), is_service=True
        )
        cls.add_item = SalesInvoiceAdjustmentItem.objects.create(
            company=cls.company,
            customer=cls.customer,
            name="نقل إضافي",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("500"),
            account=get_account(cls.company, "4200"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        cls.ded_item = SalesInvoiceAdjustmentItem.objects.create(
            company=cls.company,
            customer=cls.customer,
            name="خصم عميل",
            kind="DEDUCTION",
            calc_type="PERCENT",
            value=Decimal("2"),
            account=get_account(cls.company, "6100"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        cls.transport_item = TransportInvoiceAdjustmentItem.objects.create(
            company=cls.company,
            customer=cls.customer,
            name="تحميل إضافي",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("300"),
            account=get_account(cls.company, "4200"),
            tax_rate=Decimal("0"),
        )
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, adjustments="default", **extra):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.service.pk, "quantity": "1", "price": "10000", "tax_rate": "14"}],
        }
        body.update(extra)
        if adjustments != "default":
            body["adjustments"] = adjustments
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _print(self, invoice_id):
        resp = self.client.get(URL.format(pk=invoice_id), {"company": self.company.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    @staticmethod
    def _totals(doc):
        return {row["label"]: money(row["value"]) for row in doc["totals"]}

    def test_invoice_with_charges_prints_each_charge_and_reconciles(self):
        invoice = self._create()
        doc = self._print(invoice["id"])

        self.assertEqual(
            [
                (c["name"], c["kind"], c["kind_label"], c["percent"], c["amount"], c["tax_rate"], c["tax_amount"])
                for c in doc["charges"]
            ],
            [
                # إضافة مقطوعة: بلا نسبة. خصم نسبي 2%: النسبة تُطبع كما حُسبت.
                ("نقل إضافي", "ADDITION", "إضافة", "", "500.00", "14", "70.00"),
                ("خصم عميل", "DEDUCTION", "خصم", "2", "-200.00", "14", "-28.00"),
            ],
        )
        totals = self._totals(doc)
        # 10,000 أصناف + 500 إضافة − 200 خصم = 10,300؛ الضريبة 1,400 + 70 − 28 = 1,442.
        self.assertEqual(totals["الإجمالي الفرعي للأصناف"], Decimal("10000.00"))
        self.assertEqual(totals["صافي الإضافات والخصومات"], Decimal("300.00"))
        self.assertEqual(totals["الضريبة"], Decimal("1442.00"))
        self.assertEqual(totals["الإجمالي"], Decimal("11742.00"))
        # مجموع سطور الورقة = الإجمالي المطبوع بالحرف.
        self.assertEqual(
            totals["الإجمالي الفرعي للأصناف"] + totals["صافي الإضافات والخصومات"] - totals["الخصم"] + totals["الضريبة"],
            totals["الإجمالي"],
        )
        # ويساوي الإجمالي المحفوظ على المستند نفسه.
        self.assertEqual(totals["الإجمالي"], Decimal(invoice["total"]))
        self.assertEqual(
            totals["الإجمالي الفرعي للأصناف"] + totals["صافي الإضافات والخصومات"], Decimal(invoice["subtotal"])
        )

    def test_percent_is_snapshotted_and_survives_definition_change(self):
        """تغيير تعريف البند بعد التطبيق لا يغيّر ورقة فاتورة قديمة."""
        invoice = self._create()
        self.ded_item.value = Decimal("5")
        self.ded_item.name = "خصم متغيّر"
        self.ded_item.save()

        doc = self._print(invoice["id"])
        deduction = next(c for c in doc["charges"] if c["kind"] == "DEDUCTION")
        self.assertEqual((deduction["name"], deduction["percent"], deduction["amount"]), ("خصم عميل", "2", "-200.00"))

    def test_invoice_without_charges_has_no_charge_section(self):
        invoice = self._create(adjustments=[])
        doc = self._print(invoice["id"])

        self.assertEqual(doc["charges"], [])
        totals = self._totals(doc)
        self.assertNotIn("صافي الإضافات والخصومات", totals)
        # بلا بنود يبقى السطر كما هو اليوم: «الإجمالي الفرعي».
        self.assertEqual(totals["الإجمالي الفرعي"], Decimal("10000.00"))
        self.assertEqual(totals["الإجمالي"], Decimal("11400.00"))

    def test_foreign_currency_charges_print_in_invoice_currency(self):
        usd = get_or_create_currency("USD")
        invoice = self._create(
            adjustments=[{"item": self.add_item.pk, "amount": "10"}],
            currency=usd.pk,
            exchange_rate="50",
            lines=[{"product": self.service.pk, "quantity": "1", "price": "100", "tax_rate": "0"}],
            # سعر ١٠٠ مقابل قائمة ١٠٠٠٠ = فرق يدوي يحتاج سببًا مكتوبًا.
            manual_price_discount_reason="سعر خاص بعقد صيانة بعملة أجنبية",
        )
        doc = self._print(invoice["id"])

        self.assertEqual(doc["currency"]["code"], "USD")
        self.assertEqual(
            [(c["name"], c["amount"], c["tax_amount"]) for c in doc["charges"]], [("نقل إضافي", "10.00", "1.40")]
        )
        totals = self._totals(doc)
        # الورقة بعملة الفاتورة: 100 + 10، الضريبة 1.40، الإجمالي 111.40.
        self.assertEqual(totals["الإجمالي الفرعي للأصناف"], Decimal("100.00"))
        self.assertEqual(totals["صافي الإضافات والخصومات"], Decimal("10.00"))
        self.assertEqual(totals["الإجمالي"], Decimal("111.40"))
        self.assertEqual(totals["الإجمالي بالأساسي"], Decimal("5570.00"))
        self.assertEqual(
            totals["الإجمالي الفرعي للأصناف"] + totals["صافي الإضافات والخصومات"] - totals["الخصم"] + totals["الضريبة"],
            totals["الإجمالي"],
        )

    def test_transport_charge_prints_as_its_own_line(self):
        invoice = self._create(adjustments=[])
        obj = SalesInvoice.objects.get(pk=invoice["id"])
        TransportInvoiceAdjustment.objects.create(
            invoice=obj,
            item=self.transport_item,
            name="تحميل إضافي",
            kind="ADDITION",
            amount=Decimal("300"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("0"),
        )
        compute_invoice_totals(obj)
        obj.save(update_fields=TOTALS_FIELDS)

        doc = self._print(obj.pk)
        self.assertEqual(
            [(c["name"], c["kind_label"], c["amount"]) for c in doc["charges"]], [("تحميل إضافي", "إضافة", "300.00")]
        )
        totals = self._totals(doc)
        self.assertEqual(totals["الإجمالي الفرعي للأصناف"], Decimal("10000.00"))
        self.assertEqual(totals["صافي الإضافات والخصومات"], Decimal("300.00"))
        self.assertEqual(totals["الإجمالي"], Decimal("11700.00"))
