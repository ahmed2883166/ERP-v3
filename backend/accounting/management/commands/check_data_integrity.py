"""أمر `check_data_integrity` — تقرير فروق سلامة البيانات، **بلا أي إصلاح**.

الاستخدام:
    python manage.py check_data_integrity                      # كل الشركات
    python manage.py check_data_integrity --company 3
    python manage.py check_data_integrity --company 3 --branch 5
    python manage.py check_data_integrity --check inventory_value --check unbalanced_entries
    python manage.py check_data_integrity --json               # للاستخدام الآلي

القراءة فقط: التشغيل كله داخل معاملة تُلغى في النهاية، فلا يُثبَّت أي
كتابة حتى لو أنشأت دالة مساعدة صفَّ إعدادات ضمنيًا.

أكواد الخروج: 0 = لا فروق، 1 = فيه فروق أو فحص تعذّر (تقرير ناقص)،
2 = خطأ في المدخلات (شركة/فرع/اسم فحص غير موجود).
"""

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounting.data_integrity import CHECK_ORDER, run_checks
from core.models import Branch, Company


class Command(BaseCommand):
    help = "فحص سلامة البيانات (قراءة فقط): طبقات مقابل أرصدة، تقييم مقابل 1200، كشوف مقابل 2000/1100، قيود غير متوازنة، مستندات بلا قيد، فترات مقفلة."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, help="معرّف الشركة (افتراضي: كل الشركات)")
        parser.add_argument("--branch", type=int, help="معرّف الفرع (افتراضي: كل الفروع)")
        parser.add_argument(
            "--check",
            action="append",
            choices=CHECK_ORDER,
            help="فحص واحد أو أكثر بالاسم (افتراضي: كل الفحوص)",
        )
        parser.add_argument("--limit", type=int, default=20, help="أقصى عدد صفوف تُطبع لكل فحص (افتراضي: 20)")
        parser.add_argument("--json", action="store_true", help="إخراج JSON للاستخدام الآلي")

    def handle(self, *args, **options):
        limit = max(options["limit"], 0)
        companies = Company.objects.order_by("pk")
        if options["company"]:
            companies = companies.filter(pk=options["company"])
            if not companies.exists():
                raise CommandError(f"لا توجد شركة بالمعرّف {options['company']}.")
        branch_id = options["branch"]
        if branch_id:
            branch = Branch.objects.filter(pk=branch_id).first()
            if branch is None:
                raise CommandError(f"لا يوجد فرع بالمعرّف {branch_id}.")
            if options["company"] and branch.company_id != options["company"]:
                raise CommandError(f"الفرع {branch_id} لا يتبع الشركة {options['company']}.")
            companies = companies.filter(pk=branch.company_id)

        checks = options["check"] or None

        with transaction.atomic():
            reports = [run_checks(company, checks=checks, branch_id=branch_id) for company in companies]
            # قراءة فقط: أي كتابة جانبية (get_or_create في دالة مساعدة) تُطرح.
            transaction.set_rollback(True)

        if options["json"]:
            payload = {
                "companies": reports,
                "total_rows_with_difference": sum(report["rows_with_difference"] for report in reports),
                "ok": all(report["ok"] for report in reports),
            }
            self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2))
            raise SystemExit(0 if payload["ok"] else 1)

        self._print_text(reports, limit)
        if any(not report["ok"] for report in reports):
            raise SystemExit(1)

    def _print_text(self, reports, limit):
        for report in reports:
            self.stdout.write("")
            self.stdout.write(
                f"=== الشركة {report['company_id']} — {report['company']}"
                + (f" | الفرع {report['branch_id']}" if report["branch_id"] else " | كل الفروع")
            )
            for result in report["checks"]:
                self._print_check(result, limit)
            for warning in report["warnings"]:
                self.stderr.write(f"تحذير: {warning}")
            self.stdout.write(
                f"خلاصة الشركة: {report['rows_with_difference']} صفًا يحتاج مراجعة — "
                + ("سليمة" if report["ok"] else "فيها فروق")
            )

    def _print_check(self, result, limit):
        self.stdout.write("")
        self.stdout.write(f"— {result['title']} [{result['check']}]")
        if result.get("error"):
            self.stdout.write(f"  تعذّر الفحص: {result['error']}")
            return
        rows = [row for row in result["rows"] if row.get("needs_review")]
        if not rows:
            self.stdout.write("  لا فروق.")
            return
        self.stdout.write(f"  {len(rows)} صفًا يحتاج مراجعة:")
        for row in rows[:limit]:
            self.stdout.write("  - " + self._describe(result["check"], row))
        if len(rows) > limit:
            self.stdout.write(f"  ... و{len(rows) - limit} صفًا آخر (استخدم --limit لعرض أكثر).")

    @staticmethod
    def _describe(check, row):
        if check == "layer_quantity":
            return (
                f"{row['branch_name']} / {row['warehouse_name']} / {row['product_name']}: "
                f"الطبقات {row['layers_quantity']} مقابل الرصيد {row['stock_quantity']} "
                f"(فرق {row['difference']})"
            )
        if check == "inventory_value":
            return (
                f"{row['branch_name']}: الطبقات {row['layers_value']} | القيمة الدفترية {row['book_value']} | "
                f"حساب {row['account_code']} {row['gl_balance']} "
                f"(فرق الطبقات/الدفترية {row['difference_layers_vs_book']}، فرق الدفترية/الحساب {row['difference_book_vs_gl']})"
            )
        if check in ("supplier_balance", "customer_balance"):
            return (
                f"{row['partner_name']} (#{row['partner_id']}): الكشف {row['statement_balance']} | "
                f"حساب {row['account_code']} {row['gl_balance']} (فرق {row['difference']})"
                + (f" — تعذّر الكشف: {row['error']}" if row.get("error") else "")
            )
        if check == "unbalanced_entries":
            return (
                f"قيد {row['number']} ({row['entry_date']}): مدين {row['total_debit']} | "
                f"دائن {row['total_credit']} (فرق {row['difference']})"
            )
        if check == "documents":
            return f"{row['issue']}: {row['document_type']} {row['number']} ({row['date']})" + (
                f" — قيد #{row['journal_entry_id']}" if row.get("journal_entry_id") else ""
            )
        if check == "periods":
            return f"{row['issue']}: قيد {row['number']} بتاريخ {row['entry_date']} — {row['scope']}"
        return json.dumps(row, ensure_ascii=False)
