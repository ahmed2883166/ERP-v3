"""إعادة تصنيف قبض غير مصنّف تاريخي من 1990 (أصل) إلى 2190 (التزام) — M-015.

القيود المرحّلة لا تُلمس آليًا: الأمر يعرض الأرصدة والقيد المقترح، ولا يطبّق
إلا بـ`--apply`. القيد المقترح: مدين 1990 / دائن 2190 بمقدار الرصيد الدائن
السالب على 1990 حتى التاريخ المحدد.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounting.services import effective_journal_lines, get_account, post_journal
from core.models import Company

LEGACY_CODE = "1990"
NEW_CODE = "2190"


def _balance(company, code, as_of):
    lines = effective_journal_lines(company).filter(account__code=code, entry__entry_date__lte=as_of)
    total = Decimal("0")
    for line in lines.select_related("entry"):
        total += line.debit - line.credit
    return total


class Command(BaseCommand):
    help = "يعرض ويعيد تصنيف القبض غير المصنّف التاريخي من 1990 إلى 2190 (M-015)."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, required=True, help="معرّف الشركة.")
        parser.add_argument("--date", required=True, help="آخر تاريخ تدخل فيه الأرصدة (YYYY-MM-DD).")
        parser.add_argument(
            "--apply",
            action="store_true",
            help="ينفّذ القيد فعلاً. بدونها الأمر للعرض فقط (dry-run).",
        )

    def handle(self, *args, **options):
        import datetime

        try:
            as_of = datetime.date.fromisoformat(options["date"])
        except ValueError as exc:
            raise CommandError("صيغة التاريخ يجب أن تكون YYYY-MM-DD.") from exc
        company = Company.objects.filter(pk=options["company"]).first()
        if company is None:
            raise CommandError(f"لا توجد شركة بالمعرّف {options['company']}.")

        legacy = _balance(company, LEGACY_CODE, as_of)
        new = _balance(company, NEW_CODE, as_of)
        self.stdout.write(f"الشركة: {company} — حتى {as_of}")
        self.stdout.write(f"رصيد {LEGACY_CODE} (أصل): {legacy}")
        self.stdout.write(f"رصيد {NEW_CODE} (التزام): {new}")

        # الرصيد السالب على حساب أصل = قبض غير مصنّف لم يُعاد تصنيفه.
        amount = -legacy if legacy < 0 else Decimal("0")
        if amount <= 0:
            self.stdout.write("لا يوجد رصيد سالب على 1990 — لا شيء لإعادة تصنيفه.")
            return

        self.stdout.write(f"القيد المقترح: مدين {LEGACY_CODE} {amount} / دائن {NEW_CODE} {amount}")
        if not options["apply"]:
            self.stdout.write("dry-run — لم يُكتب أي قيد. أضف --apply للتنفيذ.")
            return

        with transaction.atomic():
            entry = post_journal(
                company=company,
                entry_date=as_of,
                description=f"إعادة تصنيف قبض غير مصنّف {LEGACY_CODE} ← {NEW_CODE} (M-015)",
                lines=[
                    {"account": get_account(company, LEGACY_CODE), "debit": amount, "credit": Decimal("0")},
                    {"account": get_account(company, NEW_CODE), "debit": Decimal("0"), "credit": amount},
                ],
                source_type="reclass_unclassified_receipts",
                source_id=str(company.pk),
            )
        self.stdout.write(f"تم ترحيل القيد #{entry.pk}.")
