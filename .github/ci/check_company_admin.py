"""فحص حساب المدير الذي أنشأه المثبّت — قاعدة throwaway في CI فقط.

بيتأكد من الحقائق اللي التثبيت بيدّعيها، ويفشل لو أي واحدة مش صحيحة:
  * الحساب موجود.
  * مدير شركة لا مشرف عام (is_superuser=False) — المشرف العام بلا جهاز لا
    يدخل بكلمة السر، بل يرجع تحدي تسجيل MFA، فالفحص عليه بلا معنى.
  * مربوط بشركته، ومالكها، ودوره admin.
  * له كلمة سر قابلة للاستخدام (مش حساب بلا كلمة سر).

بيتشغّل من الـworkflow عبر stdin:  Get-Content -Raw <الملف> | python manage.py shell
(نفس نمط seed-backup-schedule.py: here-string جوه الـYAML بيقطع block scalar).

الخرج: سطر واحد CHECK:OK أو CHECK:FAIL مع الأسباب، وكود خروج 1 عند الفشل.
"""

from django.contrib.auth import get_user_model

from accounting.models import ChartOfAccount
from core.models import Company
from modules.models import CompanyModule

USERNAME = "verify_owner"

User = get_user_model()
problems = []

user = User.objects.filter(username=USERNAME).first()
company = Company.objects.first()

if user is None:
    problems.append("الحساب %s غير موجود في قاعدة البيانات" % USERNAME)
else:
    if user.is_superuser:
        problems.append("الحساب مشرف عام (is_superuser=True) — المطلوب مدير شركة")
    if not user.is_staff:
        problems.append("is_staff ليس True")
    if not user.is_active:
        problems.append("الحساب غير نشط")
    if getattr(user, "role", "") != User.Role.ADMIN:
        problems.append("الدور ليس admin: %r" % (getattr(user, "role", ""),))
    if not user.has_usable_password():
        problems.append("الحساب بلا كلمة سر قابلة للاستخدام")
    if company is None:
        problems.append("لا توجد شركة على الجهاز")
    else:
        if user.company_id != company.id:
            problems.append("الحساب غير مربوط بالشركة")
        if company.owner_id != user.id:
            problems.append("الحساب ليس مالك الشركة")

if company is not None:
    # التثبيت جاهز للعمل: دليل حسابات وموديولات مفعّلة، لا مجرد حساب موجود.
    if not ChartOfAccount.objects.filter(company=company).exists():
        problems.append("لا يوجد دليل حسابات للشركة (seed_default_chart)")
    if not CompanyModule.objects.filter(company=company, is_active=True).exists():
        problems.append("لا يوجد موديول مفعّل للشركة (activate_core_modules)")

if problems:
    print("CHECK:FAIL " + " | ".join(problems))
    raise SystemExit(1)

print("CHECK:OK مدير شركة مربوط بشركته، بكلمة سر قابلة للاستخدام، وشركة لها دليل حسابات وموديولات مفعّلة")
