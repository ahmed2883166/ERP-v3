"""خدمات العهد — صرف العهدة وتسويتها وعكسها، كلها بقيود مرحّلة.

قاعدة التسوية (موثقة هنا لأنها حكم محاسبي، لا مجرد كود):
- المتبقي B = مبلغ العهدة − ما غطّته التسويات المرحّلة.
- سطور المصروفات E + المرتجع النقدي R + العجز S: المصروفات الموثقة
  تُغطَّى أولًا، المغطى = min(E, B − R)، وما زاد عنه مستحق للموظف
  (حساب 2200). العجز يُحمَّل بحد ما تبقّى بعدها: S ≤ B − R − المغطى،
  فلا يُسجَّل عجز أكبر من الحقيقي على حساب مصروف موثّق.
- العجز S: ما ضاع/لم يُوثَّق من العهدة، يُحمَّل على الموظف ذمةً مدينة
  (حساب 1155 «عجز عهدة محمَّل على الموظف» — مستقل عن 1150 سلف
  الموظفين) بسبب مكتوب إلزامًا، فيُقفل العهدة بدل تعليقها إلى الأبد.
  لا يُقبل سالبًا ولا يتجاوز المتبقي مع المرتجع.
- يُرفض المرتجع إن تجاوز المتبقي (R + S > B)، وتُرفض التسوية الفارغة
  (E = 0 و R = 0 و S = 0)، وتُرفض تسوية عهدة مغلقة.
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
# العجز المحمّل على الموظف: ذمة مدينة عليه على حساب مستقل.
# 1150 سلف الموظفين مشترك مع وحدة السلف، فتحميل العجز عليه كان يُظهر
# فرقًا بلا تفسير في تقارير السلف ولا يربطه بسجل سلفة. 1155 «عجز عهدة
# محمَّل على الموظف» يفصل العهدة عن السلف في الميزان والتقارير.
EMPLOYEE_RECEIVABLE = "1155"


def _money(value) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception as exc:
        raise ValidationError("المبلغ غير صحيح.") from exc


def _reversal_date(value):
    """تاريخ تنفيذ العكس: اليوم افتراضيًا، لا تاريخ المستند الأصلي —
    حركة العكس نقدية فعلية في فترة تنفيذها، وفترتها تُفحص عند الترحيل."""
    if value is None:
        return timezone.localdate()
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError("تاريخ العكس غير صحيح.") from exc
    return value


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
    shortage_amount=ZERO,
    shortage_reason="",
    treasury_account=None,
    settlement_date=None,
    created_by=None,
    branch=None,
) -> CustodySettlement:
    """تسوية عهدة بسطور مصروفات موثقة و/أو مرتجع نقدي و/أو عجز محمّل.

    lines: قائمة dicts فيها expense_account (كائن) وamount وreceipt_ref.
    shortage_amount: الجزء الضائع/غير الموثّق — يُقيَّد مدين 1155 / دائن
    حساب العهدة، ويحتاج سببًا مكتوبًا؛ به تُقفل العهدة بدل تعليقها.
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
    shortage = _money(shortage_amount or ZERO)
    if shortage < 0:
        raise ValidationError("مبلغ العجز لا يمكن أن يكون سالبًا.")
    shortage_reason = (shortage_reason or "").strip()
    if shortage > 0 and not shortage_reason:
        raise ValidationError("سبب العجز مطلوب — العجز يُحمَّل على الموظف ذمةً مدينة (1155) ويحتاج تبريرًا مكتوبًا.")
    if shortage == 0 and shortage_reason:
        raise ValidationError("سبب العجز مذكور بلا مبلغ عجز — أدخل مبلغ العجز أو امحُ السبب.")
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
    if total_expenses == 0 and returned == 0 and shortage == 0:
        raise ValidationError("التسوية فارغة — أدخل سطور مصروفات أو مبلغًا مرتجعًا أو عجزًا محمّلًا.")

    remaining = locked.remaining_balance
    if returned + shortage > remaining:
        raise ValidationError(f"المرتجع ({returned}) مع العجز ({shortage}) يتجاوز المتبقي من العهدة ({remaining}).")
    # المصروفات الموثقة أولًا: تغطيتها من العهدة لا تتأخر لصالح العجز.
    # العجز يُحمَّل بحد المتبقي بعدها، فلا يُسجَّل عجز أكبر من الحقيقي
    # (كان min(... − shortage) يعطي العجز أولوية على المصروفات الموثقة).
    covered = min(total_expenses, remaining - returned)
    leftover = remaining - returned - covered
    if shortage > leftover:
        raise ValidationError(
            f"العجز ({shortage}) أكبر من المتبقي بعد المصروفات المغطاة والمرتجع ({leftover}) — "
            "راجع مبالغ التسوية؛ لا يُحمَّل على الموظف أكثر من المتبقي فعلًا."
        )
    payable = total_expenses - covered

    expense_journal = None
    if total_expenses > 0 or shortage > 0:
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
        if covered + shortage > 0:
            journal_lines.append(
                {
                    "account": resolve_tree_account(locked.company, CUSTODY_ROOT, locked.ledger_account),
                    "debit": ZERO,
                    # المغطى من العهدة + العجز المحمّل عليها: كلاهما يُخرج
                    # الرصيد الدائن لحساب العهدة فيُقفل الطرف.
                    "credit": covered + shortage,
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
        if shortage > 0:
            # العجز ذمة على الموظف: مدين 1155 / دائن حساب العهدة — فيُغلق
            # الطرف الدائن للعهدة ويبقى العجز ذمة قائمة على الموظف في 1155
            # (لا خصم تلقائي من المرتب: لا سجل سلفة مرتبط به بعد).
            journal_lines.append(
                {
                    "account": get_or_create_account(locked.company, EMPLOYEE_RECEIVABLE),
                    "debit": shortage,
                    "credit": ZERO,
                    "description": f"عجز عهدة {locked.employee.full_name_ar} — {shortage_reason}",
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
        shortage_amount=shortage,
        shortage_reason=shortage_reason,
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

    new_remaining = remaining - covered - returned - shortage
    locked.status = Custody.Status.CLOSED if new_remaining == 0 else Custody.Status.PARTIALLY_SETTLED
    locked.save(update_fields=["status"])
    log_action(
        user=created_by,
        company=locked.company,
        action="post",
        resource_type="custody_settlement",
        object_id=settlement.pk,
        label=f"تسوية عهدة {locked.employee.full_name_ar}",
        details={"covered": str(covered), "returned": str(returned), "shortage": str(shortage)},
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
    reversal_date = _reversal_date(reversal_date)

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
        transaction_date=_reversal_date(reversal_date),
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
