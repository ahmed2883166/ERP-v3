"""خدمات العهد — صرف العهدة وتسويتها وعكسها، كلها بقيود مرحّلة.

قاعدة التسوية (موثقة هنا لأنها حكم محاسبي، لا مجرد كود):
- المتبقي B = مبلغ العهدة − ما غطّته التسويات المرحّلة.
- سطور المصروفات E + المرتجع النقدي R: الجزء المغطى من المصروفات =
  min(E, B − R)، وما زاد عنه مستحق للموظف (حساب 2200).
- يُرفض المرتجع إن تجاوز المتبقي (R > B)، وتُرفض التسوية الفارغة
  (E = 0 و R = 0)، وتُرفض تسوية عهدة مغلقة.
- القيدان: قيد مصروفات (مدين المصروفات / دائن 1160 بالمغطى +
  دائن 2200 بالمستحق للموظف) + حركة خزينة مرتجع (مدين الخزينة /
  دائن 1160) إن وُجد مرتجع. العكس بقيد عكسي لا بحذف.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounting.models import JournalEntry
from cost_centers.services import assert_expense_cost_center
from accounting.services import (
    get_or_create_account,
    post_journal,
    resolve_tree_account,
    reverse_journal,
)
from audit.services import log_action
from hr.models import Employee
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import Custody, CustodySettlement, CustodySettlementLine
from core.dates_ar import fmt_date_ar
from core.clock import today as clock_today

ZERO = Decimal("0")

# شجرة حساب العهدة في الدليل: الجذر وفروعه.
CUSTODY_ROOT = "1160"


def _money(value) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception as exc:
        raise ValidationError("المبلغ غير صحيح.") from exc


def _reversal_date(value, *, not_before=None, label="تاريخ العكس"):
    """تاريخ تنفيذ العكس: اليوم افتراضيًا، لا تاريخ المستند الأصلي —
    حركة العكس نقدية فعلية في فترة تنفيذها، وفترتها تُفحص عند الترحيل.

    M-042: لا يسبق تاريخ المستند الأصلي. عكس بتاريخ أقدم من المستند
    يعيد كتابة فترة سابقة بأثر رجعي (ويسبق تاريخ صرف النقد أصلًا)،
    وكان يُقبل بلا فحص.
    """
    if value is None:
        # الافتراضي اليوم، ولا يسبق المستند إن كان مؤرخًا في المستقبل:
        # عكس مستند مستقبلي اليوم كان يقع قبل تاريخه فيُرفض بلا داعٍ.
        resolved = timezone.localdate()
        if not_before is not None and resolved < not_before:
            resolved = not_before
    elif isinstance(value, str):
        try:
            resolved = datetime.date.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError(f"{label} غير صحيح.") from exc
    else:
        resolved = value
    if not_before is not None and resolved < not_before:
        raise ValidationError(
            f"{label} ({fmt_date_ar(resolved)}) لا يسبق تاريخ المستند الأصلي ({fmt_date_ar(not_before)})."
        )
    return resolved


def _validate_treasury_account(company, treasury_account):
    if treasury_account is None:
        raise ValidationError("حساب الخزينة مطلوب.")
    if treasury_account.company_id != company.pk:
        raise ValidationError("حساب الخزينة لا يتبع الشركة.")
    if not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط.")


def _assert_treasury_matches_employee_branch(employee, treasury_account):
    """حساب الخزينة على فرع الموظف نفسه — فرع واحد لكل عهدة.

    صرف العهدة من حساب خزينة فرع آخر كان يرحّل قيد الصرف على فرع
    الخزينة (post_treasury_transaction يتبع فرع الحساب) وقيد تسويتها
    على فرع الموظف، فتقع العهدة الواحدة على فرعين وتختل ميزانيتاهما.
    الحساب بلا فرع (قديم) يبقى متاحًا كسائر مسارات الخزينة.
    """
    if treasury_account is None or treasury_account.branch_id is None:
        return
    if treasury_account.branch_id != employee.branch_id:
        raise ValidationError("حساب الخزينة تابع لفرع آخر غير فرع الموظف.")


def assert_custody_in_branch(custody, branch, label="العهدة"):
    """عهدة فرع آخر خارج نطاق مستخدم محدود بفرع — يُرفض.

    branch=None تعني كل الفروع (مدير الشركة/صلاحية branch:all) فيمر
    الفحص كما كان. لا عمود فرع على العهدة: فرعها فرع الموظف المسلَّمة
    له (Employee.branch إلزامي)، وهو نفسه فرع حساب الخزينة بعد فحص
    الصرف، فلا تمسّ عهدة واحدة فرعين.
    """
    if branch is None or custody is None:
        return
    if custody.employee.branch_id != branch.pk:
        raise ValidationError(f"{label} تابع لفرع آخر خارج نطاقك.")


def _validate_expense_account(company, account):
    if account is None:
        raise ValidationError("حساب المصروف مطلوب.")
    if account.company_id != company.pk:
        raise ValidationError("حساب المصروف لا يتبع الشركة.")
    if account.kind != "expense":
        raise ValidationError(f"الحساب {account.code} ليس حساب مصروف — اختر حساب مصروفات (6xxx).")


@transaction.atomic
def issue_custody(
    *,
    company,
    employee,
    amount,
    purpose,
    treasury_account,
    issue_date,
    created_by=None,
    branch=None,
    ledger_account=None,
) -> Custody:
    """صرف عهدة: مدين 1160 / دائن حساب الخزينة — عبر حركة صرف خزينة.

    يُرفض صرف عهدة ثانية للموظف نفسه ما دامت له عهدة مفتوحة أو مسددة جزئيًا.
    branch: نطاق المستخدم المحدود بفرع — الموظف وحساب الخزينة على الفرع
    نفسه (فرع واحد للعهدة)؛ None تعني كل الفروع لمدير الشركة/branch:all.
    ledger_account: حساب العهدة داخل شجرة 1160؛ فارغ = الجذر.
    """
    amount = _money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ العهدة يجب أن يكون أكبر من صفر.")
    if not purpose or not str(purpose).strip():
        raise ValidationError("الغرض من العهدة مطلوب.")
    if employee is None or employee.company_id != company.pk:
        raise ValidationError("الموظف غير موجود في هذه الشركة.")
    if branch is not None and employee.branch_id != branch.pk:
        raise ValidationError("الموظف تابع لفرع آخر خارج نطاقك.")
    _validate_treasury_account(company, treasury_account)
    _assert_treasury_matches_employee_branch(employee, treasury_account)
    # الصرف يُخرج النقد من الخزينة فورًا: تاريخ مستقبلي كان يُنفَّذ الآن
    # وينقص الصندوق قبل موعده (والتسوية ترفض المستقبل بالفعل). يُسجَّل
    # بتاريخ الصرف الفعلي.
    if isinstance(issue_date, str):
        issue_date = datetime.date.fromisoformat(issue_date)
    if issue_date is not None and issue_date > clock_today():
        raise ValidationError("تاريخ صرف العهدة لا يكون في المستقبل — سجّله بتاريخ الصرف الفعلي.")
    # قفل صف الموظف: صرفان متزامنان لنفس الموظف يتسلسلان هنا، فيرى
    # الثاني عهدة الأول المفتوحة ويرفضها الفحص التالي. والقيد الفريد
    # المشروط في قاعدة البيانات خط دفاع أخير لو تجاوز مسارٌ القفل.
    employee = Employee.objects.select_for_update().get(pk=employee.pk)
    if Custody.objects.filter(
        company=company, employee=employee, status__in=[Custody.Status.OPEN, Custody.Status.PARTIALLY_SETTLED]
    ).exists():
        raise ValidationError(f"للموظف {employee.full_name_ar} عهدة مفتوحة بالفعل — سوِّها أو أغلقها قبل صرف عهدة جديدة.")

    # حساب العهدة: المختار داخل شجرة 1160، وإلا الجذر — الحساب الفرعي
    # الذي ينشئه المستخدم في الدليل (عهد سائقين، عهد مشرفين) كان يُهمَل.
    custody_account = resolve_tree_account(company, CUSTODY_ROOT, ledger_account, label="العهدة: ")
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=amount,
        transaction_date=issue_date,
        description=f"صرف عهدة — {employee.full_name_ar}: {purpose}",
        counterpart_account=custody_account,
        created_by=created_by,
    )
    try:
        with transaction.atomic():
            custody = Custody.objects.create(
                company=company,
                employee=employee,
                amount=amount,
                purpose=str(purpose).strip(),
                issue_date=issue_date,
                treasury_account=treasury_account,
                ledger_account=custody_account,
                issue_transaction=txn,
                issue_journal=txn.journal_entry,
                created_by=created_by,
            )
    except IntegrityError as exc:
        raise ValidationError(
            f"للموظف {employee.full_name_ar} عهدة مفتوحة بالفعل — سوِّها أو أغلقها قبل صرف عهدة جديدة."
        ) from exc
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="custody",
        object_id=custody.pk,
        label=f"عهدة {employee.full_name_ar}",
        details={"amount": str(amount), "purpose": str(purpose).strip()},
    )
    return custody


@transaction.atomic
def settle_custody(
    custody,
    *,
    lines,
    returned_amount=ZERO,
    treasury_account=None,
    settlement_date=None,
    created_by=None,
    branch=None,
) -> CustodySettlement:
    """تسوية عهدة بسطور مصروفات موثقة و/أو مرتجع نقدي.

    lines: قائمة dicts فيها expense_account (كائن) وamount وreceipt_ref.
    branch: نطاق المستخدم المحدود بفرع؛ حساب الخزينة للمرتجع على فرع
    العهدة نفسه، فلا ترحّل تسوية واحدة قيد مصروفات على فرع ومرتجعًا
    نقديًا على فرع آخر.
    """
    locked = Custody.objects.select_for_update().select_related("employee").get(pk=custody.pk)
    assert_custody_in_branch(locked, branch)
    if locked.status == Custody.Status.CLOSED:
        raise ValidationError("لا يمكن تسوية عهدة مغلقة.")
    if locked.status == Custody.Status.REVERSED:
        raise ValidationError("لا يمكن تسوية عهدة معكوسة.")
    settlement_date = settlement_date or timezone.localdate()
    if isinstance(settlement_date, str):
        settlement_date = datetime.date.fromisoformat(settlement_date)
    # تسوية بتاريخ قبل صرف العهدة: المصروفات الموثقة تُرحّل قبل وجود
    # النقد في 1160 فيصير الحساب دائنًا بلا عهدة، ويُقارن المرتجع برصيد
    # لم يكن قد صُرف بعد.
    if settlement_date < locked.issue_date:
        raise ValidationError(f"تاريخ التسوية ({settlement_date}) أقدم من تاريخ صرف العهدة ({locked.issue_date}).")
    # تسوية بتاريخ مستقبل: العهدة تُغلق اليوم (أو تُفتح عهدة جديدة) وتُصرف
    # مصروفات لم تحدث بعد، والمخزون/الخزينة يتحركان قبل وقوعها.
    today = clock_today()
    if settlement_date > today:
        raise ValidationError(f"تاريخ التسوية ({settlement_date}) مستقبلي — سوِّ العهدة بتاريخ اليوم ({today}) أو أقدم.")
    returned = _money(returned_amount or ZERO)
    if returned < 0:
        raise ValidationError("المبلغ المرتجع لا يمكن أن يكون سالبًا.")
    if returned > 0:
        _validate_treasury_account(locked.company, treasury_account)
        _assert_treasury_matches_employee_branch(locked.employee, treasury_account)

    parsed_lines = []
    total_expenses = ZERO
    for raw in lines or []:
        account = raw.get("expense_account")
        _validate_expense_account(locked.company, account)
        amount = _money(raw.get("amount"))
        if amount <= 0:
            raise ValidationError("مبلغ سطر المصروف يجب أن يكون أكبر من صفر.")
        receipt_ref = (raw.get("receipt_ref") or "").strip()
        if not receipt_ref:
            raise ValidationError("مرجع الإيصال / البيان مطلوب لكل سطر مصروف — به يُوثَّق الصرف.")
        # مركز التكلفة اختياري على السطر، ومقيّد بشركة العهدة.
        cost_center = raw.get("cost_center")
        if cost_center is not None and getattr(cost_center, "company_id", None) != locked.company_id:
            raise ValidationError("مركز التكلفة من شركة أخرى — اختر مركزًا من شركة العهدة.")
        # بند ٨٧: مطلوب إذا كانت الشركة تعمل بمراكز نشطة والحساب تحليلي.
        try:
            assert_expense_cost_center(locked.company, account, cost_center, label="سطر مصروف العهدة")
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        parsed_lines.append((account, amount, receipt_ref, cost_center))
        total_expenses += amount

    refs = [receipt_ref for _, _, receipt_ref, _cc in parsed_lines]
    if len(refs) != len(set(refs)):
        raise ValidationError("مرجع الإيصال مكرر داخل نفس التسوية — كل سطر بمرجع إيصال مختلف.")
    if refs:
        # نفس الإيصال لا يُصرف مرتين: الفحص على مستوى الشركة في التسويات
        # المرحّلة (المعكوسة لا تمنع إعادة التسجيل بعد عكسها).
        duplicate = (
            CustodySettlementLine.objects.filter(
                settlement__company=locked.company,
                settlement__status=CustodySettlement.Status.POSTED,
                receipt_ref__in=refs,
            )
            .values_list("receipt_ref", flat=True)
            .first()
        )
        if duplicate is not None:
            raise ValidationError(f"مرجع الإيصال «{duplicate}» مسجّل في تسوية أخرى — لا يُصرف مرتين.")
    if total_expenses == 0 and returned == 0:
        raise ValidationError("التسوية فارغة — أدخل سطور مصروفات أو مبلغًا مرتجعًا.")

    remaining = locked.remaining_balance
    if returned > remaining:
        raise ValidationError(f"المبلغ المرتجع ({returned}) يتجاوز المتبقي من العهدة ({remaining}).")
    covered = min(total_expenses, remaining - returned)
    payable = total_expenses - covered

    expense_journal = None
    if total_expenses > 0:
        journal_lines = [
            {
                "account": account,
                "debit": amount,
                "credit": ZERO,
                "description": receipt_ref,
                # مركز التكلفة على سطر المصروف وحده (بُعد تحليلي).
                **({"cost_center": cost_center} if cost_center is not None else {}),
            }
            for account, amount, receipt_ref, cost_center in parsed_lines
        ]
        if covered > 0:
            journal_lines.append(
                {
                    "account": resolve_tree_account(locked.company, CUSTODY_ROOT, locked.ledger_account),
                    "debit": ZERO,
                    "credit": covered,
                    "description": f"تسوية عهدة {locked.employee.full_name_ar}",
                }
            )
        if payable > 0:
            journal_lines.append(
                {
                    "account": get_or_create_account(locked.company, "2200"),
                    "debit": ZERO,
                    "credit": payable,
                    "description": f"مستحق للموظف {locked.employee.full_name_ar} — مصروفات موثقة زادت عن العهدة",
                }
            )
        expense_journal = post_journal(
            company=locked.company,
            entry_date=settlement_date,
            description=f"تسوية عهدة {locked.employee.full_name_ar} — {locked.purpose}",
            lines=journal_lines,
            source_type="custody_settlement",
            source_id=str(locked.pk),
            created_by=created_by,
            branch=locked.employee.branch,
        )

    return_txn = None
    if returned > 0:
        return_txn = post_treasury_transaction(
            company=locked.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=returned,
            transaction_date=settlement_date,
            description=f"مرتجع نقدي من عهدة {locked.employee.full_name_ar}",
            counterpart_account=resolve_tree_account(locked.company, CUSTODY_ROOT, locked.ledger_account),
            created_by=created_by,
        )

    settlement = CustodySettlement.objects.create(
        custody=locked,
        company=locked.company,
        settlement_date=settlement_date,
        covered_expense=covered,
        payable_amount=payable,
        returned_amount=returned,
        treasury_account=treasury_account if returned > 0 else None,
        expense_journal=expense_journal,
        return_transaction=return_txn,
        created_by=created_by,
    )
    CustodySettlementLine.objects.bulk_create(
        [
            CustodySettlementLine(
                settlement=settlement,
                expense_account=account,
                amount=amount,
                receipt_ref=receipt_ref,
                cost_center=cost_center,
            )
            for account, amount, receipt_ref, cost_center in parsed_lines
        ]
    )

    new_remaining = remaining - covered - returned
    locked.status = Custody.Status.CLOSED if new_remaining == 0 else Custody.Status.PARTIALLY_SETTLED
    locked.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=locked.company,
        action="post",
        resource_type="custody_settlement",
        object_id=settlement.pk,
        label=f"تسوية عهدة {locked.employee.full_name_ar}",
        details={"covered": str(covered), "returned": str(returned)},
    )
    return settlement


@transaction.atomic
def reverse_settlement(settlement_id, *, actor=None, reversal_date=None, branch=None) -> CustodySettlement:
    """عكس تسوية عهدة بقيد عكسي (لا حذف): قيد المصروفات يُعكس، والمرتجع
    يُعكس بحركة خزينة مقابلة (صرف). تُستعاد حالة العهدة كما كانت."""
    settlement = (
        CustodySettlement.objects.select_for_update(of=("self",))
        .select_related(
            "custody",
            "custody__employee",
            "company",
            "expense_journal",
            "return_transaction",
            "return_transaction__journal_entry",
        )
        .get(pk=settlement_id)
    )
    assert_custody_in_branch(settlement.custody, branch, label="تسوية عهدة")
    if settlement.status != CustodySettlement.Status.POSTED:
        raise ValidationError("هذه التسوية معكوسة بالفعل.")
    custody = Custody.objects.select_for_update().get(pk=settlement.custody_id)
    if custody.status == Custody.Status.REVERSED:
        raise ValidationError("العهدة معكوسة — لا يمكن عكس تسويتها.")
    reversal_date = _reversal_date(reversal_date, not_before=settlement.settlement_date, label="تاريخ عكس التسوية")

    if settlement.expense_journal is not None:
        if settlement.expense_journal.status != JournalEntry.Status.POSTED:
            raise ValidationError("قيد مصروفات التسوية ليس مرحّلًا؛ راجع المستندات.")
        reverse_journal(settlement.expense_journal, created_by=actor, entry_date=reversal_date, _document_reversal=True)

    reversal_txn = None
    if settlement.return_transaction is not None:
        ret = settlement.return_transaction
        if ret.journal_entry is None or ret.journal_entry.status != JournalEntry.Status.POSTED:
            raise ValidationError("حركة مرتجع التسوية بلا قيد مرحّل؛ راجع المستندات.")
        reversal_txn = post_treasury_transaction(
            company=settlement.company,
            treasury_account=ret.treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=ret.amount,
            transaction_date=reversal_date,
            description=(
                f"عكس مرتجع تسوية عهدة {custody.employee.full_name_ar} (تسوية بتاريخ {fmt_date_ar(settlement.settlement_date)})"
            ),
            counterpart_account=resolve_tree_account(settlement.company, CUSTODY_ROOT, custody.ledger_account),
            created_by=actor,
        )

    settlement.status = CustodySettlement.Status.REVERSED
    settlement.reversal_transaction = reversal_txn
    settlement.save(update_fields=["status", "reversal_transaction"])

    # إعادة حساب حالة العهدة من التسويات المرحّلة المتبقية.
    if custody.covered_amount >= custody.amount:
        custody.status = Custody.Status.CLOSED
    elif custody.settlements.filter(status=CustodySettlement.Status.POSTED).exists():
        custody.status = Custody.Status.PARTIALLY_SETTLED
    else:
        custody.status = Custody.Status.OPEN
    custody.save(update_fields=["status"])
    log_action(
        user=actor,
        company=custody.company,
        action="reverse",
        resource_type="custody_settlement",
        object_id=settlement.pk,
        label=f"تسوية عهدة {custody.employee.full_name_ar}",
    )
    return settlement


@transaction.atomic
def reverse_issue(custody_id, *, actor=None, reversal_date=None, branch=None) -> Custody:
    """عكس صرف عهدة لم تُسوَّ بعد: حركة خزينة مقابلة (قبض) تعيد المبلغ
    للخزينة، ويبقى سجل العهدة REVERSED مربوطًا بحركة/قيد العكس (لا حذف)."""
    custody = Custody.objects.select_for_update().select_related("employee").get(pk=custody_id)
    assert_custody_in_branch(custody, branch)
    if custody.status == Custody.Status.REVERSED:
        raise ValidationError("صرف هذه العهدة معكوس بالفعل.")
    if custody.status != Custody.Status.OPEN:
        raise ValidationError("لا يمكن عكس صرف عهدة بدأت تسويتها.")
    # التسويات المعكوسة لا تمنع العكس: بعد عكس كل التسويات كانت العهدة
    # ترجع OPEN ومع ذلك يظل العكس مرفوضًا (طريق مسدود).
    if custody.settlements.filter(status=CustodySettlement.Status.POSTED).exists():
        raise ValidationError("للعهدة تسويات مرحّلة — اعكس التسويات أولًا.")
    txn = custody.issue_transaction
    if txn is None or txn.journal_entry is None:
        raise ValidationError("العهدة بلا حركة صرف مرحّلة؛ راجع المستندات.")
    if txn.journal_entry.status != JournalEntry.Status.POSTED:
        raise ValidationError("قيد صرف العهدة ليس مرحّلًا؛ راجع المستندات.")
    reversal_txn = post_treasury_transaction(
        company=custody.company,
        treasury_account=txn.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=txn.amount,
        transaction_date=_reversal_date(reversal_date, not_before=custody.issue_date, label="تاريخ عكس الصرف"),
        description=(f"عكس صرف عهدة {custody.employee.full_name_ar} (صرف بتاريخ {fmt_date_ar(custody.issue_date)})"),
        counterpart_account=resolve_tree_account(custody.company, CUSTODY_ROOT, custody.ledger_account),
        created_by=actor,
    )
    custody.status = Custody.Status.REVERSED
    custody.reversal_transaction = reversal_txn
    custody.reversal_journal = reversal_txn.journal_entry
    custody.save(update_fields=["status", "reversal_transaction", "reversal_journal"])
    log_action(
        user=actor,
        company=custody.company,
        action="reverse",
        resource_type="custody",
        object_id=custody.pk,
        label=f"عهدة {custody.employee.full_name_ar}",
    )
    return custody


# ---------------------------------------------------------------- العجز والمستحق
# حساب ذمة الموظف المدينة: العجز يُحمّل على الموظف (سلف الموظفين 1150)،
# لا على مصروف — الشركة لم تصرف شيئًا، لها حق عليه.
EMPLOYEE_RECEIVABLE_ROOT = "1150"
PAYROLL_PAYABLE_CODE = "2200"
# وسم قيد سداد مستحق الموظف: به يُربط السداد بالتسوية (source_id = رقم
# التسوية) ويُحسب المدفوع والمتبقي بلا عمود جديد على المستند.
PAYABLE_PAYMENT_SOURCE = "custody_payable_payment"
SHORTFALL_SOURCE = "custody_shortfall"


def _settlement_date(value, *, not_before, label="تاريخ التسوية"):
    """تاريخ حركة التسوية: اليوم افتراضيًا، لا يسبق صرف العهدة ولا يقع في المستقبل."""
    if value is None:
        resolved = clock_today()
    elif isinstance(value, str):
        try:
            resolved = datetime.date.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError(f"{label} غير صحيح.") from exc
    else:
        resolved = value
    if resolved < not_before:
        raise ValidationError(
            f"{label} ({fmt_date_ar(resolved)}) أقدم من تاريخ صرف العهدة ({fmt_date_ar(not_before)})."
        )
    today = clock_today()
    if resolved > today:
        raise ValidationError(
            f"{label} ({fmt_date_ar(resolved)}) مستقبلي — سوِّ العهدة بتاريخ اليوم ({fmt_date_ar(today)}) أو أقدم."
        )
    return resolved


@transaction.atomic
def close_custody_shortfall(
    custody,
    *,
    reason,
    amount=None,
    settlement_date=None,
    receivable_account=None,
    created_by=None,
    branch=None,
) -> CustodySettlement:
    """إقفال عجز عهدة: تحميل المتبقي غير المسوّى على الموظف كذمة مدينة.

    MH-003/MH-004: كان المتبقي بعد مصروفات موثقة ومرتجع نقدي أقل من
    العهدة (١٠٬٠٠٠ − ٧٬٠٠٠ − ٢٬٥٠٠ = ٥٠٠) يبقى PARTIALLY_SETTLED للأبد:
    لا تسوية بلا مصروف ولا مرتجع (تُرفض فارغة)، ولا مرتجع يتجاوز
    المتبقي، فالعهدة تعلق وتمنع صرف عهدة جديدة للموظف نفسه.

    الحكم المحاسبي: العجز ذمة على الموظف لا مصروف —
    مدين 1150 «سلف الموظفين» (أو حساب فرعي تحته) / دائن 1160،
    بسبب مكتوب، ويُقفل ما تبقّى.
    """
    locked = Custody.objects.select_for_update().select_related("employee").get(pk=custody.pk)
    assert_custody_in_branch(locked, branch)
    if locked.status not in (Custody.Status.OPEN, Custody.Status.PARTIALLY_SETTLED):
        raise ValidationError("لا يمكن إقفال عجز على عهدة مغلقة أو معكوسة.")
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("سبب إقفال العجز مطلوب — العجز يُحمّل على الموظف بمستند مبرَّر.")
    remaining = locked.remaining_balance
    if remaining <= 0:
        raise ValidationError("لا يوجد متبقٍ على العهدة — لا عجز يُقفل.")
    shortfall = remaining if amount in (None, "") else _money(amount)
    if shortfall <= 0:
        raise ValidationError("مبلغ العجز يجب أن يكون أكبر من صفر.")
    if shortfall > remaining:
        raise ValidationError(f"مبلغ العجز ({shortfall}) يتجاوز المتبقي على العهدة ({remaining}).")
    event_date = _settlement_date(settlement_date, not_before=locked.issue_date)
    receivable = resolve_tree_account(
        locked.company, EMPLOYEE_RECEIVABLE_ROOT, receivable_account, label="ذمة الموظف: "
    )
    custody_account = resolve_tree_account(locked.company, CUSTODY_ROOT, locked.ledger_account)
    entry = post_journal(
        company=locked.company,
        entry_date=event_date,
        description=f"إقفال عجز عهدة {locked.employee.full_name_ar} — {reason}",
        lines=[
            {
                "account": receivable,
                "debit": shortfall,
                "credit": ZERO,
                "description": f"عجز عهدة محمّل على {locked.employee.full_name_ar}: {reason}",
            },
            {
                "account": custody_account,
                "debit": ZERO,
                "credit": shortfall,
                "description": f"إقفال عجز عهدة {locked.employee.full_name_ar}",
            },
        ],
        source_type=SHORTFALL_SOURCE,
        source_id=str(locked.pk),
        created_by=created_by,
        branch=locked.employee.branch,
    )
    settlement = CustodySettlement.objects.create(
        custody=locked,
        company=locked.company,
        settlement_date=event_date,
        covered_expense=shortfall,
        payable_amount=ZERO,
        returned_amount=ZERO,
        expense_journal=entry,
        created_by=created_by,
    )
    CustodySettlementLine.objects.create(
        settlement=settlement,
        expense_account=receivable,
        amount=shortfall,
        receipt_ref=reason,
    )
    locked.status = Custody.Status.CLOSED if remaining == shortfall else Custody.Status.PARTIALLY_SETTLED
    locked.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=locked.company,
        action="post",
        resource_type="custody_shortfall",
        object_id=settlement.pk,
        label=f"عجز عهدة {locked.employee.full_name_ar}",
        details={"shortfall": str(shortfall), "reason": reason, "journal_entry": entry.number},
    )
    return settlement


def _payable_paid_amount(settlement) -> Decimal:
    """ما سُدّد من مستحق هذه التسوية (قيود السداد المرحّلة وحدها).

    قيد سداد معكوس حالته REVERSED فلا يُحتسب — العكس يلغي السداد
    فيعود المستحق كما كان.
    """
    from django.db.models import Sum

    from accounting.models import JournalEntry, JournalLine

    entry_ids = list(
        JournalEntry.objects.filter(
            company_id=settlement.company_id,
            source_type=PAYABLE_PAYMENT_SOURCE,
            source_id=str(settlement.pk),
            status=JournalEntry.Status.POSTED,
        ).values_list("id", flat=True)
    )
    if not entry_ids:
        return ZERO
    totals = JournalLine.objects.filter(entry_id__in=entry_ids, account__code=PAYROLL_PAYABLE_CODE).aggregate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    return _money((totals["debit"] or ZERO) - (totals["credit"] or ZERO))


def employee_payable_outstanding(settlement) -> Decimal:
    """المتبقي من مستحق الموظف على تسوية (بعد السداد الجزئي/الكلي)."""
    if settlement.status != CustodySettlement.Status.POSTED:
        return ZERO
    return max(_money(settlement.payable_amount) - _payable_paid_amount(settlement), ZERO)


@transaction.atomic
def pay_employee_payable(
    settlement,
    *,
    treasury_account,
    amount=None,
    payment_date=None,
    created_by=None,
    branch=None,
):
    """سداد مستحق الموظف الناتج عن زيادة مصروفات عهدة (M-041).

    كان المستحق يُقيَّد دائنًا على 2200 «مستحقات المرتبات» المجمّع بلا
    ربط بسداد ولا كشف بالموظف: لا يُعرف كم دُفع ولمن، ولا يُغلق الرصيد
    إلا بقيد يدوي. السداد هنا حركة خزينة (مدين 2200 / دائن الخزينة)
    موسومة بمصدرها (source_id = رقم التسوية)، فتُحسب المدفوعات والمتبقي
    لكل تسوية ولكل موظف.
    """
    settlement = (
        CustodySettlement.objects.select_for_update()
        .select_related("custody", "custody__employee", "company")
        .get(pk=settlement.pk)
    )
    assert_custody_in_branch(settlement.custody, branch, label="تسوية عهدة")
    outstanding = employee_payable_outstanding(settlement)
    if outstanding <= 0:
        raise ValidationError("لا مستحق للموظف على هذه التسوية — لا زيادة مصروفات أو سُدّد بالكامل.")
    paid = outstanding if amount in (None, "") else _money(amount)
    if paid <= 0:
        raise ValidationError("مبلغ السداد يجب أن يكون أكبر من صفر.")
    if paid > outstanding:
        raise ValidationError(f"مبلغ السداد ({paid}) يتجاوز المستحق للموظف ({outstanding}).")
    _validate_treasury_account(settlement.company, treasury_account)
    _assert_treasury_matches_employee_branch(settlement.custody.employee, treasury_account)
    event_date = _settlement_date(payment_date, not_before=settlement.settlement_date, label="تاريخ السداد")
    employee = settlement.custody.employee
    txn = post_treasury_transaction(
        company=settlement.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=paid,
        transaction_date=event_date,
        description=(
            f"سداد مستحق الموظف {employee.full_name_ar} من تسوية عهدة بتاريخ {fmt_date_ar(settlement.settlement_date)}"
        ),
        counterpart_account=get_or_create_account(settlement.company, PAYROLL_PAYABLE_CODE),
        created_by=created_by,
        journal_source_type=PAYABLE_PAYMENT_SOURCE,
        journal_source_id=str(settlement.pk),
    )
    log_action(
        user=created_by,
        company=settlement.company,
        action="post",
        resource_type="custody_payable_payment",
        object_id=settlement.pk,
        label=f"سداد مستحق {employee.full_name_ar}",
        details={
            "amount": str(paid),
            "outstanding_before": str(outstanding),
            "journal_entry": txn.journal_entry.number,
        },
    )
    return txn


def custody_ledger(company, employee, *, branch=None) -> dict:
    """كشف حساب العهدة لموظف واحد (M-041): كل عهدة وما عليها.

    يجمع من المستندات لا من الأرصدة المجمّعة: المصروف المغطى، المرتجع
    النقدي، العجز المحمّل، المستحق المترتب من الزيادة، المسدّد منه،
    والمتبقي — فيظهر لكل موظف ما له وما عليه بلا قيد يدوي.
    """
    if employee.company_id != company.pk:
        raise ValidationError("الموظف غير موجود في هذه الشركة.")
    if branch is not None and employee.branch_id != branch.pk:
        raise ValidationError("الموظف تابع لفرع آخر خارج نطاقك.")
    rows = []
    totals = {
        "amount": ZERO,
        "expenses": ZERO,
        "returned": ZERO,
        "shortfall": ZERO,
        "payable_accrued": ZERO,
        "payable_paid": ZERO,
        "payable_outstanding": ZERO,
        "remaining": ZERO,
    }
    custodies = Custody.objects.filter(company=company, employee=employee).prefetch_related(
        "settlements__expense_journal"
    )
    for custody in custodies.order_by("issue_date", "id"):
        posted = [s for s in custody.settlements.all() if s.status == CustodySettlement.Status.POSTED]
        expenses = sum((_money(s.covered_expense) for s in posted), ZERO)
        returned = sum((_money(s.returned_amount) for s in posted), ZERO)
        shortfall = sum(
            (
                _money(s.covered_expense)
                for s in posted
                if s.expense_journal and s.expense_journal.source_type == SHORTFALL_SOURCE
            ),
            ZERO,
        )
        accrued = sum((_money(s.payable_amount) for s in posted), ZERO)
        paid = sum((_payable_paid_amount(s) for s in posted), ZERO)
        outstanding = sum((employee_payable_outstanding(s) for s in posted), ZERO)
        remaining = custody.remaining_balance
        rows.append(
            {
                "custody": custody.pk,
                "issue_date": custody.issue_date,
                "amount": _money(custody.amount),
                "status": custody.status,
                "covered_expense": expenses,
                "returned": returned,
                "shortfall": shortfall,
                "payable_accrued": accrued,
                "payable_paid": paid,
                "payable_outstanding": outstanding,
                "remaining": remaining,
            }
        )
        for key, value in (
            ("amount", _money(custody.amount)),
            ("expenses", expenses),
            ("returned", returned),
            ("shortfall", shortfall),
            ("payable_accrued", accrued),
            ("payable_paid", paid),
            ("payable_outstanding", outstanding),
            ("remaining", remaining),
        ):
            totals[key] += value
    return {
        "employee": employee.pk,
        "employee_name": employee.full_name_ar,
        "custodies": rows,
        "totals": totals,
    }
