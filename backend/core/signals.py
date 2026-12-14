"""إلغاء اعتماد المستخدم عند إيقافه — من أي مسار، لا من واجهة المستخدمين وحدها.

الواجهة (/api/core/users/) كانت تُلغي الرمز والجلسات عند الإيقاف، لكن
الإيقاف يمكن أن يحدث من مسارات أخرى: لوحة الإدارة، أمر إداري، سكربت، أو
أي حفظ مباشر على النموذج. في تلك المسارات كان الرمز يبقى صالحًا ويعود
للعمل لحظة إعادة التفعيل.

الحل: الإلغاء مربوط بانتقال الحقل نفسه (is_active: True ← False) على
مستوى النموذج، فأي مسار يوقف حسابًا يُلغي اعتماداته. إعادة التفعيل لا
تُحيي شيئًا لأن ما أُلغي حُذف فعلًا.
"""

from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver


@receiver(pre_save, sender="core.User")
def remember_previous_active(sender, instance, raw=False, **kwargs):
    """يحفظ قيمة is_active قبل الحفظ لمقارنتها بعده."""
    if raw or not instance.pk:
        instance._previous_is_active = None
        return
    instance._previous_is_active = sender.objects.filter(pk=instance.pk).values_list("is_active", flat=True).first()


@receiver(post_save, sender="core.User")
def revoke_credentials_on_deactivation(sender, instance, created, raw=False, **kwargs):
    """إيقاف الحساب (True ← False) يُلغي اعتماداته القائمة نهائيًا."""
    if raw or created:
        return
    previous = getattr(instance, "_previous_is_active", None)
    if previous is None or previous == instance.is_active or instance.is_active:
        return
    from .tokens import revoke_user_credentials

    # العدد يُترك على الكائن ليقرأه مسار الواجهة في سطر التدقيق بدل إعادة
    # الإلغاء مرة ثانية.
    instance._revoked_credentials_count = revoke_user_credentials(instance)
