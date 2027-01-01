"""القيد الافتتاحي العام: أرصدة افتتاحية لكل الحسابات في قيد واحد.

التصميم (وقرار منع الازدواج):
- أرصدة الشركاء (1100 عملاء / 2000 مورّدون) لها قيود افتتاحية
  خاصة بها عند إنشاء العميل/المورّد (مدين 1100 / دائن 3100، ومدين
  3100 / دائن 2000) — لذلك تُستبعد من هذه الشاشة، وتُعرض
  مجاميعها كمعلومة للقراءة فقط.
- أرصدة الخزينة الافتتاحية (1000 نقدية / 1010 بنك، وأي حساب دليل
  مرتبط بحساب خزينة — مثل 1025 لبنك مخصص) لها قيد treasury_opening
  خاص عند إنشاء حساب الخزينة — لذلك تُستبعد من هذه الشاشة، وإلا
  تضاعف الرصيد. الاستبعاد بالكود الثابت للحسابات القياسية، وبالربط
  الفعلي لأي حساب خزينة قائم في الشركة.
- باقي الحسابات تُدخل في هذه الشاشة سطرًا لكل حساب (مدين أو
  دائن)، والواجهة تحسب سطر 3100 «رصيد افتتاحي» كفرق موازِن
  وتُرسله ضمن السطور؛ الخادم يرفض القيد إن لم يكن متوازنًا
  (مدين = دائن) أو إن لم يتضمن 3100.
- الحسابات الرقابية ذات الدفاتر الفرعية (1020 صندوق النثريات،
  1160 العهد) تُستبعد أيضًا: رصيدها الافتتاحي يُدخل من مستند
  الصندوق/العهدة، وإدخاله هنا يترك فرقًا معلقًا في حساب الرقابة.
- قيد افتتاحي واحد لكل نطاق: نطاق الفرع (فرع محدد) ونطاق
  الشركة (بلا فرع، للأصول/الالتزامات المشتركة مثل المقر) — لكل
  نطاق قيد واحد مرحّل بمصدر `opening_entry`، وقيد ثانٍ في النطاق
  نفسه يُرفض (يمكن عكس الأول بالقيد العادي ثم إدخال جديد).
  مجموع افتتاحيات الفروع + قيد الشركة = افتتاحي الشركة الكلي.
- القيد بلا فرع يظهر في ميزان «كل الفروع» فقط (ميزان فرع منفرد
  يستبعد القيود بلا فرع)؛ وقيد الفرع يظهر في ميزان فرعه وفي
  ميزان كل الفروع. الواجهة ترسل الفرع المختار في المنتقي.
"""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from django.db import models as dj_models
from django.db import transaction

from core.models import Period

from .models import ChartOfAccount, JournalEntry
from .services import opening_equity_account, post_journal

# حسابات مغطاة بتدفقات أخرى — ممنوعة في القيد الافتتاحي العام.
# 1120 (ذمم شركات التأمين) مستبعد كذلك (MED-M5): حساب رقابي لا يُقيَّد
# بلا مستند فرعي، ورصيده الافتتاحي يُدخل من «ذمم التأمين الافتتاحية»
# مربوطًا بمريض وشركة تأمين، وإلا صارت الذمة يتيمة لا تُحصَّل.
EXCLUDED_OPENING_CODES = {"1100", "2000", "1000", "1010", "1120"}


def excluded_opening_codes(company):
    """الأكواد الممنوعة في القيد العام: القياسية + الحسابات المربوطة لها.

    القوائم القياسية تبقى أساسًا (شركة على الدليل الافتراضي لا يتغيّر
    سلوكها)، ويُضاف كل حساب مربوط لدور منها — وإلا دخل رصيد ذمة أو خزينة
    إلى القيد العام من حساب مسمّى بكود مختلف فتُرحَّل مرتين. حساب الرصيد
    الافتتاحي (3100) **ليس** منها: هو سطر الموازنة المطلوب في القيد نفسه.
    """
    from .services import linked_account_code

    codes = set(EXCLUDED_OPENING_CODES)
    for field, fallback in (
        ("customer_control_account", "1100"),
        ("supplier_control_account", "2000"),
        ("insurance_receivable_account", "1120"),
    ):
        codes.add(linked_account_code(company, field, fallback))
    return codes


