from django.urls import path

from .views import (
    AnalyticalExpensesView,
    ApAgingView,
    ArAgingView,
    BalanceSheetView,
    CashFlowView,
    DashboardSummaryView,
    EquityStatementView,
    GeneralLedgerView,
    IncomeStatementView,
    PartnerStatementView,
    PayrollTaxView,
    PurchaseByProductView,
    PurchaseBySupplierView,
    PurchaseOnTimeDeliveryView,
    PurchasePriceVarianceView,
    RatiosView,
    SalesByCustomerView,
    SalesByPeriodView,
    SalesByProductView,
    SalesTaxView,
    SocialInsuranceView,
    StockReportView,
    TopSuppliersView,
    TrialBalanceComparisonView,
)

urlpatterns = [
    path("dashboard-summary/", DashboardSummaryView.as_view(), name="dashboard-summary"),
    path("income-statement/", IncomeStatementView.as_view(), name="income-statement"),
    path("balance-sheet/", BalanceSheetView.as_view(), name="balance-sheet"),
    path("equity-statement/", EquityStatementView.as_view(), name="equity-statement"),
    path("ar-aging/", ArAgingView.as_view(), name="ar-aging"),
    path("ap-aging/", ApAgingView.as_view(), name="ap-aging"),
    path("sales-by-product/", SalesByProductView.as_view(), name="sales-by-product"),
    path("sales-by-customer/", SalesByCustomerView.as_view(), name="sales-by-customer"),
    path("sales-by-period/", SalesByPeriodView.as_view(), name="sales-by-period"),
    path("stock/", StockReportView.as_view(), name="stock-report"),
    # المرحلة 7 — القوائم المالية بسنة المقارنة + النسب المالية (من النواة).
    path("trial-balance/", TrialBalanceComparisonView.as_view(), name="trial-balance-comparison"),
    path("cash-flow/", CashFlowView.as_view(), name="cash-flow"),
    path("ratios/", RatiosView.as_view(), name="financial-ratios"),
    # التقارير الضريبية حسب البلد — من النواة (تقرأ النتائج المخزنة فقط).
    path("payroll-tax/", PayrollTaxView.as_view(), name="payroll-tax"),
    path("social-insurance/", SocialInsuranceView.as_view(), name="social-insurance"),
    path("sales-tax/", SalesTaxView.as_view(), name="sales-tax"),
    # دفتر الأستاذ العام + المساعد + المصروف التحليلي — من النواة.
    path("general-ledger/", GeneralLedgerView.as_view(), name="general-ledger"),
    path("partner-statement/", PartnerStatementView.as_view(), name="partner-statement"),
    path("analytical-expenses/", AnalyticalExpensesView.as_view(), name="analytical-expenses"),
    # تحليلات المشتريات (الحزمة ب).
    path("purchase-by-supplier/", PurchaseBySupplierView.as_view(), name="purchase-by-supplier"),
    path("purchase-by-product/", PurchaseByProductView.as_view(), name="purchase-by-product"),
    path("purchase-price-variance/", PurchasePriceVarianceView.as_view(), name="purchase-price-variance"),
    path("purchase-on-time-delivery/", PurchaseOnTimeDeliveryView.as_view(), name="purchase-on-time-delivery"),
    path("top-suppliers/", TopSuppliersView.as_view(), name="top-suppliers"),
]
