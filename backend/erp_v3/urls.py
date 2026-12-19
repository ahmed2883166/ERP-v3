"""URLs الرئيسية لمشروع ERP-v3.

مسارات الموديولات تُبنى تلقائيًا من سجل الموديولات (MODULE_APPS):
أي موديول جديد يضيف مساراته تحت /api/<code>/ دون أي تعديل هنا —
يكفي أن يحمل ملف `urls.py`.
"""

from importlib.util import find_spec

from django.contrib import admin
from django.urls import include, path, re_path

from core.health import health_view
from core.license_gate import status_view as license_status_view
from core.spa import SpaView
from modules.registry import MODULE_APPS

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/", include("core.auth_urls")),
    path("api/setup/", include("core.setup_urls")),
    # حالة الترخيص: قراءة فقط وبلا مصادقة، فالبانر يظهر قبل تسجيل الدخول.
    path("api/license/status/", license_status_view, name="license-status"),
    # فحص الصحة: 200 حين يخدم الخادم (ولو كان الترخيص قراءة فقط)، و503 لعطل —
    # والكود في الرد يسمّي السبب: license_check_unavailable أو
    # database_unavailable. يستخدمه healthcheck في ملفي compose والمراقبة.
    path("api/health/", health_view, name="health"),
    # notifications تطبيق مساند لا موديول، فاكتشاف MODULE_APPS أدناه لا
    # يصل إليه: بلا هذا السطر كان سجل البريد وإرسال رسالة الاختبار
    # (وشاشتهما في الواجهة) يردّان 404.
    path("api/notifications/", include("notifications.urls")),
]

# مسار API لكل موديول — اكتشاف تلقائي من السجل.
for _app in MODULE_APPS:
    if find_spec(f"{_app}.urls") is not None:
        urlpatterns.append(path(f"api/{_app}/", include(f"{_app}.urls")))

# الواجهة المبنية (حزمة العميل): آخر مسار، ويخدم index.html لأي مسار لا يبدأ
# بـ api/admin/static/media — مسارات الواجهة الداخلية (React Router) لا يعرفها
# الخادم. حين لا يكون FRONTEND_DIST مضبوطًا يردّ 404، وهو نفس سلوك ما قبل
# وجود هذا المسار (التطوير بـVite، والسحابة تخدم الواجهة من Caddy).
urlpatterns.append(
    re_path(
        r"^(?P<path>(?!api(?:/|$)|admin(?:/|$)|static(?:/|$)|media(?:/|$)).*)$",
        SpaView.as_view(),
        name="spa",
    )
)
