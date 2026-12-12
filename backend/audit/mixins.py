"""مزيج (mixin) لواجهات CRUD — حدث تدقيق لكل إنشاء وتعديل وحذف.

الواجهات التي تكتب المستند مباشرة عبر serializer (بيانات أساسية أو
سطور مسودة) لا تمرّ بخدمة مسجَّلة، فتكتب سجلها عبر هذا المزيج بنفس
منطق المشتريات: لقطة «قبل» تُحسب قبل الحفظ، والحدث يحمل القيم
القديمة والجديدة والفاعل والشركة.

الترتيب في الوراثة: `class XViewSet(AuditLogMixin, ...viewsets.ModelViewSet)`.
أي perform_create / perform_update / perform_destroy مكتوب في الواجهة
يجب أن يستدعي super() أو يسجّل الحدث بنفسه عبر log_audit.
"""

from .services import audit_changes, audit_values, log_action
from core.numbering import display_number


class AuditLogMixin:
    """يُضاف لأي ModelViewSet يعدّل مستندًا؛ يُملأ في الواجهة."""

    audit_resource_type = None
    audit_fields = ()
    audit_label_field = ""

    def audit_actor(self):
        user = getattr(self.request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            return user
        return None

    def audit_company(self, instance):
        company = getattr(instance, "company", None)
        if company is not None:
            return company
        get_company = getattr(self, "get_company", None)
        return get_company() if callable(get_company) else None

    def log_audit(self, action, instance, *, before=None):
        """كتابة حدث واحد للمستند — بلا حدث إن لم يتغيّر شيء في التعديل."""
        if not self.audit_resource_type:
            raise ValueError("audit_resource_type مطلوب لتسجيل حدث تدقيق من الواجهة.")
        after = audit_values(instance, self.audit_fields) if self.audit_fields else {}
        payload = {}
        if action == "update":
            changes = audit_changes(before or {}, after)
            if not changes:
                return None
            payload["changes"] = changes
        elif after:
            payload["snapshot"] = after
        label = getattr(instance, self.audit_label_field, "") if self.audit_label_field else ""
        if not label and self.audit_label_field in ("number", "document_number"):
            # مستند مسودة بلا رقم: الملصق «مسودة #<المعرّف>» لا فراغًا.
            label = display_number(instance, field=self.audit_label_field)
        return log_action(
            user=self.audit_actor(),
            company=self.audit_company(instance),
            action=action,
            resource_type=self.audit_resource_type,
            object_id=instance.pk,
            label=label,
            details=payload,
            # الفرع من المستند نفسه: حقله المباشر أو مساره المعلن
            # (audit_branch_field) — وإلا فرع الفاعل.
            document=instance,
        )

    def perform_create(self, serializer):
        super().perform_create(serializer)
        self.log_audit("create", serializer.instance)

    def perform_update(self, serializer):
        before = audit_values(serializer.instance, self.audit_fields) if self.audit_fields else {}
        super().perform_update(serializer)
        self.log_audit("update", serializer.instance, before=before)

    def perform_destroy(self, instance):
        self.log_audit("delete", instance)
        super().perform_destroy(instance)
