"""شجرة دليل الحسابات: إضافة حساب فرعي من الشاشة، ومنع دوران الشجرة.

الشاشة كانت جدولًا مسطّحًا وكل الحسابات بلا أب؛ الاختبارات هنا تحمي
الاثنين اللذين يقوم عليهما العرض الشجري: الأب يُختار ويُحفظ صحيحًا،
والشجرة لا تدور. ولا يمسّ أي منها الحسابات القائمة ولا القيود المرحّلة.
"""

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.tests import make_company


class ChartTreeAPITests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.asset = ChartOfAccount.objects.get(company=self.company, code="1100")

    def create_child(self, code, name, parent_id, kind="asset"):
        return self.client.post(
            f"/api/accounting/accounts/?company={self.company.pk}",
            {"company": self.company.pk, "code": code, "name_ar": name, "kind": kind, "parent": parent_id},
            format="json",
        )

    def test_create_subaccount_under_parent(self):
        res = self.create_child("1101", "عملاء التجزئة", self.asset.pk)
        self.assertEqual(res.status_code, 201, res.content[:300])
        body = res.json()
        self.assertEqual(body["parent"], self.asset.pk)
        child = ChartOfAccount.objects.get(pk=body["id"])
        self.assertEqual(child.parent_id, self.asset.pk)
        # القائمة المسطّحة تحمل الأب، فالواجهة تبني الشجرة منها.
        listed = {
            row["id"]: row for row in self.client.get(f"/api/accounting/accounts/?company={self.company.pk}").json()
        }
        self.assertEqual(listed[child.pk]["parent"], self.asset.pk)

    def test_account_cannot_be_its_own_parent(self):
        res = self.client.patch(f"/api/accounting/accounts/{self.asset.pk}/", {"parent": self.asset.pk}, format="json")
        self.assertEqual(res.status_code, 400, res.content[:300])
        self.assertIn("نفسه", str(res.json()))
        self.asset.refresh_from_db()
        self.assertIsNone(self.asset.parent_id)

    def test_descendant_cannot_become_parent_of_its_ancestor(self):
        child = self.create_child("1101", "عملاء التجزئة", self.asset.pk).json()
        grandchild = self.create_child("11011", "تجار التجزئة", child["id"]).json()
        res = self.client.patch(
            f"/api/accounting/accounts/{self.asset.pk}/", {"parent": grandchild["id"]}, format="json"
        )
        self.assertEqual(res.status_code, 400, res.content[:300])
        self.assertIn("دوران", str(res.json()))
        self.asset.refresh_from_db()
        self.assertIsNone(self.asset.parent_id)

    def test_model_save_rejects_cycle_even_outside_the_api(self):
        child = ChartOfAccount.objects.get(pk=self.create_child("1101", "عملاء التجزئة", self.asset.pk).json()["id"])
        grandchild = ChartOfAccount.objects.get(pk=self.create_child("11011", "تجار التجزئة", child.pk).json()["id"])
        grandchild.parent = grandchild
        with self.assertRaises(ValidationError):
            grandchild.save()
        self.asset.parent = grandchild
        with self.assertRaises(ValidationError):
            self.asset.save()

    def test_child_kind_must_match_parent(self):
        res = self.create_child("1101", "عملاء التجزئة", self.asset.pk, kind="liability")
        self.assertEqual(res.status_code, 400, res.content[:300])
        self.assertIn("kind", res.json())

    def test_duplicate_code_gets_arabic_message(self):
        res = self.create_child("1100", "حساب مكرر", self.asset.pk)
        self.assertEqual(res.status_code, 400, res.content[:300])
        self.assertIn("الكود مستخدم", str(res.json()))

    def test_parent_with_children_cannot_be_deleted(self):
        self.create_child("1101", "عملاء التجزئة", self.asset.pk)
        res = self.client.delete(f"/api/accounting/accounts/{self.asset.pk}/")
        self.assertEqual(res.status_code, 400, res.content[:300])
        self.assertTrue(ChartOfAccount.objects.filter(pk=self.asset.pk).exists())
