"""بند 71: set-all ذرّي — الكل أو لا شيء، والفشل الجزئي يتراجع كله."""

from django.test import TestCase
from rest_framework.test import APIClient

from printing.models import PrintTemplateSetting
from printing.services import set_template
from printing.tests import make_company


class SetAllAtomicTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.url = f"/api/printing/print-templates/set-all/?company={cls.company.pk}"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_partial_failure_rolls_back_all(self):
        resp = self.client.post(
            self.url,
            {"settings": {"sales_invoice": "modern", "trial_balance": "fancy"}},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(PrintTemplateSetting.objects.filter(company=self.company).count(), 0)

    def test_partial_failure_keeps_previous_values(self):
        set_template(self.company, "sales_invoice", "compact")
        resp = self.client.post(
            self.url,
            {"settings": {"sales_invoice": "modern", "unknown_doc": "classic"}},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        row = PrintTemplateSetting.objects.get(company=self.company, doc_type="sales_invoice")
        self.assertEqual(row.template, "compact")
