"""رقم فاتورة البيع اليدوي: ظاهر في المسودة، يُفحص تكراره، والعدّاد يكمل بعده.

قرار المالك (١٨/١٢/٢٠٢٦): خانة رقم الفاتورة ظاهرة من أول لحظة ويكتبها بنفسه.
فارغة = الرقم التلقائي عند الترحيل كما كان. مكتوبة = تُثبَّت عند الترحيل بعد
فحص تكرارها في الشركة لنفس نوع المستند، والعدّاد يُقدَّم عليها فلا يصطدم بها.
الكتابة اليدوية ليست صلاحية جديدة: هي لمن يملك ترحيل فواتير البيع.
"""

from django.core.exceptions import ValidationError

from core.models import User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from retail.models import SalesInvoice

from .tests_bundle_b import BundleBBase


class ManualInvoiceNumberBase(BundleBBase):
    def _create(self, number=None, invoice_date=None, quantity="1", client=None):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": invoice_date or self.today,
            "lines": [{"product": self.product.pk, "quantity": quantity, "price": "100"}],
        }
        if number is not None:
            body["number"] = number
        return (client or self.client).post("/api/retail/invoices/", body, format="json")

    def _post(self, invoice_id, expect=200):
        self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, expect, resp.content)
        return resp

    def _post_new(self, number=None, invoice_date=None):
        created = self._create(number=number, invoice_date=invoice_date)
        self.assertEqual(created.status_code, 201, created.content)
        return self._post(created.data["id"])


class ManualNumberShownTests(ManualInvoiceNumberBase):
    def test_typed_number_shows_on_the_draft_before_posting(self):
        resp = self._create(number="INV-00042")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["number"], "INV-00042")
        self.assertEqual(SalesInvoice.objects.get(pk=resp.data["id"]).number, "INV-00042")

    def test_empty_number_still_shows_the_draft_placeholder(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["number"], f"مسودة #{resp.data['id']}")

    def test_blank_number_means_automatic_numbering(self):
        resp = self._create(number="   ")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(SalesInvoice.objects.get(pk=resp.data["id"]).number, "")
        posted = self._post(resp.data["id"])
        self.assertEqual(posted.data["number"], "INV-00001")


class ManualNumberAtPostingTests(ManualInvoiceNumberBase):
    def test_typed_number_is_kept_when_posted(self):
        created = self._create(number="INV-00042")
        posted = self._post(created.data["id"])
        self.assertEqual(posted.data["number"], "INV-00042")
        self.assertEqual(SalesInvoice.objects.get(pk=created.data["id"]).number, "INV-00042")

    def test_duplicate_typed_number_is_refused_at_creation(self):
        self._post_new(number="INV-00042")
        resp = self._create(number="INV-00042")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مستخدم بالفعل", str(resp.data["number"]))

    def test_lowercase_prefix_is_refused_as_wrong_format(self):
        """البادئة بحروف صغيرة تُرفض بصيغة لا بتكرار: صيغة واحدة معتمدة للرقم."""
        self._post_new(number="INV-00042")
        resp = self._create(number="inv-00042")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("بصيغة INV-", str(resp.data["number"]))

    def test_duplicate_typed_number_is_refused_at_posting_and_counter_survives(self):
        """الحكم النهائي عند الترحيل: رقم صار مأخوذًا بعد الحفظ يُرفض برسالة عربية.

        قيد التفرّد في قاعدة البيانات يمنع مسودتين بنفس الرقم، لكن ترحيلين
        متزامنين قد يمرّان على فحص الشاشة معًا قبل أن يثبت أحدهما. الفحص هنا
        (بعد قفل العدّاد) يرى رقم الأول فيرفض الثاني بلا أن يستهلك العدّاد.
        """
        from core.numbering import claim_manual_number

        self._post_new(number="INV-00042")
        draft = self._create()
        invoice = SalesInvoice.objects.get(pk=draft.data["id"])
        invoice.number = "INV-00042"  # ما رآه الطلب المتزامن قبل أن يثبت الأول
        with self.assertRaisesMessage(ValueError, "مستخدم بالفعل"):
            claim_manual_number(invoice, "invoice_counter", "INV", label="فاتورة البيع")
        # العدّاد لم يتقدّم بالرفض: التالي يبقى INV-00043 لا أكثر.
        self.assertEqual(self._post_new().data["number"], "INV-00043")

    def test_counter_continues_after_a_high_typed_number(self):
        self._post_new(number="INV-00500")
        self.assertEqual(self._post_new().data["number"], "INV-00501")
        self.assertEqual(self._post_new().data["number"], "INV-00502")

    def test_typed_number_below_the_counter_does_not_rewind_it(self):
        self.assertEqual(self._post_new().data["number"], "INV-00001")
        self.assertEqual(self._post_new(number="INV-00002").data["number"], "INV-00002")
        self.assertEqual(self._post_new().data["number"], "INV-00003")

    def test_number_outside_the_numbering_format_is_refused(self):
        """صيغة واحدة للرقم: «INV-500» و«INV-00500» نصان مختلفان ورقم واحد للقارئ."""
        for value in ("2026/0007", "INV-500", "INV 500", "INV-000500", "INV-", "00042"):
            with self.subTest(value=value):
                resp = self._create(number=value)
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn("بصيغة INV-", str(resp.data["number"]))
        self.assertEqual(SalesInvoice.objects.count(), 0)

    def test_number_above_the_sequence_cap_is_refused(self):
        """سقف عدّاد التسلسل int32: رقم أكبر منه كان يفشل بخطأ 500 عند الترحيل."""
        resp = self._create(number="INV-9999999999")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أكبر من سقف الترقيم", str(resp.data["number"]))
        # والحد نفسه مقبول ويمرّ، والعدّاد يتوقف عنده برسالة لا بخطأ قاعدة بيانات.
        self.assertEqual(self._post_new(number="INV-2147483647").data["number"], "INV-2147483647")
        created = self._create()
        self.assertEqual(created.status_code, 201, created.content)
        capped = self._post(created.data["id"], expect=400)
        self.assertIn("وصل سقفه", str(capped.data["detail"]))

    def test_typed_number_on_a_draft_does_not_block_an_older_invoice(self):
        """مسودة برقم يدوي بتاريخ لاحق ليست «آخر مستند مرحّل» فلا تمنع ترحيل أقدم."""
        self.assertEqual(self._post_new().data["number"], "INV-00001")
        draft = self._create(number="INV-00900", invoice_date="2027-01-05")
        self.assertEqual(draft.status_code, 201, draft.content)
        posted = self._post_new(invoice_date=self.today)
        self.assertEqual(posted.data["number"], "INV-00002")
        # والمسودة ما زالت كما هي، ورقمها لم يُلمس.
        self.assertEqual(SalesInvoice.objects.get(pk=draft.data["id"]).number, "INV-00900")

    def test_automatic_number_skips_a_number_a_draft_already_holds(self):
        """العدّاد لا يمنح رقمًا تحمله مسودة قائمة: لا يصطدم بها ولا يسرقها."""
        draft = self._create(number="INV-00001")
        self.assertEqual(draft.status_code, 201, draft.content)
        posted = self._post_new()
        self.assertEqual(posted.data["number"], "INV-00002")
        self.assertEqual(self._post(draft.data["id"]).data["number"], "INV-00001")