# حسابات رقابية لها دفتر فرعي بمستنداته (صندوق النثريات ١٠٢٠، العهد
# ١١٦٠): رصيدها الافتتاحي يُدخل من صندوقه/عهدته، وإدخاله هنا يترك
# الفرق معلقًا في حساب الرقابة بلا مستند يبرره كل السنوات.
CONTROL_SUBLEDGER_CODES = {"1020", "1160"}


def control_subledger_codes(company):
    """حسابات الرقابة ذات الدفتر الفرعي كما هي مربوطة لهذه الشركة.

    الأكواد القياسية تبقى أساسًا، ويُضاف الحساب المربوط لكل دور — وإلا دخل
    رصيد صندوق النثريات أو العهد إلى القيد العام من حساب مسمّى بكود مختلف.
    """
    from .services import linked_account_code

    codes = set(CONTROL_SUBLEDGER_CODES)
    codes.add(linked_account_code(company, "petty_cash_account", "1020"))
    codes.add(linked_account_code(company, "employee_custody_account", "1160"))
    return codes


def control_codes(company):
    """كودا حسابي المراقبة كما هما مربوطان لهذه الشركة (1100/2000 افتراضيًا).

    القيد الافتتاحي العام لا يمسّ ذمم العملاء/الموردين لأنها مغطاة
    بتدفقاتها. مع صيرورة الحسابين ربطًا، صار البديل المربوط مستبعدًا كذلك —
    وإلا تسلل رصيد الذمم إلى القيد العام من الحساب المخصص.
    """
    from .services import customer_control_account, supplier_control_account

    return {customer_control_account(company).code, supplier_control_account(company).code}


CENT = Decimal("0.01")


def treasury_linked_accounts(company):
    """حسابات الدليل المرتبطة بخزائن الشركة: {account_id: اسم الخزينة}.

    الافتتاحي العام لا يُدخل رصيد أي حساب منها — رصيدها يُرحَّل من
    شاشة الخزينة بقيد treasury_opening، وإدخالها هنا يضاعف الرصيد.
    """
    from treasury.models import TreasuryAccount

    return {
        ta.account_id: ta.name
        for ta in TreasuryAccount.objects.filter(company=company, account__isnull=False).select_related("account")
    }


def _active_opening_entry(company, branch=None):
    """القيد الافتتاحي الفعّال حاليًا أو None.

    قيد العكس يرث source_type، فمجرد وجود POSTED بمصدر
    opening_entry لا يعني افتتاحيًا قائمًا: بعد عكس الافتتاحي
    يصبح الأصل REVERSED وقيد العكس POSTED لكن المحصلة صفر
    ويجوز إدخال افتتاحي جديد؛ وبعد عكس العكس تعود المحصلة
    قائمة فيُرفض الجديد. الحسم بزوجية عمق سلسلة العكس من
    الجذر (reversal_of فارغ): عمق زوجي = قائم، فردي = ملغًى.
    """
    roots = JournalEntry.objects.filter(
        company=company,
        source_type="opening_entry",
        reversal_of__isnull=True,
        branch=branch if branch is not None else None,
    ).order_by("id")
    for root in roots:
        entry, depth = root, 0
        while True:
            nxt = JournalEntry.objects.filter(reversal_of=entry).order_by("id").first()
            if nxt is None:
                break
            entry, depth = nxt, depth + 1
        if entry.status == JournalEntry.Status.POSTED and depth % 2 == 0:
            return entry
    return None


def opening_entry_entries(company) -> list:
    """الافتتاحيات القائمة لكل نطاق: فرع أو بلا فرع (الشركة)."""
    from core.models import Branch

    names = {b.pk: b.name for b in Branch.objects.filter(company=company)}
    rows = []
    for branch_id in [None, *sorted(names)]:
        branch = None if branch_id is None else company.branches.filter(pk=branch_id).first()
        entry = _active_opening_entry(company, branch)
        if entry is None:
            continue
        rows.append(
            {
                "branch_id": branch_id,
                "branch_name": names.get(branch_id) if branch_id else None,
                "journal_number": entry.number,
                "journal_id": entry.pk,
            }
        )
    return rows


