"""قسائم الرواتب وملف التحويل البنكي لدورة مرتبات.

- بيانات القسيمة تُقرأ من نتيجة الاحتساب المحفوظة (PayrollResult وسطورها)،
  لا من إعادة حساب: القسيمة تعرض ما احتُسب واعتُمد فعلًا، وتظل مطابقة له
  حتى لو تغيّر راتب الموظف بعد ذلك.
- القسيمة تُعرض صفحة طباعة ينتجها الخادم وتُطبع/تُحفظ PDF من نافذة طباعة
  المتصفح — قرار المشروع بعدم وجود محرك PDF خادمي ثانٍ (printing/models.py):
  ما يراه المستخدم في المعاينة هو نفسه ما يُطبع.
- ملف التحويل البنكي (Excel/CSV) يُبنى من نفس صفوف المعاينة، فالملف والشاشة
  مصدر واحد. لا يُنشأ إلا من دورة معتمدة على الأقل: ملف بأموال لم تُعتمد
  باب للصرف بالخطأ.
"""

from __future__ import annotations

import csv
import io
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db.models import Q, Sum
from django.utils import timezone

from .models import EMPLOYEE_ORDER, EmployeeLoan, PayrollCycle, PayrollResult
from printing.documents import logo_data_uri

# أطوال الآيبان المعتمدة (ISO 13616) — الدول التي يتعامل معها النظام
# وجيرانها التجاريون؛ بلد غير معروف في الجدول يُرفض برسالة صريحة بدل
# تخمين صحة رقم لا نعرف قواعده.
IBAN_LENGTHS = {
    "EG": 29,
    "SA": 24,
    "AE": 23,
    "KW": 30,
    "QA": 29,
    "BH": 22,
    "OM": 23,
    "JO": 30,
    "LB": 28,
    "PS": 29,
    "IQ": 23,
    "LY": 25,
    "TN": 24,
    "DZ": 26,
    "MA": 28,
    "SD": 18,
    "YE": 30,
    "SY": 28,
    "TR": 26,
    "GB": 22,
    "DE": 22,
    "FR": 27,
    "NL": 18,
    "BE": 16,
    "IT": 27,
    "ES": 24,
    "PT": 25,
    "IE": 22,
    "AT": 20,
    "CH": 21,
    "SE": 24,
    "NO": 15,
    "DK": 18,
    "FI": 18,
    "PL": 28,
    "CZ": 24,
    "SK": 24,
    "HU": 28,
    "RO": 24,
    "BG": 22,
    "HR": 21,
    "SI": 19,
    "GR": 27,
    "CY": 28,
    "MT": 31,
    "LU": 20,
    "EE": 20,
    "LV": 21,
    "LT": 20,
    "IS": 26,
    "IN": 26,
    "PK": 24,
    "BD": 26,
    "LK": 24,
}

# حالة مرجع الدفع: آيبان صالح، حساب محلي (أرقام بلا آيبان)، أو غير صالح.
REFERENCE_IBAN = "iban"
REFERENCE_LOCAL = "local"
REFERENCE_INVALID = "invalid"
REFERENCE_EMPTY = "empty"

REFERENCE_LABELS = {
    REFERENCE_IBAN: "آيبان صالح",
    REFERENCE_LOCAL: "حساب محلي",
    REFERENCE_INVALID: "رقم غير صالح",
    REFERENCE_EMPTY: "لا يوجد رقم حساب",
}

# دورة تُنشئ ملف تحويل بنكي: معتمدة على الأقل.
BANK_FILE_STATUSES = (
    PayrollCycle.Status.APPROVED,
    PayrollCycle.Status.POSTED,
    PayrollCycle.Status.PAID,
)

BANK_HEADERS = [
    "رقم الدورة",
    "فترة الدورة",
    "كود الموظف",
    "اسم الموظف",
    "الاسم بالإنجليزية",
    "الفرع",
    "البنك",
    "رقم الحساب / IBAN",
    "نوع المرجع",
    "المبلغ",
    "العملة",
]


def normalize_reference(value: str | None) -> str:
    """إزالة المسافات والشرطات وتوحيد الحروف الكبيرة — الآيبان يُكتب
    على الورق بمسافات كل 4 خانات، ويُدخل في الشاشة بأي شكل منها."""
    if not value:
        return ""
    return "".join(ch for ch in str(value) if ch not in " \t-").upper()


def _iban_mod97(body: str) -> int:
    """باقي القسمة على 97 لرقم الآيبان بعد نقل أول 4 خانات للآخر."""
    rearranged = body[4:] + body[:4]
    digits = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    return int(digits) % 97


def check_bank_reference(value: str | None) -> dict:
    """فحص مرجع دفع موظف: آيبان صالح / حساب محلي / غير صالح.

    - الآيبان: حرفان + رقمان + بقية، بطول البلد في الجدول، ثم فحص mod-97.
    - ما لا يبدأ بحرفين يُعدّ حسابًا محليًا (أرقام/شرطات) ويُقبل بلا فحص
      آيبان — كثير من حسابات الرواتب المصرية أرقام محلية بلا آيبان.
    - ما يبدأ بحروف ولا يجتاز الفحص غير صالح: لا يُرسل للبنك برقم مشكوك فيه.
    """
    normalized = normalize_reference(value)
    if not normalized:
        return {"status": REFERENCE_EMPTY, "value": "", "reason": "لا يوجد رقم حساب أو آيبان"}
    if not normalized.isalnum():
        return {
            "status": REFERENCE_INVALID,
            "value": normalized,
            "reason": "يحتوي رموزًا غير مسموحة (حروف وأرقام فقط)",
        }
    if not normalized[:2].isalpha():
        if normalized.isdigit() and len(normalized) >= 6:
            return {"status": REFERENCE_LOCAL, "value": normalized, "reason": ""}
        return {
            "status": REFERENCE_INVALID,
            "value": normalized,
            "reason": "رقم حساب غير مكتمل (أقل من 6 أرقام)",
        }
    country = normalized[:2]
    from countries.services import iban_length

    pack_length = iban_length(country)
    if pack_length is None:
        return {
            "status": REFERENCE_INVALID,
            "value": normalized,
            "reason": f"دولة الآيبان ({country}) غير معروفة في جدول الأطوال",
        }
    if not normalized[2:4].isdigit():
        return {
            "status": REFERENCE_INVALID,
            "value": normalized,
            "reason": "خانتا التحقق في الآيبان ليستا رقمين",
        }
    expected = pack_length
    if len(normalized) != expected:
        return {
            "status": REFERENCE_INVALID,
            "value": normalized,
            "reason": f"طول آيبان {country} يجب أن يكون {expected} خانة (المُدخل {len(normalized)})",
        }
    if _iban_mod97(normalized) != 1:
        return {
            "status": REFERENCE_INVALID,
            "value": normalized,
            "reason": "خانتا التحقق غير صحيحتين (فحص mod-97)",
        }
    return {"status": REFERENCE_IBAN, "value": normalized, "reason": ""}


