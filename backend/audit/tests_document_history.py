"""سجل حياة المستندات: كل مستند عليه حركة يعلن سجله وصلاحية قراءته.

الاختبارات هنا تحرس العقد المشترك: كل واجهة مستند تضيف إجراء `history`
محميًا بصلاحية قراءة المستند نفسه (لا بصلاحية التدقيق العام)، والحقول
المتتبعة في HR لا تحمل الأسرار المشفّرة.
"""

from django.test import SimpleTestCase, TestCase

from accounting.views import JournalEntryViewSet
from contracting.views import MaterialIssueReturnViewSet, MaterialIssueViewSet
from audit.history import document_history_queryset
from audit.models import AuditLog
from contracting.views import ProgressBillingViewSet
from logistics.views import WaybillViewSet
from hr.audit_trail import hr_audit_fields
from hr.models import Employee, EmployeeBonus
from hr.views import BonusRunViewSet, SalaryIncreaseDecisionViewSet
from purchasing.views import (
    PurchaseInvoiceViewSet,
    PurchaseOrderViewSet,
    PurchaseReturnViewSet,
    SupplierPaymentViewSet,
)
from retail.views import CustomerReceiptViewSet, SalesInvoiceViewSet, SalesOrderViewSet, SalesReturnViewSet


class DocumentHistoryWiringTests(SimpleTestCase):
    """كل مستند يعلن نوع تدقيقه وصلاحية قراءته، ويقدّم إجراء history."""

    cases = (
        (SalesInvoiceViewSet, "sales_invoice", ("retail", "view")),
        (SalesReturnViewSet, "sales_return", ("retail", "view")),
        (CustomerReceiptViewSet, "customer_receipt", ("retail", "view")),
        (PurchaseOrderViewSet, "purchase_order", ("purchasing", "view")),
        (PurchaseInvoiceViewSet, "purchase_invoice", ("purchasing", "view")),
        (PurchaseReturnViewSet, "purchase_return", ("purchasing", "view")),
        (SupplierPaymentViewSet, "supplier_payment", ("purchasing", "view")),
        (JournalEntryViewSet, "journal_entry", ("accounting", "view")),
        (ProgressBillingViewSet, "progress_billing", ("contracting", "view")),
        # LM-003: السجل يعرض الراتب القديم والجديد، فقراءته بصلاحية الرواتب.
        (SalaryIncreaseDecisionViewSet, "salary_increase_decision", ("hr", "view_payroll")),
        (BonusRunViewSet, "bonus_run", ("hr", "view")),
        (SalesOrderViewSet, "sales_order", ("retail", "view")),
        (MaterialIssueViewSet, "material_issue", ("contracting", "view")),
        (MaterialIssueReturnViewSet, "material_issue_return", ("contracting", "view")),
        (WaybillViewSet, "waybill", ("logistics", "view")),
    )

    @staticmethod
    def _permission_pairs(value):
        """زوج (موديول، إجراء) واحد أو بدائل `either(...)` — قائمة أزواج."""
        return (value,) if isinstance(value[0], str) else tuple(value)

    def test_each_document_declares_its_history(self):
        for viewset, resource_type, read_permission in self.cases:
            with self.subTest(viewset=viewset.__name__):
                self.assertEqual(viewset.history_resource_type, resource_type)
                for key in ("history", "notes"):
                    pairs = self._permission_pairs(viewset.permission_map[key])
                    # السجل والملاحظات تُقرأ بصلاحية العرض الأصلية للمستند.
                    # البدائل (either) مسموحة، لكن الأصل لازم يبقى ضمنها،
                    # وكل بديل لازم يكون «view» — لا صلاحية كتابة تفتح السجل.
                    self.assertIn(read_permission, pairs)
                    self.assertTrue(all(action == read_permission[1] for _, action in pairs), pairs)
                # الملاحظات تُقرأ بنفس صلاحية السجل (تُضاف تلقائيًا).
                self.assertEqual(viewset.permission_map["notes"], viewset.permission_map["history"])
                actions = {action.__name__ for action in viewset.get_extra_actions()}
                self.assertIn("history", actions)


class HrAuditFieldTests(SimpleTestCase):
    """الحقول المتتبعة في HR: بيانات العمل نعم، الأسرار المشفّرة لا."""

    def test_secrets_are_never_in_the_snapshot(self):
        fields = hr_audit_fields(Employee)
        self.assertNotIn("national_id", fields)
        self.assertNotIn("bank_account", fields)
        self.assertIn("basic_salary", fields)
        self.assertIn("branch", fields)

    def test_business_fields_are_tracked(self):
        self.assertIn("amount", hr_audit_fields(EmployeeBonus))
        self.assertIn("reason", hr_audit_fields(EmployeeBonus))
        # أعمدة التتبُّع الزمني والفاعل لا قيمة لها في «قديم ← جديد».
        self.assertNotIn("created_at", hr_audit_fields(EmployeeBonus))
        self.assertNotIn("created_by", hr_audit_fields(EmployeeBonus))


class DocumentHistoryQuerysetTests(TestCase):
    """الاستعلام المشترك: مستند واحد فقط، والأحدث أولًا (ترتيب chatter)."""

    def test_filters_by_type_and_document_and_orders(self):
        AuditLog.objects.create(resource_type="purchase_order", object_id=1, action="create")
        AuditLog.objects.create(resource_type="purchase_order", object_id=1, action="update")
        AuditLog.objects.create(resource_type="purchase_order", object_id=2, action="create")
        AuditLog.objects.create(resource_type="purchase_invoice", object_id=1, action="create")

        rows = document_history_queryset(company=None, resource_type="purchase_order", object_id=1)

        self.assertEqual([row.action for row in rows], ["update", "create"])
