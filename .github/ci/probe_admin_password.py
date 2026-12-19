"""تشخيص: هل الهاش المخزَّن لحساب المدير يطابق كلمة السر المستخدمة في الدخول؟

يُشغَّل عبر manage.py shell داخل backend. يطبع سطرًا واحدًا يبدأ بـPROBE:
- PROBE:NO_USER — الحساب مش موجود
- PROBE:... check_password=True/False — هل الهاش يطابق
"""
import os
import sys

import django

sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402

User = get_user_model()
user = User.objects.filter(username="verify_owner").first()
if user is None:
    print("PROBE:NO_USER")
else:
    print(
        "PROBE:is_active=%s date_joined=%s last_login=%s check_password=%s"
        % (
            user.is_active,
            user.date_joined,
            user.last_login,
            user.check_password(os.environ["ERP_ADMIN_PASSWORD"]),
        )
    )

print(
    "PROBE-PW-HASH:"
    + __import__("hashlib").sha256(os.environ["ERP_ADMIN_PASSWORD"].encode()).hexdigest()[:16]
)
