"""حراسة الحذف مشروطة في كل مستند — تغطية الأجهزة كلها لا عيّنة منها.

قاعدة أحمد (٢٨/١٢): «أي حاجة دخلت خزينة أو شيك لا يمكن أن تُحذف». الحارس
`core.document_guards.assert_not_treasury_linked` يُنادى في `perform_destroy`
لكل مستند بيقبل الحذف. الاختبار يفحص المصدر نفسه، فإضافة ViewSet جديد بلا
الحارس تسقط هنا بدل ما تكتشف في الإنتاج.

(الشاشات اللي بترفض الحذف رفضًا مطلقًا — دفعات/تحصيلات/مصروفات/ذمم طبية —
مش محتاجة الحارس لأنها ما بتحذفش أصلًا، ومش داخلة القايمة.)
"""

import inspect

from django.test import SimpleTestCase

from assets.views import (
    AssetComponentViewSet,
    AssetCountViewSet,
    AssetMovementViewSet,
    AssetPhysicalInventoryViewSet,
    AssetViewSet,
)
from contracting.views import (
    BillingLineViewSet,
    ContractViewSet,
    ContractingInvoiceAdjustmentItemViewSet,
    MaterialIssueViewSet,
    MaterialLossViewSet,
    ProjectResourceCostViewSet,
    SubcontractorCertificateViewSet,
)
from logistics.views import (
    OwnerClaimViewSet,
    ShipmentViewSet,
    TransportInvoiceAdjustmentItemViewSet,
    TransportInvoiceAdjustmentViewSet,
    TripViewSet,
    WaybillExtraChargeViewSet,
    WaybillViewSet,
)
from medical.views import (
    MedicalInvoiceAdjustmentItemViewSet,
    MedicalInvoiceAdjustmentViewSet,
    MedicalPackageViewSet,
    VisitInvoiceViewSet,
)
from procurement.views import (
    CustomerRefundViewSet,
    LandedCostViewSet,
    PurchaseRequisitionViewSet,
    PurchaseServiceAcceptanceViewSet,
    SupplierRefundViewSet,
)
from treasury.views import TreasuryAccountViewSet, TreasuryFxTransactionViewSet, TreasuryTransferViewSet

GUARDED = [
    # medical
    MedicalInvoiceAdjustmentItemViewSet,
    MedicalInvoiceAdjustmentViewSet,
    VisitInvoiceViewSet,
    MedicalPackageViewSet,
    # contracting
    ContractViewSet,
    SubcontractorCertificateViewSet,
    BillingLineViewSet,
    ContractingInvoiceAdjustmentItemViewSet,
    MaterialIssueViewSet,
    ProjectResourceCostViewSet,
    MaterialLossViewSet,
    # procurement
    PurchaseRequisitionViewSet,
    LandedCostViewSet,
    CustomerRefundViewSet,
    SupplierRefundViewSet,
    PurchaseServiceAcceptanceViewSet,
    # logistics
    ShipmentViewSet,
    TripViewSet,
    WaybillViewSet,
    WaybillExtraChargeViewSet,
    OwnerClaimViewSet,
    TransportInvoiceAdjustmentItemViewSet,
    TransportInvoiceAdjustmentViewSet,
    # assets
    AssetViewSet,
    AssetComponentViewSet,
    AssetMovementViewSet,
    AssetCountViewSet,
    AssetPhysicalInventoryViewSet,
    # treasury
    TreasuryAccountViewSet,
    TreasuryTransferViewSet,
    TreasuryFxTransactionViewSet,
]


class DeleteGuardWiringTests(SimpleTestCase):
    def test_every_listed_document_calls_the_guard(self):
        missing = []
        for viewset in GUARDED:
            source = inspect.getsource(viewset.perform_destroy)
            if "assert_not_treasury_linked" not in source:
                missing.append(viewset.__name__)
        self.assertEqual(missing, [], f"مستندات بلا حارس حذف: {missing}")
