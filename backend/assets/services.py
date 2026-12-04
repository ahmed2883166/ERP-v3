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
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import dateparse

from accounting.services import get_account, get_or_create_account, post_journal
from core.services import next_number
from treasury.models import TreasuryAccount, TreasuryTransaction

from .models import (
    Asset, AssetCategory, AssetComponent, AssetDepreciation, AssetDisposal,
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
    """تقريب مبلغ إلى قرشين (نصف لأعلى)."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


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


def monthly_amount(cost, salvage_value, useful_life_months) -> Decimal:
    """قسط الشهر الكامل لمكوّن/أصل (قسط ثابت)."""
    cost, salvage_value = Decimal(str(cost)), Decimal(str(salvage_value))
    if useful_life_months <= 0:
        raise ValueError("العمر الإنتاجي يجب أن يكون أكبر من صفر.")
    return _q((cost - salvage_value) / Decimal(useful_life_months))


def seed_asset_categories(company):
    """إنشاء فئات الأصول السبع الافتراضية للشركة (آمن عند التكرار)."""
    created = []
    for code, name_ar in DEFAULT_CATEGORIES:
        category, was_created = AssetCategory.objects.get_or_create(
            company=company, code=code, defaults={"name_ar": name_ar})
        if was_created:
            created.append(category)
    return created


def resolve_asset_accounts(company, category=None, explicit=None):
    """حسابات الأصل الخمسة: صريح > حسابات الفئة > حسابات النظام الافتراضية."""
    explicit = explicit or {}
    result = {}
    for field, code in (
        ("asset_account", ACCT_ASSET),
        ("accumulated_depreciation_account", ACCT_ACCUMULATED),
        ("depreciation_expense_account", ACCT_EXPENSE),
        ("disposal_gain_account", ACCT_GAIN),
        ("disposal_loss_account", ACCT_LOSS),
    ):
        if explicit.get(field):
            result[field] = explicit[field]
        elif category is not None and getattr(category, field, None):
            result[field] = getattr(category, field)
        else:
            result[field] = get_or_create_account(company, code)
    return result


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
    if (asset.status == Asset.Status.ACTIVE and asset.base_cost == 0
            and not asset.components.filter(
                status=AssetComponent.Status.ACTIVE).exists()):
        last = asset.disposals.order_by("-disposal_date", "-id").first()
        asset.status = Asset.Status.DISPOSED
        asset.disposed_at = last.disposal_date if last else asset.disposed_at
        asset.save(update_fields=["status", "disposed_at"])
    return asset


# ---------------------------------------------------------------- اقتناء
def _treasury_account_or_raise(company, treasury_account_id):
    try:
        account = TreasuryAccount.objects.get(
            pk=treasury_account_id, company=company)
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
    if asset.status != Asset.Status.ACTIVE:
        raise ValueError("الأصل مستبعد — لا يمكن تسجيل اقتنائه.")
    treasury_account = _treasury_account_or_raise(asset.company, treasury_account_id)
    locked = TreasuryAccount.objects.select_for_update().get(pk=treasury_account.pk)
    if locked.current_balance < asset.original_cost:
        raise ValueError("الرصيد الحالي لحساب الخزينة لا يكفي لسداد تكلفة الأصل.")
    entry = post_journal(
        company=asset.company,
        entry_date=asset.acquisition_date,
        description=f"اقتناء الأصل {asset.code} — {asset.name_ar}",
        lines=[
            {"account": asset.asset_account, "debit": asset.original_cost,
             "credit": ZERO},
            {"account": locked.account, "debit": ZERO,
             "credit": asset.original_cost},
        ],
        source_type="asset_acquisition",
        source_id=str(asset.pk),
        created_by=user,
    )
    txn = TreasuryTransaction.objects.create(
        company=asset.company,
        treasury_account=locked,
        kind=TreasuryTransaction.Kind.PAYMENT,
        amount=asset.original_cost,
        transaction_date=asset.acquisition_date,
        description=f"سداد تكلفة اقتناء الأصل: {asset.name_ar}",
        counterpart_account=asset.asset_account,
        journal_entry=entry,
        created_by=user,
    )
    locked.current_balance -= asset.original_cost
    locked.save(update_fields=["current_balance"])
    asset.acquisition_source = Asset.AcquisitionSource.CASH
    asset.acquisition_journal = entry
    asset.acquisition_treasury_transaction = txn
    asset.save(update_fields=["acquisition_source", "acquisition_journal",
                              "acquisition_treasury_transaction"])
    return asset


@transaction.atomic
def acquire_asset_via_invoice(asset: Asset, *, supplier, invoice_number=None,
                              invoice_date=None, amount, user=None):
    """اقتناء عبر فاتورة مورّد: إنشاء فاتورة أصل وترحيلها.

    الترحيل (في purchasing) مدين حساب الأصل / دائن الموردين (2000)،
    والفاتورة تحمل FK عاديًا إلى الأصل فيجوز لأصل واحد عدة فواتير.
    """
    from purchasing.models import PurchaseInvoice
    from purchasing.services import post_purchase_invoice

    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.status != Asset.Status.ACTIVE:
        raise ValueError("الأصل مستبعد — لا يمكن ربط فاتورة شراء به.")
    amount = Decimal(str(amount))
    if amount <= 0:
        raise ValueError("مبلغ فاتورة الأصل يجب أن يكون أكبر من صفر.")
    invoice_date = invoice_date or asset.acquisition_date
    if invoice_number:
        if PurchaseInvoice.objects.filter(
                company=asset.company, number=invoice_number).exists():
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
        subtotal=amount,
        tax_total=ZERO,
        total=amount,
        asset=asset,
        notes=f"فاتورة اقتناء الأصل {asset.code} — {asset.name_ar}",
        created_by=user,
    )
    post_purchase_invoice(invoice, user=user)
    return invoice


def mark_asset_acquired_by_invoice(asset: Asset, entry):
    """تثبيت الاقتناء عند ترحيل أول فاتورة مورّد للأصل (الفواتير اللاحقة
    للأصل نفسه لا تعيد كتابة قيد الاقتناء — الأصل مُقتنى مرة واحدة)."""
    if asset.acquisition_journal_id is None:
        asset.acquisition_source = Asset.AcquisitionSource.SUPPLIER_INVOICE
        asset.acquisition_journal = entry
        asset.save(update_fields=["acquisition_source", "acquisition_journal"])


def unmark_asset_acquired_by_invoice(asset: Asset, entry):
    """إلغاء تثبيت الاقتناء عند عكس فاتورة الاقتناء — مرفوض بعد أي إهلاك."""
    if asset.acquisition_journal_id != entry.pk:
        return
    if asset.depreciations.exists():
        raise ValueError(
            "لا يمكن عكس فاتورة اقتناء الأصل بعد ترحيل إهلاك عليه.")
    asset.acquisition_source = Asset.AcquisitionSource.NONE
    asset.acquisition_journal = None
    asset.save(update_fields=["acquisition_source", "acquisition_journal"])


# ---------------------------------------------------------------- إهلاك
def _last_depreciation_date(asset: Asset, component, up_to):
    """تاريخ آخر قسط مرحّل للوحدة حتى التاريخ المحدد (أو بداية الإهلاك − يوم)."""
    last = AssetDepreciation.objects.filter(
        asset=asset, component=component, period_date__lte=up_to,
    ).order_by("-period_date", "-id").first()
    if last:
        return last.period_date
    start = asset.depreciation_start_date
    if component is not None and component.depreciation_start_date:
        start = component.depreciation_start_date
    return start - timedelta(days=1)


def _unit_due(asset: Asset, component, up_to):
    """القسط المستحق لوحدة حتى تاريخ ما، من آخر قسط مرحّل حتى ذلك التاريخ.

    يمشي شهرًا بشهر (تناسب الأيام) فيغطي الفترات الفائتة كلها، ويُسقَف
    بالقيمة القابلة للإهلاك المتبقية.
    """
    if component is None:
        cost, salvage, life = asset.base_cost, asset.salvage_value, asset.useful_life_months
        start = asset.depreciation_start_date
    else:
        cost, salvage, life = (component.original_cost, component.salvage_value,
                               component.useful_life_months)
        start = component.depreciation_start_date or asset.depreciation_start_date
    if up_to < start:
        return ZERO
    last_date = _last_depreciation_date(asset, component, up_to)
    if up_to <= last_date:
        return ZERO
    accumulated = asset.accumulated_for_unit(component)
    remaining = max(ZERO, cost - salvage - accumulated)
    if remaining <= 0:
        return ZERO
    monthly = monthly_amount(cost, salvage, life)
    total = ZERO
    cursor = last_date + timedelta(days=1)
    while cursor <= up_to:
        month_end = date(cursor.year, cursor.month,
                         calendar.monthrange(cursor.year, cursor.month)[1])
        seg_end = min(month_end, up_to)
        days_in_month = calendar.monthrange(cursor.year, cursor.month)[1]
        days = (seg_end - cursor).days + 1
        total += monthly * Decimal(days) / Decimal(days_in_month)
        cursor = seg_end + timedelta(days=1)
    return min(_q(total), remaining)


def _post_depreciation(asset: Asset, items, entry_date, description, user,
                       *, is_partial):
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
            {"account": asset.depreciation_expense_account, "debit": total,
             "credit": ZERO},
            {"account": asset.accumulated_depreciation_account, "debit": ZERO,
             "credit": total},
        ],
        source_type="asset_depreciation",
        source_id=str(asset.pk),
        created_by=user,
    )
    for component, amount, period_date in items:
        AssetDepreciation.objects.create(
            asset=asset, component=component, period_date=period_date,
            amount=amount, is_partial=is_partial, journal_entry=entry)
    return entry, total


def _check_no_later_depreciation(asset: Asset, component, up_to):
    if AssetDepreciation.objects.filter(
            asset=asset, component=component, period_date__gt=up_to).exists():
        raise ValueError(
            "توجد أقساط إهلاك بتاريخ لاحق؛ لا يمكن احتساب إهلاك بتاريخ أسبق.")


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
    if up_to_date < asset.depreciation_start_date:
        return None, ZERO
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
        asset, items, up_to_date,
        f"إهلاك جزئي حتى {up_to_date} — {asset.name_ar}", user, is_partial=True)


@transaction.atomic
def run_monthly_depreciation(company, year, month, user=None):
    """تشغيل الإهلاك الشهري لكل أصول الشركة النشطة المقتناة.

    قيد واحد لكل أصل (مصروف الإهلاك / مجمع الإهلاك) يجمع وحداته، وسطر
    إهلاك لكل وحدة بتاريخ آخر يوم في الشهر. إعادة التشغيل للشهر نفسه
    آمنة: الوحدات المرحّلة تُتخطّى، والأصول المقتناة حديثًا تُلحق فقط.
    """
    if not (1 <= month <= 12):
        raise ValueError("الشهر يجب أن يكون بين 1 و 12.")
    month_end = date(year, month, calendar.monthrange(year, month)[1])
    assets = Asset.objects.filter(
        company=company, status=Asset.Status.ACTIVE,
        acquisition_journal__isnull=False,
        depreciation_start_date__lte=month_end,
    ).order_by("code")
    posted, skipped, errors = [], [], []
    total_amount = ZERO
    for asset in assets:
        try:
            with transaction.atomic():
                locked = Asset.objects.select_for_update().get(pk=asset.pk)
                items = []
                for component, _cost, _salv, _life, _start in locked.units():
                    if _start > month_end:
                        continue
                    # قسط كامل مرحّل لهذه الوحدة في هذا الشهر؟ تُتخطّى.
                    if AssetDepreciation.objects.filter(
                            asset=locked, component=component, is_partial=False,
                            period_date__year=year,
                            period_date__month=month).exists():
                        continue
                    amount = _unit_due(locked, component, month_end)
                    if amount > 0:
                        items.append((component, amount, month_end))
                if not items:
                    skipped.append({"asset": locked.code, "reason": "لا قسط مستحق"})
                    continue
                entry, amount = _post_depreciation(
                    locked, items, month_end,
                    f"إهلاك الأصل {locked.name_ar} — {year}-{month:02d}",
                    user, is_partial=False)
                posted.append({"asset": locked.code, "amount": str(amount),
                               "journal": entry.number if entry else None})
                total_amount += amount
        except ValueError as exc:
            errors.append({"asset": asset.code, "error": str(exc)})
    return {
        "year": year, "month": month, "period_end": str(month_end),
        "assets_posted": len(posted), "assets_skipped": len(skipped),
        "total_amount": str(total_amount),
        "posted": posted, "skipped": skipped, "errors": errors,
    }


# ---------------------------------------------------------------- استبعاد
def _disposal_journal(asset: Asset, *, event_date, proceeds, treasury_account,
                      accumulated, cost, gain, loss, user, label):
    """قيد الاستبعاد: مدين النقدية (إن وُجدت) + مدين مجمع الإهلاك +
    مدين خسارة الاستبعاد (أو دائن ربحها) / دائن تكلفة الأصل."""
    lines = []
    if proceeds > 0:
        lines.append({"account": treasury_account.account, "debit": proceeds,
                      "credit": ZERO, "description": f"متحصلات {label}"})
    if accumulated > 0:
        lines.append({"account": asset.accumulated_depreciation_account,
                      "debit": accumulated, "credit": ZERO,
                      "description": f"إقفال مجمع إهلاك {label}"})
    if loss > 0:
        lines.append({"account": asset.disposal_loss_account, "debit": loss,
                      "credit": ZERO, "description": f"خسارة استبعاد {label}"})
    lines.append({"account": asset.asset_account, "debit": ZERO, "credit": cost,
                  "description": f"استبعاد تكلفة {label}"})
    if gain > 0:
        lines.append({"account": asset.disposal_gain_account, "debit": ZERO,
                      "credit": gain, "description": f"ربح استبعاد {label}"})
    return post_journal(
        company=asset.company, entry_date=event_date,
        description=f"استبعاد {label}",
        lines=lines, source_type="asset_disposal", source_id=str(asset.pk),
        created_by=user)


def _record_treasury_receipt(asset: Asset, treasury_account, amount, event_date,
                             description, entry, user):
    locked = TreasuryAccount.objects.select_for_update().get(pk=treasury_account.pk)
    txn = TreasuryTransaction.objects.create(
        company=asset.company, treasury_account=locked,
        kind=TreasuryTransaction.Kind.RECEIPT, amount=amount,
        transaction_date=event_date, description=description,
        counterpart_account=asset.asset_account, journal_entry=entry,
        created_by=user)
    locked.current_balance += amount
    locked.save(update_fields=["current_balance"])
    return txn


@transaction.atomic
def dispose_asset(asset: Asset, disposal_date, proceeds, treasury_account_id=None,
                  user=None) -> AssetDisposal:
    """استبعاد الأصل كله: قسط جزئي حتى التاريخ أولًا (دائمًا إن استحق)،
    ثم قيد الاستبعاد بربح/خسارة، ثم إغلاق الأصل ومكوناته."""
    asset = Asset.objects.select_for_update().get(pk=asset.pk)
    if asset.status != Asset.Status.ACTIVE or not asset.is_acquired:
        raise ValueError("الأصل غير نشط أو لم يُقتنَ بعد.")
    disposal_date = _as_date(disposal_date, "تاريخ الاستبعاد")
    proceeds = Decimal(str(proceeds or "0"))
    if proceeds < 0:
        raise ValueError("متحصلات البيع لا يمكن أن تكون سالبة.")
    if disposal_date < asset.depreciation_start_date:
        raise ValueError("تاريخ الاستبعاد يسبق بداية الإهلاك.")
    for component, *_ in asset.units():
        _check_no_later_depreciation(asset, component, disposal_date)
    treasury_account = None
    if proceeds > 0:
        treasury_account = _treasury_account_or_raise(
            asset.company, treasury_account_id)
    # القسط الجزئي حتى تاريخ الاستبعاد — حتى لو رُحّل قسط الشهر نفسه.
    post_partial_depreciation(asset, disposal_date, user=user)
    accumulated = asset.accumulated_depreciation
    accumulated = min(accumulated, asset.depreciable_amount)
    nbv = asset.original_cost - accumulated
    gain = max(ZERO, proceeds - nbv)
    loss = max(ZERO, nbv - proceeds)
    entry = _disposal_journal(
        asset, event_date=disposal_date, proceeds=proceeds,
        treasury_account=treasury_account, accumulated=accumulated,
        cost=asset.original_cost, gain=gain, loss=loss, user=user,
        label=f"الأصل {asset.name_ar}")
    if proceeds > 0:
        _record_treasury_receipt(
            asset, treasury_account, proceeds, disposal_date,
            f"متحصلات استبعاد الأصل: {asset.name_ar}", entry, user)
    disposal = AssetDisposal.objects.create(
        asset=asset, component=None, disposal_date=disposal_date,
        proceeds=proceeds, treasury_account=treasury_account,
        accumulated_depreciation=accumulated, net_book_value=nbv,
        gain=gain, loss=loss, journal_entry=entry, created_by=user)
    asset.components.filter(status=AssetComponent.Status.ACTIVE).update(
        status=AssetComponent.Status.DISPOSED, disposed_at=disposal_date)
    asset.status = Asset.Status.DISPOSED
    asset.disposed_at = disposal_date
    asset.disposal_proceeds = proceeds
    asset.disposal_journal = entry
    asset.save(update_fields=["status", "disposed_at", "disposal_proceeds",
                              "disposal_journal"])
    return disposal


@transaction.atomic
def dispose_component(asset: Asset, component: AssetComponent, disposal_date,
                      proceeds, treasury_account_id=None, user=None) -> AssetDisposal:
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
    proceeds = Decimal(str(proceeds or "0"))
    if proceeds < 0:
        raise ValueError("متحصلات البيع لا يمكن أن تكون سالبة.")
    start = component.depreciation_start_date or asset.depreciation_start_date
    if disposal_date < start:
        raise ValueError("تاريخ الاستبعاد يسبق بداية إهلاك المكوّن.")
    _check_no_later_depreciation(asset, component, disposal_date)
    treasury_account = None
    if proceeds > 0:
        treasury_account = _treasury_account_or_raise(
            asset.company, treasury_account_id)
    post_partial_depreciation(asset, disposal_date, user=user, component=component)
    accumulated = component.accumulated_depreciation
    accumulated = min(accumulated, max(
        ZERO, component.original_cost - component.salvage_value))
    nbv = component.original_cost - accumulated
    gain = max(ZERO, proceeds - nbv)
    loss = max(ZERO, nbv - proceeds)
    entry = _disposal_journal(
        asset, event_date=disposal_date, proceeds=proceeds,
        treasury_account=treasury_account, accumulated=accumulated,
        cost=component.original_cost, gain=gain, loss=loss, user=user,
        label=f"المكوّن {component.name_ar} من الأصل {asset.name_ar}")
    if proceeds > 0:
        _record_treasury_receipt(
            asset, treasury_account, proceeds, disposal_date,
            f"متحصلات استبعاد المكوّن: {component.name_ar}", entry, user)
    disposal = AssetDisposal.objects.create(
        asset=asset, component=component, disposal_date=disposal_date,
        proceeds=proceeds, treasury_account=treasury_account,
        accumulated_depreciation=accumulated, net_book_value=nbv,
        gain=gain, loss=loss, journal_entry=entry, created_by=user)
    component.status = AssetComponent.Status.DISPOSED
    component.disposed_at = disposal_date
    component.save(update_fields=["status", "disposed_at"])
    sync_asset_cost(asset)
    maybe_retire_empty_asset(asset)
    return disposal


# ---------------------------------------------------------------- استبدال
@transaction.atomic
def replace_component(asset: Asset, old_component: AssetComponent, *,
                      replacement_date, new_code, new_name, new_cost,
                      new_life_months, new_salvage=ZERO,
                      purchase_source, treasury_account_id=None, supplier=None,
                      invoice_number=None, warranty=False, valuation_amount=None,
                      user=None) -> AssetReplacement:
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
    if replacement_date < asset.depreciation_start_date:
        raise ValueError("تاريخ الاستبدال يسبق بداية الإهلاك.")
    _check_no_later_depreciation(asset, old, replacement_date)
    new_salvage = Decimal(str(new_salvage or "0"))
    if new_life_months <= 0:
        raise ValueError("عمر المكوّن الجديد يجب أن يكون أكبر من صفر.")
    if warranty:
        if valuation_amount is None or Decimal(str(valuation_amount)) <= 0:
            raise ValueError(
                "استبدال الضمان يحتاج قيمة تقييم صريحة أكبر من صفر — "
                "لا يُسجَّل بصفر صامت.")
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
    old_accumulated = min(old_accumulated, max(
        ZERO, old.original_cost - old.salvage_value))
    old_nbv = old.original_cost - old_accumulated

    # 2) رجل الشراء.
    purchase_journal = None
    supplier_invoice = None
    treasury_account = None
    if purchase_source == AssetReplacement.PurchaseSource.CASH:
        treasury_account = _treasury_account_or_raise(
            asset.company, treasury_account_id)
        locked = TreasuryAccount.objects.select_for_update().get(
            pk=treasury_account.pk)
        if locked.current_balance < new_cost:
            raise ValueError("رصيد الخزينة لا يكفي لشراء المكوّن الجديد.")
        purchase_journal = post_journal(
            company=asset.company, entry_date=replacement_date,
            description=f"شراء مكوّن بديل {new_name} للأصل {asset.name_ar}",
            lines=[
                {"account": asset.asset_account, "debit": new_cost, "credit": ZERO},
                {"account": locked.account, "debit": ZERO, "credit": new_cost},
            ],
            source_type="asset_replacement_purchase", source_id=str(asset.pk),
            created_by=user)
        TreasuryTransaction.objects.create(
            company=asset.company, treasury_account=locked,
            kind=TreasuryTransaction.Kind.PAYMENT, amount=new_cost,
            transaction_date=replacement_date,
            description=f"شراء مكوّن بديل: {new_name}",
            counterpart_account=asset.asset_account,
            journal_entry=purchase_journal, created_by=user)
        locked.current_balance -= new_cost
        locked.save(update_fields=["current_balance"])
    elif purchase_source == AssetReplacement.PurchaseSource.SUPPLIER_INVOICE:
        from purchasing.models import PurchaseInvoice
        from purchasing.services import post_purchase_invoice

        if supplier is None:
            raise ValueError("استبدال بفاتورة مورّد يحتاج مورّدًا.")
        if invoice_number:
            if PurchaseInvoice.objects.filter(
                    company=asset.company, number=invoice_number).exists():
                raise ValueError(f"رقم الفاتورة {invoice_number} مستخدم من قبل.")
            number = invoice_number
        else:
            number = next_number(
                asset.company, "purchase_invoice_counter", "PI")
        supplier_invoice = PurchaseInvoice.objects.create(
            company=asset.company, branch=asset.branch, supplier=supplier,
            number=number, invoice_date=replacement_date,
            subtotal=new_cost, tax_total=ZERO, total=new_cost, asset=asset,
            notes=f"فاتورة مكوّن بديل {new_name} للأصل {asset.code}",
            created_by=user)
        post_purchase_invoice(supplier_invoice, user=user)
        purchase_journal = supplier_invoice.journal_entry
    else:  # WARRANTY — بلا مقابل نقدي، بالقيمة المقيَّمة صراحةً.
        purchase_journal = post_journal(
            company=asset.company, entry_date=replacement_date,
            description=f"استبدال ضمان للمكوّن {new_name} — الأصل {asset.name_ar}",
            lines=[
                {"account": asset.asset_account, "debit": new_cost, "credit": ZERO},
                {"account": get_account(asset.company, ACCT_OTHER_REVENUE),
                 "debit": ZERO, "credit": new_cost},
            ],
            source_type="asset_replacement_warranty", source_id=str(asset.pk),
            created_by=user)

    # 3) رجل تقاعد القديم: مجمعه + خسارته (قيمته الدفترية) / تكلفته.
    retirement_lines = []
    if old_accumulated > 0:
        retirement_lines.append(
            {"account": asset.accumulated_depreciation_account,
             "debit": old_accumulated, "credit": ZERO,
             "description": f"إقفال مجمع إهلاك {old.name_ar}"})
    if old_nbv > 0:
        retirement_lines.append(
            {"account": asset.disposal_loss_account, "debit": old_nbv,
             "credit": ZERO, "description": f"خسارة تقاعد {old.name_ar}"})
    retirement_lines.append(
        {"account": asset.asset_account, "debit": ZERO,
         "credit": old.original_cost,
         "description": f"تقاعد تكلفة {old.name_ar}"})
    retirement_journal = post_journal(
        company=asset.company, entry_date=replacement_date,
        description=f"تقاعد المكوّن {old.name_ar} من الأصل {asset.name_ar}",
        lines=retirement_lines,
        source_type="asset_replacement_retirement", source_id=str(asset.pk),
        created_by=user)

    # 4) تبديل المكونات ومزامنة تكلفة الأصل.
    new_component = AssetComponent.objects.create(
        asset=asset, code=new_code, name_ar=new_name,
        original_cost=new_cost, salvage_value=new_salvage,
        useful_life_months=new_life_months,
        depreciation_start_date=replacement_date,
        status=AssetComponent.Status.ACTIVE)
    old.status = AssetComponent.Status.REPLACED
    old.disposed_at = replacement_date
    old.save(update_fields=["status", "disposed_at"])
    sync_asset_cost(asset)
    asset.check_cost_consistent()
    replacement = AssetReplacement.objects.create(
        asset=asset, old_component=old, new_component=new_component,
        replacement_date=replacement_date, new_cost=new_cost,
        valuation_amount=(Decimal(str(valuation_amount))
                          if valuation_amount is not None else None),
        is_warranty=warranty, purchase_source=purchase_source,
        treasury_account=treasury_account, supplier_invoice=supplier_invoice,
        purchase_journal=purchase_journal,
        retirement_journal=retirement_journal, created_by=user)
    return replacement


# ---------------------------------------------------------------- تقارير
def depreciation_schedule(asset: Asset, as_of=None):
    """جدول الإهلاك لأصل: لكل وحدة التكلفة والقسط الشهري والمجمع والمتبقي
    + إسقاط شهري حتى نفاد القيمة القابلة للإهلاك."""
    as_of = as_of or date.today()
    units_out = []
    totals = {"cost": ZERO, "accumulated": ZERO, "net_book_value": ZERO,
              "monthly": ZERO}
    for component, cost, salvage, life, start in asset.units():
        accumulated = asset.accumulated_for_unit(component)
        remaining = max(ZERO, cost - salvage - accumulated)
        monthly = monthly_amount(cost, salvage, life)
        # الإسقاط: من اليوم التالي لآخر قسط حتى نفاد المتبقي.
        projection = []
        last_date = _last_depreciation_date(asset, component, as_of)
        cursor = max(last_date + timedelta(days=1), start)
        left = remaining
        while left > 0 and len(projection) <= life + 1:
            month_end = date(cursor.year, cursor.month,
                             calendar.monthrange(cursor.year, cursor.month)[1])
            seg_end = month_end
            days_in_month = calendar.monthrange(cursor.year, cursor.month)[1]
            days = (seg_end - cursor).days + 1
            amount = min(_q(monthly * Decimal(days) / Decimal(days_in_month)),
                         left)
            if amount <= 0:
                break
            projection.append({"period": f"{cursor.year}-{cursor.month:02d}",
                               "amount": str(amount)})
            left -= amount
            cursor = seg_end + timedelta(days=1)
        unit = {
            "component": component.id if component else None,
            "component_code": component.code if component else None,
            "component_name": component.name_ar if component else "الجزء الأساسي",
            "cost": str(cost), "salvage_value": str(salvage),
            "useful_life_months": life, "monthly_amount": str(monthly),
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
        "asset": asset.code, "asset_name": asset.name_ar,
        "status": asset.status, "as_of": str(as_of),
        "units": units_out,
        "totals": {k: str(v) for k, v in totals.items()},
    }


def register_report(company):
    """تقرير السجل: كل أصل بتكلفته ومجمعه وقيمته الدفترية + الإجماليات."""
    rows = []
    totals = {"cost": ZERO, "accumulated": ZERO, "net_book_value": ZERO}
    for asset in Asset.objects.filter(company=company).select_related(
            "category", "branch").prefetch_related("components", "depreciations"):
        accumulated = asset.accumulated_depreciation
        nbv = asset.original_cost - accumulated
        rows.append({
            "id": asset.id, "code": asset.code, "name": asset.name_ar,
            "category": asset.category.name_ar, "branch": asset.branch.name,
            "acquisition_date": str(asset.acquisition_date),
            "original_cost": str(asset.original_cost),
            "accumulated": str(accumulated), "net_book_value": str(nbv),
            "status": asset.status,
            "is_acquired": asset.is_acquired,
        })
        totals["cost"] += asset.original_cost
        totals["accumulated"] += accumulated
        totals["net_book_value"] += nbv
    return {"rows": rows, "totals": {k: str(v) for k, v in totals.items()}}