def mask_account(value: str | None) -> str:
    """إظهار آخر 4 خانات فقط — القسيمة تُسلَّم للموظف ولا تحتاج الرقم كاملًا."""
    normalized = normalize_reference(value)
    if not normalized:
        return ""
    if len(normalized) <= 4:
        return "*" * len(normalized)
    return "*" * (len(normalized) - 4) + normalized[-4:]


def fmt_money(value) -> str:
    """مبلغ بخانتين وفرز الآلاف — بأرقام لاتينية عمدًا: القسيمة والملف
    البنكي يُقرآن آليًا وبشريًا، والأرقام العربية-الهندية تُفسد الاستيراد."""
    amount = Decimal(str(value or 0)).quantize(Decimal("0.01"))
    return f"{amount:,.2f}"


def fmt_date(value) -> str:
    if not value:
        return ""
    return value.strftime("%d/%m/%Y")


def cycle_label(cycle: PayrollCycle) -> str:
    """عنوان الدورة في القسيمة والملف: رقمها + فترة الصرف."""
    return f"{cycle.period_start:%Y-%m} — دورة {cycle.pk}"


def _method_label(line) -> str:
    snapshot = line.calculation_snapshot or {}
    method = snapshot.get("method") or ""
    if line.code_snapshot.startswith("LOAN-"):
        return "قسط سلفة"
    labels = {
        "monthly_prorated": "أساسي (تناسب أيام)",
        "fixed": "ثابت",
        "percent_basic": "نسبة من الأساسي",
        "per_day": "حسب الأيام",
        "per_hour": "ساعات إضافية",
        "friday_double_day": "عمل الجمعة",
        "employee_insurance": "تأمينات",
        "employer_insurance": "تأمينات صاحب العمل",
        "progressive_tax": "ضريبة",
        "manual": "إدخال يدوي",
        "bonus_run": "مكافأة",
    }
    return labels.get(method, "")


def _loan_balance_after_cycle(employee_id: int, cycle: PayrollCycle, deducted: Decimal) -> Decimal:
    """رصيد السلف المتبقي بعد هذه الدورة.

    رصيد السلفة ينقص عند صرف الدورة (pay_payroll_cycle)؛ فدورة مصروفة
    رصيدها الحالي هو الرصيد بعدها، وغير المصروفة يُطرح منها ما ستخصمه
    هذه الدورة فعلًا (سطور LOAN في نتيجتها).
    """
    outstanding = EmployeeLoan.objects.filter(employee_id=employee_id, status=EmployeeLoan.Status.ACTIVE).aggregate(
        total=Sum("outstanding_balance")
    )["total"] or Decimal("0")
    if cycle.status == PayrollCycle.Status.PAID:
        return Decimal(outstanding)
    return max(Decimal("0"), Decimal(outstanding) - deducted)


def _money_of(value: str) -> Decimal:
    """مبلغ من نص منسّق (1,234.56) — لجمع أعمدة الكشف من نفس أرقام القسيمة."""
    return Decimal(str(value or "0").replace(",", "")) if str(value or "").strip() else Decimal("0")


def grouped_payroll_lines(slip: dict) -> dict:
    """تجميع سطور القسيمة بنفس هيكل الكشف — **مصدر واحد** لأرقام الاثنين.

    القسيمة الفردية والكشف المجمّع بيقروا من هنا، فمستحيل يختلفوا بالقرش
    (قرار ٢٨/١٢). المجموعات:

    - استحقاقات: الأساسي + بنود الاستحقاق + **حصة صاحب العمل**.
    - استقطاعات: **حصة صاحب العمل · حصة العامل · الضرائب · السلف** · باقي
      البنود — فحصة صاحب العمل تظهر في الطرفين ومايتحركش الصافي.
    - الصافي من نتيجة الاحتساب (`net_pay`) لا من طرح المجاميع.

    الأجر التأميني مرجعي: يُعاد للعرض ولا يدخل أي مجموع.
    """
    employer_share = _money_of(slip["totals"]["employer_share"]) if slip.get("has_employer_share") else Decimal("0")
    basic = _money_of(slip["basic_line"]["amount"] if slip.get("basic_line") else slip["totals"]["basic"])
    allowances = sum((_money_of(item["amount"]) for item in slip["earnings"]), Decimal("0"))
    groups = {"employee_share": [], "taxes": [], "loans": [], "others": []}
    for item in slip["deductions"]:
        method = item.get("method_code") or ""
        if method == "employee_insurance":
            groups["employee_share"].append(item)
        elif method in ("progressive_tax", "bonus_marginal_tax"):
            groups["taxes"].append(item)
        elif item["code"].startswith("LOAN-"):
            groups["loans"].append(item)
        else:
            groups["others"].append(item)
    deductions_total = sum((_money_of(item["amount"]) for item in slip["deductions"]), Decimal("0"))
    if INCLUDE_EMPLOYER_SHARE_IN_GROSS:
        gross = basic + allowances + employer_share
        deductions_with_share = deductions_total + employer_share
    else:
        gross = basic + allowances
        deductions_with_share = deductions_total
    return {
        "basic": fmt_money(basic),
        "insurance_wage": slip.get("insurance_wage", ""),
        "earnings": slip["earnings"],
        "allowances_total": fmt_money(allowances),
        "employer_share": fmt_money(employer_share),
        "has_employer_share": employer_share > 0,
        "earnings_total": fmt_money(gross),
        "employee_share": groups["employee_share"],
        "taxes": groups["taxes"],
        "loans": groups["loans"],
        "others": groups["others"],
        "deductions_total": fmt_money(deductions_with_share),
        "tax_settlement": slip["totals"]["tax_settlement"],
        "net": slip["totals"]["net"],
    }


def _insurance_wage_of(result) -> Decimal | None:
    """الأجر التأميني الذي حُسبت عليه حصص هذه النتيجة — من لقطة سطورها.

    يُقرأ من السطر لا من بطاقة الموظف: البطاقة تعكس أجر اليوم، وطباعة دورة
    قديمة كانت ستُظهر أجرًا لم يكن ساريًا وقتها. اللقطة تحمل الأجر المعلن
    (`declared_insurance_wage`) قبل تناسب الأيام، وهو الرقم المرجعي في الكشف.
    غير المؤمَّن عليه بلا سطور تأمين ⇒ None (العمود يظهر «—»).
    """
    for line in result.lines.all():
        snapshot = line.calculation_snapshot or {}
        raw = snapshot.get("declared_insurance_wage")
        if raw in (None, ""):
            raw = snapshot.get("insurance_base")
        if raw in (None, ""):
            continue
        try:
            wage = Decimal(str(raw))
        except (InvalidOperation, TypeError, ValueError):
            continue
        if wage > 0:
            return wage
    return None


