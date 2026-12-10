"""تعطيل المصادقة الثنائية لمستخدم من سطر الأوامر.

طريق الإنقاذ عند فقدان الجهاز ورموز الاسترجاع معًا: لا يمكن استعماله إلا
بوصول إلى سطر أوامر الخادم (صلاحية أعلى من أي حساب في النظام)، ويُسجَّل في
سجل التدقيق. من يُعطَّل جهازه وهو مشرف عام يعود ملزَمًا بالتسجيل عند أول
دخول — لا يدخل بلا مصادقة ثانية.
"""

from django.core.management.base import BaseCommand, CommandError

from core import mfa
from core.models import User


class Command(BaseCommand):
    help = "تعطيل المصادقة الثنائية لمستخدم: حذف أجهزته ورموز استرجاعه (يحتاج وصولًا لسطر أوامر الخادم)."

    def add_arguments(self, parser):
        parser.add_argument("username", help="اسم المستخدم")
        parser.add_argument("--note", default="", help="سبب التعطيل — يُسجَّل في سجل التدقيق")

    def handle(self, *args, **options):
        username = (options["username"] or "").strip()
        user = User.objects.filter(username__iexact=username).first()
        if user is None:
            raise CommandError(f"لا يوجد مستخدم باسم «{username}».")
        removed = mfa.reset_mfa(user, actor_note=options.get("note") or "mfa_reset command")
        self.stdout.write(
            self.style.SUCCESS(f"تم تعطيل المصادقة الثنائية لـ «{user.username}» — أجهزة محذوفة: {removed}.")
        )
