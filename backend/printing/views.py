"""واجهات قوالب الطباعة: القوالب المتاحة + إعدادات الشركة."""

from django.http import Http404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.mixins import AuditLogMixin
from core.permissions import (
    CompanyScopedMixin,
    CompanyWideWriteMixin,
    branch_read_scope,
    company_from_request,
)

from .documents import DOCUMENTS, company_block, document_payload, fetch_document
from .models import PrintTemplateSetting
from .serializers import PrintTemplateSettingSerializer
from .services import (
    all_settings,
    available_templates,
    doc_type_labels,
    set_all_templates,
    template_for,
)

READ = ("printing", "view")
MANAGE = ("printing", "manage")


class PrintTemplateSettingViewSet(AuditLogMixin, CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """قالب الطباعة إعداد لكل شركة بلا فرع: تغييره من فرع واحد يغيّر أوراق
    كل الفروع، فلا تكفيه صلاحية printing:manage (تقرير 16 ديسمبر، ٦/٥)."""

    queryset = PrintTemplateSetting.objects.order_by("pk")
    serializer_class = PrintTemplateSettingSerializer
    # تغيير القالب يغيّر أوراق كل الفروع: حدث تدقيق إلزامي (16 ديسمبر، ٦/٩).
    audit_resource_type = "print_template_setting"
    audit_fields = ("doc_type", "template")
    settings_action = "تعديل قوالب الطباعة"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": MANAGE,
        "update": MANAGE,
        "partial_update": MANAGE,
        "destroy": MANAGE,
        "templates": READ,
        "doc_types": READ,
        "set_all": MANAGE,
    }

    @action(detail=False, methods=["get"])
    def templates(self, request):
        """القوالب المتاحة + إعدادات الشركة الحالية لكل نوع مستند."""
        company = self.get_company()
        return Response(
            {
                "templates": available_templates(),
                "doc_types": doc_type_labels(),
                "settings": all_settings(company) if company else {},
            }
        )

    @action(detail=False, methods=["get"])
    def doc_types(self, request):
        return Response({"doc_types": doc_type_labels()})

    @action(detail=False, methods=["post"], url_path="set-all")
    def set_all(self, request):
        """حفظ عدة إعدادات دفعة واحدة: {doc_type: template}."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        self.assert_company_wide_write("حفظ قوالب الطباعة")
        settings_in = request.data.get("settings") or {}
        if not isinstance(settings_in, dict):
            return Response(
                {"detail": "أرسل settings ككائن {نوع المستند: القالب}."}, status=status.HTTP_400_BAD_REQUEST
            )
        try:
            saved = set_all_templates(company, settings_in)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"settings": saved})


class PrintDocumentView(APIView):
    """بيانات ورقة مستند واحد: الترويسة والبنود والإجماليات والمبلغ بالحروف.

    الصلاحية المطلوبة صلاحية عرض موديول المستند نفسه (retail/purchasing/
    cheques/contracting/logistics)، والنطاق شركة المستخدم وفرعه: مستند
    خارج نطاق الفرع يُرد 404 كأنه غير موجود.
    """

    def initial(self, request, *args, **kwargs):
        # الصلاحية تُحدَّد من نوع المستند قبل فحص الصلاحيات في DRF.
        spec = DOCUMENTS.get(kwargs.get("doc_type"))
        self.required_permission = spec.permission if spec is not None else ("printing", "view")
        super().initial(request, *args, **kwargs)

    def get(self, request, doc_type, pk):
        spec = DOCUMENTS.get(doc_type)
        if spec is None:
            raise Http404("نوع مستند غير معروف.")
        company = company_from_request(request)
        if company is None:
            raise Http404("لا توجد شركة نشطة.")
        document = fetch_document(doc_type, company, pk)
        if document is None:
            raise Http404("المستند غير موجود.")
        branch = branch_read_scope(request)
        document_branch = spec.branch_of(document)
        if branch is not None and document_branch is not None and document_branch.pk != branch.pk:
            raise Http404("المستند غير موجود.")
        try:
            payload = document_payload(doc_type, document, company, template_for(company, doc_type))
        except ValueError as exc:
            # ورقة مستند لا تُبنى (مثل فاتورة إلكترونية بلا رمز QR) ليست
            # خطأ خادم: 400 برسالة مفهومة.
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(payload)


class CompanyHeaderView(APIView):
    """ترويسة الشركة لأوراق التقارير: الشعار وبيانات التواصل.

    التقارير تُبنى في الواجهة (لا ورقة خادم كاملة)، فتحتاج ترويسة واحدة
    من مصدر واحد: نفس company_block المستخدم في أوراق المستندات، ومنه
    الشعار كـdata URI — فلا رابط /media/ عام ولا نسخة ثانية من الترويسة.
    """

    required_permission = ("printing", "view")

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            raise Http404("لا توجد شركة نشطة.")
        return Response(company_block(company))
