"""اختبارات استقبال البصمات من أي جهاز — توكن لكل شركة، وعزل تام بين الشركات."""

from __future__ import annotations

import datetime
import json
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from hr.models import AttendanceRecord, Employee

from .models import DeviceToken, RawPunch
from .services import hash_device_token, issue_device_token, parse_iclock_attlog
from .tests import make_company

INGEST_URL = "/api/integrations/device/punches/"
ICLOCK_URL = "/api/integrations/iclock/cdata/"


def make_second_company():
    """شركة ثانية بلا مستخدمين — make_company تكرر اسم المستخدم admin."""
    from accounting.services import seed_default_chart
    from core.services import create_company_with_setup
    from modules.services import activate_activity, activate_core_modules

    company = create_company_with_setup(name="شركة أخرى", country="EG", currency_code="EGP", tax_number="999888777")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    return company, company.branches.filter(is_main=True).first()


def make_employee(company, branch, *, code="E1", device_code="FP-7", name="موظف"):
    return Employee.objects.create(
        company=company,
        code=code,
        device_code=device_code,
        full_name_ar=name,
        branch=branch,
        hire_date=datetime.date(2026, 1, 1),
        basic_salary=Decimal("5000"),
        currency=company.currency,
    )


class DeviceIngestBase(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, _approver = make_company()
        self.employee = make_employee(self.company, self.branch)
        self.device, self.raw_token = issue_device_token(self.company, label="جهاز الاستقبال", branch=self.branch)
        # عميل مجهول تمامًا: المسار العام لا يعتمد على جلسة مستخدم.
        self.anon = APIClient()
        self.admin = APIClient()
        self.admin.force_authenticate(user=self.user)

    def ingest(self, payload, token=None, content_type="application/json"):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token or self.raw_token}"}
        if content_type == "application/json":
            return self.anon.post(INGEST_URL, payload, format="json", **headers)
        return self.anon.post(INGEST_URL, data=payload, content_type=content_type, **headers)


