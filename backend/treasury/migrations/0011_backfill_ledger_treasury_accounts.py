"""ربط حسابات النقدية/البنك القائمة بسجل خزينة — بلا تدخّل من المستخدم.

كل حساب نشط من نوع أصول واقع تحت شجرة النقدية (1000) أو البنك (1010)
وملهوش سجل خزينة كان يبقى غير مرئي في «الخزينة والبنوك» ولا في مطابقة
البنك ولا في قوائم الشيكات. الهجرة تربطه بنفس قواعد دالة الشاشة
`ensure_ledger_treasury_account` — لا منطق ثانٍ، ولا صف مكرر لحساب
مربوط أصلًا، ولا حذف لأي سجل. عكسها noop: الربط إضافة لا تُلغى.

تستعمل الهجرة الموديلات التاريخية (`apps.get_model`) لا الموديلات الحيّة:
استيراد الموديل الحيّ كان يجعل الهجرة تقرأ أعمدة أضافتها هجرات لاحقة
(`core_company.owner_id` مثلًا)، فتفشل على أي قاعدة جديدة كلما أُضيف عمود
لموديل الشركة، وتفشل على أي قاعدة قائمة لم تُطبَّق عليها تلك الهجرات بعد.
الموديلات التاريخية مبنية من حالة الهجرات وقت التشغيل، فتعمل في أي ترتيب
وتقرأ الأعمدة الموجودة فعلًا. النتيجة صفًّا بصف كما هي: نفس سجلات الخزينة
ونفس أحداث التدقيق بنفس القيم.
"""

from django.db import migrations

# جذور شجرة النقدية/البنك — نفس ثابت accounting.services.TREASURY_ACCOUNT_CODES.
TREASURY_ROOT_CODES = {"1000", "1010"}


def _account_maps(ChartOfAccount, company_id):
    """كل حسابات الشركة كخرائط (معرّف ← كود، معرّف ← أب) — قراءة واحدة.

    شجرة الحسابات صغيرة (عشرات الصفوف)، والمرور على الآباء في الذاكرة أوضح
    من استعلام تكراري لكل مستوى، وهو نفس نهج accounting.services.tree_account_ids.
    """
    rows = list(ChartOfAccount.objects.filter(company_id=company_id).values("id", "code", "parent_id"))
    code_of = {row["id"]: row["code"] for row in rows}
    parent_of = {row["id"]: row["parent_id"] for row in rows}
    return rows, code_of, parent_of


def _tree_account_ids(rows, code_of, parent_of):
    """معرّفات حسابات شجرة النقدية/البنك: الجذور وكل فروعهما — الانتماء بالأب لا بالكود."""
    found = []
    for row in rows:
        node = row["id"]
        seen = set()
        while node is not None and node not in seen:
            seen.add(node)
            if code_of.get(node) in TREASURY_ROOT_CODES:
                found.append(row["id"])
                break
            node = parent_of.get(node)
    return found


def _treasury_root(account_id, code_of, parent_of):
    """كود أقرب جذر نقدية/بنك في سلسلة آباء الحساب، أو "" لحساب خارج الشجرتين."""
    node = account_id
    seen = set()
    while node is not None and node not in seen:
        seen.add(node)
        if code_of.get(node) in TREASURY_ROOT_CODES:
            return code_of[node]
        node = parent_of.get(node)
    return ""


def link_unlinked_treasury_accounts(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    Branch = apps.get_model("core", "Branch")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    TreasuryAccount = apps.get_model("treasury", "TreasuryAccount")
    AuditLog = apps.get_model("audit", "AuditLog")

    linked = 0
    for company in Company.objects.all().iterator():
        rows, code_of, parent_of = _account_maps(ChartOfAccount, company.pk)
        if not rows:
            continue
        in_tree = _tree_account_ids(rows, code_of, parent_of)
        if not in_tree:
            continue
        existing = set(TreasuryAccount.objects.filter(company_id=company.pk).values_list("account_id", flat=True))
        pending = [pk for pk in in_tree if pk not in existing]
        if not pending:
            continue
        accounts = ChartOfAccount.objects.filter(
            company_id=company.pk, pk__in=pending, is_active=True, kind="asset"
        ).order_by("code")
        # الفرع الرئيسي للشركة — نفس قاعدة ensure_ledger_treasury_account
        # (بلا فرع رئيسي يبقى سجل الخزينة بلا فرع).
        main_branch = Branch.objects.filter(company_id=company.pk, is_main=True).first()
        branch_id = main_branch.pk if main_branch is not None else None
        for account in accounts:
            kind = "BANK" if _treasury_root(account.pk, code_of, parent_of) == "1010" else "CASH"
            treasury = TreasuryAccount.objects.create(
                company_id=company.pk,
                name=account.name_ar,
                kind=kind,
                account_id=account.pk,
                branch_id=branch_id,
            )
            # نفس حدث التدقيق الذي يكتبه ensure_ledger_treasury_account،
            # وبنفس البيان: str(treasury) = «الاسم (النوع) — الرصيد الحالي».
            AuditLog.objects.create(
                company_id=company.pk,
                user=None,
                branch_id=branch_id,
                action="create",
                resource_type="treasury_account",
                object_id=treasury.pk,
                label=f"{treasury.name} ({treasury.get_kind_display()}) — {treasury.current_balance}"[:120],
                details={
                    "event": "treasury_account_linked_to_ledger",
                    "account": account.code,
                    "account_name": account.name_ar,
                    "kind": kind,
                },
            )
            linked += 1
    if linked:
        print(f"\n  treasury: رُبط {linked} حساب نقدية/بنك بسجل خزينة (كان بلا سجل).")


class Migration(migrations.Migration):
    dependencies = [
        ("treasury", "0010_treasuryfxrevaluationadjustment"),
        # الهجرة تكتب صفوف سجل تدقيق (audit.AuditLog) وتقرأ الفروع، فحالة
        # تطبيق التدقيق وقت تشغيلها لازم تتضمن عمود الفرع (audit.0010).
        # لم تعد تحتاج core.Company ولا accounting.ChartOfAccount كاملين:
        # الموديلات التاريخية تُبنى من حالة الهجرات، لا من الموديلات الحيّة.
        ("audit", "0010_auditlog_branch"),
    ]

    operations = [
        migrations.RunPython(link_unlinked_treasury_accounts, migrations.RunPython.noop),
    ]
