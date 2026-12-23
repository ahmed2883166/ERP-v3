"""ورقة فاتورة البيع: الإجمالي المطبوع = إجمالي الفاتورة المخزَّن، بالقرش.

القاعدة الحاكمة للورقة: مجموع سطورها يساوي `invoice.total` كما هو في
قاعدة البيانات — لا ضريبة مرتين ولا قرش فرق. الاختبار يبني فاتورة
بأربعة بنود (خصم بند + خصم مستند + ضريبة 14%) بإجماليات محسوبة من
`retail.services.compute_doc_totals` الحقيقية — نفس الدالة التي تحسب
الفاتورة عند الحفظ — ثم يطابق كل سطر مطبوع بأصله المخزَّن.

بلا قاعدة بيانات: الباني يقرأ حقول كائنات جاهزة، والقاعدة الحسابية
تأتي من دالة الخدمة نفسها لا من نسخة ثانية في الاختبار.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from retail.services import compute_doc_totals

from .documents import build_sales_invoice

CENT = Decimal("0.01")
EGP = SimpleNamespace(code="EGP", name_ar="جنيه مصري", symbol="ج.م")


def _company():
    return SimpleNamespace(
        name="شركة النور للتجارة",
        name_en="Al Nour",
        tax_number="123-456-789",
        phone="040-333-4455",
        email="",
        address="طنطا",
        logo=None,
        country="EG",
        currency=EGP,
        currency_id=1,
    )


def _line(quantity, unit_price, tax_rate="14", discount="0", description="بند"):
    """بند فاتورة بنفس دلالة النموذج: line_total = كمية × سعر − خصم البند."""
    quantity = Decimal(str(quantity))
    unit_price = Decimal(str(unit_price))
    discount = Decimal(str(discount))
    line_total = (quantity * unit_price - discount).quantize(CENT)
    return SimpleNamespace(
        quantity=quantity,
        unit_price=unit_price,
        discount_amount=discount,
        tax_rate=Decimal(str(tax_rate)),
        line_total=line_total,
        description=description,
        product=None,
        product_id=None,
    )


LINES = [
    _line(120, "95.00", description="أسمنت بورتلاندي"),
    _line(3, "38500.00", discount="1000.00", description="حديد تسليح"),
    _line(25, "180.00", description="رمل"),
    _line(1, "2500.00", tax_rate="0", description="نقل"),
]
DOC_DISCOUNT = Decimal("500.00")


def _invoice(lines=LINES, discount=DOC_DISCOUNT):
    """فاتورة بإجماليات محسوبة بالدالة الحقيقية، كما تحفظها الشاشة."""
    subtotal, discount_total, tax_total, total = compute_doc_totals(lines, discount)
    return SimpleNamespace(
        pk=42,
        number="INV-00042",
        invoice_date=date(2026, 12, 18),
        due_date=date(2027, 1, 17),
        status="POSTED",
        get_status_display=lambda: "مرحّلة",
        payment_method="credit",
        customer=SimpleNamespace(name="مؤسسة الأمل للمقاولات", tax_number="987-654-321"),
        customer_id=7,
        branch=SimpleNamespace(name="الفرع الرئيسي", address="طنطا", phone=""),
        currency_id=1,
        exchange_rate=Decimal("1"),
        total_fc=None,
        wht_amount=Decimal("0"),
        subtotal=subtotal,
        discount_total=discount_total,
        tax_total=tax_total,
        total=total,
        lines=SimpleNamespace(all=lambda: list(lines)),
        transport_adjustments=SimpleNamespace(all=lambda: []),
        adjustments=SimpleNamespace(all=lambda: []),
    )


def _build(invoice):
    # رمز الفاتورة الإلكترونية يقرأ سجل الجهة من قاعدة البيانات — لا يخصّ
    # حساب الإجماليات، فيُستبدل هنا بورقة بلا رمز.
    with mock.patch("printing.documents._einvoice_qr", return_value=("", "")):
        return build_sales_invoice(invoice, _company(), "classic")


def _total_of(doc, label):
    for row in doc["totals"]:
        if row["label"] == label:
            return Decimal(row["value"].replace(",", ""))
    raise AssertionError(f"سطر الإجماليات «{label}» غير موجود على الورقة")


class SalesInvoiceSheetTotalsTests(SimpleTestCase):
    def test_line_total_column_is_before_tax(self):
        """عمود «الإجمالي» قبل الضريبة: كمية × سعر − خصم البند، بلا ×(1+ضريبة)."""
        doc = _build(_invoice())
        cells = [row["cells"][5] for row in doc["rows"]]

        self.assertEqual(cells[0], "11,400.00")  # 120 × 95
        self.assertEqual(cells[1], "114,500.00")  # 3 × 38,500 − 1,000
        self.assertEqual(cells[3], "2,500.00")  # بند بلا ضريبة

    def test_subtotal_equals_sum_of_line_column(self):
        invoice = _invoice()
        doc = _build(invoice)
        printed_lines = sum(Decimal(row["cells"][5].replace(",", "")) for row in doc["rows"])

        self.assertEqual(printed_lines, invoice.subtotal)
        self.assertEqual(_total_of(doc, "الإجمالي الفرعي"), invoice.subtotal)

    def test_printed_totals_match_stored_invoice_to_the_piastre(self):
        invoice = _invoice()
        doc = _build(invoice)

        self.assertEqual(_total_of(doc, "الخصم"), invoice.discount_total)
        self.assertEqual(_total_of(doc, "الضريبة"), invoice.tax_total)
        self.assertEqual(_total_of(doc, "الإجمالي"), invoice.total)
        # والترتيب المحاسبي: فرعي − خصم + ضريبة = الإجمالي (بلا ضريبة مرتين).
        self.assertEqual(
            _total_of(doc, "الإجمالي الفرعي") - _total_of(doc, "الخصم") + _total_of(doc, "الضريبة"),
            _total_of(doc, "الإجمالي"),
        )

    def test_amount_in_words_matches_printed_total(self):
        invoice = _invoice()
        doc = _build(invoice)

        self.assertTrue(doc["amount_in_words"])
        self.assertEqual(_total_of(doc, "الإجمالي"), invoice.total)

    def test_tax_is_computed_on_net_after_document_discount(self):
        """الضريبة على صافي البند بعد حصته من خصم المستند، لا على الإجمالي."""
        invoice = _invoice()
        doc = _build(invoice)

        self.assertLess(_total_of(doc, "الضريبة"), (invoice.subtotal * Decimal("0.14")).quantize(CENT))
        self.assertEqual(_total_of(doc, "الإجمالي"), invoice.total)

    def test_document_without_discount_still_balances(self):
        invoice = _invoice(discount=Decimal("0"))
        doc = _build(invoice)

        self.assertEqual(_total_of(doc, "الخصم"), Decimal("0.00"))
        self.assertEqual(_total_of(doc, "الإجمالي"), invoice.total)
