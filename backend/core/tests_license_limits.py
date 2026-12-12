"""حدود الترخيص في الباك إند: الأنشطة وعدد الفروع والمستخدمين.

الاختبارات تحاكي ترخيصًا بحدود معيّنة عبر `licensing.limits.current_limits`
(الاختبارات نفسها معفاة من بوابة الترخيص)، وتتحقق أن الرفض يحدث في الـAPI
نفسه برسالة عربية 403، لا في الواجهة.
"""

from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from core.tests_branch_scoping import make_company
from licensing.limits import Limits, assert_activity_allowed
from modules.models import CompanyModule
from modules.services import activate_activity

LIMITS = "licensing.limits.current_limits"
STRONG_PASSWORD = "Zx-93kq!Lm2pQ"


def _licensed(**kwargs):
    return mock.patch(LIMITS, return_value=Limits(restricted=True, **kwargs))


class ActivityLimitTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_activity_outside_license_is_refused_by_the_api(self):
        with _licensed(activities=frozenset({"retail"})):
            resp = self.client.post(
                "/api/modules/activate-activity/",
                {"company": self.company.pk, "activity": "contracting"},
                format="json",
            )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("الترخيص", str(resp.data["detail"]))
        self.assertFalse(
            CompanyModule.objects.filter(company=self.company, module__activity__code="contracting").exists()
        )

    def test_activity_inside_license_is_activated(self):
        with _licensed(activities=frozenset({"retail", "contracting"})):
            resp = self.client.post(
                "/api/modules/activate-activity/",
                {"company": self.company.pk, "activity": "contracting"},
                format="json",
            )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_single_module_of_unlicensed_activity_is_refused(self):
        with _licensed(activities=frozenset({"retail"})):
            resp = self.client.post(
                "/api/modules/activate/",
                {"company": self.company.pk, "code": "contracting"},
                format="json",
            )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_core_module_is_never_blocked_by_activities(self):
        with _licensed(activities=frozenset({"retail"})):
            assert_activity_allowed("retail")

    def test_activity_list_shows_only_licensed_activities(self):
        with _licensed(activities=frozenset({"retail"})):
            resp = APIClient().get("/api/modules/activities/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual({a["code"] for a in resp.data}, {"retail"})

    def test_legacy_license_without_activities_allows_all(self):
        with _licensed(activities=None):
            resp = APIClient().get("/api/modules/activities/")
        self.assertGreater(len(resp.data), 1)

    def test_no_license_restrictions_by_default_in_tests(self):
        assert_activity_allowed("contracting")


class BranchLimitTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _create(self, name):
        # company حقل للقراءة فقط: يُشتق من الطلب، وإرساله صراحةً يُرفض 400.
        return self.client.post("/api/core/branches/", {"name": name}, format="json")

    def test_branch_over_limit_is_refused_and_main_counts(self):
        with _licensed(max_branches=2):
            self.assertEqual(self._create("فرع ثانٍ").status_code, 201)
            resp = self._create("فرع ثالث")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("الفروع", str(resp.data["detail"]))
        self.assertEqual(Branch.objects.filter(company=self.company).count(), 2)

    def test_zero_means_unlimited(self):
        with _licensed(max_branches=0):
            for index in range(3):
                self.assertEqual(self._create(f"فرع {index}").status_code, 201)

    def test_already_over_limit_keeps_existing_branches(self):
        Branch.objects.create(company=self.company, name="ب2")
        Branch.objects.create(company=self.company, name="ب3")
        with _licensed(max_branches=2):
            resp = self._create("ب4")
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(Branch.objects.filter(company=self.company).count(), 3)


class UserLimitTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _create(self, username):
        return self.client.post(
            "/api/core/users/",
            {"username": username, "password": STRONG_PASSWORD, "branch": self.branch.pk},
            format="json",
        )

    def test_user_over_limit_is_refused(self):
        # المدير الحالي = 1، الحد 2 → يُسمح بواحد فقط.
        with _licensed(max_users=2):
            self.assertEqual(self._create("u2").status_code, 201)
            resp = self._create("u3")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("للمستخدمين", str(resp.data["detail"]))
        self.assertFalse(User.objects.filter(username="u3").exists())

    def test_superuser_is_not_counted(self):
        User.objects.create_superuser(username="owner", password=STRONG_PASSWORD)
        with _licensed(max_users=2):
            self.assertEqual(self._create("u2").status_code, 201)

    def test_inactive_user_is_not_counted_but_reactivation_is_checked(self):
        old = User.objects.create_user(
            username="old", password=STRONG_PASSWORD, company=self.company, branch=self.branch, is_active=False
        )
        with _licensed(max_users=1):
            resp = self.client.patch(f"/api/core/users/{old.pk}/", {"is_active": True}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        old.refresh_from_db()
        self.assertFalse(old.is_active)

    def test_zero_means_unlimited(self):
        with _licensed(max_users=0):
            self.assertEqual(self._create("u2").status_code, 201)


class WriteLockTests(TestCase):
    """نشاط كان مفعّلًا ثم خرج من الترخيص: القراءة والتصدير تبقى والكتابة تُقفل."""

    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        activate_activity(self.company, "contracting")  # قبل أي قيد ترخيص
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.url = f"/api/contracting/projects/?company={self.company.pk}"

    def test_write_to_unlicensed_activity_is_refused_with_arabic_403(self):
        with _licensed(activities=frozenset({"retail"})):
            resp = self.client.post(
                "/api/contracting/projects/",
                {"company": self.company.pk, "name": "مشروع", "branch": self.branch.pk},
                format="json",
            )
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("الترخيص", str(resp.data["detail"]))
        self.assertIn("موقوفان", str(resp.data["detail"]))

    def test_read_and_export_of_unlicensed_activity_stay_open(self):
        with _licensed(activities=frozenset({"retail"})):
            self.assertEqual(self.client.get(self.url).status_code, 200)
            self.assertEqual(self.client.options(self.url).status_code, 200)

    def test_superuser_is_locked_too(self):
        owner = User.objects.create_superuser(username="owner", password=STRONG_PASSWORD)
        client = APIClient()
        client.force_authenticate(user=owner)
        with _licensed(activities=frozenset({"retail"})):
            resp = client.post(
                "/api/contracting/projects/",
                {"company": self.company.pk, "name": "مشروع"},
                format="json",
            )
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_licensed_activity_and_core_writes_still_work(self):
        with _licensed(activities=frozenset({"retail"})):
            resp = self.client.post(
                "/api/core/branches/", {"company": self.company.pk, "name": "فرع جديد"}, format="json"
            )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_license_with_the_activity_allows_the_write_path_past_the_guard(self):
        with _licensed(activities=frozenset({"retail", "contracting"})):
            resp = self.client.post(
                "/api/contracting/projects/",
                {"company": self.company.pk, "name": "مشروع", "branch": self.branch.pk},
                format="json",
            )
        self.assertNotEqual(resp.status_code, 403, resp.content)

    def test_no_restriction_means_no_lock(self):
        with mock.patch(LIMITS, return_value=Limits()):
            resp = self.client.post(
                "/api/contracting/projects/",
                {"company": self.company.pk, "name": "مشروع", "branch": self.branch.pk},
                format="json",
            )
        self.assertNotEqual(resp.status_code, 403, resp.content)
