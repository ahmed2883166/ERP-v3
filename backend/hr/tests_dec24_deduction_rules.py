"""قواعد الاستقطاع: بند من نوع استقطاع فقط، عزل الشركات، قاعدة واحدة لكل بند،
والقاعدة النظامية لا تُحذف.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import DeductionRule, PayrollComponent
from hr.tests import HrTestBase


class DeductionRuleModelTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="DED-LATE",
            name_ar="خصم تأخير",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("0"),
        )

    def _rule(self, **kwargs):
        body = dict(company=self.company, component=self.component, name_ar="خصم تأخير", source="manual")
        body.update(kwargs)
        return DeductionRule(**body)

    def test_rejects_component_that_is_not_a_deduction(self):
        earning = PayrollComponent.objects.create(
            company=self.company,
            code="EARN-BASIC",
            name_ar="بدل",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("0"),
        )
        with self.assertRaises(ValidationError):
            self._rule(component=earning).full_clean()

    def test_rejects_component_of_another_company(self):
        other = create_company_with_setup(name=unique_company_name())
        foreign = PayrollComponent.objects.create(
            company=other,
            code="DED-X",
            name_ar="خصم شركة تانية",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("0"),
        )
        with self.assertRaises(ValidationError):
            self._rule(component=foreign).full_clean()

    def test_system_rule_must_be_auto(self):
        with self.assertRaises(ValidationError):
            self._rule(is_system=True, source="manual").full_clean()

    def test_one_rule_per_component_per_company(self):
        self._rule().save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._rule().save()

    def test_api_rejects_earning_component(self):
        earning = PayrollComponent.objects.create(
            company=self.company,
            code="EARN-ALLOW",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("0"),
        )
        resp = self.client.post(
            "/api/hr/deduction-rules/",
            {"component": earning.pk, "name_ar": "غلط", "source": "manual", "method": "fixed"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(DeductionRule.objects.filter(company=self.company).exists())

    def test_api_creates_rule_for_deduction_component(self):
        resp = self.client.post(
            "/api/hr/deduction-rules/",
            {"component": self.component.pk, "name_ar": "خصم تأخير", "source": "manual", "method": "hours_rate"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        rule = DeductionRule.objects.get(company=self.company)
        self.assertEqual(rule.component_id, self.component.pk)
        self.assertEqual(rule.method, DeductionRule.Method.HOURS_RATE)

    def test_system_rule_cannot_be_deleted_but_normal_rule_can(self):
        system_rule = self._rule(is_system=True, source="auto", name_ar="تأمينات الموظف")
        system_rule.save()
        resp = self.client.delete(f"/api/hr/deduction-rules/{system_rule.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(DeductionRule.objects.filter(pk=system_rule.pk).exists())

        system_rule.delete()
        normal = self._rule(name_ar="خصم إداري")
        normal.save()
        resp = self.client.delete(f"/api/hr/deduction-rules/{normal.pk}/")
        self.assertIn(resp.status_code, (204, 200), resp.content)
        self.assertFalse(DeductionRule.objects.filter(pk=normal.pk).exists())