def payslip_rows(
    cycle: PayrollCycle,
    *,
    branch=None,
    employee_id: int | None = None,
    department_id: int | None = None,
    include_bank_reference: bool = False,
) -> list[dict]:
    """قسائم دورة: قسيمة لكل نتيجة احتساب، داخل نطاق الفرع المطلوب.

    الفرع فرع النتيجة وقت الاحتساب (PayrollResult.branch) لا فرع الموظف
    الحالي: نقل الموظف بعد الاحتساب لا ينقل قسيمة فترة سابقة إلى فرع
    جديد. والرقم البنكي الكامل لا يدخل الحزمة إلا لملف التحويل (يُبنى على
    الخادم)؛ الشاشة والطباعة ترى المقنّع فقط.
    """
    results = (
        PayrollResult.objects.filter(cycle=cycle)
        .select_related(
            "employee",
            "branch",
            "employee__branch",
            "employee__position",
            "employee__department",
        )
        .prefetch_related("lines")
        .order_by(*EMPLOYEE_ORDER, "employee_id")
    )
    if branch is not None:
        # نتيجة بلقطة فرع تتبع فرعها، والنتائج القديمة بلا لقطة تتبع فرع الموظف.
        results = results.filter(Q(branch=branch) | Q(branch__isnull=True, employee__branch=branch))
    if department_id is not None:
        # فلتر القسم على قسائم نفس الدورة: الطباعة على الفلتر الظاهر على الشاشة.
        results = results.filter(employee__department_id=department_id)
    if employee_id is not None:
        results = results.filter(employee_id=employee_id)
    rows = []
    for result in results:
        employee = result.employee
        result_branch = result.branch or employee.branch
        earnings, deductions, employer_share, tax_adjustments = [], [], [], []
        # الأساسي مكانه رأس القسيمة لا سطرًا بين بنود الاستحقاق (قرار أحمد
        # ٢٧/١٢: الأساسي ← بنود الاستحقاق ← إجماليها ← بنود الاستقطاع ←
        # إجماليها ← الصافي). المبلغ المحفوظ هنا هو **مبلغ سطر BASIC نفسه**
        # (مقسومًا بأيام الاستحقاق عند شهر جزئي) حتى يطابق إجمالي الاستحقاق.
        basic_line = None
        loan_deducted = Decimal("0")
        for line in result.lines.all():
            item = {
                "code": line.code_snapshot,
                "name": line.name_snapshot,
                "method": _method_label(line),
                # مفتاح الطريقة الخام: الكشف يعنون عمود حصة العامل باسمها
                # الصريح بدل «تأمينات» العامة (قرار ٢٨/١٢) بلا مساس بالاسم المخزّن.
                "method_code": (line.calculation_snapshot or {}).get("method") or "",
                "amount": fmt_money(line.amount),
            }
            if line.code_snapshot == "BASIC":
                basic_line = item
                continue
            if line.code_snapshot.startswith("LOAN-"):
                loan_deducted += line.amount
            if line.code_snapshot == "TAX-SETTLE":
                # رد الضريبة السنوي ليس استحقاقًا: يظهر بسطر مستقل باسمه.
                item["name"] = "رد ضريبة سنوي" if line.kind_snapshot == "earning" else "تسوية ضريبة سنوية"
                tax_adjustments.append(item)
            elif line.kind_snapshot == "earning" and not line.display_only:
                earnings.append(item)
            elif line.kind_snapshot == "deduction" and not line.display_only:
                deductions.append(item)
            elif line.kind_snapshot == "employer_share":
                employer_share.append(item)
        remaining = _loan_balance_after_cycle(employee.pk, cycle, loan_deducted)
        employee_payload = {
            "id": employee.pk,
            "code": employee.code,
            "name": employee.full_name_ar,
            "name_en": employee.full_name_en,
            "job": employee.position.name_ar if employee.position else "",
            "department": employee.department.name_ar if employee.department else "",
            "branch": result_branch.name if result_branch else "",
            "branch_address": result_branch.address if result_branch else "",
            "hire_date": fmt_date(employee.hire_date),
            "payment_method": employee.get_payment_method_display(),
            "payment_method_code": employee.payment_method,
            "bank_name": employee.bank_name,
            "bank_account_masked": mask_account(employee.bank_account),
        }
        if include_bank_reference:
            employee_payload["bank_account"] = employee.bank_account
        # حصة صاحب العمل تظهر في القسيمة **سطرين متساويين** — واحد في
        # الاستحقاقات وواحد في الاستقطاعات — فيرتفع الإجماليان المعروضان بنفس
        # المبلغ ويبقى الصافي كما هو بالقرش (قرار أحمد ٢٧/١٢). عرض فقط: لا
        # تدخل الوعاء الضريبي، ولا تضيف سطرًا إلى result.lines، ولا تمسّ القيد.
        # المبلغ من result.employer_share_total لا من مجموع السطور: القسيمة
        # تحمل سطور حصة صاحب العمل للعلم (بما فيها سطور العرض)، والمجموع
        # المحسوب منها كان سيعدّها مرتين.
        employer_total = Decimal(result.employer_share_total)
        # الإجماليان المعروضان = **مجموع الصفوف الظاهرة** في الجدول فوقهما
        # بالحرف (قرار البوابة/أحمد ٢٧/١٢). الأساسي في رأس القسيمة لا صفًا،
        # فلا يدخل إجمالي الاستحقاقات؛ وتسوية الضريبة السنوية لها جدولها
        # المستقل، فلا تدخل هي أيضًا. ولأن الصافي = الأساسي + الاستحقاقات −
        # الاستقطاعات − التسوية، يبقى الرقم اللي بيجمعه القارئ مطابقًا.
        earnings_total = sum((_money_of(item["amount"]) for item in earnings), Decimal("0"))
        deductions_total = sum((_money_of(item["amount"]) for item in deductions), Decimal("0"))
        insurance_wage = _insurance_wage_of(result)
        slip_row = {
            "employee": employee_payload,
            "basic_line": basic_line,
            "earnings": earnings,
            "tax_adjustments": tax_adjustments,
            "deductions": deductions,
            "employer_share": employer_share,
            # الأجر التأميني (مرجعي): الحصتان تُحسبان عليه، ويظهر عمودًا
            # مستقلًا في الكشف بلا أن يدخل في أي مجموع (قرار ٢٨/١٢).
            "insurance_wage": fmt_money(insurance_wage) if insurance_wage is not None else "",
            "insurance_wage_value": str(insurance_wage) if insurance_wage is not None else "",
            "has_employer_share": employer_total > 0,
            "totals": {
                "basic": fmt_money(result.basic_salary_snapshot),
                "earnings": fmt_money(earnings_total),
                "deductions": fmt_money(deductions_total),
                # الإجماليان المعروضان في القسيمة = الحقيقي + حصة صاحب
                # العمل في الطرفين، فلا يتحرك الصافي.
                "earnings_with_employer": fmt_money(earnings_total + employer_total),
                "deductions_with_employer": fmt_money(deductions_total + employer_total),
                "tax_settlement": fmt_money(
                    sum(
                        (
                            line.amount if line.kind_snapshot == "deduction" else -line.amount
                            for line in result.lines.filter(code_snapshot="TAX-SETTLE")
                        ),
                        Decimal("0"),
                    )
                ),
                "net": fmt_money(result.net_pay),
                "employer_share": fmt_money(result.employer_share_total),
                "company_cost": fmt_money(result.company_cost),
            },
            "net_value": str(Decimal(result.net_pay).quantize(Decimal("0.01"))),
            "loan_deducted": fmt_money(loan_deducted) if loan_deducted else "",
            "loan_remaining": fmt_money(remaining),
            "loan_remaining_value": str(Decimal(remaining).quantize(Decimal("0.01"))),
            "has_loan": bool(loan_deducted or remaining),
        }
        # نفس تجميع الكشف: القسيمة تطبع منه، والكشف يجمع منه.
        slip_row["grouped"] = grouped_payroll_lines(slip_row)
        rows.append(slip_row)
    return rows


