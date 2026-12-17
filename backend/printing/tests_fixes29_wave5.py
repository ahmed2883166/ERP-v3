"""fixes29 wave5 — set-all بقيم غير نصية يرد 400 بدل 500."""

from django.test import TestCase
from rest_framework.test import APIClient

from purchasing.tests import make_company

URL = "/api/printing/print-templates/set-all/"


class SetAllValidationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_unhashable_template_value_is_400(self):
        resp = self.client.post(URL, {"settings": {"invoice": {"nested": 1}}}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_unknown_template_still_400(self):
        resp = self.client.post(URL, {"settings": {"invoice": "no_such_template"}}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
