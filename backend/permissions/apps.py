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
        _connect_module_cache_signals()


def _grant_admin_permissions(**kwargs):
    """مستقبل post_migrate: يُكمل صلاحيات admin بعد بذر الصلاحيات.

    مُعرَّف خارج الصنف ليكون قابلًا للاستدعاء المباشر في الاختبارات.
    """
    from .services import grant_missing_admin_permissions

    grant_missing_admin_permissions()


def _connect_module_cache_signals():
    """كاش الموديولات: تصفير لكل طلب، وإبطال عند أي تغيير في الموديولات.

    التصفير لكل طلب يمنع بقاء قرار أمني (موديول معطّل) من طلب إلى آخر،
    والإبطال عند الحفظ/الحذف يمنع أن يخدم الطلب الواحد قيمة قديمة بعد
    تعطيل موديول في منتصفه.
    """
    from django.core.signals import request_finished, request_started
    from django.db.models.signals import post_delete, post_save

    from modules.models import CompanyModule, Module

    from .services import invalidate_module_cache, reset_module_cache

    def _clear(**kwargs):
        reset_module_cache()

    def _on_module_change(**kwargs):
        invalidate_module_cache()

    request_started.connect(_clear, dispatch_uid="permissions.module_cache_request_started")
    request_finished.connect(_clear, dispatch_uid="permissions.module_cache_request_finished")
    for sender in (Module, CompanyModule):
        # weak=False: المستقبل دالة داخلية بلا مرجع آخر، فمرجع Django الضعيف
        # يُجمعها ويُسقط الاتصال بصمت — فيتوقف إبطال الكاش عن العمل بعد أول
        # جمع قمامة، ويظل موديول معطّل يفتح بياناته حتى تصفير الطلب التالي.
        post_save.connect(
            _on_module_change,
            sender=sender,
            dispatch_uid=f"permissions.module_cache_saved_{sender.__name__}",
            weak=False,
        )
        post_delete.connect(
            _on_module_change,
            sender=sender,
            dispatch_uid=f"permissions.module_cache_deleted_{sender.__name__}",
            weak=False,
        )
