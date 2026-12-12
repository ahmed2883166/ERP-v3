"""معالجة صندوق الفواتير الإلكترونية: الطلبات المستحقة الآن فقط.

يُشغَّل من cron أو مجدول المهام كل بضع دقائق. يستهلك:
* الطلبات في الانتظار التي لم تُعالَج بعد.
* الطلبات الفاشلة التي حلّ موعد إعادة محاولتها (``next_retry_at``).

لا يلمس طلبًا فاشلًا بلا موعد إعادة (4xx/رفض اعتماد) — ذاك يحتاج تدخلًا
بشريًا، وإعادة إرساله كما هو لا تغيّر النتيجة.
"""

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from integrations.models import EInvoiceSubmission
from integrations.services import IntegrationUnavailable, process_submission


class Command(BaseCommand):
    help = "إرسال طلبات الفاتورة الإلكترونية المستحقة (في الانتظار أو حان موعد إعادة محاولتها)."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=50, help="أقصى عدد طلبات في التشغيل الواحد")
        parser.add_argument("--dry-run", action="store_true", help="عرض ما كان سيُعالج بلا إرسال")

    def handle(self, *args, **options):
        now = timezone.now()
        due = (
            EInvoiceSubmission.objects.filter(
                Q(status=EInvoiceSubmission.Status.QUEUED)
                | Q(status=EInvoiceSubmission.Status.FAILED, next_retry_at__lte=now)
            )
            .select_related("record", "record__company")
            .order_by("next_retry_at", "created_at")[: options["limit"]]
        )
        if options["dry_run"]:
            for submission in due:
                self.stdout.write(
                    f"[dry-run] #{submission.pk} {submission.record.sales_invoice_id} "
                    f"{submission.status} attempts={submission.attempts}"
                )
            return
        counts = {"accepted": 0, "rejected": 0, "failed": 0, "skipped": 0}
        for submission in due:
            try:
                result = process_submission(submission)
            except (ValueError, IntegrationUnavailable) as exc:
                # طلب لم يعد صالحًا (فاتورة عُكست، أو ربط أُوقف) — يُترك كما هو.
                counts["skipped"] += 1
                self.stderr.write(f"#{submission.pk} متخطى: {exc}")
                continue
            counts[result.status] = counts.get(result.status, 0) + 1
        self.stdout.write(
            "تمت المعالجة: " + "، ".join(f"{key}={value}" for key, value in counts.items() if value)
            if any(counts.values())
            else "لا توجد طلبات مستحقة."
        )
