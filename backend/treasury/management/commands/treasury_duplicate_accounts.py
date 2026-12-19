"""تقرير الحسابات المرتبطة بأكثر من خزينة (صف ٤٢ — بيانات قديمة).

قاعدة البرنامج: حساب دليل واحد لخزينة واحدة. الربط الثاني يُرفض عند
الإنشاء/التعديل، لكن بيانات أُنشئت قبل الحارس (أو خارج الواجهة) قد تحمل
حسابًا واحدًا لأكثر من خزينة. لا إصلاح صامت: هذا التقرير يسمّيها ليُصحَّح
يدويًا (حساب فرعي لكل خزينة، أو تحويل الرصيد بقيد).

    python manage.py treasury_duplicate_accounts
"""

from django.core.management.base import BaseCommand
from django.db.models import Count

from treasury.models import TreasuryAccount


class Command(BaseCommand):
    help = "يعرض حسابات الدليل المرتبطة بأكثر من خزينة (لا يعدّل شيئًا)."

    def handle(self, *args, **options):
        rows = (
            TreasuryAccount.objects.values("company_id", "account_id")
            .annotate(total=Count("id"))
            .filter(total__gt=1, account_id__isnull=False)
            .order_by("company_id", "account_id")
        )
        if not rows:
            self.stdout.write("لا توجد حسابات دليل مرتبطة بأكثر من خزينة.")
            return
        for row in rows:
            accounts = TreasuryAccount.objects.filter(
                company_id=row["company_id"], account_id=row["account_id"]
            ).select_related("account", "company", "branch")
            first = accounts.first()
            self.stdout.write(
                f"شركة {first.company.name} — حساب {first.account.code} ({first.account.name_ar}): {row['total']} خزائن"
            )
            for treasury in accounts:
                branch = treasury.branch.name if treasury.branch_id else "بلا فرع"
                self.stdout.write(f"  - #{treasury.pk} {treasury.name} ({branch}) — نشط: {treasury.is_active}")
        self.stdout.write(f"الإجمالي: {len(rows)} حسابًا مكرر الربط.")
