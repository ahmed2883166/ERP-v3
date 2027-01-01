"""هوية المراجع العامة والمعرّفات العادية في نسخة الشركة (بنود ٢٠/٢١/٢٢).

مشكلتان كانتا تتركان الاسترجاع «ناجحًا» وهو مربوط غلط:

  * **مرجع عام بالرقم وحده** (عملة، موديول، صلاحية، نوع محتوى، جدول
    ضريبي): الرقم ٥ في تنصيب المصدر قد يكون EGP وفي الوجهة USD، فيُربط
    الصف بمعنى مختلف بصمت ويمرّ ميزان المراجعة. الحل: التصدير يكتب
    **هوية** كل مرجع عام مستخدم فعلًا (كوده/اسمه) في الـmanifest،
    والاسترجاع يعيد الربط بالهوية ويرفض صراحة إن غابت الهوية من
    الوجهة — لا ربط بالرقم ولا أول صف متاح.

  * **معرّف عددي عادي بلا FK** (مرفق على مستند، شيك على فاتورة، طلب
    اعتماد على مستند، مصدر قيد/حركة مخزون، معرّفات داخل JSON طبقات
    التكلفة): إعادة الربط كانت لحقول FK الحقيقية فقط، فيمرّ المعرّف
    برقمه الأصلي ويشير في الوجهة إلى مستند غريب. الحل: سجل صريح
    «حقل ← نوع المستند الهدف» هنا، والاسترجاع يعيد ربطه بالمفتاح
    الجديد، وما لا يُحلّ (نوع مجهول أو صف غير موجود في النسخة)
    يُصفَّر ويُعدّ في تقرير الاسترجاع — تصفير معلَن خير من إشارة
    لمستند آخر.

السجل هنا هو المكان الوحيد الذي يحتاج تحديثًا عند إضافة حقل معرّف
عادي جديد أو نوع مصدر جديد؛ اختبار يفحص أن كل حقل `*_id` عددي في
الموديلات داخل النطاق مسجّل هنا أو مستثنى بسبب مكتوب.
"""

from django.apps import apps

# ---------------------------------------------------------------- هوية عامة

# موديل عام ← حقول هويته الثابتة بين التنصيبات (تُقرأ بـvalues()).
# الهوية قاموس {حقل: قيمة} كما يخرج من الاستعلام، والبحث في الوجهة
# بنفس القاموس — فلا ترجمة أسماء بين التصدير والاسترجاع.
GLOBAL_IDENTITY_FIELDS = {
    "core.Currency": ("code",),
    "modules.Module": ("code",),
    "modules.ActivityType": ("code",),
    "permissions.Permission": ("module__code", "action"),
    "hr.TaxTable": ("code", "country"),
    "contenttypes.ContentType": ("app_label", "model"),
    "auth.Group": ("name",),
    "auth.Permission": ("content_type__app_label", "content_type__model", "codename"),
}


def global_identity(label, pk, *, using=None):
    """هوية صف عام واحد، أو None إن كان الموديل بلا هوية مسجلة/الصف غائبًا."""
    fields = GLOBAL_IDENTITY_FIELDS.get(label)
    if not fields or pk is None:
        return None
    model = apps.get_model(label)
    row = model.objects.using(using).filter(pk=pk).values(*fields).first()
    return dict(row) if row else None


def global_identities(label, pks, *, using=None):
    """{str(pk): هوية} لصفوف عامة موجودة فعلًا."""
    fields = GLOBAL_IDENTITY_FIELDS.get(label)
    wanted = {pk for pk in pks if pk is not None}
    if not fields or not wanted:
        return {}
    model = apps.get_model(label)
    out = {}
    for row in model.objects.using(using).filter(pk__in=wanted).values("pk", *fields):
        pk = row.pop("pk")
        out[str(pk)] = row
    return out


def resolve_global_identity(label, identity):
    """معرّف الصف العام في الوجهة بهويته، أو None إن غاب/تعدّد."""
    fields = GLOBAL_IDENTITY_FIELDS.get(label)
    if not fields or not isinstance(identity, dict):
        return None
    lookup = {field: identity.get(field) for field in fields}
    if any(value is None for value in lookup.values()):
        return None
    model = apps.get_model(label)
    matches = list(model.objects.filter(**lookup).values_list("pk", flat=True)[:2])
    return matches[0] if len(matches) == 1 else None