def opening_entry_status(company, branch=None, entry_date=None) -> dict:
    """حالة القيد الافتتاحي في نطاق (فرع أو الشركة) + المغطى بتدفقات أخرى.

    entry_date (اختياري): تاريخ القيد المختار في الشاشة — يُضاف له
    ``period_open`` و``period_name`` من **نفس** قاعدة الترحيل
    (``period_open_for``)، فيعرف المستخدم أن السنة مقفولة قبل الإرسال بدل
    أن يكتشفها من 400. بلا تاريخ: الرد كما كان بالحرف (توافق خلفي).
    """
    from partners.models import Customer, Supplier
    from treasury.models import TreasuryAccount

    entry = _active_opening_entry(company, branch)
    customers_total = Customer.objects.filter(company=company).aggregate(total=dj_models.Sum("opening_balance"))[
        "total"
    ] or Decimal("0")
    suppliers_total = Supplier.objects.filter(company=company).aggregate(total=dj_models.Sum("opening_balance"))[
        "total"
    ] or Decimal("0")
    treasury_total = TreasuryAccount.objects.filter(company=company).aggregate(total=dj_models.Sum("opening_balance"))[
        "total"
    ] or Decimal("0")
    linked_codes = {
        ta.account.code
        for ta in TreasuryAccount.objects.filter(company=company, account__isnull=False).select_related("account")
    }
    period_open = None
    period_name = None
    if entry_date is not None:
        from accounting.services import period_open_for

        if isinstance(entry_date, str):
            entry_date = date.fromisoformat(entry_date)
        period_open = period_open_for(company, entry_date)
        covering = (
            Period.objects.filter(
                fiscal_year__company=company,
                start_date__lte=entry_date,
                end_date__gte=entry_date,
            )
            .select_related("fiscal_year")
            .first()
        )
        period_name = covering.fiscal_year.name if covering is not None else None

    return {
        "already_posted": entry is not None,
        "journal_number": entry.number if entry else None,
        "journal_id": entry.pk if entry else None,
        "branch_id": entry.branch_id if entry else (branch.pk if branch is not None else None),
        "scope": "branch" if branch is not None else "company",
        "entries": opening_entry_entries(company),
        "branch_note_ar": "لكل فرع قيد افتتاحي مستقل، وقيود مشتركة واحدة بلا فرع (المقر) تظهر في ميزان كل الفروع فقط.",
        "period_open": period_open,
        "period_name": period_name,
        "excluded_codes": sorted(
            excluded_opening_codes(company) | control_subledger_codes(company) | linked_codes | control_codes(company)
        ),
        "covered": {
            "customers_opening": str(customers_total),
            "suppliers_opening": str(suppliers_total),
            "treasury_opening": str(treasury_total),
            "note_ar": "أرصدة العملاء والمورّدين والخزينة الافتتاحية "
            "مغطاة بتدفقاتها الخاصة ولا تُدخل هنا حتى لا "
            "تُرحَّل مرتين.",
        },
    }


