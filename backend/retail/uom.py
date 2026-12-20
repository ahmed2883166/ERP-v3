"""وحدات القياس ومعامل التحويل في ERP v3.

القاعدة الحاكمة:
- الكمية على سطر المستند **بوحدة الإدخال** (٣ كراتين × ١٠٠ جنيه)، فكل حساب
  مال (كمية × سعر) يظل كما هو ولا يتحرك قرش.
- كل ما يمس المخزون أو التكلفة يُحوَّل إلى **الوحدة الأساسية للصنف**:
  الكمية = كمية الإدخال × المعامل، وتكلفة الوحدة الأساسية = سعر وحدة
  الإدخال ÷ المعامل (بلا تقريب مبكر — التقريب على إجمالي السطر).
- المعامل يُحفظ على السطر نفسه (`unit_factor`) وقت الإدخال، لا يُقرأ من
  الصنف وقت التقرير: تغيير معامل الصنف بعد شهور لا يغيّر مستندًا قديمًا.

هذا الملف يضم أدوات مشتركة بين المبيعات والمشتريات والمرتجعات والواجهات.
"""

from decimal import Decimal, ROUND_HALF_UP

# كمية المخزون تُحفظ بثلاث منازل (كسر الكرتونة مسموح: ٣٫٢٥ كرتونة).
BASE_QTY_Q = Decimal("0.001")

ONE = Decimal("1")


def base_unit_of(product):
    """الوحدة الأساسية المسجّلة للصنف، أو None للأصناف القديمة.

    None يعني أن الوحدة النصية `Product.unit` هي الأساسية، وهذا لا
    يتغيّر فيه شيء عن السلوك قبل إضافة وحدات القياس.
    """
    return product.base_unit if product.base_unit_id else None


def base_unit_label(product) -> str:
    """اسم الوحدة الأساسية كما يظهر للمستخدم (بلا كسر لو لم تُسجَّل وحدة)."""
    unit = base_unit_of(product)
    if unit is not None:
        return unit.name
    return (product.unit or "").strip() or "قطعة"


def factor_to_base(product, unit) -> Decimal:
    """معامل وحدة معيّنة إلى الوحدة الأساسية للصنف.

    - بلا وحدة، أو الوحدة هي الأساسية: ١.
    - وحدة بديلة معرَّفة على الصنف: معاملها المحفوظ.
    - وحدة غير معرَّفة على الصنف: ValueError برسالة عربية واضحة.
    """
    if unit is None:
        return ONE
    base = base_unit_of(product)
    if base is not None and base.pk == unit.pk:
        return ONE
    from retail.models import ProductUnit

    row = ProductUnit.objects.filter(product=product, unit=unit, is_active=True).first()
    if row is None:
        raise ValueError(
            f"الوحدة «{getattr(unit, 'name', unit)}» غير معرَّفة على الصنف "
            f"«{product.name}» — عرّفها بمعامل تحويل من شاشة الصنف أولًا."
        )
    return row.factor


def resolve_line_unit(product, unit):
    """يرجع (الوحدة، المعامل) لسطر مستند على الصنف — يُستخدم في السيريالايزر."""
    if unit is None:
        return None, ONE
    if getattr(unit, "company_id", None) is not None and unit.company_id != product.company_id:
        raise ValueError("الوحدة يجب أن تتبع نفس شركة الصنف.")
    return unit, factor_to_base(product, unit)


def to_base_quantity(quantity, factor) -> Decimal:
    """كمية المخزون بالوحدة الأساسية = كمية الإدخال × المعامل (٣ منازل)."""
    quantity = Decimal(str(quantity or 0))
    factor = Decimal(str(factor or 1))
    return (quantity * factor).quantize(BASE_QTY_Q, rounding=ROUND_HALF_UP)


def to_base_unit_cost(unit_cost, factor) -> Decimal:
    """تكلفة الوحدة الأساسية = سعر وحدة الإدخال ÷ المعامل — بلا تقريب مبكر.

    التقريب يتم على إجمالي السطر عند الترحيل، فلا يتراكم فرق القرش في
    طبقات التكلفة (١٠٠ جنيه للكرتونة ÷ ١٢ = ٨٫٣٣٣٣٣٣ للقطعة).
    """
    unit_cost = Decimal(str(unit_cost or 0))
    factor = Decimal(str(factor or 1))
    if not factor:
        return unit_cost
    return unit_cost / factor


def default_price(product, unit, *, kind: str = "sale"):
    """السعر الافتراضي لوحدة معيّنة: سعر الوحدة البديلة إن حُدِّد،
    وإلا سعر الوحدة الأساسية × المعامل. (الواجهة تستخدمه للملء التلقائي.)
    """
    base_price = product.sale_price if kind == "sale" else product.purchase_price
    base_price = Decimal(str(base_price or 0))
    if unit is None:
        return base_price
    base = base_unit_of(product)
    if base is not None and base.pk == unit.pk:
        return base_price
    from retail.models import ProductUnit

    row = ProductUnit.objects.filter(product=product, unit=unit, is_active=True).first()
    if row is None:
        return base_price
    stored = row.sale_price if kind == "sale" else row.purchase_price
    if stored is not None:
        return Decimal(str(stored))
    factor = row.factor or ONE
    return (base_price * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def base_unit_price(product, unit) -> Decimal:
    """سعر الوحدة الأساسية من سعر وحدة الإدخال المعروض."""
    return default_price(product, unit, kind="sale")
