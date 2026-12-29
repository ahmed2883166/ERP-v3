"""إعادة بناء Stock.book_value من الطبقات/المتوسط — بلا لمس أي قيد.

القيمة الدفترية لصف المخزون يجب أن تساوي مجموع ما رُحّل على 1200.
`consume_stock_at_cost` كان لا يخصمها لـFIFO، فتراكم فرق بين تقرير
المطابقة والميزان. الأمر يحسب القيمة الصحيحة لكل صف، ويطبع الفروق،
ويكتب فقط بـ--apply — ويرفض الكتابة لو المجموع الجديد يخالف رصيد 1200.
dry-run افتراضي، وتشغيله مرتين لا يغيّر شيئًا (idempotent).
"""

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.core.management.base import BaseCommand
from django.db.models import Sum

from accounting.models import JournalEntry, JournalLine
from core.models import Company
from retail.costing import resolve_cost_method, standard_unit_cost
from retail.models import Stock, StockCostLayer

CENT = Decimal("0.01")


def _expected_book_value(stock):
    """القيمة الصحيحة للصف: FIFO من الطبقات (+ القديم بسعر الشراء)، AVG من المتوسط، STD من المعيارية."""
    method = resolve_cost_method(stock.company, stock.product)
    if method == "STD":
        return (stock.quantity * standard_unit_cost(stock.product)).quantize(CENT, rounding=ROUND_HALF_UP)
    if method == "AVG":
        if not (stock.average_cost_initialized or stock.average_cost > 0):
            return None
        return (stock.quantity * stock.average_cost).quantize(CENT, rounding=ROUND_HALF_UP)
    layers = StockCostLayer.objects.filter(
        company=stock.company,
        branch=stock.branch,
        product=stock.product,
        quantity__gt=0,
    )
    if stock.warehouse_id is None:
        layers = layers.filter(warehouse__isnull=True)
    else:
        layers = layers.filter(warehouse=stock.warehouse)
    value = sum((layer.quantity * layer.unit_cost for layer in layers), Decimal("0"))
    layered_qty = sum((layer.quantity for layer in layers), Decimal("0"))
    uncovered = stock.quantity - layered_qty
    if uncovered > 0:
        value += uncovered * stock.product.purchase_price
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _gl_inventory_by_branch(company):
    """صافي حركة كل حسابات المخزون لكل فرع.

    كان 1200 وحده: صنف مرحّل على حساب مخزون مخصص (1250) يخرج من المقارنة،
    فإما يُكتب book_value غلط أو يُرفض البناء بفرق وهمي.
    """
    from retail.accounts import inventory_account_codes

    totals = defaultdict(lambda: Decimal("0"))
    rows = (
        JournalLine.objects.filter(
            entry__company=company,
            entry__status=JournalEntry.Status.POSTED,
            account__code__in=inventory_account_codes(company),
        )
        .values("branch_id")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    for row in rows:
        totals[row["branch_id"]] = (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))
    return totals


class Command(BaseCommand):
    help = "يعيد بناء قيمة المخزون الدفترية من الطبقات/المتوسط ويطابقها مع حسابات المخزون."

    def add_arguments(self, parser):
        parser.add_argument("--company-id", type=int, default=None)
        parser.add_argument("--apply", action="store_true", help="الكتابة الفعلية (الافتراضي: عرض فقط).")
        parser.add_argument(
            "--allow-gl-difference",
            action="store_true",
            help="يسمح بالكتابة رغم فرق حسابات المخزون (لا يُستخدم إلا بقرار صريح).",
        )

    def handle(self, *args, **options):
        companies = Company.objects.filter(pk=options["company_id"]) if options["company_id"] else Company.objects.all()
        for company in companies:
            stocks = list(Stock.objects.filter(company=company).select_related("product", "branch"))
            changed = []
            unresolved = 0
            new_by_branch = defaultdict(lambda: Decimal("0"))
            old_by_branch = defaultdict(lambda: Decimal("0"))
            for stock in stocks:
                expected = _expected_book_value(stock)
                current = (stock.book_value or Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
                old_by_branch[stock.branch_id] += current
                if expected is None:
                    unresolved += 1
                    new_by_branch[stock.branch_id] += current
                    continue
                new_by_branch[stock.branch_id] += expected
                if expected != current:
                    changed.append((stock, current, expected))
            gl = _gl_inventory_by_branch(company)
            differences = {}
            for branch_id in set(new_by_branch) | set(gl):
                diff = (new_by_branch[branch_id] - (gl.get(branch_id) or Decimal("0"))).quantize(CENT)
                if diff != 0:
                    differences[branch_id] = diff
            self.stdout.write(
                f"شركة {company.pk}: صفوف {len(stocks)} · اتغيرت {len(changed)} · بلا متوسط {unresolved} · "
                f"فرق قبل {sum(old_by_branch.values(), Decimal('0')).quantize(CENT)} · "
                f"فرق بعد {sum(new_by_branch.values(), Decimal('0')).quantize(CENT)}"
            )
            for stock, current, expected in changed[:50]:
                self.stdout.write(f"  صف {stock.pk} ({stock.product.name}): {current} → {expected}")
            if differences:
                self.stdout.write("فروق مع 1200 لكل فرع: " + ", ".join(f"{b}: {d}" for b, d in differences.items()))
            if not options["apply"]:
                self.stdout.write("عرض فقط — أضف --apply للكتابة.")
                continue
            if differences and not options["allow_gl_difference"]:
                self.stderr.write(
                    "أُوقفت الكتابة: القيمة الجديدة تخالف رصيد 1200. راجع الحركات أو استخدم --allow-gl-difference."
                )
                continue
            for stock, _current, expected in changed:
                stock.book_value = expected
                stock.save(update_fields=["book_value"])
            self.stdout.write(f"اتكتب {len(changed)} صفًا.")
