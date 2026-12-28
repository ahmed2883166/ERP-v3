"""سجل حياة المستند: أحداث التدقيق الخاصة بمستند واحد، الأحدث أولًا.

كل مستند يعلن نوعه في `AuditLog.resource_type` (sales_invoice،
purchase_order، journal_entry ...). المزيج `DocumentHistoryMixin` يضيف
إلى واجهة المستند:

- `GET .../history/` — أحداثه وحده، الأحدث أولًا (ترتيب chatter أودو:
  آخر ما جرى على المستند في الأعلى)، كل حدث بخط مقروء: من فعله، ومتى،
  واسم الحقل بالعربي، وقيمته القديمة والجديدة بأسماء لا معرّفات
  (`audit/chatter.py`)، وانتقال الحالة إن وُجد.
- `GET/POST .../notes/` — الملاحظات الداخلية على المستند: قراءة للجميع
  من يرى المستند، وكتابة لمن يملك تعديله.

الحماية بصلاحية قراءة المستند نفسه (`permission_map["history"]` في
الواجهة) لا بصلاحية التدقيق العام: من يملك رؤية المستند يرى سجله، ومن لا
يملكها لا يصل إليه. والقراءة تمر بـ get_object، فيسري عليها نطاق الشركة
والفرع كبقية عمليات المستند.
"""

from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework import status

from permissions.services import user_has_permission_in_request

from .chatter import action_verb, build_changes, status_labels, user_initial
from .models import AuditLog, DocumentNote
from .serializers import DocumentNoteSerializer


def document_history_queryset(*, company, resource_type, object_id):
    """أحداث مستند واحد بشركته، الأحدث أولًا (ترتيب سجل المستند)."""
    return (
        AuditLog.objects.filter(
            company=company,
            resource_type=resource_type,
            object_id=object_id,
        )
        .select_related("user", "branch")
        .order_by("-created_at", "-pk")
    )


def document_notes_queryset(*, company, resource_type, object_id):
    """ملاحظات مستند واحد، الأحدث أولًا."""
    return (
        DocumentNote.objects.filter(
            company=company,
            resource_type=resource_type,
            object_id=object_id,
        )
        .select_related("user")
        .order_by("-created_at", "-pk")
    )


def history_payload(resource_type, entries, fallback_journal_number=None):
    """أحداث المستند بصيغة العرض: اسم الحقل عربي، والقيم أسماء لا أرقام.

    حلّ الأسماء يتم دفعة واحدة لكل الحقول في `build_changes`، فالمستند
    بمئة حدث لا يكلّف إلا استعلامات بعدد حقول العلاقة لا بعدد الأحداث.

    fallback_journal_number: رقم قيد العكس لهذا المستند. الأحداث المسجّلة
    قبل ٢٨/١٢ لا تحمل رقم القيد في تفاصيلها، فيُكمَّل هنا بقيد واحد
    (استعلام واحد لكل مستند، لا لكل حدث) حتى يظهر رقم العكس في سطره.
    """
    changes_by_entry = build_changes(resource_type, entries)
    payload = []
    for entry, changes in zip(entries, changes_by_entry):
        user_name = "—"
        if entry.user is not None:
            user_name = (entry.user.get_full_name() or "").strip() or entry.user.username
        details = dict(entry.details or {})
        if (
            fallback_journal_number
            and entry.action == "reverse"
            and not str(details.get("journal_number") or "").strip()
        ):
            details["journal_number"] = fallback_journal_number
        payload.append(
            {
                "id": entry.pk,
                "action": entry.action,
                "action_label": entry.get_action_display(),
                "verb_label": action_verb(entry.action),
                "user_name": user_name,
                "user_initial": user_initial(user_name),
                "created_at": entry.created_at,
                "label": entry.label,
                "status": status_labels(resource_type, entry),
                "changes": changes,
                # التفاصيل الخام (سبب العكس، رقم قيد العكس، الإجمالي، …):
                # الواجهة تبني منها عمود «التفاصيل» في سطر واحد. تُقرأ بصلاحية
                # قراءة المستند نفسها التي تحمي السجل كله.
                "details": details,
            }
        )
    return payload


