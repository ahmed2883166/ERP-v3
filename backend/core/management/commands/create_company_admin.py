"""إنشاء شركة ومديرها الأول من سطر الأوامر — نفس خطوات مسار الإعداد في الويب.

المثبّت الصامت كان ينشئ `createsuperuser`، أي حسابًا عامًا بلا شركة (role=viewer،
company_id=NULL) ولا يدخل بكلمة السر أصلًا: المشرف العام بلا جهاز يرجع تحدي
تسجيل MFA بدل رمز جلسة. هذا الأمر ينشئ بدلًا منه **مدير شركة**
(`is_superuser=False`) بنفس الخدمات التي يستخدمها مسار `/api/setup/`:

    create_company_with_setup → seed_default_chart → activate_core_modules
    → activate_activity لكل نشاط → seed_default_roles → assign_role(admin)
    → seed_company_hr_defaults → سجل التدقيق (فرع، مستخدم، إسناد دور)

فالحدود تُفرض على الحساب من أول لحظة، والدخول بكلمة السر يعطي رمز جلسة فعليًا.

كلمة السر تُقرأ من المدخل القياسي أو من ملف، لا من سطر الأوامر، وتُفحص بنفس
قواعد الويب (Django validators مع كائن المستخدم، فيُرفض ما يشبه اسم المستخدم).

فحص «توجد شركة؟» و«الاسم مستخدم؟» يقع قبل المعاملة وبلا قفل: هذا أمر تشغيل
لمرة واحدة على جهاز فاضي بمثبّت واحد، ومسار الويب وحده هو ما يحتاج قفلًا
استشاريًا لأن طلبين متوازيين ممكنان هناك. القيد النهائي يبقى في قاعدة البيانات
(اسم مستخدم فريد)، فأي تسابق ينتهي بخطأ لا بحسابين.
"""

import sys
from pathlib import Path

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from audit.services import log_action
from core import entitlements
from core.password_policy import password_refusal
from core.services import create_company_with_setup


class Command(BaseCommand):
    help = "ينشئ شركة ومديرها (is_superuser=False) بنفس خدمات مسار الإعداد."

    def add_arguments(self, parser):
        parser.add_argument("--company-name", required=True)
        parser.add_argument("--currency-code", default="EGP")
        parser.add_argument("--country", default="EG")
        parser.add_argument("--activities", default="", help="أنشطة مفصولة بفاصلة، مثل retail,restaurant")
        parser.add_argument("--admin-username", required=True)
        parser.add_argument("--admin-email", default="")
        parser.add_argument("--admin-first-name", default="")
        parser.add_argument("--admin-password-file", default="", help="ملف فيه كلمة السر في أول سطر")
        parser.add_argument("--no-self-approval-block", action="store_true", help="اسمح باعتماد المنشئ لمستنده")
        parser.add_argument("--license-key-file", default="", help="ملف فيه المفتاح الموقّع (نص JSON أو base64)")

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
        return password

    def _check_password(self, password: str, *, username: str, email: str, first_name: str) -> None:
        """نفس قواعد الويب: الفحص بكائن المستخدم، فيُرفض ما يشبه اسمه أو بريده."""
        from django.contrib.auth import get_user_model

        # سياسة كلمة السر المشتركة أولًا: نفس الرفض الذي تردّه الواجهة، فلا
        # يُنشأ حساب بكلمة سر تقبلها الخلفية ويرفضها العميل عند أول دخول.
        refusal = password_refusal(password)
        if refusal:
            raise CommandError(f"كلمة سر المدير مرفوضة: {refusal}")
        candidate = get_user_model()(username=username, email=email, first_name=first_name)
        try:
            validate_password(password, user=candidate)
        except ValidationError as exc:
            raise CommandError("كلمة سر المدير مرفوضة: " + " ".join(exc.messages)) from exc

    def _license_text(self, path: str) -> str:
        """نص المفتاح الموقّع كما وصل من المثبّت (ملف)، أو نص فارغ."""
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
        if not username:
            raise CommandError("اسم مستخدم المدير مطلوب.")
        if User.objects.filter(username=username).exists():
            raise CommandError(f"اسم المستخدم موجود بالفعل: {username}")

        from core.models import Company

        if Company.objects.exists():
            raise CommandError("توجد شركة على هذا الجهاز بالفعل — لا تُنشأ شركة ثانية من هنا.")

        activities = [part.strip() for part in (options["activities"] or "").split(",") if part.strip()]
        password = self._password(options["admin_password_file"])
        self._check_password(
            password,
            username=username,
            email=options["admin_email"],
            first_name=options["admin_first_name"],
        )

        # الترخيص: يُتحقق منه ويُجهَّز في ملف مؤقت قبل أي كتابة، ويُعتمد في
        # الحدود داخل المعاملة، ولا يُثبَّت على القرص إلا بعد نجاح الإنشاء كله.
        # فإعداد فاشل لا يترك ترخيصًا على جهاز لم تكتمل تهيئته، ولا يمحو ترخيصًا
        # سليمًا كان موجودًا.
        license_text = self._license_text(options["license_key_file"])
        staged = None
        if license_text:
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
                assignment = assign_role(user, roles["admin"], company, branch)

                # سجل التدقيق: نفس الأحداث الثلاثة التي يسجلها مسار الإعداد في الويب،
                # فلا تُنشأ شركة ومدير بلا أثر في سجل التدقيق.
                if branch is not None:
                    log_action(
                        user=user,
                        company=company,
                        action="create",
                        resource_type="branch",
                        object_id=branch.pk,
                        branch=getattr(branch, "branch", None),
                        label=branch.name,
                        details={"event": "setup_main_branch", "company_id": company.pk},
                    )
                log_action(
                    user=user,
                    company=company,
                    action="create",
                    resource_type="user",
                    object_id=user.pk,
                    branch=getattr(user, "branch", None),
                    label=user.username,
                    details={
                        "event": "setup_admin_created",
                        "company_id": company.pk,
                        "branch_id": branch.pk if branch else None,
                        "activities": activities,
                    },
                )
                log_action(
                    user=user,
                    company=company,
                    action="create",
                    resource_type="user_role",
                    object_id=assignment.pk,
                    branch=getattr(assignment, "branch", None),
                    label=f"{user.username} — {roles['admin'].name_ar}",
                    details={
                        "snapshot": {
                            "user_id": user.pk,
                            "username": user.username,
                            "role_id": roles["admin"].pk,
                            "role_code": roles["admin"].code,
                            "company_id": company.pk,
                            "branch_id": branch.pk if branch else None,
                        }
                    },
                )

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
