"""سجل تغطية «سيناريو التكرار» للتقارير المالية.

قرار أُبلغ لأحمد في ٢٩/١٢/٢٠٢٦: أي شاشة أو تقرير مالي جديد لازم يكون معاه
تست بيمرّ على سيناريو التكرار — ٢ مكوّن من نفس النوع · ٢ دورة مكررة · موظف
في فرعين — لأن الأخطاء اللي وصلت العميل كانت كلها من نفس العائلة: صف
اتحسب مرتين، أو دورة اتسحبت مرتين، أو موظف اتحسب في فرعين.

السجل ده هو اللي بيحوّل الوعد إلى قاعدة بتمنع الدمج: التست
``reports/tests_duplication_rule.py`` بيفشل لو ظهر تقرير جديد في
``reports/services.py`` مش مسجَّل هنا، أو لو التست المسجَّل مش موجود.

- ``BASELINE``: تقارير كانت موجودة قبل القاعدة — مثبّتة كما هي (ratchet)،
  فلا نطالب بتغطية رجعية لكل تاريخ البرنامج، لكن أي تقرير **جديد** لازم
  يتسجّل.
- ``DUPLICATION_TESTS``: خريطة اسم التقرير → مسار التست اللي بيغطي
  سيناريو التكرار، بصيغة ``app.module.ClassName.test_name``.
"""

# تقارير موجودة قبل تفعيل القاعدة — لا تُطلب لها تغطية رجعية.
BASELINE = (
    "activity_profitability",
    "activity_revenue_codes",
    "analytical_expenses",
    "ap_aging",
    "ar_aging",
    "as_of_snapshot",
    "balance_sheet_comparison",
    "batch_reconciliation",
    "bonus_report",
    "cash_flow",
    "cash_flow_comparison",
    "cash_flow_indirect",
    "control_account_gaps",
    "custody_petty_cash_aging",
    "dashboard_summary",
    "dead_stock_report",
    "doctor_revenue",
    "employee_earnings",
    "equity_statement",
    "financial_ratios",
    "fx_reclass_review",
    "general_ledger",
    "holiday_allowance_signature_sheet",
    "income_statement_comparison",
    "insurance_wage_report",
    "inventory_book_value_reconciliation",
    "inventory_turnover_report",
    "medical_receivables_aging",
    "monthly_income_totals",
    "owner_profitability_report",
    "partner_statement",
    "partners_movements",
    "patient_statement",
    "payroll_cycle_report",
    "payroll_tax",
    "period_comparison",
    "period_depreciation",
    "project_profitability_report",
    "purchase_by_product",
    "purchase_by_supplier",
    "purchase_on_time_delivery",
    "purchase_price_variance",
    "reorder_suggestions_report",
    "salary_increase_report",
    "salary_increase_signature_sheet",
    "sales_analysis",
    "sales_by_customer",
    "sales_by_invoice",
    "sales_by_period",
    "sales_by_product",
    "sales_tax",
    "service_contract_profitability",
    "social_insurance",
    "stock_ledger",
    "stock_report",
    "subcontractor_payables_report",
    "subcontractor_statement",
    "top_suppliers",
    "trial_balance_comparison",
    "unified_aging",
    "working_capital_report",
)

# تقارير لها تست تكرار فعلي — تُضاف هنا مع التقرير الجديد.
DUPLICATION_TESTS = {
    "separate_sheet_report": (
        "reports.tests_jan2_separate_sheet.SeparateSheetDuplicationTests.test_two_applications_same_month_count_once"
    ),
    "income_statement": (
        "reports.tests_dec29_duplicate_scenarios.SameDocumentTwiceTests."
        "test_income_statement_counts_two_documents_with_the_same_reference"
    ),
    "balance_sheet": (
        "reports.tests_dec29_duplicate_scenarios.SameDocumentTwiceTests."
        "test_balance_sheet_stays_balanced_with_a_repeated_document"
    ),
    "bonus_signature_sheet": (
        "reports.tests_dec29_duplicate_scenarios.DuplicateBonusRunSheetTests."
        "test_two_runs_with_the_same_title_keep_their_own_rows"
    ),
}