def identity_text(label, identity):
    """وصف قصير للهوية لرسائل الرفض."""
    if not isinstance(identity, dict):
        return label
    values = [str(identity.get(field) or "") for field in GLOBAL_IDENTITY_FIELDS.get(label, ())]
    text = ":".join(value for value in values if value)
    return f"{label} ({text})" if text else label


# ------------------------------------------------------- معرّفات عادية (٢٢)

# نوع مصدر القيد ← موديل المستند. الأنواع خارج الخريطة (إقفال بلا
# مستند، إعادة تقييم، افتتاحي…) معرّفها — إن وُجد — يُصفَّر بتقرير.
JOURNAL_SOURCE_MODELS = {
    "sales_invoice": "retail.SalesInvoice",
    "sales_invoice_reverse": "retail.SalesInvoice",
    "sales_return": "retail.SalesReturn",
    "sales_return_reverse": "retail.SalesReturn",
    "delivery_note": "retail.DeliveryNote",
    "delivery_note_cancel": "retail.DeliveryNote",
    "customer_advance": "retail.CustomerAdvance",
    "customer_advance_recognition": "retail.CustomerAdvance",
    "customer_advance_allocation": "retail.CustomerAdvance",
    "customer_advance_allocation_fx": "retail.CustomerAdvance",
    "customer_advance_allocation_tax": "retail.CustomerAdvance",
    "customer_receipt": "retail.CustomerReceipt",
    "customer_refund": "procurement.CustomerRefund",
    "pos_sale": "retail.SalesInvoice",
    "pos_session": "retail.PosSession",
    "quotation": "retail.SalesQuotation",
    "sales_order": "retail.SalesOrder",
    "cartrade_reservation": "cartrade.VehicleReservation",
    "cartrade_reservation_apply": "cartrade.VehicleReservation",
    "cartrade_reservation_cancel": "cartrade.VehicleReservation",
    "cartrade_installment_charge": "cartrade.VehicleInstallmentPlan",
    "cartrade_installment_interest": "cartrade.VehicleInstallmentPayment",
    "cartrade_tradein_settle": "cartrade.VehicleTradeIn",
    "purchase_invoice": "purchasing.PurchaseInvoice",
    "purchase_invoice_line": "purchasing.PurchaseInvoiceLine",
    "purchase_invoice_without_po": "purchasing.PurchaseInvoice",
    "purchase_return": "purchasing.PurchaseReturn",
    "purchase_return_reversal": "purchasing.PurchaseReturn",
    "goods_receipt": "purchasing.GoodsReceiptNote",
    "goods_receipt_line": "purchasing.GoodsReceiptLine",
    "purchase_order": "purchasing.PurchaseOrder",
    "purchase_requisition": "procurement.PurchaseRequisition",
    "supplier_payment": "purchasing.SupplierPayment",
    "supplier_advance": "purchasing.SupplierAdvance",
    "supplier_advance_consumption": "purchasing.SupplierAdvance",
    "supplier_advance_consumption_fx": "purchasing.SupplierAdvance",
    "supplier_refund": "procurement.SupplierRefund",
    "landed_cost": "procurement.LandedCostDocument",
    "service_acceptance": "procurement.PurchaseServiceAcceptance",
    "payroll_cycle": "hr.PayrollCycle",
    "payroll": "hr.PayrollCycle",
    "payroll_settlement": "hr.PayrollCycle",
    "eos_settlement": "hr.EndOfServiceSettlement",
    "employee_bonus": "hr.EmployeeBonus",
    "bonus_run": "hr.BonusRun",
    "business_trip": "hr.BusinessTrip",
    "treasury_transaction": "treasury.TreasuryTransaction",
    "treasury_transfer": "treasury.TreasuryTransfer",
    "treasury_reversal": "treasury.TreasuryTransaction",
    "cheque": "cheques.Cheque",
    "cheque_bounce_fee": "cheques.Cheque",
    "bank_reconciliation": "reconciliation.BankReconciliation",
    "cash_commitment": "cash_commitments.CashCommitment",
    "cash_commitment_payment": "cash_commitments.CashCommitment",
    "custody": "custody.Custody",
    "custody_settlement": "custody.Custody",
    "custody_payable_payment": "custody.Custody",
    "petty_cash": "petty_cash.PettyCashFund",
    "petty_cash_fund": "petty_cash.PettyCashFund",
    "petty_cash_expense": "petty_cash.PettyCashExpense",
    "petty_cash_count": "petty_cash.PettyCashCount",
    "petty_cash_handover": "petty_cash.PettyCashCustodianHandover",
    "petty_cash_settlement": "petty_cash.PettyCashFund",
    "stock_transfer": "retail.StockTransfer",
    "warehouse_transfer": "retail.StockTransfer",
    "stock_transfer_clearing": "retail.StockTransfer",
    "stock_transfer_receipt": "retail.StockTransfer",
    "stock_adjustment": "retail.StockAdjustment",
    "stock_adjustment_reversal": "retail.StockAdjustment",
    "stock_count_session": "retail.StockCountSession",
    "opening_stock": "retail.OpeningStock",
    "opening_adjustment": "retail.OpeningStock",
    "material_issue": "contracting.MaterialIssue",
    "material_issue_reverse": "contracting.MaterialIssue",
    "material_issue_return": "contracting.MaterialIssueReturn",
    "material_issue_return_reverse": "contracting.MaterialIssueReturn",
    "material_loss": "contracting.MaterialLoss",
    "material_loss_reverse": "contracting.MaterialLoss",
    "asset": "assets.Asset",
    "asset_acquisition": "assets.Asset",
    "asset_depreciation": "assets.Asset",
    "asset_depreciation_correction": "assets.Asset",
    "asset_disposal": "assets.AssetDisposal",
    "asset_insurance_claim": "assets.AssetInsuranceClaim",
    "asset_insurance_collection": "assets.AssetInsuranceClaim",
    "asset_replacement_purchase": "assets.Asset",
    "impairment": "assets.Asset",
    "impairment_reversal": "assets.Asset",
    "vat_return": "tax.VatReturn",
    "progress_billing": "contracting.ProgressBilling",
    "subcontractor_payment": "contracting.SubcontractorCertificate",
    "subcontractor_payment_retention": "contracting.SubcontractorCertificate",
    "subcontractor_retention_release": "contracting.RetentionRelease",
    "retention_release": "contracting.RetentionRelease",
    "direct_expense": "contracting.DirectExpense",
    "waybill": "logistics.Waybill",
    "waybill_cost": "logistics.Waybill",
    "waybill_cost_recognition": "logistics.Waybill",
    "waybill_unbilled_revenue": "logistics.Waybill",
    "waybill_owner_entitlement": "logistics.Waybill",
    "waybill_extras_payment": "logistics.Waybill",
    "owner_settlement": "logistics.OwnerClaim",
    "owner_settlement_deductions": "logistics.OwnerClaim",
    "owner_advance": "logistics.OwnerAdvance",
    "owner_claim_settlement": "logistics.OwnerClaim",
    "owner_claim_settlement_writeoff": "logistics.OwnerClaim",
    "accrual": "accruals.Accrual",
    "accrual_installments": "accruals.Accrual",
    "accrual_payment": "accruals.Accrual",
    "prepayment": "accruals.Prepayment",
    "prepayment_amortization": "accruals.Prepayment",
    "prepayment_termination": "accruals.Prepayment",
    "fiscal_year": "core.FiscalYear",
    "closing": "core.FiscalYear",
    "journal_entry": "accounting.JournalEntry",
    "manual": "accounting.JournalEntry",
    "insurance_claim": "medical.InsuranceClaim",
    "insurance_claim_rejection": "medical.InsuranceClaim",
    "prescription_dispense": "medical.Prescription",
    "medicine_writeoff": "medical.VisitInvoice",
    "visit_invoice": "medical.Visit",
    "service_contract": "services.ServiceContract",
    "service_order": "services.ServiceOrder",
    "contract_advance": "contracting.Contract",
    "contract_penalty_settlement": "contracting.Contract",
    "billing_collection": "contracting.ProgressBilling",
    "project": "contracting.Project",
}

