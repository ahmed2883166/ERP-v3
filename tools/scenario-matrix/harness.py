"""أساس مصفوفة السيناريوهات: سياق معزول، فحوص، ودوال الفحص الحاسم.

كل سيناريو يعمل داخل معاملة تُلغى في آخره، فالقاعدة ترجع نظيفة ولا
تتسرب بيانات بين السيناريوهات ولا تتصادم أكواد/أسماء.
"""

from __future__ import annotations

import datetime
import traceback
from decimal import Decimal

D = Decimal
TODAY = datetime.date.today


class Rollback(Exception):
    """إشارة داخلية لإلغاء معاملة السيناريو بعد نجاحه."""


class Checker:
    def __init__(self):
        self.checks: list[dict] = []

    def _add(self, label, ok, actual, expected):
        self.checks.append({"label": label, "ok": bool(ok), "actual": str(actual)[:400], "expected": str(expected)[:400]})
        return bool(ok)

    def eq(self, label, actual, expected):
        return self._add(label, actual == expected, actual, expected)

    def ne(self, label, actual, unexpected):
        return self._add(label, actual != unexpected, actual, f"≠ {unexpected}")

    def true(self, label, cond, detail=""):
        """شرط يتحقق. `detail` نص الفشل — لا يُكتب «actual» عند النجاح.

        كان يُسجَّل نص الفشل في عمود «actual» حتى عند النجاح، فتقارير
        السيناريوهات تعرض «لا قيد إهلاك للأصل التاني» أمام فحص ناجح.
        """
        ok = bool(cond)
        return self._add(label, ok, "تحقق" if ok else (detail or "لم يتحقق"), "شرط يتحقق")

    def approx(self, label, actual, expected, tol=D("0.01")):
        return self._add(label, abs(D(str(actual)) - D(str(expected))) <= tol, actual, expected)

    def raises(self, label, fn, needle, exc_type=None):
        """يتحقق أن الاستدعاء يُرفض **برسالة التحقق المحددة** لا بأي استثناء.

        `needle` إجباري: «أي استثناء = رفض صحيح» كان يمرّر انهيارًا داخليًا
        (TypeError/AttributeError من None) على أنه تحقق ناجح، فيظهر السيناريو
        أخضر والبرنامج بيقع. `exc_type` اختياري لتضييق النوع كذلك.
        """
        if not needle:
            return self._add(label, False, "الفحص بلا نص رسالة متوقع", "نص رسالة الرفض مطلوب")
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - يُصنَّف أدناه
            msg = str(exc)
            type_ok = exc_type is None or isinstance(exc, exc_type)
            # انهيار داخلي ليس رفضًا: النوع لازم يكون تحققًا لا خطأ برمجي.
            crash = isinstance(exc, (TypeError, AttributeError, KeyError, IndexError, ZeroDivisionError))
            ok = type_ok and not crash and needle in msg
            detail = msg[:300]
            if crash:
                detail = f"انهيار داخلي ({type(exc).__name__}) لا رفض: {msg[:260]}"
            return self._add(label, ok, detail, f"رفض يحتوي «{needle}»")
        return self._add(label, False, "لم يُرفض", f"رفض يحتوي «{needle}»")

    @property
    def ok(self):
        return all(c["ok"] for c in self.checks)


