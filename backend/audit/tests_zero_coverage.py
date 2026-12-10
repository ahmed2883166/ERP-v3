"""تغطية الموديولات التي كانت خارج الحارس + مسار مواقع التخزين من الواجهة.

الموديولات التسعة (accruals, budgets, cash_commitments, cheques, currency,
custody, petty_cash, price_lists, procurement) كانت تسجّل دوالها فعلًا، لكن
الحارس لم يكن يفحصها — فأي دالة جديدة فيها كانت ستمرّ بلا حدث. الاختبار
الأول يثبّت أنها الآن داخل الفحص.
"""


from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from modules.tests import make_company
from warehouses.models import StorageLocation, Warehouse


def events(company, resource_type, object_id=None):
    qs = AuditLog.objects.filter(company=company, resource_type=resource_type)
    if object_id is not None:
        qs = qs.filter(object_id=object_id)
    return list(qs.order_by("pk"))


class ZeroCoverageModulesAreGuardedTests(TestCase):
    def test_previously_unguarded_modules_are_in_the_guard(self):
        from audit.tests_coverage import AUDITED_MODULES

        expected = {
            "accruals.services",
            "budgets.services",
            "cash_commitments.services",
            "cheques.services",
            "currency.services",
            "custody.services",
            "petty_cash.services",
            "price_lists.services",
            "procurement.services",
        }
        self.assertEqual(sorted(expected - set(AUDITED_MODULES)), [])


class StorageLocationViewAuditTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, name="مخزن رئيسي", code="WH1"
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, code="A1", name="رف"):
        resp = self.client.post(
            "/api/warehouses/locations/",
            {"warehouse": self.warehouse.pk, "code": code, "name": name, "kind": "SHELF"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_create_update_and_delete_from_the_api_are_logged(self):
        location_id = self._create()
        created = events(self.company, "storage_location", location_id)
        self.assertEqual([e.action for e in created], ["create"], [e.details for e in created])
        self.assertEqual(created[0].user, self.user)
        self.assertEqual(created[0].details["warehouse"], self.warehouse.pk)
        self.assertEqual(created[0].details["code"], "A1")

        resp = self.client.patch(
            f"/api/warehouses/locations/{location_id}/", {"name": "رف معدّل"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = events(self.company, "storage_location", location_id)
        self.assertEqual([e.action for e in rows], ["create", "update"], [e.details for e in rows])
        self.assertEqual(rows[-1].details["changes"]["name"], {"old": "رف", "new": "رف معدّل"})

        resp = self.client.delete(f"/api/warehouses/locations/{location_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(StorageLocation.objects.filter(pk=location_id).exists())
        rows = events(self.company, "storage_location", location_id)
        self.assertEqual([e.action for e in rows], ["create", "update", "delete"])
        self.assertEqual(rows[-1].details["code"], "A1")

    def test_unchanged_update_writes_no_event(self):
        location_id = self._create()
        before = len(events(self.company, "storage_location", location_id))
        resp = self.client.patch(
            f"/api/warehouses/locations/{location_id}/", {"name": "رف"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(events(self.company, "storage_location", location_id)), before)
