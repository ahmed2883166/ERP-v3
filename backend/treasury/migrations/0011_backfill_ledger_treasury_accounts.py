"""ربط حسابات النقدية/البنك القائمة بسجل خزينة — بلا تدخّل من المستخدم.

كل حساب نشط من نوع أصول واقع تحت شجرة النقدية (1000) أو البنك (1010)
وملهوش سجل خزينة كان يبقى غير مرئي في «الخزينة والبنوك» ولا في مطابقة
البنك ولا في قوائم الشيكات. الهجرة تربطه بنفس دالة الشاشة
`ensure_ledger_treasury_account` — لا منطق ثانٍ، ولا صف مكرر لحساب
مربوط أصلًا، ولا حذف لأي سجل. عكسها noop: الربط إضافة لا تُلغى.
"""

from django.db import migrations


def link_unlinked_treasury_accounts(apps, schema_editor):
    from accounting.models import ChartOfAccount
    from accounting.services import cash_bank_account_ids
    from core.models import Company
    from treasury.models import TreasuryAccount
    from treasury.services import ensure_ledger_treasury_account

    linked = 0
    for company in Company.objects.all().iterator():
        ids = cash_bank_account_ids(company)
        if not ids:
            continue
        existing = set(TreasuryAccount.objects.filter(company=company).values_list("account_id", flat=True))
        pending = [pk for pk in ids if pk not in existing]
        if not pending:
            continue
        accounts = (
            ChartOfAccount.objects.filter(company=company, pk__in=pending, is_active=True, kind="asset")
            .select_related("parent", "company")
            .order_by("code")
        )
        for account in accounts:
            if ensure_ledger_treasury_account(account) is not None:
                linked += 1
    if linked:
        print(f"\n  treasury: رُبط {linked} حساب نقدية/بنك بسجل خزينة (كان بلا سجل).")


class Migration(migrations.Migration):
    dependencies = [
        ("treasury", "0010_treasuryfxrevaluationadjustment"),
        # الهجرة تستورد موديلات Django الحيّة (core.Company، accounting.ChartOfAccount)
        # وتستدعي خدماتها، فجدول الشركة لازم يكون كامل الأعمدة وقت تشغيلها.
        # بلا التبعيتين دول تفشل على أي قاعدة فاضية بـ
        # «column core_company.owner_id does not exist» — تنصيب جديد أو CI.
        ("core", "0028_company_require_cost_center"),
        ("accounting", "0021_chartofaccount_control_role"),
    ]

    operations = [
        migrations.RunPython(link_unlinked_treasury_accounts, migrations.RunPython.noop),
    ]
