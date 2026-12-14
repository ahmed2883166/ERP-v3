"""بيانات فحص هجرة الحقل القديم: شركة فيها الحالات الأربع الممكنة.

يُشغَّل مرة واحدة على قاعدة فحص فارغة قبل الهجرة، ثم تُقارن الصلاحيات.
"""

from django.core.management.base import BaseCommand

from core.models import Branch, Company, Currency, User
from permissions.services import assign_role, seed_default_roles


class Command(BaseCommand):
    help = "ينشئ شركة فحص بمستخدمين: حقل قديم فقط، حقل + إسناد، بلا دور، مدير عام."

    def handle(self, *args, **options):
        currency, _ = Currency.objects.get_or_create(code="EGP", defaults={"name_ar": "جنيه مصري"})
        company = Company.objects.create(name="شركة فحص الهجرة", currency=currency)
        branch = Branch.objects.create(company=company, name="الرئيسي", is_main=True)
        branch2 = Branch.objects.create(company=company, name="فرع ثانٍ")
        roles = seed_default_roles(company)

        cases = [
            ("legacy_admin", User.Role.ADMIN, branch, False),
            ("legacy_accountant", User.Role.ACCOUNTANT, branch, False),
            ("legacy_viewer", User.Role.VIEWER, branch2, False),
            ("legacy_sales_no_branch", User.Role.SALES, None, False),
            ("assigned_admin", User.Role.ADMIN, branch, True),
            ("no_role", "", branch, False),
        ]
        for username, legacy_role, user_branch, with_assignment in cases:
            user = User.objects.create_user(
                username=username,
                password="<redacted>",
                role=legacy_role,
                company=company,
                branch=user_branch,
            )
            if with_assignment:
                assign_role(user, roles["admin"], company, user_branch)

        User.objects.create_superuser(
            username="root",
            password="<redacted>",
            role=User.Role.ADMIN,
            company=company,
            branch=branch,
        )
        self.stdout.write(f"شركة الفحص جاهزة: {company.pk} — {User.objects.filter(company=company).count()} مستخدمًا")
