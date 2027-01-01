"""أدوات مساعدة للاختبارات وحدها — لا كود منتج.

بند عبور رأس السنة: الشركة تُنشأ بسنة اليوم المالية وحدها، وتستات كثيرة
تُرحّل مستندات مؤرخة بالسنة السابقة (أو القادمة). بمجرد عبور رأس السنة
تصير تلك المستندات خارج أي فترة مفتوحة، فتفشل بلا أي عيب في البرنامج.
هنا تُفتح السنة السابقة والحالية والقادمة للشركة الاختبارية — إعداد
اختبارات فقط، بلا أي تغيير في سلوك المنتج.
"""


def open_rollover_periods(company):
    """يفتح الفترات المحاسبية للسنة السابقة والحالية للشركة.

    السنة القادمة **لا** تُفتح: اختبارات كثيرة تقيس سلوك «لا فترة مفتوحة
    تالية» (رفض ترحيل في المستقبل، إقفال السنة وفتح التالية، إعادة الفتح)،
    وفتحها مسبقًا يغيّر أرضية الفترات التي تقوم عليها هذه الاختبارات.
    السنة السابقة وحدها هي ما يحتاجه عبور رأس السنة: بيانات ديسمبر ٢٠٢٦
    في اختبارات يناير ٢٠٢٧.
    """
    from core.models import FiscalYear
    from core.services import create_fiscal_year

    # شركة سنتها المالية لا تبدأ في يناير: سنة ميلادية إضافية تتداخل مع
    # سنتها الحالية فتصطدم بقيد عدم التداخل — لا نضيف لها شيئًا.
    if int(getattr(company, "fiscal_year_start_month", 1) or 1) != 1:
        return company
    from core.clock import today as clock_today

    current = clock_today().year
    for year in (current - 1, current):
        if FiscalYear.objects.filter(company=company, name=str(year)).exists():
            continue
        create_fiscal_year(company, year)
    return company


def drop_older_fiscal_years(company, fiscal_year):
    """يحذف السنوات المالية الأقدم من السنة المعنية (إعداد اختبارات فقط).

    `close_fiscal_year` يرفض إقفال سنة قبل إقفال ما هو أقدم منها. إعداد
    الشركة وعبور رأس السنة صارا يفتحان سنوات أقدم، فالاختبارات التي تقيس
    إقفال سنة بعينها تحدد شرطها صراحةً بدل الاعتماد على ألا توجد أقدم.
    """
    from core.models import FiscalYear

    FiscalYear.objects.filter(company=company, start_date__lt=fiscal_year.start_date).delete()
