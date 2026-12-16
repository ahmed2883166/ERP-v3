"""سجل حياة مستندات HR: تدقيق الإنشاء/التعديل/الحذف، وقفل حذف المكافآت.

واجهات HR كانت تكتب المستند مباشرة عبر الـserializer بلا حدث تدقيق، فكان
تعديل مكافأة أو حذفها يمر بلا أثر. هنا نثبت:

- الإنشاء والتعديل والحذف تُسجَّل بلقطة/قديم-جديد والفاعل.
- دورة مكافآت معتمدة أو مُدرجة أو ملغاة لا تُحذف، برسالة عربية مفهومة.
- الحذف المسموح (مسودة) يترك حدث `delete` في سجل التدقيق.
- إجراء `history` يردّ أحداث المستند نفسه بالترتيب الزمني.
"""

from decimal import Decimal

from audit.models import AuditLog
from hr.models import BonusRun, PayrollComponent
from hr.tests import HrTestBase


def events(company, resource_type, object_id=None):
    qs = AuditLog.objects.filter(company=company, resource_type=resource_type)
    if object_id is not None:
        qs = qs.filter(object_id=object_id)
    return list(qs.order_by("pk"))


def actions_of(company, resource_type, object_id):
    return [event.action for event in events(company, resource_type, object_id)]


class BonusRunCrudAuditTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee()
        # عنصر استحقاق: عنصر دورة المكافآت لا يكون استقطاعًا.
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS_RUN_E2E",
            name_ar="مكافأة دورة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("0"),
        )

    def _create_run(self, **extra):
        body = {
            "title": "دورة مكافآت",
            "component": self.component.pk,
            "scope": "list",
            "employees": [self.employee.pk],
            "calculation": "fixed",
            "value": "100",
        }
        body.update(extra)
        resp = self.client.post("/api/hr/bonus-runs/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_create_is_logged_with_snapshot(self):
        run_id = self._create_run()

        rows = [event for event in events(self.company, "bonus_run", run_id) if event.action == "create"]

        self.assertEqual(len(rows), 1, [event.details for event in events(self.company, "bonus_run", run_id)])
        self.assertEqual(rows[0].user, self.user)
        self.assertEqual(rows[0].details["snapshot"]["title"], "دورة مكافآت")
        self.assertEqual(rows[0].details["snapshot"]["status"], BonusRun.Status.DRAFT)

    def test_update_is_logged_old_and_new(self):
        run_id = self._create_run()

        resp = self.client.patch(f"/api/hr/bonus-runs/{run_id}/", {"title": "دورة معدلة"}, format="json")

        self.assertEqual(resp.status_code, 200, resp.content)
        updates = [event for event in events(self.company, "bonus_run", run_id) if event.action == "update"]
        self.assertEqual(len(updates), 1)
        changes = {change["field"]: change for change in updates[0].details["changes"]}
        self.assertEqual(changes["title"]["old"], "دورة مكافآت")
        self.assertEqual(changes["title"]["new"], "دورة معدلة")

    def test_approved_run_cannot_be_deleted(self):
        run_id = self._create_run()
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.user)

        resp = self.client.delete(f"/api/hr/bonus-runs/{run_id}/")

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لا تُحذف دورة مكافآت", str(resp.data))
        self.assertTrue(BonusRun.objects.filter(pk=run_id).exists())
        self.assertNotIn("delete", actions_of(self.company, "bonus_run", run_id))

    def test_draft_delete_is_allowed_and_logged(self):
        run_id = self._create_run()

        resp = self.client.delete(f"/api/hr/bonus-runs/{run_id}/")

        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(BonusRun.objects.filter(pk=run_id).exists())
        deletes = [event for event in events(self.company, "bonus_run", run_id) if event.action == "delete"]
        self.assertEqual(len(deletes), 1)
        self.assertEqual(deletes[0].details["snapshot"]["title"], "دورة مكافآت")

    def test_history_endpoint_returns_the_run_events_newest_first(self):
        run_id = self._create_run()
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/hr/bonus-runs/{run_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.user)

        resp = self.client.get(f"/api/hr/bonus-runs/{run_id}/history/")

        self.assertEqual(resp.status_code, 200, resp.content)
        actions = [row["action"] for row in resp.data]
        # ترتيب chatter: الأحدث أولًا — آخر حركة على المستند في الأعلى.
        self.assertEqual(actions[0], "approve")
        self.assertIn("create", actions)


class EmployeeBonusCrudAuditTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee()

    def _create_bonus(self):
        resp = self.client.post(
            "/api/hr/employee-bonuses/",
            {
                "employee": self.employee.pk,
                "amount": "500",
                "bonus_date": "2027-01-15",
                "reason": "مكافأة أداء",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_create_update_delete_are_logged(self):
        bonus_id = self._create_bonus()

        created = [event for event in events(self.company, "employee_bonus", bonus_id) if event.action == "create"]
        self.assertEqual(len(created), 1, [event.details for event in events(self.company, "employee_bonus", bonus_id)])
        self.assertEqual(created[0].details["snapshot"]["reason"], "مكافأة أداء")
        self.assertEqual(created[0].branch, self.branch)

        resp = self.client.patch(f"/api/hr/employee-bonuses/{bonus_id}/", {"amount": "750"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        updates = [event for event in events(self.company, "employee_bonus", bonus_id) if event.action == "update"]
        self.assertEqual(len(updates), 1)
        changes = {change["field"]: change for change in updates[0].details["changes"]}
        self.assertEqual(changes["amount"]["old"], "500.00")
        self.assertEqual(changes["amount"]["new"], "750.00")

        resp = self.client.delete(f"/api/hr/employee-bonuses/{bonus_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        deletes = [event for event in events(self.company, "employee_bonus", bonus_id) if event.action == "delete"]
        self.assertEqual(len(deletes), 1)
        self.assertEqual(Decimal(deletes[0].details["snapshot"]["amount"]), Decimal("750.00"))
