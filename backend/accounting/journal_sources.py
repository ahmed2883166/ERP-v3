"""مصادر قيود اليومية: مجموعات الوحدات، التسمية العربية، والمستند الأصلي.

`source_type` يُكتب في الخادم عند إنشاء القيد من مستنده (فاتورة بيع،
دورة مرتبات، تحويل مخزني…). الشاشة تعرض قيود كل وحدة وحدها، فتحتاج
خريطة «مجموعة ← أنواع المصادر». الأنواع غير المذكورة هنا لا تُخفى:
تظهر في «مصادر أخرى» بنوعها كما هو، فيبقى الفلتر صادقًا مع أي مصدر
جديد يُضاف لاحقًا دون تعديل هذه القائمة.

وفيها كذلك:
- `SOURCE_LABELS`: التسمية العربية لكل نوع مصدر (عمود «المصدر» في شاشة
  القيود). النوع غير المذكور يُرجع تسمية فارغة، والواجهة تعرض «—» بدل
  طبع الكود الخام (معيار الجداول).
- `DOCUMENT_SOURCES`: الأنواع التي لها مستند أصلي يمكن فتحه — نوع ورقة
  الطباعة، ونموذج المستند، وحقل رقمه. منها يُقرأ رقم المستند دفعة واحدة
  لكل صفحة (استعلام لكل نوع حاضر في الصفحة، لا استعلام لكل صف).
"""

from dataclasses import dataclass

SOURCE_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "sales",
        "المبيعات",
        (
            "sales_invoice",
            "sales_invoice_reverse",
            "sales_return",
            "sales_return_reverse",
            "delivery_note",
            "delivery_note_cancel",
            "customer_advance",
            "customer_advance_recognition",
            "customer_advance_allocation",
            "customer_advance_allocation_fx",
            "customer_advance_allocation_tax",
            "customer_receipt",
            "customer_refund",
            "pos_sale",
            "pos_session",
            "quotation",
            "sales_order",
            "cartrade_reservation",
            "cartrade_reservation_apply",
            "cartrade_reservation_cancel",
            "cartrade_installment_charge",
            "cartrade_installment_interest",
            "cartrade_tradein_settle",
        ),
    ),
    (
        "purchases",
        "المشتريات",
        (
            "purchase_invoice",
            "purchase_invoice_line",
            "purchase_invoice_without_po",
            "purchase_return",
            "purchase_return_reversal",
            "goods_receipt",
            "goods_receipt_line",
            "purchase_order",
            "purchase_requisition",
            "supplier_payment",
            "supplier_advance",
            "supplier_advance_consumption",
            "supplier_advance_consumption_fx",
            "supplier_refund",
            "landed_cost",
            "service_acceptance",
        ),
    ),
    (
        "payroll",
        "المرتبات",
        (
            "payroll_cycle",
            "payroll",
            "payroll_settlement",
            "eos_settlement",
            "employee_bonus",
            "bonus_run",
            "component_application",
            "business_trip",
        ),
    ),
    (
        "treasury",
        "الخزينة",
        (
            "treasury_transaction",
            "treasury_transfer",
            "treasury_opening",
            "treasury_reversal",
            "treasury_fx",
            "treasury_fx_revaluation",
            "treasury_daily_closing",
            "treasury_daily_closing_reverse",
            "cheque",
            "cheque_bounce_fee",
            "bank_reconciliation",
            "bank_fee",
            "fx_revaluation",
            "fx_invoice_revaluation",
            "fx_unrealized_reclass",
            "cash_commitment",
            "cash_commitment_payment",
            "custody",
            "custody_settlement",
            "custody_payable_payment",
            "petty_cash",
            "petty_cash_fund",
            "petty_cash_expense",
            "petty_cash_count",
            "petty_cash_handover",
            "petty_cash_settlement",
        ),
    ),
    (
        "inventory",
        "المخازن",
        (
            "stock_transfer",
            "warehouse_transfer",
            "stock_transfer_clearing",
            "stock_transfer_receipt",
            "stock_adjustment",
            "stock_adjustment_reversal",
            "stock_count_session",
            "opening_stock",
            "opening_adjustment",
            "nrv_assessment",
            "nrv_assessment_reversal",
            "stock_cost_variance",
            "stock_cost_variance_reversal",
            "material_issue",
            "material_issue_reverse",
            "material_issue_return",
            "material_issue_return_reverse",
            "material_loss",
            "material_loss_reverse",
            "stock",
        ),
    ),
    (
        "assets",
        "الأصول",
        (
            "asset",
            "asset_acquisition",
            "asset_depreciation",
            "asset_depreciation_correction",
            "asset_disposal",
            "asset_insurance_claim",
            "asset_insurance_collection",
            "asset_replacement_purchase",
            "impairment",
            "impairment_reversal",
        ),
    ),
    ("tax", "الضرائب", ("vat_return", "vat_adjustment", "vat_settlement", "wht", "wht_settlement", "tax_settlement")),
    (
        "medical",
        "الطبي",
        ("insurance_claim", "insurance_claim_rejection", "prescription_dispense", "medicine_writeoff", "visit_invoice"),
    ),
    (
        "contracting",
        "المقاولات",
        (
            "progress_billing",
            "subcontractor_payment",
            "subcontractor_payment_retention",
            "subcontractor_retention_release",
            "retention_release",
            "direct_expense",
        ),
    ),
    (
        "logistics",
        "النقل",
        (
            "waybill",
            "waybill_cost",
            "waybill_cost_recognition",
            "waybill_unbilled_revenue",
            "waybill_owner_entitlement",
            "waybill_extras_payment",
            "owner_settlement",
            "owner_settlement_deductions",
            "owner_advance",
            "owner_claim_settlement",
            "owner_claim_settlement_writeoff",
        ),
    ),
    (
        "accounting",
        "قيود محاسبية",
        (
            "manual",
            "journal_entry",
            "opening_entry",
            "opening",
            "opening_balance",
            "closing",
            "fiscal_year",
            "accrual",
            "accrual_installments",
            "accrual_payment",
            "prepayment",
            "prepayment_amortization",
            "prepayment_termination",
            "customer_opening",
            "supplier_opening",
            "m015_reclass",
        ),
    ),
)

