"""ASGI config for ERP-v3 project."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")

application = get_asgi_application()

# بوابة الترخيص: ترفع خطأً واضحًا فيمنع الخدمة من العمل بنسخة غير مرخّصة.
from licensing.guard import assert_licensed  # noqa: E402

assert_licensed()
