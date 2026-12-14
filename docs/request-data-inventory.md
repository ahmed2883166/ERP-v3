# جرد مواضع `request.data` المباشرة في الـViews

كل موضع يقرأ `request.data` في مسار كتابة (إنشاء/تعديل/إجراء) بدل مسلسل:
لا تحقق على مستوى الحقل، حقل مجهول يمرّ صامتًا، ورسالة خدمة بدل رسالة حقل.

- إجمالي المواضع: **183** (في 32 موديول)
- مُصلَحة: **16**
- باقية: **167** — منها **91** تلمس فلوسًا أو أرصدة (أولوية أولى)

## مُصلَحة

| الموديول | الـViewSet | الإجراء |
|---|---|---|
| cheques | ChequeViewSet | clear |
| cheques | ChequeViewSet | create |
| cheques | ChequeViewSet | deposit |
| cheques | ChequeViewSet | partial_update |
| treasury | TreasuryTransferViewSet | create |
| treasury | TreasuryTransactionViewSet | create |
| treasury | TreasuryFxTransactionViewSet | create |
| assets | AssetViewSet | record_production |
| cash_commitments | CashCommitmentViewSet | cancel |
| cash_commitments | CashCommitmentViewSet | create |
| cash_commitments | CashCommitmentViewSet | pay |
| custody | CustodyViewSet | create |
| custody | CustodyViewSet | settle |
| logistics | InsuranceReleaseViewSet | create |
| logistics | OwnerSettlementViewSet | create |
| petty_cash | PettyCashFundViewSet | create |

## باقية — أولوية أولى (فلوس وأرصدة)

| الموديول | الـViewSet | الإجراء |
|---|---|---|
| accounting | AccountingSettingsView | patch |
| accounting | JournalEntryViewSet | create |
| accounting | OpeningEntryView | post |
| accruals | - | _expense_account |
| accruals | - | _treasury_account |
| accruals | AccrualViewSet | create |
| accruals | AccrualViewSet | installments |
| accruals | AccrualViewSet | pay |
| accruals | AccrualViewSet | reverse |
| accruals | AmortizationRunView | post |
| accruals | AmortizationViewSet | reverse |
| accruals | PrepaymentViewSet | amortize |
| accruals | PrepaymentViewSet | create |
| assets | AssetCountViewSet | create |
| assets | AssetCountViewSet | mark_line |
| assets | AssetImpairmentReversalViewSet | create |
| assets | AssetImpairmentReversalViewSet | reverse |
| assets | AssetInsuranceClaimViewSet | approve |
| assets | AssetInsuranceClaimViewSet | collect |
| assets | AssetInsuranceClaimViewSet | create |
| assets | AssetInsuranceClaimViewSet | reverse_collection |
| assets | AssetInsuranceClaimViewSet | settle |
| assets | AssetMovementViewSet | create |
| assets | AssetPhysicalInventoryViewSet | create |
| assets | AssetPhysicalInventoryViewSet | mark_line |
| assets | AssetPhysicalInventoryViewSet | resolve_line |
| assets | AssetViewSet | acquire_cash |
| assets | AssetViewSet | acquire_invoice |
| assets | AssetViewSet | change_estimate |
| assets | AssetViewSet | dispose |
| assets | AssetViewSet | dispose_component |
| assets | AssetViewSet | impair |
| assets | AssetViewSet | replace_component |
| assets | AssetViewSet | revalue |
| assets | DepreciationRunView | post |
| contracting | BillingCollectionViewSet | create |
| contracting | ContractingInvoiceAdjustmentViewSet | perform_create |
| contracting | DirectExpenseViewSet | create |
| contracting | ProgressBillingViewSet | collect |
| contracting | ProgressBillingViewSet | release |
| contracting | SubcontractorCertificateViewSet | create |
| contracting | SubcontractorPaymentViewSet | create |
| custody | CustodySettlementViewSet | reverse |
| custody | CustodyViewSet | reverse_issue |
| logistics | DriverCustodyViewSet | create |
| logistics | OwnerAdvanceViewSet | create |
| logistics | TripExpenseViewSet | create |
| logistics | WaybillViewSet | create_invoice |
| logistics | WaybillViewSet | deliver |
| medical | InsuranceClaimViewSet | decide |
| medical | InsuranceClaimViewSet | dispute |
| medical | LabOrderViewSet | record_result |
| medical | VisitInvoiceViewSet | collect |
| medical | VisitInvoiceViewSet | reverse |
| medical | VisitViewSet | create |
| medical | VisitViewSet | create_invoice |
| petty_cash | PettyCashFundViewSet | close |
| petty_cash | PettyCashFundViewSet | count |
| petty_cash | PettyCashFundViewSet | expense |
| petty_cash | PettyCashFundViewSet | handover |
| petty_cash | PettyCashFundViewSet | settle |
| purchasing | SupplierAdvanceViewSet | create |
| purchasing | SupplierPaymentViewSet | create |
| purchasing | SupplierPaymentViewSet | post |
| purchasing | SupplierRFQViewSet | award |
| retail | CustomerAdvanceViewSet | create |
| retail | CustomerAdvanceViewSet | recognize |
| retail | CustomerReceiptViewSet | create |
| retail | OpeningStockViewSet | create |
| retail | OpeningStockViewSet | reverse |
| retail | PosPreviewView | post |
| retail | PosSaleView | post |
| retail | PosSessionViewSet | close |
| retail | SalesInvoiceViewSet | cancel |
| retail | SalesInvoiceViewSet | post |
| retail | SalesInvoiceViewSet | reject |
| retail | SalesInvoiceViewSet | return_to_draft |
| retail | SalesInvoiceViewSet | reverse |
| retail | SalesOrderViewSet | convert_to_invoice |
| retail | StockAdjustmentViewSet | post |
| retail | StockCountSessionViewSet | add_line |
| retail | StockCountSessionViewSet | approve |
| retail | StockCountSessionViewSet | submit_count |
| retail | StockTransferViewSet | explicit_warehouse |
| retail | StockTransferViewSet | receive |
| retail | StockTransferViewSet | ship |
| treasury | TreasuryAccountViewSet | perform_create |
| treasury | TreasuryFxTransactionViewSet | post |
| treasury | TreasuryFxTransactionViewSet | post_unrealized |
| treasury | TreasuryFxTransactionViewSet | preview |
| treasury | TreasuryFxTransactionViewSet | reverse |

