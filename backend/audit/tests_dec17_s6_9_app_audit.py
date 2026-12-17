"""مراجعة 16 ديسمبر — القسم 6، البند ٩: تطبيقات حساسة بلا سجل تدقيق.

البند الأصلي: تغييرات مالية/إدارية في ثمانية تطبيقات (alerts, attachments,
budgets, cost_centers, integrations, notifications, printing, price_lists)
لا تترك حدث تدقيق. الاختبار هنا يثبت أن المسارات التي تغيّر بيانات فعلًا
تكتب حدثًا — لا أن كل واجهة فيها المزيج بالاسم.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from audit.models import AuditLog
from price_lists.models import PriceList
from printing.models import PrintTemplateSetting
from retail.tests import make_company


class _AuditBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def events(self, resource_type):
        return AuditLog.objects.filter(company=self.company, resource_type=resource_type)


class AlertsAuditTests(_AuditBase):
    def test_saving_the_tax_calendar_writes_an_event(self):
        resp = self.client.put(
            "/api/alerts/tax-settings/save/",
            {"frequency": "quarterly", "due_day": 20},
            format="json",
        )
        self.assertIn(resp.status_code, (200, 201), resp.content)
        event = self.events("tax_filing_setting").first()
        self.assertIsNotNone(event, "حفظ التقويم الضريبي بلا حدث تدقيق")
        self.assertEqual(event.user_id, self.user.pk)

    def test_editing_the_calendar_records_the_change(self):
        self.client.put("/api/alerts/tax-settings/save/", {"frequency": "monthly", "due_day": 15}, format="json")
        resp = self.client.put(
            "/api/alerts/tax-settings/save/",
            {"frequency": "annual", "due_day": 25},
            format="json",
        )
        self.assertIn(resp.status_code, (200, 201), resp.content)
        event = self.events("tax_filing_setting").filter(action="update").first()
        self.assertIsNotNone(event, "تعديل التقويم بلا حدث تدقيق")
        changed = {change["key"] for change in event.details.get("changes", [])}
        self.assertIn("frequency", changed)


class PrintingAuditTests(_AuditBase):
    def test_changing_a_print_template_writes_an_event(self):
        setting = PrintTemplateSetting.objects.create(
            company=self.company, doc_type="sales_invoice", template="classic"
        )
        resp = self.client.patch(
            f"/api/printing/print-templates/{setting.pk}/",
            {"template": "modern"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        event = self.events("print_template_setting").first()
        self.assertIsNotNone(event, "تغيير قالب الطباعة بلا حدث تدقيق")
        changed = {change["key"] for change in event.details.get("changes", [])}
        self.assertIn("template", changed)


class CostCenterAuditTests(_AuditBase):
    def test_create_update_and_delete_are_all_audited(self):
        resp = self.client.post(
            "/api/cost_centers/cost-centers/",
            {"code": "CC-1", "name": "مبيعات"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        center_id = resp.data["id"]
        self.assertTrue(self.events("cost_center").filter(action="create").exists())

        resp = self.client.patch(
            f"/api/cost_centers/cost-centers/{center_id}/",
            {"name": "مبيعات التجزئة"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        update = self.events("cost_center").filter(action="update").first()
        self.assertIsNotNone(update, "تعديل مركز التكلفة بلا حدث تدقيق")
        changed = {change["key"] for change in update.details.get("changes", [])}
        self.assertIn("name", changed)

        resp = self.client.delete(f"/api/cost_centers/cost-centers/{center_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertTrue(self.events("cost_center").filter(action="delete").exists())


class BudgetAuditTests(_AuditBase):
    def test_budget_line_create_and_delete_are_audited(self):
        from core.services import create_fiscal_year

        year = create_fiscal_year(self.company, 2027)
        account = get_account(self.company, "6200")
        resp = self.client.post(
            "/api/budgets/lines/",
            {"fiscal_year": year.pk, "account": account.pk, "month": 1, "amount": "1000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        line_id = resp.data["id"]
        self.assertTrue(self.events("budget_line").filter(action="create").exists())

        resp = self.client.delete(f"/api/budgets/lines/{line_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertTrue(
            self.events("budget_line").filter(action="delete").exists(),
            "حذف سطر موازنة بلا حدث تدقيق",
        )


class PriceListAuditTests(_AuditBase):
    def test_create_and_delete_are_audited(self):
        resp = self.client.post(
            "/api/price_lists/price-lists/",
            {"name": "بيع 2027", "kind": PriceList.Kind.SALE},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        list_id = resp.data["id"]
        self.assertTrue(self.events("price_list").filter(action="create").exists())

        resp = self.client.delete(f"/api/price_lists/price-lists/{list_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertTrue(
            self.events("price_list").filter(action="delete").exists(),
            "حذف قائمة أسعار بلا حدث تدقيق",
        )


class AttachmentAuditTests(_AuditBase):
    def test_upload_and_delete_are_audited(self):
        from django.contrib.contenttypes.models import ContentType
        from django.core.files.uploadedfile import SimpleUploadedFile

        from partners.services import create_customer_with_opening
        from retail.models import SalesInvoice

        customer = create_customer_with_opening(company=self.company, name="عميل مرفقات", opening_balance=Decimal("0"))
        document = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="INV-ATT-1",
            invoice_date=date.today(),
            payment_method="CREDIT",
        )
        content_type = ContentType.objects.get_for_model(SalesInvoice)
        upload = SimpleUploadedFile("note.pdf", b"%PDF-1.4 test", content_type="application/pdf")
        resp = self.client.post(
            "/api/attachments/files/",
            {
                "model": f"{content_type.app_label}.{content_type.model}",
                "object_id": document.pk,
                "file": upload,
            },
            format="multipart",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        attachment_id = resp.data["id"]
        self.assertTrue(self.events("attachment").filter(action="create").exists())

        resp = self.client.delete(f"/api/attachments/files/{attachment_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertTrue(
            self.events("attachment").filter(action="delete").exists(),
            "حذف مرفق بلا حدث تدقيق",
        )


class PartnerAuditTests(_AuditBase):
    def test_editing_credit_limit_writes_an_event(self):
        from partners.services import create_customer_with_opening

        customer = create_customer_with_opening(company=self.company, name="عميل ائتمان", opening_balance=Decimal("0"))
        resp = self.client.patch(
            f"/api/partners/customers/{customer.pk}/",
            {"credit_limit": "5000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        event = self.events("customer").filter(action="update").first()
        self.assertIsNotNone(event, "تعديل حد الائتمان بلا حدث تدقيق")
        changed = {change["key"] for change in event.details.get("changes", [])}
        self.assertIn("credit_limit", changed)


class IntegrationAuditTests(_AuditBase):
    def test_creating_and_revoking_a_device_token_is_audited(self):
        resp = self.client.post(
            "/api/integrations/device-tokens/",
            {"label": "جهاز المدخل"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        token_id = resp.data["id"]
        self.assertTrue(
            self.events("device_token").filter(action="create").exists(),
            "إنشاء توكن جهاز بلا حدث تدقيق",
        )
        resp = self.client.delete(f"/api/integrations/device-tokens/{token_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertTrue(
            self.events("device_token").filter(action="deactivate").exists(),
            "إلغاء توكن جهاز بلا حدث تدقيق",
        )


class ProcurementAuditTests(_AuditBase):
    def test_updating_a_requisition_writes_an_event(self):
        from procurement.models import PurchaseRequisition

        document = PurchaseRequisition.objects.create(
            company=self.company,
            branch=self.branch,
            requisition_date=date.today(),
            requester=self.user,
            notes="أول",
        )
        resp = self.client.patch(
            f"/api/procurement/requisitions/{document.pk}/",
            {"notes": "ثاني"},
            format="json",
        )
        self.assertIn(resp.status_code, (200, 400), resp.content)
        self.assertIsNotNone(
            self.events("purchase_requisition").filter(action="update").first(),
            "تعديل طلب شراء بلا حدث تدقيق",
        )