def payslips_payload(
    cycle: PayrollCycle,
    *,
    branch=None,
    employee_id: int | None = None,
    department_id: int | None = None,
) -> dict:
    """حزمة القسائم: بيانات الشركة والدورة + قسيمة لكل موظف."""
    company = cycle.company
    return {
        "company": {
            "name": company.name,
            "name_en": company.name_en,
            "tax_number": company.tax_number,
            "phone": company.phone,
            "address": company.address,
            "logo": logo_data_uri(company),
            "country": company.get_country_display(),
            "currency": company.currency.code,
            "currency_symbol": company.currency.symbol or company.currency.code,
        },
        "cycle": {
            "id": cycle.pk,
            "label": cycle_label(cycle),
            "period_start": fmt_date(cycle.period_start),
            "period_end": fmt_date(cycle.period_end),
            "payment_date": fmt_date(cycle.payment_date),
            "status": cycle.status,
            "status_display": cycle.get_status_display(),
        },
        "printed_at": timezone.localtime().strftime("%d/%m/%Y %H:%M"),
        "payslips": payslip_rows(cycle, branch=branch, employee_id=employee_id, department_id=department_id),
    }


# قرار أحمد ٢٨/١٢/٢٠٢٦: حصة صاحب العمل **داخلة** في «إجمالي الاستحقاق»
# (كلامه: الأساسي + الاستحقاقات + حصة صاحب العمل). محاسبيًا هي تكلفة على
# الشركة لا استحقاقًا للموظف، فالصافي لا يساوي الإجمالي ناقص الاستقطاعات
# وحدها. لو رجع عن القرار: خليها False — سطر واحد، ويرجع الإجمالي بدونها.
INCLUDE_EMPLOYER_SHARE_IN_GROSS = True


# عناوين الكشف لبنود نظامية: الاسم المخزّن «تأمينات» عام، والكشف يفصل
# حصة العامل عن حصة صاحب العمل بالاسم (قرار ٢٨/١٢). العنوان هنا لا في بيانات
# البند: الاسم المخزّن يُستخدم في القسيمة وباقي الشاشات كما هو.
_REGISTER_LABELS = {
    "employee_insurance": "حصة العامل",
    "progressive_tax": "الضرائب",
    "bonus_marginal_tax": "ضريبة المكافأة",
}

# ترتيب أعمدة الاستقطاع (قرار ٢٨/١٢): حصة العامل أولًا، ثم الضرائب، ثم بنود
# المستخدم بترتيب ظهورها. أي بند تاني ياخد الرقم ٢ ويثبت على ترتيب السطور.
_DEDUCTION_ORDER = {"employee_insurance": 0, "progressive_tax": 1, "bonus_marginal_tax": 1}

# أرقام الترتيب في عنوان العمود المكرر: «بدل انتقال (٢)» لا «(2)» — الكشف عربي.
_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def _ordinal_suffix(ordinal: int) -> str:
    return str(ordinal).translate(_ARABIC_DIGITS)


def _deduction_group(item: dict, item_key: str) -> tuple[str, str, int]:
    """(مفتاح العمود · عنوانه · ترتيبه) لبند استقطاع في الكشف (قرار ٢٨/١٢).

    حصة العامل عمودها وحدها، والضرائب كلها (الشهرية وضريبة المكافأة) عمود
    واحد، وكل أقساط السلف عمود واحد «السلف»، وباقي بنود المستخدم كل بند
    بعموده وبترتيب ظهوره.
    """
    method = item.get("method_code") or ""
    if method == "employee_insurance":
        return "GROUP-EMP-SHARE", "حصة العامل", 0
    if method in ("progressive_tax", "bonus_marginal_tax"):
        return "GROUP-TAX", "الضرائب", 1
    if item["code"].startswith("LOAN-"):
        return "GROUP-LOANS", "السلف", 2
    return item_key, _REGISTER_LABELS.get(method, item["name"]), 3


