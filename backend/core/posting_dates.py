"""حراسة تواريخ المستندات المالية: لا تاريخ في المستقبل.

قيد مؤرخ في المستقبل يغيّر نقدية وذمة في فترة لم تحدث، فيصير ميزان اليوم
مخالفًا لكشف البنك/الخزينة الفعلي. الفحص موحّد هنا بدل تكراره في كل موديول
(كان في الطبي وحده — انظر مراجعة ١٦ ديسمبر، بند ٣/٧).
"""

import datetime

from core.clock import today as clock_today


def as_date(value):
    """تاريخ من date/datetime/نص ISO — وما عدا ذلك يُعاد كما هو."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, str) and value:
        return datetime.date.fromisoformat(value)
    return value


def assert_not_future(value, *, label, today=None):
    """يرفض تاريخًا بعد اليوم برسالة تحمل اسم المستند؛ ويعيد التاريخ كـdate."""
    day = as_date(value)
    if day is None:
        return None
    # «النهاردة» من مصدرها الواحد (core.clock): في التشغيل هو تاريخ اليوم
    # المحلي، وفي الاختبارات يحترم TEST_TODAY فتظل سيناريوهات التواريخ
    # المثبتة تعمل بدل أن يسقط الاختبار بحارس يقرأ الساعة الحقيقية وحده.
    today = today or clock_today()
    if day > today:
        raise ValueError(f"{label} ({day}) في المستقبل — لا يُسجَّل مستند مالي بتاريخ لم يأت بعد.")
    return day
