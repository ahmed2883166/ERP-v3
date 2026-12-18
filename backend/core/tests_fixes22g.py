"""بند 7: منع اعتماد المنشئ لمستنده إعداد شركة (افتراضيًا مفعّل)."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import User
from core.services import assert_not_self_approval
from hr.models import SalaryIncreaseDecision
from hr.services import approve_salary_increase
from retail.tests import make_company


class PreventSelfApprovalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.other = User.objects.create_user(
            username="approver2",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=cls.company,
            branch=cls.branch,
        )

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.other.refresh_from_db()

    def test_default_on_refuses_creator_allows_other(self):
        self.assertTrue(self.company.prevent_self_approval)
        with self.assertRaises(ValueError):
            assert_not_self_approval(self.company.pk, self.user.pk, self.user)
        assert_not_self_approval(self.company.pk, self.user.pk, self.other)
        assert_not_self_approval(self.company.pk, None, self.user)

    def test_off_allows_self_approval(self):
        self.company.prevent_self_approval = False
        self.company.save(update_fields=["prevent_self_approval"])
        assert_not_self_approval(self.company.pk, self.user.pk, self.user)

    def _decision(self):
        return SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="زيادة",
            increase_type="percent",
            value=Decimal("10"),
            scope="all",
            effective_year=2027,
            effective_month=2,
            created_by=self.user,
        )

    def test_hr_path_on_refuses_off_passes(self):
        decision = self._decision()
        with self.assertRaises(ValidationError):
            approve_salary_increase(decision.pk, actor=self.user)
        self.company.prevent_self_approval = False
        self.company.save(update_fields=["prevent_self_approval"])
        approved = approve_salary_increase(decision.pk, actor=self.user)
        self.assertEqual(approved.status, SalaryIncreaseDecision.Status.APPROVED)
        self.assertEqual(approved.created_by_id, self.user.pk)