def payslip_register_payload(
    cycle: PayrollCycle,
    *,
    branch=None,
    employee_id: int | None = None,
    department_id: int | None = None,
) -> dict:
    """كشف مرتبات مجمّع: كل موظف سطرًا واحدًا بأعمدة بنود الدورة + المجاميع.

    الأرقام **نفس** أرقام القسيمة بالقرش: تُبنى من `payslips_payload` نفسها،
    لا من حساب جديد. ترتيب الأعمدة قرار أحمد ٢٨/١٢:

    اسم الموظف ← الأجر الأساسي ← **الأجر التأميني** (مرجعي: تُحسب عليه
    الحصتان ولا يدخل أي مجموع) ← بنود الاستحقاق (كل بند بعموده) ← **حصة
    صاحب العمل · حصة العامل** متجاورتين ← **إجمالي الاستحقاق** = الأساسي +
    الاستحقاقات + حصة صاحب العمل ← الاستقطاعات: **الضرائب · السلف · باقي
    البنود** ← **إجمالي الاستقطاع** = حصة العامل + الضرائب + السلف + باقي
    البنود ← التسوية الضريبية (إن وُجدت) ← الصافي ← توقيع.

    - الصافي = إجمالي الاستحقاق − إجمالي الاستقطاع − التسوية، فيقفل الصف
      بالقرش بلا سطر خصم مستتر: حصة صاحب العمل داخلة في الإجمالي، وحصة
      العامل داخلة في الاستقطاعات.
    - بندان بنفس الكود **لا يُدمجان**: لكل سطر عموده ومبلغه (دورتان مكافآت
      على نفس البند، أو بند مسند + دورة مكافآت). المفتاح (كود · اسم · تكرار)،
      فالتكرار الحقيقي يتسلسل: «بدل انتقال» و«بدل انتقال (٢)».
    - كل إجمالي = مجموع الأعمدة الظاهرة تحته بالحرف، وصف الإجماليات = مجموع
      الصفوف لكل عمود.
    - الصافي من نتيجة الاحتساب نفسها (`net_pay`)، ولا يُعاد حسابه من المجاميع.
    """
    payload = payslips_payload(
        cycle,
        branch=branch,
        employee_id=employee_id,
        department_id=department_id,
    )
    slips = payload["payslips"]

    def keyed_items(slip: dict, key: str) -> list[tuple[str, dict]]:
        """سطور القسيمة بمفتاح فريد لكل سطر — التكرار لا يغطي على أخيه."""
        seen: dict[tuple[str, str], int] = {}
        keyed: list[tuple[str, dict]] = []
        for item in slip[key]:
            base = (item["code"], item["name"])
            ordinal = seen.get(base, 0) + 1
            seen[base] = ordinal
            keyed.append((f"{item['code']}|{item['name']}|{ordinal}", item))
        return keyed

    def earnings_columns_of() -> list[dict]:
        order: list[str] = []
        columns: list[dict] = []
        for slip in slips:
            for item_key, item in keyed_items(slip, "earnings"):
                if item_key in order:
                    continue
                order.append(item_key)
                ordinal = int(item_key.rsplit("|", 1)[1])
                name = _REGISTER_LABELS.get(item.get("method_code"), item["name"])
                label = name if ordinal == 1 else f"{name} ({_ordinal_suffix(ordinal)})"
                columns.append(
                    {
                        "key": item_key,
                        "code": item["code"],
                        "label": label,
                        "method_code": item.get("method_code", ""),
                    }
                )
        return columns

    def deduction_columns_of() -> tuple[list[dict], list[dict]]:
        """(أعمدة حصة العامل, أعمدة باقي الاستقطاعات) بترتيب قرار ٢٨/١٢."""
        employee_share: list[dict] = []
        others: list[dict] = []
        seen: dict[str, dict] = {}
        for slip in slips:
            for item_key, item in keyed_items(slip, "deductions"):
                group_key, label, priority = _deduction_group(item, item_key)
                if group_key in seen:
                    continue
                column = {
                    "key": group_key,
                    "code": item["code"],
                    "label": label,
                    "method_code": item.get("method_code", ""),
                    "priority": priority,
                }
                seen[group_key] = column
                (employee_share if priority == 0 else others).append(column)
        # ثابت: الضرائب ← السلف ← باقي البنود بترتيب ظهورها.
        others.sort(key=lambda column: column["priority"])
        return employee_share, others

    def sums_by_key(slip: dict, key: str) -> dict[str, Decimal]:
        return {item_key: _money_of(item["amount"]) for item_key, item in keyed_items(slip, key)}

    def sums_by_group(slip: dict) -> dict[str, Decimal]:
        grouped: dict[str, Decimal] = {}
        for item_key, item in keyed_items(slip, "deductions"):
            group_key = _deduction_group(item, item_key)[0]
            grouped[group_key] = grouped.get(group_key, Decimal("0")) + _money_of(item["amount"])
        # حصة صاحب العمل بند استقطاع كذلك: نفس المبلغ اللي دخل الإجمالي.
        # موظف بلا حصة (غير مؤمَّن) خليته فاضية تظهر «—» بدل 0.00.
        if slip.get("has_employer_share"):
            grouped["GROUP-EMPLOYER-SHARE"] = _money_of(slip["totals"]["employer_share"])
        return grouped

    earnings_columns = earnings_columns_of()
    employee_share_columns, other_deduction_columns = deduction_columns_of()
    # حصة صاحب العمل تظهر مرتين (قرار ٢٨/١٢): عمود استحقاق يدخل الإجمالي،
    # وأول عمود استقطاع يخصمها — فالصف يقفل بلا سطر مستتر.
    employer_columns = (
        [
            {
                "key": "GROUP-EMPLOYER-SHARE",
                "code": "EMPLOYER_SHARE",
                "label": "حصة صاحب العمل",
                "method_code": "employer_insurance",
                "priority": 0,
            }
        ]
        if any(slip.get("has_employer_share") for slip in slips)
        else []
    )
    deduction_columns = employer_columns + employee_share_columns + other_deduction_columns
    # تسوية الضريبة السنوية: الصافي في `result.net_pay` يشملها، وأعمدة الكشف
    # لا تحملها، فبلا عمود لها تنكسر صيغة الصف في شهر التسوية (خصم/ردّ).
    # العمود يظهر فقط لما يكون فيه تسوية، زي القسيمة (قرار ٢٧/١٢).
    tax_settlement_of = {slip["employee"]["code"]: _money_of(slip["totals"]["tax_settlement"]) for slip in slips}
    has_tax_settlement = any(value != 0 for value in tax_settlement_of.values())

    rows = []
    totals = {
        "basic": Decimal("0"),
        "earnings": {column["key"]: Decimal("0") for column in earnings_columns},
        "employee_share": {column["key"]: Decimal("0") for column in employee_share_columns},
        "deductions": {column["key"]: Decimal("0") for column in deduction_columns},
        "earnings_total": Decimal("0"),
        "deductions_total": Decimal("0"),
        "employer_share": Decimal("0"),
        "tax_settlement": Decimal("0"),
        "net": Decimal("0"),
    }
    for slip in slips:
        earnings_by_key = sums_by_key(slip, "earnings")
        deductions_by_group = sums_by_group(slip)
        share = slip["totals"]["employer_share"] if slip.get("has_employer_share") else ""
        earnings_cells = [
            fmt_money(earnings_by_key[column["key"]]) if column["key"] in earnings_by_key else ""
            for column in earnings_columns
        ]
        employee_share_cells = [
            fmt_money(deductions_by_group[column["key"]]) if column["key"] in deductions_by_group else ""
            for column in employee_share_columns
        ]
        deduction_cells = [
            fmt_money(deductions_by_group[column["key"]]) if column["key"] in deductions_by_group else ""
            for column in deduction_columns
        ]
        basic_amount = _money_of(slip["basic_line"]["amount"] if slip.get("basic_line") else slip["totals"]["basic"])
        # الأرقام من تجميع القسيمة نفسه (`grouped`) لا من حساب تاني هنا:
        # مصدر واحد للاثنين، فمايقدروش يختلفوا بالقرش (قرار ٢٨/١٢).
        grouped = slip["grouped"]
        employer_total = _money_of(grouped["employer_share"])
        gross_total = _money_of(grouped["earnings_total"])
        deductions_display_total = _money_of(grouped["deductions_total"])
        row = {
            "code": slip["employee"]["code"],
            "name": slip["employee"]["name"],
            "basic": fmt_money(basic_amount),
            # مرجعي: الأجر التأميني الذي حُسبت عليه الحصتان. لا يدخل أي مجموع.
            "insurance_wage": slip.get("insurance_wage", ""),
            "earnings_cells": earnings_cells,
            "allowances_total": grouped["allowances_total"],
            "employer_share": share,
            "employee_share_cells": employee_share_cells,
            "earnings_total": grouped["earnings_total"],
            "deduction_cells": deduction_cells,
            "deductions_total": grouped["deductions_total"],
            "tax_settlement": slip["totals"]["tax_settlement"],
            # خلية الطباعة: صفر تسوية مش خصم — «—» أصدق من 0.00 في كشف يوقّع.
            "tax_settlement_cell": slip["totals"]["tax_settlement"]
            if _money_of(slip["totals"]["tax_settlement"]) != 0
            else "—",
            "net": slip["totals"]["net"],
        }
        totals["basic"] += basic_amount
        for column in earnings_columns:
            totals["earnings"][column["key"]] += earnings_by_key.get(column["key"], Decimal("0"))
        for column in employee_share_columns:
            totals["employee_share"][column["key"]] += deductions_by_group.get(column["key"], Decimal("0"))
        for column in deduction_columns:
            totals["deductions"][column["key"]] += deductions_by_group.get(column["key"], Decimal("0"))
        totals["earnings_total"] += gross_total
        totals["deductions_total"] += deductions_display_total
        totals["employer_share"] += employer_total
        totals["tax_settlement"] += tax_settlement_of[slip["employee"]["code"]]
        totals["net"] += _money_of(row["net"])
        rows.append(row)

    register = {
        **{key: payload[key] for key in ("company", "cycle", "printed_at")},
        "earnings_columns": earnings_columns,
        "employee_share_columns": employee_share_columns,
        "deduction_columns": deduction_columns,
        "has_tax_settlement": has_tax_settlement,
        "employer_share_in_gross": INCLUDE_EMPLOYER_SHARE_IN_GROSS,
        "rows": rows,
        "totals": {
            "basic": fmt_money(totals["basic"]),
            "earnings": {column["key"]: fmt_money(value) for column["key"], value in totals["earnings"].items()},
            "employee_share": {
                column["key"]: fmt_money(value) for column["key"], value in totals["employee_share"].items()
            },
            "deductions": {column["key"]: fmt_money(value) for column["key"], value in totals["deductions"].items()},
            "earnings_total": fmt_money(totals["earnings_total"]),
            "deductions_total": fmt_money(totals["deductions_total"]),
            "employer_share": fmt_money(totals["employer_share"]),
            "tax_settlement": fmt_money(totals["tax_settlement"]),
            "net": fmt_money(totals["net"]),
        },
        "count": len(rows),
    }
    register["totals_cells"] = _register_totals_cells(register)
    return register