class ManualNumberPermissionTests(ManualInvoiceNumberBase):
    def _creator_only_user(self):
        role = Role.objects.create(company=self.company, code="sales_creator", name_ar="منشئ فواتير بيع")
        permissions = Permission.objects.filter(module__code="retail", action__in=["view", "create", "edit"])
        for permission in permissions:
            RolePermission.objects.create(role=role, permission=permission)
        user = User.objects.create_user(
            username="sales_creator",
            password="pass1234",
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, role, self.company, self.branch)
        return user

    def test_typed_number_needs_the_posting_permission(self):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user=self._creator_only_user())
        refused = self._create(number="INV-00042", client=client)
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("صلاحية ترحيل", str(refused.data["number"]))
        allowed = self._create(client=client)
        self.assertEqual(allowed.status_code, 201, allowed.content)

    def test_posted_number_cannot_be_changed(self):
        created = self._create(number="INV-00042")
        self._post(created.data["id"])
        resp = self.client.patch(
            f"/api/retail/invoices/{created.data['id']}/",
            {"number": "INV-00099"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("number", resp.data)
        self.assertEqual(SalesInvoice.objects.get(pk=created.data["id"]).number, "INV-00042")

    def test_draft_number_can_be_corrected_before_posting(self):
        created = self._create(number="INV-00042")
        resp = self.client.patch(
            f"/api/retail/invoices/{created.data['id']}/",
            {"number": "INV-00043"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(SalesInvoice.objects.get(pk=created.data["id"]).number, "INV-00043")
        self.assertEqual(self._post(created.data["id"]).data["number"], "INV-00043")

    def test_another_company_can_use_the_same_number(self):
        """الفحص على مستوى الشركة: رقم في شركة أخرى لا يمنع الرقم نفسه هنا."""
        from core.models import Branch, Company
        from core.testing import unique_company_name

        other = Company.objects.create(name=unique_company_name(), currency=self.company.currency)
        other_branch = Branch.objects.create(company=other, name="فرع الشركة الأخرى")
        SalesInvoice.objects.create(
            company=other,
            branch=other_branch,
            invoice_date=self.today,
            number="INV-00042",
        )
        resp = self._create(number="INV-00042")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["number"], "INV-00042")

    def test_clean_refuses_a_bad_number_outside_the_serializer(self):
        """لوحة الإدارة/الاستيراد: أي كاتب يتجاوز المسلسل يمرّ على clean()."""
        invoice = SalesInvoice(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=self.today,
            number="INV 500",
        )
        with self.assertRaisesMessage(ValidationError, "بصيغة INV-"):
            invoice.full_clean()
        invoice.number = "INV-00500"
        invoice.full_clean()  # الصيغة الصحيحة تمرّ
