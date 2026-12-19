"""واجهات المرفقات — رفع (≤10MB، أنواع آمنة) + قائمة + تنزيل + حذف.

المرفق يرث نطاق مستنده (attachments/scoping.py): الشركة، الفرع، وصلاحية
موديول المستند — في القائمة والتنزيل والرفع والحذف. لا مسار /media/ يخدم
الملفات، والمسلسل يعرض رابط التنزيل لا مسار التخزين الداخلي.
"""

import io
import os
import zipfile

from django.contrib.contenttypes.models import ContentType
from django.http import FileResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response

from audit.services import log_action
from core.permissions import BranchScopedMixin, CompanyScopedMixin, can_view_all_branches
from permissions.services import user_has_permission_in_request

from .models import ALLOWED_EXTENSIONS, ALLOWED_MODELS, MAX_SIZE_BYTES, Attachment
from .scoping import (
    DOCUMENT_SCOPES,
    WRITE_ACTIONS,
    document_branch,
    document_requires_payroll,
    find_document,
    scope_for,
)
from .serializers import AttachmentSerializer

READ = ("attachments", "view")

DOCUMENT_GONE = "المستند غير موجود في هذه الشركة."


def _content_matches_extension(upload, ext):
    """فحص بنيوي للمحتوى (magic bytes) لا الامتداد وحده."""
    upload.seek(0)
    head = upload.read(8)
    upload.seek(0)
    if ext == "pdf":
        return head.startswith(b"%PDF-")
    if ext in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in ("doc", "xls"):
        return head.startswith(bytes.fromhex("d0cf11e0a1b11ae1"))
    if ext in ("docx", "xlsx"):
        if not head.startswith(b"PK\x03\x04"):
            return False
        try:
            upload.seek(0)
            names = zipfile.ZipFile(io.BytesIO(upload.read())).namelist()
        except zipfile.BadZipFile:
            return False
        finally:
            upload.seek(0)
        marker = "word/" if ext == "docx" else "xl/"
        return "[Content_Types].xml" in names and any(n.startswith(marker) for n in names)
    return False


def _module_allows_documents(company, module_code: str, cache: dict | None = None) -> bool:
    """هل موديول المستند مفعّل للشركة؟

    تعطيل موديول لا يغلق واجهاته وحدها: مرفقات مستنداته (عقود موظفين،
    فواتير بيع، أذون تشغيل) كانت تبقى مقروءة ومرفوعة ومحذوفة بصلاحية
    ``attachments`` وحدها، فتصل لموديل أُوقف بقرار من الشركة من الباب
    الجانبي. وحدات النواة مفعّلة دائمًا، وبلا شركة لا حكم هنا.
    """
    if company is None:
        return True
    if cache is not None and module_code in cache:
        return cache[module_code]
    from modules.models import Module
    from modules.services import is_module_active

    module = Module.objects.filter(code=module_code).first()
    allowed = True if module is None or module.is_core else is_module_active(company, module_code)
    if cache is not None:
        cache[module_code] = allowed
    return allowed


