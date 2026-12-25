"""زرع مستخدم عادي (غير مشرف) في شركة التثبيت — قاعدة throwaway في CI فقط.

الغرض: إثبات مسار «مستخدم عادي»: يدخل بجلسة حقيقية، ويرجع بصلاحياته المحدودة،
ولوحة الإدارة ترفضه. المستخدم بيتزرع في الشركة اللي أنشأها المثبّت (مش شركة
جديدة) عشان يبقى تابعًا لنفس التركيب اللي بيفحصه الوركفلو.

بيتشغّل من الـworkflow بـ: python manage.py shell -c "exec(compile(open(...)))"
— مش stdin: على ويندوز Django بيدخل REPL والاستثناء ما بيكسرش كود الخروج.
"""

import os

from django.contrib.auth import get_user_model

from core.models import Company

USERNAME = os.environ.get("CI_WORKER_USER", "ci_worker")
PASSWORD = os.environ.get("CI_WORKER_PASSWORD", "")
if not PASSWORD:
    raise SystemExit("CI_WORKER_PASSWORD مطلوب")

User = get_user_model()
company = Company.objects.first()
if company is None:
    raise SystemExit("لا توجد شركة على الجهاز — شغّل هذا بعد التثبيت")
branch = company.branches.filter(is_main=True).first()

user, created = User.objects.get_or_create(username=USERNAME)
user.company = company
user.branch = branch
user.role = User.Role.VIEWER
user.is_staff = False
user.is_superuser = False
user.is_active = True
user.set_password(PASSWORD)
user.save()
print("CHECK:WORKER-OK", USERNAME, "created" if created else "updated", "company=", company.name)
