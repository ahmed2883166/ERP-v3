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
from cheques.serializers import ChequeCreateSerializer
from contracting.serializers import (
    BOQItemSerializer,
    ContractSerializer,
    ContractingInvoiceAdjustmentItemSerializer,
    ProgressBillingSerializer,
    ProjectSerializer,
    SubcontractorCertificateSerializer,
    SubcontractorSerializer,
)
from logistics.serializers import (
    DriverCustodySerializer,
    DriverSerializer,
    OwnerAdvanceSerializer,
    OwnerClaimSerializer,
    ShipmentSerializer,
    TransportInvoiceAdjustmentItemSerializer,
    TripExpenseSerializer,
    TripSerializer,
    VehicleSerializer,
    WaybillExtraChargeSerializer,
    WaybillSerializer,
    OwnerSettlementCreateSerializer,
    InsuranceReleaseCreateSerializer,
)
from partners.serializers import (
    CustomerSerializer,
    PaymentTermSerializer,
    SupplierSerializer,
)
from price_lists.serializers import PriceListSerializer
from petty_cash.serializers import PettyCashFundCreateSerializer
from purchasing.serializers import (
    BranchPurchasePolicySerializer,
    GoodsReceiptNoteSerializer,
    PurchaseInvoiceSerializer,
    PurchaseOrderSerializer,
    PurchaseReturnSerializer,
    SupplierAdvanceSerializer,
    SupplierPaymentSerializer,
    SupplierQuoteSerializer,
    SupplierRFQSerializer,
)
from retail.serializers import (
    CustomerAdvanceSerializer,
    CustomerReceiptSerializer,
    DeliveryNoteSerializer,
    InventoryValuationAssessmentSerializer,
    OpeningStockSerializer,
    PosSessionSerializer,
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
from treasury.serializers import (
    TreasuryAccountSerializer,
    TreasuryFxTransactionSerializer,
    TreasuryTransactionCreateSerializer,
    TreasuryTransferCreateSerializer,
    TreasuryFxCreateSerializer,
)
from warehouses.serializers import WarehouseTransferSerializer

from accounting.serializers import (
    JournalEntrySerializer,
)

from approvals.serializers import (
    FinancialApprovalRequestSerializer,
)

from backup.serializers import (
    BackupScheduleSerializer,
)

from core.serializers import (
    BranchSerializer,
)

from currency.serializers import (
    ExchangeRateSerializer,
)

from hr.serializers import (
    BonusLineSerializer,
    BonusRunSerializer,
    BusinessTripSerializer,
    EmployeeBonusSerializer,
    EmployeeDisciplinarySerializer,
    EndOfServiceSettlementSerializer,
    RecruitmentCandidateSerializer,
    RecruitmentRequestSerializer,
    SalaryIncreaseDecisionSerializer,
)

from services.serializers import (
    ServiceContractSerializer,
    ServiceOrderSerializer,
    ServiceWorkOrderMaterialSerializer,
)

from tax.serializers import (
    TaxCodeSerializer,
    VatReturnSerializer,
    WithholdingTaxRateSerializer,
)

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


def _state_keys(text, name, position, depth=0):
    """مفاتيح كائن حالة مُهيّأ في الشاشة (`useState({...})` أو `const x = {...}`).

    الشاشات التي تبني الحمولة بـ`{...form}` لا يمكن قراءة مفاتيحها من الكائن
    وحده؛ تُقرأ من تهيئة الحالة. تُختار التهيئة الأقرب قبل موضع الحمولة، لأن
    الصفحة الواحدة قد تحمل أكثر من حالة بالاسم نفسه في مكوّنات مختلفة.
    """
    if depth > 3:
        return []
    best = None
    for pattern in (
        r"useState<[^>]*>\(\s*\{",
        r"useState\(\s*\{",
        rf"(?:const|let|var)\s+{re.escape(name)}\s*(?::[^=]+)?=\s*\{{",
    ):
        for match in re.finditer(pattern, text):
            if match.start() >= position:
                continue
            line_start = text.rfind("\n", 0, match.start())
            head = text[line_start : match.start()]
            if "useState" in pattern and f"[{name}" not in head and f", {name}" not in head:
                continue
            if best is None or match.start() > best:
                best = match.start()
    if best is None:
        return []
    brace = text.index("{", best)
    return _object_keys(text, brace, depth + 1)


def _object_keys(text, brace, depth=0):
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
        elif depth == 0 and text[i : i + 3] == "...":
            spread = re.match(r"\.\.\.\s*([A-Za-z_$][\w$]*)", text[i:])
            if spread:
                keys.extend(_state_keys(text, spread.group(1), brace, depth + 1))
                i += len(spread.group(0)) - 1
                i += 1
                continue
            i += 1
            continue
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


def _var_keys(text, name, position):
    """مفاتيح كائن متغيّر معرَّف قبل الاستخدام (`const payload = {...}`).

    الحمولة تُبنى أحيانًا في متغيّر ثم تُمرَّر للنداء؛ تُقرأ من تعريفه الأقرب
    قبل موضع النداء.
    """
    best = None
    pattern = rf"(?:const|let|var)\s+{re.escape(name)}\s*(?::[^=]+)?=\s*\{{"
    for match in re.finditer(pattern, text):
        if match.start() >= position:
            continue
        if best is None or match.start() > best:
            best = match.start()
    if best is None:
        return None
    brace = text.index("{", best)
    return _object_keys(text, brace)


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
        rest = body.split(",", 1)[1].strip() if "," in body else ""
        if rest and not rest.startswith("{"):
            name = re.match(r"([A-Za-z_$][\w$]*)", rest)
            if name:
                return _var_keys(text, name.group(1), open_paren)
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


def _state_object_keys(text, name):
    """مفاتيح كائن حالة: `const [name, setX] = useState<Row>({...})`."""
    pattern = rf"const\s*\[\s*{re.escape(name)}\s*,\s*\w+\s*\]\s*=\s*useState[^(]*\(\s*\{{"
    match = re.search(pattern, text)
    if match is None:
        return set()
    brace = text.index("{", match.end() - 1)
    return set(_object_keys(text, brace))


def _factory_keys(text, name):
    """مفاتيح حمولة تُبنى في دالة (`const payload = () => ({...})`).

    الدالة تُعيد كائنًا صريحًا، وأحيانًا تنشر فوقه كائن الحالة (`...vehicle`).
    تُقرأ مفاتيح الكائن المُعاد، وتُضاف مفاتيح كائن الحالة المنشور، ومفاتيح
    الحالة التي تُمرَّر كوسيط في مواضع نداء الدالة (`buildPayload(form)`).
    """
    match = re.search(rf"(?:const|let|var)\s+{re.escape(name)}\s*=\s*(?:\([^)]*\)|\w+)\s*=>\s*\(?\s*\{{", text)
    if match is None:
        match = re.search(rf"function\s+{re.escape(name)}\s*\([^)]*\)\s*\{{\s*return\s*\{{", text)
    if match is None:
        return None
    brace = text.index("{", match.end() - 1)
    close = _matching(text, brace, "{", "}")
    body = text[brace:close]
    keys = set(_object_keys(text, brace))
    for spread in re.finditer(r"\.\.\.\s*([A-Za-z_$][\w$]*)", body):
        keys |= _state_object_keys(text, spread.group(1))
    for call in re.finditer(rf"{re.escape(name)}\s*\(\s*([A-Za-z_$][\w$]*)\s*\)", text):
        keys |= _state_object_keys(text, call.group(1))
    return sorted(keys)


def payload_keys(page, locator):
    """مفاتيح الحمولة التي ترسلها الشاشة.

    locator: ("const", اسم ثابت) أو ("apiPost", نقطة النهاية) أو ("call", اسم نداء)
    أو ("factory", اسم دالة تبني الحمولة وتعيدها).
    """
    text = (PAGES / page).read_text(encoding="utf-8")
    kind, value = locator
    if kind == "const":
        return _const_keys(text, value)
    if kind == "call":
        return _method_keys(text, value)
    if kind == "factory":
        return _factory_keys(text, value)
    return _call_keys(text, value)


# (ملف الشاشة، مكان الحمولة، المسلسل، حقول زائدة مشروعة)
SCREENS = [
    ("Partners.tsx", ("const", "payload"), CustomerSerializer, frozenset()),
    (
        "Partners.tsx",
        ("const", "payload"),
        SupplierSerializer,
        frozenset({"credit_limit", "discount_percent", "discount_fixed", "national_id"}),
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
    ("RFQs.tsx", ("apiPost", "/purchasing/quotes/"), SupplierQuoteSerializer, frozenset()),
    # ——— الدفعة الأولى: شاشات إنشاء بفورم حقيقي ———
    ("OpeningStock.tsx", ("apiPost", "/retail/opening-stock/"), OpeningStockSerializer, frozenset()),
    ("Treasury.tsx", ("apiPost", "/treasury/accounts/"), TreasuryAccountSerializer, frozenset()),
    ("Treasury.tsx", ("apiPost", "/treasury/transactions/"), TreasuryTransactionCreateSerializer, frozenset()),
    ("Treasury.tsx", ("apiPost", "/treasury/transfers/"), TreasuryTransferCreateSerializer, frozenset()),
    ("Treasury.tsx", ("apiPost", "/treasury/fx-transactions/"), TreasuryFxCreateSerializer, frozenset()),
    ("cheques/Cheques.tsx", ("apiPost", "/cheques/cheques/"), ChequeCreateSerializer, frozenset()),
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
    ("Journals.tsx", ("apiPost", "/accounting/journals/"), JournalEntrySerializer, frozenset()),
    ("approvals/Requests.tsx", ("apiPost", "/approvals/requests/"), FinancialApprovalRequestSerializer, frozenset()),
    ("backup/Backup.tsx", ("apiPost", "/backup/schedules/"), BackupScheduleSerializer, frozenset()),
    (
        "contracting/BillingAdjustments.tsx",
        ("apiPost", "/contracting/invoice-adjustment-items/"),
        ContractingInvoiceAdjustmentItemSerializer,
        frozenset(),
    ),
    ("Companies.tsx", ("apiPost", "/core/branches/"), BranchSerializer, frozenset()),
    ("currency/Currency.tsx", ("apiPost", "/currency/rates/"), ExchangeRateSerializer, frozenset()),
    # المكافأة صارت في شاشة المكافآت («مكافأة فردية») لا في كارت الموظف:
    # الفورم المكرر اتشال بقرار أحمد ٢٦/١٢، والمسار الوحيد للتسجيل هو الشاشة.
    ("hr/BonusRuns.tsx", ("apiPost", "/hr/employee-bonuses/"), EmployeeBonusSerializer, frozenset()),
    ("hr/Employees.tsx", ("apiPost", "/hr/employee-disciplinary/"), EmployeeDisciplinarySerializer, frozenset()),
    ("hr/Recruitment.tsx", ("apiPost", "/hr/recruitment-requests/"), RecruitmentRequestSerializer, frozenset()),
    ("hr/Recruitment.tsx", ("apiPost", "/hr/recruitment-candidates/"), RecruitmentCandidateSerializer, frozenset()),
    (
        "hr/SalaryIncreases.tsx",
        ("apiPost", "/hr/salary-increase-decisions/"),
        SalaryIncreaseDecisionSerializer,
        frozenset(),
    ),
    ("hr/EndOfService.tsx", ("apiPost", "/hr/eos-settlements/"), EndOfServiceSettlementSerializer, frozenset()),
    ("hr/BonusRuns.tsx", ("apiPost", "/hr/bonus-runs/"), BonusRunSerializer, frozenset()),
    ("hr/BonusRuns.tsx", ("apiPost", "/hr/bonus-lines/"), BonusLineSerializer, frozenset()),
    ("hr/BusinessTrips.tsx", ("apiPost", "/hr/business-trips/"), BusinessTripSerializer, frozenset()),
    # الأحداث التأمينية لم تعد شاشة تُنشئ: الخادم يسجّل الحدث تلقائيًا من
    # تعديل الأجر التأميني أو العلامة في كارت الموظف (EmployeeViewSet)،
    # والقسم اتشال من الواجهة. حارس باقي الشاشات كما هو.
    ("logistics/index.tsx", ("factory", "vehiclePayload"), VehicleSerializer, frozenset()),
    ("logistics/index.tsx", ("factory", "driverPayload"), DriverSerializer, frozenset()),
    ("logistics/trips.tsx", ("apiPost", "/logistics/trips/"), TripSerializer, frozenset()),
    ("logistics/trips.tsx", ("apiPost", "/logistics/trip-expenses/"), TripExpenseSerializer, frozenset()),
    ("logistics/index.tsx", ("factory", "buildWaybillPayload"), WaybillSerializer, frozenset()),
    ("logistics/index.tsx", ("apiPost", "/logistics/waybill-additions/"), WaybillExtraChargeSerializer, frozenset()),
    ("logistics/index.tsx", ("apiPost", "/logistics/claims/"), OwnerClaimSerializer, frozenset()),
    ("logistics/index.tsx", ("apiPost", "/logistics/driver-custodies/"), DriverCustodySerializer, frozenset()),
    ("logistics/index.tsx", ("apiPost", "/logistics/owner-advances/"), OwnerAdvanceSerializer, frozenset()),
    (
        "logistics/index.tsx",
        ("apiPost", "/logistics/invoice-adjustment-items/"),
        TransportInvoiceAdjustmentItemSerializer,
        frozenset(),
    ),
    (
        "logistics/index.tsx",
        ("apiPost", "/logistics/owner-settlements/"),
        OwnerSettlementCreateSerializer,
        frozenset(),
    ),
    # صرف التأمين/الادخار يُنشأ عبر InsuranceReleaseCreateSerializer وحده؛
    # `as_draft` و`kind` حقول إنشاء بطبيعتها وليست في مسلسل القراءة، فلا
    # تُضاف إليه لأجل الاختبار.
    (
        "logistics/index.tsx",
        ("apiPost", "/logistics/insurance-releases/"),
        InsuranceReleaseCreateSerializer,
        frozenset(),
    ),
    ("Partners.tsx", ("apiPost", "/partners/payment-terms/"), PaymentTermSerializer, frozenset()),
    (
        "procurement/GoodsReceipts.tsx",
        ("apiPost", "/purchasing/goods-receipts/"),
        GoodsReceiptNoteSerializer,
        frozenset(),
    ),
    (
        "procurement/BranchPurchasePolicies.tsx",
        ("apiPost", "/purchasing/branch-purchase-policies/"),
        BranchPurchasePolicySerializer,
        frozenset(),
    ),
    ("Pos.tsx", ("apiPost", "/retail/pos-sessions/"), PosSessionSerializer, frozenset()),
    ("services/index.tsx", ("apiPost", "/services/contracts/"), ServiceContractSerializer, frozenset()),
    ("services/index.tsx", ("apiPost", "/services/orders/"), ServiceOrderSerializer, frozenset()),
    ("services/index.tsx", ("apiPost", "/services/materials/"), ServiceWorkOrderMaterialSerializer, frozenset()),
    ("tax/TaxCodes.tsx", ("apiPost", "/tax/tax-codes/"), TaxCodeSerializer, frozenset()),
    ("tax/Withholding.tsx", ("apiPost", "/tax/wht-rates/"), WithholdingTaxRateSerializer, frozenset()),
    ("tax/VatReturn.tsx", ("apiPost", "/tax/vat-returns/"), VatReturnSerializer, frozenset()),
    ("Treasury.tsx", ("apiPost", "/treasury/fx-transactions/"), TreasuryFxTransactionSerializer, frozenset()),
]


# حقول يقبلها المسلسل ولا ترسلها الشاشة — وكل حقل هنا له سبب مكتوب.
#
# سبب وجود القائمة: المستند كان يُسجَّل ناقصًا بلا أن يشتكي أحد (تسوية مخزون
# بلا نوع، تحويل بلا مخزن، عميل بلا رقم ضريبي). أي حقل قابل للكتابة في
# المسلسل ولا ترسله الشاشة يُفشل الاختبار حتى يُضاف للشاشة أو يُشرح هنا.
# الاستثناء الصامت ممنوع: الاستثناء بلا سبب يُفشل الاختبار، والاستثناء الذي
# صار حرفه للقراءة فقط (أو اختفى) يُفشل الاختبار أيضًا حتى يُحذف.
NOT_SENT = {
    ("hr/SalaryIncreases.tsx", "SalaryIncreaseDecisionSerializer"): {
        "employee_values": (
            "قيم الزيادة لكل موظف تُحسب وتُرسل من مسار المعاينة/التطبيق بالقرار "
            "المحفوظ، لا من فورم الإنشاء الذي يبعت نوعًا واحدًا وقيمة واحدة لكل "
            "النطاق. الحقل موجود للقرارات المحفوظة والقرارات القديمة تعمل بلا قيمة."
        ),
    },
    ("hr/BonusRuns.tsx", "BonusLineSerializer"): {
        "days": (
            "أيام السطر لقطة يحسبها الخادم من أيام الدورة لحظة الاعتماد "
            "(`BonusRun.days`)، والشاشة ترسل أيام الدورة على مستوى الدورة لا السطر."
        ),
        "daily_rate": "أجر اليوم لقطة يحسبها الخادم من أساسي الموظف عند الاعتماد؛ لا تُدخل يدويًا.",
    },
    ("contracting/Certificates.tsx", "SubcontractorCertificateSerializer"): {
        "lines": (
            "الشاشة ترسلها فعلًا لكن عبر spread شرطي (`...(hasLines ? { lines } : {})`)، "
            "والمحلّل الساكن هنا يقرأ المفاتيح المباشرة فقط. البنود تُرسل مع الشهادة "
            "لما يكون العقد مختارًا وفيه بنود."
        ),
    },
    ("Partners.tsx", "CustomerSerializer"): {
        "price_list": (
            "تُرسل عبر spread شرطي (`...(priceListsActive ? { price_list } : {})`) لما وحدة "
            "قوائم الأسعار مفعّلة للشركة، والمحلّل الساكن هنا يقرأ المفاتيح المباشرة فقط."
        ),
        "is_active": "تعطيل/تفعيل العميل إجراء مستقل في القائمة، لا خيار في فورم الإنشاء.",
    },
    ("Partners.tsx", "SupplierSerializer"): {
        "price_list": (
            "تُرسل عبر spread شرطي (`...(priceListsActive ? { price_list } : {})`) لما وحدة "
            "قوائم الأسعار مفعّلة للشركة، والمحلّل الساكن هنا يقرأ المفاتيح المباشرة فقط."
        ),
        "is_active": "تعطيل/تفعيل المورد إجراء مستقل في القائمة، لا خيار في فورم الإنشاء.",
        "confirm_duplicate_name": "يُرسل من نافذة تأكيد تحذير تكرار الاسم بعد رفض الخادم الأول، لا من الحفظ الأول.",
    },
    ("Adjustments.tsx", "StockAdjustmentSerializer"): {
        "warehouse": (
            "مخزن التسوية اختياري بقصد: بلا تحديد فالجرد على مستوى الفرع ويُوزَّع العجز "
            "على مخازنه — وهي الحالة التي تبنيها الشاشة. تحديد مخزن واحد مسار API متقدم."
        ),
    },
    ("Products.tsx", "ProductSerializer"): {
        "is_active": "تفعيل/تعطيل الصنف إجراء مستقل في القائمة.",
        "inventory_account": "يرثه الصنف من فئة المنتج ثم الحساب الافتراضي 1200؛ التجاوز لكل صنف إداري لا من شاشة المنتج.",
        "cogs_account": "يرثه الصنف من فئة المنتج ثم الحساب الافتراضي 5000؛ التجاوز لكل صنف إداري لا من شاشة المنتج.",
        "revenue_account": "يرثه الصنف من فئة المنتج ثم الحساب الافتراضي 4000؛ التجاوز لكل صنف إداري لا من شاشة المنتج.",
    },
    ("Invoices.tsx", "SalesInvoiceSerializer"): {
        "manual_price_discount": (
            "محسوب في الخادم من فرق سعر الكتالوج — لا يُدخله المستخدم: كتابته بيده تسمح "
            "بتصفيره مع خصم حقيقي في السطور فيمرّ الخصم بلا اعتماد (الحقل يدخل سياسة الخصم). "
            "غير محسوب حاليًا — بند مفتوح."
        ),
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
        "price_list": (
            "قائمة الأسعار أثر يُورَّث من فاتورة البيع التي بُني عليها المرتجع "
            "(الخادم يعيّنها من sales_invoice عند غيابها)؛ الشاشة لا ترسلها ولا تعرض إلا اسمها."
        ),
    },
    ("Quotations.tsx", "SalesQuotationSerializer"): {
        "discount_total": "محسوب من خصومات البنود في الخادم.",
    },
    ("PurchaseInvoices.tsx", "PurchaseInvoiceSerializer"): {
        "exchange_rate": "يُحدَّد من سعر صرف تاريخ الفاتورة في الخادم، لا يُدخل يدويًا من الشاشة.",
        "discount_amount": (
            "خصم المورّد على مستوى الفاتورة دخل الخادم أولًا (بند ٣، ٢٣ ديسمبر) "
            "وحقله في الشاشة مرحلة تانية بقرار المالك: شاشة الفاتورة هتاخده في "
            "نفس دفعة الشراء النقدي."
        ),
        "discount_amount_fc": (
            "نظير الخصم بالعملة الأجنبية: يُشتق من discount_amount وسعر الصرف، "
            "والشاشة مش بترسله زي amount_fc في باقي المستندات."
        ),
    },
    ("CustomerReceipts.tsx", "CustomerReceiptSerializer"): {
        "currency": (
            "السند من الشاشة يُسجَّل بالمبلغ المحلي؛ القبض بعملة أجنبية على مستوى السند مسار API "
            "(`amount_fc` + `exchange_rate`)، والشاشة ترسل `amount_fc` داخل كل تخصيص فقط."
        ),
        "exchange_rate": "سعر الصرف يُحدَّد في الخادم من تاريخ السند، لا يُدخل يدويًا في الفورم.",
        "amount_fc": "المبلغ الأجنبي يُدخل لكل تخصيص (`allocations_input[].amount_fc`)، لا على رأس السند.",
    },
    ("PriceLists.tsx", "PriceListSerializer"): {
        "lines": "بنود القائمة تُضاف بعد حفظ الهيدر من صفحة القائمة نفسها (سعر وسريان لكل بند).",
    },
    ("StockCounts.tsx", "StockCountSessionSerializer"): {
        "lines": "الإنشاء يرسل products (عدّ أعمى بلا كمية دفترية)؛ lines تُستخدم في التعديل بعد بدء الجرد.",
    },
    ("Treasury.tsx", "TreasuryTransactionCreateSerializer"): {
        "confirm_revenue_counterpart": "تأكيد صريح يُرسل من نافذة تأكيد «القبض إيرادًا» فقط، لا من الحفظ الأول.",
    },
    ("Treasury.tsx", "TreasuryTransferCreateSerializer"): {
        "draft": "الشاشة ترحّل التحويل فورًا؛ حفظ مسودة تحويل متاح من الـAPI فقط.",
    },
    ("Treasury.tsx", "TreasuryAccountSerializer"): {
        "branch": "فرع الخزينة يُشتق من فرع المستخدم في الخادم.",
        "is_active": "إيقاف/تفعيل الخزينة إجراء مستقل في القائمة.",
    },
    ("Journals.tsx", "JournalEntrySerializer"): {
        "created_by": "المُنشئ يُسجَّل من المستخدم في الخادم.",
        "reversal_of": "يُملأ في القيد المعاكس الذي يولّده الخادم.",
        "source_type": "مصدر القيد يُسجَّل من المستند المُرحَّل، لا من شاشة القيد اليدوي.",
        "source_id": "رقم المصدر يُسجَّل من المستند المُرحَّل.",
    },
    ("backup/Backup.tsx", "BackupScheduleSerializer"): {
        "is_active": "إيقاف/تفعيل الجدولة إجراء مستقل في القائمة.",
    },
    ("Companies.tsx", "BranchSerializer"): {
        "is_main": "الفرع الرئيسي يُحدَّد عند إنشاء الشركة، ولا يُغيَّر من شاشة الفرع.",
    },
    ("hr/Recruitment.tsx", "RecruitmentRequestSerializer"): {
        "department": "الإدارة تُملأ من طلب التوظيف في مسار الاعتماد، لا من فورم الإنشاء السريع.",
        "justification": "المبرر يُكتب في مسار الاعتماد؛ الإنشاء السريع يسجّل الوظيفة والعدد.",
        "position": "المسمى الوظيفي يأتي من الوظيفة المختارة (job_position) لا نصًا حرًا.",
    },
    ("hr/Recruitment.tsx", "RecruitmentCandidateSerializer"): {
        "notes": "ملاحظات المرشح تُضاف من صفحة المرشح بعد التسجيل، لا من فورم الإضافة السريعة.",
    },
    ("hr/EndOfService.tsx", "EndOfServiceSettlementSerializer"): {
        "expense_account": "حساب المصروف يُحلّ من إعدادات الأصول/الرواتب الافتراضية في الخادم.",
        "notes": "الملاحظات تُضاف بعد إنشاء المسودة من شاشة التسوية نفسها.",
    },
    ("hr/BusinessTrips.tsx", "BusinessTripSerializer"): {
        "expense_account": "حساب المصروف يُحلّ من الإعدادات الافتراضية في الخادم.",
        "payable_account": "حساب الالتزام يُحلّ من الإعدادات الافتراضية في الخادم.",
    },
    ("logistics/index.tsx", "VehicleSerializer"): {
        "driver_name": "اسم السائق حقل عرض يُشتق من السائق المرتبط بالعربية.",
    },
    ("logistics/trips.tsx", "TripSerializer"): {
        "branch": "الفرع يُشتق من مستخدم الإنشاء/المركبة في الخادم.",
        "driver_name": "اسم السائق حقل عرض يُشتق من السائق المرتبط.",
    },
    ("logistics/trips.tsx", "TripExpenseSerializer"): {
        "notes": "ملاحظات المصروف تُضاف من صفحة الرحلة بعد تسجيل المصروف.",
        "owner": "يُشتق في الخدمة من صاحب عربية الرحلة عند غيابه؛ الشاشة لا ترسله، والغياب يُسجّل بتحذير ظاهر بدل منع التسجيل.",
    },
    ("logistics/index.tsx", "WaybillSerializer"): {
        "delegate": "المندوب يُملأ عند إسناد البوليصة للسائق من شاشة الإسناد.",
        "delivery_date": "تاريخ التسليم يُسجَّل عند إتمام التسليم، لا عند إنشاء البوليصة.",
        "price_overridden": "يُضبط تلقائيًا في الخادم عند تجاوز سعر المسار.",
        "route_price": "سعر المسار يُحسب من جدول أسعار المسارات المختار.",
        "shipment": "البوليصة من شحنة تُنشأ من شاشة «بوليصة من شحنة» (/logistics/waybills/from-shipment)، لا من فورم البوليصة الحر.",
    },
    ("logistics/index.tsx", "WaybillExtraChargeSerializer"): {
        "receipt": "صورة الإيصال تُرفع من مرفقات المستند لا من فورم الرسم.",
    },
    ("logistics/index.tsx", "DriverCustodySerializer"): {
        "branch": "الفرع يُشتق من مستخدم الإنشاء في الخادم.",
        "notes": "ملاحظات العهدة تُضاف من صفحة العهدة بعد تسجيلها.",
    },
    ("logistics/index.tsx", "OwnerAdvanceSerializer"): {
        "branch": "الفرع يُشتق من مستخدم الإنشاء في الخادم.",
        "notes": "ملاحظات الدفعة تُضاف من صفحة الدفعة بعد تسجيلها.",
    },
    ("logistics/index.tsx", "OwnerSettlementCreateSerializer"): {
        "notes": "ملاحظات التسوية تُضاف بعد إنشائها من صفحة التسوية.",
        "wht_rate": (
            "اختياري بقصد: غيابها يعني نسبة خصم المنبع من إعدادات المحاسبة (١٪)، وصفر يعني "
            "بلا خصم منبع لهذه التسوية — التجاوز لكل تسوية مسار API متقدم لا خيار في شاشة الإنشاء."
        ),
        "allow_partial_deductions": (
            "تأكيد الخصم الجزئي يُرسل كترويسة X-Confirm-Partial-Deductions من غلاف الطلب الموحّد "
            "(frontend/src/api.ts — CONFIRM_HEADERS) بعد نافذة التأكيد التي تعرض بنود النقص، لا كحقل في الحمولة؛ "
            "والخادم يقرأ الترويسة في _partial_deductions_allowed."
        ),
        "deduction_priority": (
            "ترتيب الخصم الافتراضي في الخادم (مطالبات ← عهد ← دفعات) هو المعتمد، وشاشة التسوية لا تعرض اختيار "
            "ترتيب؛ الترتيب الصريح متاح عبر الـAPI لمن يحتاجه."
        ),
    },
    ("logistics/index.tsx", "InsuranceReleaseCreateSerializer"): {
        "branch": "الفرع يُشتق من مستخدم الإنشاء في الخادم (الخدمة تفرضه).",
        "notes": "ملاحظات الإفراج تُضاف بعد تسجيله من صفحة الإفراج.",
    },
    ("procurement/GoodsReceipts.tsx", "GoodsReceiptNoteSerializer"): {
        "received_by": "رابط مستخدم؛ الشاشة تسجّل الاسم الحر received_by_name.",
        "notes": "ملاحظات الإذن تُضاف من صفحة الإذن بعد الحفظ.",
    },
    ("procurement/BranchPurchasePolicies.tsx", "BranchPurchasePolicySerializer"): {
        "notes": "ملاحظات السياسة تُضاف بعد إنشائها من شاشة السياسة نفسها.",
    },
    ("services/index.tsx", "ServiceContractSerializer"): {
        "total_amount": "محسوب من السعر وطريقة الفوترة في الخادم.",
    },
    ("services/index.tsx", "ServiceOrderSerializer"): {
        "actual_hours": "الساعات الفعلية تُسجَّل عند إكمال أمر الشغل.",
        "checklist": "قائمة المهام تُملأ أثناء التنفيذ من صفحة الأمر.",
        "completion_notes": "ملاحظات الإنجاز تُكتب عند إكمال الأمر.",
    },
    ("services/index.tsx", "ServiceWorkOrderMaterialSerializer"): {
        "batch": "التشغيلة تُحدَّد عند الصرف من المخزون لا عند إضافة الخامة.",
        "location": "الموقع يُحدَّد عند الصرف من المخزون.",
        "serial_numbers": "السيريالات تُحدَّد عند الصرف من المخزون.",
    },
    ("tax/TaxCodes.tsx", "TaxCodeSerializer"): {
        "is_active": "تفعيل/تعطيل كود الضريبة إجراء مستقل في القائمة.",
    },
    ("tax/Withholding.tsx", "WithholdingTaxRateSerializer"): {
        "is_active": "تفعيل/تعطيل نسبة الخصم إجراء مستقل في القائمة.",
    },
    ("tax/VatReturn.tsx", "VatReturnSerializer"): {
        "adjustment": "التسوية تُحفظ بتحديث منفصل على نفس الشاشة بعد إنشاء الإقرار.",
        "adjustment_reason": "سبب التسوية يُحفظ مع التسوية في التحديث المنفصل.",
        "other_movements": "يُحسب في الخادم من حركات حساب ضريبة المخرجات 2100 داخل الفترة (ناقص ما فسّرته المستندات وقيود الإقرار)، ولا يُدخل يدويًا من الشاشة.",
    },
    ("RFQs.tsx", "SupplierQuoteSerializer"): {
        "notes": "ملاحظات العرض تُضاف من صفحة عرض السعر بعد حفظه، لا من فورم الإضافة السريع.",
    },
    ("cheques/Cheques.tsx", "ChequeCreateSerializer"): {
        "related_invoice_id": "الفاتورة الأساسية تُشتق من أول سطر في خطة التوزيع، لا تُرسل منفصلة.",
        "replaces": (
            "الاستبدال إجراء مستقل على الشيك المرتد (POST /cheques/{id}/replace/) ينشئ الورقة البديلة، "
            "لا حقل في فورم الشيك الجديد؛ الحقل يخدم تسجيل ورقة بديلة مباشرة عبر الـAPI."
        ),
        "related_invoice_number": "حقل قديم للعرض فقط (شيكات ما قبل التوزيع): الشاشة لا ترسله والخادم لا يكتب فيه جديدًا — التوزيع هو المصدر.",
        "related_shipment_id": (
            "الشيك المرتبط بشحنة يُنشأ من خدمة الشحنة في foreigntrade "
            "(`related_shipment_id=shipment.pk`)، لا من فورم الشيك الحر؛ شاشة الشيكات تعرض رقم الشحنة فقط."
        ),
        "related_shipment_number": "يُضبط في الخدمة مع المعرّف من الشحنة نفسها، لا يُدخل يدويًا في الفورم.",
        "party_type": (
            "نوع الطرف (عميل/مريض/شركة تأمين): شاشة الشيكات العامة تنشئ شيكات عملاء فقط، "
            "وشيك المريض/التأمين يُسجَّل من مسار الشيك الطبي عبر الـAPI مع فاتورة الزيارة."
        ),
        "medical_invoice_id": "فاتورة الزيارة تُرسل مع الشيك الطبي من مسار الطبي، لا من شاشة الشيكات العامة.",
        "currency": (
            "عملة الشيك: الشاشة تسجّل الشيك بالعملة المحلية (المبلغ المحلي أساس القيود والتقارير)، "
            "والشيك الأجنبي يُسجَّل عبر الـAPI بعملته وسعره."
        ),
        "exchange_rate": "سعر صرف الشيك الأجنبي يُرسل مع عملته عبر الـAPI؛ شاشة الشيكات لا تعرض عملات أجنبية بعد.",
        "amount_fc": "المبلغ بعملة الشيك الأجنبي يُرسل مع العملة عبر الـAPI؛ الشاشة لا تعرض عملات أجنبية بعد.",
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
