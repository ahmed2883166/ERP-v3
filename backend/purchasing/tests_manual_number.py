"""رقم فاتورة الشراء اليدوي: ظاهر في المسودة، يُفحص تكراره، والعدّاد يكمل بعده.

قرار المالك (١٨/١٢/٢٠٢٦): خانة رقم الفاتورة ظاهرة من أول لحظة ويكتبها بنفسه.
فارغة = الرقم التلقائي عند الترحيل كما كان. مكتوبة = تُثبَّت عند الترحيل بعد
فحص تكرارها في الشركة لنفس نوع المستند، والعدّاد يُقدَّم عليها فلا يصطدم بها.
الكتابة اليدوية ليست صلاحية جديدة: هي لمن يملك ترحيل فواتير الشراء.
"""

from decimal import Decimal

from core.models import User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from purchasing.models import PurchaseInvoice

from .tests_audit_trail import AuditTrailBase


class ManualPurchaseNumberBase(AuditTrailBase):
    def _create(self, number=None, client=None):
        body = {
            "branch": self.branch.pk,
            "supplier": self.supplier.pk,
            "invoice_date": self.today_str,
            "lines": [{"product": self.product.pk, "quantity": "2", "unit_cost": "50", "tax_rate": "0"}],
        }
        if number is not None:
            body["number"] = number
        return (client or self.client).post("/api/purchasing/invoices/", body, format="json")

    def _post(self, invoice_id, expect=200):
        resp = self.client.post(f"/api/purchasing/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, expect, resp.content)
        return resp

    def _post_new(self, number=None):
        created = self._create(number=number)
        self.assertEqual(created.status_code, 201, created.content)
        return self._post(created.data["id"])


class ManualPurchaseNumberTests(ManualPurchaseNumberBase):
    def test_typed_number_shows_on_the_draft_and_survives_posting(self):
        created = self._create(number="PI-00042")
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(created.data["number"], "PI-00042")
        self.assertEqual(self._post(created.data["id"]).data["number"], "PI-00042")
        self.assertEqual(PurchaseInvoice.objects.get(pk=created.data["id"]).number, "PI-00042")

    def test_empty_number_takes_the_next_automatic_number(self):
        created = self._create()
        self.assertEqual(created.data["number"], f"مسودة #{created.data['id']}")
        self.assertEqual(self._post(created.data["id"]).data["number"], "PI-00001")

    def test_duplicate_typed_number_is_refused_at_creation(self):
        self._post_new(number="PI-00042")
        resp = self._create(number="PI-00042")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مستخدم بالفعل", str(resp.data["number"]))

    def test_duplicate_typed_number_is_refused_at_posting_and_counter_survives(self):
        """الحكم النهائي عند الترحيل: رقم صار مأخوذًا بعد الحفظ يُرفض برسالة عربية."""
        from core.numbering import claim_manual_number

        self._post_new(number="PI-00042")
        draft = self._create()
        invoice = PurchaseInvoice.objects.get(pk=draft.data["id"])
        invoice.number = "PI-00042"  # ما رآه الطلب المتزامن قبل أن يثبت الأول
        with self.assertRaisesMessage(ValueError, "مستخدم بالفعل"):
            claim_manual_number(invoice, "purchase_invoice_counter", "PI", label="فاتورة الشراء")
        self.assertEqual(self._post_new().data["number"], "PI-00043")

    def test_counter_continues_after_a_high_typed_number(self):
        self._post_new(number="PI-00500")
        self.assertEqual(self._post_new().data["number"], "PI-00501")
        self.assertEqual(self._post_new().data["number"], "PI-00502")

    def test_typed_number_needs_the_posting_permission(self):
        from rest_framework.test import APIClient

        role = Role.objects.create(company=self.company, code="buyer_only", name_ar="منشئ فواتير شراء")
        for permission in Permission.objects.filter(module__code="purchasing", action__in=["view", "create", "edit"]):
            RolePermission.objects.create(role=role, permission=permission)
        user = User.objects.create_user(
            username="buyer_only",
            password="pass1234",
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, role, self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=user)
        refused = self._create(number="PI-00042", client=client)
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("صلاحية ترحيل", str(refused.data["number"]))
        self.assertEqual(self._create(client=client).status_code, 201)

    def test_posted_number_cannot_be_changed(self):
        created = self._create(number="PI-00042")
        self._post(created.data["id"])
        resp = self.client.patch(
            f"/api/purchasing/invoices/{created.data['id']}/",
            {"number": "PI-00099"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PurchaseInvoice.objects.get(pk=created.data["id"]).number, "PI-00042")

    def test_pre_numbered_legacy_invoice_still_posts(self):
        """مستند قديم/مستورد برقم بصيغة أخرى («PI-TEST») يظل قابلًا للترحيل."""
        from purchasing.models import PurchaseInvoiceLine

        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            number="PI-TEST",
            invoice_date=self.today,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("50"),
            tax_rate="0",
        )
        self.assertEqual(self._post(invoice.pk).data["number"], "PI-TEST")
        self.assertEqual(PurchaseInvoice.objects.get(pk=invoice.pk).status, PurchaseInvoice.Status.POSTED)

    def test_clean_refuses_a_bad_number_outside_the_serializer(self):
        """لوحة الإدارة/الاستيراد: أي كاتب يتجاوز المسلسل يمرّ على clean()."""
        from django.core.exceptions import ValidationError

        invoice = PurchaseInvoice(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            invoice_date=self.today,
            number="PI 500",
        )
        with self.assertRaisesMessage(ValidationError, "بصيغة PI-"):
            invoice.full_clean()
        invoice.number = "PI-00500"
        invoice.full_clean()  # الصيغة الصحيحة تمرّ