GROUP_TYPES: dict[str, tuple[str, ...]] = {key: types for key, _label, types in SOURCE_GROUPS}
GROUP_LABELS: dict[str, str] = {key: label for key, label, _types in SOURCE_GROUPS}
KNOWN_TYPES = {source for types in GROUP_TYPES.values() for source in types}

# التسمية العربية لنوع المصدر — تُعرض في عمود «المصدر» وفي الفلتر.
# المصدر غير المذكور يرجع "" فلا يُطبع كوده الخام في الواجهة.
SOURCE_LABELS: dict[str, str] = {
    # المبيعات
    "sales_invoice": "فاتورة بيع",
    "sales_invoice_reverse": "عكس فاتورة بيع",
    "sales_return": "مردود بيع",
    "sales_return_reverse": "عكس مردود بيع",
    "delivery_note": "إذن تسليم",
    "delivery_note_cancel": "إلغاء إذن تسليم",
    "customer_advance": "دفعة مقدمة من عميل",
    "customer_advance_recognition": "إثبات دفعة مقدمة",
    "customer_advance_allocation": "تخصيص دفعة مقدمة",
    "customer_advance_allocation_fx": "فرق عملة تخصيص دفعة",
    "customer_advance_allocation_tax": "ضريبة تخصيص دفعة مقدمة",
    "customer_receipt": "سند قبض",
    "customer_refund": "رد مبلغ لعميل",
    "pos_sale": "بيع نقطة بيع",
    "pos_session": "جلسة نقطة بيع",
    "quotation": "عرض سعر",
    "sales_order": "أمر بيع",
    "cartrade_reservation": "حجز عربية",
    "cartrade_reservation_apply": "تنفيذ حجز عربية",
    "cartrade_reservation_cancel": "إلغاء حجز عربية",
    "cartrade_installment_charge": "فوائد تقسيط مستحقة",
    "cartrade_installment_interest": "تحصيل فائدة قسط",
    "cartrade_tradein_settle": "مقاصة مبادلة عربية",
    # المشتريات
    "purchase_invoice": "فاتورة شراء",
    "purchase_invoice_line": "بند فاتورة شراء",
    "purchase_invoice_without_po": "فاتورة شراء بلا أمر",
    "purchase_return": "مردود شراء",
    "purchase_return_reversal": "عكس مردود شراء",
    "goods_receipt": "إذن استلام",
    "goods_receipt_line": "بند إذن استلام",
    "purchase_order": "أمر شراء",
    "purchase_requisition": "طلب شراء",
    "supplier_payment": "سند صرف",
    "supplier_advance": "دفعة مقدمة لمورد",
    "supplier_advance_consumption": "استهلاك دفعة مقدمة",
    "supplier_advance_consumption_fx": "فرق عملة استهلاك دفعة",
    "supplier_refund": "استرداد من مورد",
    "landed_cost": "تكاليف شراء إضافية",
    "service_acceptance": "قبول خدمة",
    # المرتبات
    "payroll_cycle": "دورة مرتبات",
    "payroll": "مرتبات",
    "payroll_settlement": "تسوية مرتبات",
    "eos_settlement": "تسوية نهاية خدمة",
    "employee_bonus": "مكافأة موظف",
    "bonus_run": "دورة مكافآت",
    "component_application": "كشف بند منفصل (استحقاق/سداد)",
    "business_trip": "مأمورية عمل",
    # الخزينة
    "treasury_transaction": "حركة خزينة",
    "treasury_transfer": "تحويل بين خزائن",
    "treasury_opening": "رصيد افتتاحي خزينة",
    "treasury_reversal": "عكس حركة خزينة",
    "treasury_fx": "فرق عملة خزينة",
    "treasury_fx_revaluation": "إعادة تقييم عملة خزينة",
    "treasury_daily_closing": "إقفال يومي لخزينة",
    "treasury_daily_closing_reverse": "عكس إقفال يومي لخزينة",
    "cheque": "شيك",
    "cheque_bounce_fee": "مصروف ارتجاع شيك",
    "bank_reconciliation": "تسوية بنكية",
    "bank_fee": "مصروف بنكي",
    "fx_revaluation": "فروق عملة غير محققة",
    "fx_invoice_revaluation": "إعادة تقييم فاتورة بعملة",
    "fx_unrealized_reclass": "إعادة تصنيف فروق عملة",
    "cash_commitment": "التزام نقدي",
    "cash_commitment_payment": "سداد التزام نقدي",
    "custody": "عهدة",
    "custody_settlement": "تسوية عهدة",
    "custody_payable_payment": "سداد مستحق عهدة",
    "petty_cash": "نثريات",
    "petty_cash_fund": "تأسيس صندوق نثريات",
    "petty_cash_expense": "مصروف نثريات",
    "petty_cash_count": "جرد صندوق نثريات",
    "petty_cash_handover": "تسليم صندوق نثريات",
    "petty_cash_settlement": "تسوية نثريات",
    # المخازن
    "stock_transfer": "تحويل مخزني",
    "warehouse_transfer": "تحويل بين مخازن",
    "stock_transfer_clearing": "وسيط تحويل مخزني",
    "stock_transfer_receipt": "استلام تحويل مخزني",
    "stock_adjustment": "تسوية مخزون",
    "stock_adjustment_reversal": "عكس تسوية مخزون",
    "stock_count_session": "جلسة جرد",
    "opening_stock": "مخزون افتتاحي",
    "opening_adjustment": "تسوية افتتاحية",
    "nrv_assessment": "تقييم مخزون (NRV)",
    "nrv_assessment_reversal": "عكس تقييم مخزون",
    "stock_cost_variance": "فرق تكلفة مخزون",
    "stock_cost_variance_reversal": "عكس فرق تكلفة مخزون",
    "material_issue": "صرف مواد",
    "material_issue_reverse": "عكس صرف مواد",
    "material_issue_return": "مردود صرف مواد",
    "material_issue_return_reverse": "عكس مردود صرف مواد",
    "material_loss": "فقد مواد",
    "material_loss_reverse": "عكس فقد مواد",
    "stock": "حركة مخزون",
    # الأصول
    "asset": "أصل ثابت",
    "asset_acquisition": "شراء أصل",
    "asset_depreciation": "إهلاك أصل",
    "asset_depreciation_correction": "تصحيح إهلاك",
    "asset_disposal": "استبعاد أصل",
    "asset_insurance_claim": "مطالبة تأمين أصل",
    "asset_insurance_collection": "تحصيل تأمين أصل",
    "asset_replacement_purchase": "شراء بديل أصل",
    "impairment": "هبوط قيمة أصل",
    "impairment_reversal": "عكس هبوط قيمة",
    # الضرائب
    "vat_return": "إقرار ضريبة القيمة المضافة",
    "vat_adjustment": "تسوية ضريبة القيمة المضافة",
    "vat_settlement": "سداد ضريبة القيمة المضافة",
    "wht": "خصم وإضافة (WHT)",
    "wht_settlement": "سداد خصم وإضافة",
    "tax_settlement": "تسوية ضريبية",
    # الطبي
    "insurance_claim": "مطالبة تأمين طبي",
    "insurance_claim_rejection": "رفض مطالبة تأمين",
    "prescription_dispense": "صرف روشتة",
    "medicine_writeoff": "إعدام أدوية",
    "visit_invoice": "فاتورة زيارة",
    # المقاولات
    "progress_billing": "مستخلص مشروع",
    "subcontractor_payment": "سداد مقاول باطن",
    "subcontractor_payment_retention": "محتجز مقاول باطن",
    "subcontractor_retention_release": "إفراج محتجز مقاول",
    "retention_release": "إفراج محتجز",
    "direct_expense": "مصروف مباشر على مشروع",
    # النقل
    "waybill": "بوليصة نقل",
    "waybill_cost": "تكلفة بوليصة",
    "waybill_cost_recognition": "إثبات تكلفة بوليصة",
    "waybill_unbilled_revenue": "إيراد بوليصة غير مفوتر",
    "waybill_owner_entitlement": "مستحق مالك الشاحنة",
    "waybill_extras_payment": "إضافات بوليصة",
    "owner_settlement": "تسوية مالك شاحنة",
    "owner_settlement_deductions": "خصومات تسوية مالك",
    "owner_advance": "دفعة مقدمة لمالك شاحنة",
    "owner_claim_settlement": "تسوية مطالبة مالك",
    "owner_claim_settlement_writeoff": "شطب مطالبة مالك",
    # قيود محاسبية
    "manual": "قيد يدوي",
    "journal_entry": "قيد يومية",
    "opening_entry": "قيد افتتاحي",
    "opening": "رصيد افتتاحي",
    "opening_balance": "أرصدة افتتاحية",
    "closing": "قيد إقفال",
    "fiscal_year": "سنة مالية",
    "accrual": "مصروف مستحق",
    "accrual_installments": "أقساط مستحقة",
    "accrual_payment": "سداد مصروف مستحق",
    "prepayment": "مصروف مقدم",
    "prepayment_amortization": "استهلاك مصروف مقدم",
    "prepayment_termination": "إنهاء مصروف مقدم",
    "customer_opening": "رصيد افتتاحي عميل",
    "supplier_opening": "رصيد افتتاحي مورد",
    "m015_reclass": "إعادة تصنيف قبض غير مصنّف",
}


