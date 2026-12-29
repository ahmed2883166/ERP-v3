"""ترحيل لمرة واحدة: طرفا 1900 للتحويلات بين الفروع المرحّلة قبل الإصلاح.

قبل إضافة حساب «جاري بين الفروع» كان قيد التحويل بين فرعين يُرحّل على
1200 وحده (مدين فرع الوجهة / دائن فرع المصدر)، فيفقد الفرع المرسل أصلًا
بلا مقابل وتظهر ميزانيته غير متوازنة. الأمر يُنشئ لكل قيد تحويل قديم
قيدًا مصحّحًا صغيرًا (مدين 1900 على فرع المصدر / دائن 1900 على فرع
الوجهة) بنفس المبالغ — قيد موازٍ على مستوى الشركة (1900 صفر) ويصلح
توازن كل فرع.

آمن عند إعادة التشغيل: يتخطى أي تحويل له طرف 1900 أصلًا، وأي تحويل
سبق تصحيحه (source_type="stock_transfer_clearing").
"""

from collections import defaultdict
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_or_create_account, post_journal

CLEARING_CODE = "1900"


class Command(BaseCommand):
    help = "إضافة طرفي حساب جاري بين الفروع (1900) لقيود تحويل المخزون القديمة."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="معرّف الشركة (افتراضي: كل الشركات)")
        parser.add_argument("--dry-run", action="store_true", help="عرض ما سيُصحَّح بلا ترحيل")

    def handle(self, *args, **options):
        entries = JournalEntry.objects.filter(source_type="stock_transfer")
        if options["company"]:
            entries = entries.filter(company_id=options["company"])
        fixed = skipped = 0
        for entry in entries.order_by("company_id", "id"):
            if JournalLine.objects.filter(entry=entry, account__code=CLEARING_CODE).exists():
                skipped += 1
                continue
            source_id = entry.source_id or str(entry.pk)
            if JournalEntry.objects.filter(
                company_id=entry.company_id, source_type="stock_transfer_clearing", source_id=source_id
            ).exists():
                skipped += 1
                continue
            # الفرع الدائن على حساب المخزون = المصدر (خرجت منه البضاعة)،
            # والمدين = الوجهة. نجمع لكل فرع صافي حسابات المخزون كلها —
            # 1200 وحده كان يُسقط تحويلات الأصناف على حساب مخزون مخصص.
            from retail.accounts import inventory_account_codes

            per_branch = defaultdict(lambda: Decimal("0"))
            for line in entry.lines.filter(account__code__in=inventory_account_codes(entry.company)):
                per_branch[line.branch_id] += Decimal(line.debit or 0) - Decimal(line.credit or 0)
            sources = [(b, -amount) for b, amount in per_branch.items() if amount < 0]
            destinations = [(b, amount) for b, amount in per_branch.items() if amount > 0]
            if not sources or not destinations:
                self.stdout.write(f"تخطي القيد {entry.number}: لا طرفي مخزون متعاكسان.")
                skipped += 1
                continue
            company = entry.company
            clearing = get_or_create_account(company, CLEARING_CODE)
            lines = []
            for branch_id, amount in sources:
                lines.append({"account": clearing, "branch": branch_id, "debit": amount, "credit": Decimal("0")})
            for branch_id, amount in destinations:
                lines.append({"account": clearing, "branch": branch_id, "debit": Decimal("0"), "credit": amount})
            total_src = sum(amount for _, amount in sources)
            total_dst = sum(amount for _, amount in destinations)
            if total_src != total_dst:
                self.stdout.write(f"تخطي القيد {entry.number}: مجموع المصدر {total_src} لا يساوي الوجهة {total_dst}.")
                skipped += 1
                continue
            if options["dry_run"]:
                self.stdout.write(f"[معاينة] {entry.number}: سيُرحّل {total_src} على 1900 للفرعين.")
                continue
            with transaction.atomic():
                post_journal(
                    company=company,
                    entry_date=entry.entry_date,
                    description=f"تصحيح جاري بين الفروع — تحويل {source_id}",
                    source_type="stock_transfer_clearing",
                    source_id=source_id,
                    lines=lines,
                )
            fixed += 1
        self.stdout.write(f"تم: {fixed} تصحيح، {skipped} متخطى.")
