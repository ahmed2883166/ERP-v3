"""التقارير التجارية — تُبنى كلها من القيود الفعّالة والمستندات المرحّلة.

قاعدة: كل رقم مصدره قيد فعّال (مرحّل أو معكوس يلغيه قيد العكس،
عبر trial_balance) أو مستند POSTED، فلا يمكن لتقرير أن يختلف عن الدفاتر.
"""

import calendar
import datetime
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db.models import Count, DecimalField, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from accounting.journal_sources import document_type as journal_document_type
from accounting.models import AccountingSettings, ChartOfAccount, JournalEntry, JournalLine
from accounting.services import (
    EFFECTIVE_STATUSES,
    branch_line_q,
    control_account_codes,
    effective_journal_lines,
    effective_linked_journal_q,
    journal_reversal_flips,
    linked_account_code,
    trial_balance,
    vat_account,
)
from core.models import Branch
from hr.models import PayrollCycle, TaxTableVersion
from hr.services import insurance_config_for, money
from countries.services import get_tax_pack, pack_insurance_config
from partners.models import Customer, Supplier

from purchasing.models import (
    PurchaseInvoice,
    PurchaseReturn,
    SupplierAdvance,
    SupplierAdvanceConsumption,
    SupplierPayment,
)
from retail.costing import standard_cost_map, stock_values_for_rows
from retail.models import (
    CustomerAdvance,
    CustomerAdvanceAllocation,
    CustomerAdvanceRecognition,
    CustomerAdvanceRefund,
    CustomerReceipt,
    Product,
    ProductBatch,
    SalesInvoice,
    SalesInvoiceLine,
    SalesReturn,
    Stock,
)
from treasury.models import TreasuryAccount
from django.utils import timezone
from core.clock import today as clock_today


# حسابا المراقبة (بند ٤): 1100/2000 صارا ربطًا لكل شركة. أي كود آخر في
# التقارير (1120، 2020، 2300…) يبقى كما هو؛ وهذه الدالة تعيد كود الربط
# إن وُجد وإلا الكود القياسي، فلا يتغير رقم في أي شركة قائمة.
# ذاكرة أكواد المراقبة داخل التقرير الواحد: تُصفَّر في بداية كل تقرير عام.
# لا تُخزَّن على كائن الشركة: الحارس يقيس التقرير مرتين على الكائن نفسه،
# فالتخزين الدائم يجعل القياس الثاني أرخص باستعلام فيرى «فرقًا» ليس نموًّا.
_CONTROL_CODES_CACHE: dict[int, tuple[str, str]] = {}


def _reset_control_codes():
    """بداية تقرير: لا كود محفوظ من نداء سابق."""
    _CONTROL_CODES_CACHE.clear()


def _control_codes_pair(company):
    """(كود العملاء، كود الموردين) مرة واحدة لكل تقرير — استعلام واحد."""
    cached = _CONTROL_CODES_CACHE.get(company.pk)
    if cached is None:
        cached = control_account_codes(company)
        _CONTROL_CODES_CACHE[company.pk] = cached
    return cached


def _control_code(company, code):
    """كود حساب المراقبة كما هو مربوط لهذه الشركة، وإلا الكود القياسي.

    التقارير قراءة فقط: شركة بلا دليل حسابات (شركات اختبارية، أو دليل لم
    يُبذر بعد) أو ربط غير صالح لا يُسقط التقرير — يرجع الكود القياسي كما
    كان قبل الربط، فتخرج النتيجة نفسها (صفر حركة على حساب غير موجود).
    """
    if code not in ("1100", "2000"):
        return code
    customer, supplier = _control_codes_pair(company)
    return customer if code == "1100" else supplier


def _control_codes(company):
    return {_control_code(company, "1100"), _control_code(company, "2000")}


CENT = Decimal("0.01")

# مجموعات أكواد الدليل الكامل (34 حسابًا) — تُستخدم في قائمة الدخل والميزانية
# والنسب. (تصحيح المرحلة 7: النسخة السابقة غطّت 15 حسابًا فقط فأسقطت
# إيرادات المقاولات والطبّي ومصروفات المرتبات والإهلاك وتكاليف المشاريع،
# فكانت قائمة الدخل والميزانية ناقصتين لأي شركة تستخدمها.)
REVENUE_CODES = {
    "4000",
    "4010",  # إيرادات نقل غير مفوترة (استحقاق التسليم)
    "4100",
    "4200",
    "4210",
    "4220",
    "4300",
    "4310",
    # إيرادات باقات منتهية (4315): إيراد مستقل عن إيراد الخدمة (4310)،
    # بند منفصل في قائمة الدخل بقرار سياسة تسوية الباقة المنتهية.
    "4315",
    # فوائد تقسيط البيع (بند ٥٣): إيراد تمويل من نشاط بيع العربيات، داخل
    # مجمل الربح مثل إيرادات المقاولات (4300) — لا إيراد «آخر».
    "4230",
    # تعجيل سداد أقساط العربيات: الخصم (4235) حساب مقابل للإيراد يُقيَّد
    # مدينًا فيخفض الإيراد، والغرامة (4240) إيراد مستقل — وكلاهما بند
    # إيراد في قائمة الدخل، لا خارج التصنيف.
    "4235",
    "4240",
    "4710",
    "4720",  # أرباح فروق عملة غير محققة
}  # 4220 تعويضات تأمين الأصول
# إيراد النشاط (ق-8): مبيعات/نقل/خدمات/مقاولات/طبي — هو وحده ما يقابل
# تكلفة البضاعة وتكاليف المشاريع في مجمل الربح. الإيرادات الأخرى (4200)
# وأرباح الاستبعاد والتعويضات وفروق العملة (4210/4220/4710/4720) ليست
# نشاطًا، ودخولها المجمل كان يرفع الهامش بلا بيع مقابل (0.4814 بدل 0.4000).
# حساب إيراد مخصص تحت أحد هذه الجذور يرث صفة النشاط، وحساب مربوط بفئة/
# صنف منتج كحساب إيراد كذلك؛ ما عداه إيراد آخر حتى يربطه المستخدم بنشاط.
# البادئات (دفعة ٢) تشمل الحسابات الفرعية بأكوادها حتى لو لم تُربط بأب.
# 4315 «إيرادات باقات منتهية» إيراد من نشاط الشركة الطبي نفسه (خدمة مدفوعة
# لم تُستهلك)، لا إيراد «آخر» — وضعه خارج النشاط كان يقلّل ربحية النشاط الحقيقية.
ACTIVITY_REVENUE_CODES = {"4000", "4010", "4100", "4230", "4300", "4310", "4315"}
ACTIVITY_REVENUE_PREFIXES = ("400", "401", "410", "423", "430", "431")
OTHER_REVENUE_CODES = REVENUE_CODES - ACTIVITY_REVENUE_CODES
COGS_CODES = {"5000"}
PROJECT_COST_CODES = {"6300"}
STD_VARIANCE_CODES = {"5100"}
STOCK_DIFF_CODES = {"5200"}
OTHER_EXPENSE_CODES = {
    "6000",
    "6010",  # مصروفات بنكية وعمولات
    "6100",
    "6110",  # مصروفات التصدير والشحن الخارجي
    "6200",
    "6210",
    "6215",  # مصروف مخصص الإجازات
    "6220",
    "6400",
    "6401",
    "6490",  # بند ٥١: مصروف مخصص مطالبات تأمين (برة تسلسل الإهلاك)
    "5700",  # شطب أدوية مصروفة
    "5710",
    "5720",  # خسائر فروق عملة غير محققة
    "5790",  # فروقات جرد النقدية (عجز/زيادة)
    "5300",  # مصروفات خدمات مشتراة (يُنشأ عند الحاجة)
    "5990",  # فروقات تسوية ضريبية (يُنشأ عند الحاجة)
}  # 6220 مصروف الزكاة
ALL_EXPENSE_CODES = COGS_CODES | PROJECT_COST_CODES | STD_VARIANCE_CODES | STOCK_DIFF_CODES | OTHER_EXPENSE_CODES
ASSET_CODES = {
    "1000",
    "1010",
    "1020",  # صندوق النثريات (يُنشأ عند الحاجة)
    "1100",
    "1120",
    "1125",  # أوراق قبض — شيكات تحت التحصيل (بند ٣٦)
    "1130",  # شيكات برسم التحصيل (مودع للتحصيل) — أصل بين الإيداع والتحصيل
    "1140",  # ضريبة خصم منبع مدينة
    "1150",
    "1155",  # عجز عهدة محمَّل على الموظف (حساب مستقل عن سلف الموظفين)
    "1157",  # HR-17: مديونية صافي المرتب السالب على الموظفين
    "1160",  # عهد الموظفين
    "1170",  # عهد السائقين
    "1180",  # دفعات ومطالبات أصحاب العربيات
    "1190",  # دفعات مقدمة للموردين
    "1200",
    "1210",  # بضاعة مسلّمة لم تُفوتر
    "1220",  # تكلفة نقل مؤجلة لبوالص مسلمة لم تُفوتر
    "1230",  # ذمم غير مفوترة — بوالص مسلمة
    "1235",  # رسوم جمركية عابرة (أصل متداول — يُصفَّر عند استلام الشحنة)
    "1240",  # أعمال تحت التنفيذ (M-101)
    "1260",  # هامش اعتماد مستندي — أصل متداول محجوز لدى البنك
    "1300",
    "1310",
    "1400",
    "1410",
    "1420",  # ذمم تعويضات تأمين الأصول (تُنشأ عند الحاجة)
    "1900",  # حساب جاري بين الفروع (يُنشأ عند أول تحويل بين فرعين)
    "1990",  # إيداعات وتحويلات خزينة غير مصنفة (وسيط)
    "1156",  # مديونية تأمينات الشهر بلا أجر على الموظف
}
LIABILITY_CODES = {
    "2000",
    "2020",  # بضاعة مستلمة لم تُفوتر (GRNI، يُنشأ عند الحاجة)
    "2100",
    "2105",  # شيكات صادرة مستحقة (تُنشأ عند الحاجة) — التزام قصير الأجل
    "2110",
    "2120",  # مصروفات مستحقة
    "2125",  # مخصص الإجازات
    "2130",  # ضريبة خصم منبع مستحقة
    "2140",  # إيرادات مقدمة من العملاء (التزام إيراد مؤجل)
    "2145",  # بند ٥١: إيرادات مقدمة من المرضى (باقات طبية) — التزام إيراد مؤجل
    "2150",  # بند ٥١: مخصص مطالبات التأمين المشكوك في تحصيلها — التزام تقديري
    "2190",  # قبض غير مصنّف (التزام مقابل 1990 الإيداعات في الطريق)
    "2200",
    "2210",
    "2220",  # زكاة مستحقة (تُنشأ عند الحاجة)
    "2300",
    "2320",  # تأمين أصحاب العربيات المحتجَز
    "2321",  # ادخار أصحاب العربيات المحتجَز — التزام للعملاء لا أصل
}
EQUITY_CODES = {"3000", "3100", "3200", "3210"}  # + أرباح مرحلة + احتياطي إعادة تقييم
# الأصول المتداولة (كل الأصول عدا صافي الأصول الثابتة 1400 + 1410).
CURRENT_ASSET_CODES = {
    "1000",
    "1010",
    "1020",
    "1100",
    "1120",
    "1125",  # أوراق قبض — شيكات تحت التحصيل (بند ٣٦)
    "1130",  # شيكات برسم التحصيل (مودع للتحصيل) — أصل متداول
    "1140",
    "1150",
    "1155",
    "1160",
    "1170",
    "1180",
    "1190",
    "1200",
    "1210",
    "1220",
    "1230",  # ذمم غير مفوترة — بوالص مسلمة
    "1235",  # رسوم جمركية عابرة (أصل متداول — يُصفَّر عند استلام الشحنة)
    "1240",  # أعمال تحت التنفيذ (M-101)
    "1260",  # هامش اعتماد مستندي — أصل متداول
    "1300",
    "1310",
    "1420",  # ذمم تعويضات تأمين الأصول — أصل متداول
    "1900",  # جاري بين الفروع — أصل متداول (مستحق على الفرع المستلم)
    "1990",  # إيداعات وتحويلات خزينة غير مصنفة — أصل متداول وسيط
    "1156",  # مديونية تأمينات الموظف — أصل متداول (مستحق على الموظف)
    "1157",  # HR-17: مديونية صافي المرتب السالب — أصل متداول
}
CASH_CODES = {"1000", "1010", "1020"}
# تصنيف التدفقات النقدية حسب الحساب المقابل في القيد.
INVESTING_CODES = {"1400", "1410"}
# ربح/خسارة استبعاد الأصول: جزء من متحصلات البيع الاستثمارية لا
# تدفق تشغيلي. لا تدخل INVESTING_CODES لأنها تُستخدم أيضًا لصافي
# الأصول الثابتة في النسب، فتُفرض استثمارية في التدفقات فقط.
DISPOSAL_GAIN_LOSS_CODES = {"4210", "6401"}
FINANCING_CODES = {"3000", "3100", "3200"}
# حسابات قروض: سحبها وسداد أصلها تمويلي لا تشغيلي، ولو لم تكن في
# الدليل الافتراضي (تُنشأ مخصصة مثل 2400 «قروض بنكية»).
FINANCING_LIABILITY_CODES = {"2400", "2500"}


def _linked_tree_codes(company, *pairs):
    """أكواد أشجار الحسابات المربوطة لأدوار محددة (الحساب وذرّيته).

    للتصنيف في القوائم: الحساب المربوط لدور يدخل مجموعة الدور هو وذرّيته،
    ولو كان كوده مختلفًا عن الكود القياسي.
    """
    from accounting.models import ChartOfAccount
    from accounting.services import linked_account_code
    from retail.accounts import account_tree_ids

    codes_by_id = dict(ChartOfAccount.objects.filter(company=company).values_list("id", "code"))
    codes = set()
    for field, fallback in pairs:
        root = linked_account_code(company, field, fallback)
        codes |= {codes_by_id[pk] for pk in account_tree_ids(company, (root,)) if pk in codes_by_id}
    return codes


def _account_section_map(company):
    """خريطة كود الحساب ← قسم التدفقات (investing/financing/operating).

    التصنيف هرمي: حساب مخصص تابع لحساب استثماري (مثل 1401 تحت 1400)
    أو تمويلي (مثل 3001 تحت 3000) يرث قسم أبيه، فلا يُستبعد حساب
    مخصص من قسمه لمجرد أن كوده غير مدرج في المجموعة الثابتة.
    """
    from accounting.models import ChartOfAccount

    accounts = list(
        ChartOfAccount.objects.filter(company=company).values(
            "code", "parent__code", "name_ar", "kind", "statement_class"
        )
    )
    parent_of = {a["code"]: a["parent__code"] for a in accounts}
    # شجرة حساب الرصيد الافتتاحي المربوط تدخل التمويل ولو كودها مختلف:
    # حساب حقوق ملكية بكود غير 3000/3100/3200 كان يسقط في «تشغيلي»
    # فتظهر مساهمة المالك تدفقًا تشغيليًا.
    financing_codes = FINANCING_CODES | _linked_tree_codes(company, ("opening_equity_account", "3100"))
    section_of = {}
    for a in accounts:
        code = a["code"]
        chain = set()
        node = code
        while node:
            chain.add(node)
            node = parent_of.get(node)
        cls = a.get("statement_class")
        if cls:
            # التصنيف الصريح يحكم القسم: أصل غير متداول استثماري، وحقوق
            # الملكية والخصم غير المتداول تمويلي، وما عداهما تشغيلي.
            if cls == "NON_CURRENT_ASSET":
                section_of[code] = "investing"
            elif cls in ("EQUITY", "NON_CURRENT_LIABILITY"):
                section_of[code] = "financing"
            else:
                section_of[code] = "operating"
            continue
        if chain & INVESTING_CODES:
            section_of[code] = "investing"
        elif chain & financing_codes or chain & FINANCING_LIABILITY_CODES:
            section_of[code] = "financing"
        elif a["kind"] == "liability" and "قرض" in (a["name_ar"] or ""):
            section_of[code] = "financing"
        else:
            section_of[code] = "operating"
    return section_of


def _origin_weights(company, cash_codes, section_of, date_to, branch=None):
    """أوزان أقسام التدفقات لسطور المقابل التي تُسوّي رصيدًا قائمًا.

    سداد موردين (مدين 2000 مقابل نقدية) لا يُصنَّف من حساب السداد
    وحده: أصل الالتزام هو الحاكم — شراء أصل ثابت آجل (مدين 1400
    دائن 2000) ثم السداد تدفق استثماري، وشراء مخزون آجل تشغيلي.
    لذلك تُبنى «شرائح أصل» FIFO لكل حساب مقابل تشغيلي: شريحة عند
    نشأة الرصيد (دائن التزام/مدين أصل — في قيد بلا نقدية أو في قيد
    فيه نقدية جزئية، فيُبنى الجزء الآجل شريحةً كذلك) مصنفة بنسبة
    مقابلات قيد النشأة، وتُستهلك عند التسوية (نقدية أو غيرها) بترتيب
    النشأة. ما لا شريحة له (رصيد افتتاحي مثلًا) يبقى تشغيليًا.
    يعيد {(entry_id, code): {section: amount}} لسطور المقابل النقدية:
    سطر التسوية بقسم أصل الرصيد، وسطر النشأة نفسها بأوزان مقابلها
    (شراء أصل ثابت 40,000 نقدًا و60,000 آجل: النشأة استثمارية).
    """
    from collections import deque

    kinds = dict(ChartOfAccount.objects.filter(company=company).values_list("code", "kind"))
    branch_q = branch_line_q(branch) if branch is not None else None
    lines = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        entry__entry_date__lte=date_to,
    )
    if branch_q is not None:
        lines = lines.filter(branch_q)
    lines = lines.values("entry_id", "entry__entry_date", "account__code", "debit", "credit").order_by(
        "entry__entry_date", "entry_id", "id"
    )
    by_entry = defaultdict(list)
    for line in lines:
        by_entry[line["entry_id"]].append(line)
    lots = defaultdict(deque)  # code -> deque[[section, remaining]]
    result = {}
    for entry_id in sorted(by_entry, key=lambda e: (by_entry[e][0]["entry__entry_date"], e)):
        entry_lines = by_entry[entry_id]
        has_cash = any(l["account__code"] in cash_codes for l in entry_lines)
        for line in entry_lines:
            code = line["account__code"]
            if code in cash_codes or section_of.get(code, "operating") != "operating":
                continue
            kind = kinds.get(code)
            if kind not in ("liability", "asset"):
                continue
            debit, credit = Decimal(line["debit"]), Decimal(line["credit"])
            # نشأة: دائن التزام أو مدين أصل — ولو كان في القيد نقدية.
            # شراء أصل ثابت 100,000 = 40,000 نقدًا + 60,000 آجل: بلا شريحة
            # للمبلغ الآجل (كان الشرط `not has_cash`) يُسجَّل الالتزام نفسه
            # تدفقًا تشغيليًا +60,000 في قيد الشراء، ثم يُسجَّل سداده
            # تشغيليًا −60,000، فتطلع الاستثمارية −100,000 مرة واحدة
            # والتشغيلية تتلوث بمبلغ ليس تدفقًا تشغيليًا.
            created = credit if kind == "liability" else debit
            settled = debit if kind == "liability" else credit
            if created > 0:
                # مقابلات النشأة: الطرف الآخر من القيد عدا النقدية والحساب نفسه.
                others = [l for l in entry_lines if l["account__code"] not in cash_codes and l["account__code"] != code]
                weights = defaultdict(Decimal)
                for other in others:
                    amount = Decimal(other["debit"]) if kind == "liability" else Decimal(other["credit"])
                    if amount > 0:
                        section = section_of.get(other["account__code"], "operating")
                        # رصيد نشأ من حقوق ملكية (رصيد افتتاحي/رأس مال):
                        # تسويته نقدًا تدفق تشغيلي — تحصيل رصيد عميل
                        # افتتاحي ليس تمويلًا، وسداد رصيد مورّد افتتاحي
                        # ليس تمويلًا. التمويل يبقى لقيد التمويل نفسه.
                        if section not in ("operating", "investing"):
                            section = "operating"
                        weights[section] += amount
                total = sum(weights.values(), Decimal("0"))
                if total <= 0:
                    weights = defaultdict(Decimal, {"operating": created})
                    total = created
                for section, weight in weights.items():
                    lots[code].append([section, created * weight / total])
                if has_cash:
                    # في قيد بنقدية يُصنَّف سطر النشأة نفسه بأوزان مقابلها،
                    # فلا يظهر تدفق تشغيلي مقابل نشأة التزام شراء أصل.
                    merged = result.setdefault((entry_id, code), defaultdict(Decimal))
                    for section, weight in weights.items():
                        merged[section] += created * weight / total
            if settled > 0:
                remaining = settled
                consumed = defaultdict(Decimal)
                while remaining > 0 and lots[code]:
                    section, available = lots[code][0]
                    take = min(available, remaining)
                    consumed[section] += take
                    remaining -= take
                    if take == available:
                        lots[code].popleft()
                    else:
                        lots[code][0][1] = available - take
                if remaining > 0:
                    consumed["operating"] += remaining
                if has_cash:
                    key = (entry_id, code)
                    merged = result.setdefault(key, defaultdict(Decimal))
                    for section, amount in consumed.items():
                        merged[section] += amount
    return result


def _money(value) -> str:
    return str(Decimal(value or "0").quantize(CENT, rounding=ROUND_HALF_UP))


def _account_net(rows, codes):
    """صافي حسابات بأكواد معينة: مدين − دائن لحسابات الأصول/المصروفات،
    والعكس لحسابات الخصوم/حقوق الملكية/الإيرادات."""
    total = Decimal("0")
    for row in rows:
        if row["code"] in codes:
            net = Decimal(row["debit"] or "0") - Decimal(row["credit"] or "0")
            if row["kind"] in ("liability", "equity", "revenue"):
                net = -net
            total += net
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def activity_revenue_codes(company, revenue_codes, product_codes=None):
    """أكواد حسابات إيراد النشاط — تصنيف واحد مشترك بين قائمة الدخل واللوحة.

    ``revenue_codes``: أكواد حسابات الإيراد الظاهرة في الفترة (أو في نطاق
    الرسم). ``product_codes``: نتيجة ``_product_account_codes`` إن كانت
    محسوبة عند المنادي — تمريرها يمنع استعلامين مكرّرين على مسار اللوحة
    التي تنادي القائمة والرسم معًا.

    القاعدة نفسها كانت مكتوبة داخل ``income_statement`` وحدها؛ نسخة ثانية
    في اللوحة كانت ستنحرف عنها مع أول حساب مخصص أو ربط فئة/صنف.
    """
    if product_codes is None:
        product_codes = _product_account_codes(company)
    activity = set(ACTIVITY_REVENUE_CODES) | set(product_codes.get("revenue") or ())
    present = set(revenue_codes)
    # بادئات دفعة ٢: حساب فرعي بكوده تحت جذر نشاط نشاطٌ ولو بلا أب مربوط.
    activity |= {code for code in present if code.startswith(ACTIVITY_REVENUE_PREFIXES)}
    unclassified = present - activity - OTHER_REVENUE_CODES
    if unclassified:
        # حساب إيراد مخصص: صفته من شجرته — تحت جذر نشاط = نشاط.
        parent_of = dict(ChartOfAccount.objects.filter(company=company).values_list("code", "parent__code"))

        def _is_activity(code):
            node, seen = code, set()
            while node and node not in seen:
                if node in activity:
                    return True
                seen.add(node)
                node = parent_of.get(node)
            return False

        activity |= {code for code in unclassified if _is_activity(code)}
    return activity


def income_statement(company, date_from, date_to, branch=None, product_codes=None) -> dict:
    """قائمة الدخل لفترة: إيرادات − تكلفة بضاعة − مصروفات = صافي الربح.

    قيود الإقفال مستبعدة — وإلا أظهرت القائمة صفرًا بعد إقفال السنة
    نفسها، مع أن الربح الحقيقي للفترة ثابت (الإقفال يبقى في ميزان
    المراجعة والميزانية عبر 3200).
    branch: فرع واحد فقط — تُصفّى قيود الفترة بفرعها، فيتفق إيراد
    الداش بورد مع ميزان الفرع نفسه.
    """
    rows = trial_balance(
        company, date_from=date_from, date_to=date_to, exclude_closing=True, branch=branch, with_opening=False
    )["rows"]
    # الإجماليات بحسب النوع حتى لا يسقط حساب إيراد/مصروف مخصص أو
    # منشأ عند الحاجة؛ التصنيفات الفرعية تبقى بمجموعات الأكواد.
    # فائض الجرد كان يُعترف به داخل 4200 فيظهر ضمن «إيراد» القائمة
    # (2025: إيراد 8,465 بدل مبيعات 8,400). يُفصل الآن بندًا مستقلًا
    # كالعجز في 5200، فيبقى رقم الإيراد مبيعاتٍ خالصة والصافي كما هو.
    stock_surplus = _stock_surplus_net(company, date_from, date_to, branch)
    # احتياطي تصنيف الحسابات (قرار ٢ يناير): الشركات القديمة قد تحمل حساب
    # إيراد 4xxx مصنّفًاasset/expense أو بلا نوع، فيسقط الإيراد كله من
    # القائمة ويظهر «مجمل الربح» وحده. القاعدة: التصنيف الصحيح هو الأصل،
    # والاحتياطي بالكود يعمل فقط للحسابات المصنّفة غلط — ويُعلَن للمستخدم.
    classification_warnings: list[dict] = []
    fallback_revenue_rows = [row for row in rows if row["code"].startswith("4") and row["kind"] != "revenue"]
    fallback_revenue = ZERO
    for row in fallback_revenue_rows:
        amount = Decimal(row["credit"] or "0") - Decimal(row["debit"] or "0")
        if amount == 0:
            continue
        fallback_revenue += amount
        classification_warnings.append(
            {
                "code": row["code"],
                "name": row["account"],
                "kind": row["kind"],
                "treated_as": "revenue",
                "reason": "حساب 4xxx مصنّف على غير «إيراد» — حُسب إيرادًا بالكود.",
            }
        )
    revenue = _kind_net(rows, "revenue") + fallback_revenue - stock_surplus
    # تكلفة المبيعات: الأكواد الافتراضية + أي حساب اختارته فئة منتجات
    # أو صنف (الربط على مستوى الفئة/الصنف في شاشة التصنيفات).
    # أكواد تكلفة البضاعة مرة واحدة: نفس المجموعة تُستخدم في الإجمالي
    # وفي تصنيف البنود، فنداء _product_account_codes مرة ثانية كان يضيف
    # استعلامًا على مسار لوحة المعلومات التي تنادي القائمة أيضًا.
    if product_codes is None:
        product_codes = _product_account_codes(company)
    cogs_codes = set(COGS_CODES) | set(product_codes["cogs"])
    # احتياطي تكلفة المبيعات: أكواد 5000–5099 المصنّفة «مصروف» وغير المدرجة
    # في مجموعات أخرى. النطاق مقصود: 5100 فروق معيارية و5200 فروق مخزون
    # و5300 خدمات مشتراة لها بنودها؛ وتوسيع النطاق لبقية 5xxx كان هيبلع
    # المصروفات في التكلفة. في الدليل القياسي لا كود إضافي هنا (5000 مدرج
    # أصلًا)، والاحتياطي يغطي الأكواد الفرعية مثل 5010/5020.
    for row in rows:
        code = row["code"]
        if (
            row["kind"] == "expense"
            and code.startswith("5")
            and code.isdigit()
            and 5000 <= int(code) <= 5099
            and code not in cogs_codes
            and code not in STD_VARIANCE_CODES
            and code not in STOCK_DIFF_CODES
            and code != "5300"
        ):
            amount = Decimal(row["debit"] or "0") - Decimal(row["credit"] or "0")
            if amount == 0:
                continue
            cogs_codes.add(code)
            classification_warnings.append(
                {
                    "code": code,
                    "name": row["account"],
                    "kind": row["kind"],
                    "treated_as": "cogs",
                    "reason": "حساب تكلفة 5xxx غير مدرج في مجموعات التكلفة — حُسب تكلفة مبيعات.",
                }
            )
    cogs = _account_net(rows, cogs_codes)
    project_costs = _account_net(rows, PROJECT_COST_CODES)
    # خدمات مشتراة مباشرة (5300) تكلفة نشاط خدمي مباشرة كتكاليف المشاريع:
    # بقاؤها أسفل المجمل كان يضخّم مجمل ربح شركة مقاولات/خدمات (إيراد بلا
    # تكلفته المباشرة) ويضخّم هامش المجمل في النسب.
    direct_service_costs = _account_net(rows, {"5300"})
    direct_activity_costs = project_costs + direct_service_costs
    std_variance = _account_net(rows, STD_VARIANCE_CODES)
    stock_diff = _account_net(rows, STOCK_DIFF_CODES)
    # حساب 4xxx مصنّف «مصروف» دخل الإيراد بالاحتياطي، فلازم يخرج من
    # المصروفات وإلا انحسب مرتين (إيراد ومصروف).
    reclassified_from_expense = sum(
        (
            Decimal(row["debit"] or "0") - Decimal(row["credit"] or "0")
            for row in fallback_revenue_rows
            if row["kind"] == "expense"
        ),
        ZERO,
    )
    other_expenses = (
        _kind_net(rows, "expense")
        - cogs
        - project_costs
        - direct_service_costs
        - std_variance
        - stock_diff
        - reclassified_from_expense
    )
    # مجمل ربح النشاط (ق-8): إيراد النشاط وحده ناقص تكلفته المباشرة
    # (بضاعة + مشاريع + خدمات مشتراة مباشرة). الإيرادات الأخرى أسفل
    # المجمل، فلا يرفع ربح عملة أو تعويض هامش البيع، ولا تبقى تكلفة
    # المشروع/الخدمة أسفل مجملٍ يحمل إيرادها. صافي الربح كما هو.
    activity_codes = activity_revenue_codes(
        company,
        {row["code"] for row in rows if row["kind"] == "revenue"},
        product_codes=product_codes,
    )
    # فائض الجرد داخل 4200 (إيراد آخر) وقد فُصل أصلًا من `revenue`،
    # فإيراد النشاط لا يمسّه، والإيراد الآخر = الباقي بلا الفائض.
    activity_revenue = _account_net(rows, activity_codes)
    other_revenue = revenue - activity_revenue
    gross_profit_before_direct = activity_revenue - cogs
    gross_profit = gross_profit_before_direct - direct_activity_costs
    net_income = gross_profit + other_revenue - std_variance - stock_diff - other_expenses + stock_surplus
    # بنود القائمة بالحساب: ورقة الطباعة تعرض كل بند بسطر (مدين/دائن/رصيد)
    # تحت بنده، فالإجماليات وحدها لا تكفي. البنود تُصنَّف بنفس مجموعات
    # الأكواد المستخدمة في الإجماليات أعلاه، فلا يظهر سطر في غير بنده.
    _buckets = {
        "activity_revenue": [],
        "cogs": [],
        "project_costs": [],
        "other_revenue": [],
        "standard_cost_variance": [],
        "stock_difference": [],
        "other_expenses": [],
    }
    for row in rows:
        if row["kind"] not in ("revenue", "expense"):
            continue
        # نفس عُرف الإجماليات: الإيراد دائن موجب، والمصروف مدين موجب،
        # فمجموع سطور البند يساوي إجماليه بلا قلب إشارة في الورقة.
        if row["kind"] == "revenue":
            amount = Decimal(row["credit"] or "0") - Decimal(row["debit"] or "0")
        else:
            amount = Decimal(row["debit"] or "0") - Decimal(row["credit"] or "0")
        code = row["code"]
        if row["kind"] == "revenue":
            key = "activity_revenue" if code in activity_codes else "other_revenue"
        elif code in cogs_codes:
            key = "cogs"
        elif code in PROJECT_COST_CODES or code == "5300":
            key = "project_costs"
        elif code in STD_VARIANCE_CODES:
            key = "standard_cost_variance"
        elif code in STOCK_DIFF_CODES:
            key = "stock_difference"
        else:
            key = "other_expenses"
        if code == "4200" and stock_surplus:
            # فائض الجرد بند مستقل أسفل القائمة: يُخصم من سطر 4200 هنا
            # حتى يساوي مجموع سطور الإيرادات الأخرى إجماليها بلا تكرار.
            amount -= stock_surplus
        if amount == 0:
            continue
        _buckets[key].append(
            {
                "code": code,
                "name": row["account"],
                "debit": _money(row["debit"]),
                "credit": _money(row["credit"]),
                "balance": _money(amount),
            }
        )
    _income_totals = {
        "activity_revenue": activity_revenue,
        "cogs": cogs,
        "project_costs": direct_activity_costs,
        "other_revenue": other_revenue,
        "standard_cost_variance": std_variance,
        "stock_difference": stock_diff,
        "other_expenses": other_expenses,
    }
    # ---- تقسيم المصروفات التشغيلية (٢٨/١٢) ----
    # «other_expenses» كان بندًا واحدًا يكدّس كل مصروف غير مباشر. القائمة
    # المحاسبية تفصل: بيعية وتوزيعية · إدارية وعمومية · إهلاك · أخرى.
    # الإهلاك يُقرأ من الحساب المربوط على الأصل/فئته (`depreciation_expense_account`)
    # ويُسقط على 6400 الافتراضي لو مفيش ربط — بلا حساب جديد وبلا كود مخترع.
    from assets.models import Asset, AssetCategory

    _mapped_depreciation = {
        code
        for model in (Asset, AssetCategory)
        for code in model.objects.filter(company=company).values_list("depreciation_expense_account__code", flat=True)
        if code
    }
    # التقسيم على مستوى **الأكواد** لا المبالغ: كل سطر يقع في مجموعة واحدة
    # فقط، فمجموع المجموعات = إجمالي المصروفات بالقرش (اختبار مثبِّت).
    _expense_split_codes = {
        "selling_expenses": {"6100", "6110"},
        # 5990 فروقات تسوية ضريبية و5790 فروق جرد نقدية: ليست عمومية وإدارية،
        # فتقع في «مصروفات أخرى» (الافتراضي) بدل تحميلها على بند لا يخصها.
        "admin_expenses": {"6000", "6010", "6200", "6210", "6215"},
        "depreciation_expense": {"6400"} | _mapped_depreciation,
    }
    _split_buckets = {key: [] for key in _expense_split_codes}
    _split_buckets["misc_expenses"] = []
    for line in _buckets["other_expenses"]:
        for key, codes in _expense_split_codes.items():
            if line["code"] in codes:
                _split_buckets[key].append(line)
                break
        else:
            _split_buckets["misc_expenses"].append(line)
    _split_totals = {
        key: sum((Decimal(line["balance"]) for line in lines), Decimal("0")) for key, lines in _split_buckets.items()
    }
    _income_labels = {
        "activity_revenue": "إيراد النشاط",
        "cogs": "تكلفة البضاعة المباعة",
        "project_costs": "تكاليف مباشرة (مشاريع وخدمات مشتراة)",
        "other_revenue": "إيرادات أخرى",
        "standard_cost_variance": "فروق التكلفة المعيارية",
        "stock_difference": "فروق المخزون",
    }
    _expense_labels = {
        "selling_expenses": "مصروفات بيعية وتوزيعية",
        "admin_expenses": "مصروفات إدارية وعمومية",
        "depreciation_expense": "الإهلاك",
        "misc_expenses": "مصروفات أخرى",
    }
    sections = [
        {
            "key": key,
            "label": _income_labels[key],
            "total": _money(_income_totals[key]),
            "lines": sorted(_buckets[key], key=lambda line: line["code"]),
        }
        for key in _income_labels
    ]
    sections += [
        {
            "key": key,
            "label": _expense_labels[key],
            "total": _money(_split_totals[key]),
            "lines": sorted(_split_buckets[key], key=lambda line: line["code"]),
        }
        for key in _expense_labels
    ]
    if stock_surplus:
        # بند مشتق من قيود تسوية المخزون (4200) لا من حساب واحد: بلا سطور
        # حسابية، وإجماليه يدخل في صافي الربح أسفل القائمة.
        sections.append(
            {
                "key": "stock_surplus",
                "label": "فائض الجرد",
                "total": _money(stock_surplus),
                "lines": [],
            }
        )
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "revenue": _money(revenue),
        "activity_revenue": _money(activity_revenue),
        "other_revenue": _money(other_revenue),
        "classification_warnings": classification_warnings,
        "gross_profit_basis_ar": "إيرادات النشاط − تكلفة البضاعة − التكاليف المباشرة (مشاريع وخدمات مشتراة)؛ الإيرادات الأخرى أسفل المجمل",
        "cogs": _money(cogs),
        "gross_profit": _money(gross_profit),
        "gross_profit_note_ar": (
            "مجمل الربح = إيرادات النشاط (مبيعات/نقل/خدمات/مقاولات/طبي) − تكلفة البضاعة "
            "− التكاليف المباشرة (مشاريع وخدمات مشتراة)؛ الإيرادات الأخرى وفروق العملة أسفل المجمل لا داخله."
        ),
        "gross_profit_before_direct_activity_costs": _money(gross_profit_before_direct),
        "direct_activity_costs": _money(direct_activity_costs),
        "direct_service_costs": _money(direct_service_costs),
        "project_costs": _money(project_costs),
        "standard_cost_variance": _money(std_variance),
        "stock_difference": _money(stock_diff),
        "stock_surplus": _money(stock_surplus),
        "other_expenses": _money(other_expenses),
        # مجموع المجموعات الأربع = other_expenses بالقرش (اختبار مثبِّت).
        "selling_expenses": _money(_split_totals["selling_expenses"]),
        "admin_expenses": _money(_split_totals["admin_expenses"]),
        "depreciation_expense": _money(_split_totals["depreciation_expense"]),
        "misc_expenses": _money(_split_totals["misc_expenses"]),
        "expense_groups": {key: _money(value) for key, value in _split_totals.items()},
        "depreciation_mapped": bool(_mapped_depreciation),
        # أساس كل بند مرتبط (اختيار «ب»): الربط على الفئة/الصنف أولًا،
        # والافتراضي مُعلَن لا مخفي. لا استعلام جديد: نفس مجموعات الأكواد.
        "mapping_notes": [
            {
                "key": "activity_revenue",
                "mapped": bool(product_codes.get("revenue")),
                "note_ar": (
                    "إيراد النشاط: حسابات مربوطة على فئات/أصناف المنتجات."
                    if product_codes.get("revenue")
                    else "إيراد النشاط: لا ربط على فئات/أصناف — التصنيف بالحسابات الافتراضية وشجرة الحسابات."
                ),
            },
            {
                "key": "cogs",
                "mapped": bool(product_codes.get("cogs")),
                "note_ar": (
                    "تكلفة البضاعة: حسابات مربوطة على فئات/أصناف المنتجات + الأكواد الافتراضية."
                    if product_codes.get("cogs")
                    else "تكلفة البضاعة: لا ربط على فئات/أصناف — الأكواد الافتراضية فقط."
                ),
            },
            {
                "key": "depreciation_expense",
                "mapped": bool(_mapped_depreciation),
                "note_ar": (
                    "الإهلاك: حسابات مربوطة على الأصل/فئة الأصل."
                    if _mapped_depreciation
                    else "الإهلاك: لا ربط على الأصل/فئته — الحساب الافتراضي 6400."
                ),
            },
        ],
        "net_income": _money(net_income),
        "sections": sections,
    }


def _stock_surplus_net(company, date_from, date_to, branch=None):
    """فائض الجرد المعترف به إيرادًا (4200) من قيود تسوية المخزون وحدها.

    قيود `stock_adjustment` تحمل الزيادة دائنة على 4200 والعجز مدينًا على
    5200؛ نأخذ صافي 4200 في تلك القيود فقط، فلا يدخل في الحساب أي إيراد
    آخر على 4200 (خدمات، مبيعات متنوعة).
    """
    # كود إيراد فائض الجرد من ربط الشركة، لا 4200 المحفور: شركة بدليل
    # مخصص كانت خسارة/فائض الجرد تظهر بصفر في القائمة.
    # الربط يُقرأ داخل نفس الاستعلام (Subquery) لا باستدعاء منفصل: قراءة
    # الإعدادات كانت تضيف استعلامين (SELECT ثم INSERT عند أول طلب) على كل
    # تقرير، وهو ما تكشفه حدود عدد الاستعلامات في اختبارات الأداء.
    linked_code = Subquery(
        AccountingSettings.objects.filter(
            company=company,
            bank_income_account__company=company,
            bank_income_account__is_active=True,
        ).values("bank_income_account__code")[:1]
    )
    lines = effective_journal_lines(company).filter(
        entry__source_type="stock_adjustment",
        account__code=Coalesce(linked_code, Value("4200")),
    )
    if date_from:
        lines = lines.filter(entry__entry_date__gte=date_from)
    if date_to:
        lines = lines.filter(entry__entry_date__lte=date_to)
    if branch is not None:
        lines = lines.filter(branch_line_q(branch))
    total = Decimal("0")
    for line in lines:
        total += Decimal(line.credit or 0) - Decimal(line.debit or 0)
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def _kind_net(rows, kind):
    """صافي كل حسابات نوع واحد في اتجاهها الطبيعي — يشمل الحسابات
    المنشأة عند الحاجة وأي حساب مخصص، فلا يسقط رصيد من الميزانية
    لمجرد أن كوده غير مدرج في مجموعة أكواد."""
    total = Decimal("0")
    for row in rows:
        if row["kind"] != kind:
            continue
        net = Decimal(row["debit"] or "0") - Decimal(row["credit"] or "0")
        if kind in ("liability", "equity", "revenue"):
            net = -net
        total += net
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def _clearing_codes(company):
    """أكواد حساب جاري بين الفروع (1900) وفروعه.

    1900 أصل في الدليل لأن رصيده المدين مستحق على الفرع المستلم؛ لكن
    الفرع المستلم نفسه يحمل الرصيد دائنًا (عليه للفرع المرسل)، فتصنيفه
    أصلًا يُظهره بأصل سالب. ميزانية الفرع تعيد تصنيفه حسب اتجاه الرصيد،
    بينما يبقى موحدًا على مستوى الشركة (طرفا التحويل يتقاصّان = صفر).
    """
    accounts = list(ChartOfAccount.objects.filter(company=company).values("code", "parent__code"))
    parent_of = {a["code"]: a["parent__code"] for a in accounts}
    codes = set()
    for code in parent_of:
        node, seen = code, set()
        while node and node not in seen:
            if node == "1900":
                codes.add(code)
                break
            seen.add(node)
            node = parent_of.get(node)
    return codes


# مجموعات ورقة الميزانية المطبوعة: كل بند باسمه ورصيده تحت مجموعته.
# كلمات تدل على أن القرض/الالتزام متداول: الجزء المستحق خلال سنة أو
# الجزء المتداول من قرض طويل الأجل. تُفحص قبل قاعدة كلمة «قرض».
CURRENT_LOAN_MARKERS = ("قصير الأجل", "قصيرة الأجل", "قصير الاجل", "قصيرة الاجل", "الجزء المتداول", "جزء متداول")


_BALANCE_SECTION_LABELS = {
    "current_assets": "أصول متداولة",
    "non_current_assets": "أصول غير متداولة",
    "assets": "الأصول",
    "current_liabilities": "خصوم متداولة",
    "non_current_liabilities": "خصوم طويلة الأجل",
    "liabilities": "الخصوم",
    "equity": "حقوق الملكية",
    "unclassified_assets": "بنود غير مصنفة (أصول)",
    "unclassified_liabilities": "بنود غير مصنفة (خصوم)",
}


def _closed_year_result(company, as_of_date, branch=None):
    """نتيجة سنة **مقفولة** من قيد إقفالها، أو None لو الفترة مفتوحة.

    القاعدة المعتمدة: نتيجة سنة مقفولة تظهر **داخل حقوق الملكية** (الأرباح
    المرحلة 3200)، ولا تُعرض في سطر «صافي ربح الفترة» — فقراءة الميزان بعد
    الإقفال ترجع صفرًا، وهذا هو الصواب لا العيب. لكن الرقم نفسه يبقى مطلوبًا
    للعرض، فيُقرأ من قيد الإقفال: صافي أثره على حسابات النتيجة (مدين − دائن)
    هو نفسه ما نُقل إلى 3200. الحقل وصفي فقط: لا يدخل في صافي ربح الفترة
    ولا في أي إجمالي، فالميزانية تبقى متوازنة بنفس أرقامها.

    None حين: لا سنة مالية تغطي التاريخ، أو السنة مفتوحة، أو سنة مقفولة بلا
    قيد إقفال مسجَّل — فلا يُضاف حقل ولا تتغير أي قراءة قديمة.
    """
    from core.models import FiscalYear

    fiscal_year = (
        FiscalYear.objects.filter(company=company, start_date__lte=as_of_date, end_date__gte=as_of_date)
        .order_by("-start_date")
        .first()
    )
    if fiscal_year is None or not fiscal_year.is_closed:
        return None
    qs = effective_journal_lines(company).filter(
        entry__source_type="closing",
        entry__entry_date__gte=fiscal_year.start_date,
        entry__entry_date__lte=fiscal_year.end_date,
        account__kind__in=("revenue", "expense"),
    )
    if branch is not None:
        qs = qs.filter(branch_line_q(branch))
    totals = qs.aggregate(debit=Sum("debit"), credit=Sum("credit"))
    if not (totals.get("debit") or totals.get("credit")):
        return None
    # سطور الإقفال تعكس أرصدة النتيجة: الإيراد يُدان والمصروف يُدان له،
    # فـ(مدين − دائن) على حسابات النتيجة = صافي الربح المنقول إلى 3200.
    return (totals["debit"] or ZERO) - (totals["credit"] or ZERO)


def _inter_branch_clearing(company, as_of_date, branch=None):
    """صافي جاري الفروع (1900) في نطاق التقرير، والملغى منه في التجميع.

    كل فرع يحمل طرفه: مدين (مستحق على الفرع المستلم) في المرسل، دائن في
    المستلم. فمجموع ميزانيات الفروع يزيد عن الميزانية المجمّعة بمقدار
    الجاري المدين، والمجمع يلغيه لأن الطرفين فيه. يُعاد (الصافي، الملغى):
    الصافي هو رصيد 1900 في نطاق التقرير، والملغى هو مجموع الأرصدة المدينة
    على مستوى الفروع — وهو الفرق الذي يجب أن يُعرض سطرًا في التجميع.
    """
    codes = _clearing_codes(company)
    if not codes:
        return ZERO, ZERO
    qs = effective_journal_lines(company).filter(account__code__in=codes, entry__entry_date__lte=as_of_date)
    if branch is not None:
        qs = qs.filter(branch_line_q(branch))
        totals = qs.aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (totals["debit"] or ZERO) - (totals["credit"] or ZERO), ZERO
    nets = {}
    for row in qs.values("branch_id").annotate(debit=Sum("debit"), credit=Sum("credit")):
        nets[row["branch_id"]] = (row["debit"] or ZERO) - (row["credit"] or ZERO)
    net = sum(nets.values(), ZERO)
    eliminated = sum((value for value in nets.values() if value > 0), ZERO)
    return net, eliminated


def balance_sheet(company, as_of_date, branch=None) -> dict:
    """الميزانية في تاريخ: أصول = خصوم + حقوق ملكية + صافي ربح كل الفترات.

    الإجماليات بحسب نوع الحساب لا بمجموعات أكواد، حتى تدخل الأرباح
    المرحلة (3200) بعد الإقفال والمصروفات المستحقة (2120) وبضاعة
    مستلمة لم تُفوتر (2020) والتأمين المحتجَز (2320) وفروق العملة
    (4710/5710) وأي حساب منشأ عند الحاجة — فتتوازن الميزانية دائمًا.
    branch: فرع واحد فقط — تُصفّى القيود بفرعها.
    """
    rows = trial_balance(company, date_to=as_of_date, branch=branch)["rows"]
    assets = _kind_net(rows, "asset")
    liabilities = _kind_net(rows, "liability")
    equity = _kind_net(rows, "equity")
    clearing_codes = set()
    clearing = Decimal("0")
    if branch is not None:
        # جاري بين الفروع في ميزانية الفرع: دائن (الفرع المستلم) التزامٌ
        # عليه للفرع المرسل لا أصل سالب، ومدين (المرسل) يبقى أصلًا.
        # الإعادة تصنيف لا تُغيّر المعادلة: النقل بين البندين متساوٍ.
        clearing_codes = _clearing_codes(company)
        for row in rows:
            if row["code"] in clearing_codes:
                clearing += Decimal(row["debit"] or "0") - Decimal(row["credit"] or "0")
        if clearing < 0:
            assets -= clearing
            liabilities += -clearing
    # نفس إعادة التصنيف تسري على التقسيم متداول/غير متداول وعلى أقسام
    # الشاشة: كانت الإجماليات تصنّف 1900 الدائن التزامًا والتقسيم/الأقسام
    # تعرضه أصلًا سالبًا، فيختلف مجموع الأقسام عن إجمالي الميزانية.
    _clearing_reclass = clearing_codes if branch is not None and clearing < 0 else set()
    inter_branch_clearing, inter_branch_eliminated = _inter_branch_clearing(company, as_of_date, branch)
    # تقسيم متداول/غير متداول: يُعرض حين يكون للحسابات تصنيف صريح
    # (statement_class)، وإلا يبقى البند غائبًا فلا يتغير شكل التقرير
    # لشركة لم تُصنَّف حساباتها بعد.
    from accounting.models import ChartOfAccount as _CoA

    # دليل الحسابات يُقرأ باستعلام واحد، وكل المشتقات (التصنيف، الأب،
    # الاسم، الحسابات التقديرية) تُبنى منه في الذاكرة — لا استعلامات
    # إضافية على مسار لوحة المعلومات التي تنادي الميزانية أيضًا.
    _accounts = list(
        _CoA.objects.filter(company=company)
        .values("code", "name_ar", "kind", "parent__code", "statement_class", "statement_class_estimated")
        .order_by("code")
    )
    _classes = {account["code"]: account["statement_class"] for account in _accounts}
    _parents = {account["code"]: account["parent__code"] for account in _accounts}
    _names = {account["code"]: account["name_ar"] for account in _accounts}

    def _class_of(code, kind):
        """تصنيف الحساب في القوائم: تصريح المستخدم، وإلا قاعدة الشجرة."""
        cls = _classes.get(code)
        if cls:
            return cls
        if kind == "asset":
            node, seen = code, set()
            while node and node not in seen:
                if node in INVESTING_CODES:
                    return "NON_CURRENT_ASSET"
                seen.add(node)
                node = _parents.get(node)
            return "CURRENT_ASSET"
        if kind == "liability":
            node, seen = code, set()
            while node and node not in seen:
                name = _names.get(node) or ""
                if "قرض" in name or "قروض" in name:
                    # الجزء المتداول من القرض طويل الأجل التزام **متداول**
                    # (معيار المحاسبة): «قرض قصير الأجل» و«الجزء المتداول من
                    # القروض» كانا يُصنَّفان غير متداول لمجرد كلمة «قرض»،
                    # فيتشوّه رأس المال العامل ونسب السيولة.
                    if any(marker in name for marker in CURRENT_LOAN_MARKERS):
                        return "CURRENT_LIABILITY"
                    return "NON_CURRENT_LIABILITY"
                seen.add(node)
                node = _parents.get(node)
            return "CURRENT_LIABILITY"
        return {"equity": "EQUITY", "revenue": "REVENUE"}.get(kind, "EXPENSE")

    # حسابات تصنيفها مستنتج من الاسم (كلمات تمويل مثل «مرابحة»/«تمويل»)
    # ولم يؤكده المستخدم بعد. التصنيف يبقى كما هو فلا يتحرك رقم، لكن
    # التقرير نفسه يعرض التنبيه: المستخدم يفتح الميزانية فيعرف أن فيه
    # N حسابًا يحتاج تأكيدًا — لا أن يكشفه في دليل الحسابات وحده.
    from accounting.statement_class import suggested_statement_class

    def _suggestion(account):
        names, node, seen = [], account["code"], set()
        while node and node not in seen:
            seen.add(node)
            names.append(_names.get(node) or "")
            node = _parents.get(node)
        return suggested_statement_class(account["kind"], names)

    _estimated_accounts = [
        {
            "code": account["code"],
            "name_ar": account["name_ar"],
            "statement_class": account["statement_class"],
            # اقتراح موجّه للتأكيد الجماعي (ق-5): من كلمات المدة الصريحة
            # فقط، وNone حين لا دليل (كلمة تمويل وحدها) فيختار المستخدم.
            "suggested_statement_class": _suggestion(account),
        }
        for account in _accounts
        if account["statement_class_estimated"]
    ]
    statement_split = None
    if any(_classes.values()) or clearing < 0:
        _split = {
            "current_assets": Decimal("0"),
            "non_current_assets": Decimal("0"),
            "current_liabilities": Decimal("0"),
            "non_current_liabilities": Decimal("0"),
        }
        _clearing_by_bucket = {}
        for row in rows:
            if row["kind"] not in ("asset", "liability"):
                continue
            if clearing < 0 and row["code"] in clearing_codes:
                # ج-1: نفس إعادة تصنيف 1900 الدائن في الإجماليات — التقسيم
                # كان يجمعه أصلًا متداولًا سالبًا فيناقض الإجماليات والنسب.
                continue
            net = Decimal(row["debit"] or "0") - Decimal(row["credit"] or "0")
            if row["code"] in _clearing_reclass and net < 0:
                _split["current_liabilities"] += -net
                continue
            cls = _class_of(row["code"], row["kind"])
            if cls == "CURRENT_ASSET":
                _split["current_assets"] += net
                if row["code"] in clearing_codes:
                    _clearing_by_bucket["current_assets"] = (
                        _clearing_by_bucket.get("current_assets", Decimal("0")) + net
                    )
            elif cls == "NON_CURRENT_ASSET":
                _split["non_current_assets"] += net
                if row["code"] in clearing_codes:
                    _clearing_by_bucket["non_current_assets"] = (
                        _clearing_by_bucket.get("non_current_assets", Decimal("0")) + net
                    )
            elif cls == "CURRENT_LIABILITY":
                _split["current_liabilities"] += -net
            elif cls == "NON_CURRENT_LIABILITY":
                _split["non_current_liabilities"] += -net
        if branch is not None and clearing < 0:
            # ج-1: نفس إعادة تصنيف 1900 الدائن في الإجماليات — التقسيم
            # كان يجمعه أصلًا سالبًا فيخالف الإجماليات والنسب (مخزون
            # 50,000 وجارٍ دائن 50,000: متداول صفر/صفر بدل 50,000/50,000).
            for bucket, amount in _clearing_by_bucket.items():
                _split[bucket] -= amount
            _split["current_liabilities"] += -clearing
        statement_split = {key: _money(value) for key, value in _split.items()}

    # بنود الميزانية من **شجرة الحسابات** لا من قائمة مجموعات ثابتة:
    # كل حساب بسطر، ومستواه في الشجرة (0 رئيسي، 1 فرعي، …) حتى تُطبع
    # بمستوياتها. مجموعات «متداول/غير متداول/حقوق ملكية» ترتيب عرض
    # افتراضي فقط (statement_class)؛ أي تصنيف أو فرع جديد في الشجرة
    # يظهر تلقائيًا، وأي حساب رصيده صفر يظهر معلَّمًا is_zero كي تخفيه
    # الواجهة افتراضيًا.
    _account_by_code = {account["code"]: account for account in _accounts}
    _children: dict[str, list[str]] = defaultdict(list)
    for account in _accounts:
        parent = account["parent__code"]
        if parent and parent in _account_by_code:
            _children[parent].append(account["code"])
    # الرصيد المدين-موجب لكل حساب من الميزان؛ الغائب صفر.
    _own: dict[str, Decimal] = {}
    for row in rows:
        _own[row["code"]] = Decimal(row["debit"] or "0") - Decimal(row["credit"] or "0")
    # الرصيد التراكمي: حساب رئيسي = رصيده + أرصدة فروعه، فالسطر الرئيسي
    # يُطبع كمجموع فرعيه لا بصفر.
    _rolled: dict[str, Decimal] = {}

    def _roll(code: str, seen: frozenset = frozenset()) -> Decimal:
        if code in _rolled:
            return _rolled[code]
        if code in seen:  # شجرة بها حلقة: لا نكرّر الحساب
            return Decimal("0")
        total = _own.get(code, Decimal("0"))
        for child in _children.get(code, ()):
            total += _roll(child, seen | {code})
        _rolled[code] = total
        return total

    # ربط كل حساب أصل بحساب مجمعه: الربط موجود في البرنامج داخل فئات
    # الأصول (AssetCategory.asset_account ↔ accumulated_depreciation_account)،
    # فالسطر الأصل يظهر تحته مجمعه ثم صافيه — لا مجمع واحد مجمّع في آخر
    # القسم. الحساب بلا فئة يظل سطرًا مستقلًا (لا يختفي).
    from assets.models import AssetCategory

    _contra_by_asset: dict[str, list[str]] = defaultdict(list)
    _contra_owner: dict[str, str] = {}
    for asset_code, accum_code in AssetCategory.objects.filter(company=company).values_list(
        "asset_account__code", "accumulated_depreciation_account__code"
    ):
        if not asset_code or not accum_code:
            continue
        if accum_code not in _contra_by_asset[asset_code]:
            _contra_by_asset[asset_code].append(accum_code)
        _contra_owner[accum_code] = asset_code

    def _section_key(account) -> str | None:
        """قسم البند من تصنيف الحساب في الشجرة.

        تصنيف صريح (statement_class) هو المصدر. وبلا تصنيف: تُطبَّق قاعدة
        الشجرة الصريحة فقط (استثمار في الأصول، اسم قرض في الخصوم)؛ وما لا
        تنطبق عليه قاعدة يذهب إلى «بنود غير مصنفة» بدل أن يُحشر في متداول
        أو يختفي — فلا يضيع رقم من الورقة.
        """
        kind = account["kind"]
        code = account["code"]
        if branch is not None and clearing < 0 and code in clearing_codes:
            # ج-1 في الأقسام المطبوعة أيضًا: 1900 الدائن في الفرع
            # المستلم خصم متداول، لا أصل سالب في قسم الأصول.
            return "current_liabilities"
        # المجمع يتبع قسم أصله: مجمع إهلاك أصول ثابتة لا يذهب إلى «غير مصنف»
        # لأن تصنيفه فارغ، وإلا انفصل عن الأصل الذي يخصمه.
        owner = _contra_owner.get(code)
        if owner and owner in _account_by_code:
            return _section_key(_account_by_code[owner])
        if code in _clearing_reclass:
            return "current_liabilities" if any(_classes.values()) else "liabilities"
        if kind == "equity":
            return "equity"
        explicit = _classes.get(code)
        if kind == "asset":
            if explicit == "NON_CURRENT_ASSET":
                return "non_current_assets"
            if explicit == "CURRENT_ASSET":
                return "current_assets"
            node, seen = code, set()
            while node and node not in seen:
                if node in INVESTING_CODES:
                    return "non_current_assets"
                seen.add(node)
                node = _parents.get(node)
            if not any(_classes.values()):
                return "assets"
            return "unclassified_assets"
        if kind == "liability":
            if explicit == "NON_CURRENT_LIABILITY":
                return "non_current_liabilities"
            if explicit == "CURRENT_LIABILITY":
                return "current_liabilities"
            node, seen = code, set()
            while node and node not in seen:
                name = _names.get(node) or ""
                if "قرض" in name or "قروض" in name:
                    # نفس قاعدة _class_of: الجزء المتداول يبقى متداولًا —
                    # وإلا اختلف قسم السطر في الورقة عن إجمالي الميزانية.
                    if any(marker in name for marker in CURRENT_LOAN_MARKERS):
                        return "current_liabilities"
                    return "non_current_liabilities"
                seen.add(node)
                node = _parents.get(node)
            if not any(_classes.values()):
                return "liabilities"
            return "unclassified_liabilities"
        return None

    _section_lines: dict[str, list[dict]] = defaultdict(list)
    _section_totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    # مجاميع فرعية لكل مجموعة: الإجمالي قبل المجمعات (الحسابات الموجبة)،
    # المجمعات (السلبية، مثل مجمع الإهلاك)، وصافي المجموعة — حتى تُطبع
    # ورقة تفصيلية: تكلفة ← مجمع ← صافي، لا مجموع واحد مدموج.
    _section_cost: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    _section_contra: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    _section_roots: dict[str, list[str]] = defaultdict(list)
    for account in _accounts:
        key = _section_key(account)
        if key is None:
            continue
        code = account["code"]
        parent = account["parent__code"]
        # جذر المجموعة: حساب بلا أب أو أبوه في مجموعة أخرى.
        if not parent or parent not in _account_by_code or _section_key(_account_by_code[parent]) != key:
            _section_roots[key].append(code)
        sign = (
            Decimal("-1")
            if account["kind"] in ("liability", "equity")
            or (branch is not None and clearing < 0 and code in clearing_codes)
            else Decimal("1")
        )
        own_amount = _own.get(code, Decimal("0")) * sign
        if own_amount > 0:
            _section_cost[key] += own_amount
        elif own_amount < 0:
            _section_contra[key] += own_amount
        _rolled_amount = _roll(code) * sign
        _section_lines[key].append(
            {
                "code": code,
                "name": account["name_ar"],
                "debit": _money(_own.get(code, Decimal("0")) if _own.get(code, Decimal("0")) > 0 else Decimal("0")),
                "credit": _money(-_own.get(code, Decimal("0")) if _own.get(code, Decimal("0")) < 0 else Decimal("0")),
                "balance": _money(_rolled_amount),
                "is_zero": _rolled_amount == 0,
                # مجمعات هذا الأصل (أكواد) إن كان له مجمع مربوط.
                "contra_codes": list(_contra_by_asset.get(code, [])),
                # الحساب نفسه مجمع لأصل آخر: يُطبع تحت أصله لا مستقبلًا.
                "contra_of": _contra_owner.get(code),
            }
        )
    # المستوى داخل المجموعة: من الجذور ننزل بالفروع.
    _level: dict[str, int] = {}

    def _walk(code: str, level: int, key: str) -> None:
        _level[code] = level
        for child in _children.get(code, ()):
            if _section_key(_account_by_code[child]) == key:
                _walk(child, level + 1, key)

    for key, roots in _section_roots.items():
        for root in roots:
            _walk(root, 0, key)
            _section_totals[key] += _roll(root) * (
                Decimal("-1")
                if _account_by_code[root]["kind"] in ("liability", "equity")
                or (branch is not None and clearing < 0 and root in clearing_codes)
                else Decimal("1")
            )
    # التسمية من تصنيفات الشجرة نفسها (StatementClass) لا من نص مكتوب هنا،
    # فأي تسمية يغيّرها المستخدم في الشجرة تظهر في الورقة كما هي.
    _class_labels = dict(_CoA.StatementClass.choices)
    _key_labels = {
        "current_assets": _class_labels.get("CURRENT_ASSET", _BALANCE_SECTION_LABELS["current_assets"]),
        "non_current_assets": _class_labels.get("NON_CURRENT_ASSET", _BALANCE_SECTION_LABELS["non_current_assets"]),
        "current_liabilities": _class_labels.get("CURRENT_LIABILITY", _BALANCE_SECTION_LABELS["current_liabilities"]),
        "non_current_liabilities": _class_labels.get(
            "NON_CURRENT_LIABILITY", _BALANCE_SECTION_LABELS["non_current_liabilities"]
        ),
        "equity": _class_labels.get("EQUITY", _BALANCE_SECTION_LABELS["equity"]),
        "assets": _BALANCE_SECTION_LABELS["assets"],
        "liabilities": _BALANCE_SECTION_LABELS["liabilities"],
        "unclassified_assets": _BALANCE_SECTION_LABELS["unclassified_assets"],
        "unclassified_liabilities": _BALANCE_SECTION_LABELS["unclassified_liabilities"],
    }
    balance_sections = []
    for key in _BALANCE_SECTION_LABELS:
        if key not in _section_lines:
            continue
        lines = sorted(_section_lines[key], key=lambda line: line["code"])
        for line in lines:
            line["level"] = _level.get(line["code"], 0)
        balance_sections.append(
            {
                "key": key,
                "label": _key_labels[key],
                "total": _money(_section_totals.get(key, Decimal("0"))),
                "cost_total": _money(_section_cost.get(key, Decimal("0"))),
                "contra_total": _money(_section_contra.get(key, Decimal("0"))),
                "net_total": _money(_section_totals.get(key, Decimal("0"))),
                "lines": lines,
            }
        )
    # سطر الإلغاء داخل القائمة نفسها: الطرف المدين في الفرع المرسل والطرف
    # الدائن في المستلم يظهران ثم يُلغى أحدهما، فيتساوى مجموع الفروع مع
    # المجمع أمام القارئ لا في ملاحظة تحته. صافي القسم صفر فلا يتغيّر أي
    # إجمالي، وبلا جاري بين الفروع لا يظهر القسم إطلاقًا.
    if branch is None and inter_branch_eliminated != 0:
        balance_sections.append(
            {
                "key": "eliminations",
                "label": "تسويات التجميع — جاري بين الفروع",
                "total": _money(ZERO),
                "cost_total": _money(inter_branch_eliminated),
                "contra_total": _money(-inter_branch_eliminated),
                "net_total": _money(ZERO),
                "lines": [
                    {
                        "code": "1900-1",
                        "name": "جاري بين الفروع — طرف مدين (الفرع المرسل)",
                        "debit": _money(inter_branch_eliminated),
                        "credit": _money(ZERO),
                        "balance": _money(inter_branch_eliminated),
                        "is_zero": False,
                        "contra_codes": [],
                        "contra_of": None,
                        "level": 0,
                        "is_elimination": True,
                    },
                    {
                        "code": "1900-2",
                        "name": "إلغاء جاري بين الفروع — طرف دائن (الفرع المستلم)",
                        "debit": _money(ZERO),
                        "credit": _money(inter_branch_eliminated),
                        "balance": _money(-inter_branch_eliminated),
                        "is_zero": False,
                        "contra_codes": [],
                        "contra_of": None,
                        "level": 0,
                        "is_elimination": True,
                    },
                ],
            }
        )
    # صافي ربح كل الفترات = إيرادات − كل المصروفات.
    revenue = _kind_net(rows, "revenue")
    expenses = _kind_net(rows, "expense")
    net_income = revenue - expenses
    total_equity = equity + net_income
    balanced = assets == (liabilities + total_equity)
    # نتيجة سنة مقفولة: تبقى داخل حقوق الملكية ولا تدخل سطر صافي ربح الفترة
    # (الذي يبقى صفرًا بعد الإقفال). الحقلان وصفيان للعرض فقط — صفر أثر على
    # أي رقم أو إجمالي أو توازن.
    closed_result = _closed_year_result(company, as_of_date, branch)
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "assets": _money(assets),
        "liabilities": _money(liabilities),
        "equity": _money(equity),
        "net_income": _money(net_income),
        "total_equity": _money(total_equity),
        "balanced": balanced,
        "difference": _money(assets - liabilities - total_equity),
        "net_income_closed": _money(closed_result) if closed_result is not None else None,
        "net_income_note_ar": (
            "السنة المالية مقفلة — نتيجة السنة نُقلت إلى الأرباح المرحلة (3200) داخل حقوق الملكية، وليست صافي ربح الفترة"
            if closed_result is not None
            else None
        ),
        # إفصاح جاري الفروع: مجموع ميزانيات الفروع يزيد عن المجمع بمقدار
        # 1900 المدين، والمجمع يلغيه بلا سطر يُفسّر الفرق — فيُعلن هنا.
        "inter_branch_clearing": _money(inter_branch_clearing),
        "inter_branch_elimination": _money(inter_branch_eliminated),
        "inter_branch_note_ar": (
            None
            if inter_branch_clearing == 0 and inter_branch_eliminated == 0
            else (
                f"جاري بين الفروع (1900) في هذا الفرع {_money(inter_branch_clearing)} — يُلغى في الميزانية المجمّعة"
                if branch is not None
                else f"جاري بين الفروع (1900) الملغى في التجميع {_money(inter_branch_eliminated)} — يظهر في ميزانيات الفروع وطرفاه يلغيان بعضهما هنا"
            )
        ),
        "statement_split": statement_split,
        "sections": balance_sections,
        "estimated_class_count": len(_estimated_accounts),
        "estimated_class_accounts": _estimated_accounts,
    }


# مكوّنات قائمة التغيرات في حقوق الملكية: (المفتاح، الاسم، كود الجذر).
# الأكواد من الدليل الافتراضي: 3000 رأس المال، 3100 رصيد افتتاحي،
# 3200 أرباح مرحلة (إليها يُقفل الربح)، 3210 احتياطي إعادة تقييم.
_EQUITY_COMPONENTS = (
    ("capital", "رأس المال", "3000"),
    ("opening_balance", "رصيد افتتاحي", "3100"),
    ("retained_earnings", "أرباح مرحلة", "3200"),
    ("revaluation_reserve", "احتياطي إعادة تقييم", "3210"),
    ("other_equity", "حقوق ملكية أخرى", None),
    ("current_profit", "صافي ربح الفترة غير المقفل", None),
)
_EQUITY_MOVEMENT_KEYS = (
    "period_profit",
    # الإقفال تحويل داخلي بين مكوّنين: +X على الأرباح المرحلة (profit_closing)
    # و‎−X‎ على الربح غير المقفل (profit_closing_out). مفتاحان صريحان بدل مفتاح
    # واحد يجمع صفرًا فيُقرأ «مفيش إقفال».
    "profit_closing",
    "profit_closing_out",
    "capital_movements",
    "revaluation_movements",
    "distributions",
    "other_movements",
)


def _equity_component_map(company):
    """خريطة كود حساب حقوق الملكية ← مفتاح مكوّنه في القائمة.

    التصنيف هرمي كتصنيف التدفقات: حساب مخصص تابع لجذر (مثل 3001 تحت
    3000) يرث مكوّن أقرب جدّ له، فإن لم يكن له أب في الدليل رُجع
    لبادئة الكود (300x رأس مال، 310x افتتاحي، 321x إعادة تقييم قبل
    320x أرباح مرحلة)، وما عداه «حقوق ملكية أخرى» فلا يسقط أي حساب
    حقوق ملكية مخصص من القائمة ولا من إجماليها."""
    root_of = {root: key for key, _label, root in _EQUITY_COMPONENTS if root}
    accounts = list(ChartOfAccount.objects.filter(company=company).values("code", "parent__code", "kind"))
    parent_of = {a["code"]: a["parent__code"] for a in accounts}
    component_of = {}
    for account in accounts:
        if account["kind"] != "equity":
            continue
        code = account["code"]
        key = None
        node, seen = code, set()
        while node and node not in seen:
            seen.add(node)
            if node in root_of:
                key = root_of[node]
                break
            node = parent_of.get(node)
        if key is None:
            for prefix, prefix_key in (
                ("321", "revaluation_reserve"),
                ("300", "capital"),
                ("310", "opening_balance"),
                ("320", "retained_earnings"),
            ):
                if code.startswith(prefix):
                    key = prefix_key
                    break
        component_of[code] = key or "other_equity"
    return component_of


def equity_statement(company, date_from, date_to, branch=None) -> dict:
    """قائمة التغيرات في حقوق الملكية لفترة: لكل مكوّن رصيد أول الفترة
    + حركاتها = رصيد آخر الفترة.

    المكوّنات: رأس المال (3000) + رصيد افتتاحي (3100) + أرباح مرحلة
    (3200) + احتياطي إعادة تقييم (3210) + حقوق ملكية أخرى (أي حساب
    equity مخصص) + صافي ربح الفترة غير المقفل (إيرادات − مصروفات
    تراكميًا كما في الميزانية). المكوّن الأخير لازم حتى يتطابق إجمالي
    آخر الفترة مع total_equity في الميزانية في تاريخ نهاية الفترة
    سواء أُقفل ربح الفترة في 3200 أم لم يُقفل بعد: قبل الإقفال يظهر
    الربح فيه، وبعده ينتقل بقيد الإقفال (source_type="closing") إلى
    الأرباح المرحلة فيصفّر هو ويزيد هي بالمبلغ نفسه.

    الحركات مصنفة: صافي ربح الفترة (قائمة الدخل بلا قيود إقفال)،
    إقفال الربح، حركات رأس المال (زيادات/تخفيضات غير الإقفال على
    مكوّن رأس المال)، حركات إعادة التقييم، وحركات أخرى (أي قيد
    حقوق ملكية آخر: توزيعات على 3200، احتياطيات مخصصة...).
    branch: فرع واحد فقط — الأرصدة والحركات بقيود الفرع وحده (قيد
    الإقفال السنوي بلا فرع فيظهر في «كل الفروع» فقط، ويبقى ربح
    الفرع غير مقفل في مكوّنه، فيتطابق الإجمالي مع ميزانية الفرع)."""
    component_of = _equity_component_map(company)
    opening_rows = trial_balance(company, date_to=date_from - datetime.timedelta(days=1), branch=branch)["rows"]
    closing_rows = trial_balance(company, date_to=date_to, branch=branch)["rows"]

    def _component_balances(rows):
        balances = {key: Decimal("0") for key, _label, _root in _EQUITY_COMPONENTS}
        for row in rows:
            if row["kind"] == "equity":
                key = component_of.get(row["code"], "other_equity")
                balances[key] += Decimal(row["credit"] or "0") - Decimal(row["debit"] or "0")
        balances["current_profit"] = _kind_net(rows, "revenue") - _kind_net(rows, "expense")
        return {key: value.quantize(CENT, rounding=ROUND_HALF_UP) for key, value in balances.items()}

    opening = _component_balances(opening_rows)
    closing = _component_balances(closing_rows)

    movements = {
        key: {movement: Decimal("0") for movement in _EQUITY_MOVEMENT_KEYS} for key, _label, _root in _EQUITY_COMPONENTS
    }
    equity_lines = effective_journal_lines(company).filter(
        entry__entry_date__gte=date_from,
        entry__entry_date__lte=date_to,
        account__kind="equity",
    )
    if branch is not None:
        equity_lines = equity_lines.filter(branch_line_q(branch))
    # القيود الافتتاحية المرحّلة في أول يوم من الفترة أرصدة بداية لا
    # حركة داخلها (نفس تعريف _opening_balance_map): تُضمّ إلى رصيد أول
    # الفترة وتُستبعد من الحركات، وإلا ظهر رأس المال الافتتاحي «حركة
    # رأس مال» والافتتاحي صفرًا، وخالفت القائمةُ الميزانَ والنسب.
    equity_lines = equity_lines.exclude(
        entry__entry_date=date_from,
        entry__source_type__in=OPENING_SOURCE_TYPES,
    )
    opening_entry_rows = (
        effective_journal_lines(company)
        .filter(
            entry__entry_date=date_from,
            entry__source_type__in=OPENING_SOURCE_TYPES,
            account__kind="equity",
        )
        .values("account__code")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    if branch is not None:
        opening_entry_rows = (
            effective_journal_lines(company)
            .filter(
                entry__entry_date=date_from,
                entry__source_type__in=OPENING_SOURCE_TYPES,
                account__kind="equity",
            )
            .filter(branch_line_q(branch))
            .values("account__code")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
    for row in opening_entry_rows:
        key = component_of.get(row["account__code"], "other_equity")
        opening[key] += (row["credit"] or Decimal("0")) - (row["debit"] or Decimal("0"))
    opening = {key: value.quantize(CENT, rounding=ROUND_HALF_UP) for key, value in opening.items()}
    grouped = equity_lines.values("account__code", "entry__source_type").annotate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    for row in grouped:
        key = component_of.get(row["account__code"], "other_equity")
        net = (row["credit"] or Decimal("0")) - (row["debit"] or Decimal("0"))
        if row["entry__source_type"] == "closing":
            movement = "profit_closing_out" if key == "current_profit" else "profit_closing"
        elif key == "capital":
            movement = "capital_movements"
        elif key == "revaluation_reserve":
            movement = "revaluation_movements"
        else:
            movement = "other_movements"
        movements[key][movement] += net
    # التوزيعات: خصم صافٍ على الأرباح المرحلة (3200) مقابله **نقد/بنك** —
    # لا إقفال ولا حركة رأس مال. شرط المقابل مقصود: خصم على 3200 مقابله
    # مصروف أو ذمم هو تسوية سنة سابقة لا توزيع، ويبقى في «أخرى» حتى لا
    # يُصنَّف توزيعًا غلطًا. وتوزيع بلا حركة نقدية (دائن لحساب مستحق) يبقى
    # في «أخرى» أيضًا: لا علامة في البيانات تفرّقه عن أي خصم آخر.
    retained_codes = [code for code, key in component_of.items() if key == "retained_earnings"]
    if retained_codes:
        # نفس تعريف النقدية في الملف (`_cash_codes`): CASH_CODES ∪ الخزينة.
        cash_codes = _cash_codes(company)
        debits = {
            row["entry_id"]: (row["credit"] or Decimal("0")) - (row["debit"] or Decimal("0"))
            for row in equity_lines.filter(account__code__in=retained_codes)
            .values("entry_id")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        }
        debits = {entry_id: net for entry_id, net in debits.items() if net < 0}
        if debits and cash_codes:
            cash_entries = set(
                effective_journal_lines(company)
                .filter(entry_id__in=list(debits), account__code__in=cash_codes)
                .values_list("entry_id", flat=True)
            )
            distributed = sum((debits[entry_id] for entry_id in cash_entries), Decimal("0"))
            if distributed:
                movements["retained_earnings"]["other_movements"] -= distributed
                movements["retained_earnings"]["distributions"] += distributed

    # مكوّن الربح غير المقفل: ربح الفترة من قائمة الدخل، وإقفاله هو
    # الباقي حتى يصل رصيده الافتتاحي إلى الختامي (يساوي سالب ما
    # رحّله قيد الإقفال إلى الأرباح المرحلة في الحالة المعتادة).
    period_profit = Decimal(income_statement(company, date_from, date_to, branch=branch)["net_income"])
    movements["current_profit"]["period_profit"] = period_profit
    movements["current_profit"]["profit_closing_out"] = (
        closing["current_profit"] - opening["current_profit"] - period_profit
    ).quantize(CENT, rounding=ROUND_HALF_UP)

    codes_of = {key: [] for key, _label, _root in _EQUITY_COMPONENTS}
    for code, key in component_of.items():
        codes_of[key].append(code)

    components = []
    totals = {
        "opening": Decimal("0"),
        "movements": {movement: Decimal("0") for movement in _EQUITY_MOVEMENT_KEYS},
        "movement_total": Decimal("0"),
        "closing": Decimal("0"),
    }
    for key, label, _root in _EQUITY_COMPONENTS:
        movement_total = sum(movements[key].values(), Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
        components.append(
            {
                "key": key,
                "label": label,
                "codes": sorted(codes_of[key]),
                "opening": _money(opening[key]),
                "movements": {m: _money(movements[key][m]) for m in _EQUITY_MOVEMENT_KEYS},
                "movement_total": _money(movement_total),
                "closing": _money(closing[key]),
            }
        )
        totals["opening"] += opening[key]
        totals["movement_total"] += movement_total
        totals["closing"] += closing[key]
        for movement in _EQUITY_MOVEMENT_KEYS:
            totals["movements"][movement] += movements[key][movement]

    balance_sheet_total = Decimal(balance_sheet(company, date_to, branch=branch)["total_equity"])
    return {
        "company": company.id,
        "branch_id": branch.pk if branch else None,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "components": components,
        "totals": {
            "opening": _money(totals["opening"]),
            "movements": {m: _money(totals["movements"][m]) for m in _EQUITY_MOVEMENT_KEYS},
            "movement_total": _money(totals["movement_total"]),
            "closing": _money(totals["closing"]),
        },
        "total_equity": _money(totals["closing"]),
        "balance_sheet_total_equity": _money(balance_sheet_total),
        "check_difference": _money(totals["closing"] - balance_sheet_total),
    }


def _fiscal_year_starts(company):
    """بدايات السنوات المالية للشركة.

    قيد الافتتاح الافتراضي (`partners.services._opening_entry_date`) يُؤرَّخ
    ببداية السنة المالية الجارية، لا بتاريخ يمرّره المستخدم — فتاريخ كهذا
    لا يصلح أساسًا لعمر الرصيد: رصيد أُدخل اليوم كان يظهر «متأخر ٩٠+»
    لأن تاريخه الافتراضي أول يناير (L-034).
    """
    from core.models import FiscalYear

    return set(FiscalYear.objects.filter(company=company).values_list("start_date", flat=True))


def _opening_effective_date(company, source_type, partner):
    """تاريخ سريان الرصيد الافتتاحي للشريك: تاريخ قيد الافتتاح
    (customer_opening/supplier_opening) إن كان تاريخًا صريحًا، وإلا تاريخ
    إنشاء الشريك. تقرير أعمار بتاريخ سابق للسريان لا يُظهر الرصيد —
    عميل أُنشئ في ديسمبر برصيد 50,000 لا يظهر في تقرير يونيو.

    تاريخ القيد المساوي لبداية سنته المالية افتراضي لا صريح، فالعمر يبدأ
    من إنشاء الملف (ولا يتقدّم على تاريخ القيد).

    بند ٢٣: «الافتراضي» صار معروفًا من الشريك نفسه (`opening_date` يُحفظ
    عند إدخال تاريخ صريح)، لا من مطابقة تاريخ القيد ببداية سنة مالية —
    فافتتاحي صريح بتاريخ ١ يناير كان يسقط كله من تقرير الأعمار لأن تاريخه
    استُبدل بتاريخ إنشاء الملف."""
    explicit = getattr(partner, "opening_date", None)
    if explicit is not None:
        return explicit
    entry_date = (
        JournalEntry.objects.filter(company=company, source_type=source_type, source_id=str(partner.pk))
        .order_by("entry_date", "id")
        .values_list("entry_date", flat=True)
        .first()
    )
    created = getattr(partner, "created_at", None)
    # التاريخ المحلي لا UTC: created_at محفوظ بتوقيت UTC، و.date() عليه
    # يعطي يوم الأمس بين منتصف الليل المحلي وتوقيت UTC — فيُحسب عمر
    # الرصيد الافتتاحي يومًا كاملًا فيسقط من «جارٍ» إلى «1–30» ليلًا.
    created_date = None
    if created is not None:
        created_date = timezone.localtime(created).date() if timezone.is_aware(created) else created.date()
    if entry_date is not None and entry_date not in _fiscal_year_starts(company):
        return entry_date
    if entry_date is None or created_date is None:
        return entry_date if entry_date is not None else created_date
    return max(entry_date, created_date)


def _opening_data_prefetch(company, partner_type, partner_ids, as_of_date, opening_dates=None):
    """تاريخ سريان الرصيد الافتتاحي وقيمة ما قبل التقرير لكل شريك — استعلامان.

    `_opening_effective_date` و`_opening_balance_as_of` تنادي استعلامًا
    لكل شريك؛ تقرير الأعمار يحتاجهما لكل العملاء، فتُجمَّعان هنا.
    """
    from collections import defaultdict

    from django.db.models import F, Min, Sum

    code = _control_code(company, "1100" if partner_type == "customer" else "2000")
    ids = [str(pk) for pk in partner_ids]
    effective = {}
    for row in (
        JournalEntry.objects.filter(company=company, source_type=f"{partner_type}_opening", source_id__in=ids)
        .values("source_id")
        .annotate(first_date=Min("entry_date"))
    ):
        if str(row["source_id"]).isdigit():
            effective[int(row["source_id"])] = row["first_date"]
    # تاريخ القيد المساوي لبداية سنته المالية افتراضي (لا صريح)، فيُسقط
    # هنا ليعود المتصل إلى تاريخ إنشاء الملف — نفس قاعدة
    # `_opening_effective_date`.
    fiscal_starts = _fiscal_year_starts(company)
    effective = {pk: day for pk, day in effective.items() if day not in fiscal_starts}
    # بند ٢٣: التاريخ الصريح المحفوظ على الشريك يسبق كل استنتاج — حتى لو
    # وافق أول سنة مالية (كان يُسقط فيسقط الرصيد من أعمار كل السنوات).
    # الخريطة تُمرَّر من المتصل حين تكون كائنات الشركاء محمّلة عنده أصلًا
    # (`opening_date` حقل على الشريك نفسه) — استعلام إضافي هنا كان يرفع
    # عدّ استعلامات تقرير الأعمار فوق الميزانية المحفوظة في
    # reports.tests_perf_payment_map بلا داع.
    if opening_dates is None:
        model = Customer if partner_type == "customer" else Supplier
        opening_dates = dict(
            model.objects.filter(company=company, pk__in=partner_ids, opening_date__isnull=False).values_list(
                "pk", "opening_date"
            )
        )
    for pk, day in opening_dates.items():
        effective[pk] = day
    future_delta = defaultdict(Decimal)
    for row in (
        JournalEntry.objects.filter(
            company=company,
            source_type=f"{partner_type}_opening_adjustment",
            source_id__in=ids,
            status__in=EFFECTIVE_STATUSES,
            entry_date__gt=as_of_date,
        )
        .filter(lines__account__code=code)
        .values("source_id")
        .annotate(delta=Sum(F("lines__debit") - F("lines__credit")))
    ):
        if str(row["source_id"]).isdigit():
            future_delta[int(row["source_id"])] = row["delta"] or Decimal("0")
    return effective, future_delta


def _opening_balance_as_of(company, partner_type, partner, as_of_date):
    """الرصيد الافتتاحي كما كان في تاريخ التقرير: القيمة الحالية
    ناقص فروق قيود التعديل المؤرخة بعد التقرير (مرآة كشف الشريك) —
    تعديل ديسمبر لا يغيّر أعمار نوفمبر."""
    code = _control_code(company, "1100" if partner_type == "customer" else "2000")
    entries = (
        JournalEntry.objects.filter(
            company=company,
            source_type=f"{partner_type}_opening_adjustment",
            source_id=str(partner.pk),
            status__in=EFFECTIVE_STATUSES,
            entry_date__gt=as_of_date,
        )
        .prefetch_related("lines__account")
        .order_by("entry_date", "id")
    )
    future_delta = Decimal("0")
    for entry in entries:
        for line in entry.lines.all():
            if line.account.code == code:
                future_delta += line.debit - line.credit if partner_type == "customer" else line.credit - line.debit
    return (partner.opening_balance or Decimal("0")) - future_delta


def _opening_remaining_as_of(company, source_type, partner, as_of_date, opening_consumed, opening_balance=None):
    """الرصيد الافتتاحي المتبقي كما في تاريخ التقرير — صفر قبل السريان."""
    effective = _opening_effective_date(company, source_type, partner)
    if effective is not None and as_of_date < effective:
        return Decimal("0")
    if opening_balance is None:
        opening_balance = _opening_balance_as_of(company, source_type.split("_")[0], partner, as_of_date)
    return opening_balance - opening_consumed


def _partners_with_future_opening_adjustment(company, partner_type, as_of_date):
    """شركاء رصيدهم الحالي صفر لكن كان لهم رصيد في تاريخ التقرير
    (تعديل لاحق صفّره) — يجب أن يظهروا في أعمار ذلك التاريخ."""
    ids = (
        JournalEntry.objects.filter(
            company=company,
            source_type=f"{partner_type}_opening_adjustment",
            status__in=EFFECTIVE_STATUSES,
            entry_date__gt=as_of_date,
        )
        .values_list("source_id", flat=True)
        .distinct()
    )
    return {int(i) for i in ids if str(i).isdigit()}


def _branchless_opening_disclosure(company, partner_type, as_of_date):
    """إفصاح الافتتاحي بلا فرع المستبعد من تقرير فرع (دفعة ٤).

    الرصيد الافتتاحي على مستوى الشركة لا فرع له، فيخرج من أعمار فرع
    واحد — كان يختفي صامتًا فيظن القارئ أن إجمالي الفرع هو كل الذمة.
    لا يدخل الإجماليات (ذلك تضخيم لفرع بذمة شركة)، لكن يُعلَن بعدده
    وصافيه التاريخي في تاريخ التقرير حتى يُقرأ الفرق مع «كل الفروع».
    """
    model = Customer if partner_type == "customer" else Supplier
    ids = set(model.objects.filter(company=company).exclude(opening_balance=0).values_list("pk", flat=True))
    ids |= _partners_with_future_opening_adjustment(company, partner_type, as_of_date)
    if not ids:
        return None
    effective, future_delta = _opening_data_prefetch(company, partner_type, ids, as_of_date)
    total = Decimal("0")
    count = 0
    for partner in model.objects.filter(company=company, pk__in=ids):
        # افتتاحي لم يسرِ بعد في تاريخ التقرير ليس مستبعدًا من الفرع،
        # هو غير موجود أصلًا في ذلك التاريخ (نفس قاعدة الأعمار).
        if effective.get(partner.pk) is not None and effective[partner.pk] > as_of_date:
            continue
        # نفس إشارة historical_opening في ar_aging/ap_aging بالحرف.
        delta = future_delta.get(partner.pk, Decimal("0"))
        historical = (partner.opening_balance or Decimal("0")) + (-delta if partner_type == "customer" else delta)
        if historical:
            total += historical
            count += 1
    if not count:
        return None
    label = "عملاء" if partner_type == "customer" else "مورّدين"
    return {
        "count": count,
        "total": _money(total),
        "note_ar": (
            f"أرصدة افتتاحية بلا فرع لعدد {count} من ال{label} بصافي {_money(total)} "
            "غير داخلة في أعمار هذا الفرع لأنها على مستوى الشركة — تظهر في تقرير «كل الفروع»."
        ),
    }


def _entry_credit_on(entry, code):
    """دائن حساب معيّن داخل قيد محمّل السطور، أو None إن لم يظهر فيه.

    الكود يصل محلولًا من الربط: تحويله هنا كان يستدعي `_control_code` لكل
    قيد، وكائن الشركة في `entry.company` نسخة جديدة كل مرة فتسقط الذاكرة
    المؤقتة ويظهر استعلام لكل صف — وهو نمو يتبع عدد الصفوف.
    """
    total = Decimal("0")
    found = False
    for line in entry.lines.all():
        if line.account.code == code:
            total += line.credit
            found = True
    return total if found else None


def _cartrade_deposit_credit_rows(company, as_of_date, branch=None, partner=None):
    """تطبيقات عربون حجز عربية الفعّالة حتى التاريخ — دائن 1100 بلا إيصال.

    «تطبيق العربون» يُرحّل مدين 2140 / دائن 1100، وليس إيصال تحصيل ولا
    تخصيص دفعة مقدمة، فلا يراه تقرير الأعمار ولا كشف الحساب: سيارة بمليون
    وعربون 200,000 تظهر أعمارها 1,000,000 ودفترها 800,000. القيد هو الحكم
    (مبلغه الدائن على 1100)، والحجز يعطي العميل وفاتورته، والقلبات تعطي
    فعّاليته في التاريخ المطلوب.
    """
    from accounting.models import JournalEntry
    from accounting.services import entry_active_as_of, journal_reversal_flips
    from cartrade.models import VehicleReservation

    entries = list(
        JournalEntry.objects.filter(
            company=company,
            source_type="cartrade_reservation_apply",
            entry_date__lte=as_of_date,
            status__in=EFFECTIVE_STATUSES,
            **({"branch": branch} if branch is not None else {}),
        )
        .prefetch_related("lines__account")
        .order_by("entry_date", "id")
    )
    if not entries:
        return []
    reservation_ids = [int(e.source_id) for e in entries if str(e.source_id).isdigit()]
    reservations = {
        str(res.pk): res
        for res in VehicleReservation.objects.filter(company=company, pk__in=reservation_ids).select_related(
            "sale_invoice"
        )
        if res.sale_invoice_id is not None
    }
    flips = journal_reversal_flips([e.pk for e in entries])
    # كود حساب العملاء من الربط مرة واحدة قبل الطابور — لا لكل قيد.
    control_code = _control_code(company, "1100")
    rows = []
    for entry in entries:
        reservation = reservations.get(entry.source_id or "")
        if reservation is None:
            continue
        if partner is not None and reservation.customer_id != partner.pk:
            continue
        if not entry_active_as_of(entry.pk, flips, as_of_date, entry_status=entry.status):
            continue
        amount = _entry_credit_on(entry, control_code)
        if not amount:
            continue
        rows.append(
            {
                "customer_id": reservation.customer_id,
                "invoice_id": reservation.sale_invoice_id,
                "invoice_number": reservation.sale_invoice.number,
                "entry_id": entry.pk,
                "date": entry.entry_date,
                "amount": amount.quantize(CENT, rounding=ROUND_HALF_UP),
            }
        )
    return rows


def _cartrade_tradein_credit_rows(company, as_of_date, branch=None, partner=None):
    """مقاصات مبادلة عربية الفعّالة حتى التاريخ — دائن 1100 بلا إيصال.

    المبادلة تُرحّل مدين 2000 / دائن 1100 بقيمة المبادلة الصافية (بند ٥٤)،
    وليست إيصال تحصيل ولا تخصيص دفعة مقدمة: تقرير الأعمار وكشف الحساب
    يبقيان أعلى من 1100 بالمبلغ. القيد هو الحكم، والمبادلة تعطي العميل
    وفاتورته، والقلبات تعطي فعّاليته في التاريخ المطلوب.
    """
    from accounting.services import entry_active_as_of, journal_reversal_flips
    from cartrade.models import VehicleTradeIn

    docs = list(
        VehicleTradeIn.objects.filter(
            company=company,
            appraisal_date__lte=as_of_date,
            status=VehicleTradeIn.Status.POSTED,
            settlement_entry__isnull=False,
            settlement_entry__status__in=EFFECTIVE_STATUSES,
            **({"branch": branch} if branch is not None else {}),
        )
        .select_related("settlement_entry", "sale_invoice")
        # سطور قيد المقاصة وحساباتها تُحمَّل مع المستندات: بلا هذا الـprefetch
        # كل مبادلة تفتح استعلامين (سطور + حساب) — نفس نمط
        # `_cartrade_deposit_credit_rows` المجاور.
        .prefetch_related("settlement_entry__lines__account")
    )
    if not docs:
        return []
    flips = journal_reversal_flips([doc.settlement_entry_id for doc in docs])
    control_code = _control_code(company, "1100")
    rows = []
    for doc in docs:
        if partner is not None and doc.customer_id != partner.pk:
            continue
        entry = doc.settlement_entry
        if not entry_active_as_of(entry.pk, flips, as_of_date, entry_status=entry.status):
            continue
        amount = _entry_credit_on(entry, control_code)
        if not amount:
            continue
        rows.append(
            {
                "customer_id": doc.customer_id,
                "invoice_id": doc.sale_invoice_id,
                "invoice_number": doc.sale_invoice.number,
                "number": doc.sale_invoice.number,
                "entry_id": entry.pk,
                "date": entry.entry_date,
                "amount": amount.quantize(CENT, rounding=ROUND_HALF_UP),
            }
        )
    return rows


def _contract_penalty_credits(company, as_of_date, branch=None, partner=None):
    """تسويات غرامة تأخير المقاولات الفعّالة حتى التاريخ — دائن 1100 مستقل.

    التسوية تُرحّل مدين 4300 / دائن 1100 لمبلغ الغرامة الذي تجاوز قيمة
    المستخلصات، فلا مستخلص يستوعبه: تقرير الأعمار يبقى أعلى من 1100
    بمقدارها وكشف الحساب لا يرى سطرها (غرامة 30,000 تُخفض 1100 ولا
    تُخفض الأعمار). تُعاد بعقدها وعميله وتاريخها ومبلغها.
    """
    from accounting.services import entry_active_as_of, journal_reversal_flips
    from contracting.models import ContractPenaltySettlement

    rows = list(
        ContractPenaltySettlement.objects.filter(
            company=company,
            settlement_date__lte=as_of_date,
            contract__project__client__isnull=False,
            journal_entry__isnull=False,
            journal_entry__status__in=EFFECTIVE_STATUSES,
            **({"contract__project__branch": branch} if branch is not None else {}),
        ).select_related("contract__project")
    )
    if not rows:
        return []
    flips = journal_reversal_flips([row.journal_entry_id for row in rows])
    out = []
    for row in rows:
        if partner is not None and row.contract.project.client_id != partner.pk:
            continue
        if not entry_active_as_of(row.journal_entry_id, flips, as_of_date, entry_status=row.journal_entry.status):
            continue
        out.append(
            {
                "contract_id": row.contract_id,
                "customer_id": row.contract.project.client_id,
                "number": row.number or f"تسوية غرامة {row.pk}",
                "entry_id": row.journal_entry_id,
                "date": row.settlement_date,
                "amount": Decimal(row.amount).quantize(CENT, rounding=ROUND_HALF_UP),
            }
        )
    return out


def _contracting_open_items_with_credits(company, as_of_date, branch=None):
    """مستخلصات المقاولات المعتمدة غير المحصَّلة + رصيد الغرامة الدائن المتبقي.

    تقرير أعمار الذمم كان يُبنى من فواتير البيع وحدها، بينما مستخلص
    المقاولات يرحّل ذممًا على 1100 باسم عميل المشروع. النتيجة: شركة
    مقاولات ترى إجمالي أعمار صفرًا وفي دفاترها 1100 عليه رصيد.

    المستحق لكل مستخلص = الصافي + المحجوز المُفرَج عنه − المحصَّل، وهي
    نفس معادلة `contracting.services.billing_outstanding`؛ المحجوز غير
    المُفرَج يبقى في 1310 لا في 1100 فلا يدخل الأعمار.
    """
    from accounting.services import entry_active_as_of
    from contracting.models import BillingCollection, ProgressBilling, RetentionRelease

    # فعّالية تاريخية لا حالة اليوم: مستخلص/تحصيل/إفراج عُكس لاحقًا كان
    # فعّالًا قبل تاريخ عكسه، فاستبعاده بحالة POSTED وحدها كان يعيد كتابة
    # الماضي (مستخلص 72,000 وتحصيل 50,000 عُكس لاحقًا → أعمار قبل العكس
    # 72,000 بدل 22,000). المعكوس يدخل الاستعلام وتُحسم فعّاليته بقلبات
    # قيده (المستخلص/الإفراج) أو بتاريخ حركة عكسه (التحصيل: عكسه حركة
    # خزينة صرف جديدة لا قلبة لقيد التحصيل نفسه).
    qs = (
        ProgressBilling.objects.filter(
            company=company,
            billing_date__lte=as_of_date,
            status__in=[
                ProgressBilling.Status.APPROVED,
                ProgressBilling.Status.PAID,
                ProgressBilling.Status.REVERSED,
            ],
            project__client__isnull=False,
            journal_entry__isnull=False,
            journal_entry__status__in=EFFECTIVE_STATUSES,
        )
        .select_related("project", "journal_entry")
        .order_by("billing_date", "id")
    )
    if branch is not None:
        qs = qs.filter(project__branch=branch)
    billings = list(qs)
    if not billings:
        return [], {}
    collection_rows = list(
        BillingCollection.objects.filter(
            billing__in=billings,
            status__in=[BillingCollection.Status.POSTED, BillingCollection.Status.REVERSED],
            collection_date__lte=as_of_date,
        ).select_related("treasury_transaction__journal_entry", "reversal_transaction")
    )
    release_rows = list(
        RetentionRelease.objects.filter(
            billing__in=billings,
            status__in=[RetentionRelease.Status.POSTED, RetentionRelease.Status.REVERSED],
            release_date__lte=as_of_date,
        ).select_related("journal_entry")
    )
    flips = journal_reversal_flips(
        [billing.journal_entry_id for billing in billings]
        + [row.journal_entry_id for row in release_rows]
        + [
            row.treasury_transaction.journal_entry_id
            for row in collection_rows
            if row.treasury_transaction_id and row.treasury_transaction.journal_entry_id
        ]
    )
    billings = [
        billing
        for billing in billings
        if entry_active_as_of(billing.journal_entry_id, flips, as_of_date, entry_status=billing.journal_entry.status)
    ]
    if not billings:
        return [], {}
    active_ids = {billing.pk for billing in billings}
    # شرط التاريخ على التحصيل والإفراج أيضًا: تحصيل جرى بعد تاريخ
    # التقرير لا يخصم من مستحق ذلك التاريخ (مستخلص 1 فبراير بـ72,000
    # وتحصيل 50,000 في 5 فبراير → تقرير 3 فبراير = 72,000 لا 22,000).
    collections = {}
    for row in collection_rows:
        if row.billing_id not in active_ids:
            continue
        entry_id = (
            row.treasury_transaction.journal_entry_id
            if row.treasury_transaction_id and row.treasury_transaction.journal_entry_id
            else None
        )
        entry_status = row.treasury_transaction.journal_entry.status if entry_id else None
        if not entry_active_as_of(entry_id, flips, as_of_date, entry_status=entry_status):
            continue
        if row.status == BillingCollection.Status.REVERSED:
            reversal_date = row.reversal_transaction.transaction_date if row.reversal_transaction_id else None
            # معكوس بلا حركة عكس مؤرخة (بيانات قديمة): لا يُعرف متى سقط،
            # فيُعامل كساقط من الأصل كما كان فلتر POSTED يفعل.
            if reversal_date is None or reversal_date <= as_of_date:
                continue
        collections[row.billing_id] = collections.get(row.billing_id, Decimal("0")) + row.amount
    releases = {}
    for row in release_rows:
        if row.billing_id not in active_ids:
            continue
        if not entry_active_as_of(
            row.journal_entry_id,
            flips,
            as_of_date,
            entry_status=row.journal_entry.status if row.journal_entry_id else None,
        ):
            continue
        if row.status == RetentionRelease.Status.REVERSED and not row.journal_entry_id:
            continue
        releases[row.billing_id] = releases.get(row.billing_id, Decimal("0")) + row.amount
    # تسويات الغرامة المستقلة تخفّض 1100 بلا مستخلص يحملها، فتُخصم من
    # مستحقات مستخلصات عقدها بالأقدم أولًا؛ وما لم يجده مستخلص مفتوح يبقى
    # رصيدًا دائنًا للعميل (يُعرض مقدمًا) فلا تفصل الأعمار عن الدفتر.
    penalty_left = {}
    for penalty in _contract_penalty_credits(company, as_of_date, branch):
        bucket = penalty_left.setdefault(
            penalty["contract_id"], {"customer_id": penalty["customer_id"], "left": Decimal("0")}
        )
        bucket["left"] += penalty["amount"]
    items = []
    surplus = {}
    for billing in billings:
        due = (
            (billing.net_amount or Decimal("0"))
            + (releases.get(billing.pk) or Decimal("0"))
            - (collections.get(billing.pk) or Decimal("0"))
        )
        if due > 0:
            bucket = penalty_left.get(billing.contract_id)
            if bucket is not None and bucket["left"] > 0:
                take = min(due, bucket["left"])
                due -= take
                bucket["left"] -= take
        if due < 0:
            # فائض تحصيل فوق المستحق رصيد دائن للعميل على 1100: تخطّيه
            # كان يفصل صافي الأعمار عن الدفتر بمقداره، فيُعرض مقدمًا
            # كرصيد الغرامة المتبقي تمامًا.
            customer_id = billing.project.client_id
            surplus[customer_id] = surplus.get(customer_id, Decimal("0")) - due
            continue
        if due == 0:
            continue
        items.append(
            {
                "customer_id": billing.project.client_id,
                "date": billing.billing_date,
                "amount": due.quantize(CENT, rounding=ROUND_HALF_UP),
                "label": billing.number,
            }
        )
    credits = {}
    for bucket in penalty_left.values():
        if bucket["left"] > 0:
            credits[bucket["customer_id"]] = credits.get(bucket["customer_id"], Decimal("0")) + bucket["left"]
    for customer_id, amount in surplus.items():
        credits[customer_id] = credits.get(customer_id, Decimal("0")) + amount
    return items, credits


def _contracting_open_items(company, as_of_date, branch=None):
    """البنود وحدها من `_contracting_open_items_with_credits`."""
    return _contracting_open_items_with_credits(company, as_of_date, branch)[0]


def _ledger_balance_as_of(company, code, as_of_date, branch=None, account=None) -> Decimal:
    """رصيد حساب في الدفتر (مدين − دائن) حتى تاريخ، بنطاق الفرع نفسه.

    تجميع واحد على سطور الحساب نفسه بدل ميزان مراجعة كامل — الأعمار
    والضريبة تُستدعى في اللوحة، فلا يجوز أن تضيف كلٌّ منها ميزانًا كاملًا.
    account: الحساب نفسه حين يكون مربوطًا (لا يُقرأ بالكود).
    """
    if account is not None:
        lines = effective_journal_lines(company).filter(account=account, entry__entry_date__lte=as_of_date)
    else:
        lines = effective_journal_lines(company).filter(account__code=code, entry__entry_date__lte=as_of_date)
    if branch is not None:
        lines = lines.filter(branch_line_q(branch))
    totals = lines.aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return (totals["debit"] or Decimal("0")) - (totals["credit"] or Decimal("0"))


def _customer_advances_unconsumed_as_of(company, as_of_date, branch=None) -> dict:
    """مقدمات العملاء غير المستهلكة على 2140 حتى التاريخ — {customer_id: صافي}.

    الاستهلاك يُقاس بالحركات المؤرخة (اعتراف إيراد / تخصيص على فاتورة /
    رد للعميل) التي تاريخها حتى `as_of_date`، لا بأرصدة الدفعة الجارية
    (`recognized_amount` وأخواتها): تلك ترصيد تراكمي يقرأ «الآن»، فتخصيص
    يناير كان يُخصم من تقرير ديسمبر فيظهر 60,000 بدل 100,000، وأي اعتراف
    أو رد لاحق يتسرّب إلى الفترة السابقة.

    العكس أيضًا يُحتسب بتاريخه: حركة عُكست في يناير تظل مستهلكة في تقرير
    ديسمبر، وحركة عُكست ثم أُعيدت تعود من تاريخ الإعادة — نفس ما يفعله
    الدفتر في `_ledger_balance_as_of` (قلبات سلسلة العكس المؤرخة).
    والدفعة نفسها تُعامل بالطريقة ذاتها: معكوسة بقيد تاريخه بعد التقرير
    تظل ظاهرة فيه.
    """
    from accounting.services import entry_active_as_of
    from retail.models import (
        CustomerAdvance,
        CustomerAdvanceAllocation,
        CustomerAdvanceRecognition,
        CustomerAdvanceRefund,
    )

    advance_queryset = CustomerAdvance.objects.filter(company=company, advance_date__lte=as_of_date)
    if branch is not None:
        advance_queryset = advance_queryset.filter(branch=branch)
    advances = list(advance_queryset.select_related("treasury_transaction__journal_entry"))
    if not advances:
        return {}
    advance_ids = [adv.pk for adv in advances]
    # الحركات المؤرخة حتى التقرير، بأي حالة عكس: التصفية بالتاريخ لا بالعلم،
    # والعلم يُترجم إلى تاريخ عبر قيد العكس.
    movements = []
    # مسار القيد يختلف: الاعتراف والتخصيص لهما قيد مباشر، والرد قيده على
    # حركة الخزينة (وقد تكون فارغة لرد قديم بلا حركة).
    for model, date_field, entry_attr in (
        (CustomerAdvanceRecognition, "recognition_date", "journal_entry"),
        (CustomerAdvanceAllocation, "allocation_date", "journal_entry"),
        (CustomerAdvanceRefund, "refund_date", "treasury_transaction"),
    ):
        rows = model.objects.filter(advance_id__in=advance_ids, **{f"{date_field}__lte": as_of_date}).select_related(
            entry_attr
        )
        for row in rows:
            source = getattr(row, entry_attr)
            entry = getattr(source, "journal_entry", None) if entry_attr == "treasury_transaction" else source
            movements.append((row.advance_id, row.amount, entry, row.reversed))
    advance_entries = {
        adv.pk: adv.treasury_transaction.journal_entry
        for adv in advances
        if adv.treasury_transaction_id and adv.treasury_transaction.journal_entry_id
    }
    flips = journal_reversal_flips(
        [entry.pk for entry in advance_entries.values()] + [m[2].pk for m in movements if m[2] is not None]
    )
    consumed = {}
    for advance_id, amount, entry, reversed_flag in movements:
        # عكس بلا قيد مرتبط لا تاريخ له، فيُعامل كملغًى من تاريخ حركته
        # (نفس سلوك `entry_active_as_of` مع قيد حالته REVERSED بلا قيد عكس).
        if reversed_flag and entry is None:
            continue
        if not entry_active_as_of(
            entry.pk if entry is not None else None, flips, as_of_date, entry_status=entry.status if entry else None
        ):
            continue
        consumed[advance_id] = consumed.get(advance_id, Decimal("0")) + (amount or Decimal("0"))
    unconsumed = {}
    for adv in advances:
        entry = advance_entries.get(adv.pk)
        if entry is not None:
            if not entry_active_as_of(entry.pk, flips, as_of_date, entry_status=entry.status):
                continue
        elif adv.status == CustomerAdvance.Status.REVERSED:
            # بلا حركة خزينة/قيد (دفعة مصدرها شيك وارد): لا تاريخ للعكس.
            continue
        # الصافي بعد الضريبة: الضريبة استحقت يوم القبض وخرجت من 2140.
        remaining = (adv.amount or Decimal("0")) - (adv.tax_amount or Decimal("0"))
        remaining -= consumed.get(adv.pk, Decimal("0"))
        if remaining > 0:
            unconsumed[adv.customer_id] = unconsumed.get(adv.customer_id, Decimal("0")) + remaining
    return unconsumed


def ar_aging(company, as_of_date, branch=None) -> dict:
    """أعمار الذمم المدينة: تحصيلات ومرتجعات تُوزَّع على أقدم الفواتير أولًا (FIFO).

    الرصيد الافتتاحي للعميل يُصنَّف بعمره من تاريخ سريانه (L-034)،
    ولا يظهر قبل تاريخ سريانه أصلًا.
    branch: فرع واحد فقط — تُصفّى الفواتير والمرتجعات والإيصالات
    بفرعها؛ الرصيد الافتتاحي على مستوى الشركة بلا فرع فيُستبعد من
    أعمار فرع واحد ويظهر في «كل الفروع» فقط.
    """
    _reset_control_codes()
    from retail.services import _invoice_active_as_of_q

    from retail.services import _invoice_rows

    invoices = _invoice_rows(
        SalesInvoice.objects.filter(
            company=company,
            invoice_date__lte=as_of_date,
            **({"branch": branch} if branch is not None else {}),
        )
        .filter(_invoice_active_as_of_q(SalesInvoice, as_of_date))
        .distinct()
        .order_by("invoice_date", "id"),
        company,
    )
    # الأرصدة بالقيمة الدفترية (لا بالنقد): مساعد القيمة الدفترية
    # يطابق 1100 — فاتورة أجنبية أُعيد تقييمها ثم حُصّل جزء منها
    # يبقى متبقيها بقيمته الدفترية لا بأصليها ناقص النقد. فواتير
    # النقد لا تدخل 1100 أصلًا فيستبعدها المساعد (آجل فقط).
    from retail.services import _carrying_prefetch, _customer_invoice_carrying_remaining

    partner_ids = {inv.customer_id for inv in invoices}
    # عملاء الفواتير + أصحاب رصيد افتتاحي (أو تعديل افتتاحي لاحق صفّره
    # وكان له رصيد في تاريخ التقرير) في استعلام واحد بكائناتهم — كانت
    # ثلاثة استعلامات (معرّفات افتتاحي، معرّفات تعديل لاحق، ثم الكائنات).
    from django.db.models import CharField, Exists, OuterRef
    from django.db.models.functions import Cast

    customers_q = Q(pk__in=partner_ids)
    if branch is None:
        future_adjustment = JournalEntry.objects.filter(
            company=company,
            source_type="customer_opening_adjustment",
            status__in=EFFECTIVE_STATUSES,
            entry_date__gt=as_of_date,
            source_id=Cast(OuterRef("pk"), CharField()),
        )
        customers_q |= ~Q(opening_balance=0) | Exists(future_adjustment)
    customers = list(Customer.objects.filter(company=company).filter(customers_q).order_by("pk"))
    partner_ids |= {cust.pk for cust in customers}
    balances = {}
    opening_remaining = {}
    opening_dates = {}
    # بيانات محمّلة مرة واحدة لكل العملاء بدل استعلامات لكل عميل (N+1).
    carrying_prefetch = _carrying_prefetch(company, as_of_date=as_of_date, branch=branch)
    opening_effective, opening_future_delta = (
        _opening_data_prefetch(
            company,
            "customer",
            partner_ids,
            as_of_date,
            opening_dates={c.pk: c.opening_date for c in customers if c.opening_date is not None},
        )
        if branch is None
        else ({}, {})
    )
    customers_by_id = {}
    for cust in customers:
        customers_by_id[cust.pk] = cust
        historical_opening = (
            (cust.opening_balance or Decimal("0")) - opening_future_delta.get(cust.pk, Decimal("0"))
            if branch is None
            else None
        )
        carrying = _customer_invoice_carrying_remaining(
            company,
            cust,
            as_of_date=as_of_date,
            branch=branch,
            opening_balance=historical_opening,
            prefetched=carrying_prefetch,
        )
        opening_consumed = carrying.pop("_opening_consumed", Decimal("0"))
        # الرصيد الافتتاحي بلا فرع: يظهر في «كل الفروع» فقط،
        # ولا يظهر في تقرير سابق لتاريخ سريانه، وبقيمته في تاريخ
        # التقرير لا بقيمته الحالية بعد تعديلات لاحقة.
        if branch is None:
            effective_date = opening_effective.get(cust.pk)
            if effective_date is None:
                created = getattr(cust, "created_at", None)
                # التاريخ المحلي لا UTC: بين منتصف الليل المحلي وتوقيت UTC
                # يعطي .date() يوم الأمس فيُسقط الافتتاحي من «جارٍ» إلى «1–30».
                effective_date = (
                    timezone.localtime(created).date()
                    if created is not None and timezone.is_aware(created)
                    else (created.date() if created is not None else None)
                )
            opening_dates[cust.pk] = effective_date
            opening_remaining[cust.pk] = (
                Decimal("0")
                if (effective_date is not None and as_of_date < effective_date)
                else historical_opening - opening_consumed
            )
        else:
            opening_remaining[cust.pk] = Decimal("0")
        for inv_id, row in carrying.items():
            # مفاتيح مساعدة تبدأ بشرطة سفلية (_opening_consumed،
            # _refund_leftover) ليست فواتير ولا تُفكَّك.
            if isinstance(inv_id, str):
                continue
            _owed, remaining_carrying, _orig = row
            balances[inv_id] = remaining_carrying
    for inv in invoices:
        balances.setdefault(inv.id, Decimal("0"))

    def _allocate(customer_id, amount, preferred_invoice_id=None):
        remaining = Decimal(amount)
        if preferred_invoice_id and preferred_invoice_id in balances:
            take = min(balances[preferred_invoice_id], remaining)
            balances[preferred_invoice_id] -= take
            remaining -= take
        if remaining > 0:
            for inv in invoices:
                if inv.customer_id != customer_id:
                    continue
                if balances[inv.id] <= 0:
                    continue
                take = min(balances[inv.id], remaining)
                balances[inv.id] -= take
                remaining -= take
                if remaining <= 0:
                    break
        return remaining

    # مرتجعات آجلة بلا فاتورة مربوطة تُوزَّع FIFO على فواتير العميل
    # بصافي خصم المنبع؛ المربوطة بفاتورة خصمها المساعد أصلًا من
    # مستحقها. مرتجع الخزينة ردّ نقدًا ولم يمس 1100 فلا يدخل —
    # بنفس شروط customer_outstanding وكشف العميل.
    from retail.services import entry_active_as_of, sales_return_ar_amount

    # المرتجع المعكوس كان فعّالًا قبل تاريخ عكسه: استبعاده من كل تاريخ
    # كان يفصل الأعمار عن الدفتر بمبلغ المرتجع في التواريخ السابقة
    # للعكس (بند ٣/٣). نضيف المعكوس بنفس منطق مرتجعات الفواتير المربوطة
    # في _carrying_prefetch: فعّال حتى تاريخ العكس ثم يسقط.
    unlinked_returns = list(
        SalesReturn.objects.filter(
            company=company,
            status__in=(SalesReturn.Status.POSTED, SalesReturn.Status.REVERSED),
            return_date__lte=as_of_date,
            sales_invoice__isnull=True,
            **({"branch": branch} if branch is not None else {}),
        )
        .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
        .select_related("journal_entry")
        .order_by("return_date", "id")
    )
    reversed_present = any(
        ret.status == SalesReturn.Status.REVERSED
        or (ret.journal_entry_id and ret.journal_entry.status == JournalEntry.Status.REVERSED)
        for ret in unlinked_returns
    )
    return_flips = (
        journal_reversal_flips([ret.journal_entry_id for ret in unlinked_returns]) if reversed_present else {}
    )
    for ret in unlinked_returns:
        if not entry_active_as_of(
            ret.journal_entry_id,
            return_flips,
            as_of_date,
            entry_status=ret.journal_entry.status if ret.journal_entry_id else None,
        ):
            continue
        _allocate(ret.customer_id, sales_return_ar_amount(ret))

    # التحصيلات استهلكها مساعد القيمة الدفترية أصلًا (مخصصة على
    # فواتيرها + تجمع FIFO بعد الرصيد الافتتاحي، ومصفّاة بفرعها
    # عند تحديد فرع) — لا تُخصم هنا مرة ثانية، وبمبالغها النقدية
    # خاصةً لا بقيمتها الدفترية.

    # تطبيق عربون حجز عربية (مدين 2140 / دائن 1100): قيد بلا إيصال وبلا
    # تخصيص دفعة مقدمة، فبلا إدخاله تبقى الأعمار بإجمالي الفاتورة بينما
    # 1100 ناقص العربون. يُخصم من فاتورة الحجز نفسها أولًا ثم بالأقدم.
    for deposit_row in _cartrade_deposit_credit_rows(company, as_of_date, branch=branch):
        _allocate(deposit_row["customer_id"], deposit_row["amount"], preferred_invoice_id=deposit_row["invoice_id"])

    # مقاصة مبادلة عربية (بند ٥٤): مدين 2000 / دائن 1100 بلا إيصال — تُخصم
    # من فاتورة المبادلة نفسها أولًا ثم بالأقدم، كما يفعل العربون.
    for tradein_row in _cartrade_tradein_credit_rows(company, as_of_date, branch=branch):
        _allocate(tradein_row["customer_id"], tradein_row["amount"], preferred_invoice_id=tradein_row["invoice_id"])

    # بند ٣٢: سداد الشيك الوارد المؤجل يصل من مساعد القيمة الدفترية
    # (`retail.services._carrying_prefetch`) — مصدر واحد للأعمار والكشف
    # والمستحق، فلا يُخصم هنا مرة ثانية.

    def _bucket_for_age(age_days):
        """شريحة العمر — نفس حدود الشرائح أدناه، دالة واحدة للفواتير والافتتاحي."""
        if age_days <= 0:
            return "current"
        if age_days <= 30:
            return "1_30"
        if age_days <= 60:
            return "31_60"
        if age_days <= 90:
            return "61_90"
        return "over_90"

    buckets = {
        "current": Decimal("0"),
        "1_30": Decimal("0"),
        "31_60": Decimal("0"),
        "61_90": Decimal("0"),
        "over_90": Decimal("0"),
    }
    per_customer = {}
    for inv in invoices:
        bal = balances[inv.id]
        if bal <= 0:
            continue
        age = (as_of_date - (inv.due_date or inv.invoice_date)).days
        if age <= 0:
            bucket = "current"
        elif age <= 30:
            bucket = "1_30"
        elif age <= 60:
            bucket = "31_60"
        elif age <= 90:
            bucket = "61_90"
        else:
            bucket = "over_90"
        buckets[bucket] += bal
        entry = per_customer.setdefault(
            inv.customer_id,
            {
                "customer_id": inv.customer_id,
                "customer_name": (customers_by_id[inv.customer_id].name if inv.customer_id in customers_by_id else ""),
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            },
        )
        entry[bucket] += bal
        entry["total"] += bal

    # الرصيد الافتتاحي المتبقي للعملاء — في شريحته بعمره الحقيقي (L-034).

    for cust_id, opening in opening_remaining.items():
        if opening <= 0:
            continue
        # القرار L-034 (١٩ ديسمبر): الرصيد الافتتاحي يُصنَّف بعمره من تاريخ
        # سريانه (تاريخ تعديله أو إنشاء الملف) لا 90+ دائمًا — فرصيد عميل
        # أُنشئ هذا الشهر لا يظهر متأخرًا 90 يومًا.
        effective = opening_dates.get(cust_id)
        age = (as_of_date - effective).days if effective is not None else 9999
        opening_bucket = _bucket_for_age(age)
        buckets[opening_bucket] += opening
        cust = customers_by_id.get(cust_id)
        entry = per_customer.setdefault(
            cust_id,
            {
                "customer_id": cust_id,
                "customer_name": cust.name if cust else "",
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            },
        )
        entry[opening_bucket] += opening
        entry["total"] += opening

    # مستخلصات المقاولات المعتمدة غير المحصَّلة: ذمم على عميل المشروع
    # بتاريخ المستخلص — كانت غائبة عن الأعمار تمامًا.
    contracting_items, contracting_credits = _contracting_open_items_with_credits(company, as_of_date, branch)
    for item in contracting_items:
        age = (as_of_date - item["date"]).days
        if age <= 0:
            bucket = "current"
        elif age <= 30:
            bucket = "1_30"
        elif age <= 60:
            bucket = "31_60"
        elif age <= 90:
            bucket = "61_90"
        else:
            bucket = "over_90"
        buckets[bucket] += item["amount"]
        cust = customers_by_id.get(item["customer_id"])
        if cust is None:
            cust = Customer.objects.filter(company=company, pk=item["customer_id"]).first()
            if cust is not None:
                customers_by_id[cust.pk] = cust
        entry = per_customer.setdefault(
            item["customer_id"],
            {
                "customer_id": item["customer_id"],
                "customer_name": cust.name if cust else "",
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            },
        )
        entry[bucket] += item["amount"]
        entry["total"] += item["amount"]

    total = sum(buckets.values(), Decimal("0"))
    # فائض سداد بعد مرتجع (مدفوع > مستحق) مقدم للعميل: يُعرض
    # advances ويُخصم من الإجمالي في net_total ليطابق صافي 1100.
    from retail.services import _payment_map_prefetch, sales_invoice_payment_map

    # بيانات خريطة السداد مرة واحدة لكل العملاء بدل ٥ استعلامات لكل عميل.
    excess_map = (
        sales_invoice_payment_map(
            company,
            invoices,
            as_of_date=as_of_date,
            branch=branch,
            prefetched=_payment_map_prefetch(
                company,
                {inv.customer_id for inv in invoices},
                as_of_date=as_of_date,
                branch=branch,
                customers=customers_by_id,
            ),
        )
        if invoices
        else {}
    )
    # مقدمات 2140 القائمة لكل عميل (غير المستهلكة): عمود مستقل لا يخصم من
    # الذمم — المقدمة التزام لا ذمة، لكن العميل يجب أن يظل ظاهرًا برصيده.
    advance_2140 = _customer_advances_unconsumed_as_of(company, as_of_date, branch=branch)

    per_customer_advances = {}
    for inv in invoices:
        excess = excess_map.get(inv.id, {}).get("excess_amount", Decimal("0"))
        if excess > 0:
            per_customer_advances[inv.customer_id] = per_customer_advances.get(inv.customer_id, Decimal("0")) + excess
    # رصيد افتتاحي دائن (سالب) = مقدم من العميل استُهلك على
    # فواتيره؛ المتبقي منه مقدم يظهر في advances (افتتاحي
    # ‎-100,000 وفواتير 60,000 بلا تحصيل → مقدم متبقٍّ 40,000).
    for cust_id, opening in opening_remaining.items():
        if opening < 0:
            per_customer_advances[cust_id] = per_customer_advances.get(cust_id, Decimal("0")) - opening
    # رصيد دائن من تسوية غرامة تجاوزت مستحقات العقد: دائن 1100 بلا مستخلص
    # يحمله، يُعرض رصيدًا دائنًا للعميل فيُطابق net_total صافي 1100.
    for cust_id, credit in contracting_credits.items():
        per_customer_advances[cust_id] = per_customer_advances.get(cust_id, Decimal("0")) + credit
    # بند «زيادة الشيك الوارد المؤجل عن المديونية»: الباقي بعد كل فواتير
    # العميل رصيد لصالحه (دفعة مقدمة) — يُعلن في advances ويُستهلك في أول
    # فاتورة قادمة، بدل أن يختفي بينما 1100 دائن.
    from retail.services import _customer_invoice_carrying_remaining

    leftover_candidates = set(per_customer) | set(per_customer_advances) | set(carrying_prefetch["pool"])
    for cust_id in leftover_candidates:
        # العملاء محمّلون أصلًا في customers_by_id — استعلام لكل عميل هنا
        # كان N+1 يكبر مع عدد العملاء (40 عميلًا = 40 استعلامًا زائدًا).
        customer_row = customers_by_id.get(cust_id)
        if customer_row is None:
            customer_row = Customer.objects.filter(company=company, pk=cust_id).first()
            if customer_row is not None:
                customers_by_id[cust_id] = customer_row
        if customer_row is None:
            continue
        leftover = _customer_invoice_carrying_remaining(
            company,
            customer_row,
            as_of_date=as_of_date,
            branch=branch,
            prefetched=carrying_prefetch,
        ).get("_pool_leftover", Decimal("0"))
        if leftover > 0:
            per_customer_advances[cust_id] = per_customer_advances.get(cust_id, Decimal("0")) + leftover
    advances_total = sum(per_customer_advances.values(), Decimal("0"))
    for cust_id in advance_2140:
        if cust_id not in per_customer:
            cust = customers_by_id.get(cust_id) or Customer.objects.filter(company=company, pk=cust_id).first()
            if cust is not None:
                customers_by_id[cust_id] = cust
            per_customer[cust_id] = {
                "customer_id": cust_id,
                "customer_name": cust.name if cust else "",
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            }
    for cust_id in per_customer_advances:
        if cust_id not in per_customer:
            cust = customers_by_id.get(cust_id) or Customer.objects.filter(company=company, pk=cust_id).first()
            per_customer[cust_id] = {
                "customer_id": cust_id,
                "customer_name": cust.name if cust else "",
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            }
    # المتأخر: أرصدة فواتير تجاوزت تاريخ استحقاقها (شرط السداد) حتى التاريخ.
    overdue_total = Decimal("0")
    per_customer_overdue = {}
    for inv in invoices:
        bal = balances[inv.id]
        due = inv.due_date or inv.invoice_date
        if bal > 0 and due < as_of_date:
            overdue_total += bal
            per_customer_overdue[inv.customer_id] = per_customer_overdue.get(inv.customer_id, Decimal("0")) + bal
    # الرصيد الافتتاحي متأخر من اليوم التالي لتاريخ سريانه (نفس قاعدة الفواتير).
    for cust_id, opening in opening_remaining.items():
        if opening > 0:
            effective = opening_dates.get(cust_id)
            age = (as_of_date - effective).days if effective is not None else 9999
            if age > 0:
                overdue_total += opening
                per_customer_overdue[cust_id] = per_customer_overdue.get(cust_id, Decimal("0")) + opening
    # مستخلص مقاولات تاريخه قبل اليوم متأخر بالتعريف (تاريخ المستخلص
    # هو تاريخ استحقاقه).
    for item in contracting_items:
        if item["date"] < as_of_date:
            overdue_total += item["amount"]
            per_customer_overdue[item["customer_id"]] = (
                per_customer_overdue.get(item["customer_id"], Decimal("0")) + item["amount"]
            )
    customers = [
        {
            **c,
            "current": _money(c["current"]),
            "1_30": _money(c["1_30"]),
            "31_60": _money(c["31_60"]),
            "61_90": _money(c["61_90"]),
            "over_90": _money(c["over_90"]),
            "total": _money(c["total"]),
            "advances": _money(per_customer_advances.get(c["customer_id"], Decimal("0"))),
            "advance_2140": _money(advance_2140.get(c["customer_id"], Decimal("0"))),
            "net_total": _money(c["total"] - per_customer_advances.get(c["customer_id"], Decimal("0"))),
            "overdue": _money(per_customer_overdue.get(c["customer_id"], Decimal("0"))),
        }
        for c in sorted(
            per_customer.values(),
            key=lambda x: -(x["total"] - per_customer_advances.get(x["customer_id"], Decimal("0"))),
        )
    ]
    # مقدمات العملاء الحقيقية على 2140 (إيراد مؤجل) لا تظهر في advances
    # المستندية وحدها: عميل دفع مقدمًا ولم يُخصَّص بعد رصيده على 2140،
    # فالشاشة كانت لا تراه. يُعرض رصيد الدفتر صراحة بجانب المستندي.
    ledger_advances = -_ledger_balance_as_of(company, "2140", as_of_date, branch=branch)
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "buckets": {k: _money(v) for k, v in buckets.items()},
        "total": _money(total),
        "advances": _money(advances_total),
        "ledger_advance_balance_2140": _money(ledger_advances),
        "advance_2140_total": _money(sum(advance_2140.values(), Decimal("0"))),
        "net_total": _money(total - advances_total),
        "overdue": _money(overdue_total),
        "customers": customers,
        # افتتاحي بلا فرع خارج تقرير الفرع: يُفصَح عنه لا يختفي (دفعة ٤).
        "branchless_opening_excluded": (
            _branchless_opening_disclosure(company, "customer", as_of_date) if branch is not None else None
        ),
    }


def control_account_gaps(company, as_of_date, branch=None) -> dict:
    """أرصدة رقابية بلا تفصيل (MED-M5ب): رصيد الدفتر مقابل الدفتر الفرعي.

    الحساب الرقابي (control_role) يحمل رصيدًا واحدًا في الدفتر ويجب أن
    يساوي مجموع مستنداته الفرعية. الفرق يعني قيدًا على الحساب بلا مستند
    — ذمة بلا صاحب لا تُحصَّل ولا تُسوَّى (رصيد 1120 يتيم قعد سنوات في
    المراجعة). التقرير يعرض الفرق صريحًا لكل حساب، والحسابات التي لا
    دفتر فرعي معروف لها تُعرض «بلا دفتر فرعي» ليُراجعها المحاسب يدويًا.
    """
    _reset_control_codes()
    from accounting.services import control_account_reason, trial_balance

    def _dec(value):
        return Decimal(str(value)).quantize(Decimal("0.01"))

    # أساس الدفتر الفرعي لكل دور رقابي. الدور (control_role) هو الحكم لا
    # الكود: دليل مخصص قد يضع الدور على كود آخر. والحسابان لا يتقاسمان
    # أساسًا واحدًا: فاتورة الزيارة ترحّل حصة المريض على 1100 وحصة التأمين
    # على 1120، فمقارنة 1100 بأعمار الذمم وحدها تُظهر حصة المريض فرقًا
    # (10,000) ومقارنة 1120 بإجمالي أعمار المرضى والتأمين تُظهر حصة المريض
    # فرقًا معاكسًا — فرقان وهميان والدفتر سليم.
    cache = {}

    def _medical_aging():
        if "medical" not in cache:
            cache["medical"] = medical_receivables_aging(company, as_of_date, branch=branch)
        return cache["medical"]

    def _ar_aging():
        if "ar" not in cache:
            cache["ar"] = ar_aging(company, as_of_date, branch=branch)
        return cache["ar"]

    def _ap_aging():
        if "ap" not in cache:
            cache["ap"] = ap_aging(company, as_of_date, branch=branch)
        return cache["ap"]

    def _subcontractor_2000():
        """رصيد 2000 المنسوب لشهادات/دفعات الباطن حتى التاريخ (دائن موجب).

        أعمار الموردين لا تقرأ مقاولي الباطن، فمقارنة 2000 بها وحدها
        تُظهر مستحق الباطن فرقًا وهميًا — أو تُترك «بلا دفتر فرعي» كما
        كانت. الأساس: أعمار موردين (صافٍ) + دفتري باطن من قيوده.
        """
        if "sub2000" in cache:
            return cache["sub2000"]
        cache["sub2000"] = _subcontractor_2000_balance(company, as_of_date, branch=branch)
        return cache["sub2000"]

    known = {
        "1100": (
            "أعمار الذمم المدينة + ذمم المرضى (صافٍ بعد فائض السداد)",
            lambda: (
                _dec(_ar_aging()["net_total"])
                + _dec(_medical_aging()["patient_total"])
                - _dec(_medical_aging().get("patient_advances", "0"))
            ),
        ),
        "1120": (
            "أعمار ذمم شركات التأمين (صافٍ بعد فائض السداد)",
            lambda: _dec(_medical_aging()["insurance_total"]) - _dec(_medical_aging().get("insurance_advances", "0")),
        ),
        # 2000 التزام: رصيد الميزان (مدين−دائن) سالب، فالفرعي بإشارته.
        "2000": (
            "أعمار الموردين (صافٍ) + مستحق مقاولي الباطن الدفتري",
            lambda: -(_dec(_ap_aging()["net_total"]) + _dec(_subcontractor_2000())),
        ),
    }
    # حساب مراقبة مربوط بكود غير 1100/2000 وبلا control_role: دوره هو دور
    # الحساب القياسي، وإلا صار «بلا دفتر فرعي» بعد أن صار الربط ممكنًا.
    mapped_roles = {}
    for control_role, mapped_code in (
        ("1100", _control_code(company, "1100")),
        ("2000", _control_code(company, "2000")),
    ):
        if mapped_code == control_role:
            continue
        control = ChartOfAccount.objects.filter(company=company, code=mapped_code).first()
        if control is not None and not (getattr(control, "control_role", "") or "").strip():
            mapped_roles[mapped_code] = control_role
    rows = []
    for row in trial_balance(company, date_to=as_of_date, branch=branch)["rows"]:
        account = ChartOfAccount.objects.filter(company=company, code=row["code"]).first()
        if account is None:
            continue
        reason = control_account_reason(account)
        if reason is None:
            continue
        ledger = _dec(row["closing_balance"])
        role = (getattr(account, "control_role", "") or "").strip() or mapped_roles.get(row["code"], "")
        resolver = known.get(role)
        if resolver is None:
            rows.append(
                {
                    "code": row["code"],
                    "account": row["account"],
                    "control_for": reason,
                    "ledger_balance": str(ledger),
                    "subledger_total": None,
                    "difference": None,
                    "basis": None,
                    "status": "بلا دفتر فرعي",
                }
            )
            continue
        basis, resolve = resolver
        subledger = resolve()
        difference = _dec(ledger - subledger)
        rows.append(
            {
                "code": row["code"],
                "account": row["account"],
                "control_for": reason,
                "ledger_balance": str(ledger),
                "subledger_total": str(subledger),
                "difference": str(difference),
                "basis": basis,
                "status": "مطابق" if difference == Decimal("0") else "فرق يحتاج تسوية",
            }
        )
    gaps = [r for r in rows if r["status"] == "فرق يحتاج تسوية"]
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "rows": rows,
        "gap_count": len(gaps),
        "gap_total": str(_dec(sum((Decimal(r["difference"]) for r in gaps), Decimal("0")))),
        "unmapped_count": len([r for r in rows if r["status"] == "بلا دفتر فرعي"]),
    }


def _subcontractor_2000_balance(company, as_of_date, branch=None) -> Decimal:
    """رصيد 2000 المنسوب لشهادات/دفعات مقاولي الباطن حتى التاريخ (دائن موجب).

    مشترك بين «الأرصدة الرقابية بلا تفصيل» و«الأعمار الموحدة»: الأساس
    واحد، فلا يظهر فرق في تقرير ويختفي في الآخر.
    """
    from contracting.models import SubcontractorCertificate, SubcontractorPayment

    cert_ids = [
        str(pk)
        for pk in SubcontractorCertificate.objects.filter(contract__company=company).values_list("pk", flat=True)
    ]
    pay_ids = [
        str(pk) for pk in SubcontractorPayment.objects.filter(contract__company=company).values_list("pk", flat=True)
    ]
    if not cert_ids and not pay_ids:
        return Decimal("0")
    lines = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        entry__entry_date__lte=as_of_date,
        account__code=_control_code(company, "2000"),
    ).filter(
        Q(entry__source_type="subcontractor_certificate", entry__source_id__in=cert_ids)
        | Q(entry__source_type__startswith="subcontractor_payment", entry__source_id__in=pay_ids)
    )
    if branch is not None:
        lines = lines.filter(entry__branch=branch)
    agg = lines.aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return (agg["credit"] or Decimal("0")) - (agg["debit"] or Decimal("0"))


def unified_aging(company, as_of_date, branch=None, include_zero=False) -> dict:
    """أعمار موحدة: العملاء والموردون في تقرير واحد بسطر تسوية 1100/2000.

    كل جانب يعرض أعماره كما يعرضها تقريره المستقل، ثم سطر «غير مُوزَّع»
    يربط الدفتري الفرعي برصيد الحساب الرقابي في الدفتر، فمجموع الجانب =
    رصيد الحساب **بالقرش**. الفرق يُعرض ولا يُسوّى (قرار معتمد): قد يكون
    ذمة بلا مستند، أو ذمة نشاط آخر (مرضى/باطن)، والسبب مكتوب في `basis`.

    الاتجاه صريح: جانب العملاء مدين وجانب الموردين دائن، ورصيد الدفتر
    يُعرض أيضًا مدينًا/دائنًا كما في ميزان المراجعة.

    include_zero: يُمرَّر لجانب الموردين كما كان في شاشة أعمار الذمم الدائنة
    قبل دمجها هنا (٢٧/١٢) — مورد له حركة حتى التاريخ ورصيده صفر يظهر.
    """
    _reset_control_codes()
    from core.activity_scope import company_has_activity

    def _dec(value):
        return Decimal(str(value)).quantize(CENT)

    ar = ar_aging(company, as_of_date, branch=branch)
    ap = ap_aging(company, as_of_date, branch=branch, include_zero=include_zero)
    # ذمم المرضى تدخل 1100 (حصة المريض) و1120 (حصة التأمين): إغفالها في
    # شركة طبية يجعل فرق التسوية وهميًا والدفتر سليمًا.
    medical = (
        medical_receivables_aging(company, as_of_date, branch=branch)
        if company_has_activity(company, "medical")
        else None
    )
    subcontractor_2000 = _subcontractor_2000_balance(company, as_of_date, branch=branch)

    ar_net = _dec(ar["net_total"])
    ap_net = _dec(ap["net_total"])
    patient_net = Decimal("0")
    if medical is not None:
        patient_net = _dec(medical["patient_total"]) - _dec(medical.get("patient_advances", "0"))

    ar_code = _control_code(company, "1100")
    ap_code = _control_code(company, "2000")
    ledger = {}
    for row in trial_balance(company, date_to=as_of_date, branch=branch)["rows"]:
        if row["code"] in (ar_code, ap_code):
            ledger[row["code"]] = _dec(row["closing_balance"])

    def _rows(rows, side, id_key, name_key):
        return [
            {
                "side": side,
                "partner_id": row[id_key],
                "partner_name": row[name_key],
                "current": row["current"],
                "1_30": row["1_30"],
                "31_60": row["31_60"],
                "61_90": row["61_90"],
                "over_90": row["over_90"],
                "total": row["total"],
                "advances": row["advances"],
                "net_total": row["net_total"],
                "overdue": row["overdue"],
                # صف رصيده صفر صريح (include_zero): يوصل للشاشة كما هو حتى
                # تعلن «رصيد صفر» بدل «متأخر: 0».
                "zero_balance": bool(row.get("zero_balance")),
            }
            for row in rows
        ]

    ar_rows = _rows(ar["customers"], "customer", "customer_id", "customer_name")
    ap_rows = _rows(ap["suppliers"], "supplier", "supplier_id", "supplier_name")

    def _settlement(code, direction, rows, aging_total, subledger, basis, reason):
        """سطر تسوية حساب رقابي: الدفتري الفرعي + غير المُوزَّع = رصيد الدفتر."""
        ledger_debit = ledger.get(code, Decimal("0"))
        # رصيد الدفتر باتجاه الجانب: العملاء مدين موجب، الموردون دائن موجب.
        ledger_side = ledger_debit if direction == "debit" else -ledger_debit
        unallocated = _dec(ledger_side - subledger)
        return {
            "account_code": code,
            "direction": "مدين" if direction == "debit" else "دائن",
            "direction_key": direction,
            "rows_total": str(_dec(sum((Decimal(r["net_total"]) for r in rows), Decimal("0")))),
            "subledger_total": str(_dec(subledger)),
            "unallocated": str(unallocated),
            "ledger_balance": str(_dec(ledger_side)),
            "ledger_debit_balance": str(ledger_debit),
            "basis": basis,
            "note": reason if unallocated == Decimal("0") else f"غير مُوزَّع {unallocated} — {reason}",
            "reconciled": unallocated == Decimal("0"),
        }

    ar_basis = "أعمار الذمم المدينة (صافي بعد مقدمات العملاء)"
    if medical is not None:
        ar_basis += " + ذمم المرضى (صافي بعد فائض السداد)"
    ar_settlement = _settlement(
        ar_code,
        "debit",
        ar_rows,
        ar_net,
        ar_net + patient_net,
        ar_basis,
        "رصيد 1100 في الدفتر يزيد/ينقص عن الأعمار بقيد مباشر على الحساب بلا مستند",
    )
    ap_settlement = _settlement(
        ap_code,
        "credit",
        ap_rows,
        ap_net,
        ap_net + _dec(subcontractor_2000),
        "أعمار الموردين (صافي) + مستحق مقاولي الباطن الدفتري",
        "رصيد 2000 في الدفتر يزيد/ينقص عن الأعمار بقيد مباشر على الحساب بلا مستند",
    )

    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "bucket_keys": ["current", "1_30", "31_60", "61_90", "over_90"],
        "rows": ar_rows + ap_rows,
        "customers": ar_rows,
        "suppliers": ap_rows,
        "sides": [
            {
                "key": "ar",
                "title": "الذمم المدينة (العملاء)",
                "account_code": ar_code,
                "rows": ar_rows,
                "buckets": ar["buckets"],
                "total": ar["total"],
                "advances": ar["advances"],
                "net_total": ar["net_total"],
                "overdue": ar["overdue"],
                "settlement": ar_settlement,
                # افتتاحي بلا فرع خارج تقرير الفرع: يُفصَح عنه في جانبه
                # لا في الإجمالي وحده، وإلا اختفى من الشاشة.
                "branchless_opening_excluded": ar.get("branchless_opening_excluded"),
            },
            {
                "key": "ap",
                "title": "الذمم الدائنة (الموردون)",
                "account_code": ap_code,
                "rows": ap_rows,
                "buckets": ap["buckets"],
                "total": ap["total"],
                "advances": ap["advances"],
                "net_total": ap["net_total"],
                "overdue": ap["overdue"],
                "settlement": ap_settlement,
                # مرآة جانب العملاء: الذمة الافتتاحية للمورّد بلا فرع كانت
                # تُفصَح في تقرير الدائنين وحده، فالشاشة الموحدة (التي حلت
                # مكانه) كانت تعرض صفرًا ولا تُعلن الـ٣٬٠٠٠ — بند ورقة القرار.
                "branchless_opening_excluded": ap.get("branchless_opening_excluded"),
            },
        ],
        "settlement": [ar_settlement, ap_settlement],
        "unallocated_total": str(_dec(Decimal(ar_settlement["unallocated"]) + Decimal(ap_settlement["unallocated"]))),
        "patient_advances_used": (medical.get("patient_advances") if medical is not None else None),
        "subcontractor_2000": str(_dec(subcontractor_2000)),
        "branchless_opening_excluded": ar.get("branchless_opening_excluded"),
    }


# ---------------------------------------------------------------------------
# أعمار العهد والنثريات — الحسابان الرقابيان 1160 / 1020
# ---------------------------------------------------------------------------

CUSTODY_PETTY_BUCKETS = (
    ("current", "حتى تاريخه"),
    ("1_30", "1-30 يوم"),
    ("31_60", "31-60 يوم"),
    ("61_90", "61-90 يوم"),
    ("over_90", "أكثر من 90 يومًا"),
)


_BUCKET_LABELS = dict(CUSTODY_PETTY_BUCKETS)


def _bucket_label(bucket):
    return _BUCKET_LABELS.get(bucket, bucket)


def _custody_petty_bucket(age_days):
    """شريحة العمر — نفس حدود شرائح أعمار الذمم، دالة واحدة للعهد والصناديق."""
    if age_days <= 0:
        return "current"
    if age_days <= 30:
        return "1_30"
    if age_days <= 60:
        return "31_60"
    if age_days <= 90:
        return "61_90"
    return "over_90"


def _bucket_zero():
    return {key: ZERO for key, _label in CUSTODY_PETTY_BUCKETS}


def _tree_codes(company, roots):
    """أكواد شجرة كل حساب: الجذر وكل فروعه — الانتماء بالأب لا بالكود.

    العهدة تُرحَّل على الجذر أو على حساب فرعي داخل شجرتها (حساب اختياري
    في المستند)، و1020 قد يفتح تحته المستخدم حسابًا فرعيًا؛ فقراءة الجذر
    وحده تُظهر فرق تسوية وهميًا في التقرير.
    """
    rows = list(ChartOfAccount.objects.filter(company=company).values("id", "code", "parent_id"))
    code_of = {row["id"]: row["code"] for row in rows}
    parent_of = {row["id"]: row["parent_id"] for row in rows}
    out = {root: set() for root in roots}
    for row in rows:
        node = row["id"]
        seen = set()
        while node is not None and node not in seen:
            seen.add(node)
            code = code_of.get(node)
            if code in out:
                out[code].add(row["code"])
                break
            node = parent_of.get(node)
    return out


def _custody_aging_rows(company, as_of_date, branch):
    """صفوف العهد: المتبقي غير المسوَّى من كل عهدة قائمة حتى التاريخ.

    الأعمار من خدمة العهد نفسها (`custody_aging`) — مصدر واحد للحكم على
    المتبقي التاريخي والعكس، فلا يخالف هذا التقرير شاشة العهد.
    """
    from custody.models import Custody
    from custody.services import custody_aging

    data = custody_aging(company, as_of_date=as_of_date, branch=branch)
    documents = {
        custody.pk: custody
        for custody in Custody.objects.filter(
            company=company, pk__in=[row["custody"] for row in data["rows"]]
        ).select_related("employee", "treasury_account")
    }
    rows = []
    for row in data["rows"]:
        custody = documents.get(row["custody"])
        remaining = Decimal(row["remaining"])
        bucket = _custody_petty_bucket(row["days"])
        buckets = _bucket_zero()
        buckets[bucket] = remaining
        rows.append(
            {
                "side": "custody",
                "document": row["custody"],
                "employee_id": row["employee"],
                "employee_code": custody.employee.code if custody is not None else "",
                "employee_name": row["employee_name"],
                "purpose": custody.purpose if custody is not None else "",
                "treasury": (
                    custody.treasury_account.name if custody is not None and custody.treasury_account_id else ""
                ),
                "document_date": row["issue_date"],
                "days": row["days"],
                "amount": _money(row["amount"]),
                "settled": _money(Decimal(row["amount"]) - remaining),
                "bucket": bucket,
                "bucket_label": _bucket_label(bucket),
                **{key: _money(value) for key, value in buckets.items()},
                "total": _money(remaining),
            }
        )
    return rows, data


def _petty_cash_aging_rows(company, as_of_date, branch):
    """صفوف صناديق النثريات: رصيد كل صندوق كما في التاريخ، وعمره.

    الرصيد يُبنى من مستندات الصندوق نفسها (تمويل أولي + تعبئة − مصروفات
    + فروق جرد وتسليم) بتاريخ حركتها لا بعدها — نفس تعريف
    `PettyCashFund.balance_as_of` تمامًا، والاختبار يثبت التطابق.

    المستند المعكوس يبقى داخلًا حتى تاريخ عكسه: تسوية أو مصروف ديسمبر
    عُكس في يناير لا يغيّر رصيد ٣١ ديسمبر، وإلا اختلف التقرير عن دفتر
    1020 في ذلك التاريخ.

    العمر من **آخر تمويل أو إعادة تعبئة**: النقد القائم في الصندوق دخل
    فيه بتاريخه، وصندوق لم يُعَد تعبئته منذ سنة مبلغه قائم منذ سنة ولو
    صُرف منه أمس. الأقدم أولًا لا يُستهلك هنا لأن النقد لا يُعرف بالعين.
    """
    from django.db.models import Prefetch

    from core.clock import local_date
    from petty_cash.models import (
        PettyCashCount,
        PettyCashCustodianHandover,
        PettyCashExpense,
        PettyCashFund,
        PettyCashSettlement,
    )
    from petty_cash.services import _fund_branch_id, expense_active_as_of, settlement_active_as_of

    funds = (
        PettyCashFund.objects.filter(company=company)
        # صندوق أُلغي بعد تاريخ التقرير كان قائمًا فيه: الحالة «الآن» لا تحكم
        # ماضي التقرير. بلا تاريخ إلغاء (سجل قبل إضافة العمود) يُعامل كملغًى
        # من أوله — لا تاريخ يُخترع له.
        .exclude(
            Q(status=PettyCashFund.Status.CANCELLED) & (Q(cancelled_at__isnull=True) | Q(cancelled_at__lte=as_of_date))
        )
        .select_related("custodian", "funding_transaction", "branch")
        .prefetch_related(
            Prefetch(
                "settlements",
                queryset=PettyCashSettlement.objects.filter(
                    status__in=(PettyCashSettlement.Status.POSTED, PettyCashSettlement.Status.REVERSED),
                    settlement_date__lte=as_of_date,
                ).select_related("reversal_transaction"),
                to_attr="settlements_as_of",
            ),
            Prefetch(
                "expenses",
                queryset=PettyCashExpense.objects.filter(
                    status__in=(PettyCashExpense.Status.POSTED, PettyCashExpense.Status.REVERSED),
                    expense_date__lte=as_of_date,
                ).select_related("journal"),
                to_attr="expenses_as_of",
            ),
            Prefetch(
                "counts",
                queryset=PettyCashCount.objects.filter(count_date__lte=as_of_date),
                to_attr="counts_as_of",
            ),
            Prefetch(
                "handovers",
                queryset=PettyCashCustodianHandover.objects.filter(handover_date__lte=as_of_date),
                to_attr="handovers_as_of",
            ),
        )
        .order_by("code", "pk")
    )
    funds = list(funds)
    # قلبات قيود المصروفات المعكوسة مرة واحدة: العكس في يناير لا يُسقط
    # مصروف ديسمبر من رصيد ٣١ ديسمبر، والفعّالية تُقرأ من تاريخ العكس.
    expense_flips = journal_reversal_flips(
        [
            expense.journal_id
            for fund in funds
            for expense in fund.expenses_as_of
            if expense.status == PettyCashExpense.Status.REVERSED and expense.journal_id
        ]
    )
    rows = []
    for fund in funds:
        if branch is not None and _fund_branch_id(fund) != branch:
            continue
        funding_date = (
            fund.funding_transaction.transaction_date
            if fund.funding_transaction_id is not None
            else local_date(fund.created_at)
        )
        balance = fund.initial_funding_amount if funding_date <= as_of_date else ZERO
        settlements = [row for row in fund.settlements_as_of if settlement_active_as_of(row, as_of_date)]
        expenses = [row for row in fund.expenses_as_of if expense_active_as_of(row, as_of_date, expense_flips)]
        balance += sum((row.replenishment_amount for row in settlements), ZERO)
        balance -= sum((row.amount for row in expenses), ZERO)
        balance += sum((row.difference for row in fund.counts_as_of), ZERO)
        balance += sum((row.difference for row in fund.handovers_as_of), ZERO)
        balance = Decimal(balance)
        # صندوق بلا رصيد ليس رصيدًا قائمًا: لا يُعرض صف بعمر لصفر.
        if balance <= 0:
            continue
        last_funding = funding_date
        for settlement in settlements:
            if settlement.settlement_date > last_funding:
                last_funding = settlement.settlement_date
        days = (as_of_date - last_funding).days
        bucket = _custody_petty_bucket(days)
        buckets = _bucket_zero()
        buckets[bucket] = balance
        approved = Decimal(fund.approved_amount or 0)
        rows.append(
            {
                "side": "petty_cash",
                "document": fund.pk,
                "code": fund.code,
                "name": fund.name,
                "custodian_id": fund.custodian_id,
                "custodian_name": fund.custodian.full_name_ar,
                "approved_amount": _money(approved),
                "balance": _money(balance),
                "consumed": _money(approved - balance),
                "document_date": str(last_funding),
                "days": days,
                "bucket": bucket,
                "bucket_label": _bucket_label(bucket),
                **{key: _money(value) for key, value in buckets.items()},
                "total": _money(balance),
            }
        )
    return rows


def custody_petty_cash_aging(company, as_of_date, branch=None) -> dict:
    """أعمار العهد والنثريات: 1160 و1020 بسطر تسوية لكل حساب.

    العهدة نقد خرج من الخزينة أمانةً في يد الموظف، وصندوق النثريات نقد
    صغير في يد أمينه؛ كلاهما حساب رقابي له دفتر فرعي بالمستندات. التقرير
    يعرض لكل جانب صفوفه بشرائح العمر، ثم سطر «غير مُوزَّع» يربط الدفتري
    الفرعي برصيد الحساب في الدفتر، فمجموع الجانب = رصيد الحساب بالقرش.
    الفرق يُعرض ولا يُسوّى (نفس قرار الأعمار الموحدة): رصيد افتتاحي بلا
    مستند أو قيد مباشر على الحساب — والسبب مكتوب في `basis`.

    العمر من **تاريخ الحركة** لا من تاريخ استحقاق: العهدة من تاريخ صرفها،
    ورصيد الصندوق من تاريخ آخر تمويل أو إعادة تعبئة. الشريحة نفس حدود
    أعمار الذمم (حتى تاريخه / 1-30 / 31-60 / 61-90 / أكثر من 90).

    خارج نطاق هذا التقرير (حساباتهما مستقلة): عهد السائقين 1170 وسلف
    الموظفين 1150 — لكل منهما مستنداته في موديول آخر.
    """
    if isinstance(as_of_date, str):
        as_of_date = datetime.date.fromisoformat(as_of_date)
    if branch is not None and not isinstance(branch, int):
        branch = branch.pk

    balances = _balance_map(company, date_to=as_of_date, branch=branch)
    codes = _tree_codes(company, ("1160", "1020"))
    custody_rows, custody_data = _custody_aging_rows(company, as_of_date, branch)
    petty_rows = _petty_cash_aging_rows(company, as_of_date, branch)

    def _side(key, title, account_code, account_name, rows, basis, reason):
        ledger = _sum_codes(balances, sorted(codes.get(account_code, ())))
        buckets = _bucket_zero()
        counts = {bucket: 0 for bucket, _label in CUSTODY_PETTY_BUCKETS}
        for row in rows:
            buckets[row["bucket"]] += Decimal(row["total"])
            counts[row["bucket"]] += 1
        subledger = sum((Decimal(row["total"]) for row in rows), ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
        unallocated = (ledger - subledger).quantize(CENT, rounding=ROUND_HALF_UP)
        settlement = {
            "account_code": account_code,
            "account_name": account_name,
            "direction": "مدين",
            "direction_key": "debit",
            "rows_total": _money(subledger),
            "subledger_total": _money(subledger),
            "ledger_balance": _money(ledger),
            "unallocated": _money(unallocated),
            "basis": basis,
            "note": reason if unallocated == ZERO else f"غير مُوزَّع {_money(unallocated)} — {reason}",
            "reconciled": unallocated == ZERO,
        }
        return {
            "key": key,
            "title": title,
            "account_code": account_code,
            "account_name": account_name,
            "rows": rows,
            "buckets": [
                {"key": bucket, "label": label, "total": _money(buckets[bucket]), "count": counts[bucket]}
                for bucket, label in CUSTODY_PETTY_BUCKETS
            ],
            "total": _money(subledger),
            "count": len(rows),
            "settlement": settlement,
        }

    custody_side = _side(
        "custody",
        "العهد (عهد الموظفين)",
        "1160",
        "عهد الموظفين",
        custody_rows,
        "المتبقي غير المسوَّى من كل عهدة قائمة حتى تاريخ التقرير",
        "رصيد 1160 يزيد/ينقص عن العهد بقيد مباشر على الحساب أو رصيد افتتاحي بلا مستند",
    )
    petty_side = _side(
        "petty_cash",
        "النثريات (صناديق النثريات)",
        "1020",
        "صندوق النثريات",
        petty_rows,
        "رصيد كل صندوق من مستنداته (تمويل + تعبئة − مصروفات ± فروق جرد وتسليم) حتى تاريخ التقرير",
        "رصيد 1020 يزيد/ينقص عن الصناديق بقيد مباشر أو رصيد افتتاحي بلا مستند",
    )

    all_rows = custody_rows + petty_rows
    buckets = _bucket_zero()
    counts = {bucket: 0 for bucket, _label in CUSTODY_PETTY_BUCKETS}
    for row in all_rows:
        buckets[row["bucket"]] += Decimal(row["total"])
        counts[row["bucket"]] += 1
    grand_total = sum((Decimal(row["total"]) for row in all_rows), ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "bucket_keys": [bucket for bucket, _label in CUSTODY_PETTY_BUCKETS],
        "buckets": [
            {"key": bucket, "label": label, "total": _money(buckets[bucket]), "count": counts[bucket]}
            for bucket, label in CUSTODY_PETTY_BUCKETS
        ],
        "rows": all_rows,
        "sides": [custody_side, petty_side],
        "settlement": [custody_side["settlement"], petty_side["settlement"]],
        "totals": {
            "custody": custody_side["total"],
            "petty_cash": petty_side["total"],
            "all": _money(grand_total),
        },
        "count": len(all_rows),
        "unallocated_total": _money(
            Decimal(custody_side["settlement"]["unallocated"]) + Decimal(petty_side["settlement"]["unallocated"])
        ),
        "custody_open_count": custody_data.get("open_count"),
    }


def _medical_cheques_as_of(company, invoices, as_of_date, branch=None):
    """سداد شيكات المرضى/التأمين المرتبطة بفواتير الزيارة — {(نوع، فاتورة): مبلغ}.

    الشيك الوارد الطبي يُسجَّل على فاتورة الزيارة: المؤجل منه يرحّل قيد
    استلام (مدين أوراق قبض / دائن 1100 أو 1120) فيُخفض الذمة فورًا،
    والفوري يخفضها عند التحصيل (مدين البنك / دائن الذمة). التقرير كان
    يقرأ التحصيلات النقدية وحدها، فتبقى الذمة في الأعمار بعد سدادها
    بالشيك — وهو جذر بند ١٤.
    """
    from accounting.services import entry_active_as_of
    from cheques.models import Cheque

    invoice_ids = [inv.pk for inv in invoices]
    if not invoice_ids:
        return {}
    rows = list(
        Cheque.objects.filter(
            company=company,
            kind=Cheque.Kind.RECEIVED,
            medical_invoice_id__in=invoice_ids,
            party_type__in=(Cheque.PartyType.PATIENT, Cheque.PartyType.INSURANCE),
            **({"branch": branch} if branch is not None else {}),
        )
        # شيك أُلغي بعد تاريخ التقرير كان سدادًا قائمًا فيه: تاريخ الإلغاء
        # يحكم، لا الحالة الحالية. بلا تاريخ (سجل قديم) يُعامل كملغًى من أوله.
        .exclude(Q(status=Cheque.Status.CANCELLED) & (Q(cancelled_at__isnull=True) | Q(cancelled_at__lte=as_of_date)))
        .select_related("post_dated_receipt_entry", "journal_entry")
    )
    if not rows:
        return {}
    entry_ids = [
        entry_id for row in rows for entry_id in (row.post_dated_receipt_entry_id, row.journal_entry_id) if entry_id
    ]
    flips = journal_reversal_flips(entry_ids)
    out = {}
    for cheque in rows:
        settled_on = None
        entry = None
        if cheque.post_dated_receipt_entry_id:
            entry = cheque.post_dated_receipt_entry
            settled_on = cheque.issue_date
        elif cheque.journal_entry_id and cheque.cleared_date:
            entry = cheque.journal_entry
            settled_on = cheque.cleared_date
        if settled_on is None or settled_on > as_of_date:
            continue
        if not entry_active_as_of(
            entry.pk if entry is not None else None,
            flips,
            as_of_date,
            entry_status=entry.status if entry is not None else None,
        ):
            continue
        key = ("INSURANCE" if cheque.party_type == Cheque.PartyType.INSURANCE else "PATIENT", cheque.medical_invoice_id)
        out[key] = out.get(key, Decimal("0")) + (cheque.amount or Decimal("0"))
    return out


def _medical_advance_allocations_as_of(invoices, as_of_date):
    """تخصيصات سلف المرضى على فواتير الزيارة حتى تاريخ التقرير — {فاتورة: مبلغ}.

    تخصيص السلفة قيده مدين 2145 / دائن 1100 (سداد ذمة الفاتورة من سلفة
    مقبوضة سابقًا)، فهو كالتحصيل النقدي والشيك. وتاريخه `allocation_date`
    لا تاريخ الفاتورة: تخصيص مارس لا يُخصم من أعمار فبراير. والقيد المعكوس
    أو المخصَّص ثم المعكوس (`reversed`) لا يُحسب.
    """
    from accounting.services import entry_active_as_of
    from medical.models import PatientAdvanceAllocation

    invoice_ids = [inv.pk for inv in invoices]
    if not invoice_ids:
        return {}
    rows = list(
        PatientAdvanceAllocation.objects.filter(
            invoice_id__in=invoice_ids,
            reversed=False,
            allocation_date__lte=as_of_date,
        ).select_related("journal_entry")
    )
    if not rows:
        return {}
    flips = journal_reversal_flips([row.journal_entry_id for row in rows])
    out = {}
    for row in rows:
        if not entry_active_as_of(
            row.journal_entry_id,
            flips,
            as_of_date,
            entry_status=row.journal_entry.status if row.journal_entry_id else None,
        ):
            continue
        out[row.invoice_id] = out.get(row.invoice_id, Decimal("0")) + (row.amount or Decimal("0"))
    return out


def medical_receivables_aging(company, as_of_date, branch=None) -> dict:
    """أعمار ذمم المرضى وشركات التأمين — فاتورة الزيارة المرحّلة.

    كانت ذمم القطاع الطبي غير ظاهرة في أي تقرير متابعة: الفاتورة ترحّل
    حصة المريض على 1100 وحصة التأمين على 1120، وتقرير أعمار العملاء
    يقرأ فواتير البيع وحدها. النتيجة: عيادة عليها أرصدة عند المرضى
    وشركات التأمين ولا تقرير يُظهرها.

    المستحق لكل فاتورة (بنفس شكل أعمار الذمم، والمجاميع تطابق الدفاتر):
      المريض  = حصة المريض − تحصيلات المريض المرحّلة
      التأمين = حصة التأمين − تحصيلات التأمين المرحّلة
    التحصيل من التأمين يُقاس على المبلغ المعتمَد من المطالبة، وأي فرق
    شطب يُقيَّد على حساب مستقل فلا يبقى في 1120.
    """
    from medical.models import VisitInvoice, VisitPayment

    # فاتورة عُكست لاحقًا كانت فعّالة قبل عكسها: فلترة POSTED وحدها
    # تمحوها من أعمار شهرها فيفصل التقرير عن 1100/1120 وقتها.
    from accounting.services import entry_active_as_of as _active_as_of

    _candidates = list(
        VisitInvoice.objects.filter(
            company=company,
            status__in=(VisitInvoice.Status.POSTED, VisitInvoice.Status.REVERSED),
            invoice_date__lte=as_of_date,
            **({"branch": branch} if branch is not None else {}),
        )
        .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
        .select_related("visit__patient", "insurance_claim", "journal_entry")
        .order_by("invoice_date", "id")
    )
    _flips = journal_reversal_flips([inv.journal_entry_id for inv in _candidates])
    invoices = [
        inv
        for inv in _candidates
        if _active_as_of(
            inv.journal_entry_id,
            _flips,
            as_of_date,
            entry_status=inv.journal_entry.status if inv.journal_entry_id else None,
        )
    ]
    # لا خروج مبكر عند غياب الفواتير: الذمم الافتتاحية (بند ٢٤) قد تكون
    # وحدها كل الرصيد في سنوات الافتتاح — كان التقرير يعود صفرًا فيسقط
    # 1120 من أعمار التأمين رغم ظهوره في الدفتر.

    # بند ١٤: شيكات المرضى والتأمين المرتبطة بالفاتورة سدادٌ لا يظهر في
    # VisitPayment (قيدها 1120/1100 لا حركة خزينة)، فكانت الأعمار تتجاهلها
    # وتنفصل عن الدفتر بمئات الآلاف. تُحمَّل مرة واحدة وتُخصم من مستحق
    # الفاتورة بنفس منطق `medical._cheque_settled` لكن «حتى تاريخ».
    cheque_settled = _medical_cheques_as_of(company, invoices, as_of_date, branch)
    # بند ١٥: تخصيص سلفة المريض على الفاتورة سدادٌ كذلك (مدين 2145 / دائن
    # 1100). كان `patient_outstanding` يخصمه والأعمار لا تخصمه، فمقدمة
    # 16,000 استُهلكت على فاتورة 16,000 ثم حصة 10,000 على أخرى أظهرت
    # الأعمار 26,000 بدل 10,000 — أي ذمة مسدَّدة تُطالب مرتين.
    advance_allocated = _medical_advance_allocations_as_of(invoices, as_of_date)
    paid = {"PATIENT": {}, "INSURANCE": {}}
    # بند ١٨٠: تحصيل فبراير لا يُخصم من أعمار يناير — بلا فلتر التاريخ كان
    # تقرير أي تاريخ سابق للتحصيل يقرأه مسدَّدًا (حصة يناير 10,000 حُصّلت
    # في فبراير ⇒ أعمار يناير صفر بدل 10,000).
    _pay_candidates = list(
        VisitPayment.objects.filter(
            invoice__in=invoices,
            status__in=(VisitPayment.Status.POSTED, VisitPayment.Status.REVERSED),
            payment_date__lte=as_of_date,
        ).select_related("treasury_transaction__journal_entry")
    )
    _pay_flips = journal_reversal_flips(
        [pay.treasury_transaction.journal_entry_id if pay.treasury_transaction_id else None for pay in _pay_candidates]
    )
    for pay in _pay_candidates:
        entry = pay.treasury_transaction.journal_entry if pay.treasury_transaction_id else None
        if not _active_as_of(
            entry.pk if entry else None,
            _pay_flips,
            as_of_date,
            entry_status=entry.status if entry else None,
        ):
            continue
        bucket = paid.setdefault(pay.kind, {})
        # بند ٤٧: التحصيل قد يكون بعملة الفاتورة وسُجّل في الخزينة بالأساسي
        # (base_amount). التقرير بالأساسي ليطابق الدفتر، فما لم يُسجَّل
        # أساسي (تحصيلات العملة الأساسية كلها) يبقى المبلغ كما هو.
        bucket[pay.invoice_id] = bucket.get(pay.invoice_id, Decimal("0")) + (
            pay.base_amount if pay.base_amount is not None else (pay.amount or Decimal("0"))
        )

    buckets = {key: Decimal("0") for key in ("current", "1_30", "31_60", "61_90", "over_90")}
    patient_buckets = {key: Decimal("0") for key in buckets}
    insurance_buckets = {key: Decimal("0") for key in buckets}
    overdue = Decimal("0")
    pending_claims = Decimal("0")
    patients = {}
    insurers = {}

    def _bucket(age_days):
        if age_days <= 0:
            return "current"
        if age_days <= 30:
            return "1_30"
        if age_days <= 60:
            return "31_60"
        if age_days <= 90:
            return "61_90"
        return "over_90"

    for invoice in invoices:
        age = (as_of_date - invoice.invoice_date).days
        bucket = _bucket(age)
        # بند ٤٧: الحصتان على الفاتورة بعملة الوثيقة، والذمة في الدفتر
        # بالأساسي بسعر صرف الفاتورة — فالأعمار تُقرأ بالأساسي مثل القيد،
        # وإلا خلطت عملتين في عمود واحد. فاتورة العملة الأساسية سعرها 1
        # فأرقامها لا تتغير.
        patient_due = (
            invoice.base_patient_share
            - paid["PATIENT"].get(invoice.pk, Decimal("0"))
            - cheque_settled.get(("PATIENT", invoice.pk), Decimal("0"))
            - advance_allocated.get(invoice.pk, Decimal("0"))
        )
        insurance_due = (
            invoice.base_insurance_share
            - paid["INSURANCE"].get(invoice.pk, Decimal("0"))
            - cheque_settled.get(("INSURANCE", invoice.pk), Decimal("0"))
        )
        # فائض سداد (12,000 على حصة 10,000) رصيد لصالح المريض/التأمين:
        # كان يختفي بشرط due>0 فيزيد صافي التقرير عن الدفتر بالفائض.
        if patient_due < 0:
            row = patients.setdefault(
                invoice.visit.patient_id,
                {
                    "partner_id": invoice.visit.patient_id,
                    "partner_name": invoice.visit.patient.name if invoice.visit.patient else "",
                    "current": Decimal("0"),
                    "1_30": Decimal("0"),
                    "31_60": Decimal("0"),
                    "61_90": Decimal("0"),
                    "over_90": Decimal("0"),
                    "total": Decimal("0"),
                    "overdue": Decimal("0"),
                    "advances": Decimal("0"),
                },
            )
            row["advances"] += -patient_due
        if patient_due > 0:
            patients.setdefault(
                invoice.visit.patient_id,
                {
                    "partner_id": invoice.visit.patient_id,
                    "partner_name": invoice.visit.patient.name if invoice.visit.patient else "",
                    "current": Decimal("0"),
                    "1_30": Decimal("0"),
                    "31_60": Decimal("0"),
                    "61_90": Decimal("0"),
                    "over_90": Decimal("0"),
                    "total": Decimal("0"),
                    "overdue": Decimal("0"),
                    "advances": Decimal("0"),
                },
            )
            patients[invoice.visit.patient_id][bucket] += patient_due
            patients[invoice.visit.patient_id]["total"] += patient_due
            patient_buckets[bucket] += patient_due
            buckets[bucket] += patient_due
            if age > 0:
                patients[invoice.visit.patient_id]["overdue"] += patient_due
                overdue += patient_due
        if insurance_due < 0:
            claim0 = getattr(invoice, "insurance_claim", None)
            name0 = (claim0.insurance_company if claim0 and claim0.insurance_company else "") or (
                invoice.visit.patient.insurance_company
                if invoice.visit.patient and invoice.visit.patient.insurance_company
                else "تأمين"
            )
            row = insurers.setdefault(
                name0,
                {
                    "partner_id": name0,
                    "partner_name": name0,
                    "current": Decimal("0"),
                    "1_30": Decimal("0"),
                    "31_60": Decimal("0"),
                    "61_90": Decimal("0"),
                    "over_90": Decimal("0"),
                    "total": Decimal("0"),
                    "overdue": Decimal("0"),
                    "advances": Decimal("0"),
                },
            )
            row["advances"] += -insurance_due
        if insurance_due > 0:
            claim = getattr(invoice, "insurance_claim", None)
            # ذمة شركة التأمين تنشأ بتقديم المطالبة لا بترحيل فاتورة الزيارة
            # (M-086): قبل التقديم لا حق على الشركة بعد، فتُعرض حصة التأمين
            # «مطالبات لم تُقدَّم» خارج أعمار شركات التأمين وخارج المتأخر —
            # وإلا ظهرت ذمة على شركة لم يصبها الطلب بعد وتضخّم «متأخر».
            submitted = getattr(claim, "submitted_date", None) if claim is not None else None
            pending = submitted is None or submitted > as_of_date
            if pending:
                # مطالبة لم تُقدَّم بعد: المبلغ **لا يزال على 1120** بقيد
                # الفاتورة، فاستبعاده من الأعمار كان يفصل التقرير عن الدفتر
                # (1120 له رصيد بلا سطر يفسّره). يبقى داخل الأعمار ويُعرض
                # منفصلًا في «مطالبات لم تُقدَّم»، ولا يدخل «المتأخر» لأن
                # الشركة لم تصبح مدينة به بعد.
                pending_claims += insurance_due
            age = (as_of_date - submitted).days if not pending else (as_of_date - invoice.invoice_date).days
            bucket = _bucket(age)
            name = (claim.insurance_company if claim and claim.insurance_company else "") or (
                invoice.visit.patient.insurance_company
                if invoice.visit.patient and invoice.visit.patient.insurance_company
                else "تأمين"
            )
            insurers.setdefault(
                name,
                {
                    "partner_id": name,
                    "partner_name": name,
                    "current": Decimal("0"),
                    "1_30": Decimal("0"),
                    "31_60": Decimal("0"),
                    "61_90": Decimal("0"),
                    "over_90": Decimal("0"),
                    "total": Decimal("0"),
                    "overdue": Decimal("0"),
                    "advances": Decimal("0"),
                },
            )
            insurers[name][bucket] += insurance_due
            insurers[name]["total"] += insurance_due
            insurance_buckets[bucket] += insurance_due
            buckets[bucket] += insurance_due
            if age > 0 and not pending:
                insurers[name]["overdue"] += insurance_due
                overdue += insurance_due

    # بند ٢٤: ذمم التأمين الافتتاحية (`InsuranceOpeningReceivable`) — قيد
    # مدين 1120/دائن 3100 لكل مريض وشركة، ولم تكن تدخل تقرير الأعمار
    # إطلاقًا لأن التقرير يقرأ فواتير الزيارة وحدها. تظهر بعمرها من
    # تاريخ رصيدها، وبالمحصَّل **حتى تاريخ التقرير** لا المحصَّل الحالي.
    from medical.models import InsuranceOpeningReceivable

    opening_rows = list(
        InsuranceOpeningReceivable.objects.filter(
            company=company,
            status__in=(
                InsuranceOpeningReceivable.Status.POSTED,
                InsuranceOpeningReceivable.Status.PARTIALLY_COLLECTED,
            ),
            as_of_date__lte=as_of_date,
            **({"branch": branch} if branch is not None else {}),
        ).order_by("as_of_date", "id")
    )
    if opening_rows:
        from treasury.models import TreasuryTransaction

        row_ids = [str(row.pk) for row in opening_rows]
        collected_by_row = {}
        seen_rows = set()
        for tx in TreasuryTransaction.objects.filter(
            company=company,
            journal_entry__source_type="medical_insurance_opening_collection",
            journal_entry__source_id__in=row_ids,
            journal_entry__status__in=EFFECTIVE_STATUSES,
        ).values("journal_entry__source_id", "amount", "transaction_date"):
            key = str(tx["journal_entry__source_id"])
            seen_rows.add(key)
            if tx["transaction_date"] <= as_of_date:
                collected_by_row[key] = collected_by_row.get(key, Decimal("0")) + (tx["amount"] or Decimal("0"))
        for row in opening_rows:
            key = str(row.pk)
            # تحصيلات قديمة بلا رابط بتاريخها: تُخصم كاملة (لا تاريخ يُستند
            # إليه) بدل تجاهلها فتظهر الذمة أكبر من الواقع.
            collected = collected_by_row.get(key, Decimal("0")) if key in seen_rows else row.collected_amount
            remaining = (row.amount or Decimal("0")) - (collected or Decimal("0"))
            if remaining <= 0:
                continue
            age = (as_of_date - row.as_of_date).days
            bucket = _bucket(age)
            name = row.insurance_company or "تأمين"
            insurers.setdefault(
                name,
                {
                    "partner_id": name,
                    "partner_name": name,
                    "current": Decimal("0"),
                    "1_30": Decimal("0"),
                    "31_60": Decimal("0"),
                    "61_90": Decimal("0"),
                    "over_90": Decimal("0"),
                    "total": Decimal("0"),
                    "overdue": Decimal("0"),
                    "advances": Decimal("0"),
                },
            )
            insurers[name][bucket] += remaining
            insurers[name]["total"] += remaining
            insurance_buckets[bucket] += remaining
            buckets[bucket] += remaining
            if age > 0:
                insurers[name]["overdue"] += remaining
                overdue += remaining

    def _rows(mapping):
        return [
            {
                **{key: _money(value) for key, value in row.items() if isinstance(value, Decimal)},
                "net_total": _money(row["total"] - row.get("advances", Decimal("0"))),
                "partner_id": row["partner_id"],
                "partner_name": row["partner_name"],
            }
            for row in sorted(mapping.values(), key=lambda r: -r["total"])
        ]

    total = sum(buckets.values(), Decimal("0"))
    patient_advances = sum((r.get("advances", Decimal("0")) for r in patients.values()), Decimal("0"))
    insurance_advances = sum((r.get("advances", Decimal("0")) for r in insurers.values()), Decimal("0"))
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "buckets": {k: _money(v) for k, v in buckets.items()},
        "total": _money(total),
        "patient_total": _money(sum(patient_buckets.values(), Decimal("0"))),
        "insurance_total": _money(sum(insurance_buckets.values(), Decimal("0"))),
        "advances": _money(patient_advances + insurance_advances),
        "patient_advances": _money(patient_advances),
        "insurance_advances": _money(insurance_advances),
        "net_total": _money(total - patient_advances - insurance_advances),
        "overdue": _money(overdue),
        # حصة التأمين على فواتير لم تُقدَّم مطالبتها بعد — ليست ذمة على الشركة.
        "pending_claims": _money(pending_claims),
        "patients": _rows(patients),
        "insurers": _rows(insurers),
    }


def ap_aging(company, as_of_date, branch=None, include_zero=False) -> dict:
    """أعمار الذمم الدائنة — مرآة أعمار الذمم المدينة لجانب الموردين.

    مدفوعات المورّد تُخصَّص على أقدم الفواتير أولًا (FIFO) بعد استهلاك
    الرصيد الافتتاحي أولًا (أقدم دين)؛ والرصيد الافتتاحي المتبقي يُصنَّف
    بعمره من تاريخ سريانه (L-034) — نفس قاعدة أعمار العملاء — ولا يظهر
    قبل تاريخ سريانه. المتأخر = أرصدة فواتير تجاوزت تاريخ استحقاقها.

    include_zero: صفوف الموردين الذين لهم حركة حتى التاريخ ورصيدهم صفر
    (مورد سُدّدت فاتورته بالكامل بمقدمة مثلًا). مطفّي افتراضيًا لأن
    التقرير يعرض الأرصدة القائمة وحدها؛ وصفوفه تُعلَّم `zero_balance`
    حتى لا تُقرأ «بيانات ناقصة» بدل «رصيد صفر».
    """
    _reset_control_codes()
    from purchasing.services import _invoice_active_as_of_q as _purchase_invoice_active_as_of_q

    invoices = list(
        PurchaseInvoice.objects.filter(
            company=company,
            invoice_date__lte=as_of_date,
            **({"branch": branch} if branch is not None else {}),
        )
        .filter(_purchase_invoice_active_as_of_q(PurchaseInvoice, as_of_date))
        .select_related("supplier")
        .distinct()
        .order_by("invoice_date", "id")
    )
    # الأرصدة بالقيمة الدفترية (لا بالنقد) — مرآة ar_aging: مساعد
    # القيمة الدفترية يطابق 2000.
    from purchasing.services import _invoice_carrying_remaining, _purchase_carrying_prefetch

    partner_ids = {inv.supplier_id for inv in invoices}
    # PP-01: مستحق تكاليف إضافية قد لا يكون مورّد أي فاتورة (ناقل).

    from purchasing.services import landed_docs_as_of

    # بند ١٨٢: مستند تكاليف عُكس لاحقًا كان يسقط من كل التواريخ، فيغيب
    # مورّده من التقرير التاريخي. القاعدة التاريخية في landed_docs_as_of.
    partner_ids |= {doc.supplier_id for doc in landed_docs_as_of(company, branch=branch, as_of_date=as_of_date)}
    # ذمة شحنة الاستيراد المستلمة: قيد الاستلام يفتح 2000 دائنًا، والشحنة
    # ليست فاتورة شراء فلا مورّدها يدخل القائمة أصلًا — أكبر التزام في شركة
    # استيراد كان غائبًا عن الأعمار تمامًا (سيناريو الست سنوات: 107,527.20).
    from foreigntrade.services import shipment_supplier_liabilities

    shipment_rows = shipment_supplier_liabilities(company, branch=branch, as_of_date=as_of_date)
    partner_ids |= {row["supplier_id"] for row in shipment_rows}
    if branch is None:
        partner_ids |= set(
            Supplier.objects.filter(company=company).exclude(opening_balance=0).values_list("pk", flat=True)
        )
        partner_ids |= _partners_with_future_opening_adjustment(company, "supplier", as_of_date)
    # مورّد مرتجع غير مربوط بلا فاتورة/افتتاحي: مرتجعه يخصم من ذمته
    # ولو لم يكن مورّد أي فاتورة في القائمة.
    partner_ids |= set(
        PurchaseReturn.objects.filter(
            company=company,
            status__in=(PurchaseReturn.Status.POSTED, PurchaseReturn.Status.REVERSED),
            return_date__lte=as_of_date,
            purchase_invoice__isnull=True,
            **({"branch": branch} if branch is not None else {}),
        ).values_list("supplier_id", flat=True)
    )
    balances = {}
    landed_rows = []
    opening_remaining = {}
    opening_dates = {}
    # بيانات محمّلة مرة واحدة لكل المورّدين بدل استعلامات لكل مورّد (N+1)
    # — نفس الحساب بالحرف، انظر _purchase_carrying_prefetch.
    carrying_prefetch = _purchase_carrying_prefetch(company, as_of_date=as_of_date, branch=branch)
    # تاريخ سريان الرصيد الافتتاحي وقيمة ما قبل التقرير — استعلامان
    # لكل المورّدين بدل استعلامين لكل مورّد (مرآة ar_aging).
    suppliers = list(Supplier.objects.filter(company=company, pk__in=partner_ids))
    # قاموس بالكائنات المحمّلة: بحث لكل صف كان N+1 ينمو مع الموردين.
    suppliers_by_id = {sup.pk: sup for sup in suppliers}
    opening_effective, opening_future_delta = (
        _opening_data_prefetch(
            company,
            "supplier",
            partner_ids,
            as_of_date,
            opening_dates={s.pk: s.opening_date for s in suppliers if s.opening_date is not None},
        )
        if branch is None
        else ({}, {})
    )
    for sup in suppliers:
        # تعديل افتتاحي مؤرخ بعد التقرير لا يغيّر أعمار تاريخ سابق له.
        # الدالتان المجمّعتان تعطيان فرق (مدين − دائن)؛ رصيد المورّد
        # افتتاحي دائن، فالإشارة معكوسة عن جانب العملاء.
        historical_opening = (
            (sup.opening_balance or Decimal("0")) + opening_future_delta.get(sup.pk, Decimal("0"))
            if branch is None
            else None
        )
        carrying = _invoice_carrying_remaining(
            company,
            sup,
            as_of_date=as_of_date,
            branch=branch,
            opening_balance=historical_opening,
            prefetched=carrying_prefetch,
        )
        opening_consumed = carrying.pop("_opening_consumed", Decimal("0"))
        landed_rows.extend(carrying.pop("_landed_remaining", []))
        if branch is None:
            effective_date = opening_effective.get(sup.pk)
            if effective_date is None:
                created = getattr(sup, "created_at", None)
                # التاريخ المحلي لا UTC: بين منتصف الليل المحلي وتوقيت UTC
                # يعطي .date() يوم الأمس فيُسقط الافتتاحي من «جارٍ» إلى «1–30».
                effective_date = (
                    timezone.localtime(created).date()
                    if created is not None and timezone.is_aware(created)
                    else (created.date() if created is not None else None)
                )
            opening_dates[sup.pk] = effective_date
            opening_remaining[sup.pk] = (
                Decimal("0")
                if (effective_date is not None and as_of_date < effective_date)
                else historical_opening - opening_consumed
            )
        else:
            opening_remaining[sup.pk] = Decimal("0")
        for inv_id, row in carrying.items():
            # مفاتيح مساعدة تبدأ بشرطة سفلية (_opening_consumed،
            # _refund_leftover) ليست فواتير ولا تُفكَّك.
            if isinstance(inv_id, str):
                continue
            _owed, remaining_carrying, _orig = row
            balances[inv_id] = remaining_carrying
    for inv in invoices:
        balances.setdefault(inv.id, Decimal("0"))

    def _allocate(supplier_id, amount, preferred_invoice_id=None):
        remaining = Decimal(amount)
        if preferred_invoice_id and preferred_invoice_id in balances:
            take = min(balances[preferred_invoice_id], remaining)
            balances[preferred_invoice_id] -= take
            remaining -= take
        if remaining > 0:
            for inv in invoices:
                if inv.supplier_id != supplier_id:
                    continue
                if balances[inv.id] <= 0:
                    continue
                take = min(balances[inv.id], remaining)
                balances[inv.id] -= take
                remaining -= take
                if remaining <= 0:
                    break
        return remaining

    # مرتجعات بلا فاتورة مربوطة تُوزَّع على الافتتاحي (أقدم دين) ثم
    # FIFO على فواتير المورّد؛ المربوطة بفاتورة خصمها المساعد أصلًا.
    # مرآة جانب العملاء: مرتجع عُكس لاحقًا فعّال قبل عكسه، وبمبلغ
    # مدين 2000 في قيده (صافي خصم المنبع/القيمة الدفترية) لا بإجماليه
    # — إجمالي 20,000 عليه خصم منبع 200 كان ينقص الأعمار 20,000
    # والدفتر 19,800، ومرتجع على افتتاحي 50,000 بلا فواتير كان يضيع
    # فتبقى الشريحة كاملة.
    from accounting.services import entry_active_as_of as _ap_active_as_of

    _ret_candidates = list(
        PurchaseReturn.objects.filter(
            company=company,
            status__in=(PurchaseReturn.Status.POSTED, PurchaseReturn.Status.REVERSED),
            return_date__lte=as_of_date,
            purchase_invoice__isnull=True,
            **({"branch": branch} if branch is not None else {}),
        )
        .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
        .select_related("journal_entry")
        .order_by("return_date", "id")
    )
    _ret_flips = journal_reversal_flips([ret.journal_entry_id for ret in _ret_candidates])
    return_leftover = {}
    for ret in _ret_candidates:
        if not _ap_active_as_of(
            ret.journal_entry_id,
            _ret_flips,
            as_of_date,
            entry_status=ret.journal_entry.status if ret.journal_entry_id else None,
        ):
            continue
        amount = ret.total or Decimal("0")
        if ret.journal_entry_id:
            ap_debit = JournalLine.objects.filter(
                entry_id=ret.journal_entry_id, account__code=_control_code(company, "2000")
            ).aggregate(total=Sum("debit"))["total"]
            if ap_debit is not None:
                amount = ap_debit
        remaining = Decimal(amount)
        if branch is None and opening_remaining.get(ret.supplier_id, Decimal("0")) > 0:
            take = min(opening_remaining[ret.supplier_id], remaining)
            opening_remaining[ret.supplier_id] -= take
            remaining -= take
        if remaining > 0:
            remaining = _allocate(ret.supplier_id, remaining)
        if remaining > 0:
            # فائض مرتجع بلا دين يقابله: رصيد لصالح الشركة عند المورّد.
            return_leftover[ret.supplier_id] = return_leftover.get(ret.supplier_id, Decimal("0")) + remaining
    # تخصيص كامل زائد عن مستحق فاتورة (رصيد سالب) يستهلك الافتتاحي
    # أولًا ثم يظهر مقدمًا — بلا هذا تبقى شريحة افتتاحي وهمية رغم
    # سدادها ضمن تخصيص أكبر من فاتورته.
    allocation_excess = {}
    # استرداد نقدي مرحّل على مرتجع الفاتورة يعكس الرصيد المدين الذي فتحه
    # المرتجع، فلا يكون «فائض سداد» وهميًا (بند متوسط — موديول المشتريات).
    from purchasing.services import _supplier_refunds_by_invoice

    refunds_by_invoice = _supplier_refunds_by_invoice(company, as_of_date=as_of_date, branch=branch)
    for inv in invoices:
        if balances.get(inv.id, Decimal("0")) < 0:
            excess = -balances[inv.id]
            refunded = refunds_by_invoice.get(inv.id, Decimal("0"))
            if refunded > 0:
                excess = max(excess - min(refunded, excess), Decimal("0"))
            balances[inv.id] = Decimal("0")
            if branch is None and opening_remaining.get(inv.supplier_id, Decimal("0")) > 0:
                take = min(opening_remaining[inv.supplier_id], excess)
                opening_remaining[inv.supplier_id] -= take
                excess -= take
            if excess > 0:
                allocation_excess[inv.supplier_id] = allocation_excess.get(inv.supplier_id, Decimal("0")) + excess

    # المدفوعات استهلكها مساعد القيمة الدفترية أصلًا (مخصصة على
    # فواتيرها + تجمع FIFO بعد الرصيد الافتتاحي) — لا تُخصم هنا
    # مرة ثانية، وبمبالغها النقدية خاصةً لا بقيمتها الدفترية.

    buckets = {
        "current": Decimal("0"),
        "1_30": Decimal("0"),
        "31_60": Decimal("0"),
        "61_90": Decimal("0"),
        "over_90": Decimal("0"),
    }

    def _opening_bucket(age_days):
        """شريحة عمر الرصيد الافتتاحي — نفس حدود شرائح الفواتير (L-034)."""
        if age_days <= 0:
            return "current"
        if age_days <= 30:
            return "1_30"
        if age_days <= 60:
            return "31_60"
        if age_days <= 90:
            return "61_90"
        return "over_90"

    per_supplier = {}
    for inv in invoices:
        bal = balances[inv.id]
        if bal <= 0:
            continue
        age = (as_of_date - (inv.due_date or inv.invoice_date)).days
        if age <= 0:
            bucket = "current"
        elif age <= 30:
            bucket = "1_30"
        elif age <= 60:
            bucket = "31_60"
        elif age <= 90:
            bucket = "61_90"
        else:
            bucket = "over_90"
        buckets[bucket] += bal
        entry = per_supplier.setdefault(
            inv.supplier_id,
            {
                "supplier_id": inv.supplier_id,
                "supplier_name": inv.supplier.name,
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            },
        )
        entry[bucket] += bal
        entry["total"] += bal

    # PP-01: متبقي التكاليف الإضافية في شريحة عمر تاريخ مستندها.
    for row in landed_rows:
        bal = row["remaining"]
        if bal <= 0:
            continue
        age = (as_of_date - row["document_date"]).days
        if age <= 0:
            bucket = "current"
        elif age <= 30:
            bucket = "1_30"
        elif age <= 60:
            bucket = "31_60"
        elif age <= 90:
            bucket = "61_90"
        else:
            bucket = "over_90"
        buckets[bucket] += bal
        supplier = suppliers_by_id.get(row["supplier_id"])
        entry = per_supplier.setdefault(
            row["supplier_id"],
            {
                "supplier_id": row["supplier_id"],
                "supplier_name": supplier.name if supplier else "",
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            },
        )
        entry[bucket] += bal
        entry["total"] += bal

    # ذمة شحنات الاستيراد في شريحة عمر تاريخ الاستلام — نفس قاعدة
    # التكاليف الإضافية (PP-01): مستند بدينه وتاريخه.
    for row in shipment_rows:
        bal = row["remaining"]
        if bal <= 0:
            continue
        age = (as_of_date - row["document_date"]).days
        if age <= 0:
            bucket = "current"
        elif age <= 30:
            bucket = "1_30"
        elif age <= 60:
            bucket = "31_60"
        elif age <= 90:
            bucket = "61_90"
        else:
            bucket = "over_90"
        buckets[bucket] += bal
        entry = per_supplier.setdefault(
            row["supplier_id"],
            {
                "supplier_id": row["supplier_id"],
                "supplier_name": row["supplier_name"],
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            },
        )
        entry[bucket] += bal
        entry["total"] += bal

    # الرصيد الافتتاحي المتبقي للموردين — بعمره من تاريخ سريانه (L-034)،
    # نفس قاعدة جانب العملاء: رصيد ساري هذا الشهر «1–30» لا «90+».
    for sup_id, opening in opening_remaining.items():
        if opening <= 0:
            continue
        effective = opening_dates.get(sup_id)
        opening_bucket = _opening_bucket((as_of_date - effective).days if effective is not None else 9999)
        buckets[opening_bucket] += opening
        supplier = suppliers_by_id.get(sup_id)
        entry = per_supplier.setdefault(
            sup_id,
            {
                "supplier_id": sup_id,
                "supplier_name": supplier.name if supplier else "",
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            },
        )
        entry[opening_bucket] += opening
        entry["total"] += opening

    total = sum(buckets.values(), Decimal("0"))
    # مرآة جانب العملاء: فائض سداد بعد مرتجع مقدم للمورّد.
    from purchasing.services import _purchase_payment_map_prefetch, purchase_invoice_payment_map

    excess_map = (
        purchase_invoice_payment_map(
            company,
            invoices,
            as_of_date=as_of_date,
            branch=branch,
            prefetched=_purchase_payment_map_prefetch(
                company, {inv.supplier_id for inv in invoices}, as_of_date=as_of_date, branch=branch
            ),
        )
        if invoices
        else {}
    )
    per_supplier_advances = {}
    for inv in invoices:
        excess = excess_map.get(inv.id, {}).get("excess_amount", Decimal("0"))
        if excess > 0:
            per_supplier_advances[inv.supplier_id] = per_supplier_advances.get(inv.supplier_id, Decimal("0")) + excess
    for sup_id, amount in return_leftover.items():
        per_supplier_advances[sup_id] = per_supplier_advances.get(sup_id, Decimal("0")) + amount
    for sup_id, amount in allocation_excess.items():
        # excess_map قد يحمل نفس الفائض من خريطة السداد؛ لا يُجمع مرتين
        # إن كان مسجلًا أصلًا لهذا المورّد بمبلغ يغطيه.
        already = per_supplier_advances.get(sup_id, Decimal("0")) - return_leftover.get(sup_id, Decimal("0"))
        if amount > already:
            per_supplier_advances[sup_id] = per_supplier_advances.get(sup_id, Decimal("0")) + (amount - already)
    # مرآة العملاء: افتتاحي مدين (سالب) مقدم للمورّد، متبقيه
    # بعد استهلاكه على فواتيره يظهر في advances.
    for sup_id, opening in opening_remaining.items():
        if opening < 0:
            per_supplier_advances[sup_id] = per_supplier_advances.get(sup_id, Decimal("0")) - opening
    advances_total = sum(per_supplier_advances.values(), Decimal("0"))
    # مقدمات موردين قد لا يكونون في القائمة المحمّلة (مورّد بلا فاتورة):
    # استعلام واحد للمفقودين بدل استعلام لكل مورّد.
    missing_ids = [sup_id for sup_id in per_supplier_advances if sup_id not in suppliers_by_id]
    if missing_ids:
        suppliers_by_id.update({sup.pk: sup for sup in Supplier.objects.filter(company=company, pk__in=missing_ids)})
    for sup_id in per_supplier_advances:
        if sup_id not in per_supplier:
            supplier = suppliers_by_id.get(sup_id)
            per_supplier[sup_id] = {
                "supplier_id": sup_id,
                "supplier_name": supplier.name if supplier else "",
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
            }
    # صفوف الأرصدة الصفرية (اختياري): مورد له حركة حتى التاريخ — فاتورة أو
    # تكاليف أو شحنة أو افتتاحي أو مرتجع — ورصيده صفر بعد السداد. غيابه
    # الافتراضي قد يُقرأ «المورد اختفى»، والصف هنا يقول صفرًا صريحًا.
    if include_zero:
        zero_ids = [pid for pid in partner_ids if pid not in per_supplier and pid not in per_supplier_advances]
        if zero_ids:
            suppliers_by_id.update({sup.pk: sup for sup in Supplier.objects.filter(company=company, pk__in=zero_ids)})
        for sup_id in zero_ids:
            supplier = suppliers_by_id.get(sup_id)
            per_supplier[sup_id] = {
                "supplier_id": sup_id,
                "supplier_name": supplier.name if supplier else "",
                "current": Decimal("0"),
                "1_30": Decimal("0"),
                "31_60": Decimal("0"),
                "61_90": Decimal("0"),
                "over_90": Decimal("0"),
                "total": Decimal("0"),
                "zero_balance": True,
            }

    overdue_total = Decimal("0")
    per_supplier_overdue = {}
    for inv in invoices:
        bal = balances[inv.id]
        due = inv.due_date or inv.invoice_date
        if bal > 0 and due < as_of_date:
            overdue_total += bal
            per_supplier_overdue[inv.supplier_id] = per_supplier_overdue.get(inv.supplier_id, Decimal("0")) + bal
    for sup_id, opening in opening_remaining.items():
        if opening > 0:
            overdue_total += opening
            per_supplier_overdue[sup_id] = per_supplier_overdue.get(sup_id, Decimal("0")) + opening
    for row in landed_rows:
        if row["remaining"] > 0 and row["document_date"] < as_of_date:
            overdue_total += row["remaining"]
            per_supplier_overdue[row["supplier_id"]] = (
                per_supplier_overdue.get(row["supplier_id"], Decimal("0")) + row["remaining"]
            )
    # شحنات الاستيراد المستحقة: صفوفها تدخل الشرائح وإجمالي رصيد المورد،
    # فإغفالها هنا كان يعطي «متأخرات = ٠» لمورّد ذمته كلها شحنة قديمة،
    # بينما شريحة ٩٠+ تحمل مبلغها — تناقض داخل التقرير نفسه.
    for row in shipment_rows:
        if row["remaining"] > 0 and row["document_date"] < as_of_date:
            overdue_total += row["remaining"]
            per_supplier_overdue[row["supplier_id"]] = (
                per_supplier_overdue.get(row["supplier_id"], Decimal("0")) + row["remaining"]
            )
    suppliers = [
        {
            **s,
            "current": _money(s["current"]),
            "1_30": _money(s["1_30"]),
            "31_60": _money(s["31_60"]),
            "61_90": _money(s["61_90"]),
            "over_90": _money(s["over_90"]),
            "total": _money(s["total"]),
            "advances": _money(per_supplier_advances.get(s["supplier_id"], Decimal("0"))),
            "net_total": _money(s["total"] - per_supplier_advances.get(s["supplier_id"], Decimal("0"))),
            "overdue": _money(per_supplier_overdue.get(s["supplier_id"], Decimal("0"))),
            # صف ظهر لأن المستخدم طلب الأرصدة الصفرية — لا لأنه ناقص بيانات.
            "zero_balance": bool(s.get("zero_balance", False)),
        }
        for s in sorted(
            per_supplier.values(),
            key=lambda x: -(x["total"] - per_supplier_advances.get(x["supplier_id"], Decimal("0"))),
        )
    ]
    ledger_advances = _ledger_balance_as_of(company, "1190", as_of_date, branch=branch)
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "buckets": {k: _money(v) for k, v in buckets.items()},
        "total": _money(total),
        "advances": _money(advances_total),
        "ledger_advance_balance_1190": _money(ledger_advances),
        "net_total": _money(total - advances_total),
        "overdue": _money(overdue_total),
        "suppliers": suppliers,
        "branchless_opening_excluded": (
            _branchless_opening_disclosure(company, "supplier", as_of_date) if branch is not None else None
        ),
    }


def period_depreciation(company, date_from, date_to, branch=None) -> dict:
    """إهلاك الفترة ومطابقة 1400/1410 مع سجل الأصول.

    صف لكل أصل: تكلفته في السجل، مجمعه الافتتاحي، إهلاك الفترة، مجمعه
    الختامي، وصافي قيمته الدفترية — ثم مطابقة سجل الأصول مع الحسابين:
    1400 (تكلفة) و1410 (مجمع). الفرق يُعرض ولا يُسوّى (قرار معتمد):
    قد يكون أصلاً في الدفتر بلا سجل (أو العكس)، أو إهلاكًا مرحّلًا يدويًا.

    الاستبعادات: الأصل/المكوّن المستبعد **حتى تاريخ التقرير** يخرج من
    المجمع لأن قيد الاستبعاد أقفل مجمعه في الدفتر — وإلا ظهر فرق وهمي
    في 1410. وإهلاك الفترة يشمل ما استُبعد داخل الفترة قبل استبعاده.
    """
    from assets.models import Asset, AssetDepreciation, AssetDisposal

    def _dec(value):
        return Decimal(str(value)).quantize(CENT)

    scope = {"company": company}
    if branch is not None:
        scope["branch"] = branch
    assets = list(
        Asset.objects.filter(**scope).select_related("category").prefetch_related("components").order_by("code", "pk")
    )
    empty = {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": [],
        "totals": {
            "cost": "0.00",
            "opening_accumulated": "0.00",
            "period_charge": "0.00",
            "closing_accumulated": "0.00",
            "net_book_value": "0.00",
        },
        "reconciliation": [],
    }
    if not assets:
        return empty

    asset_ids = [asset.pk for asset in assets]

    # استعلام واحد لكل مجموعة: التجميع في القاعدة لا لكل أصل على حدة (N+1).
    def _sum_by_unit(**filters):
        rows = (
            AssetDepreciation.objects.filter(asset_id__in=asset_ids, **filters)
            .values("asset_id", "component_id")
            .annotate(total=Sum("amount"))
        )
        return {(row["asset_id"], row["component_id"]): row["total"] or Decimal("0") for row in rows}

    period_by_unit = _sum_by_unit(
        period_date__gte=date_from,
        period_date__lte=date_to,
        journal_entry__status__in=EFFECTIVE_STATUSES,
    )
    accumulated_by_unit = _sum_by_unit(
        period_date__lte=date_to,
        journal_entry__status__in=EFFECTIVE_STATUSES,
    )
    # وحدات استُبعدت حتى التاريخ: مجمعها أُقفل في الدفتر بقيد الاستبعاد.
    disposed_units = {
        (row["asset_id"], row["component_id"])
        for row in AssetDisposal.objects.filter(
            asset_id__in=asset_ids,
            disposal_date__lte=date_to,
            reversal_journal__isnull=True,
        ).values("asset_id", "component_id")
    }
    disposed_assets = {
        asset.pk
        for asset in assets
        if asset.status == Asset.Status.DISPOSED and asset.disposed_at is not None and asset.disposed_at <= date_to
    }

    rows = []
    for asset in assets:
        if asset.pk in disposed_assets:
            # أصل مستبعد قبل تاريخ التقرير: خارج السجل وخارج الدفتر معًا.
            continue
        period_charge = sum(
            (amount for (asset_id, _unit), amount in period_by_unit.items() if asset_id == asset.pk),
            Decimal("0"),
        )
        closing_accumulated = sum(
            (
                amount
                for (asset_id, unit), amount in accumulated_by_unit.items()
                if asset_id == asset.pk and (asset_id, unit) not in disposed_units
            ),
            Decimal("0"),
        )
        cost = _dec(asset.original_cost or Decimal("0"))
        opening_accumulated = _dec(closing_accumulated - period_charge)
        rows.append(
            {
                "asset_id": asset.pk,
                "code": asset.code,
                "name": asset.name_ar,
                "category": asset.category.name_ar if asset.category_id else "",
                "acquisition_date": str(asset.acquisition_date),
                "depreciation_start_date": str(asset.depreciation_start_date),
                "cost": str(cost),
                "opening_accumulated": str(opening_accumulated),
                "period_charge": str(_dec(period_charge)),
                "closing_accumulated": str(_dec(closing_accumulated)),
                "net_book_value": str(_dec(cost - closing_accumulated)),
            }
        )

    totals = {
        key: str(_dec(sum((Decimal(row[key]) for row in rows), Decimal("0"))))
        for key in ("cost", "opening_accumulated", "period_charge", "closing_accumulated", "net_book_value")
    }
    ledger = {}
    for row in trial_balance(company, date_to=date_to, branch=branch)["rows"]:
        if row["code"] in ("1400", "1410"):
            ledger[row["code"]] = _dec(row["closing_balance"])
    cost_ledger = ledger.get("1400", Decimal("0"))
    accum_ledger = -ledger.get("1410", Decimal("0"))
    reconciliation = [
        {
            "account_code": "1400",
            "label": "تكلفة الأصول الثابتة",
            "register_total": totals["cost"],
            "ledger_balance": str(cost_ledger),
            "difference": str(_dec(cost_ledger - Decimal(totals["cost"]))),
            "basis": "مجموع تكلفة الأصول في السجل (الأصل + مكوناته النشطة)",
            "note": "الفرق يعني أصلاً في الدفتر بلا سجل (أو سجلًا بلا قيد اقتناء)",
        },
        {
            "account_code": "1410",
            "label": "مجمع إهلاك الأصول",
            "register_total": totals["closing_accumulated"],
            "ledger_balance": str(accum_ledger),
            "difference": str(_dec(accum_ledger - Decimal(totals["closing_accumulated"]))),
            "basis": "مجموع أقساط الإهلاك المرحّلة حتى تاريخ التقرير (بلا وحدات مستبعدة)",
            "note": "الفرق يعني إهلاكًا مرحّلًا يدويًا أو قيدًا مباشرًا على 1410",
        },
    ]
    for item in reconciliation:
        item["reconciled"] = Decimal(item["difference"]) == Decimal("0")

    return {
        **empty,
        "rows": rows,
        "totals": totals,
        "reconciliation": reconciliation,
        "reconciled": all(item["reconciled"] for item in reconciliation),
        "difference_total": str(_dec(sum((Decimal(item["difference"]) for item in reconciliation), Decimal("0")))),
    }


# البُعد النشاطي في القيد نفسه: كل موديول يرحّل بـsource_type خاص به.
# الترتيب مهم: الأطول أولًا حتى لا يسرق «service_» سطور «service_material_issue»
# ولا يسرق «material_issue» سطور مكوّنات المقاولات.
ACTIVITY_SOURCE_PREFIXES = (
    ("restaurant_", "restaurant"),
    ("cartrade_", "cartrade"),
    # التجارة الخارجية كانت بلا سلة أصلًا فتقع «غير مُوزَّعة»، وبادئة
    # shipment العامة تخص النقل فلا تلتقط foreigntrade_shipment.
    ("foreigntrade_", "foreigntrade"),
    ("trade_supplier_settlement", "foreigntrade"),
    ("visit_invoice", "medical"),
    ("prescription_", "medical"),
    ("insurance_claim", "medical"),
    ("medical_", "medical"),
    ("medicine_writeoff", "medical"),
    ("appointment", "medical"),
    ("lab_order", "medical"),
    ("claims_provision", "medical"),
    ("billing_collection", "medical"),
    ("progress_billing", "contracting"),
    ("contracting_", "contracting"),
    ("contract_", "contracting"),
    ("subcontractor_", "contracting"),
    ("material_issue", "contracting"),
    ("material_loss", "contracting"),
    ("project_", "contracting"),
    ("service_", "services"),
    ("waybill", "logistics"),
    ("trip", "logistics"),
    ("shipment", "logistics"),
    ("carrier_", "logistics"),
    ("driver_", "logistics"),
    ("owner_", "logistics"),
    ("delivery_note", "logistics"),
    ("sales_invoice", "retail"),
    ("sales_return", "retail"),
    ("customer_advance", "retail"),
    ("customer_receipt", "retail"),
    ("stock_cost_variance", "retail"),
)
ACTIVITY_LABELS = {
    "retail": "التجزئة والمبيعات",
    "restaurant": "المطاعم",
    "medical": "الطبي",
    "contracting": "المقاولات",
    "services": "الخدمات",
    "logistics": "النقل",
    "cartrade": "تجارة العربيات",
    "foreigntrade": "التجارة الخارجية",
}

# فواتير البيع والمرتجعات مصدرها واحد (`sales_invoice`/`sales_return`) لكل
# الأنشطة، فلا يكفي نوع المصدر لمعرفة النشاط: يُقرأ المستند الذي أنشأ
# الفاتورة (أمر خدمة، دورة اشتراك، بوليصة نقل، بيع شحنة، بيع عربية).
INVOICE_SOURCE_TYPES = ("sales_invoice", "sales_return")


def _invoice_source_activity(company, source_ids):
    """مفتاح مصدر فاتورة/مرتجع → نشاط المستند الذي أنشأه.

    المصدر `sales_invoice` واحد لكل الأنشطة، فرقم الفاتورة أو معرّفها
    يُترجم إلى النشاط عبر رابطها في موديولها: أمر خدمة أو دورة اشتراك
    (خدمات)، بوليصة أو تسوية مالك (نقل)، بيع شحنة (خارجي)، حجز أو تقسيط
    أو استبدال أو بند بيع عربية (عربيات). بلا رابط = تجزئة (الافتراض).
    """
    from cartrade.models import Vehicle, VehicleInstallmentPlan, VehicleReservation, VehicleTradeIn
    from foreigntrade.models import ShipmentSale
    from logistics.models import OwnerClaimSettlement, Waybill
    from services.models import ServiceBillingCycle, ServiceOrder

    keys = {str(key) for key in source_ids if key}
    if not keys:
        return {}
    numeric = {int(key) for key in keys if key.isdigit()}
    numbers = {key for key in keys if not key.isdigit()}
    lookup = Q()
    if numeric:
        lookup |= Q(pk__in=numeric)
    if numbers:
        lookup |= Q(number__in=numbers)
    invoices = list(SalesInvoice.objects.filter(company=company).filter(lookup).values_list("id", "number"))
    if not invoices:
        return {}
    invoice_ids = [pk for pk, _ in invoices]
    activity_by_invoice = {}

    def mark(queryset, field, activity):
        for invoice_id in queryset.values_list(field, flat=True):
            if invoice_id is not None:
                activity_by_invoice.setdefault(invoice_id, activity)

    mark(ServiceOrder.objects.filter(sales_invoice_id__in=invoice_ids), "sales_invoice_id", "services")
    mark(ServiceBillingCycle.objects.filter(sales_invoice_id__in=invoice_ids), "sales_invoice_id", "services")
    mark(ShipmentSale.objects.filter(invoice_id__in=invoice_ids), "invoice_id", "foreigntrade")
    mark(Waybill.objects.filter(sales_invoice_id__in=invoice_ids), "sales_invoice_id", "logistics")
    mark(
        OwnerClaimSettlement.objects.filter(sales_invoice_id__in=invoice_ids),
        "sales_invoice_id",
        "logistics",
    )
    mark(VehicleReservation.objects.filter(sale_invoice_id__in=invoice_ids), "sale_invoice_id", "cartrade")
    mark(VehicleInstallmentPlan.objects.filter(invoice_id__in=invoice_ids), "invoice_id", "cartrade")
    mark(VehicleTradeIn.objects.filter(sale_invoice_id__in=invoice_ids), "sale_invoice_id", "cartrade")
    mark(
        Vehicle.objects.filter(sale_invoice_line__invoice_id__in=invoice_ids),
        "sale_invoice_line__invoice_id",
        "cartrade",
    )

    resolved = {}
    for invoice_id, number in invoices:
        activity = activity_by_invoice.get(invoice_id)
        if activity is None:
            continue
        resolved[str(invoice_id)] = activity
        resolved[str(number)] = activity

    # المرتجعات: مفتاحها رقم المرتجع لا الفاتورة، فنُنسبها بنشاط فاتورتها.
    for number, invoice_id in SalesReturn.objects.filter(company=company, number__in=numbers).values_list(
        "number", "sales_invoice_id"
    ):
        activity = activity_by_invoice.get(invoice_id)
        if activity is not None:
            resolved[str(number)] = activity
    return resolved


def _activity_of_source(source_type):
    """النشاط المنسوب لنوع مصدر القيد — None يعني «غير مُوزَّع»."""
    value = (source_type or "").strip().lower()
    if not value:
        return None
    for prefix, activity in ACTIVITY_SOURCE_PREFIXES:
        if value.startswith(prefix):
            return activity
    return None


def activity_profitability(company, date_from, date_to, branch=None) -> dict:
    """ربحية النشاط الموحدة: إيراد وتكلفة مباشرة لكل نشاط + «غير مُوزَّع».

    البُعد النشاطي موجود في القيد نفسه: كل موديول يرحّل بـ`source_type`
    خاص به (`sales_invoice`، `restaurant_order`، `visit_invoice`،
    `progress_billing`، `waybill`، `cartrade_*` …). فالتقرير يجمّع سطور
    القيود الفعّالة للفترة على (نوع المصدر، نوع الحساب) مرة واحدة، ويوزّعها
    على الأنشطة — بلا قراءة مستندات كل موديول ولا حساب موازٍ للدفتر.

    ما لا ينتمي لنشاط (مصروفات إدارية، إيرادات أخرى، قيود يدوية) يظهر
    «غير مُوزَّع»، ومجموع الأنشطة + غير المُوزَّع = صافي قائمة الدخل
    **بالقرش** (قرار معتمد). التكلفة هنا = المصروفات المباشرة المرحّلة
    بمصدر النشاط؛ المصروفات العامة تبقى في غير المُوزَّع.
    """
    period_q = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        entry__entry_date__gte=date_from,
        entry__entry_date__lte=date_to,
    )
    if branch is not None:
        period_q = period_q.filter(entry__branch=branch)
    rows_q = (
        period_q.exclude(entry__source_type="closing")
        .exclude(entry__source_type__in=INVOICE_SOURCE_TYPES)
        .values("entry__source_type", "account__kind")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    invoice_rows_q = (
        period_q.filter(entry__source_type__in=INVOICE_SOURCE_TYPES)
        .values("entry__source_type", "entry__source_id", "account__kind")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )

    buckets = defaultdict(lambda: {"revenue": Decimal("0"), "cost": Decimal("0")})
    unallocated_sources = defaultdict(lambda: Decimal("0"))

    def add(row, activity):
        kind = row["account__kind"]
        debit = row["debit"] or Decimal("0")
        credit = row["credit"] or Decimal("0")
        if kind == "revenue":
            amount = credit - debit
            slot = "revenue"
        elif kind == "expense":
            amount = debit - credit
            slot = "cost"
        else:
            return
        if amount == Decimal("0"):
            return
        if activity is None:
            buckets[None][slot] += amount
            unallocated_sources[(row["entry__source_type"] or "بلا مصدر")] += amount
        else:
            buckets[activity][slot] += amount

    for row in rows_q:
        add(row, _activity_of_source(row["entry__source_type"]))

    invoice_rows = list(invoice_rows_q)
    invoice_activity = _invoice_source_activity(company, {row["entry__source_id"] for row in invoice_rows})
    for row in invoice_rows:
        activity = invoice_activity.get(str(row["entry__source_id"])) or "retail"
        add(row, activity)

    def _pct(value, base):
        if base <= Decimal("0"):
            return None
        return str(((value / base) * Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP))

    rows = []
    for activity, values in buckets.items():
        if activity is None:
            continue
        revenue = values["revenue"]
        cost = values["cost"]
        gross = revenue - cost
        rows.append(
            {
                "activity": activity,
                "label": ACTIVITY_LABELS.get(activity, activity),
                "revenue": _money(revenue),
                "direct_cost": _money(cost),
                "gross_profit": _money(gross),
                "margin_pct": _pct(gross, revenue),
            }
        )
    rows.sort(key=lambda item: -Decimal(item["gross_profit"]))

    unallocated = buckets[None]
    unallocated_net = unallocated["revenue"] - unallocated["cost"]
    activity_net = sum((Decimal(row["gross_profit"]) for row in rows), Decimal("0"))
    income = income_statement(company, date_from, date_to, branch=branch)
    income_net = Decimal(income["net_income"])
    difference = (income_net - (activity_net + unallocated_net)).quantize(CENT)
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": rows,
        "totals": {
            "revenue": _money(sum((Decimal(row["revenue"]) for row in rows), Decimal("0"))),
            "direct_cost": _money(sum((Decimal(row["direct_cost"]) for row in rows), Decimal("0"))),
            "gross_profit": _money(activity_net),
        },
        "unallocated": {
            "revenue": _money(unallocated["revenue"]),
            "direct_cost": _money(unallocated["cost"]),
            "net": _money(unallocated_net),
            "sources": [
                {"source_type": key, "amount": _money(value)}
                for key, value in sorted(unallocated_sources.items(), key=lambda item: -abs(item[1]))
            ],
        },
        "income_statement_net": _money(income_net),
        "reconciliation": {
            "activities_net": _money(activity_net),
            "unallocated_net": _money(unallocated_net),
            "income_statement_net": _money(income_net),
            "difference": _money(difference),
            "reconciled": difference == Decimal("0"),
            "note": (
                "مجموع الأنشطة + غير المُوزَّع = صافي قائمة الدخل. أي فرق يعني بندًا "
                "دخل القائمة بلا نوع مصدر معروف — يُراجع لا يُسوّى."
            ),
        },
    }


def as_of_snapshot(company, as_of_date, branch=None) -> dict:
    """لقطة بتاريخ معيّن: الميزانية والميزان والأعمار والمخزون والنقدية معًا.

    التقرير الواحد الذي يجيب «الشركة كانت شكلها إيه يوم كذا»: كل رقم
    يُقرأ من نفس قاعدة الفعّالية المستخدمة في تقريره المستقل (قيود فعّالة
    حتى التاريخ، مستندات مرحّلة، أرصدة افتتاحية بتاريخ سريانها)، فلا
    يخرج رقم في اللقطة يخالف تقريره. قراءة فقط بالكامل.

    لا حساب جديد هنا: كل بلوك هو نتيجة دالته الموجودة كما هي.
    """
    sheet = balance_sheet(company, as_of_date, branch=branch)
    tb = trial_balance(company, date_to=as_of_date, branch=branch)
    ar = ar_aging(company, as_of_date, branch=branch)
    ap = ap_aging(company, as_of_date, branch=branch)
    stock = stock_report(
        company,
        branch_id=branch.pk if branch is not None else None,
        as_of=as_of_date,
    )
    inventory_value = sum(
        (Decimal(row.get("value_amount") or "0") for row in stock.get("rows") or []),
        Decimal("0"),
    )
    debit_total = sum((Decimal(row["debit"] or "0") for row in tb["rows"]), Decimal("0"))
    credit_total = sum((Decimal(row["credit"] or "0") for row in tb["rows"]), Decimal("0"))
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "branch": branch.pk if branch is not None else None,
        "balance_sheet": {
            "assets": sheet["assets"],
            "liabilities": sheet["liabilities"],
            "equity": sheet["equity"],
            "net_income": sheet["net_income"],
            "total_equity": sheet["total_equity"],
            "difference": sheet["difference"],
            "balanced": Decimal(sheet["difference"]) == Decimal("0"),
        },
        "trial_balance": {
            "account_count": len(tb["rows"]),
            "debit_total": _money(debit_total),
            "credit_total": _money(credit_total),
            "balanced": debit_total == credit_total,
        },
        "receivables": {
            "total": ar["total"],
            "advances": ar["advances"],
            "net_total": ar["net_total"],
            "overdue": ar["overdue"],
            "buckets": ar["buckets"],
        },
        "payables": {
            "total": ap["total"],
            "advances": ap["advances"],
            "net_total": ap["net_total"],
            "overdue": ap["overdue"],
            "buckets": ap["buckets"],
        },
        "inventory": {
            "row_count": len(stock.get("rows") or []),
            "value": _money(inventory_value),
        },
        "cash": _money(_cash_balance(company, as_of_date, branch=branch)),
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


def _reversed_doc_ids(model, company, date_from, date_to, branch=None):
    """معرّفات مستندات وقع عكس قيدها داخل الفترة (قاعدة شهر العكس).

    المستند المعكوس يبقى في شهره الأصلي كما أُعلن، وأثر العكس يقع
    سالبًا في شهر قيد العكس — نفس قاعدة تقارير الضريبة
    (_reversed_within_period). فلترة POSTED وحدها كانت تمحو فاتورة
    يناير المعكوسة في فبراير من الشهرين معًا.
    """
    qs = model.objects.filter(
        company=company,
        status="REVERSED",
        journal_entry__reversals__entry_date__gte=date_from,
        journal_entry__reversals__entry_date__lte=date_to,
    )
    if branch is not None:
        qs = qs.filter(branch=branch)
    return set(qs.values_list("pk", flat=True))


def _document_discount_by_product(
    line_model,
    parent_field,
    discount_field,
    company,
    date_from,
    date_to,
    branch,
    posted_status,
    date_field,
    rate_field=None,
    doc_ids=None,
):
    """حصص خصم المستند لكل منتج من بنود مستندات الفترة.

    rate_field: سعر صرف المستند — تُضرب حصة كل منتج فيه فترجع الحصص
    بالأساسي مثل الإيراد المجمّع، لا بعملة المستند.

    نفس توزيع retail.services.compute_doc_totals: نسبة إجمالي كل بند من
    إجمالي المستند بأكبر البواقي، فمجموع الحصص = خصم المستند بالضبط بلا
    فقد قرش. تُقرأ المستندات التي عليها خصم فقط (لا حمل على الفواتير
    بلا خصم).
    """
    from collections import defaultdict

    from retail.services import _allocate_discount

    statuses = posted_status if isinstance(posted_status, (tuple, list)) else (posted_status,)
    filters = {
        f"{parent_field}__company": company,
        f"{parent_field}__status__in": statuses,
        f"{discount_field}__gt": 0,
    }
    if doc_ids is not None:
        # مستندات عُكست داخل الفترة ولو كان تاريخها الأصلي قبلها:
        # خصمها يُطرح في شهر العكس لا شهر المستند.
        filters[f"{parent_field}_id__in"] = doc_ids
    else:
        filters[f"{parent_field}__{date_field}__gte"] = date_from
        filters[f"{parent_field}__{date_field}__lte"] = date_to
    if branch is not None:
        filters[f"{parent_field}__branch"] = branch
    fields = [parent_field, discount_field, "product_id", "line_total"]
    if rate_field:
        fields.append(rate_field)
    rows = line_model.objects.filter(**filters).values(*fields).order_by(parent_field)
    per_document = defaultdict(list)
    for row in rows:
        per_document[row[parent_field]].append(row)
    shares = defaultdict(Decimal)
    for document_rows in per_document.values():
        totals = [Decimal(row["line_total"] or "0") for row in document_rows]
        subtotal = sum(totals, Decimal("0"))
        # التوزيع بعملة المستند (النسب لا تتغيّر) ثم التحويل للأساسي.
        rate = Decimal(str(document_rows[0].get(rate_field) or "1")) if rate_field else Decimal("1")
        discount = Decimal(document_rows[0][discount_field] or "0") * rate
        for row, share in zip(document_rows, _allocate_discount(totals, subtotal, discount)):
            shares[row["product_id"]] += share
    return shares


def sales_by_product(company, date_from, date_to, branch=None) -> dict:
    """المبيعات حسب المنتج من بنود الفواتير المرحّلة (مطروحًا منها المرتجعات).

    الفاتورة/المرتجع المعكوس لاحقًا يبقى في شهره الأصلي، ويُخصم أثر
    عكسه في شهر قيد العكس (قاعدة الضريبة) — لا يختفي من الشهرين.
    """
    from retail.models import SalesReturn as _SR

    reversed_invoice_ids = _reversed_doc_ids(SalesInvoice, company, date_from, date_to, branch)
    reversed_return_ids = _reversed_doc_ids(_SR, company, date_from, date_to, branch)
    lines = (
        SalesInvoiceLine.objects.filter(
            invoice__company=company,
            invoice__status__in=(SalesInvoice.Status.POSTED, SalesInvoice.Status.REVERSED),
            invoice__invoice_date__gte=date_from,
            invoice__invoice_date__lte=date_to,
            **({"invoice__branch": branch} if branch is not None else {}),
        )
        .values("product__id", "product__name", "product__sku")
        .annotate(
            quantity=Sum("quantity"),
            # الإيراد بالأساسي: سطر فاتورة بعملة أجنبية قيمته بعملة الفاتورة،
            # وجمعه كما هو مع سطر بالجنيه يخلط عملتين ويقارنه بتكلفة بالأساسي.
            revenue=Sum(
                F("line_total") * F("invoice__exchange_rate"),
                output_field=DecimalField(max_digits=24, decimal_places=6),
            ),
            cogs=Sum("cogs_amount"),
        )
        .order_by("-revenue")
    )
    lines = list(lines)
    if reversed_invoice_ids:
        for row in (
            SalesInvoiceLine.objects.filter(invoice_id__in=reversed_invoice_ids)
            .values("product__id", "product__name", "product__sku")
            .annotate(
                quantity=Sum("quantity"),
                revenue=Sum(
                    F("line_total") * F("invoice__exchange_rate"),
                    output_field=DecimalField(max_digits=24, decimal_places=6),
                ),
                cogs=Sum("cogs_amount"),
            )
        ):
            lines.append(
                {
                    **row,
                    "quantity": -(row["quantity"] or Decimal("0")),
                    "revenue": -(row["revenue"] or Decimal("0")),
                    "cogs": -(row["cogs"] or Decimal("0")),
                }
            )
    # المرتجعات المرحّلة في نفس الفترة تُطرح من مبيعات المنتج.
    from retail.models import SalesReturn, SalesReturnLine

    returns = (
        SalesReturnLine.objects.filter(
            sales_return__company=company,
            sales_return__status__in=(SalesReturn.Status.POSTED, SalesReturn.Status.REVERSED),
            sales_return__return_date__gte=date_from,
            sales_return__return_date__lte=date_to,
            **({"sales_return__branch": branch} if branch is not None else {}),
        )
        .values("product__id", "product__name", "product__sku")
        .annotate(
            quantity=Sum("quantity"),
            # المرتجع بعملة فاتورته: سعر صرف المرتجع قد يكون فارغًا (مرتجع
            # بالعملة الأساسية) فيُقرأ ١.
            revenue=Sum(
                F("line_total") * Coalesce(F("sales_return__exchange_rate"), Decimal("1")),
                output_field=DecimalField(max_digits=24, decimal_places=6),
            ),
            cogs=Sum("cogs_amount"),
        )
    )
    # اتحاد منتجات الفواتير ومنتجات المرتجعات في الفترة: منتج له مرتجع
    # بلا بيع جديد في الفترة يظهر بكمية وإيراد وتكلفة سالبة صافية،
    # ويدخل في الإجمالي وفي أعلى منتجات لوحة المعلومات.
    # خصم المستند يُوزَّع على بنوده (بأكبر البواقي، بلا فقد قرش) قبل
    # التجميع: الإيراد المحاسبي للفاتورة هو البنود ناقص خصم المستند،
    # فتقرير بلا التوزيع كان يقول 1,000 لفاتورة بنودها 1,000 وخصمها 100
    # والإيراد المرحّل 900 — وترتيب الأكثر مبيعًا في اللوحة يتغير به.
    discount_by_product = _document_discount_by_product(
        SalesInvoiceLine,
        "invoice",
        "invoice__discount_total",
        company,
        date_from,
        date_to,
        branch,
        (SalesInvoice.Status.POSTED, SalesInvoice.Status.REVERSED),
        "invoice_date",
        rate_field="invoice__exchange_rate",
    )
    if reversed_invoice_ids:
        for pid, share in _document_discount_by_product(
            SalesInvoiceLine,
            "invoice",
            "invoice__discount_total",
            company,
            date_from,
            date_to,
            branch,
            (SalesInvoice.Status.REVERSED,),
            "invoice_date",
            rate_field="invoice__exchange_rate",
            doc_ids=reversed_invoice_ids,
        ).items():
            discount_by_product[pid] -= share
    by_product = {}
    for row in lines:
        entry = by_product.setdefault(
            row["product__id"],
            {
                "product_id": row["product__id"],
                "product_name": row["product__name"],
                "sku": row["product__sku"],
                "quantity": Decimal("0"),
                "revenue": Decimal("0"),
                "cogs": Decimal("0"),
            },
        )
        entry["quantity"] += Decimal(row["quantity"] or "0")
        entry["revenue"] += Decimal(row["revenue"] or "0")
        entry["cogs"] += Decimal(row["cogs"] or "0")
    for entry in by_product.values():
        entry["revenue"] -= discount_by_product.get(entry["product_id"], Decimal("0"))
    # مرتجع عليه خصم مستند: إيراد المرتجع صافي بنوده ناقص خصمه، فالخصم
    # يُضاف مرة أخرى عند الطرح.
    return_discount_by_product = _document_discount_by_product(
        SalesReturnLine,
        "sales_return",
        "sales_return__discount_total",
        company,
        date_from,
        date_to,
        branch,
        (SalesReturn.Status.POSTED, SalesReturn.Status.REVERSED),
        "return_date",
        rate_field="sales_return__exchange_rate",
    )
    if reversed_return_ids:
        for pid, share in _document_discount_by_product(
            SalesReturnLine,
            "sales_return",
            "sales_return__discount_total",
            company,
            date_from,
            date_to,
            branch,
            (SalesReturn.Status.REVERSED,),
            "return_date",
            rate_field="sales_return__exchange_rate",
            doc_ids=reversed_return_ids,
        ).items():
            return_discount_by_product[pid] -= share
    returns = list(returns)
    if reversed_return_ids:
        for row in (
            SalesReturnLine.objects.filter(sales_return_id__in=reversed_return_ids)
            .values("product__id", "product__name", "product__sku")
            .annotate(
                quantity=Sum("quantity"),
                revenue=Sum(
                    F("line_total") * Coalesce(F("sales_return__exchange_rate"), Decimal("1")),
                    output_field=DecimalField(max_digits=24, decimal_places=6),
                ),
                cogs=Sum("cogs_amount"),
            )
        ):
            returns.append(
                {
                    **row,
                    "quantity": -(row["quantity"] or Decimal("0")),
                    "revenue": -(row["revenue"] or Decimal("0")),
                    "cogs": -(row["cogs"] or Decimal("0")),
                }
            )
    for row in returns:
        entry = by_product.setdefault(
            row["product__id"],
            {
                "product_id": row["product__id"],
                "product_name": row["product__name"],
                "sku": row["product__sku"],
                "quantity": Decimal("0"),
                "revenue": Decimal("0"),
                "cogs": Decimal("0"),
            },
        )
        entry["quantity"] -= Decimal(row["quantity"] or "0")
        entry["revenue"] -= Decimal(row["revenue"] or "0") - return_discount_by_product.get(
            row["product__id"], Decimal("0")
        )
        entry["cogs"] -= Decimal(row["cogs"] or "0")
    rows = [
        {
            "product_id": entry["product_id"],
            "product_name": entry["product_name"],
            "sku": entry["sku"],
            "quantity": str(entry["quantity"]),
            "revenue": _money(entry["revenue"]),
            "cogs": _money(entry["cogs"]),
            "gross_profit": _money(entry["revenue"] - entry["cogs"]),
        }
        for entry in by_product.values()
    ]
    rows.sort(key=lambda r: Decimal(r["revenue"]), reverse=True)
    total_revenue = sum((Decimal(r["revenue"]) for r in rows), Decimal("0"))
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": rows,
        "total_revenue": _money(total_revenue),
        "activity": "retail",
        "activity_note_ar": "مبيعات تجارية (retail) فقط — لا تُجمع مع ربحية الأنشطة الأخرى وإلا تضاعف الإيراد.",
    }


def sales_by_customer(company, date_from, date_to, branch=None) -> dict:
    """المبيعات حسب العميل — قبل الضريبة، مع الضريبة والتكلفة وربحية العميل.

    كان العمود «مبيعات» يقرأ إجمالي الفاتورة شاملًا الضريبة (M-085)، فمجموع
    مبيعات العملاء يزيد عن إيراد المبيعات في قائمة الدخل بمقدار ضريبة
    المخرجات، ولا ربحية عميل في أي تقرير. الآن:

    - sales / returns / net_sales: **قبل الضريبة** (subtotal) — تطابق 4000.
    - tax: ضريبة المخرجات على فواتير العميل ناقص ضريبة مرتجعاته.
    - sales_total_with_tax: الإجمالي شاملًا الضريبة (العمود القديم، محفوظ باسمه).
    - cogs: تكلفة البضاعة المباعة الفعلية (بنود الفاتورة) ناقص تكلفة المرتجعات.
    - gross_profit = net_sales − cogs، وgross_margin_pct نسبته.

    branch: عند تحديده تُصفّى الفواتير والمرتجعات معًا بفرعها، فلا تدخل
    أرقام فرع آخر في تقرير الفرع المختار؛ بلا فرع = كل الفروع.
    """
    from django.db.models import F

    from retail.models import SalesReturnLine

    scope = {"branch": branch} if branch is not None else {}
    # معكوس لاحقًا يبقى في شهره ويُخصم في شهر العكس (قاعدة الضريبة).
    from retail.models import SalesReturn as _SR2

    reversed_invoice_ids = _reversed_doc_ids(SalesInvoice, company, date_from, date_to, branch)
    reversed_return_ids = _reversed_doc_ids(_SR2, company, date_from, date_to, branch)
    invoices = (
        SalesInvoice.objects.filter(
            company=company,
            status__in=(SalesInvoice.Status.POSTED, SalesInvoice.Status.REVERSED),
            invoice_date__gte=date_from,
            invoice_date__lte=date_to,
            **scope,
        )
        .values("customer__id", "customer__name")
        .annotate(
            # قبل الضريبة = الإجمالي − الضريبة (يشمل أثر خصم الفاتورة) —
            # لا subtotal وحدها: فاتورة قديمة بلا subtotal تعطي صفرًا.
            net=Sum(F("total") - F("tax_total")),
            tax=Sum("tax_total"),
            gross=Sum("total"),
            count=Count("id"),
        )
        .order_by("-gross")
    )
    invoice_cogs = {
        row["invoice__customer_id"]: row["cogs"] or Decimal("0")
        for row in SalesInvoiceLine.objects.filter(
            invoice__company=company,
            invoice__status__in=(SalesInvoice.Status.POSTED, SalesInvoice.Status.REVERSED),
            invoice__invoice_date__gte=date_from,
            invoice__invoice_date__lte=date_to,
            **{f"invoice__{key}": value for key, value in scope.items()},
        )
        .values("invoice__customer_id")
        .annotate(cogs=Sum("cogs_amount"))
    }
    returns = (
        SalesReturn.objects.filter(
            company=company,
            status__in=(SalesReturn.Status.POSTED, SalesReturn.Status.REVERSED),
            return_date__gte=date_from,
            return_date__lte=date_to,
            **scope,
        )
        .values("customer__id", "customer__name")
        .annotate(
            net=Sum(F("total") - F("tax_total")),
            tax=Sum("tax_total"),
            gross=Sum("total"),
        )
    )
    return_cogs = {
        row["sales_return__customer_id"]: row["cogs"] or Decimal("0")
        for row in SalesReturnLine.objects.filter(
            sales_return__company=company,
            sales_return__status__in=(SalesReturn.Status.POSTED, SalesReturn.Status.REVERSED),
            sales_return__return_date__gte=date_from,
            sales_return__return_date__lte=date_to,
            **{f"sales_return__{key}": value for key, value in scope.items()},
        )
        .values("sales_return__customer_id")
        .annotate(cogs=Sum("cogs_amount"))
    }

    invoices = list(invoices)
    returns = list(returns)
    if reversed_invoice_ids:
        for row in (
            SalesInvoice.objects.filter(pk__in=reversed_invoice_ids)
            .values("customer__id", "customer__name")
            .annotate(net=Sum(F("total") - F("tax_total")), tax=Sum("tax_total"), gross=Sum("total"), count=Count("id"))
        ):
            invoices.append({k: (-v if isinstance(v, (int, Decimal)) else v) for k, v in row.items()})
        for row in (
            SalesInvoiceLine.objects.filter(invoice_id__in=reversed_invoice_ids)
            .values("invoice__customer_id")
            .annotate(cogs=Sum("cogs_amount"))
        ):
            cid = row["invoice__customer_id"]
            invoice_cogs[cid] = invoice_cogs.get(cid, Decimal("0")) - (row["cogs"] or Decimal("0"))
    if reversed_return_ids:
        for row in (
            SalesReturn.objects.filter(pk__in=reversed_return_ids)
            .values("customer__id", "customer__name")
            .annotate(net=Sum(F("total") - F("tax_total")), tax=Sum("tax_total"), gross=Sum("total"))
        ):
            returns.append({k: (-v if isinstance(v, (int, Decimal)) else v) for k, v in row.items()})
        for row in (
            SalesReturnLine.objects.filter(sales_return_id__in=reversed_return_ids)
            .values("sales_return__customer_id")
            .annotate(cogs=Sum("cogs_amount"))
        ):
            cid = row["sales_return__customer_id"]
            return_cogs[cid] = return_cogs.get(cid, Decimal("0")) - (row["cogs"] or Decimal("0"))

    def _entry(customer_id, name):
        return by_customer.setdefault(
            customer_id,
            {
                "customer_id": customer_id,
                "customer_name": name,
                "invoices_count": 0,
                "sales_total": Decimal("0"),
                "tax_total": Decimal("0"),
                "gross_total": Decimal("0"),
                "returns_total": Decimal("0"),
                "returns_tax_total": Decimal("0"),
                "returns_gross_total": Decimal("0"),
                "cogs_total": Decimal("0"),
                "returns_cogs_total": Decimal("0"),
            },
        )

    by_customer = {}
    # اتحاد عملاء الفواتير وعملاء المرتجعات في الفترة: عميل له مرتجع بلا
    # فاتورة جديدة في الفترة يظهر بمبيعات صفر وصافي سالب، ويدخل مرتجعه في
    # إجمالي التقرير.
    for row in invoices:
        entry = _entry(row["customer__id"], row["customer__name"])
        entry["invoices_count"] += row["count"]
        entry["sales_total"] += Decimal(row["net"] or "0")
        entry["tax_total"] += Decimal(row["tax"] or "0")
        entry["gross_total"] += Decimal(row["gross"] or "0")
        entry["cogs_total"] += invoice_cogs.get(row["customer__id"], Decimal("0"))
    for row in returns:
        entry = _entry(row["customer__id"], row["customer__name"])
        entry["returns_total"] += Decimal(row["net"] or "0")
        entry["returns_tax_total"] += Decimal(row["tax"] or "0")
        entry["returns_gross_total"] += Decimal(row["gross"] or "0")
        entry["returns_cogs_total"] += return_cogs.get(row["customer__id"], Decimal("0"))
    rows = []
    for entry in by_customer.values():
        net_sales = entry["sales_total"] - entry["returns_total"]
        cogs = entry["cogs_total"] - entry["returns_cogs_total"]
        gross_profit = net_sales - cogs
        rows.append(
            {
                "customer_id": entry["customer_id"],
                "customer_name": entry["customer_name"],
                "invoices_count": entry["invoices_count"],
                "sales": _money(entry["sales_total"]),
                "returns": _money(entry["returns_total"]),
                "net_sales": _money(net_sales),
                "tax": _money(entry["tax_total"] - entry["returns_tax_total"]),
                "sales_total_with_tax": _money(entry["gross_total"] - entry["returns_gross_total"]),
                "cogs": _money(cogs),
                "gross_profit": _money(gross_profit),
                # هامش على صافي سالب/صفر رقم بلا معنى (ربح −8,000 على صافي
                # −20,000 كان يعرض +40%): يُترك فارغًا صراحة.
                "gross_margin_pct": (
                    str((gross_profit / net_sales * Decimal("100")).quantize(Decimal("0.01")))
                    if net_sales > 0
                    else None
                ),
            }
        )
    rows.sort(key=lambda r: Decimal(r["net_sales"]), reverse=True)
    total_net = sum((Decimal(r["net_sales"]) for r in rows), Decimal("0"))
    total_cogs = sum((Decimal(r["cogs"]) for r in rows), Decimal("0"))
    return {
        "company": company.id,
        "branch_id": branch.id if branch is not None else None,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": rows,
        "total_net_sales": _money(total_net),
        "total_tax": _money(sum((Decimal(r["tax"]) for r in rows), Decimal("0"))),
        "total_with_tax": _money(sum((Decimal(r["sales_total_with_tax"]) for r in rows), Decimal("0"))),
        "total_cogs": _money(total_cogs),
        "total_gross_profit": _money(total_net - total_cogs),
        "activity": "retail",
        "activity_note_ar": "مبيعات تجارية (retail) فقط — لا تُجمع مع ربحية الأنشطة الأخرى وإلا تضاعف الإيراد.",
        "basis": "pre_tax",
        "note_ar": (
            "المبيعات قبل الضريبة (تطابق إيراد 4000)، والعمود شامل الضريبة منفصل، "
            "وربحية العميل = صافي المبيعات قبل الضريبة − تكلفة البضاعة المباعة."
        ),
    }


def sales_by_invoice(company, date_from, date_to, branch=None, *, with_cost=True) -> dict:
    """ربحية كل فاتورة بيع مرحّلة: صافي قبل الضريبة − تكلفة بنودها.

    كانت الربحية على مستوى العميل/الصنف فقط، ففاتورة خاسرة تختبئ داخل
    عميل رابح. الهامش فارغ عند صافي غير موجب (لا نسبة على أساس سالب).

    with_cost=False (مستخدم بلا retail:view_cost): التقرير يعمل ويُظهر
    الإيراد والضريبة، والتكلفة والربح والهامش تبقى None — تُخفى ولا
    تُصفَّر، لأن صفرًا يعني «بلا تكلفة» وهو رقم كاذب. نفس قاعدة تقرير
    المخزون.

    العكس يقع في شهره: الفاتورة تبقى في شهر تاريخها كما أُعلنت، وأثر
    عكسها يظهر سطرًا سالبًا بتاريخ قيد العكس — نفس قاعدة
    `_reversed_doc_ids` في sales_by_period وتقارير الضريبة. فلترة POSTED
    وحدها كانت تمحو فاتورة ديسمبر المعكوسة في يناير من الشهرين معًا:
    إيراد الشهر وتكلفته صفرًا وهما في دفتره، ومجموع الشهور لا يساوي
    الدفتر السنوي.
    """
    scope = {"branch": branch} if branch is not None else {}
    # تاريخ قيد العكس داخل الفترة كعمود محسوب: استعلام واحد للفواتير
    # (فاتورة الفترة + فاتورة سابقة عُكس قيدها داخلها) بدل استعلام ثالث
    # لقراءة تواريخ العكس — سقف استعلامات التقرير لا يزيد.
    reversal_day = Subquery(
        JournalEntry.objects.filter(
            reversal_of=OuterRef("journal_entry"),
            entry_date__gte=date_from,
            entry_date__lte=date_to,
        )
        .order_by("entry_date")
        .values("entry_date")[:1]
    )
    documents = list(
        SalesInvoice.objects.filter(
            company=company,
            status__in=(SalesInvoice.Status.POSTED, SalesInvoice.Status.REVERSED),
            **scope,
        )
        .annotate(reversal_day=reversal_day)
        .filter(Q(invoice_date__gte=date_from, invoice_date__lte=date_to) | Q(reversal_day__isnull=False))
        .select_related("customer")
        .order_by("invoice_date", "id")
    )
    cogs_by_invoice = {
        row["invoice_id"]: row["cogs"] or Decimal("0")
        for row in SalesInvoiceLine.objects.filter(invoice_id__in=[inv.pk for inv in documents])
        .values("invoice_id")
        .annotate(cogs=Sum("cogs_amount"))
    }
    rows = []
    total_net = Decimal("0")
    total_cogs = Decimal("0")

    def _add_row(inv, sign, day, is_reversal):
        nonlocal total_net, total_cogs
        net_sales = (Decimal(inv.total or "0") - Decimal(inv.tax_total or "0")) * sign
        cogs = cogs_by_invoice.get(inv.pk, Decimal("0")) * sign
        gross_profit = net_sales - cogs
        total_net += net_sales
        total_cogs += cogs
        rows.append(
            {
                "invoice_id": inv.pk,
                "number": inv.number,
                "invoice_date": str(day),
                "customer_id": inv.customer_id,
                "customer_name": inv.customer.name if inv.customer_id else "",
                "net_sales": _money(net_sales),
                "tax": _money(Decimal(inv.tax_total or "0") * sign),
                "cogs": _money(cogs) if with_cost else None,
                "gross_profit": _money(gross_profit) if with_cost else None,
                "gross_margin_pct": (
                    str((gross_profit / net_sales * Decimal("100")).quantize(Decimal("0.01")))
                    if with_cost and net_sales > 0
                    else None
                ),
                "reversal": is_reversal,
            }
        )

    for inv in documents:
        if date_from <= inv.invoice_date <= date_to:
            _add_row(inv, 1, inv.invoice_date, False)
    for inv in documents:
        if inv.reversal_day is not None:
            _add_row(inv, -1, inv.reversal_day, True)
    return {
        "company": company.id,
        "branch_id": branch.id if branch is not None else None,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "activity": "retail",
        "with_cost": with_cost,
        "rows": rows,
        "total_net_sales": _money(total_net),
        "total_cogs": _money(total_cogs) if with_cost else None,
        "total_gross_profit": _money(total_net - total_cogs) if with_cost else None,
    }


def sales_analysis(company, date_from, date_to, group_by="customer", branch=None, customer=None, product=None) -> dict:
    """تحليل المبيعات: شاشة واحدة بدل «حسب الفترة/المنتج/العميل».

    نفس أساس التقارير الثلاثة: بنود الفواتير **المرحّلة** مطروحًا منها بنود
    المرتجعات المرحّلة، كلٌّ بتاريخ مستنده (المرتجع في تاريخه لا تاريخ فاتورته).
    الأعمدة: الكمية، القيمة قبل الضريبة، الخصم، الضريبة، الصافي.

    group_by: ``customer`` أو ``product`` أو ``both`` (عميل × منتج).
    customer/product: معرّف للفلترة قبل التجميع.
    """
    from decimal import Decimal as _D

    from retail.models import SalesInvoice as _SI
    from retail.models import SalesInvoiceLine as _SIL
    from retail.models import SalesReturn as _SR
    from retail.models import SalesReturnLine as _SRL

    group_by = (group_by or "customer").strip().lower()
    if group_by not in ("customer", "product", "both"):
        group_by = "customer"

    def _accumulate(rows, sign):
        for row in rows:
            key = (
                (row["customer_id"] if group_by in ("customer", "both") else None),
                (row["product_id"] if group_by in ("product", "both") else None),
            )
            slot = bucket.setdefault(
                key,
                {
                    "customer_id": key[0],
                    "customer_name": row["customer_name"] or "",
                    "product_id": key[1],
                    "product_name": row["product__name"] or "",
                    "product_sku": row["product__sku"] or "",
                    "quantity": _D("0"),
                    "net_before_tax": _D("0"),
                    "discount": _D("0"),
                    "tax": _D("0"),
                    "net": _D("0"),
                    # التكلفة ومجمل الربح: أعمدة اختيارية في الشاشة،
                    # وموجودة دائمًا في التصدير فلا يضيع رقم.
                    "cogs": _D("0"),
                },
            )
            qty = row["quantity"] or _D("0")
            net_before_tax = row["net_before_tax"] or _D("0")
            discount = row["discount"] or _D("0")
            tax = row["tax"] or _D("0")
            slot["quantity"] += sign * qty
            slot["net_before_tax"] += sign * net_before_tax
            slot["discount"] += sign * discount
            slot["tax"] += sign * tax
            slot["net"] += sign * (net_before_tax + tax)
            slot["cogs"] += sign * (row["cogs"] or _D("0"))

    bucket: dict = {}
    invoice_lines = _SIL.objects.filter(
        invoice__company=company,
        invoice__status=_SI.Status.POSTED,
        invoice__invoice_date__gte=date_from,
        invoice__invoice_date__lte=date_to,
    )
    return_lines = _SRL.objects.filter(
        sales_return__company=company,
        sales_return__status=_SR.Status.POSTED,
        sales_return__return_date__gte=date_from,
        sales_return__return_date__lte=date_to,
    )
    if branch is not None:
        invoice_lines = invoice_lines.filter(invoice__branch=branch)
        return_lines = return_lines.filter(sales_return__branch=branch)
    if customer is not None:
        invoice_lines = invoice_lines.filter(invoice__customer_id=customer)
        return_lines = return_lines.filter(sales_return__customer_id=customer)
    if product is not None:
        invoice_lines = invoice_lines.filter(product_id=product)
        return_lines = return_lines.filter(product_id=product)

    def _aggregate(qs, header):
        return qs.values(
            "product_id",
            "product__name",
            "product__sku",
            customer_id=F(f"{header}__customer_id"),
            customer_name=F(f"{header}__customer__name"),
        ).annotate(
            quantity=Sum("quantity"),
            net_before_tax=Sum("line_total"),
            discount=Sum("discount_amount"),
            # الضريبة بسعر السطر نفسه — نفس ما يقيّده ترحيل الفاتورة.
            tax=Sum(F("line_total") * F("tax_rate") / Value(_D("100"))),
            cogs=Sum("cogs_amount"),
        )

    _accumulate(_aggregate(invoice_lines, "invoice"), _D("1"))
    _accumulate(_aggregate(return_lines, "sales_return"), _D("-1"))

    # عدد المستندات: عدّ المستندات المميّزة على مستوى مفتاح التجميع نفسه.
    # حسابه من تجميع السطور بيعدّ الفاتورة مرة لكل منتج فيها.
    def _document_counts(qs, header):
        key_fields = []
        if group_by in ("customer", "both"):
            key_fields.append(f"{header}__customer_id")
        if group_by in ("product", "both"):
            key_fields.append("product_id")
        return qs.values(*key_fields).annotate(n=Count(f"{header}_id", distinct=True))

    def _document_key(row, header):
        return (
            row[f"{header}__customer_id"] if group_by in ("customer", "both") else None,
            row["product_id"] if group_by in ("product", "both") else None,
        )

    documents: dict = {}
    for sign, qs, header in ((1, invoice_lines, "invoice"), (-1, return_lines, "sales_return")):
        for doc_row in _document_counts(qs, header):
            doc_key = _document_key(doc_row, header)
            documents[doc_key] = documents.get(doc_key, 0) + sign * doc_row["n"]

    rows = []
    for key, slot in bucket.items():
        if slot["quantity"] == 0 and slot["net"] == 0 and slot["net_before_tax"] == 0:
            continue
        rows.append(
            {
                "customer_id": slot["customer_id"],
                "customer_name": slot["customer_name"],
                "product_id": slot["product_id"],
                "product_name": slot["product_name"],
                "product_sku": slot["product_sku"],
                "quantity": _money(slot["quantity"]),
                "net_before_tax": _money(slot["net_before_tax"]),
                "discount": _money(slot["discount"]),
                "tax": _money(slot["tax"]),
                "net": _money(slot["net"]),
                "cogs": _money(slot["cogs"]),
                "gross_profit": _money(slot["net_before_tax"] - slot["cogs"]),
                "documents_count": documents.get(key, 0),
            }
        )
    label_key = {"customer": "customer_name", "product": "product_name"}.get(group_by)
    if label_key:
        rows.sort(key=lambda r: _D(str(r["net"])), reverse=True)
    else:
        rows.sort(key=lambda r: (r["customer_name"], _D(str(r["net"]))), reverse=True)

    totals = {
        key: _money(sum((_D(str(r[key])) for r in rows), _D("0")))
        for key in ("quantity", "net_before_tax", "discount", "tax", "net", "cogs", "gross_profit")
    }
    # إجمالي المستندات: المستندات المميّزة على مستوى الفترة كلها، مش مجموع
    # الصفوف — مستند واحد بيظهر في أكتر من صف لما التجميع بالمنتج.
    totals["documents_count"] = invoice_lines.values("invoice_id").distinct().count() - (
        return_lines.values("sales_return_id").distinct().count()
    )
    return {
        "company": company.id,
        "branch_id": branch.pk if branch else None,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "group_by": group_by,
        "customer": customer,
        "product": product,
        "rows": rows,
        "totals": totals,
    }


def sales_by_period(company, date_from, date_to, group="month", branch=None) -> dict:
    """المبيعات حسب الفترة (يوم/شهر): فواتير مرحّلة مطروحًا منها المرتجعات.

    نفس أساس sales_by_product وsales_by_customer: المرتجع يدخل فترة تاريخ
    المرتجع نفسه لا تاريخ فاتورته الأصلية، فالشهر الذي وقع فيه المرتجع
    يظهر بصافي أقل — والتقرير الدوري الذي تعتمده الإدارة يعرض الصافي لا
    الإجمالي. ``total`` صافي، و``invoices_total``/``returns_total``
    تفصيله.
    """
    from retail.models import SalesReturn

    def bucket_key(value):
        return value.isoformat() if group == "day" else value.strftime("%Y-%m")

    reversed_invoice_ids = _reversed_doc_ids(SalesInvoice, company, date_from, date_to, branch)
    reversed_return_ids = _reversed_doc_ids(SalesReturn, company, date_from, date_to, branch)
    invoices = SalesInvoice.objects.filter(
        company=company,
        status__in=(SalesInvoice.Status.POSTED, SalesInvoice.Status.REVERSED),
        invoice_date__gte=date_from,
        invoice_date__lte=date_to,
        **({"branch": branch} if branch is not None else {}),
    ).order_by("invoice_date")
    buckets = {}
    for inv in invoices:
        key = bucket_key(inv.invoice_date)
        entry = buckets.setdefault(
            key,
            {
                "period": key,
                "count": 0,
                "invoices_total": Decimal("0"),
                "returns_count": 0,
                "returns_total": Decimal("0"),
            },
        )
        entry["count"] += 1
        entry["invoices_total"] += Decimal(inv.total)
    # عكس فاتورة داخل الفترة: سالب في فترة قيد العكس لا فترة الفاتورة.
    for inv in SalesInvoice.objects.filter(pk__in=reversed_invoice_ids).select_related("journal_entry"):
        reversal = inv.journal_entry.reversals.order_by("entry_date").first() if inv.journal_entry_id else None
        when = reversal.entry_date if reversal is not None else inv.invoice_date
        key = bucket_key(when)
        entry = buckets.setdefault(
            key,
            {
                "period": key,
                "count": 0,
                "invoices_total": Decimal("0"),
                "returns_count": 0,
                "returns_total": Decimal("0"),
            },
        )
        entry["count"] -= 1
        entry["invoices_total"] -= Decimal(inv.total)
    returns = SalesReturn.objects.filter(
        company=company,
        status__in=(SalesReturn.Status.POSTED, SalesReturn.Status.REVERSED),
        return_date__gte=date_from,
        return_date__lte=date_to,
        **({"branch": branch} if branch is not None else {}),
    ).order_by("return_date")
    for ret in returns:
        key = bucket_key(ret.return_date)
        entry = buckets.setdefault(
            key,
            {
                "period": key,
                "count": 0,
                "invoices_total": Decimal("0"),
                "returns_count": 0,
                "returns_total": Decimal("0"),
            },
        )
        entry["returns_count"] += 1
        entry["returns_total"] += Decimal(ret.total)
    for ret in SalesReturn.objects.filter(pk__in=reversed_return_ids).select_related("journal_entry"):
        reversal = ret.journal_entry.reversals.order_by("entry_date").first() if ret.journal_entry_id else None
        when = reversal.entry_date if reversal is not None else ret.return_date
        key = bucket_key(when)
        entry = buckets.setdefault(
            key,
            {
                "period": key,
                "count": 0,
                "invoices_total": Decimal("0"),
                "returns_count": 0,
                "returns_total": Decimal("0"),
            },
        )
        entry["returns_count"] -= 1
        entry["returns_total"] -= Decimal(ret.total)
    rows = [
        {
            "period": key,
            "count": entry["count"],
            "invoices_total": _money(entry["invoices_total"]),
            "returns_count": entry["returns_count"],
            "returns_total": _money(entry["returns_total"]),
            "total": _money(entry["invoices_total"] - entry["returns_total"]),
        }
        for key, entry in sorted(buckets.items())
    ]
    total = sum((Decimal(r["total"]) for r in rows), Decimal("0"))
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "group": group,
        "rows": rows,
        "total": _money(total),
        "activity": "retail",
        "activity_note_ar": "مبيعات تجارية (retail) فقط — لا تُجمع مع ربحية الأنشطة الأخرى وإلا تضاعف الإيراد.",
    }


# ---------------------------------------------------------------------------
# دفتر حركة المخزون (بند ٩): كل حركة بتاريخها ونوعها ومستندها والرصيد بعدها،
# مع مطابقة الرصيد لمجموع طبقات التكلفة وتقييم مقابل صافي القيمة البيعية.
# ---------------------------------------------------------------------------


def _local_date(value):
    """تاريخ الحركة بالتوقيت المحلي — created_at مخزَّن UTC."""
    return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()


def _layers_by_key(company, *, branch=None, product=None, warehouse=None):
    """مجموع كميات الطبقات القائمة وقيمتها لكل (صنف، مخزن)."""
    from retail.models import StockCostLayer

    layers = StockCostLayer.objects.filter(company=company, quantity__gt=0)
    if branch is not None:
        layers = layers.filter(branch=branch)
    if product is not None:
        layers = layers.filter(product=product)
    if warehouse is not None:
        layers = layers.filter(warehouse=warehouse)
    totals = {}
    for layer in layers.values("product_id", "warehouse_id", "quantity", "unit_cost"):
        key = (layer["product_id"], layer["warehouse_id"])
        qty, value = totals.get(key, (Decimal("0"), Decimal("0")))
        totals[key] = (
            qty + layer["quantity"],
            value + layer["quantity"] * layer["unit_cost"],
        )
    return totals


DEFAULT_LEDGER_PAGE_SIZE = 200
MAX_LEDGER_PAGE_SIZE = 1000


def _movement_value(movement, assessments=None) -> Decimal:
    """قيمة الحركة. حركة تخفيض NRV بكمية صفر وتكلفتها = NRV، فحاصل
    الكمية × التكلفة يساوي صفرًا ولا يعبّر عن التخفيض؛ قيمتها مبلغ التخفيض
    المحفوظ في تقييم المخزون المرتبط (book_value_before − after)، وتُعرض
    سالبة لأنها تخفيض.

    ``assessments`` خريطة معرّف تقييم ← تقييم تُمرَّر من الدفتر بعد جلبه في
    استعلام واحد؛ بلا تمريرها تُقرأ واحدة لكل سطر (مسار قديم للاستخدام
    الفردي فقط)."""
    if movement.kind == "NRV_REVERSAL":
        # ردّ التخفيض: حركة بكمية صفر تعيد القيمة المخفَّضة، فقيمتها موجبة
        # بمبلغ التقييم المعكوس — وإلا قرأ الدفتر التخفيض بلا ردّ أبدًا.
        return _nrv_assessment_value(movement, assessments, sign=1)
    if movement.kind != "NRV_WRITE_DOWN":
        return movement.total_cost
    return _nrv_assessment_value(movement, assessments, sign=-1)


def _nrv_assessment_value(movement, assessments, *, sign):
    """مبلغ تقييم NRV المرتبط بالحركة بإشارته (تخفيض سالب، عكس موجب)."""
    from retail.models import InventoryValuationAssessment

    if movement.source_type not in ("nrv_assessment", "nrv_assessment_reversal"):
        return Decimal("0")
    if not movement.source_id.isdigit():
        return Decimal("0")
    assessment_id = int(movement.source_id)
    if assessments is not None:
        assessment = assessments.get(assessment_id)
    else:
        assessment = InventoryValuationAssessment.objects.filter(pk=assessment_id).first()
    if assessment is None:
        return Decimal("0")
    return sign * assessment.adjustment_amount


def stock_ledger(
    company,
    *,
    date_from=None,
    date_to=None,
    product=None,
    warehouse=None,
    branch=None,
    page=1,
    page_size=DEFAULT_LEDGER_PAGE_SIZE,
    with_movements=True,
) -> dict:
    """دفتر حركة المخزون لصنف/مخزن/فترة — مجمَّعًا في قاعدة البيانات.

    الرصيد الجاري يُبنى من أول نشاط للصنف (لا من بداية الفترة): رصيد ما قبل
    الصفحة يُحسب باستعلام تجميع واحد (SUM قبل أول سطر في الصفحة لكل مفتاح
    ظاهر فيها)، ثم يُضاف تراكميًا داخل الصفحة — فالصفحة الواحدة تُقرأ بـLIMIT
    في قاعدة البيانات لا بجلب كل الحركات إلى الذاكرة.

    المطابقة: مجموع حركات كل (صنف، مخزن) حتى نهاية الفترة (استعلام تجميع
    واحد) مقابل مجموع كميات الطبقات لنفس المفتاح (استعلام تجميع واحد).
    الفرق يُعاد في mismatches ولا يُخفى ولا يُقرَّب إلى صفر.

    التقييم والمطابقة على تاريخ نهاية الفترة لا على الرصيد الحالي: طبقات
    التكلفة وصفوف المخزون تحمل رصيد اليوم، فتُعكس عنها حركات ما بعد date_to
    (كمية وقيمة الحركة كما سُجّلت) وتُضاف تخفيضات NRV المؤرخة بعده، فيظهر
    رصيد الفترة السابقة وقيمته كما كانا حينها. بلا date_to لا شيء يُعكس.

    التقييم: تكلفة الرصيد من الطبقات مقابل NRV من آخر تقييم مرحّل لكل
    (صنف، مخزن) — تُجلب كل التقييمات في استعلام واحد ثم يُختار الأحدث لكل
    صف في الذاكرة، فلا استعلام لكل حساب. تقييم مخزن يخص مخزنه (أو فرعه إن
    كان تقييمًا شاملًا بمخزن فارغ) ولا يُطبّق على مخزن آخر. تقييم مؤرخ بعد
    date_to لا يُقرأ.

    with_movements=False: التقييم والمطابقة فقط، بلا سطور الحركة — يستهلكه
    تقرير المخزون بتاريخ (stock_report(as_of=...)) فلا يُجلب كل حركة إلى
    الذاكرة لقراءة أرصدة تاريخ.
    """
    from django.db.models import F, Q, Sum
    from django.db.models.functions import Coalesce

    from core.models import Branch
    from retail.models import InventoryValuationAssessment, StockCostLayer, StockMovement
    from warehouses.models import Warehouse

    # page_size=None تعني «بلا تقسيم»: مسار التصدير يحتاج كل السطور في ملف
    # واحد، والشاشة تحتاج صفحة واحدة فقط.
    paged = page_size is not None
    if paged:
        page_size = max(1, min(int(page_size), MAX_LEDGER_PAGE_SIZE))
        page = max(1, int(page or 1))

    def _scoped(queryset):
        if branch is not None:
            queryset = queryset.filter(branch=branch)
        if product is not None:
            queryset = queryset.filter(product=product)
        if warehouse is not None:
            queryset = queryset.filter(warehouse=warehouse)
        return queryset

    def _nrv_in_scope(queryset):
        """تقييمات NRV الواقعة في نطاق المخزن المطلوب.

        تقييم بمخزن محدد يخص مخزنه وحده، وتقييم بمخزن فارغ يخص كل
        مخازن فرعه. فلترة `warehouse=...` وحدها كانت تُسقط التقييم
        الشامل للفرع، فيُقرأ رصيد المخزن بعد التخفيض بلا استعادة.
        """
        if warehouse is None:
            return queryset
        return queryset.filter(Q(warehouse=warehouse) | Q(warehouse__isnull=True, branch_id=warehouse.branch_id))

    # تاريخ الحركة الفعلي (تاريخ المستند) لا تاريخ الترحيل: مستند مؤرخ في
    # الماضي رُحّل متأخرًا يظهر في فترته هو، والترتيب والرصيد الجاري عليه.
    # الحركة بلا تاريخ مستند تُقرأ بتاريخ إنشائها (السلوك القديم نفسه).
    from django.db.models.functions import TruncDate

    movement_date_expr = Coalesce("movement_date", TruncDate("created_at"))
    movements = _scoped(StockMovement.objects.filter(company=company)).annotate(ledger_date=movement_date_expr)
    # كل الحركات حتى نهاية الفترة: منها يُبنى الرصيد الجاري والمطابقة.
    upto = movements.filter(ledger_date__lte=date_to) if date_to is not None else movements
    period = upto.filter(ledger_date__gte=date_from) if date_from is not None else upto

    key_fields = ("branch_id", "warehouse_id", "product_id")
    closing_by_key = {
        (row["branch_id"], row["warehouse_id"], row["product_id"]): row["total"] or Decimal("0")
        for row in upto.values(*key_fields).annotate(total=Sum("quantity"))
    }

    # التقييم والمطابقة على تاريخ نهاية الفترة لا على الرصيد الحالي:
    # طبقات التكلفة وصفوف المخزون تحمل الرصيد الآن، فتُعكس عنها حركات
    # ما بعد date_to (كمية وقيمة كما سُجّلت في الحركة) لنعود إلى رصيد
    # تاريخ التقرير. بلا date_to (التقرير حتى اليوم) لا شيء يُعكس.
    movement_value_expr = F("quantity") * F("unit_cost")
    after_totals = {}
    # تخفيضات NRV المؤرخة بعد تاريخ التقرير (والمعكوسة بعده)، لكل
    # (صنف، مخزن) على حدة، وللتقييم الشامل للفرع (مخزن فارغ) على حدة.
    # تجميعها على مستوى الصنف كان يجعل تخفيض مخزن واحد يُضاف مرة لكل
    # مخزن فيه الصنف، فتزيد قيمة تاريخ التقرير بلا سبب.
    nrv_after_by_key = {}
    nrv_after_by_branch = {}
    # مخزن ← فرعه: التقييم الشامل (مخزن فارغ) يخص مخازن فرعه وحده.
    warehouse_branch = dict(Warehouse.objects.filter(company=company).values_list("id", "branch_id"))
    if date_to is not None:
        after = movements.filter(ledger_date__gt=date_to)
        for row in after.values("product_id", "warehouse_id").annotate(
            net_quantity=Coalesce(Sum("quantity"), Decimal("0")),
            net_value=Coalesce(Sum(movement_value_expr), Decimal("0")),
        ):
            after_totals[(row["product_id"], row["warehouse_id"])] = (
                row["net_quantity"] or Decimal("0"),
                row["net_value"] or Decimal("0"),
            )
        # تخفيضات NRV بعد تاريخ التقرير خُفّضت بها طبقات/متوسطات الآن:
        # تُضاف قيمتها مرة أخرى ليظهر تقييم تاريخ التقرير كما كان.
        nrv_after_scope = _nrv_in_scope(
            InventoryValuationAssessment.objects.filter(
                company=company,
                status=InventoryValuationAssessment.Status.POSTED,
                assessment_date__gt=date_to,
            )
        )
        for row in nrv_after_scope.values("product_id", "warehouse_id", "branch_id").annotate(
            total=Coalesce(Sum("adjustment_amount"), Decimal("0"))
        ):
            amount = row["total"] or Decimal("0")
            if row["warehouse_id"] is None:
                key = (row["branch_id"], row["product_id"])
                nrv_after_by_branch[key] = nrv_after_by_branch.get(key, Decimal("0")) + amount
            else:
                key = (row["product_id"], row["warehouse_id"])
                nrv_after_by_key[key] = nrv_after_by_key.get(key, Decimal("0")) + amount
        # تقييم كان ساريًا في تاريخ التقرير ثم عُكس بعده: الطبقات اليوم
        # رُدَّت بقيمته، فتظهر قيمة تاريخ التقرير أعلى من حقيقتها بقيمة
        # تخفيضه — تُخصم مرة أخرى ليُقرأ الرصيد كما كان حينها.
        nrv_reversed_after = _nrv_in_scope(
            InventoryValuationAssessment.objects.filter(
                company=company,
                status=InventoryValuationAssessment.Status.REVERSED,
                assessment_date__lte=date_to,
                reversal_journal_entry__entry_date__gt=date_to,
            )
        )
        for row in nrv_reversed_after.values("product_id", "warehouse_id", "branch_id").annotate(
            total=Coalesce(Sum("adjustment_amount"), Decimal("0"))
        ):
            amount = row["total"] or Decimal("0")
            if row["warehouse_id"] is None:
                key = (row["branch_id"], row["product_id"])
                nrv_after_by_branch[key] = nrv_after_by_branch.get(key, Decimal("0")) - amount
            else:
                key = (row["product_id"], row["warehouse_id"])
                nrv_after_by_key[key] = nrv_after_by_key.get(key, Decimal("0")) - amount

    def _nrv_restore(product_id, warehouse_id):
        """مبلغ تخفيض NRV المؤرخ بعد تاريخ التقرير الذي يخص صف (صنف، مخزن).

        يخصه تقييم مخزنه نفسه، والتقييم الشامل لفرع مخزنه (مخزن فارغ).
        تقييم مخزن آخر لا يخصه ولا يُضاف إليه. صف بلا مخزن (رصيد قديم)
        يُقرأ على مستوى الشركة، فيأخذ التقييمات الشاملة لكل الفروع.
        """
        total = nrv_after_by_key.get((product_id, warehouse_id), Decimal("0"))
        if warehouse_id is None:
            return total + sum(
                (amount for (branch_id, pid), amount in nrv_after_by_branch.items() if pid == product_id),
                Decimal("0"),
            )
        return total + nrv_after_by_branch.get((warehouse_branch.get(warehouse_id), product_id), Decimal("0"))

    totals = period.aggregate(
        count=Coalesce(Sum("quantity", filter=Q(quantity__gte=0)), Decimal("0")),
        out=Coalesce(Sum("quantity", filter=Q(quantity__lt=0)), Decimal("0")),
    )
    count = period.count()
    pages = 1
    page = 1
    page_movements = []
    if with_movements:
        ordered = period.select_related("product", "warehouse", "branch").order_by("ledger_date", "id")
        if paged:
            pages = max(1, (count + page_size - 1) // page_size)
            page = min(page, pages)
            offset = (page - 1) * page_size
            page_movements = list(ordered[offset : offset + page_size])
        else:
            # تصدير: كل السطور في ملف واحد.
            page_movements = list(ordered)

    # رصيد ما قبل أول سطر في الصفحة لكل مفتاح ظاهر فيها — استعلام واحد.
    running = {}
    if page_movements:
        first = page_movements[0]
        page_keys = {(m.branch_id, m.warehouse_id, m.product_id) for m in page_movements}
        before = movements.filter(
            Q(ledger_date__lt=first.ledger_date) | Q(ledger_date=first.ledger_date, id__lt=first.id)
        )
        if len(page_keys) == 1:
            before = before.filter(
                branch_id=first.branch_id, warehouse_id=first.warehouse_id, product_id=first.product_id
            )
        else:
            scope = Q(pk__in=[])
            for branch_id, warehouse_id, product_id in page_keys:
                scope |= Q(branch_id=branch_id, warehouse_id=warehouse_id, product_id=product_id)
            before = before.filter(scope)
        for row in before.values(*key_fields).annotate(total=Sum("quantity")):
            running[(row["branch_id"], row["warehouse_id"], row["product_id"])] = row["total"] or Decimal("0")

    # تقييمات NRV للسطور الظاهرة في استعلام واحد (لا استعلام لكل سطر).
    nrv_ids = [
        int(m.source_id)
        for m in page_movements
        if m.kind in ("NRV_WRITE_DOWN", "NRV_REVERSAL")
        and m.source_type in ("nrv_assessment", "nrv_assessment_reversal")
        and m.source_id.isdigit()
    ]
    assessments = {}
    if nrv_ids:
        for assessment in InventoryValuationAssessment.objects.filter(pk__in=nrv_ids):
            assessments[assessment.pk] = assessment

    rows = []
    for movement in page_movements:
        key = (movement.branch_id, movement.warehouse_id, movement.product_id)
        running[key] = running.get(key, Decimal("0")) + movement.quantity
        rows.append(
            {
                "date": str(movement.movement_date or _local_date(movement.created_at)),
                "product_id": movement.product_id,
                "product_name": movement.product.name,
                "warehouse_id": movement.warehouse_id,
                "warehouse_name": movement.warehouse.name if movement.warehouse else "",
                "branch_name": movement.branch.name,
                "kind": movement.kind,
                "kind_label": movement.get_kind_display(),
                "direction": "in" if movement.quantity >= 0 else "out",
                "quantity": str(movement.quantity),
                "unit_cost": str(movement.unit_cost),
                "value": str(_movement_value(movement, assessments)),
                "source_type": movement.source_type,
                "source_id": movement.source_id,
                "balance_after": str(running[key]),
            }
        )

    # أرصدة التقييم لكل (صنف، مخزن) حسب طريقة تكلفة الصنف: FIFO على طبقات
    # التكلفة، وAVG/STD على صف المخزون — لا طبقات لهما، فكانتا تُقرآن كفرق
    # مطابقة كامل (10 مقابل 0) وتقييم فاضي.
    from retail.models import Product as _Product
    from retail.models import Stock as _Stock

    layers = StockCostLayer.objects.filter(company=company, quantity__gt=0)
    if branch is not None:
        layers = layers.filter(branch=branch)
    if product is not None:
        layers = layers.filter(product=product)
    if warehouse is not None:
        layers = layers.filter(warehouse=warehouse)

    layer_totals = {}
    for row in layers.values("product_id", "warehouse_id").annotate(
        layer_quantity=Sum("quantity"), layer_value=Sum(F("quantity") * F("unit_cost"))
    ):
        layer_totals[(row["product_id"], row["warehouse_id"])] = (
            row["layer_quantity"] or Decimal("0"),
            row["layer_value"] or Decimal("0"),
        )

    stock_scope = _Stock.objects.filter(company=company)
    if branch is not None:
        stock_scope = stock_scope.filter(branch=branch)
    if product is not None:
        stock_scope = stock_scope.filter(product=product)
    if warehouse is not None:
        stock_scope = stock_scope.filter(warehouse=warehouse)
    stock_rows = {
        (row["product_id"], row["warehouse_id"]): row
        for row in stock_scope.values(
            "product_id", "warehouse_id", "quantity", "average_cost", "average_cost_initialized"
        )
    }

    known_product_ids = (
        {key[0] for key in closing_by_key} | {key[0] for key in layer_totals} | {key[0] for key in stock_rows}
    )
    product_meta = {
        row["id"]: row
        for row in _Product.objects.filter(company=company, pk__in=known_product_ids).values(
            "id", "cost_method", "standard_cost", "purchase_price"
        )
    }
    default_method = getattr(company, "default_cost_method", None) or "FIFO"

    def _cost_method(product_id):
        """طريقة التكلفة الفعلية: طريقة الصنف وإلا طريقة الشركة (كما في محرك التكلفة)."""
        return (product_meta.get(product_id) or {}).get("cost_method") or default_method

    # مجموع حركات كل (صنف، مخزن) حتى تاريخ التقرير — تُستخدم في المطابقة
    # وفي تقييم رصيد قديم بلا طبقات.
    ledger_by_product_warehouse = {}
    for (_branch_id, warehouse_id, product_id), quantity in closing_by_key.items():
        key = (product_id, warehouse_id)
        ledger_by_product_warehouse[key] = ledger_by_product_warehouse.get(key, Decimal("0")) + quantity

    # التكلفة المعيارية السارية في تاريخ التقرير (فترات مؤرخة) — استعلام واحد.
    # بلا تاريخ (تقرير حتى اليوم) تُقرأ من حقل الصنف كما كانت.
    standard_costs = standard_cost_map(
        company=company,
        product_ids={product_id for product_id, _warehouse_id in set(layer_totals) | set(stock_rows)},
        on_date=date_to,
    )

    balance_totals = {}
    uncovered_by_key = {}
    # كمية الطبقات لكل مفتاح — مرجع المطابقة، منفصلة عن كمية التقييم بعد
    # إضافة الرصيد القديم غير المغطى بالطبقات.
    layer_quantities = {}
    for key in set(layer_totals) | set(stock_rows) | set(after_totals):
        product_id, warehouse_id = key
        method = _cost_method(product_id)
        # عكس حركات ما بعد تاريخ التقرير: الرصيد الآن ناقص صافي حركة ما بعده.
        net_quantity, net_value = after_totals.get(key, (Decimal("0"), Decimal("0")))
        nrv_restore = _nrv_restore(product_id, warehouse_id)
        if method == "FIFO":
            layer_quantity, layer_value = layer_totals.get(key, (Decimal("0"), Decimal("0")))
            row = stock_rows.get(key)
            # كمية الرصيد: صف المخزون إن وُجد (محرك التكلفة يرى الرصيد كله،
            # وطبقاته قد تكون ناقصة لرصيد قديم)، وإلا الطبقات وحدها.
            base_quantity = (row["quantity"] or Decimal("0")) if row is not None else layer_quantity
            quantity = base_quantity - net_quantity
            value = layer_value - net_value + nrv_restore
            layers_at_date = layer_quantity - net_quantity
            layer_quantities[key] = layers_at_date
            uncovered = quantity - layers_at_date
            uncovered_by_key[key] = uncovered if uncovered > 0 else Decimal("0")
            if uncovered > 0:
                # رصيد قديم بلا طبقات: الجزء غير المغطى يُقيَّم بسعر الشراء —
                # نفس قاعدة stock_value الموثقة — وإلا قرأ الدفتر قيمة صفر
                # لرصيد قائم بينما تقرير المخزون يقيمه ٥٠٠.
                value += uncovered * ((product_meta.get(product_id) or {}).get("purchase_price") or Decimal("0"))
            balance_totals[key] = (quantity, value)
            continue
        row = stock_rows.get(key)
        if row is None:
            balance_totals[key] = (Decimal("0"), Decimal("0"))
            layer_quantities[key] = Decimal("0")
            continue
        meta = product_meta.get(product_id) or {}
        current_quantity = row["quantity"] or Decimal("0")
        quantity = current_quantity - net_quantity
        layer_quantities[key] = quantity
        if method == "STD":
            unit_cost = (
                standard_costs.get(product_id)
                or meta.get("standard_cost")
                or meta.get("purchase_price")
                or Decimal("0")
            )
            balance_totals[key] = (quantity, quantity * unit_cost)
            continue
        unit_cost = row["average_cost"] or Decimal("0")
        if not row["average_cost_initialized"]:
            # رصيد قديم بلا متوسط مهيأ: يُقيَّم بسعر الشراء كما يفعل محرك التكلفة.
            unit_cost = meta.get("purchase_price") or Decimal("0")
        # قيمة المتوسط الآن (الرصيد الحالي × المتوسط) ناقص قيمة حركة ما بعده:
        # الصرف لا يغيّر المتوسط، فالفرق يعيد قيمة تاريخ التقرير بالضبط.
        balance_totals[key] = (quantity, current_quantity * unit_cost - net_value + nrv_restore)

    # المطابقة: مجموع الحركات لكل (صنف، مخزن) مقابل كمية الطبقات.
    keys = set(ledger_by_product_warehouse) | set(balance_totals)
    product_ids = {key[0] for key in keys}
    product_names = dict(Product.objects.filter(company=company, pk__in=product_ids).values_list("id", "name"))
    # أسماء مخازن الشركة وحدها: بلا فلتر كانت تُقرأ أسماء مخازن شركات أخرى
    # عند وجود صف مخزون بمخزن غير مخزن الشركة (بيانات قديمة أو خلل ربط).
    warehouse_names = dict(Warehouse.objects.filter(company=company).values_list("id", "name"))
    mismatches = []
    for key in sorted(keys, key=lambda k: (k[0], k[1] or 0)):
        ledger_quantity = ledger_by_product_warehouse.get(key, Decimal("0"))
        layer_quantity = layer_quantities.get(key, Decimal("0"))
        difference = ledger_quantity - layer_quantity
        if difference != 0:
            mismatches.append(
                {
                    "product_id": key[0],
                    "product_name": product_names.get(key[0], ""),
                    "warehouse_id": key[1],
                    "warehouse_name": warehouse_names.get(key[1], ""),
                    "ledger_quantity": str(ledger_quantity),
                    "layers_quantity": str(layer_quantity),
                    "difference": str(difference),
                }
            )

    valuation = []
    balance_product_ids = {product_id for product_id, _warehouse_id in balance_totals}
    # أحدث تقييم مرحّل لكل (صنف، مخزن)، ولكل تقييم شامل للفرع (مخزن
    # فارغ) على حدة — استعلام واحد ثم اختيار الأحدث في الذاكرة.
    # تجميعه على مستوى الصنف كان يختار تقييم مخزن واحد ويطبّقه على
    # كل مخازن الصنف.
    posted = InventoryValuationAssessment.Status.POSTED
    reversed_status = InventoryValuationAssessment.Status.REVERSED
    assessment_scope = InventoryValuationAssessment.objects.filter(
        company=company, product_id__in=list(balance_product_ids)
    )
    assessment_scope = _nrv_in_scope(assessment_scope)
    if date_to is not None:
        # ما كان ساريًا في تاريخ التقرير: المرحّل، أو المعكوس بعد ذلك
        # التاريخ — تخفيض كان قائمًا حينها ثم رُدَّ لاحقًا لا يختفي من
        # تقييم الأمس. تقييم بعد تاريخ التقرير لا يُقرأ، والمعكوس قبله
        # كان قد رُدَّ بالفعل فلا يُقرأ.
        assessment_scope = assessment_scope.filter(
            Q(status=posted, assessment_date__lte=date_to)
            | Q(
                status=reversed_status,
                assessment_date__lte=date_to,
                reversal_journal_entry__entry_date__gt=date_to,
            )
        )
    else:
        assessment_scope = assessment_scope.filter(status=posted)
    latest_by_warehouse = {}
    latest_by_branch = {}
    for row in assessment_scope.order_by("product_id", "-assessment_date", "-pk").values(
        "pk", "product_id", "warehouse_id", "branch_id", "nrv_per_unit", "assessment_date"
    ):
        if row["warehouse_id"] is None:
            latest_by_branch.setdefault((row["branch_id"], row["product_id"]), row)
        else:
            latest_by_warehouse.setdefault((row["product_id"], row["warehouse_id"]), row)

    def _applicable_assessment(product_id, warehouse_id):
        """التقييم الساري على صف (صنف، مخزن): الأحدث بين تقييم المخزن
        نفسه والتقييم الشامل لفرعه (مخزن فارغ). تقييم مخزن آخر لا ينطبق
        عليه ولو كان هو الأحدث للصنف.
        """
        candidates = []
        exact = latest_by_warehouse.get((product_id, warehouse_id))
        if exact is not None:
            candidates.append(exact)
        if warehouse_id is None:
            candidates.extend(row for (branch_id, pid), row in latest_by_branch.items() if pid == product_id)
        else:
            branch_wide = latest_by_branch.get((warehouse_branch.get(warehouse_id), product_id))
            if branch_wide is not None:
                candidates.append(branch_wide)
        if not candidates:
            return None
        return max(candidates, key=lambda row: (row["assessment_date"], row["pk"]))

    branch_names = dict(Branch.objects.filter(company=company).values_list("id", "name"))
    for (product_id, warehouse_id), (quantity, cost_value) in sorted(
        balance_totals.items(),
        key=lambda item: (
            product_names.get(item[0][0], ""),
            warehouse_names.get(item[0][1], "") or "",
            item[0][1] or 0,
        ),
    ):
        assessment = _applicable_assessment(product_id, warehouse_id)
        nrv_per_unit = assessment["nrv_per_unit"] if assessment else None
        nrv_value = (quantity * nrv_per_unit).quantize(Decimal("0.01")) if nrv_per_unit is not None else None
        branch_id = warehouse_branch.get(warehouse_id)
        valuation.append(
            {
                "product_id": product_id,
                "product_name": product_names.get(product_id, ""),
                "branch_id": branch_id,
                "branch_name": branch_names.get(branch_id, ""),
                "warehouse_id": warehouse_id,
                "warehouse_name": warehouse_names.get(warehouse_id, ""),
                "quantity": str(quantity),
                "cost_value": str(cost_value.quantize(Decimal("0.01"))),
                "nrv_per_unit": str(nrv_per_unit) if nrv_per_unit is not None else None,
                "nrv_value": str(nrv_value) if nrv_value is not None else None,
                "assessment_date": str(assessment["assessment_date"]) if assessment else None,
                "at_risk": bool(nrv_value is not None and cost_value > nrv_value),
                # جزء بلا طبقات قُيّم تقديريًا بسعر الشراء الحالي لا بتكلفة
                # طبقة تاريخية — يُعلَن برقمه بدل أن يمر كقيمة دفترية مؤكدة.
                "uncovered_quantity": str(uncovered_by_key.get((product_id, warehouse_id), Decimal("0"))),
                "valuation_estimated": bool(uncovered_by_key.get((product_id, warehouse_id), Decimal("0")) > 0),
                "valuation_basis_ar": (
                    "جزء غير مغطى بطبقات قُيّم بسعر الشراء الحالي (تقديري)"
                    if uncovered_by_key.get((product_id, warehouse_id), Decimal("0")) > 0
                    else "طبقات/متوسط/معياري مؤرخ"
                ),
            }
        )

    return {
        "date_from": str(date_from) if date_from else None,
        "date_to": str(date_to) if date_to else None,
        "product_id": product.pk if product is not None else None,
        "warehouse_id": warehouse.pk if warehouse is not None else None,
        "count": count,
        "page": page,
        "page_size": page_size if paged else count,
        "pages": pages,
        "rows": rows,
        "totals": {
            "in_quantity": str(totals["count"]),
            "out_quantity": str(-(totals["out"] or Decimal("0"))),
            "closing_quantity": str(sum(closing_by_key.values(), Decimal("0"))),
        },
        "reconciliation": {
            "keys_checked": len(keys),
            "ok": not mismatches,
            "mismatches": mismatches,
        },
        "valuation": valuation,
        "at_risk_count": sum(1 for row in valuation if row["at_risk"]),
    }


def batch_reconciliation(company, branch_id=None) -> dict:
    """مطابقة رصيد المخزون مع مجموع أرصدة التشغيلات — للأصناف المتتبعة بالتشغيلة.

    كل صنف متتبع بالتشغيلة يجب أن يساوي مجموع أرصدة تشغيلاته رصيدَ
    المخزون العام. أي فرق يعني إما حركة رجّعت الكمية للمخزون العام
    ولمسّت التشغيلة (أو العكس)، فيظهر هنا قبل أن يتوقف البيع أو الصرف
    المحدد بالتشغيلة على «رصيد تشغيلات غير كافٍ».
    """
    stocks = (
        Stock.objects.filter(company=company, product__tracking_mode="BATCH")
        .values("product_id", "branch_id")
        .annotate(total=Sum("quantity"))
    )
    if branch_id:
        stocks = stocks.filter(branch_id=branch_id)
    batches = (
        ProductBatch.objects.filter(company=company, product__tracking_mode="BATCH")
        .values("product_id", "branch_id")
        .annotate(total=Sum("quantity"))
    )
    if branch_id:
        batches = batches.filter(branch_id=branch_id)
    keys = {(row["product_id"], row["branch_id"]) for row in stocks} | {
        (row["product_id"], row["branch_id"]) for row in batches
    }
    stock_totals = {(row["product_id"], row["branch_id"]): row["total"] or Decimal("0") for row in stocks}
    batch_totals = {(row["product_id"], row["branch_id"]): row["total"] or Decimal("0") for row in batches}
    products = {
        p.pk: p
        for p in Product.objects.filter(company=company, pk__in={key[0] for key in keys}).only("id", "name", "sku")
    }
    branches = {
        b.pk: b for b in Branch.objects.filter(company=company, pk__in={key[1] for key in keys}).only("id", "name")
    }
    rows = []
    for product_id, product_branch_id in sorted(keys, key=lambda key: (products[key[0]].name, key[1])):
        stock_quantity = stock_totals.get((product_id, product_branch_id), Decimal("0"))
        batch_quantity = batch_totals.get((product_id, product_branch_id), Decimal("0"))
        difference = (stock_quantity - batch_quantity).quantize(Decimal("0.001"))
        product = products[product_id]
        branch = branches.get(product_branch_id)
        rows.append(
            {
                "product_id": product_id,
                "product_name": product.name,
                "sku": product.sku,
                "branch_id": product_branch_id,
                "branch_name": branch.name if branch is not None else None,
                "stock_quantity": str(stock_quantity),
                "batch_quantity": str(batch_quantity),
                "difference": str(difference),
                "matched": difference == 0,
            }
        )
    mismatches = [row for row in rows if not row["matched"]]
    return {
        "company": company.id,
        "branch_id": branch_id,
        "rows": rows,
        "mismatch_count": len(mismatches),
        "checked_count": len(rows),
        "generated_at": timezone.localtime().isoformat(),
    }


def stock_report(company, branch_id=None, *, with_cost=True, as_of=None, slow_days=90) -> dict:
    """تقرير المخزون: الكمية + قيمة التكلفة (بطريقة التكلفة المختارة لكل منتج).

    slow_days: حد الركود بالأيام (افتراضيًا ٩٠). تقرير المخزون الراكد
    يمرّره ليقرأ نفس العلم بنفس التعريف، فلا تعريفان للركود في البرنامج.

    with_cost=False (مستخدم بلا retail:view_cost): الكميات تظهر، وأرقام
    التكلفة/القيمة تُعاد None لا صفرًا — صفر يعني تكلفة صفر.

    as_of: تاريخ التقرير. بلا تمريره (أو بتاريخ اليوم أو بعده) يُقرأ رصيد
    المخزون الحالي كما هو. بتاريخ ماضٍ تُقرأ الكمية والقيمة من دفتر الحركة
    على ذلك التاريخ بنفس منطق `stock_ledger` — عكس حركات ما بعده وتقييمات
    NRV اللاحقة — لا من صفوف المخزون التي تحمل رصيد اليوم؛ وإلا قرأ
    المستخدم تقرير فترة ماضية بأرقام اليوم. لا منطق تقييم ثانٍ هنا:
    التقييم يُطلب من stock_ledger(with_movements=False).
    """
    stocks = (
        Stock.objects.filter(company=company)
        .select_related("product", "branch", "warehouse")
        .order_by("product__name", "branch__name", "warehouse__name", "warehouse_id")
    )
    if branch_id:
        stocks = stocks.filter(branch_id=branch_id)
    stocks = list(stocks)
    historical = None
    historical_meta = {}
    if as_of is not None and as_of < clock_today():
        report_branch = Branch.objects.filter(company=company, pk=branch_id).first() if branch_id else None
        ledger = stock_ledger(company, date_to=as_of, branch=report_branch, page_size=None, with_movements=False)
        historical = {
            (row["product_id"], row["warehouse_id"]): (Decimal(row["quantity"]), Decimal(row["cost_value"]))
            for row in ledger["valuation"]
        }
        historical_meta = {(row["product_id"], row["warehouse_id"]): row for row in ledger["valuation"]}
    # صف بلا مخزن (رصيد قديم قبل تعدد المخازن) بجانب صفوف مخازن لنفس
    # الصنف/الفرع يُضاعف الرصيد والقيمة: الرصيد انتقل إلى المخازن وبقي
    # الصف القديم مكانه. يُستبعد من الإجماليات ويُعلَن في تنبيه برقم
    # الفرق — بلا أي ترحيل بيانات. صنف ليس له إلا صف بلا مخزن يبقى
    # محسوبًا: هو رصيده الوحيد.
    grouped_warehouses = defaultdict(set)
    for stock in stocks:
        if stock.warehouse_id is not None:
            grouped_warehouses[(stock.branch_id, stock.product_id)].add(stock.warehouse_id)
    unassigned = {}
    for stock in stocks:
        if stock.warehouse_id is None and (stock.branch_id, stock.product_id) in grouped_warehouses:
            unassigned[stock.pk] = stock
    # حد إعادة الطلب معرّف على المنتج لا على المخزن؛ لذلك يُقارن
    # بإجمالي رصيد المنتج في الفرع عبر كل مخازنه، لا برصيد كل مخزن وحده.
    branch_quantities = defaultdict(Decimal)
    # قيم كل الصفوف باستعلام واحد مجمّع بدل استعلامين لكل صف (N+1) — على
    # رصيد اليوم فقط؛ تقرير التاريخ يقرأ قيمه من دفتر الحركة.
    values = (
        stock_values_for_rows(company=company, stocks=stocks, own_scope_ids=set(unassigned))
        if historical is None
        else {}
    )

    def _quantity_and_value(stock):
        """كمية الصف وقيمته: رصيد اليوم، أو رصيد تاريخ التقرير إن حُدّد."""
        if historical is None:
            return stock.quantity, values.get(stock.pk, Decimal("0"))
        return historical.get((stock.product_id, stock.warehouse_id), (Decimal("0"), Decimal("0")))

    # آخر حركة لكل (صنف، مخزن) حتى تاريخ التقرير: صنف ساكن منذ سنوات كان
    # يظهر كمتحرك بلا أي إشارة ركود.
    from django.db.models import Max
    from django.db.models.functions import TruncDate

    from retail.models import StockMovement

    report_date = as_of if as_of is not None else clock_today()
    last_movement = {}
    movement_qs = StockMovement.objects.filter(company=company).annotate(
        ledger_date=Coalesce("movement_date", TruncDate("created_at"))
    )
    if branch_id:
        movement_qs = movement_qs.filter(branch_id=branch_id)
    for row in (
        movement_qs.filter(ledger_date__lte=report_date)
        .values("product_id", "warehouse_id")
        .annotate(last_date=Max("ledger_date"))
    ):
        last_movement[(row["product_id"], row["warehouse_id"])] = row["last_date"]

    def _slow_fields(product_id, warehouse_id, quantity):
        last = last_movement.get((product_id, warehouse_id))
        days = (report_date - last).days if last is not None else None
        return {
            "last_movement_date": str(last) if last is not None else None,
            "days_since_last_movement": days,
            "slow_moving": bool(quantity > 0 and days is not None and days > slow_days),
            "stock_age_bucket": (
                "unknown"
                if days is None
                else "0_30"
                if days <= 30
                else "31_90"
                if days <= 90
                else "91_180"
                if days <= 180
                else "over_180"
            ),
        }

    for stock in stocks:
        if stock.pk in unassigned:
            continue
        branch_quantities[(stock.branch_id, stock.product_id)] += _quantity_and_value(stock)[0]
    if historical is not None:
        # صنف كان له رصيد في تاريخ التقرير وبِيع كله بعده: صف مخزون اليوم
        # قد لا يوجد أصلًا، فكان يسقط من تقرير التاريخ. تُضاف مفاتيح
        # التقييم التاريخي غير الموجودة في صفوف اليوم إلى كمية الفرع.
        today_keys = {(stock.product_id, stock.warehouse_id) for stock in stocks}
        for key, (quantity, _value) in historical.items():
            if key in today_keys or quantity == 0:
                continue
            meta = historical_meta.get(key) or {}
            branch_quantities[(meta.get("branch_id"), key[0])] += quantity
    rows = []
    total_value = Decimal("0")
    excluded_quantity = Decimal("0")
    excluded_value = Decimal("0")
    for stock in stocks:
        branch_quantity = branch_quantities[(stock.branch_id, stock.product_id)]
        quantity, value = _quantity_and_value(stock)
        is_unassigned = stock.pk in unassigned
        if is_unassigned:
            # يظهر السطر للعلم، لكنه لا يدخل الإجمالي (وإلا تضاعف الرصيد).
            excluded_quantity += quantity
            excluded_value += value
        else:
            total_value += value
        unit_cost = (value / quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if quantity else Decimal("0")
        rows.append(
            {
                "product_id": stock.product_id,
                "product_name": stock.product.name,
                "sku": stock.product.sku,
                "branch_id": stock.branch_id,
                "branch_name": stock.branch.name,
                "warehouse_id": stock.warehouse_id,
                "warehouse_name": stock.warehouse.name if stock.warehouse_id else None,
                "warehouse_code": stock.warehouse.code if stock.warehouse_id else None,
                "quantity": str(quantity),
                "branch_quantity": str(branch_quantity),
                # بلا صلاحية عرض التكلفة: None لا صفر — صفر يعني تكلفة صفر.
                "unit_cost": str(unit_cost) if with_cost else None,
                "value": _money(value) if with_cost else None,
                # القيمة قبل التقريب لقرشين — تقرير المخزون الراكد يجمعها
                # فيطابق إجمالي تقرير المخزون بالقرش لا بالتقريب.
                "value_amount": str(value) if with_cost else None,
                "reorder_level": str(stock.product.reorder_level),
                "low_stock": bool(stock.product.reorder_level > 0 and branch_quantity <= stock.product.reorder_level),
                # رصيد قديم بلا مخزن استُبعد من الإجمالي لأن الصنف له
                # صفوف مخازن: السطر معلَّم ليُعرف من أين جاء الفرق.
                "unassigned": is_unassigned,
                **_slow_fields(stock.product_id, stock.warehouse_id, quantity),
            }
        )
    if historical is not None:
        today_keys = {(stock.product_id, stock.warehouse_id) for stock in stocks}
        product_ids = {key[0] for key in historical if key not in today_keys}
        products = {prod.pk: prod for prod in Product.objects.filter(company=company, pk__in=product_ids)}
        for key, (quantity, value) in sorted(historical.items()):
            if key in today_keys or quantity == 0:
                continue
            meta = historical_meta.get(key) or {}
            product = products.get(key[0])
            total_value += value
            unit_cost = (
                (value / quantity).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if quantity else Decimal("0")
            )
            rows.append(
                {
                    "product_id": key[0],
                    "product_name": meta.get("product_name") or (product.name if product else ""),
                    "sku": product.sku if product else "",
                    "branch_id": meta.get("branch_id"),
                    "branch_name": meta.get("branch_name") or "",
                    "warehouse_id": key[1],
                    "warehouse_name": meta.get("warehouse_name") or None,
                    "warehouse_code": None,
                    "quantity": str(quantity),
                    "branch_quantity": str(branch_quantities[(meta.get("branch_id"), key[0])]),
                    "unit_cost": str(unit_cost) if with_cost else None,
                    "value": _money(value) if with_cost else None,
                    "value_amount": str(value) if with_cost else None,
                    "reorder_level": str(product.reorder_level) if product else "0",
                    "low_stock": False,
                    "unassigned": False,
                    "historical_only": True,
                    **_slow_fields(key[0], key[1], quantity),
                }
            )
    # مقترح إعادة طلب: صف واحد لكل (صنف، فرع) لا لكل مخزن، بكمية مقترحة
    # تصل بالرصيد إلى حد الطلب. الأوامر الواردة غير مطروحة (لا تُعلَن هنا).
    _reorder_seen = {}
    for row in rows:
        if not row.get("low_stock"):
            continue
        key = (row["product_id"], row.get("branch_id"))
        if key in _reorder_seen:
            continue
        branch_qty = Decimal(row.get("branch_quantity") or "0")
        level = Decimal(row.get("reorder_level") or "0")
        _reorder_seen[key] = {
            "product_id": row["product_id"],
            "product_name": row["product_name"],
            "branch_id": row.get("branch_id"),
            "branch_quantity": str(branch_qty),
            "reorder_level": str(level),
            "suggested_order_quantity": str(max(Decimal("0"), level - branch_qty)),
        }
    reorder_suggestions = list(_reorder_seen.values())
    notice = None
    if excluded_value or excluded_quantity:
        notice = {
            "rows": len(unassigned),
            "quantity": str(excluded_quantity),
            "value": _money(excluded_value) if with_cost else None,
            "message": (
                f"{len(unassigned)} سطر رصيد قديم بلا مخزن (كمية {excluded_quantity}، قيمة "
                f"{_money(excluded_value)}) استُبعد من إجمالي التقرير لأن الصنف له أرصدة مخازن — "
                "وإلا تضاعف الرصيد. حدّد المخزن لهذه الأرصدة لتظهر في الإجمالي."
            ),
        }
    # حد الطلب (دفعة ٤): الحكم على إجمالي الفرع، لكن الصف كان يتكرر
    # بعدد المخازن وبلا كمية مقترحة أو وارد — فيُطلب الصنف مرتين أو
    # يُطلب وهو في الطريق. قائمة مستقلة: صف واحد لكل صنف/فرع منخفض،
    # والمقترح ما يرفع الرصيد لحد الطلب، والصافي بعد الوارد من أوامر
    # شراء معتمدة/جزئية الاستلام (المسودة والملغاة لا وارد لهما).
    incoming = defaultdict(Decimal)
    if historical is None:
        from purchasing.models import PurchaseOrderLine

        po_lines = PurchaseOrderLine.objects.filter(
            order__company=company,
            order__status__in=("APPROVED", "PARTIAL"),
        ).values("order__branch_id", "product_id", "quantity", "received_quantity")
        if branch_id:
            po_lines = po_lines.filter(order__branch_id=branch_id)
        for line in po_lines:
            remaining = (line["quantity"] or Decimal("0")) - (line["received_quantity"] or Decimal("0"))
            if remaining > 0:
                incoming[(line["order__branch_id"], line["product_id"])] += remaining
    reorder_rows = []
    seen_reorder = set()
    for stock in stocks:
        key = (stock.branch_id, stock.product_id)
        if stock.pk in unassigned or key in seen_reorder:
            continue
        seen_reorder.add(key)
        level = stock.product.reorder_level or Decimal("0")
        branch_quantity = branch_quantities[key]
        if level <= 0 or branch_quantity > level:
            continue
        on_order = incoming.get(key, Decimal("0")) if historical is None else None
        suggested = max(level - branch_quantity, Decimal("0"))
        reorder_rows.append(
            {
                "product_id": stock.product_id,
                "product_name": stock.product.name,
                "sku": stock.product.sku,
                "branch_id": stock.branch_id,
                "branch_name": stock.branch.name,
                "branch_quantity": str(branch_quantity),
                "reorder_level": str(level),
                "suggested_quantity": str(suggested),
                "incoming_quantity": str(on_order) if on_order is not None else None,
                "net_suggested_quantity": (
                    str(max(suggested - on_order, Decimal("0"))) if on_order is not None else None
                ),
            }
        )
    reorder_rows.sort(key=lambda r: (r["branch_name"], r["product_name"]))
    return {
        "company": company.id,
        "branch_id": branch_id,
        "as_of": str(as_of) if as_of is not None else None,
        "rows": rows,
        "reorder_rows": reorder_rows,
        "total_value": _money(total_value) if with_cost else None,
        "excluded_unassigned": notice,
        "slow_moving_count": sum(1 for row in rows if row.get("slow_moving")),
        "slow_moving_threshold_days": slow_days,
        "reorder_suggestions": reorder_suggestions,
        "generated_at": timezone.localtime().isoformat(),
    }


def reorder_suggestions_report(company, *, branch_id=None, with_cost=True, as_of=None) -> dict:
    """كمية الطلب المقترحة — صف واحد لكل (صنف، فرع) تحت حد الطلب.

    الحساب نفسه في `stock_report` لا نسخة ثانية: هذا التقرير يعيد
    `reorder_rows` كما هي مع إجمالياتها، فما يظهر هنا هو ما يظهر في
    تقرير المخزون حرفيًا. الكمية المقترحة ترفع رصيد الفرع إلى حد الطلب،
    والوارد من أوامر الشراء المعتمدة/الجزئية يُطرح في `net_suggested_quantity`
    (المسودة والملغاة لا وارد لهما) حتى لا يُطلب صنف وهو في الطريق.

    قيمة الشراء التقديرية = الصافي × سعر شراء الصنف — تُخفي بلا
    صلاحية retail:view_cost مثل بقية أرقام التكلفة.
    """
    stock = stock_report(company, branch_id, with_cost=with_cost, as_of=as_of)
    rows = [dict(row) for row in stock.get("reorder_rows") or []]
    prices = (
        dict(
            Product.objects.filter(company=company, id__in=[row["product_id"] for row in rows]).values_list(
                "id", "purchase_price"
            )
        )
        if rows
        else {}
    )
    total_suggested = Decimal("0")
    total_net = Decimal("0")
    total_value = Decimal("0")
    for row in rows:
        suggested = Decimal(str(row.get("suggested_quantity") or "0"))
        # تاريخ ماضٍ: الوارد غير معروف (أوامر اليوم ليست تاريخًا)، فالصافي = المقترح.
        net = suggested if row.get("net_suggested_quantity") is None else Decimal(str(row["net_suggested_quantity"]))
        price = Decimal(str(prices.get(row["product_id"]) or "0"))
        value = (net * price).quantize(CENT, rounding=ROUND_HALF_UP)
        row["purchase_price"] = str(price) if with_cost else None
        row["estimated_value"] = _money(value) if with_cost else None
        total_suggested += suggested
        total_net += net
        total_value += value
    return {
        "company": company.id,
        "branch_id": branch_id,
        "as_of": str(as_of) if as_of is not None else None,
        "rows": rows,
        "count": len(rows),
        "total_suggested_quantity": str(total_suggested),
        "total_net_quantity": str(total_net),
        "total_estimated_value": _money(total_value) if with_cost else None,
        "generated_at": timezone.localtime().isoformat(),
    }


# ---------------------------------------------------------------------------
# تحليل المخزون (P1): المخزون الراكد ودوران المخزون لكل صنف.
# ---------------------------------------------------------------------------

DEAD_STOCK_MAX_DAYS = 3650


def dead_stock_report(company, *, days=90, as_of=None, branch_id=None, with_cost=True) -> dict:
    """المخزون الراكد — أصناف برصيد موجب لم تتحرك منذ `days` يومًا أو أكثر.

    كل صف يُقرأ من `stock_report` نفسها (الكمية والقيمة وآخر حركة لكل
    صنف/مخزن)، فلا استعلام تقييم ثانٍ ولا تعريف ثانٍ للركود: نفس الحد
    الذي يوسم به صف المخزون يُستخدم هنا. القيمة بتكلفة الطبقات كما هي
    بلا تخفيض — تخفيض المخزون الراكد قرار محاسبي (مخصص) لا يُنشئه تقرير.

    صنف بلا أي حركة مسجّلة (رصيد افتتاحي لم يتحرك قط) لا يُستبعد: يُعرض
    في خانة «بلا حركة مسجّلة» لأن عمره غير معروف، وهو أولى بالمراجعة من
    صنف عُرف تاريخ آخر حركة له.
    """
    threshold = max(1, min(int(days or 90), DEAD_STOCK_MAX_DAYS))
    report = stock_report(company, branch_id, with_cost=with_cost, as_of=as_of, slow_days=threshold)
    rows = []
    total_quantity = Decimal("0")
    total_value = Decimal("0")
    inventory_value = Decimal("0")
    inventory_items = 0
    for row in report["rows"]:
        # صف بلا مخزن مستبعد من إجمالي تقرير المخزون (رصيد مكرر) — لا يدخل
        # إجمالي هذا التقرير بدوره، وإلا اختلفت النسبة عن قيمة المخزون.
        if row.get("unassigned"):
            continue
        quantity = Decimal(row.get("quantity") or "0")
        value = Decimal(row.get("value_amount") or "0") if with_cost else Decimal("0")
        if quantity > 0:
            inventory_items += 1
        inventory_value += value
        if quantity <= 0:
            continue
        since = row.get("days_since_last_movement")
        if since is not None and since < threshold:
            continue
        bucket = (
            "never" if since is None else "upto_180" if since <= 180 else "upto_365" if since <= 365 else "over_365"
        )
        total_quantity += quantity
        total_value += value
        rows.append(
            {
                "product_id": row["product_id"],
                "product_name": row["product_name"],
                "sku": row["sku"],
                "branch_id": row["branch_id"],
                "branch_name": row["branch_name"],
                "warehouse_id": row["warehouse_id"],
                "warehouse_name": row["warehouse_name"],
                "quantity": str(quantity),
                "unit_cost": row["unit_cost"],
                "value": _money(value) if with_cost else None,
                "last_movement_date": row["last_movement_date"],
                "days_since_last_movement": since,
                "age_bucket": bucket,
            }
        )
    rows.sort(key=lambda r: (Decimal(r["value"] or "0"), r["product_name"]), reverse=True)
    bucket_labels = (
        ("never", "بلا حركة مسجّلة"),
        ("upto_180", "حتى 180 يومًا"),
        ("upto_365", "من 181 إلى 365 يومًا"),
        ("over_365", "أكثر من سنة"),
    )
    buckets = []
    for key, label in bucket_labels:
        bucket_rows = [r for r in rows if r["age_bucket"] == key]
        bucket_value = sum((Decimal(r["value"] or "0") for r in bucket_rows), Decimal("0"))
        buckets.append(
            {
                "key": key,
                "label_ar": label,
                "count": len(bucket_rows),
                "quantity": str(sum((Decimal(r["quantity"]) for r in bucket_rows), Decimal("0"))),
                "value": _money(bucket_value) if with_cost else None,
            }
        )
    share_pct = (
        str((total_value * Decimal("100") / inventory_value).quantize(CENT, rounding=ROUND_HALF_UP))
        if with_cost and inventory_value > 0
        else None
    )
    return {
        "company": company.id,
        "as_of": str(report["as_of"]) if report.get("as_of") else None,
        "branch_id": branch_id,
        "threshold_days": threshold,
        "rows": rows,
        "count": len(rows),
        "inventory_items": inventory_items,
        "total_quantity": str(total_quantity),
        "total_value": _money(total_value) if with_cost else None,
        "inventory_value": _money(inventory_value) if with_cost else None,
        "share_pct": share_pct,
        "buckets": buckets,
        "cost_basis_ar": "تكلفة طبقات التكلفة كما في تقرير المخزون — بلا تخفيض قيمة",
        "note_ar": (
            "الركود يُقاس بعدد الأيام منذ آخر حركة مخزون (أي نوع حركة) حتى تاريخ التقرير، "
            f"والحد المختار {threshold} يومًا. التقرير لا يُنشئ قيد تخفيض؛ المخصص قرار محاسبي."
        ),
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


def inventory_turnover_report(company, date_from, date_to, branch=None) -> dict:
    """دوران المخزون لكل صنف: تكلفة البضاعة المباعة ÷ متوسط قيمة المخزون.

    المصدران الموجودان، بلا حساب ثالث:
      * تكلفة البضاعة المباعة لكل صنف من `sales_by_product` (بنود
        الفواتير المرحّلة ناقص المرتجعات — نفس تكلفة البيع المرحّلة).
      * قيمة المخزون من تقييم `stock_ledger` في اليوم السابق لبداية
        الفترة وآخر يوم فيها، بنفس أساس تقرير المخزون بتاريخ.

    إجمالي الشركة يُقرأ من مكوّنات شاشة النسب (`_ratio_components`) — نفس
    المصدر — فيطابق معدل دوران المخزون المعروض هناك. مجموع الأصناف قد
    يختلف عن الإجمالي (حركات تخفيض/تلف على 5000 لا تخص بند بيع، وأصناف
    بلا مبيعات، وأرصدة بلا مخزن)؛ الفرق يُعلن في `reconciliation` برقمه
    ولا يُخفى ولا يُجبَر على التطابق.
    """
    _reset_control_codes()
    period_days = (date_to - date_from).days + 1
    if period_days <= 0:
        raise ValidationError("الفترة معكوسة: تاريخ النهاية قبل تاريخ البداية.")
    sales = sales_by_product(company, date_from, date_to, branch=branch)
    cogs_by_product = defaultdict(Decimal)
    units_by_product = defaultdict(Decimal)
    names = {}
    for row in sales["rows"]:
        product_id = row["product_id"]
        cogs_by_product[product_id] += Decimal(row["cogs"] or "0")
        units_by_product[product_id] += Decimal(row["quantity"] or "0")
        names[product_id] = (row["product_name"], row["sku"])
    opening_date = date_from - datetime.timedelta(days=1)
    opening = defaultdict(Decimal)
    closing = defaultdict(Decimal)
    for target, as_of in ((opening, opening_date), (closing, date_to)):
        ledger = stock_ledger(company, date_to=as_of, branch=branch, page_size=None, with_movements=False)
        for row in ledger["valuation"]:
            target[row["product_id"]] += Decimal(row["cost_value"] or "0")
    # أساس المتوسط: نفس قاعدة شاشة النسب — بلا رصيد افتتاحي لا يُقسم على
    # صفر نصف الفترة (يضخّم الدوران)، فيُقرأ رصيد آخر الفترة. وتُطبَّق
    # القاعدة على الصنف أيضًا: صنف أول شراء له داخل الفترة ليس متوسطه صفرًا
    # ونصفًا، بل رصيد آخر الفترة.
    # الصنف الذي ليس له بيع في الفترة لا يظهر في `sales_by_product`، فكان
    # كوده يخرج فارغًا ولا يُعرف صفه في التقرير. الاسم والكود يُقرآن من
    # الصنف نفسه لأي معرّف لم يأتِ من بنود البيع.
    missing = (set(opening) | set(closing) | set(cogs_by_product)) - set(names)
    if missing:
        for product_id, product_name, sku in Product.objects.filter(company=company, pk__in=missing).values_list(
            "pk", "name", "sku"
        ):
            names[product_id] = (product_name, sku)

    components = _ratio_components(company, date_from, date_to, branch=branch)
    averaging_used = components["averaging_used"]
    rows = []
    for product_id in sorted(set(cogs_by_product) | set(opening) | set(closing)):
        cogs = cogs_by_product.get(product_id, Decimal("0"))
        opening_value = opening.get(product_id, Decimal("0"))
        closing_value = closing.get(product_id, Decimal("0"))
        averaged = averaging_used and opening_value > 0
        average_value = (opening_value + closing_value) / 2 if averaged else closing_value
        turnover = _div(cogs, average_value) if cogs > 0 and average_value > 0 else None
        reason = None
        if turnover is None:
            if cogs <= 0:
                reason = "لا تكلفة مبيعات في الفترة — لا يُحسب دوران بلا بيع"
            else:
                reason = "لا متوسط مخزون موجب — لا يُحسب دوران على مخزون صفر"
        rows.append(
            {
                "product_id": product_id,
                "product_name": names.get(product_id, ("", ""))[0],
                "sku": names.get(product_id, ("", ""))[1],
                "quantity_sold": str(units_by_product.get(product_id, Decimal("0"))),
                "cogs": _money(cogs),
                "opening_value": _money(opening_value),
                "closing_value": _money(closing_value),
                "average_value": _money(average_value),
                "average_basis_ar": (
                    "متوسط أول وآخر الفترة" if averaged else "رصيد آخر الفترة (لا رصيد افتتاحي للصنف)"
                ),
                "turnover": _ratio_str(turnover),
                "days_on_hand": (
                    str((Decimal(period_days) / turnover).quantize(CENT, rounding=ROUND_HALF_UP)) if turnover else None
                ),
                "reason_ar": reason,
            }
        )
    rows.sort(key=lambda r: Decimal(r["cogs"]), reverse=True)
    item_cogs = sum((Decimal(r["cogs"]) for r in rows), Decimal("0"))
    item_average = sum((Decimal(r["average_value"]) for r in rows), Decimal("0"))
    item_turnover = _div(item_cogs, item_average)
    company_cogs = components["cogs"]
    company_average = components["average"]["inventory"]
    company_turnover = _div(company_cogs, company_average)
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "period_days": period_days,
        "rows": rows,
        "count": len(rows),
        "item_totals": {
            "cogs": _money(item_cogs),
            "average_inventory": _money(item_average),
            "turnover": _ratio_str(item_turnover),
            "days_on_hand": (
                str((Decimal(period_days) / item_turnover).quantize(CENT, rounding=ROUND_HALF_UP))
                if item_turnover
                else None
            ),
        },
        "company_totals": {
            "cogs": _money(company_cogs),
            "average_inventory": _money(company_average),
            "turnover": _ratio_str(company_turnover),
            "days_on_hand": (
                str((Decimal(period_days) / company_turnover).quantize(CENT, rounding=ROUND_HALF_UP))
                if company_turnover
                else None
            ),
        },
        "reconciliation": {
            "cogs_difference": _money(item_cogs - company_cogs),
            "average_inventory_difference": _money(item_average - company_average),
            "note_ar": (
                "إجمالي الشركة من شاشة النسب (نفس مكوّناتها): تكلفة البضاعة المباعة من قائمة الدخل "
                "ومتوسط المخزون من الميزانية. مجموع الأصناف يقرأ تكلفة بنود البيع ومرتجعاتها وقيمة "
                "المخزون المقيّمة بالطبقات؛ الفرق — إن وجد — سببه حركات على حساب التكلفة بلا بند بيع "
                "(تلف/تسويات/فروق تقييم) أو أرصدة بلا مخزن أو أصناف بلا طبقات."
            ),
        },
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


# ---------------------------------------------------------------------------
# رأس المال العامل ومقارنة فترة بفترة (P1).
# ---------------------------------------------------------------------------


def working_capital_report(company, as_of, branch=None, compare_as_of=None) -> dict:
    """رأس المال العامل كقائمة بنود — الأصول المتداولة ناقص الخصوم المتداولة.

    المصدر مكوّنات شاشة النسب (`_ratio_components`) نفسها: نفس التصنيف
    ونفس الأرقام، فرأس المال العامل هنا يطابق حقل `working_capital` في
    شاشة النسب حرفيًا، وسطور البنود تُبنى بالتصنيف ذاته لا بتصنيف ثانٍ.

    لماذا لا تُقرأ من أقسام الميزانية: الميزانية تُظهر «أصول/خصوم»
    مسطّحة إذا لم يحمل دليل الحسابات تصنيفًا صريحًا، فيخرج رأس المال
    العامل صفرًا بينما النسب تقرأ رقمًا حقيقيًا — رقمان لنفس البند.

    تاريخ المقارنة افتراضيًا نفس اليوم من السنة السابقة: قائمة بلا
    مقارنة تخفي الاتجاه.
    """
    _reset_control_codes()
    prior_as_of = compare_as_of if compare_as_of is not None else _replace_year(as_of, as_of.year - 1)
    # الربط يُقرأ مرة واحدة للنداءين — لا استعلام لكل فترة.
    codes = control_account_codes(company)
    current = _ratio_components(company, as_of, as_of, branch=branch, codes=codes)
    prior = _ratio_components(company, prior_as_of, prior_as_of, branch=branch, codes=codes)
    ca_total = current["closing"]["current_assets"]
    cl_total = current["closing"]["current_liabilities"]
    prior_ca_total = prior["closing"]["current_assets"]
    prior_cl_total = prior["closing"]["current_liabilities"]
    working_capital = ca_total - cl_total
    prior_working_capital = prior_ca_total - prior_cl_total
    prior_amounts = {
        row["code"]: row["amount"]
        for row in list(prior["current_asset_accounts"]) + list(prior["current_liability_accounts"])
    }
    rows = []
    for side, side_ar, accounts in (
        ("asset", "أصول متداولة", current["current_asset_accounts"]),
        ("liability", "خصوم متداولة", current["current_liability_accounts"]),
    ):
        for account in accounts:
            amount = account["amount"]
            prior_amount = prior_amounts.get(account["code"], Decimal("0"))
            rows.append(
                {
                    "side": side,
                    "side_ar": side_ar,
                    "code": account["code"],
                    "name": account["name"],
                    "level": 0,
                    "amount": _money(amount),
                    "prior_amount": _money(prior_amount),
                    "change": _money(amount - prior_amount),
                }
            )
    return {
        "company": company.id,
        "as_of": str(as_of),
        "compare_as_of": str(prior_as_of),
        "current_assets": _money(ca_total),
        "current_liabilities": _money(cl_total),
        "working_capital": _money(working_capital),
        "prior_current_assets": _money(prior_ca_total),
        "prior_current_liabilities": _money(prior_cl_total),
        "prior_working_capital": _money(prior_working_capital),
        "change": _money(working_capital - prior_working_capital),
        # نسبة التداول من نفس الرقمين (لا تصنيف جديد)؛ النسبة السريعة
        # تحتاج استبعاد المخزون ومكانها شاشة النسب.
        "current_ratio": _ratio_str(_div(ca_total, cl_total)),
        "prior_current_ratio": _ratio_str(_div(prior_ca_total, prior_cl_total)),
        "current_assets_label_ar": "أصول متداولة",
        "current_liabilities_label_ar": "خصوم متداولة",
        "rows": rows,
        "note_ar": (
            "رأس المال العامل = الأصول المتداولة − الخصوم المتداولة في تاريخ التقرير، "
            "بتصنيف شاشة النسب نفسه (نوع الحساب والتصنيف الصريح). البنود الحسابية "
            "بأرصدتها، والإجماليات من مكوّنات النسب. النسبة السريعة في شاشة النسب."
        ),
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


_PERIOD_COMPARISON_KEYS = (
    ("activity_revenue", "إيراد النشاط"),
    ("cogs", "تكلفة البضاعة المباعة"),
    ("project_costs", "تكاليف مباشرة (مشاريع وخدمات مشتراة)"),
    ("other_revenue", "إيرادات أخرى"),
    ("standard_cost_variance", "فروق التكلفة المعيارية"),
    ("stock_difference", "فروق المخزون"),
    ("selling_expenses", "مصروفات بيعية وتوزيعية"),
    ("admin_expenses", "مصروفات إدارية وعمومية"),
    ("depreciation_expense", "الإهلاك"),
    ("misc_expenses", "مصروفات أخرى"),
    ("other_expenses", "إجمالي المصروفات التشغيلية"),
    ("gross_profit", "مجمل الربح"),
    ("net_income", "صافي الربح"),
)


def period_comparison(company, period_a_from, period_a_to, period_b_from, period_b_to, branch=None) -> dict:
    """مقارنة فترة بفترة — قائمة الدخل لفترتين بأي طول، بالفرق ونسبة التغير.

    الفترة (أ) هي المعروضة، والفترة (ب) هي أساس المقارنة. المصدر
    `income_statement` للفترتين — نفس أرقام قائمة الدخل، لا حساب موازٍ.

    نسبة التغير لا تُحسب على أساس صفر (لا معنى لها) ولا على أساس سالب
    بالإشارة المقلوبة: تُقسم على القيمة المطلقة للأساس ويُعلن السبب عند
    غياب النسبة. فرق الفترة يظهر دائمًا بالمبلغ حتى لو غابت النسبة.
    """
    current = income_statement(company, period_a_from, period_a_to, branch=branch)
    prior = income_statement(company, period_b_from, period_b_to, branch=branch)

    def _change(amount_a, amount_b):
        diff = amount_a - amount_b
        pct = None
        note = None
        if amount_b == 0:
            note = "لا نسبة تغير: أساس المقارنة صفر"
        else:
            pct = str((diff * Decimal("100") / abs(amount_b)).quantize(CENT, rounding=ROUND_HALF_UP))
        return diff, pct, note

    summary = []
    for key, label in _PERIOD_COMPARISON_KEYS:
        amount_a = Decimal(current.get(key) or "0")
        amount_b = Decimal(prior.get(key) or "0")
        diff, pct, note = _change(amount_a, amount_b)
        summary.append(
            {
                "key": key,
                "label_ar": label,
                "period_a": _money(amount_a),
                "period_b": _money(amount_b),
                "change": _money(diff),
                "change_pct": pct,
                "note_ar": note,
            }
        )

    def _lines(sheet):
        found = {}
        for section in sheet.get("sections") or []:
            for line in section.get("lines") or []:
                found[(section["key"], line["code"])] = {
                    "section_key": section["key"],
                    "section_label": section["label"],
                    "code": line["code"],
                    "name": line["name"],
                    "amount": Decimal(line["balance"]),
                }
        return found

    lines_a = _lines(current)
    lines_b = _lines(prior)
    detail = []
    for key in sorted(set(lines_a) | set(lines_b), key=lambda item: (item[0], item[1])):
        row_a = lines_a.get(key) or {}
        row_b = lines_b.get(key) or {}
        amount_a = row_a.get("amount", Decimal("0"))
        amount_b = row_b.get("amount", Decimal("0"))
        if amount_a == 0 and amount_b == 0:
            continue
        diff, pct, note = _change(amount_a, amount_b)
        source = row_a or row_b
        detail.append(
            {
                "section_key": source["section_key"],
                "section_label": source["section_label"],
                "code": source["code"],
                "name": source["name"],
                "period_a": _money(amount_a),
                "period_b": _money(amount_b),
                "change": _money(diff),
                "change_pct": pct,
                "note_ar": note,
            }
        )
    days_a = (period_a_to - period_a_from).days + 1
    days_b = (period_b_to - period_b_from).days + 1
    return {
        "company": company.id,
        "period_a": {"from": str(period_a_from), "to": str(period_a_to), "days": days_a},
        "period_b": {"from": str(period_b_from), "to": str(period_b_to), "days": days_b},
        "summary": summary,
        "rows": detail,
        "note_ar": (
            "البنود من قائمة الدخل نفسها للفترتين. نسبة التغير تُقسم على القيمة المطلقة "
            "لأساس المقارنة؛ وعند أساس صفر يظهر الفرق بالمبلغ بلا نسبة. سطور الحسابات "
            "تشمل الحسابات الأب بأرصدة أبنائها، فالمجاميع تُقرأ من ملخص البنود لا بجمع السطور."
        ),
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


# ---------------------------------------------------------------------------
# كشف حساب مريض وربحية كل المشاريع (P1).
# ---------------------------------------------------------------------------


def _active_medical_invoices(company, *, patient=None, as_of=None, branch=None):
    """فواتير الزيارة الفعّالة حتى تاريخ — نفس قاعدة أعمار ذمم المرضى.

    الفاتورة المعكوسة لاحقًا كانت فعّالة قبل عكسها: تُقرأ بتاريخها لا
    تُحذف من تاريخ سابق لعكسها.
    """
    from accounting.services import entry_active_as_of
    from medical.models import VisitInvoice

    queryset = (
        VisitInvoice.objects.filter(
            company=company,
            status__in=(VisitInvoice.Status.POSTED, VisitInvoice.Status.REVERSED),
            **({"branch": branch} if branch is not None else {}),
            **({"visit__patient": patient} if patient is not None else {}),
        )
        .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
        .select_related("visit__patient", "journal_entry")
        .order_by("invoice_date", "id")
    )
    if as_of is not None:
        queryset = queryset.filter(invoice_date__lte=as_of)
    candidates = list(queryset)
    flips = journal_reversal_flips([inv.journal_entry_id for inv in candidates])
    active = []
    for invoice in candidates:
        if as_of is None or entry_active_as_of(
            invoice.journal_entry_id,
            flips,
            as_of,
            entry_status=invoice.journal_entry.status if invoice.journal_entry_id else None,
        ):
            active.append(invoice)
    return active


def _active_visit_payments(company, *, invoices, as_of=None):
    """تحصيلات الزيارات الفعّالة (مريض أو تأمين) على الفواتير المعطاة."""
    from accounting.services import entry_active_as_of
    from medical.models import VisitPayment

    queryset = VisitPayment.objects.filter(
        invoice__in=invoices,
        status__in=(VisitPayment.Status.POSTED, VisitPayment.Status.REVERSED),
    ).select_related("treasury_transaction__journal_entry")
    if as_of is not None:
        queryset = queryset.filter(payment_date__lte=as_of)
    candidates = list(queryset)
    flips = journal_reversal_flips(
        [pay.treasury_transaction.journal_entry_id if pay.treasury_transaction_id else None for pay in candidates]
    )
    active = []
    for payment in candidates:
        entry = payment.treasury_transaction.journal_entry if payment.treasury_transaction_id else None
        if as_of is None or entry_active_as_of(
            entry.pk if entry else None,
            flips,
            as_of,
            entry_status=entry.status if entry else None,
        ):
            active.append(payment)
    return active


def patient_statement(company, patient, date_from, date_to, branch=None) -> dict:
    """كشف حساب مريض — كل الزيارات المفوترة والتحصيلات والرصيد الجاري.

    الحركة على حصة المريض وحدها: حصة التأمين ذمة على شركة التأمين لا
    على المريض، وتُعرض في عمود منفصل للعلم ولا تدخل الرصيد. المصدر
    فواتير الزيارة المرحّلة (حصة المريض) وتحصيلات المريض المرحّلة، بنفس
    قاعدة الفعّالية المستخدمة في أعمار ذمم المرضى (عكس لاحق لا يمحو
    حركة سابقة).

    الرصيد الافتتاحي = كل ما قبل بداية الفترة. والرصيد الختامي يُطابق
    أعمار ذمم المرضى في تاريخ النهاية: مستحق − دفعات مقدمة = صافي الكشف.
    """
    invoices = _active_medical_invoices(company, patient=patient, as_of=date_to, branch=branch)
    payments = _active_visit_payments(company, invoices=invoices, as_of=date_to)
    patient_payments = [pay for pay in payments if pay.kind == "PATIENT"]
    opening = Decimal("0")
    rows = []
    total_charged = Decimal("0")
    total_paid = Decimal("0")
    insurance_total = Decimal("0")
    visits = set()
    for invoice in invoices:
        # بند ٤٧: الكشف بالأساسي (نفس قاعدة أعمار الذمم التي يُطابَق معها
        # الرصيد الختامي)، وحصة التأمين للعلم بالأساسي أيضًا.
        charge = invoice.base_patient_share
        if invoice.invoice_date < date_from:
            opening += charge
            continue
        total_charged += charge
        insurance_total += invoice.base_insurance_share
        visits.add(invoice.visit_id)
        rows.append(
            {
                "date": str(invoice.invoice_date),
                "kind": "invoice",
                "kind_ar": "فاتورة زيارة",
                "reference": invoice.number or f"#{invoice.pk}",
                "description": f"زيارة {invoice.visit.number or invoice.visit_id}",
                "debit": _money(charge),
                "credit": "0.00",
                "insurance_share": _money(invoice.base_insurance_share),
            }
        )
    for payment in patient_payments:
        # بند ٤٧: المبلغ اللي دخل الخزينة فعليًا (بالأساسي) لا عملة الفاتورة.
        amount = payment.base_amount if payment.base_amount is not None else (payment.amount or Decimal("0"))
        if payment.payment_date < date_from:
            opening -= amount
            continue
        total_paid += amount
        rows.append(
            {
                "date": str(payment.payment_date),
                "kind": "payment",
                "kind_ar": "تحصيل من المريض",
                "reference": f"#{payment.pk}",
                "description": f"سداد على فاتورة {payment.invoice.number or payment.invoice_id}",
                "debit": "0.00",
                "credit": _money(amount),
                "insurance_share": "0.00",
            }
        )
    rows.sort(key=lambda row: (row["date"], 0 if row["kind"] == "invoice" else 1, row["reference"]))
    running = opening
    for row in rows:
        running += Decimal(row["debit"]) - Decimal(row["credit"])
        row["balance"] = _money(running)
    closing = opening + total_charged - total_paid
    # مطابقة أعمار الذمم: نفس الرقم من تقرير آخر (مستحق ودفعات مقدمة).
    aging = medical_receivables_aging(company, date_to, branch=branch)
    aging_row = next((row for row in aging["patients"] if row["partner_id"] == patient.pk), None)
    aging_due = Decimal(aging_row["total"]) if aging_row else Decimal("0")
    aging_advances = Decimal(aging_row["advances"]) if aging_row else Decimal("0")
    return {
        "company": company.id,
        "patient_id": patient.pk,
        "patient_name": patient.name,
        "patient_phone": patient.phone,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "opening_balance": _money(opening),
        "total_charged": _money(total_charged),
        "total_paid": _money(total_paid),
        "closing_balance": _money(closing),
        "insurance_share_total": _money(insurance_total),
        "visit_count": len(visits),
        "rows": rows,
        "reconciliation": {
            "aging_due": _money(aging_due),
            "aging_advances": _money(aging_advances),
            "aging_net": _money(aging_due - aging_advances),
            "difference": _money(closing - (aging_due - aging_advances)),
            "note_ar": (
                "مطابقة مع تقرير أعمار ذمم المرضى في تاريخ النهاية: المستحق ناقص الدفعات المقدمة. "
                "أي فرق يعني حركة على حصة المريض لم تدخل أحد التقريرين."
            ),
        },
        "note_ar": (
            "الحركة على حصة المريض وحدها؛ حصة التأمين ذمة على شركة التأمين وتظهر في عمود "
            "منفصل بلا أثر على الرصيد. المستندات بنفس قاعدة الفعّالية في أعمار الذمم."
        ),
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


def project_profitability_report(company, date_to=None, branch=None, project=None) -> dict:
    """ربحية كل المشاريع في تقرير واحد — تقرير تكلفة المشروع لكل مشروع.

    لا حساب موازٍ: كل صف هو `project_cost_report` نفسه (نفس الإيراد
    والتكاليف والهامش وEAC)، مرتبًا بالربح. الأساس تراكمي من بداية
    المشروع حتى `date_to` (تاريخ قطع)، لا ربح فترة — تقرير تكلفة
    المشروع لا يقرأ من تاريخ، وإضافة فترة هنا كانت ستكرر منطقًا ثانيًا.
    """
    from contracting.models import Project
    from contracting.services import project_cost_report

    projects = Project.objects.filter(company=company).select_related("client")
    if branch is not None:
        projects = projects.filter(branch=branch)
    # فلتر مشروع واحد: الشاشة دي بقت المالك الوحيد لتقرير تكلفة/ربحية
    # المشروع (٢٧/١٢) بعد ما اتشالت شاشة «تقارير تكلفة المشاريع» — نفس
    # الدالة `project_cost_report` بتُنادى لكل مشروع، فالرقم واحد.
    if project is not None:
        projects = projects.filter(pk=project)
    rows = []
    for project in projects.order_by("name"):
        report = project_cost_report(project, date_to=date_to)
        rows.append(
            {
                "project_id": project.pk,
                "project_name": project.name,
                "client_name": project.client.name if project.client_id else "",
                "status": project.status,
                # الأرقام نصوص مالية موحّدة: تقرير تكلفة المشروع يُرجع
                # بعضها Decimal، وDecimal في JSON يخرج رقمًا لا نصًا
                # منسقًا كما في بقية التقارير.
                "budget": _money(report["budget"]),
                "contract_value": _money(report["contract_value"]),
                "revenue": _money(report["revenue"]),
                "total_cost": _money(report["total_cost"]),
                "gross_profit": _money(report["gross_profit"]),
                "profit_after_adjustments": _money(report["profit_after_adjustments"]),
                "margin_pct": _money(report["margin_pct"]),
                "billed_pct": _money(report["billed_pct"]),
                "outstanding": _money(report["outstanding"]),
                "estimate_at_completion": _money(report["estimate_at_completion"]),
                "forecast_variance": _money(report["forecast_variance"]),
                "over_budget": report["over_budget"],
            }
        )
    rows.sort(key=lambda row: Decimal(row["gross_profit"]), reverse=True)
    totals = {
        "contract_value": sum((Decimal(r["contract_value"]) for r in rows), Decimal("0")),
        "revenue": sum((Decimal(r["revenue"]) for r in rows), Decimal("0")),
        "total_cost": sum((Decimal(r["total_cost"]) for r in rows), Decimal("0")),
        "gross_profit": sum((Decimal(r["gross_profit"]) for r in rows), Decimal("0")),
        "outstanding": sum((Decimal(r["outstanding"]) for r in rows), Decimal("0")),
        "estimate_at_completion": sum((Decimal(r["estimate_at_completion"]) for r in rows), Decimal("0")),
    }
    return {
        "company": company.id,
        "date_to": str(date_to) if date_to is not None else None,
        "count": len(rows),
        "rows": rows,
        "totals": {key: _money(value) for key, value in totals.items()},
        "total_margin_pct": _money(
            totals["gross_profit"] * Decimal("100") / totals["revenue"] if totals["revenue"] > 0 else Decimal("0")
        ),
        "loss_projects": sum(1 for row in rows if Decimal(row["gross_profit"]) < 0),
        "over_budget_projects": sum(1 for row in rows if row["over_budget"]),
        "basis_ar": (
            "تراكمي من بداية كل مشروع حتى تاريخ التقرير — الإيراد المستخلصات المعتمدة، "
            "والتكلفة المواد والمصروف المباشر ومقاول الباطن والعمالة والمعدات وإتلاف المواد."
        ),
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


def dashboard_summary(company, branch=None, as_of=None) -> dict:
    """ملخص لوحة التحكم — أعداد وإجماليات فقط، بلا تحميل قوائم كاملة.

    كانت اللوحة تحمّل قوائم المنتجات والعملاء وفواتير البيع كاملةً
    (ومواعيد المرضى وفواتير الزيارات والمستخلصات) ثم تعدّ وتفلتر
    في المتصفح — فيبطئ مع عشرات آلاف السجلات ويستهلك الذاكرة.
    هنا تُحسب كل الأرقام على الخادم بتجميعات SQL، وتُرجع الواجهة
    الأرقام الجاهزة فقط.

    branch: فرع واحد فقط — كل الأرقام المُصفّاة بفرع (ميزان، قائمة
    دخل، أعمار، مبيعات، مخزون، خزينة، فواتير زيارات، مواعيد عبر
    فرع الطبيب) تتفق على الفرع نفسه؛ None تعني كل الفروع.
    استثناء موثّق: عدد المنتجات/العملاء على مستوى الشركة (لا فرع
    لهما في النموذج). مستخلصات المقاولات تتبع فرع مشروعها
    (Project.branch)؛ مشروع بلا فرع يظهر في «كل الفروع» فقط —
    نفس سياسة القيود بلا فرع (افتتاحي عام/قيود قديمة).
    """
    _reset_control_codes()
    from contracting.models import ProgressBilling
    from contracting.services import billing_outstanding
    from medical.models import Appointment, VisitInvoice
    from modules.services import get_active_modules

    # قطع تاريخي: قيد يدوي مستقبلي كان يدخل اللوحة والخزينة ولا يدخل
    # ميزانية as_of. as_of يثبّت كل مؤشرات اللوحة على تاريخه.
    today = as_of or clock_today()
    month_start = today.replace(day=1)
    bfilter = {"branch": branch} if branch is not None else {}
    active = {m.code for m in get_active_modules(company)}

    # لوحة التحكم: «من البداية حتى اليوم» تُقرأ من الأرصدة الشهرية المخزّنة.
    tb = trial_balance(company, date_to=today, branch=branch, prefer_stored_history=True)
    # أكواد حسابات الفئات/الأصناف مرة واحدة للقائمة والرسم: تمريرها يمنع
    # استعلامين مكرّرين (وإلا ارتفع عدد استعلامات اللوحة — وهو محروس بتست).
    product_codes = _product_account_codes(company)
    today_stmt = income_statement(company, today, today, branch=branch, product_codes=product_codes)
    # نطاق الرسم (آخر ٦ أشهر) يُجمَّع مرة واحدة، ومنه يأتي إيراد ومصروف
    # الشهر الحالي أيضًا بدل استدعاء قائمة دخل ثانية.
    window_start = _six_month_window_start(today)
    monthly = monthly_income_totals(company, window_start, today, branch=branch, product_codes=product_codes)
    aging = ar_aging(company, today, branch=branch)
    stock = stock_report(company, branch_id=branch.pk if branch else None, as_of=today)
    top = sales_by_product(company, month_start, today, branch=branch)
    today_sales = sales_by_period(company, today, today, group="day", branch=branch)

    # الرسم الشهري: آخر 6 أشهر (5 كاملة + الحالي حتى اليوم).
    ar_months = [
        "يناير",
        "فبراير",
        "مارس",
        "أبريل",
        "مايو",
        "يونيو",
        "يوليو",
        "أغسطس",
        "سبتمبر",
        "أكتوبر",
        "نوفمبر",
        "ديسمبر",
    ]
    chart = []
    for i in range(5, -1, -1):
        first = datetime.date(today.year, today.month, 1)
        y, m = first.year, first.month - i
        while m <= 0:
            m += 12
            y -= 1
        key = f"{y}-{m:02d}"
        month_values = _current_month(monthly, datetime.date(y, m, 1))
        # الرسم بإيراد النشاط وحده؛ الإيراد الآخر بند منفصل لا يرفع أعمدة
        # النشاط — وإلا عاد نفس عيب المؤشر إلى الرسم.
        chart.append(
            {
                "key": key,
                "label": f"{ar_months[m - 1]} {y}",
                "revenue": _money(month_values["activity_revenue"]),
                "other_revenue": _money(month_values["other_revenue"]),
                "expenses": _money(month_values["expenses"]),
            }
        )

    # إجمالي الخزينة = الحسابات النشطة فقط؛ حساب معطَّل برصيد قديم
    # لا يضخّم مؤشر اللوحة.
    from treasury.services import treasury_balance_as_of

    treasury_total = sum(
        (
            Decimal(treasury_balance_as_of(a, today))
            for a in TreasuryAccount.objects.filter(company=company, is_active=True, **bfilter)
        ),
        Decimal("0"),
    )

    medical_today = None
    if "medical" in active:
        appts = Appointment.objects.filter(
            company=company,
            appointment_date__date=today,
            **({"doctor__branch": branch} if branch is not None else {}),
        ).exclude(status="CANCELLED")
        # إيراد زيارات اليوم = الإيراد المحاسبي الفعلي (سطور الفاتورة
        # المرحّلة على 4310) لا إجمالي الفاتورة: الضريبة التزام على
        # 2100، والبنود المرنة على حساباتها المقابلة، فلا يدخل أيٌّ
        # منهما المؤشر. الفاتورة التي عُكس قيدها مباشرة لا تُحتسب.
        visit_rev = sum(
            (
                Decimal(v.total_amount) - Decimal(v.adjustments_total) - Decimal(v.tax_total)
                for v in VisitInvoice.objects.filter(
                    company=company, invoice_date=today, status="POSTED", **bfilter
                ).filter(effective_linked_journal_q("journal_entry"))
            ),
            Decimal("0"),
        )
        medical_today = {"appointments": appts.count(), "visit_revenue": _money(visit_rev)}

    contracting_month = None
    if "contracting" in active:
        billings = list(
            ProgressBilling.objects.filter(
                company=company,
                billing_date__gte=month_start,
                billing_date__lte=today,
                **({"project__branch": branch} if branch is not None else {}),
            )
        )
        month_total = sum(
            (Decimal(b.amount) for b in billings if b.status in ("SUBMITTED", "APPROVED", "PAID")),
            Decimal("0"),
        )
        # المفتوح المعتمد وحده ذمة على العميل؛ المقدَّم غير المعتمد
        # (SUBMITTED) لم يرحّل شيئًا بعد، وجمعه مع المعتمد كان يعرض
        # 100,000 لمقدم 80,000 + معتمد 20,000. يُفصل في حقل وحده.
        open_billings = [b for b in billings if b.status == "APPROVED"]
        open_total = sum((billing_outstanding(b) for b in open_billings), Decimal("0"))
        open_count = sum(1 for b in open_billings if billing_outstanding(b) > 0)
        submitted_total = sum((Decimal(b.amount) for b in billings if b.status == "SUBMITTED"), Decimal("0"))
        # المقدمات المستلمة ليست مستخلصات معتمدة: تُفصل برقمها بدل أن
        # تُجمع في رقم واحد يبدو إيرادًا منفذًا.
        from contracting.models import ContractAdvance

        advances_qs = ContractAdvance.objects.filter(
            company=company,
            status="POSTED",
            advance_date__gte=month_start,
            advance_date__lte=today,
        )
        if branch is not None:
            advances_qs = advances_qs.filter(branch=branch)
        advances_total = advances_qs.aggregate(total=Sum("amount"))["total"] or Decimal("0")
        contracting_month = {
            "billings": _money(month_total),
            "advances_received": _money(advances_total),
            "open_amount": _money(open_total),
            "open_count": open_count,
            "submitted_amount": _money(submitted_total),
        }

    today_sales_total = Decimal(today_sales["total"])
    today_sales_count = sum(Decimal(r["count"]) for r in today_sales["rows"])
    return {
        "company": company.id,
        "branch_id": branch.pk if branch else None,
        "counts": {
            "products": Product.objects.filter(company=company).count(),
            "customers": Customer.objects.filter(company=company).count(),
            # عدّاد الفواتير = المرحّلة فقط؛ المسودة والمعكوسة ليست
            # فواتير فعلية فلا تدخل المؤشر.
            "invoices": SalesInvoice.objects.filter(
                company=company, status=SalesInvoice.Status.POSTED, invoice_date__lte=today, **bfilter
            ).count(),
        },
        "treasury_total": _money(treasury_total),
        "trial_balance_totals": {
            "debit": _money(tb["totals"]["debit"]),
            "credit": _money(tb["totals"]["credit"]),
        },
        "today_revenue": _money(today_stmt["revenue"]),
        # مؤشر «إيراد الشهر» = إيراد النشاط وحده. جمعه مع فائض الجرد
        # (4200 إيراد آخر) كان يجعله أعلى من إيراد قائمة الدخل بنفس الفائض.
        "month_revenue": _money(_current_month(monthly, today)["activity_revenue"]),
        # الإيراد الآخر بند منفصل، فلا يضيع رقم ولا يختلط بالنشاط.
        "month_other_revenue": _money(_current_month(monthly, today)["other_revenue"]),
        "month_expenses": _money(_current_month(monthly, today)["expenses"]),
        # الصافي = نشاط + آخر − مصروفات = صافي قائمة الدخل بالقرش.
        "month_net": _money(_current_month(monthly, today)["revenue"] - _current_month(monthly, today)["expenses"]),
        # ذمم اللوحة صافية بعد مقدمات/فائض العملاء كصافي الأعمار
        # والدفتر؛ الإجمالي قبل المقدمات كان يضخّم المؤشر بمقدارها.
        # الإجمالي قبل المقدمات محفوظ في ar_gross_total وحده.
        "ar_total": _money(aging["net_total"]),
        "ar_gross_total": _money(aging["total"]),
        "ar_net_total": _money(aging.get("net_total") or aging["total"]),
        "ar_advances": _money(aging.get("advances") or "0"),
        "as_of": str(today),
        "ar_buckets": aging["buckets"],
        "chart": chart,
        "active": {
            "retail": "retail" in active,
            "medical": "medical" in active,
            "contracting": "contracting" in active,
        },
        "top_products": top["rows"][:5],
        "low_stock": [r for r in stock["rows"] if r["low_stock"]],
        "today_retail_sales": {
            "total": _money(today_sales_total),
            "count": int(today_sales_count),
        },
        "medical_today": medical_today,
        "contracting_month": contracting_month,
    }


# ---------------------------------------------------------------------------
# المرحلة 7 — القوائم المالية بسنة المقارنة + النسب المالية (من النواة).
#
# القاعدة نفسها: كل رقم مصدره قيد مرحّل فقط (POSTED)؛ قيد المسودة لا يؤثر
# في أي رقم هنا. المقارنة = نفس الفترة/التاريخ في سنة المقارنة.
# ---------------------------------------------------------------------------

ZERO = Decimal("0")
FOUR_PLACES = Decimal("0.0001")


def _shift_years(d, years):
    """نفس التاريخ بعدد سنوات (٢٩ فبراير ← ٢٨ فبراير في سنة غير كبيسة)."""
    if d is None or not years:
        return d
    try:
        return d.replace(year=d.year + years)
    except ValueError:
        return d.replace(year=d.year + years, day=28)


def _month_end(day):
    """آخر يوم في شهر التاريخ المعطى — حدّ الشهر التقويمي."""
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _prior_period(company, date_from, date_to, compare_year=None, compare=None):
    """مدى الفترة المقارنة: السنة المالية السابقة الفعلية، وإلا نفس الفترة سنة أقدم.

    `compare="previous"`: الفترة السابقة **مباشرة** بنفس عدد الأيام (شهر
    مقابل الشهر السابق، أو ربع مقابل الربع السابق) — مقارنة الاتجاه
    القريب، لا مقارنة موسمية بسنة كاملة.

    استبدال السنة على طرفي المدى (`_replace_year`) كان يفترض سنة ميلادية:
    لمدى ١/٧/٢٠٢٦-٣٠/٦/٢٠٢٧ يعطي ١/٧/٢٠٢٥-٣٠/٦/٢٠٢٥ — مدى مقلوبًا، فتُقارن
    سنة كاملة بشهرين. القاعدة الآن:
    - إن كانت الفترة المطلوبة سنة مالية كاملة، فالمقارنة على حدود السنة
      المالية السابقة نفسها كما هي في قاعدة البيانات (وقد تكون أقصر من ١٢
      شهرًا في سنة انتقالية).
    - وإلا فالمقارنة على نفس الفترة مزاحة بعدد سنوات = compare_year - سنة
      البداية (سنة واحدة للخلف إن لم تُحدَّد)، فيبقى الطول والشهور كما هي.
    """
    from core.models import FiscalYear

    if compare == "previous" and date_from is not None and date_to is not None:
        # شهر تقويمي كامل ← الشهر التقويمي السابق كامل (فبراير ← ١–٣١ يناير).
        # المحاسب يقارن شهرًا بشهر؛ حساب «نفس عدد الأيام» كان يبدأ من ٤ يناير
        # فيُظهر فرقًا وهميًا في القوائم لمجرد أن فبراير أقصر.
        if date_from.day == 1 and date_to == _month_end(date_from):
            prior_to = date_from - datetime.timedelta(days=1)
            return prior_to.replace(day=1), prior_to
        # أي فترة أخرى (أسبوع، ربع، من تاريخ لتاريخ): نفس عدد الأيام مباشرة.
        length = (date_to - date_from).days + 1
        prior_to = date_from - datetime.timedelta(days=1)
        return prior_to - datetime.timedelta(days=length - 1), prior_to
    if date_from is not None and date_to is not None and getattr(company, "pk", None):
        fiscal_year = (
            FiscalYear.objects.filter(company_id=company.pk, start_date=date_from, end_date=date_to)
            .order_by("-start_date")
            .first()
        )
        if fiscal_year is not None:
            previous = (
                FiscalYear.objects.filter(company_id=company.pk, end_date__lt=fiscal_year.start_date)
                .order_by("-start_date")
                .first()
            )
            if previous is not None and (compare_year is None or compare_year == previous.start_date.year):
                return previous.start_date, previous.end_date
    if date_from is None:
        return None, None
    shift = -1 if compare_year is None else compare_year - date_from.year
    return _shift_years(date_from, shift), _shift_years(date_to, shift)


def _replace_year(d, year):
    """التاريخ نفسه في سنة أخرى (29 فبراير ← 28 فبراير في سنة غير كبيسة)."""
    try:
        return d.replace(year=year)
    except ValueError:
        return d.replace(year=year, day=28)


def _cmp(current, prior):
    """مقارنة سطر: الحالي + السابق + الفرق + نسبة التغير (None إن كان السابق صفرًا)."""
    current = Decimal(current)
    prior = Decimal(prior)
    variance = (current - prior).quantize(CENT, rounding=ROUND_HALF_UP)
    if prior <= ZERO:
        # أساس غير موجب: النسبة عليه بلا معنى. تحسّن من -100,000 إلى
        # +50,000 كان يعرض -150% — أي أن التحسّن يبدو انهيارًا. الفرق
        # يبقى معروضًا، والنسبة تُترك فارغة (None) كما كانت عند الصفر.
        change_pct = None
    else:
        change_pct = str(((variance / prior) * Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP))
    return {
        "current": _money(current),
        "prior": _money(prior),
        "variance": _money(variance),
        "change_pct": change_pct,
    }


def _change_pct_note(comparison):
    """ملاحظة على مستوى المقارنة: أي بند بلا نسبة تغير ولماذا.

    خانة النسبة الفارغة تُقرأ «مفيش تغير» أو «بيانات ناقصة» — والحقيقة أن
    أساس المقارنة صفر أو سالب، فالنسبة عليه بلا معنى والفرق وحده هو المعنى.
    الملاحظة تذكر البنود وأساسها، ولا تظهر إن كانت كل النسب محسوبة.
    """
    suppressed = [
        f"{key} (الأساس {row['prior']})"
        for key, row in comparison.items()
        if row.get("change_pct") is None and Decimal(row["prior"]) <= ZERO
    ]
    if not suppressed:
        return None
    return "بنود بلا نسبة تغير لأن أساسها صفر أو سالب — الفرق معروض، والنسبة عليه بلا معنى: " + "، ".join(suppressed)


def _balance_map(company, date_from=None, date_to=None, branch=None):
    """رصيد موقَّع لكل حساب (موجب دائمًا في اتجاه طبيعة الحساب):
    الأصول/المصروفات = مدين − دائن، الخصوم/حقوق الملكية/الإيرادات = دائن − مدين."""
    rows = trial_balance(company, date_from=date_from, date_to=date_to, branch=branch)["rows"]
    out = {}
    for row in rows:
        signed = Decimal(row["balance"])
        if row["kind"] in ("liability", "equity", "revenue"):
            signed = -signed
        out[row["code"]] = signed.quantize(CENT, rounding=ROUND_HALF_UP)
    return out


def _sum_codes(balances, codes):
    return sum((balances.get(code, ZERO) for code in codes), ZERO).quantize(CENT, rounding=ROUND_HALF_UP)


def _six_month_window_start(today):
    """أول يوم في الشهر قبل خمسة أشهر من الشهر الحالي."""
    y, m = today.year, today.month - 5
    while m <= 0:
        m += 12
        y -= 1
    return datetime.date(y, m, 1)


def _current_month(monthly, today):
    return monthly.get(
        today.strftime("%Y-%m"),
        {"revenue": ZERO, "activity_revenue": ZERO, "other_revenue": ZERO, "expenses": ZERO},
    )


def _monthly_totals_from_stored(company, start_date, end_date):
    """صفوف (شهر، نوع، كود) من الأرصدة الشهرية المخزّنة — أو None إن لم
    تصلح (قيود إقفال في النطاق، أو شهر كامل فيه حركة بلا صفوف مخزّنة).

    التجميع بكود الحساب لا بالنوع وحده: إيراد النشاط والإيراد الآخر
    يُفصلان بعد التجميع، وعدد الاستعلامات كما هو (استعلام واحد للنطاق).

    الشهور الجزئية على طرفي النطاق (تاريخ بداية ليس أول الشهر، أو نهاية
    داخل الشهر) تُحسب حيًّا من سطورها وحدها: الأرصدة المخزّنة للشهر كله،
    فاستخدامها لشهر جزئي يضخّم الرقم بأيام لم تُطلب (كشفه قياس لوحة
    بتاريخ ١٥/١١: إيراد الشهر ٢٫٨٤ مليون بدل ١٫٤٠)."""
    import calendar

    from django.db.models import Sum

    from accounting.models import AccountPeriodBalance, JournalEntry

    if not start_date or not end_date or start_date > end_date:
        return None
    if JournalEntry.objects.filter(
        company=company,
        source_type="closing",
        entry_date__gte=start_date,
        entry_date__lte=end_date,
    ).exists():
        return None
    months = []
    year, month = start_date.year, start_date.month
    while (year, month) <= (end_date.year, end_date.month):
        months.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    complete, partial = [], []
    for year, month in months:
        first = datetime.date(year, month, 1)
        last = datetime.date(year, month, calendar.monthrange(year, month)[1])
        if first >= start_date and last <= end_date:
            complete.append((year, month))
        else:
            partial.append((first, last))
    rows = []
    if complete:
        month_filter = Q()
        for year, month in complete:
            month_filter |= Q(year=year, month=month)
        stored = list(
            AccountPeriodBalance.objects.filter(company=company)
            .filter(month_filter)
            .values("year", "month", "account__kind", "account__code")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        present = {(row["year"], row["month"]) for row in stored}
        missing = [ym for ym in complete if ym not in present]
        if missing:
            # استعلام واحد لكل الشهور الناقصة (كان استعلامًا لكل شهر): أي
            # شهر منها فيه حركة فعّالة يعني أرصدة مخزّنة ناقصة ← الحساب الحي.
            from django.db.models.functions import TruncMonth

            range_start = datetime.date(missing[0][0], missing[0][1], 1)
            last_year, last_month = missing[-1]
            range_end = datetime.date(last_year, last_month, calendar.monthrange(last_year, last_month)[1])
            active_months = {
                (row.year, row.month)
                for row in effective_journal_lines(company)
                .filter(entry__entry_date__gte=range_start, entry__entry_date__lte=range_end)
                .annotate(month=TruncMonth("entry__entry_date"))
                .values_list("month", flat=True)
                .distinct()
            }
            if active_months & set(missing):
                return None
        for row in stored:
            rows.append(
                {
                    "key": f"{row['year']}-{row['month']:02d}",
                    "kind": row["account__kind"],
                    "code": row["account__code"],
                    "debit": row["debit"],
                    "credit": row["credit"],
                }
            )
    for first, last in partial:
        lo = max(first, start_date)
        hi = min(last, end_date)
        live = (
            effective_journal_lines(company)
            .filter(entry__entry_date__gte=lo, entry__entry_date__lte=hi)
            .values("account__kind", "account__code")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        for row in live:
            rows.append(
                {
                    "key": f"{lo.year}-{lo.month:02d}",
                    "kind": row["account__kind"],
                    "code": row["account__code"],
                    "debit": row["debit"],
                    "credit": row["credit"],
                }
            )
    if not rows:
        return None
    return rows


def _split_monthly_totals(company, rows, product_codes=None):
    """يقسم صفوف (شهر، نوع، كود) إلى إيراد نشاط · إيراد آخر · مصروفات.

    ``revenue`` يبقى إجمالي إيراد الشهر (نشاط + آخر) كما كان، و``net``
    المقصود = نشاط + آخر − مصروفات = صافي قائمة الدخل بالقرش.
    """
    revenue_codes = {row["code"] for row in rows if row["kind"] == "revenue"}
    activity_codes = activity_revenue_codes(company, revenue_codes, product_codes=product_codes)
    totals: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {"revenue": ZERO, "activity_revenue": ZERO, "other_revenue": ZERO, "expenses": ZERO}
    )
    for row in rows:
        bucket = totals[row["key"]]
        debit = row["debit"] or ZERO
        credit = row["credit"] or ZERO
        if row["kind"] == "revenue":
            net = credit - debit
            bucket["revenue"] += net
            if row["code"] in activity_codes:
                bucket["activity_revenue"] += net
            else:
                bucket["other_revenue"] += net
        elif row["kind"] == "expense":
            bucket["expenses"] += debit - credit
    return {
        key: {name: value.quantize(CENT, rounding=ROUND_HALF_UP) for name, value in values.items()}
        for key, values in totals.items()
    }


def monthly_income_totals(company, start_date, end_date, branch=None, product_codes=None):
    """إيراد ومصروف كل شهر في نطاق واحد — استعلام تجميع واحد.

    لوحة التحكم كانت تبني رسم آخر ٦ أشهر باستدعاء ``income_statement``
    لكل شهر، وكل استدعاء يمر على ميزان المراجعة (استعلامان على الأقل):
    ١٧ استعلامًا لرسم واحد. هنا يُجمَّع كل النطاق مرة واحدة على مستوى
    (الشهر، نوع الحساب، كوده) بنفس فلاتر ميزان المراجعة: القيود الفعّالة،
    بلا قيود الإقفال، وبنطاق الفرع نفسه.

    الكود داخل التجميع هو ما يسمح بفصل إيراد النشاط عن الإيراد الآخر
    (فائض جرد على 4200 مثلًا) بلا استعلام إضافي: كان المؤشر يجمع كل حساب
    نوعه «إيراد»، فيعلو عن قائمة الدخل بمقدار الفائض.
    """
    from django.db.models.functions import TruncMonth

    rows = None
    if branch is None:
        # مسار الأرصدة المخزّنة: نفس أرقام التجميع الحي بلا قراءة سطور
        # الدفتر (٢ مليون سطر في بيانات القياس = ٣٨٠ms لكل فتحة لوحة).
        # الشرطان: لا قيود إقفال في النطاق (الحي يستبعدها والأرصدة تشملها)،
        # وكل شهر فيه حركة له صفوف مخزّنة (وإلا فالأرصدة ناقصة).
        rows = _monthly_totals_from_stored(company, start_date, end_date)
    if rows is None:
        base = effective_journal_lines(company)
        if branch is not None:
            base = base.filter(branch_line_q(branch))
        base = base.exclude(entry__source_type="closing")
        live = (
            base.filter(entry__entry_date__gte=start_date, entry__entry_date__lte=end_date)
            .annotate(month=TruncMonth("entry__entry_date"))
            .values("month", "account__kind", "account__code")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        rows = [
            {
                "key": row["month"].strftime("%Y-%m"),
                "kind": row["account__kind"],
                "code": row["account__code"],
                "debit": row["debit"],
                "credit": row["credit"],
            }
            for row in live
        ]
    return _split_monthly_totals(company, rows, product_codes=product_codes)


def income_statement_comparison(company, date_from, date_to, compare_year=None, branch=None, compare=None):
    """قائمة الدخل مع المقارنة: سنة سابقة، أو الفترة السابقة مباشرة (compare="previous")."""
    prior_from, prior_to = _prior_period(company, date_from, date_to, compare_year, compare=compare)
    current = income_statement(company, date_from, date_to, branch=branch)
    prior = income_statement(company, prior_from, prior_to, branch=branch)
    keys = (
        "revenue",
        "activity_revenue",
        "other_revenue",
        "cogs",
        "gross_profit",
        "project_costs",
        "standard_cost_variance",
        "stock_difference",
        "other_expenses",
        "net_income",
    )
    comparison = {k: _cmp(current[k], prior[k]) for k in keys}
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "compare_mode": "previous" if compare == "previous" else "year",
        "compare_year": prior_from.year,
        "prior_date_from": str(prior_from),
        "prior_date_to": str(prior_to),
        "current": current,
        "prior": prior,
        "comparison": comparison,
        "change_pct_note_ar": _change_pct_note(comparison),
    }


def _previous_month_end(day):
    """آخر يوم في الشهر السابق — نهاية الفترة السابقة للميزانية."""
    first = day.replace(day=1)
    return first - datetime.timedelta(days=1)


def balance_sheet_comparison(company, as_of_date, compare_year=None, branch=None, compare=None):
    """الميزانية مع المقارنة: نفس اليوم من السنة الماضية، أو نهاية الشهر السابق.

    الميزانية لقطة في تاريخ لا فترة لها، فـ«الفترة السابقة» هي نهاية الشهر
    السابق — وهي الفترة التي يقارن بها المحاسب عادةً (٣١ مارس مقابل ٢٨
    فبراير)، لا ٣١ مارس من العام الماضي.
    """
    if compare == "previous":
        prior_as_of = _previous_month_end(as_of_date)
    else:
        prior_as_of = _shift_years(as_of_date, -1 if compare_year is None else compare_year - as_of_date.year)
    current = balance_sheet(company, as_of_date, branch=branch)
    prior = balance_sheet(company, prior_as_of, branch=branch)
    keys = ("assets", "liabilities", "equity", "net_income", "total_equity", "difference")
    comparison = {k: _cmp(current[k], prior[k]) for k in keys}

    # ق-10: سنتان مقفلتان كانتا تظهران في المقارنة صافي ربح 0 مقابل 0
    # لأن النتيجة داخل حقوق الملكية، والرقم الحقيقي في حقل جانبي لا في
    # جدول المقارنة. «نتيجة السنة» = نتيجة الإقفال إن وُجدت وإلا صافي
    # ربح الفترة، فتُقارن 68,000 بـ66,000 لا صفرًا بصفر.
    def _year_result(sheet):
        return sheet["net_income_closed"] if sheet.get("net_income_closed") is not None else sheet["net_income"]

    comparison["net_income_closed"] = _cmp(current["net_income_closed"] or "0.00", prior["net_income_closed"] or "0.00")
    comparison["year_result"] = _cmp(_year_result(current), _year_result(prior))
    comparison["net_income_effective"] = _cmp(_year_result(current), _year_result(prior))
    return {
        "company": company.id,
        "as_of": str(as_of_date),
        "compare_mode": "previous" if compare == "previous" else "year",
        "compare_year": prior_as_of.year,
        "prior_as_of": str(prior_as_of),
        "current": current,
        "prior": prior,
        "comparison": comparison,
        "change_pct_note_ar": _change_pct_note(comparison),
    }


def trial_balance_comparison(company, date_from, date_to, compare_year=None, branch=None, compare=None):
    """ميزان المراجعة مع المقارنة: سنة سابقة، أو الفترة السابقة مباشرة."""
    prior_from, prior_to = _prior_period(company, date_from, date_to, compare_year, compare=compare)
    cur = trial_balance(company, date_from=date_from, date_to=date_to, branch=branch)
    pri = trial_balance(company, date_from=prior_from, date_to=prior_to, branch=branch)
    pri_by_code = {r["code"]: r for r in pri["rows"]}
    seen = set()
    rows = []
    for r in cur["rows"]:
        seen.add(r["code"])
        p = pri_by_code.get(r["code"])
        pd = Decimal(p["debit"]) if p else ZERO
        pc = Decimal(p["credit"]) if p else ZERO
        pb = Decimal(p["balance"]) if p else ZERO
        rows.append(
            {
                "account": r["account"],
                "code": r["code"],
                "kind": r["kind"],
                "debit": _money(r["debit"]),
                "credit": _money(r["credit"]),
                "balance": _money(r["balance"]),
                "prior_debit": _money(pd),
                "prior_credit": _money(pc),
                "prior_balance": _money(pb),
                "variance": _money(Decimal(r["balance"]) - pb),
            }
        )
    for code, p in pri_by_code.items():
        if code in seen:
            continue
        rows.append(
            {
                "account": p["account"],
                "code": code,
                "kind": p["kind"],
                "debit": _money(0),
                "credit": _money(0),
                "balance": _money(0),
                "prior_debit": _money(p["debit"]),
                "prior_credit": _money(p["credit"]),
                "prior_balance": _money(p["balance"]),
                "variance": _money(-Decimal(p["balance"])),
            }
        )
    rows.sort(key=lambda r: r["code"])
    return {
        "company": company.id,
        "date_from": str(date_from) if date_from else None,
        "date_to": str(date_to) if date_to else None,
        "compare_year": prior_from.year if prior_from else compare_year,
        "prior_date_from": str(prior_from) if prior_from else None,
        "prior_date_to": str(prior_to) if prior_to else None,
        "rows": rows,
        "totals": {
            "debit": _money(cur["totals"]["debit"]),
            "credit": _money(cur["totals"]["credit"]),
            "prior_debit": _money(pri["totals"]["debit"]),
            "prior_credit": _money(pri["totals"]["credit"]),
        },
        # إجماليا المدين/الدائن هنا **حركة الفترة** لا أرصدة ختامية: مدين
        # السنة يبلغ أضعاف الأصول لأن كل قيد يمرّ على الطرفين. التسمية
        # صريحة حتى لا تُقارن بأصول الميزانية فيُقرأ فرق وهمي.
        "totals_label_ar": "حركة الفترة (مدين/دائن) — ليست أرصدة",
    }


def _cash_codes(company):
    """أكواد النقدية: الثابتة + أي حساب دليل مربوط بحساب خزينة للشركة
    (حساب نقدية مخصص مثل 1020 أو غيره يدخل التدفقات والرصيد)."""
    linked = TreasuryAccount.objects.filter(company=company).values_list("account__code", flat=True)
    return CASH_CODES | set(linked)


def _cash_balance(company, as_of_date, branch=None):
    """رصيد النقدية التراكمي حتى تاريخ — من القيود المرحّلة، شاملًا
    حسابات الخزينة المخصصة. branch يقصره على قيود الفرع (نفس نطاق
    ميزان مراجعة الفرع)؛ None = كل الفروع شاملًا بلا فرع."""
    return _sum_codes(_balance_map(company, date_to=as_of_date, branch=branch), _cash_codes(company))


def subcontractor_payables_report(company, branch=None):
    """التزامات مقاولي الباطن — قراءة فقط، منفصلة عن تقرير الموردين.

    التزام مقاول الباطن يُقيَّد على نفس حساب الموردين 2000، فكان يغيب عن
    أعمار الموردين (الذي يقرأ الموردين لا المقاولين) فيبدو الالتزام
    ناقصًا. هنا يُعرض لكل عقد: المستحق (قيمة العقد − المعتمَد والمدفوع)،
    والمحجوز القائم على 2300، ورصيد 2000 المنسوب للعقد، مع تمييز صريح
    أنها التزامات مقاولي باطن. لا تنشئ ولا تعدّل شيئًا.
    """
    _reset_control_codes()
    from accounting.services import EFFECTIVE_STATUSES
    from contracting.models import SubcontractorCertificate, SubcontractorContract, SubcontractorPayment
    from contracting.services import subcontractor_outstanding, subcontractor_retention_held

    payable_account = ChartOfAccount.objects.filter(company=company, code=_control_code(company, "2000")).first()

    def _ledger_payable(contract):
        """رصيد 2000 المنسوب للعقد من القيود الفعّالة — لا من قيمة العقد."""
        if payable_account is None:
            return Decimal("0")
        cert_ids = [
            str(pk) for pk in SubcontractorCertificate.objects.filter(contract=contract).values_list("pk", flat=True)
        ]
        pay_ids = [
            str(pk) for pk in SubcontractorPayment.objects.filter(contract=contract).values_list("pk", flat=True)
        ]
        if not cert_ids and not pay_ids:
            return Decimal("0")
        agg = (
            JournalLine.objects.filter(
                entry__company=company,
                entry__status__in=EFFECTIVE_STATUSES,
                account=payable_account,
            )
            .filter(
                Q(entry__source_type="subcontractor_certificate", entry__source_id__in=cert_ids)
                | Q(entry__source_type__startswith="subcontractor_payment", entry__source_id__in=pay_ids)
            )
            .aggregate(debit=Sum("debit"), credit=Sum("credit"))
        )
        return (agg["credit"] or Decimal("0")) - (agg["debit"] or Decimal("0"))

    contracts = (
        SubcontractorContract.objects.filter(company=company)
        .exclude(status=SubcontractorContract.Status.CANCELLED)
        .select_related("subcontractor", "project")
        .order_by("subcontractor__name", "id")
    )
    if branch is not None:
        contracts = contracts.filter(project__branch=branch)
    rows = []
    for contract in contracts:
        outstanding = subcontractor_outstanding(company, contract)
        held = subcontractor_retention_held(contract)
        ledger_payable = _ledger_payable(contract)
        rows.append(
            {
                "contract_id": contract.pk,
                "contract_number": contract.number,
                "title": contract.title,
                "subcontractor": contract.subcontractor.name,
                "subcontractor_id": contract.subcontractor_id,
                "supplier_id": contract.subcontractor.supplier_id,
                "project": contract.project.name if contract.project_id else "",
                "status": contract.status,
                "contract_amount": str(_money(contract.amount)),
                "certified": str(_money(contract.amount - outstanding)),
                "outstanding": str(_money(outstanding)),
                "ledger_payable": _money(ledger_payable),
                "difference": str(_money(outstanding - ledger_payable)),
                "retention_held": str(_money(held)),
            }
        )
    return {
        "kind": "subcontractor_payables",
        "label": "التزامات مقاولي الباطن (منفصلة عن الموردين العاديين)",
        "count": len(rows),
        "total_outstanding": str(_money(sum((Decimal(r["outstanding"]) for r in rows), Decimal("0")))),
        "total_ledger_payable": str(_money(sum((Decimal(r["ledger_payable"]) for r in rows), Decimal("0")))),
        "total_difference": str(_money(sum((Decimal(r["difference"]) for r in rows), Decimal("0")))),
        "total_retention_held": str(_money(sum((Decimal(r["retention_held"]) for r in rows), Decimal("0")))),
        "rows": rows,
        "read_only": True,
    }


def fx_reclass_review(company, date_from, date_to, branch=None):
    """مراجعة يدوية لقيود إعادة تصنيف فروق العملة القديمة — قراءة فقط.

    قيود `fx_unrealized_reclass` التي رُحّلت قبل ربطها بحركة التحصيل/
    الدفعة (`source_id` فارغ) لا يمكن نسبتها بأمان إلى مستند بعينه،
    فتُعرض هنا للمراجعة اليدوية بدل تخمينها. الدالة لا تنشئ ولا تعدّل
    ولا تعكس شيئًا؛ عكسها يبقى قرارًا يدويًا من اليومية.
    """
    from accounting.models import JournalEntry
    from accounting.services import EFFECTIVE_STATUSES

    qs = JournalEntry.objects.filter(
        company=company,
        source_type="fx_unrealized_reclass",
        source_id="",
        entry_date__gte=date_from,
        entry_date__lte=date_to,
    )
    if branch is not None:
        from django.db.models import Q

        qs = qs.filter(Q(branch=branch) | Q(branch__isnull=True))
    rows = []
    for entry in qs.prefetch_related("lines__account").order_by("entry_date", "id"):
        unrealized = Decimal("0")
        realized = Decimal("0")
        unrealized_codes = {
            linked_account_code(company, "unrealized_fx_gain_account", "4720"),
            linked_account_code(company, "unrealized_fx_loss_account", "5720"),
        }
        realized_codes = {
            linked_account_code(company, "realized_fx_gain_account", "4710"),
            linked_account_code(company, "realized_fx_loss_account", "5710"),
        }
        for line in entry.lines.all():
            code = line.account.code
            if code in unrealized_codes:
                unrealized += line.debit - line.credit
            elif code in realized_codes:
                realized += line.debit - line.credit
        rows.append(
            {
                "entry_id": entry.pk,
                "number": entry.number,
                "entry_date": str(entry.entry_date),
                "description": entry.description,
                "status": entry.status,
                "counts_in_balances": entry.status in EFFECTIVE_STATUSES,
                "unrealized_side": str(_money(unrealized)),
                "realized_side": str(_money(realized)),
                "note": "بلا رابط مستند — العكس يدوي بعد مراجعة المستند الأصلي",
            }
        )
    return {
        "date_from": str(date_from),
        "date_to": str(date_to),
        "count": len(rows),
        "total_unrealized_side": str(_money(sum((Decimal(r["unrealized_side"]) for r in rows), Decimal("0")))),
        "rows": rows,
        "read_only": True,
    }


def cash_flow(company, date_from, date_to, branch=None):
    """قائمة التدفقات النقدية — الطريقة المباشرة من القيود الفعّالة:
    كل سطر على حساب نقدي (1000/1010/1020 + المربوطة بخزينة) يُصنَّف
    بقسمه من سطور المقابل في القيد نفسه: مبلغ كل مقابل واتجاهه هما
    التدفق، لا وزن إجمالي يُوزَّع على صافي سطور النقد — فالقيد المختلط
    (نقدية + إيراد + مصروف + أصل) ينفصل إلى تدفقاته الحقيقية.
    - مقابل أصول ثابتة (1400/1410 أو حساب مخصص تابع لهما) → استثمارية.
      متحصلات بيع أصل (قيد asset_disposal أو مقابل ربح/خسارة
      استبعاد 4210/6401) استثمارية بقيمتها النقدية الفعلية كاملة.
    - مقابل رأس مال/حقوق ملكية (3000/3100/3200 أو تابع لها) أو
      حساب قرض (2400/2500 أو التزام باسمه «قرض») → تمويلية.
    - تسوية رصيد قائم (سداد موردين/تحصيل عملاء) تُصنَّف بأصل
      الرصيد لا بحساب التسوية: سداد ثمن أصل ثابت اشُتري آجلًا
      استثماري، وسداد ثمن مخزون آجل تشغيلي (شرائح أصل FIFO).
      وشراء بجزء نقدي وجزء آجل: الجزء الآجل شريحة استثمارية، فلا
      يظهر تدفق تشغيلي مقابل نشأة التزام شراء أصل، وسداده استثماري.
    - ما عداهما → تشغيلية (تحصيل عملاء، سداد موردين، رواتب...).
    قيد مختلط (نقدية مقابل أصل ثابت + إيراد مثلًا) يُقسَّم بين القسمين
    بنسبة المقابلات لا يُصنَّف كتدفق واحد. قيد تحويل بين حسابي نقدية
    بلا مقابل آخر (تحويل بين خزينتين) لا يُسقط: يدخل قسم «تحويل بين
    الفروع» بصافي صفر على مستوى الشركة، وبحركة داخلة/خارجة حقيقية على
    مستوى الفرع — وإلا اختلف افتتاحي + صافي عن ختامي في تقرير الفرع.
    التحقق: رصيد أول الفترة + صافي التدفق = رصيد آخر الفترة دائمًا.
    branch: قصر التدفقات وأرصدة أول/آخر الفترة على قيود الفرع
    (نفس نطاق ميزان مراجعة الفرع)؛ القيود بلا فرع تظهر في
    «كل الفروع» (None) فقط."""
    cash_codes = _cash_codes(company)
    cash_lines = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        entry__entry_date__gte=date_from,
        entry__entry_date__lte=date_to,
        account__code__in=cash_codes,
    ).exclude(
        # القيد الافتتاحي (وافتتاحي الخزينة/العميل/المورد) رصيد بداية لا
        # تدفق: لو دخل التصنيف لظهر شراء الأصل ورأس المال الافتتاحيان
        # تدفقاتٍ استثمارية وتمويلية في أول يوم من الفترة.
        entry__source_type__in=OPENING_SOURCE_TYPES,
    )
    if branch is not None:
        cash_lines = cash_lines.filter(branch_line_q(branch))
    cash_lines = cash_lines.select_related("entry")
    by_entry = defaultdict(list)
    for line in cash_lines:
        by_entry[line.entry_id].append(line)
    counterparts = JournalLine.objects.filter(entry_id__in=list(by_entry)).exclude(account__code__in=cash_codes)
    if branch is not None:
        # نفس نطاق فرع سطور النقد: مقابل في فرع آخر لا يقرر تصنيف
        # تدفق هذا الفرع (فرع السطر قد يختلف عن فرع القيد).
        counterparts = counterparts.filter(branch_line_q(branch))
    counterparts = counterparts.values("entry_id", "account__code", "debit", "credit")
    section_of = _account_section_map(company)
    for code in DISPOSAL_GAIN_LOSS_CODES:
        if code in section_of:
            section_of[code] = "investing"
    origin = _origin_weights(company, cash_codes, section_of, date_to, branch=branch)
    cp_by_entry = defaultdict(list)
    for cp in counterparts:
        cp_by_entry[cp["entry_id"]].append(cp)

    sections = {key: {"inflows": ZERO, "outflows": ZERO} for key in ("operating", "investing", "financing")}
    # بنود كل قسم (طلب أحمد ٢ يناير): تجميع التدفق على حساب المقابل نفسه —
    # «تحصيل عملاء» و«سداد موردين» و«شراء أصل» — بدل وارد/صادر مجمّعين بس.
    # المجاميع لا تتغيّر: كل بند يُجمع من نفس استدعاء `_add_flow` الذي يبني
    # مجاميع القسم، فالاختبار يثبت أن مجموع البنود = مجموع القسم.
    from accounting.models import ChartOfAccount

    item_totals = defaultdict(lambda: {"inflows": ZERO, "outflows": ZERO})
    account_names = dict(ChartOfAccount.objects.filter(company=company).values_list("code", "name_ar"))
    # تحويل نقدية ↔ نقدية: لا تدفق خارجي على مستوى الشركة، لكن على
    # مستوى الفرع حركة نقد حقيقية (خروج من خزينة الفرع المُرسِل ودخول
    # إلى خزينة المستقبِل). استبعادها كان يجعل افتتاحي + صافي ≠ ختامي
    # في تقرير كل فرع بفرق يساوي مبلغ التحويل، فيُحسب هنا في قسم
    # مستقل «تحويل بين الفروع» بدل إسقاطها.
    transfers = {"inflows": ZERO, "outflows": ZERO}
    # أثر فروق العملة على النقدية: إعادة تقييم رصيد بعملة أجنبية تغيّر
    # رصيد الحساب النقدي بلا تدفق حقيقي. بلا هذا البند يظهر فرق في
    # «افتتاحي + صافي − ختامي» يساوي ربح/خسارة إعادة التقييم.
    fx_effect = ZERO
    for entry_id, lines in by_entry.items():
        if (lines[0].entry.source_type or "").startswith("fx_"):
            fx_effect += sum((Decimal(line.debit) - Decimal(line.credit) for line in lines), ZERO)
            continue
        cps = cp_by_entry.get(entry_id, [])
        if not cps:
            for line in lines:
                net = Decimal(line.debit) - Decimal(line.credit)
                if net > 0:
                    transfers["inflows"] += net
                elif net < 0:
                    transfers["outflows"] += -net
            continue
        entry_net = sum((Decimal(line.debit) - Decimal(line.credit) for line in lines), ZERO)
        flows = {key: {"inflows": ZERO, "outflows": ZERO} for key in sections}

        def _add_flow(section, amount, code=""):
            if amount > 0:
                flows[section]["inflows"] += amount
                item_totals[(section, code)]["inflows"] += amount
            elif amount < 0:
                flows[section]["outflows"] += -amount
                item_totals[(section, code)]["outflows"] += -amount

        if lines[0].entry.source_type == "asset_disposal" or any(
            cp["account__code"] in DISPOSAL_GAIN_LOSS_CODES for cp in cps
        ):
            # متحصلات بيع أصل: النقدية الفعلية كلها استثمارية، لا
            # تُوزَّع بنسبة تكلفة الأصل ومجمع إهلاكه وربح/خسارة
            # الاستبعاد (حسابات مخصصة قد لا تكون 4210/6401).
            _add_flow("investing", entry_net, "asset_disposal")
            cps = []
        # التصنيف من سطر المقابل نفسه: مبلغه واتجاهه هما التدفق (بعد
        # عكس أثره على النقدية). الوزن الإجمالي لكل قسم ثم توزيعه على
        # صافي سطور النقد كان يخلط قيدًا مختلطًا (نقدية + إيراد +
        # مصروف + أصل) فيعطي قسمًا نصيبًا من تدفق لا يخصه، وقد يقلب
        # إشارة القسم.
        for cp in cps:
            amount = -(Decimal(cp["debit"]) - Decimal(cp["credit"]))
            # سطر تسوية رصيد قائم: يُصنَّف بأصل الرصيد لا بحساب السداد
            # (سداد ثمن أصل آجل استثماري ولو كان المقابل 2000).
            origin_weights = origin.get((entry_id, cp["account__code"]))
            origin_total = sum(origin_weights.values(), Decimal("0")) if origin_weights else Decimal("0")
            if origin_total > 0:
                remaining = amount
                origin_sections = list(origin_weights)
                for idx, section in enumerate(origin_sections):
                    share = (
                        (amount * origin_weights[section] / origin_total).quantize(CENT, rounding=ROUND_HALF_UP)
                        if idx < len(origin_sections) - 1
                        else remaining
                    )
                    # البند باسم حساب المقابل طول ما القسم هو قسمه الطبيعي؛
                    # ولو التصنيف غيّره أصلُ الرصيد (سداد مورد مقابل أصل ثابت
                    # → استثماري) يتحسب «مرتبط بأصل/تمويل» بدل ما يظهر باسم
                    # الموردين تحت الاستثمار فيتوهّم القارئ أنه تدفق موردين عادي.
                    default_section = section_of.get(cp["account__code"], "operating")
                    _add_flow(section, share, cp["account__code"] if section == default_section else "origin")
                    remaining -= share
            else:
                _add_flow(section_of.get(cp["account__code"], "operating"), amount, cp["account__code"])
        # مقابل خارج نطاق الفرع أو بلا مبلغ: الباقي تشغيلي حتى يبقى
        # «افتتاحي + صافي = ختامي» صحيحًا في تقرير الفرع.
        residual = entry_net - sum((vals["inflows"] - vals["outflows"] for vals in flows.values()), ZERO)
        if residual != 0:
            _add_flow("operating", residual, "")
        for key, vals in flows.items():
            sections[key]["inflows"] += vals["inflows"]
            sections[key]["outflows"] += vals["outflows"]

    def _item_name(code):
        if not code:
            return "بنود أخرى (بلا مقابل مصنّف)"
        if code == "asset_disposal":
            return "متحصلات بيع أصول ثابتة"
        if code == "origin":
            return "سداد/تحصيل التزامات مرتبطة بأصل أو تمويل (بحسب الأصل)"
        return account_names.get(code, code)

    def _section_items(section):
        rows = []
        for (sec, code), vals in item_totals.items():
            if sec != section:
                continue
            net_item = vals["inflows"] - vals["outflows"]
            if net_item == 0 and vals["inflows"] == 0 and vals["outflows"] == 0:
                continue
            rows.append(
                {
                    "code": code,
                    "name": _item_name(code),
                    "inflows": _money(vals["inflows"]),
                    "outflows": _money(vals["outflows"]),
                    "net": _money(net_item),
                }
            )
        rows.sort(key=lambda row: abs(Decimal(row["net"])), reverse=True)
        return rows

    transfers_net = (transfers["inflows"] - transfers["outflows"]).quantize(CENT, rounding=ROUND_HALF_UP)
    out = {}
    total_net = transfers_net + fx_effect
    for key, vals in sections.items():
        net = (vals["inflows"] - vals["outflows"]).quantize(CENT, rounding=ROUND_HALF_UP)
        total_net += net
        out[key] = {
            "inflows": _money(vals["inflows"]),
            "outflows": _money(vals["outflows"]),
            "net": _money(net),
            "items": _section_items(key),
        }
    opening = _cash_balance(company, date_from - datetime.timedelta(days=1), branch=branch)
    # نقد القيود الافتتاحية المرحّلة في أول يوم من الفترة يخصّ رصيد
    # البداية لا التدفق، وإلا اختل «افتتاحي + صافي = ختامي».
    opening_entry_cash = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        entry__entry_date=date_from,
        entry__source_type__in=OPENING_SOURCE_TYPES,
        account__code__in=cash_codes,
    )
    if branch is not None:
        opening_entry_cash = opening_entry_cash.filter(branch_line_q(branch))
    opening += sum((Decimal(line.debit) - Decimal(line.credit) for line in opening_entry_cash), ZERO)
    closing = _cash_balance(company, date_to, branch=branch)
    return {
        "company": company.id,
        "branch_id": branch.pk if branch else None,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "method": "المباشرة — من القيود المرحّلة على حسابات النقدية (1000، 1010)",
        "operating": out["operating"],
        "investing": out["investing"],
        "financing": out["financing"],
        "transfers": {
            "inflows": _money(transfers["inflows"]),
            "outflows": _money(transfers["outflows"]),
            "net": _money(transfers_net),
        },
        "fx_effect": _money(fx_effect),
        "net_cash_flow": _money(total_net),
        "opening_cash": _money(opening),
        "closing_cash": _money(closing),
        "check_difference": _money(opening + total_net - closing),
    }


def cash_flow_comparison(company, date_from, date_to, compare_year=None, branch=None, compare=None):
    """التدفقات النقدية مع المقارنة — بنطاق الفرع نفسه للفترتين."""
    prior_from, prior_to = _prior_period(company, date_from, date_to, compare_year, compare=compare)
    current = cash_flow(company, date_from, date_to, branch=branch)
    prior = cash_flow(company, prior_from, prior_to, branch=branch)
    keys = ("operating", "investing", "financing")
    comparison = {key: _cmp(current[key]["net"], prior[key]["net"]) for key in keys}
    comparison["net_cash_flow"] = _cmp(current["net_cash_flow"], prior["net_cash_flow"])
    comparison["closing_cash"] = _cmp(current["closing_cash"], prior["closing_cash"])
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "compare_mode": "previous" if compare == "previous" else "year",
        "compare_year": prior_from.year,
        "prior_date_from": str(prior_from),
        "prior_date_to": str(prior_to),
        "current": current,
        "prior": prior,
        "comparison": comparison,
        "change_pct_note_ar": _change_pct_note(comparison),
    }


def _div(numerator, denominator):
    """قسمة آمنة: المقام غير موجب ← None.

    صفر كان يُرجع None أصلًا (لا قسمة على صفر ولا ما لا نهاية). والسالب
    يُرجع None كذلك: نسبة بمقام سالب رقم بلا معنى، وقراءتها كأنها نسبة
    طبيعية تُضلّل — مثل مخزون سالب يعطي «أيام مخزون» بالسالب.
    """
    if denominator <= ZERO:
        return None
    return numerator / denominator


def _ratio_str(value):
    return None if value is None else str(value.quantize(FOUR_PLACES, rounding=ROUND_HALF_UP))


# أنواع القيود التي تمثل أرصدة بداية لا نشاطًا داخل الفترة: القيد
# الافتتاحي العام، وافتتاحي الخزينة، وافتتاحي العميل/المورّد.
OPENING_SOURCE_TYPES = (
    "opening_entry",
    "treasury_opening",
    "customer_opening",
    "supplier_opening",
)

# بنود الميزانية التي تُحسب نسبها على متوسط أول وآخر الفترة.
AVERAGED_COMPONENT_KEYS = ("receivables", "inventory", "payables", "total_assets", "total_equity")
# ذمم مدينة تجارية: عملاء، أوراق قبض، ذمم غير مفوترة، محجوز ضمان مستخلصات.
TRADE_RECEIVABLE_ROOTS = {"1100", "1120", "1230", "1310"}
# ذمم دائنة تجارية: موردون، بضاعة مستلمة لم تُفوترة، محجوز ضمان مقاولي الباطن.
TRADE_PAYABLE_ROOTS = {"2000", "2020", "2300"}
# كلمات تدل على أن الالتزام ليس تجاريًا (شراء أصل رأسمالي).
NON_TRADE_PAYABLE_WORDS = ("شراء أصل", "أصل ثابت", "أصول ثابتة", "رأسمالي")

NO_OPENING_NOTE_AR = "لا رصيد افتتاحي قبل بداية الفترة — استُخدم رصيد آخر الفترة في نسب الدوران والعائد."


def _opening_balance_map(company, date_from, branch=None):
    """أرصدة بداية الفترة الموقّعة لكل حساب (بنفس إشارة _balance_map).

    الأساس رصيد كل الحسابات قبل أول يوم من الفترة، ويُضاف إليه أثر
    القيود الافتتاحية المرحّلة في أول يوم من الفترة نفسها: القيد
    الافتتاحي العام وافتتاحي الخزينة وافتتاحي العميل/المورّد أرصدة
    بداية لا نشاطًا داخليًا، فلو أُسقطت لصارت شركة تُدخل افتتاحياتها
    في ١ يناير بلا رصيد افتتاحي أصلًا، ولضاعف المتوسطُ النسبة.
    """
    opening_day = date_from - datetime.timedelta(days=1)
    balances = dict(_balance_map(company, date_to=opening_day, branch=branch))
    lines = effective_journal_lines(company).filter(
        entry__entry_date=date_from,
        entry__source_type__in=OPENING_SOURCE_TYPES,
    )
    if branch is not None:
        lines = lines.filter(branch_line_q(branch))
    rows = lines.values("account__code", "account__kind").annotate(debit=Sum("debit"), credit=Sum("credit"))
    for row in rows:
        code = row["account__code"]
        net = (row["debit"] or ZERO) - (row["credit"] or ZERO)
        if row["account__kind"] in ("liability", "equity", "revenue"):
            net = -net
        balances[code] = (balances.get(code, ZERO) + net).quantize(CENT, rounding=ROUND_HALF_UP)
    return balances


# كلمات تدل على مصروف فائدة في اسم الحساب (عربي أو إنجليزي).
INTEREST_NAME_WORDS = ("فائدة", "فوائد", "تمويل", "interest", "finance cost", "financing cost")
# ما يخرج من المطابقة: حساب اسمه دخل/استثمار/عائد ليس مصروف فائدة.
INTEREST_EXCLUDE_WORDS = ("دخل", "استثمار", "عائد", "income", "investment", "yield")
# أقصى عدد حسابات مرشحة يُعدَّد في الرسالة؛ الباقي في حقل التقرير.
INTEREST_CANDIDATES_IN_MESSAGE = 20


def _interest_name_matches(account) -> bool:
    """هل يدل اسم الحساب (العربي أو الإنجليزي) على مصروف فائدة؟

    الاسم الإنجليزي `name_en` يُقرأ كما العربي: حساب «Interest Expense»
    كان لا يُطابق كلمة `interest` لأن المقارنة كانت حسّاسة لحالة الحرف
    وفي العربي وحده، فيسقط من مقام تغطية الفائدة وتطلع النسبة أكبر من
    الحقيقة. المقارنة الآن بحروف صغيرة على الاسمين معًا، والاستثمار/
    العائد/الدخل مستبعد كما كان.
    """
    names = " ".join(name for name in (account.name_ar, account.name_en) if name).lower()
    if any(word in names for word in INTEREST_EXCLUDE_WORDS):
        return False
    return any(word in names for word in INTEREST_NAME_WORDS)


def _account_subtrees(company, accounts):
    """{معرّف الحساب: شجرته} — الحساب وأبناؤه وأحفاده.

    الحساب المربوط صريحًا يمثل شجرته: ربط أب «مصروفات تمويلية» والحركة
    على أبنائه كان يترك المقام ناقصًا فتطلع التغطية أكبر من الحقيقة —
    نفس العيب الذي وُضع الربط لمنعه. مسار المطابقة بالاسم يبقى على
    الحساب نفسه: الابن الذي اسمه فيه «فوائد» يتطابق ويُحسب وحده.
    """
    children = defaultdict(list)
    for account_id, parent_id in ChartOfAccount.objects.filter(company=company).values_list("id", "parent_id"):
        if parent_id is not None:
            children[parent_id].append(account_id)
    subtrees = {}
    for account in accounts:
        found = {account.pk}
        stack = list(children.get(account.pk, ()))
        while stack:
            node = stack.pop()
            if node in found:
                continue
            found.add(node)
            stack.extend(children.get(node, ()))
        subtrees[account.pk] = found
    return subtrees


def _interest_expense_accounts(company):
    """(حسابات مصروف الفائدة، مصدرها، حسابات المصروف التي لم تُطابق).

    المصدر "mapping" حين تُربط الحسابات صريحًا في «ربط الحسابات المحاسبية»
    (AccountingSettings.interest_expense_accounts) — وهي وحدها المصدر
    عندئذ، فلا اسم يتغلّب على ربط المستخدم. وبدون الربط المصدر "name"
    بمطابقة الاسم، وNone حين لا مطابقة: النسبة لا تُحسب وتُعدَّد حسابات
    المصروف التي نظر فيها التقرير ليربط المستخدم حسابها.
    """
    settings_row = AccountingSettings.objects.filter(company=company).first()
    if settings_row is not None:
        mapped = list(settings_row.interest_expense_accounts.filter(kind=ChartOfAccount.Kind.EXPENSE).order_by("code"))
        if mapped:
            return mapped, "mapping", []
    expense_accounts = list(
        ChartOfAccount.objects.filter(company=company, kind=ChartOfAccount.Kind.EXPENSE).order_by("code")
    )
    matched = [account for account in expense_accounts if _interest_name_matches(account)]
    if matched:
        return matched, "name", []
    return [], None, expense_accounts


def _interest_expense_note(components) -> str:
    """رسالة مصدر مصروف الفائدة — تُعلن الربط أو الالتباس كما يُعلن المقام."""
    accounts = components["interest_expense_matched_accounts"]
    listing = "، ".join(f"{row['code']} {row['name_ar']}" for row in accounts)
    if components["interest_expense_source"] == "mapping":
        return f"مصروف الفائدة من الربط الصريح في ربط الحسابات المحاسبية: {listing}."
    if len(accounts) > 1:
        return (
            f"مصروف الفائدة مجموع {len(accounts)} حسابات مطابقة بالاسم: {listing} — "
            "اضبط ربط حسابات مصروف الفائدة ليكون هو المصدر."
        )
    return f"مصروف الفائدة من مطابقة الاسم: {listing} — اضبط الربط الصريح ليكون هو المصدر."


def _interest_coverage_note(components) -> str:
    """سبب عدم حساب تغطية الفائدة — تعدّد الحسابات حين لا مطابقة."""
    if components["interest_expense_source"] is None:
        candidates = components["interest_expense_unmatched_accounts"]
        if not candidates:
            return "لا تُحسب: لا مصروف فائدة معروف."
        listing = "، ".join(f"{row['code']} {row['name_ar']}" for row in candidates[:INTEREST_CANDIDATES_IN_MESSAGE])
        rest = len(candidates) - INTEREST_CANDIDATES_IN_MESSAGE
        if rest > 0:
            listing += f"، و{rest} حسابًا آخر"
        return (
            "لا تُحسب: لا يوجد حساب مصروف مطابق للفائدة. حسابات المصروف الموجودة: "
            f"{listing} — اربط حسابات مصروف الفائدة من شاشة ربط الحسابات المحاسبية."
        )
    if components["interest_expense"] == ZERO:
        return "لا تُحسب: لا حركة على حسابات مصروف الفائدة في الفترة."
    return "لا تُحسب: الأساس أو المقام صفر أو سالب."


def _ratio_components(company, date_from, date_to, branch=None, codes=None):
    """مكوّنات النسب لفترة: قائمة دخل الفترة + أرصدة بدايتها ونهايتها ومتوسطها.

    branch: النسب كلها على نطاق الفرع نفسه (دخل + ميزانية + أرصدة)،
    فلا تختلط أصول فرع بإيراد فرع آخر.

    أرصدة الميزانية تُعاد ثلاث مرات: closing (آخر الفترة)، opening
    (بدايتها)، average (متوسطهما) — نسب الدوران والعائد تُحسب على
    المتوسط لأن بسطها رصيد متغير داخل الفترة، ورصيد آخرها وحده يجعل
    النسبة تتضخم أو تنكمش بمجرد أن الرصيد تحرك في نهاية الفترة.
    """
    isd = income_statement(company, date_from, date_to, branch=branch)
    closing_bal = _balance_map(company, date_to=date_to, branch=branch)
    # ذمم تجارية: شجرة 1100/2000 القياسية + حساب المراقبة المربوط إن اختلف كوده.
    # القراءة هنا مباشرة لا من ذاكرة الكائن: حارس الأداء يقيس التقرير نفسه
    # مرتين على نفس كائن الشركة، فالقراءة المخزَّنة تجعل القياس الثاني أرخص
    # باستعلام فيرى الحارس «فرقًا» ليس نموًّا. استعلام واحد لكل تقرير، ثابت.
    customer_code, supplier_code = codes or _control_codes_pair(company)
    receivable_roots = set(TRADE_RECEIVABLE_ROOTS) | {customer_code}
    payable_roots = set(TRADE_PAYABLE_ROOTS) | {supplier_code}
    # وأشجار الحسابين المربوطين: ذمة فرعية تحت حساب العملاء المربوط (كود
    # مختلف) تبقى ذمة تجارية، وإلا خرجت من نسب الدوران والعائد.
    from retail.accounts import account_tree_ids

    _coa_codes = dict(
        __import__("accounting.models", fromlist=["ChartOfAccount"])
        .ChartOfAccount.objects.filter(company=company)
        .values_list("id", "code")
    )
    receivable_roots |= {_coa_codes[pk] for pk in account_tree_ids(company, (customer_code,)) if pk in _coa_codes}
    payable_roots |= {_coa_codes[pk] for pk in account_tree_ids(company, (supplier_code,)) if pk in _coa_codes}
    opening_bal = _opening_balance_map(company, date_from, branch=branch)
    # الأصول المتداولة: كل حساب أصل (kind) ليس تحت 1400/1410 — أي
    # حساب مخصص تحت 1100 (مثل 1101) يدخل، وحساب مخصص تحت 1400
    # (مثل 1401) يبقى ثابتًا. CURRENT_ASSET_CODES ثابتٌ مقصودًا
    # (اختبار تصنيف الحسابات يعتمد عليه) فلا يُعدَّل؛ التصنيف هنا
    # هرمي من نوع الحساب وسلسلة أبيه.
    from accounting.models import ChartOfAccount as _CoA

    _accounts = list(
        _CoA.objects.filter(company=company).values("code", "parent__code", "kind", "name_ar", "statement_class")
    )
    _parents = {a["code"]: a["parent__code"] for a in _accounts}
    _kinds = {a["code"]: a["kind"] for a in _accounts}
    _names = {a["code"]: a["name_ar"] for a in _accounts}
    _classes = {a["code"]: a["statement_class"] for a in _accounts}

    def _is_current_asset(code):
        if _kinds.get(code) != "asset":
            return False
        cls = _classes.get(code)
        if cls:
            return cls == "CURRENT_ASSET"
        # لا تصنيف على الحساب: القاعدة القديمة (شجرة 1400/1410) **مع**
        # اسم صريح «طويلة الأجل»/«غير متداول». بلا الاسم كان أي أصل
        # طويل الأجل خارج 1400/1410 (تأمينات مدفوعة طويلة الأجل،
        # استثمارات) يُحسب متداولًا فيقلب نسبة التداول.
        from accounting.statement_class import derive_statement_class

        node, seen, names = code, set(), []
        while node and node not in seen:
            seen.add(node)
            if node in INVESTING_CODES:
                return False
            names.append(_names.get(node) or "")
            node = _parents.get(node)
        value, _estimated = derive_statement_class("asset", names, [])
        return value == "CURRENT_ASSET"

    def _is_non_current_liability(code):
        """خصم غير متداول: التزام طويل الأجل — حساب التزام اسمه «قرض» أو
        تابع لحساب قرض (بنفس تصنيف التدفقات التمويلية). كل خصم آخر
        متداول، فالنسبة الجارية تبقى معناها: ما يُستحق خلال سنة.

        التصنيف بالاسم **مؤقت (١٧ ديسمبر ٢٠٢٦)**: دليل الحسابات
        (ChartOfAccount) لا يحمل حقل تصنيف (متداول/غير متداول) ولا نوع
        التزام، ولا يُصنَّف بكود الحساب لأن الترقيم يختلف من شركة لأخرى.
        حين يُضاف حقل تصنيف للحساب يُقرأ منه هنا بدل الاسم."""
        if _kinds.get(code) != "liability":
            return False
        cls = _classes.get(code)
        if cls:
            return cls == "NON_CURRENT_LIABILITY"
        # بلا تصنيف على الحساب: القاعدة الاسمية المشتركة (accounting/
        # statement_class.py) — «طويلة الأجل»/«غير متداول» قاطع،
        # و«قصيرة الأجل» متداول، وكلمات التمويل (مرابحة، إجارة منتهية
        # بالتمليك، صكوك، تسهيلات، تمويل، قرض) غير متداول تقديرًا حتى
        # يؤكده المستخدم. القاعدة القديمة كانت «قرض/قروض» فقط، فكانت
        # شركة خليجية تصنّف مرابحتها خصمًا متداولًا.
        from accounting.statement_class import derive_statement_class

        node, seen, names = code, set(), []
        while node and node not in seen:
            seen.add(node)
            names.append(_names.get(node) or "")
            node = _parents.get(node)
        value, _estimated = derive_statement_class("liability", names, [])
        return value == "NON_CURRENT_LIABILITY"

    def _root_and_descendants(roots, balances):
        """مجموع أرصدة جذور وحساباتها التابعة في أي عمق (مثل 1101 تحت
        1100 و2002 تحت 2001 تحت 2000) — الحساب المخصص لا يسقط من
        مكوّن النسبة لمجرد أن كوده ليس كود الجذر نفسه."""
        total = ZERO
        for code, balance in balances.items():
            node, seen = code, set()
            while node and node not in seen:
                if node in roots:
                    total += balance
                    break
                seen.add(node)
                node = _parents.get(node)
        return total

    def _trade_payables(balances):
        """ذمم دائنة **تجارية** فقط: موردون 2000 + بضاعة مستلمة لم تُفوتر
        2020 + محجوز ضمان مقاولي الباطن 2300.

        التزام شراء أصل رأسمالي ليس موردًا: وجوده في أيام السداد يضخم
        الرقم بلا معنى (تقرير ٢٠ ديسمبر: 220 يومًا بسبب 60,000 شراء أصل).
        يُستبعد بالتصنيف غير المتداول أو بالاسم الصريح.
        """
        total = ZERO
        for code, balance in balances.items():
            node, seen, names = code, set(), []
            in_tree = False
            while node and node not in seen:
                seen.add(node)
                names.append(_names.get(node) or "")
                if node in payable_roots:
                    in_tree = True
                    break
                node = _parents.get(node)
            if not in_tree:
                continue
            if _classes.get(code) == "NON_CURRENT_LIABILITY":
                continue
            joined = " ".join(names)
            if any(word in joined for word in NON_TRADE_PAYABLE_WORDS):
                continue
            total += balance
        return total

    clearing_codes = _clearing_codes(company) if branch is not None else set()

    def _balance_totals(balances):
        """مجاميع الميزانية من خريطة أرصدة: نوع الحساب يحكم التصنيف،
        فلا يسقط حساب مخصص من مكوّن لمجرد أن كوده غير مدرج في قائمة."""
        current_assets = sum((balances.get(code, ZERO) for code in balances if _is_current_asset(code)), ZERO)
        # المخزون: شجرة 1200 + أي حساب مخزون مخصص ربطته فئة/صنف، حتى تتفق
        # الميزانية مع تقرير المخزون على نفس التعريف.
        inventory = _root_and_descendants({"1200"} | _product_account_codes(company)["inventory"], balances)
        # الخصوم المتداولة بحسب النوع لا بقائمة أكواد ثابتة: أي حساب خصوم
        # مخصص (فرعي مثل 2001 أو جذر جديد مثل 2400) يدخل، فيتفق المكوّن
        # مع خصوم الميزانية المحسوبة بالنوع نفسه.
        # الخصم غير المتداول (القرض طويل الأجل) يُفصل: هو الذي يخفض
        # النسبة الجارية والسريعة بلا حق، ويخلط نسبة المديونية بالمتداول.
        non_current_liabilities = sum(
            (balances.get(code, ZERO) for code in balances if _is_non_current_liability(code)), ZERO
        )
        current_liabilities = (
            sum((balances.get(code, ZERO) for code in balances if _kinds.get(code) == "liability"), ZERO)
            - non_current_liabilities
        )
        # جاري بين الفروع (1900) في نطاق فرع: الرصيد الدائن في الفرع
        # المستلم التزامٌ عليه للفرع المرسل، لا أصل سالب. نفس إعادة
        # التصنيف التي تجريها ميزانية الفرع، وإلا خالفت النسبُ الميزَنة
        # لنفس الفرع: أصل متداول سالب وخصوم صفر ونسبة جارية بلا معنى.
        if clearing_codes:
            clearing = sum((balances.get(code, ZERO) for code in clearing_codes), ZERO)
            if clearing < ZERO:
                current_assets -= clearing
                current_liabilities += -clearing
        # أصول غير متداولة = كل أصل ليس متداولًا (شجرة 1400/1410 أو حساب
        # صنّفه المستخدم NON_CURRENT_ASSET مثل 1500)، فإجمالي الأصول لا
        # ينقص حين يخرج أصل من المتداول بتصنيف صريح.
        non_current_assets = sum(
            (
                balances.get(code, ZERO)
                for code in balances
                if _kinds.get(code) == "asset" and not _is_current_asset(code)
            ),
            ZERO,
        )
        total_assets = (current_assets + non_current_assets).quantize(CENT, rounding=ROUND_HALF_UP)
        # حقوق الملكية كما في الميزانية: حقوق الملكية + صافي ربح كل
        # الفترات (إيرادات − مصروفات) حتى تاريخ الرصيد.
        equity_kind = sum((balances.get(code, ZERO) for code in balances if _kinds.get(code) == "equity"), ZERO)
        revenue_kind = sum((balances.get(code, ZERO) for code in balances if _kinds.get(code) == "revenue"), ZERO)
        expense_kind = sum((balances.get(code, ZERO) for code in balances if _kinds.get(code) == "expense"), ZERO)
        return {
            "current_assets": current_assets,
            "non_current_assets": non_current_assets,
            "inventory": inventory,
            "current_liabilities": current_liabilities,
            "non_current_liabilities": non_current_liabilities,
            "total_assets": total_assets,
            "total_liabilities": current_liabilities + non_current_liabilities,
            "total_equity": (equity_kind + revenue_kind - expense_kind).quantize(CENT, rounding=ROUND_HALF_UP),
            # ذمم تجارية فقط: عملاء 1100 وأوراق قبض 1120 وذمم غير مفوترة
            # 1230 (بوالص مسلمة لم تُفوتر) ومحجوز ضمان مستخلصات 1310.
            # 1140 (ضريبة خصم منبع مدينة) ليست ذمة تجارية فلا تُحسب في
            # أيام التحصيل — وإلا بدت الذمم أكبر مما هي.
            "receivables": _root_and_descendants(receivable_roots, balances),
            # موردون تجاريون: شجرة 2000 + بضاعة مستلمة لم تُفوتر 2020 +
            # محجوز ضمان مقاولي الباطن 2300، **بلا التزامات غير تجارية**
            # (مثل التزام شراء أصل ثابت) — التزام شراء أصل ليس موردًا،
            # ويدخوله في أيام السداد يضخم الرقم بلا معنى.
            "payables": _trade_payables(balances),
        }

    def _current_account_rows(balances):
        """سطور المتداول حسابًا حسابًا بنفس تصنيف مكوّنات النسب.

        رأس المال العامل كان يُبنى من أقسام الميزانية، وهي تُظهر «أصول/
        خصوم» مسطّحة حين لا يحمل دليل الحسابات تصنيفًا صريحًا — فيخرج
        رأس المال العامل صفرًا بينما شاشة النسب تقرأ ٢٥,٠٠٠. التصنيف هنا
        هو نفسه المستخدم في المجاميع أعلاه، فلا رقمان لنفس البند.
        """
        assets = [
            {"code": code, "name": _names.get(code) or "", "amount": balances[code]}
            for code in sorted(balances)
            if _is_current_asset(code) and balances[code] != ZERO
        ]
        liabilities = [
            {"code": code, "name": _names.get(code) or "", "amount": balances[code]}
            for code in sorted(balances)
            if _kinds.get(code) == "liability" and not _is_non_current_liability(code) and balances[code] != ZERO
        ]
        return assets, liabilities

    closing = _balance_totals(closing_bal)
    opening = _balance_totals(opening_bal)
    current_asset_accounts, current_liability_accounts = _current_account_rows(closing_bal)
    # لا رصيد افتتاحي: الشركة بدأت نشاطها داخل الفترة نفسها، فنصف
    # الفترة كان صفرًا والمتوسط يضلل النسبة (يخفضها للنصف). هنا وحده
    # يُستخدم رصيد آخر الفترة، ويُعلن ذلك في التقرير.
    averaging_used = opening["total_assets"] != ZERO

    def _average(key):
        if not averaging_used:
            return closing[key]
        return ((opening[key] + closing[key]) / 2).quantize(CENT, rounding=ROUND_HALF_UP)

    # مصروف الفائدة: الربط الصريح أولًا، وبعده مطابقة الاسم على العربي
    # والإنجليزي. حساب واحد مطابق من بين حسابين كان يجعل المقام ناقصًا
    # فتطلع التغطية أكبر من الحقيقة بلا تحذير — والمطابقة الآن تجمع كل
    # الحسابات المطابقة، ورسالة التقرير تعلن المصدر وتعدّد الحسابات.
    interest_accounts, interest_source, interest_candidates = _interest_expense_accounts(company)
    interest_expense = ZERO
    interest_rows = []
    if interest_accounts:
        branch_scope = Q(entry__branch=branch) | Q(entry__branch__isnull=True) if branch is not None else Q()
        # الربط الصريح يُجمع بشجرة الحساب: الأب المربوط يحمل حركة أبنائه.
        # مسار الاسم يُجمع على الحساب نفسه فقط.
        subtree_ids = _account_subtrees(company, interest_accounts) if interest_source == "mapping" else {}
        for account in interest_accounts:
            scope = subtree_ids.get(account.pk) or {account.pk}
            agg = JournalLine.objects.filter(
                branch_scope,
                entry__company=company,
                entry__status__in=(JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED),
                entry__entry_date__gte=date_from,
                entry__entry_date__lte=date_to,
                account_id__in=scope,
            ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
            amount = (agg["debit"] or ZERO) - (agg["credit"] or ZERO)
            if amount == ZERO:
                continue
            interest_expense += amount
            row = {"code": account.code, "name": account.name_ar, "amount": str(_money(amount))}
            if len(scope) > 1:
                # المبلغ مجموع شجرة الحساب لا حركته وحده — يُعلَن في التقرير.
                row["includes_children"] = True
                row["aggregated_accounts"] = len(scope) - 1
            interest_rows.append(row)

    # مشتريات آجلة من المستندات: فاتورة الشراء مستند استحقاق على 2000
    # دائمًا (السداد مستند مستقل)، فمقام أيام السداد هو مشترياتها الآجلة
    # لا كل المشتريات المشتقة (فيها نقدي لا يمر بالموردين أصلًا).
    from purchasing.models import PurchaseInvoice as _PI
    from purchasing.models import PurchaseReturn as _PR

    def _doc_total(model, date_field):
        qs = model.objects.filter(
            company=company,
            status="POSTED",
            **{f"{date_field}__gte": date_from, f"{date_field}__lte": date_to},
        )
        if branch is not None:
            qs = qs.filter(branch=branch)
        return qs.aggregate(total=Sum("total"))["total"] or ZERO

    credit_purchases = _doc_total(_PI, "invoice_date") - _doc_total(_PR, "return_date")
    return {
        "current_asset_accounts": current_asset_accounts,
        "current_liability_accounts": current_liability_accounts,
        "closing": closing,
        "opening": opening,
        "credit_purchases": credit_purchases,
        "interest_expense": interest_expense,
        "interest_accounts": interest_rows,
        "interest_expense_source": interest_source,
        "interest_expense_matched_accounts": [
            {"code": account.code, "name_ar": account.name_ar, "name_en": account.name_en}
            for account in interest_accounts
        ],
        "interest_expense_unmatched_accounts": [
            {"code": account.code, "name_ar": account.name_ar} for account in interest_candidates
        ],
        # طول الفترة نفسها: نسبة الأيام تُحسب على أيام فترتها، لا على أيام
        # فترة المقارنة. فبراير ٢٩ يومًا مقابل ٢٨ كان يستخدم ٢٩ للاتنين.
        "days": Decimal((date_to - date_from).days + 1),
        "average": {key: _average(key) for key in AVERAGED_COMPONENT_KEYS},
        "averaging_used": averaging_used,
        "revenue": Decimal(isd["revenue"]),
        "activity_revenue": Decimal(isd.get("activity_revenue", isd["revenue"])),
        "other_revenue": Decimal(isd.get("other_revenue", "0")),
        "gross_profit": Decimal(isd["gross_profit"]),
        "net_income": Decimal(isd["net_income"]),
        "cogs": Decimal(isd["cogs"]),
    }


# مكوّنات قائمة الدخل التي تُعرض كما هي (تدفقات الفترة لا أرصدة).
_RATIO_FLOW_KEYS = (
    "revenue",
    "activity_revenue",
    "other_revenue",
    "gross_profit",
    "net_income",
    "cogs",
    "credit_purchases",
)


# وحدة كل نسبة — مفتاح بمفتاح، لا شرط على اللاحقة: نسبة التداول
# (1.4) مضاعف لا كسر، ولو ضربتها الواجهة في ١٠٠ تُعرض «١٤٠%» — رقم غلط
# بثقة. أي مفتاح جديد بلا وحدة هنا يُفشل التست (لا افتراضي صامت).
RATIO_UNITS = {
    "gross_margin": ("ratio", "نسبة (٠ إلى ١)"),
    "net_margin": ("ratio", "نسبة (٠ إلى ١)"),
    "roa": ("ratio", "نسبة (٠ إلى ١)"),
    "roe": ("ratio", "نسبة (٠ إلى ١)"),
    "debt_to_assets": ("ratio", "نسبة (٠ إلى ١)"),
    "current_ratio": ("times", "مضاعف (×)"),
    "quick_ratio": ("times", "مضاعف (×)"),
    "debt_to_equity": ("times", "مضاعف (×)"),
    "asset_turnover": ("times", "مضاعف (×)"),
    "interest_coverage": ("times", "مضاعف (×)"),
    "receivables_days": ("days", "أيام"),
    "inventory_days": ("days", "أيام"),
    "payables_days": ("days", "أيام"),
    "inventory_turnover": ("times", "مضاعف (×)"),
    "receivables_turnover": ("times", "مضاعف (×)"),
    "payables_turnover": ("times", "مضاعف (×)"),
}


def financial_ratios(company, date_from, date_to, compare_year=None, branch=None):
    """النسب المالية — الحالية + سنة المقارنة، كلها من القيود المرحّلة.

    أيام التحصيل والمخزون والسداد والعائد على الأصول وحقوق الملكية تُحسب
    على متوسط أول وآخر الفترة؛ ورصيد آخر الفترة هو الأساس الوحيد لما لا
    يوجد رصيد افتتاحي (أول فترة للشركة) ويُعلن ذلك في التقرير.
    نسب السيولة والمديونية تبقى على رصيد آخر الفترة لأنها تصف وضعًا في
    تاريخ محدد لا حركة خلال فترة.
    أيام التحصيل/المخزون/السداد تُحسب على أيام الفترة المطلوبة نفسها.

    branch: نطاق الفرع (يُمرَّر للمكوّنات كلها)؛ بلا فرع = كل الفروع
    شاملًا القيود بلا فرع، كما في الميزان.
    """
    _reset_control_codes()
    prior_from, prior_to = _prior_period(company, date_from, date_to, compare_year)
    days = Decimal((date_to - date_from).days + 1)
    codes = control_account_codes(company)
    cur = _ratio_components(company, date_from, date_to, branch=branch, codes=codes)
    pri = _ratio_components(company, prior_from, prior_to, branch=branch, codes=codes)

    def _days_ratio(balance, base, period_days):
        # رصيد سالب (ذمم/مخزون/موردون) لا يُترجم إلى «أيام» سالبة تُعرض
        # كأنها طبيعية؛ والمقام غير الموجب يعالجه `_div`.
        if balance < ZERO:
            return None
        value = _div(balance, base)
        return None if value is None else value * period_days

    def _purchases(components):
        """المشتريات = تكلفة البضاعة المباعة + مخزون آخر الفترة − مخزون
        أولها. مقام أيام السداد للموردين هو المشتريات لا تكلفة المبيعات:
        الفرق بينهما حركة المخزون داخل الفترة — بضاعة لم تُشترَ بعد أو
        شُترت ولم تُسدد. وبلا مخزون (أو بمخزون سالب) يُرجع لتكلفة المبيعات.
        """
        if components.get("credit_purchases", ZERO) > ZERO:
            return components["credit_purchases"]
        try:
            value = components["cogs"] + components["closing"]["inventory"] - components["opening"]["inventory"]
        except (KeyError, TypeError):
            return components["cogs"]
        return value if value > ZERO else components["cogs"]

    # العنصر السادس: هل النسبة تُحسب على متوسط أول وآخر الفترة.
    specs = [
        (
            "current_ratio",
            "النسبة الجارية",
            "سيولة",
            "الأصول المتداولة ÷ الخصوم المتداولة (آخر الفترة)",
            lambda c: _div(c["closing"]["current_assets"], c["closing"]["current_liabilities"]),
            False,
        ),
        (
            "quick_ratio",
            "النسبة السريعة",
            "سيولة",
            "(الأصول المتداولة − المخزون) ÷ الخصوم المتداولة (آخر الفترة)",
            lambda c: _div(
                c["closing"]["current_assets"] - c["closing"]["inventory"], c["closing"]["current_liabilities"]
            ),
            False,
        ),
        (
            "gross_margin",
            "هامش مجمل الربح",
            "ربحية",
            "مجمل ربح النشاط ÷ إيرادات النشاط (الإيرادات الأخرى خارج المجمل)",
            lambda c: _div(c["gross_profit"], c["activity_revenue"]),
            False,
        ),
        (
            "net_margin",
            "هامش صافي الربح",
            "ربحية",
            "صافي الربح ÷ الإيرادات",
            lambda c: _div(c["net_income"], c["revenue"]),
            False,
        ),
        (
            "roa",
            "العائد على الأصول",
            "ربحية",
            "صافي الربح ÷ متوسط إجمالي الأصول (أول الفترة + آخرها) ÷ 2",
            lambda c: _div(c["net_income"], c["average"]["total_assets"]),
            True,
        ),
        (
            "roe",
            "العائد على حقوق الملكية",
            "ربحية",
            "صافي الربح ÷ متوسط إجمالي حقوق الملكية (أول الفترة + آخرها) ÷ 2",
            lambda c: _div(c["net_income"], c["average"]["total_equity"]),
            True,
        ),
        (
            "debt_to_equity",
            "المديونية إلى حقوق الملكية",
            "مديونية",
            "إجمالي الخصوم ÷ إجمالي حقوق الملكية (آخر الفترة)",
            lambda c: _div(c["closing"]["total_liabilities"], c["closing"]["total_equity"]),
            False,
        ),
        (
            "debt_to_assets",
            "المديونية إلى الأصول",
            "مديونية",
            "إجمالي الخصوم ÷ إجمالي الأصول (آخر الفترة)",
            lambda c: _div(c["closing"]["total_liabilities"], c["closing"]["total_assets"]),
            False,
        ),
        (
            "interest_coverage",
            "تغطية الفائدة",
            "مديونية",
            "EBIT ÷ مصروف الفائدة — EBIT هنا = صافي الربح + مصروف الفائدة",
            lambda c: _div(c["net_income"] + c["interest_expense"], c["interest_expense"]),
            False,
        ),
        (
            "asset_turnover",
            "معدل دوران الأصول",
            "كفاءة التشغيل",
            "الإيرادات ÷ متوسط إجمالي الأصول",
            lambda c: _div(c["revenue"], c["average"]["total_assets"]),
            True,
        ),
        (
            "receivables_days",
            "أيام التحصيل",
            "كفاءة",
            "(متوسط الذمم التجارية ÷ الإيرادات) × أيام الفترة — الذمم = عملاء 1100 وأوراق قبض 1120 وذمم غير مفوترة 1230 ومحجوز ضمان 1310، بلا ضريبة خصم منبع 1140؛ المتوسط = (أول الفترة + آخر الفترة) ÷ 2",
            lambda c: _days_ratio(c["average"]["receivables"], c["revenue"], c["days"]),
            True,
        ),
        (
            "inventory_days",
            "أيام المخزون",
            "كفاءة",
            "(متوسط المخزون ÷ تكلفة البضاعة المباعة) × أيام الفترة — المتوسط = (أول الفترة + آخر الفترة) ÷ 2",
            lambda c: _days_ratio(c["average"]["inventory"], c["cogs"], c["days"]),
            True,
        ),
        (
            "payables_days",
            "أيام السداد للموردين",
            "كفاءة",
            "(متوسط الموردين التجاريين ÷ المشتريات) × أيام الفترة — الموردون = 2000 و2020 و2300 بلا التزام شراء أصل، والمشتريات الآجلة من فواتير الشراء المرحّلة ناقص مرتجعاتها (وبلا مستندات: تكلفة البضاعة + مخزون آخر الفترة − مخزون أولها)",
            lambda c: _days_ratio(c["average"]["payables"], _purchases(c), c["days"]),
            True,
        ),
        (
            "inventory_turnover",
            "معدل دوران المخزون",
            "كفاءة",
            "تكلفة البضاعة المباعة ÷ متوسط المخزون",
            lambda c: _div(c["cogs"], c["average"]["inventory"]),
            True,
        ),
        (
            "receivables_turnover",
            "معدل دوران الذمم المدينة",
            "كفاءة",
            "الإيرادات ÷ متوسط الذمم التجارية",
            lambda c: _div(c["revenue"], c["average"]["receivables"]),
            True,
        ),
        (
            "payables_turnover",
            "معدل دوران الذمم الدائنة",
            "كفاءة",
            "المشتريات الآجلة ÷ متوسط الموردين التجاريين",
            lambda c: _div(_purchases(c), c["average"]["payables"]),
            True,
        ),
    ]

    def _basis_ar(components, uses_average):
        if not uses_average:
            return "رصيد آخر الفترة"
        if components["averaging_used"]:
            return "متوسط أول وآخر الفترة"
        return "رصيد آخر الفترة (لا رصيد افتتاحي)"

    ratios = []
    for key, label, category, formula, fn, uses_average in specs:
        value = fn(cur)
        prior_value = fn(pri)
        change = None
        if value is not None and prior_value is not None:
            change = str((value - prior_value).quantize(FOUR_PLACES, rounding=ROUND_HALF_UP))
        ratios.append(
            {
                "key": key,
                "label_ar": label,
                "category_ar": category,
                "formula_ar": formula,
                # الوحدة صريحة لكل مفتاح — الواجهة تعرض على أساسها.
                "unit": RATIO_UNITS[key][0],
                "unit_ar": RATIO_UNITS[key][1],
                "value": (_money(value) if RATIO_UNITS[key][0] == "money" and value is not None else _ratio_str(value)),
                # سبب الفراغ: لا تُعرض نسبة على أساس أو مقام غير موجب.
                "note_ar": (
                    None
                    if value is not None
                    else (
                        _interest_coverage_note(cur)
                        if key == "interest_coverage"
                        else "لا تُحسب: الأساس أو المقام صفر أو سالب."
                    )
                ),
                "prior_value": (
                    _money(prior_value)
                    if RATIO_UNITS[key][0] == "money" and prior_value is not None
                    else _ratio_str(prior_value)
                ),
                "change": change,
                "basis_ar": _basis_ar(cur, uses_average),
                "prior_basis_ar": _basis_ar(pri, uses_average),
            }
        )

    def _money_components(components):
        money = {k: _money(v) for k, v in components["closing"].items()}
        money.update({k: _money(components[k]) for k in _RATIO_FLOW_KEYS})
        return money

    def _averaging_components(components):
        return {
            key: {
                "opening": _money(components["opening"][key]),
                "closing": _money(components["closing"][key]),
                "average": _money(components["average"][key]),
            }
            for key in AVERAGED_COMPONENT_KEYS
        }

    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "compare_year": prior_from.year,
        "prior_date_from": str(prior_from),
        "prior_date_to": str(prior_to),
        "days": int(days),
        "components": _money_components(cur),
        "prior_components": _money_components(pri),
        "averaging": {
            "used": cur["averaging_used"],
            "opening_as_of": str(date_from - datetime.timedelta(days=1)),
            "note_ar": None if cur["averaging_used"] else NO_OPENING_NOTE_AR,
            "components": _averaging_components(cur),
            "prior_used": pri["averaging_used"],
            "prior_note_ar": None if pri["averaging_used"] else NO_OPENING_NOTE_AR,
            "prior_components": _averaging_components(pri),
        },
        # رأس المال العامل مبلغ لا نسبة: مكانه حقل مستقل، لا قائمة النسب.
        "working_capital": {
            "value": _money(cur["closing"]["current_assets"] - cur["closing"]["current_liabilities"]),
            "prior_value": _money(pri["closing"]["current_assets"] - pri["closing"]["current_liabilities"]),
            "unit": "money",
        },
        "interest_expense_accounts": cur["interest_accounts"],
        # مصدر مصروف الفائدة ومآل الحسابات التي لم تُطابق: النسبة لا تُعرض
        # بلا بيان كيف حُسب مقامها أو لماذا لم يُحسب.
        "interest_expense_source": cur["interest_expense_source"],
        "interest_expense_note_ar": (
            _interest_expense_note(cur) if cur["interest_expense_matched_accounts"] else _interest_coverage_note(cur)
        ),
        "interest_expense_unmatched_accounts": cur["interest_expense_unmatched_accounts"],
        "interest_expense_definition_ar": (
            "مصروف الفائدة = الحسابات المربوطة في ربط الحسابات المحاسبية إن وُجدت، وإلا حسابات "
            "المصروف التي اسمها فيه فائدة/فوائد/تمويل/interest/finance cost (عربي أو إنجليزي) "
            "بلا دخل/استثمار/عائد. EBIT = صافي الربح + مصروف الفائدة."
        ),
        "ratios": ratios,
    }


# ---------------------------------------------------------------------------
# التقارير الضريبية حسب البلد — تقرأ النتائج المخزنة فقط، ولا تعيد الاحتساب.
# ---------------------------------------------------------------------------

# دورات المرتبات المعتمدة نهائيًا: نتائجها مجمدة (إعادة الاحتساب مرفوضة
# بعد الاعتماد) فتصلح مصدرًا للتقرير. المسودة/المحسوبة/تحت المراجعة
# تُستبعد لأن أرقامها قد تتغير بإعادة الاحتساب.
TAX_FINAL_CYCLE_STATUSES = (
    PayrollCycle.Status.APPROVED,
    PayrollCycle.Status.POSTED,
    PayrollCycle.Status.PAID,
)

# الدورات التي لها قيد فعلي في الدفاتر: الاعتماد يجمد الأرقام لكنه لا
# يرحّل قيدًا، فالمعتمد غير المرحّل ليس التزامًا في 2110/2210 بعد. التقرير
# يعرضه موسومًا «غير مرحّل» ويطابق المرحّل وحده بالحركة الدفترية.
POSTED_CYCLE_STATUSES = (PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID)


def _payroll_ledger_movement(company, account_code, date_from, date_to) -> str:
    """حركة حساب من قيود المرتبات داخل الفترة (دائن − مدين) — مطابقة دفترية.

    تُقرأ من القيود المرحّلة وحدها (source_type=payroll)، فالفارق بين ما
    يعرضه التقرير عن الدورات المرحّلة وهذه الحركة يعني قيدًا ناقصًا أو
    إعادة تصنيف، ولا يعني دورة معتمدة لم تُرحّل (تلك مفصولة بوسمها).
    """
    from accounting.services import EFFECTIVE_STATUSES, get_or_create_account

    totals = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=EFFECTIVE_STATUSES,
        entry__source_type="payroll",
        entry__entry_date__gte=date_from,
        entry__entry_date__lte=date_to,
        account=get_or_create_account(company, account_code),
    ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
    return _money((totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0")))


def _payroll_results_in_branch(results, branch):
    """صفوف الفرع بلقطة فرعها وقت الاحتساب، لا بفرع الموظف الحالي.

    التصفية على `employee__branch` كانت تكتب الماضي بفرع اليوم: نقل موظف
    من فرع إلى آخر يجعل صفوف دورات الفرع القديم تظهر في تقرير الفرع
    الجديد وتختفي من تقرير فرعها الأصلي (فرق 500 في الصف). النتيجة تحمل
    لقطة `branch_id` من وقت الاحتساب وهي المرجع؛ الصفوف القديمة بلا لقطة
    (بيانات ما قبل العمود) تُنسب لفرع الموظف الحالي حتى لا تختفي.
    """
    if branch is None:
        return results
    return results.filter(Q(branch=branch) | Q(branch__isnull=True, employee__branch=branch))


def _tax_cycle_events(company, date_from, date_to):
    """أحداث دورات المرتبات في الفترة: (دورة، إشارة، تاريخ عكس أو None).

    دورة عُكس قيدها كانت تختفي من كل الفترات بلا سالب بشهر العكس:
    ضريبة يناير المُعلنة تختفي من يناير ولا تظهر سالبة في فبراير،
    فيخالف التقرير حركة 2110/2210 في الشهرين. القاعدة كالضريبة:
    الأصل في فترة الدورة (+1) والعكس سالبًا في شهر قيد العكس (−1).
    """
    base = PayrollCycle.objects.filter(company=company, status__in=TAX_FINAL_CYCLE_STATUSES).select_related(
        "rule_set", "journal_entry"
    )
    events = []
    for cycle in base.filter(period_start__lte=date_to, period_end__gte=date_from).order_by("period_start", "id"):
        events.append((cycle, 1, None))
    reversed_cycles = (
        base.filter(
            journal_entry__reversals__entry_date__gte=date_from,
            journal_entry__reversals__entry_date__lte=date_to,
        )
        .distinct()
        .order_by("period_start", "id")
    )
    for cycle in reversed_cycles:
        reversal = cycle.journal_entry.reversals.order_by("entry_date").first() if cycle.journal_entry_id else None
        events.append((cycle, -1, reversal.entry_date if reversal is not None else None))
    return events


def _statutory_lines(result):
    """سطور الضريبة/التأمينات المخزنة لنتيجة موظف — تُصنَّف بطريقة الاحتساب
    المخزنة في لقطة السطر.

    ملاحظة: سطر تأمينات صاحب العمل مخزّن display_only=True (مبلغه
    محسوب ضمن employer_share_total ويُعرض بسطري عرض مقترنين بلا
    طريقة احتساب) — لذا لا يُستبعد سطر العرض هنا؛ السطران المقترنان
    بلا method فلا يدخلان التصنيف أصلًا.
    """
    out = {
        "tax": [],
        "bonus_tax": [],
        "employee_insurance": [],
        "employer_insurance": [],
        "insurance_receivable": [],
    }
    for line in result.lines.all():
        method = (line.calculation_snapshot or {}).get("method")
        if method == "progressive_tax":
            out["tax"].append(line)
        elif method == "bonus_marginal_tax":
            # ضريبة المكافأة (فرق سنوي يُستقطع مرة واحدة) ضريبة دخل على
            # المرتب كضريبة الشرائح: إغفالها كان يخفض إقرار شهر الصرف.
            out["bonus_tax"].append(line)
        elif method == "employee_insurance":
            out["employee_insurance"].append(line)
        elif method == "employer_insurance":
            out["employer_insurance"].append(line)
        elif line.code_snapshot == "INS-RECV":
            # تأمينات إجازة بدون راتب المحمَّلة على الموظف: مديونية على
            # الموظف (1156) والالتزام الكامل على 2210 — سطر بلا طريقة
            # احتساب، فالتصنيف بالكود لا بالطريقة.
            out["insurance_receivable"].append(line)
    return out


def _insurance_config(cycle, employee):
    """إعدادات التأمينات المطبقة على موظف في دورة — من نفس دالة المحرك.

    كل المفاتيح (الحدود والنسب والأخطار) من مصدر واحد: `insurance_config_for`
    التي يقرأ منها الاحتساب. خلط مفاتيح مخزنة بمفاتيح حية كان يطبع في صف
    واحد نسبة صاحب عمل ١١٫٧٥ ومبلغًا محسوبًا بشريحة أعلى — رقمين متناقضين.
    """
    # لقطة الدورة أولًا: تعديل سقف مجموعة القواعد بعد احتساب دورة قديمة
    # كان يغيّر صف التقرير ولا يغيّر مبلغها المرحّل، فيظهر صف لا ينتج رقمه.
    snapshot = getattr(cycle, "rule_configuration_snapshot", None)
    if isinstance(snapshot, dict) and snapshot:
        stored = {key: value for key, value in snapshot.items() if key != "_snapshot"}
    else:
        stored = (
            cycle.rule_set.configuration if cycle.rule_set_id and isinstance(cycle.rule_set.configuration, dict) else {}
        )
    section = insurance_config_for(
        cycle.company,
        employee,
        on_date=cycle.period_end,
        stored=stored,
    )
    required = ("min_base", "max_base", "employee_rate", "employer_rate")
    if any(section.get(key) in (None, "") for key in required):
        # حزمة بلا الأرقام الأساسية: الحزمة الافتراضية للبلد بدل صف ناقص.
        section = pack_insurance_config(
            cycle.company.country,
            is_saudi_national=employee.is_saudi_national,
            on_date=cycle.period_end,
        )
    config = {key: Decimal(str(section[key])) for key in required}
    for key in ("hazard_rate", "hazard_min_base", "hazard_max_base"):
        if section.get(key) not in (None, ""):
            config[key] = Decimal(str(section[key]))
    return config


def _capped_insurance_base(raw_base, cfg):
    """الأجر الخاضع للمعاش/ساند: مقيدًا بالحدين الأدنى والأقصى."""
    return min(max(raw_base, cfg["min_base"]), cfg["max_base"]).quantize(CENT, rounding=ROUND_HALF_UP)


def _capped_hazard_base(raw_base, cfg):
    """أجر الأخطار المهنية: حدوده مستقلة عن المعاش (حد أدنى 400 في السعودية)."""
    minimum = cfg.get("hazard_min_base") or cfg["min_base"]
    maximum = cfg.get("hazard_max_base") or cfg["max_base"]
    return min(max(raw_base, minimum), maximum).quantize(CENT, rounding=ROUND_HALF_UP)


def _tax_version_label(country, on_date):
    """وصف إصدار جدول ضريبة الدخل الساري في تاريخ — أو None إن لم يوجد."""
    if not get_tax_pack(country)["has_income_tax"]:
        return None
    try:
        version = TaxTableVersion.effective_for(country, on_date)
    except ValidationError:
        return None
    return {
        "code": version.tax_table.code,
        "name_ar": version.tax_table.name_ar,
        "law_reference": version.tax_table.law_reference,
        "valid_from": str(version.valid_from),
        "valid_to": str(version.valid_to) if version.valid_to else None,
        "annual_personal_exemption": _money(version.annual_personal_exemption),
    }


def _period_month_slices(period_start, period_end, date_from, date_to):
    """(شهر، نسبة) لكل شهر تتقاطع فيه الدورة مع فترة التقرير — بأيام الفترة.

    دورة ١٥/١٢–١٤/١ تخص شهرين: ضريبتها كانت تظهر **كاملة** في تقرير
    ديسمبر وتقرير يناير معًا. التوزيع يوزّعها مرة واحدة، ومجموع النسب = ١.
    """
    start = max(period_start, date_from)
    end = min(period_end, date_to)
    if end < start:
        return []
    total_days = Decimal((period_end - period_start).days + 1)
    slices = []
    cursor = start
    while cursor <= end:
        month_last = datetime.date(cursor.year, cursor.month, calendar.monthrange(cursor.year, cursor.month)[1])
        month_end = min(end, month_last)
        days = Decimal((month_end - cursor).days + 1)
        slices.append((cursor.strftime("%Y-%m"), days / total_days))
        cursor = month_end + datetime.timedelta(days=1)
    return slices


def _component_sheet_tax_rows(company, date_from, date_to, branch=None):
    """صفوف ضريبة الكشوف المنفصلة داخل الفترة — مصدر ثانٍ للإقرار.

    الكشف المنفصل مستند مستقل لا دورة مرتبات، فسطور نتائجه لا وجود لها؛
    بلا هذا المصدر تختفي ضريبة الحوافز المصروفة بكشف منفصل من الإقرار
    الشهري بينما هي دخل مرتبات خاضع (المادة ٩ — قانون ٩١/٢٠٠٥).
    """
    from hr.models import ComponentApplication

    out = []
    applications = (
        ComponentApplication.objects.filter(
            company=company,
            payout_mode="separate",
            tax_amount__gt=0,
        )
        .select_related("component", "created_by")
        .order_by("year", "month", "pk")
    )
    for application in applications:
        month_start = application.period_start
        month_end = application.period_end
        if month_end < date_from or month_start > date_to:
            continue
        for row in application.rows or []:
            employee_branch = row.get("branch_id")
            if branch is not None and employee_branch is not None and employee_branch != branch.pk:
                continue
            tax = Decimal(str(row.get("tax") or 0))
            if tax <= 0:
                continue
            gross = Decimal(str(row.get("amount") or 0))
            net = Decimal(str(row.get("net") if row.get("net") is not None else gross - tax))
            out.append(
                {
                    "employee_id": row.get("employee"),
                    "row": {
                        "employee_code": row.get("code", ""),
                        "employee_name": row.get("name", ""),
                        "cycle_id": None,
                        "cycle_status": "separate_sheet",
                        "posted": application.status == "paid",
                        "month": month_start.strftime("%Y-%m"),
                        "period_start": str(month_start),
                        "period_end": str(month_end),
                        "tax_version": _tax_version_label(company.country, month_end),
                        "gross": _money(gross),
                        "tax_settlement": _money(Decimal("0")),
                        "reversal": False,
                        "taxable_base": _money(Decimal(str(row.get("taxable") or 0))),
                        "tax": _money(tax),
                        "bonus_tax": _money(Decimal("0")),
                        "net_pay": _money(net),
                        # مصدر الصف: كشف منفصل — الشاشة تميّزه عن صفوف الدورات.
                        "source": "component_sheet",
                        "sheet_id": application.pk,
                        "component_name": application.component.name_ar,
                    },
                }
            )
    return out


def payroll_tax(company, date_from, date_to, branch=None) -> dict:
    """تقرير ضريبة كسب العمل — من سطور الضريبة المخزنة في دورات معتمدة.

    مصر: صف لكل موظف في كل دورة (الإجمالي، الوعاء الشهري بعد خصم
    تأمينات الموظف، الضريبة الشهرية من شرائح قانون 7/2024 السارية
    على نهاية الدورة، الصافي).
    السعودية: لا ضريبة دخل على الرواتب إطلاقًا — النتيجة صريحة بلا
    جدول صفري، مع إحالة لتقرير التأمينات (GOSI).

    branch: تصفية صفوف فقط على فرع الموظف (الضريبة المخزنة لكل موظف
    لا تُعاد حسابها). الدورة قد تكون على مستوى الشركة، فصفوف فرع ما
    تظهر وحدها ومجاميعها جزء من مجاميع الشركة لا رقم جديد. بلا فرع =
    كل الفروع كما قبل.
    """
    pack = get_tax_pack(company.country)
    cycle_events = _tax_cycle_events(company, date_from, date_to)
    cycles = [cycle for cycle, _sign, _when in cycle_events]
    rows = []
    totals = {
        "gross": Decimal("0"),
        "taxable_base": Decimal("0"),
        "tax": Decimal("0"),
        "tax_posted": Decimal("0"),
        "tax_unposted": Decimal("0"),
        "net_pay": Decimal("0"),
    }
    employees_seen = set()
    rows_without_branch_snapshot = 0
    if pack["has_income_tax"]:
        for cycle, sign, reversal_date in cycle_events:
            version = _tax_version_label(company.country, cycle.period_end)
            if sign < 0:
                # سالب العكس كاملًا في شهر قيد العكس، لا موزعًا على
                # أشهر الدورة الأصلية.
                slices = [(reversal_date.strftime("%Y-%m"), Decimal("1"))] if reversal_date else []
            else:
                slices = _period_month_slices(cycle.period_start, cycle.period_end, date_from, date_to)
            results = cycle.results.select_related("employee").prefetch_related("lines")
            results = _payroll_results_in_branch(results, branch)
            for result in results:
                if branch is not None and getattr(result, "branch_id", None) is None:
                    rows_without_branch_snapshot += 1
                lines = _statutory_lines(result)
                # ضريبة الدخل على المرتب = ضريبة الشرائح + ضريبة المكافأة.
                bonus_tax = sum((l.amount for l in lines["bonus_tax"]), Decimal("0"))
                tax_amount = sum((l.amount for l in lines["tax"]), Decimal("0")) + bonus_tax
                posted = cycle.status in POSTED_CYCLE_STATUSES
                taxable = None
                if lines["tax"]:
                    raw = lines["tax"][0].calculation_snapshot.get("taxable_base")
                    taxable = Decimal(str(raw)) if raw is not None else None
                employees_seen.add(result.employee_id)
                # سطور النتيجة تُقرأ مرة واحدة وتُستخدم للاستحقاقات وللتسوية.
                result_lines = list(result.lines.all())
                settlement_lines = [line for line in result_lines if line.code_snapshot == "TAX-SETTLE"]
                refund = sum(
                    (line.amount for line in settlement_lines if line.kind_snapshot == "earning"),
                    Decimal("0"),
                )
                gross = result.earnings_total - refund
                settlement_total = sum(
                    (line.amount if line.kind_snapshot == "deduction" else -line.amount for line in settlement_lines),
                    Decimal("0"),
                )
                # صف لكل شهر تتقاطع فيه الدورة مع الفترة، بالمبلغ موزَّعًا
                # بأيام الشهر: الدورة العابرة لم تعد تُحسب مرتين (بند ٢١٨).
                # مفتاح `month` جديد فقط؛ أسماء المفاتيح القائمة كما هي.
                for month_key, share in slices:
                    share = share * sign
                    row_gross = (gross * share).quantize(CENT, rounding=ROUND_HALF_UP)
                    row_tax = (tax_amount * share).quantize(CENT, rounding=ROUND_HALF_UP)
                    row_bonus = (bonus_tax * share).quantize(CENT, rounding=ROUND_HALF_UP)
                    row_net = (result.net_pay * share).quantize(CENT, rounding=ROUND_HALF_UP)
                    row_taxable = (
                        (taxable * share).quantize(CENT, rounding=ROUND_HALF_UP) if taxable is not None else None
                    )
                    totals["gross"] += row_gross
                    totals["tax"] += row_tax
                    if posted:
                        totals["tax_posted"] += row_tax
                    else:
                        totals["tax_unposted"] += row_tax
                    totals["net_pay"] += row_net
                    if row_taxable is not None:
                        totals["taxable_base"] += row_taxable
                    rows.append(
                        {
                            "employee_code": result.employee.code,
                            "employee_name": result.employee.full_name_ar,
                            "cycle_id": cycle.id,
                            "cycle_status": cycle.status,
                            "posted": posted,
                            "month": month_key,
                            "period_start": str(cycle.period_start),
                            "period_end": str(cycle.period_end),
                            "tax_version": version,
                            "gross": _money(row_gross),
                            "tax_settlement": _money((settlement_total * share).quantize(CENT, rounding=ROUND_HALF_UP)),
                            "reversal": sign < 0,
                            "taxable_base": _money(row_taxable) if row_taxable is not None else None,
                            "tax": _money(row_tax),
                            "bonus_tax": _money(row_bonus),
                            "net_pay": _money(row_net),
                        }
                    )
        # كشوف البنود المنفصلة: طريقة دفع لا إعفاء — ضريبتها دخل مرتبات
        # ويجب أن تظهر في الإقرار كما تظهر ضريبة الدورات.
        for application in _component_sheet_tax_rows(company, date_from, date_to, branch):
            rows.append(application["row"])
            totals["gross"] += Decimal(application["row"]["gross"])
            totals["tax"] += Decimal(application["row"]["tax"])
            if application["row"]["posted"]:
                totals["tax_posted"] += Decimal(application["row"]["tax"])
            else:
                totals["tax_unposted"] += Decimal(application["row"]["tax"])
            totals["net_pay"] += Decimal(application["row"]["net_pay"])
            totals["taxable_base"] += Decimal(application["row"]["taxable_base"] or "0")
            employees_seen.add(application["employee_id"])
    ledger_tax = _payroll_ledger_movement(company, "2110", date_from, date_to)
    return {
        "company": company.id,
        "country": company.country,
        "country_name_ar": pack["name_ar"],
        "date_from": str(date_from),
        "date_to": str(date_to),
        "has_income_tax": pack["has_income_tax"],
        "tax_law_reference": pack["tax_law_reference"],
        "tax_table": _tax_version_label(company.country, date_to),
        "note_ar": (
            "الضريبة من سطور دورات المرتبات المعتمدة فقط؛ الدورات المسودة "
            "أو المحسوبة أو تحت المراجعة تُستبعد لأن أرقامها قد تتغير. "
            "«المرحّل» من الدورات المرحّلة/المصروفة وحدها ويطابق حركة 2110 "
            "في الفترة؛ «غير المرحّل» دورة معتمدة لم يُرحَّل قيدها بعد."
            if pack["has_income_tax"]
            else "لا تُطبق ضريبة دخل على رواتب الموظفين في السعودية؛ انظر تقرير التأمينات الاجتماعية (GOSI)."
        ),
        "rows": rows,
        "totals": {
            "gross": _money(totals["gross"]),
            "taxable_base": _money(totals["taxable_base"]),
            "tax": _money(totals["tax"]),
            "tax_posted": _money(totals["tax_posted"]),
            "tax_unposted": _money(totals["tax_unposted"]),
            "ledger_tax": ledger_tax,
            "ledger_tax_difference": _money(totals["tax_posted"] - Decimal(ledger_tax)),
            "net_pay": _money(totals["net_pay"]),
            "employee_count": len(employees_seen),
            "cycle_count": len(cycles),
            "rows_without_branch_snapshot": rows_without_branch_snapshot,
            "branch_snapshot_note_ar": (
                f"{rows_without_branch_snapshot} صف قديم بلا لقطة فرع نُسب لفرع الموظف الحالي — "
                "قد يختلف عن فرعه وقت الاحتساب."
                if rows_without_branch_snapshot
                else None
            ),
        },
    }


def social_insurance(company, date_from, date_to, branch=None) -> dict:
    """تقرير التأمينات الاجتماعية — من سطور التأمينات المخزنة في دورات معتمدة.

    مصر: تأمينات اجتماعية (موظف 11% / صاحب عمل 18.75% — من إعدادات
    مجموعة قواعد الدورة). السعودية: GOSI — سعودي (9.75% / 11.75%)
    وغير سعودي (موظف 0% / صاحب عمل 2% أخطار مهنية)، حسب جنسية الموظف
    المخزنة. الأجر الخاضع = الأجر التأميني مقيدًا بالحدين الأدنى والأقصى.

    branch: تصفية صفوف فقط على فرع الموظف (الاشتراكات المخزنة لا تُعاد
    حسابها)؛ بلا فرع = كل الفروع كما قبل.
    """
    pack = get_tax_pack(company.country)
    cycle_events = _tax_cycle_events(company, date_from, date_to)
    cycles = [cycle for cycle, _sign, _when in cycle_events]
    rows = []
    totals = {
        "employee_share": Decimal("0"),
        "employer_share": Decimal("0"),
        "insurance_receivable": Decimal("0"),
        "employee_share_posted": Decimal("0"),
        "employer_share_posted": Decimal("0"),
        "receivable_posted": Decimal("0"),
    }
    employees_seen = set()
    rows_without_branch_snapshot = 0
    for cycle, sign, reversal_date in cycle_events:
        results = cycle.results.select_related("employee").prefetch_related("lines")
        results = _payroll_results_in_branch(results, branch)
        for result in results:
            if branch is not None and getattr(result, "branch_id", None) is None:
                rows_without_branch_snapshot += 1
            lines = _statutory_lines(result)
            if (
                not lines["employee_insurance"]
                and not lines["employer_insurance"]
                and not lines["insurance_receivable"]
            ):
                continue
            posted = cycle.status in POSTED_CYCLE_STATUSES
            employee = result.employee
            cfg = _insurance_config(cycle, employee)
            raw_base = None
            for line in lines["employee_insurance"] + lines["employer_insurance"]:
                snap = line.calculation_snapshot or {}
                raw = snap.get("declared_insurance_wage") or snap.get("insurance_base")
                if raw is not None:
                    raw_base = Decimal(str(raw))
                    break
            capped = _capped_insurance_base(raw_base, cfg) if raw_base is not None else None
            hazard_capped = _capped_hazard_base(raw_base, cfg) if raw_base is not None else None
            employee_share = sign * sum((l.amount for l in lines["employee_insurance"]), Decimal("0"))
            employer_share = sign * sum((l.amount for l in lines["employer_insurance"]), Decimal("0"))
            # تأمينات الإجازة بدون راتب المحمَّلة على الموظف: التزام كامل
            # على 2210 يقابله مديونية عليه في 1156 — تُعرض سطرًا مستقلًا
            # ولا تُضاف لحصة صاحب العمل (الشركة لا تتحملها).
            receivable = sign * sum((l.amount for l in lines["insurance_receivable"]), Decimal("0"))
            employees_seen.add(result.employee_id)
            totals["employee_share"] += employee_share
            totals["employer_share"] += employer_share
            totals["insurance_receivable"] += receivable
            if posted:
                totals["employee_share_posted"] += employee_share
                totals["employer_share_posted"] += employer_share
                totals["receivable_posted"] += receivable
            row = {
                "employee_code": employee.code,
                "employee_name": employee.full_name_ar,
                "is_saudi_national": employee.is_saudi_national,
                "cycle_id": cycle.id,
                "cycle_status": cycle.status,
                "posted": posted,
                "period_start": str(cycle.period_start),
                "period_end": str(cycle.period_end),
                "insurance_base": _money(capped) if capped is not None else None,
                "insurance_wage": _money(raw_base) if raw_base is not None else None,
                "min_base": _money(cfg["min_base"]),
                "max_base": _money(cfg["max_base"]),
                "employee_rate": str(cfg["employee_rate"]),
                "employer_rate": str(cfg["employer_rate"]),
                "employee_share": _money(employee_share),
                "employer_share": _money(employer_share),
                "insurance_receivable": _money(receivable),
                "reversal": sign < 0,
            }
            if cfg.get("hazard_rate") not in (None, ""):
                # فرع أخطار مهنية منفصل (السعودية): أجر الأخطار بحدوده المستقلة.
                row["hazard_base"] = _money(hazard_capped) if hazard_capped is not None else None
                row["hazard_rate"] = str(cfg.get("hazard_rate"))
            rows.append(row)
    from countries.services import insurance_report_label

    system = insurance_report_label(company.country)
    ledger_insurance = _payroll_ledger_movement(
        company, linked_account_code(company, "insurance_payable_account", "2210"), date_from, date_to
    )
    posted_total = totals["employee_share_posted"] + totals["employer_share_posted"] + totals["receivable_posted"]
    return {
        "company": company.id,
        "country": company.country,
        "country_name_ar": pack["name_ar"],
        "date_from": str(date_from),
        "date_to": str(date_to),
        "system_name_ar": system,
        "note_ar": "من سطور التأمينات المخزنة في دورات معتمدة فقط؛ "
        "الأجر الخاضع مقيد بالحدين الأدنى والأقصى من مجموعة قواعد الدورة. "
        "الإجمالي = حصة الموظف + حصة صاحب العمل؛ تأمينات الإجازة بدون راتب "
        "المحمَّلة على الموظف مديونية عليه (1156) لا مصروف على الشركة، وتظهر "
        "في «إجمالي الالتزام» الذي يطابق حركة 2210 في الفترة.",
        "rows": rows,
        "totals": {
            "employee_share": _money(totals["employee_share"]),
            "employer_share": _money(totals["employer_share"]),
            "insurance_receivable": _money(totals["insurance_receivable"]),
            # «الإجمالي» كما كان: حصة الموظف + حصة صاحب العمل (تكلفة/استقطاع
            # المرتب). مديونية الإجازة بدون راتب ليست مصروفًا على الشركة —
            # تُعرض وحدها وتُضاف فقط في «إجمالي الالتزام» المطابَق بـ2210.
            "total": _money(totals["employee_share"] + totals["employer_share"]),
            "total_liability": _money(
                totals["employee_share"] + totals["employer_share"] + totals["insurance_receivable"]
            ),
            "posted_liability": _money(posted_total),
            "unposted_liability": _money(
                totals["employee_share"] + totals["employer_share"] + totals["insurance_receivable"] - posted_total
            ),
            "ledger_insurance": ledger_insurance,
            "ledger_insurance_difference": _money(posted_total - Decimal(ledger_insurance)),
            "employee_count": len(employees_seen),
            "cycle_count": len(cycles),
            "rows_without_branch_snapshot": rows_without_branch_snapshot,
            "branch_snapshot_note_ar": (
                f"{rows_without_branch_snapshot} صف قديم بلا لقطة فرع نُسب لفرع الموظف الحالي — "
                "قد يختلف عن فرعه وقت الاحتساب."
                if rows_without_branch_snapshot
                else None
            ),
        },
    }


def _reversed_within_period(model, company, date_from, date_to, branch=None):
    """مستندات النموذج التي وقع عكسها داخل الفترة — بتاريخ قيد العكس نفسه.

    العكس يُؤرَّخ يوم وقوعه لا تاريخ المستند الأصلي (reverse_journal)،
    فالمستند يبقى في شهره كما أُعلن في إقراره، وقيد العكس يقع في شهر
    العكس. فيُخصم من إقرار شهر العكس وحده؛ وإغفاله كان يُبقي ضريبة
    فاتورة ملغاة مستحقة في كل إقرار لاحق مع أن ٢١٠٠ صفر، ويجعل الإقرار
    المقدَّم عالقًا بلا مسار تصحيح.

    المستند المعكوس يظل داخلًا في فترته الأصلية (status في POSTED و
    REVERSED) لأن ضريبته أُعلنت فعلًا حينها؛ العكس هو ما يلغيها، في
    شهر العكس.
    """
    qs = model.objects.filter(
        company=company,
        status="REVERSED",
        journal_entry__reversals__entry_date__gte=date_from,
        journal_entry__reversals__entry_date__lte=date_to,
    )
    if branch is not None:
        qs = qs.filter(branch=branch)
    return qs.distinct()


def _posted_tax_totals(model, company, date_from, date_to, date_field, branch=None):
    """مجموع الضريبة وقبلها لمستندات مرحّلة في فترة (حسب تاريخ المستند).

    المستند المعكوس يبقى في فترته — ضريبته أُعلنت حينها — وقيد العكس
    يُخصم من إقرار شهر العكس (انظر _reversed_within_period). فمجموع
    الفترة = المستندات (مرحّلة أو معكوسة) بتاريخها − ما عُكس داخل الفترة.

    branch: مستندات الفرع وحده — تصفية صفوف على الضريبة المخزّنة، لا
    إعادة حساب.
    """
    docs = model.objects.filter(
        company=company,
        status__in=("POSTED", "REVERSED"),
        **{f"{date_field}__gte": date_from, f"{date_field}__lte": date_to},
    )
    if branch is not None:
        docs = docs.filter(branch=branch)
    agg = docs.aggregate(
        count=Count("id"),
        subtotal=Sum("subtotal"),
        tax=Sum("tax_total"),
        total=Sum("total"),
    )
    reversed_agg = _reversed_within_period(model, company, date_from, date_to, branch=branch).aggregate(
        count=Count("id"),
        subtotal=Sum("subtotal"),
        tax=Sum("tax_total"),
        total=Sum("total"),
    )
    return {
        "count": (agg["count"] or 0) - (reversed_agg["count"] or 0),
        "subtotal": (agg["subtotal"] or Decimal("0")) - (reversed_agg["subtotal"] or Decimal("0")),
        "tax": (agg["tax"] or Decimal("0")) - (reversed_agg["tax"] or Decimal("0")),
        "total": (agg["total"] or Decimal("0")) - (reversed_agg["total"] or Decimal("0")),
    }


def _purchase_tax_split(model, company, date_from, date_to, date_field, branch=None):
    """ضريبة مشتريات/مرتجعات مرحّلة مقسّمة (بالعملة الأساسية).

    القابلة للاسترداد فقط تدخل ضريبة المدخلات في الإقرار؛ غير
    القابلة (مثل ضريبة جدول 5%) تكلفة مرسملة على 1200 لا على
    2100، فلا تظهر في الإقرار. الحساب مرآة قيد الترحيل نفسه:
    غير القابلة = split_tax_totals(البنود) × سعر الصرف، والقابلة
    = tax_total المخزّن − غير القابلة — فيطابق الإقرار رصيد 2100
    بالمليم. بند بلا كود أو بكود قابل للاسترداد → قابلة (قديم).
    """
    if model is PurchaseReturn:
        # مرتجع: لا tax_code على سطوره — الضريبة من سطر الفاتورة الأصلية.
        prefetch = ["lines__invoice_line__tax_code", "purchase_invoice"]
    else:
        prefetch = ["lines__tax_code"]
    query = model.objects.filter(
        company=company,
        status__in=("POSTED", "REVERSED"),
        **{f"{date_field}__gte": date_from, f"{date_field}__lte": date_to},
    )
    if branch is not None:
        query = query.filter(branch=branch)
    # المستند المعكوس يبقى في فترته كما أُعلن، وقيد العكس يُخصم من شهر
    # العكس — كفاتورة البيع تمامًا (انظر _reversed_within_period).
    rows = [(doc, 1) for doc in query.prefetch_related(*prefetch)]
    rows += [(doc, -1) for doc in _reversed_within_period(model, company, date_from, date_to, branch=branch)]
    subtotal = Decimal("0")
    recoverable = Decimal("0")
    non_recoverable = Decimal("0")
    count = 0
    for doc, sign in rows:
        split = _purchase_tax_split_for_doc(doc, model)
        recoverable += sign * split["recoverable"]
        non_recoverable += sign * split["non_recoverable"]
        subtotal += sign * Decimal(doc.subtotal)
        count += sign
    return {
        "count": count,
        "subtotal": subtotal.quantize(CENT, rounding=ROUND_HALF_UP),
        "tax": (recoverable + non_recoverable).quantize(CENT, rounding=ROUND_HALF_UP),
        "recoverable": recoverable.quantize(CENT, rounding=ROUND_HALF_UP),
        "non_recoverable": non_recoverable.quantize(CENT, rounding=ROUND_HALF_UP),
    }


def _tax_flip_rows(docs, date_from, date_to):
    """قلبات عكس قيود مستندات ضريبة واقعة داخل الفترة: [(المستند، الإشارة، التاريخ)].

    قاعدة فواتير البيع نفسها: المستند المعكوس لاحقًا يبقى في شهره كما
    أُعلن في إقراره، وقيد العكس يُخصم من شهر العكس. استبعاد المعكوس
    بحالة اليوم كان يمحو ضريبة شهر الإقرار ولا يُظهر سالبًا في شهر العكس
    (مستخلص ضريبته 14,000 في يناير عُكس في فبراير → صفر في الشهرين).
    الإشارة −1 للعكس و+1 لعكس العكس، بتاريخ قيد القلبة نفسه.
    """
    docs = list(docs)
    if not docs:
        return []
    flips = journal_reversal_flips([doc.journal_entry_id for doc in docs])
    rows = []
    for doc in docs:
        for flip_date, sign in flips.get(doc.journal_entry_id, []):
            if date_from <= flip_date <= date_to:
                rows.append((doc, sign, flip_date))
    return rows


def _contracting_tax_totals(company, date_from, date_to, branch=None):
    """ضريبة مستخلصات المقاولات المعتمَدة/المدفوعة — مخرجات.

    الأساس = المنفَّذ + صافي الإضافات/الخصومات، والضريبة هي
    tax_total المخزَّنة (إيراد + بنود) كما رُحّلت على 2100.
    المعكوس لاحقًا يبقى في شهر مستخلصه ويُخصم في شهر قيد عكسه
    (انظر `_tax_flip_rows`)، عكسًا للمستند أو لقيدِه مباشرة سواء.
    """
    from contracting.models import ProgressBilling

    base = ProgressBilling.objects.filter(
        company=company,
        status__in=[
            ProgressBilling.Status.APPROVED,
            ProgressBilling.Status.PAID,
            ProgressBilling.Status.REVERSED,
        ],
        journal_entry__isnull=False,
    )
    if branch is not None:
        # المستخلص لا يحمل فرعًا بنفسه؛ فرعه فرع المشروع.
        base = base.filter(project__branch=branch)
    agg = base.filter(billing_date__gte=date_from, billing_date__lte=date_to).aggregate(
        count=Count("id"), amount=Sum("amount"), adj=Sum("adjustments_total"), tax=Sum("tax_total")
    )
    count = agg["count"] or 0
    subtotal = (agg["amount"] or Decimal("0")) + (agg["adj"] or Decimal("0"))
    tax = agg["tax"] or Decimal("0")
    flipped = base.filter(
        journal_entry__reversals__entry_date__gte=date_from,
        journal_entry__reversals__entry_date__lte=date_to,
    ).distinct()
    for doc, sign, _flip_date in _tax_flip_rows(flipped, date_from, date_to):
        count += sign
        subtotal += sign * ((doc.amount or Decimal("0")) + (doc.adjustments_total or Decimal("0")))
        tax += sign * (doc.tax_total or Decimal("0"))
    return {"count": count, "subtotal": subtotal, "tax": tax}


def _medical_tax_totals(company, date_from, date_to, branch=None):
    """ضريبة فواتير الزيارات الطبية المرحّلة — مخرجات.

    الفاتورة ترحّل ضريبتها على 2100 كغيرها من فواتير المبيعات، وكانت
    خارج الإقرار (لا مصدر آخر يقرأها) فيبقى رصيد 2100 أكبر من صافي
    الإقرار بالمبلغ نفسه. الأساس = الإجمالي − الضريبة المخزَّنة.
    المعكوسة لاحقًا تبقى في شهرها وتُخصم في شهر قيد عكسها.
    """
    from medical.models import VisitInvoice

    base = VisitInvoice.objects.filter(
        company=company,
        status__in=[VisitInvoice.Status.POSTED, VisitInvoice.Status.REVERSED],
        journal_entry__isnull=False,
    )
    if branch is not None:
        base = base.filter(branch=branch)
    agg = base.filter(invoice_date__gte=date_from, invoice_date__lte=date_to).aggregate(
        count=Count("id"), total=Sum("total_amount"), tax=Sum("tax_total")
    )
    count = agg["count"] or 0
    total = agg["total"] or Decimal("0")
    tax = agg["tax"] or Decimal("0")
    flipped = base.filter(
        journal_entry__reversals__entry_date__gte=date_from,
        journal_entry__reversals__entry_date__lte=date_to,
    ).distinct()
    for doc, sign, _flip_date in _tax_flip_rows(flipped, date_from, date_to):
        count += sign
        total += sign * (doc.total_amount or Decimal("0"))
        tax += sign * (doc.tax_total or Decimal("0"))
    return {
        "count": count,
        "subtotal": (total - tax).quantize(CENT, rounding=ROUND_HALF_UP),
        "tax": tax.quantize(CENT, rounding=ROUND_HALF_UP),
    }


def _sales_tax_monthly(company, date_from, date_to, branch=None):
    """ضريبة المخرجات/المدخلات شهريًا — المرتجع يُحسب في شهر تاريخه.

    ضريبة المدخلات هنا القابلة للاسترداد فقط (مرآة sales_tax)،
    فتطابق الشهور الإقرار؛ غير القابلة تكلفة لا مدخلات.
    """
    months = {}

    def add(model, date_field, sign, key):
        docs = model.objects.filter(
            company=company,
            status__in=("POSTED", "REVERSED"),
            **{f"{date_field}__gte": date_from, f"{date_field}__lte": date_to},
        )
        if branch is not None:
            docs = docs.filter(branch=branch)
        for row in docs.values(date_field).annotate(tax=Sum("tax_total")).order_by(date_field):
            month = row[date_field].strftime("%Y-%m")
            bucket = months.setdefault(
                month,
                {
                    "output_tax": Decimal("0"),
                    "input_tax": Decimal("0"),
                },
            )
            bucket[key] += sign * (row["tax"] or Decimal("0"))
        # العكس يقع في شهر قيد العكس لا في شهر المستند (انظر
        # _reversed_within_period) — وإلا اختلفت الشهور عن إجمالي الفترة.
        for doc in _reversed_within_period(model, company, date_from, date_to, branch=branch):
            entry = doc.journal_entry.reversals.order_by("entry_date").first() if doc.journal_entry_id else None
            when = entry.entry_date if entry is not None else getattr(doc, date_field)
            bucket = months.setdefault(
                when.strftime("%Y-%m"),
                {
                    "output_tax": Decimal("0"),
                    "input_tax": Decimal("0"),
                },
            )
            bucket[key] -= sign * Decimal(doc.tax_total or 0)

    add(SalesInvoice, "invoice_date", 1, "output_tax")
    add(SalesReturn, "return_date", -1, "output_tax")
    # طلبات المطعم: ضريبتها على 2100 كفواتير المبيعات، وكانت خارج الإقرار
    # كله فتدخل إقرار الشهر التالي افتتاحيًا. تُجمَّع في شهر تاريخ القبض
    # (تاريخ قيد 2100 نفسه) والمرتجع في شهر تاريخه.
    # شهري المطعم من الدفتر نفسه (قيود 2100 بتاريخ قيدها) لا من حالة
    # الطلب الحالية: طلب قُبض في يناير وأُلغي في فبراير كان يختفي من يناير
    # بأثر رجعي ولا يظهر سالبًا في فبراير، فيخالف مجموع الشهور إجمالي
    # الفترة الدفتري وإقرار يناير المقدَّم. (يغطي قصد «مطاعم ٨» نفسه:
    # ضريبة القبض في شهره وخصم الإلغاء/المرتجع في شهر قيده.)
    from accounting.services import EFFECTIVE_STATUSES as _EFF
    from treasury.models import TreasuryTransaction as _TT

    # قراءة تقرير لا تنشئ حسابات في الشجرة: بحث فقط، وغيابه يعني لا ضريبة.
    # الحساب من ربط الشركة (الربط ثم ٢١٠٠) — التقرير الذي يقرأ ٢١٠٠ وحده
    # يعرض صفرًا لشركة رحّلت ضريبتها على حساب مربوط.
    try:
        _tax_account = vat_account(company)
    except ValueError:
        _tax_account = None
    _txns = _TT.objects.filter(company=company).filter(
        Q(restaurant_order__isnull=False)
        | Q(restaurant_order_return__isnull=False)
        | Q(restaurant_order_cancellation__isnull=False)
    )
    if branch is not None:
        _txns = _txns.filter(journal_entry__branch=branch)
    _entry_ids = sorted({eid for eid in _txns.values_list("journal_entry_id", flat=True) if eid})
    if _entry_ids and _tax_account is not None:
        for row in (
            JournalLine.objects.filter(
                entry__company=company,
                entry__status__in=_EFF,
                entry_id__in=_entry_ids,
                entry__entry_date__gte=date_from,
                entry__entry_date__lte=date_to,
                account_id=_tax_account.pk,
            )
            .values("entry__entry_date")
            .annotate(credit=Sum("credit"), debit=Sum("debit"))
            .order_by("entry__entry_date")
        ):
            month = row["entry__entry_date"].strftime("%Y-%m")
            bucket = months.setdefault(month, {"output_tax": Decimal("0"), "input_tax": Decimal("0")})
            bucket["output_tax"] += (row["credit"] or Decimal("0")) - (row["debit"] or Decimal("0"))
    # فواتير الزيارات الطبية ومستخلصات المقاولات: ضريبتها على 2100
    # كفواتير المبيعات تمامًا، فتظهر في شهر مستندها، وعكسها اللاحق
    # سالبًا في شهر قيد العكس لا محوًا من الشهرين (انظر _tax_flip_rows).
    from medical.models import VisitInvoice as _MVI

    medical_base = _MVI.objects.filter(
        company=company,
        status__in=[_MVI.Status.POSTED, _MVI.Status.REVERSED],
        journal_entry__isnull=False,
    )
    if branch is not None:
        medical_base = medical_base.filter(branch=branch)
    for row in (
        medical_base.filter(invoice_date__gte=date_from, invoice_date__lte=date_to)
        .values("invoice_date")
        .annotate(tax=Sum("tax_total"))
        .order_by("invoice_date")
    ):
        month = row["invoice_date"].strftime("%Y-%m")
        bucket = months.setdefault(month, {"output_tax": Decimal("0"), "input_tax": Decimal("0")})
        bucket["output_tax"] += row["tax"] or Decimal("0")
    medical_flipped = medical_base.filter(
        journal_entry__reversals__entry_date__gte=date_from,
        journal_entry__reversals__entry_date__lte=date_to,
    ).distinct()
    for doc, sign, flip_date in _tax_flip_rows(medical_flipped, date_from, date_to):
        bucket = months.setdefault(flip_date.strftime("%Y-%m"), {"output_tax": Decimal("0"), "input_tax": Decimal("0")})
        bucket["output_tax"] += sign * (doc.tax_total or Decimal("0"))
    from contracting.models import ProgressBilling

    billing_base = ProgressBilling.objects.filter(
        company=company,
        status__in=[
            ProgressBilling.Status.APPROVED,
            ProgressBilling.Status.PAID,
            ProgressBilling.Status.REVERSED,
        ],
        journal_entry__isnull=False,
    )
    if branch is not None:
        billing_base = billing_base.filter(project__branch=branch)
    for row in (
        billing_base.filter(billing_date__gte=date_from, billing_date__lte=date_to)
        .values("billing_date")
        .annotate(tax=Sum("tax_total"))
        .order_by("billing_date")
    ):
        month = row["billing_date"].strftime("%Y-%m")
        bucket = months.setdefault(month, {"output_tax": Decimal("0"), "input_tax": Decimal("0")})
        bucket["output_tax"] += row["tax"] or Decimal("0")
    billing_flipped = billing_base.filter(
        journal_entry__reversals__entry_date__gte=date_from,
        journal_entry__reversals__entry_date__lte=date_to,
    ).distinct()
    for doc, sign, flip_date in _tax_flip_rows(billing_flipped, date_from, date_to):
        bucket = months.setdefault(flip_date.strftime("%Y-%m"), {"output_tax": Decimal("0"), "input_tax": Decimal("0")})
        bucket["output_tax"] += sign * (doc.tax_total or Decimal("0"))
    # المدخلات شهريًا من التقسيم لكل مستند (قابلة فقط).
    from purchasing.models import PurchaseInvoice as _PI
    from purchasing.models import PurchaseReturn as _PR

    for model, date_field, sign in ((_PI, "invoice_date", 1), (_PR, "return_date", -1)):
        # الفاتورة: tax_code على سطورها؛ المرتجع: من سطر الفاتورة الأصلية
        # (سطور المرتجع بلا tax_code).
        prefetch = ["lines__tax_code"] if model is _PI else ["lines__invoice_line__tax_code", "purchase_invoice"]
        docs = model.objects.filter(
            company=company,
            status__in=("POSTED", "REVERSED"),
            **{f"{date_field}__gte": date_from, f"{date_field}__lte": date_to},
        )
        if branch is not None:
            docs = docs.filter(branch=branch)
        for doc in docs.prefetch_related(*prefetch):
            month = getattr(doc, date_field).strftime("%Y-%m")
            bucket = months.setdefault(month, {"output_tax": Decimal("0"), "input_tax": Decimal("0")})
            split = _purchase_tax_split_for_doc(doc, model)
            bucket["input_tax"] += sign * split["recoverable"]
        # العكس في شهر قيد العكس لا في شهر المستند.
        for doc in _reversed_within_period(model, company, date_from, date_to, branch=branch):
            entry = doc.journal_entry.reversals.order_by("entry_date").first() if doc.journal_entry_id else None
            when = entry.entry_date if entry is not None else getattr(doc, date_field)
            bucket = months.setdefault(when.strftime("%Y-%m"), {"output_tax": Decimal("0"), "input_tax": Decimal("0")})
            split = _purchase_tax_split_for_doc(doc, model)
            bucket["input_tax"] -= sign * split["recoverable"]
    return [
        {
            "month": month,
            "output_tax": _money(v["output_tax"]),
            "input_tax": _money(v["input_tax"]),
            "net": _money(v["output_tax"] - v["input_tax"]),
        }
        for month, v in sorted(months.items())
    ]


def _purchase_tax_split_for_doc(doc, model):
    """تقسيم ضريبة مستند شراء واحد (فاتورة/مرتجع) — بالأساسي."""
    from purchasing.services import (
        invoice_discount_fc,
        purchase_return_discount_fc,
        split_tax_totals,
    )

    if model is PurchaseReturn and getattr(doc, "purchase_invoice_id", None):
        rate = Decimal(str(doc.purchase_invoice.exchange_rate))
    else:
        rate = Decimal(str(getattr(doc, "exchange_rate", None) or "1"))
    lines = list(doc.lines.all())
    # خصم المورّد جزء من أساس الضريبة، وبدونه يزيد غير القابل للاسترداد
    # في التقرير عن الذي رُحّل فعلًا على 2100/1200 — نفس خطأ الترحيل.
    if model is PurchaseReturn:
        discount_fc = purchase_return_discount_fc(getattr(doc, "purchase_invoice", None), lines)
    else:
        discount_fc = invoice_discount_fc(doc)
    split = split_tax_totals(lines, discount=discount_fc)
    nonrec = (split["non_recoverable"] * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    return {
        "recoverable": (Decimal(doc.tax_total) - nonrec).quantize(CENT, rounding=ROUND_HALF_UP),
        "non_recoverable": nonrec,
    }


def _restaurant_tax_totals(company, date_from, date_to, branch=None) -> dict:
    """ضريبة طلبات المطعم على 2100 داخل الفترة — من قيود الخزينة المرتبطة بها.

    طلب المطعم يرحّل ضريبته إلى 2100 بقيد قبض خزينة، والمرتجع والإلغاء
    يعكسانها بقيد صرف. إقرار القيمة المضافة كان يُبنى من مستندات المبيعات
    وحدها (فواتير/مرتجعات/مستخلصات/طبية)، فطلب المطعم لم يدخل مخرجات شهره
    إطلاقًا: ضريبته تقف في 2100 فتظهر كرصيد افتتاحي في إقرار الشهر التالي
    فقط — ضريبة شهر تُعلن في شهر آخر.

    المصدر هو الدفتر لا المستند: مجموع (دائن − مدين) على 2100 في قيود
    الخزينة التابعة لطلب/مرتجع/إلغاء طلب مطعم داخل الفترة. بذلك يدخل
    القبض والمرتجع والإلغاء بنفس إشاراتها في الدفتر، بلا حساب مكرر.

    المفاتيح الإضافية كلها من نفس القيود لا من المستندات:
    ``orders`` و``returns`` أعداد مستندات مختلفة ظاهرة في القيود،
    و``subtotal`` إيراد 4000 في القيود نفسها (الطلب يرحّل الإيراد على
    4000 والضريبة على 2100 في قيد واحد)، و``returns_tax`` الجزء الضريبي
    من قيود المرتجعات والإلغاءات.
    """
    from accounting.services import EFFECTIVE_STATUSES
    from treasury.models import TreasuryTransaction

    empty = {
        "count": 0,
        "orders": 0,
        "returns": 0,
        "subtotal": ZERO,
        "tax": ZERO,
        "returns_tax": ZERO,
    }
    # قراءة تقرير لا تكتب: الحساب الغائب يعني لا قيود عليه أصلًا،
    # فلا يُنشأ 2100/4000 في شجرة الشركة لمجرد فتح تقرير الضريبة
    # (مطاعم 11). الإنشاء مكانه الترحيل لا القراءة.
    try:
        _vat_row = vat_account(company)
    except ValueError:
        _vat_row = None
    account_pk = _vat_row.pk if _vat_row is not None else None
    revenue_pk = ChartOfAccount.objects.filter(company=company, code="4000").values_list("pk", flat=True).first()
    if account_pk is None and revenue_pk is None:
        return empty
    transactions = TreasuryTransaction.objects.filter(company=company).filter(
        Q(restaurant_order__isnull=False)
        | Q(restaurant_order_return__isnull=False)
        | Q(restaurant_order_cancellation__isnull=False)
    )
    if branch is not None:
        transactions = transactions.filter(journal_entry__branch=branch)
    # القيد مرتبط بالحركة بعمود المفتاح لا بوسم المصدر: قيود الخزينة
    # تُوسم source_type="treasury_transaction" بلا source_id، فالربط من
    # الحركة إلى قيدها (journal_entry_id) هو الطريق الصحيح.
    rows = list(transactions.values("id", "journal_entry_id", "restaurant_order", "restaurant_order_return"))
    entry_ids = sorted({row["journal_entry_id"] for row in rows if row["journal_entry_id"]})
    if not entry_ids:
        return empty
    # المرتجع والإلغاء لهما إشارة معاكسة في الدفتر، ويُفصلان هنا للعرض.
    reversing_entries = {
        row["journal_entry_id"]
        for row in rows
        if row["journal_entry_id"] and (row["restaurant_order_return"] or not row["restaurant_order"])
    }
    totals = (
        JournalLine.objects.filter(
            entry__company=company,
            entry__status__in=EFFECTIVE_STATUSES,
            entry_id__in=entry_ids,
            # تاريخ القيد هو تاريخ الحركة: ضريبة الشهر تدخل شهرها وحده.
            entry__entry_date__gte=date_from,
            entry__entry_date__lte=date_to,
            account_id__in=[pk for pk in (account_pk, revenue_pk) if pk is not None],
        )
        .values("entry_id", "account_id")
        .annotate(credit=Sum("credit"), debit=Sum("debit"))
    )
    in_period = set()
    tax = ZERO
    subtotal = ZERO
    returns_tax = ZERO
    for row in totals:
        in_period.add(row["entry_id"])
        net = (row["credit"] or ZERO) - (row["debit"] or ZERO)
        if row["account_id"] == account_pk:
            tax += net
            if row["entry_id"] in reversing_entries:
                returns_tax += net
        else:
            subtotal += net
    return {
        "count": len(in_period),
        # عدّات الفترة وحدها: كانت كل التاريخ، فتقرير شهر يعدّ طلبات سنوات.
        "orders": len(
            {
                row["restaurant_order"]
                for row in rows
                if row["restaurant_order"] and row["journal_entry_id"] in in_period
            }
        ),
        "returns": len(
            {
                row["restaurant_order_return"]
                for row in rows
                if row["restaurant_order_return"] and row["journal_entry_id"] in in_period
            }
        ),
        "subtotal": subtotal.quantize(CENT, rounding=ROUND_HALF_UP),
        "tax": tax.quantize(CENT, rounding=ROUND_HALF_UP),
        "returns_tax": returns_tax.quantize(CENT, rounding=ROUND_HALF_UP),
    }


def _other_input_tax_sources(company, date_from, date_to, branch=None) -> dict:
    """ضريبة مدخلات على 2100 من مستندات غير فواتير الشراء.

    الاستيراد (بيان جمركي)، والمصروف المقدم الخاضع، وشهادة مقاول الباطن:
    كلها تُقيَّد مدينًا على 2100 بلا فاتورة شراء. فكانت تسقط من سطر
    المدخلات في الإقرار وتظهر «حركات أخرى» — الصافي صحيح والتصنيف غلط،
    وأي مراجعة أو تقديم بالأرقام دي يقرأ مدخلات أقل من الحقيقة.

    المصدر هنا المستندات لا الدفتر: حركة 2100 غير المفسّرة تُحسب في
    `tax.vat_other_movements` من الفرق بين الدفتر والمستندات، فإضافة هذه
    المصادر إلى المدخلات تُنقص «حركات أخرى» بالمقدار نفسه ولا تغيّر
    صافي الإقرار.
    """
    from accruals.models import Prepayment
    from contracting.models import SubcontractorCertificate
    from foreigntrade.models import CustomsDeclaration

    customs = CustomsDeclaration.objects.filter(
        # البيان بلا شركة مباشرة: شركته شركة شحنته.
        shipment__company=company,
        status=CustomsDeclaration.Status.POSTED,
        declaration_date__gte=date_from,
        declaration_date__lte=date_to,
        vat_amount__gt=0,
    )
    if branch is not None:
        customs = customs.filter(shipment__branch=branch)
    customs_total, customs_count = customs.aggregate(total=Sum("vat_amount"), count=Count("id")).values()

    prepayments = Prepayment.objects.filter(
        company=company,
        status__in=(Prepayment.Status.ACTIVE, Prepayment.Status.COMPLETED),
        record_date__gte=date_from,
        record_date__lte=date_to,
        tax_amount__gt=0,
    )
    if branch is not None:
        prepayments = prepayments.filter(branch=branch)
    prepaid_total, prepaid_count = prepayments.aggregate(total=Sum("tax_amount"), count=Count("id")).values()

    certificates = SubcontractorCertificate.objects.filter(
        company=company,
        status=SubcontractorCertificate.Status.APPROVED,
        certificate_date__gte=date_from,
        certificate_date__lte=date_to,
        tax_amount__gt=0,
    )
    if branch is not None:
        # نفس نطاق تقرير خصم المنبع: فرع المشروع، والمشروع بلا فرع يظهر
        # في كل الفروع (شهادة بلا فرع لا تختفي من شريحة فرع).
        certificates = certificates.filter(
            Q(contract__project__branch=branch) | Q(contract__project__branch__isnull=True)
        )
    cert_total, cert_count = certificates.aggregate(total=Sum("tax_amount"), count=Count("id")).values()

    customs_money = (customs_total or ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
    prepaid_money = (prepaid_total or ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
    cert_money = (cert_total or ZERO).quantize(CENT, rounding=ROUND_HALF_UP)
    return {
        "customs": customs_money,
        "prepayments": prepaid_money,
        "certificates": cert_money,
        "total": (customs_money + prepaid_money + cert_money).quantize(CENT, rounding=ROUND_HALF_UP),
        "counts": {"customs": customs_count or 0, "prepayments": prepaid_count or 0, "certificates": cert_count or 0},
    }


def sales_tax(company, date_from, date_to, branch=None) -> dict:
    """ملخص ضريبة المبيعات والمشتريات — من الضريبة المخزنة على الفواتير
    المرحّلة فقط (مسودة/معكوسة تُستبعد؛ المعكوسة أُلغي أثرها بقيد عكسي).

    ضريبة المخرجات = ضريبة فواتير المبيعات − مرتجعاتها + ضريبة مستخلصات المقاولات المعتمَدة.
    ضريبة المدخلات = ضريبة فواتير الشراء − ضريبة مرتجعات الموردين،
    والقابلة للاسترداد منها فقط — غير القابلة (مثل ضريبة جدول 5%)
    تكلفة مرسملة على المخزون (1200) لا على ضريبة المدخلات (2100)،
    فالإقرار يعرض 140 لا 190 في مثال 140 + 50، ويطابق رصيد 2100.
    الصافي المستحق = المخرجات − المدخلات (سالب = رصيد دائن مرحّل).
    النسب من بنود الفواتير نفسها — لا يوجد معدل ضريبة موحد في النظام.
    """
    sales = _posted_tax_totals(SalesInvoice, company, date_from, date_to, "invoice_date", branch=branch)
    sales_ret = _posted_tax_totals(SalesReturn, company, date_from, date_to, "return_date", branch=branch)
    purch = _purchase_tax_split(PurchaseInvoice, company, date_from, date_to, "invoice_date", branch=branch)
    purch_ret = _purchase_tax_split(PurchaseReturn, company, date_from, date_to, "return_date", branch=branch)
    contracting = _contracting_tax_totals(company, date_from, date_to, branch=branch)
    medical = _medical_tax_totals(company, date_from, date_to, branch=branch)
    restaurant = _restaurant_tax_totals(company, date_from, date_to, branch=branch)
    # دفعات العملاء المقدمة: ضريبتها استحقت يوم القبض لا يوم الفاتورة، فتُعلن
    # في إقرار شهر القبض، وتخرج سالبةً من سطرها في شهر التخصيص على الفاتورة
    # (ضريبة الفاتورة تُعلن هناك) أو الرد — فلا تُعلن مرتين ولا تغيب شهرًا.
    from retail.services import customer_advance_tax_events

    advances = customer_advance_tax_events(company, date_from, date_to, branch=branch)
    output_tax = (
        sales["tax"] - sales_ret["tax"] + contracting["tax"] + medical["tax"] + restaurant["tax"] + advances["tax"]
    )
    # المدخلات من كل مصادرها: فواتير الشراء ناقص مرتجعاتها، زائد ما يُقيَّد
    # على 2100 بلا فاتورة شراء (استيراد · مصروف مقدم خاضع · شهادة باطن).
    other_inputs = _other_input_tax_sources(company, date_from, date_to, branch=branch)
    input_tax = purch["recoverable"] - purch_ret["recoverable"] + other_inputs["total"]
    net = output_tax - input_tax
    # رصيد 2100 المرحّل من قبل الفترة: صافي الفترة وحده كان يعرض مستحقًا
    # 1,400 بينما الإقرار بعد مرحّل مدين 5,000 (مدخلات زائدة) هو −3,600.
    try:
        _vat_account = vat_account(company)
    except ValueError:
        _vat_account = None
    opening_payable = (
        -_ledger_balance_as_of(
            company, "2100", date_from - datetime.timedelta(days=1), branch=branch, account=_vat_account
        )
        if _vat_account is not None
        else Decimal("0")
    )
    net_after_carryforward = opening_payable + net
    return {
        "company": company.id,
        "country": company.country,
        "country_name_ar": get_tax_pack(company.country)["name_ar"],
        "date_from": str(date_from),
        "date_to": str(date_to),
        "note_ar": "الضريبة من واقع الفواتير المرحّلة فقط؛ نسبتها من بنود "
        "كل فاتورة (لا يوجد معدل ضريبة موحد في النظام). ضريبة المدخلات "
        "القابلة للاسترداد فقط؛ غير القابلة تكلفة لا تدخل الإقرار.",
        "output": {
            "sales_invoices": sales["count"],
            "sales_subtotal": _money(sales["subtotal"]),
            "sales_tax": _money(sales["tax"]),
            "sales_returns": sales_ret["count"],
            "sales_returns_tax": _money(sales_ret["tax"]),
            "contracting_billings": contracting["count"],
            "contracting_subtotal": _money(contracting["subtotal"]),
            "contracting_tax": _money(contracting["tax"]),
            "medical_invoices": medical["count"],
            "medical_subtotal": _money(medical["subtotal"]),
            "medical_tax": _money(medical["tax"]),
            # ضريبة طلبات المطعم: تُرحَّل إلى 2100 بقيد خزينة، فتُقرأ من
            # الدفتر داخل شهرها لا كرصيد افتتاحي في الشهر التالي.
            "restaurant_orders": restaurant["count"],
            "restaurant_orders_distinct": restaurant["orders"],
            "restaurant_returns": restaurant["returns"],
            "restaurant_subtotal": _money(restaurant["subtotal"]),
            "restaurant_tax": _money(restaurant["tax"]),
            "restaurant_returns_tax": _money(restaurant["returns_tax"]),
            # دفعات مقدمة: قبض موجب وتخصيص/رد سالب داخل الشهر.
            "advance_deposits": advances["advances"],
            "advance_allocations": advances["allocations"],
            "advance_refunds": advances["refunds"],
            "advance_subtotal": _money(advances["subtotal"]),
            "advance_tax": _money(advances["tax"]),
            "net_output_tax": _money(output_tax),
        },
        "input": {
            "purchase_invoices": purch["count"],
            "purchase_subtotal": _money(purch["subtotal"]),
            "purchase_tax": _money(purch["tax"]),
            "purchase_tax_recoverable": _money(purch["recoverable"]),
            "purchase_tax_non_recoverable": _money(purch["non_recoverable"]),
            "purchase_returns": purch_ret["count"],
            "purchase_returns_tax": _money(purch_ret["recoverable"]),
            "purchase_returns_tax_non_recoverable": _money(purch_ret["non_recoverable"]),
            # تفصيل المصادر الأخرى — صفر يعني لا مستند من نوعه في الفترة.
            "customs_import_tax": _money(other_inputs["customs"]),
            "customs_declarations": other_inputs["counts"]["customs"],
            "prepayment_tax": _money(other_inputs["prepayments"]),
            "prepayments": other_inputs["counts"]["prepayments"],
            "subcontractor_certificate_tax": _money(other_inputs["certificates"]),
            "subcontractor_certificates": other_inputs["counts"]["certificates"],
            "other_sources_tax": _money(other_inputs["total"]),
            "net_input_tax": _money(input_tax),
        },
        "net_payable": _money(net_after_carryforward),
        "period_net": _money(net),
        "opening_carryforward": _money(opening_payable),
        "net_is_credit": net_after_carryforward < 0,
        "monthly": _sales_tax_monthly(company, date_from, date_to, branch=branch),
        # نطاق العرض: شريحة فرع أو الشركة كلها — الشاشة تعرض التنبيه كما هو.
        "branch_id": getattr(branch, "pk", branch) if branch is not None else None,
        "branch_name": getattr(branch, "name", None) if branch is not None else None,
        "branch_scope_note_ar": (
            "أرقام هذا العرض شريحة فرع واحد فقط، وليست رقم الإقرار: الإقرار الضريبي على مستوى الشركة كلها."
            if branch is not None
            else "الأرقام على مستوى الشركة كلها (كل الفروع) — نطاق الإقرار."
        ),
    }


# ---------------------------------------------------------------------------
# دفتر الأستاذ العام + دفتر الأستاذ المساعد + المصروف التحليلي
# ---------------------------------------------------------------------------


def _signed_balance(kind, debit, credit):
    """صافي سطر في الاتجاه الطبيعي للحساب: أصول/مصروفات = مدين − دائن،
    والباقي (خصوم/حقوق ملكية/إيرادات) = دائن − مدين."""
    net = Decimal(debit or "0") - Decimal(credit or "0")
    if kind in ("liability", "equity", "revenue"):
        net = -net
    return net.quantize(CENT, rounding=ROUND_HALF_UP)


def general_ledger(company, account, date_from, date_to, branch=None, page=None, page_size=None) -> dict:
    """دفتر الأستاذ العام لحساب واحد: رصيد افتتاحي + حركات مرتبة زمنيًا
    مع رصيد متحرك بعد كل سطر + مجاميع + رصيد ختامي.

    القاعدة: القيود الفعّالة فقط (مرحّلة + معكوسة يلغيها قيد العكس،
    عبر effective_journal_lines)؛ المسودة مستبعدة. الرصيد في الاتجاه
    الطبيعي للحساب، والختامي = الافتتاحي + صافي الفترة.
    branch: قصر الافتتاحي والحركات على قيود الفرع نفسه فيطابق
    الختامي رصيد الحساب في ميزان مراجعة الفرع؛ بلا فرع (None)
    كل القيود شاملًا بلا فرع.

    الترقيم (اختياري): page_size يرجّع صفحة واحدة من الحركات فقط، لكن
    الرصيد الافتتاحي والمجاميع والرصيد الختامي تُحسب على الفترة كاملة من
    SQL، لا من الصفحة المعروضة. الرصيد المتحرك داخل الصفحة يبدأ من مجموع
    كل ما قبلها في الفترة. بدون page_size السلوك كما كان: كل الحركات.
    """
    base = effective_journal_lines(company).filter(account=account)
    if branch is not None:
        base = base.filter(branch_line_q(branch))
    _op = base.filter(entry__entry_date__lt=date_from).aggregate(d=Sum("debit"), c=Sum("credit"))
    opening = _signed_balance(account.kind, _op["d"], _op["c"])
    period = base.filter(entry__entry_date__gte=date_from, entry__entry_date__lte=date_to)
    _tot = period.aggregate(d=Sum("debit"), c=Sum("credit"), n=Count("id"))
    total_debit = _tot["d"] or Decimal("0")
    total_credit = _tot["c"] or Decimal("0")
    period_rows = _tot["n"] or 0
    closing = opening + _signed_balance(account.kind, total_debit, total_credit)
    cols = (
        "entry__entry_date",
        "entry__number",
        "entry__id",
        "entry__status",
        "description",
        "entry__description",
        "debit",
        "credit",
        "id",
        # مصدر القيد: بيان السطر يفتح المستند الأصلي مباشرة (فاتورة/سند)
        # بدل ما يعدّي على شاشة القيود. القيد اليدوي بلا مصدر يبقى نصًا.
        "entry__source_type",
        "entry__source_id",
    )
    ordered = period.order_by("entry__entry_date", "entry__id", "id")
    pagination = None
    if page_size is not None:
        page_size = max(1, min(int(page_size), 1000))
        page = max(1, int(page or 1))
        total_rows = period_rows
        # صفحة خارج المدى تُضبط على آخر صفحة بدل أن ترجع سطورًا فارغة
        # مع إجماليات صحيحة (كانت تعرض «صفحة 99 من 1»).
        _total_pages = (total_rows + page_size - 1) // page_size
        page = min(page, _total_pages) if _total_pages else 1
        offset = (page - 1) * page_size
        rows = list(ordered.values_list(*cols)[offset : offset + page_size])
        if rows:
            f_date, _n, f_eid, _s, _d, _ed, _dr, _cr, f_lid, _st, _sid = rows[0]
            _pre = period.filter(
                Q(entry__entry_date__lt=f_date)
                | Q(entry__entry_date=f_date, entry__id__lt=f_eid)
                | Q(entry__entry_date=f_date, entry__id=f_eid, id__lt=f_lid)
            ).aggregate(d=Sum("debit"), c=Sum("credit"))
            running = opening + _signed_balance(account.kind, _pre["d"], _pre["c"])
        else:
            running = closing
        total_pages = _total_pages
        pagination = {
            "page": page,
            "page_size": page_size,
            "total_rows": total_rows,
            "total_pages": total_pages,
            "has_next": page < total_pages,
            "has_prev": page > 1,
        }
    else:
        rows = ordered.values_list(*cols).iterator(chunk_size=5000)
        running = opening
    lines = []
    for e_date, e_number, e_id, e_status, l_desc, e_desc, debit, credit, _lid, e_src_type, e_src_id in rows:
        running += _signed_balance(account.kind, debit, credit)
        lines.append(
            {
                "date": str(e_date),
                "entry_number": e_number,
                "entry_id": e_id,
                "entry_status": e_status,
                "description": l_desc or e_desc,
                "debit": _money(debit),
                "credit": _money(credit),
                "balance": _money(running),
                # نوع ورقة المستند الأصلي ("" لقيد بلا مستند) ورقمه — الواجهة
                # تبني منهما رابط «فتح المستند» على بيان السطر.
                "source_document_type": journal_document_type(e_src_type or ""),
                "source_id": str(e_src_id or ""),
            }
        )
    result = {
        "company": company.id,
        "branch_id": branch.pk if branch else None,
        "account": account.code,
        "account_name": account.name_ar,
        "kind": account.kind,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "opening_balance": _money(opening),
        "lines": lines,
        "totals": {"debit": _money(total_debit), "credit": _money(total_credit)},
        "closing_balance": _money(closing),
    }
    if pagination is not None:
        result["pagination"] = pagination
    return result


def _fx_revaluation_moves(company, *, partner, partner_type, branch):
    """حركات فروق إعادة التقييم على شريك: الصف (+) وعكسه (−).

    الصف الذي عُكس قيده من شاشة القيود يبقى حالته POSTED وقيده REVERSED —
    أثره ملغًى فيُستبعد. والعكس الصريح (reverse_invoice_revaluation)
    يظهر حركة مستقلة بتاريخ قيد العكس بقيمة سالبة، وإلا اختلاف الكشف عن
    رصيد 1100/2000 في الشهر الذي وقع فيه العكس.
    """
    from accounting.models import JournalEntry
    from currency.models import FxInvoiceRevaluation

    if partner_type == "customer":
        kind = FxInvoiceRevaluation.InvoiceKind.SALES
        partner_filter = {"sales_invoice__customer": partner}
        branch_filter = {"sales_invoice__branch": branch} if branch is not None else {}
    else:
        kind = FxInvoiceRevaluation.InvoiceKind.PURCHASE
        partner_filter = {"purchase_invoice__supplier": partner}
        branch_filter = {"purchase_invoice__branch": branch} if branch is not None else {}
    rows = FxInvoiceRevaluation.objects.filter(
        company=company,
        invoice_kind=kind,
        status__in=[FxInvoiceRevaluation.Status.POSTED, FxInvoiceRevaluation.Status.REVERSED],
        **partner_filter,
        **branch_filter,
    ).select_related("journal_entry", "reversal_journal", "sales_invoice", "purchase_invoice")
    moves = []
    for row in rows:
        document = row.sales_invoice or row.purchase_invoice
        number = document.number if document is not None else ""
        posted = row.journal_entry is not None and row.journal_entry.status == JournalEntry.Status.POSTED
        explicit_reversal = row.reversal_journal_id is not None
        # الصف المعكوس صراحةً (reverse_invoice_revaluation) كان مرحّلًا ثم
        # عُكس، فيظهر هو وعكسه معًا. المعكوس من شاشة القيود (قيده REVERSED
        # بلا عكس صريح) أثره ملغًى تمامًا فلا يظهر.
        if posted or explicit_reversal:
            moves.append((row.as_of_date, 4, "إعادة تقييم عملة", number, row.difference))
        if explicit_reversal and row.reversal_journal.status == JournalEntry.Status.POSTED:
            moves.append((row.reversal_journal.entry_date, 4, "عكس إعادة تقييم عملة", number, -row.difference))
    return moves


def partners_movements(
    company, date_from, date_to, partner_type=None, partner=None, doc_types=None, branch=None
) -> dict:
    """حركات كل العملاء والموردين في جدول واحد — لا كشفًا لكل طرف.

    نفس منطق `partner_statement` حرفيًا (كل الحركات، الرصيد الافتتاحي،
    بلا فلتر حالة) لأن كل صف يُبنى من الكشف نفسه، فلا يختلف رقم الشاشة
    المجمّعة عن كشف الطرف الواحد. الفرق أنها تجمع صفوف الأطراف كلها في
    قائمة واحدة مرتّبة بالتاريخ.

    الأداء: الشيكات المؤجلة (استعلام ثقيل على مستوى الشركة) تُحسب مرة
    واحدة وتُشارك بين الأطراف عبر `shared_cache`، فتكلفة الطلب لا تتضاعف
    بعدد الأطراف في هذا المصدر.

    partner_type: customer / supplier / None (الاثنان).
    partner: طرف واحد (يُستخدم مع partner_type أو يُستنتج نوعه).
    doc_types: قائمة أسماء حركات عربية للتصفية (None = الكل).

    الفاتورة النقدية/البنكية لا تمسّ الذمة فلا يعرضها الكشف، وكان عميل
    كل مبيعاته نقدي يختفي من الشاشة تمامًا. تُعرض هنا كسطرين متقابلين
    (الفاتورة مدين + سدادها الفوري دائن) صافيهما صفر: الرصيد يبقى مطابقًا
    لـ1100، والإجماليان يبقيان حركة الحساب وحدها.
    """
    from partners.models import Customer, Supplier

    selected = []
    if partner is not None:
        ptype = partner_type if partner_type in ("customer", "supplier") else None
        if ptype is None:
            ptype = "customer" if isinstance(partner, Customer) else "supplier"
        selected.append((ptype, partner))
    else:
        wanted = partner_type if partner_type in ("customer", "supplier") else None
        if wanted in (None, "customer"):
            selected += [("customer", row) for row in Customer.objects.filter(company=company).order_by("name")]
        if wanted in (None, "supplier"):
            selected += [("supplier", row) for row in Supplier.objects.filter(company=company).order_by("name")]

    allowed = set(doc_types) if doc_types else None
    shared_cache = {}
    rows = []
    total_debit = Decimal("0")
    total_credit = Decimal("0")
    closing = {}
    cash_from = date_from if date_from is not None else datetime.date(1900, 1, 1)
    # الفواتير النقدية لكل العملاء في استعلام واحد: الاستعلام داخل حلقة
    # الشركاء كان يضيف استعلامًا لكل عميل — تقرير على كل العملاء يصير
    # مئات الاستعلامات لمجرد سطرين صافيهما صفر.
    cash_sales_by_customer = {}
    customer_ids = [party.pk for ptype, party in selected if ptype == "customer"]
    if customer_ids:
        from retail.models import SalesInvoice as _CashSalesInvoice

        for invoice in (
            _CashSalesInvoice.objects.filter(
                company=company,
                customer_id__in=customer_ids,
                # المختلط كذلك: فاتورة مسدَّدة بالكامل عند البيع (لا تمسّ 1100)
                # كانت تسقط من الكشف بفلتر الطريقة وحده، فيظهر عميل كل مبيعاته
                # مختلطة بلا حركة وتقل إجماليات الكشف عن مبيعاته.
                payment_method__in=(
                    _CashSalesInvoice.PaymentMethod.CASH,
                    _CashSalesInvoice.PaymentMethod.BANK,
                    _CashSalesInvoice.PaymentMethod.MIXED,
                ),
                status=_CashSalesInvoice.Status.POSTED,
                invoice_date__gte=cash_from,
                invoice_date__lte=date_to,
                **({"branch": branch} if branch is not None else {}),
            )
            .order_by("invoice_date", "id")
            .only("id", "customer_id", "number", "invoice_date", "total")
        ):
            cash_sales_by_customer.setdefault(invoice.customer_id, []).append(invoice)
    for ptype, party in selected:
        payload = partner_statement(company, ptype, party, date_from, date_to, branch=branch, shared_cache=shared_cache)
        ledger_balances = [(line["date"], Decimal(line["balance"])) for line in payload["lines"]]
        seq = 0

        def _balance_at(day):
            """رصيد الذمة كما هو في تاريخ الحركة — الحركة النقدية لا تغيّره."""
            balance = Decimal("0")
            for line_day, line_balance in ledger_balances:
                if line_day <= day:
                    balance = line_balance
            return balance

        for line in payload["lines"]:
            opening_line = line["doc_type"] in ("رصيد افتتاحي", "رصيد ما قبل الفترة")
            if allowed is not None and line["doc_type"] not in allowed:
                continue
            rows.append(
                {
                    "date": line["date"],
                    "partner_id": party.pk,
                    "partner_name": party.name,
                    "partner_type": ptype,
                    "doc_type": line["doc_type"],
                    "number": line["number"],
                    "debit": line["debit"],
                    "credit": line["credit"],
                    "balance": line["balance"],
                    "is_opening": opening_line,
                    "is_cash_sale": False,
                    "_seq": seq,
                }
            )
            seq += 1
            # الإجماليات لحركات الفترة فقط: سطر الافتتاحي نقطة بداية لا حركة،
            # وجمعه مع الفاتورة يضاعف الرقم.
            if not opening_line:
                total_debit += Decimal(line["debit"])
                total_credit += Decimal(line["credit"])
        # الفاتورة النقدية/البنكية لا تمسّ الذمة (1100) فلا يعرضها الكشف،
        # فعميل كل مبيعاته نقدي كان يختفي من الشاشة تمامًا ويبدو أن العملاء
        # لا يعملون. يُعرض هنا كسطرين متقابلين — الفاتورة (مدين) وسدادها
        # الفوري (دائن) — صافيهما صفر: العميل يظهر بحركاته، والرصيد يبقى
        # مطابقًا لرصيد 1100 بالحرف، والإجماليان لا يتأثران (حركة نقدية لا
        # تدخل إجمالي حركة الحساب، تمامًا كسطر الرصيد الافتتاحي).
        if ptype == "customer":
            for invoice in cash_sales_by_customer.get(party.pk, ()):
                amount = invoice.total
                if amount is None or amount == 0:
                    continue
                balance = _money(_balance_at(str(invoice.invoice_date)))
                for label, debit, credit in (
                    ("فاتورة مبيعات نقدية", amount, Decimal("0")),
                    ("سداد فوري للفاتورة النقدية", Decimal("0"), amount),
                ):
                    if allowed is not None and label not in allowed:
                        continue
                    rows.append(
                        {
                            "date": str(invoice.invoice_date),
                            "partner_id": party.pk,
                            "partner_name": party.name,
                            "partner_type": ptype,
                            "doc_type": label,
                            "number": invoice.number or "",
                            "debit": _money(debit),
                            "credit": _money(credit),
                            "balance": balance,
                            "is_opening": False,
                            "is_cash_sale": True,
                            "_seq": seq,
                        }
                    )
                    seq += 1
        closing[party.pk] = payload["closing_balance"]

    rows.sort(key=lambda row: (row["date"], row["partner_name"], row["number"], row["_seq"]))
    for row in rows:
        row.pop("_seq", None)
    return {
        "company": company.id,
        "date_from": rows[0]["date"] if rows and date_from is None else str(date_from or ""),
        "date_to": str(date_to),
        "partner_type": partner_type or "all",
        "rows": rows,
        "totals": {"debit": _money(total_debit), "credit": _money(total_credit)},
        "row_count": len(rows),
        "partners_count": len(selected),
        "doc_types": sorted({row["doc_type"] for row in rows}),
        "closing_balances": {str(pid): value for pid, value in closing.items()},
    }


def _cheque_numbers_by_document(company, shared_cache=None):
    """{معرّف دفعة المورّد: رقم الشيك} و{معرّف إيصال العميل: رقم الشيك}.

    كشف الحساب يبني حركاته من المستندات، فالشيك الصادر يظهر «دفعة لمورّد»
    والشيك الوارد «إيصال تحصيل» — ورقم الشيك يضيع، وصاحب الشيك لا يجد
    حركته فى كشفه. هنا يُقرأ الرقم من الشيك نفسه: قيد الإصدار المؤجل، أو
    الدفعة/الإيصال الذى أنشأه التحصيل.
    """
    from cheques.models import Cheque

    # استعلام واحد لكل الشركة: شاشة حركات كل الأطراف تستدعي الكشف لكل طرف،
    # فبلا التخزين المشترك يتكرر الاستعلام نفسه مرة لكل طرف (اختبار الأداء
    # يشترط ≤٢ على ٤٠ طرفًا).
    if shared_cache is not None and "cheque_numbers" in shared_cache:
        return shared_cache["cheque_numbers"]
    by_payment = {}
    by_receipt = {}
    rows = Cheque.objects.filter(company=company).values(
        "cheque_number", "post_dated_issue_payment_id", "clearance_payment_id", "clearance_receipt_id"
    )
    for row in rows:
        number = row["cheque_number"]
        for key in (row["post_dated_issue_payment_id"], row["clearance_payment_id"]):
            if key:
                by_payment[key] = number
        if row["clearance_receipt_id"]:
            by_receipt[row["clearance_receipt_id"]] = number
    result = (by_payment, by_receipt)
    if shared_cache is not None:
        shared_cache["cheque_numbers"] = result
    return result


def _exchange_references(company, partner, partner_type):
    """رقم مستند التبديل لكل مستند وُلد منه — مرجع على سطر كشف الشريك.

    التبديل يُرحّل مستندين (مرتجع + فاتورة البديل) ويظهران سطرين في
    الكشف حتى يبقى الكشف مطابقًا لرصيد 1100/2000 بالقرش؛ ورقم التبديل
    على السطرين يجعل القارئ يعرف أنهما مستند واحد بلا أي تجميع للعرض.
    """
    refs = {"invoice": {}, "return": {}}
    if partner_type == "customer":
        from retail.models import ProductExchange

        rows = ProductExchange.objects.filter(company=company, customer=partner).values_list(
            "replacement_invoice_id", "sales_return_id", "number"
        )
    else:
        from purchasing.models import SupplierExchange

        rows = SupplierExchange.objects.filter(company=company, supplier=partner).values_list(
            "replacement_invoice_id", "purchase_return_id", "number"
        )
    for invoice_id, return_id, number in rows:
        if invoice_id:
            refs["invoice"][invoice_id] = number
        if return_id:
            refs["return"][return_id] = number
    return refs


def _with_exchange_ref(label, number):
    """يضيف مرجع التبديل إلى نص السطر (نص فقط، بلا أثر على المبالغ)."""
    return f"{label} · مرجع تبديل {number}" if number else label


def partner_statement(company, partner_type, partner, date_from, date_to, branch=None, shared_cache=None) -> dict:
    """دفتر الأستاذ المساعد — كشف حساب عميل أو مورّد.

    المبالغ بالقيمة الدفترية في حساب الذمم (1100/2000) لا بالنقد:
    - الفاتورة بصافي خصم المنبع (total − wht).
    - إعادة تقييم العملة لكل فاتورة سطر مستقل بفرقها.
    - التحصيل/الدفع بمبلغ سطر الذمم في قيده (القيمة الدفترية
      المسددة)، وفرق العملة المحقق يبقى في 4710/5710 لا في الكشف.
    - إيصال/دفعة معكوس قيدها مستثناة — أثرها المحاسبي ملغًى.
    بهذا يطابق رصيد الكشف رصيد الدليل دائمًا.
    الرصيد: مدين موجب للعميل، دائن موجب للمورّد.
    branch: فرع واحد — مستندات ذلك الفرع فقط، والرصيد الافتتاحي
    (بلا فرع) يظهر في «كل الفروع» فقط.
    تعديلات الرصيد الافتتاحي (PARTNER-HIST-01): الافتتاحي يُعاد بناؤه
    كما كان عند بداية الفترة — القيمة الحالية ناقص تعديلات مؤرخة من
    بداية الفترة فصاعدًا — وتعديل داخل الفترة يظهر حركة بتاريخ قيده،
    فلا يفسد تعديل ديسمبر كشف نوفمبر.
    """
    _reset_control_codes()
    from currency.models import FxInvoiceRevaluation

    # «كل الحركات» افتراضيًا: date_from=None يعني من أول حركة للطرف لا من
    # أول الشهر — الفترة الافتراضية للشهر الحالي كانت تُخفي كل حركة أقدم
    # منه فيظهر الكشف فاضي ورصيده غير صفر، ويظن المستخدم أن الكشف لا يعمل.
    # الحد الأدنى الثابت للتصفية فقط؛ التاريخ المعروض يُحسب من الحركات نفسها.
    full_history = date_from is None
    if full_history:
        date_from = datetime.date(1900, 1, 1)

    events = []
    advance_events = []
    advance_opening = Decimal("0")

    def _opening_adjustments():
        """قيود تعديل الرصيد الافتتاحي للشريك مع فرقها الموقّع على
        حساب الذمم (موجب = زيادة المستحق). القيود الفعّالة فقط
        (مرحّلة + معكوسة يلغيها قيد عكسها بنفس source_type)."""
        code = _control_code(company, "1100" if partner_type == "customer" else "2000")
        entries = (
            JournalEntry.objects.filter(
                company=company,
                source_type=f"{partner_type}_opening_adjustment",
                source_id=str(partner.pk),
                status__in=EFFECTIVE_STATUSES,
            )
            .prefetch_related("lines__account")
            .order_by("entry_date", "id")
        )
        adjustments = []
        for entry in entries:
            delta = Decimal("0")
            for line in entry.lines.all():
                if line.account.code == code:
                    delta += line.debit - line.credit if partner_type == "customer" else line.credit - line.debit
            if delta:
                adjustments.append((entry.entry_date, entry.number, delta))
        return adjustments

    adjustments = _opening_adjustments() if branch is None else []
    opening_base = Decimal(partner.opening_balance or "0") - sum(
        (delta for adj_date, _number, delta in adjustments if adj_date >= date_from), Decimal("0")
    )

    def _gl_amount(txn, code, side):
        if txn is None or not txn.journal_entry_id:
            return None
        code = _control_code(company, code)
        total = Decimal("0")
        found = False
        for line in txn.journal_entry.lines.select_related("account"):
            if line.account.code == code:
                total += getattr(line, side)
                found = True
        return total if found else None

    def _legacy_settled_carrying(record):
        """صفوف قديمة بلا settled_carrying (قبل BUG-046): اشتقاق القيمة
        الدفترية المسددة من التخصيصات + إعادة التقييم حتى تاريخ السداد.
        لكل تخصيص: المسدد من المستحق الأصلي + نصيبه من فرق إعادة
        التقييم التراكمي حتى تاريخ السداد، بنسبة المسدد إلى المستحق
        الأصلي للفاتورة. بلا تخصيصات لا يمكن النسبة إلى فاتورة فيُعاد
        None ويُستخدم settled_base كما كان."""
        from accounting.models import JournalEntry

        if hasattr(record, "payment_date"):
            allocations = list(record.allocations.select_related("invoice").all())
            record_date = record.payment_date
            field = "purchase_invoice_id"
        else:
            allocations = list(record.allocations.select_related("invoice").all())
            record_date = record.receipt_date
            field = "sales_invoice_id"
        if not allocations:
            return None
        total = Decimal("0")
        for alloc in allocations:
            base = alloc.settled_base if alloc.settled_base is not None else alloc.amount
            invoice = alloc.invoice
            if invoice.currency_id and invoice.currency_id != company.currency_id:
                owed = (invoice.total - (invoice.wht_amount or Decimal("0"))).quantize(CENT, rounding=ROUND_HALF_UP)
                if owed > 0:
                    cumulative = FxInvoiceRevaluation.objects.filter(
                        **{field: invoice.pk},
                        status=FxInvoiceRevaluation.Status.POSTED,
                        journal_entry__status=JournalEntry.Status.POSTED,
                        as_of_date__lte=record_date,
                    ).aggregate(total=Sum("difference"))["total"] or Decimal("0")
                    base = (base + (cumulative * base / owed).quantize(CENT, rounding=ROUND_HALF_UP)).quantize(
                        CENT, rounding=ROUND_HALF_UP
                    )
            total += base
        return total.quantize(CENT, rounding=ROUND_HALF_UP)

    def _settled_amount(record):
        """المبلغ المخصوم من الكشف عند غياب رابط القيد (BUG-046):
        القيمة الدفترية المسددة أولًا، ثم المشتقة للصفوف القديمة بلا
        settled_carrying من التخصيصات وإعادة التقييم، ثم الأصلية، ثم
        النقد. الأصلية وحدها كانت تخصم 50,000 لفاتورة دفتريتها 55,000
        فيختلف الكشف عن 1100/2000."""
        if getattr(record, "settled_carrying", None) is not None:
            return record.settled_carrying
        derived = _legacy_settled_carrying(record)
        if derived is not None:
            return derived
        if record.settled_base is not None:
            return record.settled_base
        return record.amount

    def _return_net(ret):
        invoice = getattr(ret, "sales_invoice", None) or getattr(ret, "purchase_invoice", None)
        rate = getattr(invoice, "wht_rate", None) if invoice is not None else None
        if rate:
            net_sales = ret.subtotal - getattr(ret, "discount_total", Decimal("0"))
            return ret.total - (net_sales * rate / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
        return ret.total

    def _return_move_amount(ret, code, side):
        code = _control_code(company, code)
        """مبلغ حركة المرتجع على الذمة — قيده هو الحكم.

        مرتجع فاتورة أجنبية خفّض 1100/2000 بقيمته الدفترية، ومعها خرج
        نصيبه من فروق إعادة التقييم؛ وقراءة صافي المرتجع الأصلي كانت
        تُبقي في الكشف نصيبًا لا يقابله رصيد في الدليل (البند ١٣). غير
        الأجنبية كما كانت: صافي المرتجع الأصلي.
        """
        invoice = getattr(ret, "sales_invoice", None) or getattr(ret, "purchase_invoice", None)
        if invoice is not None and invoice.currency_id and invoice.currency_id != company.currency_id:
            amount = _gl_amount(ret, code, side)
            if amount is not None:
                return amount
        return _return_net(ret)

    def _moves(flips, journal_id, doc_date, delta, label, reverse_label):
        """حركات المستند على الذمة: الأصل في تاريخه وكل قلبة عكس بتاريخها.

        المستند المعكوس لا يُحذف من الكشف التاريخي: كان فعّالًا من تاريخه
        حتى تاريخ العكس، ثم يظهر العكس بتاريخه هو. بلا هذا كان كشف
        فبراير يُسقط دفعة فبراير لأنها عُكست في مارس، فيزيد الرصيد عن
        رصيد 1100/2000 في الأستاذ لنفس الفترة.
        """
        out = [(doc_date, delta, label)]
        for flip_date, sign in flips.get(journal_id, []):
            # العكس (اتجاه −1) يقلب أثر المستند، وعكس العكس (‎+1) يعيده.
            out.append((flip_date, delta * sign, reverse_label if sign < 0 else label))
        return out

    exchange_refs = _exchange_references(company, partner, partner_type)

    if partner_type == "customer":
        # المعكوسة داخلة بقيد عكسها: الفاتورة كانت فعّالة من تاريخها حتى
        # تاريخ العكس، فاستبعادها كليًا يُسقطها من كشف الشهر القديم نفسه
        # ويجعل الكشف التاريخي لا يطابق ميزان مراجعة الشهر كما في تاريخه.
        invoices = list(
            SalesInvoice.objects.filter(
                company=company,
                customer=partner,
                payment_method=SalesInvoice.PaymentMethod.CREDIT,
                status__in=(SalesInvoice.Status.POSTED, SalesInvoice.Status.REVERSED),
                **({"branch": branch} if branch is not None else {}),
            )
        )
        returns = (
            SalesReturn.objects.filter(
                company=company,
                customer=partner,
                status__in=(SalesReturn.Status.POSTED, SalesReturn.Status.REVERSED),
                **({"branch": branch} if branch is not None else {}),
            )
            .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
            .select_related("sales_invoice")
        )
        receipts = list(
            CustomerReceipt.objects.filter(
                company=company,
                customer=partner,
                status__in=(CustomerReceipt.Status.POSTED, CustomerReceipt.Status.REVERSED),
                **({"branch": branch} if branch is not None else {}),
            )
            .filter(
                Q(treasury_transaction__isnull=True)
                | Q(treasury_transaction__journal_entry__isnull=True)
                | Q(treasury_transaction__journal_entry__status__in=EFFECTIVE_STATUSES)
            )
            .select_related("treasury_transaction__journal_entry")
            .prefetch_related("allocations__invoice")
        )
        _, cheque_by_receipt = _cheque_numbers_by_document(company, shared_cache=shared_cache)
        # عمود المرجع لسطر الشيك: أرقام الفواتير المسدَّدة بالشيك، وإلا رقم الشيك.
        cheque_ref_by_receipt = {
            rcpt.pk: (
                "، ".join(
                    sorted({a.invoice.number for a in rcpt.allocations.all() if a.invoice_id and a.invoice.number})
                )
                or cheque_by_receipt[rcpt.pk]
            )
            for rcpt in receipts
            if rcpt.pk in cheque_by_receipt
        }
        # قرار أحمد ٢٨/١٢: سطر الإيصال في الكشف يوضّح **الفواتير المخصصة**
        # بأرقامها ومبالغها — الربط يبان مش خصمًا أعمى من الرصيد. الإيصال
        # بلا تخصيص يُكتب «غير مخصص». التخصيصات مُجلَبة بـprefetch
        # (allocations__invoice) فلا استعلام إضافي هنا.
        receipt_ref_by_receipt = {}
        for rcpt in receipts:
            parts = [
                f"{alloc.invoice.number} ({alloc.amount:,.2f})"
                for alloc in rcpt.allocations.all()
                if alloc.invoice_id and alloc.invoice and alloc.invoice.number
            ]
            allocated = sum((alloc.amount for alloc in rcpt.allocations.all()), Decimal("0"))
            unallocated = (rcpt.amount or Decimal("0")) - allocated
            detail = "، ".join(parts) if parts else "غير مخصص"
            if parts and unallocated > 0:
                detail = f"{detail} · غير مخصص ({unallocated:,.2f})"
            receipt_ref_by_receipt[rcpt.pk] = f"{rcpt.number} · {detail}"

        from logistics.models import OwnerClaimSettlement

        # مقاصة مطالبة (خصم غير نقدي على فاتورة نقل): قيد مدين ٢١٢٠ / دائن
        # ١١٠٠ يخفّض ذمة العميل بلا نقد. الكشف يبني حركاته من المستندات،
        # فبلا هذا السطر يبقى رصيده أعلى من رصيد ١١٠٠ بمقدار المقاصة.
        claim_settlements = list(
            OwnerClaimSettlement.objects.filter(
                company=company,
                sales_invoice__customer=partner,
                method=OwnerClaimSettlement.Method.DISCOUNT,
                status__in=(
                    OwnerClaimSettlement.Status.POSTED,
                    OwnerClaimSettlement.Status.REVERSED,
                ),
                journal_entry__isnull=False,
                **({"sales_invoice__branch": branch} if branch is not None else {}),
            ).select_related("journal_entry", "sales_invoice")
        )
        # مصادر خصم غير نقدي أخرى على 1100 لا تُبنى من إيصال ولا تخصيص دفعة
        # مقدمة: تطبيق عربون حجز عربية (مدين 2140 / دائن 1100) وتسوية غرامة
        # تأخير مقاولات (مدين 4300 / دائن 1100). بلا سطرها يزيد رصيد الكشف
        # عن رصيد 1100 بنفس المبلغ.
        deposit_applications = _cartrade_deposit_credit_rows(company, date_to, branch=branch, partner=partner)
        tradein_credits = _cartrade_tradein_credit_rows(company, date_to, branch=branch, partner=partner)
        penalty_settlements = _contract_penalty_credits(company, date_to, branch=branch, partner=partner)
        doc_flips = journal_reversal_flips(
            [inv.journal_entry_id for inv in invoices]
            + [ret.journal_entry_id for ret in returns]
            + [
                rcpt.treasury_transaction.journal_entry_id if rcpt.treasury_transaction_id else None
                for rcpt in receipts
            ]
            + [sett.journal_entry_id for sett in claim_settlements]
            + [row["entry_id"] for row in deposit_applications]
            + [row["entry_id"] for row in tradein_credits]
            + [row["entry_id"] for row in penalty_settlements]
        )
        opening = opening_base if branch is None else Decimal("0")
        opening += sum(
            (
                delta
                for inv in invoices
                for move_date, delta, _label in _moves(
                    doc_flips,
                    inv.journal_entry_id,
                    inv.invoice_date,
                    inv.total - (inv.wht_amount or Decimal("0")),
                    "فاتورة مبيعات",
                    "عكس فاتورة مبيعات",
                )
                if move_date < date_from
            ),
            Decimal("0"),
        )
        # بند ٣٢: الشيك الوارد المؤجل المستلَم سدادٌ على 1100 بلا إيصال —
        # بلا سطره هنا يقول الكشف إن الفاتورة مفتوحة بينما الدفتر مسدَّد.
        # الاستلام قبل الفترة يدخل الافتتاحي (كان يظهر حركة داخل فترة
        # استلامه فقط فلا يتصل كشفا شهرين: يناير يغلق 40,000 وفبراير
        # يفتح 100,000)، وعكس قيد الاستلام (ارتداد) حركة بتاريخ قيد العكس.
        from retail.services import _post_dated_received_settlements

        cheque_totals = {}
        # استعلام واحد لشيكات الشركة كلها لا لكل طرف: شاشة حركات كل الأطراف
        # تستدعي الكشف لكل عميل، فبلا هذا التخزين يُعاد الاستعلام الثقيل نفسه
        # أربعين مرة في الطلب الواحد.
        if shared_cache is not None and "post_dated" in shared_cache:
            post_dated_rows = shared_cache["post_dated"]
        else:
            post_dated_rows = _post_dated_received_settlements(
                company, as_of_date=date_to, branch=branch, include_inactive=True
            )
            if shared_cache is not None:
                shared_cache["post_dated"] = post_dated_rows
        for settlement in post_dated_rows:
            if settlement["customer_id"] != partner.pk:
                continue
            key = settlement["cheque_id"]
            row = cheque_totals.setdefault(
                key,
                {
                    "date": settlement["date"],
                    "number": settlement["cheque_number"],
                    "amount": Decimal("0"),
                    "entry_id": settlement.get("entry_id"),
                    "entry_status": settlement.get("entry_status"),
                },
            )
            row["amount"] += settlement["amount"]
        cheque_flips = journal_reversal_flips([row["entry_id"] for row in cheque_totals.values()])
        for row in cheque_totals.values():
            # قيد معكوس بلا قلبة مسجلة (بيانات قديمة): لا تاريخ عكس معروف
            # فلا يظهر الاستلام أصلًا، كما كان فلتر الفعّالية يفعل.
            if row["entry_status"] == JournalEntry.Status.REVERSED and not cheque_flips.get(row["entry_id"]):
                continue
            for move_date, delta, label in _moves(
                cheque_flips,
                row["entry_id"],
                row["date"],
                -row["amount"],
                "استلام شيك وارد مؤجل",
                "عكس استلام شيك وارد مؤجل",
            ):
                if move_date < date_from:
                    opening += delta
                elif move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            3,
                            label,
                            row["number"],
                            delta if delta > 0 else Decimal("0"),
                            -delta if delta < 0 else Decimal("0"),
                            delta,
                            row["entry_id"],
                            None,
                            None,
                        )
                    )
        for sett in claim_settlements:
            amount = _gl_amount(sett, "1100", "credit")
            if amount is None:
                continue
            opening += sum(
                (
                    delta
                    for move_date, delta, _label in _moves(
                        doc_flips,
                        sett.journal_entry_id,
                        sett.settlement_date,
                        -amount,
                        "مقاصة مطالبة",
                        "عكس مقاصة مطالبة",
                    )
                    if move_date < date_from
                ),
                Decimal("0"),
            )
        for row, label, reverse_label in (
            (row, "تطبيق عربون حجز عربية", "عكس تطبيق عربون حجز عربية") for row in deposit_applications
        ):
            opening += sum(
                (
                    delta
                    for move_date, delta, _label in _moves(
                        doc_flips, row["entry_id"], row["date"], -row["amount"], label, reverse_label
                    )
                    if move_date < date_from
                ),
                Decimal("0"),
            )
        for row, label, reverse_label in (
            (row, "مقاصة مبادلة عربية", "عكس مقاصة مبادلة عربية") for row in tradein_credits
        ):
            opening += sum(
                (
                    delta
                    for move_date, delta, _label in _moves(
                        doc_flips, row["entry_id"], row["date"], -row["amount"], label, reverse_label
                    )
                    if move_date < date_from
                ),
                Decimal("0"),
            )
        for row, label, reverse_label in (
            (row, "تسوية غرامة تأخير", "عكس تسوية غرامة تأخير") for row in penalty_settlements
        ):
            opening += sum(
                (
                    delta
                    for move_date, delta, _label in _moves(
                        doc_flips, row["entry_id"], row["date"], -row["amount"], label, reverse_label
                    )
                    if move_date < date_from
                ),
                Decimal("0"),
            )
        opening += sum(
            (
                delta
                for ret in returns
                for move_date, delta, _label in _moves(
                    doc_flips,
                    ret.journal_entry_id,
                    ret.return_date,
                    -_return_move_amount(ret, "1100", "credit"),
                    "مرتجع مبيعات",
                    "عكس مرتجع مبيعات",
                )
                if move_date < date_from
            ),
            Decimal("0"),
        )
        opening += sum(
            (
                delta
                for rcpt in receipts
                for move_date, delta, _label in _moves(
                    doc_flips,
                    rcpt.treasury_transaction.journal_entry_id if rcpt.treasury_transaction_id else None,
                    rcpt.receipt_date,
                    -(_gl_amount(rcpt.treasury_transaction, "1100", "credit") or _settled_amount(rcpt)),
                    (f"شيك وارد رقم {cheque_by_receipt[rcpt.pk]}" if rcpt.pk in cheque_by_receipt else "إيصال تحصيل"),
                    (
                        f"عكس شيك وارد رقم {cheque_by_receipt[rcpt.pk]}"
                        if rcpt.pk in cheque_by_receipt
                        else "عكس إيصال تحصيل"
                    ),
                )
                if move_date < date_from
            ),
            Decimal("0"),
        )
        opening += sum(
            (
                move[4]
                for move in _fx_revaluation_moves(company, partner=partner, partner_type="customer", branch=branch)
                if move[0] < date_from
            ),
            Decimal("0"),
        )
        # استرداد نقدي للعميل: قيده مدين 1100 / دائن الخزينة، فهو يعيد
        # فتح ذمة سدّدها إيصاله. كان غائبًا عن الكشف كليًا (استرداد
        # 30,000 كشفه صفر ودفتره 30,000)؛ يدخل افتتاحيًا وحركة، وعكس
        # قيده حركة بتاريخ قيد العكس.
        from procurement.models import CustomerRefund

        cash_refunds = list(
            CustomerRefund.objects.filter(
                company=company,
                customer=partner,
                status__in=(CustomerRefund.Status.POSTED, CustomerRefund.Status.REVERSED),
                **({"branch": branch} if branch is not None else {}),
            )
            .filter(
                Q(treasury_transaction__isnull=True)
                | Q(treasury_transaction__journal_entry__isnull=True)
                | Q(treasury_transaction__journal_entry__status__in=EFFECTIVE_STATUSES)
            )
            .select_related("treasury_transaction__journal_entry")
            .order_by("refund_date", "id")
        )
        refund_flips = journal_reversal_flips(
            [
                row.treasury_transaction.journal_entry_id
                for row in cash_refunds
                if row.treasury_transaction_id and row.treasury_transaction.journal_entry_id
            ]
        )
        for row in cash_refunds:
            entry_id = (
                row.treasury_transaction.journal_entry_id
                if row.treasury_transaction_id and row.treasury_transaction.journal_entry_id
                else None
            )
            if (
                entry_id is not None
                and row.treasury_transaction.journal_entry.status == JournalEntry.Status.REVERSED
                and not refund_flips.get(entry_id)
            ):
                continue
            for move_date, delta, label in _moves(
                refund_flips, entry_id, row.refund_date, row.amount, "استرداد نقدي للعميل", "عكس استرداد نقدي للعميل"
            ):
                if move_date < date_from:
                    opening += delta
                elif move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            3,
                            label,
                            row.number,
                            delta if delta > 0 else Decimal("0"),
                            -delta if delta < 0 else Decimal("0"),
                            delta,
                            entry_id,
                            None,
                            None,
                        )
                    )

        # مستخلصات المقاولات على عميل المشروع: المستخلص والإفراج عن
        # المحجوز والتحصيل كلها حركات على ذمة العميل، افتتاحيًا وحركة.
        # بفعّالية تاريخية: المعكوس لاحقًا يبقى في شهره وعكسه حركة في
        # شهر العكس (المستخلص/الإفراج بقلبة قيده، والتحصيل بتاريخ حركة
        # خزينة عكسه) — فلتر POSTED وحده كان يمحو تحصيلًا من كشف شهره
        # لمجرد عكسه في شهر لاحق.
        from contracting.models import BillingCollection as _BillingCollection
        from contracting.models import ProgressBilling as _ProgressBilling
        from contracting.models import RetentionRelease as _RetentionRelease

        _contract_bills = list(
            _ProgressBilling.objects.filter(
                company=company,
                project__client=partner,
                status__in=[
                    _ProgressBilling.Status.APPROVED,
                    _ProgressBilling.Status.PAID,
                    _ProgressBilling.Status.REVERSED,
                ],
                journal_entry__isnull=False,
                journal_entry__status__in=EFFECTIVE_STATUSES,
                **({"project__branch": branch} if branch is not None else {}),
            ).order_by("billing_date", "id")
        )
        _contract_releases = list(
            _RetentionRelease.objects.filter(
                billing__in=_contract_bills,
                status__in=[_RetentionRelease.Status.POSTED, _RetentionRelease.Status.REVERSED],
            )
            .select_related("billing")
            .order_by("release_date", "id")
        )
        _contract_collections = list(
            _BillingCollection.objects.filter(
                billing__in=_contract_bills,
                status__in=[_BillingCollection.Status.POSTED, _BillingCollection.Status.REVERSED],
            )
            .select_related("billing", "treasury_transaction__journal_entry", "reversal_transaction")
            .order_by("collection_date", "id")
        )
        _contract_flips = journal_reversal_flips(
            [billing.journal_entry_id for billing in _contract_bills]
            + [release.journal_entry_id for release in _contract_releases]
            + [
                collection.treasury_transaction.journal_entry_id
                for collection in _contract_collections
                if collection.treasury_transaction_id and collection.treasury_transaction.journal_entry_id
            ]
        )
        contracting_moves = []
        for billing in _contract_bills:
            for move_date, delta, label in _moves(
                _contract_flips,
                billing.journal_entry_id,
                billing.billing_date,
                billing.net_amount or Decimal("0"),
                "مستخلص مقاولات",
                "عكس مستخلص مقاولات",
            ):
                if delta:
                    contracting_moves.append((move_date, 1, label, billing.number, delta))
        for release in _contract_releases:
            if release.status == _RetentionRelease.Status.REVERSED and not release.journal_entry_id:
                continue
            for move_date, delta, label in _moves(
                _contract_flips,
                release.journal_entry_id,
                release.release_date,
                release.amount,
                "إفراج عن محجوز مستخلص",
                "عكس إفراج عن محجوز مستخلص",
            ):
                contracting_moves.append((move_date, 2, label, release.billing.number, delta))
        for collection in _contract_collections:
            entry_id = (
                collection.treasury_transaction.journal_entry_id
                if collection.treasury_transaction_id and collection.treasury_transaction.journal_entry_id
                else None
            )
            if collection.status == _BillingCollection.Status.REVERSED and not collection.reversal_transaction_id:
                # معكوس بلا حركة عكس مؤرخة: قلبة قيد التحصيل إن وُجدت هي
                # تاريخ السقوط، وإلا لا يظهر التحصيل أصلًا (بيانات قديمة).
                if not _contract_flips.get(entry_id):
                    continue
                for move_date, delta, label in _moves(
                    _contract_flips,
                    entry_id,
                    collection.collection_date,
                    -collection.amount,
                    "تحصيل مستخلص",
                    "عكس تحصيل مستخلص",
                ):
                    contracting_moves.append((move_date, 3, label, collection.number, delta))
                continue
            contracting_moves.append(
                (collection.collection_date, 3, "تحصيل مستخلص", collection.number, -collection.amount)
            )
            if collection.reversal_transaction_id:
                contracting_moves.append(
                    (
                        collection.reversal_transaction.transaction_date,
                        3,
                        "عكس تحصيل مستخلص",
                        collection.number,
                        collection.amount,
                    )
                )
            else:
                # قيد تحصيل عُكس مباشرة من شاشة القيود بلا عكس مستند:
                # قلبته تعيد فتح الذمة بتاريخها.
                for flip_date, sign in _contract_flips.get(entry_id, []):
                    contracting_moves.append(
                        (
                            flip_date,
                            3,
                            "عكس تحصيل مستخلص" if sign < 0 else "تحصيل مستخلص",
                            collection.number,
                            -collection.amount * sign,
                        )
                    )
        opening += sum(
            (delta for move_date, _o, _l, _n, delta in contracting_moves if move_date < date_from), Decimal("0")
        )

        # الدفعات المقدمة التزام إيراد مقدم 2140 منفصل عن ذمة 1100:
        # لا تخفض المستحق ولا تظهر رصيدًا سالبًا، بل قسم مستقل
        # حركاته الدفعة (+) والاعتراف بالإيراد (−) وقلبات عكس قيودهما
        # بتاريخ قيد العكس نفسه، ورصيده الختامي هو المتبقي غير
        # المعترف به كما في تاريخ نهاية الكشف — يطابق نصيب العميل
        # من 2140 في ذلك التاريخ وفي فرع الدفعة. كشف ديسمبر بعد
        # عكسٍ في يناير يبقى كما كان في 31 ديسمبر، وحركة العكس
        # تظهر في يناير. الاعتراف/الدفعة بلا قيد ومعكوسة العلم
        # مستثناة (لا تاريخ عكس معروف لها).
        def _chain_flips(journal_ids):
            """قلبات سلسلة عكس كل قيد: {الأصل: [(تاريخ العكس، ترتيبه)]}."""
            flips = {jid: [] for jid in journal_ids if jid}
            root_of = {jid: jid for jid in flips}
            frontier = list(flips)
            depth = 0
            while frontier:
                depth += 1
                children = list(
                    JournalEntry.objects.filter(reversal_of_id__in=frontier).values_list(
                        "id", "reversal_of_id", "entry_date"
                    )
                )
                frontier = []
                for child_id, parent_id, entry_date in children:
                    root = root_of[parent_id]
                    root_of[child_id] = root
                    flips[root].append((entry_date, depth))
                    frontier.append(child_id)
            return flips

        advance_rows = list(
            CustomerAdvance.objects.filter(
                company=company,
                customer=partner,
                advance_date__lte=date_to,
                **({"branch": branch} if branch is not None else {}),
            ).select_related("treasury_transaction")
        )
        recognition_rows = list(
            CustomerAdvanceRecognition.objects.filter(
                advance__company=company,
                advance__customer=partner,
                recognition_date__lte=date_to,
                **({"advance__branch": branch} if branch is not None else {}),
            ).select_related("advance")
        )
        # تخصيصات الدفعات المقدمة على فواتير العميل (مدين 2140 / دائن
        # 1100) وردودها (مدين 2140 / دائن الخزينة): بلا إدراجهما يزيد
        # رصيد قسم المقدم الختامي على رصيد 2140، ويقل رصيد الذمة عن 1100.
        allocation_rows = list(
            CustomerAdvanceAllocation.objects.filter(
                advance__company=company,
                advance__customer=partner,
                allocation_date__lte=date_to,
                **({"advance__branch": branch} if branch is not None else {}),
            ).select_related("advance", "invoice")
        )
        refund_rows = list(
            CustomerAdvanceRefund.objects.filter(
                advance__company=company,
                advance__customer=partner,
                refund_date__lte=date_to,
                **({"advance__branch": branch} if branch is not None else {}),
            ).select_related("advance")
        )
        flips = _chain_flips(
            [a.treasury_transaction.journal_entry_id if a.treasury_transaction_id else None for a in advance_rows]
            + [r.journal_entry_id for r in recognition_rows]
            + [r.journal_entry_id for r in allocation_rows]
            + [r.treasury_transaction.journal_entry_id if r.treasury_transaction_id else None for r in refund_rows]
        )
        all_advance_events = []
        for adv in advance_rows:
            journal_id = adv.treasury_transaction.journal_entry_id if adv.treasury_transaction_id else None
            if not journal_id and adv.status == CustomerAdvance.Status.REVERSED:
                continue
            all_advance_events.append((adv.advance_date, 1, "دفعة مقدمة من العميل", adv.number, adv.amount, journal_id))
            for flip_date, flip_depth in flips.get(journal_id, []):
                if flip_depth % 2 == 1:
                    all_advance_events.append(
                        (flip_date, 3, "عكس دفعة مقدمة من العميل", adv.number, -adv.amount, journal_id)
                    )
                else:
                    all_advance_events.append(
                        (flip_date, 3, "إعادة دفعة مقدمة من العميل", adv.number, adv.amount, journal_id)
                    )
        # دفعة مقدمة وُلدت من إيصال جزئي التخصيص: قيد إعادة التصنيف
        # (مدين 1100 / دائن 2140) حركة على حساب الذمم، فبلا سطرها لا
        # يطابق الكشف رصيد 1100 ويظهر «الباقي صفر» وفاتورة ما زالت مفتوحة.
        from accounting.models import JournalEntry as _JournalEntry

        reclass_entries = dict(
            _JournalEntry.objects.filter(
                company=company,
                source_type="customer_advance",
                source_id__in=[str(adv.pk) for adv in advance_rows],
                status__in=EFFECTIVE_STATUSES,
            ).values_list("source_id", "id")
        )
        reclass_flips = journal_reversal_flips(list(reclass_entries.values()))
        for adv in advance_rows:
            entry_id = reclass_entries.get(str(adv.pk))
            if entry_id is None:
                continue
            for move_date, delta, label in _moves(
                reclass_flips,
                entry_id,
                adv.advance_date,
                adv.amount,
                "دفعة مقدمة من إيصال تحصيل",
                "عكس دفعة مقدمة من إيصال تحصيل",
            ):
                if move_date < date_from:
                    # إعادة التصنيف قبل الفترة حركة على 1100 كالإيصال الذي
                    # ولّدها: بلا دخولها الافتتاحي ينقص رصيد الكشف التالي
                    # عن الدفتر بمقدار المقدمة.
                    opening += delta
                elif move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            5,
                            label,
                            adv.number,
                            delta if delta > 0 else Decimal("0"),
                            -delta if delta < 0 else Decimal("0"),
                            delta,
                            None,
                            None,
                            None,
                        )
                    )
        for rec in recognition_rows:
            if not rec.journal_entry_id and rec.reversed:
                continue
            all_advance_events.append(
                (
                    rec.recognition_date,
                    2,
                    "اعتراف بإيراد دفعة مقدمة",
                    rec.advance.number,
                    -rec.amount,
                    getattr(rec, "journal_entry_id", None),
                )
            )
            for flip_date, flip_depth in flips.get(rec.journal_entry_id, []):
                if flip_depth % 2 == 1:
                    all_advance_events.append(
                        (
                            flip_date,
                            4,
                            "عكس اعتراف بإيراد دفعة مقدمة",
                            rec.advance.number,
                            rec.amount,
                            getattr(rec, "journal_entry_id", None),
                        )
                    )
                else:
                    all_advance_events.append(
                        (
                            flip_date,
                            4,
                            "إعادة اعتراف بإيراد دفعة مقدمة",
                            rec.advance.number,
                            -rec.amount,
                            getattr(rec, "journal_entry_id", None),
                        )
                    )
        for alloc in allocation_rows:
            if not alloc.journal_entry_id and alloc.reversed:
                continue
            all_advance_events.append(
                (
                    alloc.allocation_date,
                    5,
                    "تخصيص دفعة مقدمة على فاتورة",
                    alloc.invoice.number,
                    -alloc.amount,
                    getattr(alloc, "journal_entry_id", None),
                )
            )
            for flip_date, flip_depth in flips.get(alloc.journal_entry_id, []):
                if flip_depth % 2 == 1:
                    all_advance_events.append(
                        (
                            flip_date,
                            6,
                            "عكس تخصيص دفعة مقدمة",
                            alloc.invoice.number,
                            alloc.amount,
                            getattr(alloc, "journal_entry_id", None),
                        )
                    )
                else:
                    all_advance_events.append(
                        (
                            flip_date,
                            6,
                            "إعادة تخصيص دفعة مقدمة",
                            alloc.invoice.number,
                            -alloc.amount,
                            getattr(alloc, "journal_entry_id", None),
                        )
                    )
        for refund in refund_rows:
            journal_id = refund.treasury_transaction.journal_entry_id if refund.treasury_transaction_id else None
            if not journal_id and refund.reversed:
                continue
            all_advance_events.append(
                (refund.refund_date, 5, "رد من دفعة مقدمة", refund.advance.number, -refund.amount, journal_id)
            )
            for flip_date, flip_depth in flips.get(journal_id, []):
                if flip_depth % 2 == 1:
                    all_advance_events.append(
                        (flip_date, 6, "عكس رد من دفعة مقدمة", refund.advance.number, refund.amount, journal_id)
                    )
                else:
                    all_advance_events.append(
                        (flip_date, 6, "إعادة رد من دفعة مقدمة", refund.advance.number, -refund.amount, journal_id)
                    )
        advance_opening = sum(
            (delta for ev_date, _o, _t, _n, delta, _e in all_advance_events if ev_date < date_from), Decimal("0")
        )
        advance_events.extend(ev for ev in all_advance_events if date_from <= ev[0] <= date_to)
        # تخصيص مقدمة قبل الفترة سدّد ذمة 1100 في شهره، فلا بد أن يدخل
        # افتتاحي الكشف التالي (فاتورة 100,000 وتخصيص 40,000 في يناير →
        # يناير يغلق 60,000 وفبراير كان يفتح 100,000). وقلبات عكسه قبل
        # الفترة تعيد فتح الذمة في الافتتاحي نفسه.
        for alloc in allocation_rows:
            if not alloc.journal_entry_id and alloc.reversed:
                continue
            if alloc.allocation_date < date_from:
                opening -= alloc.amount
            for flip_date, flip_depth in flips.get(alloc.journal_entry_id, []):
                if flip_date < date_from:
                    opening += alloc.amount if flip_depth % 2 == 1 else -alloc.amount
        for inv in invoices:
            amount = inv.total - (inv.wht_amount or Decimal("0"))
            for move_date, delta, label in _moves(
                doc_flips, inv.journal_entry_id, inv.invoice_date, amount, "فاتورة مبيعات", "عكس فاتورة مبيعات"
            ):
                if date_from <= move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            1,
                            _with_exchange_ref(label, exchange_refs["invoice"].get(inv.pk)),
                            inv.number,
                            delta if delta > 0 else Decimal("0"),
                            -delta if delta < 0 else Decimal("0"),
                            delta,
                            getattr(inv, "journal_entry_id", None),
                            "sales_invoice",
                            getattr(inv, "pk", None),
                        )
                    )
        for ret in returns:
            for move_date, delta, label in _moves(
                doc_flips,
                ret.journal_entry_id,
                ret.return_date,
                -_return_move_amount(ret, "1100", "credit"),
                "مرتجع مبيعات",
                "عكس مرتجع مبيعات",
            ):
                if date_from <= move_date <= date_to:
                    # العميل مدين بالفاتورة ودائن بالمرتجع/التحصيل:
                    # الأثر السالب على ذمته دائن لا مدين.
                    events.append(
                        (
                            move_date,
                            2,
                            _with_exchange_ref(label, exchange_refs["return"].get(ret.pk)),
                            ret.number,
                            delta if delta > 0 else Decimal("0"),
                            -delta if delta < 0 else Decimal("0"),
                            delta,
                            getattr(ret, "journal_entry_id", None),
                            "sales_return",
                            getattr(ret, "pk", None),
                        )
                    )
        for rcpt in receipts:
            amount = _gl_amount(rcpt.treasury_transaction, "1100", "credit")
            if amount is None:
                amount = _settled_amount(rcpt)
            for move_date, delta, label in _moves(
                doc_flips,
                rcpt.treasury_transaction.journal_entry_id if rcpt.treasury_transaction_id else None,
                rcpt.receipt_date,
                -amount,
                (f"شيك وارد رقم {cheque_by_receipt[rcpt.pk]}" if rcpt.pk in cheque_by_receipt else "إيصال تحصيل"),
                (
                    f"عكس شيك وارد رقم {cheque_by_receipt[rcpt.pk]}"
                    if rcpt.pk in cheque_by_receipt
                    else "عكس إيصال تحصيل"
                ),
            ):
                if date_from <= move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            3,
                            label,
                            cheque_ref_by_receipt.get(rcpt.pk) or receipt_ref_by_receipt.get(rcpt.pk) or rcpt.number,
                            delta if delta > 0 else Decimal("0"),
                            -delta if delta < 0 else Decimal("0"),
                            delta,
                            getattr(getattr(rcpt, "treasury_transaction", None), "journal_entry_id", None),
                            "receipt",
                            getattr(rcpt, "pk", None),
                        )
                    )
        for sett in claim_settlements:
            amount = _gl_amount(sett, "1100", "credit")
            if amount is None:
                continue
            for move_date, delta, label in _moves(
                doc_flips,
                sett.journal_entry_id,
                sett.settlement_date,
                -amount,
                "مقاصة مطالبة",
                "عكس مقاصة مطالبة",
            ):
                if date_from <= move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            3,
                            label,
                            getattr(sett, "number", "") or f"تسوية مطالبة {sett.pk}",
                            delta if delta > 0 else Decimal("0"),
                            -delta if delta < 0 else Decimal("0"),
                            delta,
                            getattr(sett, "journal_entry_id", None),
                            "claim_settlement",
                            getattr(sett, "pk", None),
                        )
                    )
        for row, number, label, reverse_label in (
            [
                (row, row["invoice_number"], "تطبيق عربون حجز عربية", "عكس تطبيق عربون حجز عربية")
                for row in deposit_applications
            ]
            + [(row, row["number"], "مقاصة مبادلة عربية", "عكس مقاصة مبادلة عربية") for row in tradein_credits]
            + [(row, row["number"], "تسوية غرامة تأخير", "عكس تسوية غرامة تأخير") for row in penalty_settlements]
        ):
            for move_date, delta, move_label in _moves(
                doc_flips, row["entry_id"], row["date"], -row["amount"], label, reverse_label
            ):
                if not (date_from <= move_date <= date_to):
                    continue
                events.append(
                    (
                        move_date,
                        3,
                        move_label,
                        number or "",
                        delta if delta > 0 else Decimal("0"),
                        -delta if delta < 0 else Decimal("0"),
                        delta,
                        row["entry_id"],
                        None,
                        None,
                    )
                )
        # تخصيص دفعة مقدمة على فاتورة يسدّد ذمة 1100 (دائن) في تاريخه،
        # وعكس قيده يعيد فتحها — بلا هذين السطرين لا يطابق رصيد الكشف
        # رصيد 1100 بعد أي تخصيص.
        for alloc in allocation_rows:
            journal_id = alloc.journal_entry_id
            if journal_id is None and alloc.reversed:
                continue
            if date_from <= alloc.allocation_date <= date_to:
                events.append(
                    (
                        alloc.allocation_date,
                        4,
                        "تخصيص دفعة مقدمة على فاتورة",
                        alloc.invoice.number,
                        Decimal("0"),
                        alloc.amount,
                        -alloc.amount,
                        getattr(alloc, "journal_entry_id", None),
                        None,
                        None,
                    )
                )
            for flip_date, flip_depth in flips.get(journal_id, []):
                if not (date_from <= flip_date <= date_to):
                    continue
                if flip_depth % 2 == 1:
                    events.append(
                        (
                            flip_date,
                            4,
                            "عكس تخصيص دفعة مقدمة",
                            alloc.invoice.number,
                            alloc.amount,
                            Decimal("0"),
                            alloc.amount,
                            journal_id,
                            None,
                            None,
                        )
                    )
                else:
                    events.append(
                        (
                            flip_date,
                            4,
                            "إعادة تخصيص دفعة مقدمة",
                            alloc.invoice.number,
                            Decimal("0"),
                            alloc.amount,
                            -alloc.amount,
                            journal_id,
                            None,
                            None,
                        )
                    )
        # حركات المستخلصات داخل الفترة من نفس قائمة الافتتاحي التاريخية.
        for move_date, order, label, number, delta in contracting_moves:
            if date_from <= move_date <= date_to:
                events.append(
                    (
                        move_date,
                        order,
                        label,
                        number,
                        delta if delta > 0 else Decimal("0"),
                        -delta if delta < 0 else Decimal("0"),
                        delta,
                        None,
                        None,
                        None,
                    )
                )
        for move_date, order, label, number, diff in _fx_revaluation_moves(
            company, partner=partner, partner_type="customer", branch=branch
        ):
            if not (date_from <= move_date <= date_to):
                continue
            events.append(
                (
                    move_date,
                    order,
                    label,
                    number,
                    diff if diff > 0 else Decimal("0"),
                    -diff if diff < 0 else Decimal("0"),
                    diff,
                    None,
                    None,
                    None,
                )
            )
    else:
        # المعكوسة داخلة بقيد عكسها — نفس منطق فواتير العميل أعلاه.
        invoices = list(
            PurchaseInvoice.objects.filter(
                company=company,
                supplier=partner,
                status__in=(PurchaseInvoice.Status.POSTED, PurchaseInvoice.Status.REVERSED),
                **({"branch": branch} if branch is not None else {}),
            )
        )
        returns = (
            PurchaseReturn.objects.filter(
                company=company,
                supplier=partner,
                status__in=(PurchaseReturn.Status.POSTED, PurchaseReturn.Status.REVERSED),
                **({"branch": branch} if branch is not None else {}),
            )
            .filter(Q(journal_entry__isnull=True) | Q(journal_entry__status__in=EFFECTIVE_STATUSES))
            .select_related("purchase_invoice")
        )
        payments = list(
            SupplierPayment.objects.filter(
                company=company,
                supplier=partner,
                status__in=(SupplierPayment.Status.POSTED, SupplierPayment.Status.REVERSED),
                **({"branch": branch} if branch is not None else {}),
            )
            .filter(
                Q(treasury_transaction__isnull=True)
                | Q(treasury_transaction__journal_entry__isnull=True)
                | Q(treasury_transaction__journal_entry__status__in=EFFECTIVE_STATUSES)
            )
            .select_related("treasury_transaction__journal_entry")
            .prefetch_related("allocations__invoice")
        )
        cheque_by_payment, _ = _cheque_numbers_by_document(company, shared_cache=shared_cache)
        cheque_ref_by_payment = {
            pay.pk: (
                "، ".join(
                    sorted({a.invoice.number for a in pay.allocations.all() if a.invoice_id and a.invoice.number})
                )
                or cheque_by_payment[pay.pk]
            )
            for pay in payments
            if pay.pk in cheque_by_payment
        }
        # شحنات الاستيراد: قيود استلامها هي مصدر الالتزام على 2000. كانت
        # غايبة من الكشف تمامًا، فكشف مورّد ذمته كلها شحنات يقرأ صفرًا ولا
        # يطابق رصيد 2000 (ولا يعرف من أين جاء الالتزام).
        from accounting.services import supplier_control_account
        from foreigntrade.models import Shipment

        shipments = list(
            Shipment.objects.filter(
                company=company,
                supplier=partner,
                **({"branch": branch} if branch is not None else {}),
            )
            .exclude(status=Shipment.Status.CANCELLED)
            .order_by("id")
        )
        receipt_entry_ids = [pk for shipment in shipments for pk in (shipment.receipt_entry_ids or []) if pk]
        receipt_rows = []
        if receipt_entry_ids:
            from accounting.models import JournalLine

            control = supplier_control_account(company)
            by_entry = {}
            for line in JournalLine.objects.filter(entry_id__in=receipt_entry_ids, account=control).select_related(
                "entry"
            ):
                amount = money((line.credit or Decimal("0")) - (line.debit or Decimal("0")))
                if amount > 0:
                    by_entry[line.entry_id] = (line.entry, amount)
            for shipment in shipments:
                for entry_id in shipment.receipt_entry_ids or []:
                    if entry_id in by_entry:
                        receipt_rows.append((shipment, by_entry[entry_id][0], by_entry[entry_id][1]))

        doc_flips = journal_reversal_flips(
            [inv.journal_entry_id for inv in invoices]
            + [ret.journal_entry_id for ret in returns]
            + [pay.treasury_transaction.journal_entry_id if pay.treasury_transaction_id else None for pay in payments]
            + [entry.id for _shipment, entry, _amount in receipt_rows]
        )
        opening = opening_base if branch is None else Decimal("0")
        opening += sum(
            (
                delta
                for inv in invoices
                for move_date, delta, _label in _moves(
                    doc_flips,
                    inv.journal_entry_id,
                    inv.invoice_date,
                    inv.total - (inv.wht_amount or Decimal("0")),
                    "فاتورة شراء",
                    "عكس فاتورة شراء",
                )
                if move_date < date_from
            ),
            Decimal("0"),
        )
        opening += sum(
            (
                delta
                for ret in returns
                for move_date, delta, _label in _moves(
                    doc_flips,
                    ret.journal_entry_id,
                    ret.return_date,
                    -_return_move_amount(ret, "2000", "debit"),
                    "مرتجع مورّد",
                    "عكس مرتجع مورّد",
                )
                if move_date < date_from
            ),
            Decimal("0"),
        )
        opening += sum(
            (
                delta
                for pay in payments
                for move_date, delta, _label in _moves(
                    doc_flips,
                    pay.treasury_transaction.journal_entry_id if pay.treasury_transaction_id else None,
                    pay.payment_date,
                    -(_gl_amount(pay.treasury_transaction, "2000", "debit") or _settled_amount(pay)),
                    (f"شيك صادر رقم {cheque_by_payment[pay.pk]}" if pay.pk in cheque_by_payment else "دفعة لمورّد"),
                    (
                        f"عكس شيك صادر رقم {cheque_by_payment[pay.pk]}"
                        if pay.pk in cheque_by_payment
                        else "عكس دفعة لمورّد"
                    ),
                )
                if move_date < date_from
            ),
            Decimal("0"),
        )
        opening += sum(
            (
                delta
                for _shipment, entry, amount in receipt_rows
                for move_date, delta, _label in _moves(
                    doc_flips,
                    entry.id,
                    entry.entry_date,
                    amount,
                    "استلام شحنة استيراد",
                    "عكس استلام شحنة استيراد",
                )
                if move_date < date_from
            ),
            Decimal("0"),
        )
        # بند ١٨٢ (المسار الخامس): استهلاك عُكس لاحقًا كان يختفي من كشف
        # تاريخي يسبق العكس. الفعّال حتى تاريخ العكس يُحسب بتاريخ نهاية
        # الكشف (date_to) لا بحالة اليوم.
        from purchasing.services import advance_consumptions_active_as_of

        consumptions = advance_consumptions_active_as_of(
            SupplierAdvanceConsumption.objects.filter(
                advance__company=company,
                advance__supplier=partner,
                **({"advance__branch": branch} if branch is not None else {}),
            ).select_related("advance", "invoice"),
            date_to,
        )
        opening -= sum((c.amount for c in consumptions if c.consumption_date < date_from), Decimal("0"))
        # الدفعات المقدمة أصل 1190 منفصل: لا تخفض الذمة ولا تظهر
        # رصيدًا سالبًا، بل رصيد مقدم مستقل في الكشف.
        # المعكوسة داخلة بحركاتها: مقدمة يناير عُكست فبراير كانت تختفي
        # من كشف يناير نفسه (exclude REVERSED) فيقرأ قسم المقدمات صفرًا
        # بدل 50,000. الأصل بتاريخه والعكس بتاريخ قيده كقسم مقدمات العميل.
        advances = list(
            SupplierAdvance.objects.filter(
                company=company,
                supplier=partner,
                **({"branch": branch} if branch is not None else {}),
            ).select_related("treasury_transaction")
        )
        from accounting.models import JournalEntry as _JournalEntry

        reclass_entries = dict(
            _JournalEntry.objects.filter(
                company=company,
                source_type="supplier_advance",
                source_id__in=[str(adv.pk) for adv in advances],
                status__in=EFFECTIVE_STATUSES,
            ).values_list("source_id", "id")
        )
        advance_flips = journal_reversal_flips(
            [adv.treasury_transaction.journal_entry_id if adv.treasury_transaction_id else None for adv in advances]
            + list(reclass_entries.values())
        )
        advance_opening = -sum((c.amount for c in consumptions if c.consumption_date < date_from), Decimal("0"))
        for adv in advances:
            journal_id = adv.treasury_transaction.journal_entry_id if adv.treasury_transaction_id else None
            if journal_id is None:
                journal_id = reclass_entries.get(str(adv.pk))
            if journal_id is None and adv.status == SupplierAdvance.Status.REVERSED:
                continue
            for move_date, delta, label in _moves(
                advance_flips,
                journal_id,
                adv.advance_date,
                adv.amount,
                "دفعة مقدمة للمورّد",
                "عكس دفعة مقدمة للمورّد",
            ):
                if move_date < date_from:
                    advance_opening += delta
                elif move_date <= date_to:
                    advance_events.append((move_date, 1, label, adv.number, delta, None))
        # سلفة وُلدت من دفعة مورّد: قيد إعادة التصنيف (مدين 1190 / دائن
        # 2000) حركة على حساب الذمم، فبلا سطرها لا يطابق الكشف رصيد 2000.
        for adv in advances:
            entry_id = reclass_entries.get(str(adv.pk))
            if entry_id is None:
                continue
            for move_date, delta, label in _moves(
                advance_flips,
                entry_id,
                adv.advance_date,
                adv.amount,
                "سلفة من دفعة مورّد",
                "عكس سلفة من دفعة مورّد",
            ):
                if move_date < date_from:
                    opening += delta
                elif move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            5,
                            label,
                            adv.number,
                            delta if delta > 0 else Decimal("0"),
                            -delta if delta < 0 else Decimal("0"),
                            delta,
                            None,
                            None,
                            None,
                        )
                    )
        for c in consumptions:
            if not (date_from <= c.consumption_date <= date_to):
                continue
            advance_events.append(
                (
                    c.consumption_date,
                    2,
                    "استهلاك دفعة مقدمة",
                    c.invoice.number,
                    -c.amount,
                    getattr(c, "journal_entry_id", None),
                )
            )
            events.append(
                (
                    c.consumption_date,
                    3,
                    "استهلاك دفعة مقدمة",
                    c.invoice.number,
                    c.amount,
                    Decimal("0"),
                    -c.amount,
                    getattr(c, "journal_entry_id", None),
                    None,
                    None,
                )
            )
        opening += sum(
            (
                move[4]
                for move in _fx_revaluation_moves(company, partner=partner, partner_type="supplier", branch=branch)
                if move[0] < date_from
            ),
            Decimal("0"),
        )
        # PP-01: التكاليف الإضافية دائنة على 2000 لمستحقها فتظهر
        # في كشفه افتتاحًا وحركة، وإلا اختلف الكشف عن الدفتر.
        from procurement.models import LandedCostDocument

        landed_docs = (
            LandedCostDocument.objects.filter(
                company=company,
                supplier=partner,
                status=LandedCostDocument.Status.POSTED,
                **({"branch": branch} if branch is not None else {}),
            )
            .filter(effective_linked_journal_q("journal_entry"))
            .order_by("document_date", "id")
        )
        opening += sum((doc.total_amount for doc in landed_docs.filter(document_date__lt=date_from)), Decimal("0"))
        for doc in landed_docs.filter(document_date__gte=date_from, document_date__lte=date_to):
            events.append(
                (
                    doc.document_date,
                    1,
                    "تكاليف إضافية",
                    doc.number,
                    Decimal("0"),
                    doc.total_amount,
                    doc.total_amount,
                    getattr(doc, "journal_entry_id", None),
                    None,
                    None,
                )
            )
        # استرداد نقدي من مورّد مرحّل: قيده دائن 2000 (قبض مقابل الموردين)،
        # فهو يزيد المستحق كما في supplier_outstanding. إغفاله كان يجعل
        # رصيد الكشف أعلى من المستحق ومن رصيد 2000 بمقدار الاسترداد.
        # وعكس الاسترداد لا يمحو أثره من شهره: كان فعّالًا من تاريخه حتى
        # تاريخ العكس، والعكس حركة بتاريخه هو — نفس نمط الفواتير والدفعات
        # والمرتجعات أعلاه. الفلتر القديم (status=POSTED وقيد POSTED) كان
        # يُخرج استرداد يناير المعكوس في فبراير من كشف يناير نفسه، فيزيد
        # الكشف عن رصيد 2000 بأثر رجعي ويختلف كشف الشهر التاريخي عن الدفتر.
        from procurement.models import SupplierRefund

        refunds = list(
            SupplierRefund.objects.filter(
                company=company,
                supplier=partner,
                status__in=(SupplierRefund.Status.POSTED, SupplierRefund.Status.REVERSED),
                **({"branch": branch} if branch is not None else {}),
            )
            .filter(
                Q(treasury_transaction__isnull=True)
                | Q(treasury_transaction__journal_entry__isnull=True)
                | Q(treasury_transaction__journal_entry__status__in=EFFECTIVE_STATUSES)
            )
            .select_related("treasury_transaction__journal_entry")
            .order_by("refund_date", "id")
        )
        refund_flips = journal_reversal_flips(
            [
                row.treasury_transaction.journal_entry_id
                for row in refunds
                if row.treasury_transaction_id and row.treasury_transaction.journal_entry_id
            ]
        )
        for row in refunds:
            entry_id = (
                row.treasury_transaction.journal_entry_id
                if row.treasury_transaction_id and row.treasury_transaction.journal_entry_id
                else None
            )
            # استرداد معكوس بلا قيد عكس مسجَّل (بيانات قديمة): لا تاريخ عكس
            # معروف، فيبقى مستبعدًا كما كان بدل أن يظهر بلا إلغاء أبدي.
            if (
                entry_id is not None
                and row.treasury_transaction.journal_entry.status == JournalEntry.Status.REVERSED
                and not refund_flips.get(entry_id)
            ):
                continue
            for move_date, delta, label in _moves(
                refund_flips,
                entry_id,
                row.refund_date,
                row.amount,
                "استرداد نقدي من المورّد",
                "عكس استرداد نقدي من المورّد",
            ):
                if move_date < date_from:
                    opening += delta
                elif move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            1,
                            label,
                            row.number,
                            -delta if delta < 0 else Decimal("0"),
                            delta if delta > 0 else Decimal("0"),
                            delta,
                            getattr(row, "journal_entry_id", None),
                            None,
                            None,
                        )
                    )
        for inv in invoices:
            amount = inv.total - (inv.wht_amount or Decimal("0"))
            for move_date, delta, label in _moves(
                doc_flips, inv.journal_entry_id, inv.invoice_date, amount, "فاتورة شراء", "عكس فاتورة شراء"
            ):
                if date_from <= move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            1,
                            _with_exchange_ref(label, exchange_refs["invoice"].get(inv.pk)),
                            inv.number,
                            Decimal("0") if delta >= 0 else -delta,
                            delta if delta >= 0 else Decimal("0"),
                            delta,
                            getattr(inv, "journal_entry_id", None),
                            "purchase_invoice",
                            getattr(inv, "pk", None),
                        )
                    )
        for ret in returns:
            for move_date, delta, label in _moves(
                doc_flips,
                ret.journal_entry_id,
                ret.return_date,
                -_return_move_amount(ret, "2000", "debit"),
                "مرتجع مورّد",
                "عكس مرتجع مورّد",
            ):
                if date_from <= move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            2,
                            label,
                            ret.number,
                            -delta if delta < 0 else Decimal("0"),
                            delta if delta > 0 else Decimal("0"),
                            delta,
                            getattr(ret, "journal_entry_id", None),
                            "purchase_return",
                            getattr(ret, "pk", None),
                        )
                    )
        for pay in payments:
            amount = _gl_amount(pay.treasury_transaction, "2000", "debit")
            if amount is None:
                amount = _settled_amount(pay)
            for move_date, delta, label in _moves(
                doc_flips,
                pay.treasury_transaction.journal_entry_id if pay.treasury_transaction_id else None,
                pay.payment_date,
                -amount,
                (f"شيك صادر رقم {cheque_by_payment[pay.pk]}" if pay.pk in cheque_by_payment else "دفعة لمورّد"),
                (f"عكس شيك صادر رقم {cheque_by_payment[pay.pk]}" if pay.pk in cheque_by_payment else "عكس دفعة لمورّد"),
            ):
                if date_from <= move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            3,
                            label,
                            cheque_ref_by_payment.get(pay.pk) or pay.number,
                            -delta if delta < 0 else Decimal("0"),
                            delta if delta > 0 else Decimal("0"),
                            delta,
                            getattr(getattr(pay, "treasury_transaction", None), "journal_entry_id", None),
                            "payment",
                            getattr(pay, "pk", None),
                        )
                    )
        for shipment, entry, amount in receipt_rows:
            for move_date, delta, label in _moves(
                doc_flips,
                entry.id,
                entry.entry_date,
                amount,
                "استلام شحنة استيراد",
                "عكس استلام شحنة استيراد",
            ):
                if date_from <= move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            1,
                            label,
                            shipment.display_number,
                            Decimal("0") if delta >= 0 else -delta,
                            delta if delta >= 0 else Decimal("0"),
                            delta,
                            entry.id,
                            "trade_shipment_receipt",
                            shipment.pk,
                        )
                    )
        # صاحب العربية: استحقاقه يُقيَّد عند التسليم (دائن 2000)، والتسوية
        # تُقفله (owner_settlement_deductions مدين 2000) ثم دفعة الخزينة
        # (مدين 2000). الكشف يبني حركاته من المستندات، فبلا هذه الحركات يظهر
        # رصيده صفرًا في كشفه بينما الدليل يحمل رصيده — والمالك يبني قراره
        # على كشفه.
        from logistics.models import OwnerSettlement, Waybill

        def _payable_delta(entry):
            """أثر القيد على حساب الذمم 2000: دائن موجب (زيادة المستحق)."""
            total = Decimal("0")
            found = False
            payable_code = _control_code(company, "2000")
            for line in entry.lines.all():
                if line.account.code == payable_code:
                    total += line.credit - line.debit
                    found = True
            return total if found else None

        waybill_numbers = dict(
            Waybill.objects.filter(
                company=company,
                owner=partner,
                **({"branch": branch} if branch is not None else {}),
            ).values_list("pk", "number")
        )
        owner_settlements = list(
            OwnerSettlement.objects.filter(
                company=company,
                owner=partner,
                status__in=(OwnerSettlement.Status.POSTED, OwnerSettlement.Status.REVERSED),
                **({"branch": branch} if branch is not None else {}),
            ).select_related("treasury_transaction__journal_entry")
        )
        settlement_numbers = {str(s.pk): s.number for s in owner_settlements}
        owner_entries = list(
            JournalEntry.objects.filter(company=company, status__in=EFFECTIVE_STATUSES)
            .filter(
                Q(
                    source_type="waybill_owner_entitlement",
                    source_id__in=[str(pk) for pk in waybill_numbers],
                )
                | Q(
                    source_type="owner_settlement_deductions",
                    source_id__in=list(settlement_numbers),
                )
            )
            .prefetch_related("lines__account")
        )
        owner_flips = journal_reversal_flips(
            [entry.pk for entry in owner_entries]
            + [
                sett.treasury_transaction.journal_entry_id
                for sett in owner_settlements
                if sett.treasury_transaction_id and sett.treasury_transaction.journal_entry_id
            ]
        )

        def _owner_moves(entry, doc_date, label, number, order):
            """حركات المستند على ذمة صاحب العربية، وترجع ما وقع قبل بداية الفترة."""
            delta = _payable_delta(entry)
            if delta is None:
                return Decimal("0")
            before = Decimal("0")
            for move_date, move_delta, move_label in _moves(
                owner_flips, entry.pk, doc_date, delta, label, f"عكس {label}"
            ):
                if move_date < date_from:
                    before += move_delta
                elif move_date <= date_to:
                    events.append(
                        (
                            move_date,
                            order,
                            move_label,
                            number,
                            -move_delta if move_delta < 0 else Decimal("0"),
                            move_delta if move_delta > 0 else Decimal("0"),
                            move_delta,
                            entry.pk,
                            None,
                            None,
                        )
                    )
            return before

        for entry in owner_entries:
            if entry.source_type == "owner_settlement_deductions":
                opening += _owner_moves(
                    entry, entry.entry_date, "تسوية صاحب العربية", settlement_numbers.get(entry.source_id, ""), 5
                )
            else:
                opening += _owner_moves(
                    entry,
                    entry.entry_date,
                    "استحقاق صاحب العربية",
                    waybill_numbers.get(int(entry.source_id), "") if entry.source_id.isdigit() else "",
                    4,
                )
        for sett in owner_settlements:
            txn = sett.treasury_transaction
            if txn is None or not txn.journal_entry_id:
                continue
            opening += _owner_moves(txn.journal_entry, sett.settlement_date, "دفعة تسوية صاحب العربية", sett.number, 6)

        for move_date, order, label, number, diff in _fx_revaluation_moves(
            company, partner=partner, partner_type="supplier", branch=branch
        ):
            if not (date_from <= move_date <= date_to):
                continue
            events.append(
                (
                    move_date,
                    order,
                    label,
                    number,
                    -diff if diff < 0 else Decimal("0"),
                    diff if diff > 0 else Decimal("0"),
                    diff,
                    None,
                    None,
                    None,
                )
            )

    for adj_date, number, delta in adjustments:
        if date_from <= adj_date <= date_to:
            if partner_type == "customer":
                debit, credit = (delta, Decimal("0")) if delta > 0 else (Decimal("0"), -delta)
            else:
                debit, credit = (Decimal("0"), delta) if delta > 0 else (-delta, Decimal("0"))
            events.append((adj_date, 0, "تعديل رصيد افتتاحي", number, debit, credit, delta, None, None, None))

    opening = opening.quantize(CENT, rounding=ROUND_HALF_UP)
    running = opening
    total_debit = Decimal("0")
    total_credit = Decimal("0")
    lines = []
    for (
        date,
        _order,
        doc_type,
        number,
        debit,
        credit,
        delta,
        entry_id,
        document_type,
        document_id,
    ) in sorted(events, key=lambda e: (e[0], e[1], e[3])):
        total_debit += debit
        total_credit += credit
        running += delta
        lines.append(
            {
                "date": str(date),
                "doc_type": doc_type,
                "number": number,
                "debit": _money(debit),
                "credit": _money(credit),
                "balance": _money(running),
                # القيد الذي جاء منه السطر، ونوع المستند ومعرّفه حين تكون
                # له شاشة تفاصيل — منهما يُفتح المستند مباشرة (٢٩/١٢).
                "journal_entry_id": entry_id,
                "document_type": document_type,
                "document_id": document_id,
            }
        )
    # الرصيد الافتتاحي سطر أول في الكشف لا رقمًا في صندوق منفصل: المستخدم
    # يقرأ الرصيد الجاري سطرًا سطرًا من أول حركة، ولو ضيّق الفترة يبقى
    # مجموع ما قبلها سطرًا ظاهرًا («رصيد ما قبل الفترة») لا حركات تختفي.
    # السطر لا يدخل في إجماليي المدين/الدائن (إجمالي حركات الفترة) ولا
    # يغيّر الرصيد الختامي — هو نقطة البداية التي بُني عليها.
    if full_history:
        first_dates = [line_date for line_date, *_rest in events]
        opening_date = min(first_dates) if first_dates else date_to
        opening_label = "رصيد افتتاحي"
    else:
        opening_date = date_from
        opening_label = "رصيد ما قبل الفترة"
    if opening != 0:
        if partner_type == "customer":
            opening_debit, opening_credit = (opening, Decimal("0")) if opening > 0 else (Decimal("0"), -opening)
        else:
            opening_debit, opening_credit = (Decimal("0"), opening) if opening > 0 else (-opening, Decimal("0"))
        lines.insert(
            0,
            {
                "date": str(opening_date),
                "doc_type": opening_label,
                "number": "",
                "journal_entry_id": None,
                "debit": _money(opening_debit),
                "credit": _money(opening_credit),
                "balance": _money(opening),
            },
        )
    # الفترة المعروضة: من أول حركة فعلية في «كل الحركات»، وإلا الحد المطلوب.
    period_from = lines[0]["date"] if full_history and lines else str(date_from)

    advance_running = advance_opening.quantize(CENT)
    advance_lines = []
    for adv_date, _order, doc_type, number, delta, entry_id in sorted(advance_events, key=lambda e: (e[0], e[1], e[3])):
        advance_running += delta
        advance_lines.append(
            {
                "date": str(adv_date),
                "doc_type": doc_type,
                "number": number,
                "amount": _money(delta),
                "balance": _money(advance_running),
                "journal_entry_id": entry_id,
            }
        )
    return {
        "company": company.id,
        "partner_type": partner_type,
        "partner_id": partner.id,
        "partner_name": partner.name,
        "date_from": period_from,
        "date_to": str(date_to),
        "opening_balance": _money(opening),
        "lines": lines,
        "totals": {"debit": _money(total_debit), "credit": _money(total_credit)},
        "closing_balance": _money(running),
        "advance_opening_balance": _money(advance_opening),
        "advance_lines": advance_lines,
        "advance_closing_balance": _money(advance_running),
        # ملخص يمنع الالتباس: ما على الطرف في الذمم، وما له/عليه في
        # الدفعات المقدمة، والصافي بينهما — بدل رقم واحد يخفي حقيقتين.
        "summary": {
            "due": _money(running),
            "advance": _money(advance_running),
            "net": _money(running - advance_running),
            "due_label": ("مستحق على العميل" if partner_type == "customer" else "مستحق للمورّد"),
            "advance_label": ("دفعات مقدمة للعميل" if partner_type == "customer" else "دفعات مقدمة عند المورّد"),
        },
    }


def analytical_expenses(company, date_from, date_to, cost_center=None, branch=None) -> dict:
    """المصروفات التحليلية: مصروفات 6xxx من القيود الفعّالة مجمّعة
    حسب مركز التكلفة × الحساب، مع سلة «بدون مركز تكلفة» للسطور بلا مركز.

    صافي السطر = مدين − دائن (فقيد العكس يلغي أثر الأصل في المركز نفسه).

    branch: نطاق فرع واحد بنفس قاعدة الميزان (فرع السطر وإلا فرع القيد)؛
    بلا فرع = كل الفروع شاملًا القيود بلا فرع.
    """
    lines = (
        effective_journal_lines(company)
        .filter(
            Q(account__kind=ChartOfAccount.Kind.EXPENSE, account__code__startswith="6")
            # جنبا قائمة الدخل في فاتورة البيع/مرتجعها: الإيراد (4xxx)
            # وتكلفة المبيعات (5xxx) — بهما يصير لكل مركز تكلفة هامش
            # (إيراد − تكلفة) لا مصروف فقط.
            | Q(
                entry__source_type__in=("sales_invoice", "sales_return"),
                account__code__startswith="4",
            )
            | Q(
                entry__source_type__in=("sales_invoice", "sales_return"),
                account__code__startswith="5",
            ),
            entry__entry_date__gte=date_from,
            entry__entry_date__lte=date_to,
        )
        .exclude(entry__source_type="closing")
        .select_related("account", "cost_center")
    )
    if cost_center is not None:
        lines = lines.filter(cost_center=cost_center)
    if branch is not None:
        lines = lines.filter(branch_line_q(branch))
    grouped = {}
    for line in lines:
        bucket = grouped.setdefault(
            line.cost_center_id,
            {
                "center": line.cost_center,
                "accounts": {},
                "total": Decimal("0"),
                "revenue": Decimal("0"),
                "cost": Decimal("0"),
            },
        )
        code = line.account.code
        # جنبا قائمة الدخل يُجمعان منفصلين عن المصروفات: الإيراد دائن
        # (موجب)، التكلفة مدينة (موجبة)، والهامش = الإيراد − التكلفة.
        if code.startswith("4"):
            bucket["revenue"] += (line.credit - line.debit).quantize(CENT, rounding=ROUND_HALF_UP)
            continue
        if code.startswith("5"):
            bucket["cost"] += (line.debit - line.credit).quantize(CENT, rounding=ROUND_HALF_UP)
            continue
        net = (line.debit - line.credit).quantize(CENT, rounding=ROUND_HALF_UP)
        acc = bucket["accounts"].setdefault(
            line.account.code,
            {
                "code": line.account.code,
                "name": line.account.name_ar,
                "amount": Decimal("0"),
            },
        )
        acc["amount"] += net
        bucket["total"] += net
    centers = []
    grand_total = Decimal("0")
    for key, bucket in sorted(
        grouped.items(), key=lambda kv: (kv[0] is None, kv[1]["center"].code if kv[1]["center"] else "")
    ):
        grand_total += bucket["total"]
        center = bucket["center"]
        centers.append(
            {
                "id": center.id if center else None,
                "code": center.code if center else None,
                "name": center.name if center else "بدون مركز تكلفة",
                "total": _money(bucket["total"]),
                "revenue": _money(bucket["revenue"]),
                "cost": _money(bucket["cost"]),
                "margin": _money(bucket["revenue"] - bucket["cost"]),
                "accounts": [
                    {"code": a["code"], "name": a["name"], "amount": _money(a["amount"])}
                    for a in sorted(bucket["accounts"].values(), key=lambda x: x["code"])
                ],
            }
        )
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "cost_center": cost_center.id if cost_center else None,
        "centers": centers,
        "grand_total": _money(grand_total),
    }


# ---------------------------------------------------------------------------
# الحزمة (ب): تحليلات المشتريات — من الفواتير والأوامر المرحّلة فقط.
# ---------------------------------------------------------------------------


def purchase_by_supplier(company, date_from, date_to, branch=None) -> dict:
    """المشتريات حسب المورّد (فواتير مرحّلة مطروحًا منها المرتجعات).

    branch: نطاق فرع واحد على الفواتير والمرتجعات معًا (وثائق المشتريات
    تحمل فرعًا إلزاميًا، فلا صفوف بلا فرع هنا).
    """
    rows = {}
    reversed_invoice_ids = _reversed_doc_ids(PurchaseInvoice, company, date_from, date_to, branch)
    reversed_return_ids = _reversed_doc_ids(PurchaseReturn, company, date_from, date_to, branch)
    invoices = PurchaseInvoice.objects.filter(
        company=company,
        status__in=(PurchaseInvoice.Status.POSTED, PurchaseInvoice.Status.REVERSED),
        invoice_date__gte=date_from,
        invoice_date__lte=date_to,
    ).select_related("supplier")
    if branch is not None:
        invoices = invoices.filter(branch=branch)
    for inv in invoices:
        row = rows.setdefault(
            inv.supplier_id,
            {
                "supplier_id": inv.supplier_id,
                "supplier_name": inv.supplier.name,
                "invoice_count": 0,
                "total": Decimal("0"),
            },
        )
        row["invoice_count"] += 1
        row["total"] += inv.total
    returns = PurchaseReturn.objects.filter(
        company=company,
        status__in=(PurchaseReturn.Status.POSTED, PurchaseReturn.Status.REVERSED),
        return_date__gte=date_from,
        return_date__lte=date_to,
    ).select_related("supplier")
    if branch is not None:
        returns = returns.filter(branch=branch)
    for ret in returns:
        row = rows.setdefault(
            ret.supplier_id,
            {
                "supplier_id": ret.supplier_id,
                "supplier_name": ret.supplier.name,
                "invoice_count": 0,
                "total": Decimal("0"),
            },
        )
        row["total"] -= ret.total
    # المستند المعكوس يبقى في فترته الأصلية، وأثر العكس سالبًا في فترة قيد
    # العكس — نفس قاعدة تقارير البيع. فلترة POSTED وحدها كانت تمحو فاتورة
    # يناير المعكوسة في مارس من التقريرين معًا.
    for inv in PurchaseInvoice.objects.filter(pk__in=reversed_invoice_ids or []).select_related("supplier"):
        row = rows.setdefault(
            inv.supplier_id,
            {
                "supplier_id": inv.supplier_id,
                "supplier_name": inv.supplier.name,
                "invoice_count": 0,
                "total": Decimal("0"),
            },
        )
        row["invoice_count"] -= 1
        row["total"] -= inv.total
    for ret in PurchaseReturn.objects.filter(pk__in=reversed_return_ids or []).select_related("supplier"):
        row = rows.setdefault(
            ret.supplier_id,
            {
                "supplier_id": ret.supplier_id,
                "supplier_name": ret.supplier.name,
                "invoice_count": 0,
                "total": Decimal("0"),
            },
        )
        row["total"] += ret.total
    out = [
        {
            "supplier_id": r["supplier_id"],
            "supplier_name": r["supplier_name"],
            "invoice_count": r["invoice_count"],
            "total": _money(r["total"]),
        }
        for r in sorted(rows.values(), key=lambda r: -r["total"])
    ]
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": out,
        "grand_total": _money(sum((r["total"] for r in rows.values()), Decimal("0"))),
    }


def purchase_by_product(company, date_from, date_to, branch=None) -> dict:
    """المشتريات حسب المنتج/التصنيف (بنود فواتير مرحّلة مطروحًا منها المرتجعات).

    branch: نطاق فرع واحد على بنود الفواتير والمرتجعات.

    المرتجع يدخل التقرير بتاريخ المرتجع لا بتاريخ فاتورته الأصلية: بناء
    الصفوف من الفواتير وحدها كان يُسقط مرتجعًا في فترة لاحقة لفاتورته
    (شراء 100 في نوفمبر، مرتجع 20 في ديسمبر → تقرير ديسمبر لا يظهر فيه
    الصنف أصلًا)، فيختفي أثر المرتجع من كل تقرير لاحق. الآن منتجات
    الفواتير ومنتجات المرتجعات تُجمع في صف واحد لكل منتج بكمية ومالية
    سالبتين للمرتجع وحده.
    """
    from purchasing.models import PurchaseInvoiceLine, PurchaseReturnLine

    fields = ("product__id", "product__name", "product__sku", "product__category__name")
    reversed_invoice_ids = _reversed_doc_ids(PurchaseInvoice, company, date_from, date_to, branch)
    reversed_return_ids = _reversed_doc_ids(PurchaseReturn, company, date_from, date_to, branch)
    lines = (
        PurchaseInvoiceLine.objects.filter(
            invoice__company=company,
            invoice__status__in=(PurchaseInvoice.Status.POSTED, PurchaseInvoice.Status.REVERSED),
            invoice__invoice_date__gte=date_from,
            invoice__invoice_date__lte=date_to,
        )
        .values(*fields)
        .annotate(quantity=Sum("quantity"), total=Sum("line_total"))
    )
    if branch is not None:
        lines = lines.filter(invoice__branch=branch)
    ret_lines = (
        PurchaseReturnLine.objects.filter(
            purchase_return__company=company,
            purchase_return__status__in=(PurchaseReturn.Status.POSTED, PurchaseReturn.Status.REVERSED),
            purchase_return__return_date__gte=date_from,
            purchase_return__return_date__lte=date_to,
        )
        .values(*fields)
        .annotate(quantity=Sum("quantity"), total=Sum("line_total"))
    )
    if branch is not None:
        ret_lines = ret_lines.filter(purchase_return__branch=branch)

    by_product = {}
    for row in lines:
        by_product[row["product__id"]] = {
            "product_id": row["product__id"],
            "product_name": row["product__name"],
            "sku": row["product__sku"],
            "category": row["product__category__name"],
            "quantity": Decimal(row["quantity"] or "0"),
            "total": Decimal(row["total"] or "0"),
        }
    for row in ret_lines:
        entry = by_product.setdefault(
            row["product__id"],
            {
                "product_id": row["product__id"],
                "product_name": row["product__name"],
                "sku": row["product__sku"],
                "category": row["product__category__name"],
                "quantity": Decimal("0"),
                "total": Decimal("0"),
            },
        )
        entry["quantity"] -= Decimal(row["quantity"] or "0")
        entry["total"] -= Decimal(row["total"] or "0")

    # نفس قاعدة البيع: المستند المعكوس يبقى في فترته، وأثر العكس سالبًا في
    # فترة العكس — الفاتورة المعكوسة تُخصم، والمرتجع المعكوس يُضاف ثانية.
    def _apply(rows_qs, sign):
        for row in rows_qs:
            entry = by_product.setdefault(
                row["product__id"],
                {
                    "product_id": row["product__id"],
                    "product_name": row["product__name"],
                    "sku": row["product__sku"],
                    "category": row["product__category__name"],
                    "quantity": Decimal("0"),
                    "total": Decimal("0"),
                },
            )
            entry["quantity"] += sign * Decimal(row["quantity"] or "0")
            entry["total"] += sign * Decimal(row["total"] or "0")

    if reversed_invoice_ids:
        _apply(
            PurchaseInvoiceLine.objects.filter(invoice_id__in=reversed_invoice_ids)
            .values(*fields)
            .annotate(quantity=Sum("quantity"), total=Sum("line_total")),
            -1,
        )
    if reversed_return_ids:
        _apply(
            PurchaseReturnLine.objects.filter(purchase_return_id__in=reversed_return_ids)
            .values(*fields)
            .annotate(quantity=Sum("quantity"), total=Sum("line_total")),
            +1,
        )
    rows = [
        {
            "product_id": entry["product_id"],
            "product_name": entry["product_name"],
            "sku": entry["sku"],
            "category": entry["category"],
            "quantity": str(entry["quantity"]),
            "total": _money(entry["total"]),
        }
        for entry in sorted(by_product.values(), key=lambda e: -e["total"])
    ]
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": rows,
        "grand_total": _money(sum((entry["total"] for entry in by_product.values()), Decimal("0"))),
    }


def purchase_price_variance(company, date_from, date_to, branch=None) -> dict:
    """تباين الأسعار: سعر كل بند في أمر شراء مقابل آخر سعر شراء سابق
    لنفس المنتج (من فاتورة مرحّلة) — الفرق % لكل بند ومتوسط لكل منتج.

    branch: أوامر وفواتير الفرع نفسه (سعر مرجعي من فرع آخر كان يقارن
    سعر فرع بسعر غيره).
    """
    from purchasing.models import PurchaseInvoiceLine, PurchaseOrderLine

    # آخر سعر شراء لكل منتج قبل الفترة (مرجع)، وآخر سعر داخل الفترة.
    rows = []
    po_lines = (
        PurchaseOrderLine.objects.filter(
            order__company=company,
            order__order_date__gte=date_from,
            order__order_date__lte=date_to,
        )
        .select_related("order", "product")
        .order_by("order__order_date", "id")
    )
    if branch is not None:
        po_lines = po_lines.filter(order__branch=branch)
    for line in po_lines:
        # السعر المرجعي كما كان معروفًا يوم الأمر: فاتورة عُكست بعد تاريخ
        # الأمر كانت سارية وقته فتظل مرجعًا، وفاتورة عُكست قبله لا تكون
        # مرجعًا. حصرها في POSTED كان يُسقط بند الأمر من تقرير فبراير بعد
        # عكس فاتورة يناير في مارس — رقم فترة قديمة يتغيّر بأثر رجعي.
        prior_qs = PurchaseInvoiceLine.objects.filter(
            invoice__company=company,
            product=line.product,
            invoice__invoice_date__lt=line.order.order_date,
        ).filter(
            Q(invoice__status=PurchaseInvoice.Status.POSTED)
            | Q(
                invoice__status=PurchaseInvoice.Status.REVERSED,
                invoice__journal_entry__reversals__entry_date__gt=line.order.order_date,
            )
        )
        if branch is not None:
            prior_qs = prior_qs.filter(invoice__branch=branch)
        prior = prior_qs.order_by("-invoice__invoice_date", "-id").first()
        if prior is None:
            continue
        old = prior.unit_cost
        new = line.unit_cost
        variance = (
            ((new - old) / old * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if old > 0
            else Decimal("0")
        )
        rows.append(
            {
                "order_number": line.order.number,
                "order_date": str(line.order.order_date),
                "supplier_name": line.order.supplier.name,
                "product_id": line.product_id,
                "product_name": line.product.name,
                "old_price": _money(old),
                "new_price": _money(new),
                "variance_percent": str(variance),
            }
        )
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": rows,
        "count": len(rows),
    }


def purchase_on_time_delivery(company, date_from, date_to, branch=None) -> dict:
    """التزام التوريد: مدة الاستلام لكل أمر شراء (تاريخ أول فاتورة
    مرتبطة به − تاريخ الأمر) — متوسط المدة + عدد الأوامر المستلمة
    خلال 7 أيام مقابل ما بعدها. لا تاريخ تسليم متوقع مسجَّل على
    الأمر، فالتعريف: الاستلام خلال 7 أيام = في الموعد.
    """
    from purchasing.models import PurchaseOrder

    orders = (
        PurchaseOrder.objects.filter(
            company=company,
            order_date__gte=date_from,
            order_date__lte=date_to,
            status__in=(PurchaseOrder.Status.PARTIAL, PurchaseOrder.Status.RECEIVED),
        )
        .select_related("supplier")
        .prefetch_related("invoices")
    )
    if branch is not None:
        orders = orders.filter(branch=branch)
    rows = []
    for order in orders:
        posted_invoices = [inv for inv in order.invoices.all() if inv.status == PurchaseInvoice.Status.POSTED]
        if not posted_invoices:
            continue
        first_receipt = min(inv.invoice_date for inv in posted_invoices)
        days = (first_receipt - order.order_date).days
        rows.append(
            {
                "order_number": order.number,
                "order_date": str(order.order_date),
                "supplier_name": order.supplier.name,
                "first_receipt_date": str(first_receipt),
                "days_to_receive": days,
                "on_time": days <= 7,
            }
        )
    on_time = sum(1 for r in rows if r["on_time"])
    avg_days = (sum(r["days_to_receive"] for r in rows) / len(rows)) if rows else None
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": rows,
        "order_count": len(rows),
        "on_time_count": on_time,
        "late_count": len(rows) - on_time,
        "avg_days_to_receive": str(round(avg_days, 1)) if avg_days is not None else None,
    }


def top_suppliers(company, date_from, date_to, limit=10, branch=None) -> dict:
    """أكبر الموردين إنفاقًا في الفترة (من purchase_by_supplier)."""
    data = purchase_by_supplier(company, date_from, date_to, branch=branch)
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "rows": data["rows"][:limit],
        "grand_total": data["grand_total"],
    }


# ---------------------------------------------------------------------------
# التدفقات النقدية — الطريقة غير المباشرة
# ---------------------------------------------------------------------------
#
# تبدأ بصافي ربح الفترة، ثم:
#   1) تسويات غير نقدية تُضاف/تُخصم من الربح (إهلاك، فروق عملة، تخفيض NRV،
#      أرباح/خسائر استبعاد أصول).
#   2) التغير في رأس المال العامل (زيادة أصل تشغيلي تستهلك نقدًا، زيادة التزام
#      تُوفّر نقدًا).
#   3) الاستثمارية والتمويلية: من القائمة المباشرة نفسها (تدفقات نقدية فعلية
#      لا تُستنتج من الربح).
# ثم يُقارن المجموع بصافي التغير في النقد من القائمة المباشرة على نفس الفترة،
# وأي فرق يظهر في سطر «فروق غير مصنفة» بقيمته كما هي — لا يُقرَّب إلى صفر
# ولا يُوزَّع على البنود.
#
# ملاحظتان محاسبيتان مقصودتان:
# - تخفيض NRV يُضاف كتسوية غير نقدية، ويُستبعد أثره من تغير المخزون (وإلا
#   عُدّ مرتين: مرة كخسارة غير نقدية ومرة كنقص مخزون يبدو تحصيلًا).
# - فروق العملة تُحسب مرة واحدة: ربح/خسارة إعادة التقييم تُعكس في تسوية
#   «فروق إعادة تقييم العملة» داخل التسويات، وأثرها على أرصدة الذمم يُستبعد
#   من تغير رأس المال العامل (إعادة التقييم تغيير قياس لا حركة)، وأثرها على
#   النقدية يظهر سطرًا واحدًا `fx_effect` مأخوذًا من القائمة المباشرة — لا
#   يُضاف مرتين ولا يُترك في «غير مصنف».

# التصنيف في المجموعتين أدناه يمشي على شجرة الحسابات لا على مطابقة الكود
# حرفيًا: كل حساب تحت جذر داخل المجموعة يدخل مع جذره في أي عمق (1101 تحت
# 1100، و2002 تحت 2001 تحت 2000)، وإلا سقط رصيد الحساب الفرعي من التغير في
# رأس المال العامل وظهر الفرق في «غير مصنف» مع أن التدفق تشغيلي. الشجرة من
# دليل الشركة نفسه، فدليل مخصص يمشي على شجرته. كل حساب يُحتسب في مجموعة
# واحدة فقط (claimed) فلا يتكرر رصيد بين مجموعتين متداخلتين.

# حسابات إضافية تُقرأ من فئات الأصول والأصول نفسها وتُضم لجذور المجموعة:
# فئة الأصل تستطيع تحديد حساب مصروف إهلاك أو أرباح/خسائر استبعاد غير
# الافتراضي (6400/4210/6401)، والأصل يحتفظ بالحسابات التي رُحّل بها فعلًا
# (assets.services.resolve_asset_accounts: صريح > الفئة > الافتراضي).
# مفتاح المجموعة ← (مفتاح حسابات المصروفات، مفتاح حسابات الإيرادات)
_CFI_ASSET_ACCOUNT_SIDES = {
    "depreciation": ("depreciation_expense", None),
    "asset_disposal": ("disposal_loss", "disposal_gain"),
}

# مجموعات التسويات غير النقدية: (المفتاح، الاسم، أكواد مصروفات، أكواد إيرادات)
_CFI_NON_CASH_GROUPS = (
    ("depreciation", "إهلاك الأصول الثابتة", ("6400",), ()),
    ("fx_differences", "فروق إعادة تقييم العملة", ("5710", "5720"), ("4710", "4720")),
    ("nrv_write_down", "تخفيض المخزون إلى صافي القيمة البيعية", ("5200",), ()),
    ("asset_disposal", "أرباح/خسائر بيع واستبعاد الأصول", ("6401",), ("4210",)),
)

# التغير في رأس المال العامل: (المفتاح، الاسم، أكواد أصول، أكواد خصوم)
# 1156 مديونية تأمينات الموظف و1420 ذمم تعويضات تأمين الأصول أصول تشغيلية
# (تُنشأ عند الحاجة، فهي في CURRENT_ASSET_CODES لا في الدليل الافتراضي دائمًا)،
# و2220 الزكاة المستحقة التزام تشغيلي — كانت الثلاثة خارج المجموعات كلها
# فسقط تغيرها في «غير مصنف». 1900 جارٍ بين الفروع مقصود استبعاده: تحويل بين
# فرعين ليس تدفقًا تشغيليًا، ويُصفَّر على مستوى الشركة.
_CFI_WORKING_CAPITAL_GROUPS = (
    ("receivables", "العملاء وأوراق القبض", ("1100", "1120", "1140", "1230"), ()),
    ("inventory", "المخزون", ("1200", "1210", "1220", "1240"), ()),
    (
        "prepaid",
        "مصروفات مقدمة وأصول تشغيلية",
        ("1150", "1155", "1156", "1157", "1160", "1170", "1180", "1190", "1300", "1310", "1420", "1990"),
        (),
    ),
    ("payables", "الموردون", (), ("2000", "2020")),
    (
        "accruals",
        "مصروفات وضرائب مستحقة",
        (),
        ("2100", "2110", "2120", "2130", "2190", "2200", "2210", "2220", "2300", "2320"),
    ),
    ("advances", "إيرادات مقدمة من العملاء", (), ("2140",)),
)


def _role_tree_codes(company, field, fallback):
    """أكواد شجرة الحساب المربوط لدور (الحساب وذرّيته)، أو الكود القياسي.

    التصنيف في التقارير يبنى على الشجرة لا على الأكواد المكتوبة: حساب
    «مخزون مواد طبية» تحت جذر المخزون المربوط ينتمي للمجموعة ولو كان كوده
    مختلفًا، وشركة بأكواد مختلفة تبقى مجموعاتها صحيحة.
    """
    from retail.accounts import account_tree_ids

    return account_tree_ids(company, (linked_account_code(company, field, fallback),))


def _role_tree_and_code(company, field, fallback):
    """(كود جذر الدور, أكواد شجرته): الربط إن وُجد، والكود القياسي سقوطًا أخيرًا."""
    from retail.accounts import account_tree_ids

    code = linked_account_code(company, field, fallback)
    return code, account_tree_ids(company, (code,))


# أدوار كل مجموعة: (حقل الربط, الكود القياسي). الدور المربوط يُسقط كوده
# القياسي من المجموعة — الربط أساس والكود القياسي سقوط أخير فقط (قرار
# ٣١ ديسمبر، نفس قاعدة ٩ ديسمبر: الحساب يأتي من ربط الشركة).
_WORKING_CAPITAL_ROLES = {
    "receivables": (("customer_control_account", "1100"),),
    "inventory": (("inventory_account", "1200"),),
    "payables": (("supplier_control_account", "2000"),),
    "accruals": (
        ("input_vat_account", "2100"),
        ("accrued_expense_account", "2120"),
        ("payroll_tax_payable_account", "2110"),
        ("payroll_payable_account", "2200"),
        ("insurance_payable_account", "2210"),
    ),
    "advances": (("customer_advance_account", "2140"),),
}


def _working_capital_groups(company):
    """مجموعات التدفق النقدي التشغيلي من ربط الشركة لا من أكواد مكتوبة.

    الدور المربوط: مجموعته شجرة الحساب المربوط وحدها، وكوده القياسي
    يُسقط من المجموعة (شركة بأكواد مختلفة كان حسابها يدخل مجموعته
    مرتين أو يظهر كود غير موجود في شجرتها). الدور غير المربوط: يبقى
    على قائمته القياسية كما كان — فالشركة على الدليل الافتراضي لا
    يتغيّر رقمها.
    """
    from accounting.models import ChartOfAccount

    extra = {}
    linked_standard_codes = {}
    for key, roles in _WORKING_CAPITAL_ROLES.items():
        tree_ids = set()
        dropped = set()
        for field, fallback in roles:
            code, tree = _role_tree_and_code(company, field, fallback)
            tree_ids |= tree
            if code != fallback:
                dropped.add(fallback)
        extra[key] = tree_ids
        linked_standard_codes[key] = dropped
    codes_by_id = dict(ChartOfAccount.objects.filter(company=company).values_list("id", "code"))
    groups = []
    for key, label, asset_codes, liability_codes in _CFI_WORKING_CAPITAL_GROUPS:
        dropped = linked_standard_codes.get(key, set())
        if dropped:
            asset_codes = tuple(code for code in asset_codes if code not in dropped)
            liability_codes = tuple(code for code in liability_codes if code not in dropped)
        extra_codes = {codes_by_id[pk] for pk in extra.get(key, set()) if pk in codes_by_id}
        if key in ("receivables", "inventory"):
            asset_codes = tuple(sorted(set(asset_codes) | extra_codes))
        elif key in ("payables", "accruals", "advances"):
            liability_codes = tuple(sorted(set(liability_codes) | extra_codes))
        groups.append((key, label, asset_codes, liability_codes))
    return groups


def _cfi_rows(company, date_to, branch=None):
    """أرصدة الحسابات حتى تاريخ — خريطة كود ← سطر ميزان المراجعة."""
    from accounting.services import trial_balance as _trial_balance

    rows = _trial_balance(company, date_to=date_to, branch=branch)["rows"]
    return {row["code"]: row for row in rows}


def _cfi_signed(row):
    """رصيد الحساب في اتجاهه الطبيعي: مدين للأصول/المصروفات، دائن لغيرها."""
    if row is None:
        return ZERO
    debit = Decimal(str(row["debit"] or "0"))
    credit = Decimal(str(row["credit"] or "0"))
    if row["kind"] in ("liability", "equity", "revenue"):
        return credit - debit
    return debit - credit


def _cfi_sum(index, codes):
    total = ZERO
    for code in codes:
        total += _cfi_signed(index.get(code))
    return total


def _cfi_fx_movements(company, date_from, date_to, branch=None):
    """أثر إعادة تقييم العملة لكل حساب في الفترة (قيود `fx_`)، بالاتجاه الطبيعي.

    إعادة التقييم تغيّر رصيد الذمم والنقد بلا تدفق حقيقي، وربحها داخل صافي
    الربح أصلًا؛ فبلا استبعادها من تغير رأس المال العامل تُحسب مرتين.
    """
    from accounting.services import effective_journal_lines

    qs = effective_journal_lines(company).filter(
        entry__entry_date__gte=date_from,
        entry__entry_date__lte=date_to,
        entry__source_type__startswith="fx_",
    )
    if branch is not None:
        from accounting.services import branch_line_q

        qs = qs.filter(branch_line_q(branch))
    movements = defaultdict(lambda: ZERO)
    for row in qs.values("account__code", "account__kind", "debit", "credit"):
        net = Decimal(row["debit"] or 0) - Decimal(row["credit"] or 0)
        if row["account__kind"] in ("liability", "equity", "revenue"):
            net = -net
        movements[row["account__code"]] += net
    return movements


def _cfi_opening_movements(company, date_from, date_to, branch=None):
    """حركة قيود الأرصدة الافتتاحية داخل الفترة لكل حساب، بالاتجاه الطبيعي.

    رصيد بداية لا نشاط: قيد افتتاحي على احتجاز تأمين 2320 أو ذمم غير مفوترة
    1230 كان يدخل «تغير رأس المال العامل» فيظهر تدفقًا تشغيليًا وهميًا
    وفرقًا في «غير مصنف» (بند ١٨). يُستبعد بنفس منطق فروق إعادة التقييم.
    """
    from accounting.services import effective_journal_lines

    qs = effective_journal_lines(company).filter(
        entry__entry_date__gte=date_from,
        entry__entry_date__lte=date_to,
        entry__source_type__in=OPENING_SOURCE_TYPES,
    )
    if branch is not None:
        from accounting.services import branch_line_q

        qs = qs.filter(branch_line_q(branch))
    movements = defaultdict(lambda: ZERO)
    for row in qs.values("account__code", "account__kind", "debit", "credit"):
        net = Decimal(row["debit"] or 0) - Decimal(row["credit"] or 0)
        if row["account__kind"] in ("liability", "equity", "revenue"):
            net = -net
        movements[row["account__code"]] += net
    return movements


def _cfi_noncash_equity_movements(company, date_from, date_to, branch=None):
    """حركة الفترة في القيود التي تمس حقوق الملكية وبلا أي سطر نقدي.

    مساهمة عينية (مخزون 10,000 مقابل رأس مال 3000) ليست تدفقًا نقديًا في
    أي طرف، لكن تغير المخزون يدخل تسوية رأس المال العامل فتنزل التشغيلية
    10,000 بلا مقابل نقدي، فيخرج فرق «غير مصنف» و`reconciles=false`
    و`unclassified_accounts` فارغة (لا تقرأ حقوق الملكية). تُستبعد حركة
    هذه القيود من التغير كما تُستبعد فروق إعادة التقييم والأرصدة
    الافتتاحية، وتُعرض صراحة في `non_cash_movements`.
    """
    from accounting.services import effective_journal_lines

    qs = effective_journal_lines(company).filter(
        entry__entry_date__gte=date_from,
        entry__entry_date__lte=date_to,
    )
    if branch is not None:
        from accounting.services import branch_line_q

        qs = qs.filter(branch_line_q(branch))
    equity_entries = set(qs.filter(account__kind="equity").values_list("entry_id", flat=True))
    if not equity_entries:
        return {}
    cash_entries = set(
        qs.filter(entry_id__in=equity_entries, account__code__in=_cash_codes(company)).values_list(
            "entry_id", flat=True
        )
    )
    non_cash_entries = equity_entries - cash_entries
    if not non_cash_entries:
        return {}
    movements = defaultdict(lambda: ZERO)
    for row in qs.filter(entry_id__in=non_cash_entries).values("account__code", "account__kind", "debit", "credit"):
        net = Decimal(row["debit"] or 0) - Decimal(row["credit"] or 0)
        if row["account__kind"] in ("liability", "equity", "revenue"):
            net = -net
        movements[row["account__code"]] += net
    return dict(movements)


def _cfi_non_cash_rows(company, movements):
    """أسطر حقوق الملكية التي حركتها غير نقدية (للعرض في `non_cash_movements`)."""
    codes = [code for code, amount in movements.items() if amount != ZERO]
    if not codes:
        return []
    names = dict(
        ChartOfAccount.objects.filter(company=company, code__in=codes, kind="equity").values_list("code", "name_ar")
    )
    return [(code, names[code], movements[code]) for code in sorted(names)]


def _cfi_unclassified_accounts(index, claimed, company):
    """حسابات لها رصيد ولم تدخل أي مجموعة ولا هي نقد — للتشخيص.

    بند ١٨: كان الفرق يظهر كرقم في «غير مصنف» بلا بيان أي حساب سقط. هذه
    القائمة تسمّي الحسابات الساقطة برصيدها، فمن يرى `reconciles=false`
    يعرف فورًا أي حساب يحتاج تصنيفًا (`statement_class`) أو جذرًا في مجموعة.
    """
    cash_codes = _cash_codes(company)
    rows = []
    for code in sorted(index):
        row = index[code]
        if code in claimed or code in cash_codes:
            continue
        if row.get("kind") not in ("asset", "liability"):
            continue
        balance = _cfi_signed(row)
        if balance == ZERO:
            continue
        rows.append({"code": code, "account": row.get("account") or "", "balance": _money(balance)})
    return rows


def _cfi_account_tree(company):
    """خريطة كود ← كود الأب من دليل حسابات الشركة (فراغ للجذر)."""
    from accounting.models import ChartOfAccount

    return dict(ChartOfAccount.objects.filter(company=company).values_list("code", "parent__code"))


def _cfi_asset_accounts(company):
    """حسابات الإهلاك والاستبعاد المسجَّلة فعلًا على فئات الأصول وأصولها.

    إهلاك على حساب مخصص للفئة (مثل 6410 «إهلاك سيارات») ينقص الربح بلا
    نقد، فإن لم يُضم للحسابات الافتراضية لم تُضفه التسوية، فيظهر التدفق
    التشغيلي أقل بمقداره. نفس المنطق لأرباح/خسائر الاستبعاد المخصصة.
    الفئات تُقرأ أيضًا لتغطية فئة أُعدّت قبل وجود أصول.
    """
    from assets.models import Asset, AssetCategory

    fields = ("depreciation_expense_account__code", "disposal_gain_account__code", "disposal_loss_account__code")
    codes = {"depreciation_expense": set(), "disposal_gain": set(), "disposal_loss": set()}
    rows = AssetCategory.objects.filter(company=company).values_list(*fields)
    rows = list(rows) + list(Asset.objects.filter(company=company).values_list(*fields))
    for row in rows:
        for key, code in zip(codes, row):
            if code:
                codes[key].add(code)
    return codes


def _product_account_codes(company):
    """أكواد حسابات المخزون وتكلفة المبيعات المختارة على فئات المنتجات وأصنافها.

    الفئة (أو الصنف) قد تربط المخزون أو تكلفة المبيعات بحساب مخصص من
    دليل الشركة، فتقارير المخزون وقائمة الدخل يجب أن تلتقطه — وإلا
    ظهر رصيد المخزون ناقصًا والتكلفة خارج «تكلفة البضاعة المباعة».
    الإيراد يُقرأ بالنوع فلا يحتاج مجموعة أكواد.
    """
    from retail.models import Category, Product

    codes = {"inventory": set(), "cogs": set(), "revenue": set()}
    fields = ("inventory_account__code", "cogs_account__code", "revenue_account__code")
    rows = list(Category.objects.filter(company=company).values_list(*fields))
    rows += list(Product.objects.filter(company=company).values_list(*fields))
    for inventory, cogs, revenue in rows:
        if inventory:
            codes["inventory"].add(inventory)
        if cogs:
            codes["cogs"].add(cogs)
        if revenue:
            # حساب إيراد مربوط بمنتج/فئة إيراد نشاط بتعريفه (ق-8)،
            # ولو كان كوده مخصصًا خارج جذور النشاط الافتراضية.
            codes["revenue"].add(revenue)
    return codes


def _cfi_group_codes(index, roots, parents):
    """أكواد الأرصدة المنتمية لشجرة أي جذر: الجذر نفسه وكل ما تحته في أي عمق.

    مجموعة (set) فلا يُحتسب الحساب مرتين لو كان جذرًا فرعيًا داخل قائمة
    الجذور نفسها، ولا يعتمد على أن الأكواد موجودة في دليل الحسابات: حساب
    بكود جذر لكنه غير مسجَّل (نادر) يبقى داخلًا كما كان.
    """
    roots = set(roots)
    matched = set()
    for code in index:
        node, seen = code, set()
        while node and node not in seen:
            if node in roots:
                matched.add(code)
                break
            seen.add(node)
            node = parents.get(node)
    return matched


def _cfi_other_operating(company, claimed, parents):
    """أصول/خصوم متداولة لم تدخل أي مجموعة مسمّاة — بحقل التصنيف لا بالكود.

    مجموعات رأس المال العامل المسمّاة تعمل بقوائم جذور ثابتة، فأي حساب
    تشغيلي مخصص بلا أب (مقدمة إيجار 1350 مثلًا) كان يسقط من رأس المال
    العامل ويظهر في «غير مصنف» كأن الطريقتين لا تتطابقان — فرق وهمي.

    المستبعدون:
    - **النقد والبنك** (`_cash_codes`: 1000/1010/1020 ∪ حسابات الخزينة):
      تغيّرها هو موضوع القائمة، وإدخالها في رأس المال العامل يحسبه مرتين.
    - **1900 بين الفروع**: تحويل بين فرعين ليس تدفقًا تشغيليًا.
    - **ما استُهلك في مجموعة مسمّاة** (`claimed`)، فلا يتكرر رصيد.

    التصنيف فارغ (حساب قديم لم يُصنَّف بعد) ⇒ يبقى خارج المجموعة: لا نغيّر
    رقمًا بحساب لا تصنيف له.
    """
    from accounting.models import ChartOfAccount

    # نفس تعريف النقدية في الملف (`_cash_codes`): CASH_CODES الثابتة ∪ حسابات
    # الخزينة. إعادة اشتقاقها من حسابات الخزينة وحدها كانت تُسقط 1010/1020
    # غير المربوطة بخزينة، فيُحسب رصيدها مرتين (رأس مال عامل + نقدية).
    cash_codes = _cash_codes(company)
    assets, liabilities = set(), set()
    rows = ChartOfAccount.objects.filter(
        company=company,
        statement_class__in=("CURRENT_ASSET", "CURRENT_LIABILITY"),
    ).values_list("code", "statement_class")
    for code, statement_class in rows:
        if code in claimed or code in cash_codes:
            continue
        node, seen, under_interbranch = code, set(), False
        while node and node not in seen:
            if node == "1900":
                under_interbranch = True
                break
            seen.add(node)
            node = parents.get(node)
        if under_interbranch:
            continue
        (assets if statement_class == "CURRENT_ASSET" else liabilities).add(code)
    return assets, liabilities


def _cfi_period_movement(company, date_from, date_to, codes, branch=None, source_prefix=None):
    """(مدين، دائن) لحركة الفترة على أكواد — **بلا قيود الإقفال**.

    التسويات غير النقدية كانت تُحسب **فرق رصيدين تراكميين**، وقيد الإقفال
    (٣١ ديسمبر) يصفّر حسابات المصروف والإيراد، فالتغير عبر سنة مقفولة صفر
    مهما كان الإهلاك — فتسوية الإهلاك تطلع صفرًا والقائمة لا تتطابق.
    الحركة داخل الفترة مع استبعاد قيود الإقفال تُعطي المصروف المحمَّل فعلًا.
    """
    if not codes:
        return ZERO, ZERO
    lines = (
        effective_journal_lines(company)
        .filter(
            entry__entry_date__gte=date_from,
            entry__entry_date__lte=date_to,
            account__code__in=list(codes),
        )
        .exclude(entry__source_type="closing")
    )
    if source_prefix:
        # بند ١٨: تسوية فروق العملة تقتصر على إعادة التقييم (`fx_`) لا على
        # الفرق المحقق الذي دخل النقد فعلًا.
        lines = lines.filter(entry__source_type__startswith=source_prefix)
    if branch is not None:
        lines = lines.filter(branch_line_q(branch))
    totals = lines.aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return totals["debit"] or ZERO, totals["credit"] or ZERO


def cash_flow_indirect(company, date_from, date_to, branch=None):
    """قائمة التدفقات النقدية بالطريقة غير المباشرة لنفس الفترة.

    النتيجة تحمل الطريقتين معًا: صافي الطريقة غير المباشرة، وصافي القائمة
    المباشرة (`direct_net_cash_flow`)، والفرق بينهما في `difference` ويظهر
    أيضًا كسطر `unclassified` داخل القائمة حتى يتساوى المجموعان ولا يضيع فرق.
    """
    direct = cash_flow(company, date_from, date_to, branch=branch)
    statement = income_statement(company, date_from, date_to, branch=branch)
    net_income = Decimal(str(statement["net_income"]))

    opening_index = _cfi_rows(company, date_from - datetime.timedelta(days=1), branch=branch)
    closing_index = _cfi_rows(company, date_to, branch=branch)

    # شجرة الحسابات مرة واحدة للفترة: تُستخدم لضم الحسابات الفرعية إلى
    # جذورها في كل مجموعة، و«claimed» يمنع احتساب رصيد في مجموعتين.
    parents = _cfi_account_tree(company)
    asset_accounts = _cfi_asset_accounts(company)
    claimed = set()

    def _codes(roots):
        codes = _cfi_group_codes(closing_index, roots, parents) | _cfi_group_codes(opening_index, roots, parents)
        codes -= claimed
        claimed.update(codes)
        return codes

    adjustments = []
    adjustments_total = ZERO
    for key, label, expense_codes, revenue_codes in _CFI_NON_CASH_GROUPS:
        expense_key, revenue_key = _CFI_ASSET_ACCOUNT_SIDES.get(key, (None, None))
        expense_roots = tuple(expense_codes) + tuple(sorted(asset_accounts.get(expense_key, ())))
        revenue_roots = tuple(revenue_codes) + tuple(sorted(asset_accounts.get(revenue_key, ())))
        expense_codes = _codes(expense_roots)
        revenue_codes = _codes(revenue_roots)
        # الحركة داخل الفترة بلا قيود الإقفال — لا فرق رصيدين تراكميين
        # (بند #١: الإقفال يصفّر المصروف فتطلع التسوية صفرًا في كل سنة مقفلة).
        # بند ١٨: فرق العملة **المحقق** (من تحصيل/سداد فعلي) نقد دخل فعلًا
        # ويُلتقط عبر تغير رأس المال العامل، فإدخاله هنا كتسوية غير نقدية
        # يخصمه مرتين ويترك فرقًا في «غير مصنف». التسوية تقتصر على قيود
        # إعادة التقييم (`fx_`) — أي الفرق غير المحقق وحده.
        fx_only = "fx_" if key == "fx_differences" else None
        expense_debit, expense_credit = _cfi_period_movement(
            company, date_from, date_to, expense_codes, branch=branch, source_prefix=fx_only
        )
        revenue_debit, revenue_credit = _cfi_period_movement(
            company, date_from, date_to, revenue_codes, branch=branch, source_prefix=fx_only
        )
        expense_part = expense_debit - expense_credit
        revenue_part = revenue_credit - revenue_debit
        # مصروف غير نقدي يُضاف للربح، وإيراد غير نقدي يُخصم منه.
        amount = (expense_part - revenue_part).quantize(CENT, rounding=ROUND_HALF_UP)
        adjustments.append({"key": key, "label": label, "amount": _money(amount)})
        adjustments_total += amount

    nrv_amount = Decimal(next(a["amount"] for a in adjustments if a["key"] == "nrv_write_down"))

    fx_movements = _cfi_fx_movements(company, date_from, date_to, branch=branch)
    # بند ١٨: الرصيد الافتتاحي ليس تدفقًا. حركة قيد افتتاحي على 2320/1230
    # داخل الفترة كانت تُقرأ «تغيرًا في رأس المال العامل» فيظهر تدفق
    # تشغيلي وهمي (الطبية 2020: 13,080 من افتتاحيات غير نقدية). تُستبعد
    # من التغير كما تُستبعد فروق إعادة التقييم.
    opening_movements = _cfi_opening_movements(company, date_from, date_to, branch=branch)
    # مساهمة عينية/سحب عيني مقابل حقوق ملكية: حركة غير نقدية لا تدفق،
    # فتُستبعد من تغير رأس المال العامل (بند متوسط — موديول التقارير).
    non_cash_equity = _cfi_noncash_equity_movements(company, date_from, date_to, branch=branch)
    working_capital = []
    working_capital_total = ZERO
    product_accounts = _product_account_codes(company)
    for key, label, asset_codes, liability_codes in _working_capital_groups(company):
        if key == "inventory":
            # حسابات المخزون المخصصة لفئات/أصناف تدخل مجموعة المخزون.
            asset_codes = tuple(asset_codes) + tuple(sorted(product_accounts["inventory"]))
        asset_codes = _codes(asset_codes)
        liability_codes = _codes(liability_codes)
        asset_change = _cfi_sum(closing_index, asset_codes) - _cfi_sum(opening_index, asset_codes)
        liability_change = _cfi_sum(closing_index, liability_codes) - _cfi_sum(opening_index, liability_codes)
        # أثر إعادة تقييم العملة على الذمم ليس حركة رأس مال عامل: ربحة داخل
        # صافي الربح، وإدخاله في التغير يحسبه مرتين. يُستبعد من الطرفين.
        asset_change -= sum((fx_movements.get(code, ZERO) for code in asset_codes), ZERO)
        liability_change -= sum((fx_movements.get(code, ZERO) for code in liability_codes), ZERO)
        asset_change -= sum((opening_movements.get(code, ZERO) for code in asset_codes), ZERO)
        liability_change -= sum((opening_movements.get(code, ZERO) for code in liability_codes), ZERO)
        asset_change -= sum((non_cash_equity.get(code, ZERO) for code in asset_codes), ZERO)
        liability_change -= sum((non_cash_equity.get(code, ZERO) for code in liability_codes), ZERO)
        if key == "inventory":
            # تخفيض NRV أنقص المخزون بلا نقد: يُستبعد من التغير النقدي.
            asset_change += nrv_amount
        amount = (liability_change - asset_change).quantize(CENT, rounding=ROUND_HALF_UP)
        working_capital.append(
            {
                "key": key,
                "label": label,
                "change": _money(liability_change - asset_change),
                "amount": _money(amount),
            }
        )
        working_capital_total += amount

    # الحسابات التشغيلية التي لم تدخل أي مجموعة مسمّاة: تُصنّف بحقل
    # `statement_class` لا بقائمة جذور ثابتة. حساب متداول مخصص بلا أب (مثل
    # 1350 مقدمات) كان يسقط في «غير مصنف» فيُعلن فرقًا وهميًا بين الطريقتين.
    other_assets, other_liabilities = _cfi_other_operating(company, claimed, parents)
    if other_assets or other_liabilities:
        other_asset_change = _cfi_sum(closing_index, other_assets) - _cfi_sum(opening_index, other_assets)
        other_liability_change = _cfi_sum(closing_index, other_liabilities) - _cfi_sum(opening_index, other_liabilities)
        other_asset_change -= sum((fx_movements.get(code, ZERO) for code in other_assets), ZERO)
        other_liability_change -= sum((fx_movements.get(code, ZERO) for code in other_liabilities), ZERO)
        other_asset_change -= sum((non_cash_equity.get(code, ZERO) for code in other_assets), ZERO)
        other_liability_change -= sum((non_cash_equity.get(code, ZERO) for code in other_liabilities), ZERO)
        other_amount = (other_liability_change - other_asset_change).quantize(CENT, rounding=ROUND_HALF_UP)
        working_capital.append(
            {
                "key": "other_operating",
                "label": "أصول وخصوم تشغيلية أخرى (مصنّفة متداول)",
                "change": _money(other_liability_change - other_asset_change),
                "amount": _money(other_amount),
            }
        )
        working_capital_total += other_amount
        claimed |= other_assets | other_liabilities

    # أثر إعادة التقييم في قائمة الدخل يُعكَس أصلًا في تسوية «فروق إعادة
    # تقييم العملة»؛ فالمطلوب هنا فقط ألا يدخل تغير رأس المال العامل، وأن
    # يظهر جزؤه النقدي في بند أثر فروق العملة.
    operating_net = (net_income + adjustments_total + working_capital_total).quantize(CENT, rounding=ROUND_HALF_UP)
    investing_net = Decimal(str(direct["investing"]["net"]))
    financing_net = Decimal(str(direct["financing"]["net"]))
    transfers_net = Decimal(str(direct["transfers"]["net"]))
    direct_net = Decimal(str(direct["net_cash_flow"]))

    # أثر فروق العملة على النقدية: بند صريح كما في القائمة المباشرة —
    # بلا سطر له يقع الفرق في «غير مصنف».
    fx_effect = Decimal(str(direct["fx_effect"]))
    subtotal = operating_net + investing_net + financing_net + transfers_net + fx_effect
    unclassified = (direct_net - subtotal).quantize(CENT, rounding=ROUND_HALF_UP)
    total_net = (subtotal + unclassified).quantize(CENT, rounding=ROUND_HALF_UP)
    return {
        "company": company.id,
        "branch_id": branch.pk if branch else None,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "method": "غير المباشرة — من صافي الربح وتسوياته وتغير رأس المال العامل",
        "net_income": _money(net_income),
        "adjustments": adjustments,
        "adjustments_total": _money(adjustments_total),
        "working_capital": working_capital,
        "working_capital_total": _money(working_capital_total),
        "operating": {"net": _money(operating_net)},
        "investing": {
            "inflows": direct["investing"]["inflows"],
            "outflows": direct["investing"]["outflows"],
            "net": _money(investing_net),
        },
        "financing": {
            "inflows": direct["financing"]["inflows"],
            "outflows": direct["financing"]["outflows"],
            "net": _money(financing_net),
        },
        "transfers": {"net": _money(transfers_net)},
        "fx_effect": _money(fx_effect),
        "unclassified": _money(unclassified),
        "difference": _money(unclassified),
        # بند ١٨: الحسابات ذات الرصيد التي لم تدخل أي مجموعة ولا هي نقد.
        # تُعرض صراحة («بنود تحتاج تصنيف») فلا يبقى الفرق رقمًا مجهولًا.
        "unclassified_accounts": _cfi_unclassified_accounts(closing_index, claimed, company),
        # الحركات غير النقدية مقابل حقوق الملكية: تُعرض بندًا صريحًا (لا تدخل
        # القائمة) فيعرف قارئ `reconciles` أن الفرق مصدره تصنيف لا نقدية.
        "non_cash_movements": [
            {"code": code, "account": account, "amount": _money(amount)}
            for code, account, amount in _cfi_non_cash_rows(company, non_cash_equity)
        ],
        "reconciles": unclassified == ZERO,
        "net_cash_flow": _money(total_net),
        "direct_net_cash_flow": _money(direct_net),
        "opening_cash": direct["opening_cash"],
        "closing_cash": direct["closing_cash"],
    }


def inventory_book_value_reconciliation(company, branch_id=None) -> dict:
    """مطابقة القيمة الدفترية للمخزون (L-040) مع رصيد حسابات المخزون لكل فرع.

    `Stock.book_value` يساوي مجموع ما رُحّل فعليًا على حساب المخزون لصف
    المخزون (زيادة بالاستلام، نقص بالصرف، وتخفيض NRV). مجموع الصفوف في
    الفرع لازم يساوي رصيد حسابات المخزون للفرع نفسه. أي فرق يظهر كسطر
    يحتاج مراجعة — لا يُصحَّح تلقائيًا ولا يُخفى، لأن الفرق يعني حركة
    مخزون رُحّلت بلا تحديث قيمة الصف (مسار ناقص) أو العكس.

    الحسابات المقروءة ليست ١٢٠٠ وحده: كل شجرة المخزون تحت ١٢٠٠ (حساب
    فرعي مثل «مخزون مواد طبية»)، وأي حساب مخزون رُبط بفئة منتج أو بصنف
    ولو كان كوده خارج الشجرة. القراءة على ١٢٠٠ وحدها كانت تُظهر أي حساب
    مخصص كفرق وهمي — وهو بالضبط التقرير الذي يُفترض أن يفضح فرقًا حقيقيًا.
    """
    from retail.accounts import account_tree_ids
    from retail.models import Stock

    stocks = Stock.objects.filter(company=company)
    if branch_id:
        stocks = stocks.filter(branch_id=branch_id)
    totals = defaultdict(lambda: Decimal("0"))
    for row in stocks.values("branch_id").annotate(total=Sum("book_value")):
        totals[row["branch_id"]] = row["total"] or Decimal("0")

    inventory_root = linked_account_code(company, "inventory_account", "1200")
    inventory_account_ids = account_tree_ids(company, (inventory_root,))
    linked_codes = _product_account_codes(company)["inventory"] - {inventory_root}
    if linked_codes:
        inventory_account_ids |= set(
            ChartOfAccount.objects.filter(company=company, code__in=linked_codes).values_list("pk", flat=True)
        )
    lines = effective_journal_lines(company).filter(account_id__in=inventory_account_ids)
    if branch_id:
        from accounting.services import branch_line_q

        lines = lines.filter(branch_line_q(branch_id))
    gl_totals = defaultdict(lambda: Decimal("0"))
    for row in lines.values("branch_id").annotate(debit=Sum("debit"), credit=Sum("credit")):
        gl_totals[row["branch_id"]] = (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))

    branches = Branch.objects.filter(company=company)
    if branch_id:
        branches = branches.filter(pk=branch_id)
    names = {b.pk: b.name for b in branches}
    rows = []
    for branch_pk in sorted(set(totals) | set(gl_totals), key=lambda pk: str(pk)):
        subledger = (totals.get(branch_pk) or Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
        ledger = (gl_totals.get(branch_pk) or Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
        difference = (subledger - ledger).quantize(CENT, rounding=ROUND_HALF_UP)
        rows.append(
            {
                "branch_id": branch_pk,
                "branch_name": names.get(branch_pk, ""),
                "inventory_book_value": str(subledger),
                "gl_1200_balance": str(ledger),
                "difference": str(difference),
                "needs_review": difference != 0,
            }
        )
    total_book = sum((totals.get(pk) or Decimal("0") for pk in totals), Decimal("0"))
    total_gl = sum((gl_totals.get(pk) or Decimal("0") for pk in gl_totals), Decimal("0"))
    return {
        "company": company.id,
        "branches": rows,
        "inventory_book_value": str(total_book.quantize(CENT, rounding=ROUND_HALF_UP)),
        "gl_1200_balance": str(total_gl.quantize(CENT, rounding=ROUND_HALF_UP)),
        "difference": str((total_book - total_gl).quantize(CENT, rounding=ROUND_HALF_UP)),
        "rows_needing_review": sum(1 for row in rows if row["needs_review"]),
    }


def subcontractor_statement(company, subcontractor, date_from, date_to, branch=None, contract=None) -> dict:
    """كشف حساب مقاول باطن — حركة ذمّته على المستندات، مطابقة لرصيد 2000.

    الحركة على ذمة المورد وحدها: الشهادة المعتمدة تُقيَّد بالصافي بعد
    المحجوز والخصم من المنبع وزائد ضريبة المدخلات (نفس قيد الاعتماد)،
    والدفعة المرحّلة تسدّد الذمة بقيمتها النقدية + محجوزها. الرصيد
    الختامي يُطابَق برصيد 2000 على القيود الفعّالة حتى تاريخ الكشف.

    المحجوز (2300) التزام منفصل: يُعرض في قسمه لكل عقد (احتُجز/صُرف/
    متبقٍ) ولا يدخل رصيد الكشف — وإلا ظهر على المقاول مستحق لم يُستحق له.

    الفرق بين رصيد المستندات ورصيد الدفتر يُعلن ولا يُسوّى: سببه قيد يدوي
    على 2000 أو مستند مرحّل بلا قيد، وهو ما يجب أن يراه المحاسب.
    """
    _reset_control_codes()
    from accounting.services import EFFECTIVE_STATUSES
    from contracting.models import (
        SubcontractorCertificate,
        SubcontractorContract,
        SubcontractorPayment,
        SubcontractorRetentionRelease,
    )

    contracts = (
        SubcontractorContract.objects.filter(company=company, subcontractor=subcontractor)
        .exclude(status=SubcontractorContract.Status.CANCELLED)
        .select_related("project")
        .order_by("id")
    )
    if contract is not None:
        contracts = contracts.filter(pk=contract.pk)
    if branch is not None:
        contracts = contracts.filter(project__branch=branch)
    contract_rows = list(contracts)
    contract_ids = [row.pk for row in contract_rows]
    labels = {row.pk: (row.number or row.title) for row in contract_rows}

    rows = []
    contract_totals = {pk: {"certified": Decimal("0"), "paid": Decimal("0")} for pk in contract_ids}
    retention_withheld = {pk: Decimal("0") for pk in contract_ids}
    if contract_ids:
        certificates = SubcontractorCertificate.objects.filter(
            contract_id__in=contract_ids,
            status=SubcontractorCertificate.Status.APPROVED,
        ).order_by("certificate_date", "id")
        for certificate in certificates:
            # قيد الاعتماد: دائن 2000 بالقيمة − المحجوز − الخصم من المنبع + الضريبة.
            payable = (
                (certificate.amount or Decimal("0"))
                - (certificate.retention_amount or Decimal("0"))
                - (certificate.withholding_amount or Decimal("0"))
                + (certificate.tax_amount or Decimal("0"))
            )
            contract_totals[certificate.contract_id]["certified"] += payable
            # المحتجَز حتى تاريخ الكشف فقط — يقابله المحرَّر حتى التاريخ نفسه.
            if certificate.certificate_date <= date_to:
                retention_withheld[certificate.contract_id] += certificate.retention_amount or Decimal("0")
            rows.append(
                {
                    "date": certificate.certificate_date,
                    "kind": "certificate",
                    "kind_ar": "شهادة أعمال معتمدة",
                    "contract_id": certificate.contract_id,
                    "contract": labels.get(certificate.contract_id, ""),
                    "reference": certificate.number or f"#{certificate.pk}",
                    "description": f"اعتماد أعمال معتمدة — {labels.get(certificate.contract_id, '')}",
                    "debit": Decimal("0"),
                    "credit": payable,
                    "gross": certificate.amount or Decimal("0"),
                    "retention": certificate.retention_amount or Decimal("0"),
                    "withholding": certificate.withholding_amount or Decimal("0"),
                    "vat": certificate.tax_amount or Decimal("0"),
                }
            )
        payments = (
            SubcontractorPayment.objects.filter(
                contract_id__in=contract_ids,
                status=SubcontractorPayment.Status.POSTED,
            )
            .select_related("certificate")
            .order_by("payment_date", "id")
        )
        for payment in payments:
            settled = (payment.amount or Decimal("0")) + (payment.retention_held or Decimal("0"))
            contract_totals[payment.contract_id]["paid"] += settled
            certificate_ref = ""
            if payment.certificate_id is not None:
                certificate_ref = payment.certificate.number or f"#{payment.certificate_id}"
            rows.append(
                {
                    "date": payment.payment_date,
                    "kind": "payment",
                    "kind_ar": "دفعة مسددة",
                    "contract_id": payment.contract_id,
                    "contract": labels.get(payment.contract_id, ""),
                    "reference": payment.number or f"#{payment.pk}",
                    "description": (
                        f"سداد على العقد {labels.get(payment.contract_id, '')}"
                        + (f" — شهادة {certificate_ref}" if certificate_ref else " — دفعة بلا شهادة")
                    ),
                    "debit": settled,
                    "credit": Decimal("0"),
                    "gross": payment.amount or Decimal("0"),
                    "retention": payment.retention_held or Decimal("0"),
                    "withholding": Decimal("0"),
                    "vat": Decimal("0"),
                }
            )

    rows.sort(key=lambda row: (row["date"], 0 if row["kind"] == "certificate" else 1, row["reference"]))
    opening = Decimal("0")
    total_certified = Decimal("0")
    total_paid = Decimal("0")
    running = Decimal("0")
    period_rows = []
    for row in rows:
        movement = row["credit"] - row["debit"]
        if row["date"] < date_from:
            opening += movement
            continue
        # مستند بتاريخ بعد تاريخ الكشف لا يدخل كشفًا حتى تاريخه.
        if row["date"] > date_to:
            continue
        total_certified += row["credit"]
        total_paid += row["debit"]
        running += movement
        period_rows.append(
            {
                "date": str(row["date"]),
                "kind": row["kind"],
                "kind_ar": row["kind_ar"],
                "contract_id": row["contract_id"],
                "contract": row["contract"],
                "reference": row["reference"],
                "description": row["description"],
                "debit": _money(row["debit"]),
                "credit": _money(row["credit"]),
                "balance": _money(opening + running),
                "gross": _money(row["gross"]),
                "retention": _money(row["retention"]),
                "withholding": _money(row["withholding"]),
                "vat": _money(row["vat"]),
            }
        )
    closing = opening + total_certified - total_paid

    # رصيد 2000 على قيوده حتى تاريخ الكشف — قراءة مستقلة عن المستندات.
    payable_account = ChartOfAccount.objects.filter(company=company, code=_control_code(company, "2000")).first()
    ledger_balance = Decimal("0")
    if payable_account is not None and contract_ids:
        certificate_ids = [
            str(pk)
            for pk in SubcontractorCertificate.objects.filter(contract_id__in=contract_ids).values_list("pk", flat=True)
        ]
        payment_ids = [
            str(pk)
            for pk in SubcontractorPayment.objects.filter(contract_id__in=contract_ids).values_list("pk", flat=True)
        ]
        source_filter = Q(pk__in=[])
        if certificate_ids:
            source_filter |= Q(entry__source_type="subcontractor_certificate", entry__source_id__in=certificate_ids)
        if payment_ids:
            source_filter |= Q(entry__source_type__startswith="subcontractor_payment", entry__source_id__in=payment_ids)
        # قيد الدفعة نفسه يُرحّل من الخزينة (وسم treasury_transaction وبلا
        # source_id)، فبلا سطره هنا يخرج مدين 2000 من المطابقة ويظهر فرق
        # وهمي بقيمة الدفعات. الربط بمستنده لا بوسمه: entry الخزينة.
        payment_entry_ids = [
            entry_id
            for entry_id in SubcontractorPayment.objects.filter(
                contract_id__in=contract_ids, treasury_transaction__journal_entry__isnull=False
            ).values_list("treasury_transaction__journal_entry_id", flat=True)
        ]
        if payment_entry_ids:
            source_filter |= Q(entry_id__in=payment_entry_ids)
        totals = JournalLine.objects.filter(
            source_filter,
            entry__company=company,
            entry__status__in=EFFECTIVE_STATUSES,
            entry__entry_date__lte=date_to,
            entry__reversal_of__isnull=True,
            account=payable_account,
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        ledger_balance = (totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0"))

    releases = {}
    if contract_ids:
        for release in (
            SubcontractorRetentionRelease.objects.filter(
                contract_id__in=contract_ids,
                status=SubcontractorRetentionRelease.Status.POSTED,
                release_date__lte=date_to,
            )
            .values("contract_id")
            .annotate(total=Sum("amount"))
        ):
            releases[release["contract_id"]] = release["total"] or Decimal("0")

    contract_out = []
    for row in contract_rows:
        withheld = retention_withheld[row.pk]
        released = releases.get(row.pk, Decimal("0"))
        contract_out.append(
            {
                "contract_id": row.pk,
                "number": row.number,
                "title": row.title,
                "project": row.project.name if row.project_id else "",
                "amount": _money(row.amount),
                "certified": _money(contract_totals[row.pk]["certified"]),
                "paid": _money(contract_totals[row.pk]["paid"]),
                "balance": _money(contract_totals[row.pk]["certified"] - contract_totals[row.pk]["paid"]),
                "retention_withheld": _money(withheld),
                "retention_released": _money(released),
                "retention_remaining": _money(withheld - released),
            }
        )

    return {
        "company": company.id,
        "subcontractor_id": subcontractor.pk,
        "subcontractor_name": subcontractor.name,
        "subcontractor_phone": subcontractor.phone,
        "contract_filter": contract.pk if contract is not None else None,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "count": len(period_rows),
        "opening_balance": _money(opening),
        "total_certified": _money(total_certified),
        "total_paid": _money(total_paid),
        "closing_balance": _money(closing),
        "rows": period_rows,
        "contracts": contract_out,
        "retention": {
            "withheld_to_date": _money(sum(retention_withheld.values(), Decimal("0"))),
            "released_to_date": _money(sum(releases.values(), Decimal("0"))),
            "remaining": _money(sum(retention_withheld.values(), Decimal("0")) - sum(releases.values(), Decimal("0"))),
        },
        "reconciliation": {
            "documents_balance": _money(closing),
            "ledger_balance": _money(ledger_balance),
            "difference": _money(closing - ledger_balance),
            "note_ar": (
                "مطابقة رصيد 2000 على القيود الفعّالة حتى تاريخ الكشف. أي فرق يعني قيدًا يدويًا "
                "على حساب الموردين أو مستندًا مرحّلًا بلا قيد — يُعرض ولا يُسوّى تلقائيًا."
            ),
        },
        "basis_ar": (
            "الشهادة المعتمدة تُقيَّد بالصافي (القيمة − المحجوز − الخصم من المنبع + ضريبة المدخلات)، "
            "والدفعة المرحّلة تُسدد بقيمتها + محجوزها. المحجوز على 2300 لا يدخل الرصيد."
        ),
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


def service_contract_profitability(company, date_from, date_to, branch=None, contract=None) -> dict:
    """ربحية العقد الخدمي — إيراد مفوتر ناقص الخامات وعمالة الفنيين.

    الإيراد من الفواتير المرحّلة المنسوبة للعقد (فاتورة دورة اشتراك أو
    فاتورة أمر شغل)، صافيًا بعد المرتجعات المرحّلة. والتكلفة من مصدرين
    مسجّلين أصلًا ولا يُعاد حساب أي منهما هنا:

    - الخامات: ``ServiceWorkOrderMaterial.total_cost`` لما صُرف فعلًا في
      الفترة (تاريخ الصرف) — لا الكميات المطلوبة ولا أسعار البيع.
    - العمالة: توزيع ``technician_labor_allocation`` لكل دورة رواتب
      مرحّلة تتداخل مع الفترة (نفس أرقام شاشة توزيع العمالة حرفيًا).

    ما لا يُنسب إلى عقد لا يُوزَّع بالتقدير: خامات وعمالة أوامر بلا عقد
    تظهر في سطر «غير موزّع»، ومجموع الصفوف + غير الموزّع = إجمالي
    التكلفة، فلا يختفي رقم.
    """
    from hr.models import PayrollCycle
    from retail.models import SalesInvoice, SalesReturn
    from services.models import (
        ServiceBillingCycle,
        ServiceContract,
        ServiceOrder,
        ServiceWorkOrderMaterial,
    )
    from services.services import technician_labor_allocation

    contracts_qs = ServiceContract.objects.filter(company=company).select_related("customer")
    if branch is not None:
        contracts_qs = contracts_qs.filter(branch=branch)
    if contract is not None:
        contracts_qs = contracts_qs.filter(pk=contract.pk)
    contract_rows = list(contracts_qs.order_by("title", "id"))
    contract_ids = [row.pk for row in contract_rows]

    invoice_to_contract: dict = {}
    orders_per_contract: dict = {pk: 0 for pk in contract_ids}
    unbilled_orders: dict = {pk: 0 for pk in contract_ids}
    if contract_ids:
        for link in ServiceBillingCycle.objects.filter(contract_id__in=contract_ids).exclude(
            status=ServiceBillingCycle.Status.CANCELLED
        ):
            if link.sales_invoice_id:
                invoice_to_contract.setdefault(link.sales_invoice_id, link.contract_id)
        for order in ServiceOrder.objects.filter(contract_id__in=contract_ids).values(
            "contract_id", "sales_invoice_id"
        ):
            orders_per_contract[order["contract_id"]] = orders_per_contract.get(order["contract_id"], 0) + 1
            if order["sales_invoice_id"]:
                invoice_to_contract.setdefault(order["sales_invoice_id"], order["contract_id"])
            else:
                unbilled_orders[order["contract_id"]] = unbilled_orders.get(order["contract_id"], 0) + 1

    revenue_by_contract: dict = {pk: Decimal("0") for pk in contract_ids}
    returns_by_contract: dict = {pk: Decimal("0") for pk in contract_ids}
    invoice_rates: dict = {}
    if invoice_to_contract:
        invoices = SalesInvoice.objects.filter(
            company=company,
            pk__in=list(invoice_to_contract),
            status=SalesInvoice.Status.POSTED,
            invoice_date__gte=date_from,
            invoice_date__lte=date_to,
        )
        for invoice in invoices:
            rate = Decimal(str(invoice.exchange_rate or "1"))
            invoice_rates[invoice.pk] = rate
            net = ((invoice.subtotal or Decimal("0")) - (invoice.discount_total or Decimal("0"))) * rate
            contract_id = invoice_to_contract[invoice.pk]
            revenue_by_contract[contract_id] = revenue_by_contract.get(contract_id, Decimal("0")) + net
        # المرتجع بعملة فاتورته — لا سعر صرف خاص به في النموذج.
        # المرتجع يتبع **دورته** هو: يُقرأ بفواتير العقد كلها (لا فواتير
        # الفترة وحدها) ويُرشَّح بتاريخ المرتجع. حصره في فواتير الفترة كان
        # يُخفي مرتجعًا على فاتورة خارجها من تقرير دورته تمامًا (تقرير
        # فبراير يقرأ صفرًا)، وحذف الحد الأدنى وحده كان يخصم مرتجع فبراير
        # من إيراد يناير.
        returns = SalesReturn.objects.filter(
            sales_invoice_id__in=list(invoice_to_contract),
            status=SalesReturn.Status.POSTED,
            return_date__gte=date_from,
            return_date__lte=date_to,
        ).select_related("sales_invoice")
        for sales_return in returns:
            rate = Decimal(str(getattr(sales_return.sales_invoice, "exchange_rate", None) or "1"))
            net = ((sales_return.subtotal or Decimal("0")) - (sales_return.discount_total or Decimal("0"))) * rate
            contract_id = invoice_to_contract.get(sales_return.sales_invoice_id)
            if contract_id is not None:
                returns_by_contract[contract_id] = returns_by_contract.get(contract_id, Decimal("0")) + net

    material_totals: dict = {}
    for row in (
        ServiceWorkOrderMaterial.objects.filter(
            order__company=company,
            consumed=True,
            consumed_at__date__gte=date_from,
            consumed_at__date__lte=date_to,
        )
        .values("order__contract_id")
        .annotate(cost=Sum("total_cost"))
    ):
        material_totals[row["order__contract_id"]] = row["cost"] or Decimal("0")

    labor_by_contract: dict = {}
    cycles = PayrollCycle.objects.filter(
        company=company,
        status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
        period_start__lte=date_to,
        period_end__gte=date_from,
    ).order_by("period_start", "id")
    for cycle in cycles:
        allocation = technician_labor_allocation(cycle, branch=branch)
        for row in allocation["contracts"]:
            key = row["contract_id"]
            labor_by_contract[key] = labor_by_contract.get(key, Decimal("0")) + Decimal(str(row["allocated_cost"]))

    rows = []
    for row in contract_rows:
        revenue = revenue_by_contract.get(row.pk, Decimal("0")) - returns_by_contract.get(row.pk, Decimal("0"))
        materials = material_totals.get(row.pk, Decimal("0"))
        labor = labor_by_contract.get(row.pk, Decimal("0"))
        cost = materials + labor
        profit = revenue - cost
        rows.append(
            {
                "contract_id": row.pk,
                "title": row.title,
                "customer": row.customer.name if row.customer_id else "",
                "status": row.status,
                "billing_mode": row.billing_mode,
                "contract_value": _money(row.price),
                "orders": orders_per_contract.get(row.pk, 0),
                "unbilled_orders": unbilled_orders.get(row.pk, 0),
                "revenue": _money(revenue),
                "returns": _money(returns_by_contract.get(row.pk, Decimal("0"))),
                "materials_cost": _money(materials),
                "labor_cost": _money(labor),
                "total_cost": _money(cost),
                "profit": _money(profit),
                "margin_pct": _money(profit * Decimal("100") / revenue if revenue > 0 else Decimal("0")),
            }
        )
    rows.sort(key=lambda item: Decimal(item["profit"]), reverse=True)

    unallocated_materials = material_totals.get(None, Decimal("0"))
    unallocated_labor = labor_by_contract.get(None, Decimal("0"))
    unallocated_orders = ServiceOrder.objects.filter(
        company=company,
        contract__isnull=True,
        completed_date__gte=date_from,
        completed_date__lte=date_to,
    ).count()
    totals = {
        key: sum((Decimal(item[key]) for item in rows), Decimal("0"))
        for key in ("revenue", "returns", "materials_cost", "labor_cost", "total_cost", "profit")
    }
    total_revenue = totals["revenue"]
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "count": len(rows),
        "rows": rows,
        "totals": {key: _money(value) for key, value in totals.items()},
        "total_margin_pct": _money(
            totals["profit"] * Decimal("100") / total_revenue if total_revenue > 0 else Decimal("0")
        ),
        "loss_contracts": sum(1 for item in rows if Decimal(item["profit"]) < 0),
        "unallocated": {
            "materials_cost": _money(unallocated_materials),
            "labor_cost": _money(unallocated_labor),
            "total_cost": _money(unallocated_materials + unallocated_labor),
            "orders": unallocated_orders,
            "note_ar": "أوامر شغل بلا عقد: خامتها وعمالتها لا تُنسب لعقد — تُعرض هنا ولا تُوزَّع بالتقدير.",
        },
        "basis_ar": (
            "الإيراد فواتير مرحّلة (دورة اشتراك أو أمر شغل) صافيًا بعد المرتجعات بعملة الشركة؛ "
            "التكلفة خامات مصروفة فعلًا + توزيع عمالة الفنيين من دورات الرواتب المرحّلة."
        ),
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


def owner_profitability_report(company, date_from, date_to, branch=None, owner=None) -> dict:
    """ربحية صاحب العربية — إيراد البوالص وربح الشركة وصافي التسوية لكل صاحب.

    الإيراد والتكلفة والربح من ``logistics_reports`` نفسها (تقرير النقل
    المعتمد: الفاتورة السارية والبنود والمرتجعات وقيد التسليم)، فلا
    يخرج رقم هنا يخالف شاشة النقل. وفوقها أعمدة التسوية من مستندات
    التسوية المرحّلة: المحتجَز، والعهد، والمطالبات، والدفعات المقدمة،
    والمصروفات على الصاحب، والصافي المدفوع.

    «صافي التسوية» يُعاد حسابه من أعمدة المستند نفسه (إجمالي المستحق −
    المحتجَز − الخصومات − المصروفات) ويُطابَق بالصافي المدفوع: الفرق
    يُعلن في عموده ولا يُسوّى.

    البوالص التي لم تدخل تسوية قائمة تظهر في عمود «غير مسوّى» بعددها
    وقيمتها الاسمية (سعر صاحب العربية في المستند) — لا تُوزَّع على
    الأصحاب بالتقدير ولا تُحذف.
    """
    from django.db.models import Exists, OuterRef
    from logistics.models import OwnerSettlement, OwnerSettlementLine, Waybill
    from logistics.services import logistics_reports

    base = logistics_reports(company, branch=branch, date_from=date_from, date_to=date_to)
    profit_rows = {row["id"]: row for row in base["by_owner"]}

    settlements = (
        OwnerSettlement.objects.filter(
            company=company,
            status=OwnerSettlement.Status.POSTED,
            settlement_date__gte=date_from,
            settlement_date__lte=date_to,
        )
        .values("owner_id")
        .annotate(
            count=Count("id"),
            gross=Sum("gross_entitlement"),
            commission=Sum("commission_total"),
            withholding=Sum("withholding_total"),
            wht=Sum("wht_amount"),
            custody=Sum("custody_total"),
            claims=Sum("claims_total"),
            advances=Sum("advances_total"),
            extras=Sum("owner_extras_total"),
            net_paid=Sum("net_paid"),
        )
    )
    if branch is not None:
        settlements = settlements.filter(branch=branch)
    settlement_rows = {row["owner_id"]: row for row in settlements}

    live_settlement_line = OwnerSettlementLine.objects.filter(waybill=OuterRef("pk"), reversed_at__isnull=True)
    waybills = Waybill.objects.filter(company=company).exclude(status=Waybill.Status.CANCELLED)
    if branch is not None:
        waybills = waybills.filter(branch=branch)
    waybills = waybills.filter(pickup_date__gte=date_from, pickup_date__lte=date_to)
    unsettled = {
        row["owner_id"]: row
        for row in waybills.annotate(has_live_settlement=Exists(live_settlement_line))
        .filter(has_live_settlement=False)
        .values("owner_id")
        .annotate(count=Count("pk"), nominal=Sum("owner_price"))
    }

    owner_ids = set(profit_rows) | set(settlement_rows) | set(unsettled)
    owner_ids.discard(None)
    # فلتر «صاحب عربية واحد»: الشاشة هي المالك الوحيد لأرباح/أرصدة أصحاب
    # العربيات (٢٧/١٢)، وجدول الأرصدة اللي كان في تقارير النقل اتشال.
    if owner is not None:
        owner_ids = {pk for pk in owner_ids if pk == owner}
    names = dict(Supplier.objects.filter(company=company, pk__in=owner_ids).values_list("pk", "name"))
    zero = Decimal("0")
    rows = []
    for owner_id in sorted(owner_ids, key=lambda pk: names.get(pk, "")):
        profit_row = profit_rows.get(owner_id) or {}
        settlement = settlement_rows.get(owner_id) or {}
        pending = unsettled.get(owner_id) or {}
        revenue = Decimal(profit_row.get("client_total") or "0")
        entitlement = Decimal(profit_row.get("owner_gross") or "0")
        profit = Decimal(profit_row.get("profit") or "0")
        gross = Decimal(str(settlement.get("gross") or "0"))
        withholding = Decimal(str(settlement.get("withholding") or "0"))
        wht = Decimal(str(settlement.get("wht") or "0"))
        custody = Decimal(str(settlement.get("custody") or "0"))
        claims = Decimal(str(settlement.get("claims") or "0"))
        advances = Decimal(str(settlement.get("advances") or "0"))
        extras = Decimal(str(settlement.get("extras") or "0"))
        net_paid = Decimal(str(settlement.get("net_paid") or "0"))
        net_computed = gross - wht - withholding - custody - claims - advances - extras
        rows.append(
            {
                "owner_id": owner_id,
                "owner_name": names.get(owner_id, profit_row.get("name") or ""),
                "waybills": profit_row.get("waybills") or 0,
                "client_revenue": _money(revenue),
                "owner_entitlement": _money(entitlement),
                "company_profit": _money(profit),
                "margin_pct": _money(profit * Decimal("100") / revenue if revenue > 0 else zero),
                "settlements": settlement.get("count") or 0,
                "settled_gross": _money(gross),
                "commission_total": _money(Decimal(str(settlement.get("commission") or "0"))),
                "withholding": _money(withholding),
                "wht": _money(wht),
                "custody": _money(custody),
                "claims": _money(claims),
                "advances": _money(advances),
                "owner_extras": _money(extras),
                "net_computed": _money(net_computed),
                "net_paid": _money(net_paid),
                "settlement_difference": _money(net_computed - net_paid),
                "unsettled_waybills": pending.get("count") or 0,
                "unsettled_nominal": _money(Decimal(str(pending.get("nominal") or "0"))),
            }
        )

    money_keys = (
        "client_revenue",
        "owner_entitlement",
        "company_profit",
        "settled_gross",
        "commission_total",
        "withholding",
        "wht",
        "custody",
        "claims",
        "advances",
        "owner_extras",
        "net_computed",
        "net_paid",
        "settlement_difference",
        "unsettled_nominal",
    )
    totals = {key: _money(sum((Decimal(item[key]) for item in rows), zero)) for key in money_keys}
    totals["waybills"] = sum(item["waybills"] for item in rows)
    totals["settlements"] = sum(item["settlements"] for item in rows)
    totals["unsettled_waybills"] = sum(item["unsettled_waybills"] for item in rows)
    totals["owners"] = len(rows)
    total_revenue = Decimal(totals["client_revenue"])
    return {
        "company": company.id,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "branch": branch.id if branch is not None else None,
        "count": len(rows),
        "rows": rows,
        "totals": totals,
        "total_margin_pct": _money(
            Decimal(totals["company_profit"]) * Decimal("100") / total_revenue if total_revenue > 0 else zero
        ),
        "loss_owners": sum(1 for item in rows if Decimal(item["company_profit"]) < 0),
        "sources": {
            "revenue_and_profit": "logistics_reports.by_owner",
            "settlement": "owner_settlements (POSTED) في الفترة",
            "unsettled": "بوالص الفترة بلا سطر تسوية قائم",
        },
        "basis_ar": (
            "الإيراد والربح من تقرير النقل المعتمد (فاتورة سارية ومرتجعات وبنود). صافي التسوية "
            "يُعاد حسابه من أعمدة مستند التسوية ويُطابَق بالصافي المدفوع. البوالص غير المسوّاة "
            "تُعرض بقيمتها الاسمية بعددها."
        ),
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


def employee_earnings(company, date_from, date_to, branch=None, employee=None) -> dict:
    """بيان استحقاقات الموظفين: صف لكل موظف (أساسي · بدلات وحوافز · إجمالي).

    الفترة حرة، والأرقام من الدورات **الكاملة** التي تقع فترتها داخل المدى،
    لأن المرتب شهري: لا تقسيم لجزء شهر. لو المدى داخل شهر واحد تُقرأ دورات
    ذلك الشهر كاملة ويُعلن ذلك في ``basis`` حتى لا يُقرأ الرقم كأنه لفترة
    جزئية. الأرقام من نفس لقطات كشف المرتب (``basic_salary_snapshot`` وسطور
    ``earning`` و``earnings_total``) فتطابق القسيمة بالقرش.
    """
    from hr.models import PayrollCycle

    def _month_bounds(value):
        start = value.replace(day=1)
        return start, datetime.date(start.year, start.month, calendar.monthrange(start.year, start.month)[1])

    cycles = PayrollCycle.objects.filter(
        company=company,
        status__in=POSTED_CYCLE_STATUSES,
        period_start__gte=date_from,
        period_end__lte=date_to,
    )
    basis = "cycles"
    if not cycles.exists():
        month_start, month_end = _month_bounds(date_from)
        if date_to <= month_end:
            cycles = PayrollCycle.objects.filter(
                company=company,
                status__in=POSTED_CYCLE_STATUSES,
                period_start__gte=month_start,
                period_end__lte=month_end,
            )
            basis = "whole_month"
    if not cycles.exists():
        # مدى يقطع شهرين (١٥ يناير ← ٢٠ فبراير) كان يرجع صفرًا بلا سبب مفهوم:
        # الدورة لا تقع كاملة داخل المدى. هنا تُقرأ الدورات التي **تتقاطع**
        # معه، والأساس يُعلن صريحًا فلا يُقرأ الرقم كأنه لفترة جزئية.
        cycles = PayrollCycle.objects.filter(
            company=company,
            status__in=POSTED_CYCLE_STATUSES,
            period_start__lte=date_to,
            period_end__gte=date_from,
        )
        if cycles.exists():
            basis = "intersecting"

    rows = {}
    for cycle in cycles.order_by("period_start", "pk"):
        results = cycle.results.select_related("employee").prefetch_related("lines")
        results = _payroll_results_in_branch(results, branch)
        if employee is not None:
            results = results.filter(employee=employee)
        for result in results:
            key = result.employee_id
            row = rows.setdefault(
                key,
                {
                    "employee_id": key,
                    "employee_code": result.employee.code,
                    "employee_name": result.employee.full_name_ar,
                    "basic": Decimal("0"),
                    "allowances": Decimal("0"),
                    "total": Decimal("0"),
                    "items": {},
                },
            )
            row["basic"] += result.basic_salary_snapshot or Decimal("0")
            row["total"] += result.earnings_total or Decimal("0")
            # «بدلات وحوافز» = الإجمالي − الأساسي، فيضبط العمودان مع الإجمالي
            # دائمًا. التفصيل يعرض بنود الاستحقاق الحقيقية فقط: سطور العرض،
            # وحصة صاحب العمل، وتسوية الضريبة (خصم/ردّ) ليست بدلًا.
            for line in result.lines.all():
                if line.display_only or line.kind_snapshot != "earning":
                    continue
                if line.code_snapshot in ("BASIC", "EMPLOYER_SHARE_DISPLAY", "EMPLOYER_SHARE_OFFSET"):
                    continue
                if line.code_snapshot.startswith("TAX-SETTLE"):
                    continue
                bucket = row["items"].setdefault(line.name_snapshot, Decimal("0"))
                row["items"][line.name_snapshot] = bucket + (line.amount or Decimal("0"))

    payload_rows = []
    totals = {"basic": Decimal("0"), "allowances": Decimal("0"), "total": Decimal("0")}
    for row in sorted(rows.values(), key=lambda item: item["employee_code"]):
        row["allowances"] = row["total"] - row["basic"]
        for key in ("basic", "allowances", "total"):
            totals[key] += row[key]
        payload_rows.append(
            {
                "employee_id": row["employee_id"],
                "employee_code": row["employee_code"],
                "employee_name": row["employee_name"],
                "basic": _money(row["basic"]),
                "allowances": _money(row["allowances"]),
                "total": _money(row["total"]),
                "items": [{"name": name, "amount": _money(amount)} for name, amount in sorted(row["items"].items())],
            }
        )
    return {
        "company": company.pk,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "basis": basis,
        "branch_id": branch.pk if branch is not None else None,
        "branch_name": branch.name if branch is not None else "",
        "cycle_ids": list(cycles.values_list("pk", flat=True)),
        "rows": payload_rows,
        "totals": {
            "basic": _money(totals["basic"]),
            "allowances": _money(totals["allowances"]),
            "total": _money(totals["total"]),
            "employee_count": len(payload_rows),
        },
    }


def doctor_revenue(company, date_from, date_to, branch=None, doctor=None) -> dict:
    """تقرير إيراد الأطباء: صف لكل طبيب بعلامة `is_doctor`.

    عدد الزيارات من الزيارات غير الملغاة بتاريخ الزيارة، وإجمالي الكشف
    والإيراد من فواتير الزيارات **المرحّلة** بتاريخ الفاتورة (والمعكوسة
    مستبعدة، فلا إيراد ملغى). المبالغ بعملة الشركة الأساسية بسعر صرف كل
    فاتورة، كي تُجمع أرقامًا ذات معنى. الحصة = نسبة الطبيب × إجمالي كشفه،
    وتُعرض فقط لمن نسبته أكبر من صفر.
    """
    from hr.models import Employee
    from medical.models import Visit, VisitInvoice

    def _money(value):
        return Decimal(value or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    doctors = Employee.objects.filter(company=company, is_doctor=True)
    if branch is not None:
        doctors = doctors.filter(branch=branch)
    if doctor is not None:
        doctors = doctors.filter(pk=getattr(doctor, "pk", doctor))
    # عدد الزيارات يُحسب من الزيارات اللي لها فاتورة **مرحّلة** في الفترة:
    # زيارة ملغاة أو زيارة فاتورتها مسودة ما دخلتش إيراد، فما تتعدّش.
    invoices = VisitInvoice.objects.filter(
        company=company,
        status=VisitInvoice.Status.POSTED,
        invoice_date__gte=date_from,
        invoice_date__lte=date_to,
        visit__status__in=[Visit.Status.OPEN, Visit.Status.BILLED],
    ).exclude(visit__status=Visit.Status.CANCELLED)
    if branch is not None:
        invoices = invoices.filter(branch=branch)
    if doctor is not None:
        invoices = invoices.filter(visit__doctor_id=getattr(doctor, "pk", doctor))
    money_by_doctor = {}
    for invoice in invoices.select_related("visit").only(
        "id", "examination_fee", "total_amount", "exchange_rate", "visit__doctor_id"
    ):
        bucket = money_by_doctor.setdefault(
            invoice.visit.doctor_id,
            {"exam": Decimal("0"), "revenue": Decimal("0"), "invoices": 0, "visit_ids": set()},
        )
        bucket["exam"] += invoice.to_base(invoice.examination_fee)
        bucket["revenue"] += invoice.base_total_amount
        bucket["invoices"] += 1
        bucket["visit_ids"].add(invoice.visit_id)
    rows = []
    for employee in doctors.select_related("department").order_by("full_name_ar"):
        bucket = money_by_doctor.get(
            employee.pk, {"exam": Decimal("0"), "revenue": Decimal("0"), "invoices": 0, "visit_ids": set()}
        )
        examination = _money(bucket["exam"])
        revenue = _money(bucket["revenue"])
        share_pct = Decimal(str(employee.doctor_share_pct or 0))
        rows.append(
            {
                "doctor_id": employee.pk,
                "doctor_code": employee.code,
                "doctor_name": employee.full_name_ar,
                "specialty": employee.medical_specialty,
                "department_name": employee.department.name_ar if employee.department_id else "",
                "visits": len(bucket["visit_ids"]),
                "invoices": int(bucket["invoices"]),
                "examination_total": str(examination),
                "revenue": str(revenue),
                "share_pct": str(share_pct),
                "share_amount": str(_money(examination * share_pct / Decimal("100"))),
            }
        )
    rows.sort(key=lambda row: (-Decimal(row["revenue"]), row["doctor_name"]))
    totals = {
        "visits": sum(row["visits"] for row in rows),
        "invoices": sum(row["invoices"] for row in rows),
        "examination_total": str(_money(sum(Decimal(row["examination_total"]) for row in rows))),
        "revenue": str(_money(sum(Decimal(row["revenue"]) for row in rows))),
        "share_amount": str(_money(sum(Decimal(row["share_amount"]) for row in rows))),
        "doctor_count": len(rows),
    }
    return {
        "company": company.pk,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "branch_id": branch.pk if branch is not None else None,
        "branch_name": branch.name if branch is not None else "",
        "rows": rows,
        "totals": totals,
        "basis_ar": (
            "عدد الزيارات من الزيارات غير الملغاة بتاريخ الزيارة. إجمالي الكشف والإيراد من فواتير "
            "الزيارات المرحّلة بتاريخ الفاتورة، بالعملة الأساسية بسعر صرف كل فاتورة. الحصة = نسبة "
            "الطبيب × إجمالي كشفه، وتُعرض لمن نسبته أكبر من صفر. لا تُصرف من المرتبات تلقائيًا."
        ),
        "read_only": True,
        "generated_at": timezone.localtime().isoformat(),
    }


# ---------------------------------------------------------------------------


def separate_sheet_report(
    company,
    date_from,
    date_to,
    *,
    kind,
    component=None,
    branch=None,
    employee=None,
) -> dict:
    """كشف بند «كشف منفصل»: الإضافي (نسبة الإضافة) أو الجمع (عدد الأيام).

    المصدر لقطة صفوف مستند التطبيق (`ComponentApplication.rows`) — ما طُبِّق
    وقت التطبيق هو ما يُطبع، لا إعادة حساب بعد تغيّر الأساسي. العمود
    المتغيّر بين الكشفين هو مدخل البند: نسبة الإضافة أو عدد الأيام.

    لا يُحتسب الموظف مرتين: لو تكرر تطبيق لنفس البند في الشهر نفسه (أو
    تطبيقان متتاليان)، يُقرأ الأحدث لكل (موظف، بند، شهر) — فالصف يظهر مرة
    واحدة والإجمالي لا يتضاعف.
    """
    from hr.models import ComponentApplication, Employee

    method_by_kind = {"overtime": "percent_basic", "allowance": "days"}
    label_by_kind = {"overtime": "كشف الإضافي", "allowance": "كشف الجمع"}
    input_label = {"overtime": "نسبة الإضافة", "allowance": "عدد الأيام"}
    if kind not in method_by_kind:
        raise ValueError(f"كشف غير معروف: {kind}")

    applications = (
        ComponentApplication.objects.filter(company=company, payout_mode="separate")
        .select_related("component")
        .order_by("year", "month", "pk")
    )
    if component is not None:
        applications = applications.filter(component=component)
    else:
        applications = applications.filter(component__method=method_by_kind[kind])

    # الأحدث يفوز لكل (موظف، بند، سنة، شهر) — لقطة واحدة لا لقطتان.
    latest = {}
    for application in applications:
        period_start = datetime.date(application.year, application.month, 1)
        period_end = datetime.date(
            application.year,
            application.month,
            calendar.monthrange(application.year, application.month)[1],
        )
        if period_end < date_from or period_start > date_to:
            continue
        for row in application.rows or []:
            key = (row.get("employee"), application.component_id, application.year, application.month)
            latest[key] = {
                "row": row,
                "application": application,
                "period_label": f"{application.month:02d}/{application.year}",
            }

    employees = {
        item.pk: item
        for item in Employee.objects.filter(
            company=company, pk__in={key[0] for key in latest if key[0]}
        ).select_related("branch", "department")
    }
    rows = []
    total = Decimal("0")
    for (employee_id, _component_id, _year, _month), item in latest.items():
        employee_row = employees.get(employee_id)
        if employee_row is None:
            continue
        if branch is not None and employee_row.branch_id != branch.pk:
            continue
        if employee is not None and employee_row.pk != employee.pk:
            continue
        row = item["row"]
        amount = Decimal(str(row.get("amount") or "0"))
        total += amount
        rows.append(
            {
                "employee_id": employee_row.pk,
                "employee_code": employee_row.code,
                "employee_name": employee_row.full_name_ar,
                "hire_date": employee_row.hire_date,
                "department_name": employee_row.department.name if employee_row.department_id else "",
                "branch_name": employee_row.branch.name if employee_row.branch_id else "",
                "basic_salary": str(row.get("basic_salary") or employee_row.basic_salary),
                "input_value": str(row.get("input_value") or ""),
                "amount": str(amount),
                "component_name": item["application"].component.name_ar,
                "period_label": item["period_label"],
                "application_id": item["application"].pk,
            }
        )
    rows.sort(key=lambda row: (row["hire_date"] or datetime.date.max, row["employee_code"]))
    for index, row in enumerate(rows, start=1):
        row["serial"] = index
        row["hire_date"] = str(row["hire_date"]) if row["hire_date"] else ""
    return {
        "company": company.pk,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "kind": kind,
        "kind_label": label_by_kind[kind],
        "input_label": input_label[kind],
        "component": component.pk if component is not None else None,
        "component_name": component.name_ar if component is not None else "",
        "rows": rows,
        "totals": {"count": len(rows), "amount": str(money(total))},
    }


def bonus_report(
    company,
    date_from,
    date_to,
    branch=None,
    employee=None,
    department=None,
    calculation=None,
    status=None,
    run=None,
) -> dict:
    """تقرير المكافآت: سطر لكل مكافأة موظف داخل دورة مكافآت.

    الفترة تُقرأ على **فترة الصرف المستهدفة** للدورة (`target_period_*`)
    لأنها الشهر الذي تُصرف فيه المكافأة فعلًا؛ والدورة بلا فترة مستهدفة
    تُنسب إلى تاريخ إنشائها حتى لا تختفي مكافآتها من كل الفترات.

    الفرع والقسم على فرع الموظف وقسمه الحاليين (سطر المكافأة لا يحمل
    لقطة فرع). الأرقام كما هي مخزّنة في السطر — لا إعادة حساب.
    """
    from hr.models import BonusLine, BonusRun

    calculation_labels = dict(BonusRun.Calculation.choices)
    status_labels = dict(BonusRun.Status.choices)

    lines = (
        BonusLine.objects.filter(run__company=company)
        .select_related("run", "run__component", "employee", "employee__department", "employee__branch")
        .order_by("employee__code", "run__created_at", "pk")
    )
    in_target_period = Q(
        run__target_period_start__isnull=False,
        run__target_period_end__isnull=False,
        run__target_period_start__lte=date_to,
        run__target_period_end__gte=date_from,
    )
    without_target_period = Q(
        run__target_period_start__isnull=True,
        run__target_period_end__isnull=True,
        run__created_at__date__gte=date_from,
        run__created_at__date__lte=date_to,
    )
    lines = lines.filter(in_target_period | without_target_period)
    if employee is not None:
        lines = lines.filter(employee=employee)
    if department is not None:
        lines = lines.filter(employee__department=department)
    if branch is not None:
        lines = lines.filter(employee__branch=branch)
    if calculation:
        lines = lines.filter(run__calculation=calculation)
    if status:
        lines = lines.filter(run__status=status)
    if run is not None:
        # كشف التوقيعات لدورة واحدة: الفلتر يتخطى الفترة كلها.
        lines = (
            BonusLine.objects.filter(run__company=company, run=run)
            .select_related("run", "run__component", "employee", "employee__department", "employee__branch")
            .order_by("employee__code", "pk")
        )

    rows = []
    totals = {"amount": Decimal("0"), "lines": 0}
    employees_seen = set()
    runs_seen = set()
    for line in lines:
        run = line.run
        employee_obj = line.employee
        target_start = run.target_period_start
        target_end = run.target_period_end
        rows.append(
            {
                "employee_id": employee_obj.pk,
                "employee_code": employee_obj.code,
                "employee_name": employee_obj.full_name_ar,
                "department_name": getattr(employee_obj.department, "name_ar", "") or "",
                "branch_name": getattr(employee_obj.branch, "name", "") or "",
                "calculation": run.calculation,
                "calculation_label": calculation_labels.get(run.calculation, run.calculation),
                "component_name": getattr(run.component, "name_ar", "") or "",
                "basic": _money(line.basic_salary_snapshot) if line.basic_salary_snapshot is not None else "",
                # طريقة «عدد أيام»: الأيام وأجر اليوم اللي ضُربت فيهما.
                "days": line.days or "",
                "daily_rate": _money(line.daily_rate) if line.daily_rate is not None else "",
                "amount": _money(line.amount),
                "run_id": run.pk,
                "run_title": run.title,
                "run_status": run.status,
                "run_status_label": status_labels.get(run.status, run.status),
                "target_period_start": str(target_start) if target_start else "",
                "target_period_end": str(target_end) if target_end else "",
                "included_cycle_id": line.included_cycle_id,
                "included_cycle_name": (
                    f"{line.included_cycle.period_start} ← {line.included_cycle.period_end}"
                    if line.included_cycle_id
                    else ""
                ),
            }
        )
        totals["amount"] += line.amount or Decimal("0")
        totals["lines"] += 1
        employees_seen.add(line.employee_id)
        runs_seen.add(run.pk)

    return {
        "company": company.pk,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "branch_id": branch.pk if branch is not None else None,
        "branch_name": branch.name if branch is not None else "",
        "filters": {
            "employee": str(employee) if employee is not None else "",
            "department": str(department) if department is not None else "",
            "calculation": calculation or "",
            "status": status or "",
        },
        "rows": rows,
        "totals": {
            "amount": _money(totals["amount"]),
            "lines": totals["lines"],
            "employee_count": len(employees_seen),
            "run_count": len(runs_seen),
        },
        "basis_note": ("الفترة على فترة الصرف المستهدفة للدورة، والدورة بلا فترة مستهدفة تُنسب إلى تاريخ إنشائها."),
    }


def salary_increase_report(
    company,
    date_from,
    date_to,
    branch=None,
    employee=None,
    department=None,
    contract_type=None,
) -> dict:
    """تقرير العلاوات: سطر لكل موظف شمله قرار زيادة مُطبَّق.

    «تاريخ السريان» أول يوم من شهر سريان القرار (`effective_year`/
    `effective_month`) — نفس الشهر الذي كُتب به سجل الراتب المؤرخ، فما
    يظهرش في مرتبات الشهور السابقة.

    نوع العقد يُقرأ من لقطة السطر (وقت التطبيق) لأن قرارًا قديمًا يبقى
    موثقًا بالنوع الذي حُسب عليه؛ السطر بلا لقطة (بيانات قديمة) يُقرأ
    بنوع عقد الموظف الحالي.
    """
    from hr.models import Employee, SalaryIncreaseDecision, SalaryIncreaseLine

    status_applied = SalaryIncreaseDecision.Status.APPLIED
    increase_labels = dict(SalaryIncreaseDecision.IncreaseType.choices)
    contract_labels = dict(Employee._meta.get_field("contract_type").choices or [])
    lines = (
        SalaryIncreaseLine.objects.filter(decision__company=company, decision__status=status_applied)
        .select_related("decision", "employee", "employee__department", "employee__branch")
        .order_by("decision__effective_year", "decision__effective_month", "employee__code", "pk")
    )
    lines = lines.filter(
        decision__effective_year__gte=date_from.year,
        decision__effective_year__lte=date_to.year,
    )
    if employee is not None:
        lines = lines.filter(employee=employee)
    if department is not None:
        lines = lines.filter(employee__department=department)
    if branch is not None:
        lines = lines.filter(employee__branch=branch)
    if contract_type:
        lines = lines.filter(
            Q(contract_type=contract_type) | Q(contract_type="", employee__contract_type=contract_type)
        )

    rows = []
    totals = {"previous": Decimal("0"), "increase": Decimal("0"), "new": Decimal("0"), "lines": 0}
    employees_seen = set()
    decisions_seen = set()
    for line in lines:
        decision = line.decision
        effective_date = datetime.date(decision.effective_year, decision.effective_month, 1)
        if effective_date < date_from or effective_date > date_to:
            continue
        increase = (line.new_salary or Decimal("0")) - (line.previous_salary or Decimal("0"))
        contract_code = line.contract_type or getattr(line.employee, "contract_type", "") or ""
        rows.append(
            {
                "employee_id": line.employee_id,
                "employee_code": line.employee.code,
                "employee_name": line.employee.full_name_ar,
                "department_name": getattr(line.employee.department, "name_ar", "") or "",
                "branch_name": getattr(line.employee.branch, "name", "") or "",
                "contract_type": contract_code,
                "contract_type_label": contract_labels.get(contract_code, contract_code),
                "previous_salary": _money(line.previous_salary),
                "increase": _money(increase),
                "new_salary": _money(line.new_salary),
                "effective_date": str(effective_date),
                "decision_id": decision.pk,
                "decision_title": decision.title,
                "increase_type": decision.increase_type,
                "increase_type_label": increase_labels.get(decision.increase_type, decision.increase_type),
                "decision_value": _money(decision.value),
            }
        )
        totals["previous"] += line.previous_salary or Decimal("0")
        totals["increase"] += increase
        totals["new"] += line.new_salary or Decimal("0")
        totals["lines"] += 1
        employees_seen.add(line.employee_id)
        decisions_seen.add(decision.pk)

    return {
        "company": company.pk,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "branch_id": branch.pk if branch is not None else None,
        "branch_name": branch.name if branch is not None else "",
        "filters": {
            "employee": str(employee) if employee is not None else "",
            "department": str(department) if department is not None else "",
            "contract_type": contract_type or "",
        },
        "rows": rows,
        "totals": {
            "previous": _money(totals["previous"]),
            "increase": _money(totals["increase"]),
            "new": _money(totals["new"]),
            "lines": totals["lines"],
            "employee_count": len(employees_seen),
            "decision_count": len(decisions_seen),
        },
        "basis_note": ("تاريخ السريان أول يوم من شهر سريان القرار — لا يظهر أثر الزيادة في مرتبات الشهور السابقة."),
    }


def insurance_wage_report(company, date_from, date_to, branch=None, overrides=None) -> dict:
    """تقرير الأجر التأميني الجديد (قرار أحمد ٢٨/١٢/٢٠٢٦).

    لكل موظف **خاضع للتأمينات** (`is_insured`): الأساسي + كل بنود الأجر
    المتغير التي دخلت **دورات مرتبات مرحّلة** داخل الفترة (مكافآت · بدل
    عطلات · علاوات غير مضمومة · بنود متغيرة أخرى)، ثم الإجمالي ÷ **١٢ دايمًا**
    (قرار أحمد: ثابت، مش الشهور الفعلية).

    غير الخاضع للتأمينات لا يظهر إطلاقًا — الفلتر على علم الموظف لا على
    وجود سطور تأمين.

    الأعمدة (قرار أحمد ٢٨/١٢): الأساسي · **بدلات ثابتة** · المكافآت · بدل
    العطلات · بنود متغيرة أخرى · الإجمالي · ÷ ١٢. الثابت/المتغيّر من علم
    `PayrollComponent.is_variable`، وبند قديم بلا علم يُصنَّف بالتصنيف وطريقة
    الحساب كبديل.

    `overrides`: {employee_id: wage} لتعديل اليد — التصدير والطباعة والشاشة
    تقرأ نفس القيم المعدّلة، فلا رقمان لنفس الحاجة.
    """
    from hr.models import PayrollCycle, PayrollResult, PayrollResultLine

    cycles = PayrollCycle.objects.filter(
        company=company,
        status__in=(PayrollCycle.Status.POSTED, PayrollCycle.Status.PAID),
        period_start__lte=date_to,
        period_end__gte=date_from,
    )
    cycle_ids = list(cycles.values_list("pk", flat=True))

    results = (
        PayrollResult.objects.filter(cycle_id__in=cycle_ids, employee__is_insured=True)
        .select_related("employee", "employee__branch")
        .order_by("employee__code")
    )
    if branch is not None:
        results = results.filter(employee__branch=branch)

    # تجميع لكل موظف على حدة: الأساسي والبنود المتغيرة.
    buckets: dict[int, dict] = {}
    result_ids = []
    for result in results:
        result_ids.append(result.pk)
        row = buckets.setdefault(
            result.employee_id,
            {
                "employee": result.employee,
                "basic": Decimal("0"),
                "fixed": Decimal("0"),
                "bonus": Decimal("0"),
                "holiday": Decimal("0"),
                "other": Decimal("0"),
                "months": set(),
            },
        )
        row["months"].add(result.cycle_id)

    lines = (
        PayrollResultLine.objects.filter(result_id__in=result_ids, display_only=False)
        .select_related("component")
        .only(
            "result_id",
            "component__account_type",
            "component__method",
            "component__is_variable",
            "code_snapshot",
            "kind_snapshot",
            "amount",
            "display_only",
            "result__employee_id",
        )
    )
    result_employee = dict(PayrollResult.objects.filter(pk__in=result_ids).values_list("pk", "employee_id"))
    for line in lines:
        if line.kind_snapshot != "earning":
            continue
        employee_id = result_employee.get(line.result_id)
        if employee_id is None:
            continue
        row = buckets.get(employee_id)
        if row is None:
            continue
        code = (line.code_snapshot or "").upper()
        # الأساسي يُقرأ من سطره لا يُجمع مرتين، والسطور النظامية ليست أجرًا متغيرًا.
        if code == "BASIC":
            row["basic"] += line.amount or Decimal("0")
            continue
        if code.startswith(("INS-", "TAX", "EMPLOYER_", "LOAN-")):
            continue
        account_type = getattr(line.component, "account_type", "") if line.component_id else ""
        method = getattr(line.component, "method", "") if line.component_id else ""
        is_variable = bool(getattr(line.component, "is_variable", False)) if line.component_id else False
        variable_by_fallback = account_type in ("bonus", "holiday_allowance", "salary_increase") or method in (
            "manual",
            "formula",
            "per_day",
            "per_hour",
        )
        if account_type == "bonus":
            row["bonus"] += line.amount or Decimal("0")
        elif account_type == "holiday_allowance":
            row["holiday"] += line.amount or Decimal("0")
        elif is_variable or variable_by_fallback:
            row["other"] += line.amount or Decimal("0")
        else:
            # ثابت: بدل سكن/مواصلات ثابت… يدخل الأجر التأميني (قرار أحمد ٢٨/١٢).
            row["fixed"] += line.amount or Decimal("0")

    rows = []
    totals = {
        "basic": Decimal("0"),
        "fixed": Decimal("0"),
        "bonus": Decimal("0"),
        "holiday": Decimal("0"),
        "other": Decimal("0"),
        "total": Decimal("0"),
        "insurance_wage": Decimal("0"),
    }
    wage_overrides = {int(k): v for k, v in (overrides or {}).items()}
    for employee_id, row in sorted(buckets.items(), key=lambda item: item[1]["employee"].code):
        basic = row["basic"] or (row["employee"].basic_salary or Decimal("0"))
        total = basic + row["fixed"] + row["bonus"] + row["holiday"] + row["other"]
        # ÷ ١٢ دايمًا — قرار أحمد، ثابت لا إعداد.
        computed = money(total / Decimal("12"))
        # تعديل اليد يتقدّم على المحسوب (وقيمة سالبة مرفوضة).
        wage = computed
        if employee_id in wage_overrides:
            wage = money(Decimal(str(wage_overrides[employee_id])))
        rows.append(
            {
                "employee": row["employee"].pk,
                "employee_code": row["employee"].code,
                "employee_name": row["employee"].full_name_ar,
                "basic": _money(basic),
                "fixed": _money(row["fixed"]),
                "bonus": _money(row["bonus"]),
                "holiday": _money(row["holiday"]),
                "other": _money(row["other"]),
                "total": _money(total),
                "months": len(row["months"]),
                "divisor": 12,
                "computed_insurance_wage": _money(computed),
                "insurance_wage": _money(wage),
                "edited": employee_id in wage_overrides,
            }
        )
        totals["basic"] += basic
        totals["fixed"] += row["fixed"]
        totals["bonus"] += row["bonus"]
        totals["holiday"] += row["holiday"]
        totals["other"] += row["other"]
        totals["total"] += total
        totals["insurance_wage"] += wage

    return {
        "company": company.pk,
        "date_from": str(date_from),
        "date_to": str(date_to),
        "branch_id": branch.pk if branch is not None else None,
        "branch_name": branch.name if branch is not None else "",
        "cycles": list(cycles.order_by("period_start").values("id", "period_start", "period_end", "status")),
        "divisor": 12,
        "rows": rows,
        "totals": {
            "basic": _money(totals["basic"]),
            "fixed": _money(totals["fixed"]),
            "bonus": _money(totals["bonus"]),
            "holiday": _money(totals["holiday"]),
            "other": _money(totals["other"]),
            "total": _money(totals["total"]),
            "insurance_wage": _money(totals["insurance_wage"]),
            "employee_count": len(rows),
        },
        "notes": [
            "يشمل الموظفين الخاضعين للتأمينات فقط.",
            "الدورات المرحّلة/المصروفة داخل الفترة فقط.",
            "الإجمالي = الأساسي + البدلات الثابتة + المكافآت + بدل العطلات + البنود المتغيرة، ÷ ١٢ دائمًا.",
        ],
    }


def payroll_cycle_report(company, cycle_id=None, date_from=None, date_to=None, branch=None) -> dict:
    """تقرير دورة مرتبات مجمّع: رأس بالدورة وإجمالياتها وتفصيل بالبنود.

    الإجماليات من الحقول المخزّنة في `PayrollResult` نفسها التي تُرحَّل
    بها الدورة (استحقاقات/استقطاعات/صافي)، والتأمينات والضريبة من سطور
    النتيجة المصنَّفة بنفس دالة تقرير الضريبة (`_statutory_lines`) — فلا
    يخرج رقم في التقرير لا يطابق الدورة.

    بلا `cycle_id` تُقرأ أحدث دورة تتقاطع مع الفترة.
    """
    from hr.models import PayrollCycle

    cycles = PayrollCycle.objects.filter(company=company).select_related("rule_set")
    cycle = None
    if cycle_id:
        cycle = cycles.filter(pk=cycle_id).first()
    elif date_from is not None and date_to is not None:
        cycle = (
            cycles.filter(period_start__lte=date_to, period_end__gte=date_from).order_by("-period_start", "-pk").first()
        )
    else:
        cycle = cycles.order_by("-period_start", "-pk").first()

    empty_totals = {
        "earnings": _money(Decimal("0")),
        "deductions": _money(Decimal("0")),
        "insurance_employee": _money(Decimal("0")),
        "tax": _money(Decimal("0")),
        "employer_share": _money(Decimal("0")),
        "net_pay": _money(Decimal("0")),
        "employee_count": 0,
    }
    if cycle is None:
        return {
            "company": company.pk,
            "cycle": None,
            "rows": [],
            "items": [],
            "totals": empty_totals,
            "basis": "no_cycle",
            "notes": ["لا توجد دورة مرتبات مطابقة — اختر دورة أو وسّع الفترة."],
        }

    results = cycle.results.select_related("employee", "employee__department", "branch").prefetch_related("lines")
    results = _payroll_results_in_branch(results, branch)

    kind_labels = {"earning": "استحقاق", "deduction": "استقطاع موظف", "employer_share": "حصة صاحب العمل"}
    totals = {
        "earnings": Decimal("0"),
        "deductions": Decimal("0"),
        "insurance_employee": Decimal("0"),
        "tax": Decimal("0"),
        "employer_share": Decimal("0"),
        "net_pay": Decimal("0"),
    }
    rows = []
    items = {}
    for result in results:
        statutory = _statutory_lines(result)
        insurance = sum((line.amount for line in statutory["employee_insurance"]), Decimal("0")) + sum(
            (line.amount for line in statutory["insurance_receivable"]), Decimal("0")
        )
        tax = sum((line.amount for line in statutory["tax"]), Decimal("0")) + sum(
            (line.amount for line in statutory["bonus_tax"]), Decimal("0")
        )
        rows.append(
            {
                "employee_id": result.employee_id,
                "employee_code": result.employee.code,
                "employee_name": result.employee.full_name_ar,
                "department_name": getattr(result.employee.department, "name_ar", "") or "",
                "branch_name": getattr(result.branch, "name", "") or getattr(result.employee.branch, "name", "") or "",
                "earnings": _money(result.earnings_total),
                "deductions": _money(result.employee_deductions_total),
                "insurance_employee": _money(insurance),
                "tax": _money(tax),
                "employer_share": _money(result.employer_share_total),
                "net_pay": _money(result.net_pay),
            }
        )
        totals["earnings"] += result.earnings_total or Decimal("0")
        totals["deductions"] += result.employee_deductions_total or Decimal("0")
        totals["insurance_employee"] += insurance
        totals["tax"] += tax
        totals["employer_share"] += result.employer_share_total or Decimal("0")
        totals["net_pay"] += result.net_pay or Decimal("0")
        for line in result.lines.all():
            if line.display_only:
                continue
            key = (line.kind_snapshot, line.name_snapshot)
            bucket = items.setdefault(
                key, {"kind": line.kind_snapshot, "name": line.name_snapshot, "amount": Decimal("0")}
            )
            bucket["amount"] += line.amount or Decimal("0")

    item_rows = [
        {
            "kind": bucket["kind"],
            "kind_label": kind_labels.get(bucket["kind"], bucket["kind"]),
            "name": bucket["name"],
            "amount": _money(bucket["amount"]),
        }
        for _key, bucket in sorted(items.items(), key=lambda pair: (pair[0][0], pair[0][1]))
    ]

    return {
        "company": company.pk,
        "cycle": {
            "id": cycle.pk,
            "period_start": str(cycle.period_start),
            "period_end": str(cycle.period_end),
            "payment_date": str(cycle.payment_date) if cycle.payment_date else "",
            "status": cycle.status,
            "status_label": cycle.get_status_display(),
            "rule_set_name": getattr(cycle.rule_set, "name", "") or "",
        },
        "branch_id": branch.pk if branch is not None else None,
        "branch_name": branch.name if branch is not None else "",
        "rows": rows,
        "items": item_rows,
        "totals": {
            "earnings": _money(totals["earnings"]),
            "deductions": _money(totals["deductions"]),
            "insurance_employee": _money(totals["insurance_employee"]),
            "tax": _money(totals["tax"]),
            "employer_share": _money(totals["employer_share"]),
            "net_pay": _money(totals["net_pay"]),
            "employee_count": len(rows),
        },
        "basis": "cycle",
        "notes": [
            "التأمينات والضريبة داخل «الاستقطاعات» (منها)، وحصة صاحب العمل خارجها: تُحمَّل على الشركة ولا تُخصم من الموظف.",
            "الصافي = إجمالي الاستحقاقات − استقطاعات الموظف.",
        ],
    }


def holiday_allowance_signature_sheet(company, run_id, branch=None) -> dict:
    """كشف توقيعات دورة بدل عطلات: اسم الموظف · أيام العطلات · أجر اليوم · المستحق.

    الشاشة (`/reports/signature-sheets`، تاب «بدل العطلات») كانت بتنادي المسار
    ده من غير view في الباك إند، فطلعت للمستخدم ببانر 404 وجدول فاضي. الأعمدة
    زي كشف المكافآت: بلا كود ولا قسم ولا مسمى وظيفي (أعمدة أحمد).
    """
    from hr.models import HolidayAllowanceLine, HolidayAllowanceRun

    empty = {
        "company": company.pk,
        "run": None,
        "rows": [],
        "totals": {"amount": _money(Decimal("0")), "holiday_days": 0, "employee_count": 0},
        "notes": ["اختر دورة بدل عطلات لعرض كشف التوقيعات."],
    }
    run = (
        HolidayAllowanceRun.objects.filter(company=company, pk=run_id).select_related("component").first()
        if run_id
        else None
    )
    if run is None:
        return empty

    lines = (
        HolidayAllowanceLine.objects.filter(run=run)
        .select_related("employee", "employee__branch")
        .order_by("employee__code", "pk")
    )
    if branch is not None:
        lines = lines.filter(employee__branch=branch)

    rows = []
    total = Decimal("0")
    total_days = 0
    for line in lines:
        rows.append(
            {
                "employee_name": line.employee.full_name_ar,
                "holiday_days": str(line.holiday_days or 0),
                "daily_rate": _money(line.daily_rate) if line.daily_rate is not None else "",
                "amount": _money(line.amount),
            }
        )
        total += line.amount or Decimal("0")
        total_days += line.holiday_days or 0

    return {
        "company": company.pk,
        "run": {
            "id": run.pk,
            "title": run.title,
            "period_start": run.period_start.isoformat() if run.period_start else "",
            "period_end": run.period_end.isoformat() if run.period_end else "",
            "component_name": getattr(run.component, "name_ar", "") or "",
            "status": run.status,
        },
        "branch_id": branch.pk if branch is not None else None,
        "branch_name": branch.name if branch is not None else "",
        "rows": rows,
        "totals": {"amount": _money(total), "holiday_days": total_days, "employee_count": len(rows)},
        "notes": ["يُوقّع الموظف على استلامه لمبلغ بدل العطلات المذكور أمام اسمه."],
    }


def bonus_signature_sheet(company, run_id, branch=None) -> dict:
    """كشف توقيعات المكافآت — أعمدة أحمد (قرار ٢٩/١٢/٢٠٢٦).

    أربعة أعمدة ثابتة: **اسم الموظف · الدورة · المبلغ · التوقيع**.
    صف واحد لكل موظف (سطور الموظف في نفس الدورة تُجمع في صف واحد)،
    والإجمالي تحت. لا كود ولا قسم ولا مسمى وظيفي.
    الشكل التاني (التقرير التفصيلي) في `bonus_report` كما هو.
    """
    from hr.models import BonusLine, BonusRun

    empty = {
        "company": company.pk,
        "run": None,
        "mode": "fixed",
        "rows": [],
        "totals": {"amount": _money(Decimal("0")), "employee_count": 0},
        "notes": ["اختر دورة مكافآت لعرض كشف التوقيعات."],
    }
    run = BonusRun.objects.filter(company=company, pk=run_id).select_related("component").first()
    if run is None:
        return empty

    mode = {
        BonusRun.Calculation.FIXED: "fixed",
        BonusRun.Calculation.PERCENT_BASIC: "percent",
        BonusRun.Calculation.DAYS: "days",
    }.get(run.calculation, "fixed")

    lines = (
        BonusLine.objects.filter(run=run)
        .select_related("employee", "employee__branch")
        .order_by("employee__code", "pk")
    )
    if branch is not None:
        lines = lines.filter(employee__branch=branch)

    rows = []
    total = Decimal("0")
    # صف واحد لكل موظف: سطور متعددة لنفس الموظف في نفس الدورة تُجمع،
    # فالكشف ورقة توقيع واحدة لكل موظف لا صفوف مكرّرة.
    merged: dict[int, dict] = {}
    for line in lines:
        entry = merged.setdefault(
            line.employee_id,
            {
                "employee_name": line.employee.full_name_ar,
                "run_title": run.title,
                "amount": Decimal("0"),
                "days": 0,
                "basic": line.basic_salary_snapshot,
                "daily_rate": line.daily_rate,
            },
        )
        entry["amount"] += line.amount or Decimal("0")
        entry["days"] += line.days or 0
    for entry in merged.values():
        rows.append(
            {
                "employee_name": entry["employee_name"],
                # عمود «الدورة»: عنوان دورة المكافآت التي صُرف عنها المبلغ.
                "run_title": entry["run_title"],
                "amount": _money(entry["amount"]),
                "basic": _money(entry["basic"]) if entry["basic"] is not None else "",
                "days": str(entry["days"]) if entry["days"] else "",
                "daily_rate": _money(entry["daily_rate"]) if entry["daily_rate"] is not None else "",
            }
        )
        total += entry["amount"]

    return {
        "company": company.pk,
        "run": {
            "id": run.pk,
            "title": run.title,
            "calculation": run.calculation,
            "component_name": getattr(run.component, "name_ar", "") or "",
        },
        "mode": mode,
        "branch_id": branch.pk if branch is not None else None,
        "branch_name": branch.name if branch is not None else "",
        "rows": rows,
        "totals": {"amount": _money(total), "employee_count": len(rows)},
        "notes": ["يُوقّع الموظف على استلامه للمبلغ المذكور أمام اسمه."],
    }


def salary_increase_signature_sheet(company, decision_id, branch=None) -> dict:
    """كشف توقيعات قرار زيادة: الأساس قبل · الزيادة · الأساس بعد · تاريخ السريان.

    الأعمدة بقرار أحمد ٢٨/١٢: اسم الموظف · الأساس قبل · الزيادة · الأساس بعد ·
    تاريخ السريان · توقيع — بلا كود ولا قسم ولا مسمى وظيفي.
    """
    from hr.models import SalaryIncreaseDecision, SalaryIncreaseLine

    empty = {
        "company": company.pk,
        "decision": None,
        "rows": [],
        "totals": {
            "previous": _money(Decimal("0")),
            "increase": _money(Decimal("0")),
            "new": _money(Decimal("0")),
            "employee_count": 0,
        },
        "notes": ["اختر قرار زيادة لعرض كشف التوقيعات."],
    }
    decision = SalaryIncreaseDecision.objects.filter(company=company, pk=decision_id).first()
    if decision is None:
        return empty

    lines = (
        SalaryIncreaseLine.objects.filter(decision=decision)
        .select_related("employee", "employee__branch")
        .order_by("employee__code", "pk")
    )
    if branch is not None:
        lines = lines.filter(employee__branch=branch)

    effective_date = str(datetime.date(decision.effective_year, decision.effective_month, 1))
    rows = []
    totals = {"previous": Decimal("0"), "increase": Decimal("0"), "new": Decimal("0")}
    for line in lines:
        increase = (line.new_salary or Decimal("0")) - (line.previous_salary or Decimal("0"))
        rows.append(
            {
                "employee_name": line.employee.full_name_ar,
                "previous_salary": _money(line.previous_salary),
                "increase": _money(increase),
                "new_salary": _money(line.new_salary),
                "effective_date": effective_date,
            }
        )
        totals["previous"] += line.previous_salary or Decimal("0")
        totals["increase"] += increase
        totals["new"] += line.new_salary or Decimal("0")

    return {
        "company": company.pk,
        "decision": {
            "id": decision.pk,
            "title": decision.title,
            "apply_mode": decision.apply_mode,
            "increase_type": decision.increase_type,
            "value": _money(decision.value),
            "effective_date": effective_date,
            "status": decision.status,
        },
        "branch_id": branch.pk if branch is not None else None,
        "branch_name": branch.name if branch is not None else "",
        "rows": rows,
        "totals": {
            "previous": _money(totals["previous"]),
            "increase": _money(totals["increase"]),
            "new": _money(totals["new"]),
            "employee_count": len(rows),
        },
        "notes": ["يُوقّع الموظف على استلامه للزيادة المذكورة أمام اسمه."],
    }
