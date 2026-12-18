"""أمر `backup_company` — نسخة احتياطية لشركة واحدة.

    python manage.py backup_company --company 3 --out D:\\backups\\acme.zip.enc
    python manage.py backup_company --company "شركة النور"            # الوجهة الافتراضية

النسخة تحتوي صفوف الشركة وحدها من كل التطبيقات، ومرفقاتها وشعارها،
بلا أي شركة أخرى وبلا أي سر (كلمات المرور والتوكنات والمفاتيح مستثناة
ومذكورة في الترويسة). الأمر لا يلمس أي بيانات — قراءة فقط.


ملاحظة: النسخة تُخزَّن مشفّرة بمفتاح النسخ الاحتياطي، فالتصدير يحتاج
BACKUP_ENCRYPTION_KEY مضبوطًا على السيرفر (أو ملف مفتاح النسخ). تنصيب بلا
مفتاح لا يستطيع تصدير نسخة شركة أصلًا.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from backup.company_export import CompanyBackupError, export_company
from backup.services import backup_dir
from core.models import Company


def resolve_company(value):
    """الشركة بالمعرّف أو بالاسم (مطابقة تامة، بلا حساسية لحالة الأحرف)."""
    text = str(value).strip()
    if text.isdigit():
        company = Company.objects.filter(pk=int(text)).first()
        if company is not None:
            return company
    company = Company.objects.filter(name__iexact=text).first()
    if company is None:
        raise CommandError(f"لا توجد شركة بهذا المعرّف أو الاسم: {value}")
    return company


class Command(BaseCommand):
    help = "تصدير نسخة احتياطية لشركة واحدة (بياناتها ومرفقاتها فقط، بلا أسرار)."

    def add_arguments(self, parser):
        parser.add_argument("--company", required=True, help="معرّف الشركة أو اسمها.")
        parser.add_argument("--out", default="", help="مسار ملف النسخة (ZIP). الافتراضي: مجلد نسخ الشركة.")

    def handle(self, *args, **options):
        company = resolve_company(options["company"])
        out = options.get("out") or ""
        if out:
            path = Path(out)
        else:
            folder = Path(backup_dir()) / "companies" / f"c{company.pk}"
            folder.mkdir(parents=True, exist_ok=True)
            stamp = timezone.localtime().strftime("%Y%m%d_%H%M%S")
            path = folder / f"erp-v3-company-c{company.pk}-{stamp}.zip.enc"
        try:
            manifest = export_company(company, path)
        except CompanyBackupError as exc:
            raise CommandError(str(exc)) from exc
        counts = manifest["counts"]
        totals = manifest["totals"]
        self.stdout.write(self.style.SUCCESS(f"تمت نسخة الشركة: {company.name}"))
        self.stdout.write(f"الملف: {path}")
        self.stdout.write(f"الجداول: {counts['models']} — الصفوف: {counts['rows']} — المرفقات: {counts['files']}")
        self.stdout.write(
            f"ميزان المراجعة: مدين {totals['total_debit']} / دائن {totals['total_credit']} ({totals['accounts']} حسابًا)"
        )
        if manifest["excluded_models"]:
            self.stdout.write(
                f"موديلات مستثناة: {len(manifest['excluded_models'])} (عامة أو أسرار) — التفاصيل في الترويسة."
            )
