from django.apps import AppConfig


class PermissionsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "permissions"
    verbose_name = "الأدوار والصلاحيات"

    def ready(self):
        # بذرة كل (موديول × إجراء) بعد كل migrate، ثم إكمال صلاحيات دور
        # admin للشركات القائمة (موديول/إجراء جديد لا يصل إليها إلا هكذا).
        from django.db.models.signals import post_migrate

        from .services import seed_permissions

        post_migrate.connect(seed_permissions, sender=self)
        post_migrate.connect(_grant_admin_permissions, sender=self)


def _grant_admin_permissions(**kwargs):
    """مستقبل post_migrate: يُكمل صلاحيات admin بعد بذر الصلاحيات.

    مُعرَّف خارج الصنف ليكون قابلًا للاستدعاء المباشر في الاختبارات.
    """
    from .services import grant_missing_admin_permissions

    grant_missing_admin_permissions()
