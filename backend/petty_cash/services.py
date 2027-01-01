"""خدمات صندوق النثريات — إنشاء الصندوق والمصروف والتسوية والجرد والتسليم.

قواعد محاسبية (موثقة هنا لأنها أحكام، لا مجرد كود):
- حساب الدليل الخاص بالصناديق هو 1020 «صندوق النثريات» (أصل)،
  يُنشأ تلقائيًا عند أول استخدام — بلا تعديل في دليل الحسابات
  الافتراضي، حتى تعمل الشركات القائمة أيضًا.
- التمويل: صرف من الخزينة (مدين 1020 / دائن حساب الخزينة).
- المصروف: يُرحَّل فورًا (مدين حساب المصروف / دائن 1020)،
  ويُرفض إن تجاوز رصيد الصندوق.
- التسوية: إعادة تعبئة فقط (مدين 1020 / دائن الخزينة) بمبلغ
  لا يتجاوز ما يلزم لإعادة الصندوق إلى المبلغ المعتمد.
- الجرد: الفرق يُرحَّل على حساب فروقات جرد النقدية 5790
  (عجز: مدين 5790 / دائن 1020؛ زيادة: مدين 1020 / دائن 5790)،
  لا على 5200 فروقات جرد المخزون ولا على 4200 إيرادات أخرى.
- الإغلاق: يُردّ المتبقي للخزينة أولًا (مدين الخزينة / دائن 1020).
- العكس بقيد عكسي أو حركة خزينة مقابلة — لا حذف أبدًا.
"""

import datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from accounting.models import JournalEntry
from cost_centers.services import assert_expense_cost_center
from accounting.services import cash_count_variance_account, post_journal, reverse_journal
from core.clock import today as clock_today, local_date
from audit.services import log_action
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction, reverse_treasury_transaction

from .models import (
    PettyCashCount,
    PettyCashCustodianHandover,
    PettyCashExpense,
    PettyCashFund,
    PettyCashSettlement,
)

ZERO = Decimal("0")


def settlement_active_as_of(settlement, as_of_date) -> bool:
    """تسوية نثريات فعّالة في تاريخ معيّن.

    عكس التسوية حركة خزينة مقابلة بتاريخها (لا قيد عكس مرتبط بها)، فتاريخ
    الفعّالية هو تاريخ حركة العكس: تسوية ٢٠ ديسمبر عُكست في يناير تبقى في
    رصيد ٣١ ديسمبر. تسوية معكوسة بلا حركة عكس مسجّلة لا يُعرف تاريخ عكسها،
    فتُعامل كملغاة من تاريخها — سلوك فلتر POSTED القديم نفسه.
    """
    if settlement.status == PettyCashSettlement.Status.POSTED:
        return True
    reversal = settlement.reversal_transaction
    if reversal is None:
        return False
    return reversal.transaction_date > as_of_date


def expense_active_as_of(expense, as_of_date, flips=None) -> bool:
    """مصروف نثريات فعّال في تاريخ معيّن: قيده العكسي المؤرخ هو الحكم.

    المصروف المعكوس كان فعّالًا حتى تاريخ عكس قيده، لا من تاريخ المصروف؛
    وإلا خرج مصروف ديسمبر من رصيد ٣١ ديسمبر حين يُعكس في يناير.
    """
    if expense.status == PettyCashExpense.Status.POSTED:
        return True
    if expense.journal_id is None:
        return False
    from accounting.services import entry_active_as_of, journal_reversal_flips

    if flips is None:
        flips = journal_reversal_flips([expense.journal_id])
    return entry_active_as_of(expense.journal_id, flips, as_of_date, entry_status=JournalEntry.Status.REVERSED)


def _money(value) -> Decimal:
    """مبلغ من إدخال المستخدم — بمنزلتين عشريتين، وبلا NaN/Infinity.

    Decimal("NaN") كان يُقبل ثم ترمي أول مقارنة InvalidOperation
    فتخرج 500، ومبلغ بثلاث منازل عشرية كان يُقرّب صامتًا.
    """
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError("المبلغ غير صحيح.") from exc
    if not amount.is_finite():
        raise ValidationError("المبلغ غير صحيح.")
    try:
        rounded = amount.quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValidationError("المبلغ غير صحيح.") from exc
    if rounded != amount:
        raise ValidationError("المبلغ بمنزلتين عشريتين على الأكثر.")
    return amount