## باقية — بقية الموديولات

| الموديول | الـViewSet | الإجراء |
|---|---|---|
| alerts | TaxFilingSettingViewSet | mark_filed |
| alerts | TaxFilingSettingViewSet | save |
| approvals | DiscountPolicyView | put |
| approvals | FinancialApprovalRequestViewSet | create |
| approvals | FinancialApprovalRequestViewSet | reject |
| approvals | FinancialApprovalRequestViewSet | update |
| attachments | AttachmentViewSet | create |
| backup | BackupRestoreConfirmView | post |
| backup | BackupSettingsView | put |
| backup | ResetConfirmView | post |
| budgets | BudgetLineViewSet | save_grid |
| core | CompanyViewSet | create_with_setup |
| core | FiscalYearViewSet | reopen |
| core | RateLimitUnavailable | change_password |
| core | RateLimitUnavailable | update_theme |
| core | SetupView | post |
| core | UserViewSet | reset_password |
| core | UserViewSet | set_branch |
| currency | RevaluationView | _params |
| hr | BusinessTripViewSet | settle |
| hr | EmployeeDisciplinaryViewSet | _treasury_account_from |
| hr | EmployeeInsuranceEventViewSet | create |
| hr | EmployeeLoanViewSet | disburse |
| hr | EmployeeViewSet | change_salary |
| hr | EndOfServiceSettlementViewSet | create |
| hr | EndOfServiceSettlementViewSet | pay |
| hr | LeavePolicyView | put |
| hr | PayrollCycleViewSet | pay |
| hr | PayrollLiabilitySettlementViewSet | create |
| hr | RecruitmentCandidateViewSet | create_offer |
| hr | RecruitmentCandidateViewSet | schedule_interview |
| hr | RecruitmentInterviewViewSet | evaluate |
| hr | RecruitmentOfferViewSet | accept |
| import_export | - | _parse_mapping |
| import_export | - | _parse_upload |
| integrations | - | _device_rows |
| integrations | AttendanceSettingsView | patch |
| integrations | CsidRegistrationView | post |
| integrations | DeviceTokenViewSet | create |
| integrations | EInvoiceRecordViewSet | _invoice |
| integrations | EInvoiceRecordViewSet | preview |
| integrations | IntegrationSettingsView | patch |
| integrations | RawPunchViewSet | _rows |
| integrations | RawPunchViewSet | match |
| integrations | ZakatReturnViewSet | pay |
| modules | ActivateActivityView | post |
| modules | ActivateModuleView | post |
| modules | DeactivateModuleView | post |
| notifications | EmailLogViewSet | send_test |
| partners | - | _opening_balance_change_error |
| partners | CustomerViewSet | adjust_opening_balance |
| partners | CustomerViewSet | create |
| partners | SupplierViewSet | adjust_opening_balance |
| partners | SupplierViewSet | create |
| price_lists | PriceListViewSet | add_line |
| printing | PrintTemplateSettingViewSet | set_all |
| procurement | PurchaseRequisitionViewSet | convert_order |
| procurement | PurchaseRequisitionViewSet | convert_rfq |
| reconciliation | BankReconciliationViewSet | _create_import_mapping |
| reconciliation | BankReconciliationViewSet | _import_params |
| reconciliation | BankReconciliationViewSet | add_statement_line |
| reconciliation | BankReconciliationViewSet | confirm_match |
| reconciliation | BankReconciliationViewSet | create |
| reconciliation | BankReconciliationViewSet | import_csv |
| reconciliation | BankReconciliationViewSet | match |
| reconciliation | BankReconciliationViewSet | partial_update |
| reconciliation | BankReconciliationViewSet | unmatch |
| services | ServiceContractViewSet | generate_cycle |
| services | ServiceContractViewSet | generate_due_invoices |
| services | ServiceOrderViewSet | assign |
| services | ServiceOrderViewSet | complete |
| services | ServiceOrderViewSet | consume_materials |
| services | ServiceOrderViewSet | create_invoice |
| tax | VatReturnViewSet | create |
| tax | VatReturnViewSet | settle |
| tax | VatReturnViewSet | update |

## الطريقة

1. مسلسل كتابة صريح: الحقول المطلوبة، أنواعها، وحدودها (مبلغ موجب، تاريخ، طول نص).
2. `CompanyScopedRelatedFieldsMixin`: كل حقل مرجعي مضيَّق على شركة الطلب.
3. رفض الحقل المجهول وصدى `company` المطابق (سلوك المسلسلات القائمة).
4. قواعد العمل تبقى في الخدمة — المسلسل يفحص الحمولة فقط.