class DocumentHistoryMixin:
    """إجراءا `history` و`notes` موحّدان لكل مستند له سجل تدقيق.

    الاستخدام في الـViewSet:

        class XViewSet(DocumentHistoryMixin, ...):
            history_resource_type = "x"
            permission_map = {..., "history": ("module", "view"), "notes": ("module", "view")}

    نوع التدقيق يُقرأ من `history_resource_type`، وإلا من نوع تدقيق
    المستند المُعلن في الواجهة (`audit_resource_type` في مزيج التدقيق،
    أو `audit_resource` في مزيج مستندات البيع).
    """

    history_resource_type = None

    def __init_subclass__(cls, **kwargs):
        """إضافة صلاحية `notes` تلقائيًا لكل مستند له سجل.

        الملاحظة تُقرأ بصلاحية قراءة المستند نفسها، فلا يُنسى ربطها في
        واجهة جديدة (ونسيانها يعني 403 صامتًا على تاب الملاحظة).
        """
        super().__init_subclass__(**kwargs)
        perm_map = getattr(cls, "permission_map", None)
        if isinstance(perm_map, dict) and "history" in perm_map and "notes" not in perm_map:
            cls.permission_map = {**perm_map, "notes": perm_map["history"]}

    def get_history_resource_type(self):
        """نوع التدقيق: المعلن صراحةً، وإلا نوع تدقيق المستند نفسه."""
        resource_type = self.history_resource_type or getattr(self, "audit_resource_type", None)
        if not resource_type:
            resource_type = getattr(self, "audit_resource", None)
        if not resource_type:
            raise ValueError("history_resource_type مطلوب لإجراء سجل المستند.")
        return resource_type

    def history_document_company(self, document):
        """شركة المستند — نطاق السجل والملاحظات."""
        return getattr(document, "company", None)

    @action(detail=True, methods=["get"])
    def history(self, request, pk=None):
        """سجل حياة المستند: أحداثه وحده، الأحدث أولًا، بأسماء لا أرقام."""
        document = self.get_object()
        resource_type = self.get_history_resource_type()
        entries = list(
            document_history_queryset(
                company=self.history_document_company(document),
                resource_type=resource_type,
                object_id=document.pk,
            )
        )
        return Response(history_payload(resource_type, entries, self.reversal_entry_number(document, entries)))

    def reversal_entry_number(self, document, entries):
        """رقم قيد العكس للمستند — للعرض في سطر العكس.

        يُقرأ من القيد نفسه (قيد واحد `reversal_of` قيدَ المستند) مرة واحدة
        وبس عند الحاجة: مستند بلا حدث عكس لا يكلّف استعلامًا. والأحداث
        الحديثة تحمل الرقم في تفاصيلها أصلًا، فيُستغنى عنه.
        """
        needs_fallback = any(
            entry.action == "reverse" and not str((entry.details or {}).get("journal_number") or "").strip()
            for entry in entries
        )
        if not needs_fallback:
            return None
        journal_entry = getattr(document, "journal_entry", None)
        if journal_entry is None:
            return None
        from accounting.models import JournalEntry

        reversal = (
            JournalEntry.objects.filter(reversal_of=journal_entry).order_by("-id").only("number").first()
        )
        return reversal.number if reversal is not None else None

    def note_permission(self):
        """صلاحية كتابة الملاحظة: تعديل المستند، وإلا قراءته.

        الملاحظة رأي على المستند لا تغيير فيه، لكن كتابتها لمن لا يملك
        تعديله تفتح بابًا لم يُقصد (تعليق على مستند لا يعمل عليه).
        """
        perm_map = getattr(self, "permission_map", None) or {}
        return perm_map.get("update") or perm_map.get("history")

    def can_write_note(self, request, document):
        permission = self.note_permission()
        if permission is None:
            return False
        module_code, action_name = permission
        return user_has_permission_in_request(
            request,
            self.history_document_company(document),
            module_code,
            action_name,
        )

    @action(detail=True, methods=["get", "post"])
    def notes(self, request, pk=None):
        """ملاحظات المستند: قراءة لمن يراه، وكتابة لمن يملك تعديله."""
        document = self.get_object()
        resource_type = self.get_history_resource_type()
        company = self.history_document_company(document)
        if request.method == "POST":
            if not self.can_write_note(request, document):
                raise PermissionDenied("ليس لديك صلاحية إضافة ملاحظة على هذا المستند.")
            body = str(request.data.get("body") or "").strip()
            if not body:
                raise ValidationError({"body": "اكتب نص الملاحظة أولًا."})
            note = DocumentNote.objects.create(
                company=company,
                user=request.user if request.user.is_authenticated else None,
                resource_type=resource_type,
                object_id=document.pk,
                body=body[:4000],
            )
            return Response(DocumentNoteSerializer(note).data, status=status.HTTP_201_CREATED)
        notes = document_notes_queryset(
            company=company,
            resource_type=resource_type,
            object_id=document.pk,
        )
        return Response(DocumentNoteSerializer(notes, many=True).data)
