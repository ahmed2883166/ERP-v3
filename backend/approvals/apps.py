from django.apps import AppConfig


class ApprovalsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "approvals"
    verbose_name = "الاعتمادات المالية"

    def ready(self):
        # بوابة حد الخصم عند الترحيل/الاعتماد (pre_save على فواتير
        # البيع والشراء وأوامر الشراء).
        from . import signals  # noqa: F401