def _register_totals_cells(payload: dict) -> list[str]:
    """صف الإجماليات كخلايا مرتّبة بنفس ترتيب أعمدة الكشف (للقوالب)."""
    totals = payload["totals"]
    return [
        # عمود الكود أولًا (قرار ٢٨/١٢): خلية فارغة، والاسم عليه «الإجمالي».
        "",
        "الإجمالي",
        totals["basic"],
        # الأجر التأميني مرجعي: خلية فارغة بدل مجموع لا معنى له (قرار ٢٨/١٢).
        "",
        *[totals["earnings"][column["key"]] for column in payload["earnings_columns"]],
        totals["employer_share"],
        totals["earnings_total"],
        *[totals["deductions"][column["key"]] for column in payload["deduction_columns"]],
        totals["deductions_total"],
        # التسوية الضريبية قبل الصافي مباشرة: الصافي = إجمالي الاستحقاق −
        # إجمالي الاستقطاع − التسوية.
        *([totals["tax_settlement"]] if payload.get("has_tax_settlement") else []),
        totals["net"],
        "",
    ]


def bank_transfer_rows(cycle: PayrollCycle, *, branch=None, department_id=None, employee_id=None) -> dict:
    """صفوف التحويل البنكي + المستبعدون وأسبابهم.

    المستبعد: من يصرف نقدًا (لا يمر على البنك)، ومن لا رقم حساب له، ومن
    رقمه غير صالح، ومن صافي مستحقه صفر أو سالب. لا يُحذف أحد بصمت:
    كل مستبعد يظهر في ورقة «مراجعة» بسببه.
    """
    rows, problems = [], []
    for payslip in payslip_rows(
        cycle,
        branch=branch,
        department_id=department_id,
        employee_id=employee_id,
        include_bank_reference=True,
    ):
        employee = payslip["employee"]
        net = Decimal(payslip["net_value"])
        if employee["payment_method_code"] != "bank":
            problems.append(
                {
                    "employee_code": employee["code"],
                    "employee_name": employee["name"],
                    "reason": "طريقة الصرف نقدي — ليس تحويلًا بنكيًا",
                }
            )
            continue
        check = check_bank_reference(employee["bank_account"])
        if check["status"] in (REFERENCE_EMPTY, REFERENCE_INVALID):
            problems.append(
                {
                    "employee_code": employee["code"],
                    "employee_name": employee["name"],
                    "reason": check["reason"] or REFERENCE_LABELS[check["status"]],
                }
            )
            continue
        if net <= 0:
            problems.append(
                {
                    "employee_code": employee["code"],
                    "employee_name": employee["name"],
                    "reason": "صافي المستحق صفر أو سالب — لا تحويل",
                }
            )
            continue
        rows.append(
            {
                "cycle_number": cycle.pk,
                "cycle_period": f"{fmt_date(cycle.period_start)} - {fmt_date(cycle.period_end)}",
                "employee_code": employee["code"],
                "employee_name": employee["name"],
                "employee_name_en": employee["name_en"],
                "branch": employee["branch"],
                "bank_name": employee["bank_name"],
                "reference": check["value"],
                "reference_type": REFERENCE_LABELS[check["status"]],
                "amount": fmt_money(net),
                "amount_value": str(net),
                "currency": cycle.company.currency.code,
            }
        )
    total = sum((Decimal(row["amount_value"]) for row in rows), Decimal("0"))
    return {
        "cycle": {
            "id": cycle.pk,
            "label": cycle_label(cycle),
            "status": cycle.status,
            "status_display": cycle.get_status_display(),
        },
        "rows": rows,
        "problems": problems,
        "count": len(rows),
        "total": fmt_money(total),
        "currency": cycle.company.currency.code,
    }


def _bank_values(row: dict, *, amount):
    return [
        row["cycle_number"],
        row["cycle_period"],
        row["employee_code"],
        row["employee_name"],
        row["employee_name_en"],
        row["branch"],
        row["bank_name"],
        row["reference"],
        row["reference_type"],
        amount,
        row["currency"],
    ]


def _csv_amount(row: dict) -> str:
    """مبلغ الملف البنكي بخانتين بلا فرز آلاف: «12211.50» لا «12211.5»
    ولا «12,211.50» — الفاصلة تكسر الأعمدة وقارئ البنك يريد خانتين."""
    return f"{Decimal(row['amount_value']):.2f}"


