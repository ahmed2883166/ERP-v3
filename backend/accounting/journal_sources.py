"""تجميع مصادر قيود اليومية لمجموعات وحدات العمل.

`source_type` يُكتب في الخادم عند إنشاء القيد من مستنده (فاتورة بيع،
دورة مرتبات، تحويل مخزني…). الشاشة تعرض قيود كل وحدة وحدها، فتحتاج
خريطة «مجموعة ← أنواع المصادر». الأنواع غير المذكورة هنا لا تُخفى:
تظهر في «مصادر أخرى» بنوعها كما هو، فيبقى الفلتر صادقًا مع أي مصدر
جديد يُضاف لاحقًا دون تعديل هذه القائمة.
"""

SOURCE_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "sales",
        "المبيعات",
        (
            "sales_invoice",
            "sales_return",
            "delivery_note",
            "customer_advance",
            "customer_receipt",
            "pos_sale",
            "quotation",
        ),
    ),
    (
        "purchases",
        "المشتريات",
        (
            "purchase_invoice",
            "purchase_invoice_line",
            "purchase_return",
            "goods_receipt",
            "goods_receipt_line",
            "purchase_order",
            "purchase_requisition",
            "supplier_payment",
            "supplier_advance",
            "supplier_refund",
            "landed_cost",
            "service_acceptance",
        ),
    ),
    (
        "payroll",
        "المرتبات",
        ("payroll_cycle", "payroll", "eos_settlement", "employee_bonus", "business_trip"),
    ),
    (
        "treasury",
        "الخزينة",
        (
            "treasury_transaction",
            "treasury_transfer",
            "treasury_opening",
            "cheque",
            "bank_reconciliation",
            "fx_revaluation",
            "fx_unrealized_reclass",
            "cash_commitment",
            "custody",
            "petty_cash",
        ),
    ),
    (
        "inventory",
        "المخازن",
        (
            "stock_transfer",
            "warehouse_transfer",
            "stock_transfer_clearing",
            "stock_adjustment",
            "stock_count_session",
            "opening_stock",
            "nrv_assessment",
            "stock_cost_variance",
            "material_issue",
            "material_issue_return",
            "stock",
        ),
    ),
    (
        "assets",
        "الأصول",
        ("asset", "asset_disposal", "asset_insurance_claim", "impairment", "impairment_reversal"),
    ),
    ("tax", "الضرائب", ("vat_return", "wht", "tax_settlement")),
    (
        "medical",
        "الطبي",
        ("insurance_claim", "prescription_dispense", "medicine_writeoff", "visit_invoice"),
    ),
    (
        "contracting",
        "المقاولات",
        ("progress_billing", "subcontractor_payment", "retention_release", "direct_expense"),
    ),
    (
        "accounting",
        "قيود محاسبية",
        (
            "manual",
            "journal_entry",
            "opening_entry",
            "opening",
            "closing",
            "fiscal_year",
            "accrual",
            "prepayment",
            # نقل رصيد قبض غير مصنّف 1990 ← 2190 (M-015): إعادة تصنيف
            # محاسبية تظهر في مجموعتها لا في «مصادر أخرى».
            "m015_reclass",
        ),
    ),
)

GROUP_TYPES: dict[str, tuple[str, ...]] = {key: types for key, _label, types in SOURCE_GROUPS}
GROUP_LABELS: dict[str, str] = {key: label for key, label, _types in SOURCE_GROUPS}
KNOWN_TYPES = {source for types in GROUP_TYPES.values() for source in types}
