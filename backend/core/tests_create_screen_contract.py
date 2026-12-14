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

from assets.serializers import AssetMovementSerializer
from cheques.serializers import ChequeSerializer
from contracting.serializers import (
    BOQItemSerializer,
    ContractSerializer,
    ProgressBillingSerializer,
    ProjectSerializer,
    SubcontractorCertificateSerializer,
    SubcontractorSerializer,
)
from logistics.serializers import ShipmentSerializer, TripSerializer, VehicleSerializer
from partners.serializers import CustomerSerializer, SupplierSerializer
from price_lists.serializers import PriceListSerializer
from petty_cash.serializers import PettyCashFundCreateSerializer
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
    OpeningStockSerializer,
    ProductSerializer,
    SalesInvoiceSerializer,
    SalesOrderSerializer,
    SalesQuotationSerializer,
    SalesReturnSerializer,
    StockAdjustmentSerializer,
    StockCountSessionSerializer,
    StockTransferSerializer,
)
from restaurant.serializers import MenuItemSerializer, RestaurantOrderSerializer
from treasury.serializers import TreasuryAccountSerializer, TreasuryTransactionSerializer, TreasuryTransferSerializer
from warehouses.serializers import WarehouseTransferSerializer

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


def _method_keys(text, needle):
    """أول كائن حمولة يُمرَّر إلى نداء باسم محدَّد (مثل warehousesApi.createTransfer)."""
    for match in re.finditer(re.escape(needle) + r"\s*\(", text):
        open_paren = match.end() - 1
        close = _matching(text, open_paren, "(", ")")
        body = text[open_paren + 1 : close]
        brace = body.find("{")
        if brace < 0:
            continue
        return _object_keys(text, open_paren + 1 + brace)
    return None


def payload_keys(page, locator):
    """مفاتيح الحمولة التي ترسلها الشاشة.

    locator: ("const", اسم ثابت) أو ("apiPost", نقطة النهاية) أو ("call", اسم نداء).
    """
    text = (PAGES / page).read_text(encoding="utf-8")
    kind, value = locator
    if kind == "const":
        return _const_keys(text, value)
    if kind == "call":
        return _method_keys(text, value)
    return _call_keys(text, value)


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
    # ——— الدفعة الأولى: شاشات إنشاء بفورم حقيقي ———
    ("OpeningStock.tsx", ("apiPost", "/retail/opening-stock/"), OpeningStockSerializer, frozenset()),
    ("Treasury.tsx", ("apiPost", "/treasury/accounts/"), TreasuryAccountSerializer, frozenset()),
    ("Treasury.tsx", ("apiPost", "/treasury/transactions/"), TreasuryTransactionSerializer, frozenset()),
    ("cheques/Cheques.tsx", ("apiPost", "/cheques/cheques/"), ChequeSerializer, frozenset()),
    (
        "warehouses/Transfers.tsx",
        ("call", "warehousesApi.createTransfer"),
        WarehouseTransferSerializer,
        frozenset(),
    ),
    ("assets/Transfers.tsx", ("call", "assetMovementsApi.create"), AssetMovementSerializer, frozenset()),
    (
        "contracting/Certificates.tsx",
        ("const", "payload"),
        SubcontractorCertificateSerializer,
        frozenset(),
    ),
    (
        "petty_cash/PettyCash.tsx",
        ("call", "funds.create"),
        PettyCashFundCreateSerializer,
        frozenset(),
    ),
]


# حقول يقبلها المسلسل ولا ترسلها الشاشة — وكل حقل هنا له سبب مكتوب.
#
# سبب وجود القائمة: المستند كان يُسجَّل ناقصًا بلا أن يشتكي أحد (تسوية مخزون
# بلا نوع، تحويل بلا مخزن، عميل بلا رقم ضريبي). أي حقل قابل للكتابة في
# المسلسل ولا ترسله الشاشة يُفشل الاختبار حتى يُضاف للشاشة أو يُشرح هنا.
# الاستثناء الصامت ممنوع: الاستثناء بلا سبب يُفشل الاختبار، والاستثناء الذي
# صار حرفه للقراءة فقط (أو اختفى) يُفشل الاختبار أيضًا حتى يُحذف.
NOT_SENT = {
    ("Partners.tsx", "CustomerSerializer"): {
        "is_active": "تعطيل/تفعيل العميل إجراء مستقل في القائمة، لا خيار في فورم الإنشاء.",
    },
    ("Partners.tsx", "SupplierSerializer"): {
        "is_active": "تعطيل/تفعيل المورد إجراء مستقل في القائمة، لا خيار في فورم الإنشاء.",
        "confirm_duplicate_name": "يُرسل من نافذة تأكيد تحذير تكرار الاسم بعد رفض الخادم الأول، لا من الحفظ الأول.",
    },
    ("Products.tsx", "ProductSerializer"): {
        "is_active": "تفعيل/تعطيل الصنف إجراء مستقل في القائمة.",
    },
    ("Invoices.tsx", "SalesInvoiceSerializer"): {
        "discount_total": "محسوب من خصومات البنود في الخادم — إرساله يفتح باب تلاعب في الإجمالي.",
        "discount_total_fc": "محسوب بالعملة الأجنبية في الخادم مثل discount_total.",
        "exchange_rate": "يُحدَّد من سعر صرف تاريخ الفاتورة في الخادم، لا يُدخل يدويًا من الشاشة.",
        "payments": "الدفعة مع الفاتورة تُسجَّل من شاشة سند القبض، لا من فورم الفاتورة.",
        "sales_order": "الفاتورة من أمر بيع تُنشأ من مسار الأمر نفسه، لا من فورم الفاتورة الحر.",
    },
    ("SalesOrders.tsx", "SalesOrderSerializer"): {
        "discount_total": "محسوب من خصومات البنود في الخادم.",
        "quotation": "أمر البيع من عرض سعر يُنشأ من مسار عرض السعر.",
    },
    ("SalesReturns.tsx", "SalesReturnSerializer"): {
        "discount_total": "محسوب من خصومات البنود في الخادم.",
    },
    ("Quotations.tsx", "SalesQuotationSerializer"): {
        "discount_total": "محسوب من خصومات البنود في الخادم.",
    },
    ("PurchaseInvoices.tsx", "PurchaseInvoiceSerializer"): {
        "exchange_rate": "يُحدَّد من سعر صرف تاريخ الفاتورة في الخادم، لا يُدخل يدويًا من الشاشة.",
    },
    ("PriceLists.tsx", "PriceListSerializer"): {
        "lines": "بنود القائمة تُضاف بعد حفظ الهيدر من صفحة القائمة نفسها (سعر وسريان لكل بند).",
    },
    ("StockCounts.tsx", "StockCountSessionSerializer"): {
        "lines": "الإنشاء يرسل products (عدّ أعمى بلا كمية دفترية)؛ lines تُستخدم في التعديل بعد بدء الجرد.",
    },
    ("Treasury.tsx", "TreasuryAccountSerializer"): {
        "branch": "فرع الخزينة يُشتق من فرع المستخدم في الخادم.",
        "is_active": "إيقاف/تفعيل الخزينة إجراء مستقل في القائمة.",
    },
    ("cheques/Cheques.tsx", "ChequeSerializer"): {
        "related_invoice_id": "ربط الشيك بالفاتورة يتم من إجراء التوريد/التحصيل، لا عند إنشاء الشيك.",
    },
}


