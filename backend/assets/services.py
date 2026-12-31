"""خدمات الأصول الثابتة — اقتناء، إهلاك شهري، استبعاد، استبدال مكونات.

كل قيد يمر عبر `accounting.services.post_journal`، ولا إنشاء مباشر لقيود
مرحّلة خارجها. القسط الثابت شهري فقط في هذه المرحلة:
قيمة الشهر الكامل = (التكلفة − التخريدية) / العمر بالشهور، والشهر الجزئي
تناسبًا مع أيام الشهر الفعلية، مع سقف بالقيمة القابلة للإهلاك المتبقية
(فالشهر الأخير يأخذ الباقي فقط فلا يتجاوز الإهلاك التكلفة أبدًا).

تصحيحات عن التطبيق القديم (erpsystem/assets):
1. الاستبعاد الثاني في الشهر نفسه (أو استبدال ثانٍ) يرحّل قسطه الجزئي:
   الجزئي يُحسب دائمًا من تاريخ آخر قسط مرحّل (بما فيه الجزئي السابق)،
   لا من بداية الشهر — فلا يُتخطّى أبدًا.
2. استبدال المكوّن يرحّل رجل الشراء (نقدي أو فاتورة مورّد أو ضمان
   بتقييم صريح) قبل تقاعد القديم — لا تكلفة مسجلة بلا قيد.
3. تكلفة الأصل الإجمالية تُصان عند كل تغيير للمكونات
   (`sync_asset_cost`)، لا بفحص لحظة الإنشاء فقط.
4. اقتناء الأصل النقدي يقبل أي حساب خزينة نشط (صندوق أو بنك)، لا بنكًا فقط.
5. فاتورة المورّد للأصل FK عادية (عدة فواتير لأصل واحد) — انظر
   `purchasing.services.post_purchase_invoice`.
"""

import calendar
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import dateparse, timezone

from core.clock import today as clock_today
from core.models import Period
from core.posting_dates import assert_not_future

from accounting.services import (
    effective_linked_journal_q,
    first_open_entry_date,
    get_account,
    get_or_create_account,
    inter_branch_clearing_account,
    post_journal,
    retained_earnings_account,
    reverse_journal,
)
from audit.services import log_action
from core.services import assert_not_self_approval, next_number
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import (
    Asset,
    AssetAdjustment,
    AssetAdjustmentReversal,
    AssetCategory,
    AssetComponent,
    AssetCount,
    AssetCountLine,
    AssetDepreciation,
    AssetDepreciationRun,
    AssetEstimateChange,
    AssetDisposal,
    AssetImpairmentReversal,
    AssetInsuranceClaim,
    AssetInsuranceCollection,
    AssetMovement,
    AssetPhysicalInventory,
    AssetPhysicalInventoryLine,
    AssetProduction,
    AssetReplacement,
)

CENT = Decimal("0.01")
ZERO = Decimal("0")

# حسابات الأصول الافتراضية في دليل الحسابات.
ACCT_ASSET = "1400"
ACCT_ACCUMULATED = "1410"
ACCT_EXPENSE = "6400"
ACCT_GAIN = "4210"
ACCT_LOSS = "6401"
ACCT_OTHER_REVENUE = "4200"
ACCT_SUPPLIERS = "2000"

DEFAULT_CATEGORIES = [
    ("land", "أراضٍ"),
    ("building", "مبانٍ"),
    ("vehicle", "سيارات ووسائل نقل"),
    ("furniture", "أثاث وتجهيزات"),
    ("equipment", "معدات وآلات"),
    ("computers", "أجهزة حاسب وتقنية"),
    ("other", "أخرى"),
]


def _q(value) -> Decimal:
    """تقريب مبلغ إلى قرشين (نصف لأعلى).

    غير الرقمي وNaN/Infinity يُرفضان برسالة عربية: `Decimal(str(...))`
    على نص غير رقمي يرفع InvalidOperation (500)، وNaN/Infinity يفسدان
    الحساب أو القيد.
    """
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("قيمة رقمية غير صحيحة.") from None
    if not amount.is_finite():
        raise ValueError("قيمة رقمية غير صحيحة.")
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def _as_date(value, field_name="التاريخ"):
    """تاريخ من كائن date أو نص YYYY-MM-DD (ما يصل من API نص)."""
    if value is None:
        raise ValueError(f"أدخل {field_name} صحيحًا.")
    if isinstance(value, date):
        return value
    parsed = dateparse.parse_date(str(value))
    if parsed is None:
        raise ValueError(f"أدخل {field_name} صحيحًا.")
    return parsed


def _assert_branch_scope(record_branch, branch, label="المستند"):
    """سجل فرع آخر خارج نطاق مستخدم محدود بفرع — يُرفض قبل أي كتابة.

    branch=None تعني كل الفروع (مدير الشركة/صلاحية branch:all) فيمر
    الفحص كما كان؛ والسجل بلا فرع (قديم) يبقى متاحًا كبقية المسارات.
    الفحص هنا في الخدمة لا في الواجهة وحدها: معرفة رقم السجل تكفي
    لتجاوز قائمة مصفّاة بالفرع.
    """
    if branch is None or record_branch is None:
        return
    if getattr(record_branch, "pk", record_branch) != getattr(branch, "pk", branch):
        raise ValueError(f"{label} تابع لفرع آخر خارج نطاقك.")


def monthly_amount(cost, salvage_value, useful_life_months) -> Decimal:
    """قسط الشهر الكامل لمكوّن/أصل (قسط ثابت)."""
    cost, salvage_value = Decimal(str(cost)), Decimal(str(salvage_value))
    if useful_life_months <= 0:
        raise ValueError("العمر الإنتاجي يجب أن يكون أكبر من صفر.")
    return _q((cost - salvage_value) / Decimal(useful_life_months))


def _unit_total_units(asset: Asset, component) -> Decimal:
    """إجمالي الوحدات المتوقعة لوحدة (مكوّن أو الجزء الأساسي)."""
    if component is not None and component.total_units > 0:
        return Decimal(str(component.total_units))
    return Decimal(str(asset.total_units or "0"))


def _per_unit_rate(cost, salvage, total_units) -> Decimal:
    """قسط وحدة الإنتاج الواحدة = (التكلفة − التخريدية) / إجمالي الوحدات."""
    total_units = Decimal(str(total_units))
    if total_units <= 0:
        raise ValueError("طريقة الإهلاك «وحدات الإنتاج» تحتاج إجمالي وحدات متوقعة أكبر من صفر.")
    return (Decimal(str(cost)) - Decimal(str(salvage))) / total_units


# الحساب القياسي لكل حقل من حسابات فئة الأصل — مرجع واحد يقرأه البذر
# (``standard_asset_accounts``) وأمر تحديث الدليل الافتراضي، فلا يختلف
# تعريف «الحساب القياسي» بين مكانين.
ASSET_STANDARD_ACCOUNT_CODES = {
    "asset_account": ACCT_ASSET,
    "accumulated_depreciation_account": ACCT_ACCUMULATED,
    "depreciation_expense_account": ACCT_EXPENSE,
    "disposal_gain_account": ACCT_GAIN,
    "disposal_loss_account": ACCT_LOSS,
}


def standard_asset_accounts(company):
    """حسابات الأصول القياسية الموجودة فعلًا في دليل الشركة — بالكود.

    تُستخدم عند بذر الفئات: الفئة تُربط بالحساب القياسي لو موجود، وتُترك
    فاضي لو مش موجود (ولا يُنشأ حساب في شجرة العميل). الفاضي يظهر بعدها
    في ``missing_asset_category_accounts`` ورسالة واضحة وقت الإهلاك.
    """
    from accounting.models import ChartOfAccount

    wanted = ASSET_STANDARD_ACCOUNT_CODES
    by_code = {
        account.code: account
        for account in ChartOfAccount.objects.filter(company=company, code__in=set(wanted.values()))
    }
    return {field: by_code.get(code) for field, code in wanted.items()}


def seed_asset_categories(company):
    """إنشاء فئات الأصول السبع الافتراضية للشركة (آمن عند التكرار).

    القفل على صف الشركة داخل معاملة: البذر يُنادى من داخل GET (قائمة
    الفئات)، وطلبان متزامنان أول مرة كانا يصطدمان بقيد
    unique_together (company, code) فيرد أحدهما 500.
    """
    from core.models import Company

    # قراءة القائمة تُنادى في كل طلب: لا نكتب شيئًا إن كانت الفئات موجودة،
    # فيبقى مسار القراءة قراءةً (استعلام واحد) لا سبعة get_or_create.
    codes = [code for code, _name in DEFAULT_CATEGORIES]
    existing = set(AssetCategory.objects.filter(company=company, code__in=codes).values_list("code", flat=True))
    if existing.issuperset(codes):
        return []

    with transaction.atomic():
        Company.objects.select_for_update().filter(pk=company.pk).first()
        # الفئة الجديدة تُربط بالحسابات القياسية الموجودة في الدليل، فلا يبدأ
        # العميل بفئات بلا حسابات وأول إهلاك يفشل لحد ما يربطها بيده.
        standard = standard_asset_accounts(company)
        linked = {field: account for field, account in standard.items() if account is not None}
        created = []
        for code, name_ar in DEFAULT_CATEGORIES:
            category, was_created = AssetCategory.objects.get_or_create(
                company=company, code=code, defaults={"name_ar": name_ar, **linked}
            )
            if was_created:
                created.append(category)
        return created


ASSET_ACCOUNT_FIELDS = (
    "asset_account",
    "accumulated_depreciation_account",
    "depreciation_expense_account",
    "disposal_gain_account",
    "disposal_loss_account",
)

ASSET_ACCOUNT_LABELS = {
    "asset_account": "حساب الأصل",
    "accumulated_depreciation_account": "حساب مجمع الإهلاك",
    "depreciation_expense_account": "حساب مصروف الإهلاك",
    "disposal_gain_account": "حساب أرباح الاستبعاد",
    "disposal_loss_account": "حساب خسائر الاستبعاد",
}


# جذر شجرة كل دور من حسابات فئة الأصل: الانتماء بالأب لا ببادئة الكود.
ASSET_ACCOUNT_ROOTS = {
    "asset_account": ("1400",),
    "accumulated_depreciation_account": ("1410",),
    "depreciation_expense_account": ("6400",),
    "disposal_gain_account": ("4210",),
    "disposal_loss_account": ("6401",),
}


def unlinked_asset_accounts(company):
    """حسابات دليل داخلة شجرة حسابات الأصول وما ربطتها أي فئة أصول.

    الجذر نفسه مستثنى (هو الافتراضي الذي تعمل عليه الفئات غير المربوطة)،
    والحساب المعطّل لا يُعرض. تُستهلك في بانر «أضِفه كفئة» بالشاشة.
    """
    from accounting.models import ChartOfAccount
    from retail.accounts import account_tree_ids

    rows = []
    linked_by_field = {
        field: set(
            AssetCategory.objects.filter(company=company)
            .exclude(**{f"{field}__isnull": True})
            .values_list(f"{field}_id", flat=True)
        )
        for field in ASSET_ACCOUNT_ROOTS
    }
    for field, roots in ASSET_ACCOUNT_ROOTS.items():
        tree = account_tree_ids(company, roots) - linked_by_field[field]
        tree -= set(ChartOfAccount.objects.filter(company=company, code__in=roots).values_list("id", flat=True))
        if not tree:
            continue
        for account in ChartOfAccount.objects.filter(company=company, pk__in=tree, is_active=True).order_by("code"):
            rows.append(
                {
                    "id": account.pk,
                    "code": account.code,
                    "name_ar": account.name_ar,
                    "field": field,
                    "role": ASSET_ACCOUNT_LABELS[field],
                }
            )
    return rows


def inherited_asset_accounts(category) -> dict:
    """الحسابات الموروثة من فئة أعلى: {field: (account, source_category)}.

    حساب الفئة نفسها لو موجود، وإلا نطلع للأب ونكرّر لحد الجذر. الحساب
    المحدد على الفرع يكسب دائمًا — لا يرجع للأب أبدًا.
    """
    inherited = {}
    ancestors = category.ancestors()[:-1]
    for field in ASSET_ACCOUNT_FIELDS:
        if getattr(category, f"{field}_id", None) is not None:
            continue
        for node in reversed(ancestors):
            account = getattr(node, field, None)
            if account is not None:
                inherited[field] = (account, node)
                break
    return inherited


def missing_asset_category_accounts(category) -> list[str]:
    """أسماء الحسابات غير المضبوطة **ولا الموروثة** — تنبيه صريح للشاشة.

    حساب الفئة نفسها يُحسب مضبوطًا: ``inherited_asset_accounts`` يتخطى
    الحقول المضبوطة أصلًا، فالاعتماد عليه وحده كان يعتبر كل حساب مربوط
    على الفئة ناقصًا.
    """
    inherited = inherited_asset_accounts(category)
    return [
        ASSET_ACCOUNT_LABELS[field]
        for field in ASSET_ACCOUNT_FIELDS
        if getattr(category, f"{field}_id", None) is None and field not in inherited
    ]


def resolve_asset_accounts(company, category=None, explicit=None):
    """حسابات الأصل الخمسة: صريح > حسابات الفئة > حسابات النظام الافتراضية.

    لا يُنشئ هذا المسار أي حساب في دليل الشركة: الحساب الافتراضي يُقرأ
    بالكود من دليل الشركة، وإن غاب يرفع خطأ واضحًا يسمّي الفئة والحقل
    المطلوب ضبطه — فلا يكتب البرنامج في شجرة حسابات العميل من نفسه.
    """
    # حدود الشركة: فئة أو حساب صريح من شركة أخرى لا يُربط بأصل هنا.
    if category is not None and getattr(category, "company_id", None) != company.pk:
        raise ValueError("فئة الأصل تابعة لشركة أخرى.")
    explicit = explicit or {}
    for field, account in explicit.items():
        if account is not None and getattr(account, "company_id", None) != company.pk:
            raise ValueError(f"الحساب {field} تابع لشركة أخرى.")
    result = {}
    inherited = inherited_asset_accounts(category) if category is not None else {}
    for field in ASSET_ACCOUNT_FIELDS:
        label = ASSET_ACCOUNT_LABELS[field]
        if explicit.get(field):
            result[field] = explicit[field]
        elif category is not None and getattr(category, field, None):
            result[field] = getattr(category, field)
        elif field in inherited:
            # الوراثة من الشجرة: الفرع بلا حساب ياخد حساب الأب، والأب لو
            # مش مربوط يطلع للجد — لحد الجذر.
            result[field] = inherited[field][0]
        else:
            # مفيش افتراضي مكتوب في الكود: الربط الناقص يوقف العملية
            # برسالة تسمّي الحساب والفئة ومسار الإصلاح.
            if category is not None:
                raise ValueError(
                    f"{label} غير مربوط: اضبطه على الفئة «{category.path_label}» "
                    "أو على أي فئة أعلى منها من شاشة تصنيفات الأصول قبل تسجيل أصل."
                )
            raise ValueError(f"{label} غير مربوط: اختر فئة أصول مربوطة الحسابات قبل تسجيل أصل.")
        if getattr(result[field], "company_id", None) != company.pk:
            raise ValueError(f"الحساب {field} تابع لشركة أخرى.")
    return result


def _descendant_categories(category):
    """كل فروع الفئة في الشجرة (كل المستويات) — بحدّ عمق يحمي من دورة."""
    seen = {category.pk}
    found, frontier, guard = [], list(category.children.all()), 0
    while frontier and guard <= AssetCategory.MAX_DEPTH:
        for node in frontier:
            if node.pk in seen:
                continue
            seen.add(node.pk)
            found.append(node)
        frontier = [child for node in frontier for child in node.children.all() if child.pk not in seen]
        guard += 1
    return found


def category_subtree_has_assets(category) -> bool:
    """هل فيه أصول مسجّلة على الفئة أو على أي فرع تحتها؟"""
    return any(node.assets.exists() for node in [category, *_descendant_categories(category)])


def _effective_category_accounts(category):
    """حسابات الفئة الفعّالة: حسابها لو مربوط، وإلا الموروث من أعلى الشجرة."""
    effective = {field: getattr(category, field, None) for field in ASSET_ACCOUNT_FIELDS}
    inherited = inherited_asset_accounts(category)
    for field in ASSET_ACCOUNT_FIELDS:
        if effective[field] is None and field in inherited:
            effective[field] = inherited[field][0]
    return effective


def sync_category_accounts_to_assets(category, *, force=False):
    """مزامنة حسابات الفئة على أصولها وعلى أصول فروعها الوارثة.

    الأصل الذي ورث حسابات فئته (accounts_source = CATEGORY) يُحدَّث تلقائيًا،
    والأصل الذي ضبط حساباته بنفسه (MANUAL) لا يُمسّ إلا بـ force=True —
    فلا يضيع اختيار صريح بلا علم صاحبه.

    النزول على الشجرة كله مقصود: الفرع الذي لا حساب له يرث من أبيه، فتغيير
    حساب الأب لازم يوصل لأصول الفرع كذلك — وإلا بقيت أصول الفرع على الحساب
    القديم وأصول جديدة على الجديد: معالجة محاسبية مختلفة لنفس النوع. الفرع
    المربوط بحسابه الخاص يكسب حسابه هو، فما يتأثرش بتغيير الأب.
    يعيد {updated, skipped, total} على مستوى الشجرة.
    """
    fields = list(ASSET_ACCOUNT_FIELDS)
    updated = skipped = total = 0
    for node in [category, *_descendant_categories(category)]:
        effective = _effective_category_accounts(node)
        if force:
            targets = node.assets.all()
        else:
            targets = node.assets.filter(accounts_source=Asset.AccountsSource.CATEGORY)
            skipped += node.assets.exclude(accounts_source=Asset.AccountsSource.CATEGORY).count()
        total += node.assets.count()
        for asset in targets:
            changed = []
            for field in fields:
                account = effective[field]
                if account is not None and getattr(asset, f"{field}_id") != account.pk:
                    setattr(asset, field, account)
                    changed.append(field)
            if changed:
                asset.save(update_fields=changed)
                updated += 1
    return {"updated": updated, "skipped": skipped, "total": total}


def next_asset_code(company) -> str:
    return next_number(company, "asset_counter", "AST")


def sync_asset_cost(asset: Asset) -> Asset:
    """إعادة ضبط التكلفة الإجمالية = الجزء الأساسي + المكونات النشطة.

    تُستدعى داخل المعاملة نفسها بعد كل إنشاء/استبعاد/استبدال مكوّن —
    هذا ما يبقي ثابت السجل (مجموع المكونات = تكلفة الأصل) صحيحًا بعد
    تغييرات التكلفة، لا فحص الإنشاء فقط.
    """
    asset.original_cost = asset.expected_cost_total()
    asset.save(update_fields=["original_cost"])
    return asset


def maybe_retire_empty_asset(asset: Asset) -> Asset:
    """إن لم يبق للأصل أي جزء (لا مكونات نشطة ولا تكلفة أساسية) يُغلق.

    أصل استُبعدت كل مكوناته واحدًا واحدًا هو أصل متقاعد فعليًا؛ إبقاؤه
    نشطًا بتكلفة صفر يفسد السجل، فتُغلق حالته بتاريخ آخر استبعاد.
    """
    if (
        asset.status == Asset.Status.ACTIVE
        and asset.base_cost == 0
        and not asset.components.filter(status=AssetComponent.Status.ACTIVE).exists()
    ):
        last = asset.disposals.order_by("-disposal_date", "-id").first()
        asset.status = Asset.Status.DISPOSED
        asset.disposed_at = last.disposal_date if last else asset.disposed_at
        asset.save(update_fields=["status", "disposed_at"])
    return asset


# ---------------------------------------------------------------- اقتناء
def _treasury_account_or_raise(company, treasury_account_id):
    try:
        account = TreasuryAccount.objects.get(pk=treasury_account_id, company=company)
    except (TreasuryAccount.DoesNotExist, TypeError, ValueError):
        raise ValueError("اختر حساب خزينة أو بنك موجودًا.") from None
    if not account.is_active:
        raise ValueError("حساب الخزينة المختار غير نشط.")
    return account


@transaction.atomic
def acquire_asset_cash(asset: Asset, treasury_account_id, user=None) -> Asset:
    """اقتناء نقدي: مدين الأصل / دائن حساب الخزينة (صندوق أو بنك — أي حساب نشط).

    قيد واحد يربط حركة الخزينة نفسها (لا قيدان منفصلان)، ورصيد الخزينة
    يُحدَّث في المعاملة نفسها.
    """
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.is_acquired:
        raise ValueError("تم تسجيل اقتناء هذا الأصل بالفعل.")
    # بوابة الاعتماد المالي قبل أي قيد أو حركة خزينة.
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_approval_gate

    assert_approval_gate(asset, FinancialApprovalRequest.DocType.ASSET_PURCHASE)
    if asset.status != Asset.Status.ACTIVE:
        raise ValueError("الأصل مستبعد — لا يمكن تسجيل اقتنائه.")
    treasury_account = _treasury_account_or_raise(asset.company, treasury_account_id)
    # الحركة تُرحَّل عبر post_treasury_transaction لا بإنشاء يدوي:
    # فحص الحساب النشط تحت القفل، وتأكيد الرصيد السالب
    # (negative_treasury_confirmation_required)، وبوابة الاعتماد
    # المالي، وتحديث الرصيد تحت قفل الحساب — كلها هناك.
    txn = post_treasury_transaction(
        company=asset.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=asset.original_cost,
        transaction_date=asset.acquisition_date,
        description=f"سداد تكلفة اقتناء الأصل: {asset.name_ar}",
        counterpart_account=asset.asset_account,
        created_by=user,
        branch=asset.branch,
        journal_source_type="asset_acquisition",
        journal_source_id=str(asset.pk),
    )
    entry = txn.journal_entry
    asset.acquisition_source = Asset.AcquisitionSource.CASH
    asset.acquisition_journal = entry
    asset.acquisition_treasury_transaction = txn
    asset.save(update_fields=["acquisition_source", "acquisition_journal", "acquisition_treasury_transaction"])
    log_action(
        user=user,
        company=asset.company,
        action="post",
        resource_type="asset",
        object_id=asset.pk,
        branch=asset.branch,
        label=f"{asset.code} — {asset.name_ar}",
        details={"amount": str(asset.original_cost), "source": "cash"},
    )
    return asset


@transaction.atomic
def cancel_asset_acquisition(asset: Asset, *, user=None, confirm_negative_treasury=None) -> None:
    """إلغاء اقتناء نقدي لأصل: عكس حركة الخزينة وقيدها ثم حذف الأصل.

    الأصل المشترى نقدًا كان بلا مسار إلغاء: حركة الشراء تُعكس من شاشة
    الخزينة فيرد النقد ويبقى الأصل مسجلًا في السجل بقيمته، وإعادة اقتنائه
    مرفوضة («تم تسجيل اقتناء هذا الأصل بالفعل») — أصل في الدفاتر بلا نقد
    دفعه أحد. هنا يُلغى الاقتناء من مستنده: القيد وحركة الخزينة والأصل
    معًا في معاملة واحدة.

    لا يُلغى اقتناء أصل بدأ إهلاكه أو استُبعد أو له مكونات تحركت: الإهلاك
    المصروف يخص فترة مالية قائمة، وإلغاء الأصل يمحو مصروفًا مرحّلًا.

    الأصل لا يُحذف بل يُوسم «ملغى»: المستند رُحّل ثم عُكس، فالسجل يحتفظ به
    للتدقيق كما في إلغاء الشيكات والالتزامات، وكل عمليات الأصل ترفض غير
    النشط فيقف الأصل الملغى عن الإهلاك والاستبعاد وإعادة الاقتناء.
    """
    from accounting.models import JournalEntry
    from treasury.services import reverse_treasury_transaction

    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.acquisition_treasury_transaction_id is None:
        raise ValueError("هذا الأصل لم يُقتنَ نقدًا من خزينة — لا اقتناء نقدي لإلغائه.")
    if asset.status != Asset.Status.ACTIVE:
        raise ValueError("الأصل غير نشط (مستبعد أو ملغى) — لا يُلغى اقتناؤه.")
    # الحارس يعدّ المستندات السارية فقط: الاستبعاد المعكوس يبقى في السجل
    # بحالة عكس، وعدّه كان يقفل الإلغاء على المستخدم للأبد بعد أن ينفّذ
    # ما تقوله الرسالة (اعكس الاستبعاد).
    if asset.disposals.filter(reversal_journal__isnull=True).exists():
        raise ValueError("للأصل استبعاد مسجل — لا يُلغى اقتناؤه؛ اعكس الاستبعاد أولًا.")
    # مكوّن مستبعد أو مستبدَل يعني أن جزءًا من الأصل خرج من الدفاتر بقيد
    # مستقل (استبعاد مكوّن أو استبدال): عكس قيد الشراء وحده يترك قيد
    # الاستبعاد/الاستبدال معلقًا بلا تكلفة أصل يقابلها.
    # مكوّن استُبدل ثم عُكس استبداله يبقى «مستبعدًا» في السجل (المكوّن الجديد
    # الملغى)، وعدّه كان يقفل الإلغاء للأبد. يُستثنى مكوّنات الاستبدالات
    # المعكوسة وحدها؛ استبعاد مكوّن معكوس يعيد حالته نشطة.
    cancelled_new_components = AssetReplacement.objects.filter(
        asset=asset, status=AssetReplacement.Status.REVERSED
    ).values("new_component_id")
    moved_component = (
        asset.components.exclude(status=AssetComponent.Status.ACTIVE)
        .exclude(pk__in=cancelled_new_components)
        .order_by("code")
        .first()
    )
    if moved_component is not None:
        raise ValueError(
            f"المكوّن {moved_component.code} مستبعد أو مستبدَل — لا يُلغى اقتناء الأصل؛ اعكس استبعاد/استبدال المكوّن أولًا."
        )
    # الإهلاك الساري وحده يمنع الإلغاء: قيد العكس ينسخ source_type وsource_id
    # من الأصل، فعدّ كل القيود (أو كل المرحّلة) كان يُبقي الأصل مرفوضًا بعد
    # عكس الإهلاك كما تقول الرسالة. الساري = مرحّل وليس قيد عكس.
    depreciated = JournalEntry.objects.filter(
        company=asset.company,
        source_type__in=("asset_depreciation", "asset_depreciation_correction"),
        source_id=str(asset.pk),
        status=JournalEntry.Status.POSTED,
        reversal_of__isnull=True,
    ).exists()
    if depreciated:
        raise ValueError("صُرف إهلاك على هذا الأصل — لا يُلغى اقتناؤه؛ اعكس الإهلاك أولًا.")
    reverse_treasury_transaction(
        asset.acquisition_treasury_transaction,
        created_by=user,
        confirm_negative_treasury=confirm_negative_treasury,
        from_document=True,
    )
    log_action(
        user=user,
        company=asset.company,
        action="cancel",
        resource_type="asset",
        object_id=asset.pk,
        branch=asset.branch,
        label=f"{asset.code} — {asset.name_ar}",
        details={"amount": str(asset.original_cost), "source": "cash_cancelled"},
    )
    asset.status = Asset.Status.CANCELLED
    asset.save(update_fields=["status"])


