"""أدوات مساعدة للاختبارات وحدها — لا كود منتج.

بند عبور رأس السنة: الشركة تُنشأ بسنة اليوم المالية وحدها، وتستات كثيرة
تُرحّل مستندات مؤرخة بالسنة السابقة (أو القادمة). بمجرد عبور رأس السنة
تصير تلك المستندات خارج أي فترة مفتوحة، فتفشل بلا أي عيب في البرنامج.
هنا تُفتح السنة السابقة والحالية والقادمة للشركة الاختبارية — إعداد
اختبارات فقط، بلا أي تغيير في سلوك المنتج.
"""

from django.utils import timezone


def open_rollover_periods(company):
    """يفتح الفترات المحاسبية للسنة السابقة والحالية والقادمة للشركة."""
    from core.services import create_fiscal_year

    current = timezone.localdate().year
    for year in (current - 1, current, current + 1):
        create_fiscal_year(company, year)
    return company