def bank_workbook(data: dict) -> io.BytesIO:
    """ملف Excel: ورقة «التحويل» بصفوف صالحة فقط، وورقة «مراجعة»
    بكل مستبعد وسببه، وورقة «ملخص» — لا يُسقط أحد بلا أثر.

    openpyxl يُستورد هنا لا في أعلى الملف: استيراده يستغرق ~١٧٠ مللي
    ويُحمّل مع كل استيراد لـhr.views، وأكثر المسارات هناك ليست تصديرًا.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "التحويل البنكي"
    ws.sheet_view.rightToLeft = True
    ws.append(BANK_HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E79")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    from core.excel import neutralise_formula_cells

    for row in data["rows"]:
        ws.append(_bank_values(row, amount=float(Decimal(row["amount_value"]))))
        neutralise_formula_cells(ws[ws.max_row])
    money_column = BANK_HEADERS.index("المبلغ") + 1
    for index in range(2, ws.max_row + 1):
        ws.cell(row=index, column=money_column).number_format = "#,##0.00"
    for index, header in enumerate(BANK_HEADERS, start=1):
        width = max(12, min(28, len(header) + 8))
        ws.column_dimensions[get_column_letter(index)].width = width
    ws.freeze_panes = "A2"

    review = wb.create_sheet("مراجعة")
    review.sheet_view.rightToLeft = True
    review.append(["كود الموظف", "اسم الموظف", "السبب"])
    for cell in review[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="9C0006")
    for problem in data["problems"]:
        review.append([problem["employee_code"], problem["employee_name"], problem["reason"]])
        neutralise_formula_cells(review[review.max_row])
    review.column_dimensions["A"].width = 14
    review.column_dimensions["B"].width = 30
    review.column_dimensions["C"].width = 55

    summary = wb.create_sheet("ملخص")
    summary.sheet_view.rightToLeft = True
    summary.append(["الدورة", data["cycle"]["label"]])
    summary.append(["الحالة", data["cycle"]["status_display"]])
    summary.append(["عدد التحويلات", data["count"]])
    summary.append(["الإجمالي", float(Decimal(data["total"].replace(",", "")))])
    summary.append(["العملة", data["currency"]])
    summary.append(["تاريخ الإنشاء", timezone.localtime().strftime("%d/%m/%Y %H:%M")])
    for row in summary.iter_rows(min_row=1, max_row=summary.max_row, min_col=1, max_col=1):
        row[0].font = Font(bold=True)
    summary.column_dimensions["A"].width = 18
    summary.column_dimensions["B"].width = 32

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def bank_csv(data: dict) -> str:
    """ملف CSV — يُرمَّز UTF-8 مع BOM في الـ view حتى تفتحه Excel العربي سليمًا."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(BANK_HEADERS)
    for row in data["rows"]:
        writer.writerow(_bank_values(row, amount=_csv_amount(row)))
    return out.getvalue()


ALLOWANCE_HEADERS = ["الاسم", "الكود", "الدرجة", "المسمى", "الفرع", "الأساسي قبل", "الأساسي بعد", "الفرق"]
ALLOWANCE_SKIP_HEADERS = ["الاسم", "الكود", "سبب الاستبعاد"]


