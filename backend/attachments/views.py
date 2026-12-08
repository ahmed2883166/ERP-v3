"""واجهات المرفقات — رفع (≤10MB، أنواع آمنة) + قائمة + تنزيل + حذف.

التنزيل عبر API (FileResponse) بعد التحقق من نطاق الشركة — لا روابط
/media/ مباشرة، فلا يصل مستخدم لملف شركة أخرى.
"""

import io
import os
import zipfile

from django.contrib.contenttypes.models import ContentType
from django.http import FileResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.permissions import CompanyScopedMixin

from .models import ALLOWED_EXTENSIONS, ALLOWED_MODELS, MAX_SIZE_BYTES, Attachment
from .serializers import AttachmentSerializer

READ = ("attachments", "view")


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


class AttachmentViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = Attachment.objects.select_related("content_type", "uploaded_by").all()
    serializer_class = AttachmentSerializer
    http_method_names = ["get", "post", "delete", "head", "options"]
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": ("attachments", "create"),
        "destroy": ("attachments", "delete"),
        "download": READ,
    }

    def get_queryset(self):
        qs = super().get_queryset()
        model = self.request.query_params.get("model")
        object_id = self.request.query_params.get("object_id")
        if model and object_id:
            app_label, _, model_name = model.partition(".")
            qs = qs.filter(
                content_type__app_label=app_label,
                content_type__model=model_name,
                object_id=object_id,
            )
        return qs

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
        if not _content_matches_extension(upload, ext):
            return Response(
                {"detail": "محتوى الملف لا يطابق نوعه المعلن."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if upload.size > MAX_SIZE_BYTES:
            return Response({"detail": "حجم الملف يتجاوز 10 ميجابايت."}, status=status.HTTP_400_BAD_REQUEST)
        model = str(request.data.get("model") or "")
        app_label, _, model_name = model.partition(".")
        if (app_label, model_name) not in ALLOWED_MODELS:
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
        # المستند نفسه يجب أن ينتمي إلى الشركة (حتى لا يُرفق ملف على
        # مستند شركة أخرى).
        model_class = content_type.model_class()
        if model_class is None or not model_class.objects.filter(pk=object_id, company=company).exists():
            return Response({"detail": "المستند غير موجود في هذه الشركة."}, status=status.HTTP_404_NOT_FOUND)
        attachment = Attachment.objects.create(
            company=company,
            content_type=content_type,
            object_id=object_id,
            file=upload,
            original_name=os.path.basename(upload.name),
            size=upload.size,
            uploaded_by=request.user,
        )
        return Response(self.get_serializer(attachment).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"])
    def download(self, request, pk=None):
        attachment = self.get_object()
        if attachment.company_id != (self.get_company().pk if self.get_company() else None):
            return Response({"detail": "غير مصرح."}, status=status.HTTP_403_FORBIDDEN)
        response = FileResponse(
            attachment.file.open("rb"),
            as_attachment=True,
            filename=attachment.original_name,
        )
        return response