@transaction.atomic
def post_opening_entry(company, lines, entry_date, user=None, branch=None) -> JournalEntry:
    """ترحيل القيد الافتتاحي العام (متوازن، يتضمن 3100، مرة واحدة).

    lines: قائمة {account (كائن أو كود), debit, credit} — تُقبل
    سطور 3100 ضمنها (فرق الموازنة الذي حسبته الواجهة).
    branch: اختياري — None يعني على مستوى الشركة (كل الفروع فقط).
    """
    scope_label = f"فرع «{branch.name}»" if branch is not None else "الشركة (بلا فرع)"
    # قفل صف الشركة قبل الفحص: طلبان متزامنان كانا يمرّان معًا فيُنشأ
    # قيدان افتتاحيان لنفس النطاق (لا قيد فريد على القيد الافتتاحي).
    type(company).objects.select_for_update().get(pk=company.pk)
    if _active_opening_entry(company, branch) is not None:
        raise ValueError(
            f"يوجد قيد افتتاحي مرحّل بالفعل لنطاق {scope_label} — اعكس القيد القديم أولًا "
            "إن أردت إدخال قيد افتتاحي جديد في النطاق نفسه."
        )
    if not lines:
        raise ValueError("القيد الافتتاحي يحتاج سطرًا واحدًا على الأقل.")
    total_debit = Decimal("0")
    total_credit = Decimal("0")
    has_equity = False
    prepared = []
    treasury_links = treasury_linked_accounts(company)
    # الأكواد الممنوعة في القيد العام تُحسب مرة واحدة قبل الطابور: قراءة
    # ربط المراقبة داخل الحلقة كانت تعيد استعلاماتها لكل سطر.
    blocked_codes = excluded_opening_codes(company) | control_codes(company)
    for index, raw in enumerate(lines, start=1):
        account = raw.get("account")
        if isinstance(account, str):
            account = ChartOfAccount.objects.filter(company=company, code=account).first()
            if account is None:
                raise ValueError(f"السطر {index}: الحساب {raw.get('account')} غير موجود.")
        if account is None:
            raise ValueError(f"السطر {index}: الحساب مطلوب — سطر بلا حساب لا يُرحَّل.")
        if account.company_id != company.pk:
            raise ValueError("الحساب لا ينتمي إلى الشركة.")
        treasury_name = treasury_links.get(account.pk)
        if treasury_name:
            raise ValueError(
                f"الحساب {account.code} ({account.name_ar}) هو حساب خزينة «{treasury_name}» — "
                "رصيده الافتتاحي يُدخل من شاشة الخزينة (رصيد افتتاحي لحساب الخزينة) لا من هنا، "
                "وإلا رُحّل الرصيد مرتين."
            )
        if account.code in control_subledger_codes(company):
            raise ValueError(
                f"الحساب {account.code} ({account.name_ar}) حساب رقابي له دفتر فرعي "
                "(صندوق نثريات / عهد) — رصيده الافتتاحي يُدخل من مستند الصندوق أو العهدة "
                "نفسه، لا من القيد الافتتاحي العام، وإلا رُحّل الفرق في حساب الرقابة بلا مستند."
            )
        if account.code in blocked_codes:
            raise ValueError(
                f"الحساب {account.code} ({account.name_ar}) مغطى بتدفق "
                "افتتاحي آخر (عميل/مورّد/خزينة/ذمم تأمين) — لا يُدخل في القيد "
                "الافتتاحي العام حتى لا يُرحَّل مرتين."
            )
        if account.kind in (ChartOfAccount.Kind.REVENUE, ChartOfAccount.Kind.EXPENSE):
            raise ValueError(
                f"الحساب {account.code} ({account.name_ar}) حساب "
                "إيراد/مصروف — الأرصدة الافتتاحية للميزانية فقط، "
                "ولا تُدخل حسابات قائمة الدخل في القيد الافتتاحي العام."
            )
        if account.pk == opening_equity_account(company).pk:
            has_equity = True
        # التقريب للقرش قبل جمع التوازن: جمع أرقام بأكثر من منزلتين ثم
        # تقريبها عند الحفظ كان يرحّل افتتاحيًا غير متوازن بقرش.
        debit = Decimal(str(raw.get("debit") or "0")).quantize(CENT, rounding=ROUND_HALF_UP)
        credit = Decimal(str(raw.get("credit") or "0")).quantize(CENT, rounding=ROUND_HALF_UP)
        if debit < 0 or credit < 0:
            raise ValueError("المبالغ لا يمكن أن تكون سالبة.")
        if debit == 0 and credit == 0:
            continue
        total_debit += debit
        total_credit += credit
        prepared.append({"account": account, "debit": debit, "credit": credit})
    if not prepared:
        raise ValueError("القيد الافتتاحي يحتاج سطرًا واحدًا على الأقل.")
    if total_debit <= 0 or total_debit != total_credit:
        raise ValueError(
            f"القيد الافتتاحي غير متوازن: مدين {total_debit} ≠ دائن {total_credit} — أدخل سطر 3100 بفرق الموازنة."
        )
    if not has_equity:
        raise ValueError("القيد الافتتاحي يجب أن يتضمن حساب 3100 «رصيد افتتاحي» كفرق موازِن.")
    return post_journal(
        company=company,
        entry_date=entry_date,
        description="قيد افتتاحي عام",
        lines=prepared,
        source_type="opening_entry",
        source_id="",
        created_by=user,
        branch=branch,
    )
