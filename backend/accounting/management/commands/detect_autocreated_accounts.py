"""كشف الحسابات التي زُرعت في دليل الشركة من مسارات الكود الافتراضي.

قراءة فقط — لا إصلاح ولا كتابة. تعرض لكل شركة الحسابات التي تحمل كودًا
قياسيًا واسمه الافتراضي **ولها حركة**، أي التي يقصدها
`get_or_create_account` حين يغيب الكود: وجودها بحركة يعني أن مسارًا ما
أنشأها في شجرة العميل ثم رحّل عليها. وحين يكون الربط في إعدادات المحاسبة
يشير إلى حساب آخر للدور نفسه، تُعلَّم الحالة «مقسوم»: الحركة القديمة على
الكود القياسي والجديدة على الحساب المربوط — فالرصيد مبعثر بين حسابين.

    manage.py detect_autocreated_accounts            # كل الشركات
    manage.py detect_autocreated_accounts --company 3
    manage.py detect_autocreated_accounts --json
"""

from django.core.management.base import BaseCommand
from django.db.models import Count, Sum

from accounting.models import AccountingSettings, ChartOfAccount, JournalLine
from accounting.services import _KNOWN_ACCOUNTS
from core.models import Company

# الدور في إعدادات المحاسبة -> الكود القياسي الذي كان يُستخدم بدلًا منه.
ROLE_CODES = {
    "customer_control_account": "1100",
    "supplier_control_account": "2000",
    "input_vat_account": "2100",
    "accrued_expense_account": "2120",
    "withholding_tax_account": "2130",
    "customer_advance_account": "2140",
    "notes_receivable_account": "1125",
    "cheques_under_collection_account": "1130",
    "transport_cost_account": "6100",
    "export_cost_account": "6110",
}


class Command(BaseCommand):
    help = "كشف الحسابات المزروعة من الأكواد الافتراضية في دليل كل شركة (قراءة فقط)."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, default=None, help="شركة واحدة بالمعرّف")
        parser.add_argument("--json", action="store_true", help="مخرجات JSON")

    def handle(self, *args, **options):
        companies = Company.objects.all()
        if options["company"]:
            companies = companies.filter(pk=options["company"])
        payload = []
        for company in companies.order_by("pk"):
            payload.append(self._company_report(company))
        if options["json"]:
            import json

            self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2))
            return
        for report in payload:
            if not report["rows"]:
                continue
            self.stdout.write(
                f"\nشركة {report['company_id']} — {report['company']}: "
                f"{report['total']} حسابًا قياسيًا بحركة، منها {report['split']} مقسوم"
            )
            for row in report["rows"]:
                mark = " [مقسوم]" if row["split"] else ""
                self.stdout.write(
                    f"  {row['code']}  {row['name']}  سطور={row['lines']} "
                    f"مدين={row['debit']} دائن={row['credit']} رصيد={row['balance']}"
                    f"{mark}  ← {row['linked_code'] or '—'}"
                )
        if not any(report["rows"] for report in payload):
            self.stdout.write("لا حسابات مزروعة بحركة.")

    def _company_report(self, company):
        row = AccountingSettings.objects.filter(company=company).first()
        linked_by_code = {}
        if row is not None:
            for field, code in ROLE_CODES.items():
                account = getattr(row, field, None)
                if account is not None:
                    linked_by_code[code] = account.code
        aggregates = {
            entry["account_id"]: entry
            for entry in JournalLine.objects.filter(account__company=company)
            .values("account_id")
            .annotate(lines=Count("id"), debit=Sum("debit"), credit=Sum("credit"))
        }
        rows = []
        for account in ChartOfAccount.objects.filter(company=company).order_by("code"):
            known = _KNOWN_ACCOUNTS.get(account.code)
            if known is None or known[0] != account.name_ar:
                continue
            movement = aggregates.get(account.pk)
            if not movement:
                continue
            linked_code = linked_by_code.get(account.code)
            rows.append(
                {
                    "code": account.code,
                    "name": account.name_ar,
                    "lines": movement["lines"],
                    "debit": str(movement["debit"] or 0),
                    "credit": str(movement["credit"] or 0),
                    "balance": str((movement["debit"] or 0) - (movement["credit"] or 0)),
                    "linked_code": linked_code,
                    "split": bool(linked_code and linked_code != account.code),
                }
            )
        return {
            "company_id": company.pk,
            "company": company.name,
            "total": len(rows),
            "split": sum(1 for entry in rows if entry["split"]),
            "rows": rows,
        }
