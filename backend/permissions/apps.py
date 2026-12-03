from django.apps import AppConfig


class PermissionsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "permissions"
    verbose_name = "الأدوار والصلاحيات"

    def ready(self):
        # بذرة كل (موديول × إجراء) بعد كل migrate.
        from django.db.models.signals import post_migrate

        from .services import seed_permissions

        post_migrate.connect(seed_permissions, sender=self)
