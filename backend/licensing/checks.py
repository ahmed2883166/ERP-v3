"""فحص Django لحالة الترخيص — تحذير لا خطأ.

خطأ هنا كان سيُسقط `manage.py check` في CI وبناء الصور (لا ترخيص في بيئة
البناء)، والفرض الفعلي في wsgi/asgi والوسيط.
"""

from __future__ import annotations

from django.core.checks import Warning, register

from .guard import status


@register()
def licensing_check(app_configs, **kwargs):
    current = status()
    if current["ok"] and not current.get("warning"):
        return []
    message = current["message"] if not current["ok"] else current["warning"]
    return [
        Warning(
            message,
            hint="ولّد ترخيصًا: python manage.py license_fingerprint --json ثم أرسله للمرخِّص، "
            "وثبّت الملف الناتج بـ python manage.py license_install --file license.lic",
            id="licensing.W001",
        )
    ]
