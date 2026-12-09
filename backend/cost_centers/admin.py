"""لوحة الإدارة لمراكز التكلفة — نفس قاعدة الواجهة على مسار الحذف الثاني.

الحذف من اللوحة يمرّ بنفس نتيجة SET_NULL: سطور القيود التاريخية تبقى
بلا مركز فيتغيّر تقرير المصروفات التحليلي لسنة سابقة بلا أثر. فالمركز
المستخدم لا يُحذف من هنا أيضًا، والتعطيل (is_active=false) هو المسار.
"""

from django.contrib import admin, messages
from django.contrib.admin.actions import delete_selected

from .models import CostCenter

_IN_USE_MESSAGE = (
    "لا يمكن حذف مركز تكلفة مستخدم في سطور قيود — عطّله (إيقاف) بدل حذفه ليبقى تقرير الفترات السابقة كما هو."
)


def _delete_selected_without_used(modeladmin, request, queryset):
    """حذف جماعي يستبعد المراكز المستخدمة ويُبلّغ بالسبب.

    الإجراء الافتراضي يحذف كل المحدد ويعلن عدد المحدد لا عدد المحذوف،
    فكان سيُظهر «حُذف 2» وقد حُذف واحد — لذلك تُستبعد المراكز المستخدمة
    قبل صفحة التأكيد وقبل العدّ، فلا يعرض الزر ما لا يفعله.
    """
    used = queryset.filter(journal_lines__isnull=False).distinct()
    if not used.exists():
        return delete_selected(modeladmin, request, queryset)
    codes = "، ".join(used.order_by("code").values_list("code", flat=True))
    modeladmin.message_user(request, f"{_IN_USE_MESSAGE} المراكز: {codes}.", level=messages.ERROR)
    rest = queryset.exclude(pk__in=used.values("pk"))
    if not rest.exists():
        # لا شيء قابل للحذف: بلا صفحة تأكيد فارغة، تعود القائمة بالرسالة.
        return None
    return delete_selected(modeladmin, request, rest)


@admin.register(CostCenter)
class CostCenterAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "company", "is_active", "created_at")
    list_filter = ("company", "is_active")
    search_fields = ("code", "name")

    def has_delete_permission(self, request, obj=None):
        # مركز مستخدم: لا زر حذف ولا صفحة تأكيد — التعطيل هو المسار.
        if obj is not None and obj.journal_lines.exists():
            return False
        return super().has_delete_permission(request, obj)

    def get_actions(self, request):
        # الحذف الجماعي يُستبدل بإجراء يستبعد المستخدم ويُبلّغ به بدل
        # أن يحذف بعض المحدد ويعلن حذف الكل.
        actions = super().get_actions(request)
        if "delete_selected" in actions:
            _func, name, description = actions["delete_selected"]
            actions["delete_selected"] = (_delete_selected_without_used, name, description)
        return actions
