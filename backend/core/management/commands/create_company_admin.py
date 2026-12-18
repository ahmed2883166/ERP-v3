"""إنشاء شركة ومديرها الأول من سطر الأوامر — نفس خطوات مسار الإعداد في الويب.

المثبّت الصامت كان ينشئ `createsuperuser`، أي حسابًا عامًا يتخطى حدود الترخيص
(فروع/مستخدمين) وهو نفس الحساب الذي يستخدمه العميل. هذا الأمر ينشئ بدلًا منه
**مدير شركة** (`is_superuser=False`) بنفس الخدمات التي يستخدمها
`core/views.py::post` (مسار `/api/setup/`):

    create_company_with_setup → seed_default_chart → activate_core_modules
    → activate_activity لكل نشاط → seed_default_roles → assign_role(admin)
    → seed_company_hr_defaults

فالحدود تُفرض على الحساب من أول لحظة، ولا خطوة متصفح إلزامية.

الترخيص: في حزمة عميل الفحص مفعّل دائمًا، فالمفتاح الموقّع مطلوب قبل إنشاء
الشركة (`--license-file` أو `--license-key-file`). المفتاح يُثبَّت **بعد** نجاح
الإنشاء (مثل مسار الويب تمامًا)، فلا يُترك ترخيص على جهاز لم تكتمل تهيئته.

كلمة السر تُقرأ من المدخل القياسي أو من ملف، لا من سطر الأوامر.
"""

import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core import entitlements
from core.password_policy import password_refusal
from core.services import create_company_with_setup


class Command(BaseCommand):
    help = "ينشئ شركة ومديرها (is_superuser=False) بنفس خدمات مسار الإعداد، ويثبّت الترخيص."

    def add_arguments(self, parser):
        parser.add_argument("--company-name", required=True)
        parser.add_argument("--currency-code", default="EGP")
        parser.add_argument("--country", default="EG")
        parser.add_argument("--activities", default="", help="أنشطة مفصولة بفاصلة، مثل retail,restaurant")
        parser.add_argument("--admin-username", required=True)
        parser.add_argument("--admin-email", default="")
        parser.add_argument("--admin-first-name", default="")
        parser.add_argument("--admin-password-file", default="", help="ملف فيه كلمة السر في أول سطر")
        parser.add_argument("--license-key-file", default="", help="ملف فيه المفتاح الموقّع (نص JSON أو base64)")
        parser.add_argument("--no-self-approval-block", action="store_true", help="اسمح باعتماد المنشئ لمستنده")

    def _password(self, path: str) -> str:
        if path:
            try:
                text = Path(path).read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise CommandError(f"تعذّر قراءة ملف كلمة السر: {exc}") from exc
            password = text.splitlines()[0] if text.splitlines() else ""
        else:
            password = sys.stdin.readline()
        password = password.rstrip("\r\n")
        if not password:
            raise CommandError("لم تصل كلمة سر على المدخل.")
        refusal = password_refusal(password)
        if refusal:
            raise CommandError(f"كلمة سر المدير مرفوضة: {refusal}")
        return password

    def _license_text(self, path: str) -> str:
        if not path:
            return ""
        try:
            return Path(path).read_text(encoding="utf-8", errors="replace").strip()
        except OSError as exc:
            raise CommandError(f"تعذّر قراءة ملف الترخيص: {exc}") from exc

    def handle(self, *args, **options):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        username = options["admin_username"].strip()
        if User.objects.filter(username=username).exists():
            raise CommandError(f"اسم المستخدم موجود بالفعل: {username}")
        if User.objects.filter(company__isnull=False).exists():
            raise CommandError("توجد شركة على هذا الجهاز بالفعل — لا تُنشأ شركة ثانية من هنا.")

        activities = [part.strip() for part in (options["activities"] or "").split(",") if part.strip()]
        license_text = self._license_text(options["license_key_file"])
        password = self._password(options["admin_password_file"])

        staged = None
        if license_text:
            # التحقق أولًا: مفتاح تالف أو منتهٍ يُوقف الإنشاء قبل أي كتابة.
            staged = entitlements.stage_key(license_text)

        try:
            with transaction.atomic():
                company = create_company_with_setup(
                    name=options["company_name"].strip(),
                    currency_code=options["currency_code"],
                    country=options["country"],
                    activities=activities,
                    prevent_self_approval=not options["no_self_approval_block"],
                )

                from accounting.services import seed_default_chart

                seed_default_chart(company)

                from modules.services import activate_activity, activate_core_modules

                activate_core_modules(company)
                for activity in activities:
                    activate_activity(company, activity)

                branch = company.branches.filter(is_main=True).first()
                user = User.objects.create_user(
                    username=username,
                    password=password,
                    first_name=options["admin_first_name"],
                    email=options["admin_email"],
                    role=User.Role.ADMIN,
                    company=company,
                    branch=branch,
                    is_staff=True,
                    # مدير شركة، لا مشرف عام: الحدود تُفرض عليه من أول لحظة،
                    # والمصادقة الثنائية الإلزامية للمشرف العام لا توقف التثبيت.
                    is_superuser=False,
                )
                company.owner = user
                company.save(update_fields=["owner"])

                from permissions.services import assign_role, seed_default_roles

                roles = seed_default_roles(company)
                assign_role(user, roles["admin"], company, branch)

                from hr.services import seed_company_hr_defaults

                seed_company_hr_defaults(company)
        except Exception:
            if staged is not None:
                entitlements.discard_key(staged)
            raise

        if staged is not None:
            entitlements.commit_key(staged)

        self.stdout.write(f"أُنشئت الشركة: {company.name}")
        self.stdout.write(f"مدير الشركة: {username} (is_superuser=False)")
        self.stdout.write("الأنشطة: " + (", ".join(activities) if activities else "لا شيء"))
