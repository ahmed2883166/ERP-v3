"""حسابات المنتج المحاسبية — المخزون وتكلفة المبيعات والإيراد.

فئة المنتج تربط ثلاثة حسابات من دليل حسابات الشركة، والمنتج يرث منها
ويستطيع مخالفتها. ترتيب الحل:

    حساب المنتج الصريح > حساب الفئة > الحساب الافتراضي بالكود (1200/5000/4000)

لا يُنشئ هذا الملف أي حساب في دليل الشركة: الحساب الافتراضي يُقرأ بـ
`get_account`، وغيابه يرفع رسالة واضحة بدل كتابة حساب في شجرة العميل.

الاستخدام في مسارات الترحيل: نسخة واحدة من `ProductAccountResolver` لكل
مستند، تُجمّع سطور القيد بالحساب المحلول — فبند بمنتج من فئة «مخزون
المواد الطبية» يُرحَّل على حسابه هو، وباقي البنود على حساباتها.
"""

from decimal import Decimal

from accounting.models import ChartOfAccount
from accounting.services import get_account

CENT = Decimal("0.01")

# الحقل -> (الكود الافتراضي، الاسم في الرسائل، نوع الحساب المطلوب)
PRODUCT_ACCOUNT_FIELDS = {
    "inventory_account": ("1200", "حساب المخزون", ChartOfAccount.Kind.ASSET),
    "cogs_account": ("5000", "حساب تكلفة المبيعات", ChartOfAccount.Kind.EXPENSE),
    "revenue_account": ("4000", "حساب الإيراد", ChartOfAccount.Kind.REVENUE),
}

PRODUCT_ACCOUNT_LABELS = {field: value[1] for field, value in PRODUCT_ACCOUNT_FIELDS.items()}

# جذر شجرة كل دور في دليل الحسابات: الانتماء بالأب لا ببادئة الكود —
# حساب «مخزون مواد طبية» تحت 1200 ينتمي للشجرة ولو كان كوده 1250 أو 12001.
PRODUCT_ACCOUNT_ROOTS = {
    "inventory_account": ("1200",),
    "cogs_account": ("5000",),
    "revenue_account": ("4000",),
}
PRODUCT_ACCOUNT_KINDS = {field: value[2] for field, value in PRODUCT_ACCOUNT_FIELDS.items()}
PRODUCT_ACCOUNT_DEFAULT_CODES = {field: value[0] for field, value in PRODUCT_ACCOUNT_FIELDS.items()}


def resolve_product_accounts(company, *, product=None, category=None, explicit=None, defaults=None):
    """حسابات المنتج الثلاثة بعد الحل.

    product: المنتج (يُقرأ منه التجاوز ومن فئته).
    category: تُستخدم إن لم يكن للمنتج فئة محمّلة (أو لمنتج بلا منتج).
    explicit: تجاوز صريح لحظي (حقل -> حساب).
    defaults: ذاكرة أكواد الشركة الافتراضية داخل المستند الواحد (dict) —
              تُمرَّر من `ProductAccountResolver` فلا يُستعلم عن 1200/5000/4000
              مرة لكل بند.
    """
    if category is None and product is not None:
        category = product.category if product.category_id else None
    if category is not None and getattr(category, "company_id", None) != company.pk:
        raise ValueError("فئة المنتج تابعة لشركة أخرى.")
    explicit = explicit or {}
    for field, account in explicit.items():
        if account is not None and getattr(account, "company_id", None) != company.pk:
            raise ValueError(f"{PRODUCT_ACCOUNT_LABELS.get(field, field)} تابع لشركة أخرى.")
    result = {}
    for field, (code, label, _kind) in PRODUCT_ACCOUNT_FIELDS.items():
        account = explicit.get(field)
        if account is None and product is not None:
            account = getattr(product, field, None)
        if account is None and category is not None:
            account = getattr(category, field, None)
        if account is None:
            if defaults is not None and code in defaults:
                account = defaults[code]
            else:
                try:
                    account = get_account(company, code)
                except ValueError:
                    raise ValueError(
                        f"{label} غير محدد: اضبطه على فئة المنتج أو على الصنف، أو أضف الحساب {code} إلى دليل الحسابات."
                    ) from None
                if defaults is not None:
                    defaults[code] = account
        if getattr(account, "company_id", None) != company.pk:
            raise ValueError(f"{label} تابع لشركة أخرى.")
        result[field] = account
    return result


