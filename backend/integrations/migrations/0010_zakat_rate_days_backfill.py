"""تثبيت أيام الفترة على إقرارات الزكاة القائمة (المادة 15/2).

النسبة والمبلغ صارا يُحسبان من عدد أيام الفترة لحظة الإنشاء ويُخزَّنان.
الإقرارات السابقة لم تكن تحمل هذا الرقم، فتُشتق أيامها من تواريخها مرة
واحدة هنا. **المسودات فقط** تُعاد حسابها؛ المعتمد والمسدد مستندات مجمّدة
تسيبها الهجرة على حالها بالحرف (قاعدة مسجّلة في docs/zakat-compliance.md).
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations


def backfill_rate_days(apps, schema_editor):
    """DRAFT فقط تُحدَّث؛ المعتمد والمسدد مستندات مجمّدة لا تُمسّ.

    إقرار اتعتمد واتدفع رقمه تاريخي: تغيير نسبته (أو مبلغه) يخليه متناقضًا
    جوّاه، فما يتلمسش لا rate ولا amount ولا rate_days. والمسودة مستند شغل
    لسه ما اعتمدش، فلو سُيبت على ٢٫٥٪ هتتعتمد بعد كده بالطريقة القديمة.
    """
    ZakatReturn = apps.get_model("integrations", "ZakatReturn")
    for obj in ZakatReturn.objects.filter(status="draft").iterator():
        days = (obj.period_end - obj.period_start).days + 1
        rate = (Decimal("2.5") * Decimal(days) / Decimal("354")).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        base = Decimal(obj.base or 0)
        amount = (base * rate / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ZakatReturn.objects.filter(pk=obj.pk).update(rate_days=days, rate=rate, amount=amount)


def noop(apps, schema_editor):
    """الرجوع لا يعيد الحقل إلى حاله: الأيام المثبتة تبقى مرجعًا للإقرار."""


class Migration(migrations.Migration):
    dependencies = [
        ("integrations", "0009_zakatreturn_adjusted_profit_zakatreturn_book_profit_and_more"),
    ]

    operations = [
        migrations.RunPython(backfill_rate_days, noop),
    ]