# نوع مستند طلب الاعتماد ← موديله (approvals.services.resolve_document).
APPROVAL_DOC_MODELS = {
    "SALES_INVOICE": "retail.SalesInvoice",
    "PURCHASE_INVOICE": "purchasing.PurchaseInvoice",
    "PURCHASE_ORDER": "purchasing.PurchaseOrder",
    "SUPPLIER_PAYMENT": "purchasing.SupplierPayment",
    "SALES_RETURN": "retail.SalesReturn",
    "MANUAL_JOURNAL": "accounting.JournalEntry",
    "TREASURY_MOVEMENT": "treasury.TreasuryTransaction",
    "TREASURY_TRANSFER": "treasury.TreasuryTransfer",
    "ASSET_PURCHASE": "assets.Asset",
    "OWNER_CLAIM_SETTLEMENT": "logistics.OwnerClaim",
    "INSURANCE_RELEASE": "logistics.InsuranceRelease",
    "OWNER_ADVANCE": "logistics.OwnerAdvance",
}

# نوع مصدر بريد ← موديله.
EMAIL_RELATED_MODELS = {
    "sales_invoice": "retail.SalesInvoice",
    "journal_entry": "accounting.JournalEntry",
    "user": "core.User",
}

# حقول معرّف عادي ثابتة الهدف: (label, field) ← موديل الهدف.
PLAIN_ID_FIXED = {
    ("cheques.Cheque", "clearance_receipt_id"): "retail.CustomerReceipt",
    # بند ٢/٣: فاتورة الزيارة المرتبطة بشيك المريض/التأمين (رقم بلا قيد خارجي).
    ("cheques.Cheque", "medical_invoice_id"): "medical.VisitInvoice",
    ("cheques.Cheque", "clearance_payment_id"): "purchasing.SupplierPayment",
    ("cheques.Cheque", "post_dated_issue_payment_id"): "purchasing.SupplierPayment",
    # #843: الشيك المرتبط بشحنة تخليص — معرّف الشحنة يُعاد ربطه، ولو الشحنة
    # مش في الحزمة يُفرَّغ الرابط ويبقى `related_shipment_number` للعرض.
    ("cheques.Cheque", "related_shipment_id"): "foreigntrade.Shipment",
}

