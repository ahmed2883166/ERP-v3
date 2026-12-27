"""حارس التغطية: لا دالة تعديل في الموديولات المالية بلا حدث تدقيق.

الاختبار يمسح كود كل موديول (شجرة AST لا قائمة يدوية)، ويعتبر كل دالة
`@transaction.atomic` أو تبدأ بفعل تعديل «دالة تعديل». تمرّ الدالة إذا
كانت مغلّفة بـ`audited` أو كانت تكتب حدثها بنفسها عبر
log_action / log_model_change / _log. أي دالة تعديل جديدة تُضاف بلا
أحد الأمرين تُفشل هذا الاختبار — فلا يعود مسار مالي يمرّ صامتًا.

الإعفاءات مكتوبة هنا صراحةً مع سببها، ومُتحقَّق منها: إعفاء لا يقابل
دالة مُعلَّمة فعلًا (دالة حُذفت أو أُعيدت تسميتها) يُفشل الاختبار أيضًا،
فلا تتراكم إعفاءات ميتة تُخفي فجوات جديدة.
"""

from django.test import SimpleTestCase

from audit.registry import audit_gaps, audited_functions

# الموديولات التي تحرّك أموالًا أو مستندات مالية.
AUDITED_MODULES = (
    "contracting.services",
    "purchasing.services",
    "retail.services",
    "assets.services",
    "hr.services",
    "logistics.services",
    "medical.services",
    "partners.services",
    "reconciliation.services",
    "services.services",
    "tax.services",
    "treasury.services",
    "warehouses.services",
    # موديولات كانت خارج الفحص رغم أنها تسجّل: إضافتها تمنع أي دالة
    # جديدة فيها من المرور بلا حدث.
    "accruals.services",
    "budgets.services",
    "cash_commitments.services",
    "cheques.services",
    "currency.services",
    "custody.services",
    "petty_cash.services",
    "price_lists.services",
    "procurement.services",
)

