"""مصدر واحد لـ«النهاردة» في البرنامج.

كل حساب رصيد «حالي» (رصيد خزينة، رصيد سلفة، قيمة دفترية، رصيد تأمين)
يُحسب على تاريخ <= اليوم. لو كل موضع قرأ timezone.localdate() بنفسه، صار
اختبار سيناريو تاريخي (تشغيل إهلاك 2027 مثلًا) مستحيلًا بلا تغيير تواريخ
الاختبار نفسها.

الحل: today() هنا وحده. في التشغيل العادي ترجع تاريخ اليوم المحلي، وفي
الاختبارات يمكن تثبيتها بـ override_settings(TEST_TODAY=date(...)) فتبقى
سيناريوهات الاختبار على تواريخها ونيّتها كما هي.
"""

import datetime

from django.conf import settings
from django.utils import timezone


def today():
    """تاريخ اليوم المحلي، أو التاريخ المثبَّت في الاختبارات إن وُجد."""
    override = getattr(settings, "TEST_TODAY", None)
    if override is None:
        return timezone.localdate()
    if isinstance(override, datetime.datetime):
        return override.date()
    if isinstance(override, datetime.date):
        return override
    return datetime.date.fromisoformat(str(override))