@dataclass(frozen=True)
class SourceDocument:
    """المستند الأصلي لنوع مصدر: نوع ورقة الطباعة + النموذج + حقل الرقم.

    `doc_type` هو مفتاح `printing.documents.DOCUMENTS`، وتفتح به الواجهة
    صفحة المستند `/documents/<doc_type>/<المعرّف>/`.
    """

    doc_type: str
    model: str
    number_field: str = "number"


# الأنواع التي لها مستند أصلي يمكن فتحه من شاشة القيود. الأنواع خارج
# هذه الخريطة (قيود يدوية، إقفال، إعادة تقييم…) لا مستند لها — القيد
# نفسه هو المستند، فلا رابط.
DOCUMENT_SOURCES: dict[str, SourceDocument] = {
    "sales_invoice": SourceDocument("sales_invoice", "retail.SalesInvoice"),
    "sales_return": SourceDocument("sales_return", "retail.SalesReturn"),
    "customer_receipt": SourceDocument("customer_receipt", "retail.CustomerReceipt"),
    "sales_order": SourceDocument("sales_order", "retail.SalesOrder"),
    "quotation": SourceDocument("sales_quotation", "retail.SalesQuotation"),
    "purchase_invoice": SourceDocument("purchase_invoice", "purchasing.PurchaseInvoice"),
    "purchase_return": SourceDocument("purchase_return", "purchasing.PurchaseReturn"),
    "goods_receipt": SourceDocument("goods_receipt", "purchasing.GoodsReceiptNote"),
    "supplier_payment": SourceDocument("supplier_payment", "purchasing.SupplierPayment"),
    "purchase_order": SourceDocument("purchase_order", "purchasing.PurchaseOrder"),
    "cheque": SourceDocument("cheque", "cheques.Cheque", "cheque_number"),
    "waybill": SourceDocument("waybill", "logistics.Waybill"),
    "subcontractor_payment": SourceDocument("subcontractor_certificate", "contracting.SubcontractorCertificate"),
}


