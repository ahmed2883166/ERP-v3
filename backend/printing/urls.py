from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import CompanyHeaderView, PrintDocumentView, PrintTemplateSettingViewSet

router = DefaultRouter()
router.register("print-templates", PrintTemplateSettingViewSet, basename="print-template-setting")

urlpatterns = [
    # ورقة مستند واحد: ترويسة + بنود + إجماليات + المبلغ بالحروف (+ رمز QR للفاتورة).
    path("documents/<str:doc_type>/<int:pk>/", PrintDocumentView.as_view(), name="print-document"),
    # ترويسة الشركة (شعار + بيانات تواصل) لأوراق التقارير.
    path("company-header/", CompanyHeaderView.as_view(), name="print-company-header"),
    path("", include(router.urls)),
]
