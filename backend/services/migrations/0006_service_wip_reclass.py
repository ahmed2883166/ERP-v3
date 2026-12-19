"""M-101 — نقل تكلفة خامات الأوامر المفتوحة من 5000 إلى 1240.

قبل هذا البند كانت خامة أمر الشغل تُصرف على 5000 فورًا، فتحمّل قائمة
الدخل تكلفة عمل لم يُنجز. بعد توجيه الصرف إلى 1240 (أعمال تحت التنفيذ)،
يبقى رصيد الأوامر المفتوحة القائمة على 5000 من أيام القاعدة القديمة.
الهجرة ترحّل قيد إعادة تصنيف واحدًا لكل شركة ينقل هذا الرصيد بالضبط:
مجموع تكلفة الخامات المصروفة على أوامر لم تُنجز ولم تُفوتر ولم تُلغَ،
مع ذكر أرقام الأوامر في وصف القيد ليُراجَع لاحقًا.
"""

from decimal import Decimal

from django.db import migrations


def _reclassify_open_orders(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    ServiceOrder = apps.get_model("services", "ServiceOrder")
    JournalEntry = apps.get_model("accounting", "JournalEntry")
    ChartOfAccount = apps.get_model("accounting", "ChartOfAccount")
    from django.utils import timezone

    from accounting.services import post_journal

    open_statuses = ("DRAFT", "ASSIGNED", "IN_PROGRESS")
    for company in Company.objects.all():
        orders = (
            ServiceOrder.objects.filter(company=company, status__in=open_statuses)
            .prefetch_related("materials")
            .order_by("id")
        )
        total = Decimal("0")
        labels = []
        for order in orders:
            order_cost = sum(
                (material.total_cost or Decimal("0")) for material in order.materials.all() if material.consumed
            )
            if order_cost <= 0:
                continue
            total += order_cost
            labels.append(f"{order.pk}")
        if total <= 0:
            continue
        # قيد إعادة تصنيف واحد لكل شركة، مربوط بالأوامر في وصفه.
        wip = ChartOfAccount.objects.filter(company=company, code="1240").first()
        cost = ChartOfAccount.objects.filter(company=company, code="5000").first()
        if wip is None or cost is None:
            continue
        if JournalEntry.objects.filter(
            company=company, source_type="service_wip_reclass", source_id="open-orders"
        ).exists():
            continue
        post_journal(
            company=company,
            entry_date=timezone.localdate(),
            description=(
                f"أعمال تحت التنفيذ — إعادة تصنيف تكلفة خامات أوامر شغل لم تُنجز (أوامر: {', '.join(labels[:50])})"
            ),
            lines=[
                {"account": wip, "debit": total, "credit": Decimal("0")},
                {"account": cost, "debit": Decimal("0"), "credit": total},
            ],
            source_type="service_wip_reclass",
            source_id="open-orders",
        )


class Migration(migrations.Migration):
    dependencies = [
        ("services", "0005_servicecontract_currency"),
    ]

    operations = [
        migrations.RunPython(_reclassify_open_orders, migrations.RunPython.noop),
    ]
