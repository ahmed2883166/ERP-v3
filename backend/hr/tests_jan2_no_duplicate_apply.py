"""تطبيق بند بقائمة فيها الموظف نفسه مرتين: إسناد واحد لا اثنان.

الشاشة قد ترسل نفس الموظف مكرَّرًا (اختيار مكرر أو لصق قائمة). التطبيق
يُنشئ إسنادًا واحدًا للموظف، فيُحتسب البند مرة واحدة في المرتب — ولو أُنشئ
إسنادان لاحتسب مرتين.
"""

from django.test import TestCase

from hr.models import ComponentApplication, EmployeeComponent

from .tests_dec25_component_apply import ComponentApplyTests


class NoDuplicateApplyTests(TestCase):
    """يستعير إعداد تطبيق البند نفسه بلا إعادة تشغيل تستاته."""

    setUp = ComponentApplyTests.setUp
    _apply = ComponentApplyTests._apply
    _preview = ComponentApplyTests._preview

    def test_duplicate_employee_in_list_creates_one_assignment(self):
        application = self._apply(
            mode=ComponentApplication.Mode.ONCE,
            scope=ComponentApplication.Scope.LIST,
            listed=[self.first, self.first, self.first],
        )
        assignments = EmployeeComponent.objects.filter(employee=self.first, component=self.component)
        self.assertEqual(assignments.count(), 1)
        self.assertEqual(application.applied_count, 1)

    def test_duplicate_employee_in_preview_is_counted_once(self):
        preview = self._preview(
            scope=ComponentApplication.Scope.LIST,
            listed=[self.first, self.first],
        )
        self.assertEqual([row["employee"] for row in preview["rows"]], [self.first.pk])