class AttachmentViewSet(CompanyScopedMixin, BranchScopedMixin, viewsets.ModelViewSet):
    queryset = Attachment.objects.select_related("content_type", "uploaded_by", "branch").all()
    serializer_class = AttachmentSerializer
    http_method_names = ["get", "post", "delete", "head", "options"]
    branch_field = "branch"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("attachments", "create"),
        "destroy": ("attachments", "delete"),
        "download": READ,
    }

    # ─── النطاق: الشركة ثم الفرع ثم صلاحية موديول المستند ──────────────
    def _readable_content_type_ids(self):
        """أنواع المستندات التي يملك المستخدم صلاحية عرض موديولها.

        مرفق عقد موظف أو فاتورة شراء ليس «مرفقًا» فقط: من لا يرى الموارد
        البشرية لا يرى عقود موظفيها ولو ملك attachments:view.
        """
        cached = getattr(self.request, "_attachment_readable_ct_ids", None)
        if cached is not None:
            return cached
        company = self.get_company()
        app_labels = {key.split(".")[0] for key in DOCUMENT_SCOPES}
        readable = []
        module_cache: dict[str, bool] = {}
        for content_type in ContentType.objects.filter(app_label__in=app_labels):
            scope = DOCUMENT_SCOPES.get(f"{content_type.app_label}.{content_type.model}")
            if scope is None:
                continue
            if not _module_allows_documents(company, scope.module, module_cache):
                continue
            if not user_has_permission_in_request(self.request, company, scope.module, "view"):
                continue
            if document_requires_payroll(
                content_type.app_label, content_type.model
            ) and not user_has_permission_in_request(self.request, company, "hr", "view_payroll"):
                continue
            readable.append(content_type.pk)
        self.request._attachment_readable_ct_ids = readable
        return readable

    def _documents_in_branch_q(self, branch):
        """مرفقات مستندات الفرع الحالي — بحسب فرع المستند الآن لا لحظة الرفع.

        `Attachment.branch` لقطة وقت الرفع؛ نقل المستند لفرع آخر كان
        يتركها قديمة، فيظهر المرفق للفرع القديم ويختفي عن الجديد (بل
        ويرد التنزيل 404 لصاحب الفرع الجديد). الفرع الحكم هو فرع المستند،
        والمرفق الذي حُذف مستنده لا يظهر لأحد.
        """
        from django.apps import apps
        from django.db.models import Q, Subquery

        condition = Q(pk__in=[])
        app_labels = {key.split(".")[0] for key in DOCUMENT_SCOPES}
        for content_type in ContentType.objects.filter(app_label__in=app_labels):
            scope = DOCUMENT_SCOPES.get(f"{content_type.app_label}.{content_type.model}")
            if scope is None:
                continue
            model_class = apps.get_model(content_type.app_label, content_type.model)
            document_ids = model_class.objects.filter(**{scope.branch_field: branch}).values("pk")
            condition |= Q(content_type=content_type, object_id__in=Subquery(document_ids))
        return condition

    def _scope_by_branch(self, qs):
        """الفرع النشط — والمرفق بلا فرع لا يظهر لمستخدم محدود بفرع.

        بخلاف BranchScopedMixin لا نُظهر الصفوف بلا فرع في كل الفروع:
        المرفقات كلها لمستندات لها فرع، فالسطر بلا فرع يعني مستندًا محذوفًا
        أو تعذّر تحديد نطاقه — ولا يُعرض احتياطًا لمستخدم فرع.
        """
        branch = self.get_active_branch()
        if branch is not None:
            return qs.filter(self._documents_in_branch_q(branch))
        if can_view_all_branches(self.request.user, self.get_company()):
            return qs
        return qs.none()

    def get_queryset(self):
        qs = self._scope_by_branch(super().get_queryset())
        qs = qs.filter(content_type_id__in=self._readable_content_type_ids())
        model = self.request.query_params.get("model")
        object_id = self.request.query_params.get("object_id")
        if model and object_id:
            app_label, _, model_name = model.partition(".")
            try:
                object_id = int(object_id)
            except (TypeError, ValueError):
                return qs.none()
            qs = qs.filter(
                content_type__app_label=app_label,
                content_type__model=model_name,
                object_id=object_id,
            )
        return qs

    # ─── فحص المستند الأم: شركة + فرع + صلاحية كتابة ────────────────────
    def _document_for_attachment(self, attachment):
        scope = scope_for(attachment.content_type.app_label, attachment.content_type.model)
        if scope is None:
            return None, None
        document = find_document(
            scope,
            attachment.content_type.app_label,
            attachment.content_type.model,
            attachment.object_id,
            self.get_company(),
        )
        return scope, document

    def _assert_document_in_branch(self, document, scope):
        """مستند فرع آخر = غير موجود (لا نؤكد وجوده برسالة 403).

        الهيدر يضيّق عرض صاحب «كل الفروع» لا صلاحيته: هو يعمل في أي فرع،
        وغيره مقيد بفرعه هو.
        """
        if can_view_all_branches(self.request.user, self.get_company()):
            return
        active = self.get_active_branch()
        branch = document_branch(document, scope)
        if active is not None and branch is not None and branch.pk != active.pk:
            raise NotFound(DOCUMENT_GONE)

    def _assert_document_write(self, attachment):
        scope, document = self._document_for_attachment(attachment)
        if scope is None:
            raise NotFound(DOCUMENT_GONE)
        if document is not None:
            self._assert_document_in_branch(document, scope)
        company = self.get_company()
        if not any(
            user_has_permission_in_request(self.request, company, scope.module, action) for action in WRITE_ACTIONS
        ):
            raise PermissionDenied("لا تملك صلاحية تعديل هذا المستند لتغيير مرفقاته.")

    def create(self, request, *args, **kwargs):
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "أرفق ملفًا."}, status=status.HTTP_400_BAD_REQUEST)
        ext = os.path.splitext(upload.name)[1].lstrip(".").lower()
        if ext not in ALLOWED_EXTENSIONS:
            return Response(
                {"detail": f"نوع الملف غير مسموح ({ext}). الأنواع المسموحة: {', '.join(sorted(ALLOWED_EXTENSIONS))}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # الحجم قبل فحص المحتوى: فحص docx/xlsx يقرأ الملف كله في الذاكرة
        # (zipfile)، ففحص الحجم بعده يعني قراءة ملف ضخم قبل رفضه.
        if upload.size > MAX_SIZE_BYTES:
            return Response({"detail": "حجم الملف يتجاوز 10 ميجابايت."}, status=status.HTTP_400_BAD_REQUEST)
        if not _content_matches_extension(upload, ext):
            return Response(
                {"detail": "محتوى الملف لا يطابق نوعه المعلن."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        model = str(request.data.get("model") or "")
        app_label, _, model_name = model.partition(".")
        scope = scope_for(app_label, model_name)
        if (app_label, model_name) not in ALLOWED_MODELS or scope is None:
            return Response({"detail": "نوع المستند غير مسموح بإرفاق ملفات عليه."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            content_type = ContentType.objects.get(app_label=app_label, model=model_name)
        except ContentType.DoesNotExist:
            return Response({"detail": "نوع المستند غير موجود."}, status=status.HTTP_400_BAD_REQUEST)
        object_id = request.data.get("object_id")
        try:
            object_id = int(object_id)
        except (TypeError, ValueError):
            return Response({"detail": "معرّف المستند غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
        # المستند نفسه يجب أن يكون في شركة الطلب وفي نطاق فرعه — لا يُرفق
        # ملف على مستند شركة أخرى ولا على مستند فرع آخر برقمه.
        document = find_document(scope, app_label, model_name, object_id, company)
        if document is None:
            return Response({"detail": DOCUMENT_GONE}, status=status.HTTP_404_NOT_FOUND)
        try:
            self._assert_document_in_branch(document, scope)
        except NotFound:
            return Response({"detail": DOCUMENT_GONE}, status=status.HTTP_404_NOT_FOUND)
        if not any(user_has_permission_in_request(request, company, scope.module, action) for action in WRITE_ACTIONS):
            return Response(
                {"detail": "لا تملك صلاحية تعديل هذا المستند لإرفاق ملف عليه."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not _module_allows_documents(company, scope.module):
            return Response(
                {"detail": f"وحدة «{app_label}» غير مفعّلة لهذه الشركة — لا يُرفق ملف على مستنداتها."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if document_requires_payroll(app_label, model_name) and not user_has_permission_in_request(
            request, company, "hr", "view_payroll"
        ):
            return Response(
                {"detail": "مرفقات الموظف (عقده وخطابه البنكي) تحتاج صلاحية مشاهدة المرتبات (hr:view_payroll)."},
                status=status.HTTP_403_FORBIDDEN,
            )
        attachment = Attachment.objects.create(
            company=company,
            branch=document_branch(document, scope),
            content_type=content_type,
            object_id=object_id,
            file=upload,
            # العمود 255 حرفًا: اسم أطول كان يرمي DataError (500).
            original_name=os.path.basename(upload.name)[:255],
            size=upload.size,
            uploaded_by=request.user,
        )
        # رفع مرفق مالي/إداري حدث يجب إثباته: من رفع ومتى وعلى أي مستند (16 ديسمبر، ٦/٩).
        log_action(
            user=request.user,
            company=company,
            action="create",
            resource_type="attachment",
            object_id=attachment.pk,
            label=attachment.original_name,
            details={"document": f"{app_label}.{model_name}", "document_id": object_id},
            branch=attachment.branch,
        )
        return Response(self.get_serializer(attachment).data, status=status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        attachment = self.get_object()
        self._assert_document_write(attachment)
        # الحذف يزيل الدليل نفسه: الحدث يُكتب قبل الحذف لأن الصف يختفي بعده.
        log_action(
            user=request.user,
            company=attachment.company,
            action="delete",
            resource_type="attachment",
            object_id=attachment.pk,
            label=attachment.original_name,
            details={"document": f"{attachment.content_type.app_label}.{attachment.content_type.model}"},
            branch=attachment.branch,
        )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        attachment = self.get_object()
        company = self.get_company()
        if attachment.company_id != (company.pk if company is not None else None):
            return Response({"detail": "غير مصرح."}, status=status.HTTP_403_FORBIDDEN)
        scope, document = self._document_for_attachment(attachment)
        if scope is None or document is None:
            # مستند أم محذوف: الملف لا يُفتح بلا مستند يحكم نطاقه.
            return Response({"detail": DOCUMENT_GONE}, status=status.HTTP_404_NOT_FOUND)
        # فرع المستند الحالي هو الحكم لو تغيّر بعد الرفع.
        try:
            self._assert_document_in_branch(document, scope)
        except NotFound:
            return Response({"detail": DOCUMENT_GONE}, status=status.HTTP_404_NOT_FOUND)
        try:
            handle = attachment.file.open("rb")
        except (FileNotFoundError, OSError):
            # الصف موجود والملف مفقود من التخزين (تنظيف media، نقل، قرص
            # تغيّر): 404 صريح لا 500.
            return Response(
                {"detail": "الملف غير موجود على التخزين — أبلغ مدير النظام."},
                status=status.HTTP_404_NOT_FOUND,
            )
        response = FileResponse(
            handle,
            as_attachment=True,
            filename=attachment.original_name,
        )
        return response