# طرف القيد كما يُعرض من المستند الأصلي (عمود «الطرف» في تفاصيل القيد
# للقيود القديمة والقيود التي لم يُملأ طرف سطورها). السطر نفسه صار يحمل
# طرفه (`JournalLine.customer/supplier`)، وهذا المسار احتياط للعرض فقط.
# القيمة: (نموذج المستند، مسار اسم الطرف).
PARTNER_SOURCES: dict[str, tuple[str, str]] = {
    "sales_invoice": ("retail.SalesInvoice", "customer__name"),
    "purchase_invoice": ("purchasing.PurchaseInvoice", "supplier__name"),
    "customer_receipt": ("retail.CustomerReceipt", "customer__name"),
    "supplier_payment": ("purchasing.SupplierPayment", "supplier__name"),
}

# تعديل الرصيد الافتتاحي يحمل رقم الشريك نفسه في source_id (لا رقم مستند)،
# فطرفه يُقرأ من جدول العملاء/الموردين مباشرة.
OPENING_ADJUSTMENT_PARTNERS: dict[str, str] = {
    "customer_opening_adjustment": "partners.Customer",
    "supplier_opening_adjustment": "partners.Supplier",
}

# الطرف الذي يورّثه المستند لسطور قيده عند الترحيل: (نموذج المستند،
# حقل المعرّف في المستند، نوع الطرف). مصدر واحد يخدم مسارين: تعبئة
# السطر عند الترحيل (`post_journal`) وتعبئة القيود القديمة في الهجرة.
# تعديل الرصيد الافتتاحي يحمل معرّف الشريك نفسه، فحقله هو `id`.
LINE_PARTNER_SOURCES: dict[str, tuple[str, str, str]] = {
    "sales_invoice": ("retail.SalesInvoice", "customer_id", "customer"),
    "purchase_invoice": ("purchasing.PurchaseInvoice", "supplier_id", "supplier"),
    "customer_receipt": ("retail.CustomerReceipt", "customer_id", "customer"),
    "supplier_payment": ("purchasing.SupplierPayment", "supplier_id", "supplier"),
    "customer_opening_adjustment": ("partners.Customer", "id", "customer"),
    "supplier_opening_adjustment": ("partners.Supplier", "id", "supplier"),
    "sales_return": ("retail.SalesReturn", "customer_id", "customer"),
    "purchase_return": ("purchasing.PurchaseReturn", "supplier_id", "supplier"),
    "customer_advance": ("retail.CustomerAdvance", "customer_id", "customer"),
    # الشيك طرفه بحسب اتجاهه: وارد من عميل، وصادر لمورّد. الحقلان موجودان
    # على الشيك نفسه، فحقل المعرّف هنا فارغ ويُقرأ المملوء منهما.
    "cheque": ("cheques.Cheque", "", ""),
}