class DeviceTokenTests(DeviceIngestBase):
    def test_token_is_stored_hashed_only(self):
        self.assertNotEqual(self.device.token_hash, self.raw_token)
        self.assertEqual(self.device.token_hash, hash_device_token(self.raw_token))
        self.assertNotIn(self.raw_token, str(DeviceToken.objects.values()))

    def test_create_token_from_screen_returns_it_once(self):
        resp = self.admin.post("/api/integrations/device-tokens/", {"label": "جهاز الفرع الثاني"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(resp.data["token"])
        self.assertTrue(resp.data["prefix"])
        listing = self.admin.get("/api/integrations/device-tokens/")
        self.assertNotIn(resp.data["token"], str(listing.data))

    def test_revoke_deactivates_without_deleting(self):
        resp = self.admin.delete(f"/api/integrations/device-tokens/{self.device.pk}/")
        self.assertEqual(resp.status_code, 204)
        self.device.refresh_from_db()
        self.assertFalse(self.device.active)
        self.assertEqual(self.ingest({"rows": [{"code": "FP-7", "time": "2026-12-12T09:00:00"}]}).status_code, 401)


class DeviceIngestTests(DeviceIngestBase):
    def test_json_array_creates_matched_punch_and_attendance(self):
        resp = self.ingest(
            [
                {"code": "FP-7", "time": "2026-12-12T09:05:00", "type": "in"},
                {"code": "FP-7", "time": "2026-12-12T17:10:00", "type": "out"},
            ]
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["created"], 2)
        self.assertEqual(RawPunch.objects.filter(company=self.company).count(), 2)
        punch = RawPunch.objects.filter(company=self.company).first()
        self.assertEqual(punch.employee, self.employee)
        self.assertEqual(punch.source, RawPunch.Source.DEVICE)
        self.assertTrue(AttendanceRecord.objects.filter(employee=self.employee).exists())
        self.device.refresh_from_db()
        self.assertIsNotNone(self.device.last_used_at)

    def test_single_object_and_wrapper_shapes_are_accepted(self):
        single = self.ingest({"code": "FP-7", "time": "2026-12-11T09:00:00"})
        wrapped = self.ingest({"punches": [{"employee_code": "FP-7", "timestamp": "2026-12-10T09:00:00"}]})
        self.assertEqual(single.status_code, 201, single.content)
        self.assertEqual(wrapped.status_code, 201, wrapped.content)
        self.assertEqual(RawPunch.objects.filter(company=self.company).count(), 2)

    def test_csv_body_is_accepted(self):
        csv_body = "device_code,punched_at,punch_type\nFP-7,2026-12-09T08:55:00,in\n"
        resp = self.ingest(csv_body, content_type="text/csv")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["created"], 1)
        self.assertEqual(RawPunch.objects.filter(company=self.company).first().device_code, "FP-7")

    def test_missing_token_is_rejected(self):
        resp = self.anon.post(INGEST_URL, [{"code": "FP-7", "time": "2026-12-12T09:00:00"}], format="json")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(RawPunch.objects.count(), 0)

    def test_empty_payload_is_rejected(self):
        self.assertEqual(self.ingest([]).status_code, 400)

    def test_unknown_code_is_saved_unmatched_not_dropped(self):
        resp = self.ingest([{"code": "UNKNOWN-9", "time": "2026-12-12T09:00:00"}])
        self.assertEqual(resp.status_code, 201, resp.content)
        punch = RawPunch.objects.get(device_code="UNKNOWN-9")
        self.assertIsNone(punch.employee)
        self.assertEqual(punch.branch, self.branch)
        self.assertIn("UNKNOWN-9", resp.data["unmatched_codes"])

    def test_duplicate_punch_is_counted_not_duplicated(self):
        payload = [{"code": "FP-7", "time": "2026-12-12T09:00:00"}]
        self.ingest(payload)
        again = self.ingest(payload)
        self.assertEqual(again.data["duplicates"], 1)
        self.assertEqual(RawPunch.objects.filter(company=self.company).count(), 1)


class DeviceIsolationTests(DeviceIngestBase):
    def test_token_of_one_company_never_writes_to_another(self):
        other_company, other_branch = make_second_company()
        other_employee = make_employee(other_company, other_branch, code="E9", device_code="FP-7", name="موظف آخر")

        resp = self.ingest([{"code": "FP-7", "time": "2026-12-12T09:00:00"}])
        self.assertEqual(resp.status_code, 201, resp.content)

        punch = RawPunch.objects.get(company=self.company)
        self.assertEqual(punch.employee, self.employee)
        self.assertFalse(RawPunch.objects.filter(company=other_company).exists())
        self.assertEqual(other_employee.raw_punches.count(), 0)

    def test_token_list_is_scoped_to_company(self):
        other_company, _b = make_second_company()
        issue_device_token(other_company, label="جهاز شركة أخرى")
        resp = self.admin.get("/api/integrations/device-tokens/")
        self.assertEqual(resp.status_code, 200, resp.content)
        labels = (
            [row["label"] for row in resp.data["results"] if "label" in row]
            if "results" in resp.data
            else [row["label"] for row in resp.data]
        )
        self.assertIn("جهاز الاستقبال", labels)
        self.assertNotIn("جهاز شركة أخرى", labels)


class RawPunchMatchTests(DeviceIngestBase):
    def setUp(self):
        super().setUp()
        self.ingest([{"code": "NEW-1", "time": "2026-12-12T09:30:00"}])
        self.punch = RawPunch.objects.get(device_code="NEW-1")

    def test_unmatched_rows_are_listed_with_details(self):
        resp = self.admin.get("/api/integrations/punches/unmatched-rows/")
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = [row["device_code"] for row in resp.data["rows"]]
        self.assertIn("NEW-1", codes)

    def test_match_links_employee_and_creates_attendance(self):
        resp = self.admin.post(
            f"/api/integrations/punches/{self.punch.pk}/match/", {"employee": self.employee.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.punch.refresh_from_db()
        self.assertEqual(self.punch.employee, self.employee)
        self.assertEqual(self.punch.branch, self.employee.branch)
        self.assertIsNotNone(resp.data["attendance_record"])
        self.assertTrue(
            AttendanceRecord.objects.filter(employee=self.employee, work_date=datetime.date(2026, 12, 12)).exists()
        )

    def test_match_refuses_employee_of_another_company(self):
        other_company, other_branch = make_second_company()
        foreign = make_employee(other_company, other_branch, code="X1", device_code="X-1")
        resp = self.admin.post(
            f"/api/integrations/punches/{self.punch.pk}/match/", {"employee": foreign.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.punch.refresh_from_db()
        self.assertIsNone(self.punch.employee)

    def test_match_twice_is_refused(self):
        self.admin.post(
            f"/api/integrations/punches/{self.punch.pk}/match/", {"employee": self.employee.pk}, format="json"
        )
        again = self.admin.post(
            f"/api/integrations/punches/{self.punch.pk}/match/", {"employee": self.employee.pk}, format="json"
        )
        self.assertEqual(again.status_code, 400)


class IclockTests(DeviceIngestBase):
    def test_handshake_returns_options(self):
        resp = self.anon.get(f"{ICLOCK_URL}?SN=ABC123&token={self.raw_token}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"GET OPTION FROM", resp.content)
        self.assertIn(b"Realtime=1", resp.content)

    def test_handshake_with_bad_token_is_refused(self):
        resp = self.anon.get(f"{ICLOCK_URL}?SN=ABC123&token=wrong")
        self.assertEqual(resp.status_code, 401)

    def test_attlog_creates_punches(self):
        body = "FP-7\t2026-12-12 09:00:00\t0\t1\t0\nFP-7\t2026-12-12 17:00:00\t1\t1\t0\n"
        resp = self.anon.post(f"{ICLOCK_URL}?SN=ABC123&token={self.raw_token}", data=body, content_type="text/plain")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"OK: 2", resp.content)
        punches = RawPunch.objects.filter(company=self.company).order_by("punched_at")
        self.assertEqual([p.punch_type for p in punches], ["in", "out"])
        self.assertEqual(punches.first().employee, self.employee)

    def test_empty_post_is_a_harmless_ok(self):
        resp = self.anon.post(f"{ICLOCK_URL}?SN=ABC123&token={self.raw_token}", data="", content_type="text/plain")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b"OK")
        self.assertEqual(RawPunch.objects.count(), 0)

    def test_bound_serial_rejects_other_device(self):
        DeviceToken.objects.filter(pk=self.device.pk).update(serial_number="ABC123")
        good = self.anon.get(f"{ICLOCK_URL}?SN=ABC123&token={self.raw_token}")
        bad = self.anon.get(f"{ICLOCK_URL}?SN=ZZZ999&token={self.raw_token}")
        self.assertEqual(good.status_code, 200)
        self.assertEqual(bad.status_code, 401)

    def test_attlog_parser_keeps_unknown_status_unknown(self):
        rows = parse_iclock_attlog("12\t2026-12-12 09:00:00\t7\t1\t0\n")
        self.assertEqual(rows[0]["punch_type"], "unknown")
        self.assertEqual(rows[0]["device_code"], "12")

    def test_attlog_parser_ignores_short_lines(self):
        self.assertEqual(parse_iclock_attlog("garbage\n\n"), [])


class DeviceTokenServiceTests(DeviceIngestBase):
    def test_token_requires_company_and_label(self):
        resp = self.admin.post("/api/integrations/device-tokens/", {}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_resolve_ignores_inactive_token(self):
        from .services import resolve_device_token

        DeviceToken.objects.filter(pk=self.device.pk).update(active=False)
        self.assertIsNone(resolve_device_token(self.raw_token))

    def test_payload_is_json_serialisable_summary(self):
        resp = self.ingest([{"code": "FP-7", "time": "2026-12-12T09:00:00"}])
        json.dumps(resp.data)  # لا كائنات غير قابلة للتسلسل في الرد
        self.assertNotIn("_parsed", resp.data)
