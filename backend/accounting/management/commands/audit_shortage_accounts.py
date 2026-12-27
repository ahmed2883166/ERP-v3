"""جرد حساب عجز العهدة قبل الترقية — **قراءة فقط، صفر كتابة**.

من هذا الإصدار يُقيَّد عجز تسوية العهدة على حساب «عجز عهدة محمَّل على
الموظف» (1155 أو الحساب المربوط في إعدادات المحاسبة)، لا على 1150 سلف
الموظفين. الشركة بلا 1155 وبلا ربط تُرفض تسويتها، فالفحص قبل الترقية
يكشفها بدل ما تُكتشف عند أول تسوية.

الاستخدام:
    python manage.py audit_shortage_accounts
    python manage.py audit_shortage_accounts --json

شركة يتعذّر فحصها لا توقف الجرد: تُطبع بتحذير باسمها على stderr ويُكمَل باقى
الشركات، ثم يخرج الأمر بالكود 1 لأن الفحص ناقص. «تحتاج خطوة» ليست خطأ: تخرج 0.
مخرج --json كائن فيه "companies" (الصفوف) و"warnings" (الشركات المتعذّرة).
"""

import json

from django.core.management.base import BaseCommand

from accounting.models import AccountingSettings, ChartOfAccount
from core.models import Company

CODE = "1155"
VERDICT_READY = "جاهزة"
VERDICT_NEEDS_ACCOUNT = "تحتاج 1155 أو ربط"


class Command(BaseCommand):
    help = "جرد (قراءة فقط): أى شركة عندها حساب عجز العهدة 1155 أو ربط في الإعدادات."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="إخراج JSON للاستخدام الآلي")

    def _audit_company(self, company):
        account = ChartOfAccount.objects.filter(company=company, code=CODE).first()
        # لا يُستخدم accounting_settings() هنا: فيه get_or_create يكتب صفًا.
        settings_row = AccountingSettings.objects.filter(company=company).first()
        linked = settings_row.shortage_receivable_account if settings_row is not None else None
        if linked is not None:
            verdict = VERDICT_READY
            source = f"الإعداد ← {linked.code} {linked.name_ar}"
        elif account is not None:
            verdict = VERDICT_READY
            source = f"1155 {account.name_ar}"
        else:
            verdict = VERDICT_NEEDS_ACCOUNT
            source = "—"
        return {
            "company_id": company.pk,
            "company": company.name,
            "has_1155": account is not None,
            "linked_account": f"{linked.code} {linked.name_ar}" if linked is not None else None,
            "verdict": verdict,
            "source": source,
        }

    def handle(self, *args, **options):
        rows = []
        warnings = []
        for company in Company.objects.order_by("pk"):
            # شركة واحدة بداتا غريبة لا توقف الجرد: تُطبع بتحذير ويُكمَل الباقي،
            # وإلا خرج الفنّي بلا صورة كاملة من تشغيل واحد.
            try:
                rows.append(self._audit_company(company))
            except Exception as exc:  # noqa: BLE001 — سبب الفشل يُطبع باسم الشركة
                warnings.append(f"الشركة {company.pk} — {company.name}: تعذّر فحصها ({exc}).")

        if options["json"]:
            self.stdout.write(json.dumps({"companies": rows, "warnings": warnings}, ensure_ascii=False, indent=2))
            if warnings:
                # نفس قاعدة الوضع النصّى: فحص ناقص = خروج 1. بدونه يقرأ سكربت
                # الترقية 0 ويظن أن كل الشركات فُحصت.
                raise SystemExit(1)
            return

        self.stdout.write("الشركة | عندها 1155 | الإعداد مربوط على | الحكم")
        for row in rows:
            self.stdout.write(
                f"{row['company_id']} — {row['company']} | "
                f"{'نعم' if row['has_1155'] else 'لا'} | "
                f"{row['linked_account'] or '—'} | {row['verdict']}"
            )
        # التحذيرات على stderr: التشغيل الآلى يقرأ stdout كبيانات، والفشل يبان منفصلًا.
        for warning in warnings:
            self.stderr.write(self.style.WARNING(warning))
        needing = [row for row in rows if row["verdict"] != VERDICT_READY]
        ready = len(rows) - len(needing)
        self.stdout.write(
            f"{len(rows) + len(warnings)} شركة: {ready} جاهزة، {len(needing)} تحتاج خطوة، {len(warnings)} تعذّر فحصها."
        )
        if warnings:
            # شركة تعذّر فحصها = خروج بخطأ: الفحص ناقص، و«تحتاج خطوة» حالة عمل لا خطأ.
            raise SystemExit(1)