# شاشات الإنشاء المبنية من قالب عام واحد (CrudPage في Stubs.tsx): نقطة النهاية ← المسلسل.
STUB_SCREENS = {
    "/logistics/vehicles/": VehicleSerializer,
    "/logistics/shipments/": ShipmentSerializer,
    "/logistics/trips/": TripSerializer,
    "/contracting/projects/": ProjectSerializer,
    "/contracting/contracts/": ContractSerializer,
    "/contracting/boq-items/": BOQItemSerializer,
    "/contracting/subcontractors/": SubcontractorSerializer,
    "/contracting/billings/": ProgressBillingSerializer,
    "/restaurant/menu-items/": MenuItemSerializer,
    "/restaurant/orders/": RestaurantOrderSerializer,
}


class GenericCrudScreenContractTests(SimpleTestCase):
    """القالب العام CrudPage: حقول الشاشة هي ما يرسله فعليًا مع company."""

    def _stub_fields(self):
        text = (PAGES / "Stubs.tsx").read_text(encoding="utf-8")
        found = {}
        for match in re.finditer(r'endpoint="([^"]+)"', text):
            segment = text[match.end() : match.end() + 3000].split("]}")[0]
            found[match.group(1)] = re.findall(r'key:\s*"([^"]+)"', segment)
        return found

    def test_generic_crud_screens_match_their_serializers(self):
        fields_by_endpoint = self._stub_fields()
        problems = []
        for endpoint, serializer_class in STUB_SCREENS.items():
            keys = fields_by_endpoint.get(endpoint)
            self.assertIsNotNone(keys, f"لم أجد حقول الشاشة العامة لنقطة {endpoint} في Stubs.tsx.")
            serializer = serializer_class()
            required = {name for name, field in serializer.fields.items() if field.required}
            missing = sorted(required - set(keys))
            unknown = sorted(set(keys) - set(serializer.fields))
            if missing or unknown:
                problems.append(f"{endpoint} / {serializer_class.__name__}: مطلوب ناقص {missing} — مجهول {unknown}")
        self.assertEqual(problems, [], "شاشات القالب العام لا تطابق مسلسلاتها:\n" + "\n".join(problems))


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

    def test_every_writable_field_is_sent_or_explained(self):
        """كل حقل قابل للكتابة في المسلسل: ترسله الشاشة أو له سبب مكتوب في NOT_SENT."""
        problems = []
        for page, locator, serializer_class, _extra in SCREENS:
            keys = set(payload_keys(page, locator) or [])
            serializer = serializer_class()
            writable = {name for name, field in serializer.fields.items() if not field.read_only}
            explained = NOT_SENT.get((page, serializer_class.__name__), {})
            unexplained = sorted(writable - keys - set(explained))
            if unexplained:
                problems.append(f"{page} / {serializer_class.__name__}: لا ترسلها الشاشة ولا سبب لها {unexplained}")
            without_reason = sorted(name for name, reason in explained.items() if not str(reason).strip())
            if without_reason:
                problems.append(f"{page} / {serializer_class.__name__}: استثناء بلا سبب {without_reason}")
            stale = sorted(set(explained) - writable)
            if stale:
                problems.append(
                    f"{page} / {serializer_class.__name__}: استثناء لحقل للقراءة فقط أو غير موجود {stale} — احذفه"
                )
        self.assertEqual(problems, [], "حقول يقبلها الخادم ولا ترسلها الشاشة:\n" + "\n".join(problems))

    def test_every_field_the_screen_sends_is_known_to_the_serializer(self):
        problems = []
        for page, locator, serializer_class, extra in SCREENS:
            keys = payload_keys(page, locator) or []
            known = set(serializer_class().fields) | set(extra)
            unknown = sorted(set(keys) - known)
            if unknown:
                problems.append(f"{page} / {serializer_class.__name__}: {unknown}")
        self.assertEqual(problems, [], "حقول ترسلها الشاشة ولا يعرفها المسلسل:\n" + "\n".join(problems))
