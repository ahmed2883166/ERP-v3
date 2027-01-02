"""نقل رصيد 1990 الدائن إلى 2190 «قبض غير مصنّف» (M-015).

قبل هذا الإصلاح كان القبض بلا حساب مقابل يُقيَّد دائنًا على 1990
«إيداعات في الطريق»، وهو حساب أصول — فيظهر الرصيد أصولًا سالبة بدل
التزام. بعد الإصلاح صار الافتراضي 2190، و1990 لا يُقيَّد دائنًا في قيد
جديد. هذا الأمر ينقل الأرصدة الدائنة القديمة: قيد واحد لكل شركة،
مدين 1990 / دائن 2190 بمقدار الرصيد الدائن، فلا يبقى على 1990 إلا
الطرف المدين (الإيداعات في الطريق فعلًا).

التشغيل الافتراضي معاينة بلا كتابة. التنفيذ بـ--apply. إعادة التشغيل
بعد التنفيذ لا تجد رصيدًا دائنًا فلا ترحّل شيئًا.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Sum

from accounting.models import ChartOfAccount
from accounting.services import (
    effective_journal_lines,
    get_or_create_account,
    linked_account_code,
    post_journal,
)
from core.models import Company
from core.clock import today as clock_today


class Command(BaseCommand):
    help = "ينقل رصيد 1990 الدائن (قبض غير مصنّف قديم) إلى 2190 «قبض غير مصنّف»."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="نفّذ الترحيل (الافتراضي معاينة).")
        parser.add_argument("--date", help="تاريخ قيد النقل (افتراضيًا اليوم).")

    def handle(self, *args, **options):
        apply = options["apply"]
        entry_date = options.get("date") or clock_today()
        moved = 0
        for company in Company.objects.all().order_by("id"):
            # كود «إيداعات في الطريق» من ربط الشركة لا المحفور 1990: شركة
            # بدليل مخصص كان الأمر يعدّ رصيدها صفرًا ويترك القبض القديم.
            account = ChartOfAccount.objects.filter(
                company=company,
                code=linked_account_code(company, "deposits_in_transit_account", "1990"),
            ).first()
            if account is None:
                continue
            totals = (
                effective_journal_lines(company)
                .filter(account=account)
                .aggregate(
                    debit=Sum("debit"),
                    credit=Sum("credit"),
                )
            )
            balance = (totals["debit"] or Decimal("0")) - (totals["credit"] or Decimal("0"))
            if balance >= 0:
                continue
            amount = -balance
            self.stdout.write(f"شركة {company.pk}: رصيد 1990 دائن {amount} — يُنقل إلى 2190.")
            if apply:
                with transaction.atomic():
                    post_journal(
                        company=company,
                        entry_date=entry_date,
                        description="نقل قبض غير مصنّف من 1990 إلى 2190 (M-015)",
                        lines=[
                            {"account": account, "debit": amount, "credit": Decimal("0")},
                            {
                                "account": get_or_create_account(company, "2190"),
                                "debit": Decimal("0"),
                                "credit": amount,
                            },
                        ],
                        # نوع مستقل: قيد الترحيل ليس قيد افتتاحي الشركة — لو
                        # سُجّل بهذا النوع لأغلق مسار الافتتاحي الحقيقي
                        # (already_posted) واستُثني من نشاط الفترة.
                        source_type="m015_reclass",
                        check_negative_treasury=False,
                    )
            moved += 1
        if not apply:
            self.stdout.write(self.style.WARNING(f"معاينة: {moved} شركة تحتاج النقل. أعد التشغيل بـ--apply للتنفيذ."))
        else:
            self.stdout.write(self.style.SUCCESS(f"نُقل رصيد {moved} شركة."))