def _parse_date(value):
    """تاريخ صريح من الطلب (نص ISO أو date) — None إن لم يُرسل."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValidationError("التاريخ غير صحيح.") from exc


def _petty_cash_account(company):
    """حساب 1020 «صندوق النثريات» — يُنشأ بالاسم الافتراضي إن لم يوجد.

    الحساب الموجود مسبقًا يُفحص: لو نوعه ليس أصلًا (مصروف/التزام)
    أو موقوفًا أو مرتبطًا بحساب خزينة، فاستخدامه يُفسد القيود
    والتدفقات النقدية بدل أن يُرفض بخطأ واضح.
    """
    from accounting.models import ChartOfAccount

    from treasury.models import TreasuryAccount

    # الحساب من ربط الشركة أولًا (1020 افتراضيًا) — الكود المحفور كان يفتح
    # الصندوق على حساب آخر أو ينشئ 1020 في دليل لا يعرفه.
    from accounting.services import petty_cash_account

    account = petty_cash_account(company)
    if account.kind != ChartOfAccount.Kind.ASSET:
        raise ValidationError(
            f"حساب {account.code} «{account.name_ar}» نوعه غير أصل — صندوق النثريات يحتاج حساب أصول (نقدية)."
        )
    if not account.is_active:
        raise ValidationError(f"حساب {account.code} «{account.name_ar}» موقوف — أعِد تنشيطه أو اربط حسابًا آخر.")
    if TreasuryAccount.objects.filter(company=company, account=account).exists():
        raise ValidationError(
            f"حساب {account.code} «{account.name_ar}» مرتبط بحساب خزينة — "
            "صندوق النثريات يحتاج حسابًا مستقلًا عن حسابات الخزينة."
        )
    return account


def _fund_branch_id(fund):
    """فرع الصندوق المحفوظ، وللصناديق القديمة: فرع حساب التمويل.

    الفرع يُحفظ على الصندوق عند إنشائه؛ الاعتماد على حساب التمويل
    وحده كان يجعل تغيير فرع الحساب لاحقًا ينقل تاريخ الصندوق كله
    إلى فرع آخر. الصندوق بلا فرع (قديم) يُقرأ من حساب التمويل كما
    كان.
    """
    if fund is None:
        return None
    if fund.branch_id is not None:
        return fund.branch_id
    if fund.funding_treasury_account_id is None:
        return None
    return fund.funding_treasury_account.branch_id


def _fund_branch(fund):
    """فرع الصندوق ككائن — يُمرَّر لقيد الترحيل (branch=).

    بلا تمريره تُرحَّل حركة الصندوق على مستوى الشركة (branch=NULL)
    بينما تمويله مسجّل على فرعه، فيفوت ميزان الفرع المصروف كله
    ويظل حساب 1020 في الفرع يزيد بلا مقابل.
    """
    if fund is None:
        return None
    if fund.branch_id is not None:
        return fund.branch
    if fund.funding_treasury_account_id is None:
        return None
    return fund.funding_treasury_account.branch


def _assert_count_date_valid(fund, count_date):
    """تاريخ الجرد داخل عمر الصندوق وبعد آخر جرد — ولا جردين في يوم.

    جرد بتاريخ قبل تمويل الصندوق يجعل المتوقع صفرًا فيتحول المبلغ
    المعدود كله إلى «زيادة جرد» دائن 5790 (إيراد وهمي)، وجرد بتاريخ
    قبل آخر جرد يقارن برصيد قديم فيولّد فرقًا وهميًا، وجردان في نفس
    اليوم يعطيان رصيدين لنفس اللحظة.
    """
    funding_date = None
    if fund.funding_transaction_id is not None:
        funding_date = fund.funding_transaction.transaction_date
    if funding_date is None:
        funding_date = local_date(fund.created_at)
    if count_date < funding_date:
        raise ValidationError(
            f"تاريخ الجرد ({count_date}) أقدم من تاريخ تمويل الصندوق ({funding_date}) — "
            "المتوقع في هذا التاريخ صفر فيظهر المبلغ المعدود كله زيادة جرد بلا أساس."
        )
    last = fund.counts.order_by("-count_date", "-pk").first()
    if last is not None and count_date < last.count_date:
        raise ValidationError(
            f"تاريخ الجرد ({count_date}) أقدم من آخر جرد للصندوق ({last.count_date}) — "
            "الجرد يُسجَّل بتسلسل تاريخي حتى لا يُقارن برصيد قديم."
        )
    # جرد واحد لكل يوم لكل صندوق؛ سطر الإغلاق نوع آخر فلا يحجب جرد اليوم.
    if fund.counts.filter(count_date=count_date, kind=PettyCashCount.Kind.COUNT).exists():
        raise ValidationError(f"يوجد جرد للصندوق بتاريخ {count_date} بالفعل — جرد واحد لكل يوم.")
    # جرد بتاريخ مستقبلي يقارن نقدًا عُدّ اليوم برصيد لم يتحقق بعد.
    if count_date > clock_today():
        raise ValidationError("تاريخ الجرد لا يكون في المستقبل.")


def assert_fund_in_branch(fund, branch, label="صندوق النثريات"):
    """صندوق فرع آخر خارج نطاق مستخدم محدود بفرع — يُرفض.

    branch=None تعني كل الفروع (مدير الشركة/صلاحية branch:all) فيمر
    الفحص كما كان. صندوق بحساب تمويل بلا فرع (قديم) يبقى متاحًا كما
    كان، تمامًا كحساب خزينة بلا فرع في بقية المسارات.
    """
    if branch is None or fund is None:
        return
    fund_branch = _fund_branch_id(fund)
    if fund_branch is not None and fund_branch != branch.pk:
        raise ValidationError(f"{label} تابع لفرع آخر خارج نطاقك.")


def _assert_treasury_on_fund_branch(fund, treasury_account):
    """حساب الخزينة على فرع الصندوق نفسه — إعادة تعبئة أو ردّ متبقٍ.

    حساب خزينة فرع آخر كان يرحّل حركة وقيدها على فرع الحساب بينما
    الصندوق وحركاته على فرع آخر، فتختل ميزانيتا الفرعين بحركة واحدة.
    الحساب بلا فرع (قديم) يبقى متاحًا كسائر مسارات الخزينة.
    """
    if treasury_account is None or treasury_account.branch_id is None:
        return
    fund_branch = _fund_branch_id(fund)
    if fund_branch is not None and treasury_account.branch_id != fund_branch:
        raise ValidationError("حساب الخزينة تابع لفرع آخر غير فرع الصندوق.")


def _assert_employee_on_fund_branch(fund, employee, label="الأمين الجديد"):
    """أمين الصندوق (عند التسليم) على فرع الصندوق نفسه."""
    if employee is None or employee.branch_id is None:
        return
    fund_branch = _fund_branch_id(fund)
    if fund_branch is not None and employee.branch_id != fund_branch:
        raise ValidationError(f"{label} تابع لفرع آخر غير فرع الصندوق.")


def _validate_treasury_account(company, treasury_account):
    if treasury_account is None:
        raise ValidationError("حساب الخزينة مطلوب.")
    if treasury_account.company_id != company.pk:
        raise ValidationError("حساب الخزينة لا يتبع الشركة.")
    if not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط.")


def _validate_expense_account(company, account):
    if account is None:
        raise ValidationError("حساب المصروف مطلوب.")
    if account.company_id != company.pk:
        raise ValidationError("حساب المصروف لا يتبع الشركة.")
    if account.kind != "expense":
        raise ValidationError(f"الحساب {account.code} ليس حساب مصروف — اختر حساب مصروفات (6xxx).")


@transaction.atomic
def create_fund(
    *,
    company,
    name,
    code,
    custodian,
    approved_amount,
    initial_funding_amount,
    funding_treasury_account,
    funding_date=None,
    created_by=None,
    branch=None,
) -> PettyCashFund:
    """إنشاء صندوق نثريات وتمويله الأولي من الخزينة.

    مدين 1020 / دائن حساب الخزينة — عبر حركة صرف خزينة.
    branch: نطاق المستخدم المحدود بفرع — أمين الصندوق وحساب التمويل
    على الفرع نفسه (فرع واحد للصندوق)؛ None تعني كل الفروع.
    """
    approved = _money(approved_amount)
    funding = _money(initial_funding_amount)
    if approved <= 0:
        raise ValidationError("المبلغ المعتمد يجب أن يكون أكبر من صفر.")
    if funding <= 0:
        raise ValidationError("التمويل الأولي يجب أن يكون أكبر من صفر.")
    if funding > approved:
        raise ValidationError(f"التمويل الأولي ({funding}) يتجاوز المبلغ المعتمد ({approved}).")
    if not (name or "").strip():
        raise ValidationError("اسم الصندوق مطلوب.")
    if not (code or "").strip():
        raise ValidationError("كود الصندوق مطلوب.")
    if custodian is None or custodian.company_id != company.pk:
        raise ValidationError("أمين الصندوق غير موجود في هذه الشركة.")
    if branch is not None and custodian.branch_id != branch.pk:
        raise ValidationError("أمين الصندوق تابع لفرع آخر خارج نطاقك.")
    _validate_treasury_account(company, funding_treasury_account)
    if funding_treasury_account.branch_id is not None and funding_treasury_account.branch_id != custodian.branch_id:
        raise ValidationError("حساب التمويل تابع لفرع آخر غير فرع أمين الصندوق.")
    if PettyCashFund.objects.filter(company=company, code=str(code).strip()).exists():
        raise ValidationError(f"يوجد صندوق بالكود {code} بالفعل في هذه الشركة.")
    funding_date = _parse_date(funding_date) or clock_today()
    # التمويل الأولي يخرج من الخزينة فورًا: تاريخ مستقبلي كان يُنقص
    # الصندوق الآن قبل موعده، وباقي مسارات النثريات ترفض المستقبل.
    if funding_date > clock_today():
        raise ValidationError("تاريخ التمويل الأولي لا يكون في المستقبل — سجّله بتاريخ التمويل الفعلي.")

    txn = post_treasury_transaction(
        company=company,
        treasury_account=funding_treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=funding,
        transaction_date=funding_date,
        description=f"تمويل صندوق نثريات {str(name).strip()}",
        counterpart_account=_petty_cash_account(company),
        created_by=created_by,
    )
    fund = PettyCashFund.objects.create(
        company=company,
        name=str(name).strip(),
        code=str(code).strip(),
        custodian=custodian,
        approved_amount=approved,
        initial_funding_amount=funding,
        funding_treasury_account=funding_treasury_account,
        branch=funding_treasury_account.branch,
        funding_transaction=txn,
        funding_journal=txn.journal_entry,
        created_by=created_by,
    )
    log_action(
        user=created_by,
        company=company,
        action="create",
        resource_type="petty_cash_fund",
        object_id=fund.pk,
        label=f"صندوق {fund.name}",
        details={"approved": str(approved), "funding": str(funding)},
    )
    return fund


@transaction.atomic
def cancel_fund_funding(fund, *, created_by=None, branch=None) -> PettyCashFund:
    """إلغاء تمويل صندوق أُنشئ بالخطأ: عكس حركة التمويل وقيدها ووسم الصندوق ملغى.

    التمويل الأولي حركة خزينة مملوكة لمستند، فعكسها من شاشة الخزينة مرفوض
    (يُوجَّه لشاشة المستند)، وكان الصندوق بلا مسار إلغاء: صندوق بمبلغ أو
    حساب تمويل أو أمين خطأ لا يُصحَّح إلا بإغلاق يرد المتبقي ويسجّل فرق
    جرد ويستهلك كود الصندوق.

    لا يُلغى تمويل صندوق عمل: أي مصروف أو تسوية أو جرد أو تسليم (حتى
    المعكوسة) يعني أن الصندوق دخل الخدمة، وتصحيحه بالمسارات القائمة.
    """
    locked = PettyCashFund.objects.select_for_update().select_related("funding_treasury_account").get(pk=fund.pk)
    assert_fund_in_branch(locked, branch)
    if locked.status != PettyCashFund.Status.ACTIVE:
        raise ValidationError("الصندوق غير نشط — لا يُلغى تمويله.")
    if locked.funding_transaction_id is None:
        raise ValidationError("الصندوق بلا حركة تمويل — لا شيء يُعكس.")
    # الحركات السارية وحدها تمنع الإلغاء: مصروف أو تسوية معكوسة يبقى في
    # السجل بحالة REVERSED، وعدّه كان يمنع إلغاء صندوق أُنشئ بالخطأ بعد أن
    # ينفّذ المستخدم ما تقوله الرسالة (اعكس المصروف/التسوية). الجرد والتسليم
    # بلا مسار عكس، فوجودهما يعني أن الصندوق عمل فعلًا.
    if (
        locked.expenses.exclude(status=PettyCashExpense.Status.REVERSED).exists()
        or locked.settlements.exclude(status=PettyCashSettlement.Status.REVERSED).exists()
        or locked.counts.exists()
        or locked.handovers.exists()
    ):
        raise ValidationError(
            "الصندوق عليه حركة (مصروف أو تسوية أو جرد أو تسليم) — لا يُلغى تمويله؛ صحّح بالإغلاق أو بالمسارات القائمة."
        )
    reverse_treasury_transaction(locked.funding_transaction, created_by=created_by, from_document=True)
    locked.status = PettyCashFund.Status.CANCELLED
    locked.cancelled_at = clock_today()
    locked.save(update_fields=["status", "cancelled_at"])
    log_action(
        user=created_by,
        company=locked.company,
        action="cancel",
        resource_type="petty_cash_fund",
        object_id=locked.pk,
        label=f"إلغاء تمويل صندوق {locked.name}",
        details={"funding": str(locked.initial_funding_amount)},
    )
    return locked


@transaction.atomic
def add_expense(
    fund,
    *,
    expense_account,
    amount,
    description,
    receipt_ref,
    expense_date=None,
    created_by=None,
    branch=None,
    cost_center=None,
) -> PettyCashExpense:
    """مصروف من الصندوق — يُرحَّل فورًا (مدين المصروف / دائن 1020).

    يُرفض المصروف إن تجاوز رصيد الصندوق الحالي.
    """
    locked = PettyCashFund.objects.select_for_update().select_related("funding_treasury_account").get(pk=fund.pk)
    assert_fund_in_branch(locked, branch)
    if locked.status != PettyCashFund.Status.ACTIVE:
        raise ValidationError("لا يمكن الصرف من صندوق مغلق.")
    _validate_expense_account(locked.company, expense_account)
    # بند ٨٧: مركز التكلفة اختياري، ومطلوب إذا كانت الشركة تعمل بمراكز
    # نشطة وكان حساب المصروف تحليليًا (6xxx).
    try:
        assert_expense_cost_center(locked.company, expense_account, cost_center, label="مصروف صندوق النثريات")
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    amount = _money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ المصروف يجب أن يكون أكبر من صفر.")
    if not (description or "").strip():
        raise ValidationError("بيان المصروف مطلوب.")
    if not (receipt_ref or "").strip():
        raise ValidationError("مرجع الإيصال / البيان مطلوب — به يُوثَّق الصرف من الصندوق.")
    receipt_ref = str(receipt_ref).strip()
    # مرجع الإيصال لا يتكرر داخل الصندوق بين المصروفات القائمة: نفس
    # الإيصال لو أُرسل مرتين كان يُسجّل مصروفين ويرحّل قيدين. المصروف
    # المعكوس مستثنى — إعادة إدخال مصروف عُكس خطأً بنفس المرجع مسموحة.
    if locked.expenses.filter(receipt_ref=receipt_ref).exclude(status=PettyCashExpense.Status.REVERSED).exists():
        raise ValidationError(f"مرجع الإيصال «{receipt_ref}» مسجّل بالفعل في هذا الصندوق.")
    expense_date = _parse_date(expense_date) or clock_today()
    if expense_date > clock_today():
        raise ValidationError("تاريخ المصروف لا يكون في المستقبل.")
    # كفاية الرصيد على تاريخ المصروف لا على رصيد اليوم: مصروف مؤرخ
    # قبل التمويل أو قبل إعادة تعبئة لاحقة كان يمر لأن الفحص على
    # الرصيد الحالي، فيطلع رصيد تاريخه سالبًا.
    balance = locked.balance_as_of(expense_date)
    if amount > balance:
        raise ValidationError(
            f"المصروف ({amount}) يتجاوز رصيد الصندوق في {expense_date} ({balance}) — أعد تعبئة الصندوق أولًا."
        )
    # مصروف بتاريخ قبل آخر جرد أو آخر تسوية: الجرد سجّل فرقًا محسوبًا
    # على رصيد لحظة الجرد، وإدخال مصروف قبله يغيّر ذلك الرصيد بأثر
    # رجعي فيصير الفرق المسجَّل بلا أساس و«المتوقع» في الجرد لا يطابق
    # الدفاتر. نفس قاعدة الجرد والتسوية: الحركة تُسجَّل بتسلسل تاريخي.
    last_count = locked.counts.order_by("-count_date", "-pk").first()
    if last_count is not None and expense_date < last_count.count_date:
        raise ValidationError(
            f"تاريخ المصروف ({expense_date}) أقدم من آخر جرد للصندوق ({last_count.count_date}) — "
            "سجّله بتاريخ الجرد أو بعده حتى لا يتغيّر رصيد جُرد بالفعل."
        )
    last_settlement = locked.settlements.order_by("-settlement_date", "-pk").first()
    if last_settlement is not None and expense_date < last_settlement.settlement_date:
        raise ValidationError(
            f"تاريخ المصروف ({expense_date}) أقدم من آخر تسوية للصندوق ({last_settlement.settlement_date}) — "
            "سجّله بتاريخ التسوية أو بعده."
        )
    # مصروف مؤرخ قبل جرد/تسوية لاحقة يمرّ من فحص تاريخه (الرصيد حينها
    # كافٍ) لكنه يجعل رصيد الصندوق الحالي سالبًا: عجز الجرد اللاحق
    # سُجّل بالفعل على النقد، فيُخصم المصروف مرة أخرى. الرصيد الحالي
    # هو ما يقابل 1020 في الأستاذ الآن، فلا يُسمح بإنزاله تحت الصفر.
    if amount > locked.current_balance:
        raise ValidationError(
            f"المصروف ({amount}) يتجاوز رصيد الصندوق الحالي ({locked.current_balance}) — "
            "المصروف مؤرخ قبل حركة لاحقة (جرد/تسوية) استهلكت الرصيد؛ أعد تعبئة الصندوق أولًا."
        )
    # المستند أولًا ثم قيده: source_id يشير للمصروف نفسه (كان يشير
    # للصندوق فتتشابه كل مصروفات الصندوق في مصدرها)، والقيد يُرحَّل
    # على فرع الصندوق لا على مستوى الشركة.
    expense = PettyCashExpense.objects.create(
        fund=locked,
        company=locked.company,
        expense_date=expense_date,
        description=str(description).strip(),
        expense_account=expense_account,
        amount=amount,
        receipt_ref=receipt_ref,
        cost_center=cost_center,
        created_by=created_by,
    )
    expense.journal = post_journal(
        company=locked.company,
        entry_date=expense_date,
        description=f"مصروف صندوق {locked.name} — {str(description).strip()}",
        lines=[
            {
                "account": expense_account,
                "debit": amount,
                "credit": ZERO,
                "description": str(receipt_ref).strip(),
                "cost_center": cost_center,
            },
            {
                "account": _petty_cash_account(locked.company),
                "debit": ZERO,
                "credit": amount,
                "description": f"مصروف صندوق {locked.name}",
            },
        ],
        source_type="petty_cash_expense",
        source_id=str(expense.pk),
        created_by=created_by,
        branch=_fund_branch(locked),
    )
    expense.save(update_fields=["journal"])
    log_action(
        user=created_by,
        company=locked.company,
        action="post",
        resource_type="petty_cash_expense",
        object_id=expense.pk,
        label=f"مصروف صندوق {locked.name}",
        details={"amount": str(amount)},
    )
    return expense


@transaction.atomic
def reverse_expense(expense_id, *, actor=None, branch=None, entry_date=None) -> PettyCashExpense:
    """عكس مصروف صندوق بقيد عكسي — يُستعاد رصيد الصندوق."""
    expense = PettyCashExpense.objects.select_for_update().select_related("fund").get(pk=expense_id)
    # صندوق مغلق ردّ متبقيه للخزينة: عكس مصروف بعده يعيد المبلغ
    # إلى 1020 بلا نقدية في الصندوق ولا طريقة لإعادة فتحه — يُرفض.
    fund = PettyCashFund.objects.select_for_update().select_related("funding_treasury_account").get(pk=expense.fund_id)
    assert_fund_in_branch(fund, branch)
    if fund.status != PettyCashFund.Status.ACTIVE:
        raise ValidationError("لا يمكن عكس مصروف صندوق مغلق؛ سجّل التسوية من الخزينة مباشرة.")
    # تجديد الصندوق بعد المصروف: التسوية حسبت الرصيد على أن المصروف قائم،
    # فعكسه بعدها يرفع الرصيد فوق المعتمد (قرار ٢٠/١٢). العكس الأأمن أن
    # يعكس المستخدم التجديد أولًا ثم المصروف.
    if fund.settlements.filter(
        status=PettyCashSettlement.Status.POSTED,
        settlement_date__gte=expense.expense_date,
    ).exists():
        raise ValidationError("الصندوق اتجدد بعد المصروف — اعكس التجديد الأول أو سجّل قيد تصحيح.")
    if expense.status != PettyCashExpense.Status.POSTED:
        raise ValidationError("هذا المصروف معكوس بالفعل.")
    if expense.journal is None or expense.journal.status != JournalEntry.Status.POSTED:
        raise ValidationError("المصروف بلا قيد مرحّل؛ راجع المستندات.")
    reverse_journal(expense.journal, created_by=actor, _document_reversal=True, entry_date=entry_date)
    expense.status = PettyCashExpense.Status.REVERSED
    expense.save(update_fields=["status"])
    log_action(
        user=actor,
        company=expense.company,
        action="reverse",
        resource_type="petty_cash_expense",
        object_id=expense.pk,
        label=f"مصروف صندوق {expense.fund.name}",
    )
    return expense


@transaction.atomic
def settle_fund(
    fund, *, replenishment_amount=None, treasury_account=None, settlement_date=None, created_by=None, branch=None
) -> PettyCashSettlement:
    """تسوية صندوق — إعادة تعبئة من الخزينة (مدين 1020 / دائن الخزينة).

    المبلغ الافتراضي: ما يلزم لإعادة الصندوق إلى المبلغ المعتمد.
    مبلغ صريح يجب أن يكون > 0 وألا يتجاوز ذلك الحد.
    """
    locked = PettyCashFund.objects.select_for_update().select_related("funding_treasury_account").get(pk=fund.pk)
    assert_fund_in_branch(locked, branch)
    if locked.status != PettyCashFund.Status.ACTIVE:
        raise ValidationError("لا يمكن تسوية صندوق مغلق.")
    needed = locked.replenishment_needed
    if needed <= 0:
        raise ValidationError("الصندوق ممتلئ بالفعل (رصيده يساوي المبلغ المعتمد) — لا شيء يُعاد تعبئته.")
    if replenishment_amount is None:
        amount = needed
    else:
        amount = _money(replenishment_amount)
        if amount <= 0:
            raise ValidationError("مبلغ إعادة التعبئة يجب أن يكون أكبر من صفر.")
        if amount > needed:
            raise ValidationError(
                f"إعادة التعبئة ({amount}) تتجاوز ما يلزم لإعادة الصندوق إلى المبلغ المعتمد ({needed})."
            )
    _validate_treasury_account(locked.company, treasury_account)
    _assert_treasury_on_fund_branch(locked, treasury_account)
    settlement_date = settlement_date or clock_today()
    if isinstance(settlement_date, str):
        settlement_date = _parse_date(settlement_date)
    if settlement_date is None:
        raise ValidationError("تاريخ التسوية غير صحيح (YYYY-MM-DD).")
    # تاريخ التسوية هو تاريخ خروج النقد من الخزينة: تسوية بتاريخ مستقبلي
    # كانت تُرحّل الآن وترفع رصيد الصندوق «اليوم» وتخفض ما يلزم إعادة
    # تعبئته قبل أن يحدث الصرف فعلًا.
    if settlement_date > clock_today():
        raise ValidationError("تاريخ التسوية لا يكون في المستقبل — سجّلها بتاريخ الصرف الفعلي.")
    funding_date = None
    if locked.funding_transaction_id is not None:
        funding_date = locked.funding_transaction.transaction_date
    if funding_date is None:
        funding_date = local_date(locked.created_at)
    if settlement_date < funding_date:
        raise ValidationError(f"تاريخ التسوية ({settlement_date}) أقدم من تاريخ تمويل الصندوق ({funding_date}).")
    # المبلغ المعتمد سقفٌ في كل تاريخ: ما يلزم لإعادة التعبئة يُحسب على رصيد
    # تاريخ التسوية لا على رصيد اليوم. تسوية مؤرخة قبل مصروفات لاحقة كانت
    # تُحسب على رصيد اليوم (بعد خصم تلك المصروفات) فترفع رصيد ذلك التاريخ
    # فوق المبلغ المعتمد — سقف الصندوق يُكسر بأثر رجعي بلا أي رفض.
    balance_on_date = locked.balance_as_of(settlement_date)
    needed_on_date = max(ZERO, locked.approved_amount - balance_on_date)
    if needed_on_date <= 0:
        raise ValidationError(
            f"الصندوق ممتلئ بالفعل بتاريخ {settlement_date} (رصيده حينها {balance_on_date} من المعتمد "
            f"{locked.approved_amount}) — لا شيء يُعاد تعبئته في هذا التاريخ."
        )
    if replenishment_amount is None and amount > needed_on_date:
        # المبلغ الافتراضي محسوب على رصيد اليوم؛ يُقصّ إلى ما يلزم في تاريخ
        # التسوية نفسه فلا تتجاوز إعادة التعبئة الرجعية السقف.
        amount = needed_on_date
    if amount > needed_on_date:
        raise ValidationError(
            f"إعادة التعبئة ({amount}) بتاريخ {settlement_date} تتجاوز ما يلزم لإعادة الصندوق إلى المبلغ "
            f"المعتمد حينها ({needed_on_date}) — الرصيد في ذلك التاريخ {balance_on_date}."
        )
    txn = post_treasury_transaction(
        company=locked.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=amount,
        transaction_date=settlement_date,
        description=f"إعادة تعبئة صندوق نثريات {locked.name}",
        counterpart_account=_petty_cash_account(locked.company),
        created_by=created_by,
    )
    settlement = PettyCashSettlement.objects.create(
        fund=locked,
        company=locked.company,
        settlement_date=settlement_date,
        replenishment_amount=amount,
        treasury_account=treasury_account,
        transaction=txn,
        created_by=created_by,
    )
    log_action(
        user=created_by,
        company=locked.company,
        action="post",
        resource_type="petty_cash_settlement",
        object_id=settlement.pk,
        label=f"تسوية صندوق {locked.name}",
        details={"replenishment": str(amount)},
    )
    return settlement


@transaction.atomic
def reverse_settlement(settlement_id, *, actor=None, branch=None) -> PettyCashSettlement:
    """عكس تسوية صندوق: حركة خزينة مقابلة (قبض) تعيد المبلغ للخزينة.

    يُرفض العكس إن كان رصيد الصندوق الحالي أقل من مبلغ إعادة التعبئة
    (صُرف جزء منها بعد التسوية) حتى لا يصير رصيد الصندوق سالبًا.
    يُقفل صف الصندوق قبل فحص الرصيد ويبقى مقفلًا حتى نهاية العكس،
    فيتسلسل مع الصرف والتسوية والجرد على الصندوق نفسه.
    """
    fund_id = PettyCashSettlement.objects.values_list("fund_id", flat=True).get(pk=settlement_id)
    locked_fund = PettyCashFund.objects.select_for_update().select_related("funding_treasury_account").get(pk=fund_id)
    assert_fund_in_branch(locked_fund, branch)
    settlement = (
        PettyCashSettlement.objects.select_for_update(of=("self",))
        .select_related("fund", "company", "transaction", "transaction__journal_entry")
        .get(pk=settlement_id)
    )
    if settlement.status != PettyCashSettlement.Status.POSTED:
        raise ValidationError("هذه التسوية معكوسة بالفعل.")
    txn = settlement.transaction
    if txn is None or txn.journal_entry is None or txn.journal_entry.status != JournalEntry.Status.POSTED:
        raise ValidationError("التسوية بلا حركة خزينة مرحّلة؛ راجع المستندات.")
    balance = locked_fund.current_balance
    if balance < settlement.replenishment_amount:
        raise ValidationError(
            f"رصيد الصندوق ({balance}) أقل من مبلغ إعادة التعبئة ({settlement.replenishment_amount}) "
            "— لا يمكن عكسها حتى يعود الرصيد كافيًا."
        )
    reversal_txn = post_treasury_transaction(
        company=settlement.company,
        treasury_account=txn.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=txn.amount,
        transaction_date=clock_today(),
        description=f"عكس إعادة تعبئة صندوق {settlement.fund.name}",
        counterpart_account=_petty_cash_account(settlement.company),
        created_by=actor,
    )
    settlement.status = PettyCashSettlement.Status.REVERSED
    settlement.reversal_transaction = reversal_txn
    settlement.save(update_fields=["status", "reversal_transaction"])
    log_action(
        user=actor,
        company=settlement.company,
        action="reverse",
        resource_type="petty_cash_settlement",
        object_id=settlement.pk,
        label=f"تسوية صندوق {settlement.fund.name}",
    )
    return settlement


@transaction.atomic
def count_fund(fund, *, counted_amount, count_date=None, notes="", created_by=None, branch=None) -> PettyCashCount:
    """جرد الصندوق: عدّ فعلي مقابل المتوقع، والفرق يُرحَّل فورًا.

    عجز: مدين 5790 فروقات جرد النقدية / دائن 1020.
    زيادة: مدين 1020 / دائن 5790 فروقات جرد النقدية.
    بلا فرق: سجل جرد فقط بلا قيد.
    """
    locked = PettyCashFund.objects.select_for_update().select_related("funding_treasury_account").get(pk=fund.pk)
    assert_fund_in_branch(locked, branch)
    if locked.status != PettyCashFund.Status.ACTIVE:
        raise ValidationError("لا يمكن جرد صندوق مغلق.")
    counted = _money(counted_amount)
    if counted < 0:
        raise ValidationError("المبلغ المعدود لا يمكن أن يكون سالبًا.")
    explicit_date = _parse_date(count_date)
    count_date = explicit_date or clock_today()
    _assert_count_date_valid(locked, count_date)
    # بتاريخ صريح: المتوقع كما في تاريخ الجرد — حركات بعده لا تدخل
    # المقارنة. بلا تاريخ: المتوقع هو الرصيد الحالي كله.
    expected = locked.balance_as_of(count_date) if explicit_date else locked.current_balance
    difference = counted - expected
    # عجز الجرد يُرحَّل بتاريخ الجرد، فجرد مؤرخ قبل حركات لاحقة يخصم عجزه من
    # الرصيد اليوم أيضًا: العجز الأكبر من الرصيد الحالي يعني أن حركات لاحقة
    # صرفت نقدًا عدّه الجرد ناقصًا أصلًا، فيصير 1020 دائنًا بلا نقد يقابله
    # (والرصيد السالب كان يُرفض عند الصرف والإغلاق، فلا يُقبل من الجرد).
    if difference < 0 and locked.current_balance + difference < 0:
        raise ValidationError(
            f"عجز الجرد ({-difference}) بتاريخ {count_date} أكبر من رصيد الصندوق الحالي "
            f"({locked.current_balance}) — حركات لاحقة صرفت من نقد عدّه هذا الجرد ناقصًا؛ "
            "صحّح حركات ما بعد تاريخ الجرد أو اردد النقد ثم أعد الجرد."
        )
    # المستند أولًا ثم قيده: source_id يشير للجرد نفسه (كان يشير
    # للصندوق)، والقيد يُرحَّل على فرع الصندوق.
    count = PettyCashCount.objects.create(
        fund=locked,
        company=locked.company,
        count_date=count_date,
        counted_amount=counted,
        expected_amount=expected,
        difference=difference,
        notes=(notes or "").strip(),
        created_by=created_by,
    )
    adjustment_journal = None
    if difference < 0:
        shortage = -difference
        adjustment_journal = post_journal(
            company=locked.company,
            entry_date=count_date,
            description=f"عجز جرد صندوق {locked.name} — {shortage}",
            lines=[
                {"account": cash_count_variance_account(locked.company), "debit": shortage, "credit": ZERO},
                {"account": _petty_cash_account(locked.company), "debit": ZERO, "credit": shortage},
            ],
            source_type="petty_cash_count",
            source_id=str(count.pk),
            created_by=created_by,
            branch=_fund_branch(locked),
        )
    elif difference > 0:
        adjustment_journal = post_journal(
            company=locked.company,
            entry_date=count_date,
            description=f"زيادة جرد صندوق {locked.name} — {difference}",
            lines=[
                {"account": _petty_cash_account(locked.company), "debit": difference, "credit": ZERO},
                {"account": cash_count_variance_account(locked.company), "debit": ZERO, "credit": difference},
            ],
            source_type="petty_cash_count",
            source_id=str(count.pk),
            created_by=created_by,
            branch=_fund_branch(locked),
        )
    if adjustment_journal is not None:
        count.adjustment_journal = adjustment_journal
        count.save(update_fields=["adjustment_journal"])
    log_action(
        user=created_by,
        company=locked.company,
        action="create",
        resource_type="petty_cash_count",
        object_id=count.pk,
        label=f"جرد صندوق {locked.name}",
        details={"counted": str(counted), "difference": str(difference)},
    )
    return count


@transaction.atomic
def handover_fund(
    fund, *, to_employee, counted_amount, handover_date=None, notes="", created_by=None, branch=None
) -> PettyCashCustodianHandover:
    """تسليم الصندوق من أمينه الحالي إلى أمين جديد، مع عدّ النقد.

    التسليم نفسه لا يرحّل قيدًا (الفرق — إن وُجد — يُسجَّل هنا ويُسوَّى
    بجرد مستقل)، لكنه ينقل أمانة الصندوق رسميًا.
    """
    locked = PettyCashFund.objects.select_for_update().select_related("funding_treasury_account").get(pk=fund.pk)
    assert_fund_in_branch(locked, branch)
    if locked.status != PettyCashFund.Status.ACTIVE:
        raise ValidationError("لا يمكن تسليم صندوق مغلق.")
    if to_employee is None or to_employee.company_id != locked.company_id:
        raise ValidationError("الأمين الجديد غير موجود في هذه الشركة.")
    _assert_employee_on_fund_branch(locked, to_employee)
    if to_employee.pk == locked.custodian_id:
        raise ValidationError("الأمين الجديد هو الأمين الحالي نفسه.")
    counted = _money(counted_amount)
    if counted < 0:
        raise ValidationError("المبلغ المعدود لا يمكن أن يكون سالبًا.")
    explicit_date = _parse_date(handover_date)
    handover_date = explicit_date or clock_today()
    if handover_date > clock_today():
        raise ValidationError("تاريخ التسليم لا يكون في المستقبل.")
    # بتاريخ صريح: المتوقع كما في تاريخ التسليم. بلا تاريخ: الرصيد الحالي.
    expected = locked.balance_as_of(handover_date) if explicit_date else locked.current_balance
    # خ-٤ / fix3-خ4: نفس حارس الجرد الرجعي على التسليم — عجز تسليم
    # مؤرخ قبل مصروفات لاحقة يُرحَّل بتاريخه فيخصم من الرصيد الحالي
    # أيضًا؛ عجز أكبر من الحالي يجعل الصندوق سالبًا وينقل الأمانة
    # بأثر رجعي (حركات لاحقة صرفت نقدًا عدّه التسليم ناقصًا أصلًا).
    difference = counted - expected
    if difference < 0 and locked.current_balance + difference < 0:
        raise ValidationError(
            f"عجز التسليم ({-difference}) بتاريخ {handover_date} أكبر من رصيد الصندوق الحالي "
            f"({locked.current_balance}) — حركات لاحقة صرفت من نقد عدّه هذا التسليم ناقصًا؛ "
            "صحّح حركات ما بعد تاريخ التسليم أو اردد النقد ثم أعد التسليم."
        )
    handover = PettyCashCustodianHandover.objects.create(
        fund=locked,
        company=locked.company,
        from_employee=locked.custodian,
        to_employee=to_employee,
        handover_date=handover_date,
        counted_amount=counted,
        expected_amount=expected,
        difference=counted - expected,
        notes=(notes or "").strip(),
        created_by=created_by,
    )
    # عجز/زيادة التسليم يُرحَّل فورًا بجرد مستقل (المسار الوحيد للفرق:
    # 5790 فروقات جرد النقدية مقابل 1020): بلا ترحيله كان الفرق يُسجَّل على
    # التسليم وحده ويختفي عند إغلاق الصندوق — يُردّ للخزينة متبقٍ أكبر من
    # النقد الموجود فعلًا ويبقى العجز بلا حساب.
    if handover.difference != 0:
        shortage = -handover.difference
        handover.adjustment_journal = post_journal(
            company=locked.company,
            entry_date=handover_date,
            description=(
                f"{'عجز' if shortage > 0 else 'زيادة'} تسليم صندوق {locked.name} — "
                f"من {locked.custodian.full_name_ar} إلى {to_employee.full_name_ar}"
            ),
            lines=(
                [
                    {"account": cash_count_variance_account(locked.company), "debit": shortage, "credit": ZERO},
                    {"account": _petty_cash_account(locked.company), "debit": ZERO, "credit": shortage},
                ]
                if shortage > 0
                else [
                    {"account": _petty_cash_account(locked.company), "debit": -shortage, "credit": ZERO},
                    {"account": cash_count_variance_account(locked.company), "debit": ZERO, "credit": -shortage},
                ]
            ),
            source_type="petty_cash_handover",
            source_id=str(handover.pk),
            created_by=created_by,
            branch=_fund_branch(locked),
        )
        handover.save(update_fields=["adjustment_journal"])
    locked.custodian = to_employee
    locked.save(update_fields=["custodian"])
    log_action(
        user=created_by,
        company=locked.company,
        action="create",
        resource_type="petty_cash_handover",
        object_id=handover.pk,
        label=f"تسليم صندوق {locked.name}",
        details={"to": to_employee.full_name_ar},
    )
    return handover


@transaction.atomic
def close_fund(fund, *, treasury_account=None, created_by=None, branch=None) -> PettyCashFund:
    """إغلاق صندوق: ردّ المتبقي نقدًا للخزينة (إن وُجد) ثم الإغلاق."""
    locked = PettyCashFund.objects.select_for_update().select_related("funding_treasury_account").get(pk=fund.pk)
    assert_fund_in_branch(locked, branch)
    if locked.status != PettyCashFund.Status.ACTIVE:
        raise ValidationError("الصندوق مغلق بالفعل.")
    remaining = locked.current_balance
    # رصيد سالب = 1020 مدين بلا نقد يقابله (مصروف/جرد سابق تجاوز النقد):
    # الإغلاق كان يتركه معلقًا في الأستاذ بلا صندوق. يُطلب تصحيحه أولًا.
    if remaining < 0:
        raise ValidationError(
            f"رصيد الصندوق سالب ({remaining}) — لا يُغلق صندوق برصيد سالب. صحّح الفرق (جرد أو تسوية) ثم أعد الإغلاق."
        )
    if remaining > 0:
        _validate_treasury_account(locked.company, treasury_account)
        _assert_treasury_on_fund_branch(locked, treasury_account)
        closing_txn = post_treasury_transaction(
            company=locked.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=remaining,
            transaction_date=clock_today(),
            description=f"ردّ متبقي صندوق نثريات {locked.name} عند الإغلاق",
            counterpart_account=_petty_cash_account(locked.company),
            created_by=created_by,
            journal_source_type="petty_cash_fund_close",
            journal_source_id=str(locked.pk),
        )
        # الحركة مربوطة بالصندوق: عكسها من شاشة الخزينة كان يردّ 1020 مدينًا
        # والصندوق مغلق برصيد صفر، فينفصل الحساب عن صندوقه بلا مسار. الربط
        # يجعل حارس المستندات يرفض عكسها ويوجّه لشاشة النثريات.
        locked.closing_transaction = closing_txn
        # المتبقي عاد للخزينة: سجّله كفرق جرد سالب حتى يظل رصيد
        # الصندوق المحسوب صفرًا بعد الإغلاق (ومطابقًا لـ 1020).
        PettyCashCount.objects.create(
            fund=locked,
            company=locked.company,
            # سطر إغلاق لا جرد: جرد اليوم (لو موجود) يبقى كما هو.
            kind=PettyCashCount.Kind.CLOSING,
            count_date=clock_today(),
            counted_amount=ZERO,
            expected_amount=remaining,
            difference=-remaining,
            notes="ردّ المتبقي للخزينة عند إغلاق الصندوق",
            created_by=created_by,
        )
    locked.status = PettyCashFund.Status.CLOSED
    locked.save(update_fields=["status", "closing_transaction"])
    log_action(
        user=created_by,
        company=locked.company,
        action="post",
        resource_type="petty_cash_fund",
        object_id=locked.pk,
        label=f"إغلاق صندوق {locked.name}",
        details={"returned": str(remaining)},
    )
    return locked


def petty_cash_ledger_summary(company) -> dict:
    """ملخص صناديق النثريات مقابل حساب 1020 في الدليل (بند ٢٢٨).

    أرصدة الصناديق تُحسب من مستنداتها (تمويل − مصروف + فروق)، ورصيد 1020
    يُقرأ من القيود الفعّالة. بلا هذا الملخص كان الفرق بين الاثنين لا
    يظهر في أي تقرير: صندوق رصيده 5,000 و1020 فيه 7,000 يمرّ صامتًا.
    الفرق يُعرض كما هو ولا يُخفى.
    """
    from django.db.models import Sum

    from accounting.models import ChartOfAccount
    from accounting.services import effective_journal_lines

    funds = PettyCashFund.objects.filter(company=company).select_related("custodian").order_by("code", "pk")
    rows = []
    total = ZERO
    for fund in funds:
        balance = fund.current_balance
        total += balance
        rows.append(
            {
                "fund": fund.pk,
                "code": fund.code,
                "name": fund.name,
                "custodian": fund.custodian_id,
                "custodian_name": fund.custodian.full_name_ar,
                "status": fund.status,
                "approved_amount": str(_money(fund.approved_amount)),
                "balance": str(balance),
            }
        )
    from accounting.services import petty_cash_account_code

    gl_code = petty_cash_account_code(company)
    account = ChartOfAccount.objects.filter(company=company, code=gl_code).first()
    gl_balance = ZERO
    if account is not None:
        agg = (
            effective_journal_lines(company).filter(account=account).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        )
        gl_balance = (agg["debit"] or ZERO) - (agg["credit"] or ZERO)
    return {
        "funds": rows,
        "funds_total": str(total),
        "gl_account_code": gl_code,
        "gl_balance": str(gl_balance),
        "difference": str(total - gl_balance),
        "reconciled": total == gl_balance,
    }
