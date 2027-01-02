"""خدمات الموارد البشرية: محرك احتساب المرتبات والترحيل والصرف والتسويات.

آلية البرنامج القديم نفسها (نفس ترتيب الاحتساب: تأمينات الموظف أولًا
فتخفض الوعاء الضريبي، ثم الضريبة، ثم حصة صاحب العمل؛ ونفس قواعد
الأيام المستحقة والإجازات بدون راتب والسلف)، بكود جديد.

الفروق المقصودة (الضبط):
- الضريبة لا تأتي من إعدادات مجموعة القواعد أبدًا، بل من إصدار جدول
  ضريبي مؤرخ السريان (TaxTableVersion) يُحلّ حسب بلد الشركة وتاريخ
  الدورة؛ وغياب الإصدار الساري = رفض بصوت عالٍ، لا احتساب صامت.
- بلد الشركة يختار الحزمة (مصر/السعودية)؛ السعودية بلا ضريبة دخل
  أصلًا، وGOSI بدلًا منها.
- العكس دائمًا بقيد/حركة عكسية موثقة، لا حذف صامت أبدًا.
"""

import calendar
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.db.models.functions import Least
from django.utils import timezone

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import (
    PAYROLL_EXPENSE_CODE,
    PAYROLL_PAYABLE_CODE,
    EFFECTIVE_STATUSES,
    accrued_expense_account,
    branch_line_q,
    employee_custody_account,
    employee_insurance_receivable_account,
    employer_insurance_expense_account,
    general_expense_account,
    get_or_create_account,
    insurance_payable_account,
    linked_account_code,
    insurance_payable_account_for_seeding,
    employee_loan_receivable_account_for_seeding,
    payroll_expense_account_for_seeding,
    payroll_payable_account_for_seeding,
    payroll_tax_payable_account_for_seeding,
    payroll_payable_account,
    payroll_tax_payable_account,
    post_journal,
    reverse_journal,
    reversal_document_date,
)
from audit.services import log_action
from core.clock import today as clock_today
from core.services import assert_not_self_approval
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import (
    EMPLOYEE_ORDER,
    AttendanceRecord,
    BonusLine,
    BonusRun,
    BusinessTrip,
    ComponentApplication,
    Employee,
    EmployeeBonus,
    EmployeeComponent,
    EmployeeDisciplinary,
    EmployeeLoan,
    EmployeeSalaryHistory,
    EndOfServiceSettlement,
    HolidayAllowanceLine,
    HolidayAllowanceRun,
    LeaveRequest,
    LoanInstallment,
    LoanRepayment,
    PayrollComponent,
    PayrollCycle,
    PayrollCyclePayment,
    PayrollLiabilitySettlement,
    PayrollPosting,
    PayrollResult,
    PayrollResultLine,
    PayrollRuleSet,
    PublicHoliday,
    RecruitmentCandidate,
    RecruitmentInterview,
    RecruitmentOffer,
    RecruitmentRequest,
    SalaryIncreaseDecision,
    SalaryIncreaseLine,
    SalaryIncreaseSkip,
    TaxTable,
    TaxTableVersion,
)
from .tax_data import (
    EGYPT_LAW_7_2024_BRACKET_GROUPS,
    EGYPT_LAW_7_2024_EXEMPTION,
    EGYPT_LAW_7_2024_VALID_FROM,
)

# أرقام البلد من حزمته في قاعدة البيانات (countries.services) — نفس الأسماء
# ونفس الأشكال التي كانت في hr.tax_packs، والمصدر صفوف مؤرَّخة لا ثوابت.
from countries.services import (
    contract_types_for_country,
    get_tax_pack,
    has_income_tax,
    insurance_entry_for_date,
    insurance_pack_version,
    insurance_uses_live_pack,
    insurance_valid_until,
    named_contract_type_codes,
    pack_insurance_config,
    payroll_rule,
)

CENT = Decimal("0.01")


def money(value):
    """تحويل القيمة إلى مبلغ عشري آمن للاستخدام في الحسابات المالية."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _assert_branch_scope(branch, *, employee=None, treasury_account=None):
    """فرع الموظف/حساب الخزينة خارج نطاق مستخدم محدود بفرع — يُرفض.

    branch=None تعني «كل الفروع» (مدير الشركة/branch:all) فتمر، كما في
    branch_from_request. الفحص هنا في الخدمة نفسها لا في الواجهة وحدها:
    صرف سلفة أو ترحيل تسوية أو حركة خزينة لا يمر على موظف أو حساب
    فرع آخر ولو عُرف رقمه. الحساب/الموظف بلا فرع (قديم) يمر كما يظهر
    في قوائم كل الفروع.
    """
    if branch is None:
        return
    if employee is not None and employee.branch_id not in (None, branch.pk):
        raise ValidationError("الموظف تابع لفرع آخر خارج نطاقك.")
    if treasury_account is not None and treasury_account.branch_id not in (None, branch.pk):
        raise ValidationError("حساب الخزينة تابع لفرع آخر خارج نطاقك.")


def _salary_for_date_from_history(history, employee, target_date):
    """salary_for_date على سجل راتب محمّل مسبقًا (HR-11) — نفس القواعد حرفيًا."""
    effective = [row for row in history if row.effective_date <= target_date]
    if effective:
        return effective[-1].new_salary
    first = history[0] if history else None
    return first.previous_salary if first else employee.basic_salary


def _salary_segments_for_period(history, employee, start, end):
    """فترات سريان الراتب داخل فترة الخدمة: [(من، إلى، الراتب الساري)].

    سجل الراتب قد يتغيّر أكثر من مرة في الشهر نفسه؛ كل فترة تأخذ
    راتبها الساري في أول يوم منها، فيُحتسب الشهر بأكثر من راتب بدل
    تطبيق راتب نهاية الدورة على الشهر كله.
    """
    if end < start:
        return []
    boundaries = sorted({row.effective_date for row in history if start < row.effective_date <= end})
    segments = []
    cursor = start
    for boundary in boundaries:
        seg_end = boundary - timedelta(days=1)
        if seg_end >= cursor:
            segments.append((cursor, seg_end))
        cursor = boundary
    if cursor <= end:
        segments.append((cursor, end))
    return [
        (seg_start, seg_end, _salary_for_date_from_history(history, employee, seg_start))
        for seg_start, seg_end in segments
    ]


def salary_for_date(employee, target_date):
    """استخراج الراتب الأساسي الساري للموظف في التاريخ المحدد."""
    history = employee.salary_history.filter(effective_date__lte=target_date).order_by("-effective_date", "-id").first()
    if history:
        return history.new_salary
    first = employee.salary_history.order_by("effective_date", "id").first()
    return first.previous_salary if first else employee.basic_salary


def _config_decimal(section, key):
    """قراءة قيمة عشرية من إعدادات القواعد — غيابها خطأ صريح."""
    if key not in section or section[key] in (None, ""):
        raise ValidationError(f"إعداد القاعدة القانونية ({key}) غير مكتمل.")
    try:
        return Decimal(str(section[key]))
    except Exception as exc:
        raise ValidationError(f"قيمة إعداد القاعدة القانونية ({key}) غير صحيحة.") from exc


def resolve_tax_config(country, on_date, company=None):
    """إعدادات ضريبة الدخل السارية لبلد في تاريخ معين.

    مصر: من الإصدار الساري للجدول (يرفض بصوت عالٍ إن لم يوجد).
    السعودية: None — لا ضريبة دخل على الرواتب.
    بلد بلا حزمة: رفض بصوت عالٍ.
    """
    pack = get_tax_pack(country)
    if not pack["has_income_tax"]:
        return None
    version = TaxTableVersion.effective_for(country, on_date, company=company)
    return version.tax_config()


def annual_taxable_base(monthly_base, exemption, one_off=Decimal("0")):
    """الوعاء السنوي الخاضع: (الشهري × 12) + المبالغ غير الدورية − الإعفاء،
    مقرّبًا لأقرب 10 جنيه لأسفل كما في حساب الضريبة الشهري."""
    annual = max(Decimal("0"), monthly_base * Decimal("12") + one_off - exemption)
    return (annual / Decimal("10")).to_integral_value(rounding=ROUND_DOWN) * Decimal("10")


def annual_income_tax(annual_taxable, tax):
    """الضريبة السنوية على وعاء سنوي: مجموعة الشرائح المناسبة للدخل إن وُجدت
    (قاعدة الـ600 ألف في مصر) وإلا الشرائح الأساسية. ترفض إعدادًا ناقصًا."""
    bracket_groups = tax.get("annual_bracket_groups")
    if isinstance(bracket_groups, list) and bracket_groups:
        selected_group = next(
            (
                group
                for group in bracket_groups
                if group.get("income_max") in (None, "") or annual_taxable <= Decimal(str(group["income_max"]))
            ),
            None,
        )
        brackets = selected_group.get("brackets") if selected_group else None
    else:
        brackets = tax.get("annual_brackets")
    if not isinstance(brackets, list) or not brackets:
        raise ValidationError("شرائح ضريبة المرتبات غير مكتملة أو لا تغطي الوعاء السنوي.")
    lower = Decimal("0")
    annual_tax = Decimal("0")
    has_open_ended_bracket = False
    covered = annual_taxable == 0
    for bracket in brackets:
        if not isinstance(bracket, dict) or "rate" not in bracket:
            raise ValidationError("تعريف شريحة الضريبة غير صحيح.")
        rate = Decimal(str(bracket["rate"]))
        if rate < 0 or rate > 100:
            raise ValidationError("نسبة شريحة الضريبة يجب أن تكون بين صفر و100.")
        upper_value = bracket.get("up_to")
        if upper_value in (None, ""):
            has_open_ended_bracket = True
            annual_tax += max(Decimal("0"), annual_taxable - lower) * rate / Decimal("100")
            break
        upper = Decimal(str(upper_value))
        if upper <= lower:
            raise ValidationError("حدود شرائح الضريبة يجب أن تكون تصاعدية.")
        annual_tax += max(Decimal("0"), min(annual_taxable, upper) - lower) * rate / Decimal("100")
        if annual_taxable <= upper:
            covered = True
            break
        lower = upper
    if not has_open_ended_bracket and not covered and annual_taxable > lower:
        raise ValidationError("شرائح الضريبة لا تغطي كامل الوعاء السنوي.")
    return annual_tax


def bonus_marginal_tax(monthly_base, prior_one_off, new_one_off, rule_configuration):
    """ضريبة مبلغ غير دوري (مكافأة) بالفرق السنوي في شهر الصرف.

    تُحسب الضريبة السنوية مرة على الوعاء العادي، ومرة أخرى على الوعاء نفسه
    مضافًا إليه المكافأة الجديدة (والمكافآت التي صُرفت له في دورات سابقة من
    نفس السنة المالية)، والفرق هو ما يُستقطع مرة واحدة. لا تُضرب المكافأة في
    12: مبلغ يُصرف مرة واحدة لا يُعامَل معاملة الأجر الشهري المتكرر.
    """
    tax = rule_configuration.get("tax") or {}
    if not tax:
        return Decimal("0.00")
    exemption = _config_decimal(tax, "annual_personal_exemption")
    without_new = annual_taxable_base(monthly_base, exemption, prior_one_off)
    with_new = annual_taxable_base(monthly_base, exemption, prior_one_off + new_one_off)
    return money(annual_income_tax(with_new, tax) - annual_income_tax(without_new, tax))


def clip_to_band(value, minimum, maximum=None):
    """قصّ قيمة على حد أدنى وأقصى — القاعدة الواحدة لكل أجور التأمينات.

    كانت مكتوبة يدويًا في أكثر من موضع (حصة صاحب العمل، الأساس التأميني
    للبند)، فأي تعديل على القاعدة كان لازم يتكرر في كل موضع. `maximum`
    صفر أو None = بلا حد أقصى. لو الأقصى أقل من الأدنى (إعداد خاطئ) تُعاد
    القيمة كما هي بدل قلب النتيجة.
    """
    value = Decimal(str(value or 0))
    minimum = Decimal(str(minimum or 0))
    if maximum in (None, "", 0, "0"):
        return max(value, minimum)
    maximum = Decimal(str(maximum))
    if maximum < minimum:
        return value
    return min(max(value, minimum), maximum)


def employer_insurance_amount(insurance, insurance_base, base_is_final=False):
    """حصة صاحب العمل مع فصل الأخطار المهنية عن المعاش/ساند.

    الأخطار (٢%) تُحسب على الأجر الفعلي بحد أدنى مستقل (400) لا بحد المعاش
    (1500)، فحد واحد للجميع كان يرفع الحصة على الأجور الصغيرة.

    `base_is_final=True`: الأساس أساس الفترة النهائي (مقسوم بالأيام ومقصوص
    لكل شريحة)، فلا يُقص أو يُرفع مرة أخرى — وإلا عاد الشهر الجزئي كاملًا.
    """
    minimum = Decimal(str(insurance.get("min_base") or 0))
    maximum = Decimal(str(insurance.get("max_base") or 0)) or Decimal("999999999")
    rate = Decimal(str(insurance.get("employer_rate") or 0))
    hazard_rate = Decimal(str(insurance.get("hazard_rate") or 0))
    if hazard_rate > rate:
        raise ValidationError("نسبة الأخطار المهنية لا تزيد عن نسبة صاحب العمل الكلية.")
    if base_is_final:
        base = insurance_base
        hazard_base = insurance_base
    else:
        base = clip_to_band(insurance_base, minimum, maximum)
        hazard_min = Decimal(str(insurance.get("hazard_min_base") or 0))
        hazard_max = Decimal(str(insurance.get("hazard_max_base") or 0)) or maximum
        hazard_base = clip_to_band(insurance_base, hazard_min, hazard_max)
    if hazard_rate <= 0:
        return base * rate / Decimal("100")
    return base * (rate - hazard_rate) / Decimal("100") + hazard_base * hazard_rate / Decimal("100")


def component_base_amount(component, *, basic_salary, earnings, insurance_wage, rule_configuration):
    """قيمة أساس الاحتساب المختار على البند.

    الأساسي، أو الأجر التأميني بعد تطبيق الحد الأدنى والأقصى، أو الأساسي
    مضافًا إليه البدلات المحسوبة قبله في نفس الدورة، أو إجمالي الاستحقاقات
    حتى لحظته. ترتيب البنود هو ترتيب الإسناد، فبند يعتمد على البدلات يرى
    ما حُسب قبله فقط — لا حلقة ولا اعتماد دائري.
    """
    base = getattr(component, "base", None) or "basic"
    if base == "insurance_wage":
        insurance = (rule_configuration or {}).get("insurance") or {}
        minimum = _config_decimal(insurance, "min_base")
        maximum = _config_decimal(insurance, "max_base")
        wage = insurance_wage or Decimal("0")
        if wage <= 0:
            return Decimal("0")
        return clip_to_band(wage, minimum, maximum)
    if base == "basic_plus_allowances":
        return basic_salary + max(Decimal("0"), earnings - basic_salary)
    if base == "gross":
        return earnings
    return basic_salary


def calculate_component(
    component,
    assigned_value,
    basic_salary,
    payable_days,
    overtime_hours,
    daily_divisor,
    friday_days,
    rule_configuration=None,
    taxable_base=None,
    insurance_base=None,
    base_amount=None,
    formula_values=None,
    insurance_base_final=False,
):
    """احتساب قيمة عنصر المرتب وفق نوعه وقواعده ومدخلاته.

    `insurance_base_final=True`: الأساس الممرَّر هو أساس الفترة النهائي بعد
    تناسب الأيام وقص كل شريحة على حدة، فلا يُقص مرة ثانية هنا. القص الثاني
    كان يرفع شهرًا جزئيًا (١٥ يومًا بأجر ٢٧٠٠) من ١٣٥٠ إلى الحد الأدنى ٢٧٠٠.
    """
    value = assigned_value if assigned_value is not None else component.default_value
    rule_configuration = rule_configuration or {}
    taxable_base = taxable_base if taxable_base is not None else basic_salary
    insurance_base = insurance_base if insurance_base is not None else basic_salary
    calc_base = base_amount if base_amount is not None else basic_salary
    if component.method == component.Method.FIXED:
        amount = value
    elif component.method == component.Method.PERCENT_BASIC:
        amount = calc_base * value / Decimal("100")
    elif component.method == component.Method.FORMULA:
        from .formula import evaluate_formula

        variables = {
            "basic": basic_salary,
            "insurance_wage": insurance_base,
            "base": calc_base,
            "allowances": max(Decimal("0"), (formula_values or {}).get("gross", basic_salary) - basic_salary),
            "gross": (formula_values or {}).get("gross", basic_salary),
            "days": Decimal(str(payable_days or 0)),
            "hours": Decimal(str(overtime_hours or 0)),
            "daily_rate": (basic_salary / daily_divisor) if daily_divisor else Decimal("0"),
            "friday_days": Decimal(str(friday_days or 0)),
            "value": value,
            "percent": value,
        }
        amount = evaluate_formula(component.formula, variables)
    elif component.method == component.Method.PER_DAY:
        amount = value * payable_days
    elif component.method == component.Method.PER_HOUR:
        amount = value * overtime_hours
    elif component.method == component.Method.FRIDAY_DOUBLE_DAY:
        amount = basic_salary / daily_divisor * Decimal("2") * friday_days
    elif component.method in (
        component.Method.EMPLOYEE_INSURANCE,
        component.Method.EMPLOYER_INSURANCE,
    ):
        insurance = rule_configuration.get("insurance") or {}
        minimum = _config_decimal(insurance, "min_base")
        maximum = _config_decimal(insurance, "max_base")
        rate_key = "employee_rate" if component.method == component.Method.EMPLOYEE_INSURANCE else "employer_rate"
        rate = _config_decimal(insurance, rate_key)
        if minimum < 0 or maximum < minimum or rate < 0 or rate > 100:
            raise ValidationError("إعدادات التأمينات غير صحيحة؛ راجع الحد الأدنى والأقصى والنسبة.")
        contribution_base = insurance_base if insurance_base_final else min(max(insurance_base, minimum), maximum)
        if component.method == component.Method.EMPLOYER_INSURANCE:
            amount = employer_insurance_amount(insurance, insurance_base, base_is_final=insurance_base_final)
        else:
            amount = contribution_base * rate / Decimal("100")
    elif component.method == component.Method.PROGRESSIVE_TAX:
        tax = rule_configuration.get("tax") or {}
        exemption = _config_decimal(tax, "annual_personal_exemption")
        if exemption < 0:
            raise ValidationError("الإعفاء الشخصي السنوي لا يمكن أن يكون سالبًا.")
        amount = annual_income_tax(annual_taxable_base(taxable_base, exemption), tax) / Decimal("12")
    else:
        amount = value
    return money(amount)


def _active_ruleset_configuration(company):
    """إعدادات مجموعة القواعد النشطة للشركة.

    للمتصل الذي لم يمرّر إعدادات مخزنة (شاشة أو تقرير): تُقرأ من مجموعة
    القواعد النشطة بدل إرجاع قاموس فاضي — القاموس الفاضي كان يعني صفر
    تأمينات بصمت لمن ينسى تمرير `stored`.
    """
    company_id = getattr(company, "pk", None)
    if company_id is None:
        return {}
    from .models import PayrollRuleSet

    rule_set = PayrollRuleSet.objects.filter(company_id=company_id, is_active=True).order_by("-effective_from").first()
    configuration = getattr(rule_set, "configuration", None)
    return configuration if isinstance(configuration, dict) else {}


def insurance_config_for(company, employee, on_date=None, stored=None):
    """إعدادات التأمينات التي يحسب بها المحرك لهذا الموظف في تاريخ.

    مصدر واحد لكل من يحسب أو يعرض حصة صاحب العمل: المحرك يقرأ الحزمة الحية
    حيث تكون هي المرجع (السعودية: الجنسية وشريحة المعاش)، وإلا فإعدادات
    الشركة المخزنة في مجموعة القواعد. أي شاشة تقرأ غير هذا المصدر تعرض
    رقمًا يخالف القسيمة.
    """
    if insurance_uses_live_pack(company.country):
        return pack_insurance_config(
            company.country,
            is_saudi_national=getattr(employee, "is_saudi_national", True),
            on_date=on_date,
            is_new_law=getattr(employee, "is_gosi_new_law", False),
        )
    configuration = stored if isinstance(stored, dict) else _active_ruleset_configuration(company)
    insurance = configuration.get("insurance") or {}
    if getattr(employee, "is_saudi_national", True) is False and configuration.get("insurance_expat"):
        return configuration.get("insurance_expat") or insurance
    # مصر-٥: الأرقام المخزنة نسخة من حزمة سنة بذرها. إن نزل في السجل
    # المؤرخ إصدار مؤكد أحدث من نسخة الشركة ويسري في تاريخ الدورة،
    # يقرأ المحرك الإصدار الساري لا النسخة القديمة — وإلا بقيت حدود
    # ٢٠٢٦ تُطبَّق على ٢٠٢٧ حتى بعد نزول أرقام ٢٠٢٧. نسخة بلا إصدار
    # مخزّن (إعداد يدوي) لا تُستبدل: لا دليل أنها نسخة حزمة أصلًا.
    stored_version = configuration.get("insurance_version")
    if stored_version and on_date is not None:
        try:
            entry, status = insurance_entry_for_date(company.country, on_date)
        except ValidationError:
            entry, status = None, None
        if status == "confirmed" and str(entry.get("valid_from") or "") > str(stored_version):
            return pack_insurance_config(company.country, on_date=on_date)
    return insurance


def _cycle_rule_configuration(cycle):
    """إعدادات القواعد التي تُحتسب بها الدورة: لقطتها المؤرخة، وإلا الحية.

    الدورة التي حُسبت مرة تُقرأ بلقطتها ولو تغيّرت مجموعة القواعد بعدها،
    فلا يعيد تعديلُ سقف التأمينات كتابةَ مبلغ دورة قائمة (بند ٢٢١).
    """
    snapshot = getattr(cycle, "rule_configuration_snapshot", None)
    if isinstance(snapshot, dict) and snapshot:
        return {key: value for key, value in snapshot.items() if key != "_snapshot"}
    rule_set = cycle.rule_set
    return rule_set.configuration if rule_set is not None and isinstance(rule_set.configuration, dict) else {}


def _snapshot_cycle_rule_configuration(cycle):
    """تثبيت لقطة إعدادات القواعد على الدورة عند أول احتساب (مرة واحدة)."""
    snapshot = getattr(cycle, "rule_configuration_snapshot", None)
    if isinstance(snapshot, dict) and snapshot:
        return False
    if cycle.rule_set is None:
        return False
    configuration = cycle.rule_set.configuration if isinstance(cycle.rule_set.configuration, dict) else {}
    cycle.rule_configuration_snapshot = {
        **configuration,
        "_snapshot": {
            "rule_set": cycle.rule_set_id,
            "effective_from": str(cycle.rule_set.effective_from),
            "insurance_version": configuration.get("insurance_version"),
        },
    }
    cycle.save(update_fields=("rule_configuration_snapshot", "updated_at"))
    return True


def _assert_insurance_numbers_configured(company, insurance):
    """حزمة البلد تعرّف تأمينات والمجموعة المخزَّنة بلا أرقام ← رفض صريح.

    الصفر الصامت هنا أخطر من الخصم الغلط: الشركة تصرف مرتبات بلا استقطاع
    وتكتشف بعد شهور. الرفض يسمّي الناقص ويوجّه إلى مجموعة القواعد. أما
    بلد حزمته تعرّف تأمينات بصفر مقصود (نسب صفرية)، فالأرقام موجودة
    (مفاتيح بقيم 0) ولا يُرفض شيء — الصفر المعلن ليس غيابًا.
    """
    if insurance:
        return
    from countries.models import PackInsuranceVersion
    from countries.services import active_pack

    pack = active_pack(company.country)
    if pack is None or not PackInsuranceVersion.objects.filter(pack=pack).exists():
        return
    raise ValidationError(
        "أرقام التأمينات غير مضبوطة لمجموعة قواعد الشركة: حزمة البلد تعرّف تأمينات، "
        "ومجموعة القواعد المخزَّنة بلا حد أدنى أو أقصى أو نسب. اضبط أرقام التأمينات "
        "في مجموعة القواعد (أو أنشئ مجموعة جديدة من حزمة البلد) قبل احتساب المرتبات."
    )


def _insurance_configuration_for(cycle, employee):
    """قواعد التأمينات لموظف في دورة — مصدر واحد لسطور INS-EMP/INS-EMPR
    وللإجماليات في كتلة الشهر الجزئي (كانت تقرأ configuration الخام فتعطي
    السعودي النسب الأساسية بدل شريحة المعاش والجنسية).

    لا تحلّ الضريبة: كتلة الشهر الجزئي تحتاج التأمينات وحدها.
    """
    rule_set = cycle.rule_set
    if rule_set is None:
        raise ValidationError("دورة المرتبات بلا مجموعة قواعد؛ اختر مجموعة قواعد سارية قبل الاحتساب.")
    # بند ٢٢١: اللقطة المؤرخة على الدورة أولًا؛ الإعدادات الحية للمجموعة
    # تُقرأ فقط لدورة لم تُحتسب بعد (بلا لقطة).
    configuration = _cycle_rule_configuration(cycle)
    insurance = insurance_config_for(cycle.company, employee, on_date=cycle.period_end, stored=configuration)
    _assert_insurance_numbers_configured(cycle.company, insurance)
    return insurance


def _rule_configuration_for(cycle, employee):
    """إعدادات الاحتساب لدورة وموظف: قواعد التأمينات + ضريبة الإصدار الساري.

    التأمينات من مجموعة قواعد الدورة؛ والضريبة من إصدار الجدول الساري
    على نهاية الفترة (مصر) — وغياب أي منهما رفض صريح قبل الاحتساب.
    """
    rule_set = cycle.rule_set
    if rule_set is None:
        raise ValidationError("دورة المرتبات بلا مجموعة قواعد؛ اختر مجموعة قواعد سارية قبل الاحتساب.")
    configuration = _cycle_rule_configuration(cycle).copy()
    configuration["insurance"] = _insurance_configuration_for(cycle, employee)
    if not has_income_tax(cycle.company.country):
        configuration["tax"] = None
    else:
        configuration["tax"] = resolve_tax_config(cycle.company.country, cycle.period_end, company=cycle.company)
    return configuration


def _models_q_end(start_date):
    return Q(effective_to__isnull=True) | Q(effective_to__gte=start_date)


def _payroll_results_snapshot(cycle) -> dict:
    """إجماليات نتائج الاحتساب الحالية — لمقارنة إعادة الاحتساب قبل/بعد."""
    totals = {
        "earnings": Decimal("0"),
        "employee_deductions": Decimal("0"),
        "employer_share": Decimal("0"),
        "net": Decimal("0"),
        "company_cost": Decimal("0"),
    }
    net_by_employee = {}
    rows = cycle.results.values(
        "employee__code",
        "earnings_total",
        "employee_deductions_total",
        "employer_share_total",
        "net_pay",
        "company_cost",
    )
    for row in rows:
        totals["earnings"] += row["earnings_total"]
        totals["employee_deductions"] += row["employee_deductions_total"]
        totals["employer_share"] += row["employer_share_total"]
        totals["net"] += row["net_pay"]
        totals["company_cost"] += row["company_cost"]
        net_by_employee[row["employee__code"]] = row["net_pay"]
    return {"employee_count": len(net_by_employee), "totals": totals, "net_by_employee": net_by_employee}


def _log_payroll_calculation(cycle, *, actor, previous, totals, net_by_employee) -> None:
    """أثر الاحتساب/إعادة الاحتساب: من، وامتى، والإجماليات قبل وبعد،
    وصافي المستحق لكل موظف تغيّر — فإعادة الاحتساب تغيّر النتائج قبل
    الترحيل مباشرة ولا يجوز أن تمر بلا أثر."""
    changed = []
    for code in sorted(set(previous["net_by_employee"]) | set(net_by_employee)):
        before_net = previous["net_by_employee"].get(code)
        after_net = net_by_employee.get(code)
        if before_net != after_net:
            changed.append(
                {
                    "employee": code,
                    "net_before": None if before_net is None else str(money(before_net)),
                    "net_after": None if after_net is None else str(money(after_net)),
                }
            )
    log_action(
        user=actor,
        company=cycle.company,
        action="recalculate" if previous["employee_count"] else "calculate",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة مرتبات {cycle.period_start} — {cycle.period_end}",
        details={
            "employees_before": previous["employee_count"],
            "employees_after": len(net_by_employee),
            "totals_before": {key: str(money(value)) for key, value in previous["totals"].items()},
            "totals_after": {key: str(money(value)) for key, value in totals.items()},
            "changed_employees": changed,
        },
    )


# الدورات التي «تحجز» بندًا ماليًا بمجرد احتسابها (قسط سلفة، رصيد ضريبة
# مرحّل): الترحيل ليس شرط الحجز، وإلا حمله أكثر من دورة فتضاعف الخصم.
_CLAIMING_CYCLE_STATUSES = (
    PayrollCycle.Status.CALCULATED,
    PayrollCycle.Status.REVIEW,
    PayrollCycle.Status.APPROVED,
    PayrollCycle.Status.POSTED,
    PayrollCycle.Status.PAID,
)


def _installments_deducted_in_posted_cycles(employee_ids, *, exclude_cycle=None):
    """معرّفات أقساط السلف المحجوزة في دورة أخرى (محسوبة أو ما بعدها).

    القسط يُخصم في أول دورة تحمله، ولا يُخصم في دورة ثانية: الحجز يبدأ
    من لحظة الاحتساب لا من الترحيل، وإلا حملت دورتان محسوبتان القسط
    نفسه ثم قيّد الترحيل دائن 1150 مرتين. استعلام واحد لكل موظفي
    الدورة (HR-11) لا استعلام لكل موظف.
    """
    lines = PayrollResultLine.objects.filter(
        result__employee_id__in=employee_ids,
        code_snapshot__startswith="LOAN-",
        result__cycle__status__in=_CLAIMING_CYCLE_STATUSES,
    ).select_related("result__cycle")
    if exclude_cycle is not None:
        lines = lines.exclude(result__cycle=exclude_cycle)
    return {
        (line.calculation_snapshot or {}).get("installment_id")
        for line in lines
        if (line.calculation_snapshot or {}).get("installment_id")
    }


def _prior_bonus_taxable(cycle, employee):
    """مجموع المكافآت الخاضعة للضريبة التي صُرفت لهذا الموظف في دورات مرحّلة
    سابقة داخل نفس السنة **الميلادية** — أساس حساب ضريبة المكافأة تراكميًا.

    تُقرأ من لقطة سطور النتائج (bonus_line_id) لا من الدورة نفسها، فتبقى
    صحيحة حتى لو تغيّر البند بعد ذلك؛ وتُستثنى الدورة الحالية لأن نتائجها
    تُمسح وتُعاد كتابتها.
    """
    # النافذة ميلادية كالتسوية السنوية (`annual_tax_adjustment`): نافذة السنة
    # المالية كانت تجمع مكافأة يناير مع مكافآت السنة المالية السابقة، فتصعد
    # شريحتها (٥٬٤٠٠ بدل ١٬٩٥٠) ثم تُردّ في التسوية السنوية.
    start, end = date(cycle.period_end.year, 1, 1), date(cycle.period_end.year, 12, 31)
    snapshots = (
        PayrollResultLine.objects.filter(
            result__employee=employee,
            result__cycle__company=cycle.company,
            result__cycle__status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
            result__cycle__period_start__gte=start,
            result__cycle__period_start__lte=end,
        )
        .exclude(result__cycle=cycle)
        .filter(calculation_snapshot__method__in=("bonus_run", "employee_bonus"))
        .values_list("calculation_snapshot", flat=True)
    )
    bonus_line_ids = [snap.get("bonus_line_id") for snap in snapshots if snap and snap.get("bonus_line_id")]
    # المكافأة الفردية (EmployeeBonus) لا بند لها ولا affects_taxable_base:
    # خاضعة للضريبة بطبيعتها، ومبلغها محفوظ في لقطة السطر.
    individual_total = sum(
        (
            Decimal(str(snap.get("amount") or "0"))
            for snap in snapshots
            if snap and snap.get("method") == "employee_bonus"
        ),
        Decimal("0"),
    )
    if not bonus_line_ids:
        return individual_total
    lines = BonusLine.objects.filter(pk__in=bonus_line_ids).select_related("run__component")
    return individual_total + sum(
        (line.amount for line in lines if line.run.component.affects_taxable_base), Decimal("0")
    )


class _PreviewRollback(Exception):
    """إشارة داخلية لإلغاء معاملة المعاينة — لا تُرفع خارج الدالة."""


def preview_payroll_cycle(cycle_id, actor=None):
    """معاينة احتساب دورة مرتبات بلا حفظ.

    تُشغّل نفس محرك الاحتساب (calculate_payroll_cycle) داخل معاملة تُلغى في
    النهاية، فالأرقام والقواعد هي نفسها بالحرف — لا نسخة ثانية من الحساب
    تختلف عنها مع الوقت — ولا يُكتب سطر نتيجة ولا تُقفل مكافأة ولا يُسجَّل
    تدقيق. تُستدعى على نفس حالات إعادة الاحتساب: مسودة أو محسوبة أو تحت
    المراجعة، أو معتمدة بلا ترحيل حالي.
    """
    payload = {}
    try:
        with transaction.atomic():
            calculate_payroll_cycle(cycle_id, actor=actor)
            cycle = PayrollCycle.objects.select_related("company").get(pk=cycle_id)
            rows = []
            totals = {
                "basic_salary": Decimal("0"),
                "earnings": Decimal("0"),
                "deductions": Decimal("0"),
                "net_pay": Decimal("0"),
                "company_cost": Decimal("0"),
            }
            for result in (
                PayrollResult.objects.filter(cycle=cycle)
                .select_related("employee")
                .prefetch_related("lines")
                .order_by(*EMPLOYEE_ORDER)
            ):
                rows.append(
                    {
                        "employee": result.employee_id,
                        "code": result.employee.code,
                        "name": result.employee.full_name_ar,
                        "basic_salary": str(result.basic_salary_snapshot),
                        "earnings": str(result.earnings_total),
                        "deductions": str(result.employee_deductions_total),
                        "net_pay": str(result.net_pay),
                        "company_cost": str(result.company_cost),
                        "lines": [
                            {
                                "code": line.code_snapshot,
                                "name": line.name_snapshot,
                                "kind": line.kind_snapshot,
                                "amount": str(line.amount),
                            }
                            for line in result.lines.all()
                        ],
                    }
                )
                totals["basic_salary"] += result.basic_salary_snapshot
                totals["earnings"] += result.earnings_total
                totals["deductions"] += result.employee_deductions_total
                totals["net_pay"] += result.net_pay
                totals["company_cost"] += result.company_cost
            payload = {
                "cycle": cycle.pk,
                "period_start": str(cycle.period_start),
                "period_end": str(cycle.period_end),
                "status": cycle.status,
                "employees": rows,
                "totals": {key: str(value) for key, value in totals.items()},
            }
            raise _PreviewRollback()
    except _PreviewRollback:
        return payload


ANNUAL_SETTLEMENT_CYCLE_STATUSES = (
    PayrollCycle.Status.APPROVED,
    PayrollCycle.Status.POSTED,
    PayrollCycle.Status.PAID,
)


def annual_settlement_year(cycle):
    """السنة الميلادية التي تُسوَّى ضريبيًا في هذه الدورة، أو None.

    الدورة التي **تحتوي ٣١/١٢** تسوّي تلك السنة. الشرط القديم كان
    `period_end.month == 12`، فدورة ١٥/١٢–١٤/١ كانت تُفلت من التسوية
    تمامًا: تُحسب ضريبة سنة كاملة على وعاء شهري مكافئ ولا تُصحَّح أبدًا،
    وكذلك أي شركة دوراتها لا تنتهي في ديسمبر.

    ولو مفيش دورة تغطي ٣١/١٢ (شركة بدأت في مارس مثلًا)، أول دورة في السنة
    الجديدة تسوّي السنة اللي فاتت — بشرط ألا تكون هناك دورة أقدم في نفس
    السنة، فالتسوية مرة واحدة في السنة.
    """
    for year in (cycle.period_start.year, cycle.period_end.year):
        if cycle.period_start <= date(year, 12, 31) <= cycle.period_end:
            return year
    previous_year = cycle.period_start.year - 1
    if (
        PayrollCycle.objects.filter(
            company_id=cycle.company_id,
            period_start__gte=date(cycle.period_start.year, 1, 1),
            period_start__lt=cycle.period_start,
        )
        .exclude(pk=cycle.pk)
        .exists()
    ):
        return None
    covered = (
        PayrollCycle.objects.filter(
            company_id=cycle.company_id,
            period_start__lte=date(previous_year, 12, 31),
            period_end__gte=date(previous_year, 12, 31),
            status__in=ANNUAL_SETTLEMENT_CYCLE_STATUSES,
        )
        .exclude(pk=cycle.pk)
        .exists()
    )
    if covered:
        return None
    # سنة مالهاش أي دورة = مفيش داتا تتسوّى؛ دورة أول تشغيل في يوليو ما
    # تسوّيش سنة فاضية قبلها (التسوية للاستحقاق المتراكم لا للفراغ).
    has_previous_activity = (
        PayrollCycle.objects.filter(
            company_id=cycle.company_id,
            period_end__gte=date(previous_year, 1, 1),
            period_end__lte=date(previous_year, 12, 31),
            status__in=ANNUAL_SETTLEMENT_CYCLE_STATUSES,
        )
        .exclude(pk=cycle.pk)
        .exists()
    )
    return previous_year if has_previous_activity else None


@transaction.atomic
def annual_tax_adjustment(
    cycle,
    employee,
    current_base,
    current_tax,
    tax_config,
    current_bonus_taxable=None,
    current_bonus_tax=None,
    year=None,
):
    """فرق التسوية الضريبية السنوية عن السنة **الميلادية** — None لو لا تسوية.

    الحساب الشهري يطبّق الشرائح على الوعاء السنوي المكافئ (الشهري × 12)،
    فموظف بدأ في ديسمبر تُخصم منه ضريبة سنة كاملة، ومن يأخذ مكافأة أو ينتهي
    في نصف السنة لا يُصحَّح له شيء. التسوية تقارن الضريبة السنوية على الوعاء
    التراكمي الفعلي بالمخصوم فعلًا. المصدر دورات **مرحّلة أو مصروفة** فقط.

    الوعاء السنوي = مجموع الأوعية الشهرية **+ مبالغ المكافآت الخاضعة** − الإعفاء.
    إغفال المكافأة كان يجعل الوعاء أقل من الوعاء الذي حُسبت عليه ضريبتها،
    فيردّ ديسمبر ضريبة المكافأة كاملة كل سنة (عجز ٣٤٬٦٢٠٫٧٥ على موظف واحد
    في خمس سنوات). ضريبة المكافأة تُحسب بالفرق السنوي داخل وعاء يشملها،
    فالتسوية يجب أن تقيس الوعاء نفسه.
    """
    # السنة المسوّاة: سنة الدورة اللي تحتوي ٣١/١٢ (annual_settlement_year)،
    # لا سنة period_end — دورة ١٥/١٢–١٤/١ تنتهي في السنة الجديدة.
    year = int(year or cycle.period_end.year)
    year_start = date(year, 1, 1)
    year_end = date(year, 12, 31)
    if not tax_config:
        return None
    if (
        PayrollResult.objects.filter(
            cycle__company=cycle.company,
            cycle__period_end__range=(year_start, year_end),
            cycle__period_end__lt=cycle.period_start,
            cycle__status__in=(
                PayrollCycle.Status.CALCULATED,
                PayrollCycle.Status.DRAFT,
                PayrollCycle.Status.APPROVED,
                PayrollCycle.Status.REVIEW,
            ),
            employee=employee,
        )
        .exclude(cycle=cycle)
        .exists()
    ):
        raise ValidationError(
            "لهذا الموظف دورة مرتبات غير مرحّلة في نفس السنة الميلادية: "
            "احسبها واعتمدها ورحّلها، أو احذفها، قبل التسوية الضريبية السنوية — التسوية على أرقام مرحلة فقط."
        )
    # كل أكواد الضريبة في السنة بإشارتها: TAX وTAX-BONUS وTAX-SETTLE.
    prior_lines = (
        PayrollResultLine.objects.filter(
            result__employee=employee,
            result__cycle__company=cycle.company,
            result__cycle__period_end__range=(year_start, year_end),
            result__cycle__status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
            code_snapshot__startswith="TAX",
        )
        .exclude(result__cycle=cycle)
        .only("amount", "calculation_snapshot", "kind_snapshot", "code_snapshot")
    )
    prior_base = Decimal("0")
    prior_tax = Decimal("0")
    for line in prior_lines:
        amount = Decimal(str(line.amount or 0))
        snapshot = line.calculation_snapshot or {}
        carry_year = snapshot.get("carry_origin_year")
        if line.code_snapshot == "TAX-SETTLE-CARRY" and carry_year is not None and str(carry_year) != str(year):
            # رصيد تسوية سنة سابقة يُخصم في دورة لاحقة: ليس ضريبة مدفوعة عن
            # هذه السنة، وعدّه مدفوعًا كان يردّه في تسوية ديسمبر التالية.
            continue
        prior_tax += -amount if line.kind_snapshot == "earning" else amount
        if line.code_snapshot == "TAX":
            prior_base += Decimal(str(snapshot.get("taxable_base") or 0))
        elif line.code_snapshot.endswith("-BONUS"):
            # مبلغ المكافأة الخاضع نفسه — ضريبته محسوبة عليه بالفرق السنوي،
            # فالوعاء السنوي لازم يضمه وإلا رجعت التسوية الضريبة كاملة.
            prior_base += Decimal(str(snapshot.get("bonus_taxable") or 0))
    exemption = _config_decimal(tax_config, "annual_personal_exemption")
    current_bonus = Decimal(str(current_bonus_taxable or 0))
    annual_base = max(Decimal("0"), prior_base + current_base + current_bonus - exemption)
    annual_base = (annual_base / Decimal("10")).to_integral_value(rounding=ROUND_DOWN) * Decimal("10")
    due = annual_income_tax(annual_base, tax_config)
    # ضريبة مكافأة الدورة الحالية (TAX-BONUS) خُصمت فعلًا في هذه الدورة:
    # إغفالها يجعل المخصوم بلا ضريبة المكافأة والوعاء بها، فتُخصم مرتين
    # (مكافأة ديسمبر ٦٠٬٠٠٠ على وعاء ٣٠٬٠٠٠: خصم زائد ١٣٬٥٠٠).
    paid = prior_tax + current_tax + Decimal(str(current_bonus_tax or 0))
    adjustment = money(due - paid)
    return adjustment if adjustment != 0 else None


@transaction.atomic
def calculate_payroll_cycle(cycle_id, actor=None, confirm_carried_forward_insurance=False):
    """احتساب دورة المرتبات ومكوناتها واستقطاعاتها للموظفين المشمولين.

    معاملة واحدة: خطأ في موظف واحد (إعداد تأمينات ناقص) يُلغي الدورة كلها،
    فلا تبقى سطور نتيجة لبقية الموظفين ولا أثر جزئي — سواء نُودي من الـAPI
    أو من أمر إدارة أو مباشرة.

    `confirm_carried_forward_insurance`: تأكيد صريح من المستخدم أن دورة
    بعد آخر إصدار مؤكد لأرقام التأمينات تُحتسب بأرقام السنة السابقة
    (carried_forward). الحساب لا يتوقف بلا التأكيد (قرار ٢٠/١٢/٢٠٢٦:
    إيقاف الرواتب أول يناير ضرر أكبر)، لكن التأكيد يُسجَّل في التدقيق
    وحالة الحزمة ترجع في النتيجة — لا تمرّ صامتة ولا تُقرّ ضمنيًا.
    """
    cycle = PayrollCycle.objects.select_for_update(of=("self",)).select_related("company", "rule_set").get(pk=cycle_id)
    # إعادة احتساب المعتمدة مسموحة ما دام لا ترحيل حالي: عكس الترحيل يرجّع
    # الدورة «معتمدة»، وبدون هذه السماحة كان تصحيح دورة سابقة مستحيلًا
    # (الحارس الزمني يطلب اعكس الأحدث، والأحدث لا يُعاد احتسابه).
    approved_without_posting = (
        cycle.status == PayrollCycle.Status.APPROVED and not cycle.postings.filter(is_current=True).exists()
    )
    if (
        cycle.status
        not in (
            PayrollCycle.Status.DRAFT,
            PayrollCycle.Status.CALCULATED,
            PayrollCycle.Status.REVIEW,
        )
        and not approved_without_posting
    ):
        raise ValidationError("لا يمكن إعادة احتساب دورة معتمدة أو مرحلة أو مصروفة؛ اعكس ترحيلها أولًا.")
    if approved_without_posting:
        cycle.status = PayrollCycle.Status.CALCULATED
        cycle.approved_by = None
        cycle.approved_at = None
        cycle.save(update_fields=("status", "approved_by", "approved_at", "updated_at"))
        log_action(
            user=actor,
            company=cycle.company,
            action="update",
            resource_type="payroll_cycle",
            object_id=cycle.pk,
            label=f"دورة مرتبات {cycle.period_start} — {cycle.period_end}",
            details={"event": "payroll_recalculated_after_approval"},
        )
    if cycle.rule_set_id:
        if not cycle.rule_set.is_active or cycle.rule_set.country != cycle.company.country:
            raise ValidationError("مجموعة القواعد غير نشطة أو لا تطابق بلد الشركة.")
        if not has_income_tax(cycle.company.country) and (cycle.rule_set.configuration or {}).get("tax"):
            raise ValidationError("لا يجوز تطبيق ضريبة دخل على رواتب الموظفين في السعودية؛ راجع إعدادات GOSI.")
        if cycle.rule_set.effective_from > cycle.period_start or (
            cycle.rule_set.effective_to and cycle.rule_set.effective_to < cycle.period_end
        ):
            raise ValidationError("مجموعة القواعد لا تغطي كامل فترة المرتبات.")
        # أول احتساب يثبّت إعدادات القواعد على الدورة؛ إعادة الاحتساب
        # بعد تعديل المجموعة لا تغيّر مبلغ دورة حُسبت من قبل.
        _snapshot_cycle_rule_configuration(cycle)
    if (
        PayrollCycle.objects.filter(
            company=cycle.company,
            period_start__lte=cycle.period_end,
            period_end__gte=cycle.period_start,
        )
        .exclude(pk=cycle.pk)
        .exists()
    ):
        raise ValidationError("توجد دورة مرتبات أخرى تتداخل مع هذه الفترة؛ راجع الدورات قبل الاحتساب.")
    active_employee = (
        Q(
            status__in=(
                Employee.Status.ACTIVE,
                Employee.Status.LEAVE,
                Employee.Status.UNPAID_LEAVE,
            )
        )
        & ~Q(
            employment_status__in=(
                Employee.EmploymentStatus.RESIGNED,
                Employee.EmploymentStatus.RETIRED,
            )
        )
        & (Q(termination_date__isnull=True) | Q(termination_date__gte=cycle.period_start))
        & (Q(pension_date__isnull=True) | Q(pension_date__gte=cycle.period_start))
    )
    no_exit_date_before_period = (Q(termination_date__isnull=True) | Q(termination_date__gte=cycle.period_start)) & (
        Q(pension_date__isnull=True) | Q(pension_date__gte=cycle.period_start)
    )
    resigned_in_period = (
        (Q(status=Employee.Status.RESIGNED) | Q(employment_status=Employee.EmploymentStatus.RESIGNED))
        & Q(termination_date__gte=cycle.period_start)
        & no_exit_date_before_period
    )
    retired_in_period = (
        (Q(status=Employee.Status.RETIRED) | Q(employment_status=Employee.EmploymentStatus.RETIRED))
        & (
            Q(pension_date__gte=cycle.period_start)
            | Q(pension_date__isnull=True, termination_date__gte=cycle.period_start)
        )
        & no_exit_date_before_period
    )
    employees = (
        Employee.objects.filter(
            company=cycle.company,
            hire_date__lte=cycle.period_end,
        )
        .filter(active_employee | resigned_in_period | retired_in_period)
        .select_related(
            "currency",
            "branch",
            "department",
        )
    )
    # الأحداث التأمينية المستحقة تُطبَّق قبل الاحتساب: حدث «إيقاف/تعديل أجر»
    # حلّ تاريخه بعد آخر قراءة للملف كان يبقى غير مطبَّق، فيُحتسب الشهر
    # بتأمينات على موظف موقوف أو بأجر تأميني قديم. القراءة بتاريخ نهاية
    # الفترة لا بتاريخ اليوم: إعادة احتساب شهر قديم تُعيد حالته وقتها.
    #
    # الاستثناء الوحيد «إنهاء الاشتراك» المستقبلي: لا يقلب ملف الموظف
    # اليوم ولا يصفّر شهرًا لم يحل (حارس HR-16 داخل sync_insurance_state
    # نفسه). أما الإيقاف/تعديل الأجر المستحق داخل الدورة فيُطبَّق عند
    # احتسابها ولو كان تاريخه بعد اليوم (بند ٥/٢): قطع المزامنة عند
    # اليوم كان يترك الموظف مؤمَّنًا بأجر قديم في دورة الشهر التالي.
    for employee in employees:
        # إجازات-٤/سعودية-٤: الحالة المؤرخة تُقرأ في الذاكرة فقط حتى
        # نهاية الفترة (بند ٥/٢: إيقاف/تعديل أجر داخل الدورة يسري ولو
        # بعد اليوم، وإنهاء مستقبلي وحده مستثنى HR-16 داخل القراءة).
        # sync_insurance_state كانت تكتب على ملف الموظف، فإعادة احتساب
        # ديسمبر ٢٠٢١ في ٢٠٢٦ تعيد الملف لحالة ٢٠٢١ حتى عملية لاحقة.
        # تطبيق الأحداث المستحقة على الملف شغل أمر الإدارة
        # apply_due_insurance_events، لا الاحتساب.
        apply_insurance_state_as_of(employee, cycle.period_end, actor=actor)
    # إعادة الاحتساب تمسح النتائج السابقة: تُقرأ إجمالياتها أولًا ليظهر
    # في سجل التدقيق ما تغيّر بالضبط.
    previous = _payroll_results_snapshot(cycle)
    PayrollResultLine.objects.filter(result__cycle=cycle).delete()
    cycle.results.all().delete()
    totals = {
        "earnings": Decimal("0"),
        "employee_deductions": Decimal("0"),
        "employer_share": Decimal("0"),
        "net": Decimal("0"),
        "company_cost": Decimal("0"),
    }
    # HR-11: كل ما تحتاجه الحلقة يُقرأ مسبقًا على مستوى الدورة كلها —
    # استعلام واحد لكل نوع بدل استعلام لكل موظف (N+1).
    employee_ids = [employee.pk for employee in employees]
    assignments_by_employee = _cycle_assignments(cycle, employee_ids)
    # موظف مؤمَّن عليه **بلا أي صف إسناد** لبند تأمينات نظامي: يُسند الآن
    # بدل إيقاف الدورة برسالة لا يملك المستخدم طريقًا لتنفيذها (شركة أُنشئت
    # قبل زرع البنود النظامية، أو علامة «خاضع للتأمينات» عُلِّمت قبل وجود
    # سينك التعليم). لا يمسّ صفًا قائمًا: الموقوف أو المنتهي قرار مستخدم
    # ويظل الحارس يوقف الدورة عليه.
    if _heal_missing_statutory_assignments(cycle, employees, actor=actor):
        assignments_by_employee = _cycle_assignments(cycle, employee_ids)
    attendance_by_employee = {}
    for record in AttendanceRecord.objects.filter(
        employee_id__in=employee_ids,
        work_date__range=(cycle.period_start, cycle.period_end),
    ):
        attendance_by_employee.setdefault(record.employee_id, []).append(record)
    approved_leaves_by_employee = {}
    for leave in LeaveRequest.objects.filter(
        employee_id__in=employee_ids,
        status=LeaveRequest.Status.APPROVED,
        start_date__lte=cycle.period_end,
        end_date__gte=cycle.period_start,
    ):
        approved_leaves_by_employee.setdefault(leave.employee_id, []).append(leave)
    salary_history_by_employee = {}
    for history in EmployeeSalaryHistory.objects.filter(employee_id__in=employee_ids).order_by("effective_date", "id"):
        salary_history_by_employee.setdefault(history.employee_id, []).append(history)
    carried_installment_ids = _installments_deducted_in_posted_cycles(employee_ids=employee_ids, exclude_cycle=cycle)
    installments_by_employee = {}
    for installment in (
        LoanInstallment.objects.filter(
            loan__employee_id__in=employee_ids,
            loan__status=EmployeeLoan.Status.ACTIVE,
            # سلفة مجمّدة: خصمها موقوف لأن الموظف يسددها خارج المرتب.
            # الاستثناء هنا لا في العرض: لو دخلت الدورة لخصمت ولو ظهرت
            # الشاشة كأنها موقوفة.
            loan__is_frozen=False,
            due_date__lte=cycle.period_end,
            status__in=(LoanInstallment.Status.DUE, LoanInstallment.Status.PARTIAL),
        )
        .exclude(pk__in=carried_installment_ids)
        .select_related("loan")
        .order_by("due_date", "id")
    ):
        installments_by_employee.setdefault(installment.loan.employee_id, []).append(installment)
    # HR-6ب (قرار ٢٠ ديسمبر): رصيد التسوية الضريبية المرحّل — آخر سطر
    # مرحّل/مصروف لكل موظف فيه carry_forward > 0. التسوية السنوية تُقيَّد
    # بالصافي المتاح، والباقي يفضل رصيدًا على الموظف يُخصم من أول دورة
    # فيها صافي متاح (نفس منطق أقساط السلف).
    # الحجز من أول دورة تحمل الرصيد لا من الترحيل: دورتان محسوبتان غير
    # مرحلتين كانتا تخصمان الرصيد نفسه (١٬٠٠٠ تصير ٢٬٠٠٠) — نفس قاعدة
    # أقساط السلف أعلاه.
    carried_tax_by_employee = {}
    for line in (
        PayrollResultLine.objects.filter(
            result__cycle__company_id=cycle.company_id,
            result__cycle__status__in=_CLAIMING_CYCLE_STATUSES,
            code_snapshot__in=("TAX-SETTLE", "TAX-SETTLE-CARRY"),
        )
        .exclude(result__cycle=cycle)
        .select_related("result")
        .order_by("result__cycle__period_end", "id")
    ):
        snapshot = line.calculation_snapshot or {}
        carry = Decimal(str(snapshot.get("carry_forward") or 0))
        if carry > 0:
            # سنة أصل الرصيد من التسوية التي أنشأته: تسوية السنة التالية لا
            # تحسبه ضريبة مدفوعة عنها.
            carried_tax_by_employee[line.result.employee_id] = (carry, snapshot.get("annual_year"))
        else:
            carried_tax_by_employee.pop(line.result.employee_id, None)
    net_by_employee = {}
    for employee in employees:
        assignments = assignments_by_employee.get(employee.pk, [])
        _assert_insured_statutory_assignments(employee, assignments)
        employment_start = max(cycle.period_start, employee.hire_date)
        recorded_exit_dates = [
            value for value in (employee.pension_date, employee.termination_date) if value is not None
        ]
        service_end_date = min(recorded_exit_dates) if recorded_exit_dates else None
        employment_end = min(cycle.period_end, service_end_date or cycle.period_end)
        calendar_days = Decimal(max(0, (employment_end - employment_start).days + 1))
        last_day_of_month = (
            (cycle.period_end.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        ).day
        full_calendar_month = (
            cycle.period_start.day == 1
            and cycle.period_end.month == cycle.period_start.month
            and cycle.period_end.year == cycle.period_start.year
            and cycle.period_end.day == last_day_of_month
        )
        attendance = [
            record
            for record in attendance_by_employee.get(employee.pk, [])
            if employment_start <= record.work_date <= employment_end
        ]
        # أيام الاستحقاق على مقياس الشهر الثلاثيني المستخدم في كل الحساب
        # (المقسّم اليومي 30): الشهر الكامل 30 يومًا، والشهر الناقص جزء من
        # الشهر بنسبة أيام الخدمة إلى أيام الشهر الفعلية. السقف القديم عند
        # 30 كان يعطي شهرًا من 31 يومًا كاملًا لمن عمل 30 يومًا منه (تعيين
        # يوم 2 أو خروج يوم 30) فلا يُخصم اليوم الناقص إطلاقًا، وفي فبراير
        # كان يدفع 30/28 من الشهر لجزء منه.
        period_days = Decimal(max(1, (cycle.period_end - cycle.period_start).days + 1))
        base_payable_days = (
            Decimal("30")
            if full_calendar_month and employment_start == cycle.period_start and employment_end == cycle.period_end
            else (calendar_days * Decimal("30") / period_days).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        )
        # يوم الخصم (بند M-061): الجمعة يوم الراحة الأسبوعي في النظام، والعطلة
        # المسجلة لا يُطلب فيها العمل — نفس تعريف رصيد الإجازات، فلا يُخصم
        # أجر يوم لم يكن الموظف مطالبًا بالعمل فيه. استثناء: موظف له «عمل
        # جمعة» مسجل في نفس الدورة يعمل الجمعة فعلًا فغيابه فيها يُخصم.
        attendance_holiday_dates = {
            record.work_date for record in attendance if record.status == AttendanceRecord.Status.HOLIDAY
        }
        friday_is_working = any(record.work_date.weekday() == 4 and record.friday_worked for record in attendance)

        def deductible_day(day):
            if day in attendance_holiday_dates:
                return False
            return day.weekday() != 4 or friday_is_working

        # أيام العمل في الفترة — مقام «شهر بلا أجر» ونصيب الشركة من حصة
        # التأمين، لا الأيام التقويمية (اللي فيها جُمَع وعُطل).
        period_working_days = Decimal(
            sum(1 for offset in range(int(calendar_days)) if deductible_day(employment_start + timedelta(days=offset)))
        )

        attendance_unpaid_dates = {
            record.work_date
            for record in attendance
            if record.status == AttendanceRecord.Status.UNPAID_LEAVE and deductible_day(record.work_date)
        }
        approved_unpaid = [
            (leave.start_date, leave.end_date, leave.days)
            for leave in approved_leaves_by_employee.get(employee.pk, [])
            if leave.kind == LeaveRequest.Kind.UNPAID
            and leave.start_date <= employment_end
            and leave.end_date >= employment_start
        ]
        # نصيب عدم الأجر لكل تاريخ: الغياب المسجَّل (غياب/بلا أجر في
        # الحضور) يوم كامل، والإجازة المعتمدة يوم كامل لكل تاريخ تقويمي
        # تغطيه — **ما عدا** نصف يوم صريح على تاريخ واحد (أيام أقل من 1)
        # فيُخصم نصيبه لا يومًا كاملًا. الإجازات متعددة الأيام والعابرة
        # للشهور تبقى كما كانت: وحدة لكل تاريخ تغطيه بلا توزيع متوسط،
        # وحقل «الأيام» قد يكون عدد أيام العمل (أقل من مدة التقويم) وهذا
        # سلوك قائم لا يُعاد تفسيره.
        unpaid_units_by_date = {}
        for record in attendance:
            if record.status in (
                AttendanceRecord.Status.ABSENT,
                AttendanceRecord.Status.UNPAID_LEAVE,
            ) and deductible_day(record.work_date):
                unpaid_units_by_date[record.work_date] = Decimal("1")
        approved_unpaid_dates = set()
        leave_units_by_date = {}
        for leave_start, leave_end, leave_days in approved_unpaid:
            day = max(leave_start, employment_start)
            final_day = min(leave_end, employment_end)
            days_in_range = []
            while day <= final_day:
                days_in_range.append(day)
                day += timedelta(days=1)
            if not days_in_range:
                continue
            approved_unpaid_dates.update(day for day in days_in_range if deductible_day(day))
            share = Decimal("1")
            if len(days_in_range) == 1 and leave_days is not None:
                try:
                    requested = Decimal(str(leave_days))
                except (InvalidOperation, TypeError, ValueError):
                    requested = Decimal("1")
                if Decimal("0") < requested < Decimal("1"):
                    share = requested
            for leave_day in days_in_range:
                if not deductible_day(leave_day):
                    # النطاق تقويمي: جُمَعُه وعُطله لا تُخصم.
                    continue
                leave_units_by_date[leave_day] = max(leave_units_by_date.get(leave_day, Decimal("0")), share)
                # غياب كامل على نفس التاريخ يبقى يومًا كاملًا (الأولوية له).
                unpaid_units_by_date[leave_day] = max(unpaid_units_by_date.get(leave_day, Decimal("0")), share)
        unpaid_units = sum(unpaid_units_by_date.values(), Decimal("0"))
        unpaid_leave_units = sum(leave_units_by_date.values(), Decimal("0"))
        payable_days = max(Decimal("0"), base_payable_days - min(unpaid_units, base_payable_days))
        if period_working_days > 0 and unpaid_units >= period_working_days:
            # كل أيام العمل في الفترة بلا أجر (غياب مسجَّل أو إجازة): الشهر
            # بلا أجر مهما كان نوع الغياب، فلا تُدفع جُمَعُه المتبقية.
            payable_days = Decimal("0")
        try:
            daily_divisor = Decimal(
                str((cycle.rule_set.configuration if cycle.rule_set_id else {}).get("monthly_daily_divisor", 30))
            )
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValidationError("مقسم الراتب اليومي في مجموعة القواعد غير صالح.") from exc
        if not daily_divisor.is_finite() or daily_divisor <= 0:
            raise ValidationError("مقسم الراتب اليومي يجب أن يكون أكبر من صفر.")
        effective_basic_salary = _salary_for_date_from_history(
            salary_history_by_employee.get(employee.pk, []), employee, cycle.period_end
        )
        # «هل فيه طلب إجازة بدون راتب؟» يُسأل عن فترة الدورة فقط — الطلب
        # المعتمد في شهر سابق لا يمنع تطبيق الحالة الحالية على الدورة دي.
        # نفس الطلبات المحسوبة أعلى (المتداخلة مع فترة الخدمة داخل الدورة)
        # تُستخدم هنا، فلا استعلام ثانٍ ولا نطاق تاريخي مفتوح.
        has_unpaid_leave_record = bool(approved_unpaid)
        static_unpaid_leave = not has_unpaid_leave_record and (
            employee.status == Employee.Status.UNPAID_LEAVE
            or employee.employment_status == Employee.EmploymentStatus.UNPAID_LEAVE
        )
        unpaid_leave_dates = approved_unpaid_dates | attendance_unpaid_dates
        # «شهر كامل بلا أجر» يُقاس بنصيب **الإجازة** على الشهر كله: شهر
        # كل أيامه إجازة نصف يوم = 15 وحدة من 30، ليس شهرًا بلا أجر.
        # الغياب المسجَّل (ABSENT) لا يُسقط التأمين من تلقاء نفسه.
        # «الشهر كله بدون أجر» يُقاس بأيام العمل لا بالأيام التقويمية: أيام
        # الإجازة صارت بلا جُمَع وعُطل، فمقارنتها بالأيام التقويمية كانت
        # تُلغي الحالة في شهر كامل فيه جُمَع.
        unpaid_leave_employee = static_unpaid_leave or (
            period_working_days > 0 and unpaid_leave_units >= period_working_days
        )
        if unpaid_leave_employee:
            basic_amount = Decimal("0.00")
        else:
            # توزيع أيام الاستحقاق على فترات سريان الراتب بنسبة أيام كل
            # فترة من أيام الخدمة داخل الدورة: الشهر الذي يزيد راتبه في
            # منتصفه يُحتسب نصفه بالقديم ونصفه بالجديد، ومجموع الفترات
            # يظل مساويًا لراتب الشهر كاملًا عند غياب التغيير أو الغياب.
            segments = _salary_segments_for_period(
                salary_history_by_employee.get(employee.pk, []), employee, employment_start, employment_end
            )
            basic_amount = Decimal("0")
            weighted_salary = Decimal("0")
            remaining_units = payable_days
            for index, (seg_start, seg_end, seg_salary) in enumerate(segments):
                seg_days = Decimal(max(0, (seg_end - seg_start).days + 1))
                if index == len(segments) - 1:
                    units = remaining_units
                elif calendar_days > 0:
                    units = min(
                        (payable_days * seg_days / calendar_days).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP),
                        remaining_units,
                    )
                else:
                    units = Decimal("0")
                remaining_units -= units
                weighted_salary += seg_salary * seg_days
                if units > 0:
                    basic_amount += seg_salary * units / daily_divisor
            # سقف الشهر = متوسط الراتب المرجّح بأيام الفترات (يساوي راتب
            # الشهر عند غياب التغيير)، فلا يتجاوز الأساسي راتب الموظف.
            month_cap = weighted_salary / Decimal(calendar_days) if calendar_days > 0 else effective_basic_salary
            basic_amount = min(money(basic_amount), money(month_cap))
        earnings = basic_amount
        # الإضافي وبدل الجمعة مقابل حضور فعلي فقط: لا غياب ولا إجازة
        # (ولو معتمدة مدفوعة) ولا عطلة، و«عمل الجمعة» لا يُحتسب إلا
        # في تاريخ جمعة فعلًا وبحالة حضور — حتى لو سُجّل خلاف ذلك.
        approved_leave_dates = set()
        for leave_start, leave_end in [
            (leave.start_date, leave.end_date)
            for leave in approved_leaves_by_employee.get(employee.pk, [])
            if leave.start_date <= employment_end and leave.end_date >= employment_start
        ]:
            day = max(leave_start, employment_start)
            final_day = min(leave_end, employment_end)
            while day <= final_day:
                approved_leave_dates.add(day)
                day += timedelta(days=1)
        actual_attendance = [
            record
            for record in attendance
            if record.status == AttendanceRecord.Status.PRESENT and record.work_date not in approved_leave_dates
        ]
        overtime_hours = sum((record.overtime_hours for record in actual_attendance), Decimal("0"))
        friday_days = Decimal(
            sum(1 for record in actual_attendance if record.friday_worked and record.work_date.weekday() == 4)
        )
        deductions = Decimal("0")
        employer_share = Decimal("0")
        taxable_base = basic_amount
        insurance_base = employee.insurance_wage if employee.is_insured else Decimal("0")
        declared_insurance_wage = insurance_base
        # الأساس التأميني المكافئ للفترة: حدث منتصف الشهر يقسم الشهر
        # بأيامه التقويمية بدل تطبيقه على الشهر كله.
        # الحدان يُمرَّران هنا عشان يُطبّقا **على كل شريحة قبل الترجيح**:
        # نصف شهر بأجر ١٠٬٠٠٠ ونصف بأجر ٣٠٬٠٠٠ مع سقف ١٦٬٧٠٠ كان يعطي
        # متوسطًا مرجَّحًا ٢٠٬٠٠٠ ثم يُقص إلى ١٦٬٧٠٠، والصحيح قص كل شريحة
        # أولًا: (١٠٬٠٠٠ + ١٦٬٧٠٠) ÷ ٢ = ١٣٬٣٥٠. القص بعد الترجيح يخالف
        # قاعدة «السقف لكل فترة تأمين» ويرفع القسط بلا سند.
        _, _, _min_base, _max_base = _insurance_rates(cycle, employee)
        # الأجر التأميني للفترة يُقرأ من الأحداث المؤرخة لا من بطاقة الموظف
        # اليوم: تمرير أجر اليوم كـ fallback كان يجعل إعادة احتساب مارس (بعد
        # رفع يوليو) تحتسب بأجر يوليو ١٦٬٧٠٠ بدل أجر مارس ١٠٬٠٠٠.
        insurance_base_prorated = insurance_base_for_period(
            employee,
            cycle.period_start,
            cycle.period_end,
            min_base=_min_base,
            max_base=_max_base,
            # إنهاء اشتراك لم يحل بعد لا يقسم شهر الدورة عند احتسابها
            # مبكرًا (HR-16)؛ يُعاد الاحتساب يوم يحل فيُقسَّم باليوم.
            termination_as_of=clock_today(),
        )
        # كل من يحسب تأمينات الشهر (سطور INS-EMP/INS-EMPR وكتلة الشهر
        # الجزئي) يقرأ الأساس المكافئ للفترة، لا الأجر المعلن مرة واحدة.
        insurance_base = insurance_base_prorated
        lines = [
            (
                None,
                "BASIC",
                "الراتب الأساسي",
                "earning",
                basic_amount,
                False,
                {
                    "method": "monthly_prorated",
                    "payable_days": str(payable_days),
                    "daily_divisor": str(daily_divisor),
                },
            )
        ]
        rule_configuration = _rule_configuration_for(cycle, employee)

        def safe_component_amount(*args, **kwargs):
            try:
                return calculate_component(*args, **kwargs)
            except (InvalidOperation, TypeError, ValueError, KeyError, IndexError) as exc:
                raise ValidationError("إعدادات أحد مكونات المرتبات غير صالحة؛ راجع مجموعة القواعد السنوية.") from exc

        statutory_assignments = []
        for assignment in assignments:
            component = assignment.component
            # تأمينات الإجازة بدون راتب (قانون التأمينات 148/2019 — م115:
            # الاشتراك على الأجر المستحق خلال الشهر، وم119/2: مدة الإجازة
            # الخاصة بدون أجر لا تُحسب إلا برغبة المؤمن عليه وعلى حسابه):
            # الشهر الذي فيه أي أجر مدفوع يُحسب التأمين فيه كاملًا على أجر
            # الاشتراك المعلن (لا يُقسَّم على أيام الحضور)، والشهر الذي لا أجر
            # فيه إطلاقًا (إجازة بدون راتب تغطي الشهر كله) لا يستحق عنه اشتراك
            # في مسير الرواتب — لا حصة موظف ولا حصة صاحب عمل. الحالتان على
            # القاعدة نفسها: التأمين يتبع وجود الأجر في الشهر لا نسبة أيامه.
            if unpaid_leave_employee and (
                component.kind != component.Kind.EARNING or not component.pay_during_unpaid_leave
            ):
                continue
            if component.method == component.Method.PROGRESSIVE_TAX and not has_income_tax(cycle.company.country):
                raise ValidationError(
                    "لا توجد ضريبة دخل على رواتب الموظفين في السعودية؛ أوقف عنصر ضريبة الشرائح واستخدم قواعد GOSI فقط."
                )
            if component.method in (
                component.Method.EMPLOYEE_INSURANCE,
                component.Method.EMPLOYER_INSURANCE,
                component.Method.PROGRESSIVE_TAX,
            ):
                if (
                    component.method
                    in (
                        component.Method.EMPLOYEE_INSURANCE,
                        component.Method.EMPLOYER_INSURANCE,
                    )
                    and not employee.is_insured
                ):
                    continue
                statutory_assignments.append(assignment)
                continue
            # شهر بلا أجر: أيام الاستحقاق صفر لبنود «حسب الأيام/الساعات»،
            # وإلا صُرفت على أيام الجمعة الباقية في الشهر.
            unpaid_component_days = Decimal("0") if unpaid_leave_employee else payable_days
            unpaid_component_hours = Decimal("0") if unpaid_leave_employee else overtime_hours
            amount = safe_component_amount(
                component,
                assignment.value,
                effective_basic_salary,
                unpaid_component_days,
                unpaid_component_hours,
                daily_divisor,
                friday_days,
                rule_configuration,
                taxable_base,
                insurance_base,
                component_base_amount(
                    component,
                    basic_salary=effective_basic_salary,
                    earnings=earnings,
                    insurance_wage=insurance_base_prorated,
                    rule_configuration=rule_configuration,
                ),
                {"gross": earnings},
                insurance_base_final=True,
            )
            # البدلات الثابتة تُنسب بأيام الاستحقاق دائمًا، لا في الإجازة
            # بدون راتب وحدها: استقالة/تعيين في نص الشهر كان يعطي البدل
            # كاملًا بينما الأساسي متناسب، فيتضخم المصروف والصافي.
            if (
                not unpaid_leave_employee
                and component.kind == component.Kind.EARNING
                and not component.pay_during_unpaid_leave
                and component.method
                in (
                    component.Method.FIXED,
                    component.Method.PERCENT_BASIC,
                    component.Method.MANUAL,
                )
            ):
                # التناسب بأيام الاستحقاق وبأيام سريان العنصر معًا: بدل يبدأ
                # في 16 من الشهر كان يُدفع كاملًا لأن أيام العمل 30.
                component_days = payable_days
                if assignment.effective_from or assignment.effective_to:
                    span_start = max(cycle.period_start, assignment.effective_from or cycle.period_start)
                    span_end = min(cycle.period_end, assignment.effective_to or cycle.period_end)
                    span_days = Decimal(max(0, (span_end - span_start).days + 1))
                    component_days = min(component_days, span_days)
                if component_days < daily_divisor:
                    amount = money(amount * component_days / daily_divisor) if daily_divisor else Decimal("0.00")
            if component.kind == component.Kind.EARNING:
                earnings += amount
                if component.affects_taxable_base:
                    taxable_base += amount
                if component.affects_insurance_base:
                    # أجر التأمين المعلن على بطاقة الموظف هو الأساس؛ إضافة
                    # بند معلّم فوقه كانت تضاعفه (10,000 + 2,000 = 12,000).
                    if declared_insurance_wage <= 0:
                        insurance_base += amount
            elif component.kind == component.Kind.DEDUCTION:
                deductions += amount
            else:
                employer_share += amount
            lines.append(
                (
                    component,
                    component.code,
                    component.name_ar,
                    component.kind,
                    amount,
                    component.kind == component.Kind.EMPLOYER_SHARE,
                    {
                        "method": component.method,
                        "assigned_value": str(assignment.value),
                        "overtime_hours": str(overtime_hours),
                    },
                )
            )
        # المكافآت الخاضعة للضريبة: ما صُرف في دورات سابقة مرحّلة من نفس
        # السنة المالية (لحساب الفرق السنوي تراكميًا) وما يُصرف في هذه الدورة.
        prior_bonus_taxable = _prior_bonus_taxable(cycle, employee)
        cycle_bonus_taxable = Decimal("0")
        # دورات المكافآت المعتمدة: تُسحب في أول احتساب يشمل الموظف،
        # وكل سطر مرة واحدة — يُقفل على هذه الدورة الآن، ويُؤكَّد
        # إدراجه عند اعتمادها، فلا تسحبه دورة أخرى أبدًا.
        bonus_lines = (
            BonusLine.objects.select_for_update(of=("self",))
            .filter(
                run__company=cycle.company,
                run__status=BonusRun.Status.APPROVED,
                employee=employee,
                included_at__isnull=True,
            )
            .filter(
                # M-052: الفترة المستهدفة تحكم الصرف — مكافأة أبريل لا تُسحب
                # في دورة مارس ولو أُعيد احتسابها بعد اعتمادها. وفترة تمتد
                # على شهرين تُصرف في **الدورة التي تحتوي بدايتها** فقط، لا
                # في أول دورة تُحتسب (غير حتمي، وقد تُصرف مرتين في التوازي).
                # وبلا فترة مستهدفة: تُصرف في **أول دورة تُحتسب بعد
                # الاعتماد** — وقد تكون شهرًا لاحقًا، لا شهر الاعتماد نفسه.
                Q(
                    run__target_period_start__isnull=False,
                    run__target_period_start__gte=cycle.period_start,
                    run__target_period_start__lte=cycle.period_end,
                )
                | Q(run__target_period_start__isnull=True, run__approved_at__date__lte=cycle.period_end)
                | Q(
                    run__target_period_start__isnull=True,
                    run__approved_at__isnull=True,
                    run__created_at__date__lte=cycle.period_end,
                )
            )
            .filter(Q(included_cycle__isnull=True) | Q(included_cycle=cycle))
            .select_related("run__component")
            .order_by("id")
        )
        for bonus_line in bonus_lines:
            component = bonus_line.run.component
            if unpaid_leave_employee and not component.pay_during_unpaid_leave:
                continue
            amount = money(bonus_line.amount)
            earnings += amount
            # قرار 16/12/2026: المكافأة لا تدخل وعاء التأمين إطلاقًا (الوعاء
            # = الأجر التأميني + البنود المعلّم عليها فقط)، ولا تُضاف للوعاء
            # الشهري الخاضع للضريبة لأن الأخير يُضرب × 12 فيُضخَّم مبلغ
            # يُصرف مرة واحدة؛ تُجمع هنا لتُحسب ضريبتها بالفرق السنوي.
            if component.affects_taxable_base:
                cycle_bonus_taxable += amount
            lines.append(
                (
                    component,
                    component.code,
                    f"{component.name_ar} — {bonus_line.run.title}",
                    component.kind,
                    amount,
                    False,
                    {
                        "method": "bonus_run",
                        "bonus_run_id": bonus_line.run_id,
                        "bonus_line_id": bonus_line.pk,
                    },
                )
            )
            if bonus_line.included_cycle_id is None:
                bonus_line.included_cycle = cycle
                bonus_line.save(update_fields=("included_cycle",))
            if bonus_line.run.payroll_cycle_id is None:
                bonus_line.run.payroll_cycle = cycle
                bonus_line.run.save(update_fields=("payroll_cycle",))
        # بدل العطلات المعتمد: يُسحب مرة واحدة مثل المكافأة، ويُقفل على الدورة
        # التي تحتوي بداية فترته — فلا تسحبه دورة ثانية أبدًا.
        holiday_lines = (
            HolidayAllowanceLine.objects.select_for_update(of=("self",))
            .filter(
                run__company=cycle.company,
                run__status=HolidayAllowanceRun.Status.APPROVED,
                employee=employee,
                included_at__isnull=True,
                run__period_start__gte=cycle.period_start,
                run__period_start__lte=cycle.period_end,
            )
            .filter(Q(included_cycle__isnull=True) | Q(included_cycle=cycle))
            .select_related("run__component")
            .order_by("id")
        )
        for holiday_line in holiday_lines:
            component = holiday_line.run.component
            if unpaid_leave_employee and not component.pay_during_unpaid_leave:
                continue
            amount = money(holiday_line.amount)
            earnings += amount
            # بدل العطلات يُصرف مرة واحدة عن عطلات الفترة، فيُعامل كالمكافأة:
            # لا يدخل الوعاء الشهري (يُضرب × ١٢ فيُضخَّم) بل وعاء الضريبة
            # السنوي بالفرق — إلا إذا كان البند معفى صراحةً بسند.
            if component.affects_taxable_base:
                cycle_bonus_taxable += amount
            lines.append(
                (
                    component,
                    component.code,
                    f"{component.name_ar} — {holiday_line.run.title}",
                    component.kind,
                    amount,
                    False,
                    {
                        "method": "holiday_allowance_run",
                        "holiday_run_id": holiday_line.run_id,
                        "holiday_line_id": holiday_line.pk,
                    },
                )
            )
            if holiday_line.included_cycle_id is None:
                holiday_line.included_cycle = cycle
                holiday_line.save(update_fields=("included_cycle",))
            if holiday_line.run.payroll_cycle_id is None:
                holiday_line.run.payroll_cycle = cycle
                holiday_line.run.save(update_fields=("payroll_cycle",))
        # المكافأة الفردية تدخل المرتب بندًا مستقلًا (بند ١٥): تدخل
        # الاستحقاقات والوعاء الخاضع للضريبة، وتُصرف مع المرتب لا من الخزينة
        # بقرار منفصل، فيظهر أثرها في الكشف والقيد وكشف حساب الموظف.
        for bonus, bonus_amount in _employee_bonus_lines(cycle, employee):
            earnings += bonus_amount
            # كالمكافأة من دورة المكافآت: لا تدخل الوعاء الشهري (يُضرب × 12
            # فيُضخَّم مبلغ يُصرف مرة واحدة) ولا وعاء التأمين — تُجمع في وعاء
            # المكافأة السنوي فتُحسب بفرق سنوي.
            cycle_bonus_taxable += bonus_amount
            lines.append(
                (
                    None,
                    f"BONUS-{bonus.pk}",
                    f"مكافأة — {bonus.bonus_date:%Y-%m-%d}",
                    PayrollComponent.Kind.EARNING,
                    bonus_amount,
                    False,
                    {
                        "method": "employee_bonus",
                        "employee_bonus_id": bonus.pk,
                        "reason": bonus.reason,
                        "amount": str(bonus_amount),
                    },
                )
            )
        # تأمينات الموظف أولًا: تخفض الوعاء الضريبي (مصر) قبل الضريبة.
        taxable_base_before_employee_insurance = taxable_base
        for assignment in statutory_assignments:
            component = assignment.component
            if component.method != component.Method.EMPLOYEE_INSURANCE:
                continue
            amount = safe_component_amount(
                component,
                assignment.value,
                effective_basic_salary,
                payable_days,
                overtime_hours,
                daily_divisor,
                friday_days,
                rule_configuration,
                taxable_base,
                insurance_base,
                insurance_base_final=True,
            )
            deductions += amount
            taxable_base = max(Decimal("0"), taxable_base - amount)
            lines.append(
                (
                    component,
                    component.code,
                    component.name_ar,
                    component.kind,
                    amount,
                    False,
                    {
                        "method": component.method,
                        "taxable_base_before_employee_insurance": str(taxable_base + amount),
                        "taxable_base": str(taxable_base),
                        "insurance_base": str(insurance_base),
                        "declared_insurance_wage": str(declared_insurance_wage),
                    },
                )
            )
        for assignment in statutory_assignments:
            component = assignment.component
            if component.method == component.Method.EMPLOYEE_INSURANCE:
                continue
            amount = safe_component_amount(
                component,
                assignment.value,
                effective_basic_salary,
                payable_days,
                overtime_hours,
                daily_divisor,
                friday_days,
                rule_configuration,
                taxable_base,
                insurance_base,
                insurance_base_final=True,
            )
            if component.method == component.Method.PROGRESSIVE_TAX:
                deductions += amount
            else:
                employer_share += amount
            lines.append(
                (
                    component,
                    component.code,
                    component.name_ar,
                    component.kind,
                    amount,
                    component.kind == component.Kind.EMPLOYER_SHARE,
                    {
                        "method": component.method,
                        "taxable_base_before_employee_insurance": str(taxable_base_before_employee_insurance),
                        "taxable_base": str(taxable_base),
                        "insurance_base": str(insurance_base),
                        "declared_insurance_wage": str(declared_insurance_wage),
                        # لقطة تفصيل الحصة: بلا هذه المفاتيح ما تقدرش تفرّق
                        # بعد سنة سطر 176.25 من 166.25 ولا تعرف أي حزمة أنتجته.
                        "employer_rate": str(rule_configuration.get("insurance", {}).get("employer_rate", "")),
                        "hazard_rate": str(rule_configuration.get("insurance", {}).get("hazard_rate", "")),
                        "hazard_base": str(
                            min(
                                max(
                                    insurance_base,
                                    Decimal(str(rule_configuration.get("insurance", {}).get("hazard_min_base") or 0)),
                                ),
                                Decimal(str(rule_configuration.get("insurance", {}).get("hazard_max_base") or 0))
                                or Decimal("999999999"),
                            )
                        ),
                        "insurance_version": str(rule_configuration.get("insurance_version") or ""),
                    },
                )
            )
            if component.method == component.Method.PROGRESSIVE_TAX and cycle_bonus_taxable > 0:
                tax_config = rule_configuration.get("tax") or {}
                exemption = _config_decimal(tax_config, "annual_personal_exemption")
                bonus_tax = bonus_marginal_tax(
                    taxable_base, prior_bonus_taxable, cycle_bonus_taxable, rule_configuration
                )
                if bonus_tax > 0:
                    deductions += bonus_tax
                    lines.append(
                        (
                            component,
                            f"{component.code}-BONUS",
                            "ضريبة المكافأة — فرق سنوي",
                            component.kind,
                            bonus_tax,
                            False,
                            {
                                "method": "bonus_marginal_tax",
                                "bonus_taxable": str(cycle_bonus_taxable),
                                "prior_bonus_taxable": str(prior_bonus_taxable),
                                "taxable_base": str(taxable_base),
                                "annual_taxable_without_bonus": str(
                                    annual_taxable_base(taxable_base, exemption, prior_bonus_taxable)
                                ),
                                "annual_taxable_with_bonus": str(
                                    annual_taxable_base(
                                        taxable_base, exemption, prior_bonus_taxable + cycle_bonus_taxable
                                    )
                                ),
                            },
                        )
                    )
        # تأمينات الشهر بلا أجر/بالأيام: الالتزام للمصلحة كامل دائمًا.
        # الشركة تتحمل حصتها كاملة في أيام الغياب، والباقي مديونية على
        # الموظف في أيام الإجازة بدون أجر فقط — وشهر بلا أجر: الحصتان عليه.
        insurance_receivable = Decimal("0")
        if employee.is_insured and insurance_base > 0 and (unpaid_leave_employee or payable_days < daily_divisor):
            employee_rate, _employer_rate, _min_base, _max_base = _insurance_rates(cycle, employee)
            # قص ثانٍ ممنوع (مصر-3/سعودية-3): الأساس المتناسب مقصوص
            # لكل شريحة أصلًا، وإعادة قصه على الحد الأدنى كانت ترفع شهر
            # تعيين منتصف الشهر (أساس 1,350 بأجر 2,700) إلى شهر كامل
            # في حصة صاحب العمل والمديونية (506.25 بدل 253.13) بينما
            # سطر الموظف على المتناسب — نسبتان في قسيمة واحدة.
            contribution_base = insurance_base_prorated
            total_employee_share = money(contribution_base * employee_rate / Decimal("100"))
            total_employer_share = money(
                employer_insurance_amount(
                    _insurance_configuration_for(cycle, employee) or {}, insurance_base, base_is_final=True
                )
            )
            if unpaid_leave_employee:
                # لا أجر: لا استقطاع من الموظف ولا مصروف على الشركة؛
                # الحصتان تُرحّلان مديونية عليه مقابل التزام المصلحة.
                lines = [line for line in lines if line[1] not in ("INS-EMP", "INS-EMPR")]
                deductions = max(Decimal("0"), deductions - total_employee_share)
                employer_share = max(Decimal("0"), employer_share - total_employer_share)
                insurance_receivable = total_employee_share + total_employer_share
            else:
                # حصة صاحب العمل التزام عليه وحده (قانون التأمينات ١٤٨/٢٠١٩):
                # الغياب يوقف أجر أيامه ولا ينقل عبء الحصة إلى الموظف. ما
                # يُحمَّل عليه هو نصيب أيام الإجازة بدون أجر وحدها.
                unpaid_days = Decimal(len(unpaid_leave_dates))
                # نصيب الشركة يُقاس بأيام العمل: أيام الإجازة صارت بلا جُمَع
                # وعُطل، ومقام الأيام التقويمية كان يخفّف نصيبها.
                charged_ratio = (
                    min(Decimal("1"), unpaid_leave_units / period_working_days) if period_working_days else Decimal("0")
                )
                borne = money(total_employer_share * (Decimal("1") - charged_ratio))
                insurance_receivable = total_employer_share - borne
                if insurance_receivable > 0:
                    # سطر حصة صاحب العمل يُخفَّض للمحمَّل فعلًا
                    for index, line in enumerate(lines):
                        if line[1] == "INS-EMPR":
                            snapshot = dict(line[6])
                            snapshot["full_employer_share"] = str(total_employer_share)
                            snapshot["borne_days_ratio"] = str(Decimal("1") - charged_ratio)
                            snapshot["unpaid_leave_days"] = str(unpaid_days)
                            lines[index] = (
                                line[0],
                                line[1],
                                line[2],
                                line[3],
                                borne,
                                line[5],
                                snapshot,
                            )
                    employer_share = max(Decimal("0"), employer_share - (total_employer_share - borne))
            if insurance_receivable > 0:
                lines.append(
                    (
                        None,
                        "INS-RECV",
                        "تأمينات يتحملها الموظف (مديونية)",
                        PayrollComponent.Kind.EMPLOYER_SHARE,
                        insurance_receivable,
                        False,
                        {
                            "unpaid_leave": unpaid_leave_employee,
                            "payable_days": str(payable_days),
                            "unpaid_leave_days": str(Decimal(len(unpaid_leave_dates))),
                            # الحصتان المخزنتان في 2210 كاملتين وإن حُمّلتا
                            # على الموظف: تقرير التأمينات يقرأهما فيطابق الدفتر.
                            "employee_share": str(total_employee_share),
                            "employer_share": str(total_employer_share),
                            # زيادة التقرير على السطور القائمة: شهر كامل بلا
                            # أجر = الحصتان (السطور أُزيلت)؛ شهر جزئي = الجزء
                            # المحمَّل على الموظف من حصة صاحب العمل وحده
                            # (سطر INS-EMP باقٍ وINS-EMPR مخفَّض).
                            "report_employee_delta": str(
                                total_employee_share if unpaid_leave_employee else Decimal("0")
                            ),
                            "report_employer_delta": str(
                                total_employer_share if unpaid_leave_employee else insurance_receivable
                            ),
                        },
                    )
                )
        # أقساط السلف: كل قسط استحق حتى نهاية الدورة ولم يُسدد — بما فيه
        # قسط فات في دورة سابقة (شهر إجازة بدون راتب، أو صافي لم يكفِ) —
        # يُخصم في أول دورة تالية، ولا يُسقط أبدًا. ما خُصم فعلًا في دورة
        # مرحّلة/مصروفة يُستثنى حتى لا يتكرر الخصم. القائمة محمّلة مسبقًا.
        installments = installments_by_employee.get(employee.pk, [])
        deducted_by_loan = {}
        for installment in installments:
            # المبلغ المستحق: تعديل الدورة الواحدة إن وُجد، وإلا القسط الأصلي.
            remaining = money(installment.effective_amount - installment.paid_amount)
            # لا خصم يتجاوز الرصيد المستحق للسلفة أبدًا — ولو تجاوزته
            # الأقساط المستحقة مجتمعة في هذه الدورة.
            outstanding_left = money(
                installment.loan.outstanding_balance - deducted_by_loan.get(installment.loan_id, Decimal("0"))
            )
            remaining = min(remaining, max(Decimal("0.00"), outstanding_left))
            # ولا خصم يهبط بالصافي تحت الصفر: يُخصم المتاح فقط ويُحمَّل
            # الباقي على الدورة التالية (شهر إجازة بدون راتب أو صافي ضئيل).
            remaining = min(remaining, max(Decimal("0.00"), money(earnings - deductions)))
            if remaining > 0:
                deducted_by_loan[installment.loan_id] = (
                    deducted_by_loan.get(installment.loan_id, Decimal("0")) + remaining
                )
                deductions += remaining
                lines.append(
                    (
                        None,
                        f"LOAN-{installment.loan_id}-{installment.pk}",
                        f"قسط سلفة {installment.loan.reference}",
                        "deduction",
                        remaining,
                        False,
                        {
                            "loan_id": installment.loan_id,
                            "installment_id": installment.pk,
                            "due_date": installment.due_date.isoformat(),
                        },
                    )
                )
        # استرداد مديونية التأمينات (1155): تُخصم من أول مستحقات له في
        # أول دورة تالية، بقدر الصافي المتاح فقط — والباقي يبقى رصيدًا
        # مفتوحًا حتى تُوجد مستحقات.
        available_for_recovery = money(earnings - deductions)
        if available_for_recovery > 0:
            open_debt = _open_insurance_debt(cycle.company, employee)
            recovery = min(open_debt, available_for_recovery)
            if recovery > 0:
                deductions += recovery
                lines.append(
                    (
                        None,
                        "INS-REC-DED",
                        "استرداد مديونية تأمينات سابقة",
                        PayrollComponent.Kind.DEDUCTION,
                        money(recovery),
                        False,
                        {"open_debt": str(open_debt), "recovered": str(recovery)},
                    )
                )
        # HR-19أ: الجزء غير المدفوع من الإجازة المرضية (٧٥٪ / ٨٥٪ / بلا أجر).
        # الأجر اليومي = الأساسي ÷ أيام الدورة، والاستقطاع هو الفرق عن
        # الأجر الكامل، فيظهر سطرًا واضحًا في كشف المرتب.
        sick_split = sick_leave_pay_split(employee, cycle.period_start, cycle.period_end)
        sick_unpaid_value = Decimal("0")
        if sick_split["days"] > 0 and daily_divisor:
            daily_rate = money(basic_amount / daily_divisor)
            sick_unpaid_value = money(
                daily_rate
                * (
                    sick_split["days_first"] * (Decimal("1") - sick_split["first_rate"])
                    + sick_split["days_second"] * (Decimal("1") - sick_split["second_rate"])
                    + sick_split["days_unpaid"]
                )
            )
        if sick_unpaid_value > 0:
            deductions += sick_unpaid_value
            lines.append(
                (
                    None,
                    "SICK-DED",
                    "استقطاع إجازة مرضية",
                    PayrollComponent.Kind.DEDUCTION,
                    sick_unpaid_value,
                    False,
                    {
                        "sick_days": str(sick_split["days"]),
                        "days_first": str(sick_split["days_first"]),
                        "days_second": str(sick_split["days_second"]),
                        "days_unpaid": str(sick_split["days_unpaid"]),
                    },
                )
            )
        # HR-6ب: الرصيد المرحّل من التسوية الضريبية يُخصم من أول صافي
        # متاح، والباقي يُرحّل تاني (سلسلة عبر الدورات). سطر صفري للعرض
        # فقط لما مفيش صافي متاح — عشان الرصيد يفضل معروف مش يضيع.
        carried_tax, carried_tax_origin_year = carried_tax_by_employee.get(employee.pk, (Decimal("0"), None))
        if carried_tax > 0:
            available_for_tax_carry = money(max(Decimal("0.00"), earnings - deductions))
            taken = money(min(carried_tax, available_for_tax_carry))
            if taken > 0:
                deductions += taken
            lines.append(
                (
                    None,
                    "TAX-SETTLE-CARRY",
                    "تسوية ضريبية مرحّلة",
                    PayrollComponent.Kind.DEDUCTION,
                    taken,
                    taken <= 0,
                    {
                        "tax_settlement_carry": True,
                        "carry_forward": str(money(carried_tax - taken)),
                        "carry_origin_year": carried_tax_origin_year,
                    },
                )
            )
        # خصم الجزاء: كل جزاء نوعه «خصم» بمبلغ وتاريخ داخل فترة الدورة ينزل
        # استقطاعًا في مرتب الشهر نفسه، بلا إدخال يدوي ثانٍ. الحذف من شاشة
        # المرتب يُسجّل على الجزاء (dismissed_cycle) فلا يعود في إعادة الاحتساب.
        for disciplinary, amount in _disciplinary_deduction_lines(cycle, employee):
            deductions += amount
            lines.append(
                (
                    None,
                    f"DISC-{disciplinary.pk}",
                    f"خصم جزاء — {disciplinary.action_date:%Y-%m-%d}",
                    PayrollComponent.Kind.DEDUCTION,
                    amount,
                    False,
                    {"disciplinary_id": disciplinary.pk, "action": disciplinary.action},
                )
            )
        # قواعد الاستقطاع اليدوية: المحرك يولّد السطر من القاعدة نفسها بدل ما
        # المحاسب يضيفه لكل موظف بإيده. القواعد النظامية (تأمينات · ضريبة ·
        # قسط سلفة) لا تمر من هنا: محركها الخاص يحسبها دايمًا ولا تُوقف.
        # الاستثناء الفردي (إسناد صريح للبند على الموظف) يغلب القاعدة.
        for rule, rule_amount in _deduction_rule_lines(cycle, employee):
            deductions += rule_amount
            lines.append(
                (
                    rule.component,
                    f"DRULE-{rule.pk}",
                    rule.name_ar or rule.component.name_ar,
                    PayrollComponent.Kind.DEDUCTION,
                    rule_amount,
                    False,
                    {"deduction_rule_id": rule.pk, "rule_method": rule.method},
                )
            )
        result = PayrollResult.objects.create(
            cycle=cycle,
            employee=employee,
            branch_id=employee.branch_id,
            cost_center_id=employee.cost_center_id,
            # الأساسي وقت الاحتساب = المحتسب فعلًا، عشان كشف المرتب
            # يوري رقم واحد متسق مع بند BASIC بدل الراتب التعاقدي.
            basic_salary_snapshot=money(basic_amount),
            earnings_total=money(earnings),
            employee_deductions_total=money(deductions),
            employer_share_total=money(employer_share),
            net_pay=money(earnings - deductions),
            company_cost=money(earnings + employer_share),
            calculation_snapshot={
                "period_start": cycle.period_start.isoformat(),
                "period_end": cycle.period_end.isoformat(),
                "country": cycle.company.country,
                "rule_set_id": cycle.rule_set_id,
                "basic_salary": str(effective_basic_salary),
                "payable_days": str(payable_days),
            },
        )
        pending_lines = [
            PayrollResultLine(
                result=result,
                component=component,
                code_snapshot=code,
                name_snapshot=name,
                kind_snapshot=kind,
                amount=amount,
                display_only=display_only,
                # مصدر السطر جزاء؟ يُكتب على العمود نفسه: عليه يقوم إلغاء الخصم
                # (`disciplinary__isnull=False`) ومنع تكراره في إعادة الاحتساب —
                # لقطة JSON وحدها مايُستعلمش بيها.
                disciplinary_id=(snapshot or {}).get("disciplinary_id"),
                calculation_snapshot=snapshot,
            )
            for component, code, name, kind, amount, display_only, snapshot in lines
        ]
        # تسوية ضريبة سنوية تراكمية: في ديسمبر أو في دورة انتهاء الخدمة.
        tax_line = next((line for line in lines if line[1] == "TAX"), None)
        service_end = [
            day
            for day in (employee.termination_date, employee.pension_date)
            if day and cycle.period_start <= day <= cycle.period_end
        ]
        # HR-6: التسوية السنوية في الدورة اللي تحتوي ٣١/١٢ (أو أول دورة بعد
        # نهاية السنة لما مفيش دورة تغطيها) — مش في دورة نهايتها شهر ١٢.
        settlement_year = annual_settlement_year(cycle)
        annual_due = settlement_year is not None
        # HR-6أ: غياب سطر الضريبة من ديسمبر كان يُسقط التسوية السنوية كلها
        # بصمت. من دفع ضريبة في دورة مرحّلة هذه السنة يُسوَّى على أوعية
        # السنة كلها وضريبة الشهر صفر — لا يُسوَّى من لم يدفع ضريبة قط.
        settle_without_tax_line = False
        if tax_line is None and (annual_due or service_end):
            settle_without_tax_line = PayrollResultLine.objects.filter(
                result__employee=employee,
                result__cycle__company_id=cycle.company_id,
                result__cycle__period_end__year=settlement_year or cycle.period_end.year,
                result__cycle__period_end__lt=cycle.period_end,
                result__cycle__status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
                code_snapshot="TAX",
            ).exists()
        if (tax_line is not None and (annual_due or service_end)) or settle_without_tax_line:
            tax_config = (rule_configuration or {}).get("tax") or {}
            if tax_line is not None:
                settlement_base = Decimal(str((tax_line[6] or {}).get("taxable_base") or 0))
                settlement_tax = Decimal(str(tax_line[4] or 0))
                settlement_account_id = tax_line[0].payable_account_id if tax_line[0] is not None else None
            else:
                settlement_base = taxable_base
                settlement_tax = Decimal("0")
                settlement_account_id = None
            # ضريبة المكافأة المحسوبة في هذه الدورة نفسها (TAX-BONUS) تدخل
            # المخصوم: الوعاء السنوي يشمل المكافأة، فبلا إضافتها تُخصم
            # ضريبتها مرتين في ديسمبر.
            settlement_bonus_tax = next(
                (Decimal(str(line[4] or 0)) for line in lines if line[1].endswith("-BONUS")),
                Decimal("0"),
            )
            adjustment = annual_tax_adjustment(
                cycle,
                employee,
                settlement_base,
                settlement_tax,
                tax_config,
                cycle_bonus_taxable,
                settlement_bonus_tax,
                year=settlement_year or cycle.period_end.year,
            )
            if adjustment is not None:
                is_deduction = adjustment > 0
                amount = money(abs(adjustment))
                # HR-6ب: الخصم لا يهبط بالصافي تحت الصفر — يُخصم المتاح
                # فقط والباقي رصيد مرحّل يُخصم من الدورات الجاية، بدل ما
                # يوقف ترحيل ديسمبر للشركة كلها بسبب موظف واحد.
                carry_forward = Decimal("0.00")
                if is_deduction:
                    available_for_settlement = money(max(Decimal("0.00"), earnings - deductions))
                    carry_forward = money(max(Decimal("0.00"), amount - available_for_settlement))
                    amount = money(min(amount, available_for_settlement))
                pending_lines.append(
                    PayrollResultLine(
                        result=result,
                        code_snapshot="TAX-SETTLE",
                        name_snapshot="تسوية ضريبية (خصم/ردّ)",
                        kind_snapshot="deduction" if is_deduction else "earning",
                        amount=amount,
                        display_only=amount <= 0,
                        calculation_snapshot={
                            "annual_settlement": True,
                            "carry_forward": str(carry_forward),
                            "annual_year": settlement_year or cycle.period_end.year,
                            "taxable_base": str(settlement_base),
                            "annual_adjustment": str(adjustment),
                            "payable_account_id": settlement_account_id,
                            "settled_without_december_tax_line": settle_without_tax_line,
                        },
                    )
                )
                if amount > 0:
                    if is_deduction:
                        deductions += amount
                    else:
                        earnings += amount
                result.earnings_total = money(earnings)
                result.employee_deductions_total = money(deductions)
                result.net_pay = money(earnings - deductions)
                result.company_cost = money(earnings + employer_share)
                result.save(update_fields=("earnings_total", "employee_deductions_total", "net_pay", "company_cost"))
        # لقطة حسابات العنصر وطريقته: الترحيل يقرأها لا الحسابات الحالية،
        # فتغيير حساب/نوع عنصر بعد الاعتماد لا يغيّر قيدًا محسوبًا.
        for line in pending_lines:
            if line.component_id is None:
                continue
            snapshot = dict(line.calculation_snapshot or {})
            snapshot.setdefault("expense_account_id", line.component.expense_account_id)
            snapshot.setdefault("payable_account_id", line.component.payable_account_id)
            snapshot.setdefault("method", line.component.method)
            line.calculation_snapshot = snapshot
        if employer_share:
            pending_lines.append(
                PayrollResultLine(
                    result=result,
                    code_snapshot="EMPLOYER_SHARE_DISPLAY",
                    name_snapshot="حصة صاحب العمل - إضافة للعرض",
                    kind_snapshot="earning",
                    amount=money(employer_share),
                    display_only=True,
                    calculation_snapshot={"paired_display_line": "EMPLOYER_SHARE_OFFSET"},
                )
            )
            pending_lines.append(
                PayrollResultLine(
                    result=result,
                    code_snapshot="EMPLOYER_SHARE_OFFSET",
                    name_snapshot="حصة صاحب العمل - تسوية عرضية",
                    kind_snapshot="deduction",
                    amount=money(employer_share),
                    display_only=True,
                    calculation_snapshot={
                        "paired_display_line": "EMPLOYER_SHARE_DISPLAY",
                        "excluded_from_net": True,
                    },
                )
            )
        PayrollResultLine.objects.bulk_create(pending_lines)
        totals["earnings"] += earnings
        totals["employee_deductions"] += deductions
        totals["employer_share"] += employer_share
        totals["net"] += earnings - deductions
        totals["company_cost"] += earnings + employer_share
        net_by_employee[employee.code] = earnings - deductions
    # سطور مكافآت كانت محجوزة لهذه الدورة ولم تعد في نتائجها (موظف خرج
    # من نطاق الاحتساب) تُفك لتدخل دورة لاحقة، بدل أن تبقى معلّقة للأبد.
    claimed_now = {
        (line.calculation_snapshot or {}).get("bonus_line_id")
        for result in cycle.results.all()
        for line in result.lines.all()
    }
    claimed_now.discard(None)
    BonusLine.objects.filter(included_cycle=cycle, included_at__isnull=True).exclude(pk__in=claimed_now).update(
        included_cycle=None
    )
    cycle.status = PayrollCycle.Status.CALCULATED
    cycle.calculated_by = actor
    cycle.calculated_at = timezone.now()
    cycle.reviewed_by = None
    cycle.reviewed_at = None
    cycle.save(
        update_fields=(
            "status",
            "calculated_by",
            "calculated_at",
            "reviewed_by",
            "reviewed_at",
            "updated_at",
        )
    )
    _log_payroll_calculation(
        cycle,
        actor=actor,
        previous=previous,
        totals=totals,
        net_by_employee=net_by_employee,
    )
    # مصر-٥: حالة أرقام التأمينات في تاريخ الدورة ترجع صريحة مع
    # النتيجة، والتأكيد الصريح على carried_forward يُسجَّل تدقيقًا.
    try:
        _pack_entry, insurance_pack_status = insurance_entry_for_date(cycle.company.country, cycle.period_end)
    except ValidationError:
        _pack_entry, insurance_pack_status = {}, "unknown"
    if insurance_pack_status == "carried_forward" and confirm_carried_forward_insurance:
        log_action(
            user=actor,
            company=cycle.company,
            action="confirm",
            resource_type="payroll_cycle",
            object_id=cycle.pk,
            label=f"دورة مرتبات {cycle.period_start} — {cycle.period_end}",
            details={
                "event": "carried_forward_insurance_confirmed",
                "pack_valid_from": str(_pack_entry.get("valid_from") or ""),
                "pack_valid_to": str(_pack_entry.get("valid_to") or ""),
                "period_end": str(cycle.period_end),
            },
        )
    return {
        "cycle_id": cycle.pk,
        "employee_count": len(employees),
        "insurance_pack_status": insurance_pack_status,
        "insurance_carried_forward_confirmed": bool(
            insurance_pack_status == "carried_forward" and confirm_carried_forward_insurance
        ),
        **{key: str(money(value)) for key, value in totals.items()},
    }


@transaction.atomic
def send_cycle_to_review(cycle_id, actor=None):
    """إرسال الدورة المحسوبة للمراجعة."""
    cycle = PayrollCycle.objects.select_for_update().get(pk=cycle_id)
    if cycle.status != PayrollCycle.Status.CALCULATED:
        raise ValidationError("لا يمكن إرسال دورة للمراجعة قبل احتسابها.")
    cycle.status = PayrollCycle.Status.REVIEW
    cycle.reviewed_by = actor
    cycle.reviewed_at = timezone.now()
    cycle.save(update_fields=("status", "reviewed_by", "reviewed_at", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="submit",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk}",
        details={"status": "REVIEW"},
    )
    return cycle


@transaction.atomic
def approve_cycle(cycle_id, actor=None):
    """اعتماد الدورة بعد الاحتساب/المراجعة — لا تعديل بعدها إلا بعكس الترحيل."""
    cycle = PayrollCycle.objects.select_for_update().get(pk=cycle_id)
    if cycle.status not in (PayrollCycle.Status.CALCULATED, PayrollCycle.Status.REVIEW):
        raise ValidationError("لا يمكن اعتماد دورة لم تُحتسب بعد.")
    assert_not_self_approval(
        cycle.company_id,
        cycle.created_by_id,
        actor,
        "لا يمكن لمن أنشأ دورة المرتبات اعتمادها بنفسه؛ يعتمدها مستخدم آخر.",
        exc=ValidationError,
    )
    # فصل الاعتماد عن الاحتساب: من حسب الدورة لا يعتمدها، ولو أنشأها غيره.
    assert_not_self_approval(
        cycle.company_id,
        cycle.calculated_by_id,
        actor,
        "لا يمكن لمن احتسب دورة المرتبات اعتمادها بنفسه؛ يعتمدها مستخدم آخر.",
        exc=ValidationError,
    )
    if not cycle.results.exists():
        raise ValidationError("لا توجد نتائج احتساب لاعتمادها.")
    cycle.status = PayrollCycle.Status.APPROVED
    cycle.approved_by = actor
    cycle.approved_at = timezone.now()
    cycle.save(update_fields=("status", "approved_by", "approved_at", "updated_at"))
    # تأكيد إدراج سطور دورات المكافآت التي سحبها احتساب هذه الدورة —
    # بعد الاعتماد لا إعادة احتساب، فالإدراج نهائي ومرة واحدة.
    # لا يُؤكَّد إلا سطر موجود فعلًا في نتائج هذه الدورة: سطر فُك قفله
    # بعد الاحتساب أو خرج من نطاقه يُؤكَّد «مُدرجًا» وهو لم يُدفع، فيضيع.
    present_bonus_lines = {
        (line.calculation_snapshot or {}).get("bonus_line_id")
        for line in PayrollResultLine.objects.filter(result__cycle=cycle).only("calculation_snapshot")
    }
    present_bonus_lines.discard(None)
    present = {line.pk: line for line in BonusLine.objects.filter(pk__in=present_bonus_lines)}
    # سطر في النتائج لكن قفله فُك (أو أُدرج في دورة أخرى) = مكافأة ستُدفع مرتين
    # أو تُؤكَّد وهي ليست محجوزة لهذه الدورة؛ لا اعتماد قبل إعادة الاحتساب.
    if any(line.included_cycle_id != cycle.pk or line.included_at is not None for line in present.values()):
        raise ValidationError(
            "سطور مكافآت في نتائج هذه الدورة لم تعد محجوزة لها (فُك قفلها أو أُدرجت في دورة أخرى)؛ "
            "أعد احتساب الدورة قبل الاعتماد حتى لا تُدفع المكافأة مرتين."
        )
    claimed = BonusLine.objects.filter(pk__in=list(present), included_at__isnull=True)
    run_ids = list(claimed.order_by().values_list("run_id", flat=True).distinct())
    claimed.update(included_at=timezone.now())
    for run in BonusRun.objects.filter(pk__in=run_ids):
        if not run.lines.filter(included_at__isnull=True).exists():
            run.status = BonusRun.Status.INCLUDED
            run.save(update_fields=("status",))
    log_action(
        user=actor,
        company=cycle.company,
        action="approve",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk}",
    )
    return cycle


# HR-17: حساب مديونية صافي المرتب السالب على الموظفين.
PAYROLL_DEBT_ACCOUNT = "1157"


def _payroll_accounts(company):
    """حسابات المرتبات — تُنشأ إن لم توجد (لشركات أُنشئت قبل إضافتها)."""
    return {
        # مسار تجهيز: الربط يسبق، والكود القياسي يُنشأ إن غاب (شركات أُنشئت
        # قبل إضافة الحساب لدليلها). الترحيل نفسه يبقى على القراءة الصارمة.
        "expense": payroll_expense_account_for_seeding(company),
        "payable": payroll_payable_account_for_seeding(company),
        "tax_payable": payroll_tax_payable_account_for_seeding(company),
        # بذر الحساب عند غيابه يبقى كما في fields-a (insurance_payable_account_for_seeding).
        "insurance_payable": insurance_payable_account_for_seeding(company),
        "employer_insurance_expense": employer_insurance_expense_account(company),
        "loan_receivable": employee_loan_receivable_account_for_seeding(company),
        "insurance_receivable": employee_insurance_receivable_account(company),
        # HR-17: صافي المرتب السالب مديونية على الموظف، لا التزام سالب على الشركة.
        "employee_debt": get_or_create_account(company, PAYROLL_DEBT_ACCOUNT),
    }


# تصنيف البند ⇒ (حقل حساب المصروف، حقل حساب المستحق، الاسم العربي) في «ربط الحسابات».
PAYROLL_ACCOUNT_TYPES = {
    "bonus": ("bonus_expense_account", "bonus_payable_account", "المكافآت"),
    "salary_increase": (
        "salary_increase_expense_account",
        "salary_increase_payable_account",
        "العلاوات",
    ),
    "holiday_allowance": (
        "holiday_allowance_expense_account",
        "holiday_allowance_payable_account",
        "بدل العطلات",
    ),
}


def _bonus_limit_amount(value, kind, basic):
    """قيمة حد المكافأة بالمبلغ: النسبة تُحسب من أساسي الموظف نفسه."""
    if value is None:
        return None
    if kind == "percent":
        return money(basic * value / Decimal("100"))
    return money(value)


def clamp_bonus_amount(run, basic, amount):
    """تظبيط مكافأة على حديها — (المبلغ، علامة الحد). فاضيين = بلا قيد."""
    low = _bonus_limit_amount(run.min_value, run.min_type, basic)
    high = _bonus_limit_amount(run.max_value, run.max_type, basic)
    if low is not None and high is not None and low > high:
        raise ValidationError({"max_value": "الحد الأقصى أقل من الحد الأدنى لهذا الموظف — راجع القيمتين."})
    if low is not None and amount < low:
        return low, "min"
    if high is not None and amount > high:
        return high, "max"
    return amount, ""


def _monthly_daily_divisor(company):
    """مقسم أجر اليوم الشهري من أحدث مجموعة قواعد — ٣٠ افتراضيًا."""
    from .models import PayrollRuleSet

    rule_set = PayrollRuleSet.objects.filter(company=company).order_by("-effective_from", "-pk").first()
    raw = (rule_set.configuration if rule_set is not None else {}).get("monthly_daily_divisor", 30)
    try:
        divisor = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("30")
    return divisor if divisor.is_finite() and divisor > 0 else Decimal("30")


def payroll_type_accounts(company, account_type):
    """حسابا المصروف والمستحق لنوع بند: (المصروف، المستحق، استُخدم القياسي؟).

    قرار أحمد ٢٩/١٢: غياب ربط النوع **لا يوقف ترحيل المرتبات** — الشركات
    القائمة ماكانتش هتقدر ترحّل لحد ما تربط ست حسابات. فالناقص يرجع للحسابين
    القياسيين 6200/2200، والقيمة الثالثة `True` تخلّي المستدعي يطلّع تحذيرًا
    ظاهرًا وسطر تدقيق. الرفض فقط لو الحساب القياسي نفسه غير موجود.
    """
    from accounting.models import AccountingSettings

    expense_field, payable_field, label = PAYROLL_ACCOUNT_TYPES[account_type]
    settings = AccountingSettings.objects.filter(company=company).first()
    expense = getattr(settings, expense_field, None) if settings is not None else None
    payable = getattr(settings, payable_field, None) if settings is not None else None
    if expense is not None and payable is not None:
        return expense, payable, False
    # القياسيان: مصروف الرواتب المجمّع والمستحق المجمّع.
    expense = expense or get_or_create_account(company, PAYROLL_EXPENSE_CODE)
    payable = payable or get_or_create_account(company, PAYROLL_PAYABLE_CODE)
    if expense is None or payable is None:
        raise ValidationError(
            f"حسابات {label} غير مربوطة، والحسابان القياسيان (6200/2200) غير موجودين — "
            "اربط النوع أو أنشئ الحسابين القياسيين قبل ترحيل الدورة."
        )
    return expense, payable, True


def _typed_earning_lines(result):
    """سطور الاستحقاق المصنَّفة (مكافأة/علاوة/بدل عطلات) في نتيجة موظف."""
    out = {}
    for line in result.lines.all():
        if line.display_only or line.kind_snapshot != "earning" or line.amount <= 0:
            continue
        component = line.component
        account_type = getattr(component, "account_type", "") if component is not None else ""
        if account_type in PAYROLL_ACCOUNT_TYPES:
            out.setdefault(account_type, []).append(line)
    return out


def _payroll_loan_lines(results):
    """سطور أقساط السلف الفعلية في نتائج فرع (بلا سطور العرض)."""
    return [
        line
        for result in results
        for line in result.lines.all()
        if line.code_snapshot.startswith("LOAN-") and line.kind_snapshot == "deduction" and not line.display_only
    ]


def _settle_loan_installments(cycle, results):
    """تسوية أقساط السلف عند **الترحيل** لا عند الصرف.

    قيد الترحيل بيدائن 1150 فورًا (القسط اتحصّل من الأجر)، فلازم السلفة
    تنقص في نفس اللحظة؛ تحديثها عند الصرف كان يترك فرقًا بين الدفتر
    والشاشة (10,000 في ديسمبر). الصرف بعد كده كاش ومالوش دعوة بالسلفة.
    """
    loan_lines = _payroll_loan_lines(results)
    if not loan_lines:
        return
    locked_installments = {
        item.pk: item
        for item in LoanInstallment.objects.select_for_update()
        .select_related("loan")
        .filter(pk__in=[line.calculation_snapshot.get("installment_id") for line in loan_lines])
    }
    locked_loans = {
        loan.pk: loan
        for loan in EmployeeLoan.objects.select_for_update().filter(
            pk__in={item.loan_id for item in locked_installments.values()}
        )
    }
    for line in loan_lines:
        installment = locked_installments[line.calculation_snapshot.get("installment_id")]
        remaining = money(installment.effective_amount - installment.paid_amount)
        if line.amount > remaining:
            raise ValidationError("قيمة قسط السلفة المرحّل تتجاوز الرصيد المستحق.")
        loan = locked_loans[installment.loan_id]
        installment.loan = loan
        if line.amount > money(loan.outstanding_balance):
            raise ValidationError("خصم السلفة يتجاوز رصيدها المستحق؛ راجع التسوية قبل الترحيل.")
        installment.paid_amount = money(installment.paid_amount + line.amount)
        installment.status = (
            LoanInstallment.Status.PAID
            if installment.paid_amount >= installment.effective_amount
            else LoanInstallment.Status.PARTIAL
        )
        installment.paid_date = cycle.payment_date if installment.status == LoanInstallment.Status.PAID else None
        installment.payroll_cycle = cycle
        installment.save(update_fields=("paid_amount", "paid_date", "status", "payroll_cycle"))
        loan.outstanding_balance = max(Decimal("0"), money(loan.outstanding_balance - line.amount))
        if loan.outstanding_balance == 0:
            loan.status = EmployeeLoan.Status.SETTLED
        loan.save(update_fields=("outstanding_balance", "status"))


def _restore_loan_installments(results):
    """إرجاع أقساط السلف عند عكس **الترحيل** (عكس الصرف لا يمسّها)."""
    for line in _payroll_loan_lines(results):
        installment = (
            LoanInstallment.objects.select_for_update()
            .select_related("loan")
            .get(pk=line.calculation_snapshot.get("installment_id"))
        )
        installment.paid_amount = money(max(Decimal("0"), installment.paid_amount - line.amount))
        installment.status = (
            LoanInstallment.Status.PAID
            if installment.paid_amount >= installment.effective_amount
            else LoanInstallment.Status.DUE
            if installment.paid_amount == 0
            else LoanInstallment.Status.PARTIAL
        )
        installment.paid_date = None
        installment.payroll_cycle = None
        installment.save(update_fields=("paid_amount", "paid_date", "status", "payroll_cycle"))
        loan = installment.loan
        loan.outstanding_balance = money(loan.outstanding_balance + line.amount)
        if loan.status == EmployeeLoan.Status.SETTLED:
            loan.status = EmployeeLoan.Status.ACTIVE
        loan.save(update_fields=("outstanding_balance", "status"))


def _newer_posted_cycle(cycle):
    """أحدث دورة مرحّلة/مصروفة بعد هذه الدورة — تكسر ترتيب الترحيل الزمني.

    الترحيل يرفض دورة أقدم من آخر دورة مرحّلة. فلو انعكس ترحيل/صرف دورة
    قديمة وهي محاطة بدورات أحدث، تبقى بلا سبيل للعودة: إعادة ترحيلها
    تُرفض، فمرتباتها تخرج من الدفتر حتى تُعكس كل الأحدث بالترتيب.
    """
    return (
        PayrollCycle.objects.filter(
            company=cycle.company,
            period_end__gt=cycle.period_end,
            status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
        )
        .exclude(pk=cycle.pk)
        .order_by("period_end")
        .first()
    )


@transaction.atomic
def post_payroll_cycle(cycle_id, actor=None):
    """ترحيل استحقاق دورة المرتبات: قيد لكل فرع عبر post_journal."""
    cycle = PayrollCycle.objects.select_for_update().select_related("company").get(pk=cycle_id)
    if cycle.status != PayrollCycle.Status.APPROVED:
        raise ValidationError("يجب اعتماد دورة المرتبات قبل الترحيل المحاسبي.")
    already_posted = cycle.postings.filter(is_current=True, journal_entry__status=JournalEntry.Status.POSTED)
    if already_posted.exists():
        raise ValidationError("تم ترحيل هذه الدورة من قبل.")
    if not cycle.results.exists():
        raise ValidationError("لا توجد نتائج احتساب لترحيلها.")
    accounts = _payroll_accounts(cycle.company)
    # HR-17 (أ): تحذيرات الترحيل — تُرجَع مع النتيجة ولا توقف الترحيل.
    warnings = []
    standard_fallback_types = set()
    # order_by() يلغي ترتيب النموذج (employee__code) الذي كان يدخل
    # في DISTINCT فيكرر الفرع مرة لكل موظف ويرحّل الدورة مضاعفة.
    results_by_branch = {}
    for result in cycle.results.select_related("employee").order_by():
        results_by_branch.setdefault(result.branch_id or result.employee.branch_id, []).append(result.pk)
    branch_ids = list(results_by_branch)
    if not branch_ids or None in branch_ids:
        raise ValidationError("يجب إسناد كل موظفي دورة المرتبات إلى فرع قبل الترحيل.")
    if len(branch_ids) != len(set(branch_ids)):
        raise ValidationError("توجد فروع مكررة في ترحيل دورة المرتبات؛ أوقف الترحيل وراجع النتائج.")
    if cycle.postings.filter(is_current=True, branch_id__in=branch_ids).exists():
        raise ValidationError("يوجد ترحيل حالي لهذه الدورة في أحد الفروع؛ لا يمكن الترحيل مرتين.")
    # الترحيل بالترتيب الزمني: دورة أقدم من آخر دورة مرحّلة كانت تُرحَّل بعدها
    # فتدخل استقطاعاتها بعد حساب تسوية سنوية، فتخرج السنة باستقطاع زائد.
    newer_posted = _newer_posted_cycle(cycle)
    if newer_posted is not None:
        raise ValidationError(
            f"فيه دورة أحدث مرحّلة ({newer_posted.period_start} — {newer_posted.period_end}). "
            "رحّل بالترتيب الزمني: اعكس صرفها (لو مصروفة) ثم اعكس ترحيلها، رحّل الأقدم، "
            "أعد احتسامها، ثم رحّلها تاني."
        )

    def _snapshot_account(line, key):
        """حساب من لقطة السطر (وقت الاحتساب) — لا الحساب الحالي للعنصر."""
        account_id = (line.calculation_snapshot or {}).get(key)
        return ChartOfAccount.objects.filter(pk=account_id).first() if account_id else None

    posted = []
    for branch_id in branch_ids:
        results = (
            cycle.results.filter(pk__in=results_by_branch[branch_id])
            .select_related("employee")
            .prefetch_related("lines__component")
        )
        lines = []

        def _center(account):
            """مركز تكلفة سطر المصروف: لقطة النتيجة، وإلا مركز الموظف الحالي.

            قيد اليومية يرفض المركز على غير حسابات 6xxx ويرفض المركز المعطّل،
            وسطر المرتبات قد يقع على حساب غير مصروف (أصل/التزام) — فلا نمرّر
            مركزًا هناك. المركز المعطّل يُترك فارغًا بدل أن يوقف ترحيل
            المرتبات: التعطيل يوقف الإسناد الجديد، والمرتب يبقى واجب الترحيل.
            """
            center = result.cost_center or result.employee.cost_center
            if center is None or not center.is_active or account is None:
                return None
            if account.kind != ChartOfAccount.Kind.EXPENSE or not str(account.code).startswith("6"):
                return None
            return center

        for result in results:
            if result.net_pay < 0:
                # HR-17 (أ): الصافي السالب مديونية على الموظف ولا يوقف ترحيل
                # الدورة — موظف واحد بإجازة بدون أجر كان يجمّد مرتبات الشركة
                # كلها. لا يُخصم تلقائيًا من مرتب لاحق؛ يُسوَّى بقيد يدوي أو
                # عند نهاية الخدمة، ويظهر في ملف الموظف وتقرير الأعمار.
                debt = money(-result.net_pay)
                lines.append(
                    {
                        "account": accounts["employee_debt"],
                        "debit": debt,
                        "credit": Decimal("0"),
                        "description": (
                            f"مديونية صافي مرتب {result.employee.full_name_ar} "
                            f"[EMP-{result.employee.pk}] دورة {cycle.period_start} — {cycle.period_end}"
                        ),
                    }
                )
                warnings.append(
                    {
                        "employee_id": result.employee.pk,
                        "employee_code": result.employee.code,
                        "amount": str(debt),
                        "message": (
                            f"صافي مرتب {result.employee.code} سالب ({result.net_pay}): "
                            f"سُجّلت مديونية {debt} على الموظف في 1157 — بلا خصم تلقائي."
                        ),
                    }
                )
            # الأنواع المصنَّفة: قيد مستقل لكل نوع (مدين مصروف النوع / دائن
            # مستحقه) بدل تجميعها على 6200/2200، والمبلغ يتشال من صافي 2200
            # لأن الالتزام بقي على مستحق النوع لا على مستحق المرتب.
            typed_line_ids = set()
            typed_total = Decimal("0")
            for account_type, typed_lines in _typed_earning_lines(result).items():
                type_expense, type_payable, used_standard = payroll_type_accounts(cycle.company, account_type)
                if used_standard:
                    standard_fallback_types.add(PAYROLL_ACCOUNT_TYPES[account_type][2])
                    warnings.append(
                        {
                            "employee_code": result.employee.code,
                            "employee_name": result.employee.full_name_ar,
                            "amount": "0",
                            "message": (
                                f"النوع «{PAYROLL_ACCOUNT_TYPES[account_type][2]}» غير مربوط في «ربط الحسابات»: "
                                "استُخدم الحساب القياسي 6200/2200."
                            ),
                        }
                    )
                for typed_line in typed_lines:
                    typed_line_ids.add(typed_line.pk)
                    typed_total += typed_line.amount
                    lines.append(
                        {
                            "account": type_expense,
                            "debit": typed_line.amount,
                            "credit": Decimal("0"),
                            "description": typed_line.name_snapshot,
                            "cost_center": _center(type_expense),
                        }
                    )
                    lines.append(
                        {
                            "account": type_payable,
                            "debit": Decimal("0"),
                            "credit": typed_line.amount,
                            "description": typed_line.name_snapshot,
                        }
                    )
            for line in result.lines.all():
                if line.pk in typed_line_ids:
                    # اتحسب في زوج النوع فوق — لا يتكرر على 6200.
                    continue
                component = line.component
                if line.code_snapshot in ("EMPLOYER_SHARE_DISPLAY", "EMPLOYER_SHARE_OFFSET"):
                    continue
                if line.code_snapshot in ("TAX-SETTLE", "TAX-SETTLE-CARRY") and not line.display_only:
                    # التسوية على حساب الضريبة المستحقة وحده: استقطاع دائن
                    # وردّ مدين، والصافي أصلاً يشمل الردّ/الخصم.
                    tax_payable = (
                        _snapshot_account(line, "payable_account_id")
                        or (component.payable_account if component else None)
                        or accounts["tax_payable"]
                    )
                    if line.kind_snapshot == "earning":
                        lines.append(
                            {
                                "account": tax_payable,
                                "debit": line.amount,
                                "credit": Decimal("0"),
                                "description": line.name_snapshot,
                            }
                        )
                    else:
                        lines.append(
                            {
                                "account": tax_payable,
                                "debit": Decimal("0"),
                                "credit": line.amount,
                                "description": line.name_snapshot,
                            }
                        )
                elif line.kind_snapshot == "earning" and not line.display_only:
                    account = (
                        _snapshot_account(line, "expense_account_id")
                        or (component.expense_account if component and component.expense_account_id else None)
                        or accounts["expense"]
                    )
                    if line.amount > 0:
                        lines.append(
                            {
                                "account": account,
                                "debit": line.amount,
                                "credit": Decimal("0"),
                                "description": line.name_snapshot,
                                "cost_center": _center(account),
                            }
                        )
                elif line.kind_snapshot == "employer_share" and line.display_only:
                    method = (line.calculation_snapshot or {}).get("method") or (
                        component.method if component else None
                    )
                    if method == (component.Method.EMPLOYER_INSURANCE if component else "employer_insurance"):
                        expense = (
                            _snapshot_account(line, "expense_account_id")
                            or (component.expense_account if component else None)
                            or accounts["employer_insurance_expense"]
                        )
                        payable = (
                            _snapshot_account(line, "payable_account_id")
                            or (component.payable_account if component else None)
                            or accounts["insurance_payable"]
                        )
                    else:
                        expense = (
                            _snapshot_account(line, "expense_account_id")
                            or (component.expense_account if component else None)
                            or accounts["employer_insurance_expense"]
                        )
                        payable = (
                            _snapshot_account(line, "payable_account_id")
                            or (component.payable_account if component else None)
                            or accounts["insurance_payable"]
                        )
                    if line.amount > 0:
                        lines.append(
                            {
                                "account": expense,
                                "debit": line.amount,
                                "credit": Decimal("0"),
                                "description": line.name_snapshot,
                                "cost_center": _center(expense),
                            }
                        )
                        lines.append(
                            {
                                "account": payable,
                                "debit": Decimal("0"),
                                "credit": line.amount,
                                "description": line.name_snapshot,
                            }
                        )
                elif line.code_snapshot == "INS-REC-DED" and not line.display_only:
                    # استرداد مديونية تأمينات: يخفّض الصافي ويقفل أصل 1155
                    lines.append(
                        {
                            "account": accounts["insurance_receivable"],
                            "debit": Decimal("0"),
                            "credit": line.amount,
                            "description": (
                                f"{line.name_snapshot} — {result.employee.full_name_ar} [EMP-{result.employee_id}]"
                            ),
                        }
                    )
                elif line.code_snapshot == "INS-RECV" and not line.display_only:
                    # مديونية تأمينات على الموظف: مدين حساب مستقل (1155)،
                    # والالتزام الكامل على 2210 سُجّل مع سطر حصة صاحب العمل.
                    # مدين مديونية الموظف + دائن التزام المصلحة بنفس المبلغ:
                    # الالتزام الكامل (حصتان) يبقى على 2210، والشركة لا
                    # تتحمل من حصة الأيام غير العاملة شيئًا.
                    lines.append(
                        {
                            "account": accounts["insurance_receivable"],
                            "debit": line.amount,
                            "credit": Decimal("0"),
                            # العلامة [EMP-<id>] هي مفتاح المديونية: الاسم
                            # وحده يخلط الموظفين عند تشابه الأسماء.
                            "description": (
                                f"{line.name_snapshot} — {result.employee.full_name_ar} [EMP-{result.employee_id}]"
                            ),
                        }
                    )
                    lines.append(
                        {
                            "account": accounts["insurance_payable"],
                            "debit": Decimal("0"),
                            "credit": line.amount,
                            "description": line.name_snapshot,
                        }
                    )
                elif line.code_snapshot == "SICK-DED" and not line.display_only:
                    # الجزء غير المدفوع من المرضية ليس التزامًا على أحد: يخفّض
                    # مصروف المرتب نفسه على حساب سطر BASIC. بلا هذا الفرع كان
                    # السطر يسقط على مسار الاستقطاع العام فيُطلب له حساب
                    # مستحقات غير موجود، فيُرفض ترحيل الدورة كلها.
                    basic_account = _snapshot_account(line, "expense_account_id")
                    if basic_account is None:
                        for basic_line in result.lines.all():
                            if basic_line.code_snapshot == "BASIC":
                                basic_account = _snapshot_account(basic_line, "expense_account_id")
                                break
                    account = basic_account or accounts["expense"]
                    if line.amount > 0:
                        lines.append(
                            {
                                "account": account,
                                "debit": Decimal("0"),
                                "credit": line.amount,
                                "description": line.name_snapshot,
                                "cost_center": _center(account),
                            }
                        )
                elif line.code_snapshot.startswith("DISC-") and not line.display_only:
                    # جزاء: خصم من صافي المرتب لا يستحق لأي طرف خارجي، فيخفّض
                    # مصروف المرتب نفسه على حساب سطر BASIC (نفس مسار SICK-DED).
                    # بلا هذا الفرع كان السطر يسقط على مسار الاستقطاع العام
                    # فيُطلب له حساب مستحقات غير موجود، فيُرفض ترحيل الدورة
                    # كلها لأجل جزاء ٣٠٠ — وهو ما كان يوقف أي دورة فيها جزاء.
                    basic_account = _snapshot_account(line, "expense_account_id")
                    if basic_account is None:
                        for basic_line in result.lines.all():
                            if basic_line.code_snapshot == "BASIC":
                                basic_account = _snapshot_account(basic_line, "expense_account_id")
                                break
                    account = basic_account or accounts["expense"]
                    if line.amount > 0:
                        lines.append(
                            {
                                "account": account,
                                "debit": Decimal("0"),
                                "credit": line.amount,
                                "description": line.name_snapshot,
                                "cost_center": _center(account),
                            }
                        )
                elif line.kind_snapshot == "deduction" and not line.display_only:
                    if line.code_snapshot.startswith("LOAN-"):
                        installment_id = line.calculation_snapshot.get("installment_id")
                        installment = LoanInstallment.objects.select_related("loan", "loan__receivable_account").get(
                            pk=installment_id
                        )
                        account = installment.loan.receivable_account or accounts["loan_receivable"]
                    elif (line.calculation_snapshot or {}).get("method") == (
                        component.Method.EMPLOYEE_INSURANCE if component else "employee_insurance"
                    ):
                        account = (
                            _snapshot_account(line, "payable_account_id")
                            or (component.payable_account if component else None)
                            or accounts["insurance_payable"]
                        )
                    elif (line.calculation_snapshot or {}).get("method") == (
                        component.Method.PROGRESSIVE_TAX if component else "progressive_tax"
                    ):
                        account = (
                            _snapshot_account(line, "payable_account_id")
                            or (component.payable_account if component else None)
                            or accounts["tax_payable"]
                        )
                    else:
                        account = _snapshot_account(line, "payable_account_id") or (
                            component.payable_account if component else None
                        )
                        if account is None:
                            raise ValidationError(
                                f"عنصر الاستقطاع {line.name_snapshot} بلا حساب مستحقات؛ اربطه بحساب قبل الترحيل."
                            )
                    if line.amount > 0:
                        lines.append(
                            {
                                "account": account,
                                "debit": Decimal("0"),
                                "credit": line.amount,
                                "description": line.name_snapshot,
                            }
                        )
            net_after_types = (result.net_pay or Decimal("0")) - typed_total
            if net_after_types > 0:
                lines.append(
                    {
                        "account": accounts["payable"],
                        "debit": Decimal("0"),
                        "credit": net_after_types,
                        "description": f"صافي مرتب {result.employee.full_name_ar}",
                    }
                )
            elif net_after_types < 0 and (result.net_pay or Decimal("0")) >= 0:
                # الصافي موجب لكن الأنواع المصنَّفة استهلكته: الجزء الزائد
                # مدين على مستحق المرتب (الالتزام انتقل لمستحق النوع)، فيتوازن
                # القيد. أما الصافي السالب فمديونيته سُجّلت في 1157 فوق —
                # ولا يُقيَّد على 2200 مرة ثانية وإلا اختل التوازن بالفرق نفسه.
                lines.append(
                    {
                        "account": accounts["payable"],
                        "debit": -net_after_types,
                        "credit": Decimal("0"),
                        "description": f"نقل مستحق نوع من صافي مرتب {result.employee.full_name_ar}",
                    }
                )
        if len(lines) < 2:
            # لا قيد فقط لما كل نتائج الفرع أصفار؛ أي حالة أخرى تبقى خطأً.
            branch_results = cycle.results.filter(pk__in=results_by_branch[branch_id])
            non_zero = branch_results.exclude(
                Q(earnings_total=0) & Q(employee_deductions_total=0) & Q(employer_share_total=0)
            ).exists()
            if non_zero:
                raise ValidationError("لا توجد بنود محاسبية كافية لترحيل هذه الدورة.")
            from core.models import Branch as _Branch

            branch = _Branch.objects.get(pk=branch_id, company=cycle.company)
            log_action(
                user=actor,
                company=cycle.company,
                action="post",
                resource_type="payroll_cycle",
                object_id=cycle.pk,
                branch=branch,
                label=f"دورة مرتبات {cycle.period_start} — {cycle.period_end}",
                details={"event": "payroll_posted_without_entry", "reason": "لا مبالغ في الفرع"},
            )
            posted.append(
                {
                    "branch_id": branch.pk,
                    "branch_name": branch.name,
                    "journal_entry_id": None,
                    "entry_number": "",
                    "amount": "0",
                }
            )
            continue
        entry = post_journal(
            company=cycle.company,
            entry_date=cycle.period_end,
            description=(f"استحقاق مرتبات الفترة {cycle.period_start} إلى {cycle.period_end}"),
            lines=lines,
            source_type="payroll",
            source_id=str(cycle.pk),
            created_by=actor,
            branch=branch_id,
        )
        from core.models import Branch

        branch = Branch.objects.get(pk=branch_id, company=cycle.company)
        PayrollPosting.objects.create(cycle=cycle, branch=branch, journal_entry=entry)
        # القسط يتسوّى مع القيد الذي يعترف بخصمه، لا مع الصرف.
        _settle_loan_installments(cycle, results)
        posted.append(
            {
                "branch_id": branch.pk,
                "branch_name": branch.name,
                "journal_entry_id": entry.pk,
                "entry_number": entry.number,
            }
        )
    # أول قيد فعلي، مش أول فرع: فرع بمرتبات صفرية بيترحّل بلا قيد
    # (journal_entry_id=None)، فلو كان الأول كانت الدورة كلها تفشل بـ
    # JournalEntry.DoesNotExist رغم إن الترحيل نجح لكل الفروع.
    first_entry_id = next((row["journal_entry_id"] for row in posted if row.get("journal_entry_id")), None)
    if first_entry_id is not None:
        cycle.journal_entry = JournalEntry.objects.get(pk=first_entry_id)
    cycle.status = PayrollCycle.Status.POSTED
    cycle.posted_by = actor
    cycle.posted_at = timezone.now()
    cycle.save(update_fields=("journal_entry", "status", "posted_by", "posted_at", "updated_at"))
    if standard_fallback_types:
        # أثر التدقيق: أي نوع رُحّل على الحساب القياسي لعدم ربطه (قرار أحمد ٢٩/١٢).
        log_action(
            user=actor,
            company=cycle.company,
            action="update",
            resource_type="payroll_cycle",
            object_id=cycle.pk,
            label=f"دورة {cycle.pk}",
            details={
                "standard_accounts_used": sorted(standard_fallback_types),
                "note": "أنواع غير مربوطة في «ربط الحسابات» رُحّلت على 6200/2200 القياسيين.",
            },
        )
    log_action(
        user=actor,
        company=cycle.company,
        action="post",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk}",
    )
    return {"cycle_id": cycle.pk, "status": cycle.status, "postings": posted, "warnings": warnings}


def payroll_cycle_due(cycle):
    """صافي الدورة الموجب: ما يجب صرفه من الخزينة (السالب مديونية لا يُصرف).

    قراءة بحتة (جمع net_pay) — بلا `transaction.atomic` وبلا حدث تدقيق: وسمها
    ذرّية كان يجعل حارس التدقيق يعدّها دالة تعديل بلا أثر.
    """
    return money(sum((max(row.net_pay, Decimal("0")) for row in cycle.results.all()), Decimal("0")))


def payroll_cycle_paid_total(cycle):
    """ما صُرف فعلًا على الدورة: دفعات جزئية + صرف كامل قديم لم يُعكس."""
    paid = Decimal("0")
    for payment in cycle.payments.filter(reversal_transaction__isnull=True):
        paid += payment.amount
    for posting in cycle.postings.filter(is_current=True).select_related("payment_treasury_transaction"):
        txn = posting.payment_treasury_transaction
        if txn is not None and posting.payment_reversal_transaction_id is None:
            paid += txn.amount
    return money(paid)


def payroll_cycle_remaining(cycle):
    """المتبقي على الدورة من صافيها بعد كل الدفعات."""
    return money(payroll_cycle_due(cycle) - payroll_cycle_paid_total(cycle))


@transaction.atomic
def pay_payroll_cycle(
    cycle_id,
    treasury_account_id,
    actor=None,
    branch_scope=None,
    amount=None,
    payment_date=None,
):
    """صرف من صافي الدورة — دفعة كاملة أو **دفعة جزئية** بتاريخها.

    قرار أحمد ٢٨/١٢/٢٠٢٦: الصرف الجزئي فعلي (دفعات على نفس الدورة، لكل
    دفعة تاريخها)، والخدمة ترفض **الزيادة عن المتبقي** فقط. أول دفعة
    تغطي الصافي كله تمشي على المسار القديم (حركة لكل فرع)، وأي دفعة
    أقل تُسجَّل في `PayrollCyclePayment` بحركة خزينة واحدة على 2200.
    """
    cycle = PayrollCycle.objects.select_for_update().select_related("company").get(pk=cycle_id)
    if cycle.status == PayrollCycle.Status.PAID:
        raise ValidationError("الدورة مصروفة بالكامل — لا يوجد متبقٍ للصرف.")
    if cycle.status != PayrollCycle.Status.POSTED:
        raise ValidationError("يجب ترحيل استحقاق المرتبات محاسبيًا قبل الصرف.")
    # صرف بتاريخ دفع مستقبلي كان يخرج النقد من الخزينة اليوم: الرصيد
    # ينقص قبل يوم الصرف، وكشف الخزينة يخالف البنك. الصرف لا يسبق تاريخه.
    today = clock_today()
    effective_date = cycle.payment_date
    if payment_date not in (None, ""):
        try:
            effective_date = date.fromisoformat(str(payment_date))
        except ValueError:
            raise ValidationError({"payment_date": "تاريخ الصرف غير صالح."}) from None
    if effective_date > today:
        raise ValidationError(
            f"تاريخ الصرف ({effective_date}) في المستقبل — لا يُصرف قبل يوم الصرف. اختر اليوم ({today}) أو أقدم."
        )
    postings = list(cycle.postings.filter(is_current=True).select_related("branch").order_by("branch__name"))
    if not postings:
        raise ValidationError("لا توجد قيود مرتبات جاهزة للصرف.")
    posting_branch_ids = [item.branch_id for item in postings]
    if len(posting_branch_ids) != len(set(posting_branch_ids)):
        raise ValidationError("يوجد أكثر من ترحيل حالي لنفس الفرع في دورة المرتبات؛ رُفض الصرف حتى لا يتضاعف.")
    try:
        treasury_account = TreasuryAccount.objects.select_for_update().get(pk=treasury_account_id)
    except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
        raise ValidationError("حساب الخزينة المحدد غير موجود أو أن رقمه غير صالح.") from None
    if treasury_account.company_id != cycle.company_id or not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط أو لا يتبع الشركة.")
    # نطاق الفرع: مستخدم محدود بفرع لا يصرف دورة من خزينة فرع آخر
    # (نفس حارس السلف/العهد؛ كان مفقودًا هنا وحده).
    _assert_branch_scope(branch_scope, treasury_account=treasury_account)
    # قفل حساب التزام المرتبات (2200) قبل قراءة رصيده: دورتان
    # متزامنتان كانتا تقرآن نفس الرصيد وتعتمدان عليه فتُصرف نفس
    # الالتزام مرتين.
    liability_account = payroll_payable_account(cycle.company)
    ChartOfAccount.objects.select_for_update().filter(pk=liability_account.pk).first()
    due = payroll_cycle_due(cycle)
    paid_before = payroll_cycle_paid_total(cycle)
    remaining = money(due - paid_before)
    if remaining <= 0:
        raise ValidationError(f"الدورة مصروفة بالكامل — المتبقي ({remaining}).")
    # المبلغ: فارغ = المتبقي كله؛ وإلا دفعة جزئية لا تزيد عن المتبقي.
    if amount in (None, ""):
        requested = remaining
    else:
        try:
            requested = money(Decimal(str(amount)))
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError({"amount": "مبلغ الصرف غير صالح."}) from None
        if requested <= 0:
            raise ValidationError({"amount": "مبلغ الصرف يجب أن يكون أكبر من صفر."})
        if requested > remaining:
            raise ValidationError(f"المبلغ المطلوب ({requested}) أكبر من المتبقي على الدورة ({remaining}).")
    available = available_liability_balance(cycle.company)
    if available < requested:
        raise ValidationError(
            f"رصيد التزام المرتبات ({available}) لا يغطي المطلوب صرفه ({requested})؛ تسوية أو صرف سابق يستهلكه."
        )
    accounts = _payroll_accounts(cycle.company)
    full_first_payment = requested == remaining and paid_before == 0
    if not full_first_payment:
        # دفعة جزئية: حركة خزينة واحدة على التزام المرتبات، بتاريخها.
        txn = post_treasury_transaction(
            company=cycle.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=requested,
            transaction_date=effective_date,
            description=f"صرف مرتبات دورة {cycle.pk} — دفعة جزئية",
            counterpart_account=accounts["payable"],
            created_by=actor,
        )
        payment = PayrollCyclePayment.objects.create(
            cycle=cycle,
            treasury_account=treasury_account,
            amount=requested,
            payment_date=effective_date,
            treasury_transaction=txn,
            journal_entry=txn.journal_entry,
            created_by=actor,
        )
        if requested == remaining:
            cycle.status = PayrollCycle.Status.PAID
            cycle.paid_by = actor
            cycle.paid_at = timezone.now()
            cycle.save(update_fields=("status", "paid_by", "paid_at", "updated_at"))
        log_action(
            user=actor,
            company=cycle.company,
            action="post",
            resource_type="payroll_cycle",
            object_id=cycle.pk,
            label=f"دورة {cycle.pk} — صرف جزئي",
            details={
                "amount": str(requested),
                "payment_id": payment.pk,
                "remaining": str(money(remaining - requested)),
            },
        )
        return {
            "cycle_id": cycle.pk,
            "status": cycle.status,
            "amount": str(requested),
            "remaining": str(money(remaining - requested)),
            "payment_id": payment.pk,
            "payments": [
                {
                    "payment_id": payment.pk,
                    "treasury_transaction_id": txn.pk,
                    "journal_entry_id": txn.journal_entry_id,
                    "amount": str(requested),
                    "payment_date": effective_date.isoformat(),
                }
            ],
        }
    payments = []
    for posting in postings:
        results = [
            row
            for row in cycle.results.select_related("employee").prefetch_related("lines")
            if (row.branch_id or row.employee.branch_id) == posting.branch_id
        ]
        amount_for_branch = money(sum((max(row.net_pay, Decimal("0")) for row in results), Decimal("0")))
        # فرع بلا صافي موجب (كل موظفيه في إجازة بدون راتب مثلًا) لا يوقف صرف
        # بقية الفروع: لا حركة خزينة له ولا سطر صرف، وتُصرف الفروع الموجبة.
        # صافي الموظف السالب مديونية مسجَّلة في 1157 لا يخفض ما يُدفع لغيره.
        if amount_for_branch == 0:
            continue
        payments.append((posting, results, amount_for_branch))
    total_net = money(sum((amount_for_branch for _, _, amount_for_branch in payments), Decimal("0")))
    available = available_liability_balance(cycle.company)
    if total_net > available:
        raise ValidationError(
            f"التزام المرتبات المتاح ({available}) لا يغطي صافي الدورة ({total_net}) — "
            "جزء من الصافي صُرف بتسوية سابقة على الالتزام؛ اعكس التسوية ثم اصرف الدورة."
        )
    paid = []
    for posting, results, amount_for_branch in payments:
        txn = post_treasury_transaction(
            company=cycle.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=amount_for_branch,
            transaction_date=effective_date,
            description=f"صرف مرتبات دورة {cycle.pk} — {posting.branch.name}",
            counterpart_account=accounts["payable"],
            created_by=actor,
        )
        # قيد الصرف قفل 2200 بكامل الصافي (بما فيه الأنواع المصنَّفة)، فالأنواع
        # تُعاد تسويتها من مستحق المرتب إلى مستحق نوعها — فيقفل مستحق النوع
        # نفسه ويبقى 2200 على المرتب وحده (قرار أحمد ٢٨/١٢/٢٠٢٦).
        typed_by_type = {}
        for result in results:
            for account_type, typed_lines in _typed_earning_lines(result).items():
                typed_by_type[account_type] = typed_by_type.get(account_type, Decimal("0")) + sum(
                    (typed_line.amount for typed_line in typed_lines), Decimal("0")
                )
        if typed_by_type:
            reclass_lines = []
            for account_type, typed_amount in typed_by_type.items():
                _type_expense, type_payable, _used_standard = payroll_type_accounts(cycle.company, account_type)
                label = PAYROLL_ACCOUNT_TYPES[account_type][2]
                reclass_lines.append(
                    {
                        "account": type_payable,
                        "debit": typed_amount,
                        "credit": Decimal("0"),
                        "description": f"صرف {label} — دورة {cycle.pk}",
                    }
                )
                reclass_lines.append(
                    {
                        "account": accounts["payable"],
                        "debit": Decimal("0"),
                        "credit": typed_amount,
                        "description": f"تسوية {label} من مستحق المرتب — دورة {cycle.pk}",
                    }
                )
            post_journal(
                company=cycle.company,
                entry_date=cycle.payment_date,
                description=f"تسوية مستحقات الأنواع المصنَّفة مع صرف دورة {cycle.pk}",
                lines=reclass_lines,
                source_type="payroll_type_payment",
                source_id=str(cycle.pk),
                created_by=actor,
                branch=posting.branch,
            )
        posting.payment_treasury_transaction = txn
        posting.payment_journal_entry = txn.journal_entry
        posting.payment_reversal_transaction = None
        posting.save(
            update_fields=("payment_treasury_transaction", "payment_journal_entry", "payment_reversal_transaction")
        )
        paid.append(
            {
                "branch_id": posting.branch_id,
                "branch_name": posting.branch.name,
                "treasury_transaction_id": txn.pk,
                "journal_entry_id": txn.journal_entry_id,
                "amount": str(amount_for_branch),
            }
        )
    cycle.status = PayrollCycle.Status.PAID
    cycle.paid_by = actor
    cycle.paid_at = timezone.now()
    cycle.save(update_fields=("status", "paid_by", "paid_at", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="post",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk} — صرف",
        details={"payments": len(paid)},
    )
    return {
        "cycle_id": cycle.pk,
        "status": cycle.status,
        "amount": str(total_net),
        "remaining": "0.00",
        "payments": paid,
    }


def reverse_payroll_payment(cycle_id, actor=None):
    """عكس صرف المرتبات: حركة خزينة عكسية (قبض) تعيد الصافي للخزينة
    ولالتزام المرتبات، مع ردّ أقساط السلف المسددة — بلا حذف."""
    cycle = PayrollCycle.objects.select_for_update().select_related("company").get(pk=cycle_id)
    active_payments = list(cycle.payments.filter(reversal_transaction__isnull=True).order_by("-payment_date", "-pk"))
    postings = list(cycle.postings.filter(is_current=True).select_related("branch").order_by("branch__name"))
    legacy_paying = [
        item for item in postings if item.payment_treasury_transaction_id and not item.payment_reversal_transaction_id
    ]
    if not active_payments and not legacy_paying:
        raise ValidationError("لا يوجد صرف منشور لعكسه في هذه الدورة.")
    # عكس الصرف يرجّع الدورة «مرحّلة»، وإعادة صرفها تعتمد على ترحيلها.
    # بعد دورات أحدث مرحّلة تُرفض إعادة ترحيلها، فالصرف يبقى معلّقًا.
    newer = _newer_posted_cycle(cycle)
    if newer is not None:
        raise ValidationError(
            f"فيه دورة أحدث مرحّلة ({newer.period_start} — {newer.period_end}). "
            "اعكس الدورات الأحدث الأول بالترتيب (عكس الصرف ثم عكس الترحيل)، "
            "وإلا تعذّرت إعادة صرف هذه الدورة."
        )
    # فرع بصافي صفر لم تُسجَّل له حركة صرف عند الدفع، فلا عكس له.
    paying = legacy_paying
    accounts = _payroll_accounts(cycle.company)
    reversed_items = []
    # الدفعات الجزئية تُعكس أولًا (الأحدث أولًا) — لكل دفعة حركة خزينة عكسية.
    for payment in active_payments:
        txn = TreasuryTransaction.objects.select_for_update().get(pk=payment.treasury_transaction_id)
        if txn.journal_entry.status != JournalEntry.Status.POSTED:
            raise ValidationError("مستند الصرف مرتبط بقيد غير مرحّل؛ راجع المستندات.")
        counter = post_treasury_transaction(
            company=cycle.company,
            treasury_account=txn.treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=txn.amount,
            transaction_date=clock_today(),
            description=f"عكس دفعة صرف مرتبات دورة {cycle.pk} — {payment.payment_date}",
            counterpart_account=accounts["payable"],
            created_by=actor,
        )
        payment.reversal_transaction = counter
        payment.save(update_fields=("reversal_transaction",))
        reversed_items.append(
            {
                "payment_id": payment.pk,
                "reversal_transaction_id": counter.pk,
                "amount": str(txn.amount),
            }
        )
    for posting in paying:
        txn = TreasuryTransaction.objects.select_for_update().get(pk=posting.payment_treasury_transaction_id)
        if txn.journal_entry.status != JournalEntry.Status.POSTED:
            raise ValidationError("مستند الصرف مرتبط بقيد غير مرحّل؛ راجع المستندات.")
        counter = post_treasury_transaction(
            company=cycle.company,
            treasury_account=txn.treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=txn.amount,
            transaction_date=clock_today(),
            description=f"عكس صرف مرتبات دورة {cycle.pk} — {posting.branch.name}",
            counterpart_account=accounts["payable"],
            created_by=actor,
        )
        posting.payment_reversal_transaction = counter
        posting.save(update_fields=("payment_reversal_transaction",))
        reversed_items.append(
            {
                "branch_id": posting.branch_id,
                "reversal_transaction_id": counter.pk,
                "amount": str(txn.amount),
            }
        )
    cycle.status = PayrollCycle.Status.POSTED
    cycle.save(update_fields=("status", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="reverse",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk} — عكس الصرف",
    )
    return {
        "cycle_id": cycle.pk,
        "status": cycle.status,
        "reversals": reversed_items,
    }


@transaction.atomic
@transaction.atomic
def revert_payroll_cycle_to_draft(cycle_id, actor=None):
    """إرجاع دورة مرتبات إلى مسودة — **الصرف** هو الفيصل لا الترحيل.

    قرار أحمد ٢٨/١٢/٢٠٢٦: «طالما لم تصرف من الخزينة».

    - لا صرف من الخزينة: الرجوع مسموح ولو كان القيد مرحّلًا — يُعكس قيد
      الدورة (قيد عكسي بتاريخ العكس)، ثم تُمسح نتائج الاحتساب وسطورها،
      وتعود الدورة مسودة قابلة للتعديل وإعادة الاحتساب. كل ده في معاملة
      واحدة، وأثره في سجل التدقيق.
    - صرف من الخزينة (كلي أو جزئي) أو دورة مصروفة: مرفوض برسالة صريحة —
      الصرف يُلغى أولًا. الصرف يمسّ النقد والبنك، فإرجاع مسودة فوقه يفتح
      باب تعديل مرتبات مدفوعة.
    """
    cycle = PayrollCycle.objects.select_for_update(of=("self",)).select_related("company").get(pk=cycle_id)
    if cycle.status == PayrollCycle.Status.DRAFT:
        raise ValidationError("الدورة مسودة بالفعل — مفيش حاجة ترجعها.")
    paid_posting = cycle.postings.filter(
        payment_treasury_transaction__isnull=False,
        payment_reversal_transaction__isnull=True,
    ).first()
    # الدفعات الجزئية صرفٌ من الخزينة كذلك — تمنع الرجوع لمسودة بنفس السبب.
    partial_payment = cycle.payments.filter(reversal_transaction__isnull=True).exists()
    if paid_posting is not None or partial_payment or cycle.status == PayrollCycle.Status.PAID:
        raise ValidationError("اتصرف من الخزينة — الغي الصرف الأول (عكس الصرف)، وبعدها ينفع ترجع الدورة مسودة.")
    previous_status = cycle.status
    reversed_posting = False
    # الترحيل مش مانع: يُعكس قيد الدورة ثم تُمسح النتائج. عكس الترحيل نفسه
    # يرفض لو فيه دورة أحدث مرحّلة أو سداد للجهة — ورسالته هي اللي تظهر.
    if cycle.status == PayrollCycle.Status.POSTED:
        reverse_payroll_posting(cycle.pk, actor=actor)
        cycle.refresh_from_db()
        reversed_posting = True
    results_count = cycle.results.count()
    lines_count = PayrollResultLine.objects.filter(result__cycle=cycle).count()
    PayrollResultLine.objects.filter(result__cycle=cycle).delete()
    cycle.results.all().delete()
    cycle.status = PayrollCycle.Status.DRAFT
    cycle.approved_by = None
    cycle.approved_at = None
    cycle.posted_by = None
    cycle.posted_at = None
    cycle.save(update_fields=("status", "approved_by", "approved_at", "posted_by", "posted_at", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="update",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.period_start} — {cycle.period_end}",
        details={
            "event": "payroll_reverted_to_draft",
            "from_status": previous_status,
            "posting_reversed": reversed_posting,
            "results_deleted": results_count,
            "lines_deleted": lines_count,
        },
    )
    return cycle


def reverse_payroll_posting(cycle_id, actor=None, entry_date=None):
    """عكس ترحيل الاستحقاق: قيد عكسي لكل قيد فرع — الدورة تعود معتمدة
    ويمكن إعادة ترحيلها. لا يُسمح به بعد الصرف (اعكس الصرف أولًا)."""
    cycle = PayrollCycle.objects.select_for_update().select_related("company").get(pk=cycle_id)
    if cycle.status != PayrollCycle.Status.POSTED:
        raise ValidationError("لا يوجد ترحيل منشور لعكسه في هذه الدورة.")
    # نفس حارس الترتيب: عكس ترحيل دورة قديمة وهي محاطة بدورات أحدث يخرج
    # مرتباتها من الدفتر بلا طريق للعودة — إعادة ترحيلها تُرفض.
    newer = _newer_posted_cycle(cycle)
    if newer is not None:
        raise ValidationError(
            f"فيه دورة أحدث مرحّلة ({newer.period_start} — {newer.period_end}). "
            "اعكس الدورات الأحدث الأول بالترتيب (عكس الصرف ثم عكس الترحيل)، "
            "وإلا تعذّرت إعادة ترحيل هذه الدورة."
        )
    # سداد الجهة (ضريبة 2110 / تأمينات 2210) لا يُعكس مع ترحيل الدورة:
    # عكس الترحيل بعد سداد جزئي يقلب الالتزام مدينًا ويُخرج الأستاذ عن
    # الواقع. يُعكس السداد أولًا ثم الترحيل.
    settled = PayrollLiabilitySettlement.objects.filter(
        cycle=cycle, status=PayrollLiabilitySettlement.Status.POSTED
    ).exists()
    if settled:
        raise ValidationError(
            "سبق سداد التزامات هذه الدورة للجهة — اعكس سداد الجهة أولًا ثم اعكس الترحيل، "
            "وإلا صار حساب الالتزام مدينًا بمقدار ما سُدّد."
        )
    postings = list(cycle.postings.filter(is_current=True).select_related("journal_entry"))
    if not postings:
        raise ValidationError("لا توجد قيود ترحيل لهذه الدورة.")
    reversed_items = []
    for posting in postings:
        entry = posting.journal_entry
        if entry.status != JournalEntry.Status.POSTED:
            continue
        _assert_reversal_keeps_liabilities_positive(cycle, entry)
        reversal = reverse_journal(entry, created_by=actor, entry_date=entry_date)
        posting.is_current = False
        posting.save(update_fields=("is_current",))
        # عكس الترحيل يرجّع أقساط السلف: القيد الذي خصمها اتلغى.
        _restore_loan_installments(
            cycle.results.select_related("employee").prefetch_related("lines").filter(branch_id=posting.branch_id)
        )
        reversed_items.append(
            {
                "branch_id": posting.branch_id,
                "journal_entry_id": entry.pk,
                "reversal_entry_id": reversal.pk,
            }
        )
    cycle.journal_entry = None
    cycle.status = PayrollCycle.Status.APPROVED
    cycle.posted_by = None
    cycle.posted_at = None
    cycle.save(update_fields=("journal_entry", "status", "posted_by", "posted_at", "updated_at"))
    log_action(
        user=actor,
        company=cycle.company,
        action="reverse",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.pk} — عكس الترحيل",
    )
    return {
        "cycle_id": cycle.pk,
        "status": cycle.status,
        "reversals": reversed_items,
    }


def _assert_reversal_keeps_liabilities_positive(cycle, entry):
    """عكس الترحيل لا يجعل التزامًا صافيًا مدينًا.

    الحساب الذي سُدّد جزء منه للجهة (أو سُوّي) رصيده أقل من قيمة السطر
    الدائن في الترحيل؛ عكسه كاملًا يقلبه مدينًا. الحكم على الرصيد الفعلي
    لا على الحالة وحدها.

    الحكم **برصيد الشركة لكل حساب** (2110/2210/2200) لا برصيد هذه الدورة
    وحدها: الحساب لا يحمل دورة بعينها، وسداد دورة أخرى يرفع الرصيد فيمرّ
    العكس — وهو الصواب لأن الأثر الدفتري الإجمالي يبقى غير مدين.
    """
    from accounting.models import JournalLine
    from accounting.services import EFFECTIVE_STATUSES

    accounts = _payroll_accounts(cycle.company)
    liability_ids = {
        accounts["tax_payable"].pk: "الضريبة المستحقة (2110)",
        accounts["insurance_payable"].pk: "التأمينات المستحقة (2210)",
        accounts["payable"].pk: "صافي المستحق (2200)",
    }
    credits = {}
    for line in JournalLine.objects.filter(entry=entry, account_id__in=liability_ids):
        credits[line.account_id] = credits.get(line.account_id, Decimal("0")) + (line.credit - line.debit)
    for account_id, credit in credits.items():
        if credit <= 0:
            continue
        totals = JournalLine.objects.filter(
            entry__company=cycle.company,
            entry__status__in=EFFECTIVE_STATUSES,
            account_id=account_id,
        ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
        balance = (totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0"))
        if balance - credit < 0:
            raise ValidationError(
                f"عكس ترحيل هذه الدورة يجعل {liability_ids[account_id]} مدينًا: الرصيد القائم "
                f"{money(balance)} والترحيل {money(credit)}. سُدّد جزء للجهة أو سُوّي — "
                "اعكس السداد أو التسوية أولًا."
            )


def available_liability_balance(company, branch=None):
    """الرصيد المستحق من التزامات المرتبات (حساب 2200) — من القيود
    الفعّالة فقط (مرحّلة + معكوسة يلغيها قيد العكس).

    branch: رصيد فرع واحد — سطوره (أو سطور قيوده) وحدها، بلا قيود
    بلا فرع (لا تُحسب في فرع واحد فلا تُحسب مرتين)؛ None = الشركة
    كلها، وهو رقم مدير الشركة/branch:all وحده.
    """
    account = payroll_payable_account(company)
    from accounting.models import JournalLine

    lines = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        account=account,
    )
    if branch is not None:
        lines = lines.filter(branch_line_q(branch))
    totals = lines.aggregate(credit=Sum("credit"), debit=Sum("debit"))
    return money((totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0")))


# التزامات تُسدَّد للجهة لا للموظف: ضريبة كسب العمل والتأمينات.
ENTITY_LIABILITY_ACCOUNTS = {
    "tax": ("2110", "ضريبة كسب العمل المستحقة"),
    "insurance": ("2210", "التأمينات الاجتماعية المستحقة"),
}


def _require_past_or_today(value):
    """تاريخ مستند لا يكون مستقبليًا — يقارن بتاريخ اليوم في توقيت الشركة."""
    if isinstance(value, str):
        value = date.fromisoformat(value)
    if value is None:
        raise ValidationError("تاريخ التسوية مطلوب.")
    # مصدر «اليوم» واحد في المشروع: core.clock.today (توقيت الشركة).
    from core.clock import today as clock_today

    if value > clock_today():
        raise ValidationError(f"تاريخ السداد ({value}) مستقبلي — لا يُسدَّد مبلغ لم يُدفع بعد.")
    return value


def _entity_liability_account(company, liability):
    """حساب التزام الجهة: كل دور من ربط إعدادات المحاسبة، والكود سقوطًا أخيرًا.

    الحساب واحد في الترحيل والسداد والتقرير — وإلا قيّد الترحيل على حساب
    مربوط وقرأ السداد الكود القياسي فظهر المستحق صفرًا ورفض السداد.
    """
    if liability == "insurance":
        return insurance_payable_account(company)
    if liability == "tax":
        return payroll_tax_payable_account(company)
    code, _label = ENTITY_LIABILITY_ACCOUNTS[liability]
    return get_or_create_account(company, code)


def payroll_entity_dues(company, branch=None, as_of=None):
    """المستحق للجهة لكل حساب على حدة (2110/2210) — من القيود الفعّالة.

    as_of: تاريخ القياس (افتراضيًا اليوم). الحكم على مستوى الشركة/الفرع
    لكل حساب لا لكل دورة: الحساب لا يحمل دورة بعينها.
    """
    from accounting.models import JournalLine

    if as_of is not None and isinstance(as_of, str):
        as_of = date.fromisoformat(as_of)
    dues = {}
    for key, (code, label) in ENTITY_LIABILITY_ACCOUNTS.items():
        account = _entity_liability_account(company, key)
        lines = JournalLine.objects.filter(
            entry__company=company,
            entry__status__in=EFFECTIVE_STATUSES,
            account=account,
        )
        if as_of is not None:
            lines = lines.filter(entry__entry_date__lte=as_of)
        if branch is not None:
            lines = lines.filter(branch_line_q(branch))
        totals = lines.aggregate(credit=Sum("credit"), debit=Sum("debit"))
        dues[key] = {
            # كود الحساب المحلول لا الكود القياسي: تقرير المستحق يجب أن
            # يسمّي الحساب الذي قرأ منه فعلًا.
            "account_code": account.code,
            "label_ar": label,
            "due": str(money((totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0")))),
        }
    return dues


@transaction.atomic
def settle_entity_liability(
    *,
    company,
    treasury_account,
    liability,
    amount,
    settlement_date,
    description="",
    created_by=None,
    branch=None,
    cycle=None,
):
    """سداد مستحق الجهة (ضريبة 2110 أو تأمينات 2210) من الخزينة.

    السقف = رصيد الالتزام القائم في تاريخ التسوية، فلا تُدفع للجهة أكثر
    من المستحق، ولا تُستخدم حركة خزينة عامة بلا سقف ولا ربط بالحساب.

    cycle اختياري: تخصيص السداد على شهر/دورة بعينها (جديد-م3). بلا
    تخصيص كان سداد 2,000 على مستحق ديسمبر ويناير (2,000+2,000) لا
    يُعرف لأي شهر، فلا يُطابَق مع إقرار الجهة الشهري. مع التخصيص:
    يُحفظ على التسوية، وسقفه مستحق الدورة نفسها على الحساب (من قيد
    ترحيلها) ناقص ما سُدّد مخصصًا عليها قبلًا — فلا يُسدَّد شهر مرتين
    بينما شهر آخر قائم. بلا دورة يبقى السداد على الرصيد الإجمالي كما كان.
    """
    if liability not in ENTITY_LIABILITY_ACCOUNTS:
        raise ValidationError("نوع الالتزام غير معروف — استخدم tax أو insurance.")
    _assert_branch_scope(branch, treasury_account=treasury_account)
    amount = money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ السداد يجب أن يكون أكبر من صفر.")
    settlement_date = _require_past_or_today(settlement_date)
    code, label = ENTITY_LIABILITY_ACCOUNTS[liability]
    account = _entity_liability_account(company, liability)
    ChartOfAccount.objects.select_for_update().get(pk=account.pk)
    # السقف حتى تاريخ التسوية لا رصيد اليوم: سداد بأثر رجعي يُقاس على
    # المستحق القائم في تاريخه. والحكم على مستوى الشركة/الفرع لكل حساب،
    # لا على دورة بعينها (الحساب لا يحمل دورة).
    dues = payroll_entity_dues(company, branch, as_of=settlement_date)
    available = money(Decimal(dues[liability]["due"]))
    if amount > available:
        raise ValidationError(f"مبلغ السداد ({amount}) يتجاوز مستحق {label} ({available}).")
    if cycle is not None:
        if cycle.company_id != company.pk:
            raise ValidationError("دورة التخصيص لا تتبع الشركة.")
        if cycle.journal_entry_id is None:
            raise ValidationError("دورة التخصيص غير مرحّلة — لا مستحق جهة عليها بعد. رحّل الدورة أولًا أو سدّد بلا تخصيص.")
        if settlement_date < cycle.period_start:
            raise ValidationError("تاريخ السداد يسبق فترة دورة التخصيص — مستحقها لم ينشأ بعد في تاريخه.")
        from accounting.models import JournalLine

        cycle_lines = JournalLine.objects.filter(entry_id=cycle.journal_entry_id, account=account).aggregate(
            credit=Sum("credit"), debit=Sum("debit")
        )
        cycle_due = money((cycle_lines["credit"] or Decimal("0")) - (cycle_lines["debit"] or Decimal("0")))
        already = PayrollLiabilitySettlement.objects.filter(
            cycle=cycle,
            liability_account=account,
            status=PayrollLiabilitySettlement.Status.POSTED,
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        cycle_remaining = money(cycle_due - already)
        if amount > cycle_remaining:
            raise ValidationError(
                f"مبلغ السداد ({amount}) يتجاوز المتبقي من مستحق {label} على دورة "
                f"{cycle.period_start} — {cycle.period_end} ({cycle_remaining}). "
                "اختر دورة الشهر المقصود أو سدّد بلا تخصيص على الرصيد الإجمالي."
            )
    if treasury_account.company_id != company.pk or not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط أو لا يتبع الشركة.")
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=amount,
        transaction_date=settlement_date,
        description=description or f"سداد {label} للجهة",
        counterpart_account=account,
        created_by=created_by,
        branch=branch,
    )
    settlement = PayrollLiabilitySettlement.objects.create(
        company=company,
        cycle=cycle,
        liability_account=account,
        treasury_account=treasury_account,
        amount=amount,
        settlement_date=settlement_date,
        description=description or f"سداد {label} للجهة",
        treasury_transaction=txn,
    )
    log_action(
        user=created_by,
        company=company,
        action="post",
        resource_type="payroll_settlement",
        object_id=settlement.pk,
        label=f"سداد {label}",
        details={"amount": str(amount), "account": code, "cycle_id": cycle.pk if cycle else None},
    )
    return settlement


@transaction.atomic
def settle_payroll_liability(
    *, company, treasury_account, amount, settlement_date, cycle=None, description="", created_by=None, branch=None
):
    """تسوية جزء من التزام المرتبات: مدين 2200 / دائن الخزينة.

    يرفض إن تجاوز المبلغ الرصيد المستحق أو رصيد الخزينة، أو إن كان
    حساب الخزينة تابعًا لفرع آخر خارج نطاق المستخدم.
    """
    _assert_branch_scope(branch, treasury_account=treasury_account)
    amount = money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ التسوية يجب أن يكون أكبر من صفر.")
    if cycle is not None:
        # دورة مرحّلة وغير مصروفة دينها قائم على 2200 وسيُصرف من شاشة
        # الدورة؛ تسويته من هنا تصرف الصافي ثم يصرفه الصرف مرة ثانية.
        if cycle.status == PayrollCycle.Status.POSTED:
            raise ValidationError(
                f"دورة المرتبات {cycle.pk} مرحّلة ولم تُصرف — صرف صافيها من شاشة الدورة، "
                "ولا تُسوَّ تسوية التزام مربوطة بها حتى لا يخرج الصافي من الخزينة مرتين."
            )
        if cycle.status == PayrollCycle.Status.PAID:
            raise ValidationError(f"دورة المرتبات {cycle.pk} مصروفة بالفعل؛ لا التزام متبقٍ عليها لتسويته.")
    # قفل صف حساب الالتزام 2200 قبل حساب الرصيد المتاح: تسويتان
    # متزامنتان تتسلسلان، والثانية تحسب بعد ترحيل الأولى فلا
    # تتجاوز مجموع التسويات المستحق.
    account = get_or_create_account(company, "2200")
    ChartOfAccount.objects.select_for_update().get(pk=account.pk)
    available = available_liability_balance(company, branch)
    if amount > available:
        raise ValidationError(f"مبلغ التسوية ({amount}) يتجاوز التزام المرتبات المستحق ({available}).")
    if treasury_account.company_id != company.pk or not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط أو لا يتبع الشركة.")
    accounts = _payroll_accounts(company)
    txn = post_treasury_transaction(
        company=company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=amount,
        transaction_date=settlement_date,
        description=description or "تسوية التزام مرتبات",
        counterpart_account=accounts["payable"],
        created_by=created_by,
        # فرع التسوية: قيدها يخص فرع المستخدم النشط (وإلا بقي الدين
        # كله على الشركة ولم ينقص رصيد الفرع بعد التسوية).
        branch=branch,
    )
    settlement = PayrollLiabilitySettlement.objects.create(
        company=company,
        cycle=cycle,
        liability_account=accounts["payable"],
        treasury_account=treasury_account,
        amount=amount,
        settlement_date=settlement_date,
        description=description or "تسوية التزام مرتبات",
        treasury_transaction=txn,
    )
    log_action(
        user=created_by,
        company=company,
        action="post",
        resource_type="payroll_settlement",
        object_id=settlement.pk,
        label=f"تسوية {settlement.pk}",
        details={"amount": str(amount)},
    )
    return settlement


@transaction.atomic
def reverse_liability_settlement(settlement_id, actor=None, branch=None):
    """عكس تسوية التزام: حركة خزينة عكسية (قبض) تعيد المبلغ للالتزام."""
    # of=("self",): القفل على صف التسوية فقط — treasury_transaction
    # رابط اختياري (LEFT JOIN) وPostgreSQL يرفض FOR UPDATE عليه.
    settlement = (
        PayrollLiabilitySettlement.objects.select_for_update(of=("self",))
        .select_related("company", "treasury_transaction")
        .get(pk=settlement_id)
    )
    _assert_branch_scope(branch, treasury_account=settlement.treasury_account)
    if settlement.status != PayrollLiabilitySettlement.Status.POSTED:
        raise ValidationError("هذه التسوية معكوسة بالفعل.")
    txn = settlement.treasury_transaction
    if txn is None or txn.journal_entry.status != JournalEntry.Status.POSTED:
        raise ValidationError("التسوية بلا حركة خزينة مرحّلة؛ راجع المستندات.")
    accounts = _payroll_accounts(settlement.company)
    # العكس يعود على **الحساب الذي سُدّد** لا على 2200 دائمًا: تثبيت
    # 2200 كان يردّ القبض على صافي الموظفين ويترك 2110/2210 مدينين،
    # فلا يرجع التزام الجهة أبدًا.
    counterpart = settlement.liability_account or accounts["payable"]
    # فرع قيد العكس = فرع القيد الأصلي (الفرع الذي حُمّل عليه الالتزام)، لا
    # فلتر نطاق المستدعي: ``branch`` هنا None لمستخدم غير محدود بفرع، فكان
    # قيد العكس يُرحَّل بلا فرع بينما الصرف محمَّل على الفرع — فيظهر على
    # الفرع خروج نقد ولا يظهر ردّه.
    original_line = txn.journal_entry.lines.select_related("branch").first()
    reversal_branch = (
        original_line.branch if original_line is not None and original_line.branch_id else txn.treasury_account.branch
    )
    counter = post_treasury_transaction(
        company=settlement.company,
        treasury_account=txn.treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=txn.amount,
        transaction_date=clock_today(),
        description=f"عكس تسوية التزام مرتبات {settlement.pk}",
        counterpart_account=counterpart,
        created_by=actor,
        branch=reversal_branch,
    )
    settlement.reversal_transaction = counter
    settlement.status = PayrollLiabilitySettlement.Status.REVERSED
    settlement.save(update_fields=("reversal_transaction", "status"))
    log_action(
        user=actor,
        company=settlement.company,
        action="reverse",
        resource_type="payroll_settlement",
        object_id=settlement.pk,
        label=f"تسوية {settlement.pk}",
    )
    return settlement


# ---------------------------------------------------------------- بذرة افتراضية


def seed_egypt_tax_table():
    """بذرة جدول ضريبة الدخل المصري (قانون 7/2024) — إصدار واحد سارٍ
    من 2024-03-01 بلا نهاية. تُستدعى من هجرة بيانات؛ آمنة عند إعادة التشغيل."""
    table, _ = TaxTable.objects.get_or_create(
        code="EG_INCOME_TAX",
        defaults={
            "country": "EG",
            "name_ar": "ضريبة الدخل — قانون 7 لسنة 2024",
            "law_reference": "قانون 7 لسنة 2024",
        },
    )
    version, created = TaxTableVersion.objects.get_or_create(
        tax_table=table,
        valid_from=EGYPT_LAW_7_2024_VALID_FROM,
        defaults={
            "valid_to": None,
            "annual_personal_exemption": EGYPT_LAW_7_2024_EXEMPTION,
            "bracket_groups": EGYPT_LAW_7_2024_BRACKET_GROUPS,
        },
    )
    return table, version, created


def _default_ruleset_configuration(pack):
    """إعدادات مجموعة القواعد الافتراضية من حزمة البلد.

    التأمينات وإصدارها دائمًا، وتأمينات الوافدين **فقط** إن عرّفتها الحزمة
    (السعودية). لا شرط على كود البلد: بلد ثالث بحزمة بلا فئة وافدين لا
    يحصل على مفتاح فارغ، وبلد يعرّفها يحصل عليها تلقائيًا.
    """
    configuration = {
        "insurance": dict(pack["insurance"]),
        "insurance_version": pack.get("insurance_version"),
    }
    if pack.get("insurance_expat"):
        configuration["insurance_expat"] = dict(pack["insurance_expat"])
    return configuration


def seed_default_ruleset(company):
    """مجموعة قواعد افتراضية للشركة من حزمة بلدها (تأمينات فقط؛
    الضريبة تأتي من جدولها المؤرخ، لا من هنا)."""
    pack = get_tax_pack(company.country)
    existing = PayrollRuleSet.objects.filter(
        company=company,
        country=company.country,
        is_active=True,
        effective_to__isnull=True,
    ).first()
    if existing:
        return existing, False
    # السريان من أول سنة مالية للشركة (أو أول يناير): مجموعة القواعد تُبذر
    # مرة واحدة عند أول استخدام، فلو سُرّت من «اليوم» تعذّر إنشاء دورة مرتبات
    # للشهر الجاري — الفترة تبدأ قبل تاريخ البذر دائمًا. وأقدم سنة لا أحدثها:
    # البدء من أحدث سنة كان يرفض دورات السنوات الأقدم (بند ٣٧).
    from core.models import FiscalYear

    fiscal_year = FiscalYear.objects.filter(company=company).order_by("start_date").first()
    effective_from = fiscal_year.start_date if fiscal_year else date(clock_today().year, 1, 1)
    ruleset = PayrollRuleSet.objects.create(
        company=company,
        country=company.country,
        name=f"قواعد افتراضية — {pack['name_ar']}",
        effective_from=effective_from,
        effective_to=None,
        configuration=_default_ruleset_configuration(pack),
        retirement_age=60,
        is_active=True,
    )
    return ruleset, True


def insurance_pack_expiry(company, on_date=None):
    """هل أرقام حزمة التأمينات المستخدمة منتهية الصلاحية في تاريخ؟

    أرقام الحزمة تخص سنة بعينها؛ بعد آخر يوم فيها تُحتسب السنة الجديدة بأرقام
    السنة السابقة بلا إشارة. هنا التنبيه فقط — **الحساب لا يتوقف** (إيقاف
    الرواتب في أول يناير حتى نزول حزمة جديدة ضرر أكبر من أسبوع بأرقام قديمة).
    """
    from core.clock import today as clock_today

    on_date = on_date or clock_today()
    if isinstance(on_date, str):
        on_date = date.fromisoformat(on_date)
    valid_until = insurance_valid_until(company.country)
    expired = valid_until is not None and on_date > valid_until
    message = ""
    if expired:
        message = (
            f"حزمة تأمينات {valid_until.year} منتهية — الأرقام المستخدمة مش محدَّثة. "
            f"آخر يوم سريان لها {valid_until}؛ حدِّث الحزمة القانونية لسنة {on_date.year}."
        )
    return {"expired": expired, "valid_until": valid_until, "message": message}


def payroll_pack_note(cycle):
    """ملاحظة سطر كشف المرتب: هل حُسب على حزمة تأمينات منتهية؟

    الحساب يكمل (قرار ٢٠ ديسمبر ٢٠٢٦) لكن السطر يقولها صريحًا، فلا يخرج كشف
    بأرقام سنة سابقة بلا تفسير.
    """
    company = getattr(cycle, "company", None)
    if company is None:
        return ""
    on_date = cycle.period_end or cycle.period_start
    return insurance_pack_expiry(company, on_date)["message"]


def _pack_version_year(version):
    """سنة إصدار حزمة التأمينات من نص الإصدار («2026-01-01» ← 2026)."""
    try:
        return int(str(version)[:4])
    except (TypeError, ValueError):
        return None


def insurance_pack_status(company):
    """هل نسب التأمينات في مجموعة قواعد الشركة مطابقة للحزمة القانونية الحالية؟

    الحزمة تُنسخ داخل مجموعة القواعد وقت بذر الشركة، فتحديث أرقام التأمينات
    في الحزمة (رفع حد أقصى أو تغيير نسبة) لا يصل إلى شركة قائمة، بلا أي
    إشارة. تُقارَن نسخة الحزمة المخزّنة بإصدارها الحالي؛ اختلافهما تنبيه
    صريح بأن القواعد تحمل أرقامًا قديمة. مجموعة قواعد قديمة بلا نسخة
    مخزّنة تُقارَن بأرقامها نفسها.

    حيث يقرأ المحرك الحزمة الحية (السعودية) لا تنبيه أصلًا: الأرقام تتحدّث
    تلقائيًا، والإجراء المقترح (مجموعة قواعد جديدة) بلا أثر.
    """
    from .models import PayrollRuleSet

    expiry = insurance_pack_expiry(company)
    rule_set = PayrollRuleSet.objects.filter(company=company, is_active=True).order_by("-effective_from", "-id").first()
    if rule_set is None:
        return {
            "checked": False,
            "stale": False,
            "message": "",
            "rule_set": None,
            "year_drift": False,
            "expired": expiry["expired"],
            "valid_until": expiry["valid_until"],
            "expiry_message": expiry["message"],
        }
    configuration = rule_set.configuration if isinstance(rule_set.configuration, dict) else {}
    try:
        current_version = insurance_pack_version(company.country)
        current_rates = pack_insurance_config(company.country)
    except ValidationError:
        return {"checked": False, "stale": False, "message": "", "rule_set": rule_set.pk}
    stored_version = configuration.get("insurance_version")
    stored_rates = configuration.get("insurance") or {}
    if insurance_uses_live_pack(company.country):
        # المحرك يقرأ الحزمة الحية ويتجاهل الأرقام المخزنة، فالتنبيه وإجراء
        # «أنشئ مجموعة قواعد جديدة» بلا أثر — تحديث الحزمة يسري تلقائيًا.
        return {
            "checked": True,
            "stale": False,
            "message": "",
            "rule_set": rule_set.pk,
            "stored_version": stored_version,
            "current_version": current_version,
            "year_drift": False,
            "expired": expiry["expired"],
            "valid_until": expiry["valid_until"],
            "expiry_message": expiry["message"],
        }
    if stored_version:
        stale = str(stored_version) != str(current_version)
    else:
        # بلا نسخة مخزّنة: المقارنة بالأرقام نفسها، فلا يُنبَّه على قواعد
        # مطابقة لمجرد أنها سبقت إضافة حقل النسخة.
        stale = any(
            str(stored_rates.get(key)) != str(current_rates.get(key))
            for key in ("min_base", "max_base", "employee_rate", "employer_rate")
        )
    # M-049: مجموعة القواعد تُبذر بلا تاريخ انتهاء، فحدود أجر الاشتراك تظل
    # سارية بعد انتهاء سنتها بلا تنبيه — والحد الأدنى والأقصى يتغيّران
    # سنويًا. سنة الإصدار تُقارَن بالسنة الجارية، فيظهر التنبيه حتى لو لم
    # تتغيّر أرقام الحزمة في الكود.
    stored_year = _pack_version_year(stored_version or current_version)
    current_year = clock_today().year
    year_drift = bool(stored_year and stored_year < current_year)
    # الانتهاء والانحراف سنتان مختلفتان: حزمة منتهية لها تنبيهها الخاص
    # (insurance_pack_expiry)، فلا تُلبس تنبيه «سنة إصدار قديمة» أيضًا.
    if year_drift and not expiry["expired"]:
        stale = True
    message = ""
    if year_drift and not expiry["expired"]:
        message = (
            f"حدود ونسب التأمينات في مجموعة القواعد من إصدار {stored_year} وتُطبَّق على سنة {current_year}: "
            "الحد الأدنى والأقصى لأجر الاشتراك يتغيّران سنويًا. راجع أرقام السنة الحالية وأنشئ مجموعة "
            "قواعد جديدة بتاريخ سريان أول يناير، وإلا استمر احتساب الاشتراكات على حدود السنة الماضية."
        )
    elif stale:
        message = (
            "نسب وحدود التأمينات في مجموعة القواعد هذه لم تعد مطابقة للحزمة القانونية الحالية "
            f"({company.country} — إصدار {current_version or 'غير محدد'}). "
            "أنشئ مجموعة قواعد جديدة تبدأ من تاريخ سريان الأرقام الجديدة، وإلا استمر احتساب "
            "الاشتراكات على الأرقام القديمة."
        )
    return {
        "checked": True,
        "stale": stale,
        "message": message,
        "rule_set": rule_set.pk,
        "stored_version": stored_version,
        "current_version": current_version,
        "year_drift": year_drift,
        "expired": expiry["expired"],
        "valid_until": expiry["valid_until"],
        "expiry_message": expiry["message"],
    }


def seed_default_components(company):
    """العناصر القانونية الافتراضية: ضريبة (مصر فقط) + تأمينات موظف
    وصاحب عمل — بحساباتها المحاسبية."""
    accounts = _payroll_accounts(company)
    created = []
    specs = []
    if has_income_tax(company.country):
        specs.append(
            (
                "TAX",
                # «بند» أول الاسم تفصله عن شاشة الإعدادات والتقرير — نفس
                # الاسم كان يظهر في ثلاث شاشات بثلاث وظائف (قرار أحمد ٢٧/١٢).
                "بند ضريبة كسب العمل",
                PayrollComponent.Kind.DEDUCTION,
                PayrollComponent.Method.PROGRESSIVE_TAX,
                accounts["tax_payable"],
                None,
            )
        )
    specs.extend(
        [
            (
                "INS-EMP",
                "بند تأمينات الموظف",
                PayrollComponent.Kind.DEDUCTION,
                PayrollComponent.Method.EMPLOYEE_INSURANCE,
                accounts["insurance_payable"],
                None,
            ),
            (
                "INS-EMPR",
                "بند تأمينات صاحب العمل",
                PayrollComponent.Kind.EMPLOYER_SHARE,
                PayrollComponent.Method.EMPLOYER_INSURANCE,
                accounts["insurance_payable"],
                accounts["employer_insurance_expense"],
            ),
        ]
    )
    # بنود قياسية جاهزة لكل شركة جديدة (طلب أحمد ٨:١١ م): تعريف بنود فقط —
    # بلا مبالغ وبلا إسناد تلقائي للموظفين. المستخدم يعدّلها أو يحذفها من
    # شاشة بنود المرتب، والكشوف (الإضافي/العلاوة/بدل العطات) تُبنى عليها.
    specs.extend(
        [
            (
                "OVERTIME",
                "إضافي / ساعات إضافية",
                PayrollComponent.Kind.EARNING,
                PayrollComponent.Method.PER_HOUR,
                accounts["payable"],
                accounts["expense"],
            ),
            (
                "ALLOWANCE",
                "علاوة",
                PayrollComponent.Kind.EARNING,
                PayrollComponent.Method.PERCENT_BASIC,
                accounts["payable"],
                accounts["expense"],
            ),
            (
                "HOLIDAY-ALLOW",
                "بدل عطلات",
                PayrollComponent.Kind.EARNING,
                PayrollComponent.Method.PER_DAY,
                accounts["payable"],
                accounts["expense"],
            ),
        ]
    )
    # البنود القياسية التلاتة (إضافي/علاوة/بدل عطلات) تُصرف في كشوف مستقلة،
    # مش مع المرتب — قرار أحمد ٨:١١ م.
    separate_codes = {"OVERTIME", "ALLOWANCE", "HOLIDAY-ALLOW"}
    for code, name, kind, method, payable, expense in specs:
        component, was_created = PayrollComponent.objects.get_or_create(
            company=company,
            code=code,
            defaults={
                "name_ar": name,
                "kind": kind,
                "method": method,
                "default_value": Decimal("0"),
                "payout_mode": "separate" if code in separate_codes else "payroll",
                "payable_account": payable,
                "expense_account": expense,
            },
        )
        if was_created:
            created.append(component)
    return created


# --- تطبيق بند على مجموعة موظفين في شهر -------------------------------------

# بنود تُحسب من قواعد التأمينات والضرائب: تُسند تلقائيًا ولا تُطبَّق يدويًا.
SYSTEM_COMPONENT_METHODS = (
    PayrollComponent.Method.EMPLOYEE_INSURANCE,
    PayrollComponent.Method.EMPLOYER_INSURANCE,
    PayrollComponent.Method.PROGRESSIVE_TAX,
)


def _component_application_period(year, month):
    """أول وآخر يوم في الشهر المختار — الشهر نفسه هو ما يحدد السريان."""
    if not (1 <= int(month) <= 12):
        raise ValidationError({"month": "الشهر يجب أن يكون بين 1 و12."})
    start = date(int(year), int(month), 1)
    return start, date(int(year), int(month), calendar.monthrange(int(year), int(month))[1])


def resolve_component_application_employees(
    company,
    *,
    scope,
    department=None,
    listed=(),
    grade=None,
    position=None,
    branch=None,
    contract_type="",
    active_branch=None,
):
    """موظفو تطبيق البند: النطاق، ثم الفلاتر — مصدر واحد للمعاينة والتطبيق.

    لا يفلتر الحالة هنا: من لا يدخل يُعاد في «المستبعدين» بسببه بدل أن
    يسقط بصمت (قاعدة أحمد: مفيش سكوت).
    """
    employees = Employee.objects.filter(company=company)
    if active_branch is not None:
        # مستخدم محدود بفرع لا يطبّق بندًا على فروع أخرى.
        employees = employees.filter(branch=active_branch)
    if scope == ComponentApplication.Scope.DEPARTMENT:
        if department is None:
            raise ValidationError({"department": "اختر الإدارة لنطاق «إدارة محددة»."})
        employees = employees.filter(department=department)
    elif scope == ComponentApplication.Scope.LIST:
        # القائمة قد تصل وفيها الموظف نفسه مرتين (اختيار مكرر في الشاشة).
        # التكرار يُزال هنا مرة واحدة، فلا يُنشأ إسنادان للموظف نفسه من
        # تطبيق واحد فيُحتسب البند مرتين في المرتب.
        ids = list(dict.fromkeys(emp.pk for emp in listed)) if listed else []
        if not ids:
            raise ValidationError({"employees": "اختر موظفًا واحدًا على الأقل."})
        employees = employees.filter(pk__in=ids)
    if grade is not None:
        # الدرجة من المسمى الوظيفي؛ الموظف بلا مسمى لا درجة له فلا يدخل نطاق درجة.
        employees = employees.filter(position__grade=grade)
    if position is not None:
        employees = employees.filter(position=position)
    if branch is not None:
        employees = employees.filter(branch=branch)
    if contract_type:
        employees = employees.filter(contract_type=contract_type)
    return employees.select_related("position__grade", "branch", "department").order_by("code")


def _component_application_amount(company, component, employee, period_start, override_value):
    """قيمة البند لموظف بنفس دوال المحرك — لا حساب موازٍ في الشاشة."""
    ruleset = (
        PayrollRuleSet.objects.filter(company=company, is_active=True)
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=period_start))
        .order_by("-effective_from")
        .first()
    )
    insurance = (ruleset.configuration or {}).get("insurance") if ruleset else {}
    rule_configuration = {"insurance": insurance or {}}
    base_amount = component_base_amount(
        component,
        basic_salary=employee.basic_salary,
        earnings=employee.basic_salary,
        insurance_wage=employee.insurance_wage if employee.is_insured else Decimal("0"),
        rule_configuration=rule_configuration,
    )
    return calculate_component(
        component,
        override_value,
        employee.basic_salary,
        0,
        0,
        1,
        0,
        rule_configuration,
        None,
        employee.insurance_wage if employee.is_insured else Decimal("0"),
        base_amount,
        {"gross": employee.basic_salary},
    )


def _component_exclusion_reason(component, employee, period_start, period_end, application=None):
    """سبب استبعاد الموظف من التطبيق — None يعني داخل.

    `application` = كشف منفصل سابق لنفس البند يغطي نفس الفترة: الاستبعاد
    يكون عن الكشف لا عن الإسناد، فلا يُصرف مرتين.
    """
    if employee.status in (Employee.Status.RESIGNED, Employee.Status.RETIRED):
        return "منتهي الخدمة (مستقيل/معاش) — لا مرتب له في هذا الشهر."
    if employee.termination_date and employee.termination_date < period_start:
        return "تاريخ انتهاء خدمته قبل أول الشهر."
    if employee.contract_end_date and employee.contract_end_date < period_start:
        return "عقده محدد المدة انتهى قبل أول الشهر."
    if employee.hire_date and employee.hire_date > period_end:
        return "لم يُعيَّن بعد في هذا الشهر."
    if application is not None:
        if any(item.get("employee") == employee.pk for item in (application.rows or [])):
            return "له كشف منفصل لنفس البند في هذا الشهر؛ لا يُصرف مرتين."
        return None
    existing = (
        EmployeeComponent.objects.filter(
            employee=employee,
            component=component,
            is_active=True,
            effective_from__lte=period_end,
        )
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=period_start))
        .exists()
    )
    if existing:
        return "له إسناد سارٍ لنفس البند في هذا الشهر؛ لا يُطبَّق مرتين."
    return None


def _sheet_tax_base(company, employee, year, month):
    """الوعاء الشهري الخاضع للضريبة كما حسبته دورة الشهر نفسها.

    تُقرأ لقطة سطر الضريبة (`taxable_base`) من نتيجة الموظف في الدورة —
    نفس الرقم الذي بنت عليه الدورة استقطاعها، لا تقدير موازٍ. بلا دورة
    للشهر لا يوجد وعاء، والكشف يُرفض بدل أن يخترع وعاءً.
    """
    period_start, period_end = _component_application_period(year, month)
    cycle = (
        PayrollCycle.objects.filter(
            company=company,
            period_start__lte=period_end,
            period_end__gte=period_start,
        )
        .exclude(status=PayrollCycle.Status.DRAFT)
        .order_by("-period_end")
        .first()
    )
    if cycle is None:
        raise ValidationError(
            {
                "component": (
                    "لا توجد دورة مرتبات محسوبة لهذا الشهر. ضريبة الكشف تُحسب على وعاء الشهر نفسه: "
                    "احسب دورة المرتبات أولًا ثم أعد التطبيق."
                )
            }
        )
    result = PayrollResult.objects.filter(cycle=cycle, employee=employee).first()
    if result is None:
        raise ValidationError(
            {
                "component": (
                    f"الموظف {employee.code} ليس في دورة مرتبات {cycle.period_start:%m/%Y}؛ "
                    "أضِفه للدورة ثم أعد المحاولة."
                )
            }
        )
    insurance = Decimal("0")
    for line in result.lines.all():
        snapshot = line.calculation_snapshot or {}
        if snapshot.get("method") == "progressive_tax" and snapshot.get("taxable_base") is not None:
            return Decimal(str(snapshot["taxable_base"]))
        if snapshot.get("method") == "employee_insurance":
            insurance += line.amount
    return max(Decimal("0"), result.earnings_total - insurance)


def _prior_sheet_taxable_by_employee(company, year, exclude=None, paid_on_or_before=None):
    """مجموع مبالغ الكشوف المنفصلة **المصروفة** لكل موظف في نفس السنة الميلادية.

    أساس حساب ضريبة الكشف تراكمي كضريبة المكافأة في الدورة: كشفان في شهرين
    من نفس السنة يقعان على الشرائح بترتيب صرفهما، لا كل واحد على حدة.
    والتراكم لا يُبنى إلا على ما دخل ذمة الموظف فعلًا: تطبيق لم يُصرف بعد
    لم يستهلك شريحة، وكشف عُكس صرفه رجع مبلغه فخرج من الأساس. والترتيب
    بتاريخ مستند الصرف نفسه لا بتاريخ التطبيق.
    """
    totals = {}
    applications = ComponentApplication.objects.filter(
        company=company,
        payout_mode="separate",
        year=int(year),
        status="paid",
        payment_transaction__isnull=False,
        payment_reversal_transaction__isnull=True,
    ).exclude(pk=exclude)
    if paid_on_or_before is not None:
        applications = applications.filter(payment_transaction__transaction_date__lte=paid_on_or_before)
    for application in applications:
        for row in application.rows or []:
            employee_id = row.get("employee")
            if employee_id is None:
                continue
            totals[employee_id] = totals.get(employee_id, Decimal("0")) + Decimal(str(row.get("taxable") or 0))
    return totals


def _separate_sheet_tax(company, component, employee, year, month, amount, prior_taxable):
    """ضريبة المرتبات على مبلغ كشف منفصل — بنفس دالة الدورة، بلا محرك ثانٍ.

    `bonus_marginal_tax` هي نفس الدالة التي يستخدمها محرك الدورة لضريبة
    المكافأة: تحسب فرق الضريبة السنوية بين وعاء بلا المبلغ ووعاء بالمبلغ،
    على شرائح الجدول الساري وإعفاءه. طريقة الصرف لا تعفى من الضريبة —
    المادة (٩) تخضع كل المستحقات، والإعفاء قرار على البند بسند مكتوب.
    """
    if not component.affects_taxable_base or amount <= 0:
        return Decimal("0.00")
    _period_start, period_end = _component_application_period(year, month)
    tax_config = resolve_tax_config(company.country, period_end, company=company)
    if not tax_config:
        return Decimal("0.00")
    monthly_base = _sheet_tax_base(company, employee, year, month)
    return bonus_marginal_tax(monthly_base, prior_taxable, amount, {"tax": tax_config})


def _sheet_tax_on_cumulative(application, payment_date=None):
    """ضريبة الكشف وصافيه على الوعاء التراكمي **حتى تاريخ الصرف** — بلا كتابة.

    الضريبة تُحسب وقت التطبيق على الكشوف المصروفة حتى تلك اللحظة، وقد
    يتغيّر الأساس قبل الصرف: كشف آخر اتصرف، أو كشف اتعمله عكس. فالشاشة
    تعيد الحساب قبل عرض الرقم (refresh) والصرف يعيده شبكة أمان أخيرة.
    """
    component = application.component
    stored_tax = money(application.tax_amount or Decimal("0"))
    stored_net = money(application.net_amount)
    if component.payout_mode != "separate" or application.status == "paid":
        return [], stored_tax, stored_net
    if not component.affects_taxable_base:
        return [], stored_tax, stored_net
    prior = _prior_sheet_taxable_by_employee(
        application.company,
        application.year,
        exclude=application.pk,
        paid_on_or_before=payment_date or clock_today(),
    )
    rows = [dict(row) for row in (application.rows or [])]
    employee_ids = [row.get("employee") for row in rows if row.get("employee")]
    employees = {employee.pk: employee for employee in Employee.objects.filter(pk__in=employee_ids)}
    total_tax = Decimal("0")
    for row in rows:
        employee = employees.get(row.get("employee"))
        amount = Decimal(str(row.get("amount") or 0))
        if employee is None:
            total_tax += Decimal(str(row.get("tax") or 0))
            continue
        row_tax = _separate_sheet_tax(
            application.company,
            component,
            employee,
            application.year,
            application.month,
            amount,
            prior.get(employee.pk, Decimal("0")),
        )
        row["tax"] = str(row_tax)
        row["net"] = str(money(amount - row_tax))
        total_tax += row_tax
    return rows, money(total_tax), money(application.total_amount - money(total_tax))


def refresh_component_application_tax(application_id, *, actor=None, payment_date=None):
    """تحديث ضريبة الكشف وصافيه على التراكمي قبل عرضهما للصرف.

    الرقم اللي المستخدم بيشوفه قبل ما يدوس «صرف» هو الرقم اللي هيتدفع:
    الشاشة تنادي التحديث ده وهي بتفتح نافذة الصرف. لو الأساس التراكمي
    اتغيّر (كشف اتصرف أو اتعمله عكس)، اللقطة تُحدَّث ويُسجَّل الفرق في
    التدقيق ويُرجع في الرد ليُعرض على الشاشة.
    """
    application = (
        ComponentApplication.objects.select_for_update(of=("self",))
        .select_related("company", "component")
        .get(pk=application_id)
    )
    stored_tax = money(application.tax_amount or Decimal("0"))
    stored_net = money(application.net_amount)
    rows, tax_amount, net_amount = _sheet_tax_on_cumulative(application, payment_date)
    if application.status == "paid" or tax_amount == stored_tax:
        application.tax_refresh = None
        return application
    application.rows = rows
    application.tax_amount = tax_amount
    application.net_amount = net_amount
    application.save(update_fields=("rows", "tax_amount", "net_amount"))
    application.tax_refresh = {
        "from_tax": str(stored_tax),
        "to_tax": str(tax_amount),
        "from_net": str(stored_net),
        "to_net": str(net_amount),
    }
    log_action(
        user=actor,
        company=application.company,
        action="update",
        resource_type="component_application",
        object_id=application.pk,
        label=f"{application.component.name_ar} — {application.period_label}",
        details={"event": "component_sheet_tax_refreshed", **application.tax_refresh},
    )
    return application


def _employee_application_value(values_by_employee, employee_pk, fallback):
    """قيمة السطر: قيمة الموظف لو أُدخلت، وإلا القيمة المشتركة.

    قرار أحمد ٢٨/١٢/٢٠٢٦: مفيش «مبلغ واحد للكل» — كل سطر ليه خانته،
    والقيمة المشتركة تبقى احتياطًا للموظف اللي اتساب فاضي.
    """
    if not values_by_employee:
        return fallback
    override = values_by_employee.get(employee_pk)
    return fallback if override is None else override


def normalise_employee_values(raw):
    """يحوّل [{employee, value}] إلى {employee_pk: Decimal} ويرفض ما ليس رقمًا."""
    from decimal import Decimal as _D
    from decimal import InvalidOperation as _I

    values = {}
    if not raw:
        return values
    if isinstance(raw, dict):
        items = [{"employee": key, "value": val} for key, val in raw.items()]
    else:
        items = raw
    for item in items:
        if not isinstance(item, dict):
            raise ValidationError({"values": "قيم الموظفين يجب أن تكون قائمة من {employee, value}."})
        employee_id = item.get("employee")
        if employee_id in (None, ""):
            raise ValidationError({"values": "سطر بلا موظف في قيم البند."})
        try:
            employee_id = int(employee_id)
        except (TypeError, ValueError):
            raise ValidationError({"values": "موظف غير معروف في قيم البند."}) from None
        raw_value = item.get("value")
        if raw_value in (None, ""):
            continue
        try:
            parsed = _D(str(raw_value))
        except (_I, TypeError, ValueError):
            raise ValidationError({"values": "أدخل رقمًا صحيحًا في خانة الموظف."}) from None
        if parsed < 0:
            raise ValidationError({"values": "قيمة البند لا يمكن أن تكون سالبة."})
        values[employee_id] = parsed
    return values


def preview_component_application(
    company,
    *,
    component,
    year,
    month,
    value=None,
    values_by_employee=None,
    scope=ComponentApplication.Scope.ALL,
    department=None,
    listed=(),
    grade=None,
    position=None,
    branch=None,
    contract_type="",
    active_branch=None,
    from_date=None,
    to_date=None,
):
    """معاينة تطبيق بند في شهر: من هياخد، بكام، والأثر على الصافي — بلا كتابة."""
    if component.company_id != company.id:
        raise ValidationError({"component": "البند ليس من بنود هذه الشركة."})
    if component.method in SYSTEM_COMPONENT_METHODS:
        raise ValidationError({"component": "بند يُحسب من قواعد التأمينات والضرائب يُسند تلقائيًا؛ لا يُطبَّق يدويًا."})
    if not component.is_active:
        raise ValidationError({"component": "البند موقوف — أعد تنشيطه قبل التطبيق."})
    # بند بلا حساب محاسبي يدخل الدورة ولا يجد حسابًا يُرحَّل عليه — يُمنع
    # تطبيقه ويُسمّى الحساب الناقص بدل أن يفشل الترحيل بعد الحساب.
    missing = []
    if (
        component.kind in (PayrollComponent.Kind.EARNING, PayrollComponent.Kind.EMPLOYER_SHARE)
        and component.expense_account_id is None
    ):
        missing.append("حساب المصروف")
    if (
        component.kind in (PayrollComponent.Kind.DEDUCTION, PayrollComponent.Kind.EMPLOYER_SHARE)
        and component.payable_account_id is None
    ):
        missing.append("حساب الالتزام")
    if missing:
        raise ValidationError(
            {
                "component": f"البند «{component.name_ar}» بلا {' و'.join(missing)}؛ اربطه من شاشة تعريف البنود قبل التطبيق."
            }
        )
    period_start, period_end = _component_application_period(year, month)
    # تاريخان اختياريان يغلبان حدود الشهر: بند يبدأ من نص الشهر وارد.
    effective_from = date.fromisoformat(from_date) if from_date else period_start
    if effective_from > period_end and not to_date:
        raise ValidationError({"from_date": "تاريخ البداية بعد آخر يوم في الشهر المختار."})
    effective_to = date.fromisoformat(to_date) if to_date else None
    if effective_to is not None and effective_to < effective_from:
        raise ValidationError({"to_date": "تاريخ النهاية يسبق البداية."})
    employees = resolve_component_application_employees(
        company,
        scope=scope,
        department=department,
        listed=listed,
        grade=grade,
        position=position,
        branch=branch,
        contract_type=contract_type,
        active_branch=active_branch,
    )
    rows = []
    excluded = []
    total = Decimal("0")
    total_tax = Decimal("0")
    # كشوف السنة السابقة لنفس الموظف: أساس تراكمي لضريبة الكشف المنفصل.
    prior_taxable = _prior_sheet_taxable_by_employee(company, year) if component.payout_mode == "separate" else {}
    # الكشف المنفصل يُستبعد به كشف سابق لنفس البند في نفس الفترة، لا بإسناد.
    previous_sheet = None
    if component.payout_mode == "separate":
        previous_sheet = (
            ComponentApplication.objects.filter(
                company=company,
                component=component,
                payout_mode="separate",
                year=int(year),
                month=int(month),
            )
            .order_by("-pk")
            .first()
        )
    for employee in employees:
        reason = _component_exclusion_reason(
            component, employee, effective_from, effective_to or period_end, application=previous_sheet
        )
        if reason:
            excluded.append(
                {"employee": employee.pk, "code": employee.code, "name": employee.full_name_ar, "reason": reason}
            )
            continue
        # قيمة السطر كما أُدخلت (مبلغ أو نسبة) — الشاشة تعرضها وتعيدها.
        input_value = _employee_application_value(values_by_employee, employee.pk, value)
        amount = money(_component_application_amount(company, component, employee, period_start, input_value))
        total += amount
        # ضريبة الكشف المنفصل: بنفس محرك الدورة وعلى وعاء الشهر نفسه.
        row_tax = Decimal("0.00")
        if component.payout_mode == "separate":
            row_tax = _separate_sheet_tax(
                company,
                component,
                employee,
                year,
                month,
                amount,
                prior_taxable.get(employee.pk, Decimal("0")),
            )
        total_tax += row_tax
        rows.append(
            {
                "employee": employee.pk,
                "code": employee.code,
                "name": employee.full_name_ar,
                "grade": employee.position.grade.name_ar if employee.position_id and employee.position.grade_id else "",
                "position": employee.position.name_ar if employee.position_id else "",
                "branch": employee.branch.name if employee.branch_id else "",
                "branch_id": employee.branch_id,
                "basic_salary": str(employee.basic_salary),
                "input_value": "" if input_value is None else str(input_value),
                "amount": str(amount),
                # مبلغ يدخل وعاء ضريبة الكشف (صفر لو البند معفى بسند).
                "taxable": str(amount if component.affects_taxable_base else Decimal("0")),
                "tax": str(row_tax),
                "net": str(amount - row_tax),
                # الأثر على الصافي: استحقاق يزيد، استقطاع ينقص، حصة صاحب
                # العمل لا تمس صافي الموظف (تكلفة على الشركة).
                "impact": str(
                    amount
                    if component.kind == PayrollComponent.Kind.EARNING
                    else (-amount if component.kind == PayrollComponent.Kind.DEDUCTION else Decimal("0"))
                ),
            }
        )
    return {
        "component": component.pk,
        "component_name": component.name_ar,
        "component_kind": component.kind,
        "payout_mode": component.payout_mode,
        "period": {
            "year": int(year),
            "month": int(month),
            "from": str(effective_from),
            "to": str(effective_to) if effective_to else "",
            "label": f"{int(month):02d}/{int(year)}",
        },
        "rows": rows,
        "excluded": excluded,
        "totals": {
            "count": len(rows),
            "amount": str(money(total)),
            "tax": str(money(total_tax)),
            "net": str(money(total - total_tax)),
            "excluded": len(excluded),
        },
    }


@transaction.atomic
def apply_component_application(
    company,
    *,
    component,
    year,
    month,
    mode=ComponentApplication.Mode.ONCE,
    value=None,
    values_by_employee=None,
    scope=ComponentApplication.Scope.ALL,
    department=None,
    listed=(),
    grade=None,
    position=None,
    branch=None,
    contract_type="",
    active_branch=None,
    from_date=None,
    to_date=None,
    actor=None,
):
    """تطبيق بند: إسنادات سارية في الشهر المختار (أو من بدايته بلا نهاية).

    المتعارض يُستثنى ويُمضى الباقي ويُحفظ باسمه وسببه؛ ولو كل الموظفين
    مستبعدين يُرفض التطبيق كله برسالة تسمّيهم. محرك الحساب لا يتغيّر:
    يقرأ EmployeeComponent بفترة الدورة كما كان.
    """
    preview = preview_component_application(
        company,
        component=component,
        year=year,
        month=month,
        value=value,
        values_by_employee=values_by_employee,
        scope=scope,
        department=department,
        listed=listed,
        grade=grade,
        position=position,
        branch=branch,
        contract_type=contract_type,
        active_branch=active_branch,
        from_date=from_date,
        to_date=to_date,
    )
    if not preview["rows"]:
        names = "، ".join(f"{item['code']} {item['name']}" for item in preview["excluded"])
        raise ValidationError(f"كل موظفي النطاق ({len(preview['excluded'])}) مستبعدون؛ لم يُطبَّق شيء: {names}")
    effective_from = date.fromisoformat(preview["period"]["from"])
    # آخر الشهر المختار: `period["to"]` فارغة عند غياب تاريخ نهاية يدوي، وكان
    # الرجوع للبداية يجعل إسناد «مرة واحدة» ينتهي في أول يوم فلا يراه المحرك
    # في الدورة أبدًا — البند يُطبَّق ولا يُصرف.
    _, month_end = _component_application_period(preview["period"]["year"], preview["period"]["month"])
    # «مرة واحدة» بلا تاريخ نهاية = آخر الشهر؛ «مستمر» بلا نهاية = مفتوح.
    effective_to = (date.fromisoformat(preview["period"]["to"]) if preview["period"]["to"] else None) or (
        month_end if mode == ComponentApplication.Mode.ONCE else None
    )
    separate = component.payout_mode == "separate"
    # الكشف المنفصل لا يُنشئ إسنادًا: لا يظهر في الدورة ولا تدخله تأمينات
    # أو ضريبة مرتبات. الصرف بمستند خزينة/بنك على حساب مصروف البند.
    # حارس أخير ضد التكرار: صف واحد لكل موظف مهما جاءت به المعاينة.
    created_employees = set()
    for row in [] if separate else preview["rows"]:
        if row["employee"] in created_employees:
            continue
        created_employees.add(row["employee"])
        EmployeeComponent.objects.create(
            employee_id=row["employee"],
            component=component,
            value=_employee_application_value(values_by_employee, row["employee"], value),
            effective_from=effective_from,
            effective_to=effective_to,
            is_active=True,
        )
    application = ComponentApplication.objects.create(
        company=company,
        component=component,
        year=preview["period"]["year"],
        month=preview["period"]["month"],
        mode=mode,
        value=value,
        scope=scope,
        department=department,
        grade=grade,
        position=position,
        branch=branch,
        contract_type=contract_type,
        effective_from=effective_from,
        effective_to=effective_to,
        payout_mode=component.payout_mode,
        applied_count=len(preview["rows"]),
        total_amount=Decimal(preview["totals"]["amount"]),
        tax_amount=Decimal(preview["totals"]["tax"]),
        net_amount=Decimal(preview["totals"]["net"]),
        rows=preview["rows"],
        skipped=preview["excluded"],
        created_by=actor,
    )
    if scope == ComponentApplication.Scope.LIST:
        application.employees.set(listed)
    log_action(
        user=actor,
        company=company,
        action="create",
        resource_type="component_application",
        object_id=application.pk,
        label=f"{component.name_ar} — {application.period_label}",
        details={
            "component": component.pk,
            "period": application.period_label,
            "mode": mode,
            "scope": scope,
            "applied": application.applied_count,
            "total": str(application.total_amount),
            "tax": str(application.tax_amount),
            "net": str(application.net_amount),
            "skipped": len(preview["excluded"]),
            "skipped_names": [f"{item['code']} {item['name']}" for item in preview["excluded"]],
        },
    )
    return application


def assign_default_components(employee):
    """إسناد العناصر القانونية لموظف جديد (ضريبة + تأمينات إن كان مؤمّنًا)."""

    components = PayrollComponent.objects.filter(
        company=employee.company,
        is_active=True,
        code__in=("TAX", "INS-EMP", "INS-EMPR"),
    )
    assigned = []
    for component in components:
        if (
            component.method
            in (
                PayrollComponent.Method.EMPLOYEE_INSURANCE,
                PayrollComponent.Method.EMPLOYER_INSURANCE,
            )
            and not employee.is_insured
        ):
            continue
        obj, created = EmployeeComponent.objects.get_or_create(
            employee=employee,
            component=component,
            effective_from=employee.hire_date,
            defaults={"value": None, "is_active": True},
        )
        if created:
            assigned.append(obj)
    if assigned:
        # إسناد العناصر القانونية عند التعيين: من أُسندت له وبأي عناصر.
        log_action(
            user=None,
            company=employee.company,
            action="update",
            resource_type="employee",
            object_id=employee.pk,
            branch=employee.branch,
            label=employee.full_name_ar,
            details={
                "event": "default_components_assigned",
                "components": [obj.component.code for obj in assigned],
            },
        )
    return assigned


# البنود المحسوبة بالقواعد: تُسند من علامة الموظف (مؤمّن/خاضع) لا يدويًا،
# وتظهر في تاب «بنود المرتبات» للعلم وحده — لا تعديل مبلغ ولا إيقاف.
STATUTORY_COMPONENT_METHODS = (
    PayrollComponent.Method.EMPLOYEE_INSURANCE,
    PayrollComponent.Method.EMPLOYER_INSURANCE,
    PayrollComponent.Method.PROGRESSIVE_TAX,
)


def component_is_statutory(component):
    """هل يُحسب البند بقواعد (ضريبة/تأمينات) بدل مبلغ يُحرَّر؟"""
    return getattr(component, "method", None) in STATUTORY_COMPONENT_METHODS


def _auto_assignable_components(company_id):
    """البنود النشطة التي تُنزل تلقائيًا على كل الموظفين.

    خارجها: البنود القانونية (مسارها علامة التأمين وقواعد الضريبة) و**أنواع
    المكافآت** — «مكافأة أداء/عيد» بند استحقاق لكنه ليس مستحقًا شهريًا
    ثابتًا، وإسناده للكل كان سيضع مكافأة صفرية في كل قسيمة ويخلط المكافأة
    بالبدلات. المكافأة تُصرف بدورة مكافآت أو سجل مكافأة، لا بإسناد دائم.
    """
    bonus_codes = tuple(code for code, _name, _method in BONUS_TYPE_SPECS)
    # وبنود «كشف منفصل» (إضافي/علاوة/بدل عطلات) خارج الإسناد التلقائي:
    # تُصرف في كشوفها المستقلة، لا سطرًا شهريًا في كل قسيمة (قرار أحمد ٨:١١ م).
    return (
        PayrollComponent.objects.filter(company_id=company_id, is_active=True)
        .exclude(method__in=STATUTORY_COMPONENT_METHODS)
        .exclude(code__in=bonus_codes)
        .exclude(payout_mode="separate")
    )


def auto_assign_components(employee, *, effective_from=None, actor=None):
    """إسناد كل بنود المرتبات النشطة لموظف — بلا إعادة ما أوقفه المستخدم.

    القاعدة (قرار أحمد ٢٦/١٢): البنود تنزل على الكل تلقائيًا، واللي مش خاضع
    لبند يوقفه من عنده هو وحده. لذلك الشرط هو «لا يوجد صف للبند أصلًا» — لا
    «لا يوجد صف نشط»: الإيقاف يُبقي الصف بتاريخه، فلا تعيد المزامنة بندًا
    أوقفه إنسان. والبنود القانونية خارج هذه الدالة: مسارها علامة التأمين
    في assign_default_components.
    """
    if employee is None or employee.pk is None or not employee.company_id:
        return []
    start = effective_from or employee.hire_date or clock_today()
    existing = set(EmployeeComponent.objects.filter(employee_id=employee.pk).values_list("component_id", flat=True))
    created = [
        EmployeeComponent(
            employee=employee,
            component=component,
            effective_from=start,
            is_active=True,
            created_by=actor,
        )
        for component in _auto_assignable_components(employee.company_id)
        if component.pk not in existing
    ]
    if not created:
        return []
    EmployeeComponent.objects.bulk_create(created)
    log_action(
        user=actor,
        company=employee.company,
        action="create",
        resource_type="employee_component",
        object_id=employee.pk,
        branch=employee.branch,
        label=employee.full_name_ar,
        details={
            "event": "components_auto_assigned",
            "components": [obj.component.code for obj in created],
            "effective_from": str(start),
        },
    )
    return created


def sync_company_employee_components(company, actor=None):
    """مزامنة إسنادات بنود المرتبات لكل موظفي الشركة (متكررة بلا أثر ثانٍ).

    تُنادى عند فتح قائمة الموظفين وعند إنشاء بند جديد، فتلحق أي موظف أُنشئ
    قبل بند أو أُضيف من استيراد. لا تعيد بندًا أوقفه المستخدم ولا تلمس صفًا
    موجودًا ولا تغيّر تاريخ سريانه.
    """
    if company is None:
        return 0
    component_ids = list(_auto_assignable_components(company.pk).values_list("id", flat=True))
    if not component_ids:
        return 0
    created_total = 0
    employees = (
        Employee.objects.filter(company=company)
        .exclude(status__in=(Employee.Status.RESIGNED, Employee.Status.RETIRED))
        .only("id", "company_id", "hire_date", "full_name_ar", "branch_id")
    )
    for employee in employees:
        existing = set(EmployeeComponent.objects.filter(employee_id=employee.pk).values_list("component_id", flat=True))
        missing = [cid for cid in component_ids if cid not in existing]
        if not missing:
            continue
        start = employee.hire_date or clock_today()
        EmployeeComponent.objects.bulk_create(
            [
                EmployeeComponent(
                    employee=employee,
                    component_id=cid,
                    effective_from=start,
                    is_active=True,
                    created_by=actor,
                )
                for cid in missing
            ]
        )
        created_total += len(missing)
    if created_total:
        log_action(
            user=actor,
            company=company,
            action="create",
            resource_type="employee_component",
            label="مزامنة بنود المرتبات",
            details={"event": "components_synced", "assignments": created_total},
        )
    return created_total


def company_needs_component_sync(company):
    """هل فيه موظف ناقصه إسناد بند نشط؟ فحص رخيص قبل أي كتابة في القائمة."""
    if company is None:
        return False
    component_ids = set(_auto_assignable_components(company.pk).values_list("id", flat=True))
    if not component_ids:
        return False
    for employee_id in (
        Employee.objects.filter(company=company)
        .exclude(status__in=(Employee.Status.RESIGNED, Employee.Status.RETIRED))
        .values_list("id", flat=True)
    ):
        assigned = set(EmployeeComponent.objects.filter(employee_id=employee_id).values_list("component_id", flat=True))
        if component_ids - assigned:
            return True
    return False


# أنواع المكافآت الجاهزة التي تُبذر لكل شركة: (الكود، الاسم، طريقة الاحتساب).
# قرار أحمد (١٧ ديسمبر): نوع المكافأة يفضل بند مرتبات (لا كيان مستقل)،
# خاضع للضريبة افتراضيًا، ونوعان جاهزان فقط: أداء وعيد. «نهاية الخدمة» لا
# تُبذر لأن معاملتها القانونية مختلفة ولا تُلبس تسمية مكافأة.
BONUS_TYPE_SPECS = (
    ("BONUS-PERF", "مكافأة أداء", PayrollComponent.Method.PERCENT_BASIC),
    ("BONUS-EID", "مكافأة عيد", PayrollComponent.Method.FIXED),
)


def seed_bonus_types(company):
    """أنواع المكافآت الجاهزة (أداء، عيد) لشركة — idempotent.

    خاضعة للضريبة افتراضيًا (الافتراضي هو الأمان، والمحاسب يعلّم الإعفاء)،
    وبلا أثر على أجر التأمين: المكافأة لا تدخل وعاء التأمين أبدًا.
    منفصلة عن `seed_default_components` لأنها ليست عنصرًا قانونيًا.
    """
    expense = _payroll_accounts(company)["expense"]
    created = []
    for code, name, method in BONUS_TYPE_SPECS:
        component, was_created = PayrollComponent.objects.get_or_create(
            company=company,
            code=code,
            defaults={
                "name_ar": name,
                "kind": PayrollComponent.Kind.EARNING,
                "method": method,
                "base": PayrollComponent.Base.BASIC,
                "default_value": Decimal("0"),
                "affects_taxable_base": True,
                "affects_insurance_base": False,
                "expense_account": expense,
            },
        )
        if was_created:
            created.append(component)
    return created


def seed_company_hr_defaults(company):
    """بذرة HR الكاملة لشركة جديدة: جدول الضريبة + قواعد + عناصر."""
    seed_egypt_tax_table()
    ruleset, _ = seed_default_ruleset(company)
    seed_default_components(company)
    seed_bonus_types(company)
    return ruleset


def _open_insurance_debt(company, employee):
    """رصيد مديونية تأمينات الموظف (1155) غير المسترد من القيود المرحّلة.

    مدين 1155 (تُحمّل عليه المديونية) ناقص دائن 1155 (استردادات سابقة).
    """
    from django.db.models import Sum

    from accounting.models import JournalLine

    # المديونية تُربط بالموظف لا باسمه: تشابه الأسماء يخلط الاسترداد،
    # وإعادة التسمية تجعل المديونية يتيمة. السطور الجديدة تحمل علامة
    # [EMP-<id>] في بيانها، والقديمة (بلا علامة) تُطابق بالاسم فقط.
    from .models import Employee

    # مطابقة الاسم للسطور القديمة (بلا علامة) تصلح لموظف وحيد بهذا الاسم؛
    # فإن شاركه فيه غيره صارت سطوره تُحتسب لكلٍّ منهم (مديونية مضاعفة)،
    # فلا تُطابَق بالاسم حينها — يُربط الجديد بعلامة [EMP-<id>] دائمًا.
    same_name = (
        Employee.objects.filter(company=company, full_name_ar=employee.full_name_ar).exclude(pk=employee.pk).exists()
    )
    employee_q = Q(description__contains=f"[EMP-{employee.pk}]")
    if not same_name:
        employee_q |= Q(description__contains=employee.full_name_ar) & ~Q(description__contains="[EMP-")
    rows = (
        JournalLine.objects.filter(
            entry__company=company,
            entry__status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
            # كود «مديونية تأمينات الموظف» من ربط الشركة، لا 1156 المحفور:
            # شركة بدليل مخصص كان رصيد مديونية موظفيها يطلع صفرًا.
            account__code=linked_account_code(company, "employee_insurance_receivable_account", "1156"),
        )
        .filter(employee_q)
        .aggregate(debit=Sum("debit"), credit=Sum("credit"))
    )
    return money((rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0")))


PAYROLL_DEBT_BUCKETS = ((30, "0-30"), (60, "31-60"), (90, "61-90"), (None, "90+"))


def _payroll_debt_bucket(age_days):
    for limit, label in PAYROLL_DEBT_BUCKETS:
        if limit is None or age_days <= limit:
            return label
    return PAYROLL_DEBT_BUCKETS[-1][1]


def employee_payroll_debt(employee):
    """رصيد مديونية صافي المرتب السالب على الموظف (1157).

    مدين 1157 (مديونيات مسجَّلة عند الترحيل) ناقص دائنها (تسويات). لا
    تُخصم تلقائيًا من مرتب لاحق: تُسوَّى بقيد يدوي أو عند نهاية الخدمة.
    """
    from accounting.models import JournalLine

    rows = JournalLine.objects.filter(
        entry__company=employee.company,
        entry__status=JournalEntry.Status.POSTED,
        account__code=PAYROLL_DEBT_ACCOUNT,
        description__contains=f"[EMP-{employee.pk}]",
    ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return money((rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0")))


def payroll_debt_aging(company, as_of=None):
    """أعمار مديونيات صافي المرتب السالب على الموظفين حتى تاريخ.

    لكل موظف: الرصيد القائم، أقدم شهر مدين لم يُسدَّد، عمره بالأيام،
    وشريحته. السداد يُخصم من الأقدم أولًا (FIFO) كأي تقرير أعمار.
    """
    from accounting.models import JournalLine

    as_of = as_of or clock_today()
    lines = (
        JournalLine.objects.filter(
            entry__company=company,
            entry__status=JournalEntry.Status.POSTED,
            account__code=PAYROLL_DEBT_ACCOUNT,
            entry__entry_date__lte=as_of,
        )
        .order_by("entry__entry_date", "pk")
        .values("entry__entry_date", "description", "debit", "credit")
    )
    per_employee = {}
    for line in lines:
        description = line["description"] or ""
        marker = description.find("[EMP-")
        if marker == -1:
            continue
        end = description.find("]", marker)
        if end == -1:
            continue
        try:
            employee_id = int(description[marker + 5 : end])
        except (TypeError, ValueError):
            continue
        data = per_employee.setdefault(employee_id, {"debits": [], "credits": Decimal("0")})
        data["debits"].append((line["entry__entry_date"], line["debit"] or Decimal("0")))
        data["credits"] += line["credit"] or Decimal("0")

    employees = {row.pk: row for row in Employee.objects.filter(company=company, pk__in=list(per_employee))}
    rows = []
    bucket_totals = {label: Decimal("0") for _, label in PAYROLL_DEBT_BUCKETS}
    total = Decimal("0")
    for employee_id, data in per_employee.items():
        employee = employees.get(employee_id)
        if employee is None:
            continue
        remaining_credit = data["credits"]
        outstanding = Decimal("0")
        oldest = None
        for entry_date, debit in data["debits"]:
            applied = min(remaining_credit, debit)
            remaining_credit -= applied
            open_amount = debit - applied
            if open_amount > 0:
                outstanding += open_amount
                if oldest is None or entry_date < oldest:
                    oldest = entry_date
        outstanding = money(outstanding)
        if outstanding <= 0 or oldest is None:
            continue
        age_days = (as_of - oldest).days
        label = _payroll_debt_bucket(age_days)
        bucket_totals[label] += outstanding
        total += outstanding
        rows.append(
            {
                "employee_id": employee.pk,
                "employee_code": employee.code,
                "employee_name": employee.full_name_ar,
                "outstanding": str(outstanding),
                "oldest_debt_date": str(oldest),
                "age_days": age_days,
                "bucket": label,
            }
        )
    rows.sort(key=lambda row: (-row["age_days"], row["employee_code"]))
    return {
        "as_of": str(as_of),
        "total": str(money(total)),
        "buckets": {label: str(money(bucket_totals[label])) for _, label in PAYROLL_DEBT_BUCKETS},
        "rows": rows,
    }


def insurance_wage_after_event(event, previous_wage):
    """الأجر التأميني الساري بعد الحدث (صفر عند الإيقاف/الإنهاء)."""
    from hr.models import EmployeeInsuranceEvent

    if event.action in (EmployeeInsuranceEvent.Action.TERMINATE, EmployeeInsuranceEvent.Action.SUSPEND):
        return Decimal("0")
    return Decimal(str(event.insurance_wage_snapshot or 0))


def insurance_base_segments(employee, period_start, period_end, *, fallback_wage=None, termination_as_of=None):
    """(بداية، نهاية، أجر تأميني) مقسمة على أيام الفترة عند كل تغيير.

    التقسيم **باليوم لا بالشهر**: حدث تأمين في 16 من الشهر يعني 15 يومًا
    بالأجر القديم و15 بالجديد (شهر 30 يومًا)، بدل تطبيقه على الشهر كله
    أو تجاهله.

    حدود التقسيم: تاريخ التعيين (الأجر **قبله صفر**)، تاريخ نهاية الخدمة،
    وأحداث التأمين (اشتراك/تعديل أجر/إيقاف/استئناف/إنهاء). الأجر الساري
    قبل أول حدث هو لقطة الأجر السابق المسجلة على الحدث نفسه.
    """
    # سعودية-٤: البوابة حالة الفترة لا حالة اليوم. موظف أُوقف تأمينه
    # ٢٠٢٩ وإعادة احتساب ٢٠٢٥ كانت ترجع صفرًا لأن is_insured الحالية
    # مقفولة — والعكس لفترة قبل الاشتراك. بلا أحداث أصلًا لا مصدر
    # مؤرخ، فحالة البطاقة هي المرجع كما كانت.
    from hr.models import EmployeeInsuranceEvent

    _enroll_actions = (EmployeeInsuranceEvent.Action.ENROLL, EmployeeInsuranceEvent.Action.RESUME)
    if fallback_wage is None and not employee.insurance_events.exists():
        if not employee.is_insured:
            return [(period_start, period_end, Decimal("0"))]
    wage = Decimal(str(fallback_wage if fallback_wage is not None else employee.insurance_wage or 0))
    # أجر الفترة يبدأ من الحالة **السارية عند بدايتها** لا من أجر اليوم:
    # إعادة احتساب شهر قديم كانت تأخذ أجر التأمين الحالي فتُخرج قسطًا
    # بتاريخ لم يحل فيه ذلك الأجر. الحدث الأحدث قبل بداية الفترة يحمل
    # اللقطة الصحيحة (وهي أيضًا «الأجر السابق» لأول حدث داخلها).
    if fallback_wage is None:
        prior_event = (
            employee.insurance_events.filter(event_date__lt=period_start).order_by("-event_date", "-id").first()
        )
        if prior_event is not None and prior_event.insurance_wage_snapshot is not None:
            # لقطة حدث الإيقاف/الإنهاء هي الأجر قبل الإيقاف، والساري
            # بعده صفر — قراءتها أجرًا كانت تسعّر فترة موقوفة كاملة.
            wage = insurance_wage_after_event(prior_event, wage)
        else:
            # فترة سابقة لأول حدث: الأجر الساري وقتها هو «اللقطة السابقة»
            # لأقرب حدث بعدها، لا أجر اليوم. بلا هذا كانت إعادة احتساب شهر
            # قديم تسبق أول زيادة تأمينية تأخذ الأجر الجديد. وقبل أول
            # اشتراك/استئناف لا تأمين أصلًا، مهما كان على البطاقة اليوم.
            next_event = (
                employee.insurance_events.filter(event_date__gte=period_start).order_by("event_date", "id").first()
            )
            if next_event is not None:
                if next_event.action in _enroll_actions:
                    wage = Decimal("0")
                else:
                    previous = next_event.previous_wage_snapshot
                    if previous is not None and Decimal(str(previous)) > 0:
                        wage = Decimal(str(previous))
    # التقسيم حساب فترة صرف: حدث داخل الفترة يقسمها بيومه ولو كان
    # تاريخه بعد اليوم — شهر الإنهاء نفسه مقسوم باليوم لا صفر ولا كامل
    # (HR-16)، وقطع الأحداث عند اليوم كان يعطي الشهر كاملًا. الاستثناء
    # عند احتساب دورة مبكرًا فقط: المُحتسِب يمرّر termination_as_of
    # باليوم فلا يقسم إنهاءٌ لم يحل شهرَ الدورة ولا يصفّره قبل وقوعه.
    termination_cutoff = termination_as_of or period_end
    events = []
    for event in employee.insurance_events.filter(event_date__gte=period_start, event_date__lte=period_end).order_by(
        "event_date", "id"
    ):
        if event.action == EmployeeInsuranceEvent.Action.TERMINATE and event.event_date > termination_cutoff:
            continue
        previous = None if event.previous_wage_snapshot is None else Decimal(str(event.previous_wage_snapshot))
        if event.action in _enroll_actions:
            # قبل الاشتراك/الاستئناف لا أجر تأميني، ولو حملت البطاقة
            # أجرًا وقت تسجيل الحدث فظهر في اللقطة السابقة.
            previous = Decimal("0")
        events.append((event.event_date, insurance_wage_after_event(event, wage), previous))
    # الأجر الساري بعد التعيين = لقطة الأجر السابق لأول حدث في الفترة،
    # وإلا الأجر الحالي. (لقطة الصفر مش لقطة أجر: هي حد «قبل التعيين».)
    first_previous = next((item[2] for item in events if item[2] is not None and item[2] > 0), None)
    # (التاريخ، الأجر بعده، الأجر قبله، ترتيب التطبيق في اليوم نفسه).
    # حد التعيين يُطبَّق قبل حدث اليوم نفسه: تعيين واشتراك في ١٦ كان حد
    # التعيين (بقيمته الصفرية «قبل التعيين») يمسح أجر حدث الاشتراك فيصير
    # المقطع كله صفرًا (M-051 من باب آخر).
    boundaries = [(day, after, previous, 1) for day, after, previous in events]
    hire = employee.hire_date
    if isinstance(hire, str):
        hire = date.fromisoformat(hire)
    if hire and period_start < hire <= period_end:
        # الحد (التاريخ، الأجر بعده، الأجر قبله): قبل التعيين صفر، وبعده
        # الأجر الساري. عكس الترتيب كان بيسعّر أيام ما قبل التعيين بالأجر
        # الحالي — نفس عيب M-051 من باب تاني.
        boundaries.append((hire, first_previous if first_previous is not None else wage, Decimal("0"), 0))
    exits = [day for day in (employee.termination_date, employee.pension_date) if day]
    if exits:
        last_day = min(exits)
        if period_start <= last_day < period_end and last_day <= termination_cutoff:
            boundaries.append((last_day + timedelta(days=1), Decimal("0"), None, 2))
    boundaries.sort(key=lambda item: (item[0], item[3]))
    segments = []
    cursor = period_start
    current = wage
    if boundaries and boundaries[0][2] is not None:
        current = boundaries[0][2]
    for boundary_date, boundary_wage, _previous, _order in boundaries:
        if boundary_date > cursor:
            segments.append((cursor, boundary_date - timedelta(days=1), current))
        current = boundary_wage
        cursor = boundary_date
    segments.append((cursor, period_end, current))
    return segments


def insurance_base_for_period(
    employee, period_start, period_end, *, fallback_wage=None, min_base=None, max_base=None, termination_as_of=None
):
    """أجر الاشتراك المكافئ للفترة بعد تقسيم الأحداث وتناسب الأيام التقويمية.

    المقام أيام تقويمية لا أيام عمل: الاشتراك شهري لا بأيام الحضور.
    """
    segments = insurance_base_segments(
        employee, period_start, period_end, fallback_wage=fallback_wage, termination_as_of=termination_as_of
    )
    if len(segments) == 1:
        wage = segments[0][2]
        # مؤمَّن عليه الفترة كلها بأجر تأميني صفر: الصفر هنا أجر تحت
        # الحد الأدنى لا «لا تأمين» (بند ١٩ — القسط على الحد الأدنى
        # ٢٩٧/٥٠٦٫٢٥). مقطع الصفر داخل فترة مقسمة (قبل التعيين/بعد
        # الإيقاف) يبقى صفرًا في الترجيح أسفل، فلا يتحول شهر جزئي
        # إلى كامل.
        hire = employee.hire_date
        if isinstance(hire, str):
            hire = date.fromisoformat(hire)
        if wage <= 0 and employee.is_insured and min_base and (hire is None or hire <= period_start):
            wage = Decimal(str(min_base))
        return _clamp_insurance_base(wage, min_base, max_base)
    total_days = Decimal(max(1, (period_end - period_start).days + 1))
    weighted = Decimal("0")
    for start, end, wage in segments:
        days = Decimal(max(0, (end - start).days + 1))
        weighted += _clamp_insurance_base(wage, min_base, max_base) * days
    return (weighted / total_days).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _clamp_insurance_base(wage, min_base=None, max_base=None):
    """قص الأجر التأميني على حدود الحزمة — بلا رفع الصفر.

    صفر ليس أجرًا تحت الحد الأدنى: هو «لا تأمين» في هذا المقطع (قبل التعيين،
    أو بعد الإنهاء/الإيقاف). رفعه إلى الحد الأدنى كان يسعّر أيامًا بلا تأمين
    ويحوّل شهرًا جزئيًا إلى شهر كامل.
    """
    wage = Decimal(str(wage or 0))
    if wage <= 0:
        return Decimal("0")
    if min_base:
        wage = max(wage, Decimal(str(min_base)))
    if max_base:
        wage = min(wage, Decimal(str(max_base)))
    return wage


def _insurance_rates(cycle, employee):
    """(نسبة الموظف، نسبة صاحب العمل، الحد الأدنى، الحد الأقصى) من قواعد الدورة.

    من نفس إعدادات الاحتساب التي بنت سطور INS-EMP/INS-EMPR: قراءة
    configuration الخام لمجموعة القواعد كانت تعطي السعودي النسب الأساسية
    (9.75/11.75) في كتلة الشهر الجزئي بينما القسيمة تحسب بشريحة المعاش
    والجنسية (10.75/12.75) — نسبتان في قسيمة واحدة.
    """
    insurance = _insurance_configuration_for(cycle, employee) or {}
    employee_rate = Decimal(str(insurance.get("employee_rate") or 0))
    employer_rate = Decimal(str(insurance.get("employer_rate") or 0))
    min_base = Decimal(str(insurance.get("min_base") or 0))
    max_base = Decimal(str(insurance.get("max_base") or 0)) or Decimal("999999999")
    return employee_rate, employer_rate, min_base, max_base


def insurance_contribution_limits(company):
    """(الحد الأدنى، الحد الأقصى) لأجر الاشتراك من مجموعة قواعد الشركة السارية.

    الحد الأقصى قد يكون None إذا لم تُضبط القواعد: حينها لا سقف.
    """
    from .models import PayrollRuleSet

    rule_set = (
        PayrollRuleSet.objects.filter(company_id=company.pk, is_active=True).order_by("-effective_from", "-id").first()
    )
    configuration = (rule_set.configuration or {}) if rule_set else {}
    insurance = configuration.get("insurance") or {}
    try:
        minimum = Decimal(str(insurance.get("min_base") or 0))
        maximum = Decimal(str(insurance["max_base"])) if insurance.get("max_base") not in (None, "") else None
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0"), None
    return minimum, maximum


def insurance_wage_needs_confirmation(company, basic, wage):
    """هل أجر التأمين أقل من المسموح فعلًا (الأساسي مقصوصًا بسقف الاشتراك)؟

    أجر التأمين يساوي سقف الاشتراك مع أساسي أعلى منه ليس نقصًا — كلاهما
    يدفع نفس الاشتراك — فلا يستحق تأكيدًا.
    """
    basic, wage = Decimal(str(basic or 0)), Decimal(str(wage or 0))
    if basic <= 0 or wage >= basic:
        return False
    _, maximum = insurance_contribution_limits(company)
    allowed = min(basic, maximum) if maximum is not None else basic
    return wage < allowed


def insurance_wage_gap(employee, on_date=None):
    """أجر التأمين أقل من الأساسي: الفرق وأثره الشهري على التأمينات.

    يرجع None لو الموظف غير مؤمَّن أو أجر تأمينه لا يقل عن أساسيه.
    النسب من مجموعة قواعد الشركة السارية (نفس محرك الاحتساب)، مع تطبيق
    الحد الأدنى والأقصى لأجر الاشتراك. on_date يحدد هل نحن في شهر
    مراجعة أجر التأمين أم لا.
    """
    basic = Decimal(employee.basic_salary or 0)
    insured_wage = Decimal(employee.insurance_wage or 0)
    if not employee.is_insured:
        return None
    # HR-11: أجر الاشتراك يشمل البدلات المستمرة (سكن/انتقال) لا الأساسي
    # وحده. المقارنة بالأساسي وحده كانت تمرّر بدل سكن كاملًا خارج أجر
    # التأمين بلا أي تحذير، فيقل الاشتراك الشهري بفرق البدل.
    on_date = on_date or clock_today()
    allowances = continuous_allowances_for_date(employee, on_date)
    expected_wage = basic + allowances
    if insured_wage >= expected_wage:
        return None
    from .models import PayrollRuleSet

    rule_set = (
        PayrollRuleSet.objects.filter(company_id=employee.company_id, is_active=True)
        .order_by("-effective_from", "-id")
        .first()
    )
    configuration = (rule_set.configuration or {}) if rule_set else {}
    insurance = insurance_config_for(employee.company, employee, on_date=on_date, stored=configuration)
    minimum = Decimal(str(insurance.get("min_base") or 0))
    maximum = Decimal(str(insurance.get("max_base") or expected_wage))
    employee_rate = Decimal(str(insurance.get("employee_rate") or 0))

    def contributions(value):
        """(حصة الموظف، حصة صاحب العمل) — حصة صاحب العمل بدالة المحرك
        نفسها (فصل الأخطار المهنية بحدها الأدنى) لا بالنسبة المسطحة."""
        base = min(max(value, minimum), maximum)
        return money(base * employee_rate / Decimal("100")), money(employer_insurance_amount(insurance, value))

    employee_on_wage, employer_on_wage = contributions(insured_wage)
    employee_on_basic, employer_on_basic = contributions(expected_wage)
    employee_gap = employee_on_basic - employee_on_wage
    employer_gap = employer_on_basic - employer_on_wage
    if employee_gap <= 0 and employer_gap <= 0:
        # أجر التأمين عند سقف الاشتراك: لا فرق فعلي، فلا تحذير ولا نقص
        return None
    company = employee.company
    review_month = getattr(company, "insurance_review_month", None)
    today = on_date or clock_today()
    return {
        "basic_salary": money(basic),
        "allowances": money(allowances),
        "expected_wage": money(expected_wage),
        "insurance_wage": money(insured_wage),
        "wage_gap": money(expected_wage - insured_wage),
        "employee_monthly_gap": employee_gap,
        "employer_monthly_gap": employer_gap,
        "monthly_gap": employee_gap + employer_gap,
        "policy": getattr(company, "insurance_wage_policy", "warn"),
        "review_month": review_month,
        "is_review_month": bool(review_month) and today.month == review_month,
    }


def sync_insurance_wage_with_basic(employee, *, new_basic=None, effective_date=None):
    """مراجعة أجر التأمين — مرة واحدة في السنة، في شهر المراجعة وحده.

    في مصر يُراجع أجر التأمين سنويًا لا مع كل زيادة، فالزيادة في أي شهر
    آخر لا تمسّ أجر التأمين إطلاقًا. وفي شهر المراجعة فقط:
    «auto» يرفع أجر التأمين للراتب الأساسي الجديد (لا ينزل عنه أبدًا)،
    و«warn» يُبقيه ويكتفي بتحذير في الشاشة.
    يرجع True إن تغيّر أجر التأمين.
    """
    if not employee.is_insured:
        return False
    company = employee.company
    review_month = getattr(company, "insurance_review_month", None)
    if not review_month:
        return False
    month = (effective_date or clock_today()).month
    if month != review_month:
        return False
    if getattr(company, "insurance_wage_policy", "warn") != "auto":
        return False
    # سعودية-5: هدف المزامنة الأساسي + البدلات المستمرة (سكن/انتقال) لا
    # الأساسي وحده — أجر الاشتراك يشملها، والمزامنة للأساسي وحده كانت
    # تترك بدل السكن خارج التأمين بعد كل مراجعة سنوية رغم تحذير الفجوة.
    sync_date = effective_date or clock_today()
    target = Decimal(new_basic if new_basic is not None else employee.basic_salary or 0) + (
        continuous_allowances_for_date(employee, sync_date)
    )
    current = Decimal(employee.insurance_wage or 0)
    if target <= current:
        return False
    # التزامن يمرّ من سجل الأحداث بتاريخ سريان، لا بكتابة الحقل مباشرة:
    # الكتابة المباشرة كانت تمحو التاريخ، فإعادة احتساب شهر قديم تقرأ أجر
    # اليوم، والزيادة المستقبلية لا تُزامن عند حلولها. الحدث يحفظ اللقطة
    # بتاريخها، و`insurance_base_segments` يقرأ الأجر الساري للفترة منه.
    from .models import EmployeeInsuranceEvent

    record_insurance_event(
        employee,
        action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
        event_date=effective_date or clock_today(),
        insurance_wage=money(target),
        notes="مزامنة سنوية لأجر التأمين مع الأساسي (شهر المراجعة).",
    )
    return True


@transaction.atomic
def change_employee_salary(employee, new_salary, effective_date, change_type, reason="", actor=None):
    """تغيير الراتب الأساسي عبر سجل تاريخي — الطريق الوحيد المعتمد.

    السجل append-only ومرتّب بتاريخ السريان: الراتب السابق هو الساري
    في اليوم السابق للسريان (لا الراتب الحالي في بطاقة الموظف، فقد
    يكون لتغيير مستقبلي)، ولا يُقبل تغيير بتاريخ يساوي/يسبق آخر تغيير
    مسجل حتى لا يفسد تسلسل «السابق/الجديد» أو تتغير مرتبات فترات
    سابقة بصمت. التصحيح التاريخي يكون بتغيير جديد لاحق موثّق السبب.
    """
    try:
        new_salary = Decimal(str(new_salary))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError("الراتب الجديد غير صالح.") from exc
    if not new_salary.is_finite() or new_salary < 0:
        raise ValidationError("الراتب الجديد لا يمكن أن يكون سالبًا.")
    if isinstance(effective_date, str):
        try:
            effective_date = date.fromisoformat(effective_date)
        except ValueError as exc:
            raise ValidationError("تاريخ سريان تغيير الراتب غير صالح.") from exc
    if not isinstance(effective_date, date):
        raise ValidationError("تاريخ سريان تغيير الراتب غير صالح.")
    # قفل الموظف يمنع تغييرين متزامنين من قراءة «آخر تغيير» نفسه.
    employee = Employee.objects.select_for_update().get(pk=employee.pk)
    hire_date = employee.hire_date
    if isinstance(hire_date, str):
        hire_date = date.fromisoformat(hire_date)
    if effective_date < hire_date:
        raise ValidationError("تاريخ سريان تغيير الراتب يسبق تاريخ التعيين.")
    latest = employee.salary_history.order_by("-effective_date", "-id").first()
    if latest and effective_date <= latest.effective_date:
        raise ValidationError(
            "يوجد تغيير راتب مسجل بسريان لاحق أو مساوٍ لهذا التاريخ؛ "
            "لا يُدخل تغيير تاريخي متعارض — سجّل تصحيحًا جديدًا بتاريخ لاحق."
        )
    previous_salary = money(salary_for_date(employee, effective_date - timedelta(days=1)))
    history = EmployeeSalaryHistory(
        employee=employee,
        effective_date=effective_date,
        previous_salary=previous_salary,
        new_salary=money(new_salary),
        change_type=change_type,
        reason=reason,
        changed_by=actor,
    )
    # لا full_clean هنا: واجهة API الحالية تقبل change_type="raise"
    # رغم أنه ليس ضمن choices النموذج، وتغيير ذلك خارج نطاق الإصلاح.
    history.save()
    employee._salary_history_update = True
    # تغيير مستقبلي يبقى في السجل حتى تاريخ سريانه: بطاقة الموظف تعكس
    # الراتب الساري اليوم، لا الزيادة المقررة بعد سنة (كانت تُرفع فورًا
    # فتُخصم منها تأمينات وضريبة الشهر الحالي، والاحتساب يقرأ التاريخية).
    if effective_date <= clock_today():
        employee.basic_salary = history.new_salary
        employee.save(update_fields=["basic_salary", "updated_at"])
        sync_insurance_wage_with_basic(employee, new_basic=history.new_salary, effective_date=history.effective_date)
    # تغيير الراتب قرار مالي على الموظف: قديم ← جديد وتاريخ السريان والسبب.
    log_action(
        user=actor,
        company=employee.company,
        action="update",
        resource_type="employee",
        object_id=employee.pk,
        branch=employee.branch,
        label=employee.full_name_ar,
        details={
            "event": "salary_change",
            "history": history.pk,
            "previous_salary": str(history.previous_salary),
            "new_salary": str(history.new_salary),
            "effective_date": str(effective_date),
            "change_type": str(change_type),
            "reason": history.reason,
        },
    )
    return history


def _add_months_clamped(origin, months):
    """تاريخ بعد ``months`` شهرًا من الأصل مع تقييد اليوم بنهاية الشهر.

    يُحسب دائمًا من تاريخ الأصل لا من التاريخ السابق، فيعود اليوم
    الأصلي بعد شهر قصير: 31 يناير ← 28/29 فبراير ← 31 مارس.
    """
    total = origin.year * 12 + (origin.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    day = min(origin.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


@transaction.atomic
def disburse_loan(
    loan, treasury_account, actor=None, confirm_negative_treasury=None, disbursement_date=None, branch=None
):
    """صرف سلفة من الخزينة: مدين 1150 / دائن الخزينة + إنشاء الأقساط.

    سياسة تاريخ الصرف (HR-HIGH-NEW-02): حركة الخزينة وقيدها بتاريخ
    الصرف الفعلي — اليوم افتراضيًا، أو تاريخ يحدده المستخدم صراحةً —
    لا بتاريخ إصدار/طلب السلفة (``issue_date``). ترحيل القيد يتحقق
    من أن فترة تاريخ الصرف مفتوحة، فلا يقع الصرف في فترة مقفلة.

    ولا صرف قبل تاريخ الإصدار (16/12 بند 4/3): سلفة مجدولة بتاريخ إصدار
    مستقبلي لا تُصرف اليوم بحركة خزينة مؤرخة بتاريخ الإصدار — النقد لم يخرج
    بعد والقيد المستقبلي مسموح بالتصميم لكنه لا يسبق وجود السلفة. التاريخ
    الافتراضي هو تاريخ الصرف الفعلي (اليوم).
    """
    # قفل صف السلفة وإعادة القراءة: صرفان متزامنان لا ينشئان حركتين.
    loan = EmployeeLoan.objects.select_for_update().select_related("company", "employee").get(pk=loan.pk)
    _assert_branch_scope(branch, employee=loan.employee, treasury_account=treasury_account)
    # حالة السلفة نفسها لا حركة صرفها وحدها: سلفة ملغاة أو سُدّدت يدويًا
    # لا تُصرف نقدًا من الخزينة.
    if loan.status == EmployeeLoan.Status.CANCELLED:
        raise ValidationError("هذه السلفة ملغاة؛ لا تُصرف. أنشئ سلفة جديدة إن كان الصرف مطلوبًا.")
    if loan.status == EmployeeLoan.Status.SETTLED:
        raise ValidationError("هذه السلفة مسددة بالكامل؛ لا تُصرف مرة أخرى.")
    if loan.disbursement_transaction_id:
        raise ValidationError("تم صرف هذه السلفة من قبل.")
    # موظف منتهي الخدمة لا تُصرف له سلفة جديدة: السلفة تُخصم من مرتب لن
    # يأتي، وتُسوَّى في نهاية الخدمة كمديونية بلا مصدر.
    terminated_status = (
        Employee.Status.RESIGNED,
        Employee.Status.RETIRED,
    )
    terminated_employment = (
        Employee.EmploymentStatus.RESIGNED,
        Employee.EmploymentStatus.RETIRED,
    )
    if (
        loan.employee.status in terminated_status
        or loan.employee.employment_status in terminated_employment
        or (loan.employee.termination_date and loan.employee.termination_date <= clock_today())
    ):
        raise ValidationError("الموظف منتهي الخدمة؛ لا تُصرف له سلفة. سوِّ مستحقاته في تسوية نهاية الخدمة.")
    today = clock_today()
    if disbursement_date is None:
        # الافتراضي تاريخ الصرف الفعلي (اليوم) لا تاريخ الإصدار: سلفة مجدولة
        # لإصدار مستقبلي لا تُصرف اليوم بحركة مؤرخة بتاريخ الإصدار.
        disbursement_date = today
        if disbursement_date < loan.issue_date:
            raise ValidationError(
                f"السلفة مجدولة بتاريخ إصدار مستقبلي ({loan.issue_date}) — لا تُصرف قبل تاريخ إصدارها."
            )
    elif isinstance(disbursement_date, str):
        try:
            disbursement_date = date.fromisoformat(disbursement_date)
        except ValueError:
            raise ValidationError("تاريخ الصرف غير صحيح.") from None
    elif hasattr(disbursement_date, "date"):
        disbursement_date = disbursement_date.date()
    if disbursement_date < loan.issue_date:
        raise ValidationError("تاريخ الصرف الفعلي لا يسبق تاريخ إصدار السلفة.")
    # تاريخ صرف مستقبلي كان يُخرج النقد من الخزينة اليوم بحركة مؤرخة بعد
    # تاريخها: رصيد الخزينة وكشفها يخالفان الواقع حتى يأتي التاريخ، بلا
    # أي أثر يذكّر بذلك. الصرف يُسجَّل بتاريخه الفعلي فقط.
    if disbursement_date > today:
        raise ValidationError(
            f"تاريخ صرف السلفة ({disbursement_date}) في المستقبل — النقد لم يخرج بعد. "
            f"سجّل الصرف بتاريخه الفعلي ({today}) أو أقدم."
        )
    principal = money(loan.principal)
    installment_amount = money(loan.installment_amount)
    if principal <= 0 or installment_amount <= 0 or loan.installment_count < 1:
        raise ValidationError("أصل السلفة وقيمة القسط وعدد الأقساط يجب أن تكون موجبة.")
    # الأقساط الأولى بقيمة القسط، والأخير يأخذ الباقي — المجموع = الأصل
    # تمامًا ولو لم يقبل القسمة. باقٍ غير موجب = قيمة قسط مبالغ فيها.
    last_installment = money(principal - installment_amount * (loan.installment_count - 1))
    if last_installment <= 0:
        raise ValidationError("قيمة القسط × (عدد الأقساط − 1) تتجاوز أصل السلفة؛ راجع قيمة القسط أو عدد الأقساط.")
    accounts = _payroll_accounts(loan.company)
    receivable = loan.receivable_account or accounts["loan_receivable"]
    txn = post_treasury_transaction(
        company=loan.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=loan.principal,
        transaction_date=disbursement_date,
        description=f"صرف سلفة {loan.reference} — {loan.employee.full_name_ar}",
        counterpart_account=receivable,
        created_by=actor,
        confirm_negative_treasury=confirm_negative_treasury,
        # السلفة مستند موظف بلا فرع: فرع الحركة فرع الموظف (أو فرع الخزينة).
        branch=loan.employee.branch_id and loan.employee.branch or treasury_account.branch,
    )
    loan.disbursement_transaction = txn
    loan.disbursed_at = timezone.now()
    loan.disbursed_by = actor
    loan.outstanding_balance = loan.principal
    loan.save(
        update_fields=(
            "disbursement_transaction",
            "disbursed_at",
            "disbursed_by",
            "outstanding_balance",
        )
    )
    # أول قسط بعد شهر من تاريخ الصرف (بند 18/12 M-050): كان يستحق بتاريخ
    # الصرف نفسه، فيُخصم من مرتب الشهر الذي استلم فيه الموظف السلفة — وأحيانًا
    # من مرتب صُرف قبل خروج النقد — فيتكرر الخصم في شهر الصرف. الآن الشهر
    # الذي صُرفت فيه السلفة لا يخصم منها شيئًا، وكل قسط تالٍ بعد شهر من
    # تاريخ الصرف مع تقييد اليوم بنهاية الشهر القصير.
    created = []
    for index in range(loan.installment_count):
        created.append(
            LoanInstallment.objects.create(
                loan=loan,
                due_date=_add_months_clamped(disbursement_date, index + 1),
                amount=last_installment if index == loan.installment_count - 1 else installment_amount,
            )
        )
    log_action(
        user=actor,
        company=loan.company,
        action="update",
        resource_type="employee_loan",
        object_id=loan.pk,
        label=f"{loan.reference} — {loan.employee.full_name_ar}",
        details={
            "event": "loan_disbursed",
            "principal": str(loan.principal),
            "installments": len(created),
            "installment_amount": str(installment_amount),
            "disbursement_date": str(disbursement_date),
            "treasury_account": treasury_account.pk,
            "treasury_transaction": txn.pk,
        },
    )
    return txn, created


# ------------------------------------------------------- رصيد الإجازات ونهاية الخدمة
def leave_policy_for(company, on_date=None):
    """إصدار سياسة الإجازات الساري في تاريخ (أو الإصدار الحالي بلا تاريخ).

    التعديل ينشئ إصدارًا جديدًا بتاريخ سريانه، فيبقى الماضي محسوبًا بالقواعد
    التي كانت سارية وقتها. النداء بلا تاريخ يُرجع الإصدار الساري اليوم — نفس
    سلوك ما قبل الإصدارات للشركة ذات الإصدار الواحد.
    """
    from .models import LeavePolicy

    policies = LeavePolicy.objects.filter(company=company)
    if on_date is None:
        on_date = clock_today()
    if isinstance(on_date, str):
        on_date = date.fromisoformat(on_date)
    policy = policies.filter(effective_from__lte=on_date).order_by("-effective_from", "-id").first()
    if policy is not None:
        return policy
    # تاريخ قبل أول إصدار: نرجع أقدم إصدار مسجل، وإلا ننشئ الأول.
    policy = policies.order_by("effective_from", "id").first()
    if policy is not None:
        return policy
    # الافتراضيات تُبنى فقط عند إنشاء أول إصدار: قراءة قاعدة الحزمة وتاريخ
    # بداية السياسة استعلامان لا يحتاجهما كل نداء لرصيد الإجازات (كانا
    # يظهران في مسار القراءة الساخن: 16 استعلامًا بدل 15).
    defaults = _leave_policy_defaults(company)
    policy, _ = LeavePolicy.objects.get_or_create(
        company=company, effective_from=defaults["effective_from"], defaults=defaults
    )
    return policy


def _leave_policy_defaults(company):
    """افتراضيات أول إصدار سياسة إجازات لشركة.

    الترحيل مطفأ افتراضيًا، ويبدأ من سنة إنشاء السياسة عند تفعيله — لا لفّ
    من سنة تعيين الموظفين القدامى (M-057). وعتبة الاستحقاق الأعلى من حزمة
    البلد (قاعدة `leave_annual`): نظام العمل السعودي م109 يرفعها بعد خمس
    سنوات بلا شرط سن، ومصر بعد عشر سنوات أو سن الخمسين. افتراضيات النموذج
    تبقى لمن لا قاعدة له.
    """
    defaults = {
        "carryover_max_days": Decimal("0"),
        "carryover_start_year": clock_today().year,
        "effective_from": _leave_policy_start_date(company),
    }
    leave_rule = payroll_rule(company.country, "leave_annual") or {}
    if leave_rule:
        defaults.update(
            {
                "annual_days": Decimal(str(leave_rule.get("base_days", 21))),
                "long_service_years": int(leave_rule.get("threshold_years", 10)),
                "long_service_age": int(leave_rule.get("threshold_age", 0)),
                "long_service_annual_days": Decimal(str(leave_rule.get("higher_days", 30))),
            }
        )
    return defaults


def leave_policy_versions(company):
    """كل إصدارات سياسة الإجازات للشركة مرتبة بتاريخ السريان."""
    from .models import LeavePolicy

    return list(LeavePolicy.objects.filter(company=company).order_by("effective_from", "id"))


def policy_version_at(versions, day):
    """الإصدار الساري في يوم من قائمة إصدارات مرتبة (أو أقدمها)."""
    chosen = None
    for version in versions:
        if version.effective_from <= day:
            chosen = version
        else:
            break
    return chosen or (versions[0] if versions else None)


def _leave_policy_start_date(company):
    """تاريخ بداية أول إصدار لسياسة شركة جديدة.

    أول سنة مالية لها إن وُجدت (الرصيد يُحسب من بداية عمل الشركة)، وإلا
    تاريخ إنشاء الشركة، وإلا اليوم — لا تاريخ ثابت يسبق عمر البرنامج.
    """
    from core.models import FiscalYear

    fiscal = (
        FiscalYear.objects.filter(company=company).order_by("start_date").values_list("start_date", flat=True).first()
    )
    if fiscal:
        return fiscal
    created = getattr(company, "created_at", None)
    if created is not None:
        return created.date() if hasattr(created, "date") else created
    return clock_today()


# نافذة «عمل جمعة» الواحدة: سجل واحد في آخر 365 يومًا يكفي.
FRIDAY_WORK_WINDOW = timedelta(days=365)


def employee_works_fridays(employee, as_of=None):
    """هل يعمل الموظف الجُمَع؟ سجل «عمل جمعة» واحد يكفي، في آخر ١٢ شهرًا.

    النافذة سنة لا الأبد: جمعة واحدة في يوم زحمة لا تجعل الموظف «عامل
    جُمَع» طول عمره — والقاعدة تحكم رصيد الإجازات والخصم معًا.
    """
    query = AttendanceRecord.objects.filter(employee_id=employee.pk, friday_worked=True)
    if as_of is not None:
        query = query.filter(work_date__lte=as_of, work_date__gte=as_of - FRIDAY_WORK_WINDOW)
    return query.exists()


def _friday_worked_dates(employee, span_start, span_end):
    """تواريخ «عمل جمعة» في مدى (استعلام واحد) — لتقييم كل سنة على حِدة."""
    return sorted(
        AttendanceRecord.objects.filter(
            employee_id=employee.pk,
            friday_worked=True,
            work_date__range=(span_start - FRIDAY_WORK_WINDOW, span_end),
        ).values_list("work_date", flat=True)
    )


def friday_works_on(dates, as_of):
    """هل يعمل الجُمَع اعتبارًا من ``as_of``؟ نفس نافذة ``employee_works_fridays``."""
    window_start = as_of - FRIDAY_WORK_WINDOW
    return any(window_start <= day <= as_of for day in dates)


def leave_working_days(employee, start_date, end_date):
    """أيام العمل في فترة إجازة — واجهة عامة لنفس حساب رصيد الإجازات."""
    return _leave_working_days(employee, start_date, end_date)


def holidays_between(employee, start_date, end_date):
    """أيام العُطل المسجلة في فترة — استعلام واحد، بلا حساب تقويم."""
    return set(
        AttendanceRecord.objects.filter(
            employee=employee,
            status=AttendanceRecord.Status.HOLIDAY,
            work_date__range=(start_date, end_date),
        ).values_list("work_date", flat=True)
    )


def leave_calendar(employee, start_date, end_date):
    """(أيام العُطل المسجلة، هل يعمل الجُمَع) لفترة — استعلامان مرة واحدة.

    تُبنى مرة لكل حساب بدل استعلام لكل يوم: صفحة أرصدة فيها عشرات
    الموظفين وسنوات خدمة كانت تعني آلاف الاستعلامات.
    """
    return holidays_between(employee, start_date, end_date), employee_works_fridays(employee, as_of=start_date)


def working_days_between(start_date, end_date, holidays, friday_works):
    """أيام العمل بين تاريخين على تقويم محسوب مسبقًا (بلا استعلامات)."""
    if end_date < start_date:
        return Decimal("0")
    days = Decimal("0")
    current = start_date
    while current <= end_date:
        if (current.weekday() != 4 or friday_works) and current not in holidays:  # 4 = الجمعة
            days += Decimal("1")
        current += timedelta(days=1)
    return days


def _leave_working_days(employee, start_date, end_date):
    """أيام العمل الفعلية في فترة إجازة.

    الجمعة هي يوم الراحة الأسبوعي المعروف في النظام (عملها له بدل
    خاص)، وأي يوم مسجل «عطلة» في الحضور لا يُخصم من رصيد الإجازة.
    موظف له «عمل جمعة» مسجل في آخر سنة يعمل الجُمَع فعلًا، فجمعتُه يوم
    عمل في رصيده وخصمه (بند M-062).
    لا نفترض السبت راحة بلا سياسة شركة مسجلة بذلك.
    """
    if end_date < start_date:
        return Decimal("0")
    holidays, friday_works = leave_calendar(employee, start_date, end_date)
    return working_days_between(start_date, end_date, holidays, friday_works)


def _approved_leave_days(employee, kind, period_start, period_end, *, holidays=None, friday_works=None, requests=None):
    """أيام إجازة معتمدة موزعة على تقاطع فترتها الفعلية مع الفترة المطلوبة.

    ``days`` المسجل قد يكون جزئيًا (نصف يوم مثلًا) فيوزَّع تناسبيًا
    على أيام العمل في الطلب كله، لكنه لا يتجاوز أيام العمل الفعلية
    إن أُدخل بعدّ تقويمي. وبذلك لا تُخصم أيام بعد تاريخ التقرير أو
    نهاية الخدمة، وتتقسم الإجازة العابرة لنهاية السنة بين السنتين.
    """
    if period_end < period_start:
        return Decimal("0")
    if requests is None:
        requests = LeaveRequest.objects.filter(
            employee=employee,
            kind=kind,
            status=LeaveRequest.Status.APPROVED,
            start_date__lte=period_end,
            end_date__gte=period_start,
        )
    else:
        # قائمة محمّلة مسبقًا (حساب ترحيل عدة سنوات): تصفية في الذاكرة.
        requests = [r for r in requests if r.start_date <= period_end and r.end_date >= period_start]
    # اتحاد الأيام: اليوم المتداخل بين طلبين معتمدين يُحسب مرة واحدة
    # (بأعلى نصيب يومي) لا مرتين.
    if holidays is None or friday_works is None:
        span_start = min([period_start] + [r.start_date for r in requests]) if requests else period_start
        span_end = max([period_end] + [r.end_date for r in requests]) if requests else period_end
        holidays, friday_works = leave_calendar(employee, span_start, span_end)
    per_day = {}
    for request in requests:
        request_working_days = working_days_between(request.start_date, request.end_date, holidays, friday_works)
        if request_working_days <= 0:
            continue
        recorded_days = min(Decimal(str(request.days)), request_working_days)
        daily = recorded_days / request_working_days
        current = max(request.start_date, period_start)
        segment_end = min(request.end_date, period_end)
        while current <= segment_end:
            if working_days_between(current, current, holidays, friday_works) > 0:
                per_day[current] = max(per_day.get(current, Decimal("0")), daily)
            current += timedelta(days=1)
    total = sum(per_day.values(), Decimal("0"))
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def annual_leave_carryover(employee, year, policy):
    """المُرحَّل من الإجازة السنوية إلى ``year`` من السنين السابقة (M-057).

    رصيد الإجازات كان يبدأ من الصفر كل يناير، بينما بدل نهاية الخدمة
    يحتسب الاستحقاق المتراكم عبر سنوات الخدمة — رقمان متناقضان لنفس
    الموظف. الترحيل: متبقي كل سنة (استحقاقها + المُرحَّل إليها − المعتمد
    فيها)، بسقف السياسة ``carryover_max_days`` (فارغ = بلا سقف، صفر = لا ترحيل).

    **HR-14 — السقف هنا للاستخدام لا للمستحق:** هذا الرقم هو «المتاح
    للاستخدام» في السنة الجديدة. بدل نهاية الخدمة يُدفع عن الاستحقاق
    الكامل المتراكم (``accumulated_annual_leave``) لأن السقف سياسة
    استخدام لا إسقاط لحق مكتسب. لا تُوحّد الرقمين في هذا الاتجاه:
    التوحيد على المسقوف يقتطع من فلوس الموظف، والتوحيد على الكامل في
    هذه الدالة يعيد مشكلة تكديس الإجازات. الفرق مقصود ويُعرض صريحًا.
    """
    policy_cap = getattr(policy, "carryover_max_days", None)
    cap = None if policy_cap in (None, "") else Decimal(str(policy_cap))
    if cap is not None and cap <= 0:
        return Decimal("0.00")
    start_year = getattr(policy, "carryover_start_year", None)
    if not start_year:
        # بلا سنة بداية لا ترحيل: لا لفّ من سنة التعيين، وإلا استفاقت شركة
        # قائمة على أرصدة متراكمة من سنوات بلا سند.
        return Decimal("0.00")
    hire = employee.hire_date
    if isinstance(hire, str):
        hire = date.fromisoformat(hire)
    first_year = max(int(start_year), hire.year if hire else int(start_year))
    if first_year >= year:
        return Decimal("0.00")
    span_start, span_end = date(first_year, 1, 1), date(year - 1, 12, 31)
    # **تغيير سلوك مقصود، مش إعادة هيكلة:** قبل كده كان في فلاج واحد لعمل
    # الجُمَع للمدى كله، فموظف عمله بيختلف بين السنين كان بيتحسب بفلاج واحد.
    # دلوقتي كل سنة بتتقيّم بنافذتها (الـ365 يوم اللي قبل بدايتها) — عشان
    # كده الترحيل بيتحرك لوضع الموظف في كل سنة. العُطل استعلام واحد للمدى،
    # وقائمة الجُمَع استعلام واحد، فمافيش استعلام لكل سنة.
    holidays = holidays_between(employee, span_start, span_end)
    friday_dates = _friday_worked_dates(employee, span_start, span_end)
    annual_requests = list(
        LeaveRequest.objects.filter(
            employee=employee,
            kind="annual",
            status=LeaveRequest.Status.APPROVED,
            start_date__lte=span_end,
            end_date__gte=span_start,
        )
    )
    carried = Decimal("0")
    for current_year in range(first_year, year):
        start = date(current_year, 1, 1)
        end = date(current_year, 12, 31)
        # M-053: استحقاق السنة المُرحَّلة يتصاعد كذلك (٢١ ← ٣٠)، وإلا صار
        # الترحيل يُقارن استحقاقًا قديمًا بمعتمد على استحقاق أعلى.
        entitlement = _leave_entitlement_for_period(
            employee, annual_entitlement_days(employee, policy, start, end), start, end
        )
        used = _approved_leave_days(
            employee,
            "annual",
            start,
            end,
            holidays=holidays,
            friday_works=friday_works_on(friday_dates, start),
            requests=annual_requests,
        )
        carried = max(Decimal("0"), entitlement + carried - Decimal(str(used)))
        if cap is not None:
            carried = min(carried, cap)
    return carried.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def leave_balance(employee, year=None, as_of_date=None):
    """رصيد إجازات الموظف في سنة حتى تاريخ التقرير: الاستحقاق − المعتمد.

    المعتمد يوزَّع على أيام العمل داخل السنة وحتى ``as_of_date`` فقط؛
    الافتراضي اليوم للسنة الجارية ونهاية السنة لغيرها. الطلبات قيد
    المراجعة والمرفوضة والملغاة لا تُخصم.

    للسنوية: المتاح = استحقاق السنة + المُرحَّل من السنين السابقة (M-057)،
    و``remaining`` يقيس على المتاح لا على استحقاق السنة وحدها.
    """
    year = year or clock_today().year
    period_start = date(year, 1, 1)
    period_end = date(year, 12, 31)
    # الافتراضي: رصيد السنة كاملة — الطلب المعتمد لشهر قادم محجوز من الرصيد
    # فورًا، وإلا ظهر رصيد وهمي وأمكن اعتماد إجازة أكبر من الاستحقاق.
    # ``as_of_date`` يُمرَّر صراحةً فقط عندما يُطلب رصيد حتى تاريخ معين.
    if isinstance(as_of_date, str):
        as_of_date = date.fromisoformat(as_of_date)
    if as_of_date is not None:
        period_end = min(period_end, as_of_date)
    # الإصدار الساري خلال السنة المحسوبة، لا إصدار اليوم: سنة ٢٠٢٦
    # تُقرأ بسياسة ٢٠٢٦ ولو تغيرت في ٢٠٢٧.
    policy = leave_policy_for(employee.company, on_date=period_end)
    result = {}
    # M-053: الاستحقاق السنوي يتصاعد مع الخدمة (٢١ ← ٣٠ بعد عشر سنوات أو
    # بلوغ الخمسين)، فلا يُقرأ من السياسة مباشرة. المرضية والعارضة ثابتتان.
    annual_days = annual_entitlement_days(employee, policy, date(year, 1, 1), date(year, 12, 31))
    for kind, entitlement in (
        ("annual", annual_days),
        ("sick", policy.sick_days),
        ("emergency", policy.emergency_days),
    ):
        used_days = _approved_leave_days(employee, kind, period_start, period_end)
        carried_in = annual_leave_carryover(employee, year, policy) if kind == "annual" else Decimal("0")
        # تطبيع لرقمين عشريين دائمًا: قيمة الاستحقاق تأتي int (21) عند
        # إنشاء السياسة في الذاكرة أول مرة، وDecimal (21.00) بعد قراءتها
        # من قاعدة البيانات — والواجهة يجب أن تعيد الشكل نفسه دائمًا.
        entitlement = Decimal(str(entitlement)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        entitlement = _leave_entitlement_for_period(employee, entitlement, date(year, 1, 1), date(year, 12, 31))
        used_days = Decimal(str(used_days)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        available = entitlement + carried_in
        result[kind] = {
            "entitlement": str(entitlement),
            "carried_in": str(carried_in),
            "available": str(available),
            "used": str(used_days),
            # قد يكون سالبًا: الموظف استهلك أكثر من استحقاقه، والتقرير
            # يجب أن يُظهر العجز لا أن يخفيه بصفر.
            "remaining": str(available - used_days),
        }
    return {"employee": employee.pk, "year": year, "balances": result}


def sick_leave_pay_split(employee, period_start, period_end, policy=None):
    """تقسيم أيام الإجازة المرضية في فترة على شرائح الأجر (HR-19أ).

    قانون العمل المصري: ٧٥٪ من الأجر لأول ٩٠ يومًا مرضية في السنة، و٨٥٪
    للـ٩٠ التالية، وبعدها بلا أجر. الشرائح تُحسب على أيام السنة الميلادية
    التراكمية (المعتمدة قبل الفترة + أيام الفترة)، فالفترة العابرة للشريحة
    تُقسَّم بينها بدل أن تأخذ نسبة واحدة.

    يرجع عدد أيام كل شريحة والنسب؛ صفر في أيام الشريحة = الشريحة غير مفعّلة.
    """
    policy = policy or leave_policy_for(employee.company, on_date=period_start)
    first_days = Decimal(str(getattr(policy, "sick_paid_days_first", 90) or 0))
    second_days = Decimal(str(getattr(policy, "sick_paid_days_second", 90) or 0))
    first_rate = Decimal(str(getattr(policy, "sick_first_rate", 75) or 0)) / Decimal("100")
    second_rate = Decimal(str(getattr(policy, "sick_second_rate", 85) or 0)) / Decimal("100")
    year_start = date(period_start.year, 1, 1)
    used_before = Decimal("0")
    if period_start > year_start:
        used_before = Decimal(str(_approved_leave_days(employee, "sick", year_start, period_start - timedelta(days=1))))
    days = Decimal(str(_approved_leave_days(employee, "sick", period_start, period_end)))
    remaining = days
    first_take = Decimal("0")
    second_take = Decimal("0")
    if first_days > 0:
        first_take = min(remaining, max(Decimal("0"), first_days - used_before))
        remaining -= first_take
    if second_days > 0 and remaining > 0:
        used_in_second = max(Decimal("0"), used_before - first_days)
        second_take = min(remaining, max(Decimal("0"), second_days - used_in_second))
        remaining -= second_take
    return {
        "days": days,
        "days_first": first_take,
        "days_second": second_take,
        "days_unpaid": remaining,
        "first_rate": first_rate,
        "second_rate": second_rate,
    }


def _leave_entitlement_for_period(employee, entitlement, period_start, period_end):
    """استحقاق الإجازة عن فترة، متناسبًا مع أيام الخدمة داخلها.

    الموظف المعيّن في ١ ديسمبر كان يأخذ استحقاق السنة كاملة (٢١ يومًا)
    في اليوم الأول، ويعتمده الحارس بنفس الرصيد فيأخذ إجازة سنة كاملة
    قبل أن يكمل شهر خدمة. الاستحقاق يُبنى بالخدمة: من تاريخ التعيين
    (أو أول الفترة) إلى نهاية الفترة أو نهاية الخدمة، بنسبة أيامه من
    أيام الفترة. من خدم الفترة كاملة يأخذ استحقاقه كاملًا كما هو.
    """
    entitlement = Decimal(str(entitlement))
    hire = employee.hire_date
    if isinstance(hire, str):
        hire = date.fromisoformat(hire)
    exits = [day for day in (employee.pension_date, employee.termination_date) if day is not None]
    service_end = min(exits) if exits else None
    start = max(period_start, hire) if hire else period_start
    end = period_end if service_end is None else min(period_end, service_end)
    total_days = (period_end - period_start).days + 1
    served_days = (end - start).days + 1
    if served_days <= 0:
        return Decimal("0.00")
    if served_days >= total_days:
        return entitlement.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return (entitlement * Decimal(served_days) / Decimal(total_days)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _service_anniversary(start, years):
    """تاريخ مرور ``years`` سنة خدمة من ``start`` (٢٩ فبراير ← ٢٨)."""
    try:
        return start.replace(year=start.year + years)
    except ValueError:
        return start.replace(year=start.year + years, day=28)


def annual_entitlement_days(employee, policy, period_start, period_end):
    """الاستحقاق السنوي للإجازة عن فترة — يتصاعد مع الخدمة والسن (M-053).

    قانون العمل ١٢/٢٠٠٣ م٤٧: ٢١ يومًا، وتصبح ٣٠ بعد إتمام ١٠ سنوات خدمة
    أو بلوغ سن الخمسين. الرقم كان ثابتًا في سياسة الشركة، فموظف بخمسة عشر
    عامًا يأخذ استحقاق أول سنة. العتبة والأيام والسن في السياسة (١٠/٣٠/٥٠
    افتراضيًا، وعتبة صفر = بلا تصاعد).

    سنة إتمام العتبة تُقسَّم بالأيام: ما قبل تاريخ الإتمام بالاستحقاق
    الأدنى وما بعده بالأعلى، فلا يقفز الاستحقاق في أول يوم من السنة ولا
    يُحتسب الأعلى عن سنة كاملة لم تكتمل.
    """
    base = Decimal(str(policy.annual_days))
    threshold = int(policy.long_service_years or 0)
    higher = Decimal(str(policy.long_service_annual_days or 0))
    if threshold <= 0 or higher <= base:
        return base
    if period_end < period_start:
        return base
    hire = employee.hire_date
    if isinstance(hire, str):
        hire = date.fromisoformat(hire)
    anniversary = _service_anniversary(hire, threshold) if hire else None
    age_threshold = int(getattr(policy, "long_service_age", 0) or 0)
    birth = getattr(employee, "birth_date", None)
    if isinstance(birth, str):
        birth = date.fromisoformat(birth)
    aged = bool(age_threshold and birth is not None and period_end >= _service_anniversary(birth, age_threshold))
    if anniversary is None or period_end < anniversary:
        return higher if aged else base
    if period_start >= anniversary or aged:
        return higher
    total_days = (period_end - period_start).days + 1
    before_days = (anniversary - period_start).days
    after_days = total_days - before_days
    return (base * Decimal(before_days) + higher * Decimal(after_days)) / Decimal(total_days)


def available_annual_leave_after_cap(employee, as_of=None):
    """الرصيد السنوي المتراكم بعد سقف الترحيل — للاستخدام في التسوية فقط.

    سقف الترحيل يُطبَّق على **المُرحَّل** من السنوات السابقة، لا على استحقاق
    السنة الجارية: الموظف الذي له عشر سنوات و٢٠٠ يوم بسقف ٣٠ لا يخسر ١٧٠
    يومًا، بل يخسر الفايض عن (استحقاق سنته + ٣٠). الحساب القديم كان يقارن
    بالمتبقي في **سنة واحدة** فيقصّ الرصيد المتراكم إلى رصيد سنة.
    """
    as_of = as_of or clock_today()
    if isinstance(as_of, str):
        as_of = date.fromisoformat(as_of)
    accumulated = Decimal(str(accumulated_annual_leave(employee, end_date=as_of) or 0))
    policy = leave_policy_for(employee.company, on_date=as_of)
    cap = Decimal(str(getattr(policy, "carryover_max_days", 0) or 0))
    this_year = leave_balance(employee, as_of.year, as_of_date=as_of)["balances"]["annual"]
    entitlement = Decimal(str(this_year["entitlement"]))
    return min(accumulated, max(entitlement + cap, Decimal("0")))


def accumulated_annual_leave(employee, end_date=None) -> Decimal:
    """رصيد الإجازة السنوية المتراكم عبر سنوات الخدمة (BUG-013):
    استحقاق كل سنة خدمة كاملة/جزئية تناسبيًا − المعتمد بأيام العمل
    منذ التعيين وحتى تاريخ نهاية الخدمة/التقرير فقط.
    رصيد السنة الواحدة (leave_balance) لا يكفي لبدل نهاية الخدمة."""
    end_date = end_date or clock_today()
    if isinstance(end_date, str):
        end_date = date.fromisoformat(end_date)
    versions = leave_policy_versions(employee.company)
    if not versions:
        versions = [leave_policy_for(employee.company)]
    hire = employee.hire_date
    if isinstance(hire, str):
        hire = date.fromisoformat(hire)
    if end_date < hire:
        return Decimal("0.00")
    # نفس قاعدة سنوات الخدمة: تاريخ النهاية آخر يوم خدمة شاملًا، فلا يضيع
    # يوم إتمام السنة من الاستحقاق المتراكم. سنة الخدمة تُقيَّم على حِدة
    # (M-053): سنة وقع فيها إتمام عشر سنوات تُقسَّم بالأيام بين الاستحقاقين،
    # فلا يُحتسب الاستحقاق الأعلى عن سنوات قبل استحقاقه.
    entitled = Decimal("0")
    one_day = timedelta(days=1)
    cursor = hire
    year_index = 0
    while cursor <= end_date:
        year_index += 1
        span_start = _service_anniversary(hire, year_index - 1)
        span_end = _service_anniversary(hire, year_index) - one_day
        segment_end = min(end_date, span_end)
        if segment_end < cursor:
            break
        span_days = (span_end - span_start).days + 1
        # كل إصدار سياسة يسري من تاريخه: مقطع الخدمة يتقسم عند تواريخ
        # الإصدارات، فالاستحقاق المتراكم عن سنة ماضية يُقيَّم بقواعدها
        # وحدها ولا يقفز لما ترفع الشركة الاستحقاق لاحقًا.
        entitled_segment = Decimal("0")
        sub_cursor = cursor
        while sub_cursor <= segment_end:
            version = policy_version_at(versions, sub_cursor)
            later = [item.effective_from for item in versions if item.effective_from > sub_cursor]
            sub_end = min(segment_end, min(later) - one_day) if later else segment_end
            rate = annual_entitlement_days(employee, version, sub_cursor, sub_end)
            sub_days = Decimal((sub_end - sub_cursor).days + 1)
            entitled_segment += rate * sub_days
            sub_cursor = sub_end + one_day
        entitled += entitled_segment / Decimal(span_days)
        cursor = segment_end + one_day
    used = _approved_leave_days(employee, "annual", hire, end_date)
    return max(Decimal("0"), entitled - used).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def employee_service_spans(employee, as_of=None):
    """فترات الخدمة كما تُحسب الأقدمية: (بداية، نهاية) لكل فترة مدمجة.

    الفجوة تكسر الأقدمية افتراضيًا؛ `continuous_with_previous` يدمج الفترة
    بالسابقة (اتفاق أو حكم). الفترة المفتوحة تنتهي عند ``as_of``.
    موظف بلا فترات مسجلة (بيانات قبل الهجرة) = فترة واحدة من تاريخ التعيين
    إلى نهاية الخدمة — فلا يتغير أي رقم قائم.
    """
    as_of = as_of or clock_today()
    if isinstance(as_of, str):
        as_of = date.fromisoformat(as_of)
    periods = list(employee.service_periods.order_by("start_date"))
    if not periods:
        hire = employee.hire_date
        if isinstance(hire, str):
            hire = date.fromisoformat(hire)
        exits = [day for day in (employee.termination_date, employee.pension_date) if day]
        return [(hire, min(exits) if exits else None)]
    spans = []
    for period in periods:
        end = period.end_date or as_of
        if spans and period.continuous_with_previous:
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
        else:
            spans.append((period.start_date, end))
    return spans


def _service_years_since(employee, start_floor, end_date):
    """سنوات الخدمة داخل الفترات المسجَّلة بعد ``start_floor``.

    الفجوة بين فترتين ليست خدمة: جمع `_service_years(hire, end)` يمرّ عليها
    ويحتسبها سنوات خدمة في مكافأة نهاية الخدمة (فترتان بفجوة ١٨ شهرًا كانت
    تعطي ٤٢٬٠٠٠ بدل ٣٦٬٠٤٩٫٣٢).
    """
    total = Decimal("0")
    for start, end in employee_service_spans(employee, end_date):
        span_start = max(start, start_floor) if start_floor is not None else start
        span_end = end or end_date
        if span_end < span_start:
            continue
        total += _service_years(span_start, span_end)
    return total


def service_years_total(employee, as_of=None):
    """سنوات الخدمة = مجموع الفترات غير المتصلة (بالكسور التناسبية)."""
    as_of = as_of or clock_today()
    if isinstance(as_of, str):
        as_of = date.fromisoformat(as_of)
    return _service_years_since(employee, None, as_of)


def _service_years(start, end_date) -> Decimal:
    """سنوات خدمة تقويمية + كسر تناسبي (5 سنوات تمامًا = 5.0 لا 4.999).

    ``end_date`` آخر يوم خدمة **شاملًا** (كما يُسجَّل تاريخ إنهاء الخدمة)،
    فيُحسب حتى اليوم التالي له: طرح التاريخين كما هما كان يُسقط يوم
    النهاية، فيقف الموظف عند 1.9966 سنة يوم إتمام السنتين (استقالة بلا
    مكافأة، وإنهاء بمكافأة ناقصة) ويقفز في اليوم التالي.
    """
    if end_date < start:
        return Decimal("0")
    # الحد الأعلى غير الشامل: أول يوم لم يعمل فيه.
    end_exclusive = end_date + timedelta(days=1)
    full_years = end_exclusive.year - start.year - ((end_exclusive.month, end_exclusive.day) < (start.month, start.day))

    def _anniversary(years):
        try:
            return start.replace(year=start.year + years)
        except ValueError:  # 29 فبراير في سنة غير كبيسة
            return start.replace(year=start.year + years, day=28)

    anniversary = _anniversary(full_years)
    # مقام الكسر = طول سنة الخدمة نفسها (365 أو 366) لا 365.25: بيومية
    # 365.25 كانت السنة الكاملة غير الكبيسة تساوي 0.9993 سنة، فينقص
    # الاستحقاق عند حدود الشهر الأخير (5 سنوات إلا 0.0037).
    span_days = (_anniversary(full_years + 1) - anniversary).days
    remainder_days = (end_exclusive - anniversary).days
    return Decimal(full_years) + Decimal(remainder_days) / Decimal(span_days)


def _half_then_full_months(years) -> Decimal:
    """نصف شهر عن كل سنة من أول 5، ثم شهر كامل — والكسر تناسبي."""
    return min(years, Decimal("5")) * Decimal("0.5") + max(years - Decimal("5"), Decimal("0"))


def company_retirement_age(company) -> int:
    """سن التقاعد المعتمد في قواعد الشركة السارية (60 أو 61).

    السن قرار لكل شركة في مجموعة قواعدها؛ الرجوع لرقم ثابت كان يتجاهل
    ما يضبطه العميل ويحسب المكافأة على سن غير سنه. بلا قواعد مسجّلة
    يبقى الافتراضي 60 (نفس افتراضي PayrollRuleSet).
    """
    from .models import PayrollRuleSet

    rule_set = (
        PayrollRuleSet.objects.filter(company_id=getattr(company, "pk", company), is_active=True)
        .order_by("-effective_from", "-id")
        .first()
    )
    return int(rule_set.retirement_age) if rule_set is not None else 60


def continuous_allowances_for_date(employee, on_date, *, include_percent=True):
    """البدلات المستمرة السارية على الموظف في تاريخ ما.

    البدل المستمر = عنصر استحقاق مسند للموظف وساري في التاريخ، بطريقة
    «مبلغ ثابت» أو «نسبة من الأساسي». «الأجر» في قانون العمل ١٢/٢٠٠٣
    (وفي نظام العمل السعودي) يشمل البدلات المستمرة، لا الأساسي وحده،
    والبدل النسبي مستمر كالثابت (M-054): بدل سكن ٢٥% من الأساسي لا
    يزول بتغيّر الأساسي.

    بدل أساسه «الأساسي + البدلات» أو «الإجمالي» لا يُحسب هنا: قيمته
    تعتمد على بقية سطور المرتب في الدورة، وليست مبلغًا مستمرًا معروفًا
    في تاريخ. بنود الأيام والساعات والمعادلات متغيّرة بطبيعتها.
    """
    total = Decimal("0")
    methods = [PayrollComponent.Method.FIXED]
    if include_percent:
        methods.append(PayrollComponent.Method.PERCENT_BASIC)
    assignments = (
        EmployeeComponent.objects.filter(
            employee=employee,
            is_active=True,
            component__is_active=True,
            component__kind=PayrollComponent.Kind.EARNING,
            effective_from__lte=on_date,
        )
        .filter(
            Q(component__method__in=methods)
            # HR-12ج: البند اليدوي المعلَّم «بدل مستمر» يدخل الأجر بقيمته
            # المسندة؛ غير المعلَّم يبقى متغيّرًا خارج أجر نهاية الخدمة.
            | Q(component__method=PayrollComponent.Method.MANUAL, component__is_recurring=True)
        )
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=on_date))
        .select_related("component")
        .order_by("component__code", "component_id", "id")
    )
    basic = salary_for_date(employee, on_date)
    for assignment in assignments:
        component = assignment.component
        value = assignment.value if assignment.value is not None else component.default_value
        value = Decimal(str(value or "0"))
        if component.method == PayrollComponent.Method.PERCENT_BASIC:
            base = getattr(component, "base", None) or "basic"
            if base == "insurance_wage":
                base_amount = Decimal(str(employee.insurance_wage or 0)) if employee.is_insured else Decimal("0")
            elif base == "basic":
                base_amount = basic
            else:
                continue
            total += base_amount * value / Decimal("100")
            continue
        total += value
    return money(total)


def fixed_allowances_for_date(employee, on_date):
    """البدلات الثابتة (مبلغ ثابت) وحدها — للتقارير التي تفصل النوعين."""
    return continuous_allowances_for_date(employee, on_date, include_percent=False)


def component_in_eos_base(component):
    """هل يدخل بند الاستحقاق في وعاء أجر نهاية الخدمة؟

    قرار ٢٠ ديسمبر ٢٠٢٦: البدل المنتظم جزء من الأجر الأخير، لكن بدل
    FORMULA يعتمد على سياق الشهر (أيام/حضور/إجمالي سابق) فلا يُقيَّم خارج
    دورة مرتبات — تقييمه بـ٣٠ يومًا يخترع رقمًا غير موجود في أي كشف.
    العلامة الصريحة `is_recurring` («بدل مستمر — يدخل أجر نهاية الخدمة»)
    هي المفتاح: الثابت والنسبي داخلان افتراضيًا، وFORMULA واليدوي بقرار
    المستخدم على البند.
    """
    if component is None or component.kind != PayrollComponent.Kind.EARNING:
        return False
    # العلاوة غير المضمومة معزولة عن وعاء نهاية الخدمة (قرار أحمد ٢٨/١٢/٢٠٢٦):
    # العلامة تسبق قاعدة «الثابت والنسبي داخلان افتراضيًا»، وإلا دخل البند
    # المستقل الوعاء بمجرد أن طريقته ثابتة أو نسبة.
    if component.excludes_from_eos_base:
        return False
    if component.is_recurring:
        return True
    return component.method in (PayrollComponent.Method.FIXED, PayrollComponent.Method.PERCENT_BASIC)


def eos_provision_target(company, as_of=None):
    """مخصص نهاية الخدمة المستحق حتى تاريخ: مكافأة كل موظف عامل بلا سبب إنهاء.

    تقدير الالتزام لا صرف: `end_of_service_amount` بلا سبب = استحقاق
    تقديري (السعودية المكافأة الكاملة، ومصر ما بعد سن التقاعد فقط).
    """
    as_of = as_of or clock_today()
    total = Decimal("0")
    rows = []
    employees = (
        Employee.objects.filter(company=company, hire_date__lte=as_of)
        .filter(Q(termination_date__isnull=True) | Q(termination_date__gte=as_of))
        .order_by("code")
    )
    for employee in employees:
        try:
            calc = end_of_service_amount(employee, end_date=as_of)
        except ValueError:
            continue
        amount = money(calc.get("amount") or 0)
        if amount == 0:
            continue
        total += amount
        rows.append(
            {
                "employee_id": employee.pk,
                "employee_code": employee.code,
                "employee_name": employee.full_name_ar,
                "amount": str(amount),
            }
        )
    return money(total), rows


def posted_eos_provision(company, account=None):
    """رصيد مخصص نهاية الخدمة المرحَّل (دائن − مدين).

    يشمل قيود بناء المخصص واستهلاكه في تسويات نهاية الخدمة (سطور موسومة
    ``[EOS-PROVISION-EMP-``) — بلا الاستهلاك كان ترحيل المخصص التالي يرى
    الرصيد قبل التسوية فيعكس الفرق ثانية فوق ما استهلكته التسوية.
    عكس التسوية يعيد السطر نفسه معكوسًا بنفس الوسم فيعود الرصيد كما كان.
    """
    from accounting.services import effective_journal_lines, linked_account

    account = account or linked_account(company, "eos_provision_account")
    agg = (
        effective_journal_lines(company)
        .filter(
            Q(entry__source_type="hr_eos_provision")
            | Q(
                entry__source_type="eos_settlement",
                description__contains="[EOS-PROVISION-EMP-",
            ),
            account=account,
        )
        .aggregate(debit=Sum("debit"), credit=Sum("credit"))
    )
    return money((agg["credit"] or Decimal("0")) - (agg["debit"] or Decimal("0")))


def _eos_provision_consumption(company, eos_amount):
    """(حساب المخصص، المستهلَك) لمكافأة تسوية: بقدر الرصيد المرحَّل فقط.

    المخصص مجمّع على مستوى الشركة لا لكل موظف، فالاستهلاك بسقف الرصيد
    القائم، والزيادة عن المخصص وحدها مصروف في قيد التسوية. شركة لم
    ترحّل مخصصًا قط (ولا ربط عندها) تسوّي كما كانت: المكافأة كلها
    مصروف. أما مخصص مرحَّل ثم انكسر ربطه فالتسوية تُرفض برسالة الربط —
    تمريرها بمصروف كامل كان يضاعف المصروف ويترك الالتزام معلقًا.
    قفل صف الحساب يمنع تسويتين متزامنتين من استهلاك الرصيد نفسه مرتين.
    """
    from accounting.services import effective_journal_lines, linked_account

    eos_amount = money(eos_amount)
    if eos_amount <= 0:
        return None, Decimal("0")
    try:
        account = linked_account(company, "eos_provision_account")
    except ValueError:
        if effective_journal_lines(company).filter(entry__source_type="hr_eos_provision").exists():
            raise
        return None, Decimal("0")
    ChartOfAccount.objects.select_for_update().filter(pk=account.pk).first()
    balance = posted_eos_provision(company, account=account)
    return account, money(min(max(balance, Decimal("0")), eos_amount))


@transaction.atomic
def post_eos_provision(company, as_of=None, actor=None):
    """ترحيل فرق مخصص نهاية الخدمة — زر اختياري، بلا ترحيل تلقائي.

    الفرق = الهدف (مكافأة كل موظف عامل حتى التاريخ) − المرحَّل، فلا يتضاعف
    المخصص ولا يبقى قديمًا. الحسابان مربوطان من إعدادات المحاسبة، وغياب أي
    ربط يوقف العملية برسالة تسمّي الربط الناقص (نمط فروق العملة المحققة) —
    مفيش كود حساب محفور ولا إنشاء تلقائي في شجرة الحسابات.
    """
    from accounting.services import linked_account, post_journal

    as_of = as_of or clock_today()
    provision_account = linked_account(company, "eos_provision_account")
    expense_account = linked_account(company, "eos_provision_expense_account")
    # نفس قفل حساب المخصص في التسوية: ترحيل المخصص وتسوية متزامنان
    # لا يقرآن الرصيد نفسه فيستهلكانه/يعكسانه مرتين.
    ChartOfAccount.objects.select_for_update().filter(pk=provision_account.pk).first()
    target, rows = eos_provision_target(company, as_of)
    current = posted_eos_provision(company, account=provision_account)
    delta = money(target - current)
    entry = None
    if delta != 0:
        label = f"مخصص نهاية الخدمة حتى {as_of}"
        if delta > 0:
            lines = [
                {"account": expense_account, "debit": delta, "credit": Decimal("0"), "description": label},
                {"account": provision_account, "debit": Decimal("0"), "credit": delta, "description": label},
            ]
        else:
            amount = money(-delta)
            lines = [
                {"account": provision_account, "debit": amount, "credit": Decimal("0"), "description": label},
                {"account": expense_account, "debit": Decimal("0"), "credit": amount, "description": label},
            ]
        entry = post_journal(
            company=company,
            entry_date=as_of,
            description=label,
            lines=lines,
            source_type="hr_eos_provision",
        )
        log_action(
            user=actor,
            company=company,
            action="post",
            resource_type="eos_provision",
            object_id=entry.pk,
            branch=None,
            label=label,
            details={"as_of": str(as_of), "target": str(target), "delta": str(delta)},
        )
    return {
        "as_of": str(as_of),
        "target": str(target),
        "posted": str(current),
        "delta": str(delta),
        "entry_id": entry.pk if entry else None,
        "employees": rows,
    }


def last_posted_payroll_wage(employee, on_date):
    """أجر آخر مرتب **مرحّل** للموظف: الأساسي المحتسب + بنود الاستحقاق المعلَّمة.

    قرار ٢٠ ديسمبر ٢٠٢٦: وعاء نهاية الخدمة يُقرأ من آخر مرتب فعلي مرحّل لا
    يُحسب من الصفر — رقم موجود في كشف مرتب حقيقي، والبدل الداخل في الوعاء
    معلَّم على بنده. يرجع None لو مفيش دورة مرحّلة حتى التاريخ (فيسقط
    الحساب على الأجر التعاقدي الحالي).
    """
    result = (
        PayrollResult.objects.filter(
            employee=employee,
            cycle__company_id=employee.company_id,
            cycle__status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
            cycle__period_end__lte=on_date,
        )
        .select_related("cycle")
        .order_by("-cycle__period_end", "-id")
        .first()
    )
    if result is None:
        return None
    total = Decimal(str(result.basic_salary_snapshot or 0))
    for line in result.lines.select_related("component"):
        if line.display_only or line.kind_snapshot != PayrollComponent.Kind.EARNING:
            continue
        # سطور نظامية ليست أجرًا: BASIC محسوب في اللقطة، والتسويات رد/خصم ضريبة.
        if line.code_snapshot in ("BASIC", "TAX-SETTLE", "TAX-SETTLE-CARRY"):
            continue
        if not component_in_eos_base(line.component):
            continue
        total += Decimal(str(line.amount or 0))
    return money(total)


def last_wage_for_eos(employee, on_date):
    """الأجر الأخير لمكافأة نهاية الخدمة وبدل الإجازة: الأساسي + البدلات المستمرة.

    الأساسي وحده ليس أجرًا: البدلات المستمرة جزء منه قانونًا، فتجاهلها
    كان يخفض المكافأة والبدل كلما زاد نصيب البدل من الأجر. والبدل النسبي
    (نسبة من الأساسي) مستمر كذلك، فكان استبعاده يخفض الأجر الأخير بنصيبه
    كله (M-054).
    """
    posted = last_posted_payroll_wage(employee, on_date)
    if posted is not None:
        return posted
    return money(salary_for_date(employee, on_date) + continuous_allowances_for_date(employee, on_date))


def end_of_service_amount(employee, end_date=None, salary=None, reason=None, article_85_basis=None) -> dict:
    """مكافأة نهاية الخدمة حسب دولة الشركة وسبب الانتهاء، على آخر راتب.

    السعودية (نظام العمل م84/85): نصف شهر عن كل سنة من أول 5 ثم شهر
    كامل، والكسر تناسبي ولو أقل من سنة. الاستقالة: لا شيء قبل سنتين،
    ثلث المكافأة من سنتين حتى 5، ثلثاها فوق 5 ودون 10، وكاملة من
    10. غير الاستقالة (إنهاء/معاش/انتهاء عقد): كاملة.

    مصر (قانون العمل 14/2025): لا مكافأة عامة لكل انتهاء. الاستقالة
    وانتهاء العقد: لا مكافأة قانونية. المعاش: م172 — نصف/شهر كامل
    عن مدة العمل بعد سن التقاعد المعتمد في قواعد الشركة فقط (تحتاج
    تاريخ ميلاد). إنهاء صاحب
    العمل لعقد محدد المدة زادت مدته على 5 سنوات: م154 — شهر عن كل
    سنة. تعويض الإنهاء غير المشروع (م165) ومهلة الإخطار ليسا
    مكافأة ولا يدخلان هنا. بلا سبب (تقدير/استحقاق سنوي): السعودية
    بالمكافأة الكاملة، ومصر باستحقاق ما بعد سن التقاعد فقط.

    سجل فقط — لا ترحّل قيدًا ولا تصرف تلقائيًا.
    """
    end_date = end_date or clock_today()
    if isinstance(end_date, str):
        end_date = date.fromisoformat(end_date)
    hire = employee.hire_date
    if isinstance(hire, str):
        hire = date.fromisoformat(hire)
    if end_date < hire:
        raise ValueError("تاريخ نهاية الخدمة يسبق تاريخ التعيين.")
    if end_date <= hire:
        # يوم التعيين نفسه ليس خدمة بعد. عدّ تاريخ النهاية شاملًا يحتسب
        # يومًا واحدًا (١/٣٦٥ سنة) فيظهر «مكافأة» ٢٧٫٤٠ على سجل أُعيد
        # تعيينه اليوم بينما السنوات والأشهر المعروضة ٠٫٠٠ — رقم غريب على
        # الشاشة بلا معنى. الصفر الصريح هو الصحيح: لا خدمة مكتملة بعد.
        return {
            "employee": employee.pk,
            "hire_date": str(hire),
            "end_date": str(end_date),
            "country": employee.company.country,
            "reason": reason or "",
            "rule": "لا خدمة مكتملة بعد — تاريخ الحساب هو يوم التعيين نفسه",
            "years_of_service": "0.00",
            "months_due": "0.00",
            "basic_salary": str(Decimal(str(salary if salary is not None else last_wage_for_eos(employee, end_date)))),
            "amount": "0.00",
        }
    # سنوات المكافأة = مجموع فترات الخدمة المسجَّلة لا من التعيين إلى اليوم:
    # الفجوة بين فترتين لا تُدفع عنها مكافأة.
    years = service_years_total(employee, as_of=end_date)
    country = employee.company.country
    if country == "SA":
        months = _half_then_full_months(years)
        rule = "السعودية م84: نصف شهر لأول 5 سنوات ثم شهر كامل، والكسر تناسبي"
        if reason == "dismissal_art80":
            # م80: فصل مشروع لسبب تأديبي موثق — لا مكافأة. كان يُعامل
            # «إنهاء خدمة» فيأخذ المكافأة كاملة (90,000 بعد 10 سنوات).
            months = Decimal("0")
            rule = "السعودية م80: فصل مشروع لسبب تأديبي موثق — لا مكافأة نهاية خدمة"
        elif reason == "resignation" and article_85_basis:
            # م85: استقالة بسبب موثق (إخلال صاحب العمل، زواج، وضع، خدمة
            # عسكرية، حكم قضائي) تُبقي المكافأة كاملة بلا تنقيص.
            if article_85_basis not in {"employer_breach", "marriage", "childbirth", "military", "court"}:
                raise ValueError("أساس المادة 85 غير معروف.")
            rule = "السعودية م85: استقالة بسبب موثق — المكافأة كاملة بلا تنقيص"
        elif reason == "resignation":
            if years < 2:
                share = Decimal("0")
            elif years <= 5:
                share = Decimal(1) / Decimal(3)
            elif years < 10:
                share = Decimal(2) / Decimal(3)
            else:
                share = Decimal("1")
            months *= share
            rule = "السعودية م84+م85 (استقالة): لا شيء قبل سنتين، ثلث حتى 5، ثلثان فوق 5 ودون 10، كاملة من 10"
    elif reason in ("resignation", "contract_end"):
        months = Decimal("0")
        rule = "مصر قانون 14/2025: لا مكافأة قانونية عند الاستقالة أو انتهاء مدة العقد"
    elif reason == "termination" and employee.contract_type == "fixed" and years > 5:
        months = years
        rule = "مصر قانون 14/2025 م154: إنهاء صاحب العمل عقدًا محدد المدة زاد على 5 سنوات — شهر عن كل سنة"
    elif reason == "termination":
        months = Decimal("0")
        rule = "مصر قانون 14/2025: لا مكافأة عامة؛ تعويض الإنهاء غير المشروع (م165) ومهلة الإخطار خارج المكافأة"
    else:  # retirement أو تقدير بلا سبب: استحقاق ما بعد سن التقاعد (م172)
        birth = employee.birth_date
        if isinstance(birth, str):
            birth = date.fromisoformat(birth)
        retirement_age = company_retirement_age(employee.company)
        if birth is None:
            months = Decimal("0")
            rule = (
                "مصر قانون 14/2025 م172: المكافأة عن مدة ما بعد سن التقاعد فقط "
                f"({retirement_age} سنة حسب قواعد الشركة) — تاريخ الميلاد غير مسجل"
            )
        else:
            try:
                retired_on = birth.replace(year=birth.year + retirement_age)
            except ValueError:
                retired_on = birth.replace(year=birth.year + retirement_age, day=28)
            # مدة ما بعد التقاعد تبدأ من اليوم التالي لتاريخ بلوغ السن:
            # يوم البلوغ نفسه آخر يوم خدمة قبل التقاعد، فلا يُحسب يومًا
            # كاملًا في المدة التي تُدفع عنها المكافأة.
            post_retirement_years = _service_years_since(employee, retired_on + timedelta(days=1), end_date)
            months = _half_then_full_months(post_retirement_years)
            rule = (
                f"مصر قانون 14/2025 م172: نصف شهر لأول 5 سنوات بعد سن التقاعد "
                f"({retirement_age} سنة حسب قواعد الشركة) ثم شهر كامل"
            )
    # الأجر الأخير = الأساسي + البدلات الثابتة السارية (قانون العمل ١٢/٢٠٠٣
    # ونظام العمل السعودي: الأجر يشمل البدلات المستمرة).
    salary = Decimal(str(salary if salary is not None else last_wage_for_eos(employee, end_date)))
    amount = (salary * months).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {
        "employee": employee.pk,
        "hire_date": str(hire),
        "end_date": str(end_date),
        "country": country,
        "reason": reason or "",
        "rule": rule,
        "years_of_service": str(years.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "months_due": str(months.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "basic_salary": str(salary),
        "amount": str(amount),
    }


# ---------------------------------------------------------------------------
# فجوات HR (5–11) — خدمات صريحة الخطوات، بلا أي ترحيل/صرف تلقائي.
# ---------------------------------------------------------------------------


def _active_employees(company):
    return Employee.objects.filter(
        company=company,
        status__in=(Employee.Status.ACTIVE, Employee.Status.LEAVE, Employee.Status.UNPAID_LEAVE),
    ).exclude(employment_status__in=(Employee.EmploymentStatus.RESIGNED, Employee.EmploymentStatus.RETIRED))


def _scope_employees(company, scope, department, listed):
    """موظفو نطاق (الكل/إدارة/قائمة) — النشطون فقط."""
    qs = _active_employees(company)
    if scope == "department":
        if department is None:
            raise ValidationError("اختر الإدارة لنطاق «إدارة محددة».")
        qs = qs.filter(department=department)
    elif scope == "list":
        ids = [emp.pk if hasattr(emp, "pk") else emp for emp in listed]
        if not ids:
            raise ValidationError("نطاق «قائمة موظفين» يحتاج موظفًا واحدًا على الأقل.")
        qs = qs.filter(pk__in=ids)
        if qs.count() != len(set(ids)):
            raise ValidationError("بعض موظفي القائمة غير نشطين أو لا يتبعون الشركة؛ راجع القائمة.")
    return qs.order_by("code")


# --- 5) التوظيف -------------------------------------------------------------


@transaction.atomic
def transition_recruitment_request(request_id, action, actor=None):
    """اعتماد/فتح/إلغاء طلب توظيف حسب خريطة الحالات الصريحة."""
    req = RecruitmentRequest.objects.select_for_update().get(pk=request_id)
    transitions = {
        "approve": (RecruitmentRequest.Status.DRAFT, RecruitmentRequest.Status.APPROVED),
        "open": (RecruitmentRequest.Status.APPROVED, RecruitmentRequest.Status.OPEN),
        "cancel": (None, RecruitmentRequest.Status.CANCELLED),
    }
    if action not in transitions:
        raise ValidationError("إجراء غير معروف لطلب التوظيف.")
    expected, target = transitions[action]
    if action == "cancel":
        if req.status in (RecruitmentRequest.Status.FILLED, RecruitmentRequest.Status.CANCELLED):
            raise ValidationError("لا يمكن إلغاء طلب تم شغله أو أُلغي من قبل.")
    elif req.status != expected:
        raise ValidationError(f"لا يمكن تنفيذ «{action}» والطلب في حالة {req.get_status_display()}.")
    req.status = target
    fields = ["status", "updated_at"]
    if action == "approve":
        req.approved_by = actor
        req.approved_at = timezone.now()
        fields += ["approved_by", "approved_at"]
    req.save(update_fields=fields)
    log_action(
        user=actor,
        company=req.company,
        action=action,
        resource_type="recruitment_request",
        object_id=req.pk,
        label=req.title,
    )
    return req


@transaction.atomic
def schedule_interview(candidate_id, *, scheduled_at, interviewer_name="", location="", actor=None):
    candidate = RecruitmentCandidate.objects.select_for_update().select_related("request").get(pk=candidate_id)
    if candidate.status not in (RecruitmentCandidate.Status.APPLIED, RecruitmentCandidate.Status.INTERVIEW):
        raise ValidationError("لا يمكن جدولة مقابلة لمرشح في حالته الحالية.")
    if candidate.request.status not in (RecruitmentRequest.Status.APPROVED, RecruitmentRequest.Status.OPEN):
        raise ValidationError("طلب التوظيف غير معتمد/مفتوح؛ اعتمده وافتحه قبل المقابلات.")
    interview = RecruitmentInterview.objects.create(
        candidate=candidate, scheduled_at=scheduled_at, interviewer_name=interviewer_name, location=location
    )
    if candidate.status == RecruitmentCandidate.Status.APPLIED:
        candidate.status = RecruitmentCandidate.Status.INTERVIEW
        candidate.save(update_fields=("status", "updated_at"))
    log_action(
        user=actor,
        company=candidate.request.company,
        action="update",
        resource_type="recruitment_candidate",
        object_id=candidate.pk,
        label=candidate.full_name,
        details={
            "event": "interview_scheduled",
            "interview": interview.pk,
            "scheduled_at": str(scheduled_at),
            "interviewer_name": interviewer_name,
        },
    )
    return interview


@transaction.atomic
def evaluate_interview(interview_id, *, evaluation, score=None, result=None, actor=None):
    interview = RecruitmentInterview.objects.select_for_update().select_related("candidate").get(pk=interview_id)
    if interview.candidate.status in (RecruitmentCandidate.Status.HIRED, RecruitmentCandidate.Status.REJECTED):
        raise ValidationError("المرشح حُسم أمره؛ لا تقييم بعد التعيين أو الرفض.")
    interview.evaluation = evaluation
    if score is not None:
        interview.score = Decimal(str(score))
    if result:
        if result not in RecruitmentInterview.Result.values:
            raise ValidationError("نتيجة مقابلة غير صحيحة.")
        interview.result = result
    interview.full_clean()
    interview.save(update_fields=("evaluation", "score", "result"))
    log_action(
        user=actor,
        company=interview.candidate.request.company,
        action="update",
        resource_type="recruitment_candidate",
        object_id=interview.candidate_id,
        label=interview.candidate.full_name,
        details={
            "event": "interview_evaluated",
            "interview": interview.pk,
            "score": str(interview.score) if interview.score is not None else None,
            "result": interview.result,
        },
    )
    return interview


@transaction.atomic
def create_recruitment_offer(
    candidate_id, *, salary, start_date, branch, contract_type=None, expires_on=None, actor=None, branch_scope=None
):
    candidate = RecruitmentCandidate.objects.select_for_update().select_related("request").get(pk=candidate_id)
    if candidate.status not in (RecruitmentCandidate.Status.INTERVIEW, RecruitmentCandidate.Status.OFFER):
        raise ValidationError("العرض يصدر بعد المقابلات فقط؛ المرشح ليس في مرحلة المقابلة.")
    # عرض سارٍ واحد لكل مرشح: عرضان مُرسلان يعنيان قبولين محتملين
    # وتعيينين لموظف واحد بكودين مختلفين.
    if candidate.offers.filter(status=RecruitmentOffer.Status.SENT).exists():
        raise ValidationError("يوجد عرض ساري لهذا المرشح؛ احسمه (قبول/رفض) قبل إصدار عرض جديد.")
    if branch.company_id != candidate.request.company_id:
        raise ValidationError("الفرع يجب أن يتبع نفس الشركة.")
    # عرض العمل يفتح تعيينًا (راتب + موظف) في فرعه: مستخدم محدود بفرع
    # لا يصدر عرضًا على فرع آخر.
    if branch_scope is not None and branch.pk != branch_scope.pk:
        raise ValidationError("لا يمكن إصدار عرض عمل على فرع آخر خارج نطاقك.")
    offer = RecruitmentOffer(
        candidate=candidate,
        salary=Decimal(str(salary)),
        start_date=start_date,
        branch=branch,
        contract_type=contract_type or Employee.ContractType.PERMANENT,
        expires_on=expires_on,
        status=RecruitmentOffer.Status.SENT,
    )
    offer.full_clean()
    offer.save()
    candidate.status = RecruitmentCandidate.Status.OFFER
    candidate.save(update_fields=("status", "updated_at"))
    log_action(
        user=actor,
        company=candidate.request.company,
        action="create",
        resource_type="recruitment_offer",
        object_id=offer.pk,
        branch=offer.branch,
        label=candidate.full_name,
        details={
            "candidate": candidate.pk,
            "salary": str(offer.salary),
            "start_date": str(offer.start_date),
            "branch": offer.branch_id,
            "expires_on": str(offer.expires_on) if offer.expires_on else None,
        },
    )
    return offer


@transaction.atomic
def decide_recruitment_offer(offer_id, *, accept, employee_code=None, actor=None, branch_scope=None):
    """قبول العرض يحوّل المرشح إلى موظف؛ الرفض يبقيه مرشحًا قابلًا لعرض جديد."""
    offer = (
        RecruitmentOffer.objects.select_for_update(of=("self",))
        .select_related("candidate__request", "branch")
        .get(pk=offer_id)
    )
    if offer.status != RecruitmentOffer.Status.SENT:
        raise ValidationError("هذا العرض حُسم من قبل.")
    if accept and offer.candidate.status == RecruitmentCandidate.Status.HIRED:
        raise ValidationError("المرشح معيّن بالفعل من عرض آخر؛ لا تعيين ثانٍ لنفس المرشح.")
    if accept:
        # عرض منتهٍ أو مرشح مرفوض أو وظيفة اتشغلت: القبول كان يفتح تعيينًا
        # على وظيفة مغلقة أو لمرشح انسحب.
        if offer.expires_on is not None and offer.expires_on < clock_today():
            raise ValidationError(f"انتهت صلاحية العرض بتاريخ {offer.expires_on}؛ أصدر عرضًا جديدًا.")
        if offer.candidate.status == RecruitmentCandidate.Status.REJECTED:
            raise ValidationError("المرشح مرفوض — لا يُقبل عرضه؛ أعده للمقابلة أولًا.")
        request_now = offer.candidate.request
        if request_now.status == RecruitmentRequest.Status.FILLED:
            raise ValidationError("الوظيفة اكتمل عددها (FILLED)؛ لا تعيين جديد عليها.")
    # القبول ينشئ موظفًا في فرع العرض: مستخدم محدود بفرع لا يحسم عرض فرع آخر.
    if branch_scope is not None and offer.branch_id != branch_scope.pk:
        raise ValidationError("هذا العرض يخص فرعًا آخر خارج نطاقك.")
    candidate = offer.candidate
    offer.decided_at = timezone.now()
    if not accept:
        offer.status = RecruitmentOffer.Status.DECLINED
        offer.save(update_fields=("status", "decided_at"))
        candidate.status = RecruitmentCandidate.Status.INTERVIEW
        candidate.save(update_fields=("status", "updated_at"))
        return offer
    request = candidate.request
    if request.status == RecruitmentRequest.Status.CANCELLED:
        raise ValidationError("طلب التوظيف ملغي؛ لا يمكن قبول العرض.")
    code = (employee_code or f"REC-{candidate.pk}").strip()
    if Employee.objects.filter(company=request.company, code=code).exists():
        raise ValidationError(f"كود الموظف {code} مستخدم من قبل؛ أدخل كودًا آخر عند قبول العرض.")
    employee = Employee.objects.create(
        company=request.company,
        code=code,
        full_name_ar=candidate.full_name,
        email=candidate.email,
        phone=candidate.phone,
        branch=offer.branch,
        department=request.department,
        position=request.position,
        contract_type=offer.contract_type,
        hire_date=offer.start_date,
        basic_salary=offer.salary,
        currency=request.company.currency,
        created_by=actor,
    )
    assign_default_components(employee)
    offer.status = RecruitmentOffer.Status.ACCEPTED
    offer.employee = employee
    offer.save(update_fields=("status", "employee", "decided_at"))
    candidate.status = RecruitmentCandidate.Status.HIRED
    candidate.employee = employee
    candidate.save(update_fields=("status", "employee", "updated_at"))
    hired = request.candidates.filter(status=RecruitmentCandidate.Status.HIRED).count()
    if hired >= request.headcount and request.status != RecruitmentRequest.Status.FILLED:
        request.status = RecruitmentRequest.Status.FILLED
        request.save(update_fields=("status", "updated_at"))
    log_action(
        user=actor,
        company=request.company,
        action="create",
        resource_type="employee",
        object_id=employee.pk,
        branch=employee.branch,
        label=f"تعيين {employee.full_name_ar} من التوظيف",
    )
    return offer


@transaction.atomic
def reject_candidate(candidate_id, actor=None):
    candidate = RecruitmentCandidate.objects.select_for_update().get(pk=candidate_id)
    if candidate.status == RecruitmentCandidate.Status.HIRED:
        raise ValidationError("المرشح تم تعيينه بالفعل؛ لا يمكن رفضه.")
    candidate.status = RecruitmentCandidate.Status.REJECTED
    candidate.save(update_fields=("status", "updated_at"))
    log_action(
        user=actor,
        company=candidate.request.company,
        action="reject",
        resource_type="recruitment_candidate",
        object_id=candidate.pk,
        label=candidate.full_name,
        details={"event": "candidate_rejected"},
    )
    return candidate


# --- 6) قرارات زيادة الراتب الجماعية ----------------------------------------


@transaction.atomic
def _assert_company_document_branch(branch, *, scope, department, employees, document):
    """مستند شركة (قرار زيادة/دورة مكافآت): مستخدم محدود بفرع لا يعتمد
    ولا يطبّق مستندًا يمس موظفي فرع آخر. branch=None = الشركة كلها."""
    if branch is None:
        return
    if scope == "all":
        raise ValidationError(
            f"{document} بنطاق «كل الموظفين» تخص الشركة كلها؛ يعتمدها مدير الشركة أو حامل صلاحية كل الفروع."
        )
    if department is not None and department.branch_id != branch.pk:
        raise ValidationError(f"إدارة {document} خارج نطاق فرعك (أو إدارة مركزية تخص الشركة كلها).")
    if employees.exclude(branch=branch).exists():
        raise ValidationError(f"{document} تضم موظفًا من فرع آخر خارج نطاقك.")


def resolve_contract_type_filter(company, contract_type):
    """يتحقق أن نوع العقد معرّف لبلد الشركة، ويعيد (الكود، هل هو «أخرى» اليدوي).

    أنواع العقود تخص البلد (hr/tax_packs.py): شركة بلا تعريف لبلدها لا تقبل
    نوعًا ولا تعرض الفلتر — فلا تتسرب أنواع مصرية إلى شركة سعودية.
    """
    code = (contract_type or "").strip()
    if not code:
        return "", False
    entries = contract_types_for_country(company.country)
    if not entries:
        raise ValidationError(
            {
                "contract_type": (
                    f"لا أنواع عقود معرّفة لبلد الشركة ({company.country})؛ قرار الزيادة بنوع عقد غير متاح لهذه الشركة."
                )
            }
        )
    entry = next((item for item in entries if item["code"] == code), None)
    if entry is None:
        names = "، ".join(item["name_ar"] for item in entries)
        raise ValidationError({"contract_type": f"نوع العقد ({code}) غير معرّف لبلد الشركة؛ المتاح: {names}."})
    return code, bool(entry.get("manual"))


def contract_type_matches(company, employee, code, manual):
    """هل الموظف داخل نوع العقد المطلوب؟ «أخرى» = من نوعه خارج الأنواع المسماة."""
    if not code:
        return True
    if manual:
        return employee.contract_type not in named_contract_type_codes(company.country)
    return employee.contract_type == code


def _resolve_salary_increase_employees(
    company,
    *,
    scope,
    department,
    listed,
    contract_type,
    excluded_ids=(),
    branch=None,
    grade=None,
    position=None,
):
    """موظفو قرار الزيادة: النطاق، ثم نوع العقد، ثم الفرع، ثم الاستبعادات.

    مصدر واحد للتطبيق والمعاينة، فلا يختلف ما يراه المستخدم قبل الاعتماد
    عمّا يُطبَّق فعلًا.
    """
    code, manual = resolve_contract_type_filter(company, contract_type)
    if manual and scope != SalaryIncreaseDecision.Scope.LIST:
        raise ValidationError(
            {"contract_type": "نوع العقد «أخرى» اختيار يدوي للموظفين؛ اختر النطاق «قائمة موظفين» وعلّم الموظفين."}
        )
    employees = list(_scope_employees(company, scope, department, listed))
    if code:
        if scope == SalaryIncreaseDecision.Scope.LIST:
            # اختيار يدوي خارج النوع = خطأ صريح، لا إسقاط صامت لموظف علّمه المستخدم.
            outside = [emp for emp in employees if not contract_type_matches(company, emp, code, manual)]
            if outside:
                names = "، ".join(f"{emp.code} {emp.full_name_ar}" for emp in outside[:5])
                more = " وآخرون" if len(outside) > 5 else ""
                raise ValidationError(
                    {"employees": f"موظفون خارج نوع العقد المختار: {names}{more}؛ راجع القائمة أو غيّر نوع العقد."}
                )
        else:
            employees = [emp for emp in employees if contract_type_matches(company, emp, code, manual)]
    if branch is not None:
        employees = [emp for emp in employees if emp.branch_id == branch.pk]
    if grade is not None:
        # الدرجة من المسمى الوظيفي؛ الموظف بلا مسمى خارج نطاق الدرجة.
        employees = [emp for emp in employees if emp.position_id and emp.position.grade_id == grade.pk]
    if position is not None:
        employees = [emp for emp in employees if emp.position_id == position.pk]
    excluded = set(excluded_ids or ())
    employees = [emp for emp in employees if emp.pk not in excluded]
    return employees


def _standalone_allowance_component(decision):
    """بند العلاوة غير المضمومة: نسبة من الأساسي أو مبلغ ثابت، ومعزول عن نهاية الخدمة.

    قرار أحمد ٢٨/١٢/٢٠٢٦: «غير المضمومة ما تلمسش الأساس ولا التأمين ولا نهاية
    الخدمة». فالبند يُنشأ بعلامة `excludes_from_eos_base` فيخرج من الوعاء،
    ولا يُعاد استخدام بند قائم داخل في الوعاء (وإلا صار البند القائم — مثل
    بدل سكن مستمر — خارج الوعاء بلا قرار).
    """
    from .models import PayrollComponent

    name = (decision.component_name or "").strip()
    if not name:
        raise ValidationError({"component_name": "اكتب اسم البند المستقل قبل التطبيق."})
    percent = decision.increase_type == SalaryIncreaseDecision.IncreaseType.PERCENT
    method = PayrollComponent.Method.PERCENT_BASIC if percent else PayrollComponent.Method.FIXED
    # اسم السطر في كشف المرتب/القسيمة = عنوان القرار نفسه (قرار أحمد ٢٨/١٢):
    # قرار «زيادة سنوية ٢٠٢٦» يبان سطر استحقاق باسمه. وبلا عنوان:
    # «زيادة راتب — <رقم القرار>».
    # اسم سطر الاستحقاق في كشف المرتب = عنوان القرار نفسه (قرار أحمد ٢٨/١٢)،
    # وبلا عنوان: «زيادة راتب — <رقم القرار>».
    component_name = (decision.title or "").strip() or f"زيادة راتب — {decision.pk}"
    existing = (
        PayrollComponent.objects.filter(
            company=decision.company,
            name_ar=component_name,
            kind=PayrollComponent.Kind.EARNING,
            method=method,
            excludes_from_eos_base=True,
        )
        .order_by("pk")
        .first()
    )
    if existing:
        return existing
    return PayrollComponent.objects.create(
        company=decision.company,
        code=f"INC-{decision.pk}",
        name_ar=component_name,
        kind=PayrollComponent.Kind.EARNING,
        method=method,
        # تصنيف صريح: العلاوة غير المضمومة بند «علاوة» فتقفل على حساب
        # مصروفها ومستحقها في «ربط الحسابات» لا على 6200/2200.
        account_type=PayrollComponent.AccountType.SALARY_INCREASE,
        # نسبة من الأساسي: القيمة هي النسبة نفسها فيرتفع البند مع الأساسي؛
        # مبلغ ثابت: القيمة الافتراضية صفر ويُسند المبلغ على الموظف.
        default_value=Decimal("0"),
        base=PayrollComponent.Base.BASIC,
        excludes_from_eos_base=True,
        # القيد على حساب المرتبات المعتاد (6200) — قابل للتعديل من شاشة البنود.
        expense_account=_payroll_accounts(decision.company)["expense"],
        # العلاوة دخل مرتبات خاضع (م ٩ — قانون ٩١/٢٠٠٥: كل المستحقات أيًا
        # كانت مسمياتها). الإعفاء للمادة (١٣) وحدها وبسند، ولا ينطبق على
        # علاوة تصرف نقدًا بلا مستندات.
        affects_taxable_base=True,
    )


def dismiss_disciplinary_line(cycle_id, line_id, actor=None):
    """إلغاء خصم جزاء من دورة: السطر يُشال والجزاء يفضل في سجله.

    يُسجّل الإلغاء على الجزاء نفسه (dismissed_cycle) فلا يعود السطر في إعادة
    الاحتساب، ثم تُعاد الدورة تُحتسب في نفس الخطوة ليصحّ الصافي والضريبة
    بلا خطوة يدوية تانية.
    """
    cycle = PayrollCycle.objects.select_for_update(of=("self",)).get(pk=cycle_id)
    cycle._assert_cycle_open()
    line = (
        PayrollResultLine.objects.select_related("result", "disciplinary")
        .filter(pk=line_id, result__cycle=cycle, disciplinary__isnull=False)
        .first()
    )
    if line is None:
        raise ValidationError("سطر خصم الجزاء غير موجود في هذه الدورة.")
    disciplinary = line.disciplinary
    disciplinary.dismissed_cycle = cycle
    disciplinary.save(update_fields=("dismissed_cycle",))
    line.delete()
    log_action(
        user=actor,
        company=cycle.company,
        action="delete",
        resource_type="payroll_cycle",
        object_id=cycle.pk,
        label=f"دورة {cycle.period_start} — {cycle.period_end}",
        details={
            "event": "disciplinary_deduction_dismissed",
            "disciplinary": disciplinary.pk,
            "employee": disciplinary.employee_id,
            "amount": str(disciplinary.deduction_amount),
        },
    )
    return calculate_payroll_cycle(cycle.pk, actor=actor)


def _disciplinary_deduction_lines(cycle, employee):
    """جزاءات «خصم» المستحقة في فترة الدورة ولم تُلغَ ولم تُحتسب بعد.

    الاستحقاق بالتاريخ داخل الفترة، والمنع من التكرار بسطر قائم لنفس الجزاء
    في نفس الدورة (إعادة الاحتساب تُحدّث النتيجة، فلا يُضاف مرتين).
    """
    from .models import EmployeeDisciplinary

    candidates = (
        EmployeeDisciplinary.objects.filter(
            employee=employee,
            action=EmployeeDisciplinary.Action.DEDUCTION,
            action_date__gte=cycle.period_start,
            action_date__lte=cycle.period_end,
            deduction_amount__gt=0,
        )
        .exclude(dismissed_cycle=cycle)
        .order_by("action_date", "pk")
    )
    already = set(
        PayrollResultLine.objects.filter(
            result__cycle=cycle,
            result__employee=employee,
            disciplinary__isnull=False,
        ).values_list("disciplinary_id", flat=True)
    )
    return [(row, money(row.deduction_amount)) for row in candidates if row.pk not in already]


def _employee_bonus_lines(cycle, employee):
    """مكافآت الموظف الفردية المستحقة في فترة الدورة: (المكافأة، المبلغ).

    بند ١٥: EmployeeBonus كان «سجلًا فقط» — لا يدخل المرتب ولا قيده، فيُصرف
    من الخزينة خارج الرواتب ويضيع من كشف المرتب والوعاء الضريبي. الاستحقاق
    بتاريخ المكافأة داخل فترة الدورة، ومنع التكرار بسطر قائم لنفس المكافأة
    في الدورة نفسها (إعادة الاحتساب لا تُضاعفها).
    """
    candidates = EmployeeBonus.objects.filter(
        employee=employee,
        bonus_date__gte=cycle.period_start,
        bonus_date__lte=cycle.period_end,
        amount__gt=0,
    ).order_by("bonus_date", "pk")
    already = set(
        PayrollResultLine.objects.filter(
            result__cycle=cycle,
            result__employee=employee,
            code_snapshot__startswith="BONUS-",
        ).values_list("code_snapshot", flat=True)
    )
    return [(row, money(row.amount)) for row in candidates if f"BONUS-{row.pk}" not in already]


def _deduction_rule_lines(cycle, employee):
    """استقطاعات القواعد اليدوية المستحقة لموظف في دورة: (القاعدة، المبلغ).

    - القواعد النظامية مستثناة: التأمينات والضريبة وقسط السلفة تُحسب في
      محركها الخاص ولا تُوقف من هذه الشاشة.
    - القاعدة اليدوية تُطبَّق على من تنطبق عليه محاورها (تأمين · نوع العقد ·
      إدارة · درجة · مسمى · فرع)، وفارغ المحور = بلا تضييق.
    - «ساعات × أجر الساعة» لا تُولَّد آليًا: الحضور ليس مصدر خصم تلقائي
      (قرار أحمد)، فتُترك للمحاسب. و«قسط سلفة» يولّدها محرك السلف.
    - الاستثناء الفردي يغلب: موظف له إسناد صريح للبند لا تُضاف له القاعدة.
    """
    from .models import DeductionRule, EmployeeComponent

    rules = (
        DeductionRule.objects.filter(
            company=cycle.company,
            is_active=True,
            source=DeductionRule.Source.MANUAL,
            is_system=False,
            method__in=(DeductionRule.Method.FIXED, DeductionRule.Method.PERCENT_BASIC),
        )
        .select_related("component")
        .order_by("pk")
    )
    produced = []
    for rule in rules:
        if rule.insured_only and not employee.is_insured:
            continue
        if rule.contract_type and employee.contract_type != rule.contract_type:
            continue
        if rule.department_id and employee.department_id != rule.department_id:
            continue
        if rule.branch_id and employee.branch_id != rule.branch_id:
            continue
        if rule.position_id and employee.position_id != rule.position_id:
            continue
        if rule.grade_id and (not employee.position_id or employee.position.grade_id != rule.grade_id):
            continue
        explicit = (
            EmployeeComponent.objects.filter(
                employee=employee,
                component=rule.component,
                is_active=True,
                effective_from__lte=cycle.period_end,
            )
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=cycle.period_start))
            .exists()
        )
        if explicit:
            continue
        if rule.method == DeductionRule.Method.PERCENT_BASIC:
            amount = money(Decimal(employee.basic_salary or 0) * Decimal(rule.value or 0) / Decimal("100"))
        else:
            amount = money(rule.value or 0)
        if amount <= 0:
            continue
        produced.append((rule, amount))
    return produced


def _increase_new_salary(previous, increase_type, value):
    """الراتب الجديد من الأساسي: نسبة من الأساسي، أو مبلغ ثابت يُضاف إليه."""
    if increase_type == SalaryIncreaseDecision.IncreaseType.PERCENT:
        return money(previous * (Decimal("1") + value / Decimal("100")))
    return money(previous + value)


def _employee_increase_terms(employee_values, increase_type, value, employee_pk):
    """نوع الزيادة وقيمتها لموظف: قيمته الخاصة لو أُدخلت، وإلا قيمة القرار.

    قرار أحمد ٢٨/١٢/٢٠٢٦: العلاوة نسبة أو مبلغ، وكل موظف لوحده — مفيش
    «نسبة واحدة للكل». القيمة المشتركة تبقى احتياطًا للسطر الفاضي.
    """
    entry = (employee_values or {}).get(str(employee_pk))
    if not entry:
        return increase_type, value
    if not isinstance(entry, dict):
        raise ValidationError({"employee_values": "قيم الزيادة لكل موظف لازم تكون {موظف: {type, value}}."})
    entry_type = entry.get("type") or increase_type
    if entry_type not in SalaryIncreaseDecision.IncreaseType.values:
        entry_type = increase_type
    raw = entry.get("value")
    if raw in (None, ""):
        return increase_type, value
    from decimal import InvalidOperation

    try:
        parsed = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({"employee_values": "قيمة الزيادة لازم تكون رقمًا."}) from None
    if parsed <= 0:
        raise ValidationError({"employee_values": "قيمة الزيادة لازم تكون أكبر من صفر."})
    return entry_type, parsed


def normalise_increase_values(raw):
    """[{employee, type, value}] أو {id: {type, value}} → {"<id>": {"type", "value"}}.

    الناتج يُحفظ في SalaryIncreaseDecision.employee_values كما هو (نصوص)،
    فالقرار يبقى مقروءًا ويعمل قبل الاعتماد وبعده.
    """
    from decimal import InvalidOperation

    values = {}
    if not raw:
        return values
    if isinstance(raw, dict):
        items = [
            {
                "employee": key,
                "type": (val or {}).get("type") if isinstance(val, dict) else None,
                "value": (val or {}).get("value") if isinstance(val, dict) else val,
            }
            for key, val in raw.items()
        ]
    else:
        items = raw
    for item in items:
        if not isinstance(item, dict):
            raise ValidationError({"employee_values": "قيم الزيادة لازم تكون قائمة من {employee, type, value}."})
        employee_id = item.get("employee")
        if employee_id in (None, ""):
            raise ValidationError({"employee_values": "سطر بلا موظف في قيم الزيادة."})
        try:
            employee_id = int(employee_id)
        except (TypeError, ValueError):
            raise ValidationError({"employee_values": "موظف غير معروف في قيم الزيادة."}) from None
        entry_type = item.get("type") or ""
        if entry_type and entry_type not in SalaryIncreaseDecision.IncreaseType.values:
            raise ValidationError({"employee_values": "نوع زيادة غير معروف."})
        raw_value = item.get("value")
        if raw_value in (None, ""):
            continue
        try:
            parsed = Decimal(str(raw_value))
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError({"employee_values": "قيمة الزيادة لازم تكون رقمًا."}) from None
        if parsed <= 0:
            raise ValidationError({"employee_values": "قيمة الزيادة لازم تكون أكبر من صفر."})
        entry = {"value": str(money(parsed))}
        if entry_type:
            entry["type"] = entry_type
        values[str(employee_id)] = entry
    return values


def _increase_limit_amount(value, kind, previous):
    """قيمة حد الزيادة بالمبلغ: النسبة تُحسب من أساسي الموظف نفسه."""
    if value is None:
        return None
    if kind == SalaryIncreaseDecision.LimitType.PERCENT:
        return money(previous * value / Decimal("100"))
    return money(value)


def clamp_increase(previous, increase, decision):
    """تظبيط الزيادة على الحد الأدنى/الأقصى — يرجع (الزيادة، علامة الحد).

    الحدود اختيارية: بلا حدود ترجع الزيادة كما هي بلا أي قيد. والعلامة
    "min"/"max" لما تتظبط، فالشاشة تعلّم الصف بأنه وصل الحد.
    """
    low = _increase_limit_amount(decision.min_value, decision.min_type, previous)
    high = _increase_limit_amount(decision.max_value, decision.max_type, previous)
    if low is not None and high is not None and low > high:
        raise ValidationError({"max_value": "الحد الأقصى أقل من الحد الأدنى لهذا الموظف — راجع القيمتين."})
    if low is not None and increase < low:
        return low, "min"
    if high is not None and increase > high:
        return high, "max"
    return increase, ""


def reverse_salary_increase(decision_id, actor=None, branch=None):
    """عكس قرار زيادة مُطبَّق: المسودة تُحذف، والمُطبَّق يُعكس (قاعدة أحمد).

    «تضم»: سجل راتب عكسي بتاريخ اليوم يرجّع الأساسي القديم (وليس حذف السجل
    الأصلي — التاريخ لا يُمحى). «غير مضمومة»: بند الموظف يُوقَف فيخرج من
    المرتبات القادمة. القرار يبقى في القائمة بحالة «معكوس» بلا حذف.
    """
    from .models import EmployeeSalaryHistory

    decision = (
        SalaryIncreaseDecision.objects.select_for_update(of=("self",))
        .filter(pk=decision_id, company__isnull=False)
        .select_related("company")
        .first()
    )
    if decision is None:
        raise ValidationError("قرار الزيادة غير موجود.")
    if branch is not None and decision.branch_id and decision.branch_id != branch.pk:
        raise ValidationError("القرار يخص فرعًا آخر خارج نطاقك.")
    if decision.status != SalaryIncreaseDecision.Status.APPLIED:
        raise ValidationError("يُعكس القرار المُطبَّق فقط؛ المسودة تُحذف.")

    today = clock_today()
    for line in decision.lines.select_related("employee", "employee__branch"):
        if branch is not None and line.employee.branch_id != branch.pk:
            continue
        employee = line.employee
        if decision.apply_mode == SalaryIncreaseDecision.ApplyMode.STANDALONE:
            # البند المستقل: يُوقَف فلا يُسحب في دورة جديدة (السطور المحتسبة
            # في دورات سابقة تبقى كما هي — الماضي لا يُعاد كتابته).
            EmployeeComponent.objects.filter(
                employee=employee, component__code=f"INC-{decision.pk}", is_active=True
            ).update(is_active=False)
            continue
        current = money(salary_for_date(employee, today))
        EmployeeSalaryHistory.objects.create(
            employee=employee,
            effective_date=today,
            previous_salary=current,
            new_salary=line.previous_salary,
            change_type=EmployeeSalaryHistory.ChangeType.ADJUSTMENT,
            reason=f"عكس قرار زيادة: {decision.title}",
            changed_by=actor,
        )
        employee._salary_history_update = True
        employee.basic_salary = line.previous_salary
        employee.save(update_fields=("basic_salary", "updated_at"))

    decision.status = SalaryIncreaseDecision.Status.REVERSED
    decision.save(update_fields=("status", "updated_at"))
    log_action(
        user=actor,
        company=decision.company,
        action="reverse",
        resource_type="salary_increase_decision",
        object_id=decision.pk,
        label=decision.title,
        details={"lines": decision.lines.count(), "apply_mode": decision.apply_mode},
    )
    return decision


def preview_salary_increase(
    company,
    *,
    scope,
    increase_type,
    value,
    effective_year,
    effective_month,
    employee_values=None,
    department=None,
    employees=(),
    excluded_employees=(),
    contract_type="",
    branch=None,
    grade=None,
    position=None,
):
    """معاينة أثر قرار الزيادة قبل الاعتماد — بلا أي كتابة في قاعدة البيانات.

    نفس موظفي التطبيق ونفس الحساب: الأساس هو الراتب الساري قبل السريان
    بيوم، والزيادة تُحسب لموظفي نوع العقد المختار فقط. ودرجة/مسمى المعاينة
    هما نفساهما في التطبيق — كانت المعاينة تتجاهلهما فتعرض موظفين لا
    يدخلهم القرار.
    """
    decision = SalaryIncreaseDecision(
        company=company,
        scope=scope,
        department=department,
        contract_type=(contract_type or "").strip(),
        increase_type=increase_type,
        value=value,
        employee_values=employee_values or {},
        effective_year=effective_year,
        effective_month=effective_month,
    )
    decision.clean()
    resolved = _resolve_salary_increase_employees(
        company,
        scope=scope,
        department=department,
        listed=list(employees),
        contract_type=decision.contract_type,
        excluded_ids=[emp.pk for emp in excluded_employees],
        branch=branch,
        grade=grade,
        position=position,
    )
    effective = decision.effective_date
    day_before = effective - timedelta(days=1)
    # شهر مراجعة أجر التأمين (يناير افتراضيًا): الزيادة فيه لا ترفع أجر
    # التأمين تلقائيًا — تظهر كتعديل مقترح فقط (قاعدة أحمد المعتمدة).
    review_month = getattr(company, "insurance_review_month", None)
    insurance_review = bool(review_month) and int(effective.month) == int(review_month)
    rows = []
    blockers = []
    total_previous = Decimal("0")
    total_increase = Decimal("0")
    total_new = Decimal("0")
    for employee in resolved:
        # المتعارض يدخل جدول المستبعدين وحده: لا صف له في «اللي هياخدوا»
        # ولا نصيب في إجماليها. كان الصف يُضاف للجدولين فيظهر المستبعد
        # داخل اللي هياخدوا ويطلع الإجمالي أكبر من عدد الصفوف.
        if employee.salary_history.filter(effective_date__gte=effective).exists():
            blockers.append(
                {
                    "employee": employee.pk,
                    "code": employee.code,
                    "name": employee.full_name_ar,
                    "message": (
                        "له تغيير راتب بسريان لاحق أو مساوٍ لشهر القرار؛ سيُستثنى من هذا التطبيق ولا تُمس رواتبه."
                    ),
                }
            )
            continue
        previous = money(salary_for_date(employee, day_before))
        row_type, row_value = _employee_increase_terms(employee_values, increase_type, value, employee.pk)
        new_salary = _increase_new_salary(previous, row_type, row_value)
        increase = money(new_salary - previous)
        # الحدود تُطبَّق على كل موظف على أساسيه، والصف يعلّم لما يتظبط.
        increase, limit_hit = clamp_increase(previous, increase, decision)
        new_salary = money(previous + increase)
        total_previous += previous
        total_increase += increase
        total_new += new_salary
        rows.append(
            {
                "employee": employee.pk,
                "code": employee.code,
                "name": employee.full_name_ar,
                "contract_type": employee.contract_type,
                # الدرجة من المسمى الوظيفي، والفرع من بطاقة الموظف — أعمدة
                # جدول «اللي هياخدوا» في الشاشة.
                "grade": (
                    employee.position.grade.name_ar if employee.position_id and employee.position.grade_id else ""
                ),
                "position": (employee.position.name_ar if employee.position_id else ""),
                "branch": (employee.branch.name if employee.branch_id else ""),
                "previous_salary": str(previous),
                "increase": str(increase),
                "new_salary": str(new_salary),
                # القيمة المستخدمة لهذا السطر — الشاشة تعرضها وتعدّلها.
                "increase_type": row_type,
                "value": str(money(row_value)),
                # أجر التأمين ما بيتغيّرش مع الزيادة؛ ولو الزيادة في شهر
                # المراجعة بيظهر **مقترح** للمراجعة، مش تحديث تلقائي.
                "insurance_wage_current": (str(money(employee.insurance_wage)) if employee.is_insured else ""),
                "insurance_wage_suggested": (
                    str(money(new_salary)) if employee.is_insured and insurance_review else ""
                ),
            }
        )
    return {
        "contract_type": decision.contract_type,
        "effective_date": effective,
        "insurance_review_month": int(review_month) if review_month else None,
        "insurance_review": insurance_review,
        # count = صفوف «اللي هياخدوا» وحدها؛ total = كل من دخل النطاق.
        "count": len(rows),
        "appliable": len(rows),
        "blocked": len(blockers),
        "total": len(rows) + len(blockers),
        "rows": rows,
        "totals": {
            "previous": str(money(total_previous)),
            "increase": str(money(total_increase)),
            "new": str(money(total_new)),
        },
        "blockers": blockers,
    }


@transaction.atomic
def approve_salary_increase(decision_id, actor=None, branch=None):
    decision = SalaryIncreaseDecision.objects.select_for_update().get(pk=decision_id)
    if decision.status != SalaryIncreaseDecision.Status.DRAFT:
        raise ValidationError("قرار الزيادة ليس مسودة؛ لا يمكن اعتماده الآن.")
    _assert_company_document_branch(
        branch,
        scope=decision.scope,
        department=decision.department,
        employees=decision.employees,
        document="قرار الزيادة",
    )
    assert_not_self_approval(decision.company_id, decision.created_by_id, actor, exc=ValidationError)
    decision.status = SalaryIncreaseDecision.Status.APPROVED
    decision.approved_by = actor
    decision.approved_at = timezone.now()
    decision.save(update_fields=("status", "approved_by", "approved_at"))
    log_action(
        user=actor,
        company=decision.company,
        action="approve",
        resource_type="salary_increase_decision",
        object_id=decision.pk,
        label=decision.title,
        details={"value": str(decision.value), "scope": decision.scope},
    )
    return decision


@transaction.atomic
def apply_salary_increase(decision_id, actor=None, branch=None):
    """تطبيق قرار معتمد مرة واحدة: سجل راتب مؤرخ بأول شهر السريان لكل موظف.

    الراتب السابق = الساري في اليوم قبل السريان (salary_for_date)، فمرتبات
    الشهور السابقة لشهر السريان تبقى بالراتب القديم، وشهر السريان بالجديد.
    ونوع العقد يضيّق من يدخل القرار (وحده أو داخل النطاق) ويُحفظ على السطر.
    """
    decision = (
        SalaryIncreaseDecision.objects.select_for_update(of=("self",))
        .select_related("company", "department")
        .get(pk=decision_id)
    )
    if decision.status == SalaryIncreaseDecision.Status.APPLIED:
        raise ValidationError("قرار الزيادة طُبّق من قبل؛ لا يُطبَّق مرتين.")
    if decision.status != SalaryIncreaseDecision.Status.APPROVED:
        raise ValidationError("يجب اعتماد قرار الزيادة قبل تطبيقه.")
    _assert_company_document_branch(
        branch,
        scope=decision.scope,
        department=decision.department,
        employees=decision.employees,
        document="قرار الزيادة",
    )
    employees = _resolve_salary_increase_employees(
        decision.company,
        scope=decision.scope,
        department=decision.department,
        listed=list(decision.employees.all()),
        contract_type=decision.contract_type,
        excluded_ids=decision.excluded_employees.values_list("pk", flat=True),
        branch=branch or decision.branch,
        grade=decision.grade,
        position=decision.position,
    )
    if not employees:
        raise ValidationError("لا موظفين في نطاق القرار بعد نوع العقد والاستبعادات؛ لم يُطبَّق شيء.")
    effective = decision.effective_date
    day_before = effective - timedelta(days=1)
    # شهر مراجعة أجر التأمين: الزيادة فيه لا ترفع أجر التأمين تلقائيًا حتى
    # لو سياسة الشركة «تحديث تلقائي» — تبقى مقترحًا يُعتمد من شاشة أجر
    # التأمين (قاعدة أحمد المعتمدة).
    # الشهر المرجعي لأجر التأمين يُحرس داخل `sync_insurance_wage_with_basic`
    # نفسها (شهر المراجعة + سياسة auto)، فلا تكرار هنا.
    # المتعارض لا يوقف القرار: يُستثنى ويُمضى الباقي (قرار أحمد ٢٤/١٢/٢٠٢٦).
    # كان التعارض يرمي خطأ فيُرفض القرار كله بموظف واحد، فيضطر المستخدم
    # لاستثنائه بيده قبل التطبيق — وهو أخطر من العيب نفسه مع ١٠٠ موظف.
    skipped = []
    applied = []
    for employee in employees:
        if employee.salary_history.filter(effective_date__gte=effective).exists():
            skipped.append(
                {
                    "employee": employee,
                    "code": employee.code,
                    "name": employee.full_name_ar,
                    "reason": (
                        "له تغيير راتب بسريان لاحق أو مساوٍ لشهر القرار؛ "
                        "لم يُطبَّق عليه حتى لا تُحسب زيادتان في نفس الشهر ولا تمحو زيادةٌ تغييرًا أحدث."
                    ),
                }
            )
            continue
        previous = money(salary_for_date(employee, day_before))
        row_type, row_value = _employee_increase_terms(
            decision.employee_values, decision.increase_type, decision.value, employee.pk
        )
        new_salary = _increase_new_salary(previous, row_type, row_value)
        # نفس حد القرار المحسوب في المعاينة يُطبَّق هنا: الحدود اختيارية،
        # وبلاها ترجع الزيادة كما هي — فلا يخرج المطبَّق عن اللي اتعرض على المستخدم.
        _increase, _limit_hit = clamp_increase(previous, money(new_salary - previous), decision)
        new_salary = money(previous + _increase)
        if decision.apply_mode == SalaryIncreaseDecision.ApplyMode.STANDALONE:
            # بند مستقل: الزيادة تُسند كبند باسمه ولا تلمس الأساسي، فلا تتأثر
            # بها نسبة من الأساسي ولا نهاية الخدمة (قرار أحمد).
            component = _standalone_allowance_component(decision)
            # نسبة من الأساسي: البند نفسه هو النسبة فيرتفع مع الأساسي تلقائيًا.
            # مبلغ ثابت: فرق الزيادة كما هو.
            standalone_value = (
                money(decision.value)
                if decision.increase_type == SalaryIncreaseDecision.IncreaseType.PERCENT
                else money(new_salary - previous)
            )
            EmployeeComponent.objects.create(
                employee=employee,
                component=component,
                value=standalone_value,
                effective_from=effective,
                is_active=True,
            )
            SalaryIncreaseLine.objects.create(
                decision=decision,
                employee=employee,
                contract_type=employee.contract_type,
                previous_salary=previous,
                new_salary=new_salary,
                history=None,
            )
            applied.append(employee)
            continue
        history = EmployeeSalaryHistory.objects.create(
            employee=employee,
            effective_date=effective,
            previous_salary=previous,
            new_salary=new_salary,
            change_type=EmployeeSalaryHistory.ChangeType.ANNUAL,
            reason=f"قرار زيادة جماعية: {decision.title}",
            changed_by=actor,
        )
        employee._salary_history_update = True
        # سريان مستقبلي: السجل التاريخي وحده يحمل الزيادة حتى تاريخ سريانها
        # (الاحتساب يقرأ التاريخية)، وبطاقة الموظف وأجر التأمين يبقيان على
        # الراتب الساري اليوم. كانا يُرفعان فورًا فتُحسب تأمينات وضريبة
        # الشهر الحالي — وأجر التأمين في شهر المراجعة — من زيادة لم تسرِ.
        if effective <= clock_today():
            employee.basic_salary = new_salary
            employee.save(update_fields=("basic_salary", "updated_at"))
            # أجر التأمين يتحرك في **شهر المراجعة وحده** وبسياسة «auto»؛
            # الدالة نفسها تحرس الشهر والسياسة، فالنداء غير مشروط.
            sync_insurance_wage_with_basic(employee, new_basic=new_salary, effective_date=effective)
        SalaryIncreaseLine.objects.create(
            decision=decision,
            employee=employee,
            contract_type=employee.contract_type,
            previous_salary=previous,
            new_salary=new_salary,
            history=history,
        )
        applied.append(employee)
    # كل الموظفين متعارضين: هنا فقط يُرفض القرار كله برسالة واضحة (قرار
    # أحمد). غير ذلك يُمضى الباقي ويُستثنى المتعارض بالاسم والسبب.
    if not applied:
        names = "، ".join(f"{item['code']} {item['name']}" for item in skipped)
        raise ValidationError(
            f"كل موظفي القرار ({len(skipped)}) لهم تغيير راتب بسريان لاحق أو مساوٍ لشهر القرار؛ لم يُطبَّق شيء: {names}"
        )
    SalaryIncreaseSkip.objects.bulk_create(
        [
            SalaryIncreaseSkip(
                decision=decision,
                employee=item["employee"],
                code=item["code"],
                name=item["name"],
                reason=item["reason"],
            )
            for item in skipped
        ]
    )
    # الأثر الرجعي على الفترات المقفولة: قيد تسوية بتاريخ اليوم، لا إعادة حساب.
    retro = _post_retro_salary_increase_adjustment(decision, actor=actor)
    decision.status = SalaryIncreaseDecision.Status.APPLIED
    decision.applied_by = actor
    decision.applied_at = timezone.now()
    decision.save(update_fields=("status", "applied_by", "applied_at"))
    log_action(
        user=actor,
        company=decision.company,
        action="post",
        resource_type="salary_increase_decision",
        object_id=decision.pk,
        label=decision.title,
        details={
            "employees": len(applied),
            "contract_type": decision.contract_type,
            "skipped": len(skipped),
            "skipped_names": [f"{item['code']} {item['name']}" for item in skipped],
            "retro": retro,
        },
    )
    return decision


def _post_retro_salary_increase_adjustment(decision, *, actor=None):
    """أثر الزيادة الرجعي على الفترات المقفولة — قيد تسوية صريح بتاريخ اليوم.

    قرار أحمد ٢٩/١٢: الزيادة تسري من تاريخها، وتُحتسب في الدورات **المفتوحة**
    وحدها (الاحتساب يقرأ التاريخية، فالدورة المفتوحة تلتقطها عند احتسابها).
    أما الدورات المرحّلة أو المصروفة فلا تُعاد ولا تُلمس: أثرها يُقيَّد في
    قيد تسوية بتاريخ اليوم على حسابي الزيادة (مصروف/مستحق)، لأن إعادة حساب
    فترة مقفولة تغيّر قيودًا رحّلت وتقارير أُغلقت.

    يعيد ملخصًا (أو None إن لم يكن هناك أثر) — ويُسجَّل في التدقيق مع القرار.
    """

    from accounting.services import accounting_settings, post_journal
    from hr.models import PayrollCycle, SalaryIncreaseLine

    effective = decision.effective_date
    today = clock_today()
    if effective >= today:
        return None
    closed = PayrollCycle.objects.filter(
        company=decision.company,
        status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
        period_end__gte=effective,
        period_start__lte=today,
    )
    if not closed.exists():
        return None
    months = closed.count()
    settings_row = accounting_settings(decision.company)
    expense = getattr(settings_row, "salary_increase_expense_account", None)
    payable = getattr(settings_row, "salary_increase_payable_account", None)
    lines = list(SalaryIncreaseLine.objects.filter(decision=decision).select_related("employee"))
    if not lines:
        return None
    if expense is None or payable is None:
        missing = "مصروف العلاوات" if expense is None else "علاوات مستحقة"
        raise ValidationError(
            f"لا يمكن تقييد أثر رجعي للزيادة: «{missing}» غير مربوط في الإعدادات المحاسبية. "
            "اربطه من شاشة ربط الحسابات ثم أعد المحاولة."
        )
    per_branch = {}
    for line in lines:
        difference = money(line.new_salary - line.previous_salary) * months
        if difference <= 0:
            continue
        branch_id = line.employee.branch_id
        per_branch[branch_id] = per_branch.get(branch_id, money(0)) + difference
    if not per_branch:
        return None
    entries = []
    for branch_id, amount in per_branch.items():
        entry = post_journal(
            company=decision.company,
            entry_date=today,
            description=f"أثر رجعي لزيادة رواتب: {decision.title} ({months} دورة مقفولة)",
            lines=[
                {
                    "account": expense,
                    "debit": amount,
                    "credit": money(0),
                    "description": f"زيادة رواتب بأثر رجعي — {decision.title}",
                },
                {
                    "account": payable,
                    "debit": money(0),
                    "credit": amount,
                    "description": f"زيادة رواتب مستحقة بأثر رجعي — {decision.title}",
                },
            ],
            source_type="salary_increase",
            source_id=str(decision.pk),
            created_by=actor,
            branch=branch_id,
        )
        entries.append({"branch_id": branch_id, "amount": str(amount), "journal_entry_id": entry.pk})
    return {"months": months, "entries": entries, "total": str(sum(Decimal(row["amount"]) for row in entries))}


def salary_increase_report(company, *, year=None, branch=None, contract_type=""):
    """تقرير العلاوات: الاسم · الأساسي · العلاوة · الأساسي الجديد.

    المصدر `SalaryIncreaseLine` (لقطة قبل/بعد لكل موظف في كل قرار مطبَّق)
    لا بطاقة الموظف: بطاقة الموظف تحمل الراتب الحالي وحده، فقرار زيادة
    قديم كان يختفي منها. الفلاتر سنة السريان/الفرع/نوع التعاقد، والسطر
    بياخد نوع عقد الموظف وقت التطبيق لا نوعه الحالي.
    """
    lines = (
        SalaryIncreaseLine.objects.filter(decision__company=company)
        .select_related("employee", "employee__branch", "decision")
        .order_by("decision__effective_year", "decision__effective_month", "employee__code")
    )
    if year:
        lines = lines.filter(decision__effective_year=int(year))
    if branch is not None:
        lines = lines.filter(employee__branch=branch)
    if contract_type:
        lines = lines.filter(contract_type=contract_type)
    rows = []
    total_previous = Decimal("0")
    total_increase = Decimal("0")
    total_new = Decimal("0")
    for line in lines:
        previous = money(line.previous_salary)
        new_salary = money(line.new_salary)
        increase = money(new_salary - previous)
        # حد القرار محسوب من الأساس السابق للسطر نفسه — نفس قاعدة المعاينة
        # والتطبيق، فيعرض التقرير الشارة الصحيحة لكل صف.
        _clamped, limit_hit = clamp_increase(previous, increase, line.decision)
        total_previous += previous
        total_increase += increase
        total_new += new_salary
        rows.append(
            {
                "employee": line.employee_id,
                "code": line.employee.code,
                "name": line.employee.full_name_ar,
                "branch": line.employee.branch.name if line.employee.branch_id else "",
                "contract_type": line.contract_type or line.employee.contract_type,
                "decision": line.decision_id,
                "decision_title": line.decision.title,
                "effective_date": line.decision.effective_date.isoformat(),
                "previous_salary": str(previous),
                "increase": str(increase),
                "new_salary": str(new_salary),
                # "min"/"max" لما الحد ظبّط الزيادة — الشاشة تعرض شارة.
                "limit": limit_hit,
            }
        )
    return {
        "year": int(year) if year else None,
        "contract_type": contract_type,
        "count": len(rows),
        "rows": rows,
        "totals": {
            "previous": str(money(total_previous)),
            "increase": str(money(total_increase)),
            "new": str(money(total_new)),
        },
    }


# --- صرف وعكس كشف بند منفصل ------------------------------------------------


def _component_tax_payable(company):
    """حساب التزام ضريبة كسب العمل — من ربط بند الضريبة لا من كود محفور.

    `TAX.payable_account` هو نفس الحساب الذي يقيّد عليه محرك الدورة ضريبة
    المرتبات، فسداد الكشف المنفصل يظهر في تقرير الضريبة نفسه.
    """
    component = PayrollComponent.objects.filter(company=company, code="TAX").first()
    if component is None or component.payable_account_id is None:
        return None
    return component.payable_account


@transaction.atomic
def approve_component_application(application_id, *, actor=None, branch=None):
    """اعتماد كشف بند منفصل: يُثبت الاستحقاق في الدفاتر قبل الصرف.

    مدين **مصروف البند** بالإجمالي / دائن **التزام البند** بالصافي / دائن
    **ضريبة كسب العمل** بالضريبة. الحسابان بالربط من بطاقة البند، وبند
    الضريبة من بطاقة بند `TAX` — لا كود محفور ولا إنشاء حساب تلقائي: حساب
    ناقص يُرفض برسالة تسمّى الحقل، كما في حارس التأمينات.
    """
    from accounting.services import first_open_entry_date, period_open_for, post_journal

    application = (
        ComponentApplication.objects.select_for_update(of=("self",))
        .select_related("company", "component")
        .get(pk=application_id)
    )
    if application.payout_mode != "separate":
        raise ValidationError("هذا البند يُصرف مع دورة المرتبات؛ استحقاقه يُقيَّد مع الدورة لا بكشف منفصل.")
    if application.status == "paid":
        raise ValidationError("الكشف مصروف؛ لا يُعتمد بعد الصرف.")
    if application.status == "approved":
        raise ValidationError("الكشف معتمد من قبل؛ لا يُعتمد مرتين.")
    if application.applied_count <= 0 or application.total_amount <= 0:
        raise ValidationError("الكشف بلا مبالغ — لا شيء يُعتمد.")

    component = application.component
    missing = []
    if component.expense_account_id is None:
        missing.append("حساب المصروف")
    if component.payable_account_id is None:
        missing.append("حساب الالتزام")
    tax_account = _component_tax_payable(application.company)
    if application.tax_amount > 0 and tax_account is None:
        missing.append("حساب ضريبة كسب العمل (بند TAX)")
    if missing:
        raise ValidationError(
            {"component": (f"البند «{component.name_ar}» ناقصه: {'، '.join(missing)} — اربطه من شاشة تعريف البنود.")}
        )

    total = money(application.total_amount)
    tax_amount = money(application.tax_amount or Decimal("0"))
    net_amount = money(total - tax_amount)
    lines = [
        {"account": component.expense_account, "debit": total, "credit": Decimal("0")},
        {"account": component.payable_account, "debit": Decimal("0"), "credit": net_amount},
    ]
    if tax_amount > 0:
        lines.append({"account": tax_account, "debit": Decimal("0"), "credit": tax_amount})
    # تاريخ الاستحقاق هو تاريخ سريان الكشف. لو فترته أُقفلت (أو قُدّم إقرار
    # ضريبي عنها)، يُرحّل القيد على **أول فترة مفتوحة** بنفس آلية العكس
    # (CLOSED_PERIOD_NEXT_OPEN) وسبب النقل مكتوب في القيد والسجل — لا كشف
    # يعلق بين «مش قادر يعتمد» و«مش قادر يصرف»، ولا ترحيل صامت في فترة مقفلة.
    entry_date = application.effective_from
    shifted_from = None
    if not period_open_for(application.company, entry_date):
        try:
            entry_date = first_open_entry_date(application.company, max(entry_date, clock_today()))
        except ValueError:
            raise ValidationError("لا توجد فترة محاسبية مفتوحة بعد تاريخ الكشف — افتح الفترة ثم اعتمد.") from None
        shifted_from = application.effective_from
    description = f"استحقاق كشف {component.name_ar} — {application.period_label}"
    if shifted_from is not None:
        description += f" (تاريخ الاستحقاق {shifted_from} في فترة مقفلة — رُحّل على أول فترة مفتوحة)"
    journal = post_journal(
        company=application.company,
        entry_date=entry_date,
        description=description,
        lines=lines,
        source_type="component_application",
        source_id=str(application.pk),
        created_by=actor,
        branch=branch or application.branch,
    )
    application.accrual_journal = journal
    application.status = "approved"
    application.approved_by = actor
    application.approved_at = timezone.now()
    application.save(update_fields=("accrual_journal", "status", "approved_by", "approved_at"))
    log_action(
        user=actor,
        company=application.company,
        action="approve",
        resource_type="component_application",
        object_id=application.pk,
        label=f"{component.name_ar} — {application.period_label}",
        details={
            "event": "component_sheet_approved",
            "amount": str(total),
            "tax": str(tax_amount),
            "net": str(net_amount),
            "accrual_journal": journal.pk,
            "entry_date": str(entry_date),
            "shifted_from_closed_period": str(shifted_from) if shifted_from is not None else None,
        },
    )
    return application


@transaction.atomic
def cancel_component_application_approval(application_id, *, actor=None, confirm_negative_treasury=None):
    """إلغاء اعتماد كشف منفصل لم يُصرف: يُعكس قيد الاستحقاق ويعود «مُطبَّق».

    كشف مصروف لا يُلغى اعتماده من هنا — يُعكس صرفه أولًا (فيرجع «معتمد»)،
    لأن إلغاء استحقاق مدفوع يترك نقدًا خرج بلا التزام يقابله.
    """
    from accounting.services import reverse_journal

    application = (
        ComponentApplication.objects.select_for_update(of=("self",))
        .select_related("company", "component", "accrual_journal")
        .get(pk=application_id)
    )
    if application.status == "paid":
        raise ValidationError("الكشف مصروف؛ اعكس الصرف أولًا ثم ألغِ الاعتماد.")
    if application.status != "approved":
        raise ValidationError("الكشف غير معتمد؛ لا شيء يُلغى.")
    reversal = None
    if application.accrual_journal_id and application.accrual_journal.status == "POSTED":
        reversal = reverse_journal(
            application.accrual_journal,
            created_by=actor,
            confirm_negative_treasury=confirm_negative_treasury,
            _document_reversal=True,
        )
    application.status = "applied"
    application.approved_by = None
    application.approved_at = None
    # قيد العكس يُحفظ على الكشف: كان القيد المعكوس وحده هو ما يبقى مربوطًا.
    application.accrual_reversal_journal = reversal
    application.save(update_fields=("status", "approved_by", "approved_at", "accrual_reversal_journal"))
    log_action(
        user=actor,
        company=application.company,
        action="reverse",
        resource_type="component_application",
        object_id=application.pk,
        label=f"{application.component.name_ar} — {application.period_label}",
        details={
            "event": "component_sheet_approval_reversed",
            "accrual_journal": application.accrual_journal_id,
            "reversal": reversal.pk if reversal is not None else None,
        },
    )
    return application


@transaction.atomic
def pay_component_application(
    application_id,
    *,
    treasury_account=None,
    actor=None,
    payment_date=None,
    branch=None,
    confirm_tax_correction=False,
):
    """صرف كشف بند منفصل من الخزينة/البنك: الخزينة تدفع الصافي، والضريبة على 2110.

    «كشف منفصل» طريقة دفع لا إعفاء: الضريبة حُسبت وقت التطبيق بنفس محرك
    الدورة (فرق سنوي على وعاء الشهر). هنا تُرحَّل: مدين مصروف البند /
    دائن ضريبة كسب العمل المستحقة 2110 بمبلغ الضريبة، والخزينة تدفع
    الصافي فقط — فإجمالي المصروف على حساب البند = الضريبة + الصافي.

    حركة الخزينة تمر على `post_treasury_transaction` نفسها، فكل قواعد
    الخزينة (العملة، منع التاريخ المستقبلي، الفرع، منع الرصيد السالب)
    تُطبَّق كما هي، ولا مسار مخصص يتجاوزها.
    """
    from accounting.services import post_journal
    from treasury.services import post_treasury_transaction

    application = (
        ComponentApplication.objects.select_for_update(of=("self",))
        .select_related("company", "component")
        .get(pk=application_id)
    )
    if application.payout_mode != "separate":
        raise ValidationError("هذا البند يُصرف مع دورة المرتبات، لا بكشف منفصل.")
    if application.status == "paid":
        raise ValidationError("الكشف مصروف من قبل؛ اعكس الصرف أولًا لإعادة صرفه.")
    if application.status != "approved":
        raise ValidationError("الكشف لم يُعتمد بعد؛ اعتمده أولًا ليُثبت استحقاقه ثم اصرفه.")
    if application.applied_count <= 0 or application.total_amount <= 0:
        raise ValidationError("الكشف بلا مبالغ — لا شيء يُصرف.")
    component = application.component
    if component.expense_account_id is None:
        raise ValidationError(
            {"component": f"البند «{component.name_ar}» بلا حساب مصروف؛ اربطه من شاشة تعريف البنود قبل الصرف."}
        )
    if treasury_account is None:
        raise ValidationError({"treasury_account": "اختر حساب الخزينة أو البنك للصرف."})
    if treasury_account.company_id != application.company_id or not treasury_account.is_active:
        raise ValidationError({"treasury_account": "حساب الخزينة غير نشط أو لا يتبع الشركة."})
    # الصافي هو ما يخرج من الخزينة؛ الضريبة المستقطعة تبقى التزامًا على 2110.
    # `net_amount or total_amount` كان يبدّل صافيًا صفرًا محفوظًا بالإجمالي
    # فيتحول لدفع نقدي كامل ويعدّي حارس «صافي صفر». والضريبة تُعاد على
    # الوعاء التراكمي حتى تاريخ الصرف قبل أي ترحيل.
    stored_tax = money(application.tax_amount or Decimal("0"))
    stored_net = money(application.net_amount)
    rows, tax_amount, net_amount = _sheet_tax_on_cumulative(application, payment_date)
    tax_correction = None
    if tax_amount != stored_tax and application.status != "paid":
        tax_correction = {
            "from_tax": str(stored_tax),
            "to_tax": str(tax_amount),
            "from_net": str(stored_net),
            "to_net": str(net_amount),
        }
        # شبكة أمان أخيرة: الرقم اللي المستخدم شافه جه من تحديث الشاشة، فلو
        # اختلف هنا (كشف تاني اتصرف في نفس اللحظة) لا يمضي الصرف بصمت ولا
        # يتوقف بلا مخرج — يرفض مرة واحدة بالرقمين، والتأكيد يمضي.
        if not confirm_tax_correction:
            from .exceptions import SheetTaxChangedConfirmationRequired

            raise SheetTaxChangedConfirmationRequired(
                (
                    f"ضريبة الكشف اتغيرت من {stored_tax} لـ{tax_amount} بعد ما شفته — "
                    f"الصافي بقى {net_amount} بدل {stored_net}. تأكيد الصرف بالرقم الجديد؟"
                ),
                warnings=[
                    {
                        "reason": "sheet_tax_changed",
                        "message": (
                            f"الضريبة على الوعاء التراكمي حتى تاريخ الصرف: {tax_amount} "
                            f"بدل {stored_tax}، والصافي {net_amount} بدل {stored_net}."
                        ),
                        "from_tax": str(stored_tax),
                        "to_tax": str(tax_amount),
                        "from_net": str(stored_net),
                        "to_net": str(net_amount),
                    }
                ],
            )
        application.rows = rows
        application.tax_amount = tax_amount
        application.net_amount = net_amount
        application.save(update_fields=("rows", "tax_amount", "net_amount"))
    if net_amount <= 0:
        raise ValidationError("صافي الكشف صفر — راجع مبالغ التطبيق قبل الصرف.")
    if component.payable_account_id is None:
        raise ValidationError(
            {"component": f"البند «{component.name_ar}» بلا حساب التزام؛ اربطه من شاشة تعريف البنود قبل الصرف."}
        )
    # فرق الضريبة بين الاعتماد والصرف (الوعاء التراكمي بيتحرك): يُسوّى قيد
    # فرق على الالتزام وحساب الضريبة، فلا يتضخّم المصروف ولا يبقى التزام زائد.
    # المرجع هو الضريبة **المثبتة في قيد الاستحقاق**، لا `application.tax_amount`
    # — فالأخيرة قد تكون كُتبت للتو في فرع تصحيح الضريبة فوق (فتصير القيمة
    # المخزنة هي المحسوبة نفسها ويطلع الفرق صفرًا دائمًا)، وقد يغيّرها
    # `refresh-tax` من الشاشة بعد الاعتماد. الاعتماد هو لحظة الإثبات.
    from accounting.models import JournalLine

    accrued_tax = money(application.tax_amount or Decimal("0"))
    if application.accrual_journal_id:
        accrued_account = _component_tax_payable(application.company)
        if accrued_account is not None:
            posted_tax = JournalLine.objects.filter(
                entry=application.accrual_journal, account=accrued_account
            ).aggregate(total=Sum("credit"))["total"]
            accrued_tax = money(posted_tax or Decimal("0"))
    tax_delta = money(tax_amount - accrued_tax)
    tax_adjustment = None
    if tax_delta != 0:
        tax_account = _component_tax_payable(application.company)
        if tax_account is None:
            raise ValidationError({"component": "حساب ضريبة كسب العمل (بند TAX) غير مربوط — اربطه قبل الصرف."})
        tax_adjustment = post_journal(
            company=application.company,
            entry_date=payment_date or clock_today(),
            description=f"فرق ضريبة كشف {component.name_ar} — {application.period_label}",
            lines=[
                {
                    "account": component.payable_account,
                    "debit": max(tax_delta, Decimal("0")),
                    "credit": max(-tax_delta, Decimal("0")),
                },
                {
                    "account": tax_account,
                    "debit": max(-tax_delta, Decimal("0")),
                    "credit": max(tax_delta, Decimal("0")),
                },
            ],
            source_type="component_application",
            source_id=str(application.pk),
            created_by=actor,
            branch=branch or treasury_account.branch,
        )
    # الخزينة تدفع الصافي مقابل **التزام البند** (لا المصروف): المصروف اتسجل
    # عند الاعتماد مرة واحدة، والصرف هنا يقفل الالتزام فقط.
    transaction = post_treasury_transaction(
        company=application.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=net_amount,
        transaction_date=payment_date or clock_today(),
        description=f"صرف كشف {component.name_ar} — {application.period_label}",
        counterpart_account=component.payable_account,
        created_by=actor,
        branch=branch or treasury_account.branch,
    )
    tax_journal = tax_adjustment
    application.payment_transaction = transaction
    application.payment_reversal_transaction = None
    application.tax_journal = tax_journal
    application.status = "paid"
    application.paid_at = timezone.now()
    application.save(
        update_fields=(
            "payment_transaction",
            "payment_reversal_transaction",
            "tax_journal",
            "status",
            "paid_at",
        )
    )
    log_action(
        user=actor,
        company=application.company,
        action="update",
        resource_type="component_application",
        object_id=application.pk,
        label=f"{component.name_ar} — {application.period_label}",
        details={
            "event": "component_sheet_paid",
            "amount": str(application.total_amount),
            "tax": str(tax_amount),
            "net": str(net_amount),
            "tax_correction": tax_correction,
            "treasury_account": treasury_account.pk,
            "treasury_transaction": transaction.pk,
            "tax_journal": tax_journal.pk if tax_journal is not None else None,
        },
    )
    return application


@transaction.atomic
def cancel_component_application_payment(application_id, *, actor=None, confirm_negative_treasury=None, branch=None):
    """عكس صرف كشف منفصل: حركة الخزينة وقيد الضريبة يُعكسان ويُرجع الكشف «بانتظار الصرف».

    بلا هذا المسار كان أول صرف غلط يقفل الشغل: لا سبيل لإرجاع النقد وإعادة
    الكشف. الحركة تُعكس من مستندها (`from_document=True`) كما يفعل باقي
    المستندات، فلا تُعكس مرتين.
    """
    from accounting.services import reverse_journal
    from treasury.services import post_treasury_transaction

    application = (
        ComponentApplication.objects.select_for_update(of=("self",))
        .select_related("company", "component", "payment_transaction", "tax_journal")
        .get(pk=application_id)
    )
    if application.status != "paid":
        raise ValidationError("الكشف ليس مصروفًا؛ لا شيء يُعكس.")
    transaction = application.payment_transaction
    if transaction is not None and transaction.journal_entry_id is not None:
        # نفس نمط عكس السداد: حركة خزينة مقابلة بالنوع المعاكس هي التي
        # ترحّل القيد وتعدّل الرصيد مرة واحدة، وتُحفظ كحركة عكس حقيقية في
        # `payment_reversal_transaction` بدل الإشارة إلى الحركة الأصلية.
        application.payment_reversal_transaction = post_treasury_transaction(
            company=application.company,
            treasury_account=transaction.treasury_account,
            kind=(
                TreasuryTransaction.Kind.PAYMENT
                if transaction.kind == TreasuryTransaction.Kind.RECEIPT
                else TreasuryTransaction.Kind.RECEIPT
            ),
            amount=transaction.amount,
            transaction_date=clock_today(),
            description=f"عكس صرف كشف مكون {application.component.name_ar} — {application.period_label}",
            counterpart_account=transaction.counterpart_account,
            cost_center=transaction.cost_center,
            created_by=actor,
            confirm_negative_treasury=confirm_negative_treasury,
            branch=transaction.treasury_account.branch,
            journal_source_type="treasury_reversal",
            journal_source_id=str(transaction.pk),
        )
    # قيد الضريبة يُعكس هو الآخر: إرجاع الكشف «بانتظار الصرف» يعني إرجاع
    # الالتزام على 2110 كما كان، وإلا بقي التزام ضريبة على كشف غير مصروف.
    tax_reversal = None
    if application.tax_journal_id and application.tax_journal.status == "POSTED":
        tax_reversal = reverse_journal(
            application.tax_journal,
            created_by=actor,
            confirm_negative_treasury=confirm_negative_treasury,
            _document_reversal=True,
        )
    # الصرف يُعكس والكشف يرجع «معتمد»: قيد الاستحقاق ما زال قائمًا، والالتزام
    # لم يسقط بعكس النقد — يرجع «مُطبَّق» فقط بإلغاء الاعتماد نفسه.
    application.status = "approved" if application.accrual_journal_id else "applied"
    application.paid_at = None
    application.save(update_fields=("payment_reversal_transaction", "status", "paid_at"))
    log_action(
        user=actor,
        company=application.company,
        action="reverse",
        resource_type="component_application",
        object_id=application.pk,
        label=f"{application.component.name_ar} — {application.period_label}",
        details={
            "event": "component_sheet_payment_reversed",
            "amount": str(application.total_amount),
            "tax_reversal": tax_reversal.pk if tax_reversal is not None else None,
            "treasury_transaction": transaction.pk if transaction is not None else None,
        },
    )
    return application


# --- 7) تسوية نهاية الخدمة المسجلة ------------------------------------------


@transaction.atomic
def cancel_loan_disbursement(loan, *, actor=None, confirm_negative_treasury=None):
    """إلغاء صرف سلفة موظف: عكس حركة الخزينة وقيدها وإلغاء الأقساط.

    السلفة المصروفة كانت بلا مسار إلغاء: حركة الصرف تُعكس من شاشة
    الخزينة فترد النقد ويبقى المستند نشطًا بمستحق قائم ومربوطًا بحركة
    معكوسة، وإعادة صرفه مرفوضة («تم صرف هذه السلفة من قبل») — فلا سبيل
    لإصلاح خطأ صرف. هنا يُعكس الصرف من مستنده نفسه: القيد وحركة الخزينة
    وأقساطه (تُوسم ملغاة وتبقى في السجل) والحالة معًا.

    لا تُلغى سلفة بدأ خصمها: قسط مسدد جزئيًا أو كليًا (أو مربوط بدورة
    مرتبات) يعني أن المرتب خُصم فعلًا، فإلغاء السلفة يمحو دينًا خُصم من
    أجر الموظف. تُسوّى في هذه الحالة بالمسار العادي (سداد/تسوية).

    سلفة عُكست حركتها من قبل من شاشة الخزينة (قبل منع ذلك) النقد رجع
    وقيدها انعكس فعلًا: يُكمل الإلغاء بلا عكس ثانٍ — يوسم الأقساط ملغاة
    ويغلق السلفة، فلا تبقى معلقة بمستحق قائم وحالة نشطة.
    """
    from treasury.services import reverse_treasury_transaction

    from .models import EmployeeLoan, LoanInstallment

    loan = EmployeeLoan.objects.select_for_update().select_related("employee").get(pk=loan.pk)
    if loan.status == EmployeeLoan.Status.CANCELLED:
        raise ValidationError("هذه السلفة ملغاة بالفعل.")
    if loan.status == EmployeeLoan.Status.SETTLED:
        raise ValidationError("هذه السلفة مسددة بالكامل — لا تُلغى.")
    if loan.disbursement_transaction_id is None:
        raise ValidationError("هذه السلفة لم تُصرف — احذفها بدل إلغاء الصرف.")
    # القسط الملغى ليس خصمًا: يُستثنى صراحة، وإلا عدّه الحارس خصمًا وقفل
    # الإلغاء على سلفة أقساطها موسومة ملغاة.
    deducted = (
        LoanInstallment.objects.filter(loan=loan)
        .exclude(status=LoanInstallment.Status.CANCELLED)
        .exclude(paid_amount=0, payroll_cycle__isnull=True, status=LoanInstallment.Status.DUE)
    )
    if deducted.exists():
        raise ValidationError(
            "لا يمكن إلغاء صرف سلفة بدأ خصم أقساطها — سُوِّ السلفة بالمسار العادي (سداد/تسوية) بدل إلغاء الصرف."
        )
    disbursement = loan.disbursement_transaction
    entry = disbursement.journal_entry if disbursement.journal_entry_id else None
    # نفس شرطي reverse_treasury_transaction: قيد غير مرحّل أو قيد عكس قائم
    # يعني أن النقد رجع بالفعل، فلا عكس ثانٍ.
    already_reversed = entry is None or entry.status != "POSTED"
    if not already_reversed:
        already_reversed = JournalEntry.objects.filter(
            company=loan.company, source_type="treasury_reversal", source_id=str(disbursement.pk)
        ).exists()
    if not already_reversed:
        reverse_treasury_transaction(
            disbursement,
            created_by=actor,
            confirm_negative_treasury=confirm_negative_treasury,
            from_document=True,
        )
    # الأقساط تُوسم ملغاة ولا تُمسح: المحاسب لازم يشوف أن السلفة كان لها
    # خطة سداد أُلغيت مع الصرف. استعلامات الخصم تقرأ DUE/PARTIAL وحدها،
    # فالقسط الملغى لا يُخصم ولا يدخل في الرصيد.
    LoanInstallment.objects.filter(loan=loan).update(status=LoanInstallment.Status.CANCELLED)
    loan.status = EmployeeLoan.Status.CANCELLED
    loan.outstanding_balance = Decimal("0")
    loan.save(update_fields=["status", "outstanding_balance"])
    log_action(
        user=actor,
        company=loan.company,
        action="cancel",
        resource_type="employee_loan",
        object_id=loan.pk,
        label=f"إلغاء صرف سلفة {loan.reference}",
        details={
            "principal": str(loan.principal),
            "employee": loan.employee_id,
            "treasury_reversal": "already_reversed" if already_reversed else "reversed",
        },
    )
    assert_loan_consistent(loan)
    return loan


def _first_of_next_month(on_date):
    if on_date.month == 12:
        return date(on_date.year + 1, 1, 1)
    return date(on_date.year, on_date.month + 1, 1)


@transaction.atomic
def change_installment_amount(loan, *, new_amount, effective_from=None, reason=None, actor=None):
    """تعديل قيمة القسط الشهري — يسري من الشهر التالي لا بأثر رجعي.

    الأقساط التي مضت تبقى كما حُسبت، والباقي (الرصيد المستحق كله) يُوزَّع
    على الأقساط غير المسددة من تاريخ السريان بقيمته الجديدة، وآخر قسط
    يأخذ الباقي بالضبط فلا ينزل قسط أكبر من الرصيد.
    """
    loan = _locked_loan(loan)
    if loan.status == EmployeeLoan.Status.CANCELLED:
        raise ValidationError("هذه السلفة ملغاة؛ لا يُعدَّل قسطها.")
    if loan.status == EmployeeLoan.Status.SETTLED or money(loan.outstanding_balance) <= 0:
        raise ValidationError("هذه السلفة مسددة بالكامل؛ لا أقساط تُعدَّل.")
    if loan.disbursement_transaction_id is None:
        raise ValidationError("هذه السلفة لم تُصرف بعد؛ لا أقساط بعد.")
    new_amount = money(new_amount)
    if new_amount <= 0:
        raise ValidationError("قيمة القسط الجديدة يجب أن تكون أكبر من صفر.")
    first_next = _first_of_next_month(clock_today())
    if effective_from in (None, ""):
        effective_from = first_next
    else:
        # تاريخ السريان حدث مجدول لا واقع: المقترح من البرنامج نفسه (أول
        # الشهر القادم) في المستقبل دائمًا، فيُقبل كما يُقترح.
        effective_from = _loan_date(effective_from, "تاريخ سريان التعديل", allow_future=True)
        if effective_from < first_next:
            raise ValidationError(f"التعديل يسري من الشهر التالي ({first_next}) لا بأثر رجعي؛ لا يُعاد حساب أقساط مضت.")
    unpaid = list(
        loan.installments.select_for_update()
        .filter(status__in=(LoanInstallment.Status.DUE, LoanInstallment.Status.PARTIAL))
        .filter(due_date__gte=effective_from)
        .order_by("due_date", "id")
    )
    if not unpaid:
        raise ValidationError(
            f"لا أقساط غير مسددة تستحق من {effective_from}؛ لا شيء يُعاد جدولته. سدّد السلفة مباشرة بدل تعديل القسط."
        )
    # الأساس هو رصيد السلفة نفسه لا مجموع الأقساط: الحارس يضمن تطابقهما،
    # ولو اختلفا (بيانات قديمة) نرفض بدل ما نوزّع رقمًا مخالفًا للرصيد.
    assert_loan_consistent(loan)
    remaining = money(sum((money(item.effective_amount - item.paid_amount) for item in unpaid), Decimal("0")))
    if remaining <= 0:
        raise ValidationError("لا رصيد متبقٍ على الأقساط القادمة.")
    if remaining > money(loan.outstanding_balance):
        raise ValidationError(
            f"مجموع الأقساط القادمة ({remaining}) أكبر من رصيد السلفة ({money(loan.outstanding_balance)}) — "
            "راجع تعديلات الأقساط قبل إعادة الجدولة."
        )
    if money(new_amount * (len(unpaid) - 1)) >= remaining:
        raise ValidationError(
            f"قيمة القسط الجديدة ({new_amount}) تُنهي السلفة قبل آخر قسط — الرصيد الباقي على {len(unpaid)} قسطًا {remaining}. "
            "اخفض القسط أو سدّد الباقي بسداد مباشر."
        )
    changes = []
    cleared_overrides = []
    for index, installment in enumerate(unpaid):
        target = remaining - money(new_amount * (len(unpaid) - 1)) if index == len(unpaid) - 1 else new_amount
        if installment.override_amount is not None:
            # مسح استثناء دورة قديم حدث فعلي: يُسجَّل بقيمته ومن فعله ومتى،
            # لا يُمحى بصمت.
            cleared_overrides.append(
                {
                    "installment": installment.pk,
                    "override_amount": str(installment.override_amount),
                    "override_reason": installment.override_reason,
                    "override_by": installment.override_by_id,
                    "override_at": str(installment.override_at) if installment.override_at else None,
                }
            )
        if money(installment.amount) != target:
            changes.append({"installment": installment.pk, "from": str(installment.amount), "to": str(target)})
            installment.amount = target
            # تعديل الجدول يلغي استثناء دورة قديم على نفس القسط.
            installment.override_amount = None
            installment.override_reason = ""
            installment.override_by = None
            installment.override_at = None
            installment.save(
                update_fields=("amount", "override_amount", "override_reason", "override_by", "override_at")
            )
    # رأس السلفة يتبع الخطة: قيمة القسط في بطاقة السلفة هي نفسها قيمة
    # الجدول. بلا هذا كان التعديل يغيّر الأقساط (١٠٠٠ ← ٩٠٠) ويترك
    # `installment_amount` على ١٠٠٠، فتظهر البطاقة رقمًا والجدول رقمًا آخر.
    # قسط واحد متبقٍّ لا يُجدول (يأخذ الباقي كله)، فرأس السلفة يبقى قيمته.
    header_amount = new_amount if len(unpaid) > 1 else money(unpaid[0].amount)
    previous_header_amount = money(loan.installment_amount)
    if previous_header_amount != header_amount:
        loan.installment_amount = header_amount
        loan.save(update_fields=("installment_amount",))
    log_action(
        user=actor,
        company=loan.company,
        action="update",
        resource_type="employee_loan",
        object_id=loan.pk,
        label=f"تعديل قسط سلفة {loan.reference}",
        details={
            "event": "loan_installment_amount_changed",
            "new_amount": str(new_amount),
            "header_amount": str(header_amount),
            "previous_header_amount": str(previous_header_amount),
            "effective_from": str(effective_from),
            "reason": (reason or "").strip(),
            "remaining_balance": str(remaining),
            "changes": changes,
            "cleared_overrides": cleared_overrides,
            "actor": getattr(actor, "pk", None),
        },
    )
    assert_loan_consistent(loan)
    return loan


@transaction.atomic
def set_installment_override(loan, *, installment, amount, reason=None, actor=None):
    """تعديل قسط **دورة واحدة** فقط («هدفع الشهر دا كذا»).

    «الدورة الواحدة» تعني أن الأقساط الوسطى لا تتغيّر، **لا** أن الفرق
    يضيع: الفرق بين المبلغ المجدول والمبلغ الجديد يُنقل إلى آخر قسط غير
    مسدد في الجدول (وإن كان المستهدف هو الأخير، فالذي قبله)، حتى يبقى
    مجموع (المسدد + المتبقي على كل الأقساط) = أصل السلفة في أي لحظة.
    بلا هذا كان override ٤٬٠٠٠ على قسطين ١٠٬٠٠٠+١٠٬٠٠٠ يترك ٦٬٠٠٠ بلا
    قسط يحملها، فيسدّد الموظف ١٦٬٠٠٠ وتُقفل السلفة وسجل الأقساط لا يفسّر
    التحصيل.

    النقل على القسط الأخير تحديدًا لأن توليد الجدول نفسه يضع الفروق عليه
    (`last_installment = principal − amount×(count−1)`)، فلا قاعدة جديدة.
    السقف هو الرصيد الباقي — أي مبلغ أكبر يُرفض ويُعرض الباقي، فلا رصيد
    سالب ولا مبلغ زيادة يُرحَّل.
    """
    loan = _locked_loan(loan)
    if loan.status == EmployeeLoan.Status.CANCELLED:
        raise ValidationError("هذه السلفة ملغاة؛ لا يُعدَّل قسطها.")
    if loan.status == EmployeeLoan.Status.SETTLED or money(loan.outstanding_balance) <= 0:
        raise ValidationError("هذه السلفة مسددة بالكامل؛ لا أقساط تُعدَّل.")
    target = loan.installments.select_for_update().filter(pk=getattr(installment, "pk", installment)).first()
    if target is None:
        raise ValidationError("القسط غير موجود على هذه السلفة.")
    if target.status == LoanInstallment.Status.PAID:
        raise ValidationError("هذا القسط مسدد بالفعل؛ لا يُعدَّل.")
    if target.status == LoanInstallment.Status.CANCELLED:
        raise ValidationError("هذا القسط ملغى.")
    amount = money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ القسط لهذه الدورة يجب أن يكون أكبر من صفر.")
    outstanding = money(loan.outstanding_balance)
    if amount > outstanding:
        raise ValidationError(
            f"مبلغ القسط ({amount}) أكبر من الرصيد الباقي من السلفة ({outstanding}). أدخل مبلغًا لا يزيد عن الباقي."
        )
    previous = target.override_amount
    baseline = money(previous if previous is not None else target.amount)
    target.override_amount = amount
    target.override_reason = (reason or "").strip()[:255]
    target.override_by = actor
    target.override_at = timezone.now()
    target.save(update_fields=("override_amount", "override_reason", "override_by", "override_at"))
    # نقل الفرق لآخر قسط غير مسدد (غير المستهدف) — القاعدة في الـdocstring.
    delta = money(baseline - amount)
    if delta:
        receivers = list(
            loan.installments.select_for_update()
            .exclude(pk=target.pk)
            .exclude(status__in=(LoanInstallment.Status.PAID, LoanInstallment.Status.CANCELLED))
            .order_by("-due_date", "-id")
        )
        for receiver in receivers:
            if not delta:
                break
            room = money(Decimal(str(receiver.amount)) - Decimal("0.01"))
            moved = min(abs(delta), room) if delta > 0 else abs(delta)
            if moved <= 0:
                continue
            receiver.amount = money(Decimal(str(receiver.amount)) + (moved if delta > 0 else -moved))
            receiver.save(update_fields=("amount",))
            delta = money(delta - moved) if delta > 0 else money(delta + moved)
        if delta:
            raise ValidationError(
                "لا يوجد قسط غير مسدد يستوعب الفرق بين المبلغ المجدول والمبلغ الجديد؛ "
                "عدّل المبلغ بما يحفظ مجموع الأقساط = أصل السلفة."
            )
    log_action(
        user=actor,
        company=loan.company,
        action="update",
        resource_type="employee_loan",
        object_id=loan.pk,
        label=f"تعديل قسط دورة واحدة — سلفة {loan.reference}",
        details={
            "event": "loan_installment_override",
            "installment": target.pk,
            "due_date": str(target.due_date),
            "schedule_amount": str(target.amount),
            "previous_override": str(previous) if previous is not None else None,
            "override_amount": str(amount),
            "remaining_balance": str(outstanding),
            "reason": target.override_reason,
        },
    )
    assert_loan_consistent(target.loan)
    return target


def assert_loan_consistent(loan):
    """حارس التطابق: مجموع ما تبقى على الأقساط = رصيد السلفة.

    كل عملية على السلفة (صرف، سداد، خصم مرتب، تسوية نهاية خدمة، عكس أي
    منها، تعديل قسط أو override، إلغاء) لازم تنتهي والقاعدة دي محققة:
    `Σ(effective_amount − paid_amount) == outstanding_balance`. أي فرق يعني
    أن جزءًا من أصل السلفة بلا قسط يحمله (أو العكس) — وهو النوع اللي كان
    بيخلي الموظف يسدد السلفة وتفضل الأقساط غير مفسِّرة للتحصيل.
    """
    from decimal import Decimal as _Decimal

    total = _Decimal("0")
    for installment in loan.installments.exclude(status=LoanInstallment.Status.CANCELLED):
        total += _Decimal(str(installment.effective_amount or 0)) - _Decimal(str(installment.paid_amount or 0))
    outstanding = _Decimal(str(loan.outstanding_balance or 0))
    if money(total) != money(outstanding):
        raise ValidationError(
            f"سلفة {loan.reference}: رصيد السلفة {money(outstanding)} ومجموع الأقساط {money(total)}، "
            f"الفرق {money(outstanding - total)} — راجع تعديلات الأقساط (override أو تغيير المبلغ) "
            "قبل أي عملية جديدة."
        )


def _locked_loan(loan):
    # of=("self",): القفل على صف السلفة وحده — select_for_update مع
    # select_related على علاقة قابلة للفراغ (الموظف/الشركة) يرفضه
    # PostgreSQL: «FOR UPDATE cannot be applied to the nullable side of an
    # outer join».
    return EmployeeLoan.objects.select_for_update(of=("self",)).select_related("company", "employee").get(pk=loan.pk)


def _loan_date(value, label, *, allow_future=False):
    """تاريخ حدث على السلفة: اليوم إن غاب، ويُرفض المستقبل افتراضيًا.

    ``allow_future`` لحقول **السريان** وحدها (تاريخ سريان تعديل القسط):
    قيمتها الصحيحة بطبيعتها الشهر القادم — أي تاريخ في المستقبل — وليست
    حدثًا وقع. بحارس المستقبل كان التاريخ الذي يقترحه البرنامج نفسه
    (أول الشهر القادم) يُرفض لو أرسله العميل، فيفشل أي شاشة تعرض المقترح
    وتُرسله، بينما الإرسال بلا تاريخ يمرّ (كان يضع نفس القيمة داخليًا).
    """
    if value in (None, ""):
        return clock_today()
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value)
        except ValueError:
            raise ValidationError(f"{label} غير صحيح.") from None
    elif hasattr(value, "date") and not isinstance(value, date):
        value = value.date()
    if not allow_future and value > clock_today():
        raise ValidationError(f"{label} ({value}) في المستقبل — لا يُسجَّل حدث لم يقع بعد.")
    return value


@transaction.atomic
def freeze_loan(loan, *, reason=None, frozen_at=None, actor=None):
    """تجميد خصم السلفة من المرتب.

    السلفة تبقى نشطة ورصيدها قائمًا في الدفتر (1150) — المجمَّد هو
    **الخصم من المرتب** وحده: الموظف قد يكون سدّدها خارج المرتب، فلا
    يصح أن يظل المرتب يخصم قسطًا منها.
    """
    loan = _locked_loan(loan)
    if loan.status == EmployeeLoan.Status.CANCELLED:
        raise ValidationError("هذه السلفة ملغاة؛ لا تُجمَّد.")
    if loan.status == EmployeeLoan.Status.SETTLED or money(loan.outstanding_balance) <= 0:
        raise ValidationError("هذه السلفة مسددة بالكامل؛ لا شيء يُجمَّد.")
    if loan.is_frozen:
        raise ValidationError("هذه السلفة مجمّدة بالفعل.")
    if loan.disbursement_transaction_id is None:
        raise ValidationError("هذه السلفة لم تُصرف بعد؛ لا خصم من المرتب حتى تُصرف.")
    frozen_at = _loan_date(frozen_at, "تاريخ التجميد")
    loan.is_frozen = True
    loan.frozen_at = frozen_at
    loan.frozen_reason = (reason or "").strip()[:255]
    loan.unfrozen_at = None
    loan.save(update_fields=("is_frozen", "frozen_at", "frozen_reason", "unfrozen_at"))
    log_action(
        user=actor,
        company=loan.company,
        action="update",
        resource_type="employee_loan",
        object_id=loan.pk,
        label=f"تجميد خصم سلفة {loan.reference}",
        details={
            "event": "loan_frozen",
            "frozen_at": str(frozen_at),
            "reason": loan.frozen_reason,
            "outstanding_balance": str(loan.outstanding_balance),
        },
    )
    assert_loan_consistent(loan)
    return loan


@transaction.atomic
def unfreeze_loan(loan, *, unfrozen_at=None, actor=None):
    """فك تجميد الخصم: يعود من الشهر التالي بلا أثر رجعي.

    أقساط فترة التجميد لم تُخصم، ولو رجعت الخصم في نفس شهر فك التجميد
    لخصم المرتب أقساط شهور مضت كلها مرة واحدة (رجعي فعليًا). لذلك
    تُعاد جدولة الأقساط غير المسددة: قسط واحد كل شهر يبدأ من أول الشهر
    التالي، ولا يُقدَّم قسط عن تاريخه الأصلي — فيبقى المبلغ والعدد كما
    هما ويمتد الجدول بقدر فترة التجميد.
    """
    loan = _locked_loan(loan)
    if not loan.is_frozen:
        raise ValidationError("هذه السلفة غير مجمّدة.")
    unfrozen_at = _loan_date(unfrozen_at, "تاريخ فك التجميد")
    if loan.frozen_at is not None and unfrozen_at < loan.frozen_at:
        raise ValidationError(f"تاريخ فك التجميد ({unfrozen_at}) يسبق تاريخ التجميد ({loan.frozen_at}).")
    resume_from = date(
        unfrozen_at.year + (1 if unfrozen_at.month == 12 else 0),
        1 if unfrozen_at.month == 12 else unfrozen_at.month + 1,
        1,
    )
    rescheduled = []
    installments = list(
        loan.installments.select_for_update()
        .filter(status__in=(LoanInstallment.Status.DUE, LoanInstallment.Status.PARTIAL))
        .order_by("due_date", "id")
    )
    for index, installment in enumerate(installments):
        target = _add_months_clamped(resume_from, index)
        if target > installment.due_date:
            rescheduled.append({"installment": installment.pk, "from": str(installment.due_date), "to": str(target)})
            installment.due_date = target
            installment.save(update_fields=("due_date",))
    loan.is_frozen = False
    loan.unfrozen_at = unfrozen_at
    loan.save(update_fields=("is_frozen", "unfrozen_at"))
    log_action(
        user=actor,
        company=loan.company,
        action="update",
        resource_type="employee_loan",
        object_id=loan.pk,
        label=f"فك تجميد خصم سلفة {loan.reference}",
        details={
            "event": "loan_unfrozen",
            "unfrozen_at": str(unfrozen_at),
            "resume_from": str(resume_from),
            "rescheduled": rescheduled,
        },
    )
    assert_loan_consistent(loan)
    return loan


@transaction.atomic
def record_loan_repayment(
    loan,
    *,
    treasury_account,
    amount,
    payment_date=None,
    notes=None,
    actor=None,
    branch=None,
    confirm_negative_treasury=None,
):
    """سداد مباشر لسلفة من الخزينة/البنك خارج المرتب.

    قبض يقفل جزءًا من رصيد السلفة (1150) لا إيرادًا: مدين الخزينة /
    دائن حساب السلفة. يُوزَّع على الأقساط الأقدم فالأحدث، ويغلق السلفة
    عند صفر الرصيد فلا يخصمها المرتب بعد ذلك.
    """
    loan = _locked_loan(loan)
    if loan.status == EmployeeLoan.Status.CANCELLED:
        raise ValidationError("هذه السلفة ملغاة؛ لا يُسجَّل لها سداد.")
    if loan.disbursement_transaction_id is None:
        raise ValidationError("هذه السلفة لم تُصرف بعد؛ لا رصيد يُسدَّد.")
    outstanding = money(loan.outstanding_balance)
    if outstanding <= 0:
        raise ValidationError("هذه السلفة مسددة بالكامل.")
    amount = money(amount)
    if amount <= 0:
        raise ValidationError("مبلغ السداد يجب أن يكون أكبر من صفر.")
    if amount > outstanding:
        raise ValidationError(
            f"مبلغ السداد ({amount}) أكبر من الرصيد المستحق ({outstanding})؛ سجّل السداد بالرصيد المتبقي فقط."
        )
    payment_date = _loan_date(payment_date, "تاريخ السداد")
    if payment_date < loan.issue_date:
        raise ValidationError("تاريخ السداد يسبق تاريخ إصدار السلفة.")
    _assert_branch_scope(branch, employee=loan.employee, treasury_account=treasury_account)
    accounts = _payroll_accounts(loan.company)
    receivable = loan.receivable_account or accounts["loan_receivable"]
    txn = post_treasury_transaction(
        company=loan.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=amount,
        transaction_date=payment_date,
        description=f"سداد سلفة {loan.reference} — {loan.employee.full_name_ar}",
        counterpart_account=receivable,
        created_by=actor,
        confirm_negative_treasury=confirm_negative_treasury,
        branch=loan.employee.branch_id and loan.employee.branch or treasury_account.branch,
    )
    remaining = amount
    allocation = []
    for installment in (
        loan.installments.select_for_update()
        .filter(status__in=(LoanInstallment.Status.DUE, LoanInstallment.Status.PARTIAL))
        .order_by("due_date", "id")
    ):
        if remaining <= 0:
            break
        left = money(installment.effective_amount - installment.paid_amount)
        if left <= 0:
            continue
        take = min(left, remaining)
        installment.paid_amount = money(installment.paid_amount + take)
        if installment.paid_amount >= installment.effective_amount:
            installment.status = LoanInstallment.Status.PAID
            installment.paid_date = payment_date
        else:
            installment.status = LoanInstallment.Status.PARTIAL
        installment.save(update_fields=("paid_amount", "status", "paid_date"))
        allocation.append({"installment_id": installment.pk, "amount": str(take)})
        remaining = money(remaining - take)
    # حارس التخصيص: كل جنيه دخل الخزينة لازم يقابل قسطًا. بلا هذا كان
    # المبلغ الزائد عن الأقساط المتبقية يُخصم من الرصيد ويُرحَّل كقبض بلا
    # قسط يحمله، فيظهر رصيد سلفة أقل من مجموع أقساطها بلا خطأ ولا تحذير.
    allocated = money(sum((Decimal(str(item["amount"])) for item in allocation), Decimal("0")))
    if allocated != money(amount):
        raise ValidationError(
            f"المبلغ المخصص للأقساط ({allocated}) لا يساوي مبلغ السداد ({money(amount)}) — "
            "راجع الأقساط المتبقية على السلفة قبل تسجيل السداد."
        )
    repayment = LoanRepayment.objects.create(
        loan=loan,
        amount=amount,
        payment_date=payment_date,
        treasury_transaction=txn,
        notes=(notes or "").strip()[:255],
        allocation=allocation,
        created_by=actor,
    )
    loan.outstanding_balance = money(max(Decimal("0"), outstanding - amount))
    if loan.outstanding_balance == 0:
        loan.status = EmployeeLoan.Status.SETTLED
    loan.save(update_fields=("outstanding_balance", "status"))
    log_action(
        user=actor,
        company=loan.company,
        action="update",
        resource_type="employee_loan",
        object_id=loan.pk,
        label=f"سداد سلفة {loan.reference}",
        details={
            "event": "loan_repaid",
            "amount": str(amount),
            "payment_date": str(payment_date),
            "treasury_transaction": txn.pk,
            "outstanding_balance": str(loan.outstanding_balance),
            "status": loan.status,
            "allocation": allocation,
        },
    )
    assert_loan_consistent(loan)
    return repayment


@transaction.atomic
def reverse_loan_repayment(repayment, *, actor=None, confirm_negative_treasury=None):
    """عكس سداد مباشر: الحركة والقيد والأقساط والرصيد معًا."""
    from treasury.services import post_treasury_transaction

    repayment = (
        LoanRepayment.objects.select_for_update(of=("self",))
        .select_related("loan", "treasury_transaction")
        .get(pk=repayment.pk)
    )
    if repayment.reversed_at is not None:
        raise ValidationError("هذا السداد معكوس بالفعل.")
    loan = _locked_loan(repayment.loan)
    txn = repayment.treasury_transaction
    reversal = None
    if txn is not None and txn.journal_entry_id is not None:
        # عكس السداد = **حركة خزينة مقابلة** بالنوع المعاكس، بنفس نمط
        # contracting/accruals: هي التي ترحّل قيدها وتعدّل الرصيد مرة واحدة،
        # وتُحفظ في `reversal_transaction` كحركة عكس حقيقية (قبلها كان
        # الحقل يحمل الحركة الأصلية، فلم يكن للسداد المعكوس أي صف في سجل
        # الخزينة وتقارير الأنواع تفقده). مسار `reverse_journal` يعدّل
        # الرصيد أيضًا، فالخلط بين المسارين يخصم المبلغ مرتين.
        reversal = post_treasury_transaction(
            company=loan.company,
            treasury_account=txn.treasury_account,
            kind=(
                TreasuryTransaction.Kind.PAYMENT
                if txn.kind == TreasuryTransaction.Kind.RECEIPT
                else TreasuryTransaction.Kind.RECEIPT
            ),
            amount=txn.amount,
            transaction_date=clock_today(),
            description=f"عكس سداد سلفة {loan.reference} — {loan.employee.full_name_ar}",
            counterpart_account=txn.counterpart_account,
            cost_center=txn.cost_center,
            created_by=actor,
            confirm_negative_treasury=confirm_negative_treasury,
            branch=loan.employee.branch_id and loan.employee.branch or txn.treasury_account.branch,
            # وسم قيد الحركة المقابلة كمصدر عكس للحركة الأصلية: كل الحُرّاس
            # في النظام (بما فيها منع العكس المكرر في مسارات hr وخزينة)
            # بيدوّروا على قيد بهذا الوسم، فبدونه يظنون الحركة غير معكوسة.
            journal_source_type="treasury_reversal",
            journal_source_id=str(txn.pk),
        )
    for item in repayment.allocation or []:
        installment = loan.installments.select_for_update().filter(pk=item.get("installment_id")).first()
        if installment is None:
            continue
        installment.paid_amount = money(
            max(Decimal("0"), installment.paid_amount - Decimal(str(item.get("amount") or 0)))
        )
        if installment.paid_amount >= installment.effective_amount:
            installment.status = LoanInstallment.Status.PAID
        elif installment.paid_amount == 0:
            installment.status = LoanInstallment.Status.DUE
            installment.paid_date = None
        else:
            installment.status = LoanInstallment.Status.PARTIAL
            installment.paid_date = None
        installment.save(update_fields=("paid_amount", "status", "paid_date"))
    loan.outstanding_balance = money(loan.outstanding_balance + repayment.amount)
    if loan.status == EmployeeLoan.Status.SETTLED and loan.outstanding_balance > 0:
        loan.status = EmployeeLoan.Status.ACTIVE
    loan.save(update_fields=("outstanding_balance", "status"))
    repayment.reversed_at = timezone.now()
    repayment.reversal_transaction = reversal
    repayment.save(update_fields=("reversed_at", "reversal_transaction"))
    log_action(
        user=actor,
        company=loan.company,
        action="reverse",
        resource_type="employee_loan",
        object_id=loan.pk,
        label=f"عكس سداد سلفة {loan.reference}",
        details={
            "event": "loan_repayment_reversed",
            "repayment": repayment.pk,
            "amount": str(repayment.amount),
            "treasury_transaction": txn.pk if txn is not None else None,
            "outstanding_balance": str(loan.outstanding_balance),
        },
    )
    assert_loan_consistent(loan)
    return repayment


def _posted_unpaid_loan_cycle(employee):
    """أول دورة مرتبات مرحّلة ولم تُصرف فيها خصم قسط سلفة للموظف — أو None.

    القسط مُرحّل على 1150 ولم يُصرف بعد؛ تسوية نهاية خدمة تخصمه مرة
    ثانية وتترك القسط على حاله، ثم يرفض الصرف/الترحيل لعدم التطابق.
    """
    line = (
        PayrollResultLine.objects.filter(
            result__employee=employee,
            code_snapshot__startswith="LOAN-",
            display_only=False,
            result__cycle__status=PayrollCycle.Status.POSTED,
        )
        .select_related("result__cycle")
        .order_by("result__cycle__period_start", "result__cycle_id")
        .first()
    )
    return line.result.cycle if line else None


def _assert_no_posted_unpaid_loan(employee):
    """يرفض نهاية الخدمة ما دام قسط سلفة مُرحّلًا في دورة لم تُصرف.

    خصم القسط في التسوية قبل صرف الدورة يخصمه مرتين في 1150 (ترحيل
    المرتبات ثم التسوية)، ثم يرفض الصرف أو الترحيل لعدم تطابق الأرصدة.
    """
    unpaid_cycle = _posted_unpaid_loan_cycle(employee)
    if unpaid_cycle is not None:
        raise ValidationError(
            f"قسط سلفة الموظف مُرحّل في دورة مرتبات {unpaid_cycle.pk} "
            f"({unpaid_cycle.period_start} — {unpaid_cycle.period_end}) لم تُصرف بعد؛ "
            "اصرف الدورة أو اعكس ترحيلها قبل تسوية نهاية الخدمة، وإلا خُصم القسط مرتين."
        )


_EOS_UNSET = object()


def has_pending_payroll_loan_deduction(employee):
    """HR-03: قسط سلفة مرحّل في دورة غير مصروفة — الفحص بلا رفع.

    ترحيل الدورة يقيّد الأقساط في حساب السلفة قبل الصرف، فلا تُصفّى مرة
    ثانية في نهاية الخدمة: التصفية المزدوجة تُخرج 1150 دائنًا وتترك الدورة
    غير قابلة للصرف (القسط صار «مدفوعًا» في نظر مسار الصرف)."""
    return PayrollCycle.objects.filter(
        company=employee.company,
        status=PayrollCycle.Status.POSTED,
        results__employee=employee,
        results__lines__code_snapshot__startswith="LOAN-",
    ).exists()


def assert_no_pending_payroll_loan_deduction(employee):
    """نفس فحص has_pending_payroll_loan_deduction، لكنه يمنع الإنشاء."""
    if has_pending_payroll_loan_deduction(employee):
        raise ValidationError(
            "للموظف قسط سلفة في دورة مرتبات مرحّلة غير مصروفة؛ اصرف الدورة أو اعكس ترحيلها قبل تسوية نهاية الخدمة."
        )


# مخصص الإجازات: حسابان **مربوطان** في إعدادات المحاسبة — لا يُنشئهما
# البرنامج ولا يفترض كودهما (قاعدة المالك: الحسابات تأتي من الربط، والنظام
# لا يكتب في شجرة الشركة). غياب الربط يوقف الترحيل برسالة تسمّي الحساب
# الناقص وطريق إصلاحه.
# الفصل بالحساب لا بالوسم النصي: تقرير يقرأ «مصروفات مستحقة» كسطر واحد كان
# يُظهر المخصص جوّه المستحقات بلا تمييز، وأي قيد يدوي فيه الوسم كان يُلوّث
# رصيد المخصص. الوسم باقٍ في البيان لربط السطر بالموظف (المخصص يُقاس لكل
# موظف على حدة).
LEAVE_PROVISION_ACCOUNT_KEY = "leave_provision_account"
LEAVE_PROVISION_EXPENSE_ACCOUNT_KEY = "leave_provision_expense_account"


def optional_leave_provision_accounts(company):
    """حسابا المخصص إن كانا مربوطين، أو (None, None) بلا خطأ.

    مسار نهاية الخدمة لا يجب أن يسقط لأن المخصص غير مربوط: شركة بلا ربط
    لا مخصص مرحّل لها أصلًا (الترحيل نفسه يرفض بلا ربط)، فبدل الإجازة
    يُحمَّل على مصروف المرتبات مباشرة.
    """
    from accounting.services import accounting_settings

    if accounting_settings(company).leave_provision_account_id is None:
        return None, None
    return leave_provision_accounts(company)


def leave_provision_accounts(company):
    """حسابا مخصص الإجازات المربوطان — خطأ يسمّي الناقص إن لم يُربطا."""
    from accounting.services import linked_account

    return (
        linked_account(company, LEAVE_PROVISION_ACCOUNT_KEY),
        linked_account(company, LEAVE_PROVISION_EXPENSE_ACCOUNT_KEY),
    )


def leave_provision_target(employee, as_of=None):
    """قيمة الإجازات السنوية المتراكمة غير المستخدمة حتى تاريخ، بالمال.

    الاستحقاق المتراكم × أجر اليوم (الأجر الساري ÷ 30) — نفس أساس بدل
    الإجازة في تسوية نهاية الخدمة، فلا يفترق المخصص عن المدفوع فعلًا.
    """
    as_of = as_of or clock_today()
    days = Decimal(str(accumulated_annual_leave(employee, end_date=as_of) or 0))
    # فلاج القص على السياسة: ما يُدفع فعلًا في التسوية هو المتاح بعد سقف
    # الترحيل، لا الاستحقاق الكامل. المخصص الذي يتجاهله يُظهر التزامًا
    # أكبر من المدفوع (فرق دائم على 2125 لا يُغلق).
    policy = leave_policy_for(employee.company, on_date=as_of)
    if getattr(policy, "cap_applies_to_settlement", False) and days > 0:
        available = available_annual_leave_after_cap(employee, as_of)
        days = min(days, max(available, Decimal("0")))
    if days <= 0:
        return money(Decimal("0"))
    salary = Decimal(str(last_wage_for_eos(employee, as_of) or 0))
    return money(salary / Decimal("30") * days)


def employee_leave_provision(employee):
    """رصيد مخصص الإجازات المرحَّل على الموظف (دائن الحساب − مدينه).

    قراءة لا كتابة: شركة بلا ربط للمخصص لا مخصص مرحّل لها (الترحيل نفسه
    يرفض بلا ربط)، فرصيدها صفر. استخدام الدالة الصارمة هنا كان يُسقط
    إقفال السنة وفحص موانع الإقفال لشركة لم تربط المخصص بعد.
    """
    from accounting.models import JournalLine

    account, _expense = optional_leave_provision_accounts(employee.company)
    if account is None:
        return money(Decimal("0"))
    rows = JournalLine.objects.filter(
        entry__company=employee.company,
        entry__status=JournalEntry.Status.POSTED,
        account=account,
        description__contains=f"[LEAVE-EMP-{employee.pk}]",
    ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return money((rows["credit"] or Decimal("0")) - (rows["debit"] or Decimal("0")))


def due_leave_provision(company, as_of):
    """موظفون مخصص إجازاتهم غير مرحَّل حتى التاريخ (الهدف ≠ المرحَّل).

    مانع إقفال: سنة تُقفل والمخصص ناقص تظهر بربح أعلى من حقيقته، وسنة
    تُقفل والمخصص زائد تُظهر ربحًا أقل.
    """
    rows = []
    employees = (
        Employee.objects.filter(company=company, hire_date__lte=as_of)
        .filter(Q(termination_date__isnull=True) | Q(termination_date__gte=as_of))
        .order_by("code")
    )
    for employee in employees:
        target = leave_provision_target(employee, as_of)
        posted = employee_leave_provision(employee)
        delta = money(target - posted)
        if delta == 0:
            continue
        rows.append(
            {
                "employee_code": employee.code,
                "employee_name": employee.full_name_ar,
                "target": str(target),
                "posted": str(posted),
                "delta": str(delta),
            }
        )
    return rows


@transaction.atomic
def post_leave_provision(company, as_of=None, actor=None):
    """ترحيل فرق مخصص الإجازات: مدين مصروف / دائن مخصص، أو العكس عند النقص.

    الفرق لكل موظف = الهدف − الرصيد المرحَّل، فلا يتضاعف المخصص ولا يبقى
    قديمًا. إعادة التشغيل لنفس التاريخ لا تُنشئ قيدًا (الفرق صفر).

    صفوف الموظفين تُقفل قبل حساب الفرق: تشغيلان متزامنان كانا يقرآن رصيدًا
    مرحَّلًا صفرًا معًا فيُرحّلان المخصص مرتين، والثاني يحسب فرقًا على رصيد
    لم يرَه. بالقفل ينتظر الثاني حتى يُثبَّت الأول فيرى الفرق صفرًا.
    """
    as_of = as_of or clock_today()
    # الربط أولًا: بلا حسابين مربوطين لا ترحيل (ولا إنشاء تلقائي في الشجرة).
    liability, expense = leave_provision_accounts(company)
    lines = []
    rows = []
    employees = (
        Employee.objects.select_for_update()
        .filter(company=company, hire_date__lte=as_of)
        .filter(Q(termination_date__isnull=True) | Q(termination_date__gte=as_of))
        .order_by("code")
    )
    for employee in employees:
        target = leave_provision_target(employee, as_of)
        current = employee_leave_provision(employee)
        delta = money(target - current)
        if delta == 0:
            continue
        tag = f"[LEAVE-EMP-{employee.pk}]"
        # إجازات-٦: فرع الموظف على سطريه — قيد بلا فرع كان يختفي من
        # ميزان الفرع وتقاريره رغم أن المصروف مصروف فرع بعينه.
        branch_id = employee.branch_id
        if delta > 0:
            label = f"مخصص إجازات {employee.full_name_ar} {tag} حتى {as_of}"
            lines.append(
                {"account": expense, "debit": delta, "credit": Decimal("0"), "description": label, "branch": branch_id}
            )
            lines.append(
                {
                    "account": liability,
                    "debit": Decimal("0"),
                    "credit": delta,
                    "description": label,
                    "branch": branch_id,
                }
            )
        else:
            amount = money(-delta)
            label = f"تخفيض مخصص إجازات {employee.full_name_ar} {tag} حتى {as_of}"
            lines.append(
                {
                    "account": liability,
                    "debit": amount,
                    "credit": Decimal("0"),
                    "description": label,
                    "branch": branch_id,
                }
            )
            lines.append(
                {"account": expense, "debit": Decimal("0"), "credit": amount, "description": label, "branch": branch_id}
            )
        rows.append(
            {
                "employee_id": employee.pk,
                "employee_code": employee.code,
                "target": str(target),
                "delta": str(delta),
            }
        )
    entry = None
    if lines:
        entry = post_journal(
            company=company,
            entry_date=as_of,
            description=f"مخصص إجازات حتى {as_of}",
            lines=lines,
        )
        log_action(
            user=actor,
            company=company,
            action="post",
            resource_type="leave_provision",
            object_id=entry.pk,
            label=f"مخصص إجازات حتى {as_of}",
            details={"employees": len(rows), "as_of": str(as_of)},
        )
    return {"as_of": str(as_of), "entry_id": entry.pk if entry else None, "rows": rows}


def eos_settlement_snapshot(employee, *, termination_date, reason, unused_leave_days=None, article_85_basis=None):
    """لقطات حساب نهاية الخدمة من مدخلاتها — المصدر الوحيد للمبلغ.

    الإنشاء والتعديل والترحيل كلهم يمرون من هنا، فلا يفترق المبلغ عن
    تاريخ الانتهاء وسببه ورصيد السلف والإجازات."""
    # الأجر الأخير = الأساسي + البدلات الثابتة السارية وقت الانتهاء.
    salary = last_wage_for_eos(employee, termination_date)
    calc = end_of_service_amount(
        employee, end_date=termination_date, salary=salary, reason=reason, article_85_basis=article_85_basis
    )
    if unused_leave_days is None:
        # BUG-013: المتراكم عبر سنوات الخدمة، لا رصيد سنة الإنهاء فقط.
        unused_leave_days = accumulated_annual_leave(employee, end_date=termination_date)
    unused_leave_days = Decimal(str(unused_leave_days))
    if unused_leave_days < 0:
        raise ValidationError("أيام الإجازة غير المستخدمة لا يمكن أن تكون سالبة.")
    # سقف طبيعي: لا يُدفع بدل إجازة أكثر مما استحقه الموظف فعلًا. يوم
    # واحد زائد في الإدخال كان يضاعف المبلغ (10,000 يوم = 3,333,333.33).
    accrued_leave = accumulated_annual_leave(employee, end_date=termination_date)
    if unused_leave_days > accrued_leave:
        raise ValidationError(
            f"أيام الإجازة غير المستخدمة ({unused_leave_days}) تتجاوز الرصيد المتراكم "
            f"للموظف حتى تاريخ الانتهاء ({accrued_leave})؛ راجع الرصيد قبل التسوية."
        )
    unused_leave_amount = money(salary / Decimal("30") * unused_leave_days)
    # HR-14: «المتاح للاستخدام» (بعد سقف الترحيل) بجانب «المستحق المدفوع»
    # (الاستحقاق الكامل). الرقمان مقصودان أن يختلفا؛ عرضهما معًا يمنع
    # المفاجأة عند التسوية. والحقل الاختياري على السياسة يسمح لعميل في
    # بلد يسمح بذلك بتطبيق السقف على المستحق — افتراضيًا مقفول.
    policy = leave_policy_for(employee.company, on_date=termination_date)
    # as_of_date إجباري: بلا تمريره كان period_end يفضل ٣١ ديسمبر فيخصم
    # إجازات معتمدة بعد تاريخ نهاية الخدمة.
    available_leave_days = Decimal(
        str(
            leave_balance(employee, termination_date.year, as_of_date=termination_date)["balances"]["annual"][
                "remaining"
            ]
        )
    )
    if available_leave_days < 0:
        available_leave_days = Decimal("0.00")
    if getattr(policy, "cap_applies_to_settlement", False):
        # السقف يُقارن بالمتراكم بعد سقف الترحيل لا برصيد سنة واحدة.
        capped = min(unused_leave_days, max(available_annual_leave_after_cap(employee, termination_date), Decimal("0")))
        if capped < unused_leave_days:
            unused_leave_days = capped
            unused_leave_amount = money(salary / Decimal("30") * unused_leave_days)
    total_loans = money(
        EmployeeLoan.objects.filter(
            employee=employee, status=EmployeeLoan.Status.ACTIVE, disbursed_at__isnull=False
        ).aggregate(total=Sum("outstanding_balance"))["total"]
        or Decimal("0")
    )
    eos_amount = money(calc["amount"])
    gross_due = money(eos_amount + unused_leave_amount)
    # مقاصة جزئية: الخصم لا يتجاوز المستحقات، والباقي مديونية صريحة.
    loan_deduction = min(total_loans, gross_due) if gross_due > 0 else Decimal("0.00")
    loan_carryover = money(total_loans - loan_deduction)
    return {
        "years_of_service": Decimal(calc["years_of_service"]),
        "months_due": Decimal(calc["months_due"]),
        "salary_snapshot": salary,
        "eos_amount": eos_amount,
        "unused_leave_days": unused_leave_days,
        "available_leave_days": available_leave_days,
        "unused_leave_amount": unused_leave_amount,
        "loan_deduction": loan_deduction,
        "loan_carryover": loan_carryover,
        "net_amount": money(gross_due - loan_deduction),
    }


def preview_eos_settlement(
    employee, *, termination_date, reason="resignation", unused_leave_days=None, article_85_basis=None
):
    """معاينة أرقام تسوية نهاية الخدمة قبل إنشائها — بلا حفظ ولا ترحيل.

    لا تحسب شيئًا من عندها: تنادي eos_settlement_snapshot نفسها التي يبني
    عليها create_eos_settlement، فما تعرضه المعاينة هو ما يُحفظ في المسودة.
    وترجع كذلك ما يمنع الإنشاء الآن (تسوية سابقة، قسط سلفة مرحّل غير
    مصروف) كتحذير لا كخطأ: المعاينة للعرض، والمنع يقع عند الإنشاء.
    """
    snapshot = eos_settlement_snapshot(
        employee,
        termination_date=termination_date,
        reason=reason,
        unused_leave_days=unused_leave_days,
        article_85_basis=article_85_basis,
    )
    warnings = []
    if (
        EndOfServiceSettlement.objects.filter(employee=employee)
        .exclude(status=EndOfServiceSettlement.Status.REVERSED)
        .exists()
    ):
        warnings.append("توجد تسوية نهاية خدمة مسجلة لهذا الموظف من قبل.")
    if has_pending_payroll_loan_deduction(employee):
        warnings.append(
            "للموظف قسط سلفة في دورة مرتبات مرحّلة غير مصروفة؛ اصرف الدورة أو اعكس ترحيلها قبل تسوية نهاية الخدمة."
        )
    return {
        "employee": employee.pk,
        "termination_date": termination_date,
        "reason": reason,
        "snapshot": snapshot,
        "warnings": warnings,
    }


@transaction.atomic
def recalculate_eos_settlement(
    settlement,
    *,
    employee=_EOS_UNSET,
    termination_date=_EOS_UNSET,
    reason=_EOS_UNSET,
    article_85_basis=_EOS_UNSET,
    unused_leave_days=_EOS_UNSET,
):
    """HR-02: أي تغيير في مدخلات المسودة يعيد احتساب المبلغ فورًا."""
    settlement = (
        EndOfServiceSettlement.objects.select_for_update(of=("self",))
        .select_related("company", "employee")
        .get(pk=settlement.pk)
    )
    if settlement.status != EndOfServiceSettlement.Status.DRAFT:
        raise ValidationError("لا تُعدَّل تسوية نهاية الخدمة بعد ترحيلها؛ اعكسها أولًا.")
    employee = settlement.employee if employee is _EOS_UNSET else employee
    termination_date = settlement.termination_date if termination_date is _EOS_UNSET else termination_date
    reason = settlement.reason if reason is _EOS_UNSET else reason
    article_85_basis = settlement.article_85_basis if article_85_basis is _EOS_UNSET else article_85_basis
    leave_days = settlement.unused_leave_days if unused_leave_days is _EOS_UNSET else unused_leave_days
    # الموظف الجديد لازم يتبع شركة التسوية: تغييره لموظف شركة أخرى كان
    # يترك المستند على شركة الموظف القديم ويحتسب له مبلغًا من قواعد أخرى.
    if employee.company_id != settlement.company_id:
        raise ValidationError("موظف تسوية نهاية الخدمة يجب أن يتبع نفس شركة التسوية.")
    assert_no_pending_payroll_loan_deduction(employee)
    snapshot = eos_settlement_snapshot(
        employee,
        termination_date=termination_date,
        reason=reason,
        unused_leave_days=leave_days,
        article_85_basis=article_85_basis,
    )
    settlement.employee = employee
    settlement.termination_date = termination_date
    settlement.reason = reason
    settlement.article_85_basis = article_85_basis or ""
    previous_net = settlement.net_amount
    for field, value in snapshot.items():
        setattr(settlement, field, value)
    settlement.full_clean()
    settlement.save()
    log_action(
        user=None,
        company=settlement.company,
        action="update",
        resource_type="eos_settlement",
        object_id=settlement.pk,
        label=settlement.employee.full_name_ar,
        details={
            "event": "eos_recalculated",
            "net_before": str(previous_net),
            "net_after": str(settlement.net_amount),
            "termination_date": str(settlement.termination_date),
        },
    )
    return settlement


@transaction.atomic
def create_eos_settlement(
    employee,
    *,
    termination_date,
    reason="resignation",
    article_85_basis="",
    unused_leave_days=None,
    expense_account=None,
    notes="",
    actor=None,
    branch=None,
):
    """إنشاء تسوية مسودة بلقطات كاملة — بلا ترحيل ولا صرف ولا إنهاء خدمة بعد."""
    _assert_branch_scope(branch, employee=employee)
    if (
        EndOfServiceSettlement.objects.filter(employee=employee)
        .exclude(status=EndOfServiceSettlement.Status.REVERSED)
        .exists()
    ):
        raise ValidationError("توجد تسوية نهاية خدمة مسجلة لهذا الموظف من قبل.")
    assert_no_pending_payroll_loan_deduction(employee)
    snapshot = eos_settlement_snapshot(
        employee,
        termination_date=termination_date,
        reason=reason,
        unused_leave_days=unused_leave_days,
        article_85_basis=article_85_basis,
    )
    # HR-14: «المتاح للاستخدام» رقم عرض لا حقل في المستند.
    snapshot.pop("available_leave_days", None)
    settlement = EndOfServiceSettlement(
        company=employee.company,
        employee=employee,
        termination_date=termination_date,
        reason=reason,
        article_85_basis=article_85_basis,
        expense_account=expense_account,
        notes=notes,
        created_by=actor,
        **snapshot,
    )
    # القيد الفريد `uq_hr_eos_employee_active` هو الحارس الأخير: طلبان
    # متزامنان يعدّيان فحص «توجد تسوية» معًا فيرفض القيد الثاني. نُعيد
    # الرسالة العربية نفسها بدل نص القيد الخام. savepoint حتى لا يُفسد
    # الخطأ المعاملة الأم.
    try:
        with transaction.atomic():
            settlement.save()
    except IntegrityError:
        raise ValidationError("توجد تسوية نهاية خدمة مسجلة لهذا الموظف من قبل.") from None
    log_action(
        user=actor,
        company=settlement.company,
        action="create",
        resource_type="eos_settlement",
        object_id=settlement.pk,
        label=settlement.employee.full_name_ar,
        details={
            "termination_date": str(termination_date),
            "reason": settlement.reason,
            "net_amount": str(settlement.net_amount),
            "eos_amount": str(settlement.eos_amount),
        },
    )
    return settlement


@transaction.atomic
def post_eos_settlement(settlement_id, actor=None, branch=None):
    """ترحيل صريح: مدين مصروف نهاية الخدمة / دائن سلف + دائن 2200 بالصافي،
    وإنهاء خدمة الموظف وتصفية سلفه بمقدار الخصم. لا يحدث تلقائيًا أبدًا."""
    settlement = (
        EndOfServiceSettlement.objects.select_for_update(of=("self",))
        .select_related("company", "employee", "expense_account")
        .get(pk=settlement_id)
    )
    _assert_branch_scope(branch, employee=settlement.employee)
    if settlement.status != EndOfServiceSettlement.Status.DRAFT:
        raise ValidationError("التسوية ليست مسودة؛ لا يمكن ترحيلها الآن.")
    _assert_no_posted_unpaid_loan(settlement.employee)
    if settlement.net_amount < 0:
        raise ValidationError(
            f"الصافي سالب ({settlement.net_amount}) لأن السلف تتجاوز المستحقات؛ سوِّ الفرق مع الموظف أولًا — لا ترحيل يخفي فرقًا حقيقيًا."
        )
    employee = Employee.objects.select_for_update().get(pk=settlement.employee_id)
    assert_no_pending_payroll_loan_deduction(employee)
    # HR-02: لقطات المبلغ لا تُرحَّل بعد أن تتغيّر مدخلاتها (راتب/سبب/تاريخ/إجازات).
    fresh = eos_settlement_snapshot(
        employee,
        termination_date=settlement.termination_date,
        reason=settlement.reason,
        unused_leave_days=settlement.unused_leave_days,
    )
    drifted = [
        name
        for name in (
            "years_of_service",
            "months_due",
            "salary_snapshot",
            "eos_amount",
            "unused_leave_amount",
            "loan_deduction",
            "loan_carryover",
            "net_amount",
        )
        if money(fresh[name]) != money(getattr(settlement, name))
    ]
    if drifted:
        raise ValidationError(
            "لقطات التسوية لا تطابق مدخلاتها الحالية (تغيّر الراتب أو بيانات الخدمة بعد إنشائها)؛ أعد احتساب المسودة قبل الترحيل."
        )
    gross = money(settlement.eos_amount + settlement.unused_leave_amount)
    # بدل الإجازة المدفوع يُخصم من مخصص الإجازات بقدر ما دُفع فعلًا — لا
    # يُسجَّل مصروفًا ثانيًا (كان المصروف يتضاعف: مرة عند بناء المخصص ومرة
    # عند التسوية). الزيادة عن المخصص المرحَّل وحدها تُصبح مصروفًا.
    provision_account, provision_expense_account = optional_leave_provision_accounts(settlement.company)
    provision_balance = employee_leave_provision(employee) if provision_account is not None else money(Decimal("0"))
    provision_used = money(min(provision_balance, settlement.unused_leave_amount))
    leave_expense = money(settlement.unused_leave_amount - provision_used)
    # الالتزام اليتيم: مخصص أكبر من البدل المدفوع (تراكم/ترحيل زائد) كان
    # يبقى على 2125 للأبد بعد خروج الموظف، لأن due_leave_provision
    # يستثني المنتهين فلا يراه أحد. يُردّ على نفس حساب المصروف (عكس
    # تراكم سابق) ويصفّر رصيد الموظف.
    provision_orphan = money(provision_balance - provision_used)
    # مكافأة نهاية الخدمة تُستهلك من مخصصها المرحَّل بقدر رصيده — تحميلها
    # كلها على المصروف كان يضاعفه (مرة عند بناء المخصص ومرة عند التسوية)
    # ويترك الالتزام قائمًا حتى إعادة ترحيل المخصص. الزيادة وحدها مصروف.
    eos_provision_account, eos_provision_used = _eos_provision_consumption(
        company=settlement.company, eos_amount=settlement.eos_amount
    )
    eos_expense = money(settlement.eos_amount - eos_provision_used)
    # «لا مبالغ» = مستحقات صفر وخصم سلف صفر: تُرحَّل بلا قيد وتبقى المديونية
    # على حسابها. غير كده يبقى خطأً صريحًا أو قيدًا.
    zero_amounts = gross <= 0 and settlement.loan_deduction <= 0
    accounts = _payroll_accounts(settlement.company)
    expense = settlement.expense_account or accounts["expense"]
    # تصفية السلف بمقدار الخصم: أقدم الأقساط أولًا، مع لقطة للعكس.
    # التوزيع يُحسب قبل بناء القيد لأن كل سلفة تُقيَّد على حسابها المستحق
    # (loan.receivable_account) لا على 1150 دائمًا.
    allocation = []
    loan_credits = {}
    remaining = settlement.loan_deduction
    loans = (
        EmployeeLoan.objects.select_for_update()
        .filter(employee=employee, status=EmployeeLoan.Status.ACTIVE, disbursed_at__isnull=False)
        .order_by("issue_date", "id")
    )
    for loan in loans:
        if remaining <= 0:
            break
        take = min(money(loan.outstanding_balance), remaining)
        if take <= 0:
            continue
        receivable = loan.receivable_account or accounts["loan_receivable"]
        installment_takes = []
        inst_remaining = take
        for installment in (
            loan.installments.select_for_update()
            .filter(status__in=(LoanInstallment.Status.DUE, LoanInstallment.Status.PARTIAL))
            .order_by("due_date", "id")
        ):
            if inst_remaining <= 0:
                break
            # المستحق على القسط = effective_amount (تعديل الدورة إن وُجد)
            # لا المبلغ الأصلي: التسوية كانت تخصم ١٠٠٠ من قسط عدّلته الدورة
            # إلى ٦٠٠، فتوزّع الزيادة على أقساط أخرى وتترك حالة قسط لا تطابق
            # المبلغ المستحق. السداد المباشر يمشي على effective_amount.
            due = money(installment.effective_amount - installment.paid_amount)
            paid_now = min(due, inst_remaining)
            installment.paid_amount = money(installment.paid_amount + paid_now)
            installment.status = (
                LoanInstallment.Status.PAID
                if installment.paid_amount >= installment.effective_amount
                else LoanInstallment.Status.PARTIAL
            )
            installment.paid_date = (
                settlement.termination_date
                if installment.status == LoanInstallment.Status.PAID
                else installment.paid_date
            )
            installment.save(update_fields=("paid_amount", "paid_date", "status"))
            installment_takes.append({"installment_id": installment.pk, "amount": str(paid_now)})
            inst_remaining = money(inst_remaining - paid_now)
        loan.outstanding_balance = money(loan.outstanding_balance - take)
        if loan.outstanding_balance == 0:
            loan.status = EmployeeLoan.Status.SETTLED
        loan.save(update_fields=("outstanding_balance", "status"))
        allocation.append(
            {
                "loan_id": loan.pk,
                "amount": str(take),
                "installments": installment_takes,
                "account": receivable.code,
            }
        )
        prior = loan_credits.get(receivable.pk, (receivable, Decimal("0")))[1]
        loan_credits[receivable.pk] = (receivable, money(prior + take))
        remaining = money(remaining - take)
    if remaining != 0:
        raise ValidationError("خصم السلف في التسوية لا يطابق أرصدة السلف الحالية؛ أعد إنشاء التسوية.")
    lines = []
    expense_debit = money(eos_expense + leave_expense)
    if expense_debit > 0:
        lines.append(
            {
                "account": expense,
                "debit": expense_debit,
                "credit": Decimal("0"),
                "description": f"مكافأة نهاية خدمة وبدل إجازات — {employee.full_name_ar}",
            }
        )
    if eos_provision_used > 0:
        lines.append(
            {
                "account": eos_provision_account,
                "debit": eos_provision_used,
                "credit": Decimal("0"),
                "description": (
                    f"مكافأة نهاية خدمة من المخصص — {employee.full_name_ar} [EOS-PROVISION-EMP-{employee.pk}]"
                ),
            }
        )
    if provision_used > 0:
        lines.append(
            {
                "account": provision_account,
                "debit": provision_used,
                "credit": Decimal("0"),
                "description": (f"بدل إجازات من المخصص — {employee.full_name_ar} [LEAVE-EMP-{employee.pk}]"),
            }
        )
    if provision_orphan > 0:
        lines.append(
            {
                "account": provision_account,
                "debit": provision_orphan,
                "credit": Decimal("0"),
                "description": (
                    f"تصفية مخصص إجازات زائد عند نهاية الخدمة — {employee.full_name_ar} [LEAVE-EMP-{employee.pk}]"
                ),
            }
        )
        lines.append(
            {
                # الردّ على حساب المصروف التقديري المربوط نفسه لا على
                # مصروف المرتبات النقدي: سطر المرتبات يبقى نقديًا بحتًا.
                "account": provision_expense_account,
                "debit": Decimal("0"),
                "credit": provision_orphan,
                "description": (f"عكس مخصص إجازات زائد — {employee.full_name_ar} [LEAVE-EMP-{employee.pk}]"),
            }
        )
    # سطر دائن لكل حساب سلفة على حدة (1150 أو الحساب المخصص للسلفة):
    # سطر واحد على 1150 كان يترك رصيدًا مفتوحًا على الحساب المخصص.
    for receivable, credit in loan_credits.values():
        if credit <= 0:
            continue
        lines.append(
            {
                "account": receivable,
                "debit": Decimal("0"),
                "credit": credit,
                "description": f"تصفية سلف {employee.full_name_ar} من نهاية الخدمة",
            }
        )
    if settlement.net_amount > 0:
        lines.append(
            {
                "account": accounts["payable"],
                "debit": Decimal("0"),
                "credit": settlement.net_amount,
                "description": f"صافي نهاية خدمة {employee.full_name_ar}",
            }
        )
    entry = None
    if len(lines) < 2:
        if not zero_amounts:
            raise ValidationError("بنود قيد التسوية غير كافية للترحيل.")
        log_action(
            user=actor,
            company=settlement.company,
            action="post",
            resource_type="eos_settlement",
            object_id=settlement.pk,
            label=employee.full_name_ar,
            details={"event": "eos_posted_without_entry", "reason": "لا مبالغ في التسوية"},
        )
    else:
        entry = post_journal(
            company=settlement.company,
            entry_date=settlement.termination_date,
            description=f"تسوية نهاية خدمة {employee.full_name_ar} ({employee.code})",
            lines=lines,
            source_type="eos_settlement",
            source_id=str(settlement.pk),
            created_by=actor,
            branch=employee.branch,
        )
    settlement.previous_employee_status = employee.status
    settlement.previous_employment_status = employee.employment_status
    settlement.previous_termination_date = employee.termination_date
    settlement.previous_pension_date = employee.pension_date
    settlement.loan_allocation = allocation
    settlement.journal_entry = entry
    settlement.status = EndOfServiceSettlement.Status.POSTED
    settlement.posted_by = actor
    settlement.posted_at = timezone.now()
    settlement.save(
        update_fields=(
            "previous_employee_status",
            "previous_employment_status",
            "previous_termination_date",
            "previous_pension_date",
            "loan_allocation",
            "journal_entry",
            "status",
            "posted_by",
            "posted_at",
        )
    )
    if settlement.reason == EndOfServiceSettlement.Reason.RETIREMENT:
        employee.status = Employee.Status.RETIRED
        employee.employment_status = Employee.EmploymentStatus.RETIRED
        employee.pension_date = settlement.termination_date
    else:
        employee.status = Employee.Status.RESIGNED
        employee.employment_status = Employee.EmploymentStatus.RESIGNED
    employee.termination_date = settlement.termination_date
    employee.save(update_fields=("status", "employment_status", "pension_date", "termination_date", "updated_at"))
    log_action(
        user=actor,
        company=settlement.company,
        action="post",
        resource_type="eos_settlement",
        object_id=settlement.pk,
        label=f"نهاية خدمة {employee.full_name_ar}",
    )
    return settlement


@transaction.atomic
def pay_eos_settlement(settlement_id, treasury_account=None, actor=None, branch=None, payment_date=None):
    """صرف صافي التسوية المرحّلة من الخزينة (مدين 2200) — خطوة صريحة لاحقة."""
    settlement = (
        EndOfServiceSettlement.objects.select_for_update(of=("self",))
        .select_related("company", "employee")
        .get(pk=settlement_id)
    )
    _assert_branch_scope(branch, employee=settlement.employee, treasury_account=treasury_account)
    if settlement.status != EndOfServiceSettlement.Status.POSTED:
        raise ValidationError("يجب ترحيل التسوية قبل صرفها.")
    if settlement.net_amount > 0:
        if treasury_account is None:
            raise ValidationError("حساب الخزينة مطلوب لصرف صافي التسوية.")
        if treasury_account.company_id != settlement.company_id or not treasury_account.is_active:
            raise ValidationError("حساب الخزينة غير نشط أو لا يتبع الشركة.")
        accounts = _payroll_accounts(settlement.company)
        # HR-01 على مسار نهاية الخدمة أيضًا: صافي التسوية دين قائم على
        # 2200، ولو استهلكته تسوية التزام أو صرف سابق خرج النقد مرتين
        # وصار الالتزام مدينًا. القفل قبل قراءة الرصيد يمنع صرفين متزامنين.
        ChartOfAccount.objects.select_for_update().filter(pk=accounts["payable"].pk).first()
        available = available_liability_balance(settlement.company)
        if available < settlement.net_amount:
            raise ValidationError(
                f"رصيد التزام المرتبات ({available}) لا يغطي صافي التسوية ({settlement.net_amount})؛ "
                "تسوية أو صرف سابق يستهلكه — اعكس التسوية ثم اصرف."
            )
        # تاريخ الصرف الافتراضي = تاريخ التسوية لا تاريخ اليوم: تسوية
        # موظف استقال في سنة لاحقة كانت تُرفض لأن «اليوم» يقع في سنة
        # مالية مقفلة، والرسالة تتكلم عن السنة لا عن الصرف.
        txn = post_treasury_transaction(
            company=settlement.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=settlement.net_amount,
            transaction_date=payment_date or settlement.termination_date,
            description=f"صرف صافي نهاية خدمة {settlement.employee.full_name_ar}",
            counterpart_account=accounts["payable"],
            created_by=actor,
            branch=settlement.employee.branch or treasury_account.branch,
        )
        settlement.payment_transaction = txn
        settlement.payment_reversal_transaction = None
    settlement.status = EndOfServiceSettlement.Status.PAID
    settlement.paid_at = timezone.now()
    settlement.save(update_fields=("payment_transaction", "payment_reversal_transaction", "status", "paid_at"))
    log_action(
        user=actor,
        company=settlement.company,
        action="update",
        resource_type="eos_settlement",
        object_id=settlement.pk,
        label=settlement.employee.full_name_ar,
        details={
            "event": "eos_paid",
            "amount": str(settlement.net_amount),
            "treasury_account": treasury_account.pk if treasury_account is not None else None,
            "treasury_transaction": settlement.payment_transaction_id,
        },
    )
    return settlement


@transaction.atomic
def reverse_eos_settlement(settlement_id, actor=None, branch=None, entry_date=None):
    """عكس صريح: الصرف أولًا (قبض يعيد الصافي لـ2200)، ثم الترحيل بقيد عكسي
    مع إعادة حالة الموظف وسلفه من اللقطات — بلا حذف أي أثر."""
    settlement = (
        EndOfServiceSettlement.objects.select_for_update(of=("self",))
        .select_related("company", "employee", "journal_entry", "payment_transaction")
        .get(pk=settlement_id)
    )
    _assert_branch_scope(branch, employee=settlement.employee)
    accounts = _payroll_accounts(settlement.company)
    if settlement.status == EndOfServiceSettlement.Status.PAID:
        txn = settlement.payment_transaction
        if txn is not None:
            # تاريخ عكس الصرف = تاريخ العكس المطلوب لا تاريخ اليوم دائمًا:
            # البارامتر كان يُتجاهل في هذا الفرع، فيقع عكس الصرف اليوم وعكس
            # الترحيل في تاريخ آخر — عملية واحدة بتاريخين في الدفتر.
            payment_reversal_date = _reversal_document_date(
                entry_date, txn.transaction_date, label="عكس صرف نهاية الخدمة", original_label="الصرف"
            )
            counter = post_treasury_transaction(
                company=settlement.company,
                treasury_account=txn.treasury_account,
                kind=TreasuryTransaction.Kind.RECEIPT,
                amount=txn.amount,
                transaction_date=payment_reversal_date,
                description=f"عكس صرف نهاية خدمة {settlement.employee.full_name_ar}",
                counterpart_account=accounts["payable"],
                created_by=actor,
                branch=settlement.employee.branch or txn.branch,
            )
            settlement.payment_reversal_transaction = counter
        settlement.status = EndOfServiceSettlement.Status.POSTED
        settlement.paid_at = None
        settlement.save(update_fields=("payment_reversal_transaction", "status", "paid_at"))
        return settlement
    if settlement.status != EndOfServiceSettlement.Status.POSTED:
        raise ValidationError("لا يوجد ترحيل أو صرف لعكسه في هذه التسوية.")
    reversal = reverse_journal(settlement.journal_entry, created_by=actor, entry_date=entry_date)
    for alloc in settlement.loan_allocation or []:
        loan = EmployeeLoan.objects.select_for_update().get(pk=alloc["loan_id"])
        for inst in alloc.get("installments", []):
            installment = LoanInstallment.objects.select_for_update().get(pk=inst["installment_id"])
            installment.paid_amount = money(installment.paid_amount - Decimal(inst["amount"]))
            installment.status = (
                LoanInstallment.Status.PAID
                if installment.paid_amount >= installment.effective_amount
                else (LoanInstallment.Status.PARTIAL if installment.paid_amount > 0 else LoanInstallment.Status.DUE)
            )
            if installment.status != LoanInstallment.Status.PAID:
                installment.paid_date = None
            installment.save(update_fields=("paid_amount", "paid_date", "status"))
        loan.outstanding_balance = money(loan.outstanding_balance + Decimal(alloc["amount"]))
        loan.status = EmployeeLoan.Status.ACTIVE
        loan.save(update_fields=("outstanding_balance", "status"))
    employee = Employee.objects.select_for_update().get(pk=settlement.employee_id)
    employee.status = settlement.previous_employee_status or Employee.Status.ACTIVE
    employee.employment_status = settlement.previous_employment_status or Employee.EmploymentStatus.PERMANENT
    # إعادة التاريخين من لقطة ما قبل الترحيل كما كانا — لا تصفير:
    # قد يكونان مسجلين أصلًا قبل التسوية.
    employee.termination_date = settlement.previous_termination_date
    employee.pension_date = settlement.previous_pension_date
    employee.save(update_fields=("status", "employment_status", "termination_date", "pension_date", "updated_at"))
    settlement.reversal_journal_entry = reversal
    settlement.status = EndOfServiceSettlement.Status.REVERSED
    settlement.save(update_fields=("reversal_journal_entry", "status"))
    log_action(
        user=actor,
        company=settlement.company,
        action="reverse",
        resource_type="eos_settlement",
        object_id=settlement.pk,
        label=f"عكس نهاية خدمة {employee.full_name_ar}",
    )
    return settlement


# --- 8) دورات المكافآت --------------------------------------------------------


@transaction.atomic
def approve_bonus_run(run_id, actor=None, branch=None):
    """اعتماد دورة مكافآت: توليد السطور من النطاق إن لم تُدخل يدويًا،
    ثم تصبح جاهزة للسحب في أول احتساب مرتبات يشمل كل موظف.

    branch: مستخدم محدود بفرع لا يعتمد دورة تشمل موظفي فروع أخرى —
    لا بنطاق «كل الموظفين» ولا بإدارة أو قائمة من فرع آخر، والسطور
    المولّدة تبقى داخل فرعه. هذا هو الباب الذي تدخل منه المكافأة
    إلى دورة المرتبات، فالفحص هنا لا في الواجهة وحدها.
    """
    run = (
        BonusRun.objects.select_for_update(of=("self",))
        .select_related("company", "component", "department")
        .get(pk=run_id)
    )
    if run.status != BonusRun.Status.DRAFT:
        raise ValidationError("دورة المكافآت ليست مسودة؛ لا يمكن اعتمادها الآن.")
    assert_not_self_approval(run.company_id, run.created_by_id, actor, exc=ValidationError)
    _assert_company_document_branch(
        branch,
        scope=run.scope,
        department=run.department,
        employees=run.employees,
        document="دورة المكافآت",
    )
    if branch is not None and run.lines.exclude(employee__branch=branch).exists():
        raise ValidationError("دورة المكافآت تضم سطورًا لموظفين من فرع آخر خارج نطاقك.")
    # بند دورة المكافآت يُصنَّف «مكافأة» مرة واحدة عند الاعتماد (إن كان عاديًا)،
    # فيقفل ترحيله على حساب المكافآت لا على حساب المرتبات المجمّع.
    component = run.component
    if component is not None and component.account_type == component.AccountType.REGULAR:
        component.account_type = component.AccountType.BONUS
        component.save(update_fields=("account_type",))
    if not run.lines.exists():
        # طريقة «عدد أيام» بتتولّد من الأيام مش من القيمة، فقيمة صفرية مع
        # أيام موجبة دورة صالحة (كانت تترفض خطأً).
        if run.value <= 0 and not (run.calculation == BonusRun.Calculation.DAYS and run.days):
            raise ValidationError("أدخل سطور المكافآت يدويًا أو قيمة موجبة لتوليدها من النطاق.")
        employees = _scope_employees(run.company, run.scope, run.department, list(run.employees.all()))
        if branch is not None:
            employees = employees.filter(branch=branch)
        if not employees.exists():
            raise ValidationError("لا موظفين نشطين في نطاق دورة المكافآت.")
        # مقسم أجر اليوم من مجموعة القواعد (٣٠ افتراضيًا) — نفس مصدر احتساب
        # المرتبات، فلا يختلف أجر اليوم بين المكافأة والمرتب.
        divisor = _monthly_daily_divisor(run.company)
        for employee in employees:
            # الأساسي الساري في شهر الاستحقاق لا الأساسي الحالي (قرار أحمد
            # ٢٨/١٢): مكافأة نسبة لشهر قبل سريان زيادة تُحسب على الأساسي القديم،
            # ولشهر السريان أو بعده على الجديد. `salary_for_date` هي المرجع
            # الواحد لكل الحسابات المرتبطة بالأساسي.
            bonus_basic = salary_for_date(employee, run.target_period_end or clock_today())
            daily_rate = None
            if run.calculation == BonusRun.Calculation.DAYS:
                daily_rate = money(bonus_basic / divisor) if divisor else Decimal("0")
                amount = money(daily_rate * Decimal(run.days))
            elif run.calculation == BonusRun.Calculation.PERCENT_BASIC:
                amount = money(bonus_basic * run.value / Decimal("100"))
            else:
                amount = money(run.value)
            # الحدود الاختيارية تُطبَّق بعد الحساب، وبنفس أسلوب قرار الزيادة.
            amount, _limit_hit = clamp_bonus_amount(run, bonus_basic, amount)
            if amount <= 0:
                raise ValidationError(f"مكافأة الموظف {employee.code} صفر؛ راجع القيمة أو الأيام أو الراتب.")
            # لقطة الأساسي مع السطر: كشف «نسبة من الأساسي» يطبع الأساسي
            # الذي ضُربت به النسبة، فزيادة الراتب بعد الاعتماد لا تغيّر ورقة
            # وقّع عليها الموظف.
            BonusLine.objects.create(
                run=run,
                employee=employee,
                amount=amount,
                # اللقطة = الأساسي الذي ضُربت به النسبة فعلًا، وأيام/أجر اليوم
                # لطريقة «عدد أيام» حتى يطبع الكشف ما حُسب بالضبط.
                basic_salary_snapshot=bonus_basic,
                days=run.days if run.calculation == BonusRun.Calculation.DAYS else None,
                daily_rate=daily_rate,
            )
    if run.lines.filter(amount__lte=0).exists():
        raise ValidationError("يوجد سطر مكافأة بمبلغ غير موجب.")
    run.status = BonusRun.Status.APPROVED
    run.approved_by = actor
    run.approved_at = timezone.now()
    run.save(update_fields=("status", "approved_by", "approved_at"))
    total = run.lines.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    log_action(
        user=actor,
        company=run.company,
        action="approve",
        resource_type="bonus_run",
        object_id=run.pk,
        label=run.title,
        details={
            "value": str(run.value),
            "scope": run.scope,
            "lines": run.lines.count(),
            "total_amount": str(total),
        },
    )
    return run


@transaction.atomic
def release_bonus_run(run_id, actor=None, branch=None):
    """فك قفل سطور سحبتها دورة مرتبات لم تُعتمد بعد (تُدرج في دورة لاحقة)."""
    run = BonusRun.objects.select_for_update().get(pk=run_id)
    if run.status != BonusRun.Status.APPROVED:
        raise ValidationError("فك القفل لدورة مكافآت معتمدة لم تُدرج بعد فقط.")
    _assert_company_document_branch(
        branch,
        scope=run.scope,
        department=run.department,
        employees=run.employees.all(),
        document="دورة المكافآت",
    )
    claimed_cycles = {
        line.included_cycle_id
        for line in run.lines.filter(included_at__isnull=True, included_cycle__isnull=False).only("included_cycle_id")
    }
    committed = PayrollCycle.objects.filter(
        pk__in=claimed_cycles,
        status__in=(PayrollCycle.Status.APPROVED, PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
    )
    if committed.exists():
        cycle = committed.order_by("period_start").first()
        raise ValidationError(
            f"سطور هذه الدورة محجوزة في دورة مرتبات {cycle.pk} معتمدة/مرحّلة/مصروفة؛ "
            "لا يُفك قفلها بعد الاعتماد — اعكس الدورة أو أعد احتسابها أولًا."
        )
    released = run.lines.filter(included_at__isnull=True, included_cycle__isnull=False).update(included_cycle=None)
    if not run.lines.filter(included_cycle__isnull=False).exists():
        run.payroll_cycle = None
        run.save(update_fields=("payroll_cycle",))
    log_action(
        user=actor,
        company=run.company,
        action="reverse",
        resource_type="bonus_run",
        object_id=run.pk,
        label=run.title,
        details={"released_lines": released},
    )
    return run


# --- 9) مهمات العمل -----------------------------------------------------------


def trip_allowance_total(trip):
    """إجمالي البدل المستحق: أيام × بدل يومي (بعملة المهمة) وبالأساسي."""
    total = money(Decimal(trip.days) * trip.daily_allowance)
    return total, money(total * trip.exchange_rate)


@transaction.atomic
def pay_trip_advance(trip_id, treasury_account, actor=None, branch=None):
    """صرف سلفة المهمة من الخزينة: مدين عهد الموظفين 1160."""
    trip = BusinessTrip.objects.select_for_update(of=("self",)).select_related("company", "employee").get(pk=trip_id)
    _assert_branch_scope(branch, employee=trip.employee, treasury_account=treasury_account)
    if trip.status != BusinessTrip.Status.DRAFT:
        raise ValidationError("سلفة المهمة تُصرف من حالة المسودة فقط.")
    if trip.advance_transaction_id and not trip.advance_reversal_transaction_id:
        raise ValidationError("سلفة هذه المهمة مصروفة بالفعل؛ اعكسها قبل صرف سلفة جديدة.")
    if trip.advance_amount <= 0:
        raise ValidationError("لا سلفة مسجلة لهذه المهمة؛ سوِّها مباشرة بعد التنفيذ.")
    if treasury_account.company_id != trip.company_id or not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط أو لا يتبع الشركة.")
    custody = employee_custody_account(trip.company)
    txn = post_treasury_transaction(
        company=trip.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=trip.advance_amount,
        transaction_date=trip.start_date,
        description=f"سلفة مهمة عمل {trip.destination} — {trip.employee.full_name_ar}",
        counterpart_account=custody,
        created_by=actor,
        branch=trip.employee.branch or treasury_account.branch,
    )
    trip.advance_transaction = txn
    trip.advance_reversal_transaction = None
    trip.status = BusinessTrip.Status.ADVANCE_PAID
    trip.save(update_fields=("advance_transaction", "advance_reversal_transaction", "status"))
    log_action(
        user=actor,
        company=trip.company,
        action="update",
        resource_type="business_trip",
        object_id=trip.pk,
        label=f"{trip.destination} — {trip.employee.full_name_ar}",
        details={
            "event": "advance_paid",
            "amount": str(trip.advance_amount),
            "treasury_account": treasury_account.pk,
            "treasury_transaction": txn.pk,
        },
    )
    return trip


@transaction.atomic
def settle_business_trip(trip_id, actual_amount=None, actor=None, branch=None):
    """تسوية المهمة: مدين مصروف المهمة بالفعلي / دائن العهدة بالسلفة،
    والفرق: مستحق للموظف (دائن حساب المستحقات) أو باقٍ بالعهدة للرد."""
    trip = (
        BusinessTrip.objects.select_for_update(of=("self",))
        .select_related("company", "employee", "payable_account", "expense_account")
        .get(pk=trip_id)
    )
    _assert_branch_scope(branch, employee=trip.employee)
    if trip.status not in (BusinessTrip.Status.DRAFT, BusinessTrip.Status.ADVANCE_PAID):
        raise ValidationError("المهمة سُوّيت أو أُقفلت من قبل.")
    if (
        trip.advance_amount > 0
        and trip.status == BusinessTrip.Status.DRAFT
        and not trip.advance_reversal_transaction_id
    ):
        raise ValidationError("اصرف السلفة أولًا أو صفّرها قبل التسوية — لا تسوية تخفي سلفة غير مصروفة.")
    allowance_total, _ = trip_allowance_total(trip)
    actual = money(actual_amount) if actual_amount is not None else allowance_total
    if actual < 0:
        raise ValidationError("المبلغ الفعلي لا يمكن أن يكون سالبًا.")
    actual_base = money(actual * trip.exchange_rate)
    # السلفة الملغاة (بعكس مصروف) لم تعد في العهدة 1160، فلا تُخصم هنا.
    advance = Decimal("0") if trip.advance_reversal_transaction_id else money(trip.advance_amount)
    difference = money(actual_base - advance)
    expense = trip.expense_account or general_expense_account(trip.company)
    custody = employee_custody_account(trip.company)
    payable = trip.payable_account or accrued_expense_account(trip.company)
    lines = []
    if actual_base > 0:
        lines.append(
            {
                "account": expense,
                "debit": actual_base,
                "credit": Decimal("0"),
                "description": f"مصروف مهمة {trip.destination} — {trip.employee.full_name_ar}",
            }
        )
    if difference > 0:
        if advance > 0:
            lines.append(
                {"account": custody, "debit": Decimal("0"), "credit": advance, "description": "تصفية سلفة المهمة"}
            )
        lines.append(
            {
                "account": payable,
                "debit": Decimal("0"),
                "credit": difference,
                "description": f"مستحق {trip.employee.full_name_ar} عن مهمة {trip.destination}",
            }
        )
    elif difference < 0:
        # يُصفّى من العهدة بقدر الفعلي فقط؛ الباقي مدين بالعهدة حتى يرده الموظف.
        if actual_base > 0:
            lines.append(
                {
                    "account": custody,
                    "debit": Decimal("0"),
                    "credit": actual_base,
                    "description": "تصفية جزئية لسلفة المهمة — الباقي يُرد",
                }
            )
    else:
        if advance > 0:
            lines.append(
                {
                    "account": custody,
                    "debit": Decimal("0"),
                    "credit": advance,
                    "description": "تصفية سلفة المهمة بالكامل",
                }
            )
    if lines:
        if len(lines) < 2:
            raise ValidationError("بنود قيد تسوية المهمة غير كافية.")
        entry = post_journal(
            company=trip.company,
            entry_date=trip.end_date,
            description=f"تسوية مهمة عمل {trip.destination} — {trip.employee.full_name_ar}",
            lines=lines,
            source_type="business_trip",
            source_id=str(trip.pk),
            created_by=actor,
            branch=trip.employee.branch,
        )
        trip.settlement_journal_entry = entry
    trip.actual_amount = actual
    trip.actual_amount_base = actual_base
    trip.difference_amount = difference
    trip.settled_by = actor
    trip.settled_at = timezone.now()
    trip.status = BusinessTrip.Status.CLOSED if difference == 0 else BusinessTrip.Status.SETTLED
    trip.save(
        update_fields=(
            "settlement_journal_entry",
            "actual_amount",
            "actual_amount_base",
            "difference_amount",
            "settled_by",
            "settled_at",
            "status",
        )
    )
    log_action(
        user=actor,
        company=trip.company,
        action="post",
        resource_type="business_trip",
        object_id=trip.pk,
        label=f"مهمة {trip.destination}",
        details={"difference": str(difference)},
    )
    return trip


@transaction.atomic
def settle_trip_difference(trip_id, treasury_account, actor=None, branch=None):
    """رد الفرق من الموظف (قبض على العهدة) أو صرفه له (صرف على المستحقات)."""
    trip = (
        BusinessTrip.objects.select_for_update(of=("self",))
        .select_related("company", "employee", "payable_account")
        .get(pk=trip_id)
    )
    _assert_branch_scope(branch, employee=trip.employee, treasury_account=treasury_account)
    if trip.status != BusinessTrip.Status.SETTLED or not trip.difference_amount:
        raise ValidationError("لا فرق بانتظار الرد/الصرف في هذه المهمة.")
    if treasury_account.company_id != trip.company_id or not treasury_account.is_active:
        raise ValidationError("حساب الخزينة غير نشط أو لا يتبع الشركة.")
    difference = money(trip.difference_amount)
    if difference > 0:
        payable = trip.payable_account or accrued_expense_account(trip.company)
        txn = post_treasury_transaction(
            company=trip.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=difference,
            transaction_date=trip.end_date,
            description=f"صرف فرق مهمة {trip.destination} — {trip.employee.full_name_ar}",
            counterpart_account=payable,
            created_by=actor,
            branch=trip.employee.branch or treasury_account.branch,
        )
    else:
        custody = employee_custody_account(trip.company)
        txn = post_treasury_transaction(
            company=trip.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=-difference,
            transaction_date=trip.end_date,
            description=f"رد باقي سلفة مهمة {trip.destination} — {trip.employee.full_name_ar}",
            counterpart_account=custody,
            created_by=actor,
            branch=trip.employee.branch or treasury_account.branch,
        )
    trip.difference_transaction = txn
    trip.status = BusinessTrip.Status.CLOSED
    trip.save(update_fields=("difference_transaction", "status"))
    log_action(
        user=actor,
        company=trip.company,
        action="update",
        resource_type="business_trip",
        object_id=trip.pk,
        label=f"{trip.destination} — {trip.employee.full_name_ar}",
        details={
            "event": "difference_settled",
            "difference": str(trip.difference_amount),
            "actual_amount": str(trip.actual_amount),
            "direction": "payout" if trip.difference_amount > 0 else "refund",
            "treasury_account": treasury_account.pk,
            "treasury_transaction": txn.pk,
        },
    )
    return trip


def _reversal_document_date(requested, original_date, *, label="العكس", original_label="المستند"):
    """تاريخ عكس مستند مرتبات: يوم العكس لا تاريخ المستند، ولا يسبق الأصل.

    تأريخ العكس بتاريخ المستند كان يجعل شهر المستند صافيًا صفرًا كأن الحركة
    لم تقع، ويحبس العكس بعد إقفال الشهر (لا يمرّ الترحيل في فترة مقفلة)،
    بينما عكس التسوية في نفس الدالة يقع في فترة العكس — فتصير المرحلة
    الواحدة بتاريخين. قاعدة «لا يسبق الأصل» واحدة في النظام كله:
    ``accounting.services.reversal_document_date``.
    """
    if requested in (None, ""):
        return max(clock_today(), original_date)
    try:
        return reversal_document_date(requested, original_date, label=label, original_label=original_label)
    except ValueError as exc:
        raise ValidationError("تاريخ العكس غير صحيح — استخدم YYYY-MM-DD.") from exc


def _trip_reversal_date(requested, original_date):
    """تاريخ عكس مرحلة مهمة (سلفة/تسوية): نفس القاعدة المشتركة."""
    return _reversal_document_date(requested, original_date, label="عكس السلفة", original_label="صرفها")


@transaction.atomic
def reverse_business_trip(trip_id, actor=None, branch=None, entry_date=None):
    """عكس مرحلي: التسوية بقيد عكسي (قبل رد/صرف الفرق)، أو السلفة بقبض عكسي."""
    trip = (
        BusinessTrip.objects.select_for_update(of=("self",))
        .select_related("company", "employee", "advance_transaction", "settlement_journal_entry")
        .get(pk=trip_id)
    )
    _assert_branch_scope(branch, employee=trip.employee)
    if trip.status == BusinessTrip.Status.SETTLED or (
        trip.status == BusinessTrip.Status.CLOSED
        and trip.settlement_journal_entry_id
        and not trip.difference_transaction_id
    ):
        if trip.settlement_journal_entry_id:
            reverse_journal(trip.settlement_journal_entry, created_by=actor, entry_date=entry_date)
            trip.settlement_journal_entry = None
        trip.actual_amount = None
        trip.actual_amount_base = None
        trip.difference_amount = None
        trip.settled_by = None
        trip.settled_at = None
        trip.status = BusinessTrip.Status.ADVANCE_PAID if trip.advance_transaction_id else BusinessTrip.Status.DRAFT
        trip.save(
            update_fields=(
                "settlement_journal_entry",
                "actual_amount",
                "actual_amount_base",
                "difference_amount",
                "settled_by",
                "settled_at",
                "status",
            )
        )
        _log_trip_reversal(trip, actor, "settlement_reversed")
        return trip
    if trip.status == BusinessTrip.Status.ADVANCE_PAID and trip.advance_transaction_id:
        custody = employee_custody_account(trip.company)
        # تاريخ العكس نفسه المستخدم في فرع التسوية أعلاه: يوم العكس، لا
        # تاريخ صرف السلفة.
        advance_reversal_date = _trip_reversal_date(entry_date, trip.advance_transaction.transaction_date)
        counter = post_treasury_transaction(
            company=trip.company,
            treasury_account=trip.advance_transaction.treasury_account,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=trip.advance_transaction.amount,
            transaction_date=advance_reversal_date,
            description=f"عكس سلفة مهمة {trip.destination} — {trip.employee.full_name_ar}",
            counterpart_account=custody,
            created_by=actor,
            # TreasuryTransaction لا تحمل فرعًا: فرع الحركة هو فرع خزينتها.
            branch=trip.advance_transaction.treasury_account.branch or trip.employee.branch,
        )
        # العكس يُسجَّل على المهمة: بلا هذا الأثر تعود المهمة مسودة وسلفتها
        # ما زالت مرتبطة بها، فلا تُلغى ولا تُسوّى ولا تُصرف من جديد.
        trip.advance_reversal_transaction = counter
        trip.status = BusinessTrip.Status.DRAFT
        trip.save(update_fields=("advance_reversal_transaction", "status"))
        _log_trip_reversal(trip, actor, "advance_reversed")
        return trip
    if (
        trip.status == BusinessTrip.Status.CLOSED
        and not trip.difference_transaction_id
        and not trip.settlement_journal_entry_id
    ):
        # تسوية صفرية بلا قيد: إعادة للمسودة بلا أثر مالي.
        trip.actual_amount = None
        trip.actual_amount_base = None
        trip.difference_amount = None
        trip.settled_by = None
        trip.settled_at = None
        trip.status = BusinessTrip.Status.DRAFT
        trip.save(
            update_fields=(
                "actual_amount",
                "actual_amount_base",
                "difference_amount",
                "settled_by",
                "settled_at",
                "status",
            )
        )
        _log_trip_reversal(trip, actor, "zero_settlement_undone")
        return trip
    raise ValidationError("لا مرحلة قابلة للعكس في هذه المهمة (المقفلة بعد رد/صرف الفرق لا تُعكس).")


def _log_trip_reversal(trip, actor, event):
    """عكس مرحلة مهمة: من عكسها وأي مرحلة عادت."""
    log_action(
        user=actor,
        company=trip.company,
        action="reverse",
        resource_type="business_trip",
        object_id=trip.pk,
        label=f"{trip.destination} — {trip.employee.full_name_ar}",
        details={
            "event": event,
            "status_after": trip.status,
            "advance_amount": str(trip.advance_amount),
            "difference": str(trip.difference_amount) if trip.difference_amount is not None else None,
        },
    )


# --- 10) أحداث التأمين (أثرها على ملف الموظف صريح) ----------------------------


@transaction.atomic
def rehire_employee(employee, *, hire_date, basic_salary=None, actor=None, code=None):
    """إعادة تعيين موظف منتهي: **سجل جديد** بفترة خدمة جديدة، لا تعديل للقديم.

    **قرار التصميم — مكتوب هنا لا مُضمَر:** للنظام آليتان لنفس المشكلة:
    فترات خدمة على **نفس السجل** (`EmployeeServicePeriod`)، وسجل جديد
    مربوط بـ`previous_employee`. الاختيار بينهما:
    - **إعادة تعيين** (انقطاع فعلي في الخدمة، خروج وتسوية ثم عودة) =
      **سجل جديد**. الخدمة السابقة انتهت وتُسوّى ماليًا، والأقدمية تبدأ
      من جديد — وهذا مشروط بأن تكون الخدمة السابقة **مُسوّاة ومرحّلة**،
      وإلا ضاع حق الموظف في أقدميته بلا أثر.
    - **فترة خدمة على نفس السجل** لما تكون الخدمة متصلة أو الفجوة لا تكسر
      الأقدمية (اتفاق أو حكم) — تُسجَّل كفترة، لا كسجل موظف جديد.

    الحراس الأربعة على `previous_employee` (ليس نفسه، والسابق مغلق،
    والسابق مُسوّى ومرحّل، وبلا دورة في السلسلة) في `Employee.clean()` —
    فالإنشاء هنا يمرّ بـ`full_clean()` قبل `save()`، وإلا لكانت الحراسة
    على الورق فقط (`objects.create` لا يستدعي `clean`).
    """
    from .models import Employee, EmployeeServicePeriod

    if isinstance(hire_date, str):
        hire_date = date.fromisoformat(hire_date)
    employee = Employee.objects.select_for_update().get(pk=employee.pk)
    if employee.rehired_employees.exists():
        raise ValidationError(
            "الموظف ده اتعيّن بعده سجل جديد بالفعل — أعد التعيين من آخر سجل، لا من ده، "
            "وإلا صار للشخص الواحد سجلان مفتوحان."
        )
    if not employee.termination_date:
        raise ValidationError("إعادة التعيين تحتاج موظفًا مسجّلًا عليه تاريخ خروج.")
    # بصمة الجهاز فريدة على مستوى الشركة: تُفرَّغ من السجل المغلق **قبل**
    # إنشاء الجديد، وإلا اصطدم القيد الشرطي وأُلغيت العملية كلها.
    moved_device = employee.device_code
    if moved_device:
        employee.device_code = ""
        employee.save(update_fields=("device_code",))
    if hire_date <= employee.termination_date:
        raise ValidationError("تاريخ التعيين الجديد لازم يكون بعد تاريخ الخروج.")
    successor = Employee(
        company=employee.company,
        code=code or _next_rehire_code(employee),
        full_name_ar=employee.full_name_ar,
        full_name_en=employee.full_name_en,
        national_id=employee.national_id,
        birth_date=employee.birth_date,
        branch=employee.branch,
        department=employee.department,
        position=employee.position,
        cost_center=employee.cost_center,
        manager=employee.manager,
        contract_type=employee.contract_type,
        payment_method=employee.payment_method,
        bank_name=employee.bank_name,
        bank_account=employee.bank_account,
        currency=employee.currency,
        basic_salary=money(basic_salary if basic_salary is not None else employee.basic_salary),
        is_insured=employee.is_insured,
        insurance_wage=employee.insurance_wage,
        is_saudi_national=employee.is_saudi_national,
        is_gosi_new_law=employee.is_gosi_new_law,
        email=employee.email,
        phone=employee.phone,
        address=employee.address,
        hire_date=hire_date,
        employment_status=Employee.EmploymentStatus.PERMANENT,
        previous_employee=employee,
        # بصمة الجهاز تنتقل للسجل الجديد: السجل القديم مغلق، ولو بقيت عليه
        # لهجمات الحضور على سجل لا يعمل. القيد الشرطي يمنعها على الاثنين.
        device_code=moved_device,
        created_by=actor,
    )
    successor.full_clean()
    successor.save()
    EmployeeServicePeriod.objects.create(employee=successor, start_date=hire_date)
    # إعادة التعيين تنشئ سجل موظف جديد وتنقل بصمة الجهاز — حدث يستحق التدقيق:
    # مين أعاد التعيين، ومن أي سجل، وبأي تاريخ بداية، وبأي أجر أساسي.
    log_action(
        user=actor,
        company=successor.company,
        action="create",
        resource_type="employee",
        object_id=successor.pk,
        label=f"إعادة تعيين {successor.full_name_ar} ({successor.code})",
        details={
            "event": "rehire_employee",
            "previous_employee": employee.pk,
            "previous_code": employee.code,
            "hire_date": str(hire_date),
            "basic_salary": str(successor.basic_salary),
        },
    )
    return successor


def _next_rehire_code(employee):
    """كود جديد للسجل الجديد: كود الموظف القديم + لاحقة رقمية."""
    from .models import Employee

    base = employee.code or str(employee.pk)
    suffix = 2
    while True:
        candidate = f"{base}-R{suffix}"
        if not Employee.objects.filter(company=employee.company, code=candidate).exists():
            return candidate
        suffix += 1


def record_insurance_event(employee, *, action, event_date, insurance_wage=None, notes="", actor=None):
    """تسجيل حدث تأميني بلقطة أجر، وتحديث ملف الموظف حسب الإجراء.

    الحدث المسجَّل متأخرًا بتاريخ سابق لا يغيّر الحالة الحالية إذا وُجد
    حدث أحدث منه: الحالة الحالية تتبع أحدث حدث بتاريخه، لا آخر حدث
    أُدخل. الحدث القديم يُحفظ في السجل التاريخي فقط.
    """
    from .models import Employee, EmployeeInsuranceEvent

    # قفل صف الموظف حتى لا يتسابق حدثان على الحالة الحالية.
    employee = Employee.objects.select_for_update().get(pk=employee.pk)
    wage = money(insurance_wage) if insurance_wage is not None else money(employee.insurance_wage)
    event = EmployeeInsuranceEvent(
        employee=employee,
        action=action,
        event_date=event_date,
        insurance_wage_snapshot=wage,
        previous_wage_snapshot=money(employee.insurance_wage),
        notes=notes,
        created_by=actor,
    )
    event.full_clean()
    event.save()
    # الحالة الحالية تتبع الأحداث التي وقعت فعلًا: حدث بتاريخ مستقبلي
    # (إيقاف بعد ٦٠ يومًا مثلًا) يُحفظ في السجل ولا يقلب ملف الموظف اليوم،
    # فلا يُحتسب مرتب الشهر الحالي بلا تأمينات قبل أن يحل التاريخ. وكذلك
    # الحدث المسجَّل متأخرًا بتاريخ سابق إن وُجد أحدث منه.
    today = clock_today()
    # «أحدث منه» يعني أحدث منه ووقع فعلًا: حدث مستقبلي مسجَّل مسبقًا لا يمنع
    # حدثًا حاليًا من التطبيق اليوم.
    has_later_event = employee.insurance_events.filter(event_date__gt=event.event_date, event_date__lte=today).exists()
    if event.event_date > today or has_later_event:
        _log_insurance_event(employee, event, actor, applied=False)
        return event
    if action in (
        EmployeeInsuranceEvent.Action.ENROLL,
        EmployeeInsuranceEvent.Action.RESUME,
        EmployeeInsuranceEvent.Action.WAGE_CHANGE,
    ):
        employee.is_insured = True
        employee.insurance_wage = wage
    elif action in (EmployeeInsuranceEvent.Action.SUSPEND, EmployeeInsuranceEvent.Action.TERMINATE):
        employee.is_insured = False
    employee.save(update_fields=("is_insured", "insurance_wage", "updated_at"))
    _log_insurance_event(employee, event, actor, applied=True)
    return event


@transaction.atomic
def apply_insurance_wage_changes(company, changes, event_date, actor=None):
    """تطبيق «الأجر التأميني الجديد» على ملفات الموظفين (قرار أحمد ٢٨/١٢/٢٠٢٦).

    changes: قائمة (employee_id، الأجر الجديد). كل تعديل يُسجَّل حدثًا
    تأمينيًا بتاريخ المراجعة (`WAGE_CHANGE`) — لا كتابة مباشرة على الحقل —
    فيبقى السجل التاريخي كاملًا ويظهر في بطاقة الموظف. والحدث بتاريخ
    مستقبلي لا يقلب الحالة اليوم بحكم `record_insurance_event` نفسها.

    المبلغ المطبَّق هو ما يراه المستخدم في التقرير بعد تعديله بيده، لا
    إعادة حساب — والقيمة السالبة مرفوضة.
    """
    from .models import Employee, EmployeeInsuranceEvent

    if event_date is None:
        raise ValidationError("حدّد تاريخ المراجعة قبل التطبيق.")
    applied = []
    for employee_id, wage in changes:
        employee = Employee.objects.select_for_update().get(pk=employee_id, company=company)
        amount = money(Decimal(str(wage)))
        if amount < 0:
            raise ValidationError({"wage": f"الأجر التأميني للموظف {employee.code} لا يكون سالبًا."})
        if amount == money(employee.insurance_wage):
            continue
        record_insurance_event(
            employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=event_date,
            insurance_wage=amount,
            notes="تطبيق تقرير الأجر التأميني (مراجعة يناير)",
            actor=actor,
        )
        applied.append({"employee": employee.pk, "code": employee.code, "wage": str(amount)})
    log_action(
        user=actor,
        company=company,
        action="update",
        resource_type="insurance_wage_review",
        label=f"تطبيق الأجر التأميني على {len(applied)} موظف بتاريخ {event_date}",
        # التاريخ مش معرّف مستند: `object_id` عدد صحيح، فتفاصيل الحدث تحمل التاريخ.
        details={
            "event_date": event_date.isoformat() if hasattr(event_date, "isoformat") else str(event_date),
            "applied_count": len(applied),
        },
    )
    return {"event_date": str(event_date), "applied_count": len(applied), "applied": applied}


def insurance_state_as_of(employee, as_of):
    """(مؤمَّن؟، الأجر التأميني، الحدث الحاكم) في تاريخ — قراءة فقط.

    الحكم لأحدث حدث حتى التاريخ. بلا حدث مستحق: أول حدث لاحق يقول
    ما قبلها — قبل اشتراك/استئناف لا تأمين، وقبل تعديل/إيقاف الأجر
    هو اللقطة السابقة. بلا أحداث أصلًا يرجع None: حالة البطاقة هي
    المرجع، فلا مصدر مؤرخ يُقرأ منه.
    """
    from .models import EmployeeInsuranceEvent

    # HR-16 كما في sync_insurance_state: إنهاء اشتراك لم يحل لا يقلب
    # الحالة ولو داخل فترة دورة تُحتسب مبكرًا؛ ما قبله يظل ساريًا.
    due = (
        employee.insurance_events.filter(event_date__lte=as_of)
        .exclude(action=EmployeeInsuranceEvent.Action.TERMINATE, event_date__gt=clock_today())
        .order_by("event_date", "id")
        .last()
    )
    if due is not None:
        if due.action in (
            EmployeeInsuranceEvent.Action.ENROLL,
            EmployeeInsuranceEvent.Action.RESUME,
            EmployeeInsuranceEvent.Action.WAGE_CHANGE,
        ):
            return True, money(due.insurance_wage_snapshot or 0), due
        if due.action in (EmployeeInsuranceEvent.Action.SUSPEND, EmployeeInsuranceEvent.Action.TERMINATE):
            return False, money(employee.insurance_wage or 0), due
        return None
    upcoming = employee.insurance_events.filter(event_date__gt=as_of).order_by("event_date", "id").first()
    if upcoming is None:
        return None
    if upcoming.action in (EmployeeInsuranceEvent.Action.ENROLL, EmployeeInsuranceEvent.Action.RESUME):
        return False, money(employee.insurance_wage or 0), upcoming
    previous = upcoming.previous_wage_snapshot
    wage = (
        money(previous) if previous is not None and Decimal(str(previous)) > 0 else money(employee.insurance_wage or 0)
    )
    return True, wage, upcoming


def apply_insurance_state_as_of(employee, as_of, *, actor=None):
    """تطبيق الحالة المؤرخة على كائن الموظف في الذاكرة فقط — بلا حفظ.

    الاحتساب يقرأ is_insured/insurance_wage من الكائن، فتكفي الحالة
    المؤرخة عليه؛ الكتابة على الملف كانت تفسده عند إعادة احتساب قديم
    (إجازات-٤). إسناد البنود النظامية يبقى: موظف مؤمَّن في الفترة بلا
    إسناد يحتاجها ليُحتسب، وهي مؤرخة بتاريخ الحدث لا باليوم.
    """
    state = insurance_state_as_of(employee, as_of)
    if state is None:
        return False
    insured, wage, event = state
    if insured:
        _ensure_statutory_insurance_assignments(employee, as_of=min(event.event_date, as_of), actor=actor)
    employee.is_insured = insured
    employee.insurance_wage = wage
    return True


def sync_insurance_state(employee, *, as_of=None, actor=None):
    """تطبيق الأحداث التأمينية المستحقة على الحالة الحالية للموظف.

    الحدث المستقبلي يُحفظ ولا يقلب الحالة قبل تاريخه (record_insurance_event)،
    لكن كان يبقى غير مطبَّق أبدًا بعد حلوله: الموظف يظل مؤمَّنًا بعد «إيقاف»
    وقع، أو بأجر تأميني قديم بعد «تعديل» وقع. الحالة الصحيحة هي حصيلة
    أحدث حدث مستحق حتى التاريخ، فتُعاد من السجل عند كل استحقاق.
    """
    from .models import EmployeeInsuranceEvent

    as_of = as_of or clock_today()
    # «إنهاء الاشتراك» بتاريخ لم يحل لا يُطبَّق ولو كان داخل فترة دورة
    # تُحتسب مبكرًا (HR-16): قلب الملف اليوم يصفّر تأمين شهر لم ينتهِ.
    # بقية الأحداث المستحقة داخل الفترة (إيقاف/تعديل أجر) تُطبَّق عند
    # احتساب دورتها (بند ٥/٢) — فالاستبعاد للإنهاء المستقبلي وحده،
    # وما قبله من أحداث يظل هو الحالة السارية.
    due = (
        employee.insurance_events.filter(event_date__lte=as_of)
        .exclude(action=EmployeeInsuranceEvent.Action.TERMINATE, event_date__gt=clock_today())
        .order_by("event_date", "id")
        .last()
    )
    if due is None:
        return False
    if due.action in (
        EmployeeInsuranceEvent.Action.ENROLL,
        EmployeeInsuranceEvent.Action.RESUME,
        EmployeeInsuranceEvent.Action.WAGE_CHANGE,
    ):
        insured = True
        wage = money(due.insurance_wage_snapshot)
    elif due.action in (EmployeeInsuranceEvent.Action.SUSPEND, EmployeeInsuranceEvent.Action.TERMINATE):
        insured = False
        wage = money(employee.insurance_wage or 0)
    else:  # pragma: no cover - إجراء غير معروف لا يغيّر شيئًا
        return False
    if insured:
        # يُسند حتى لو الحالة لم تتغيّر: موظف مؤمَّن عليه من قبل بلا بنود
        # نظامية مُسندة (فُعّل تأمينه قبل وجود البنود) يحتاجها الآن.
        _ensure_statutory_insurance_assignments(employee, as_of=due.event_date, actor=actor)
    if employee.is_insured == insured and money(employee.insurance_wage or 0) == wage:
        return False
    employee.is_insured = insured
    employee.insurance_wage = wage
    employee.save(update_fields=("is_insured", "insurance_wage", "updated_at"))
    _log_insurance_event(employee, due, actor, applied=True)
    return True


# قيم الـenum نفسها لا نصوصها: تغيير القيمة في الموديل كان يجعل الحارس
# يمرّ بلا فحص بدل ما يفشل بصوت عالٍ.
_STATUTORY_INSURANCE_LABELS = (
    (PayrollComponent.Method.EMPLOYEE_INSURANCE, "تأمينات الموظف (INS-EMP)"),
    (PayrollComponent.Method.EMPLOYER_INSURANCE, "تأمينات صاحب العمل (INS-EMPR)"),
)


def insurance_assignment_gaps(company, *, as_of=None, period_start=None, period_end=None):
    """موظفون مؤمَّن عليهم بلا إسناد كامل للبنود النظامية.

    يُستخدم من أمر الإدارة `insurance_assignment_gaps` قبل النشر: أي موظف
    هنا يوقف احتساب مرتبات شركته (الحارس في calculate_payroll_cycle)، فيجب
    أن يُصلح الإسناد أولًا. يعيد قائمة [(employee, [labels...])].

    بلا فترة يقيس على تاريخ واحد (اليوم افتراضيًا). مع فترة دورة يقيس
    بتقاطع الإسناد مع الفترة — نفس شرط الحارس — فدورة بأثر رجعي أو مستقبلية
    لا يقلّل الأمر الإبلاغ عنها.
    """
    if period_start is not None or period_end is not None:
        start = period_start or period_end
        end = period_end or period_start
        if start > end:
            raise ValidationError("فترة التقرير غير صحيحة: البداية بعد النهاية.")
    else:
        start = end = as_of or clock_today()
    employees = (
        Employee.objects.filter(company=company, is_insured=True)
        # موظف انتهت خدمته قبل بداية الفترة مش على التأمين: من غير الفلتر ده
        # السجل المغلق (وسجل إعادة تعيينه) يظهران معًا فيتضاعف البند.
        # انتهاء الخدمة = **الأسبق** من تاريخ الخروج وتاريخ المعاش (LEAST
        # في PostgreSQL بتتجاهل NULL)، لا أي واحد فيهما: موظف عنده التاريخان
        # وpension_date أسبق كان بيدخل الفلتر بتاع termination_date وهو خارج
        # فعلًا. والظهور هنا معناه إيقاف احتساب مرتبات الشركة كلها.
        .annotate(service_end=Least("termination_date", "pension_date"))
        .filter(Q(service_end__isnull=True) | Q(service_end__gte=start))
        .select_related("branch")
    )
    assignments = {}
    for assignment in (
        EmployeeComponent.objects.filter(
            employee__in=employees,
            is_active=True,
            component__is_active=True,
            effective_from__lte=end,
        )
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=start))
        .select_related("component")
    ):
        assignments.setdefault(assignment.employee_id, set()).add(assignment.component.method)
    gaps = []
    for employee in employees.order_by("code"):
        present = assignments.get(employee.pk, set())
        missing = [label for method, label in _STATUTORY_INSURANCE_LABELS if method not in present]
        if missing:
            gaps.append((employee, missing))
    return gaps


def _cycle_assignments(cycle, employee_ids):
    """إسنادات الدورة: صفوف سارية وبندها نشط في فترة الدورة، مجمَّعة بالموظف."""
    grouped = {}
    for assignment in (
        EmployeeComponent.objects.filter(
            employee_id__in=employee_ids,
            is_active=True,
            component__is_active=True,
            effective_from__lte=cycle.period_end,
        )
        .filter(_models_q_end(cycle.period_start))
        .select_related("component")
        # LM-002: الترتيب صريح — الـMeta ترتّب بتاريخ السريان وحده، وبندان
        # بنفس التاريخ كان ترتيبهما يتبع خطة الاستعلام. ترتيب السطور يحدد
        # أي بند «أساسه الإجمالي» يرى ما قبله، فكان الرقم يتغيّر بين تشغيلين.
        .order_by("component__code", "component_id", "id")
    ):
        grouped.setdefault(assignment.employee_id, []).append(assignment)
    return grouped


def _heal_missing_statutory_assignments(cycle, employees, actor=None):
    """إسناد بنود التأمينات النظامية لموظف مؤمَّن عليه **لا يملك لها صفًا أصلًا**.

    الحالة اللي بيعالجها: علامة «خاضع للتأمينات» قائمة والإسناد لم يُنشأ قط
    — شركة أُنشئت قبل زرع البنود النظامية، أو تعليم العلامة سبق سينك
    `sync_insurance_assignments_on_flag_change`. الاحتساب كان بيقف على
    هؤلاء برسالة تطلب إسنادًا لا يملك المستخدم طريقة لإجرائه من الشاشة
    (البند النظامي لا يُسند يدويًا، وشاشة بنود الموظف لا تعرض ما لم يُسند).

    **لا يمسّ صفًا موجودًا** ولو كان موقوفًا أو منتهيًا: ده قرار مستخدم أو
    فجوة فترة حقيقية، ويلزمها رسالة صريحة لا إسناد صامت. وغياب البند
    النظامي من الشركة لا يُتجاوَز: يُترك للحارس ليقولها بالاسم.
    """
    wanted = [method for method, _label in _STATUTORY_INSURANCE_LABELS]
    components = {}
    for component in PayrollComponent.objects.filter(company=cycle.company, method__in=wanted, is_active=True).order_by(
        "pk"
    ):
        components.setdefault(component.method, component)
    if not components:
        return []
    created = []
    for employee in employees:
        if not employee.is_insured:
            continue
        for method, component in components.items():
            # أي صف — نشط أو موقوف، بأي تاريخ — يعني إن الإسناد اتقرر، فلا نلمسه.
            if EmployeeComponent.objects.filter(employee=employee, component__method=method).exists():
                continue
            EmployeeComponent.objects.create(
                employee=employee,
                component=component,
                value=None,
                effective_from=max(cycle.period_start, employee.hire_date),
                is_active=True,
            )
            created.append((employee, component))
    if created:
        for employee, component in created:
            log_action(
                user=actor,
                company=cycle.company,
                action="create",
                resource_type="employee",
                object_id=employee.pk,
                branch=employee.branch,
                label=employee.full_name_ar,
                details={
                    "event": "statutory_components_backfilled",
                    "component": component.code,
                    "method": component.method,
                    "cycle": cycle.pk,
                },
            )
    return created


def _assert_insured_statutory_assignments(employee, assignments):
    """موظف مؤمَّن عليه بلا إسناد نظامي: توقف صريح قبل أي احتساب أو ترحيل."""
    if not employee.is_insured:
        return
    present = {assignment.component.method for assignment in assignments}
    missing = [(method, label) for method, label in _STATUTORY_INSURANCE_LABELS if method not in present]
    if missing:
        # سبب الغياب يحدد التصرف: صف قائم موقوف/منتهٍ ≠ صف لم يُنشأ قط.
        has_row = {
            method
            for method in (item[0] for item in missing)
            if EmployeeComponent.objects.filter(employee=employee, component__method=method).exists()
        }
        stopped = [label for method, label in missing if method in has_row]
        absent = [label for method, label in missing if method not in has_row]
        reasons = []
        if stopped:
            reasons.append(
                "الإسناد موجود لكنه موقوف أو خارج فترة الدورة: "
                + "، ".join(stopped)
                + " — فعّله من تاب «بنود المرتبات» في ملف الموظف بتاريخ سريان يغطي الدورة"
            )
        if absent:
            reasons.append(
                "لا يوجد إسناد أصلًا: "
                + "، ".join(absent)
                + " — لو البند نفسه غير معرَّف أو موقوف، عرِّفه من «تعريف البنود» ← «+ بند جديد» بحقوله: "
                "الكود · الاسم · النوع · طريقة الحساب «تأمينات الموظف حسب القواعد» أو «تأمينات صاحب العمل حسب القواعد»، "
                "واربطه بحساب التزام موجود عندك في دليل الحسابات (مثل 2210) — البرنامج لا يُنشئ حسابات في شجرة الشركة. "
                "ثم احفظ كارت الموظف بعلامة «خاضع للتأمينات» ليُسند تلقائيًا"
            )
        raise ValidationError(
            f"الموظف {employee.full_name_ar} ({employee.code}) مؤمَّن عليه ولا يوجد له إسناد ساري: "
            + " | ".join(reasons)
            + ". لا يُحتسب مرتب ولا يُرحَّل بلا تأمينات."
        )


@transaction.atomic
def _ensure_statutory_insurance_assignments(employee, *, as_of, actor=None):
    """تفعيل التأمين بعد إنشاء الموظف يُسند بنود التأمينات النظامية.

    منع الازدواج بالتحقق من **طريقة** البند وإسناد سارٍ في تاريخ الحدث،
    لا بمعرّف المكوّن: شركة عندها بندان بنفس الطريقة (بند قديم وآخر
    جديد) كان ممكن يُسند لها بندان معًا فيُخصم التأمين مرتين. وغياب
    البند النظامي للشركة رفض صريح لا تجاوز صامت: موظف مؤمَّن عليه بلا
    بند تأمينات يُحتسب مرتبه بلا تأمينات بلا أي رسالة.
    """
    from .models import EmployeeComponent, PayrollComponent

    planned = []
    missing = []
    for method, label in _STATUTORY_INSURANCE_LABELS:
        component = (
            PayrollComponent.objects.filter(company=employee.company, method=method, is_active=True)
            .order_by("pk")
            .first()
        )
        if component is None:
            missing.append(label)
            continue
        planned.append((method, component))
    # الربط المطلوب كله قبل أي كتابة: بند ناقص لا يترك البند الآخر وحيدًا.
    if missing:
        raise ValidationError(
            "التأمين فُعّل للموظف "
            f"{employee.full_name_ar} ({employee.code}) "
            "ولا يوجد بند نظامي مُعرَّف للشركة: "
            + "، ".join(missing)
            + ". عرّف البند النظامي (شاشة بنود المرتبات) ثم أعد المحاولة — لا يُسند بند وحده ولا يُحتسب مرتب بلا تأمينات صامتًا."
        )
    created = []
    for method, component in planned:
        already = (
            EmployeeComponent.objects.filter(
                employee=employee,
                is_active=True,
                component__method=method,
                component__is_active=True,
                effective_from__lte=as_of,
            )
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=as_of))
            .exists()
        )
        if already:
            continue
        EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=None,
            effective_from=as_of,
            is_active=True,
        )
        created.append(component.code)
    if created:
        log_action(
            user=actor,
            company=employee.company,
            action="create",
            resource_type="employee",
            object_id=employee.pk,
            branch=employee.branch,
            label=employee.full_name_ar,
            details={"event": "statutory_components_assigned", "components": created, "as_of": str(as_of)},
        )
    return created


def sync_insurance_assignments_on_flag_change(employee, *, was_insured, actor=None, as_of=None):
    """تغيير علامة «خاضع للتأمينات» من شاشة الموظف يسند أو يوقف بنود التأمين.

    التعليم: تُسند حصتا العامل والشركة فورًا بنفس دالة مسار الحدث التأميني
    (idempotent — لا تكرر إسنادًا ساريًا، ولا تسند بندًا وحده إن غاب الآخر).
    الإلغاء: تُقفل الإسنادات السارية بآخر يوم في شهر التغيير، فلا أثر رجعي
    على دورة مرت أو معتمدة، ويتوقف الحساب من الشهر التالي (قرار أحمد).
    """
    from calendar import monthrange
    from datetime import date as _date

    from .models import EmployeeComponent

    if employee.is_insured == was_insured:
        return []
    as_of = as_of or clock_today()
    if employee.is_insured:
        return _ensure_statutory_insurance_assignments(employee, as_of=as_of, actor=actor)
    month_end = _date(as_of.year, as_of.month, monthrange(as_of.year, as_of.month)[1])
    methods = [method for method, _label in _STATUTORY_INSURANCE_LABELS]
    open_rows = EmployeeComponent.objects.filter(
        employee=employee,
        is_active=True,
        component__method__in=methods,
    ).filter(Q(effective_to__isnull=True) | Q(effective_to__gt=month_end))
    closed = []
    for row in open_rows:
        if row.effective_from > month_end:
            row.delete()
            continue
        row.effective_to = month_end
        row.save(update_fields=("effective_to",))
        closed.append(row.component.code)
    if closed:
        log_action(
            user=actor,
            company=employee.company,
            action="update",
            resource_type="employee",
            object_id=employee.pk,
            branch=employee.branch,
            label=employee.full_name_ar,
            details={
                "event": "statutory_components_stopped",
                "components": closed,
                "effective_to": str(month_end),
            },
        )
    return closed


def _log_insurance_event(employee, event, actor, applied):
    """حدث تأميني: الإجراء وتاريخه وأجره، وهل غيّر الحالة الحالية."""
    log_action(
        user=actor,
        company=employee.company,
        action="update",
        resource_type="employee",
        object_id=employee.pk,
        branch=employee.branch,
        label=employee.full_name_ar,
        details={
            "event": "insurance_event",
            "insurance_event": event.pk,
            "action": event.action,
            "event_date": str(event.event_date),
            "insurance_wage": str(event.insurance_wage_snapshot),
            "applied": applied,
            "is_insured": employee.is_insured,
        },
    )


# --- 11) الكشف السنوي المجمّع للموظف ------------------------------------------


def employee_annual_ledger(employee, year=None):
    """كشف سنوي واحد: رواتب وإجازات وسلف ومكافآت وجزاءات واستحقاق نهاية خدمة."""
    year = int(year or clock_today().year)
    year_start, year_end = date(year, 1, 1), date(year, 12, 31)
    history = [
        {
            "effective_date": str(row.effective_date),
            "previous_salary": str(row.previous_salary),
            "new_salary": str(row.new_salary),
            "change_type": row.change_type,
            "reason": row.reason,
        }
        for row in employee.salary_history.filter(effective_date__range=(year_start, year_end))
    ]
    monthly = []
    payroll_totals = {
        "earnings": Decimal("0"),
        "deductions": Decimal("0"),
        "net": Decimal("0"),
        "company_cost": Decimal("0"),
    }
    results = (
        employee.payroll_results.filter(
            cycle__period_start__range=(year_start, year_end),
            cycle__status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
        )
        .select_related("cycle")
        .order_by("cycle__period_start")
    )
    for result in results:
        row = {
            "month": result.cycle.period_start.month,
            "period_start": str(result.cycle.period_start),
            "period_end": str(result.cycle.period_end),
            "cycle_status": result.cycle.status,
            "basic_salary": str(result.basic_salary_snapshot),
            "earnings": str(result.earnings_total),
            "deductions": str(result.employee_deductions_total),
            "net": str(result.net_pay),
            "company_cost": str(result.company_cost),
        }
        monthly.append(row)
        payroll_totals["earnings"] += result.earnings_total
        payroll_totals["deductions"] += result.employee_deductions_total
        payroll_totals["net"] += result.net_pay
        payroll_totals["company_cost"] += result.company_cost
    leave_taken = {
        row["kind"]: str(row["total"] or Decimal("0"))
        for row in LeaveRequest.objects.filter(
            employee=employee, status=LeaveRequest.Status.APPROVED, start_date__range=(year_start, year_end)
        )
        .values("kind")
        .annotate(total=Sum("days"))
    }
    loans = [
        {
            "reference": loan.reference,
            "issue_date": str(loan.issue_date),
            "principal": str(loan.principal),
            "outstanding_balance": str(loan.outstanding_balance),
            "status": loan.status,
        }
        for loan in employee.loans.filter(issue_date__range=(year_start, year_end))
    ]
    repayments = LoanInstallment.objects.filter(
        loan__employee=employee, paid_date__range=(year_start, year_end)
    ).aggregate(total=Sum("paid_amount"))["total"] or Decimal("0")
    bonuses = [
        {"date": str(b.bonus_date), "amount": str(b.amount), "reason": b.reason, "source": "record"}
        for b in EmployeeBonus.objects.filter(employee=employee, bonus_date__range=(year_start, year_end))
    ]
    bonuses += [
        {
            "date": str(line.included_cycle.period_start),
            "amount": str(line.amount),
            "reason": line.run.title,
            "source": "bonus_run",
        }
        for line in BonusLine.objects.filter(
            employee=employee,
            included_cycle__period_start__range=(year_start, year_end),
            included_cycle__status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
        ).select_related("run", "included_cycle")
    ]
    disciplinary = [
        {
            "date": str(d.action_date),
            "action": d.action,
            "description": d.description,
            "deduction_amount": str(d.deduction_amount) if d.deduction_amount is not None else None,
        }
        for d in EmployeeDisciplinary.objects.filter(employee=employee, action_date__range=(year_start, year_end))
    ]
    eos_end_date = min(year_end, employee.termination_date) if employee.termination_date else year_end
    if eos_end_date >= employee.hire_date:
        eos_at_year_end = end_of_service_amount(
            employee, end_date=eos_end_date, salary=last_wage_for_eos(employee, eos_end_date)
        )
        day_before_year = year_start - timedelta(days=1)
        eos_before = (
            end_of_service_amount(
                employee, end_date=day_before_year, salary=last_wage_for_eos(employee, day_before_year)
            )
            if day_before_year >= employee.hire_date
            else {"amount": "0"}
        )
        eos_accrual = {
            "as_of": str(eos_end_date),
            "years_of_service": eos_at_year_end["years_of_service"],
            "months_due": eos_at_year_end["months_due"],
            "accrued_total": eos_at_year_end["amount"],
            "accrued_during_year": str(money(Decimal(eos_at_year_end["amount"]) - Decimal(eos_before["amount"]))),
        }
    else:
        eos_accrual = {
            "as_of": str(year_end),
            "years_of_service": "0",
            "months_due": "0",
            "accrued_total": "0.00",
            "accrued_during_year": "0.00",
        }
    return {
        "employee": {
            "id": employee.pk,
            "code": employee.code,
            "full_name_ar": employee.full_name_ar,
            "hire_date": str(employee.hire_date),
            "status": employee.status,
        },
        "year": year,
        "salary_at_year_start": str(salary_for_date(employee, year_start)),
        "salary_at_year_end": str(salary_for_date(employee, year_end)),
        "salary_history": history,
        "monthly_payroll": monthly,
        "payroll_totals": {key: str(money(value)) for key, value in payroll_totals.items()},
        "leave_taken": leave_taken,
        "leave_balance": leave_balance(employee, year=year)["balances"],
        "loans": loans,
        "loan_repayments_total": str(money(repayments)),
        "loans_outstanding_total": str(
            money(
                employee.loans.filter(status=EmployeeLoan.Status.ACTIVE, disbursed_at__isnull=False).aggregate(
                    total=Sum("outstanding_balance")
                )["total"]
                or Decimal("0")
            )
        ),
        "bonuses": bonuses,
        "bonuses_total": str(money(sum((Decimal(b["amount"]) for b in bonuses), Decimal("0")))),
        "disciplinary": disciplinary,
        "eos_accrual": eos_accrual,
    }


def holiday_days_attended(employee, start_date, end_date):
    """أيام العطلات **المدفوعة** التي حضرها الموظف فعلًا داخل الفترة.

    العطلة تُعلن في جدول العطلات، والحضور يسجّل الواقع: يوم عطلة مدفوعة
    سجّل فيه الموظف «حضور» = عمل فيها فيستحق البدل. أي حالة أخرى
    (غياب/إجازة/عطلة) لا تُحتسب.
    """
    paid_dates = PublicHoliday.objects.filter(
        company_id=employee.company_id,
        is_active=True,
        is_paid=True,
        date__gte=start_date,
        date__lte=end_date,
    ).values("date")
    if not paid_dates:
        return 0
    return AttendanceRecord.objects.filter(
        employee=employee,
        status=AttendanceRecord.Status.PRESENT,
        work_date__in=[row["date"] for row in paid_dates],
    ).count()


@transaction.atomic
def approve_holiday_allowance_run(run_id, actor=None, branch=None):
    """اعتماد دورة بدل عطلات: توليد السطور من جدول العطلات × الحضور.

    المستحق = أجر اليوم × ٢ × عدد أيام العطلات المدفوعة التي حضرها، وأجر
    اليوم من الأساسي الساري في نهاية الفترة ÷ مقسم مجموعة القواعد.
    من لم يحضر أي عطلة مدفوعة لا سطر له — لا سطر بصفر.
    """
    run = (
        HolidayAllowanceRun.objects.select_for_update(of=("self",))
        .select_related("company", "component")
        .get(pk=run_id)
    )
    if run.status != HolidayAllowanceRun.Status.DRAFT:
        raise ValidationError("دورة بدل العطلات ليست مسودة؛ لا يمكن اعتمادها الآن.")
    assert_not_self_approval(run.company_id, run.created_by_id, actor, exc=ValidationError)
    component = run.component
    if component is not None and component.account_type == component.AccountType.REGULAR:
        component.account_type = component.AccountType.HOLIDAY_ALLOWANCE
        component.save(update_fields=("account_type",))
    if not run.lines.exists():
        paid_holidays = PublicHoliday.objects.filter(
            company=run.company,
            is_active=True,
            is_paid=True,
            date__gte=run.period_start,
            date__lte=run.period_end,
        ).count()
        if not paid_holidays:
            raise ValidationError(
                "لا عطلات مدفوعة في هذه الفترة؛ سجّل العطلات في جدول العطلات أولًا (تاريخ · اسم · مدفوعة)."
            )
        divisor = _monthly_daily_divisor(run.company)
        employees = _active_employees(run.company)
        if branch is not None:
            employees = employees.filter(branch=branch)
        created = 0
        for employee in employees.order_by("code"):
            days = holiday_days_attended(employee, run.period_start, run.period_end)
            if not days:
                continue
            basic = salary_for_date(employee, run.period_end)
            daily_rate = money(basic / divisor) if divisor else Decimal("0")
            amount = money(daily_rate * Decimal("2") * Decimal(days))
            if amount <= 0:
                continue
            HolidayAllowanceLine.objects.create(
                run=run,
                employee=employee,
                holiday_days=days,
                basic_salary_snapshot=basic,
                daily_rate=daily_rate,
                amount=amount,
            )
            created += 1
        if not created:
            raise ValidationError("لا موظف حاضر في أي عطلة مدفوعة داخل الفترة؛ لا مستحق لبدل العطلات.")
    run.status = HolidayAllowanceRun.Status.APPROVED
    run.approved_by = actor if getattr(actor, "pk", None) else None
    run.approved_at = timezone.now()
    run.save(update_fields=("status", "approved_by", "approved_at"))
    log_action(
        user=actor,
        company=run.company,
        action="approve",
        resource_type="holiday_allowance_run",
        object_id=run.pk,
        label=f"اعتماد بدل عطلات {run.title}",
    )
    return run


@transaction.atomic
def release_holiday_allowance_run(run_id, actor=None):
    """فك قفل سطور بدل العطلات المحجوزة في دورة مرتبات لم تُعتمد بعد."""
    run = HolidayAllowanceRun.objects.select_for_update().get(pk=run_id)
    if run.status != HolidayAllowanceRun.Status.APPROVED:
        raise ValidationError("فك القفل لدورة بدل عطلات معتمدة لم تُدرج بعد فقط.")
    claimed_cycles = {
        line.included_cycle_id
        for line in run.lines.filter(included_at__isnull=True, included_cycle__isnull=False).only("included_cycle_id")
    }
    committed = PayrollCycle.objects.filter(
        pk__in=claimed_cycles,
        status__in=(PayrollCycle.Status.APPROVED, PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
    )
    if committed.exists():
        cycle = committed.order_by("period_start").first()
        raise ValidationError(
            f"سطور هذه الدورة محجوزة في دورة مرتبات {cycle.pk} معتمدة/مرحّلة/مصروفة؛ "
            "لا يُفك قفلها بعد الاعتماد — اعكس الدورة أو أعد احتسابها أولًا."
        )
    run.lines.filter(included_at__isnull=True, included_cycle__isnull=False).update(included_cycle=None)
    if not run.lines.filter(included_cycle__isnull=False).exists():
        run.payroll_cycle = None
        run.save(update_fields=("payroll_cycle",))
    log_action(
        user=actor,
        company=run.company,
        action="release",
        resource_type="holiday_allowance_run",
        object_id=run.pk,
        label=f"فك قفل بدل عطلات {run.title}",
    )
    return run
