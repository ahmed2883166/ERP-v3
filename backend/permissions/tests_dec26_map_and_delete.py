"""صلاحيات: إجراء تسوية الباقة المنتهية مسجَّل في permission_map.

`medical.PatientPackageViewSet.settle_expired` كان غائبًا عن الخريطة، والغياب
يعني رفضًا لكل من ليس مشرفًا عامًا (الخريطة deny-by-default) — فالميزة كانت
مقفولة عمليًا. الصلاحية المطلوبة: ("medical", "post") لأن التسوية ترحّل
قيدًا (اعتراف إيراد أو رد نقدي).
"""

from django.test import TestCase

from medical.views import PatientPackageViewSet


class MedicalSettleExpiredPermissionTests(TestCase):
    def test_settle_expired_requires_medical_post(self):
        self.assertEqual(PatientPackageViewSet.permission_map.get("settle_expired"), ("medical", "post"))
