"""مصدر واحد لـ«النهاردة» في البرنامج.

كل حساب رصيد «حالي» (رصيد خزينة، رصيد سلفة، قيمة دفترية، رصيد تأمين)
يُحسب على تاريخ <= اليوم. لو كل موضع قرأ timezone.localdate() بنفسه، صار
اختبار سيناريو تاريخي (تشغيل إهلاك 2027 مثلًا) مستحيلًا بلا تغيير تواريخ
الاختبار نفسها.

الحل: today() هنا وحده. في التشغيل العادي ترجع تاريخ اليوم المحلي، وفي
الاختبارات يمكن تثبيتها بـ override_settings(TEST_TODAY=date(...)) فتبقى
سيناريوهات الاختبار على تواريخها ونيّتها كما هي.

التثبيت يعمل في وضع اختبار حقيقي فقط: وجود `TEST_TODAY` في إعدادات سيرفر
(نسخة إعدادات اختبار حُطّت بالسهو، أو متغير بيئة) كان يُسقط أخطر حارس في
البرنامج — منع التواريخ المستقبلية — بصمت. خارجه يُتجاهل التثبيت ويُقرأ
تاريخ اليوم الحقيقي، فلا يقبل السيرفر مستندًا بتاريخ لم يأت.
"""

import datetime
import sys

from django.conf import settings
from django.utils import timezone


def _testing_mode() -> bool:
    """وضع اختبار حقيقي: مشغّل اختبارات في سطر الأوامر، أو `TESTING` متظبّط.

    الأول أوثق: `sys.argv` في السيرفر لا يحمل كلمة `test` أبدًا، أما `TESTING`
    فمشتق منه في الإعدادات ويمكن أن يُضبط يدويًا.
    """
    if "test" in sys.argv:
        return True
    return bool(getattr(settings, "TESTING", False))


def today():
    """تاريخ اليوم المحلي، أو التاريخ المثبَّت — في وضع الاختبار وحده."""
    override = getattr(settings, "TEST_TODAY", None)
    if override is None or not _testing_mode():
        return timezone.localdate()
    if isinstance(override, datetime.datetime):
        return override.date()
    if isinstance(override, datetime.date):
        return override
    return datetime.date.fromisoformat(str(override))
