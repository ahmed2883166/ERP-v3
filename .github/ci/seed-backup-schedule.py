"""زرع جدول نسخ احتياطي للفحص في CI — قاعدة throwaway فقط.

الغرض: install-backup-scheduler.ps1 -Check بيرفض قاعدة مفيهاش جدول نسخ مفعّل،
وده سلوك صح على جهاز عميل. قاعدة الـCI جديدة، فالخطوة دي بتزرع شركة + جدول
يومي موعده بعد ساعة (مش متأخر) عشان الفحص يبقى كامل بلا أي فلاج تخطي.

بيتشغّل من الـworkflow عبر stdin:  Get-Content -Raw <الملف> | python manage.py shell
مش here-string جوه الـYAML: terminator الـhere-string لازم يبقى في أول السطر،
وده بيقطع block scalar بتاع الـworkflow.

الموعد الآمن بيتطبّق على أي جدول موجود قبل كده (تثبيت سابق أو محاولة سابقة)
عشان الفحص ما يقعش على «جدول متأخر» أو «آخر نسخة فاشلة» من حالة قديمة.
"""

import datetime

from django.utils import timezone

from backup.models import BackupSchedule
from core.models import Company, Currency

currency = Currency.objects.first()
if currency is None:
    currency = Currency.objects.create(
        code="EGP",
        name_ar="جنيه مصري",
        name_en="Egyptian Pound",
        symbol="EGP",
    )

company = Company.objects.first()
if company is None:
    company = Company.objects.create(name="CI Verify Co", currency=currency)

when = (timezone.localtime() + datetime.timedelta(hours=1)).time().replace(second=0, microsecond=0)

# update-or-create صريح: لو فيه جدول موجود بنصحّح موعده وحالته بدل ما نسيبه متأخر.
# (update_or_create لوحده بيرمي MultipleObjectsReturned لو الشركة عندها أكتر من جدول.)
schedule = BackupSchedule.objects.filter(company=company).order_by("id").first()
if schedule is None:
    schedule = BackupSchedule(company=company)
schedule.frequency = BackupSchedule.FREQUENCY_DAILY
schedule.weekday = None
schedule.time_of_day = when
schedule.is_active = True
schedule.consecutive_failures = 0
schedule.last_status = ""
schedule.last_error = ""
schedule.next_retry_at = None
schedule.save()

print("backup schedule ready:", company, when, "active=", schedule.is_active)