# حقول JSON تحمل معرّفات طبقات/مخازن/تشغيلات داخل شرائحها.
JSON_ID_FIELDS = {
    "layer_breakdown",
    "removed_layers",
    "shipped_batches",
    "batch_breakdown",
}

# مفتاح داخل JSON ← موديل الهدف.
JSON_ID_KEYS = {
    "layer_id": "retail.StockCostLayer",
    "warehouse_id": "warehouses.Warehouse",
    "batch_id": "retail.ProductBatch",
}

# نوع مستند ملاحظة داخلية (audit.DocumentNote.resource_type) ← موديله.
# مفردات resource_type أوسع من مصادر القيود؛ ما ليس هنا يُصفَّر بتقرير.
RESOURCE_TYPE_MODELS = {
    **JOURNAL_SOURCE_MODELS,
    "customer": "partners.Customer",
    "supplier": "partners.Supplier",
    "employee": "hr.Employee",
    "product": "retail.Product",
    "branch": "core.Branch",
    "company": "core.Company",
    "user": "core.User",
    "role": "permissions.Role",
    "warehouse": "warehouses.Warehouse",
    "storage_location": "warehouses.StorageLocation",
    "treasury_account": "treasury.TreasuryAccount",
    "cost_center": "cost_centers.CostCenter",
    "contract": "contracting.Contract",
    "subcontractor": "contracting.Subcontractor",
    "subcontractor_certificate": "contracting.SubcontractorCertificate",
    "owner_claim": "logistics.OwnerClaim",
    "visit": "medical.Visit",
    "appointment": "medical.Appointment",
    "lab_order": "medical.LabOrder",
    "restaurant_order": "restaurant.RestaurantOrder",
    "attachment": "attachments.Attachment",
    "financial_approval_request": "approvals.FinancialApprovalRequest",
    "sales_quotation": "retail.SalesQuotation",
    "tax_table_version": "hr.TaxTableVersion",
    "price_list": "price_lists.PriceList",
    "department": "hr.Department",
    "leave_request": "hr.LeaveRequest",
    "employee_loan": "hr.EmployeeLoan",
    "salary_increase_decision": "hr.SalaryIncreaseDecision",
}

