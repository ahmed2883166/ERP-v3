"""بيانات فحص هجرة الحقل القديم: شركة فيها الحالات الأربع الممكنة.

يُشغَّل مرة واحدة على قاعدة فحص فارغة قبل الهجرة، ثم تُقارن الصلاحيات.

الحراسة: يرفض أي قاعدة فيها شركة أو قيد محاسبي إلا بـ`--force` صريح (نفس حراسة
`seed_demo`)، لأن الأمر ينشئ شركة ومستخدمين — ومنهم مدير عام. وكلمة سر
المستخدمين تُولَّد عشوائية وتُعرض مرة واحدة؛ لا توجد كلمة سر مكتوبة في الكود.
"""

from django.core.management.base import BaseCommand, CommandError
from django.utils.crypto import get_random_string

from accounting.models import JournalEntry
from core.models import Branch, Company, Currency, User
from permissions.services import assign_role, seed_default_roles

COMPANY_NAME = "شركة فحص الهجرة"


class Command(BaseCommand):
    help = "ينشئ شركة فحص بمستخدمين: حقل قديم فقط، حقل + إسناد، بلا دور، مدير عام."

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="تجاوز الحراسة — على قاعدة فحص مخصّصة فقط، ويفسد أي بيانات حقيقية.",
        )

    def _guard(self):
        """يرفض الزرع على أي قاعدة فيها بيانات، إلا بـ--force صريح — نفس حراسة seed_demo."""
        if Company.objects.exists():
            return (
                "القاعدة فيها شركة بالفعل. بيانات فحص الهجرة تُزرع على قاعدة فارغة فقط، "
                "ولن يلمس الأمر بياناتك. للفحص: أنشئ قاعدة جديدة ثم شغّل الأمر عليها."
            )
        if JournalEntry.objects.exists():
            return "القاعدة فيها قيود محاسبية بالفعل. بيانات فحص الهجرة لا تُزرع على قاعدة فيها بيانات."
        return ""

    def handle(self, *args, **options):
        reason = self._guard()
        if reason and not options["force"]:
            raise CommandError(reason)
        if reason:
            self.stdout.write(self.style.WARNING("تحذير: تجاوزت الحراسة بـ--force على قاعدة فيها بيانات."))

        # كلمة سر واحدة لكل مستخدمي الفحص، تُعرض مرة واحدة — لا قيمة ثابتة في الكود.
        password = get_random_string(20)
        currency, _ = Currency.objects.get_or_create(code="EGP", defaults={"name_ar": "جنيه مصري"})
        company = Company.objects.create(name=COMPANY_NAME, currency=currency)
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
                password=password,
                role=legacy_role,
                company=company,
                branch=user_branch,
            )
            if with_assignment:
                assign_role(user, roles["admin"], company, user_branch)

        User.objects.create_superuser(
            username="root",
            password=password,
            role=User.Role.ADMIN,
            company=company,
            branch=branch,
        )
        self.stdout.write(f"شركة الفحص جاهزة: {company.pk} — {User.objects.filter(company=company).count()} مستخدمًا")
        self.stdout.write(self.style.WARNING(f"كلمة سر مستخدمي الفحص ومنهم root (تُعرض مرة واحدة): {password}"))
