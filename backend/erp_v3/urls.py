"""URLs الرئيسية لمشروع ERP-v3.

مسارات الموديولات تُبنى تلقائيًا من سجل الموديولات (MODULE_APPS):
أي موديول جديد يضيف مساراته تحت /api/<code>/ دون أي تعديل هنا —
يكفي أن يحمل ملف `urls.py`.
"""

from importlib.util import find_spec

from django.contrib import admin
from django.urls import include, path

from modules.registry import MODULE_APPS

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/", include("core.auth_urls")),
    path("api/setup/", include("core.setup_urls")),
    # حالة الترخيص: يبقى متاحًا حتى عند الحجب لتُقرأ الحالة من المتصفح.
    path("api/licensing/", include("licensing.urls")),
]

# مسار API لكل موديول — اكتشاف تلقائي من السجل.
for _app in MODULE_APPS:
    if find_spec(f"{_app}.urls") is not None:
        urlpatterns.append(path(f"api/{_app}/", include(f"{_app}.urls")))
