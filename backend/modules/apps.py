from django.apps import AppConfig


class ModulesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules"
    verbose_name = "محرك الموديولات"

    def ready(self):
        # مزامنة سجل الموديولات مع قاعدة البيانات بعد كل migrate.
        from django.db.models.signals import post_migrate

        from .services import sync_registry

        post_migrate.connect(sync_registry, sender=self)
