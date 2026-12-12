"""نموذج واحد: آخر لحظة شوهد فيها البرنامج يعمل — شاهد ضد رجوع ساعة الجهاز."""

from __future__ import annotations

from django.db import models


class LicenseCheckpoint(models.Model):
    """صف واحد (مفتاحه 1) يُحدَّث في كل تشغيل ناجح للبرنامج.

    الغرض الوحيد: أن يكون في قاعدة البيانات دليل على أن الوقت الحقيقي تجاوز
    هذه اللحظة. من يريد تمديد الترخيص بلفّ ساعة الجهاز للخلف عليه أن يمحو
    هذا الصف أيضًا — وفي قاعدة البيانات نفسها شاهد آخر (سجل التدقيق).
    """

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    last_seen = models.DateTimeField("آخر لحظة مسجَّلة")
    first_seen = models.DateTimeField("أول لحظة مسجَّلة", null=True, blank=True)
    seen_count = models.PositiveIntegerField("عدد مرات التشغيل المسجَّلة", default=0)
    updated_at = models.DateTimeField("وقت التحديث", auto_now=True)

    class Meta:
        verbose_name = "نقطة تفتيش الترخيص"
        verbose_name_plural = "نقاط تفتيش الترخيص"

    def __str__(self) -> str:
        return f"آخر تشغيل مسجَّل: {self.last_seen:%Y-%m-%d %H:%M}"