# حقول *_id لا تشير إلى صف شركة (لا تُعاد ربطها) — بسبب مكتوب.
PLAIN_ID_EXEMPT = {
    # سجل بصمات الاسترجاع تاريخ تنصيب مستثنى من النسخة أصلًا.
    ("backup.CompanyRestoreRecord", "source_company_id"): "مستثنى من النسخة",
    ("backup.ResetRequest", "company_id"): "مستثنى من النسخة",
    # سجل التدقيق مستثنى من نسخة الشركة أصلًا.
    ("audit.AuditLog", "object_id"): "مستثنى من النسخة",
    # معرّفات خارجية/شخصية لا صفوف في القاعدة: تنتقل كما هي.
    ("cartrade.VehicleSupplier", "national_id"): "رقم قومي لا مرجع صف",
    ("medical.Patient", "national_id"): "رقم قومي لا مرجع صف",
    # رقم العميل القومي/الجواز (عمود «ID» في شيت إقرار القيمة المضافة):
    # نص شخصي لا مرجع صف — ينتقل كما هو مع نسخة الشركة.
    ("partners.Customer", "national_id"): "رقم قومي لا مرجع صف",
    ("integrations.IntegrationSettings", "client_id"): "معرّف عند جهة خارجية",
    ("integrations.IntegrationSettings", "device_id"): "معرّف جهاز خارجي",
    ("integrations.RawPunch", "external_id"): "معرّف عند جهة خارجية",
    # معرّف الإرسال عند مصلحة الضرائب (submissionId): نص من الجهة، لا صف
    # في القاعدة — ينتقل كما هو حتى تبقى متابعة الحالة ممكنة بعد الاستعادة.
    ("integrations.EInvoiceSubmission", "authority_submission_id"): "معرّف عند جهة خارجية",
}


def plain_id_target(label, field_name, row, package_rows=None, global_refs=None):
    """موديل هدف معرّف عادي واحد، أو None إن كان النوع مجهولًا.

    `row` صف النسخة الأصلي (يحمل نوع المستند/الاتجاه)، و`package_rows`
    صفوف الحزمة كلها (لشيك التوزيع: الاتجاه على الشيك الأب)،
    و`global_refs` هويات المراجع العامة من الـmanifest (للمرفق:
    نوع المحتوى يحدد موديل المستند).
    """
    fixed = PLAIN_ID_FIXED.get((label, field_name))
    if fixed:
        return fixed
    if label == "attachments.Attachment" and field_name == "object_id":
        identity = ((global_refs or {}).get("contenttypes.ContentType") or {}).get(str(row.get("content_type_id")))
        if identity:
            try:
                model = apps.get_model(identity.get("app_label"), identity.get("model"))
            except (LookupError, ValueError):
                return None
            return model._meta.label if model is not None else None
        return None
    if label == "approvals.FinancialApprovalRequest" and field_name == "document_id":
        return APPROVAL_DOC_MODELS.get(str(row.get("doc_type") or ""))
    if label == "cheques.Cheque" and field_name == "related_invoice_id":
        return "retail.SalesInvoice" if row.get("kind") == "RECEIVED" else "purchasing.PurchaseInvoice"
    if label == "cheques.ChequeAllocation" and field_name == "invoice_id":
        cheque_id = row.get("cheque_id")
        for cheque in (package_rows or {}).get("cheques.Cheque") or []:
            if cheque.get("id") == cheque_id:
                return "retail.SalesInvoice" if cheque.get("kind") == "RECEIVED" else "purchasing.PurchaseInvoice"
        return None
    if field_name == "source_id" and label in {
        "accounting.JournalEntry",
        "retail.StockMovement",
        "retail.StockCostLayer",
        "retail.StockLayerConsumption",
    }:
        return JOURNAL_SOURCE_MODELS.get(str(row.get("source_type") or "").strip())
    if label == "notifications.EmailLog" and field_name == "related_id":
        return EMAIL_RELATED_MODELS.get(str(row.get("related_type") or "").strip())
    if label == "audit.DocumentNote" and field_name == "object_id":
        return RESOURCE_TYPE_MODELS.get(str(row.get("resource_type") or "").strip())
    return None


def plain_id_fields(model):
    """حقول المعرّف العادي في موديل: عددية/نصية باسم *_id وليست FK.

    `id` نفسه مفتاح الصف (يُعاد ربطه عبر pk_map)، وحقول FK attnameها
    *_id لكنها علاقات حقيقية تُترجم في `_remap`.
    """
    out = []
    for field in model._meta.concrete_fields:
        if field.is_relation or field.name == "id":
            continue
        if not field.name.endswith("_id"):
            continue
        if field.get_internal_type() in {
            "PositiveIntegerField",
            "PositiveBigIntegerField",
            "IntegerField",
            "BigIntegerField",
            "CharField",
        }:
            out.append(field)
    return out


def cleared_value(field):
    """قيمة التصفير الآمنة لحقل معرّف عادي غير محلول."""
    if field.null:
        return None
    if field.get_internal_type() == "CharField":
        return ""
    return 0