class Ctx:
    """سياق سيناريو واحد: شركة وفرع ومستخدم ومخزنان."""

    def __init__(self, tag: str):
        from retail.tests import make_company
        from warehouses.models import Warehouse

        self.tag = tag
        self.company, self.branch, self.user = make_company()
        self.wh_a = Warehouse.objects.create(
            company=self.company, branch=self.branch, code=f"{tag}A", name="المخزن الافتراضي", is_default=True
        )
        self.wh_b = Warehouse.objects.create(company=self.company, branch=self.branch, code=f"{tag}B", name="المخزن الثاني")
        self._n = 0

    # ————— بناء كائنات —————
    def product(self, *, cost_method="FIFO", tracking="NONE", name=None):
        from retail.models import Product

        self._n += 1
        return Product.objects.create(
            company=self.company,
            name=name or f"صنف {self.tag}-{self._n}",
            sku=f"{self.tag}-{self._n}",
            purchase_price=D("50"),
            sale_price=D("90"),
            tax_rate=D("0"),
            cost_method=cost_method,
            tracking_mode=getattr(Product.TrackingMode, tracking),
        )

    def batch(self, product, number, *, quantity, unit_cost, expiry_days=365):
        from retail.tracking import receive_batch

        return receive_batch(
            company=self.company,
            branch=self.branch,
            product=product,
            batch_number=number,
            expiry_date=TODAY() + datetime.timedelta(days=expiry_days),
            quantity=D(str(quantity)),
            unit_cost=D(str(unit_cost)),
        )

    def receive(self, product, quantity, unit_cost, *, warehouse=None, batch=None, days_ago=0, source_id=None):
        from retail.costing import receive_stock

        self._n += 1
        return receive_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=D(str(quantity)),
            unit_cost=D(str(unit_cost)),
            source_type="scenario_receipt",
            source_id=source_id or f"{self.tag}-R{self._n}",
            warehouse=warehouse or self.wh_a,
            batch=batch,
            movement_date=TODAY() - datetime.timedelta(days=days_ago) if days_ago else None,
        )

    def consume(self, product, quantity, *, warehouse=None, batch=None):
        from retail.costing import consume_stock

        self._n += 1
        return consume_stock(
            company=self.company,
            branch=self.branch,
            product=product,
            quantity=D(str(quantity)),
            source_type="scenario_sale",
            source_id=f"{self.tag}-S{self._n}",
            warehouse=warehouse or self.wh_a,
            batch=batch,
        )

    def transfer(self, product, quantity, *, to_warehouse=None, to_branch=None, batch=None, from_warehouse=None):
        from warehouses.models import WarehouseTransfer, WarehouseTransferLine
        from warehouses.services import post_warehouse_transfer

        self._n += 1
        to_wh = to_warehouse or self.wh_b
        transfer = WarehouseTransfer.objects.create(
            company=self.company,
            branch=self.branch,
            from_warehouse=from_warehouse or self.wh_a,
            to_warehouse=to_wh,
            number=f"{self.tag}-T{self._n}",
            transfer_date=TODAY(),
            created_by=self.user,
        )
        WarehouseTransferLine.objects.create(transfer=transfer, product=product, quantity=D(str(quantity)), batch=batch)
        return post_warehouse_transfer(transfer, created_by=self.user)


# ————— قياسات —————
def _stock_qs(ctx, product, warehouse=None):
    from retail.models import Stock

    qs = Stock.objects.filter(company=ctx.company, branch=ctx.branch, product=product)
    if warehouse is not None:
        return qs.filter(warehouse=warehouse)
    return qs.exclude(warehouse__is_transit=True)


def stock_qty(ctx, product, warehouse=None):
    return sum((row.quantity for row in _stock_qs(ctx, product, warehouse)), D("0"))


def batch_qty(ctx, product):
    from retail.models import ProductBatch

    return sum(
        (row.quantity for row in ProductBatch.objects.filter(company=ctx.company, branch=ctx.branch, product=product)),
        D("0"),
    )


def layer_qty(ctx, product, warehouse=None):
    from retail.models import StockCostLayer

    qs = StockCostLayer.objects.filter(
        company=ctx.company, branch=ctx.branch, product=product, quantity__gt=0
    )
    if warehouse is not None:
        qs = qs.filter(warehouse=warehouse)
    else:
        qs = qs.exclude(warehouse__is_transit=True)
    return sum((row.quantity for row in qs), D("0"))


def layer_value(ctx, product, warehouse=None):
    from retail.models import StockCostLayer

    qs = StockCostLayer.objects.filter(
        company=ctx.company, branch=ctx.branch, product=product, quantity__gt=0
    )
    if warehouse is not None:
        qs = qs.filter(warehouse=warehouse)
    else:
        qs = qs.exclude(warehouse__is_transit=True)
    return sum((row.quantity * row.unit_cost for row in qs), D("0"))


