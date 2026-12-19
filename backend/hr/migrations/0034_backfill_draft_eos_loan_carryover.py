"""مسودات تسوية نهاية الخدمة القديمة: تعبئة `loan_carryover` قبل فحص الترحيل.

العمود أُضيف في الهجرة 0022 بقيمة افتراضية صفر، فكل مسودة أُنشئت قبله صارت
تحمل مديونية سلف = 0 مهما كانت سلفها القائمة. ثم دخل العمود في فحص
«اللقطات لا تطابق مدخلاتها» عند الترحيل، فبقيت تلك المسودات مرفوضة بلا
مسار إصلاح من الشاشة.

هذه الهجرة تعيد حساب القيمة المخزّنة لمسودات فقط (لا مرحّلة ولا مصروفة)
من نفس قاعدة اللقطة: مجموع أرصدة السلف النشطة المصروفة ناقص خصم السلف.
لا تلمس أي مبلغ آخر ولا أي مستند مرحّل.
"""

from decimal import Decimal

from django.db import migrations
from django.db.models import Sum


def backfill(apps, schema_editor):
    Settlement = apps.get_model("hr", "EndOfServiceSettlement")
    Loan = apps.get_model("hr", "EmployeeLoan")
    for settlement in Settlement.objects.filter(status="draft").only(
        "pk", "employee_id", "loan_deduction", "loan_carryover"
    ):
        total = Loan.objects.filter(
            employee_id=settlement.employee_id,
            status="active",
            disbursed_at__isnull=False,
        ).aggregate(total=Sum("outstanding_balance"))["total"] or Decimal("0")
        expected = max(Decimal("0"), Decimal(total) - Decimal(settlement.loan_deduction or 0))
        if expected != Decimal(settlement.loan_carryover or 0):
            Settlement.objects.filter(pk=settlement.pk).update(loan_carryover=expected)


def noop(apps, schema_editor):
    """لا رجوع: القيمة القديمة كانت صفرًا خاطئًا، والتصحيح مقصود."""


class Migration(migrations.Migration):
    dependencies = [("hr", "0033_seed_bonus_types")]
    operations = [migrations.RunPython(backfill, noop)]