def line_partner_for(source_type: str, source_id: str, company=None) -> tuple[str, int] | None:
    """طرف المستند الأصلي لسطور قيده: ("customer"/"supplier", المعرّف) أو None.

    استعلام واحد لكل قيد يُرحَّل من مستند معروف الطرف. نوع مصدر خارج
    الخريطة، أو معرّف غير رقمي، أو مستند محذوف أو بلا طرف: None — فلا
    يُخترع طرف ولا يُكتب فوق طرف صريح على السطر.
    """
    from django.apps import apps
    from django.core.exceptions import FieldError

    spec = LINE_PARTNER_SOURCES.get((source_type or "").strip())
    if spec is None:
        return None
    raw_id = str(source_id or "").strip()
    if not raw_id.isdigit():
        return None
    model_path, field, kind = spec
    app_label, model_name = model_path.split(".")
    model = apps.get_model(app_label, model_name)
    queryset = model.objects.filter(pk=int(raw_id))
    if company is not None:
        try:
            queryset = queryset.filter(company=company)
        except FieldError:  # نموذج بلا حقل company: يكفي معرّفه
            pass
    if not field:
        # طرفان محتملان على المستند (الشيك): المملوء منهما هو الطرف.
        row = queryset.values_list("customer_id", "supplier_id").first()
        if not row:
            return None
        customer_pk, supplier_pk = row
        if customer_pk:
            return "customer", int(customer_pk)
        if supplier_pk:
            return "supplier", int(supplier_pk)
        return None
    partner_pk = queryset.values_list(field, flat=True).first()
    if not partner_pk:
        return None
    return kind, int(partner_pk)