def batch_tracked(product):
    return getattr(product.tracking_mode, "value", product.tracking_mode) == "BATCH"


def stock_equals_batches(ck, ctx, product, label):
    """الفحص الحاسم: رصيد المخزون (بدون المخازن العابرة) = مجموع أرصدة التشغيلات.

    يُطبَّق على الأصناف المتتبعة بالتشغيلة فقط، وبعد مسار مستند كامل يخفض
    كمية التشغيلة (المبيعات/التحويل). الصرف المباشر عبر دوال التكلفة
    لا يحرّك كمية التشغيلة، فلا يُقاس بهذا الفحص.
    """
    if not batch_tracked(product):
        return ck.true(f"{label}: فحص التشغيلات", True, "صنف غير متتبع بالتشغيلة — لا ينطبق")
    return ck.eq(f"{label}: Stock = مجموع التشغيلات", stock_qty(ctx, product), batch_qty(ctx, product))


def layers_cover_stock(ck, ctx, product, label):
    """طبقات التكلفة تغطي كمية المخزون — لطرق FIFO فقط (AVG بلا طبقات)."""
    if getattr(product.cost_method, "value", product.cost_method) != "FIFO":
        return ck.true(f"{label}: طبقات التكلفة", True, "طريقة التقييم ليست FIFO — لا ينطبق")
    return ck.eq(f"{label}: طبقات التكلفة = كمية المخزون", layer_qty(ctx, product), stock_qty(ctx, product))


def journal_balanced(ctx, source_type, source_id, *, expect_entry=True):
    """(توازن القيد، وصف). `expect_entry=True`: غياب القيد فشل لا تخطّي.

    غياب القيد كان يُعاد None، ومن يفحص بـ`is not False` كان يمرّره أخضر —
    فيظهر «لا قيد إهلاك للأصل التاني» نتيجةً ناجحة. غياب القيد الآن False
    صريح إلا لو السيناريو أعلن `expect_entry=False` (مستند لا يُقيَّد).
    """
    from django.apps import apps

    try:
        entry_model = apps.get_model("accounting", "JournalEntry")
        line_model = apps.get_model("accounting", "JournalLine")
    except LookupError:
        return None, "موديل القيود غير متاح"
    entries = entry_model.objects.filter(company=ctx.company, source_type=source_type, source_id=str(source_id))
    if not entries.exists():
        if expect_entry:
            return False, "لا قيد لهذا المستند — القيد متوقع"
        return None, "لا قيد لهذا المستند (غير متوقع عمدًا)"
    debit = credit = D("0")
    for entry in entries:
        for line in line_model.objects.filter(entry=entry):
            d = getattr(line, "debit", None)
            c = getattr(line, "credit", None)
            if d is None or c is None:
                return None, "حقول القيد مختلفة"
            debit += D(str(d))
            credit += D(str(c))
    return debit == credit, f"مدين {debit} / دائن {credit}"


def make_adjustment(ctx, *, reason="CORRECTION"):
    """تسوية مخزون — تمرر reason_kind فقط لو الحقل موجود على هذا الرأس."""
    from retail.models import StockAdjustment

    kwargs = dict(company=ctx.company, branch=ctx.branch, adjustment_date=TODAY(), created_by=ctx.user)
    if any(f.name == "reason_kind" for f in StockAdjustment._meta.get_fields()):
        kwargs["reason_kind"] = reason
    return StockAdjustment.objects.create(**kwargs)


def run_one(fn, tag):
    """يشغّل سيناريو داخل معاملة تُلغى، ويرجع الفحوص."""
    from django.db import transaction

    ck = Checker()
    try:
        with transaction.atomic():
            ctx = Ctx(tag)
            fn(ctx, ck)
            raise Rollback
    except Rollback:
        pass
    except Exception:  # noqa: BLE001 - أي استثناء = فشل السيناريو
        ck._add("السيناريو اكتمل بلا استثناء", False, traceback.format_exc()[-500:], "تنفيذ كامل")
    return ck