# استثناءات مكتوبة بسبتها — كل سبب يشرح أين يُسجَّل الحدث فعلًا.
EXEMPT = {
    "contracting.services": {},
    "purchasing.services": {
        "apply_invoice_currency_totals": "حساب إجماليات على كائن غير محفوظ — لا يكتب صفًا؛ الحفظ والتسجيل في create/post فاتورة الشراء.",
    },
    "retail.services": {
        "assert_discount_authorized": (
            "حارس لا يكتب شيئًا: يقرأ حد الخصم وصلاحية المعتمد وطلب الاعتماد ثم يرفع استثناءً أو يعود — "
            "حدث الترحيل نفسه (post_sales_invoice) يسجّل القرار. الاسم يبدأ بـassert فالتقطه حارس التغطية."
        ),
        "post_dated_settled_map": (
            "دالة قراءة: تبني خريطة ما سدّدته الشيكات المؤجلة لعميل واحد ولا تكتب صفًا؛ "
            "اسمها يبدأ بـpost فالتقطها حارس التغطية. الترحيل نفسه في مسار الشيك."
        ),
        "apply_sales_invoice_adjustments": (
            "إعادة حساب بنود مسودة على كائن قيد التعديل — لا تكتب مستندًا مرحّلًا؛ حدث create/update للفاتورة نفسه يسجّل الحفظ."
        ),
        "convert_quotation_to_order": (
            "الواجهة تسجّل التحويل بـlog_model_change مع لقطة العرض والمستند الهدف "
            "(retail/tests_audit_state_events.py يثبّت الحدث)؛ تسجيله هنا يعطي حدثين لنفس القرار."
        ),
        "reverse_sales_invoice_and_returns": (
            "مسار مركّب: كل عكس داخلي (reverse_sales_return ثم reverse_sales_invoice) يسجّل حدثه بنفسه، فحدث ثالث كان سيكرر الأثر."
        ),
        "allocate_customer_advance": (
            "مغلّف رفيع: يتحقق من الشروط ثم يفوّض _post_customer_advance_allocation الذي يسجّل customer_advance/allocate "
            "مع رقم الفاتورة والقيد — تسجيله هنا يعطي حدثين لنفس القرار."
        ),
        "consume_customer_advances_on_invoice": (
            "مغلّف دفعة عند ترحيل الفاتورة: كل تخصيص داخلي يمرّ بـ_post_customer_advance_allocation الذي يسجّل حدثه بنفسه."
        ),
        "post_dated_settled_on_invoice": (
            "دالة قراءة فقط — بترجع مبلغًا (ما سدّدته الشيكات الواردة المؤجلة على فاتورة) ولا تكتب صفًا؛ "
            "الاسم يبدأ بـpost_ فالتقطها حارس التغطية. يثبت خلوّها من الكتابة اختبار "
            "cheques/tests_dec20_b32_post_dated_received.py::test_settlement_read_helper_does_not_write."
        ),
    },
    "assets.services": {
        "post_partial_depreciation": (
            "التسجيل داخل _post_depreciation: حدث asset/post لكل أصل مرحّل بقسطه — تكراره هنا يعطي حدثين لنفس القيد."
        ),
        "reverse_disposal": (
            "العكس يمرّ بـ_sync_disposal_journal_reversal الذي يسجّل asset/reverse، وpost عند إعادة تطبيق الاستبعاد."
        ),
        "create_impairment_reversal": (
            "مسودة عكس اضمحلال بلا قيد؛ post_impairment_reversal هو من يسجّل الحدث عند الترحيل."
        ),
    },
    "hr.services": {
        "annual_tax_adjustment": (
            "حساب فرق التسوية الضريبية السنوية: يُرجع مبلغًا (أو None) ولا يكتب صفًا — "
            "الحدث يسجّله حفظ/ترحيل دورة المرتبات نفسه."
        ),
        "apply_insurance_state_as_of": (
            "يغيّر كائن الموظف في الذاكرة فقط بلا حفظ (إجازات-٤: الكتابة على الملف تفسد إعادة "
            "احتساب فترة قديمة). الكتابة الوحيدة داخله هي إسناد البنود النظامية، وهي تسجّل "
            "حدثها بنفسها في _ensure_statutory_insurance_assignments عبر log_action "
            "(statutory_components_assigned)."
        ),
    },
    "medical.services": {
        "check_doctor_free": "فحص تعارض مواعيد للقراءة فقط داخل معاملة — لا يغيّر شيئًا.",
        "settle_expired_packages_by_policy": (
            "مغلّف دفعة: يمرّ على الباقات المنتهية ويستدعي settle_expired_patient_package لكل واحدة، "
            "وهي تكتب حدث patient_package/settle بنفسها (log_action) — تسجيله هنا يعطي حدثين لنفس القرار."
        ),
        "allocate_patient_advance": (
            "مغلّف رفيع يتحقق ويمرّر إلى _post_patient_advance_allocation الذي يكتب حدث "
            "«allocate» على patient_advance بنفسه — تسجيله هنا يعطي حدثين لنفس القرار."
        ),
        "consume_patient_advances_on_invoice": (
            "استهلاك تلقائي يمرّ على نفس _post_patient_advance_allocation الذي يسجّل الحدث "
            "لكل تخصيص؛ التسجيل في المستدعي يضاعف الأحداث بلا معلومة جديدة."
        ),
    },
    "partners.services": {
        "adjust_customer_opening_balance": "مغلّف رفيع يستدعي _adjust_opening_balance الذي يسجّل قديم ← جديد والسبب.",
        "adjust_supplier_opening_balance": "مغلّف رفيع يستدعي _adjust_opening_balance الذي يسجّل قديم ← جديد والسبب.",
        "set_opening_balance": (
            "مغلّف رفيع لمسار استيراد Excel يستدعي _adjust_opening_balance نفسه الذي يسجّل "
            "قديم ← جديد والسبب — تسجيله هنا يعطي حدثين لنفس القرار."
        ),
    },
    "services.services": {
        "generate_due_invoices": "مغلّف دفعة: كل دورة يولّدها generate_billing_cycle تسجّل حدثها بنفسها.",
        "release_services_for_invoice": "مغلّف: release_invoiced_order و release_billing_cycle يسجّلان كل مستند.",
    },
    "logistics.services": {
        "recognize_waybill_costs_for_invoice": "أثر محاسبي بحت: كل قيد يسجّله post_journal (journal_entry/post).",
        "reverse_waybill_costs_for_invoice": "عكس قيد: reverse_journal يسجّل journal_entry/reverse.",
        "reverse_waybill_unbilled_revenue_for_invoice": "عكس قيد إيراد غير مفوتر — يسجّله reverse_journal.",
        "restore_waybill_unbilled_revenue_for_invoice": "إعادة إثبات قيد — يسجّله post_journal.",
        "sync_waybill_invoice_status": (
            "مزامنة مشتقة: حالة البوليصة تُشتق من حالة فاتورتها وقيدها، وحدث الترحيل/العكس "
            "يسجّله مسار الفاتورة نفسه، ومسار التحرير (release_waybills_of_deleted_invoice) "
            "يسجّل سطره — تسجيله هنا يعطي حدثين لنفس القرار."
        ),
        "settle_owner_claim": "غلاف يفوّض _settle_owner_claim_atomic الذرّية التي تكتب الحدث — تسجيله هنا يضاعف الحدث.",
        "post_owner_advance": "غلاف يفوّض _post_owner_advance_atomic الذرّية التي تكتب الحدث — تسجيله هنا يضاعف الحدث.",
        "issue_owner_advance": "مسودة ثم ترحيل بنفس الحارس؛ الحدث يكتبه post_owner_advance الذرّي.",
        "post_insurance_release": "غلاف يفوّض _post_insurance_release_atomic الذرّية التي تكتب الحدث — تسجيله هنا يضاعف الحدث.",
        "release_insurance": "مسار إفراج يمرّ بالترحيل الذرّي الذي يكتب الحدث؛ لا يكتب مستندًا بنفسه.",
    },
    "treasury.services": {},
    "reconciliation.services": {
        "match_proposals": (
            "اقتراحات مطابقة للعرض فقط (persisted=False) — لا تكتب شيئًا؛ الاسم يبدأ بـmatch_ فيلتقطه الحارس."
        ),
    },
    "accruals.services": {},
    "budgets.services": {
        "record_budget_revision": (
            "نسخة الموازنة نفسها هي سجل الأثر (قديم ← جديد + الفاعل + الوقت + السبب)، وكل مسار "
            "يستدعيها (save_grid وCRUD السطور) يكتب حدث التدقيق على سطر الموازنة نفسه في نفس "
            "المعاملة — تسجيلها هنا يعطي حدثين لنفس التغيير."
        ),
    },
    "cash_commitments.services": {},
    "cheques.services": {},
    "currency.services": {
        "convert_to_base": "تحويل حسابي بحت (ضرب وتقريب للقرش) — لا يكتب صفًا ولا يمسّ مستندًا.",
        "convert_from_base": "تحويل حسابي بحت (قسمة وتقريب للقرش) — لا يكتب صفًا ولا يمسّ مستندًا.",
    },
    "custody.services": {},
    "petty_cash.services": {},
    "price_lists.services": {},
    "procurement.services": {},
    "tax.services": {
        "pay_vat_return": (
            "مغلّف رفيع: يفوّض settle_vat_return الذي يسجّل الحدث بنفسه (نفس الدالة تخدم الكاملة والجزئية "
            "والمقاصة)، فتسجيله هنا يعطي حدثين لنفس القرار."
        ),
    },
    "warehouses.services": {},
}