def distribute_total(values, target):
    """حصص تناسبية لقيم مجموعها `target` بالضبط.

    التقريب النصفي لكل حصة على حدة يترك فرق قرش بين مجموع الحصص والهدف؛
    الفرق يُحمَّل على أكبر بند حتى يبقى إجمالي القيد كما هو تمامًا.
    """
    values = [Decimal(value or "0") for value in values]
    if not values:
        return []
    total = sum(values, Decimal("0"))
    if total == 0:
        shares = [Decimal("0")] * len(values)
    else:
        shares = [(value * target / total).quantize(CENT, rounding="ROUND_HALF_UP") for value in values]
    difference = Decimal(target) - sum(shares, Decimal("0"))
    if difference != 0:
        biggest = max(range(len(values)), key=lambda index: abs(values[index]))
        shares[biggest] += difference
    return shares


def account_tree_ids(company, root_codes):
    """معرّفات حسابات الشجرة تحت أكواد جذر (بما فيها الجذر نفسه)."""
    from accounting.models import ChartOfAccount

    rows = list(ChartOfAccount.objects.filter(company=company).values("id", "code", "parent_id"))
    roots = {row["id"] for row in rows if row["code"] in set(root_codes)}
    children = {}
    for row in rows:
        children.setdefault(row["parent_id"], []).append(row["id"])
    result = set()
    stack = list(roots)
    while stack:
        node = stack.pop()
        if node in result:
            continue
        result.add(node)
        stack.extend(children.get(node, []))
    return result


def inventory_account_codes(company):
    """كل أكواد حسابات المخزون: شجرة 1200 (بأي عمق) + الحسابات المربوطة.

    الحساب المخصص للصنف أو الفئة (1250 مثلًا) قد يكون تحت 1200 في الشجرة،
    وقد يُربط بحساب خارجها. أي تقرير يقارن قيمة المخزون الدفترية بالأستاذ
    يجب أن يجمع كل هذه الحسابات، لا 1200 وحدها: الفلتر الثابت كان يترك
    رصيد الحساب المخصص خارج المقارنة فيظهر فرق وهمي.
    """
    from accounting.models import ChartOfAccount
    from .models import Category, Product

    ids = account_tree_ids(company, PRODUCT_ACCOUNT_ROOTS["inventory_account"])
    codes = set(ChartOfAccount.objects.filter(company=company, pk__in=ids).values_list("code", flat=True))
    for model in (Category, Product):
        codes.update(
            code
            for code in model.objects.filter(company=company).values_list("inventory_account__code", flat=True)
            if code
        )
    return codes


def unlinked_product_accounts(company):
    """حسابات دليل داخلة شجرة المخزون/التكلفة/الإيراد وما ربطتها أي فئة.

    تُعرض في بانر الشاشة بزر «أضِفه كفئة». الجذر نفسه مستثنى: هو
    الحساب الافتراضي الذي تعمل عليه كل فئة غير مربوطة، فلا يُطالب
    بربطه.
    """
    from accounting.models import ChartOfAccount
    from .models import Category

    rows = []
    linked_by_field = {
        field: set(
            Category.objects.filter(company=company)
            .exclude(**{f"{field}__isnull": True})
            .values_list(f"{field}_id", flat=True)
        )
        for field in PRODUCT_ACCOUNT_ROOTS
    }
    for field, roots in PRODUCT_ACCOUNT_ROOTS.items():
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
                    "role": PRODUCT_ACCOUNT_LABELS[field],
                }
            )
    return rows


class ProductAccountResolver:
    """حل حسابات منتجات مستند واحد وتجميع سطور القيد بالحساب."""

    def __init__(self, company):
        self.company = company
        self._by_product = {}
        self._defaults = {}

    def for_product(self, product):
        key = getattr(product, "pk", None)
        if key is not None and key in self._by_product:
            return self._by_product[key]
        accounts = resolve_product_accounts(self.company, product=product, defaults=self._defaults)
        if key is not None:
            self._by_product[key] = accounts
        return accounts

    def account(self, product, field):
        return self.for_product(product)[field]

    def lines(self, entries, *, field, side, branch=None):
        """سطور قيد من (منتج، مبلغ) مجمّعة بالحساب المحلول.

        side: "debit" أو "credit" — المبلغ يُوضع في الجهة المطلوبة.
        """
        if field not in PRODUCT_ACCOUNT_FIELDS:
            raise ValueError(f"حقل حساب غير معروف: {field}")
        if side not in ("debit", "credit"):
            raise ValueError(f"جهة قيد غير معروفة: {side}")
        groups = {}
        order = []
        for product, amount in entries:
            amount = Decimal(amount or "0")
            if amount == 0:
                continue
            account = self.for_product(product)[field]
            if account.pk not in groups:
                groups[account.pk] = [account, Decimal("0")]
                order.append(account.pk)
            groups[account.pk][1] += amount
        lines = []
        for pk in order:
            account, total = groups[pk]
            if total == 0:
                continue
            line = {"account": account, "debit": Decimal("0"), "credit": Decimal("0")}
            line[side] = total
            if branch is not None:
                line["branch"] = branch
            lines.append(line)
        return lines