def salary_increase_workbook(preview: dict, part: str = "rows") -> io.BytesIO:
    """ملف Excel لمعاينة قرار العلاوة: نفس أرقام الشاشة، بصف إجمالي.

    المحاسب يراجع في Excel (قرار أحمد): الأعمدة الثمانية كما في الجدول،
    الأرقام بخانتين وبفواصل آلاف، ورقة RTL ورأس مثبّت. `part="excluded"`
    يخرج ورقة المستبعدين وحدها (الاسم · الكود · السبب) — تصدير مستقل.

    الخلايا النصية تمرّ بـneutralise_formula_cells: اسم موظف يبدأ بـ«=»
    أو «+» يبقى نصًا ولا يُنفَّذ عند فتح الملف.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from core.excel import neutralise_formula_cells

    excluded = part == "excluded"
    headers = ALLOWANCE_SKIP_HEADERS if excluded else ALLOWANCE_HEADERS
    wb = Workbook()
    ws = wb.active
    ws.title = "المستبعدون" if excluded else "اللي هياخدوا"
    ws.sheet_view.rightToLeft = True
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="9C0006" if excluded else "1F4E79")
        cell.alignment = Alignment(horizontal="center", vertical="center")

    if excluded:
        for blocker in preview["blockers"]:
            ws.append([blocker["name"], blocker["code"], blocker["message"]])
            neutralise_formula_cells(ws[ws.max_row])
    else:
        for row in preview["rows"]:
            ws.append(
                [
                    row["name"],
                    row["code"],
                    row.get("grade", ""),
                    row.get("position", ""),
                    row.get("branch", ""),
                    float(Decimal(row["previous_salary"])),
                    float(Decimal(row["new_salary"])),
                    float(Decimal(row["increase"])),
                ]
            )
            neutralise_formula_cells(ws[ws.max_row])
            for column in (6, 7, 8):
                ws.cell(row=ws.max_row, column=column).number_format = "#,##0.00"
        totals = preview["totals"]
        ws.append(
            [
                "الإجمالي",
                f"{preview['count']} موظف",
                "",
                "",
                "",
                float(Decimal(totals["previous"])),
                float(Decimal(totals["new"])),
                float(Decimal(totals["increase"])),
            ]
        )
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)
        for column in (6, 7, 8):
            ws.cell(row=ws.max_row, column=column).number_format = "#,##0.00"

    widths = (28, 12, 16, 20, 16, 14, 14, 14) if not excluded else (28, 12, 60)
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


SALARY_INCREASE_REPORT_HEADERS = ["اسم الموظف", "الأساسي", "العلاوة", "الأساسي الجديد"]


def salary_increase_report_workbook(payload: dict) -> io.BytesIO:
    """ملف Excel لتقرير العلاوات: نفس الأعمدة الأربعة وصف الإجمالي.

    الأعمدة بالترتيب المعتمد عند أحمد (٢٨/١٢): الاسم · الأساسي · العلاوة ·
    الأساسي الجديد، والكود سطر صغير تحت الاسم لا عمود مستقل.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from core.excel import neutralise_formula_cells

    wb = Workbook()
    ws = wb.active
    ws.title = "العلاوات"
    ws.sheet_view.rightToLeft = True
    ws.append(SALARY_INCREASE_REPORT_HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E79")
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row in payload["rows"]:
        ws.append(
            [
                f"{row['name']} ({row['code']})",
                float(Decimal(row["previous_salary"])),
                float(Decimal(row["increase"])),
                float(Decimal(row["new_salary"])),
            ]
        )
        neutralise_formula_cells(ws[ws.max_row])
        for column in (2, 3, 4):
            ws.cell(row=ws.max_row, column=column).number_format = "#,##0.00"

    totals = payload["totals"]
    ws.append(
        [
            f"الإجمالي — {payload['count']} موظف",
            float(Decimal(totals["previous"])),
            float(Decimal(totals["increase"])),
            float(Decimal(totals["new"])),
        ]
    )
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for column in (2, 3, 4):
        ws.cell(row=ws.max_row, column=column).number_format = "#,##0.00"

    for index, width in enumerate((38, 16, 16, 18), start=1):
        ws.column_dimensions[get_column_letter(index)].width = width
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


COMPONENT_HEADERS = [
    "الاسم",
    "الكود",
    "الدرجة",
    "المسمى",
    "الفرع",
    "الأساسي",
    "قيمة البند",
    "الأثر على الصافي",
    "الضريبة",
    "الصافي بعد الضريبة",
]
COMPONENT_SKIP_HEADERS = ["الاسم", "الكود", "سبب الاستبعاد"]


def component_application_workbook(application, part: str = "rows") -> io.BytesIO:
    """ملف Excel لتطبيق بند: نفس جدول الشاشة من اللقطة المحفوظة.

    `part="excluded"` يخرج ورقة المستبعدين وحدها. الأرقام بخانتين وفواصل
    آلاف، الورقة RTL ورأسها مثبّت، والخلايا النصية محيّدة من الصيغ.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from core.excel import neutralise_formula_cells

    excluded = part == "excluded"
    # أعمدة الضريبة والصافي تُعرض للكشف المنفصل وحده: بند «مع المرتب» ضريبته
    # تُحسب داخل الدورة، وورقة تطبيقه ليست مستند صرف.
    separate = not excluded and application.payout_mode == "separate"
    headers = COMPONENT_SKIP_HEADERS if excluded else (COMPONENT_HEADERS if separate else COMPONENT_HEADERS[:8])
    wb = Workbook()
    ws = wb.active
    ws.title = "المستبعدون" if excluded else "تطبيق البند"
    ws.sheet_view.rightToLeft = True
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="9C0006" if excluded else "1F4E79")
        cell.alignment = Alignment(horizontal="center", vertical="center")

    if excluded:
        for item in application.skipped or []:
            ws.append([item.get("name", ""), item.get("code", ""), item.get("reason", "")])
            neutralise_formula_cells(ws[ws.max_row])
    else:
        for row in application.rows or []:
            cells = [
                row.get("name", ""),
                row.get("code", ""),
                row.get("grade", ""),
                row.get("position", ""),
                row.get("branch", ""),
                float(Decimal(row.get("basic_salary") or 0)),
                float(Decimal(row.get("amount") or 0)),
                float(Decimal(row.get("impact") or 0)),
            ]
            if separate:
                cells.append(float(Decimal(row.get("tax") or 0)))
                cells.append(
                    float(Decimal(row.get("net") if row.get("net") is not None else Decimal(row.get("amount") or 0)))
                )
            ws.append(cells)
            neutralise_formula_cells(ws[ws.max_row])
            for column in range(6, len(cells) + 1):
                ws.cell(row=ws.max_row, column=column).number_format = "#,##0.00"
        total_row = [
            f"الإجمالي — {application.applied_count} موظف",
            "",
            "",
            "",
            "",
            "",
            float(Decimal(application.total_amount or 0)),
            float(Decimal(application.total_amount or 0))
            * (
                -1
                if application.component.kind == "deduction"
                else (0 if application.component.kind == "employer_share" else 1)
            ),
        ]
        if separate:
            total_row.append(float(Decimal(application.tax_amount or 0)))
            total_row.append(float(Decimal(application.net_amount or application.total_amount or 0)))
        ws.append(total_row)
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)
        for column in (7, 8):
            ws.cell(row=ws.max_row, column=column).number_format = "#,##0.00"

    widths = (28, 12, 16, 20, 16, 14, 14, 16) if not excluded else (28, 12, 60)
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(index)].width = width
    ws.freeze_panes = "A2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


# --- كشف المكافآت للطباعة ----------------------------------------------------


def bonus_run_sheet(run) -> dict:
    """حزمة ورقة طباعة دورة مكافآت: صف لكل موظف + إجماليات.

    الورقة أربعة أعمدة لدورة «مبلغ ثابت» (الكود · اسم الموظف · المستحق ·
    التوقيع) وخمسة لدورة «نسبة من الأساسي» (الكود · اسم الموظف · الأساسي ·
    المستحق · التوقيع) — لا عمود غيرهما: الورقة تُطبع ليوقّعها الموظف.

    الأساسي يُقرأ من لقطة السطر (basic_salary_snapshot) التي تُكتب وقت
    توليد السطور، فلا يتغيّر المطبوع بعد زيادة راتب. سطر قديم بلا لقطة (أو
    سطر أُدخل يدويًا في دورة نسبة) يُشتق أساسه من المبلغ والنسبة ليبقى
    «الأساسي × النسبة = المستحق» مطابقًا على الورقة، وبلا نسبة معروفة
    يُطبع «—» لا صفر.
    """
    company = run.company
    is_percent = run.calculation == run.Calculation.PERCENT_BASIC
    percent = Decimal(str(run.value or 0))
    lines = run.lines.select_related("employee").order_by(*EMPLOYEE_ORDER, "employee_id")
    rows = []
    total_amount = Decimal("0")
    total_basic = Decimal("0")
    for line in lines:
        amount = Decimal(str(line.amount))
        total_amount += amount
        basic = None
        if is_percent:
            basic = line.basic_salary_snapshot
            if basic is None and percent > 0:
                basic = (amount * Decimal("100") / percent).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if basic is not None:
                total_basic += Decimal(str(basic))
        rows.append(
            {
                "code": line.employee.code,
                "name": line.employee.full_name_ar,
                "basic": fmt_money(basic) if basic is not None else "—",
                "amount": fmt_money(amount),
            }
        )
    return {
        "company": {
            "name": company.name,
            "name_en": company.name_en,
            "tax_number": company.tax_number,
            "phone": company.phone,
            "address": company.address,
            "logo": logo_data_uri(company),
            "currency": company.currency.code,
            "currency_symbol": company.currency.symbol or company.currency.code,
        },
        "run": {
            "title": run.title,
            "component_name": run.component.name_ar,
            "scope_display": run.get_scope_display(),
            "is_percent": is_percent,
            # سطر طريقة الاحتساب على الورقة: دورة بلا قيمة وبسطور يدوية
            # لا يُكتب عليها «مبلغ ثابت 0.00».
            "method_label": (
                f"نسبة {percent.normalize():f}٪ من الأساسي"
                if is_percent
                else (f"مبلغ ثابت {fmt_money(run.value)}" if percent > 0 else "بنود مُدخلة يدويًا")
            ),
            "status": run.status,
            "status_display": run.get_status_display(),
            "target_period_start": fmt_date(run.target_period_start),
            "target_period_end": fmt_date(run.target_period_end),
        },
        "printed_at": timezone.localtime().strftime("%d/%m/%Y %H:%M"),
        "rows": rows,
        "totals": {
            "count": len(rows),
            "basic": fmt_money(total_basic),
            "amount": fmt_money(total_amount),
        },
    }