class AuditCoverageTests(SimpleTestCase):
    def test_every_mutating_service_function_is_audited(self):
        for module in AUDITED_MODULES:
            with self.subTest(module=module):
                gaps = audit_gaps(module, exempt=EXEMPT[module])
                self.assertEqual(
                    gaps,
                    [],
                    f"دوال تعديل بلا حدث تدقيق في {module}: "
                    + ", ".join(f"{name} (سطر {line})" for name, line in gaps),
                )

    def test_exemptions_match_real_functions(self):
        """إعفاء ميت (دالة اختفت) يُفشل الاختبار بدل أن يخفي فجوة جديدة."""
        for module in AUDITED_MODULES:
            with self.subTest(module=module):
                flagged = {name for name, _ in audit_gaps(module)}
                stale = sorted(set(EXEMPT[module]) - flagged)
                self.assertEqual(stale, [], f"إعفاءات لا تقابل دوال تعديل في {module}: {stale}")

    def test_every_exempt_module_is_audited(self):
        """إعفاء لموديول خارج القائمة يعني تغطية وهمية: القائمة هي ما يُفحص."""
        extra = sorted(set(EXEMPT) - set(AUDITED_MODULES))
        self.assertEqual(extra, [], f"إعفاءات لموديولات غير مفحوصة: {extra}")

    def test_registry_is_populated(self):
        registered = audited_functions()
        self.assertTrue(registered, "سجل التدقيق المركزي فارغ — لا دالة مغلّفة بـaudited.")
        for key, info in registered.items():
            with self.subTest(function=key):
                self.assertTrue(callable(info["function"]))
                self.assertTrue(info["resource_type"])
