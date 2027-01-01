"""أدوات مساعدة للاختبارات وحدها — لا كود منتج.

بند عبور رأس السنة: الشركة تُنشأ بسنة اليوم المالية وحدها، وتستات كثيرة
تُرحّل مستندات مؤرخة بالسنة السابقة (أو القادمة). بمجرد عبور رأس السنة
تصير تلك المستندات خارج أي فترة مفتوحة، فتفشل بلا أي عيب في البرنامج.
هنا تُفتح السنة السابقة والحالية والقادمة للشركة الاختبارية — إعداد
اختبارات فقط، بلا أي تغيير في سلوك المنتج.
"""

import datetime

from django.utils import timezone

date = datetime.date


def open_rollover_periods(company):
    """يفتح الفترات المحاسبية للسنة السابقة والحالية للشركة.

    السنة القادمة **لا** تُفتح: اختبارات كثيرة تقيس سلوك «لا فترة مفتوحة
    تالية» (رفض ترحيل في المستقبل، إقفال السنة وفتح التالية، إعادة الفتح)،
    وفتحها مسبقًا يغيّر أرضية الفترات التي تقوم عليها هذه الاختبارات.
    السنة السابقة وحدها هي ما يحتاجه عبور رأس السنة: بيانات ديسمبر ٢٠٢٦
    في اختبارات يناير ٢٠٢٧.
    """
    from core.models import FiscalYear
    from core.services import build_periods

    # شركة سنتها المالية لا تبدأ في يناير: سنة ميلادية إضافية تتداخل مع
    # سنتها الحالية فتصطدم بقيد عدم التداخل — لا نضيف لها شيئًا.
    if int(getattr(company, "fiscal_year_start_month", 1) or 1) != 1:
        return company
    current = timezone.localdate().year
    for year in (current - 1, current):
        if FiscalYear.objects.filter(company=company, name=str(year)).exists():
            continue
        # بناء السنة والفترات مباشرةً بدل `create_fiscal_year`: تلك الدالة
        # تستدعي `backdate_payroll_rulesets` فتُحرّك سريان حزمة قواعد
        # المرتبات إلى تاريخ السنة السابقة — أثر جانبي على اختبارات
        # المرتبات لا علاقة له بعبور السنة.
        fy, _created = FiscalYear.objects.get_or_create(
            company=company,
            name=str(year),
            defaults={"start_date": date(year, 1, 1), "end_date": date(year, 12, 31)},
        )
        if fy.periods.count() == 0:
            build_periods(fy)
    return company
