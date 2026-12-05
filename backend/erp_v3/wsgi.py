"""WSGI config for ERP-v3 project."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")

application = get_wsgi_application()