def source_label(source_type: str) -> str:
    """التسمية العربية لنوع المصدر، أو "" لنوع غير معروف.

    القيد المُنشأ من شاشة القيود يُكتب بلا مصدر (`source_type=""`) — وهو
    القيد اليدوي، فتسميته صريحة بدل خانة فارغة.
    """
    key = (source_type or "").strip()
    if not key:
        return "قيد يدوي"
    return SOURCE_LABELS.get(key, "")


def document_type(source_type: str) -> str:
    """نوع ورقة المستند الأصلي، أو "" إن لم يكن لنوع المصدر مستند يُفتح."""
    spec = DOCUMENT_SOURCES.get((source_type or "").strip())
    return spec.doc_type if spec else ""


# عكس الخريطة: نوع ورقة المستند ← نوع مصدر القيد. تُستخدم من شاشة المستند
# (‏/documents/<النوع>/<المعرّف>) لتجد قيودها هي وحدها.
DOCUMENT_TYPE_TO_SOURCE: dict[str, str] = {spec.doc_type: source_type for source_type, spec in DOCUMENT_SOURCES.items()}


def source_types_for_document(doc_type: str) -> list[str]:
    """أنواع مصادر القيود التي تنتج عن ورقة مستند، أو قائمة فارغة."""
    source_type = DOCUMENT_TYPE_TO_SOURCE.get((doc_type or "").strip())
    return [source_type] if source_type else []


def resolve_source_numbers(entries) -> dict[tuple[str, str], str]:
    """أرقام المستندات الأصلية لصفوف صفحة واحدة.

    استعلام واحد لكل نوع مصدر حاضر في الصفحة (لا استعلام لكل صف). أي
    نوع خارج الخريطة، أو معرّف لا وجود له، يُترك خارج الناتج فتظهر
    خانته فارغة بدل رقم مخترع.
    """
    from django.apps import apps

    wanted: dict[str, set[str]] = {}
    for entry in entries:
        source_type = (getattr(entry, "source_type", "") or "").strip()
        source_id = (getattr(entry, "source_id", "") or "").strip()
        if not source_id or source_type not in DOCUMENT_SOURCES:
            continue
        if not source_id.isdigit():
            continue
        wanted.setdefault(source_type, set()).add(source_id)

    numbers: dict[tuple[str, str], str] = {}
    for source_type, ids in wanted.items():
        spec = DOCUMENT_SOURCES[source_type]
        app_label, model_name = spec.model.split(".")
        model = apps.get_model(app_label, model_name)
        field = spec.number_field
        rows = model.objects.filter(pk__in=[int(pk) for pk in ids]).values_list("pk", field)
        for pk, number in rows:
            numbers[(source_type, str(pk))] = str(number or "").strip()
    return numbers


def resolve_source_partners(entries) -> dict[tuple[str, str], str]:
    """أسماء أطراف المستندات الأصلية لصفوف صفحة واحدة.

    استعلام واحد لكل نوع مصدر حاضر في الصفحة (لا استعلام لكل صف)، على
    نمط `resolve_source_numbers`. أي نوع خارج الخريطة، أو مستند بلا طرف،
    أو معرّف لا وجود له يُترك خارج الناتج فتظهر خانته فارغة بدل اسم مخترع.
    """
    from django.apps import apps

    wanted: dict[str, set[str]] = {}
    for entry in entries:
        source_type = (getattr(entry, "source_type", "") or "").strip()
        source_id = (getattr(entry, "source_id", "") or "").strip()
        if not source_id.isdigit():
            continue
        if source_type in PARTNER_SOURCES or source_type in OPENING_ADJUSTMENT_PARTNERS:
            wanted.setdefault(source_type, set()).add(source_id)

    partners: dict[tuple[str, str], str] = {}
    for source_type, ids in wanted.items():
        if source_type in PARTNER_SOURCES:
            model_path, name_field = PARTNER_SOURCES[source_type]
        else:
            model_path, name_field = OPENING_ADJUSTMENT_PARTNERS[source_type], "name"
        app_label, model_name = model_path.split(".")
        model = apps.get_model(app_label, model_name)
        rows = model.objects.filter(pk__in=[int(pk) for pk in ids]).values_list("pk", name_field)
        for pk, name in rows:
            name = (name or "").strip()
            if name:
                partners[(source_type, str(pk))] = name
    return partners
