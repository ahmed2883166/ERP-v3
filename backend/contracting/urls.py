from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    ContractAdvanceViewSet,
    ContractAdvanceRefundViewSet,
    ContractPenaltySettlementViewSet,
    MaterialLossViewSet,
    ProjectResourceCostViewSet,
    BillingCollectionViewSet,
    BillingLineViewSet,
    BOQItemViewSet,
    ContractViewSet,
    ContractingInvoiceAdjustmentItemViewSet,
    ContractingInvoiceAdjustmentViewSet,
    DirectExpenseViewSet,
    MaterialIssueReturnViewSet,
    MaterialIssueViewSet,
    ProgressBillingViewSet,
    ProjectViewSet,
    RetentionReleaseViewSet,
    SubcontractorCertificateViewSet,
    SubcontractorContractLineViewSet,
    SubcontractorContractViewSet,
    SubcontractorPaymentViewSet,
    SubcontractorRetentionReleaseViewSet,
    SubcontractorViewSet,
)

router = DefaultRouter()
router.register("projects", ProjectViewSet, basename="project")
router.register("contracts", ContractViewSet, basename="contract")
router.register("contract-advances", ContractAdvanceViewSet, basename="contract-advance")
router.register("contract-advance-refunds", ContractAdvanceRefundViewSet, basename="contract-advance-refund")
router.register(
    "contract-penalty-settlements", ContractPenaltySettlementViewSet, basename="contract-penalty-settlement"
)
router.register("boq-items", BOQItemViewSet, basename="boq-item")
router.register("subcontractors", SubcontractorViewSet, basename="subcontractor")
router.register("subcontractor-contracts", SubcontractorContractViewSet, basename="subcontractor-contract")
router.register(
    "subcontractor-contract-lines", SubcontractorContractLineViewSet, basename="subcontractor-contract-line"
)
router.register("subcontractor-payments", SubcontractorPaymentViewSet, basename="subcontractor-payment")
router.register(
    "subcontractor-retention-releases",
    SubcontractorRetentionReleaseViewSet,
    basename="subcontractor-retention-release",
)
router.register("subcontractor-certificates", SubcontractorCertificateViewSet, basename="subcontractor-certificate")
router.register("billings", ProgressBillingViewSet, basename="billing")
router.register(
    "invoice-adjustment-items", ContractingInvoiceAdjustmentItemViewSet, basename="contracting-adjustment-item"
)
router.register("invoice-adjustments", ContractingInvoiceAdjustmentViewSet, basename="contracting-adjustment")
router.register("billing-lines", BillingLineViewSet, basename="billing-line")
router.register("billing-collections", BillingCollectionViewSet, basename="billing-collection")
router.register("retention-releases", RetentionReleaseViewSet, basename="retention-release")
router.register("material-issues", MaterialIssueViewSet, basename="material-issue")
router.register("material-losses", MaterialLossViewSet, basename="material-loss")
router.register("project-resource-costs", ProjectResourceCostViewSet, basename="project-resource-cost")
router.register("material-issue-returns", MaterialIssueReturnViewSet, basename="material-issue-return")
router.register("direct-expenses", DirectExpenseViewSet, basename="direct-expense")

urlpatterns = [path("", include(router.urls))]
