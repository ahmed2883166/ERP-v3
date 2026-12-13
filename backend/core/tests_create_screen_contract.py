"""عقد شاشة الإنشاء: مطابقة ما ترسله الشاشة مع ما يقبله المسلسل.

العيبان اللذان وقفا العمل (شركة للقراءة فقط تُرسل مع كل حفظ، ثم
`invoice_date` و`sku` مطلوبين في الخادم بلا خانة في الشاشة) لم يمسكهما أي
اختبار: اختبارات الخادم تبني الحمولة بنفسها، واختبارات الشاشة تبنيها بنفسها
كذلك. الاختبار هنا يقرأ الشاشة نفسها — مصدر الحقيقة لما يُرسل فعلًا — ويقارنها
بالمسلسل:

- كل حقل مطلوب في المسلسل لازم يكون في حمولة الشاشة.
- كل حقل ترسله الشاشة لازم يكون معروفًا للمسلسل (أو في المستثنى الصريح).

فمن يضيف حقلًا مطلوبًا في الخادم ولا يضيفه للشاشة (أو يرسل حقلًا لا يعرفه
الخادم) يفشل الاختبار ويسمّي الشاشة والحقل.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from partners.serializers import CustomerSerializer, SupplierSerializer
from price_lists.serializers import PriceListSerializer
from purchasing.serializers import (
    PurchaseInvoiceSerializer,
    PurchaseOrderSerializer,
    PurchaseReturnSerializer,
    SupplierAdvanceSerializer,
    SupplierPaymentSerializer,
    SupplierRFQSerializer,
)
from retail.serializers import (
    CustomerAdvanceSerializer,
    CustomerReceiptSerializer,
    DeliveryNoteSerializer,
    InventoryValuationAssessmentSerializer,
    ProductSerializer,
    SalesInvoiceSerializer,
    SalesOrderSerializer,
    SalesQuotationSerializer,
    SalesReturnSerializer,
    StockAdjustmentSerializer,
    StockCountSessionSerializer,
    StockTransferSerializer,
)
from treasury.serializers import TreasuryTransferSerializer

PAGES = Path(settings.BASE_DIR).parent / "frontend" / "src" / "pages"


def _matching(text, start, opener, closer):
    depth = 0
    i = start
    while i < len(text):
        char = text[i]
        if char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return i
        elif char in "\"'`":
            quote = char
            i += 1
            while i < len(text):
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    break
                i += 1
        i += 1
    return -1


def _skip_value(text, i, end):
    depth = 0
    while i < end:
        char = text[i]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char in "\"'`":
            quote = char
            i += 1
            while i < end:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    break
                i += 1
        elif char == "," and depth == 0:
            return i
        i += 1
    return i


def _object_keys(text, brace):
    end = _matching(text, brace, "{", "}")
    if end < 0:
        return []
    keys = []
    depth = 0
    i = brace + 1
    while i < end:
        char = text[i]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char in "\"'`":
            quote = char
            i += 1
            while i < end:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    break
                i += 1
        elif depth == 0 and re.match(r"[A-Za-z_$]", char):
            ident = re.match(r"[A-Za-z_$][\w$]*", text[i:]).group(0)
            after = i + len(ident)
            probe = after
            while probe < end and text[probe] in " \t\r\n":
                probe += 1
            if probe < end and text[probe] == ":":
                keys.append(ident)
                i = _skip_value(text, probe + 1, end)
                continue
            if probe < end and text[probe] in ",}":
                keys.append(ident)
            i = after - 1
        i += 1
    return keys


def _const_keys(text, name):
    pattern = rf"(?:const|let|var)\s+{re.escape(name)}\b[^=]*=\s*"
    for match in re.finditer(pattern, text):
        position = match.end()
        if position < len(text) and text[position] == "{":
            return _object_keys(text, position)
    return None


def _call_keys(text, endpoint):
    for match in re.finditer(r"apiPost(?:<[^(]*?>)?\s*\(", text):
        open_paren = match.end() - 1
        close = _matching(text, open_paren, "(", ")")
        body = text[open_paren + 1 : close]
        first = body.split(",", 1)[0].strip()
        if not (first.startswith('"') and first.strip('"') == endpoint):
            continue
        brace = body.find("{")
        if brace < 0:
            continue
        return _object_keys(text, open_paren + 1 + brace)
    return None


def payload_keys(page, locator):
    """مفاتيح الحمولة التي ترسلها الشاشة: ثابت مسمّى أو نداء apiPost مباشرة."""
    text = (PAGES / page).read_text(encoding="utf-8")
    kind, value = locator
    return _const_keys(text, value) if kind == "const" else _call_keys(text, value)


# (ملف الشاشة، مكان الحمولة، المسلسل، حقول زائدة مشروعة)
SCREENS = [
    ("Partners.tsx", ("const", "payload"), CustomerSerializer, frozenset()),
    (
        "Partners.tsx",
        ("const", "payload"),
        SupplierSerializer,
        frozenset({"credit_limit", "discount_percent", "discount_fixed"}),
    ),
    ("Products.tsx", ("const", "payload"), ProductSerializer, frozenset()),
    ("Invoices.tsx", ("apiPost", "/retail/invoices/"), SalesInvoiceSerializer, frozenset()),
    ("SalesOrders.tsx", ("apiPost", "/retail/orders/"), SalesOrderSerializer, frozenset()),
    ("SalesReturns.tsx", ("apiPost", "/retail/returns/"), SalesReturnSerializer, frozenset()),
    ("Quotations.tsx", ("apiPost", "/retail/quotations/"), SalesQuotationSerializer, frozenset()),
    ("PurchaseInvoices.tsx", ("apiPost", "/purchasing/invoices/"), PurchaseInvoiceSerializer, frozenset()),
    ("PurchaseOrders.tsx", ("apiPost", "/purchasing/orders/"), PurchaseOrderSerializer, frozenset()),
    ("PurchaseReturns.tsx", ("apiPost", "/purchasing/returns/"), PurchaseReturnSerializer, frozenset()),
    ("SupplierPayments.tsx", ("apiPost", "/purchasing/payments/"), SupplierPaymentSerializer, frozenset()),
    ("CustomerReceipts.tsx", ("apiPost", "/retail/customer-receipts/"), CustomerReceiptSerializer, frozenset()),
    ("Adjustments.tsx", ("apiPost", "/retail/adjustments/"), StockAdjustmentSerializer, frozenset()),
    ("Transfers.tsx", ("apiPost", "/retail/transfers/"), StockTransferSerializer, frozenset()),
    ("DeliveryNotes.tsx", ("apiPost", "/retail/delivery-notes/"), DeliveryNoteSerializer, frozenset()),
    ("PriceLists.tsx", ("const", "body"), PriceListSerializer, frozenset()),
    ("Treasury.tsx", ("apiPost", "/treasury/transfers/"), TreasuryTransferSerializer, frozenset()),
    ("CustomerAdvances.tsx", ("apiPost", "/retail/customer-advances/"), CustomerAdvanceSerializer, frozenset()),
    ("SupplierAdvances.tsx", ("apiPost", "/purchasing/supplier-advances/"), SupplierAdvanceSerializer, frozenset()),
    (
        "InventoryNrv.tsx",
        ("apiPost", "/retail/nrv-assessments/"),
        InventoryValuationAssessmentSerializer,
        frozenset(),
    ),
    ("StockCounts.tsx", ("apiPost", "/retail/stock-counts/"), StockCountSessionSerializer, frozenset()),
    ("RFQs.tsx", ("apiPost", "/purchasing/rfqs/"), SupplierRFQSerializer, frozenset()),
]


class CreateScreenContractTests(SimpleTestCase):
    def test_every_required_serializer_field_is_sent_by_the_screen(self):
        problems = []
        for page, locator, serializer_class, _extra in SCREENS:
            keys = payload_keys(page, locator)
            self.assertIsNotNone(keys, f"لم أجد حمولة الإنشاء في {page} — تغيّرت الشاشة، حدّث الاختبار.")
            serializer = serializer_class()
            required = {name for name, field in serializer.fields.items() if field.required}
            missing = sorted(required - set(keys))
            if missing:
                problems.append(f"{page} / {serializer_class.__name__}: {missing}")
        self.assertEqual(problems, [], "حقول مطلوبة في الخادم ولا ترسلها الشاشة:\n" + "\n".join(problems))

    def test_every_field_the_screen_sends_is_known_to_the_serializer(self):
        problems = []
        for page, locator, serializer_class, extra in SCREENS:
            keys = payload_keys(page, locator) or []
            known = set(serializer_class().fields) | set(extra)
            unknown = sorted(set(keys) - known)
            if unknown:
                problems.append(f"{page} / {serializer_class.__name__}: {unknown}")
        self.assertEqual(problems, [], "حقول ترسلها الشاشة ولا يعرفها المسلسل:\n" + "\n".join(problems))
