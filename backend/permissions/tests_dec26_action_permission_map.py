"""كل فعل مسجّل على راوتر لازم يكون له زوج صلاحية صريح.

`ModulePermission` (permissions/permissions.py:120-124): فعل غير موجود في
`permission_map` يجعل قائمة الأزواج فاضية، فالقرار `bool(user.is_superuser)`
— أي **403 لأي مستخدم غير المشرف العام**، برسالة عامة لا تسمّي السبب.

وُجدت في مراجعة 2026-12-26 أربعة أفعال بهذه الحالة، ثلاثة منها شغالة في
الكود ومنادية من الشاشات: `hr/payroll-cycles/<id>/dismiss-disciplinary/`
(شاشة المرتبات)، وعكس ارتداد الشيك، وعكس اعتراف مقدمة العميل. الحالات
الباقية (حذف الجرد، وتعديل تسوية خصم المنبع) قرار «405 أم صلاحية؟» ولم
تُحسم، فهي مستثناة صراحة هنا حتى يُحسم القرار.
"""

from types import SimpleNamespace

from django.test import TestCase
from django.urls import get_resolver
from rest_framework.viewsets import ViewSetMixin

from cheques.views import ChequeViewSet
from hr.views import PayrollCycleViewSet
from permissions.permissions import ModulePermission
from retail.views import CustomerAdvanceViewSet

# أفعال مفتوحة بلا زوج صلاحية بانتظار قرار منتج (405 صريح أو صلاحية).
PENDING_DECISION = {
    ("assets.views.AssetCountViewSet", "destroy"),
    ("tax.views.WhtSettlementViewSet", "update"),
    ("tax.views.WhtSettlementViewSet", "partial_update"),
}


def _routed_viewsets():
    """{class: {action: set(methods)}} من كل راوترات المشروع."""
    seen = {}

    def walk(patterns):
        for pattern in patterns:
            if hasattr(pattern, "url_patterns"):
                walk(pattern.url_patterns)
                continue
            callback = pattern.callback
            cls = getattr(callback, "cls", None) or (getattr(callback, "initkwargs", {}) or {}).get("view_class")
            if cls is None or not isinstance(cls, type) or not issubclass(cls, ViewSetMixin):
                continue
            actions = seen.setdefault(cls, {})
            for method, action in (getattr(callback, "actions", None) or {}).items():
                actions.setdefault(action, set()).add(method)

    walk(get_resolver().url_patterns)
    return seen


def _pair_for(cls, action, method):
    request = SimpleNamespace(method=method.upper())
    view = SimpleNamespace(
        action=action,
        permission_map=getattr(cls, "permission_map", None),
        actions={method: action},
    )
    return ModulePermission._required_pair(request, view)


class ActionPermissionMapTests(TestCase):
    def test_every_routed_action_has_a_permission_pair(self):
        missing = []
        for cls, actions in _routed_viewsets().items():
            if getattr(cls, "required_permission", None) is not None:
                continue
            http = getattr(cls, "http_method_names", None)
            name = f"{cls.__module__}.{cls.__name__}"
            for action, methods in actions.items():
                allowed = [m for m in methods if http is None or m in http]
                if not allowed or (name, action) in PENDING_DECISION:
                    continue
                if action not in (getattr(cls, "permission_map", None) or {}):
                    missing.append(f"{name}.{action}")

        self.assertEqual(missing, [], "أفعال بلا زوج صلاحية: " + ", ".join(missing))

    def test_payroll_dismiss_disciplinary_is_hr_post(self):
        self.assertEqual(_pair_for(PayrollCycleViewSet, "dismiss_disciplinary", "post"), ("hr", "post"))

    def test_cheque_reverse_bounce_is_cheques_reverse(self):
        self.assertEqual(_pair_for(ChequeViewSet, "reverse_bounce", "post"), ("cheques", "reverse"))

    def test_customer_advance_reverse_recognition_is_retail_reverse(self):
        pair = _pair_for(CustomerAdvanceViewSet, "reverse_recognition", "post")
        self.assertIn(("retail", "reverse"), pair)
        self.assertIn(("partners", "reverse"), pair)
