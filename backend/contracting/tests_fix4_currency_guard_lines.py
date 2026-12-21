"""مقاولات 15 (دفعة 4): حارس العملة على كل مسلسل مالي، لا الترويسات فقط.

المشروع/العقد/المستخلص كانوا يرفضون العملة الأجنبية صراحة، بينما
بنود المقايسة وبنود المستخلص وتكاليف الموارد وفقد المواد وبنود
التعديل كانت تُهمِل ``currency``/``exchange_rate`` وتسجّل المبلغ
بعملة الشركة كأنه هو.
"""

from types import SimpleNamespace

from django.test import TestCase
from rest_framework.test import APIClient

from contracting.serializers import MaterialIssueReturnCreateSerializer
from contracting.tests import make_company


class CurrencyGuardOnLineSerializersTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        own = str(self.company.currency.code)
        self.foreign = "USD" if own != "USD" else "EUR"

    def test_foreign_currency_rejected_on_line_endpoints(self):
        for path in (
            "/api/contracting/boq-items/",
            "/api/contracting/billing-lines/",
            "/api/contracting/project-resource-costs/",
            "/api/contracting/material-losses/",
            "/api/contracting/invoice-adjustments/",
        ):
            with self.subTest(path=path):
                resp = self.client.post(path, {"currency": self.foreign}, format="json")
                self.assertEqual(resp.status_code, 400, resp.content)
                self.assertIn("currency", resp.data)
                self.assertIn("عملة الشركة فقط", str(resp.data["currency"]))
        # مرتجع صرفية المواد لا يُنشأ كطلب مستقل أصلًا (405) — إنشاؤه من
        # الصرفية نفسها عبر partial-return، ومسلسل ذلك الطلب محروس أيضًا.
        resp = self.client.post("/api/contracting/material-issue-returns/", {"currency": self.foreign}, format="json")
        self.assertEqual(resp.status_code, 405, resp.content)
        request = SimpleNamespace(user=self.user, query_params={}, data={"currency": self.foreign})
        serializer = MaterialIssueReturnCreateSerializer(data={"currency": self.foreign}, context={"request": request})
        self.assertFalse(serializer.is_valid())
        self.assertIn("عملة الشركة فقط", str(serializer.errors["currency"]))

    def test_foreign_exchange_rate_rejected_on_boq_item(self):
        resp = self.client.post("/api/contracting/boq-items/", {"exchange_rate": "50"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("exchange_rate", resp.data)