@transaction.atomic
def acquire_asset_via_invoice(
    asset: Asset, *, supplier, invoice_number=None, invoice_date=None, amount, tax_rate=None, user=None
):
    """اقتناء عبر فاتورة مورّد: إنشاء فاتورة أصل وترحيلها.

    الترحيل (في purchasing) مدين حساب الأصل / دائن الموردين (2000)،
    والفاتورة تحمل FK عاديًا إلى الأصل فيجوز لأصل واحد عدة فواتير.

    ``amount`` إجمالي الفاتورة المدفوع للمورّد (شاملًا الضريبة)،
    و``tax_rate`` نسبتها المئوية. الضريبة تُفصل عن تكلفة الأصل: مدين
    حساب الأصل بالصافي ومدين 2100 بالضريبة ودائن المورّد بالإجمالي —
    وإلا رُسملت الضريبة في تكلفة الأصل (إهلاك على أساس مضخَّم) وضاعت
    مدخلاتها من الإقرار ومن 2100. ``tax_rate`` فارغ = فاتورة بلا ضريبة،
    وهو السلوك القديم بالحرف.
    """
    from purchasing.models import PurchaseInvoice
    from purchasing.services import post_purchase_invoice

    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.status != Asset.Status.ACTIVE:
        raise ValueError("الأصل مستبعد — لا يمكن ربط فاتورة شراء به.")
    if supplier is None or supplier.company_id != asset.company_id:
        raise ValueError("المورّد من شركة أخرى — اختر مورّدًا من شركة الأصل.")
    try:
        amount = Decimal(str(amount))
    except InvalidOperation:
        raise ValueError("مبلغ فاتورة الأصل غير صحيح.") from None
    if not amount.is_finite() or amount <= 0:
        raise ValueError("مبلغ فاتورة الأصل يجب أن يكون أكبر من صفر.")
    try:
        rate = Decimal(str(tax_rate or "0"))
    except InvalidOperation:
        raise ValueError("نسبة ضريبة فاتورة الأصل غير صحيحة.") from None
    if not rate.is_finite() or rate < 0 or rate > 100:
        raise ValueError("نسبة ضريبة فاتورة الأصل يجب أن تكون بين صفر و١٠٠.")
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if rate > 0:
        net_amount = (amount / (Decimal("1") + rate / Decimal("100"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        tax_amount = (amount - net_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    else:
        net_amount = amount
        tax_amount = ZERO
    # بوابة الاعتماد المالي قبل إنشاء فاتورة الاقتناء وترحيلها،
    # وبالمبلغ الفعلي للفاتورة لا بتكلفة الأصل المسجلة.
    from approvals.models import FinancialApprovalRequest
    from approvals.services import assert_approval_gate

    assert_approval_gate(asset, FinancialApprovalRequest.DocType.ASSET_PURCHASE, amount=amount)
    invoice_date = invoice_date or asset.acquisition_date
    if invoice_number:
        if PurchaseInvoice.objects.filter(company=asset.company, number=invoice_number).exists():
            raise ValueError(f"رقم الفاتورة {invoice_number} مستخدم من قبل.")
        number = invoice_number
    else:
        number = next_number(asset.company, "purchase_invoice_counter", "PI")
    invoice = PurchaseInvoice.objects.create(
        company=asset.company,
        branch=asset.branch,
        supplier=supplier,
        number=number,
        invoice_date=invoice_date,
        subtotal=net_amount,
        tax_total=tax_amount,
        total=amount,
        asset=asset,
        notes=f"فاتورة اقتناء الأصل {asset.code} — {asset.name_ar}",
        created_by=user,
    )
    post_purchase_invoice(invoice, user=user)
    log_action(
        user=user,
        company=asset.company,
        action="post",
        resource_type="asset",
        object_id=asset.pk,
        branch=asset.branch,
        label=f"{asset.code} — {asset.name_ar}",
        details={
            "amount": str(amount),
            "net": str(net_amount),
            "tax": str(tax_amount),
            "source": "supplier_invoice",
            "invoice": number,
        },
    )
    return invoice


def mark_asset_acquired_by_invoice(asset: Asset, entry, user=None):
    """تثبيت الاقتناء عند ترحيل أول فاتورة مورّد للأصل (الفواتير اللاحقة
    للأصل نفسه لا تعيد كتابة قيد الاقتناء — الأصل مُقتنى مرة واحدة)."""
    if asset.acquisition_journal_id is None:
        asset.acquisition_source = Asset.AcquisitionSource.SUPPLIER_INVOICE
        asset.acquisition_journal = entry
        asset.save(update_fields=["acquisition_source", "acquisition_journal"])
        # الاقتناء قرار محاسبي: الأصل دخل السجل بقيد هذه الفاتورة.
        log_action(
            user=user,
            company=asset.company,
            action="update",
            resource_type="asset",
            object_id=asset.pk,
            branch=asset.branch,
            label=f"{asset.code} — {asset.name_ar} (اقتناء)",
            details={
                "event": "acquired_by_supplier_invoice",
                "journal_entry": entry.number,
                "source": Asset.AcquisitionSource.SUPPLIER_INVOICE,
                "cost": str(asset.original_cost),
            },
        )


def unmark_asset_acquired_by_invoice(asset: Asset, entry):
    """إلغاء تثبيت الاقتناء عند عكس فاتورة الاقتناء — مرفوض بعد أي إهلاك."""
    if asset.acquisition_journal_id != entry.pk:
        return
    if asset.depreciations.filter(journal_entry__status="POSTED").exists():
        raise ValueError("لا يمكن عكس فاتورة اقتناء الأصل بعد ترحيل إهلاك عليه.")
    # BUG-017: فواتير اقتناء أخرى مرحّلة للأصل نفسه تُبقيه مُقتنًى —
    # ننقل مؤشر قيد الاقتناء لأقدم فاتورة مرحّلة متبقية بدل مسحه.
    from purchasing.models import PurchaseInvoice

    other = (
        PurchaseInvoice.objects.filter(asset=asset, status=PurchaseInvoice.Status.POSTED)
        .exclude(journal_entry=entry)
        .order_by("invoice_date", "id")
        .first()
    )
    if other is not None and other.journal_entry_id:
        asset.acquisition_journal = other.journal_entry
        asset.save(update_fields=["acquisition_source", "acquisition_journal"])
        return
    asset.acquisition_source = Asset.AcquisitionSource.NONE
    asset.acquisition_journal = None
    asset.save(update_fields=["acquisition_source", "acquisition_journal"])


def _posted_acquisition_invoice_total(asset: Asset, exclude_invoice_id=None) -> Decimal:
    """مجموع فواتير اقتناء الأصل المرحّلة بالعملة الأساسية.

    فواتير استبدال المكونات مستثناة: تكلفتها دخلت السجل مكوّنًا
    جديدًا عند الاستبدال، لا تكلفة اقتناء للأصل كله.
    """
    from purchasing.models import PurchaseInvoice

    qs = PurchaseInvoice.objects.filter(asset=asset, status=PurchaseInvoice.Status.POSTED).exclude(
        asset_replacements__isnull=False
    )
    if exclude_invoice_id:
        qs = qs.exclude(pk=exclude_invoice_id)
    return _q(qs.aggregate(total=Sum("total"))["total"] or ZERO)


def _apply_register_cost_delta(asset: Asset, delta: Decimal, *, allow_below_salvage=False):
    """تطبيق فرق تكلفة على السجل مع صيانة ثابت المكونات.

    الزيادة تُرسمل على الجزء الأساسي؛ والنقص يُخصم منه أولًا ثم من
    المكونات النشطة بنسبة تكلفتها. نقصٌ ينزل بمكوّن تحت تخريديته
    يُرفض (إلا عند عكس فاتورة، حيث تُخفَّض التخريدية مع التكلفة).
    """
    delta = _q(delta)
    if delta == 0:
        return asset
    if delta > 0:
        asset.base_cost = _q(Decimal(str(asset.base_cost)) + delta)
        asset.save(update_fields=["base_cost"])
        return sync_asset_cost(asset)
    reduction = -delta
    components = list(asset.components.filter(status=AssetComponent.Status.ACTIVE).order_by("code"))
    base_reduction = min(Decimal(str(asset.base_cost)), reduction)
    remaining = reduction - base_reduction
    reductions = []
    if remaining > 0:
        total_components = sum((c.original_cost for c in components), ZERO)
        if not components or remaining >= total_components:
            raise ValueError(
                "مبلغ فاتورة الأصل لا يكفي لتغطية تكلفة مكوناته المسجلة — "
                "عدّل تكلفة الأصل ومكوناته في السجل أولًا ثم رحّل الفاتورة."
            )
        allocated = ZERO
        for i, comp in enumerate(components):
            if i == len(components) - 1:
                red = remaining - allocated
            else:
                red = _q(remaining * comp.original_cost / total_components)
            red = min(red, comp.original_cost - CENT)
            reductions.append(red)
            allocated += red
        leftover = remaining - allocated
        for i, comp in enumerate(components):
            if leftover <= 0:
                break
            extra = min(leftover, comp.original_cost - CENT - reductions[i])
            reductions[i] += extra
            leftover -= extra
        if leftover > 0:
            raise ValueError(
                "مبلغ فاتورة الأصل لا يكفي لتغطية تكلفة مكوناته المسجلة — "
                "عدّل تكلفة الأصل ومكوناته في السجل أولًا ثم رحّل الفاتورة."
            )
        if not allow_below_salvage:
            for comp, red in zip(components, reductions, strict=True):
                if comp.original_cost - red < comp.salvage_value:
                    raise ValueError(
                        f"مبلغ فاتورة الأصل ينزل بتكلفة المكوّن {comp.code} تحت قيمته التخريدية — "
                        "عدّل تكلفة الأصل ومكوناته في السجل أولًا ثم رحّل الفاتورة."
                    )
    asset.base_cost = _q(Decimal(str(asset.base_cost)) - base_reduction)
    asset.save(update_fields=["base_cost"])
    for comp, red in zip(components, reductions, strict=True):
        if red:
            comp.original_cost = _q(comp.original_cost - red)
            if allow_below_salvage and comp.salvage_value > comp.original_cost:
                comp.salvage_value = comp.original_cost
                comp.save(update_fields=["original_cost", "salvage_value"])
            else:
                comp.save(update_fields=["original_cost"])
    sync_asset_cost(asset)
    if allow_below_salvage and asset.salvage_value > asset.original_cost:
        asset.salvage_value = asset.original_cost
        asset.save(update_fields=["salvage_value"])
    return asset


def sync_asset_cost_from_invoice(asset: Asset, invoice_total_base, *, is_replacement=False) -> Asset:
    """مزامنة تكلفة السجل مع فواتير الاقتناء المرحّلة عند ترحيل فاتورة.

    تكلفة السجل قبل أول فاتورة تقدير مُدخل؛ الفاتورة هي المستند:
    بعد ترحيلها تصبح تكلفة السجل = مجموع فواتير الاقتناء المرحّلة
    بالعملة الأساسية (فلا ينفصل دفتر الأستاذ 1400 عن أساس الإهلاك).
    فاتورة لاحقة بعد إهلاك/تعديل قيمة تُضاف تكلفتها فوق السجل
    الحالي (الذي يحمل أثر التعديلات) بدل إعادة ضبطه على مجموع
    الفواتير وحده. فاتورة الاستبدال خارج هذا كله.
    """
    if is_replacement:
        return asset
    if asset.acquisition_source == Asset.AcquisitionSource.CASH:
        raise ValueError(
            "الأصل مُقتنى نقدًا وتكلفته مرحّلة بالفعل — فاتورة شراء له تكرّر رسملة تكلفته؛ "
            "استبدال مكوّن بفاتورة يكون من شاشة الاستبدال."
        )
    invoice_total_base = _q(invoice_total_base)
    prior_total = _posted_acquisition_invoice_total(asset)
    has_history = (
        asset.depreciations.filter(journal_entry__status="POSTED").exists()
        or asset.adjustments.exists()
        or asset.disposals.exists()
        or asset.replacements.exists()
    )
    if prior_total > 0 and has_history:
        delta = invoice_total_base
    else:
        target = prior_total + invoice_total_base
        if target < asset.salvage_value:
            raise ValueError(
                f"مجموع فواتير اقتناء الأصل ({target}) يقل عن قيمته التخريدية "
                f"({asset.salvage_value}) — عدّل القيمة التخريدية في السجل أولًا ثم رحّل الفاتورة."
            )
        delta = target - Decimal(str(asset.original_cost))
    return _apply_register_cost_delta(asset, delta)


def sync_asset_cost_from_invoice_reversal(asset: Asset, invoice_id, *, is_replacement=False) -> Asset:
    """إعادة تكلفة السجل إلى مجموع فواتير الاقتناء المتبقية عند عكس فاتورة.

    إن لم يتبقَّ أي فاتورة مرحّلة يبقى السجل كما هو تقديرًا للاقتناء
    التالي (الأصل غير مُقتنى ولا إهلاك عليه). العكس بعد إهلاك أو
    تعديل قيمة أو استبدال/استبعاد مرفوض: أساس الإهلاك بُني على
    تكلفة هذه الفاتورة.
    """
    if is_replacement:
        return asset
    if (
        asset.depreciations.filter(journal_entry__status="POSTED").exists()
        or asset.adjustments.exists()
        or asset.disposals.exists()
        or asset.replacements.exists()
    ):
        raise ValueError(
            "لا يمكن عكس فاتورة اقتناء الأصل بعد ترحيل إهلاك أو تعديل قيمة أو استبدال/استبعاد عليه — "
            "أساس الإهلاك بُني على تكلفة الفاتورة."
        )
    remaining_total = _posted_acquisition_invoice_total(asset, exclude_invoice_id=invoice_id)
    if remaining_total == 0:
        return asset
    delta = remaining_total - Decimal(str(asset.original_cost))
    return _apply_register_cost_delta(asset, delta, allow_below_salvage=True)


# ---------------------------------------------------------------- إهلاك
def _effective_depreciations():
    """أقساط الإهلاك الفعّالة محاسبيًا: قيدها مرحّل فقط.

    عكس قيد الإهلاك من دفتر اليومية يلغي أثره في الأستاذ، فلا يبقى
    سطر القسط قسطًا مرحّلًا يمنع إعادة تشغيل الشهر أو يقدّم تاريخ
    آخر إهلاك؛ أهلية السجل مربوطة بحالة قيده الفعلية.
    """
    return AssetDepreciation.objects.filter(effective_linked_journal_q("journal_entry"))


def _last_depreciation_date(asset: Asset, component, up_to):
    """تاريخ آخر قسط مرحّل للوحدة حتى التاريخ المحدد (أو بداية الإهلاك − يوم)."""
    last = (
        _effective_depreciations()
        .filter(
            asset=asset,
            component=component,
            period_date__lte=up_to,
        )
        .order_by("-period_date", "-id")
        .first()
    )
    if last:
        return last.period_date
    start = asset.depreciation_start_date
    if component is not None and component.depreciation_start_date:
        start = component.depreciation_start_date
    return start - timedelta(days=1)


def _posted_reversal_date(adjustment):
    """تاريخ أول مستند عكس مرحّل للتعديل، أو None إن لم يُعكس.

    التعديل لا يُعكس مرتين، فالمستند المرحّل واحد؛ وعكس العكس يعيد الحالة
    إلى REVERSED فلا يُحتسب هنا.
    """
    rev = adjustment.reversals.filter(status=AssetAdjustmentReversal.Status.POSTED).order_by("event_date", "id").first()
    return rev.event_date if rev is not None else None


def _adjustment_events(asset: Asset, component):
    """أحداث تعديل قيمة الوحدة مرتبة زمنيًا: اضمحلال/إعادة تقييم/عكس اضمحلال.

    لكل حدث: تاريخه، وأثره النسبي على القيمة الدفترية (`delta`)،
    والقيمة الدفترية بعده كما سُجلت لحظتها (`snapshot` — أساس معدل
    الإهلاك المعدَّل)، وهدف مطلق لإعادة التقييم (`target`).
    """
    events = []
    for adj in asset.adjustments.filter(component=component).order_by("event_date", "created_at", "id"):
        # تعديل أُلغي بمستند عكس مرحّل لا وجود له في تاريخ الإهلاك: العكس
        # تصحيح خطأ، فيُرجع الأساس الأصلي كاملًا — بما في ذلك الأقساط التي
        # حُسبت على الأساس الخاطئ بين تاريخي التعديل والعكس (بند ٢٢).
        if _posted_reversal_date(adj) is not None:
            continue
        if adj.kind == AssetAdjustment.Kind.IMPAIRMENT:
            # القيمة التاريخية في تاريخ الحدث تشمل الاضمحلال نفسه.
            snapshot = _historical_unit_value(asset, component, adj.event_date)[3]
            events.append(
                {
                    "date": adj.event_date,
                    "created_at": adj.created_at,
                    "delta": -adj.amount,
                    "snapshot": snapshot,
                    "target": None,
                }
            )
        else:
            up = _is_revaluation_up(adj)
            events.append(
                {
                    "date": adj.event_date,
                    "created_at": adj.created_at,
                    "delta": adj.amount if up else -adj.amount,
                    "snapshot": adj.new_book_value,
                    "target": adj.new_book_value,
                }
            )
    for rev in asset.impairment_reversals.filter(
        component=component, status=AssetImpairmentReversal.Status.POSTED
    ).order_by("event_date", "created_at", "id"):
        snapshot = rev.carrying_amount_before + rev.reversal_amount
        events.append(
            {
                "date": rev.event_date,
                "created_at": rev.created_at,
                "delta": rev.reversal_amount,
                "snapshot": snapshot,
                "target": None,
            }
        )
    # التعديل المعكوس وعكسه لا حدث لأي منهما (انظر التخطي أعلاه):
    # إبقاء حدث عكس بقيمة معاكسة كان يُبقي القيمة الدفترية منقوصة بقيمة
    # التقييم الملغى، فتُحسب الأقساط اللاحقة على أساس لا وجود له (بند ٢٢).
    if component is None:
        # رسملة إضافية بفاتورة لاحقة: القيمة الدفترية بعدها = قيمتها
        # التاريخية قبل الفاتورة + مبلغها، ومنها يُشتق معدل الإهلاك
        # اللاحق — فلا يُهلك مبلغ أبريل بأثر رجعي على يناير-مارس،
        # ولا يبقى خارج أساس الإهلاك بعد أبريل.
        for invoice_date, total in _additional_capitalization_invoices(asset):
            snapshot = _historical_unit_value(asset, None, invoice_date - timedelta(days=1))[3] + total
            events.append(
                {
                    "date": invoice_date,
                    "created_at": None,
                    "delta": total,
                    "snapshot": snapshot,
                    "target": snapshot,
                    # تحسين/رسملة إضافية: يسري بعد يومه كما كان (قرار موثّق:
                    # «التحسين على تاريخ القسط لا يدخل في ذلك القسط»).
                    "source": "capitalization",
                }
            )
    events.sort(key=lambda e: (e["date"], e["created_at"] is not None, e["created_at"]))
    return events


def _remaining_life_months(start, life, event_date) -> Decimal:
    """العمر المتبقي بالشهور (كسري) من تاريخ حدث حتى نهاية العمر الأصلي.

    الشهور الكاملة المنقضية تُحسب من الشهر، والكسر من الفرق بين اليومين
    بلا زيادة يوم: حدث في أول الشهر نفسه الذي بدأ فيه الأصل لا يكون قد
    استهلك أي جزء من الشهر (زيادة اليوم كانت تعطي 35.97 شهرًا بدل 36
    لحدث 1 يناير، فيرتفع قسط السنة التالية ويُعوَّض في التسوية الأخيرة).
    """
    days_in_month = calendar.monthrange(event_date.year, event_date.month)[1]
    elapsed = Decimal((event_date.year - start.year) * 12 + (event_date.month - start.month)) + Decimal(
        max(0, event_date.day - start.day)
    ) / Decimal(days_in_month)
    return Decimal(life) - elapsed


def _estimate_changes(asset: Asset, component):
    return list(asset.estimate_changes.filter(component=component).order_by("effective_date", "id"))


def _elapsed_months_between(start, on_date) -> Decimal:
    """شهور منقضية كسرية بين تاريخين (نفس اليوم بعد شهر = 1)."""
    if on_date <= start:
        return ZERO
    days_in_month = calendar.monthrange(on_date.year, on_date.month)[1]
    return Decimal((on_date.year - start.year) * 12 + (on_date.month - start.month)) + Decimal(
        on_date.day - start.day
    ) / Decimal(days_in_month)


def _whole_months(value: Decimal) -> Decimal:
    """العمر المتبقي شهورًا صحيحة — تقريب لأقرب شهر، ونصف الشهر لأعلى.

    قسط الإهلاك الشهري يُقسم على عدد فترات شهرية كاملة: جدول الإهلاك لازم
    يطابق عدد الفترات المرحّلة، وبواقي الكسر لا تُقفل أبدًا وتربك المطابقة
    (‏60000 على 57.03 شهرًا = 1052.04، وعلى 57 = 1052.63). التقريب لأقرب
    شهر لا لأعلى: لأعلى يُنهي الأصل قبل نهاية عمره بقسط أعلى من اللازم،
    ولأسفل يمتد بعد العمر ويترك قسطًا أخيرًا مضاعفًا. ما يتبقى من كسر
    يُقفل في القسط الأخير (انظر تسوية نهاية العمر في جدول الإهلاك).
    """
    return Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def _elapsed_whole_months(start, on_date) -> Decimal:
    """شهور كاملة منقضية بين تاريخين — نفس حارس اليوم في _remaining_life_months.

    `_elapsed_months_between` تحسب كسر اليوم بلا حارس، فشهر كامل منقضي يظهر
    14.4667 إن كان يوم التاريخ قبل يوم البداية. مقام المتناقص (العمر الكلي
    = المنقضي + المتبقي) لازم شهور صحيحة مثل قسط القسط الثابت، وإلا اختلف
    معدل المتناقص عن عمر الأصل الفعلي.
    """
    if on_date <= start:
        return ZERO
    days_in_month = calendar.monthrange(on_date.year, on_date.month)[1]
    elapsed = Decimal((on_date.year - start.year) * 12 + (on_date.month - start.month)) + Decimal(
        max(0, on_date.day - start.day)
    ) / Decimal(days_in_month)
    return _whole_months(elapsed)


def _remaining_months_at(asset, component, start, life, on_date, changes=None) -> Decimal:
    """العمر المتبقي في تاريخ ما شهورًا صحيحة مع تغييرات التقدير السارية."""
    if changes is None:
        changes = _estimate_changes(asset, component)
    applicable = [c for c in changes if c.effective_date <= on_date]
    if applicable:
        latest = applicable[-1]
        return _whole_months(
            Decimal(str(latest.new_remaining_life_months)) - _elapsed_months_between(latest.effective_date, on_date)
        )
    if changes:
        # قبل أول تغيير: المتبقي الأصلي كما كان لحظة ذلك التغيير
        # مضافًا إليه ما بين التاريخ وتاريخ السريان.
        first = changes[0]
        return _whole_months(
            Decimal(str(first.old_remaining_life_months)) + _elapsed_months_between(on_date, first.effective_date)
        )
    return _whole_months(_remaining_life_months(start, life, on_date))


def _remaining_units_at(asset, component, on_date, changes=None) -> Decimal:
    if changes is None:
        changes = _estimate_changes(asset, component)
    applicable = [c for c in changes if c.effective_date <= on_date and c.new_remaining_units is not None]
    if applicable:
        latest = applicable[-1]
        produced_since = (
            AssetProduction.objects.filter(
                asset=asset,
                component=component,
                production_date__gte=latest.effective_date,
                production_date__lte=on_date,
            ).aggregate(total=Sum("units"))["total"]
            or ZERO
        )
        return Decimal(str(latest.new_remaining_units)) - Decimal(str(produced_since))
    produced = (
        AssetProduction.objects.filter(asset=asset, component=component, production_date__lte=on_date).aggregate(
            total=Sum("units")
        )["total"]
        or ZERO
    )
    # قبل أول تغيير وحدات: الإجمالي الأصلي = المتبقي القديم عند
    # السريان + المنتج قبل السريان.
    unit_changes = [c for c in changes if c.old_remaining_units is not None]
    if unit_changes and on_date < unit_changes[0].effective_date:
        first = unit_changes[0]
        produced_before = (
            AssetProduction.objects.filter(
                asset=asset,
                component=component,
                production_date__lt=first.effective_date,
            ).aggregate(total=Sum("units"))["total"]
            or ZERO
        )
        total = Decimal(str(first.old_remaining_units)) + Decimal(str(produced_before))
        return total - Decimal(str(produced))
    return _unit_total_units(asset, component) - Decimal(str(produced))


def _salvage_at(asset, component, on_date, changes=None) -> Decimal:
    if changes is None:
        changes = _estimate_changes(asset, component)
    applicable = [c for c in changes if c.effective_date <= on_date]
    if applicable:
        return Decimal(str(applicable[-1].new_salvage_value))
    if changes:
        return Decimal(str(changes[0].old_salvage_value))
    _cost, salvage, _life, _start = _unit_params(asset, component)
    return Decimal(str(salvage))


def _declining_rate_at(asset, component, on_date, changes=None) -> Decimal:
    # المعدل على مستوى الأصل: تغييراته تُسجل على الجزء الأساسي.
    if changes is None:
        changes = _estimate_changes(asset, None)
    applicable = [c for c in changes if c.effective_date <= on_date and c.new_declining_rate is not None]
    if applicable:
        return Decimal(str(applicable[-1].new_declining_rate)) / Decimal("100")
    rate_changes = [c for c in changes if c.old_declining_rate is not None]
    if rate_changes and on_date < rate_changes[0].effective_date:
        return Decimal(str(rate_changes[0].old_declining_rate)) / Decimal("100")
    return Decimal(str(asset.declining_rate or "0")) / Decimal("100")


def _rates_from_book_value(asset, component, book_value, salvage, life, start, event_date):
    """معدلا الإهلاك المعدَّلان بعد حدث قيمة: (قسط شهري ثابت، قسط وحدة إنتاج).

    الأساس الجديد = القيمة الدفترية بعد الحدث − التخريدية، موزعًا على
    العمر/الوحدات المتبقية من تاريخ الحدث — لا على العمر الكلي الأصلي.
    """
    base = max(ZERO, Decimal(str(book_value)) - Decimal(str(salvage)))
    remaining_months = _remaining_months_at(asset, component, start, life, event_date)
    monthly = base / remaining_months if remaining_months > 0 else base
    remaining_units = _remaining_units_at(asset, component, event_date)
    per_unit = base / remaining_units if remaining_units > 0 else base
    return monthly, per_unit


def _closes_useful_life(asset: Asset, component, start, life, seg_end, changes) -> bool:
    """هل ينتهي العمر الإنتاجي للوحدة عند آخر يوم في الشهر المنتهي بـseg_end؟

    إهلاك القسط الثابت والمتناقص يُقرَّب شهريًا إلى قرشين، فمجموع
    الأقساط لا يطابق القابل للإهلاك بالضرورة: القسط الثابت يتوقف قبل
    التخريدية بفارق التقريب، والمتناقص لا يبلغها أصلًا. الشهر الأخير
    من العمر هو موضع التسوية: قسطه = المتبقي فوق التخريدية بالضبط،
    فينتهي الجدول على التخريدية وتبقى القيمة الدفترية = التخريدية.

    الشرط أن يكون المقطع شهرًا كاملًا (لا قسط جزئي حتى تاريخ استبعاد
    في منتصف الشهر — ذاك إهلاك عن أيام استُخدمت لا تسوية عمر)، وأن
    يكون العمر قد انقضى عند نهايته (بعد أي تغيير تقدير يمدّه أو يقصره).
    """
    if seg_end.day != calendar.monthrange(seg_end.year, seg_end.month)[1]:
        return False
    return _remaining_months_at(asset, component, start, life, seg_end, changes) <= 0


def _has_closed_depreciation_before(asset, component, interval_start):
    """هل سبق تاريخَ الفترة قسطٌ إهلاك مرحّل في فترة مقفلة؟

    إن سبق، فأقساط تلك الفترة لا تُصحَّح بعد اليوم (السنة المقفلة لا تُلمس)،
    فيُحسب المعدل من القيمة الدفترية الفعلية المُرحّلة على المتبقي — تعديل
    تقدير مستقبلي — لا من التكلفة على العمر الكلي.
    """
    closed = list(
        Period.objects.filter(fiscal_year__company=asset.company)
        .filter(Q(is_closed=True) | Q(fiscal_year__is_closed=True))
        .values_list("start_date", "end_date")
    )
    if not closed:
        return False
    for period_date in (
        _effective_depreciations()
        .filter(asset=asset, component=component, period_date__lt=interval_start)
        .values_list("period_date", flat=True)
    ):
        if any(start <= period_date <= end for start, end in closed):
            return True
    return False


def _depreciation_charge(asset: Asset, component, interval_start, interval_end) -> Decimal:
    """إهلاك وحدة عن فترة [البداية، النهاية] بالمعدلات السارية فيها.

    يمشي مقاطع شهرية مقسومة عند أحداث تعديل القيمة وتغييرات
    التقدير: ما قبل تاريخ سريان التقدير الجديد بالتقدير القديم،
    وما من تاريخ السريان بالتقدير الجديد محسوبًا من القيمة
    الدفترية لحظتها على العمر/الوحدات المتبقية الجديدة — أثر
    مستقبلي فقط، والأقساط المرحّلة قبل السريان لا تُمس.
    يُسقَف كل مقطع بالقيمة القابلة للإهلاك المتبقية لحظتها فلا
    تنزل القيمة عن التخريدية السارية في المقطع.

    """
    _cost_now, _salvage_now, life, start = _unit_params(asset, component)
    if interval_end < start or interval_end < interval_start:
        return ZERO
    interval_start = max(interval_start, start)
    method = asset.depreciation_method
    changes = _estimate_changes(asset, component)
    if method == Asset.Method.DECLINING_BALANCE and _declining_rate_at(asset, component, interval_start) <= 0:
        raise ValueError("معدل الإهلاك المتناقص يجب أن يكون أكبر من صفر.")
    if (
        method == Asset.Method.UNITS_OF_PRODUCTION
        and _remaining_units_at(asset, component, interval_start, changes) <= 0
        and not any(c.effective_date > interval_start for c in changes)
    ):
        # وحدات متبقية صفر بلا تغيير قادم يعيدها: لا أساس للحساب.
        # (إن نفدت الوحدات فعلًا فالسقف بالتخريدية يوقف الإهلاك.)
        if _unit_total_units(asset, component) <= 0:
            raise ValueError("طريقة الإهلاك «وحدات الإنتاج» تحتاج إجمالي وحدات متوقعة أكبر من صفر.")
    events = _adjustment_events(asset, component)
    cost_at_start, _salv, _acc, book_value = _historical_unit_value(
        asset, component, interval_start - timedelta(days=1)
    )

    # حالة التقدير عند بداية الفترة، بمعالجة الأحداث السابقة زمنيًا:
    # كل حدث (تعديل قيمة أو تغيير تقدير) يعيد اشتقاق المعدل من
    # لقطة قيمته الدفترية على المتبقي الساري لحظته.
    salvage = _salvage_at(asset, component, interval_start, changes)
    # مقام المتناقص: العمر الكلي المعدَّل (المنقضي + المتبقي الجديد)
    # مجمّدًا عند آخر تغيير، لا المتبقي المتقلص شهرًا بعد شهر.
    declining_denominator = Decimal(life)
    applicable_changes = [c for c in changes if c.effective_date <= interval_start]
    if applicable_changes:
        latest = applicable_changes[-1]
        declining_denominator = _elapsed_whole_months(start, latest.effective_date) + Decimal(
            str(latest.new_remaining_life_months)
        )
    elif changes:
        first = changes[0]
        declining_denominator = _elapsed_whole_months(start, first.effective_date) + Decimal(
            str(first.old_remaining_life_months)
        )
    if declining_denominator <= 0:
        declining_denominator = Decimal(life)

    def rates_at(book, on_date, salvage_value):
        remaining_months = _remaining_months_at(asset, component, start, life, on_date, changes)
        base = max(ZERO, Decimal(str(book)) - Decimal(str(salvage_value)))
        monthly_rate = base / remaining_months if remaining_months > 0 else base
        remaining_units = _remaining_units_at(asset, component, on_date, changes)
        per_unit_rate = base / remaining_units if remaining_units > 0 else base
        return monthly_rate, per_unit_rate

    # المعدل الابتدائي: من آخر حدث سابق للفترة إن وجد، وإلا من
    # التكلفة والتقدير الأصلي على العمر الكلي الأصلي.
    prior_timeline = []
    for e in events:
        if e["date"] < interval_start:
            prior_timeline.append((e["date"], 0, e))
    for c in changes:
        if c.effective_date < interval_start:
            prior_timeline.append((c.effective_date, 1, c))
    prior_timeline.sort(key=lambda item: (item[0], item[1]))
    if prior_timeline:
        _date, kind, obj = prior_timeline[-1]
        if kind == 1:
            monthly, per_unit = rates_at(obj.book_value_at_effective, obj.effective_date, obj.new_salvage_value)
        else:
            monthly, per_unit = rates_at(
                obj["snapshot"], obj["date"], _salvage_at(asset, component, obj["date"], changes)
            )
    else:
        original_salvage = _salvage_at(asset, component, interval_start, changes)
        original_life = declining_denominator
        # المعدل الابتدائي من القيمة الدفترية الحالية على المتبقي لا من
        # التكلفة على العمر الكلي. القيمة الدفترية هنا محسوبة من الأقساط
        # المُرحّلة فعلًا (`_historical_unit_value`)، فالفرق الذي رُحّل في
        # فترة مقفلة ولم يُصحَّح فيها يُحمَّل تلقائيًا على المتبقي — تعديل
        # تقدير مستقبلي — بدل تصحيح رجعي يمس سنة مقفلة. بلا فرق القيمتان
        # متساويتان تمامًا.
        monthly = (Decimal(str(cost_at_start)) - original_salvage) / original_life
        if _has_closed_depreciation_before(asset, component, interval_start):
            monthly, _unused = rates_at(book_value, interval_start, original_salvage)
        if method == Asset.Method.UNITS_OF_PRODUCTION:
            remaining_units = _remaining_units_at(asset, component, interval_start, changes)
            produced_before = (
                AssetProduction.objects.filter(
                    asset=asset, component=component, production_date__lt=interval_start
                ).aggregate(total=Sum("units"))["total"]
                or ZERO
            )
            total_units = remaining_units + Decimal(str(produced_before))
            per_unit = (Decimal(str(cost_at_start)) - original_salvage) / total_units if total_units > 0 else ZERO
        else:
            per_unit = ZERO

    # أحداث داخل الفترة: تعديل القيمة (اضمحلال/إعادة تقييم/عكس) وتغيير
    # التقدير كلاهما يسري من يومه، فالمقطع السابق ينتهي اليوم السابق له.
    # كان تعديل القيمة يسري بعد يومه فيُهلَك يوم الحدث بالمعدل القديم.
    inside = []
    for e in events:
        if interval_start <= e["date"] <= interval_end:
            inside.append((e["date"], 0, e))
    for c in changes:
        if interval_start <= c.effective_date <= interval_end:
            inside.append((c.effective_date, 1, c))
    inside.sort(key=lambda item: (item[0], item[1]))

    total = ZERO
    cursor = interval_start
    event_idx = 0
    while cursor <= interval_end:
        # طبّق تغيير تقدير ساريًا عند المؤشر قبل حساب المقطع.
        while event_idx < len(inside) and inside[event_idx][1] == 1 and inside[event_idx][0] <= cursor:
            change = inside[event_idx][2]
            salvage = Decimal(str(change.new_salvage_value))
            declining_denominator = _elapsed_months_between(start, change.effective_date) + Decimal(
                str(change.new_remaining_life_months)
            )
            # القيمة الدفترية الجارية عند السريان (لا اللقطة وحدها إن
            # سبقها تعديل قيمة في الفترة نفسها) أساس المعدل الجديد.
            monthly, per_unit = rates_at(book_value, change.effective_date, salvage)
            event_idx += 1
        # تعديل قيمة يقع يومه في بداية اليوم: يُطبَّق قبل احتساب المقطع
        # فيُهلَك يوم الحدث بالمعدل الجديد لا القديم.
        while (
            event_idx < len(inside)
            and inside[event_idx][1] == 0
            and inside[event_idx][0] <= cursor
            and inside[event_idx][2].get("source") != "capitalization"
        ):
            event = inside[event_idx][2]
            book_value = event["target"] if event["target"] is not None else book_value + event["delta"]
            salvage = _salvage_at(asset, component, event["date"], changes)
            monthly, per_unit = rates_at(book_value, event["date"], salvage)
            event_idx += 1
        month_end = date(cursor.year, cursor.month, calendar.monthrange(cursor.year, cursor.month)[1])
        seg_end = min(month_end, interval_end)
        if event_idx < len(inside):
            next_date, next_kind, _obj = inside[event_idx]
            takes_effect_same_day = next_kind == 1 or _obj.get("source") != "capitalization"
            boundary = next_date - timedelta(days=1) if takes_effect_same_day else next_date
            seg_end = min(seg_end, boundary)
        if seg_end >= cursor:
            days_in_month = calendar.monthrange(cursor.year, cursor.month)[1]
            days = (seg_end - cursor).days + 1
            chargeable = max(ZERO, book_value - salvage)
            if method == Asset.Method.UNITS_OF_PRODUCTION:
                units = (
                    AssetProduction.objects.filter(
                        asset=asset,
                        component=component,
                        production_date__gte=cursor,
                        production_date__lte=seg_end,
                    ).aggregate(total=Sum("units"))["total"]
                    or ZERO
                )
                charge = per_unit * Decimal(str(units))
            elif method == Asset.Method.DECLINING_BALANCE:
                rate = _declining_rate_at(asset, component, cursor)
                declining = book_value * rate / declining_denominator * Decimal(days) / Decimal(days_in_month)
                # تحويل للقسط الثابت متى صار أكبر من المتناقص (AST-7): القاعدة
                # المتعارف عليها في المتناقص المضاعف. بلا التحويل يبقى القسط
                # صغيرًا طوال العمر ثم يبتلعه المتبقي كله في الشهر الأخير
                # (2,799 شهريًا ثم 81,185 في ديسمبر). التحويل دائم طبيعيًا لأن
                # القسط الثابت يرتفع كل شهر بنقص الأشهر المتبقية، فلا يعود
                # المتناقص أكبر بعد نقطة التقاطع.
                remaining_months = _remaining_months_at(asset, component, start, life, cursor, changes)
                straight = (
                    (chargeable / remaining_months) * Decimal(days) / Decimal(days_in_month)
                    if remaining_months > 0
                    else declining
                )
                charge = max(declining, straight)
            else:
                charge = monthly * Decimal(days) / Decimal(days_in_month)
            if method != Asset.Method.UNITS_OF_PRODUCTION and _closes_useful_life(
                asset, component, start, life, seg_end, changes
            ):
                # تسوية الشهر الأخير: المتبقي فوق التخريدية كله، لا القسط المقرَّب.
                charge = chargeable
            charge = _q(min(charge, chargeable))
            total += charge
            book_value -= charge
            cursor = seg_end + timedelta(days=1)
        # تعديلات قيمة وقع يومها داخل المقطع المنتهي: طبّق أثرها
        # وأعد اشتقاق المعدل على القيمة الجديدة والمتبقي الساري.
        while event_idx < len(inside) and inside[event_idx][1] == 0 and inside[event_idx][0] < cursor:
            event = inside[event_idx][2]
            book_value = event["target"] if event["target"] is not None else book_value + event["delta"]
            salvage = _salvage_at(asset, component, event["date"], changes)
            monthly, per_unit = rates_at(book_value, event["date"], salvage)
            event_idx += 1
        if seg_end < cursor - timedelta(days=1):
            break
    # تسوية نهاية العمر: تقريب الأقساط الشهرية يترك كسورًا، وتعديل قيمة في
    # منتصف الشهر الأخير يقسم الشهر فلا يلتقط المقطع الأخير الباقي. إذا
    # انقضى العمر عند نهاية الفترة، يُضمّ المتبقي فوق التخريدية كله، فتنتهي
    # القيمة الدفترية على التخريدية بالضبط لا فوقها.
    # وحدات الإنتاج مستثناة (بند ٤٥ في إعادة فحص ٢٤ ديسمبر): إهلاكها
    # بالإنتاج الفعلي لا بالزمن، فانقضاء العمر الزمني لا يمسح متبقيًا لم
    # تُنتجه. كان هذا السطر يهلّك المتبقي كله في الشهر الذي ينتهي فيه العمر
    # — أصل 50,000 أنتج 30,000 ظهر مجمعه 50,000 وربح التخلص 25,000 بدل 5,000.
    if (
        asset.depreciation_method != Asset.Method.UNITS_OF_PRODUCTION
        and _remaining_months_at(asset, component, start, life, interval_end, changes) <= 0
    ):
        residual = _q(max(ZERO, book_value - salvage))
        if residual > 0:
            total += residual
    return total


def _unit_due(asset: Asset, component, up_to):
    """القسط المستحق لوحدة حتى تاريخ ما، من آخر قسط مرحّل حتى ذلك التاريخ.

    يغطي الفترات الفائتة كلها، وبمعدل معدَّل بعد أي اضمحلال/إعادة
    تقييم/عكس اضمحلال (القيمة الدفترية الجديدة على العمر المتبقي).
    """
    _cost, _salvage, _life, start = _unit_params(asset, component)
    if up_to < start:
        return ZERO
    last_date = _last_depreciation_date(asset, component, up_to)
    if up_to <= last_date:
        return ZERO
    return _depreciation_charge(asset, component, last_date + timedelta(days=1), up_to)


def _post_depreciation(asset: Asset, items, entry_date, description, user, *, is_partial):
    """ترحيل قيد إهلاك مجمّع لوحدة/وحدات + إنشاء سطور الإهلاك.

    items: قائمة (component أو None، المبلغ، period_date).
    """
    total = sum((amount for _c, amount, _d in items), ZERO)
    if total <= 0:
        return None, ZERO
    entry = post_journal(
        company=asset.company,
        entry_date=entry_date,
        description=description,
        lines=[
            {"account": asset.depreciation_expense_account, "debit": total, "credit": ZERO},
            {"account": asset.accumulated_depreciation_account, "debit": ZERO, "credit": total},
        ],
        source_type="asset_depreciation",
        source_id=str(asset.pk),
        created_by=user,
        branch=asset.branch,
    )
    for component, amount, period_date in items:
        # إعادة ترحيل فترة عُكس قيدها: سطر القسط القديم غير فعّال
        # ويصطدم بالقيد الفريد للوحدة/الفترة، فيُستبدل بالسطر الجديد
        # (القيد الأصلي وقيد عكسه باقيان في دفتر اليومية للتاريخ).
        AssetDepreciation.objects.filter(
            asset=asset,
            component=component,
            period_date=period_date,
            is_partial=is_partial,
        ).exclude(journal_entry__status="POSTED").delete()
        AssetDepreciation.objects.create(
            asset=asset,
            component=component,
            period_date=period_date,
            amount=amount,
            is_partial=is_partial,
            journal_entry=entry,
        )
    log_action(
        user=user,
        company=asset.company,
        action="post",
        resource_type="asset",
        object_id=asset.pk,
        branch=asset.branch,
        label=f"{asset.code} — {asset.name_ar} (إهلاك)",
        details={"amount": str(total), "description": description},
    )
    return entry, total


def _reverse_installments_after(asset, up_to_date, user=None):
    """عكس أقساط مرحّلة تغطي أيامًا بعد تاريخ حدث (استبعاد/استبدال).

    قسط شهري رُحّل للشهر نفسه يغطي أيامًا بعد تاريخ الاستبعاد، فيمنع
    فحص «لا إهلاك بتاريخ لاحق» احتساب المستحق حتى تاريخ الحدث —
    فيتعطّل الاستبعاد بتاريخ حدوثه. هنا يُعكس قيد القسط كاملًا (وأي
    قسط لشهر لاحق)، ثم يعيد ``post_partial_depreciation`` احتساب
    المستحق حتى التاريخ من آخر قسط فعّال قبله، فلا يبقى في السجل
    إلا الأيام المستحقة فعلًا.
    """
    later = (
        AssetDepreciation.objects.filter(asset=asset, period_date__gt=up_to_date, journal_entry__isnull=False)
        .select_related("journal_entry")
        .order_by("period_date")
    )
    entries = {}
    for dep in later:
        entry = dep.journal_entry
        if entry is None or entry.status != "POSTED":
            continue
        entries[entry.pk] = entry
    for entry in entries.values():
        # العكس بتاريخ القسط نفسه لا بيوم التنفيذ: القسط القديم وشطبه
        # وإعادة ترحيله كلها في شهرها التاريخي، فيظهر مصروف الشهر
        # الصحيح (‏1052.63) لا القديم + الجديد (‏3052.63) في الشهر
        # التاريخي وعكس معلّق في شهر التنفيذ (AST-5).
        reverse_journal(entry, created_by=user, entry_date=entry.entry_date)
    if entries:
        # القيد المجمّع يحمل إهلاك كل وحدات الأصل في الشهر: عكسه لأجل وحدة
        # واحدة كان يمحو نصيب بقية الوحدات حتى إعادة تشغيل يدوية، فيظهر
        # الأصل بلا إهلاك عن أيام عملها. تُرحَّل المستحقات لكل الوحدات
        # حتى تاريخ الحدث مرة أخرى.
        post_partial_depreciation(asset, up_to_date, user=user)
    return len(entries)


def _check_no_later_depreciation(asset: Asset, component, up_to):
    if _effective_depreciations().filter(asset=asset, component=component, period_date__gt=up_to).exists():
        raise ValueError("توجد أقساط إهلاك بتاريخ لاحق؛ لا يمكن احتساب إهلاك بتاريخ أسبق.")


def _assets_with_started_unit(company, up_to, branch=None):
    """أصول نشطة مقتناة بدأت وحدة إهلاك واحدة على الأقل فيها حتى التاريخ.

    الأهلية على مستوى الوحدة لا الأصل الرئيسي: مكوّن يبدأ في أبريل
    على أصل يبدأ إهلاكه الرئيسي في يوليو يجب أن يظهر في تشغيل
    أبريل–يونيو وفي فحص المستحقات، لا أن يُرحَّل متراكمه دفعة في
    يوليو. مكوّن بلا تاريخ خاص يرث تاريخ الأصل (units()).
    """
    assets = Asset.objects.filter(
        company=company,
        status=Asset.Status.ACTIVE,
        acquisition_journal__isnull=False,
    ).filter(
        Q(depreciation_start_date__lte=up_to)
        | Q(
            components__status=AssetComponent.Status.ACTIVE,
            components__depreciation_start_date__lte=up_to,
        )
    )
    if branch is not None:
        # مستخدم محدود بفرع يشغّل إهلاك فرعه وحده — لا يهلك أصول غيره.
        assets = assets.filter(branch=branch)
    return assets.distinct().order_by("code")


@transaction.atomic
def post_partial_depreciation(asset: Asset, up_to_date, user=None, component=None):
    """القسط الجزئي حتى تاريخ حدث (استبعاد/استبدال) — يُرحَّل دائمًا إن استحق
    شيء، حتى لو رُحّل قسط شهري كامل في الشهر نفسه: الحساب يبدأ من آخر
    قسط مرحّل (بما فيه جزئي سابق في الشهر نفسه)، فالاستبعاد الثاني في
    الشهر نفسه يرحّل جزئيه الخاص بالأيام المتبقية.
    """
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if not asset.is_acquired:
        raise ValueError("الأصل لم يُقتنَ بعد — لا إهلاك قبل الاقتناء.")
    if asset.status != Asset.Status.ACTIVE:
        raise ValueError("الأصل مستبعد — لا إهلاك بعد الاستبعاد.")
    up_to_date = _as_date(up_to_date, "تاريخ الإهلاك الجزئي")
    # لا بوابة بتاريخ الأصل الرئيسي: مكوّن بدأ قبله يستحق جزئيه،
    # و_unit_due يعيد صفرًا لكل وحدة لم تبدأ بعد بتاريخها الخاص.
    units = []
    if component is not None:
        if component.asset_id != asset.pk:
            raise ValueError("المكوّن لا يتبع هذا الأصل.")
        if component.status != AssetComponent.Status.ACTIVE:
            raise ValueError("المكوّن غير نشط.")
        units = [(component,)]
    else:
        units = [(c,) for c, *_ in asset.units()]
    items = []
    for (comp,) in units:
        _check_no_later_depreciation(asset, comp, up_to_date)
        amount = _unit_due(asset, comp, up_to_date)
        if amount > 0:
            items.append((comp, amount, up_to_date))
    if not items:
        return None, ZERO
    return _post_depreciation(
        asset, items, up_to_date, f"إهلاك جزئي حتى {up_to_date} — {asset.name_ar}", user, is_partial=True
    )


# نطاق معقول لسنة تشغيل الإهلاك — يمنع ترحيل أقساط لسنة 0 أو 9999.
DEPRECIATION_MIN_YEAR = 1900
DEPRECIATION_MAX_YEAR = 2100


@transaction.atomic
def run_monthly_depreciation(company, year, month, user=None, branch=None):
    """تشغيل الإهلاك الشهري لكل أصول الشركة النشطة المقتناة.

    قيد واحد لكل أصل (مصروف الإهلاك / مجمع الإهلاك) يجمع وحداته، وسطر
    إهلاك لكل وحدة بتاريخ آخر يوم في الشهر. إعادة التشغيل للشهر نفسه
    آمنة: الوحدات المرحّلة تُتخطّى، والأصول المقتناة حديثًا تُلحق فقط.
    """
    if not (DEPRECIATION_MIN_YEAR <= year <= DEPRECIATION_MAX_YEAR):
        raise ValueError(f"السنة يجب أن تكون بين {DEPRECIATION_MIN_YEAR} و {DEPRECIATION_MAX_YEAR}.")
    if not (1 <= month <= 12):
        raise ValueError("الشهر يجب أن يكون بين 1 و 12.")
    # شهر لم يبدأ بعد ليس مصروفًا وقع: تشغيله اليوم يقيّد مصروفًا ومجمع
    # إهلاك لشهور لم تقع، فيتأثر إقفال الفترة الحالية وتقاريرها (16/12 بند 4/4).
    if date(year, month, 1) > clock_today():
        raise ValueError(f"لا يمكن تشغيل إهلاك {year}-{month:02d} قبل بداية الشهر — الشهر المستقبلي يُشغَّل في وقته.")
    month_end = date(year, month, calendar.monthrange(year, month)[1])
    # ولا الشهر الحالي قبل نهايته: قسط الشهر مصروف شهر كامل، وتشغيله في
    # منتصفه يقيّد قيدًا بتاريخ مستقبلي (آخر الشهر) قبل أن يستحق.
    if month_end > clock_today():
        raise ValueError(
            f"إهلاك {year}-{month:02d} لم يستحق بعد — الشهر الحالي يُهلَك بعد آخر يوم فيه ({month_end:%Y-%m-%d})."
        )
    assets = _assets_with_started_unit(company, month_end, branch=branch)
    posted, skipped, errors = [], [], []
    total_amount = ZERO
    for asset in assets:
        try:
            with transaction.atomic():
                locked = Asset.objects.select_for_update().get(pk=asset.pk)
                items = []
                run_units = []
                for component, _cost, _salv, _life, _start in locked.units():
                    if _start > month_end:
                        continue
                    run_units.append(component)
                    # قسط كامل مرحّل لهذه الوحدة في هذا الشهر؟ تُتخطّى.
                    if (
                        _effective_depreciations()
                        .filter(
                            asset=locked,
                            component=component,
                            is_partial=False,
                            period_date__year=year,
                            period_date__month=month,
                        )
                        .exists()
                    ):
                        continue
                    amount = _unit_due(locked, component, month_end)
                    if amount > 0:
                        items.append((component, amount, month_end))
                if locked.depreciation_method == Asset.Method.UNITS_OF_PRODUCTION:
                    # علامة الفترة حتى عند صفر الإنتاج: الفترة رُحّلت
                    # فلا يقبل إنتاجًا رجعيًا يضيع خارج الإهلاك.
                    for component in run_units:
                        AssetDepreciationRun.objects.get_or_create(
                            asset=locked,
                            component=component,
                            period_date=month_end,
                            defaults={"created_by": user},
                        )
                if not items:
                    skipped.append({"asset": locked.code, "name": locked.name_ar, "reason": "لا قسط مستحق"})
                    continue
                entry, amount = _post_depreciation(
                    locked,
                    items,
                    month_end,
                    f"إهلاك الأصل {locked.name_ar} — {year}-{month:02d}",
                    user,
                    is_partial=False,
                )
                posted.append(
                    {
                        "asset": locked.code,
                        "name": locked.name_ar,
                        "amount": str(amount),
                        "journal": entry.number if entry else None,
                    }
                )
                total_amount += amount
        except ValueError as exc:
            errors.append({"asset": asset.code, "error": str(exc)})
    # حدث واحد للتشغيل: من شغّل إهلاك الشهر وبأي إجمالي، مع أثر كل أصل
    # في حدثه المستقل داخل _post_depreciation.
    log_action(
        user=user,
        company=company,
        action="post",
        resource_type="depreciation_run",
        object_id=None,
        label=f"إهلاك {year}-{month:02d}",
        details={
            "year": year,
            "month": month,
            "assets_posted": len(posted),
            "assets_skipped": len(skipped),
            "total_amount": str(total_amount),
            "errors": errors,
        },
    )
    return {
        "year": year,
        "month": month,
        "period_end": str(month_end),
        "assets_posted": len(posted),
        "assets_skipped": len(skipped),
        "total_amount": str(total_amount),
        "posted": posted,
        "skipped": skipped,
        "errors": errors,
    }


def due_depreciation(company, up_to):
    """الإهلاك المستحق غير المرحّل حتى تاريخ ما، لكل وحدة على حدة (قراءة فقط).

    نفس أهلية التشغيل الشهري بالضبط حتى يكون كل مستحق هنا قابلًا
    للتسوية بتشغيل الإهلاك: أصل نشط مقتنًى بدأ إهلاكه، ووحدة (جزء
    أساسي أو مكوّن نشط) بدأت حتى التاريخ. المستبعد وغير المقتنى
    والذي لم يدخل الخدمة بعد لا يظهر، والمُهلَك بالكامل مستحقه صفر
    فلا يظهر. المبلغ هو `_unit_due` نفسه الذي يرحّله التشغيل الشهري
    (يشمل الشهور الفائتة كلها مسقوفًا بالمتبقي القابل للإهلاك).
    إعداد مكسور يمنع الحساب (معدل متناقص/وحدات إنتاج صفر) لا يُقرأ
    «لا مستحق»: يظهر صف بخطئه ومبلغه None — كما يفشل تشغيله الشهري.
    """
    up_to = _as_date(up_to, "تاريخ فحص الإهلاك المستحق")
    assets = _assets_with_started_unit(company, up_to)
    rows = []
    for asset in assets:
        for component, _cost, _salv, _life, start in asset.units():
            if start > up_to:
                continue
            row = {
                "asset_code": asset.code,
                "asset_name": asset.name_ar,
                "component_code": component.code if component else None,
                "component_name": component.name_ar if component else None,
                "amount": None,
                "error": None,
            }
            try:
                amount = _unit_due(asset, component, up_to)
            except ValueError as exc:
                # التشغيل الشهري يوقف الأصل كله عند أول خطأ — صف واحد يكفي.
                rows.append({**row, "error": str(exc)})
                break
            if amount > 0:
                rows.append({**row, "amount": amount})
    return rows


@transaction.atomic
def change_asset_estimate(
    asset,
    *,
    effective_date,
    reason,
    component=None,
    new_salvage_value=None,
    new_remaining_life_months=None,
    new_declining_rate=None,
    new_remaining_units=None,
    user=None,
):
    """تسجيل تغيير تقدير إهلاك مؤرخ — الطريق الوحيد بعد الاقتناء.

    التخريدية/العمر المتبقي/معدل المتناقص/الوحدات المتبقية لا
    تُعدَّل مباشرة على الأصل أو المكوّن بعد الاقتناء (المسلسلات
    ترفضها)؛ هنا يُسجَّل حدث بتاريخ سريان وسبب إلزامي ولقطة
    قديم/جديد وقيمة دفترية وقسط قبل/بعد، ويُحدَّث السجل الحالي
    بالتقييم الجديد. الأثر مستقبلي فقط: تاريخ السريان يجب أن
    يلي آخر قسط مرحّل للوحدة، فلا يُعاد حساب فترة مرحّلة،
    والإهلاك من السريان = (القيمة الدفترية عند السريان −
    التخريدية الجديدة) على العمر/الوحدات المتبقية الجديدة.
    لا قيد محاسبي للحدث بذاته.
    """
    import math

    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if not asset.is_acquired:
        raise ValueError("الأصل لم يُقتنَ بعد — عدّل التقديرات مباشرة قبل الاقتناء.")
    if asset.status != Asset.Status.ACTIVE:
        raise ValueError("الأصل مستبعد — لا تغيير تقدير بعد الاستبعاد.")
    if component is not None:
        component = AssetComponent.objects.select_for_update().get(pk=component.pk)
        if component.asset_id != asset.pk:
            raise ValueError("المكوّن لا يتبع هذا الأصل.")
        if component.status != AssetComponent.Status.ACTIVE:
            raise ValueError("المكوّن غير نشط.")
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("سبب تغيير التقدير إلزامي للتدقيق.")
    effective_date = _as_date(effective_date, "تاريخ سريان تغيير التقدير")
    cost, old_salvage, life, start = _unit_params(asset, component)
    cost, old_salvage = Decimal(str(cost)), Decimal(str(old_salvage))
    if effective_date < asset.acquisition_date or effective_date < start:
        raise ValueError("تاريخ السريان يسبق اقتناء الأصل/بداية إهلاك الوحدة.")
    last_posted = (
        _effective_depreciations().filter(asset=asset, component=component).order_by("-period_date", "-id").first()
    )
    if last_posted and effective_date <= last_posted.period_date:
        raise ValueError(
            "تاريخ السريان يجب أن يلي آخر قسط إهلاك مرحّل "
            f"({last_posted.period_date}) — تغيير التقدير مستقبلي فقط ولا يعيد حساب فترة مرحّلة."
        )
    changes = _estimate_changes(asset, component)
    if changes and effective_date <= changes[-1].effective_date:
        raise ValueError("تاريخ السريان يجب أن يلي آخر تغيير تقدير مسجل لهذه الوحدة.")
    if new_declining_rate is not None and component is not None:
        raise ValueError("معدل الإهلاك المتناقص على مستوى الأصل — سجّله على الجزء الأساسي.")
    if new_declining_rate is not None and asset.depreciation_method != Asset.Method.DECLINING_BALANCE:
        raise ValueError("معدل المتناقص يخص أصول القسط المتناقص فقط.")
    if new_remaining_units is not None and asset.depreciation_method != Asset.Method.UNITS_OF_PRODUCTION:
        raise ValueError("الوحدات المتبقية تخص أصول وحدات الإنتاج فقط.")

    def parse(value, label):
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError(f"أدخل {label} صحيحًا.") from None

    # القيمة الدفترية عند السريان: التاريخية قبله ناقص الإهلاك
    # المستحق غير المرحّل حتى اليوم السابق للسريان.
    hist_cost, _hist_salvage, hist_accumulated, hist_book = _historical_unit_value(
        asset, component, effective_date - timedelta(days=1)
    )
    due_before = _unit_due(asset, component, effective_date - timedelta(days=1))
    book_at = _q(Decimal(str(hist_book)) - due_before)
    accumulated_at = _q(Decimal(str(hist_cost)) - book_at)

    if changes:
        old_remaining = _remaining_months_at(asset, component, start, life, effective_date, changes)
    else:
        # أول تغيير تقدير: نفس دالة العمر المتبقي ونفس قاعدة الشهور
        # الصحيحة. الحساب المباشر هنا كان بلا حارس اليوم (شهر كامل منقضي
        # يظهر 14.4667 إن كان يوم السريان قبل يوم الاقتناء) وبلا تقريب،
        # فيخرج المستند بقسط قديم يخالف قسط الدفتر لنفس الشهر.
        old_remaining = _whole_months(_remaining_life_months(start, life, effective_date))
    old_remaining = old_remaining.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    new_salvage = old_salvage if new_salvage_value is None else _q(parse(new_salvage_value, "القيمة التخريدية"))
    new_remaining = (
        old_remaining
        if new_remaining_life_months is None
        else parse(new_remaining_life_months, "العمر المتبقي").quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    )
    if new_salvage < 0 or new_salvage > cost:
        raise ValueError("القيمة التخريدية يجب أن تكون بين صفر وتكلفة الوحدة.")
    if new_salvage > book_at:
        raise ValueError("القيمة التخريدية لا يمكن أن تتجاوز القيمة الدفترية عند تاريخ السريان.")
    if new_remaining <= 0:
        raise ValueError("العمر المتبقي الجديد يجب أن يكون أكبر من صفر.")
    old_rate = (
        _declining_rate_at(asset, component, effective_date) * Decimal("100")
        if asset.depreciation_method == Asset.Method.DECLINING_BALANCE
        else None
    )
    new_rate = old_rate
    if new_declining_rate is not None:
        new_rate = parse(new_declining_rate, "معدل الإهلاك المتناقص")
        if new_rate <= 0:
            raise ValueError("معدل الإهلاك المتناقص يجب أن يكون أكبر من صفر.")
    old_units = new_units = None
    if asset.depreciation_method == Asset.Method.UNITS_OF_PRODUCTION:
        old_units = max(ZERO, _remaining_units_at(asset, component, effective_date, changes))
        new_units = old_units if new_remaining_units is None else parse(new_remaining_units, "الوحدات المتبقية")
        if new_units <= 0:
            raise ValueError("الوحدات المتبقية الجديدة يجب أن تكون أكبر من صفر.")
    if (
        new_salvage == old_salvage
        and new_remaining == old_remaining
        and new_rate == old_rate
        and new_units == old_units
    ):
        raise ValueError("لا تغيير فعلي في التقدير — عدّل قيمة واحدة على الأقل.")

    def monthly_for(salvage_value, remaining, rate, units):
        base = max(ZERO, book_at - salvage_value)
        if asset.depreciation_method == Asset.Method.UNITS_OF_PRODUCTION:
            return _q(base / units) if units and units > 0 else ZERO
        if asset.depreciation_method == Asset.Method.DECLINING_BALANCE:
            denominator = _elapsed_whole_months(start, effective_date) + remaining
            if denominator <= 0:
                denominator = Decimal(life)
            return _q(book_at * (rate / Decimal("100")) / denominator)
        return _q(base / remaining) if remaining > 0 else ZERO

    previous_monthly = monthly_for(old_salvage, old_remaining, old_rate, old_units)
    # «القسط السابق» في المستند لازم يطابق الدفتر: يُقرأ من آخر قسط مرحّل
    # فعليًا (غير جزئي) قبل تاريخ السريان بدل إعادة اشتقاقه من القيمة
    # الدفترية — الاشتقاق يعطي رقمًا يخالف ما شُحن فعلًا (‏2022.94 مقابل
    # 2000.00 في أصل اقتُنِي في نص الشهر)، والمحاسب يرى رقمين لنفس الشهر.
    if asset.depreciation_method != Asset.Method.UNITS_OF_PRODUCTION:
        posted = (
            AssetDepreciation.objects.filter(
                asset=asset, component=component, period_date__lt=effective_date, is_partial=False
            )
            .order_by("-period_date")
            .values_list("amount", flat=True)
            .first()
        )
        if posted is not None:
            previous_monthly = _q(posted)
    new_monthly = monthly_for(new_salvage, new_remaining, new_rate, new_units)

    record = AssetEstimateChange.objects.create(
        asset=asset,
        component=component,
        effective_date=effective_date,
        reason=reason,
        old_salvage_value=old_salvage,
        new_salvage_value=new_salvage,
        old_remaining_life_months=max(ZERO, old_remaining),
        new_remaining_life_months=new_remaining,
        old_declining_rate=old_rate,
        new_declining_rate=new_rate,
        old_remaining_units=old_units,
        new_remaining_units=new_units,
        book_value_at_effective=book_at,
        accumulated_at_effective=accumulated_at,
        previous_monthly_amount=previous_monthly,
        new_monthly_amount=new_monthly,
        created_by=user,
    )

    # سريان مستقبلي: الحدث مسجّل بتاريخه، والسجل الحالي يبقى على تقديره
    # القديم حتى تاريخ السريان — وإلا تغيّر إهلاك الشهور الحالية قبل أوانه.
    if effective_date > clock_today():
        log_action(
            user=user,
            company=asset.company,
            action="create",
            resource_type="asset_estimate_change",
            object_id=record.pk,
            label=f"{asset.code} — تغيير تقدير مؤجل من {effective_date}",
            details={"reason": reason, "effective_date": str(effective_date)},
        )
        return record

    # تحديث السجل الحالي بالتقييم الجديد: تُثبَّت تخريدية كل وحدة
    # كما هي موزعة الآن (فلا يعيد توزيعُ القصّ أثرَ التغيير)،
    # وتخريدية الأصل = مجموع وحداته.
    units = asset.units()
    total_salvage = ZERO
    for comp, _c, unit_salvage, _l, _s in units:
        unit_salvage = Decimal(str(unit_salvage))
        if (comp.pk if comp else None) == (component.pk if component else None):
            unit_salvage = new_salvage
        total_salvage += unit_salvage
        if comp is not None and comp.salvage_value != unit_salvage:
            comp.salvage_value = unit_salvage
            comp.save(update_fields=["salvage_value"])
    asset.salvage_value = total_salvage
    update_fields = ["salvage_value"]
    if new_remaining != old_remaining:
        revised_total_life = max(1, math.ceil(_elapsed_months_between(start, effective_date) + new_remaining))
        if component is not None:
            component.useful_life_months = revised_total_life
            component.save(update_fields=["useful_life_months"])
        else:
            asset.useful_life_months = revised_total_life
            update_fields.append("useful_life_months")
    if new_rate is not None and new_rate != old_rate:
        asset.declining_rate = new_rate
        update_fields.append("declining_rate")
    if new_units is not None and new_units != old_units:
        produced_before = (
            AssetProduction.objects.filter(
                asset=asset, component=component, production_date__lt=effective_date
            ).aggregate(total=Sum("units"))["total"]
            or ZERO
        )
        revised_total_units = Decimal(str(produced_before)) + new_units
        if component is not None:
            component.total_units = revised_total_units
            component.save(update_fields=["total_units"])
        else:
            asset.total_units = revised_total_units
            update_fields.append("total_units")
    asset.save(update_fields=update_fields)
    log_action(
        user=user,
        company=asset.company,
        action="update",
        resource_type="asset_estimate_change",
        object_id=record.pk,
        label=f"{asset.code} — تغيير تقدير إهلاك من {effective_date}",
        details={
            "reason": reason,
            "old_salvage_value": str(old_salvage),
            "new_salvage_value": str(new_salvage),
            "old_remaining_life_months": str(old_remaining),
            "new_remaining_life_months": str(new_remaining),
            "book_value_at_effective": str(book_at),
            "previous_monthly_amount": str(previous_monthly),
            "new_monthly_amount": str(new_monthly),
        },
    )
    return record


# ---------------------------------------------------------------- استبعاد
def _disposal_lines(asset: Asset, *, accumulated, cost, gain, loss, label, surplus=ZERO, excess=ZERO):
    """أسطر قيد الاستبعاد بلا سطر النقدية: مدين مجمع الإهلاك +
    مدين خسارة الاستبعاد (أو دائن ربحها) / دائن تكلفة الأصل.
    سطر النقدية (مدين حساب الخزينة) يضيفه post_treasury_transaction
    عند التحصيل، فيبقى القيد قيدًا واحدًا كما كان وتُطبَّق ضوابط
    الخزينة كلها.
    احتياطي إعادة تقييم الوحدة المستبعدة يُحوَّل داخل القيد نفسه
    من 3210 إلى الأرباح المرحلة 3200 (لا يمر بقائمة الدخل)،
    فيعود تلقائيًا عند عكس الاستبعاد ولا يبقى معلقًا بعد زوال الأصل."""
    lines = []
    if accumulated > 0:
        lines.append(
            {
                "account": asset.accumulated_depreciation_account,
                "debit": accumulated,
                "credit": ZERO,
                "description": f"إقفال مجمع إهلاك {label}",
            }
        )
    if loss > 0:
        lines.append(
            {
                "account": asset.disposal_loss_account,
                "debit": loss,
                "credit": ZERO,
                "description": f"خسارة استبعاد {label}",
            }
        )
    lines.append(
        {"account": asset.asset_account, "debit": ZERO, "credit": cost, "description": f"استبعاد تكلفة {label}"}
    )
    if excess > 0:
        # بند ٢٥: مجمع الوحدة زاد عن تكلفتها — إهلاك سابق أكثر من اللازم.
        # يُقفل المجمع كاملًا في القيد، ويُردّ الزائد إلى مصروف الإهلاك
        # نفسه (لا إلى ربح بيع يوهم بمتحصلات لم تحدث) فيبقى الحساب متوازنًا
        # ولا يبقى على 1410 رصيد بلا أصل يحمله بعد استبعاد كل الأصول.
        lines.append(
            {
                "account": asset.depreciation_expense_account,
                "debit": ZERO,
                "credit": excess,
                "description": f"رد إهلاك زائد عن تكلفة {label}",
            }
        )
    if gain > 0:
        lines.append(
            {
                "account": asset.disposal_gain_account,
                "debit": ZERO,
                "credit": gain,
                "description": f"ربح استبعاد {label}",
            }
        )
    if surplus > 0:
        lines.append(
            {
                "account": get_or_create_account(asset.company, ACCT_REVALUATION_SURPLUS),
                "debit": surplus,
                "credit": ZERO,
                "description": f"تحويل احتياطي إعادة تقييم {label} للأرباح المرحلة",
            }
        )
        lines.append(
            {
                "account": retained_earnings_account(asset.company),
                "debit": ZERO,
                "credit": surplus,
                "description": f"احتياطي إعادة تقييم محوّل {label}",
            }
        )
    return lines


def _record_treasury_receipt(
    asset: Asset,
    treasury_account,
    amount,
    event_date,
    description,
    user,
    *,
    counterpart_lines,
    journal_source_type,
    journal_source_id,
):
    """قبض خزينة عبر post_treasury_transaction بأسطر مقابلة جاهزة.

    الأسطر المقابلة من قيد المستند نفسه (استبعاد/تحصيل تعويض)،
    فيبقى القيد واحدًا ويتولى post_treasury_transaction سطر النقدية
    وفحص الحساب النشط وبوابة الاعتماد وتحديث الرصيد تحت قفل الحساب.
    """
    return post_treasury_transaction(
        company=asset.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=amount,
        transaction_date=event_date,
        description=description,
        counterpart_lines=counterpart_lines,
        created_by=user,
        branch=asset.branch,
        journal_source_type=journal_source_type,
        journal_source_id=journal_source_id,
    )


@transaction.atomic
def dispose_asset(asset: Asset, disposal_date, proceeds, treasury_account_id=None, user=None) -> AssetDisposal:
    """استبعاد الأصل كله: قسط جزئي حتى التاريخ أولًا (دائمًا إن استحق)،
    ثم قيد الاستبعاد بربح/خسارة، ثم إغلاق الأصل ومكوناته."""
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.status != Asset.Status.ACTIVE or not asset.is_acquired:
        raise ValueError("الأصل غير نشط أو لم يُقتنَ بعد.")
    disposal_date = _as_date(disposal_date, "تاريخ الاستبعاد")
    # فحص finiteness قبل المقارنة: NaN يفجّر `< 0` بـInvalidOperation (500)،
    # وInfinity يمرّ إلى القيد.
    try:
        proceeds = Decimal(str(proceeds if proceeds is not None else "0").strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("مبلغ البيع غير صحيح.") from None
    if not proceeds.is_finite():
        raise ValueError("مبلغ البيع غير صحيح.")
    proceeds = _q(proceeds)
    if proceeds < 0:
        raise ValueError("متحصلات البيع لا يمكن أن تكون سالبة.")
    # بوابة على أبكر وحدة بدأت، لا الرئيسي وحده: مكوّن بدأ قبل
    # الرئيسي يجعل الاستبعاد بعد بدايته مشروعًا وجزئيه مستحقًا.
    earliest_start = min((start for *_rest, start in asset.units()), default=asset.depreciation_start_date)
    if disposal_date < earliest_start:
        raise ValueError("تاريخ الاستبعاد يسبق بداية الإهلاك.")
    # استبعاد بتاريخ مستقبلي كان يُرحّل إهلاكًا جزئيًا وقيد بيع ويغلق الأصل
    # اليوم كله: حدث لم يقع بعد يقلب قيمة دفترية وأرباحًا وخسائر الآن.
    disposal_date = assert_not_future(disposal_date, label="تاريخ الاستبعاد", today=clock_today())
    # قسط الشهر نفسه (أو شهر لاحق) رُحّل كاملًا: يُعكس أولًا حتى يُحتسب
    # المستحق حتى تاريخ الاستبعاد بدقة.
    _reverse_installments_after(asset, disposal_date, user=user)
    for component, *_ in asset.units():
        _check_no_later_depreciation(asset, component, disposal_date)
    treasury_account = None
    if proceeds > 0:
        treasury_account = _treasury_account_or_raise(asset.company, treasury_account_id)
    # القسط الجزئي حتى تاريخ الاستبعاد — حتى لو رُحّل قسط الشهر نفسه.
    post_partial_depreciation(asset, disposal_date, user=user)
    # بند ٢٥: قيد الاستبعاد آخر فرصة لإقفال مجمع الوحدة في دفتر الأستاذ.
    # قصّ المجمع عند (التكلفة − التخريدية) كان يترك ما زاد عنه معلقًا على
    # 1410 بلا أصل يحمله: بعد استبعاد كل الأصول صار 1400 صفرًا و1410
    # −1,256.19، ومطابقة السجل تقرأ سجل 0 مقابل دفتر 1,256.19.
    # الآن يُقفل المجمع المسجَّل كاملًا، والزائد عن التكلفة يُردّ لمصروف
    # الإهلاك (إهلاك زائد سابق) فلا يُنسب إلى نتيجة البيع.
    accumulated = asset.accumulated_depreciation
    excess = max(ZERO, accumulated - asset.original_cost)
    nbv = max(ZERO, asset.original_cost - accumulated)
    gain = max(ZERO, proceeds - nbv)
    loss = max(ZERO, nbv - proceeds)
    lines = _disposal_lines(
        asset,
        accumulated=accumulated,
        cost=asset.original_cost,
        gain=gain,
        loss=loss,
        label=f"الأصل {asset.name_ar}",
        excess=excess,
        surplus=sum(
            (
                _revaluation_surplus(asset, comp)
                for comp in [None, *asset.components.filter(status=AssetComponent.Status.ACTIVE)]
            ),
            ZERO,
        ),
    )
    if proceeds > 0:
        entry = _record_treasury_receipt(
            asset,
            treasury_account,
            proceeds,
            disposal_date,
            f"استبعاد الأصل {asset.name_ar}",
            user,
            counterpart_lines=lines,
            journal_source_type="asset_disposal",
            journal_source_id=str(asset.pk),
        ).journal_entry
    else:
        entry = post_journal(
            company=asset.company,
            entry_date=disposal_date,
            description=f"استبعاد الأصل {asset.name_ar}",
            lines=lines,
            source_type="asset_disposal",
            source_id=str(asset.pk),
            created_by=user,
            branch=asset.branch,
        )
    disposal = AssetDisposal.objects.create(
        asset=asset,
        component=None,
        disposal_date=disposal_date,
        proceeds=proceeds,
        treasury_account=treasury_account,
        accumulated_depreciation=accumulated,
        net_book_value=nbv,
        gain=gain,
        loss=loss,
        journal_entry=entry,
        created_by=user,
    )
    asset.components.filter(status=AssetComponent.Status.ACTIVE).update(
        status=AssetComponent.Status.DISPOSED, disposed_at=disposal_date
    )
    asset.status = Asset.Status.DISPOSED
    asset.disposed_at = disposal_date
    asset.disposal_proceeds = proceeds
    asset.disposal_journal = entry
    asset.save(update_fields=["status", "disposed_at", "disposal_proceeds", "disposal_journal"])
    log_action(
        user=user,
        company=asset.company,
        action="post",
        resource_type="asset",
        object_id=asset.pk,
        branch=asset.branch,
        label=f"{asset.code} — {asset.name_ar} (استبعاد)",
        details={"proceeds": str(proceeds), "gain": str(gain), "loss": str(loss)},
    )
    return disposal


@transaction.atomic
def dispose_component(
    asset: Asset, component: AssetComponent, disposal_date, proceeds, treasury_account_id=None, user=None
) -> AssetDisposal:
    """استبعاد مكوّن واحد: جزئيه حتى التاريخ أولًا، ثم قيد تقاعد المكوّن
    (مجمعه + ربح/خسارة مقابل تكلفته)، ثم تحديث تكلفة الأصل الإجمالية."""
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    component = AssetComponent.objects.select_for_update().get(pk=component.pk)
    if asset.status != Asset.Status.ACTIVE or not asset.is_acquired:
        raise ValueError("الأصل غير نشط أو لم يُقتنَ بعد.")
    if component.asset_id != asset.pk:
        raise ValueError("المكوّن لا يتبع هذا الأصل.")
    if component.status != AssetComponent.Status.ACTIVE:
        raise ValueError("المكوّن غير نشط.")
    disposal_date = _as_date(disposal_date, "تاريخ الاستبعاد")
    # استبعاد بتاريخ مستقبلي كان يجزّئ الإهلاك ويرحّل قيد بيع ويغلق المكوّن
    # الآن: حدث لم يقع بعد يقلب قيمة دفترية وأرباحًا وخسائر اليوم. نفس
    # حارس الاستبعاد الكامل — كان مفقودًا في مسار المكوّن وحده.
    disposal_date = assert_not_future(disposal_date, label="تاريخ الاستبعاد", today=clock_today())
    # فحص finiteness قبل المقارنة: NaN يفجّر `< 0` بـInvalidOperation (500)،
    # وInfinity يمرّ إلى القيد.
    try:
        proceeds = Decimal(str(proceeds if proceeds is not None else "0").strip())
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("مبلغ البيع غير صحيح.") from None
    if not proceeds.is_finite():
        raise ValueError("مبلغ البيع غير صحيح.")
    proceeds = _q(proceeds)
    if proceeds < 0:
        raise ValueError("متحصلات البيع لا يمكن أن تكون سالبة.")
    start = component.depreciation_start_date or asset.depreciation_start_date
    if disposal_date < start:
        raise ValueError("تاريخ الاستبعاد يسبق بداية إهلاك المكوّن.")
    _reverse_installments_after(asset, disposal_date, user=user)
    _check_no_later_depreciation(asset, component, disposal_date)
    treasury_account = None
    if proceeds > 0:
        treasury_account = _treasury_account_or_raise(asset.company, treasury_account_id)
    post_partial_depreciation(asset, disposal_date, user=user, component=component)
    # نفس قاعدة بند ٢٥ في مسار المكوّن: المجمع المسجَّل يُقفل كاملًا،
    # والزائد عن تكلفة المكوّن يُردّ لمصروف الإهلاك، فلا يبقى على 1410
    # رصيد لمكوّن استُبعد.
    accumulated = component.accumulated_depreciation
    excess = max(ZERO, accumulated - component.original_cost)
    nbv = max(ZERO, component.original_cost - accumulated)
    gain = max(ZERO, proceeds - nbv)
    loss = max(ZERO, nbv - proceeds)
    label = f"المكوّن {component.name_ar} من الأصل {asset.name_ar}"
    lines = _disposal_lines(
        asset,
        accumulated=accumulated,
        cost=component.original_cost,
        gain=gain,
        loss=loss,
        label=label,
        excess=excess,
        surplus=_revaluation_surplus(asset, component),
    )
    if proceeds > 0:
        entry = _record_treasury_receipt(
            asset,
            treasury_account,
            proceeds,
            disposal_date,
            f"استبعاد {label}",
            user,
            counterpart_lines=lines,
            journal_source_type="asset_disposal",
            journal_source_id=str(asset.pk),
        ).journal_entry
    else:
        entry = post_journal(
            company=asset.company,
            entry_date=disposal_date,
            description=f"استبعاد {label}",
            lines=lines,
            source_type="asset_disposal",
            source_id=str(asset.pk),
            created_by=user,
            branch=asset.branch,
        )
    disposal = AssetDisposal.objects.create(
        asset=asset,
        component=component,
        disposal_date=disposal_date,
        proceeds=proceeds,
        treasury_account=treasury_account,
        accumulated_depreciation=accumulated,
        net_book_value=nbv,
        gain=gain,
        loss=loss,
        journal_entry=entry,
        created_by=user,
    )
    component.status = AssetComponent.Status.DISPOSED
    component.disposed_at = disposal_date
    component.save(update_fields=["status", "disposed_at"])
    sync_asset_cost(asset)
    maybe_retire_empty_asset(asset)
    log_action(
        user=user,
        company=asset.company,
        action="create",
        resource_type="asset_disposal",
        object_id=disposal.pk,
        label=f"{asset.code} — {component.name_ar} (استبعاد مكوّن)",
        details={
            "asset": asset.pk,
            "component": component.pk,
            "disposal_date": str(disposal_date),
            "proceeds": str(proceeds),
            "accumulated_depreciation": str(accumulated),
            "net_book_value": str(nbv),
            "gain": str(gain),
            "loss": str(loss),
            "journal_entry": entry.number if entry is not None else None,
        },
    )
    return disposal


# ---------------------------------------------------------------- استبدال
@transaction.atomic
def replace_component(
    asset: Asset,
    old_component: AssetComponent,
    *,
    replacement_date,
    new_code,
    new_name,
    new_cost,
    new_life_months,
    new_salvage=ZERO,
    purchase_source,
    treasury_account_id=None,
    supplier=None,
    invoice_number=None,
    warranty=False,
    valuation_amount=None,
    user=None,
) -> AssetReplacement:
    """استبدال مكوّن بآخر جديد مع ترحيل رجل الشراء دائمًا:

    1. القسط الجزئي للمكوّن القديم حتى تاريخ الاستبدال.
    2. رجل الشراء — نقدي: مدين الأصل / دائن الخزينة؛ فاتورة مورّد:
       مدين الأصل / دائن الموردين (2000) عبر PurchaseInvoice؛ ضمان:
       مدين الأصل (بقيمة التقييم الصريح) / دائن إيرادات أخرى (4200).
       استبدال ضمان بلا valuation_amount صريح مرفوض — لا صفر صامت.
    3. رجل التقاعد: مدين مجمع إهلاك القديم + مدين خسارة قيمته الدفترية
       / دائن تكلفة القديم.
    4. إنشاء المكوّن الجديد نشطًا، وتقاعد القديم، ومزامنة تكلفة الأصل.
    """
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    old = AssetComponent.objects.select_for_update().get(pk=old_component.pk)
    if asset.status != Asset.Status.ACTIVE or not asset.is_acquired:
        raise ValueError("الأصل غير نشط أو لم يُقتنَ بعد.")
    if old.asset_id != asset.pk:
        raise ValueError("المكوّن القديم لا يتبع هذا الأصل.")
    if old.status != AssetComponent.Status.ACTIVE:
        raise ValueError("المكوّن القديم غير نشط.")
    replacement_date = _as_date(replacement_date, "تاريخ الاستبدال")
    # استبدال بتاريخ مستقبلي: جزئية إهلاك ورجل شراء وتقاعد مكوّن — كلها
    # أثر اليوم لحدث لم يقع. نفس حارس الاستبعاد الكامل.
    replacement_date = assert_not_future(replacement_date, label="تاريخ الاستبدال", today=clock_today())
    # بوابة على بداية المكوّن القديم نفسه، لا الرئيسي وحده.
    old_start = old.depreciation_start_date or asset.depreciation_start_date
    if replacement_date < old_start:
        raise ValueError("تاريخ الاستبدال يسبق بداية إهلاك المكوّن.")
    # قسط الشهر نفسه (أو شهر لاحق) رُحّل كاملًا: يُعكس أولًا حتى يُحتسب
    # المستحق حتى تاريخ الاستبدال بدقة — نفس ما يفعله الاستبعاد. بلا هذا
    # كان الاستبدال يفشل برسالة «أقساط بتاريخ لاحق» بينما الاستبعاد ينجح.
    _reverse_installments_after(asset, replacement_date, user=user)
    _check_no_later_depreciation(asset, old, replacement_date)
    new_salvage = Decimal(str(new_salvage or "0"))
    if new_life_months <= 0:
        raise ValueError("عمر المكوّن الجديد يجب أن يكون أكبر من صفر.")
    if warranty:
        if valuation_amount is None or Decimal(str(valuation_amount)) <= 0:
            raise ValueError("استبدال الضمان يحتاج قيمة تقييم صريحة أكبر من صفر — لا يُسجَّل بصفر صامت.")
        new_cost = Decimal(str(valuation_amount))
    else:
        new_cost = Decimal(str(new_cost))
        if new_cost <= 0:
            raise ValueError("تكلفة المكوّن الجديد يجب أن تكون أكبر من صفر.")
    if new_salvage > new_cost:
        raise ValueError("القيمة التخريدية للمكوّن الجديد تتجاوز تكلفته.")
    if AssetComponent.objects.filter(asset=asset, code=new_code).exists():
        raise ValueError(f"كود المكوّن {new_code} مستخدم في هذا الأصل.")
    if purchase_source not in AssetReplacement.PurchaseSource.values:
        raise ValueError("مصدر الشراء غير صحيح.")

    # 1) جزئي القديم حتى تاريخ الاستبدال.
    post_partial_depreciation(asset, replacement_date, user=user, component=old)
    old_accumulated = old.accumulated_depreciation
    old_accumulated = min(old_accumulated, max(ZERO, old.original_cost - old.salvage_value))
    old_nbv = old.original_cost - old_accumulated

    # 2) رجل الشراء.
    purchase_journal = None
    supplier_invoice = None
    treasury_account = None
    if purchase_source == AssetReplacement.PurchaseSource.CASH:
        treasury_account = _treasury_account_or_raise(asset.company, treasury_account_id)
        # عبر post_treasury_transaction: رفض الحساب الموقوف، وتأكيد
        # الرصيد السالب، وبوابة الاعتماد، والرصيد تحت قفل الحساب.
        purchase_journal = post_treasury_transaction(
            company=asset.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=new_cost,
            transaction_date=replacement_date,
            description=f"شراء مكوّن بديل: {new_name}",
            counterpart_account=asset.asset_account,
            created_by=user,
            branch=asset.branch,
            journal_source_type="asset_replacement_purchase",
            journal_source_id=str(asset.pk),
        ).journal_entry
    elif purchase_source == AssetReplacement.PurchaseSource.SUPPLIER_INVOICE:
        from purchasing.models import PurchaseInvoice
        from purchasing.services import post_purchase_invoice

        if supplier is None:
            raise ValueError("استبدال بفاتورة مورّد يحتاج مورّدًا.")
        if invoice_number:
            if PurchaseInvoice.objects.filter(company=asset.company, number=invoice_number).exists():
                raise ValueError(f"رقم الفاتورة {invoice_number} مستخدم من قبل.")
            number = invoice_number
        else:
            number = next_number(asset.company, "purchase_invoice_counter", "PI")
        supplier_invoice = PurchaseInvoice.objects.create(
            company=asset.company,
            branch=asset.branch,
            supplier=supplier,
            number=number,
            invoice_date=replacement_date,
            subtotal=new_cost,
            tax_total=ZERO,
            total=new_cost,
            asset=asset,
            notes=f"فاتورة مكوّن بديل {new_name} للأصل {asset.code}",
            created_by=user,
        )
        post_purchase_invoice(supplier_invoice, user=user, asset_replacement=True)
        purchase_journal = supplier_invoice.journal_entry
    else:  # WARRANTY — بلا مقابل نقدي، بالقيمة المقيَّمة صراحةً.
        purchase_journal = post_journal(
            company=asset.company,
            entry_date=replacement_date,
            description=f"استبدال ضمان للمكوّن {new_name} — الأصل {asset.name_ar}",
            lines=[
                {"account": asset.asset_account, "debit": new_cost, "credit": ZERO},
                {"account": get_account(asset.company, ACCT_OTHER_REVENUE), "debit": ZERO, "credit": new_cost},
            ],
            source_type="asset_replacement_warranty",
            source_id=str(asset.pk),
            created_by=user,
            branch=asset.branch,
        )

    # 3) رجل تقاعد القديم: مجمعه + خسارته (قيمته الدفترية) / تكلفته.
    retirement_lines = []
    if old_accumulated > 0:
        retirement_lines.append(
            {
                "account": asset.accumulated_depreciation_account,
                "debit": old_accumulated,
                "credit": ZERO,
                "description": f"إقفال مجمع إهلاك {old.name_ar}",
            }
        )
    if old_nbv > 0:
        retirement_lines.append(
            {
                "account": asset.disposal_loss_account,
                "debit": old_nbv,
                "credit": ZERO,
                "description": f"خسارة تقاعد {old.name_ar}",
            }
        )
    retirement_lines.append(
        {
            "account": asset.asset_account,
            "debit": ZERO,
            "credit": old.original_cost,
            "description": f"تقاعد تكلفة {old.name_ar}",
        }
    )
    old_surplus = _revaluation_surplus(asset, old)
    if old_surplus > 0:
        retirement_lines.append(
            {
                "account": get_or_create_account(asset.company, ACCT_REVALUATION_SURPLUS),
                "debit": old_surplus,
                "credit": ZERO,
                "description": f"تحويل احتياطي إعادة تقييم {old.name_ar} للأرباح المرحلة",
            }
        )
        retirement_lines.append(
            {
                "account": retained_earnings_account(asset.company),
                "debit": ZERO,
                "credit": old_surplus,
                "description": f"احتياطي إعادة تقييم محوّل {old.name_ar}",
            }
        )
    retirement_journal = post_journal(
        company=asset.company,
        entry_date=replacement_date,
        description=f"تقاعد المكوّن {old.name_ar} من الأصل {asset.name_ar}",
        lines=retirement_lines,
        source_type="asset_replacement_retirement",
        source_id=str(asset.pk),
        created_by=user,
        branch=asset.branch,
    )

    # 4) تبديل المكونات ومزامنة تكلفة الأصل.
    # المكوّن الجديد يبدأ من اليوم التالي لتاريخ الاستبدال: القديم أُهلِك حتى
    # تاريخ الاستبدال شاملًا، فبدء الجديد في اليوم نفسه كان يهلَك اليوم مرتين.
    new_component = AssetComponent.objects.create(
        asset=asset,
        code=new_code,
        name_ar=new_name,
        original_cost=new_cost,
        salvage_value=new_salvage,
        useful_life_months=new_life_months,
        depreciation_start_date=replacement_date + timedelta(days=1),
        status=AssetComponent.Status.ACTIVE,
    )
    old.status = AssetComponent.Status.REPLACED
    old.disposed_at = replacement_date
    old.save(update_fields=["status", "disposed_at"])
    sync_asset_cost(asset)
    asset.check_cost_consistent()
    replacement = AssetReplacement.objects.create(
        asset=asset,
        old_component=old,
        new_component=new_component,
        replacement_date=replacement_date,
        new_cost=new_cost,
        valuation_amount=(Decimal(str(valuation_amount)) if valuation_amount is not None else None),
        is_warranty=warranty,
        purchase_source=purchase_source,
        treasury_account=treasury_account,
        supplier_invoice=supplier_invoice,
        purchase_journal=purchase_journal,
        retirement_journal=retirement_journal,
        created_by=user,
    )
    log_action(
        user=user,
        company=asset.company,
        action="create",
        resource_type="asset_replacement",
        object_id=replacement.pk,
        label=f"{asset.code} — استبدال {old.code}",
        details={
            "asset": asset.pk,
            "old_component": old.pk,
            "new_component": new_component.pk,
            "new_cost": str(new_cost),
            "valuation_amount": str(valuation_amount) if valuation_amount is not None else None,
            "is_warranty": warranty,
            "purchase_source": str(purchase_source),
            "purchase_journal": purchase_journal.number if purchase_journal is not None else None,
            "retirement_journal": retirement_journal.number if retirement_journal is not None else None,
        },
    )
    return replacement


# ---------------------------------------------------------------- عكس الاستبعاد/الاستبدال
def _check_no_later_unit_movements(asset, component, event_date, label):
    """منع عكس استبعاد/استبدال بُنيت عليه حركات لاحقة.

    إهلاك/تعديل قيمة/عكس اضمحلال/استبعاد/استبدال لاحق على الوحدة
    نفسها يعني أن الحالة الجديدة صارت أساسًا لحركات أخرى — تُعكس
    تلك أولًا ثم يُعكس هذا المستند.
    """
    later = (
        asset.depreciations.filter(
            component=component, period_date__gt=event_date, journal_entry__status="POSTED"
        ).exists()
        or asset.adjustments.filter(component=component, event_date__gt=event_date).exists()
        or asset.impairment_reversals.filter(
            component=component, status=AssetImpairmentReversal.Status.POSTED, event_date__gt=event_date
        ).exists()
        or asset.disposals.filter(
            component=component, disposal_date__gt=event_date, reversal_journal__isnull=True
        ).exists()
    )
    if component is not None:
        later = (
            later
            or asset.replacements.filter(
                Q(old_component=component) | Q(new_component=component),
                replacement_date__gt=event_date,
            ).exists()
        )
    if later:
        raise ValueError(
            f"لا يمكن عكس {label} — توجد حركات لاحقة بُنيت على الحالة الجديدة؛ اعكسها أولًا ثم اعكس هذا المستند."
        )


def _sync_disposal_journal_reversal(disposal, reversal_entry, *, applied, user=None):
    """مزامنة مستند الاستبعاد وحالة الأصل/المكوّن مع عكس قيده.

    تُستدعى من ``accounting.reverse_journal`` في المعاملة نفسها، سواء
    جاء العكس من شاشة الأصول أو مباشرة من دفتر اليومية. ``applied``
    تعني أن أثر قيد الاستبعاد الأصلي كان مطبقًا قبل هذا العكس فيُلغى؛
    وعكس قيد العكس يعيد تطبيق الاستبعاد. بلا هذه المزامنة يعود
    الأستاذ وحده ويبقى الأصل DISPOSED خارج الإهلاك.
    """
    disposal = AssetDisposal.objects.select_for_update().get(pk=disposal.pk)
    asset = Asset.objects.select_for_update().get(pk=disposal.asset_id)
    component = None
    if disposal.component_id is not None:
        component = AssetComponent.objects.select_for_update().get(pk=disposal.component_id)

    if applied:
        if disposal.is_reversed:
            if disposal.reversal_journal_id == reversal_entry.pk:
                return disposal
            raise ValueError("هذا الاستبعاد معكوس بالفعل.")
        if component is not None:
            if component.status != AssetComponent.Status.DISPOSED:
                raise ValueError("المكوّن ليس في حالة استبعاد — لا يمكن عكس استبعاده.")
            if asset.status == Asset.Status.DISPOSED and asset.disposal_journal_id is not None:
                raise ValueError("الأصل مستبعد كله — اعكس استبعاده الكلي أولًا ثم اعكس استبعاد المكوّن.")
            _check_no_later_unit_movements(asset, component, disposal.disposal_date, "استبعاد المكوّن")
            component.status = AssetComponent.Status.ACTIVE
            component.disposed_at = None
            component.save(update_fields=["status", "disposed_at"])
            if asset.status == Asset.Status.DISPOSED and asset.disposal_journal_id is None:
                # أُغلق تلقائيًا لفراغه (maybe_retire_empty_asset) لا باستبعاد كلي.
                asset.status = Asset.Status.ACTIVE
                asset.disposed_at = None
                asset.save(update_fields=["status", "disposed_at"])
            sync_asset_cost(asset)
        else:
            if asset.status != Asset.Status.DISPOSED:
                raise ValueError("الأصل ليس في حالة استبعاد — لا يمكن عكس استبعاده.")
            _check_no_later_unit_movements(asset, None, disposal.disposal_date, "استبعاد الأصل")
            for comp in asset.components.all():
                _check_no_later_unit_movements(asset, comp, disposal.disposal_date, "استبعاد الأصل")
            # المكونات التي أغلقها هذا الاستبعاد وحده تعود نشطة؛ مكوّن
            # استُبعد منفردًا قبلها (له مستند استبعاد غير معكوس) يبقى.
            individually_disposed = set(
                asset.disposals.filter(component__isnull=False, reversal_journal__isnull=True).values_list(
                    "component_id", flat=True
                )
            )
            asset.components.filter(status=AssetComponent.Status.DISPOSED).exclude(pk__in=individually_disposed).update(
                status=AssetComponent.Status.ACTIVE, disposed_at=None
            )
            asset.status = Asset.Status.ACTIVE
            asset.disposed_at = None
            asset.disposal_proceeds = None
            asset.disposal_journal = None
            asset.save(update_fields=["status", "disposed_at", "disposal_proceeds", "disposal_journal"])
            sync_asset_cost(asset)
        disposal.reversal_journal = reversal_entry
        disposal.reversed_at = timezone.now()
        disposal.reversed_by = user if getattr(user, "pk", None) else None
        disposal.save(update_fields=["reversal_journal", "reversed_at", "reversed_by"])
        log_action(
            user=user,
            company=asset.company,
            action="reverse",
            resource_type="asset",
            object_id=asset.pk,
            label=f"{asset.code} — {asset.name_ar} (عكس استبعاد)",
            details={"disposal": disposal.pk, "proceeds": str(disposal.proceeds)},
        )
        return disposal

    # عكس قيد العكس: إعادة تطبيق الاستبعاد كما كان، ما لم تكن
    # الحالة مطبقة أصلًا (بيانات قديمة لم تُزامَن عند العكس الأول).
    if not disposal.is_reversed:
        return disposal
    if component is not None:
        if component.status != AssetComponent.Status.ACTIVE:
            raise ValueError("المكوّن ليس نشطًا — لا يمكن إعادة تطبيق استبعاده.")
        if asset.status == Asset.Status.DISPOSED and asset.disposal_journal_id is not None:
            raise ValueError("الأصل مستبعد كله — لا يمكن إعادة تطبيق استبعاد المكوّن منفردًا.")
        _check_no_later_unit_movements(asset, component, disposal.disposal_date, "استبعاد المكوّن")
        component.status = AssetComponent.Status.DISPOSED
        component.disposed_at = disposal.disposal_date
        component.save(update_fields=["status", "disposed_at"])
        sync_asset_cost(asset)
        maybe_retire_empty_asset(asset)
    else:
        if asset.status != Asset.Status.ACTIVE:
            raise ValueError("الأصل ليس نشطًا — لا يمكن إعادة تطبيق استبعاده.")
        _check_no_later_unit_movements(asset, None, disposal.disposal_date, "استبعاد الأصل")
        for comp in asset.components.all():
            _check_no_later_unit_movements(asset, comp, disposal.disposal_date, "استبعاد الأصل")
        asset.components.filter(status=AssetComponent.Status.ACTIVE).update(
            status=AssetComponent.Status.DISPOSED, disposed_at=disposal.disposal_date
        )
        asset.status = Asset.Status.DISPOSED
        asset.disposed_at = disposal.disposal_date
        asset.disposal_proceeds = disposal.proceeds
        asset.disposal_journal = disposal.journal_entry
        asset.save(update_fields=["status", "disposed_at", "disposal_proceeds", "disposal_journal"])
    disposal.reversal_journal = None
    disposal.reversed_at = None
    disposal.reversed_by = None
    disposal.save(update_fields=["reversal_journal", "reversed_at", "reversed_by"])
    log_action(
        user=user,
        company=asset.company,
        action="post",
        resource_type="asset",
        object_id=asset.pk,
        label=f"{asset.code} — {asset.name_ar} (إعادة تطبيق استبعاد)",
        details={"disposal": disposal.pk, "proceeds": str(disposal.proceeds)},
    )
    return disposal


@transaction.atomic
def reverse_disposal(disposal: AssetDisposal, user=None, branch=None, entry_date=None) -> AssetDisposal:
    """عكس استبعاد أصل/مكوّن بقيد عكسي وإعادة الحالة كما كانت.

    المستند الأصلي يبقى مربوطًا بقيد العكس (تدقيق)، وحركة الخزينة
    للمتحصلات يُردّ رصيدها عبر reverse_journal في المعاملة نفسها.
    القسط الجزئي المرحّل حتى تاريخ الاستبعاد يبقى — فهو إهلاك
    مستحق فعلًا حتى ذلك التاريخ.
    """
    disposal = AssetDisposal.objects.select_for_update().get(pk=disposal.pk)
    asset = Asset.objects.select_for_update().get(pk=disposal.asset_id)
    _assert_branch_scope(asset.branch, branch, "استبعاد الأصل")
    if disposal.is_reversed:
        raise ValueError("هذا الاستبعاد معكوس بالفعل.")
    component = disposal.component
    if component is not None:
        component = AssetComponent.objects.select_for_update().get(pk=component.pk)
        if component.status != AssetComponent.Status.DISPOSED:
            raise ValueError("المكوّن ليس في حالة استبعاد — لا يمكن عكس استبعاده.")
        if asset.status == Asset.Status.DISPOSED and asset.disposal_journal_id is not None:
            raise ValueError("الأصل مستبعد كله — اعكس استبعاده الكلي أولًا ثم اعكس استبعاد المكوّن.")
        _check_no_later_unit_movements(asset, component, disposal.disposal_date, "استبعاد المكوّن")
    else:
        if asset.status != Asset.Status.DISPOSED:
            raise ValueError("الأصل ليس في حالة استبعاد — لا يمكن عكس استبعاده.")
        _check_no_later_unit_movements(asset, None, disposal.disposal_date, "استبعاد الأصل")
        for comp in asset.components.all():
            _check_no_later_unit_movements(asset, comp, disposal.disposal_date, "استبعاد الأصل")
    # reverse_journal يزامن المستند والحالة والتكلفة في المعاملة نفسها
    # (نفس مسار العكس المباشر من دفتر اليومية) فلا تكرار هنا.
    reverse_journal(disposal.journal_entry, created_by=user, entry_date=entry_date)
    disposal.refresh_from_db()
    return disposal


@transaction.atomic
def reverse_replacement(replacement: AssetReplacement, user=None, branch=None) -> AssetReplacement:
    """عكس استبدال مكوّن: عكس قيدي الشراء والتقاعد وإعادة الحالة.

    المستند الأصلي وقيوده يبقون للتدقيق (الحالة REVERSED وقيود العكس
    مربوطة به)، والمكوّن القديم يعود نشطًا والجديد يُلغى (DISPOSED
    بتاريخ الاستبدال فلا يدخل إجماليات السجل)، وتكلفة السجل تُزامَن
    فتعود مطابقة لحسابي 1400/1410. رجل الشراء: نقدي/ضمان بعكس قيده
    (رصيد الخزينة يعود عبر ربط حركة الخزينة بقيدها)، وفاتورة مورّد
    بعكس الفاتورة نفسها.

    يُرفض العكس إذا بُنيت حركات لاحقة على الحالة الجديدة — إهلاك أو
    تعديل قيمة أو إنتاج على المكوّن الجديد، أو استبعاده/استبداله، أو
    سداد فاتورة المورّد، أو استبعاد الأصل — حتى تُعكس تلك الحركات
    أولًا. عكس قيدي الاستبدال منفردين من دفتر اليومية مرفوض ضمنيًا:
    إن لم يعودا مرحّلين رُفض العكس هنا حتى لا تنفصل الحالة عن الدفتر.
    """
    replacement = AssetReplacement.objects.select_for_update().get(pk=replacement.pk)
    asset = Asset.objects.select_for_update().get(pk=replacement.asset_id)
    _assert_branch_scope(asset.branch, branch, "استبدال المكوّن")
    old = AssetComponent.objects.select_for_update().get(pk=replacement.old_component_id)
    new = AssetComponent.objects.select_for_update().get(pk=replacement.new_component_id)
    if replacement.status == AssetReplacement.Status.REVERSED:
        raise ValueError("الاستبدال معكوس بالفعل.")
    if asset.status != Asset.Status.ACTIVE or not asset.is_acquired:
        raise ValueError("لا يمكن عكس الاستبدال: الأصل غير نشط أو مستبعد — اعكس الاستبعاد أولًا.")
    if old.status != AssetComponent.Status.REPLACED:
        raise ValueError("لا يمكن عكس الاستبدال: حالة المكوّن القديم تغيّرت بعد الاستبدال.")
    if new.status != AssetComponent.Status.ACTIVE:
        raise ValueError("لا يمكن عكس الاستبدال: المكوّن الجديد مستبعد أو مستبدَل — اعكس حركته أولًا.")
    later = []
    if _effective_depreciations().filter(asset=asset, component=new).exists():
        later.append("إهلاك مرحّل على المكوّن الجديد")
    if AssetAdjustment.objects.filter(asset=asset, component=new).exists():
        later.append("تعديل قيمة على المكوّن الجديد")
    if AssetProduction.objects.filter(asset=asset, component=new).exists():
        later.append("إنتاج مسجل على المكوّن الجديد")
    if later:
        raise ValueError(
            "لا يمكن عكس الاستبدال لوجود حركات لاحقة على الحالة الجديدة (" + "، ".join(later) + ") — اعكسها أولًا."
        )
    for journal, label in (
        (replacement.purchase_journal, "قيد الشراء"),
        (replacement.retirement_journal, "قيد التقاعد"),
    ):
        if journal is None or journal.status != journal.Status.POSTED:
            raise ValueError(f"لا يمكن عكس الاستبدال: {label} غير مرحّل (عُكس منفردًا؟).")
    supplier_invoice = replacement.supplier_invoice
    if supplier_invoice is not None:
        if supplier_invoice.status != supplier_invoice.Status.POSTED:
            raise ValueError("لا يمكن عكس الاستبدال: فاتورة المورّد غير مرحّلة.")
        if supplier_invoice.payment_allocations.exists():
            raise ValueError("لا يمكن عكس الاستبدال: فاتورة المورّد مسددة جزئيًا أو كليًا — اعكس السداد أولًا.")

    # عكس التقاعد أولًا ثم الشراء: تعود تكلفة القديم ومجمعه، ثم تُلغى
    # رسملة الجديد ومقابلها (خزينة/موردون/إيراد ضمان).
    retirement_reversal = reverse_journal(
        replacement.retirement_journal, created_by=user, _asset_replacement_reversal=True
    )
    if supplier_invoice is not None:
        from purchasing.services import reverse_purchase_invoice

        reverse_purchase_invoice(supplier_invoice, user=user, _asset_replacement_reversal=True)
        purchase_reversal = supplier_invoice.journal_entry.reversals.get()
    else:
        purchase_reversal = reverse_journal(
            replacement.purchase_journal, created_by=user, _asset_replacement_reversal=True
        )

    old.status = AssetComponent.Status.ACTIVE
    old.disposed_at = None
    old.save(update_fields=["status", "disposed_at"])
    new.status = AssetComponent.Status.DISPOSED
    new.disposed_at = replacement.replacement_date
    new.save(update_fields=["status", "disposed_at"])
    sync_asset_cost(asset)
    asset.check_cost_consistent()

    replacement.status = AssetReplacement.Status.REVERSED
    replacement.purchase_reversal_journal = purchase_reversal
    replacement.retirement_reversal_journal = retirement_reversal
    replacement.reversed_by = user
    replacement.reversed_at = timezone.now()
    replacement.save(
        update_fields=[
            "status",
            "purchase_reversal_journal",
            "retirement_reversal_journal",
            "reversed_by",
            "reversed_at",
        ]
    )
    replacement.purchase_journal.refresh_from_db()
    replacement.retirement_journal.refresh_from_db()
    log_action(
        user=user,
        company=asset.company,
        action="reverse",
        resource_type="asset_replacement",
        object_id=replacement.pk,
        label=f"{asset.code}: {old.code} ← {new.code}",
        details={"new_cost": str(replacement.new_cost), "replacement_date": str(replacement.replacement_date)},
    )
    return replacement


# ---------------------------------------------------------------- تقارير
def depreciation_schedule(asset: Asset, as_of=None):
    """جدول الإهلاك لأصل: لكل وحدة التكلفة والقسط الشهري والمجمع والمتبقي
    + إسقاط شهري حتى نفاد القيمة القابلة للإهلاك.

    - القسط الثابت: قسط شهري ثابت.
    - المتناقص: القسط الشهري الحالي (من القيمة الدفترية الآن)، والإسقاط
      يتناقص شهرًا بعد شهر.
    - وحدات الإنتاج: لا قسط شهري ثابت ولا إسقاط (يعتمد على الإنتاج
      الفعلي) — يُعرض قسط الوحدة الواحدة بدلًا منه.
    """
    as_of = as_of or clock_today()
    units_out = []
    totals = {"cost": ZERO, "accumulated": ZERO, "net_book_value": ZERO, "monthly": ZERO}
    for component, cost, salvage, life, start in asset.units():
        accumulated = asset.accumulated_for_unit(component, as_of=as_of)
        remaining = max(ZERO, cost - salvage - accumulated)
        method = asset.depreciation_method
        if method == Asset.Method.DECLINING_BALANCE:
            rate = Decimal(str(asset.declining_rate or "0")) / Decimal("100")
            book_value = Decimal(str(cost)) - accumulated
            monthly = _q(book_value * rate / Decimal(life)) if life > 0 else ZERO
            # نفس قاعدة التحويل للقسط الثابت المستخدمة في التشغيل (AST-7):
            # القسط المعروض = الأكبر من المتناقص والثابت على المتبقي.
            months_left = _remaining_months_at(asset, component, start, life, as_of)
            if months_left > 0 and remaining > 0:
                monthly = max(monthly, _q(remaining / months_left))
        elif method == Asset.Method.UNITS_OF_PRODUCTION:
            monthly = _per_unit_rate(cost, salvage, _unit_total_units(asset, component))
        else:
            monthly = monthly_amount(cost, salvage, life)
        if method != Asset.Method.DECLINING_BALANCE:
            # بعد اضمحلال/إعادة تقييم المعدل على القيمة الدفترية
            # الجديدة والعمر المتبقي، لا على التكلفة والعمر الكلي.
            events = [e for e in _adjustment_events(asset, component) if e["date"] <= as_of]
            estimate_changes = [c for c in _estimate_changes(asset, component) if c.effective_date <= as_of]
            if estimate_changes and (not events or estimate_changes[-1].effective_date > events[-1]["date"]):
                # آخر حدث تغيير تقدير: القسط المعروض هو قسطه الجديد
                # المحسوب من القيمة الدفترية عند السريان.
                monthly = Decimal(str(estimate_changes[-1].new_monthly_amount))
            elif events:
                revised_monthly, revised_per_unit = _rates_from_book_value(
                    asset, component, events[-1]["snapshot"], salvage, life, start, events[-1]["date"]
                )
                monthly = _q(revised_per_unit) if method == Asset.Method.UNITS_OF_PRODUCTION else _q(revised_monthly)
        # الإسقاط: من اليوم التالي لآخر قسط حتى نفاد المتبقي.
        projection = []
        if method == Asset.Method.UNITS_OF_PRODUCTION:
            projection = []  # لا إسقاط بلا إنتاج مستقبلي معروف.
        else:
            last_date = _last_depreciation_date(asset, component, as_of)
            cursor = max(last_date + timedelta(days=1), start)
            left = remaining
            book_value = Decimal(str(cost)) - accumulated
            all_changes = _estimate_changes(asset, component)
            while left > 0 and len(projection) <= life + 1:
                month_end = date(cursor.year, cursor.month, calendar.monthrange(cursor.year, cursor.month)[1])
                seg_end = month_end
                days_in_month = calendar.monthrange(cursor.year, cursor.month)[1]
                days = (seg_end - cursor).days + 1
                if method == Asset.Method.DECLINING_BALANCE:
                    declining = book_value * rate / Decimal(life) * Decimal(days) / Decimal(days_in_month)
                    months_left = _remaining_months_at(asset, component, start, life, cursor, all_changes)
                    straight = (
                        (left / months_left) * Decimal(days) / Decimal(days_in_month) if months_left > 0 else declining
                    )
                    amount = min(_q(max(declining, straight)), left)
                    book_value -= amount
                else:
                    amount = min(_q(monthly * Decimal(days) / Decimal(days_in_month)), left)
                if _closes_useful_life(asset, component, start, life, seg_end, all_changes):
                    # نفس تسوية الشهر الأخير في التشغيل الشهري: المتبقي كله.
                    amount = left
                if amount <= 0:
                    break
                projection.append({"period": f"{cursor.year}-{cursor.month:02d}", "amount": str(amount)})
                left -= amount
                cursor = seg_end + timedelta(days=1)
        unit = {
            "component": component.id if component else None,
            "component_code": component.code if component else None,
            "component_name": component.name_ar if component else "الجزء الأساسي",
            "cost": str(cost),
            "salvage_value": str(salvage),
            "useful_life_months": life,
            "monthly_amount": str(monthly),
            "accumulated": str(accumulated),
            "remaining_depreciable": str(remaining),
            "net_book_value": str(cost - accumulated),
            "projection": projection,
        }
        units_out.append(unit)
        totals["cost"] += cost
        totals["accumulated"] += accumulated
        totals["net_book_value"] += cost - accumulated
        totals["monthly"] += monthly
    return {
        "asset": asset.code,
        "asset_name": asset.name_ar,
        "status": asset.status,
        "as_of": str(as_of),
        "depreciation_method": asset.depreciation_method,
        "units": units_out,
        "totals": {k: str(v) for k, v in totals.items()},
    }


def _unit_sums(qs, field):
    """مجموع حقل لكل وحدة (أصل، مكوّن) — استعلام واحد بدل استعلام لكل أصل."""
    rows = qs.values("asset_id", "component_id").annotate(total=Sum(field))
    return {(row["asset_id"], row["component_id"]): (row["total"] or ZERO) for row in rows}


def _register_value_maps(company, day, month_end, *, asset_ids=None):
    """خرائط مجاميع الإهلاك والاضمحلال وعكوسه لكل وحدة، وحالة الاستبعاد.

    تقرير السجل كان يقرأ `accumulated_depreciation` و`net_book_value`
    لكل أصل، وكل واحد منهما يستعلم ثلاثة مجاميع (إهلاك/اضمحلال/عكسه)
    لكل وحدة في الأصل — أربعة استعلامات للأصل الواحد وأكثر من ٩,٠٠٠
    استعلام لـ٢,٠٠٠ أصل. هنا تُجمَّع مرة واحدة لكل الشركة، والحساب
    نفسه بالحرف (نفس الحدود: اليوم، ونهاية الشهر الجاري للقيمة الدفترية).
    """
    from .models import AssetAdjustment, AssetDepreciation, AssetDisposal, AssetImpairmentReversal

    dep = AssetDepreciation.objects.filter(asset__company=company, journal_entry__status="POSTED")
    imp = AssetAdjustment.objects.filter(asset__company=company, kind=AssetAdjustment.Kind.IMPAIRMENT)
    rev = AssetImpairmentReversal.objects.filter(asset__company=company, status=AssetImpairmentReversal.Status.POSTED)
    disposals = AssetDisposal.objects.filter(
        asset__company=company, disposal_date__lte=day, reversal_journal__isnull=True
    )
    if asset_ids is not None:
        dep = dep.filter(asset_id__in=asset_ids)
        imp = imp.filter(asset_id__in=asset_ids)
        rev = rev.filter(asset_id__in=asset_ids)
        disposals = disposals.filter(asset_id__in=asset_ids)
    return {
        "dep": _unit_sums(dep, "amount"),
        "dep_asof": _unit_sums(dep.filter(period_date__lte=month_end), "amount"),
        "imp": _unit_sums(imp, "amount"),
        "imp_asof": _unit_sums(imp.filter(event_date__lte=month_end), "amount"),
        "rev": _unit_sums(rev, "reversal_amount"),
        "rev_asof": _unit_sums(rev.filter(event_date__lte=month_end), "reversal_amount"),
        "disposed": set(disposals.values_list("asset_id", flat=True)),
    }


def prime_asset_list_values(assets, company):
    """Set per-request read data for this page and its prefetched components."""
    if not assets:
        return
    day = clock_today()
    month_end = day.replace(day=calendar.monthrange(day.year, day.month)[1])
    maps = _register_value_maps(company, day, month_end, asset_ids=[asset.pk for asset in assets])
    for asset in assets:
        asset._list_value_maps = (day, month_end, maps)


def _accumulated_from_maps(asset, maps, suffix):
    """مجمع الإهلاك من الخرائط المجمّعة — نفس accumulated_depreciation/
    accumulated_as_of بالحرف: الأساسي إن وُجد + المكونات النشطة، والمستبعد
    تُجمع كل وحداته للتاريخ."""
    from .models import AssetComponent

    def unit_sum(component):
        key = (asset.pk, component.pk if component is not None else None)
        return (
            maps["dep" + suffix].get(key, ZERO)
            + maps["imp" + suffix].get(key, ZERO)
            - maps["rev" + suffix].get(key, ZERO)
        )

    components = list(asset.components.all())
    if asset.status == Asset.Status.DISPOSED:
        total = unit_sum(None)
        for component in components:
            total += unit_sum(component)
        return total
    total = ZERO
    if asset.base_cost > 0:
        total += unit_sum(None)
    for component in components:
        if component.status == AssetComponent.Status.ACTIVE:
            total += unit_sum(component)
    return total


def _counted_at(asset, day) -> bool:
    """هل الأصل داخل سجل/دفتر **ذلك اليوم**؟ حالته كما كانت في اليوم لا كما هي الآن.

    التقرير التاريخي كان يقرأ حالة الأصل الحالية: أصل استُبعد في 2024 كان
    يخرج من سجل 2022 وإجمالياته، والأستاذ في 2022 ما زال يحمله — فينكسر
    الطرفان بفروق التكلفة والمجمع (بند ٣٠). الاستبعاد يُقاس بتاريخه
    (disposed_as_of) لا بحالة الصف اليوم.
    """
    if not asset.is_acquired:
        return False
    # إلغاء الاقتناء ليس استبعادًا بتاريخ: القيد عُكس والأصل لم يكن في
    # الدفتر في أي يوم، فلا يدخل سجلًا ولا مطابقة في أي تاريخ (بقاء شرط
    # ACTIVE القديم عليه كان هو الصواب؛ إسقاطه ضخّم تكلفة السجل بأصل ملغى).
    if asset.status == Asset.Status.CANCELLED:
        return False
    return not asset.disposed_as_of(day)


def register_report(company, branch=None, as_of=None):
    """تقرير السجل: كل أصل بتكلفته ومجمعه وقيمته الدفترية + الإجماليات.

    الأصل المستبعد يبقى في الصفوف بتاريخه وحالته، لكنه خارج
    الإجماليات القائمة: قيده أُقفل في دفتر الأستاذ (1400/1410)،
    فإدخاله في الإجمالي يضخّم التكلفة والقيمة الدفترية عن الدفتر.
    """
    rows = []
    totals = {"cost": ZERO, "accumulated": ZERO, "net_book_value": ZERO}
    assets = (
        Asset.objects.filter(company=company)
        .select_related("category", "branch")
        .prefetch_related("components", "depreciations")
    )
    if branch is not None:
        # تقرير السجل لفرع واحد لمستخدم محدود بفرع — لا تكاليف غيره.
        assets = assets.filter(branch=branch)
    # مجاميع الإهلاك والاضمحلال وعكوسه لكل وحدة مرة واحدة — بدل أربعة
    # استعلامات لكل أصل (انظر _register_value_maps). نفس الأرقام بالحرف.
    day = as_of or clock_today()
    month_end = day.replace(day=calendar.monthrange(day.year, day.month)[1])
    value_maps = _register_value_maps(company, day, month_end)
    for asset in assets:
        if as_of is not None and asset.acquisition_date and asset.acquisition_date > as_of:
            continue
        # مصدر واحد للتكلفة والمجمع والقيمة: المجمع المعروض كان من خريطة
        # كل التواريخ والقيمة من خريطة نهاية الشهر، فتكلفة−مجمع≠قيمة.
        accumulated = _accumulated_from_maps(asset, value_maps, "_asof")
        nbv = ZERO if asset.pk in value_maps["disposed"] else asset.original_cost - accumulated
        rows.append(
            {
                "id": asset.id,
                "code": asset.code,
                "name": asset.name_ar,
                "category": asset.category.name_ar,
                "branch": asset.branch.name,
                "acquisition_date": str(asset.acquisition_date),
                "original_cost": str(asset.original_cost),
                "accumulated": str(accumulated),
                "net_book_value": str(nbv),
                "status": asset.status,
                "is_acquired": asset.is_acquired,
                # أصل بتكلفة وبلا أساس إهلاك ولا مكونات: إهلاكه لن يُحسب.
                # التنبيه في السجل نفسه حتى يُرى قبل نهاية السنة لا بعدها.
                "base_cost": str(asset.base_cost),
                "base_cost_warning": asset.base_cost_warning,
            }
        )
        # غير المقتنى خارج الإجماليات أيضًا: لا قيد 1400 له بعد، فإدخاله
        # يضخّم تكلفة السجل والقيمة الدفترية عن الدفتر. والملغى كذلك: إلغاء
        # الاقتناء يعكس قيد 1400 والنقد ويسقط الأصل من الدفتر، فبقاؤه في
        # الإجمالي (كان يُستثنى «مستبعد» وحده) يضخّم الأصول بأصل غير موجود.
        if _counted_at(asset, day):
            totals["cost"] += asset.original_cost
            totals["accumulated"] += accumulated
            totals["net_book_value"] += nbv
    warnings = [
        {"asset_id": row["id"], "code": row["code"], "message": row["base_cost_warning"]}
        for row in rows
        if row["base_cost_warning"]
    ]
    return {
        "rows": rows,
        "totals": {k: str(v) for k, v in totals.items()},
        "as_of": str(day),
        "warnings": warnings,
    }


def register_reconciliation(company, branch=None, as_of=None):
    """مطابقة سجل الأصول بأرصدة حسابات الفئات في الأستاذ (بند ٢٢٤).

    تقرير السجل يعطي تكلفة ومجمعًا وقيمة دفترية من **مستندات** الأصول،
    والأستاذ يعطي نفس المعنى من **القيود** على حساب الفئة. كانا رقمين
    منفصلين لا يلتقيان: فرق بينهما (قيد ناقص، أصل بلا ترحيل، فئة مربوطة
    بحساب آخر) لا يظهر في أي مخرج، فيُقفل العميل على سجل يخالف ميزانه
    بلا إنذار.

    المطابقة **قراءة فقط**: لا تُصلح شيئًا ولا تكتب رقمًا. وتُجمَّع
    **بالحساب لا بالفئة**: عدة فئات تتشارك حسابًا واحدًا (الفئات السبع
    المزروعة كلها على 1400/1410)، فمقارنة كل فئة على حدة كانت تقرأ رصيد
    الحساب نفسه سبع مرات وتُعلن فرقًا وهميًا في ست منها. الفئة بلا حساب
    مربوطة تُقارن على حساب النظام القياسي (1400/1410) — وهو ما تُرحَّل
    عليه فعلًا — وإن غاب الحسابان تُعلَن في ``unmapped`` ولا تُحسب.
    """
    from django.db.models import Sum

    from accounting.services import effective_journal_lines

    day = as_of or clock_today()
    cutoff = as_of or day.replace(day=calendar.monthrange(day.year, day.month)[1])
    value_maps = _register_value_maps(company, day, cutoff)
    system = standard_asset_accounts(company)

    assets = Asset.objects.filter(company=company).select_related("category")
    if branch is not None:
        assets = assets.filter(branch=branch)
    categories = {category.pk: category for category in AssetCategory.objects.filter(company=company)}

    groups = {}
    category_group = {}
    unmapped = []
    for category in categories.values():
        asset_account = category.asset_account or system.get("asset_account")
        accumulated_account = category.accumulated_depreciation_account or system.get(
            "accumulated_depreciation_account"
        )
        if asset_account is None or accumulated_account is None:
            unmapped.append({"category": category.name_ar, "category_id": category.pk})
            continue
        key = (asset_account.pk, accumulated_account.pk)
        group = groups.setdefault(
            key,
            {
                "asset_account": asset_account,
                "accumulated_account": accumulated_account,
                "categories": [],
                "cost": ZERO,
                "accumulated": ZERO,
                "assets": 0,
            },
        )
        group["categories"].append(category.name_ar)
        # الانتماء بالمعرّف لا بالاسم: `name_ar` مش فريد، فئتان بنفس الاسم
        # على حسابين مختلفين كانتا بتتنسبا لنفس الزوج (اللي اتبني أخيرًا)،
        # فأصول فئة تتحسب على حساب فئة تانية — وده بالظبط اللي التقرير
        # اتعمل عشان يكشفه.
        category_group[category.pk] = key
    for asset in assets:
        # الحالة عند تاريخ المطابقة لا اليوم: أصل مستبعد لاحقًا كان في
        # الدفتر يومها، واستبعاده من طرف السجل يفتح فرقًا وهميًا (بند ٣٠).
        if not _counted_at(asset, day):
            continue
        # اقتناء لاحق لتاريخ المطابقة لا يدخل في رصيد السجل التاريخي.
        if asset.acquisition_date and asset.acquisition_date > day:
            continue
        key = category_group.get(asset.category_id)
        if key is None:
            continue
        group = groups[key]
        group["cost"] += asset.original_cost
        group["accumulated"] += _accumulated_from_maps(asset, value_maps, "_asof")
        group["assets"] += 1

    account_ids = {account_id for key in groups for account_id in key}
    ledger = {account_id: ZERO for account_id in account_ids}
    if account_ids:
        lines = effective_journal_lines(company).filter(account_id__in=account_ids, entry__entry_date__lte=cutoff)
        if branch is not None:
            lines = lines.filter(branch=branch)
        for row in lines.values("account_id").annotate(debit=Sum("debit"), credit=Sum("credit")):
            ledger[row["account_id"]] = _q((row["debit"] or ZERO) - (row["credit"] or ZERO))

    rows = []
    totals = {"register_cost": ZERO, "register_accumulated": ZERO, "ledger_cost": ZERO, "ledger_accumulated": ZERO}
    for key in sorted(groups, key=lambda item: groups[item]["asset_account"].code):
        group = groups[key]
        asset_account = group["asset_account"]
        accumulated_account = group["accumulated_account"]
        register_cost = _q(group["cost"])
        register_accumulated = _q(group["accumulated"])
        # حساب الأصل مدين بطبيعته، ومجمع الإهلاك دائن — فالمقارنة بالرصيد
        # الموجب لكل منهما لا بالمدين الصافي.
        ledger_cost = _q(ledger.get(asset_account.pk, ZERO))
        ledger_accumulated = _q(-ledger.get(accumulated_account.pk, ZERO))
        cost_difference = _q(register_cost - ledger_cost)
        accumulated_difference = _q(register_accumulated - ledger_accumulated)
        totals["register_cost"] += register_cost
        totals["register_accumulated"] += register_accumulated
        totals["ledger_cost"] += ledger_cost
        totals["ledger_accumulated"] += ledger_accumulated
        rows.append(
            {
                "asset_account": asset_account.code,
                "accumulated_account": accumulated_account.code,
                "categories": sorted(group["categories"]),
                "assets": group["assets"],
                "register_cost": str(register_cost),
                "register_accumulated": str(register_accumulated),
                "ledger_cost": str(ledger_cost),
                "ledger_accumulated": str(ledger_accumulated),
                "cost_difference": str(cost_difference),
                "accumulated_difference": str(accumulated_difference),
                "matches": cost_difference == ZERO and accumulated_difference == ZERO,
            }
        )
    return {
        "branch": branch.pk if branch is not None else None,
        "as_of": str(day),
        "rows": rows,
        "unmapped": unmapped,
        "basis_note": (
            "رصيد الحساب في الأستاذ يشمل كل حركة عليه — قيد اقتناء أو قيد يدوي أو رصيد "
            "افتتاحي — لا مستندات الأصول وحدها. فقيد يدوي على حساب الأصل يظهر فرقًا، "
            "وهو المطلوب: التقرير يكشف أن السجل والأستاذ لا يتطابقان."
        ),
        "totals": {
            "register_cost": str(_q(totals["register_cost"])),
            "register_accumulated": str(_q(totals["register_accumulated"])),
            "ledger_cost": str(_q(totals["ledger_cost"])),
            "ledger_accumulated": str(_q(totals["ledger_accumulated"])),
            "cost_difference": str(_q(totals["register_cost"] - totals["ledger_cost"])),
            "accumulated_difference": str(_q(totals["register_accumulated"] - totals["ledger_accumulated"])),
        },
        "matches": all(row["matches"] for row in rows) and not unmapped,
    }


ACCT_REVALUATION_SURPLUS = "3210"


# ------------------------------------------------------- إنتاج (وحدات الإنتاج)
@transaction.atomic
def record_production(asset: Asset, units, production_date, user=None, component=None, notes="") -> AssetProduction:
    """تسجيل إنتاج فعلي لوحدة بطريقة وحدات الإنتاج (بلا قيد — الإهلاك
    الشهري يجمع إنتاج الشهر ويرحّل قسطه)."""
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.depreciation_method != Asset.Method.UNITS_OF_PRODUCTION:
        raise ValueError("تسجيل الإنتاج مخصص لأصول طريقة وحدات الإنتاج فقط.")
    if asset.status != Asset.Status.ACTIVE or not asset.is_acquired:
        raise ValueError("الأصل غير نشط أو لم يُقتنَ بعد.")
    try:
        units = Decimal(str(units or "0"))
    except (InvalidOperation, ValueError):
        raise ValueError("الوحدات المنتَجة غير صحيحة.") from None
    # NaN يفجّر المقارنة بـ500، وInfinity يُخزَّن ويفسد حساب الإهلاك.
    if not units.is_finite():
        raise ValueError("الوحدات المنتَجة غير صحيحة.")
    if units <= 0:
        raise ValueError("الوحدات المنتَجة يجب أن تكون أكبر من صفر.")
    production_date = _as_date(production_date, "تاريخ الإنتاج")
    if component is not None:
        component = AssetComponent.objects.select_for_update().filter(pk=component.pk).first()
        if component is None or component.asset_id != asset.pk:
            raise ValueError("المكوّن لا يتبع هذا الأصل.")
        if component.status != AssetComponent.Status.ACTIVE:
            raise ValueError("المكوّن غير نشط.")
    # بداية الوحدة المحددة نفسها، لا الأصل الرئيسي: مكوّن يبدأ بعد
    # الرئيسي لا يقبل إنتاجًا قبله، ومكوّن يبدأ قبله يقبل من تاريخه.
    _cost, _salvage, _life, unit_start = _unit_params(asset, component)
    if production_date < unit_start:
        raise ValueError("تاريخ الإنتاج يسبق بداية إهلاك الوحدة المحددة.")
    # فترة مرحّلة (قسط فعلي أو تشغيل شهري بصفر إنتاج) لا تقبل
    # إنتاجًا رجعيًا؛ وإلا ضاع خارج الإهلاك بصمت لأن الحساب يبدأ
    # من آخر فترة مرحّلة. الإنتاج بعد آخر فترة مرحّلة مقبول.
    if (
        _effective_depreciations()
        .filter(
            asset=asset,
            component=component,
            period_date__gte=production_date,
        )
        .exists()
        or AssetDepreciationRun.objects.filter(
            asset=asset,
            component=component,
            period_date__gte=production_date,
        ).exists()
    ):
        raise ValueError("لا يمكن تسجيل إنتاج بتاريخ داخل فترة إهلاك مرحّلة — سجّله بتاريخ لاحق لآخر فترة مرحّلة.")
    production = AssetProduction.objects.create(
        asset=asset,
        component=component,
        production_date=production_date,
        units=units,
        notes=notes or "",
        created_by=user,
    )
    # الإنتاج يستهلك عمر الأصل بالوحدات — يُسجَّل من أدخله وبأي كمية.
    log_action(
        user=user,
        company=asset.company,
        action="update",
        resource_type="asset",
        object_id=asset.pk,
        branch=asset.branch,
        label=f"{asset.code} — {asset.name_ar} (إنتاج)",
        details={
            "event": "record_production",
            "production": production.pk,
            "units": str(units),
            "production_date": str(production_date),
            "component": component.pk if component is not None else None,
        },
    )
    return production


# ------------------------------------------------------- انخفاض قيمة وإعادة تقييم
def _unit_cost_and_salvage(asset: Asset, component):
    for comp, cost, salvage, _life, _start in asset.units():
        if (comp.pk if comp else None) == (component.pk if component else None):
            return cost, salvage
    if component is None:
        return asset.base_cost, asset.salvage_value
    return component.original_cost, component.salvage_value


def _apply_cost_change(asset: Asset, component, delta: Decimal):
    """تغيير تكلفة وحدة بمقدار delta (موجب = زيادة) مع صيانة الإجمالي."""
    if component is None:
        asset.base_cost = _q(Decimal(str(asset.base_cost)) + delta)
        asset.save(update_fields=["base_cost"])
    else:
        component.original_cost = _q(Decimal(str(component.original_cost)) + delta)
        component.save(update_fields=["original_cost"])
    sync_asset_cost(asset)


def _additional_capitalization_invoices(asset: Asset):
    """فواتير اقتناء لاحقة رسملت تكلفة إضافية فوق أساس قائم.

    الفاتورة الأولى هي تكلفة الاقتناء نفسها، وما يليها حتى بداية
    الإهلاك جزء منها؛ أما فاتورة تحسين بعد بداية الإهلاك فحدث
    رسملة مستقل بتاريخها ولو لم يُرحَّل قسط بعد أو كان تاريخها
    مساويًا لتاريخ قسط — لا تُعامل كأنها موجودة منذ البداية،
    ولا تدخل في القيمة التاريخية لأي حدث يسبق تاريخها. تُرجع
    [(التاريخ، الإجمالي)] مرتبة زمنيًا، وفواتير استبدال
    المكونات مستثناة دائمًا.
    """
    from purchasing.models import PurchaseInvoice

    invoices = list(
        PurchaseInvoice.objects.filter(asset=asset, status=PurchaseInvoice.Status.POSTED)
        .exclude(asset_replacements__isnull=False)
        .order_by("invoice_date", "id")
    )
    if len(invoices) < 2:
        return []
    result = []
    for invoice in invoices[1:]:
        has_prior_history = (
            asset.depreciations.filter(period_date__lt=invoice.invoice_date, journal_entry__status="POSTED").exists()
            or asset.adjustments.filter(event_date__lt=invoice.invoice_date).exists()
            or asset.impairment_reversals.filter(
                status=AssetImpairmentReversal.Status.POSTED, event_date__lt=invoice.invoice_date
            ).exists()
        )
        if has_prior_history or invoice.invoice_date > asset.depreciation_start_date:
            result.append((invoice.invoice_date, _q(invoice.total)))
    return result


def recalculate_depreciation_after_capitalization(asset: Asset, invoice_date, user=None):
    """إعادة حساب الأقساط المرحّلة بعد تاريخ فاتورة تحسين مرسملة.

    قسط تاريخه مساوٍ لتاريخ الفاتورة لا يُعاد حسابه: التحسين يسري
    بعد ذلك القسط، فلا يدخل في فترته. الأقساط اللاحقة تُعاد
    حسابها مقسومة عند تاريخ الفاتورة."""
    if any(day == invoice_date for day, _total in _additional_capitalization_invoices(asset)):
        _recalculate_later_depreciation(asset, None, invoice_date, user=user)


def _historical_unit_value(asset, component, event_date):
    """(تكلفة الوحدة، مجمعها، قيمتها الدفترية) كما في تاريخ الحدث.

    تُبنى القيمة التاريخية من الأحداث حتى التاريخ فقط، متجاهلة
    إهلاكًا/تعديلات لاحقة مسجلة فعلًا: التكلفة الحالية تُرجَع
    بطرح فروق إعادة التقييم اللاحقة للتاريخ وفواتير الاقتناء
    الإضافية اللاحقة له (فاتورة أبريل لا تدخل في قيمة مارس)،
    والمجمع يجمع الإهلاك والانخفاضات حتى التاريخ ناقص عكسات
    الاضمحلال حتى التاريخ.
    هكذا إعادة تقييم مؤرخة مارس بعد ترحيل إهلاك أبريل/مايو تُحسب
    على قيمة مارس لا على القيمة الحالية المتأثرة بهما.
    """
    cost, salvage = _unit_cost_and_salvage(asset, component)
    cost = Decimal(str(cost))
    adjustments = list(asset.adjustments.filter(component=component).prefetch_related("reversals"))
    for adj in adjustments:
        if adj.kind != AssetAdjustment.Kind.REVALUATION:
            continue
        delta = _q(adj.amount) if _is_revaluation_up(adj) else -_q(adj.amount)
        # التكلفة الحالية تحمل أثر التعديل ما لم يُعكس بمستند عكس مرحّل.
        # والقيمة التاريخية تحمله فقط في الفترة التي كان ساريًا فيها
        # (من تاريخه حتى تاريخ عكسه) — الفرق بين الحالتين يُعدَّل هنا.
        reversed_on = _posted_reversal_date(adj)
        if reversed_on is not None:
            # العكس تصحيح خطأ لا حدث لاحق: التقييم الملغى لا أثر له في أي
            # تاريخ، لا في القيمة الحالية ولا في القيمة التاريخية لفترة
            # سريانه — وإلا حُسبت أقساط تلك الفترة على أساس أُلغي من الدفاتر.
            continue
        in_effect_at_date = adj.event_date <= event_date
        in_current_cost = True
        if in_effect_at_date and not in_current_cost:
            cost += delta
        elif not in_effect_at_date and in_current_cost:
            cost -= delta
    if component is None:
        # الرسملة الإضافية تُضاف للجزء الأساسي دائمًا (انظر
        # _apply_register_cost_delta) فلا تمس تكلفة المكونات.
        for invoice_date, total in _additional_capitalization_invoices(asset):
            if invoice_date > event_date:
                cost -= total
    cost = max(ZERO, cost)
    accumulated = (
        asset.depreciations.filter(
            component=component, period_date__lte=event_date, journal_entry__status="POSTED"
        ).aggregate(total=Sum("amount"))["total"]
        or ZERO
    )
    for adj in adjustments:
        if adj.kind != AssetAdjustment.Kind.IMPAIRMENT or adj.event_date > event_date:
            continue
        reversed_on = _posted_reversal_date(adj)
        # انخفاض قيمة عُكس قبل هذا التاريخ لم يبق منه أثر في المجمع.
        if reversed_on is not None and reversed_on <= event_date:
            continue
        accumulated += _q(adj.amount)
    accumulated -= (
        asset.impairment_reversals.filter(
            component=component,
            status=AssetImpairmentReversal.Status.POSTED,
            event_date__lte=event_date,
        ).aggregate(total=Sum("reversal_amount"))["total"]
        or ZERO
    )
    accumulated = _q(accumulated)
    return cost, salvage, accumulated, _q(cost - accumulated)


def _check_adjustment_date(asset, component, event_date, label):
    """رفض ما يكسر التسلسل فعلًا فقط: قبل الاقتناء/بداية إهلاك
    الوحدة، أو على/بعد استبعادها. ما عدا ذلك يُحسب تاريخيًا."""
    # AST-3: لا حدث قيمة بتاريخ مستقبلي — اضمحلال أو إعادة تقييم مؤرخة في
    # المستقبل كانت تُخصم/تُضاف في أرصدة اليوم قبل حدوثها.
    if event_date > clock_today():
        raise ValueError(f"تاريخ {label} ({event_date}) في المستقبل — لا يُسجَّل حدث قيمة بتاريخ لم يأت بعد.")
    start = asset.depreciation_start_date
    if component is not None and component.depreciation_start_date:
        start = component.depreciation_start_date
    if event_date < asset.acquisition_date or event_date < start:
        raise ValueError(f"تاريخ {label} ({event_date}) يسبق اقتناء الأصل/بداية إهلاكه ({start}).")
    disposal = (
        asset.disposals.filter(component=component, disposal_date__lte=event_date, reversal_journal__isnull=True)
        .order_by("disposal_date")
        .values_list("disposal_date", flat=True)
        .first()
    )
    if disposal:
        raise ValueError(f"لا يمكن تسجيل {label} بتاريخ {event_date} — الوحدة مستبعَدة منذ {disposal}.")


def _check_no_later_value_events(asset, component, event_date, label):
    """رفض تعديل قيمة مؤرخ قبل أحداث قيمة/استبعاد لاحقة مسجلة فعلًا.

    إعادة حساب أقساط الإهلاك اللاحقة ممكنة ونفعلها، أما تعديل قيمة
    لاحق (اضمحلال/إعادة تقييم/عكس) أو استبعاد/استبدال لاحق فقد بُني
    على القيمة قبل هذا التعديل — إدخال تعديل قبله بصمت يفسد أساسه،
    فيُرفض حتى يُعكس اللاحق أولًا أو يُسجَّل التعديل بتاريخ أحدث.
    """
    later_adjustment = asset.adjustments.filter(component=component, event_date__gt=event_date).exists()
    later_reversal = asset.impairment_reversals.filter(
        component=component,
        status=AssetImpairmentReversal.Status.POSTED,
        event_date__gt=event_date,
    ).exists()
    if later_adjustment or later_reversal:
        raise ValueError(
            f"لا يمكن تسجيل {label} بتاريخ {event_date} — توجد تعديلات قيمة بتاريخ لاحق "
            "بُنيت على القيمة الحالية؛ اعكسها أولًا أو سجّل التعديل بتاريخ أحدث منها."
        )
    disposal_q = Q(component=component) if component is not None else Q(component__isnull=True)
    if component is not None:
        disposal_q |= Q(component__isnull=True)
    if asset.disposals.filter(disposal_q, disposal_date__gt=event_date, reversal_journal__isnull=True).exists():
        raise ValueError(
            f"لا يمكن تسجيل {label} بتاريخ {event_date} — الوحدة مستبعَدة بتاريخ لاحق "
            "وحُسب ربح/خسارة استبعادها على القيمة الحالية."
        )
    if (
        component is not None
        and asset.replacements.filter(old_component=component, replacement_date__gt=event_date).exists()
    ):
        raise ValueError(
            f"لا يمكن تسجيل {label} بتاريخ {event_date} — المكوّن مستبدَل بتاريخ لاحق "
            "وحُسبت خسارة تقاعده على القيمة الحالية."
        )


def _recalculate_later_depreciation(asset, component, event_date, user=None):
    """إعادة حساب أقساط إهلاك الوحدة المرحّلة بعد تاريخ حدث القيمة.

    القاعدة: **الماضي كما رُحّل، والمستقبل على القيمة المصححة**، والثابت
    الذي يحكم الاثنين: مجموع الجدول = رصيد مجمع الإهلاك في الأستاذ في أي
    تاريخ، ومجموع العمر كله = التكلفة − التخريدية عند نهاية العمر.

    - قسط في **فترة مفتوحة**: يُعاد حسابه بالمعدل المعدَّل (القيمة الدفترية
      بعد الحدث على العمر المتبقي)، والفرق يُرحَّل بقيد تصحيح بتاريخ القسط
      نفسه (مدين/دائن مصروف الإهلاك مقابل المجمع) فيبقى القيد الأصلي وقيد
      التصحيح ظاهرين، ويُحدَّث مبلغ سطر القسط فيطابق السجلُّ دفترَ الأستاذ.
      قسط صار صفرًا يُحذف سطره ويبقى قيد تصحيحه عاكسًا مبلغه كاملًا.
    - قسط في **فترة مقفلة**: لا يُمس — لا مبلغه ولا قيده. الفرق بين ما
      رُحّل وما تحسبه الأحداث يُجمَّع ويُحمَّل على الأقساط المفتوحة اللاحقة
      (تعديل تقدير بعد الإقفال: تعدّل المستقبل لا الماضي)، فتنزل الأقساط
      الجاية بمقدار الفرق وتنتهي القيمة الدفترية على التخريدية بالضبط.
      لا سطر تصحيح سالب ولا صف مكرر ولا ميجريشن.
    """
    rows = list(
        _effective_depreciations()
        .filter(asset=asset, component=component, period_date__gt=event_date)
        .order_by("period_date", "id")
    )
    if not rows:
        return
    _cost, _salvage, _life, start = _unit_params(asset, component)
    previous = (
        _effective_depreciations()
        .filter(asset=asset, component=component, period_date__lte=event_date)
        .order_by("-period_date", "-id")
        .first()
    )
    # فرق التصحيح الذي وقع في فترة مقفلة لا يُرحَّل قيدًا رجعيًا ولا يُكتب
    # على سطرها: السنة المقفلة تبقى كما رُحّلت في الأستاذ وفي جدولها معًا.
    # الفرق يُحمَّل على الأقساط اللاحقة (تعديل تقدير مستقبلي): كل قسط مفتوح
    # يُحسب من القيمة الدفترية **الفعلية** المُرحّلة لا من المقترحة، فينتهي
    # العمر على التخريدية بالضبط ويظل مجموع الجدول مساويًا لرصيد الأستاذ في
    # أي تاريخ، بلا سطر سالب ولا صف مكرر.
    for row in rows:
        if first_open_entry_date(asset.company, row.period_date) != row.period_date:
            previous = row
            continue
        interval_start = previous.period_date + timedelta(days=1) if previous else start
        correct = _depreciation_charge(asset, component, interval_start, row.period_date)
        delta = _q(correct - row.amount)
        if delta != 0:
            if delta > 0:
                lines = [
                    {"account": asset.depreciation_expense_account, "debit": delta, "credit": ZERO},
                    {"account": asset.accumulated_depreciation_account, "debit": ZERO, "credit": delta},
                ]
            else:
                lines = [
                    {"account": asset.accumulated_depreciation_account, "debit": -delta, "credit": ZERO},
                    {"account": asset.depreciation_expense_account, "debit": ZERO, "credit": -delta},
                ]
            # فترة القسط قد تكون أُقفلت بعد ترحيله: التصحيح يُرحَّل في أول
            # يوم مفتوح (نفس قاعدة عكس الفاتورة المجمعة وعكس الاستحقاقات)
            # بدل أن يفشل العكس كله ويبقى المستند بلا مسار تصحيح.
            correction_date = first_open_entry_date(asset.company, row.period_date)
            post_journal(
                company=asset.company,
                entry_date=correction_date,
                description=(
                    f"تصحيح إهلاك الأصل {asset.name_ar} عن فترة {row.period_date} بعد تعديل قيمة بتاريخ {event_date}"
                    + (
                        ""
                        if correction_date == row.period_date
                        else f" — رُحّل في {correction_date} لأن فترة القسط مقفلة"
                    )
                ),
                lines=lines,
                source_type="asset_depreciation_correction",
                source_id=str(asset.pk),
                created_by=user,
                branch=asset.branch,
            )
        if correct == 0:
            row.delete()
        elif delta != 0:
            row.amount = correct
            row.save(update_fields=["amount"])
        previous = row


def _assert_value_unit_exists(asset: Asset, component, label: str):
    """وحدة أساسية صفرية مع مكوّنات نشطة ليست وحدة قيمة.

    أصل مكوّناته كاملًا (base_cost صفر): حدث قيمة بلا اختيار مكوّن كان
    يقع على «الجزء الأساسي» الوهمي — الاضمحلال يُرفض بقيمة دفترية صفر،
    وإعادة التقييم إلى قيمة الأصل تخلق أساسيًا جديدًا فوق المكوّنات
    فتتضاعف التكلفة (300,000 مكوّنات + تقييم 330,000 = 630,000).
    الحل اختيار المكوّن نفسه، لا حدث على وحدة لا تكلفة لها.
    """
    if component is not None:
        return
    if Decimal(str(asset.base_cost or 0)) > 0:
        return
    if asset.components.filter(status=AssetComponent.Status.ACTIVE).exists():
        raise ValueError(
            f"تكلفة هذا الأصل موزعة كلها على مكوّناته والجزء الأساسي صفر — "
            f"اختر المكوّن المقصود بـ{label} بدل الجزء الأساسي."
        )


@transaction.atomic
def record_impairment(asset: Asset, amount, event_date, user=None, component=None, notes="") -> AssetAdjustment:
    """انخفاض قيمة (اضمحلال): مدين مصروف الإهلاك / دائن مجمع الإهلاك.

    يخفض القيمة الدفترية عبر المجمع (accumulated_for_unit يشمل
    الانخفاضات)، ولا يغيّر التكلفة الأصلية. المبلغ لا يتجاوز القيمة
    الدفترية للوحدة.
    """
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.status != Asset.Status.ACTIVE or not asset.is_acquired:
        raise ValueError("الأصل غير نشط أو لم يُقتنَ بعد.")
    amount = _q(amount)
    if amount <= 0:
        raise ValueError("مبلغ الانخفاض يجب أن يكون أكبر من صفر.")
    event_date = _as_date(event_date, "تاريخ الانخفاض")
    if component is not None:
        component = AssetComponent.objects.select_for_update().get(pk=component.pk)
        if component.asset_id != asset.pk:
            raise ValueError("المكوّن لا يتبع هذا الأصل.")
        if component.status != AssetComponent.Status.ACTIVE:
            raise ValueError("المكوّن غير نشط (مستبعد أو مستبدَل) — لا انخفاض قيمة على وحدة خارج السجل.")
    _assert_value_unit_exists(asset, component, "انخفاض القيمة")
    _check_adjustment_date(asset, component, event_date, "انخفاض القيمة")
    _check_no_later_value_events(asset, component, event_date, "انخفاض القيمة")
    _cost, _salv, _acc, historical_nbv = _historical_unit_value(asset, component, event_date)
    # الحد هو القيمة التاريخية في تاريخ الحدث فقط: أقساط الإهلاك
    # اللاحقة المسجلة تُعاد حسابها على الأساس الجديد بعد الاضمحلال،
    # فلا تكون سقفًا إضافيًا على مبلغه.
    if amount > historical_nbv:
        raise ValueError(f"مبلغ الانخفاض ({amount}) يتجاوز القيمة الدفترية في تاريخ الحدث ({historical_nbv}).")
    # القيمة الدفترية لا تنزل تحت التخريدية: الاستبعاد يقصّ المجمع عند
    # (التكلفة − التخريدية)، فاضمحلال يهبط تحت التخريدية يترك فرقًا
    # دائنًا معلقًا على المجمع بعد إقفال الأصل.
    salvage_floor = max(ZERO, historical_nbv - Decimal(str(_salv)))
    if amount > salvage_floor:
        raise ValueError(
            f"مبلغ الانخفاض ({amount}) يتجاوز القيمة الدفترية فوق التخريدية ({salvage_floor}); "
            "الانخفاض لا يهبط بالقيمة الدفترية تحت القيمة التخريدية."
        )
    entry = post_journal(
        company=asset.company,
        entry_date=event_date,
        description=f"انخفاض قيمة الأصل {asset.name_ar}",
        lines=[
            {"account": asset.depreciation_expense_account, "debit": amount, "credit": ZERO},
            {"account": asset.accumulated_depreciation_account, "debit": ZERO, "credit": amount},
        ],
        source_type="asset_impairment",
        source_id=str(asset.pk),
        created_by=user,
        branch=asset.branch,
    )
    adjustment = AssetAdjustment.objects.create(
        asset=asset,
        component=component,
        kind=AssetAdjustment.Kind.IMPAIRMENT,
        event_date=event_date,
        amount=amount,
        notes=notes or "",
        journal_entry=entry,
        created_by=user,
    )
    _recalculate_later_depreciation(asset, component, event_date, user=user)
    log_action(
        user=user,
        company=asset.company,
        action="post",
        resource_type="asset",
        object_id=asset.pk,
        branch=asset.branch,
        label=f"{asset.code} — {asset.name_ar} (انخفاض قيمة)",
        details={"amount": str(amount)},
    )
    return adjustment


@transaction.atomic
def record_revaluation(
    asset: Asset, new_book_value, event_date, user=None, component=None, notes=""
) -> AssetAdjustment:
    """إعادة تقييم وحدة إلى قيمة دفترية جديدة.

    - زيادة: مدين حساب الأصل / دائن احتياطي إعادة التقييم (3210).
    - نقص: مدين الاحتياطي (بحد أقصاه رصيد الاحتياطي المتراكم للوحدة)
      ثم مدين مصروف الإهلاك للباقي / دائن حساب الأصل.
    تكلفة الوحدة تُعدَّل بالفرق نفسه، فتبقى القيمة الدفترية = التكلفة
    − المجمع صحيحة بعد التقييم.
    """
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.status != Asset.Status.ACTIVE or not asset.is_acquired:
        raise ValueError("الأصل غير نشط أو لم يُقتنَ بعد.")
    new_book_value = _q(new_book_value)
    if new_book_value < 0:
        raise ValueError("القيمة الدفترية الجديدة لا يمكن أن تكون سالبة.")
    event_date = _as_date(event_date, "تاريخ إعادة التقييم")
    if component is not None:
        component = AssetComponent.objects.select_for_update().get(pk=component.pk)
        if component.asset_id != asset.pk:
            raise ValueError("المكوّن لا يتبع هذا الأصل.")
        if component.status != AssetComponent.Status.ACTIVE:
            raise ValueError("المكوّن غير نشط (مستبعد أو مستبدَل) — لا إعادة تقييم على وحدة خارج السجل.")
    _assert_value_unit_exists(asset, component, "إعادة التقييم")
    _check_adjustment_date(asset, component, event_date, "إعادة التقييم")
    _check_no_later_value_events(asset, component, event_date, "إعادة التقييم")
    cost, salvage, _acc, historical_nbv = _historical_unit_value(asset, component, event_date)
    delta = new_book_value - historical_nbv
    if delta == 0:
        raise ValueError("القيمة الجديدة تساوي القيمة الدفترية في تاريخ الحدث.")
    surplus_account = get_or_create_account(asset.company, ACCT_REVALUATION_SURPLUS)
    to_expense = ZERO
    to_surplus = ZERO
    if delta > 0:
        # الزيادة ترد أولًا الانخفاضات السابقة المحمّلة على قائمة الدخل
        # (في حدود ما اتحمّل فعلًا ولم يُردّ بعد)، والباقي إلى احتياطي
        # إعادة التقييم. تحميل الزيادة كلها على الاحتياطي كان يترك
        # خسارة الانخفاض في قائمة الدخل ومعها فائض احتياطي بلا أصل.
        refundable = _impairment_refundable(asset, component, as_of=event_date)
        to_expense = min(delta, refundable)
        to_surplus = delta - to_expense
        lines = [{"account": asset.asset_account, "debit": delta, "credit": ZERO}]
        if to_expense > 0:
            lines.append({"account": asset.depreciation_expense_account, "debit": ZERO, "credit": to_expense})
        if to_surplus > 0:
            lines.append({"account": surplus_account, "debit": ZERO, "credit": to_surplus})
    else:
        decrease = -delta
        # رصيد الاحتياطي = صافي زيادات إعادة التقييم السابقة للوحدة.
        surplus = _revaluation_surplus(asset, component, as_of=event_date)
        from_surplus = min(decrease, max(surplus, ZERO))
        from_expense = decrease - from_surplus
        lines = []
        if from_surplus > 0:
            lines.append({"account": surplus_account, "debit": from_surplus, "credit": ZERO})
        if from_expense > 0:
            lines.append({"account": asset.depreciation_expense_account, "debit": from_expense, "credit": ZERO})
        lines.append({"account": asset.asset_account, "debit": ZERO, "credit": decrease})
    new_cost = Decimal(str(cost)) + delta
    # الحد على القيمة الدفترية الجديدة نفسها لا على التكلفة: الفحص على
    # التكلفة كان يمرّ ما دام المجمع موجبًا، فتهبط القيمة الدفترية تحت
    # التخريدية (20000 مقابل تخريدية 30000) ولا يُهلك الباقي أبدًا.
    if new_book_value < Decimal(str(salvage)):
        raise ValueError("القيمة الدفترية الجديدة تقل عن القيمة التخريدية للوحدة.")
    if new_cost < Decimal(str(salvage)):
        raise ValueError("القيمة الجديدة تقل عن القيمة التخريدية للوحدة.")
    entry = post_journal(
        company=asset.company,
        entry_date=event_date,
        description=f"إعادة تقييم الأصل {asset.name_ar} إلى {new_book_value}",
        lines=lines,
        source_type="asset_revaluation",
        source_id=str(asset.pk),
        created_by=user,
        branch=asset.branch,
    )
    _apply_cost_change(asset, component, delta)
    adjustment = AssetAdjustment.objects.create(
        asset=asset,
        component=component,
        kind=AssetAdjustment.Kind.REVALUATION,
        event_date=event_date,
        amount=abs(delta),
        new_book_value=new_book_value,
        to_expense=to_expense,
        to_surplus=to_surplus,
        notes=notes or "",
        journal_entry=entry,
        created_by=user,
    )
    _recalculate_later_depreciation(asset, component, event_date, user=user)
    log_action(
        user=user,
        company=asset.company,
        action="post",
        resource_type="asset",
        object_id=asset.pk,
        branch=asset.branch,
        label=f"{asset.code} — {asset.name_ar} (إعادة تقييم)",
        details={"new_book_value": str(new_book_value), "delta": str(delta)},
    )
    return adjustment


def _revaluation_surplus(asset: Asset, component, as_of=None) -> Decimal:
    """رصيد احتياطي إعادة التقييم للوحدة = صافي ما قُيّد فعلًا على حساب
    الاحتياطي (3210) في قيود إعادة تقييمها: دائن − مدين (لا يقل عن صفر).
    as_of يقصره على ما حتى تاريخ الحدث عند إعادة تقييم مؤرخة في الماضي.

    كان يُجمع `amount` (كامل فرق إعادة التقييم) فيُحتسب الجزء الذي رُدّ إلى
    قائمة الدخل احتياطيًا، فيُستهلك الاحتياطي مرتين ويصير الحساب مدينًا
    بلا رصيد يقابله في الأستاذ.
    """
    from accounting.models import JournalLine

    rows = AssetAdjustment.objects.filter(asset=asset, component=component, kind=AssetAdjustment.Kind.REVALUATION)
    if as_of is not None:
        rows = rows.filter(event_date__lte=as_of)
    entry_ids = [row.journal_entry_id for row in rows if row.journal_entry_id]
    if not entry_ids:
        return ZERO
    totals = JournalLine.objects.filter(
        entry_id__in=entry_ids,
        account__code=ACCT_REVALUATION_SURPLUS,
        entry__status__in=("POSTED", "REVERSED"),
    ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
    balance = (totals["credit"] or ZERO) - (totals["debit"] or ZERO)
    return max(_q(balance), ZERO)


def _is_revaluation_up(adjustment: AssetAdjustment) -> bool:
    """هل كان تعديل إعادة التقييم زيادة؟

    يُستدل من القيد: الزيادة تُدين حساب الأصل، والنقص يُدائنه. كان
    الاستدلال على دائن 3210، وهو لا يصلح لزيادة ردّت انخفاضًا سابقًا
    بالكامل فلم يبقَ لها قيد على الاحتياطي.
    """
    return adjustment.journal_entry.lines.filter(account_id=adjustment.asset.asset_account_id, debit__gt=0).exists()


def _impairment_refundable(asset: Asset, component, as_of=None) -> Decimal:
    """رصيد الانخفاضات المحمّلة على قائمة الدخل ولم تُردّ بعد للوحدة.

    = مجموع تعديلات الاضمحلال حتى تاريخ الحدث − ما رُدّ منها في
    زيادات إعادة تقييم سابقة (to_expense) − عكسات الاضمحلال المرحّلة.
    إغفال عكس الاضمحلال كان يترك الرصيد القابل للرد كاملًا بعد أن رُدّ
    جزء منه بمستند عكس، فتُردّ الزيادة اللاحقة خسارةً أُعيدت فعلًا.
    لا يقل عن صفر.
    """
    impairments = AssetAdjustment.objects.filter(asset=asset, component=component, kind=AssetAdjustment.Kind.IMPAIRMENT)
    refunds = AssetAdjustment.objects.filter(asset=asset, component=component, kind=AssetAdjustment.Kind.REVALUATION)
    if as_of is not None:
        impairments = impairments.filter(event_date__lte=as_of)
        refunds = refunds.filter(event_date__lte=as_of)
    reversals = AssetImpairmentReversal.objects.filter(
        asset=asset, component=component, status=AssetImpairmentReversal.Status.POSTED
    )
    if as_of is not None:
        reversals = reversals.filter(event_date__lte=as_of)
    charged = sum((_q(row.amount) for row in impairments), ZERO)
    refunded = sum((_q(row.to_expense) for row in refunds), ZERO)
    reversed_amount = sum((_q(row.reversal_amount) for row in reversals), ZERO)
    return max(charged - refunded - reversed_amount, ZERO)


# ------------------------------------------------------- عكس الاضمحلال
def _money_or_raise(value, field_name) -> Decimal:
    try:
        return _q(value)
    except Exception:
        raise ValueError(f"أدخل {field_name} صحيحًا.") from None


def _unit_params(asset: Asset, component):
    """(التكلفة، التخريدية، العمر بالشهور، بداية الإهلاك) لوحدة."""
    for comp, cost, salvage, life, start in asset.units():
        if (comp.pk if comp else None) == (component.pk if component else None):
            return cost, salvage, life, start
    if component is None:
        return asset.base_cost, asset.salvage_value, asset.useful_life_months, asset.depreciation_start_date
    return (
        component.original_cost,
        component.salvage_value,
        component.useful_life_months,
        component.depreciation_start_date or asset.depreciation_start_date,
    )


def _net_impairment_outstanding(asset: Asset, component) -> Decimal:
    """صافي الاضمحلال القائم للوحدة = الاضمحلالات − عكساتها المرحّلة."""
    impaired = (
        asset.adjustments.filter(
            component=component,
            kind=AssetAdjustment.Kind.IMPAIRMENT,
        ).aggregate(total=Sum("amount"))["total"]
        or ZERO
    )
    reversed_amount = (
        asset.impairment_reversals.filter(
            component=component,
            status=AssetImpairmentReversal.Status.POSTED,
        ).aggregate(total=Sum("reversal_amount"))["total"]
        or ZERO
    )
    return _q(Decimal(str(impaired)) - Decimal(str(reversed_amount)))


def _hypothetical_book_value(asset: Asset, component, as_of) -> Decimal:
    """القيمة الدفترية الافتراضية لو لم يحدث اضمحلال أصلًا حتى التاريخ.

    التكلفة − الإهلاك الذي كان سيُرحَّل من بداية الإهلاك حتى `as_of`
    بطريقة الأصل نفسها (قسط ثابت بتناسب الأيام، متناقص على قيمة
    دفترية لم يمسّها الاضمحلال، وحدات إنتاج من الإنتاج الفعلي)،
    بسقف القيمة القابلة للإهلاك. هذا هو سقف العكس: القيمة بعد العكس
    لا تتجاوزه أبدًا مهما علت القيمة القابلة للاسترداد.
    """
    cost, salvage, life, start = _unit_params(asset, component)
    cost, salvage = Decimal(str(cost)), Decimal(str(salvage))
    if as_of < start:
        return _q(cost)
    method = asset.depreciation_method
    if method == Asset.Method.UNITS_OF_PRODUCTION:
        per_unit = _per_unit_rate(cost, salvage, _unit_total_units(asset, component))
    elif method == Asset.Method.DECLINING_BALANCE:
        rate = Decimal(str(asset.declining_rate or "0")) / Decimal("100")
        if rate <= 0:
            raise ValueError("معدل الإهلاك المتناقص يجب أن يكون أكبر من صفر.")
    else:
        monthly = monthly_amount(cost, salvage, life)
    total = ZERO
    book_value = cost
    cursor = start
    while cursor <= as_of:
        days_in_month = calendar.monthrange(cursor.year, cursor.month)[1]
        month_end = date(cursor.year, cursor.month, days_in_month)
        seg_end = min(month_end, as_of)
        days = (seg_end - cursor).days + 1
        if method == Asset.Method.UNITS_OF_PRODUCTION:
            units = (
                AssetProduction.objects.filter(
                    asset=asset,
                    component=component,
                    production_date__gte=cursor,
                    production_date__lte=seg_end,
                ).aggregate(total=Sum("units"))["total"]
                or ZERO
            )
            charge = per_unit * Decimal(str(units))
        elif method == Asset.Method.DECLINING_BALANCE:
            charge = book_value * rate / Decimal(life) * Decimal(days) / Decimal(days_in_month)
            book_value -= charge
        else:
            charge = monthly * Decimal(days) / Decimal(days_in_month)
        total += charge
        cursor = seg_end + timedelta(days=1)
    hypothetical_depreciation = min(_q(total), max(ZERO, cost - salvage))
    return _q(cost - hypothetical_depreciation)


def _validate_impairment_reversal_unit(asset: Asset, component, event_date):
    if asset.status != Asset.Status.ACTIVE or not asset.is_acquired:
        raise ValueError("الأصل غير نشط أو لم يُقتنَ بعد.")
    if component is not None:
        if component.asset_id != asset.pk:
            raise ValueError("المكوّن لا يتبع هذا الأصل.")
        if component.status != AssetComponent.Status.ACTIVE:
            raise ValueError("المكوّن غير نشط.")
    _assert_value_unit_exists(asset, component, "عكس الاضمحلال")
    if asset.adjustments.filter(component=component, kind=AssetAdjustment.Kind.REVALUATION).exists():
        # أصل معاد تقييمه: عكس اضمحلاله يُعالج عبر احتياطي إعادة
        # التقييم لا دخلًا — خارج نطاق هذا المستند، ولا يُرحَّل خطأً.
        raise ValueError("هذه الوحدة أُعيد تقييمها؛ عكس اضمحلالها يُعالج عبر إعادة التقييم لا من هنا.")
    latest_impairment = (
        asset.adjustments.filter(component=component, kind=AssetAdjustment.Kind.IMPAIRMENT)
        .order_by("-event_date", "-id")
        .first()
    )
    if latest_impairment is None or _net_impairment_outstanding(asset, component) <= 0:
        raise ValueError("لا يوجد اضمحلال قائم لهذه الوحدة لعكسه.")
    if event_date < latest_impairment.event_date:
        raise ValueError("تاريخ عكس الاضمحلال يسبق تاريخ الاضمحلال نفسه.")
    _check_no_later_depreciation(asset, component, event_date)
    if asset.adjustments.filter(component=component, event_date__gt=event_date).exists():
        raise ValueError("توجد تعديلات قيمة بتاريخ لاحق؛ لا يمكن عكس الاضمحلال بتاريخ أسبق.")
    if asset.impairment_reversals.filter(
        component=component,
        status=AssetImpairmentReversal.Status.POSTED,
        event_date__gt=event_date,
    ).exists():
        raise ValueError("يوجد عكس اضمحلال مرحّل بتاريخ لاحق؛ لا يمكن العكس بتاريخ أسبق.")
    return latest_impairment


def _impairment_reversal_snapshot(asset, component, recoverable_value, event_date, *, depreciation_due=ZERO):
    """لقطة الحساب: قبل العكس، الافتراضية، ومبلغ العكس المسقوف.

    مبلغ العكس = الأقل من (القابلة للاسترداد، الافتراضية بلا اضمحلال)
    − القيمة قبل العكس، وبحد أقصى صافي الاضمحلال القائم.
    `depreciation_due` قسط مستحق حتى التاريخ لم يُرحَّل بعد (معاينة
    المسودة) — يُخصم من القيمة قبل العكس حتى تطابق المعاينة الترحيل.
    """
    cost, _salvage, _life, _start = _unit_params(asset, component)
    carrying_before = _q(Decimal(str(cost)) - asset.accumulated_for_unit(component) - Decimal(str(depreciation_due)))
    hypothetical = _hypothetical_book_value(asset, component, event_date)
    target = min(recoverable_value, hypothetical)
    amount = _q(min(target - carrying_before, _net_impairment_outstanding(asset, component)))
    if amount <= 0:
        raise ValueError(
            f"لا عكس مستحقًا: القيمة الدفترية قبل العكس ({carrying_before}) لا تقل عن "
            f"الأقل من القابلة للاسترداد ({recoverable_value}) والافتراضية بلا اضمحلال ({hypothetical})."
        )
    return {
        "carrying_amount_before": carrying_before,
        "hypothetical_book_value": hypothetical,
        "reversal_amount": amount,
    }


@transaction.atomic
def create_impairment_reversal(
    asset: Asset, recoverable_value, event_date, user=None, component=None, notes="", branch=None
) -> AssetImpairmentReversal:
    """إنشاء مسودة عكس اضمحلال بلقطة محسوبة — بلا قيد حتى الترحيل.

    المعاينة تخصم قسط الإهلاك المستحق حتى تاريخ العكس (غير المرحّل
    بعد) من القيمة قبل العكس، لأن الترحيل يرحّل ذلك القسط أولًا؛
    فتطابق أرقام المسودة أرقام الترحيل ما لم تتغير الحركات بينهما.
    """
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    _assert_branch_scope(asset.branch, branch, "عكس الاضمحلال")
    recoverable_value = _money_or_raise(recoverable_value, "القيمة القابلة للاسترداد")
    if recoverable_value < 0:
        raise ValueError("القيمة القابلة للاسترداد لا يمكن أن تكون سالبة.")
    event_date = _as_date(event_date, "تاريخ عكس الاضمحلال")
    latest_impairment = _validate_impairment_reversal_unit(asset, component, event_date)
    snapshot = _impairment_reversal_snapshot(
        asset,
        component,
        recoverable_value,
        event_date,
        depreciation_due=_unit_due(asset, component, event_date),
    )
    return AssetImpairmentReversal.objects.create(
        asset=asset,
        component=component,
        impairment=latest_impairment,
        event_date=event_date,
        recoverable_value=recoverable_value,
        notes=notes or "",
        created_by=user,
        **snapshot,
    )


@transaction.atomic
def post_impairment_reversal(reversal: AssetImpairmentReversal, user=None, branch=None) -> AssetImpairmentReversal:
    """ترحيل عكس الاضمحلال: قسط الإهلاك حتى التاريخ أولًا (كما في
    الاستبعاد)، ثم إعادة حساب اللقطة، ثم قيد الدخل: مدين مجمع
    الإهلاك / دائن إيرادات أخرى (4200). إعادة الحساب لحظة الترحيل
    تعني أن مسودة قديمة لا تستطيع تجاوز السقف الافتراضي أبدًا."""
    reversal = (
        AssetImpairmentReversal.objects.select_for_update(of=("self",))
        .select_related("asset", "component")
        .get(pk=reversal.pk)
    )
    if reversal.status != AssetImpairmentReversal.Status.DRAFT:
        raise ValueError("عكس الاضمحلال ليس مسودة — لا يُرحَّل مرتين.")
    asset = Asset.objects.select_for_update().get(pk=reversal.asset_id)
    _assert_branch_scope(asset.branch, branch, "عكس الاضمحلال")
    component = reversal.component
    if component is not None:
        component = AssetComponent.objects.select_for_update().get(pk=component.pk)
    _validate_impairment_reversal_unit(asset, component, reversal.event_date)
    due = _unit_due(asset, component, reversal.event_date)
    if due > 0:
        _post_depreciation(
            asset,
            [(component, due, reversal.event_date)],
            reversal.event_date,
            f"إهلاك جزئي حتى {reversal.event_date} — {asset.name_ar} (قبل عكس الاضمحلال)",
            user,
            is_partial=True,
        )
    snapshot = _impairment_reversal_snapshot(
        asset, component, Decimal(str(reversal.recoverable_value)), reversal.event_date
    )
    amount = snapshot["reversal_amount"]
    entry = post_journal(
        company=asset.company,
        entry_date=reversal.event_date,
        description=f"عكس اضمحلال الأصل {asset.name_ar}",
        lines=[
            {"account": asset.accumulated_depreciation_account, "debit": amount, "credit": ZERO},
            {
                "account": get_or_create_account(asset.company, ACCT_OTHER_REVENUE),
                "debit": ZERO,
                "credit": amount,
            },
        ],
        source_type="asset_impairment_reversal",
        source_id=str(reversal.pk),
        created_by=user,
        branch=asset.branch,
    )
    reversal.carrying_amount_before = snapshot["carrying_amount_before"]
    reversal.hypothetical_book_value = snapshot["hypothetical_book_value"]
    reversal.reversal_amount = amount
    reversal.status = AssetImpairmentReversal.Status.POSTED
    reversal.journal_entry = entry
    reversal.posted_at = timezone.now()
    reversal.save(
        update_fields=[
            "carrying_amount_before",
            "hypothetical_book_value",
            "reversal_amount",
            "status",
            "journal_entry",
            "posted_at",
        ]
    )
    log_action(
        user=user,
        company=asset.company,
        action="post",
        resource_type="asset",
        object_id=asset.pk,
        branch=asset.branch,
        label=f"{asset.code} — {asset.name_ar} (عكس اضمحلال)",
        details={
            "impairment_reversal": reversal.pk,
            "amount": str(amount),
            "recoverable_value": str(reversal.recoverable_value),
            "hypothetical_book_value": str(snapshot["hypothetical_book_value"]),
            "capped": reversal.is_capped,
        },
    )
    return reversal


@transaction.atomic
def reverse_impairment_reversal(
    reversal: AssetImpairmentReversal, user=None, reversal_date=None, branch=None
) -> AssetImpairmentReversal:
    """إلغاء عكس اضمحلال مرحّل بقيد عكسي (`reverse_journal`) — يبقى
    القيدان في التاريخ وتعود القيمة الدفترية لما قبل العكس.

    مرفوض بعد أي إهلاك/تعديل/عكس أحدث للوحدة: تلك الحركات بُنيت على
    القيمة المستعادة، فإلغاء العكس تحتها يفسدها — تُعكس هي أولًا.
    """
    reversal = (
        AssetImpairmentReversal.objects.select_for_update(of=("self",))
        .select_related("asset", "component", "journal_entry")
        .get(pk=reversal.pk)
    )
    if reversal.status != AssetImpairmentReversal.Status.POSTED:
        raise ValueError("عكس الاضمحلال غير مرحّل — لا شيء لإلغائه.")
    if reversal.journal_entry is None or reversal.journal_entry.status != "POSTED":
        raise ValueError("قيد عكس الاضمحلال ليس مرحّلًا؛ راجع المستندات.")
    asset = Asset.objects.select_for_update().get(pk=reversal.asset_id)
    _assert_branch_scope(asset.branch, branch, "عكس الاضمحلال")
    if asset.status != Asset.Status.ACTIVE:
        raise ValueError("الأصل مستبعد — لا يمكن إلغاء عكس اضمحلاله.")
    component = reversal.component
    if (
        _effective_depreciations()
        .filter(asset=asset, component=component, period_date__gt=reversal.event_date)
        .exists()
    ):
        raise ValueError("رُحّل إهلاك بعد عكس الاضمحلال؛ لا يمكن إلغاؤه الآن.")
    if asset.adjustments.filter(component=component, event_date__gt=reversal.event_date).exists():
        raise ValueError("سُجّلت تعديلات قيمة بعد عكس الاضمحلال؛ لا يمكن إلغاؤه الآن.")
    if asset.impairment_reversals.filter(
        component=component,
        status=AssetImpairmentReversal.Status.POSTED,
        id__gt=reversal.pk,
    ).exists():
        raise ValueError("يوجد عكس اضمحلال أحدث مرحّل — ألغه أولًا.")
    reversal_date = _as_date(reversal_date, "تاريخ الإلغاء") if reversal_date else clock_today()
    if reversal_date < reversal.event_date:
        raise ValueError("تاريخ إلغاء العكس يسبق تاريخ العكس نفسه.")
    entry = reverse_journal(reversal.journal_entry, created_by=user, entry_date=reversal_date)
    reversal.status = AssetImpairmentReversal.Status.REVERSED
    reversal.reversal_journal = entry
    reversal.reversed_at = timezone.now()
    reversal.save(update_fields=["status", "reversal_journal", "reversed_at"])
    log_action(
        user=user,
        company=asset.company,
        action="reverse",
        resource_type="asset",
        object_id=asset.pk,
        branch=asset.branch,
        label=f"{asset.code} — {asset.name_ar} (إلغاء عكس اضمحلال)",
        details={"impairment_reversal": reversal.pk, "amount": str(reversal.reversal_amount)},
    )
    return reversal


# ------------------------------------------------------- الجرد الفعلي
@transaction.atomic
def create_asset_count(company, count_date, user=None, notes="", branch=None):
    """إنشاء جرد جديد بأسطر افتراضية لكل أصل نشط مقتنًى (موجود = نعم)."""
    count_date = _as_date(count_date, "تاريخ الجرد")
    count = AssetCount.objects.create(company=company, count_date=count_date, notes=notes or "", created_by=user)
    assets = Asset.objects.filter(company=company, status=Asset.Status.ACTIVE, acquisition_journal__isnull=False)
    if branch is not None:
        # جرد مستخدم الفرع يغطي أصول فرعه وحده.
        assets = assets.filter(branch=branch)
    lines = AssetCountLine.objects.bulk_create(
        [AssetCountLine(count=count, asset=asset, found=True) for asset in assets]
    )
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="asset_count",
        object_id=count.pk,
        label=f"جرد أصول {count_date}",
        details={"count_date": str(count_date), "lines": len(lines), "branch": branch.pk if branch else None},
    )
    return count


def count_summary(count: AssetCount, branch=None) -> dict:
    """ملخص الجرد: الإجمالي والموجود والمفقود (أكواد)."""
    lines_qs = count.lines.select_related("asset")
    if branch is not None:
        # جرد الشركة يبقى لمستخدم كل الفروع؛ مستخدم الفرع يرى أسطره.
        lines_qs = lines_qs.filter(asset__branch=branch)
    lines = list(lines_qs)
    missing = [line.asset.code for line in lines if not line.found]
    return {
        "id": count.id,
        "count_date": str(count.count_date),
        "status": count.status,
        "total": len(lines),
        "found": sum(1 for line in lines if line.found),
        "missing": len(missing),
        "missing_codes": missing,
    }


@transaction.atomic
def complete_asset_count(count: AssetCount, user=None) -> dict:
    """إتمام الجرد — تقرير فقط، لا يغيّر السجل ولا يرحّل قيودًا."""
    count = AssetCount.objects.select_for_update().get(pk=count.pk)
    if count.status != AssetCount.Status.DRAFT:
        raise ValueError("الجرد مكتمل بالفعل.")
    count.status = AssetCount.Status.COMPLETED
    count.save(update_fields=["status"])
    summary = count_summary(count)
    log_action(
        user=user,
        company=count.company,
        action="post",
        resource_type="asset",
        object_id=count.pk,
        label=f"جرد أصول {count.count_date}",
        details={"missing": summary["missing_codes"]},
    )
    return summary


# ------------------------------------------------- نقل الأصول بين الفروع
@transaction.atomic
def create_asset_movement(
    company,
    asset,
    *,
    to_branch=None,
    to_employee=None,
    to_custodian=None,
    to_location=None,
    movement_date=None,
    reason="",
    notes="",
    user=None,
    branch=None,
):
    """إنشاء نقل مفتوح: لقطة من مكان الأصل الحالي + الوجهة المطلوبة.

    القواعد: الأصل المستبعد لا يُنقل؛ أصلٌ له نقل مفتوح لا يُفتح له نقل
    آخر (القيد الجزئي يمنعه أيضًا على مستوى قاعدة البيانات)؛ الوجهة
    يجب أن تختلف عن الحالي في فرع أو موظف أو أمين أو موقع واحد على الأقل.
    رقم المستند من المفتاح (AMV-00001) — لا عدّاد جديد في core.
    """
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.company_id != company.id:
        raise ValueError("الأصل لا يتبع الشركة.")
    # النقل يُفتح من فرع الأصل وحده: مستخدم محدود بفرع لا ينقل أصل
    # فرع آخر ولو عرف رقمه (الوجهة قد تكون أي فرع في الشركة).
    _assert_branch_scope(asset.branch, branch, "الأصل")
    if asset.status == Asset.Status.DISPOSED:
        raise ValueError("لا يمكن نقل أصل مستبعد.")
    if asset.movements.filter(status=AssetMovement.Status.OPEN).exists():
        raise ValueError("للأصل نقل مفتوح بالفعل — أكمله أو ألغه أولًا.")
    movement_date = _as_date(movement_date or clock_today(), "تاريخ النقل")
    # AST-3: نقل بتاريخ مستقبلي كان يفتح حركة تُكمل اليوم وتغيّر فرع الأصل
    # وأرصدة الفروع قبل وقوع النقل. تاريخ النقل لا يتجاوز اليوم.
    if movement_date > clock_today():
        raise ValueError(f"تاريخ النقل ({movement_date}) في المستقبل — لا يُسجَّل نقل بتاريخ لم يأت بعد.")
    if to_branch is not None and to_branch.company_id != company.id:
        raise ValueError("فرع الوجهة لا يتبع الشركة.")
    if to_employee is not None and to_employee.company_id != company.id:
        raise ValueError("موظف الوجهة لا يتبع الشركة.")
    # الوجهة يجب أن تختلف عن الحالي في فرع أو موظف أو أمين أو موقع
    # واحد على الأقل (الموظف ليس حقلًا في الأصل — أي موظف وجهة يُعدّ تغييرًا).
    changed = (
        (to_branch is not None and to_branch_id_differs(to_branch, asset.branch))
        or (to_employee is not None)
        or (to_custodian is not None and to_custodian != asset.custodian)
        or (to_location is not None and to_location != asset.location)
    )
    if not changed:
        raise ValueError("الوجهة مطابقة للمكان الحالي — لا شيء يُنقل.")
    movement = AssetMovement.objects.create(
        company=company,
        asset=asset,
        movement_date=movement_date,
        from_branch=asset.branch,
        to_branch=to_branch,
        from_employee=None,
        to_employee=to_employee,
        from_custodian=asset.custodian,
        to_custodian=to_custodian or "",
        from_location=asset.location,
        to_location=to_location or "",
        reason=reason or "",
        notes=notes or "",
        created_by=user,
    )
    movement.document_number = f"AMV-{movement.pk:05d}"
    movement.save(update_fields=["document_number"])
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="asset",
        object_id=asset.pk,
        label=f"نقل أصل {asset.code} ({movement.document_number})",
        details={"to_branch": to_branch_id_or_none(to_branch), "reason": reason or ""},
    )
    return movement


def to_branch_id_differs(branch, current):
    return branch.pk != (current.pk if current is not None else None)


def to_branch_id_or_none(branch):
    return branch.pk if branch is not None else None


@transaction.atomic
@transaction.atomic
def _post_asset_branch_transfer(asset, from_branch, to_branch, movement, user):
    """قيد نقل الأصل بين فرعين — بلا هذا القيد يبقى الأصل في ميزانية الفرع القديم.

    التكلفة والمجمع ينتقلان معًا (لا التكلفة وحدها) حتى يبقى صافي الأصل
    صحيحًا في الفرعين، والطرف المقابل «جاري بين الفروع» (1900) كما في
    تحويل المخازن بين الفروع (A10): بلا هذا الحساب يفقد الفرع المرسل أصلًا
    بلا مقابل ويكتسبه المستلم بلا مقابل، فتختل ميزانية الفرعين.
    """
    from accounting.services import post_journal

    cost = _q(Decimal(str(asset.original_cost)))
    accumulated = _q(Decimal(str(asset.accumulated_as_of(movement.movement_date))))
    if cost <= 0:
        return None
    net = _q(cost - accumulated)
    clearing = inter_branch_clearing_account(asset.company)
    lines = [
        # التكلفة تنتقل: مدين الفرع الجديد، دائن الفرع القديم.
        {"account": asset.asset_account, "branch": to_branch, "debit": cost, "credit": ZERO},
        {"account": asset.asset_account, "branch": from_branch, "debit": ZERO, "credit": cost},
        # المجمع ينتقل معها: دائن الجديد، مدين القديم.
        {
            "account": asset.accumulated_depreciation_account,
            "branch": to_branch,
            "debit": ZERO,
            "credit": accumulated,
        },
        {
            "account": asset.accumulated_depreciation_account,
            "branch": from_branch,
            "debit": accumulated,
            "credit": ZERO,
        },
        # جاري بين الفروع بصافي القيمة الدفترية: يوازن كل فرع على حدة.
        {"account": clearing, "branch": to_branch, "debit": ZERO, "credit": net},
        {"account": clearing, "branch": from_branch, "debit": net, "credit": ZERO},
    ]
    return post_journal(
        company=asset.company,
        entry_date=movement.movement_date,
        description=f"نقل أصل بين فرعين: {asset.name_ar} ({movement.document_number})",
        source_type="asset_branch_transfer",
        source_id=str(movement.pk),
        created_by=user,
        lines=lines,
    )


@transaction.atomic
def complete_asset_movement(movement, user=None, branch=None):
    """إكمال النقل: يطبّق الوجهة على الأصل (فرع/أمين/موقع) ويغلق النقل.

    يعيد فحص الاستبعاد لحظة الإكمال — أصل استُبعد بعد فتح النقل لا يُنقل.
    الحقول المرسَلة فقط تُطبَّق؛ ما لم يُرسَل يبقى كما هو.

    ذرّية: كان الحفظ على الأصل يسبق قيد التحويل بلا معاملة، ففشل القيد
    (فترة مقفلة، حساب ناقص) يترك أصلًا متنقلًا في السجل والدفتر على الفرع
    القديم — سجل يخالف الدفتر بلا مستند يفسّره. الآن كلاهما في معاملة
    واحدة: إما ينقل الاثنين أو لا يتحرك شيء.
    """
    from django.utils import timezone

    movement = AssetMovement.objects.select_for_update().get(pk=movement.pk)
    if movement.status != AssetMovement.Status.OPEN:
        raise ValueError("النقل ليس مفتوحًا.")
    asset = Asset.objects.select_for_update().get(pk=movement.asset_id)
    if branch is not None and branch.pk not in (asset.branch_id, movement.to_branch_id):
        # فرع الأصل (المُرسِل) أو فرع الوجهة (المستقبِل) وحدهما يكملان
        # النقل — غيرهما لا يحرّك أصل فرع آخر إلى وجهة ثالثة.
        raise ValueError("نقل الأصل يخص فرعًا آخر خارج نطاقك.")
    if asset.status == Asset.Status.DISPOSED:
        raise ValueError("لا يمكن إكمال نقل أصل استُبعد.")
    # أصول-4: نقل مؤرخ فبراير يُكمل أبريل بعد قسطي إهلاك على الفرع
    # القديم — قيد النقل مؤرخ بتاريخ النقل والمجمع المنقول حتى فبراير،
    # فيختلف مجمع الفرعين عن السجل بقسطين. الإكمال المؤرخ قبل أقساط
    # مرحّلة لاحقة مرفوض: ألغِ النقل وأنشئ نقلًا بتاريخ بعد آخر قسط،
    # فينتقل المجمع كاملًا بتاريخه الصحيح.
    if movement.to_branch_id and movement.to_branch_id != asset.branch_id:
        later_depreciation = (
            asset.depreciations.filter(
                period_date__gt=movement.movement_date,
                journal_entry__status="POSTED",
            )
            .order_by("period_date")
            .first()
        )
        if later_depreciation is not None:
            raise ValueError(
                f"يوجد قسط إهلاك مرحّل بتاريخ {later_depreciation.period_date} بعد تاريخ النقل "
                f"({movement.movement_date}) على الفرع الحالي — إكمال النقل بتاريخه القديم ينقل "
                "المجمع حتى تاريخ النقل فقط فيختلف مجمع الفرعين عن السجل. "
                "ألغِ هذا النقل وأنشئ نقلًا جديدًا بتاريخ بعد آخر قسط إهلاك مرحّل."
            )
    previous_branch = asset.branch
    if movement.to_branch is not None:
        asset.branch = movement.to_branch
    if movement.to_employee is not None:
        asset.custodian = movement.to_employee.full_name_ar
    elif movement.to_custodian:
        asset.custodian = movement.to_custodian
    if movement.to_location:
        asset.location = movement.to_location
    asset.save(update_fields=["branch", "custodian", "location"])
    # نقل بين فرعين يحرّك رصيد الأصل في الدفتر لا في السجل وحده: بلا قيد
    # يبقى 1400/1410 على الفرع القديم فتظهر ميزانية كل فرع خطأ (AST-4).
    if movement.to_branch_id and movement.to_branch_id != previous_branch.pk and asset.is_acquired:
        _post_asset_branch_transfer(asset, previous_branch, movement.to_branch, movement, user)
    movement.status = AssetMovement.Status.COMPLETED
    movement.completed_at = timezone.now()
    movement.save(update_fields=["status", "completed_at"])
    log_action(
        user=user,
        company=movement.company,
        action="post",
        resource_type="asset",
        object_id=asset.pk,
        label=f"إكمال نقل {asset.code} ({movement.document_number})",
        details={"branch": asset.branch_id, "custodian": asset.custodian, "location": asset.location},
    )
    return movement


@transaction.atomic
def reverse_asset_movement(movement, user=None, branch=None, reason=""):
    """عكس نقل مكتمل: يعيد الأصل إلى لقطة ما قبل النقل ويعلّم المستند معكوسًا.

    النقل المكتمل كان نهائيًا: لا عكس له، والإلغاء للمفتوح فقط، فتصحيح نقل
    أُكمل بالخطأ يحتاج تعديل الأصل يدويًا بلا مستند يشرحه. العكس هنا مستند
    قائم (حالة REVERSED) يعيد الفرع والأمين والموقع من لقطة المستند نفسه،
    ويرفض إن كان هناك نقل مكتمل أحدث (عكس الأقدم كان سيدهس حالة أحدث منه).
    """
    movement = AssetMovement.objects.select_for_update().get(pk=movement.pk)
    _assert_branch_scope(movement.asset.branch, branch, "نقل الأصل")
    if movement.status != AssetMovement.Status.COMPLETED:
        raise ValueError("لا يمكن عكس نقل غير مكتمل — المفتوح يُلغى، والملغى لا شيء يعكسه.")
    if movement.from_branch_id is None:
        # بلا لقطة فرع مصدر لا يوجد ما يُستعاد: المستند كان سيُعلَّم معكوسًا
        # والأصل يبقى على فرع الوجهة — حالة متضاربة أسوأ من الرفض.
        raise ValueError("لقطة النقل بلا فرع مصدر — راجع المستند.")
    asset = Asset.objects.select_for_update().get(pk=movement.asset_id)
    if asset.status == Asset.Status.DISPOSED:
        raise ValueError("لا يمكن عكس نقل أصل استُبعد — راجع سجل الأصل.")
    later = (
        AssetMovement.objects.filter(asset=asset, status=AssetMovement.Status.COMPLETED)
        .exclude(pk=movement.pk)
        .filter(
            Q(movement_date__gt=movement.movement_date) | Q(movement_date=movement.movement_date, pk__gt=movement.pk)
        )
        .exists()
    )
    if later:
        raise ValueError("يوجد نقل مكتمل بعد هذا النقل — اعكس الأحدث أولًا.")
    # اللقطة تُعاد كما كانت: الفرع المصدر إن وُجد، والأمين المصدر (أو اسم
    # الموظف المصدر)، والموقع المصدر. الفارغ يعني أنه كان فارغًا.
    if movement.from_branch_id is not None:
        asset.branch_id = movement.from_branch_id
    asset.custodian = movement.from_custodian or (
        movement.from_employee.full_name_ar if movement.from_employee_id else ""
    )
    asset.location = movement.from_location
    asset.save(update_fields=["branch", "custodian", "location"])
    movement.status = AssetMovement.Status.REVERSED
    movement.reversed_at = timezone.now()
    movement.save(update_fields=["status", "reversed_at"])
    log_action(
        user=user,
        company=movement.company,
        action="reverse",
        resource_type="asset",
        object_id=asset.pk,
        label=f"عكس نقل {asset.code} ({movement.document_number})",
        details={
            "reason": reason or "",
            "branch": asset.branch_id,
            "custodian": asset.custodian,
            "location": asset.location,
        },
    )
    return movement


@transaction.atomic
def cancel_asset_movement(movement, user=None, branch=None):
    """إلغاء نقل مفتوح — لا يمسّ الأصل."""
    movement = AssetMovement.objects.select_for_update().get(pk=movement.pk)
    _assert_branch_scope(movement.asset.branch, branch, "نقل الأصل")
    if movement.status != AssetMovement.Status.OPEN:
        raise ValueError("لا يمكن إلغاء نقل غير مفتوح.")
    movement.status = AssetMovement.Status.CANCELLED
    movement.save(update_fields=["status"])
    log_action(
        user=user,
        company=movement.company,
        action="create",
        resource_type="asset",
        object_id=movement.asset_id,
        label=f"إلغاء نقل {movement.asset.code} ({movement.document_number})",
        details={},
    )
    return movement


def movement_history(asset):
    """تاريخ نقل الأصل كاملًا (الأحدث أولًا) — للعرض في سجل الأصل."""
    return asset.movements.select_related(
        "from_branch",
        "to_branch",
        "from_employee",
        "to_employee",
    ).order_by("-movement_date", "-id")


# ------------------------------------------- الجرد الفعلي للأصول (مقارن)
def _evaluate_line_result(line):
    """نتيجة السطر من المعدود مقابل المتوقع: مفقود / منقول / موجود."""
    if not line.found:
        return AssetPhysicalInventoryLine.Result.MISSING
    if (
        line.counted_branch_id != line.expected_branch_id
        or (line.counted_location or "") != (line.expected_location or "")
        or (line.counted_custodian or "") != (line.expected_custodian or "")
    ):
        return AssetPhysicalInventoryLine.Result.MOVED
    return AssetPhysicalInventoryLine.Result.FOUND


@transaction.atomic
def create_physical_inventory(company, count_date, branch=None, user=None, notes=""):
    """إنشاء جرد فعلي بأسطر لكل أصل نشط مقتنًى (في الفرع إن حُدّد).

    المعدود يبدأ مساويًا للمتوقع (لقطة السجل) والنتيجة «موجود»؛ من يعدّ
    يعدّل الفروقات فقط. الأصول غير المقتناة بعد (بلا قيد اقتناء) لا تدخل
    الجرد — ليست في السجل الفعلي بعد.
    """
    count_date = _as_date(count_date, "تاريخ الجرد")
    if branch is not None and branch.company_id != company.id:
        raise ValueError("الفرع لا يتبع الشركة.")
    inventory = AssetPhysicalInventory.objects.create(
        company=company, document_number="TMP", branch=branch, count_date=count_date, notes=notes or "", created_by=user
    )
    inventory.document_number = f"APC-{inventory.pk:05d}"
    inventory.save(update_fields=["document_number"])
    assets = Asset.objects.filter(company=company, status=Asset.Status.ACTIVE, acquisition_journal__isnull=False)
    if branch is not None:
        assets = assets.filter(branch=branch)
    created_lines = AssetPhysicalInventoryLine.objects.bulk_create(
        [
            AssetPhysicalInventoryLine(
                inventory=inventory,
                asset=asset,
                expected_branch=asset.branch,
                expected_location=asset.location,
                expected_custodian=asset.custodian,
                counted_branch=asset.branch,
                counted_location=asset.location,
                counted_custodian=asset.custodian,
                found=True,
                result=AssetPhysicalInventoryLine.Result.FOUND,
            )
            for asset in assets
        ]
    )
    log_action(
        user=user,
        company=company,
        action="create",
        resource_type="asset_physical_inventory",
        object_id=inventory.pk,
        branch=inventory.branch,
        label=f"جرد أصول فعلي {inventory.document_number} ({count_date})",
        details={
            "count_date": str(count_date),
            "lines": len(created_lines),
            "branch": branch.pk if branch is not None else None,
        },
    )
    return inventory


@transaction.atomic
def update_physical_line(
    line, *, counted_branch=None, counted_location=None, counted_custodian=None, found=None, notes=None, user=None
):
    """تعديل سطر جرد في المسودة وإعادة حساب نتيجته فورًا."""
    line = AssetPhysicalInventoryLine.objects.select_for_update().get(pk=line.pk)
    if line.inventory.status != AssetPhysicalInventory.Status.DRAFT:
        raise ValueError("الجرد مكتمل — لا يمكن تعديل الأسطر.")
    if counted_branch is not None:
        if counted_branch.company_id != line.inventory.company_id:
            raise ValueError("فرع العدّ لا يتبع الشركة.")
        line.counted_branch = counted_branch
    if counted_location is not None:
        line.counted_location = counted_location
    if counted_custodian is not None:
        line.counted_custodian = counted_custodian
    if found is not None:
        line.found = bool(found)
    if notes is not None:
        line.notes = notes
    line.result = _evaluate_line_result(line)
    line.save(update_fields=["counted_branch", "counted_location", "counted_custodian", "found", "result", "notes"])
    # من عدّل سطر الجرد وبأي نتيجة: أثر العدّ الفعلي على أصل بعينه.
    log_action(
        user=user,
        company=line.inventory.company,
        action="update",
        resource_type="asset_physical_inventory",
        object_id=line.inventory_id,
        label=f"{line.asset.code} — عدّ فعلي",
        details={
            "event": "count_line_updated",
            "line": line.pk,
            "asset": line.asset_id,
            "found": line.found,
            "result": line.result,
            "counted_branch": line.counted_branch_id,
            "counted_location": line.counted_location,
            "counted_custodian": line.counted_custodian,
        },
    )
    return line


def physical_inventory_summary(inventory) -> dict:
    """ملخص الجرد الفعلي: الإجمالي والنتائج والأسطر بلا تسوية."""
    lines = list(inventory.lines.select_related("asset").all())
    by_result = {r: 0 for r in AssetPhysicalInventoryLine.Result.values}
    for line in lines:
        by_result[line.result] += 1
    unresolved = [
        line.asset.code
        for line in lines
        if not line.resolved and line.result != AssetPhysicalInventoryLine.Result.FOUND
    ]
    return {
        "id": inventory.id,
        "document_number": inventory.document_number,
        "count_date": str(inventory.count_date),
        "status": inventory.status,
        "total": len(lines),
        "found": by_result[AssetPhysicalInventoryLine.Result.FOUND],
        "missing": by_result[AssetPhysicalInventoryLine.Result.MISSING],
        "moved": by_result[AssetPhysicalInventoryLine.Result.MOVED],
        "missing_codes": [
            line.asset.code for line in lines if line.result == AssetPhysicalInventoryLine.Result.MISSING
        ],
        "moved_codes": [line.asset.code for line in lines if line.result == AssetPhysicalInventoryLine.Result.MOVED],
        "unresolved": len(unresolved),
        "unresolved_codes": unresolved,
    }


@transaction.atomic
def complete_physical_inventory(inventory, user=None):
    """إتمام الجرد: إعادة حساب كل النتائج؛ سطور «موجود» تُسوَّى تلقائيًا،
    وسطور «مفقود/منقول» تبقى بلا تسوية حتى يحسمها المحاسب سطرًا سطرًا."""
    inventory = AssetPhysicalInventory.objects.select_for_update().get(pk=inventory.pk)
    if inventory.status != AssetPhysicalInventory.Status.DRAFT:
        raise ValueError("الجرد مكتمل بالفعل.")
    for line in inventory.lines.all():
        line.result = _evaluate_line_result(line)
        if line.result == AssetPhysicalInventoryLine.Result.FOUND:
            line.resolved = True
            line.resolution = AssetPhysicalInventoryLine.Resolution.NONE
        line.save(update_fields=["result", "resolved", "resolution"])
    inventory.status = AssetPhysicalInventory.Status.COMPLETED
    inventory.save(update_fields=["status"])
    summary = physical_inventory_summary(inventory)
    log_action(
        user=user,
        company=inventory.company,
        action="post",
        resource_type="asset",
        object_id=inventory.pk,
        label=f"جرد أصول فعلي {inventory.document_number} ({inventory.count_date})",
        details={"missing": summary["missing_codes"], "moved": summary["moved_codes"]},
    )
    return summary


@transaction.atomic
def resolve_physical_line(line, resolution, note="", user=None):
    """تسوية سطر فرق بعد إتمام الجرد.

    - تأكيد النقل (لمنقول فقط): ينشئ نقلًا مكتملًا من المتوقع إلى
      المعدود ويطبّقه على الأصل، ويربطه بالسطر.
    - تصحيح العدّ (لمنقول فقط): المعدود كان خطأً — يعود للمتوقع
      وتصبح النتيجة «موجود».
    - تثبيت الفقدان (لمفقود فقط): يتطلب ملاحظة؛ الأصل يبقى في السجل
      (الاستبعاد قرار محاسبي مستقل بقيد، لا يُتخذ من الجرد).
    """
    from django.utils import timezone

    line = AssetPhysicalInventoryLine.objects.select_for_update().get(pk=line.pk)
    if line.inventory.status != AssetPhysicalInventory.Status.COMPLETED:
        raise ValueError("سوِّ الفروقات بعد إتمام الجرد.")
    if line.resolved:
        raise ValueError("السطر سُوّي بالفعل.")
    resolution = str(resolution)
    valid = AssetPhysicalInventoryLine.Resolution
    if resolution == valid.CONFIRM_MOVE:
        if line.result != AssetPhysicalInventoryLine.Result.MOVED:
            raise ValueError("تأكيد النقل لسطر منقول فقط.")
        if line.asset.movements.filter(status=AssetMovement.Status.OPEN).exists():
            raise ValueError("للأصل نقل مفتوح — أكمله أو ألغه قبل تسوية الجرد.")
        # الأصل تحرّك بعد الجرد؟ تأكيد النقل يُنشئ حركة من «المتوقع» إلى
        # «المعدود»، فلو تغيّر مكان الأصل بعد العد لأعاده لمكان قديم.
        asset = line.asset
        if (
            asset.branch_id != line.expected_branch_id
            or (asset.location or "") != (line.expected_location or "")
            or (asset.custodian or "") != (line.expected_custodian or "")
        ):
            raise ValueError(
                "مكان الأصل تغيّر بعد الجرد — أعد الجرد أو صحّح العدّ؛ تأكيد النقل الآن يعيد الأصل لمكان قديم."
            )
        movement = create_asset_movement(
            line.inventory.company,
            line.asset,
            to_branch=(line.counted_branch if line.counted_branch_id != line.expected_branch_id else None),
            to_custodian=(line.counted_custodian if line.counted_custodian != line.expected_custodian else None),
            to_location=(line.counted_location if line.counted_location != line.expected_location else None),
            movement_date=line.inventory.count_date,
            reason=f"تسوية جرد {line.inventory.document_number}",
            user=user,
        )
        complete_asset_movement(movement, user=user)
        line.movement = movement
    elif resolution == valid.CORRECT_COUNT:
        if line.result != AssetPhysicalInventoryLine.Result.MOVED:
            raise ValueError("تصحيح العدّ لسطر منقول فقط.")
        line.counted_branch = line.expected_branch
        line.counted_location = line.expected_location
        line.counted_custodian = line.expected_custodian
        line.result = AssetPhysicalInventoryLine.Result.FOUND
    elif resolution == valid.MARK_MISSING:
        if line.result != AssetPhysicalInventoryLine.Result.MISSING:
            raise ValueError("تثبيت الفقدان لسطر مفقود فقط.")
        if not (note or "").strip():
            raise ValueError("تثبيت الفقدان يتطلب ملاحظة.")
    else:
        raise ValueError("تسوية غير معروفة.")
    line.resolved = True
    line.resolution = resolution
    line.resolution_note = note or ""
    line.resolved_by = user
    line.resolved_at = timezone.now()
    line.save(
        update_fields=[
            "counted_branch",
            "counted_location",
            "counted_custodian",
            "result",
            "resolved",
            "resolution",
            "resolution_note",
            "movement",
            "resolved_by",
            "resolved_at",
        ]
    )
    log_action(
        user=user,
        company=line.inventory.company,
        action="update",
        resource_type="asset_physical_inventory",
        object_id=line.inventory_id,
        label=f"{line.asset.code} — تسوية سطر جرد",
        details={
            "event": "count_line_resolved",
            "line": line.pk,
            "asset": line.asset_id,
            "resolution": resolution,
            "result": line.result,
            "note": line.resolution_note,
            "movement": line.movement_id,
        },
    )
    return line


# --- مطالبات تأمين الأصول: حادث/تلف ← مطالبة ← اعتماد ← تحصيل ---
ACCT_INSURANCE_RECEIVABLE = "1420"
ACCT_INSURANCE_COMPENSATION = "4220"


@transaction.atomic
def create_insurance_claim(
    asset,
    *,
    incident_date,
    claimed_amount,
    incident_type=AssetInsuranceClaim.IncidentType.DAMAGE,
    description="",
    damage_loss_amount=ZERO,
    post_damage_loss=False,
    user=None,
    branch=None,
) -> AssetInsuranceClaim:
    """تسجيل حادث/تلف ومطالبة تأمين مرتبطة بالأصل — بلا قيد تعويض.

    التعويض لا يُثبت إيرادًا ولا ذمة عند التسجيل (لم يستحق بعد).
    خسارة التلف تُسجَّل مبلغًا منفصلًا، ولا تُرحَّل إلا بطلب صريح
    (`post_damage_loss`) عبر مسار انخفاض القيمة القائم.
    """
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    _assert_branch_scope(asset.branch, branch, "الأصل")
    if not asset.is_acquired:
        raise ValueError("الأصل لم يُقتنَ بعد.")
    incident_date = _as_date(incident_date, "تاريخ الحادث")
    if incident_date < asset.acquisition_date:
        raise ValueError("تاريخ الحادث يسبق اقتناء الأصل.")
    # حادث بعد بيع/استبعاد الأصل مستحيل — يُرفض. أما تسجيل مطالبة
    # متأخرة عن حادث وقع قبل الاستبعاد فيُسمح به، فالمعيار تاريخ
    # الحادث لا تاريخ التسجيل. تاريخ الاستبعاد الفعلي من آخر مستند
    # استبعاد كلي غير معكوس، وإلا من حقل الأصل عند إغلاقه.
    if asset.status == Asset.Status.DISPOSED:
        last_disposal = (
            asset.disposals.filter(component__isnull=True, reversal_journal__isnull=True)
            .order_by("-disposal_date", "-id")
            .first()
        )
        disposal_date = last_disposal.disposal_date if last_disposal else asset.disposed_at
        if disposal_date is not None and incident_date > disposal_date:
            raise ValueError("تاريخ الحادث بعد تاريخ بيع/استبعاد الأصل — لا يمكن إنشاء مطالبة تأمين.")
    if incident_type not in AssetInsuranceClaim.IncidentType.values:
        raise ValueError("نوع الحادث غير معروف.")
    claimed = _q(claimed_amount)
    if claimed <= 0:
        raise ValueError("المبلغ المطالب به يجب أن يكون أكبر من صفر.")
    # مطالبتان لنفس الحادث تعني تعويضًا يُثبت ويُقبض مرتين لنفس التلف.
    # التكرار يُفحص بتاريخ الحادث وحده: كان مقيّدًا بالنوع أيضًا، فيكفي
    # تغيير النوع (تلف ← سرقة) لتمرير مطالبة ثانية عن الحادث نفسه فيُثبت
    # التعويض ويُقبض مرتين لنفس التلف.
    duplicate = (
        AssetInsuranceClaim.objects.filter(asset=asset, incident_date=incident_date)
        .exclude(status=AssetInsuranceClaim.Status.REJECTED)
        .first()
    )
    if duplicate is not None:
        raise ValueError(
            f"توجد مطالبة تأمين قائمة لنفس الحادث (#{duplicate.pk}) بتاريخ {incident_date} — "
            "عدّلها أو ارفضها بدل إنشاء مطالبة ثانية لنفس الحادث."
        )
    damage = _q(damage_loss_amount or ZERO)
    if damage < 0:
        raise ValueError("خسارة التلف لا يمكن أن تكون سالبة.")
    # القيمة الدفترية في تاريخ الحادث لا اليوم: المطالبة عن تلف وقع حينها،
    # وقيمة اليوم (بعد إهلاك لاحق) تُخفض أساس المطالبة ظلمًا أو ترفعها.
    _cost_at_incident, _salvage_at_incident, _acc_at_incident, nbv_at_incident = _historical_unit_value(
        asset, None, incident_date
    )
    claim = AssetInsuranceClaim.objects.create(
        asset=asset,
        incident_date=incident_date,
        incident_type=incident_type,
        description=description or "",
        net_book_value_at_incident=_q(nbv_at_incident),
        damage_loss_amount=damage,
        claimed_amount=claimed,
        created_by=user,
    )
    if post_damage_loss:
        if damage <= 0:
            raise ValueError("أدخل مبلغ خسارة التلف قبل طلب ترحيلها.")
        adjustment = record_impairment(
            asset,
            damage,
            incident_date,
            user=user,
            notes=f"خسارة تلف — مطالبة تأمين #{claim.pk}",
        )
        claim.damage_adjustment = adjustment
        claim.save(update_fields=["damage_adjustment"])
    log_action(
        user=user,
        company=asset.company,
        action="create",
        resource_type="asset_insurance_claim",
        object_id=claim.pk,
        label=f"{asset.code} — {asset.name_ar} (مطالبة تأمين)",
        details={"claimed": str(claimed), "damage_loss": str(damage)},
    )
    return claim


@transaction.atomic
def approve_insurance_claim(claim, *, approved_amount, approval_date, user=None, branch=None) -> AssetInsuranceClaim:
    """اعتماد شركة التأمين = الاستحقاق: مدين 1420 / دائن 4220 مرة واحدة.

    قفل صف المطالبة وإعادة فحص الحالة بعد القفل يمنعان إثبات التعويض
    مرتين عند التزامن أو إعادة الإرسال.
    """
    claim = (
        AssetInsuranceClaim.objects.select_for_update()
        .select_related("asset", "asset__company", "asset__branch")
        .get(pk=claim.pk)
    )
    _assert_branch_scope(claim.asset.branch, branch, "مطالبة التأمين")
    if claim.status != AssetInsuranceClaim.Status.SUBMITTED:
        raise ValueError("المطالبة ليست مقدمة — الاعتماد مرة واحدة فقط.")
    assert_not_self_approval(claim.asset.company_id, claim.created_by_id, user)
    approved = _q(approved_amount)
    if approved <= 0:
        raise ValueError("المبلغ المعتمد يجب أن يكون أكبر من صفر.")
    if approved > claim.claimed_amount:
        raise ValueError("المبلغ المعتمد لا يتجاوز المبلغ المطالب به.")
    approval_date = _as_date(approval_date, "تاريخ الاعتماد")
    if approval_date < claim.incident_date:
        raise ValueError("تاريخ الاعتماد يسبق تاريخ الحادث.")
    asset = claim.asset
    receivable = get_or_create_account(asset.company, ACCT_INSURANCE_RECEIVABLE)
    compensation = get_or_create_account(asset.company, ACCT_INSURANCE_COMPENSATION)
    entry = post_journal(
        company=asset.company,
        entry_date=approval_date,
        description=f"استحقاق تعويض تأمين الأصل {asset.name_ar}",
        lines=[
            {"account": receivable, "debit": approved, "credit": ZERO},
            {"account": compensation, "debit": ZERO, "credit": approved},
        ],
        source_type="asset_insurance_claim",
        source_id=str(claim.pk),
        created_by=user,
        branch=asset.branch,
    )
    claim.approved_amount = approved
    claim.approval_date = approval_date
    claim.entitlement_journal = entry
    claim.status = AssetInsuranceClaim.Status.APPROVED
    claim.approval_reversal_journal = None
    claim.save(
        update_fields=[
            "approved_amount",
            "approval_date",
            "entitlement_journal",
            "approval_reversal_journal",
            "status",
            "updated_at",
        ]
    )
    log_action(
        user=user,
        company=asset.company,
        action="post",
        resource_type="asset_insurance_claim",
        object_id=claim.pk,
        label=f"{asset.code} — {asset.name_ar} (اعتماد تعويض تأمين)",
        details={"approved": str(approved)},
    )
    return claim


@transaction.atomic
def reject_insurance_claim(claim, user=None, branch=None) -> AssetInsuranceClaim:
    """رفض مطالبة مقدمة — بلا قيد (لم يُثبت شيء أصلًا)."""
    claim = AssetInsuranceClaim.objects.select_for_update().select_related("asset").get(pk=claim.pk)
    _assert_branch_scope(claim.asset.branch, branch, "مطالبة التأمين")
    if claim.status != AssetInsuranceClaim.Status.SUBMITTED:
        raise ValueError("لا تُرفض إلا مطالبة مقدمة لم تُعتمد.")
    claim.status = AssetInsuranceClaim.Status.REJECTED
    claim.save(update_fields=["status", "updated_at"])
    log_action(
        user=user,
        company=claim.asset.company,
        action="reject",
        resource_type="asset_insurance_claim",
        object_id=claim.pk,
        label=f"مطالبة تأمين — {claim.asset.code}",
        details={"asset": claim.asset_id, "claimed_amount": str(claim.claimed_amount)},
    )
    return claim


@transaction.atomic
def dispute_insurance_claim(claim, *, user=None, branch=None) -> AssetInsuranceClaim:
    """فتح منازعة على مطالبة مرفوضة — بلا قيد (لم يُثبت استحقاق بعد)."""
    claim = AssetInsuranceClaim.objects.select_for_update().select_related("asset").get(pk=claim.pk)
    _assert_branch_scope(claim.asset.branch, branch, "مطالبة التأمين")
    if claim.status != AssetInsuranceClaim.Status.REJECTED:
        raise ValueError("لا تُنازَع إلا مطالبة مرفوضة.")
    claim.status = AssetInsuranceClaim.Status.DISPUTED
    claim.save(update_fields=["status", "updated_at"])
    log_action(
        user=user,
        company=claim.asset.company,
        action="dispute",
        resource_type="asset_insurance_claim",
        object_id=claim.pk,
        label=f"منازعة مطالبة تأمين — {claim.asset.code}",
        details={"claimed_amount": str(claim.claimed_amount)},
    )
    return claim


@transaction.atomic
def settle_insurance_claim(claim, *, settlement_amount, settlement_date, user=None, branch=None) -> AssetInsuranceClaim:
    """تسوية مطالبة منازع فيها بمبلغ متفق عليه — بديل الاعتماد لا إضافة عليه.

    القيد نفس قيد الاعتماد (مدين 1420 / دائن 4220) مرة واحدة بالمبلغ
    المتفق عليه: تسوية كاملة إن ساوى المبلغ المطالب به، وجزئية إن قلّ.
    بعدها يُحصَّل المبلغ كأي تعويض معتمد.
    """
    claim = (
        AssetInsuranceClaim.objects.select_for_update()
        .select_related("asset", "asset__company", "asset__branch")
        .get(pk=claim.pk)
    )
    _assert_branch_scope(claim.asset.branch, branch, "مطالبة التأمين")
    if claim.status != AssetInsuranceClaim.Status.DISPUTED:
        raise ValueError("لا تُسوَّى إلا مطالبة منازع فيها.")
    assert_not_self_approval(claim.asset.company_id, claim.created_by_id, user)
    amount = _q(settlement_amount)
    if amount <= 0:
        raise ValueError("مبلغ التسوية يجب أن يكون أكبر من صفر.")
    if amount > claim.claimed_amount:
        raise ValueError("مبلغ التسوية لا يتجاوز المبلغ المطالب به.")
    settlement_date = _as_date(settlement_date, "تاريخ التسوية")
    if settlement_date < claim.incident_date:
        raise ValueError("تاريخ التسوية يسبق تاريخ الحادث.")
    asset = claim.asset
    receivable = get_or_create_account(asset.company, ACCT_INSURANCE_RECEIVABLE)
    compensation = get_or_create_account(asset.company, ACCT_INSURANCE_COMPENSATION)
    entry = post_journal(
        company=asset.company,
        entry_date=settlement_date,
        description=f"تسوية تعويض تأمين الأصل {asset.name_ar}",
        lines=[
            {"account": receivable, "debit": amount, "credit": ZERO},
            {"account": compensation, "debit": ZERO, "credit": amount},
        ],
        source_type="asset_insurance_claim",
        source_id=str(claim.pk),
        created_by=user,
        branch=asset.branch,
    )
    claim.approved_amount = amount
    claim.approval_date = settlement_date
    claim.entitlement_journal = entry
    claim.approval_reversal_journal = None
    claim.status = (
        AssetInsuranceClaim.Status.SETTLED_FULL
        if amount == _q(claim.claimed_amount)
        else AssetInsuranceClaim.Status.SETTLED_PARTIAL
    )
    claim.save(
        update_fields=[
            "approved_amount",
            "approval_date",
            "entitlement_journal",
            "approval_reversal_journal",
            "status",
            "updated_at",
        ]
    )
    log_action(
        user=user,
        company=asset.company,
        action="settle",
        resource_type="asset_insurance_claim",
        object_id=claim.pk,
        label=f"{asset.code} — {asset.name_ar} (تسوية مطالبة تأمين)",
        details={"settled": str(amount), "claimed": str(claim.claimed_amount)},
    )
    return claim


@transaction.atomic
def collect_insurance_claim(
    claim, *, amount, collection_date, treasury_account_id, user=None, branch=None
) -> AssetInsuranceCollection:
    """تحصيل تعويض معتمد (جزئي أو كامل): مدين الخزينة / دائن 1420.

    لا إيراد عند التحصيل (أُثبت عند الاعتماد) ولا مساس بقيمة الأصل.
    قفل المطالبة ثم فحص المتبقي يمنعان التحصيل المكرر/الزائد.
    """
    claim = (
        AssetInsuranceClaim.objects.select_for_update()
        .select_related("asset", "asset__company", "asset__branch")
        .get(pk=claim.pk)
    )
    _assert_branch_scope(claim.asset.branch, branch, "مطالبة التأمين")
    if claim.status not in (
        AssetInsuranceClaim.Status.APPROVED,
        AssetInsuranceClaim.Status.PARTIALLY_COLLECTED,
        AssetInsuranceClaim.Status.SETTLED_PARTIAL,
        AssetInsuranceClaim.Status.SETTLED_FULL,
    ):
        raise ValueError("لا يُحصَّل إلا تعويض معتمد أو مسوَّى لم يكتمل تحصيله.")
    amount = _q(amount)
    if amount <= 0:
        raise ValueError("مبلغ التحصيل يجب أن يكون أكبر من صفر.")
    if amount > claim.outstanding_amount:
        raise ValueError(f"مبلغ التحصيل يتجاوز المتبقي المستحق ({claim.outstanding_amount}).")
    collection_date = _as_date(collection_date, "تاريخ التحصيل")
    if claim.approval_date and collection_date < claim.approval_date:
        raise ValueError("تاريخ التحصيل يسبق تاريخ الاعتماد.")
    asset = claim.asset
    treasury_account = _treasury_account_or_raise(asset.company, treasury_account_id)
    # فرع الخزينة يطابق فرع الأصل: قيد التحصيل يُنسب لفرع الأصل،
    # فخزينة فرع آخر تحرّك رصيدها بينما القيد في فرع الأصل.
    # الحساب القديم بلا فرع مقبول (نفس سياسة تحصيل الزيارة).
    if treasury_account.branch_id and treasury_account.branch_id != asset.branch_id:
        raise ValueError("حساب الخزينة تابع لفرع آخر غير فرع الأصل — حصّل من خزينة فرع الأصل.")
    receivable = get_or_create_account(asset.company, ACCT_INSURANCE_RECEIVABLE)
    txn = post_treasury_transaction(
        company=asset.company,
        treasury_account=treasury_account,
        kind=TreasuryTransaction.Kind.RECEIPT,
        amount=amount,
        transaction_date=collection_date,
        description=f"تحصيل تعويض تأمين الأصل {asset.name_ar}",
        counterpart_account=receivable,
        created_by=user,
        branch=asset.branch,
        journal_source_type="asset_insurance_collection",
        journal_source_id=str(claim.pk),
    )
    entry = txn.journal_entry
    collection = AssetInsuranceCollection.objects.create(
        claim=claim,
        collection_date=collection_date,
        amount=amount,
        treasury_account=treasury_account,
        journal_entry=entry,
        treasury_transaction=txn,
        created_by=user,
    )
    # أول تحصيل على المطالبة يلتقط حالتها الحالية كلقطة: هي الحالة التي
    # تُستعاد عند عكس التحصيل. لا تُستنتج الحالة من المبلغ في أي اتجاه.
    if claim.collected_amount == 0:
        claim.status_before_collection = claim.status
    claim.collected_amount = _q(claim.collected_amount + amount)
    claim.status = (
        AssetInsuranceClaim.Status.COLLECTED
        if claim.outstanding_amount == 0
        else AssetInsuranceClaim.Status.PARTIALLY_COLLECTED
    )
    claim.save(update_fields=["collected_amount", "status", "status_before_collection", "updated_at"])
    log_action(
        user=user,
        company=asset.company,
        action="post",
        resource_type="asset_insurance_claim",
        object_id=claim.pk,
        label=f"{asset.code} — {asset.name_ar} (تحصيل تعويض تأمين)",
        details={"collected": str(amount), "outstanding": str(claim.outstanding_amount)},
    )
    return collection


@transaction.atomic
def reverse_insurance_collection(collection, user=None, branch=None, entry_date=None) -> AssetInsuranceCollection:
    """عكس تحصيل خاطئ: قيد عكسي يرد الخزينة والذمة، والمطالبة
    ينقص محصلها وتعود حالتها (معتمدة/جزئية) — المزامنة في
    `accounting.reverse_journal` حتى يعمل العكس من المحاسبة العامة
    أيضًا. العكس المكرر مرفوض."""
    claim = AssetInsuranceClaim.objects.select_for_update().get(pk=collection.claim_id)
    _assert_branch_scope(claim.asset.branch, branch, "مطالبة التأمين")
    collection = AssetInsuranceCollection.objects.select_for_update().get(pk=collection.pk)
    if collection.is_reversed:
        raise ValueError("هذا التحصيل معكوس بالفعل.")
    reverse_journal(collection.journal_entry, created_by=user, entry_date=entry_date)
    collection.refresh_from_db()
    log_action(
        user=user,
        company=claim.asset.company,
        action="reverse",
        resource_type="asset_insurance_claim",
        object_id=claim.pk,
        label=f"{claim.asset.code} — {claim.asset.name_ar} (عكس تحصيل تعويض تأمين)",
        details={"collection": collection.pk, "amount": str(collection.amount)},
    )
    return collection


@transaction.atomic
def reverse_insurance_approval(claim, user=None, branch=None, entry_date=None) -> AssetInsuranceClaim:
    """عكس اعتماد المطالبة: قيد عكسي يلغي الذمة والإيراد وتعود
    المطالبة مقدمة (يمكن إعادة اعتمادها بمبلغ مصحح). يشترط ألا
    يوجد تحصيل قائم — اعكس التحصيلات أولًا. العكس المكرر مرفوض
    لأن الحالة لم تعد معتمدة."""
    claim = AssetInsuranceClaim.objects.select_for_update().select_related("asset", "asset__company").get(pk=claim.pk)
    _assert_branch_scope(claim.asset.branch, branch, "مطالبة التأمين")
    settled = claim.status in (
        AssetInsuranceClaim.Status.SETTLED_FULL,
        AssetInsuranceClaim.Status.SETTLED_PARTIAL,
    )
    # التسوية قيد استحقاق كالاعتماد: كانت لا تُعكس أبدًا (الشرط يقبل
    # APPROVED وحده) فيبقى الإيراد والذمة في الأستاذ بعد إلغاء التسوية.
    if claim.status != AssetInsuranceClaim.Status.APPROVED and not settled:
        raise ValueError("لا يُعكس إلا اعتماد أو تسوية قائمة لم يُحصَّل منها شيء.")
    if claim.entitlement_journal_id is None:
        raise ValueError("لا قيد استحقاق على هذه المطالبة.")
    if claim.collections.filter(reversal_journal__isnull=True).exists():
        raise ValueError("يوجد تحصيل قائم — اعكس التحصيلات أولًا ثم اعكس الاعتماد.")
    reverse_journal(claim.entitlement_journal, created_by=user, entry_date=entry_date)
    claim.refresh_from_db()
    if settled:
        # مزامنة عكس الاستحقاق تعيد الحالة إلى «مقدمة»؛ التسوية الملغاة
        # تعود إلى «منازع فيها» لا إلى مقدمة.
        claim.status = AssetInsuranceClaim.Status.DISPUTED
        claim.save(update_fields=["status", "updated_at"])
    log_action(
        user=user,
        company=claim.asset.company,
        action="reverse",
        resource_type="asset_insurance_claim",
        object_id=claim.pk,
        label=f"{claim.asset.code} — {claim.asset.name_ar} (عكس اعتماد تعويض تأمين)",
        details={"approved": str(claim.approved_amount)},
    )
    return claim


@transaction.atomic
def reverse_asset_adjustment(adjustment, *, user=None, reason="", event_date=None):
    """عكس تعديل قيمة أصل (إعادة تقييم أو اضمحلال) بمستند عكس مرحّل.

    التعديل كان نهائيًا: لا سبيل لعكس إعادة تقييم خاطئة أو اضمحلال مسجّل
    بالخطأ إلا بقيد يدوي خارج المستندات. هذا المسار ينشئ **مستند عكس**
    بسبب مكتوب وقيد عكسي مربوط عبر `reverse_journal`، ولا يحذف التعديل
    ولا يعدّله في مكانه.

    - السبب إلزامي (سجل تدقيق).
    - العكس **كامل** ولا يتكرر: تعديل معكوس مرة لا يُعكس ثانية.
    - تاريخ العكس لا يسبق تاريخ التعديل.
    """
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("سبب عكس التعديل مطلوب — يُسجَّل في سجل التدقيق.")
    # component قابل للفراغ: select_related عليه مع select_for_update يبني outer join
    # وPostgreSQL يرفض القفل على جانبه الأيمن (NotSupportedError).
    adjustment = AssetAdjustment.objects.select_for_update().select_related("asset").get(pk=adjustment.pk)
    if adjustment.journal_entry_id is None:
        raise ValueError("التعديل بلا قيد — لا شيء يُعكس.")
    # الأصل المستبعد أو الملغى لا يُعدَّل: قيوده أُقفلت بالاستبعاد، وعكس
    # تعديله بعد ذلك يحرّك حسابات أصل خارج الدفاتر.
    if adjustment.asset.status != Asset.Status.ACTIVE:
        raise ValueError(
            f"الأصل {adjustment.asset.code} حالته {adjustment.asset.get_status_display()} — "
            "لا يُعكس تعديله قبل معالجة حالة الأصل."
        )
    if adjustment.reversals.filter(status=AssetAdjustmentReversal.Status.POSTED).exists():
        raise ValueError("هذا التعديل معكوس بالفعل — لا يُعكس مرتين.")
    if event_date is None:
        event_date = clock_today()
    elif isinstance(event_date, str):
        parsed = dateparse.parse_date(event_date)
        if parsed is None:
            raise ValueError(f"تاريخ العكس غير صحيح: {event_date} — استخدم YYYY-MM-DD.")
        event_date = parsed
    if event_date < adjustment.event_date:
        raise ValueError(f"تاريخ العكس ({event_date}) يسبق تاريخ التعديل ({adjustment.event_date}).")
    # إعادة التقييم تعدّل تكلفة الوحدة (_apply_cost_change)؛ عكس القيد وحده
    # كان يردّ الأستاذ ويترك السجل على التكلفة المعدّلة، فتُحسب الإهلاكات
    # اللاحقة على أساس لا وجود له في الدفاتر ويبقى سجل الأصل مخالفًا للأستاذ.
    cost_delta = ZERO
    if adjustment.kind == AssetAdjustment.Kind.REVALUATION:
        cost_delta = adjustment.amount if _is_revaluation_up(adjustment) else -adjustment.amount
    reversal_entry = reverse_journal(
        adjustment.journal_entry,
        created_by=user,
        entry_date=event_date,
        _document_reversal=True,
    )
    reversal = AssetAdjustmentReversal.objects.create(
        adjustment=adjustment,
        asset=adjustment.asset,
        component=adjustment.component,
        status=AssetAdjustmentReversal.Status.POSTED,
        event_date=event_date,
        amount=adjustment.amount,
        reason=reason[:255],
        journal_entry=reversal_entry,
        created_by=user,
    )
    if cost_delta:
        # العكس يعيد التكلفة كما كانت ثم يعيد حساب الأقساط اللاحقة على
        # الأساس الأصلي (بقيود تصحيح مؤرخة عند كل قسط).
        _apply_cost_change(adjustment.asset, adjustment.component, -cost_delta)
        # إعادة الحساب من تاريخ التعديل لا من تاريخ العكس: الأقساط التي
        # حُسبت على الأساس الملغى بين التاريخين تُصحَّح هي أيضًا.
        _recalculate_later_depreciation(
            adjustment.asset,
            adjustment.component,
            adjustment.event_date - timedelta(days=1),
            user=user,
        )
    log_action(
        user=user,
        company=adjustment.asset.company,
        action="reverse",
        resource_type="asset_adjustment",
        object_id=adjustment.pk,
        label=f"{adjustment.asset.code} — {adjustment.get_kind_display()} {adjustment.amount}",
        details={
            "reason": reason,
            "event_date": str(event_date),
            "reversal_entry": reversal_entry.number,
            "reversal_id": reversal.pk,
        },
    )
    return reversal


@transaction.atomic
def reverse_adjustment_reversal(reversal, *, user=None, reason="", event_date=None):
    """إلغاء مستند عكس تعديل: يعكس قيد العكس فيعود أثر التعديل الأصلي."""
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("سبب إلغاء العكس مطلوب — يُسجَّل في سجل التدقيق.")
    reversal = AssetAdjustmentReversal.objects.select_for_update().select_related("asset").get(pk=reversal.pk)
    if reversal.status != AssetAdjustmentReversal.Status.POSTED:
        raise ValueError("مستند العكس ملغى بالفعل.")
    if event_date is None:
        event_date = clock_today()
    elif isinstance(event_date, str):
        parsed = dateparse.parse_date(event_date)
        if parsed is None:
            raise ValueError(f"تاريخ الإلغاء غير صحيح: {event_date} — استخدم YYYY-MM-DD.")
        event_date = parsed
    undo_entry = reverse_journal(reversal.journal_entry, created_by=user, entry_date=event_date)
    reversal.status = AssetAdjustmentReversal.Status.REVERSED
    reversal.reversal_journal = undo_entry
    reversal.save(update_fields=["status", "reversal_journal"])
    if reversal.adjustment.kind == AssetAdjustment.Kind.REVALUATION:
        # إلغاء العكس يعيد أثر إعادة التقييم كاملًا: القيد وتكلفة السجل معًا.
        cost_delta = (
            reversal.adjustment.amount if _is_revaluation_up(reversal.adjustment) else -reversal.adjustment.amount
        )
        _apply_cost_change(reversal.asset, reversal.component, cost_delta)
        # إلغاء العكس يعيد أثر التعديل كاملًا: إعادة الحساب من تاريخ التعديل
        # نفسه فتعود أقساط الفترة بين التاريخين كما كانت عليه.
        _recalculate_later_depreciation(
            reversal.asset,
            reversal.component,
            reversal.adjustment.event_date - timedelta(days=1),
            user=user,
        )
    log_action(
        user=user,
        company=reversal.asset.company,
        action="reverse",
        resource_type="asset_adjustment_reversal",
        object_id=reversal.pk,
        label=f"{reversal.asset.code} — إلغاء عكس {reversal.adjustment.get_kind_display()}",
        details={"reason": reason, "event_date": str(event_date), "undo_entry": undo_entry.number},
    )
    return reversal
