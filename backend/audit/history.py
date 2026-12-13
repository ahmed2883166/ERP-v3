"""سجل حياة المستند: أحداث التدقيق الخاصة بمستند واحد بالترتيب الزمني.

كل مستند يعلن نوعه في `AuditLog.resource_type` (sales_invoice،
purchase_order، journal_entry ...). المزيج `DocumentHistoryMixin` يضيف
إجراء `history` إلى واجهة المستند فيردّ أحداثه وحده — لا أحداث غيره من
المستندات، ولا أحداث شركة أخرى، ولا أحداث مستند آخر له المعرّف نفسه في
شركة ثانية.

الحماية بصلاحية قراءة المستند نفسه (`permission_map["history"]` في
الواجهة) لا بصلاحية التدقيق العام: من يملك رؤية المستند يرى سجله، ومن لا
يملكها لا يصل إليه. والقراءة تمر بـ get_object، فيسري عليها نطاق الشركة
والفرع كبقية عمليات المستند.

الترتيب الزمني تصاعدي (الأقدم أولًا) كما في «سجل الفاتورة» في شاشة فواتير
البيع: خط زمني يُقرأ من الإنشاء حتى آخر حركة.
"""

from rest_framework.decorators import action
from rest_framework.response import Response

from .models import AuditLog
from .serializers import AuditLogSerializer


def document_history_queryset(*, company, resource_type, object_id):
    """أحداث مستند واحد بشركته، بالترتيب الزمني."""
    return (
        AuditLog.objects.filter(
            company=company,
            resource_type=resource_type,
            object_id=object_id,
        )
        .select_related("user", "branch")
        .order_by("created_at", "pk")
    )


class DocumentHistoryMixin:
    """إجراء `history` موحّد لكل مستند له سجل تدقيق.

    الاستخدام في الـViewSet:

        class XViewSet(DocumentHistoryMixin, ...):
            history_resource_type = "x"
            permission_map = {..., "history": ("module", "view")}

    نوع التدقيق يُقرأ من `history_resource_type`، وإلا من نوع تدقيق
    المستند المُعلن في الواجهة (`audit_resource_type` في مزيج التدقيق،
    أو `audit_resource` في مزيج مستندات البيع).
    """

    history_resource_type = None

    def get_history_resource_type(self):
        """نوع التدقيق: المعلن صراحةً، وإلا نوع تدقيق المستند نفسه."""
        resource_type = self.history_resource_type or getattr(self, "audit_resource_type", None)
        if not resource_type:
            resource_type = getattr(self, "audit_resource", None)
        if not resource_type:
            raise ValueError("history_resource_type مطلوب لإجراء سجل المستند.")
        return resource_type

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        """سجل حياة المستند: أحداث التدقيق الخاصة به بالترتيب الزمني."""
        document = self.get_object()
        entries = document_history_queryset(
            company=getattr(document, "company", None),
            resource_type=self.get_history_resource_type(),
            object_id=document.pk,
        )
        return Response(AuditLogSerializer(entries, many=True).data)
