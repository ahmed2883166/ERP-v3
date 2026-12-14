from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"
    verbose_name = "النواة"

    def ready(self):
        # إلغاء اعتماد المستخدم عند إيقافه من أي مسار (لا من الواجهة وحدها).
        from . import signals  # noqa: F401
