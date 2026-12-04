"""واجهات مركز التنبيهات والتقويم الضريبي.

التنبيهات للقراءة فقط ومحسوبة عند الطلب؛ إعدادات التقويم وسجلات
التقديم قابلة للتعديل من الإدارة.
"""
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import CompanyScopedMixin

from .models import TaxFilingRecord, TaxFilingSetting
from .serializers import TaxFilingRecordSerializer, TaxFilingSettingSerializer
from .services import collect_alerts, tax_due_periods

READ = ("alerts", "view")
MANAGE = ("alerts", "manage")


class AlertsView(APIView):
    """قائمة التنبيهات المفتوحة للشركة (محسوبة عند القراءة)."""

    required_permission = READ

    def get(self, request):
        from core.permissions import company_from_request

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(collect_alerts(company))


class TaxFilingSettingViewSet(CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = TaxFilingSetting.objects.all()
    serializer_class = TaxFilingSettingSerializer
    permission_map = {
        "list": READ, "retrieve": READ,
        "create": MANAGE, "update": MANAGE, "partial_update": MANAGE,
        "destroy": MANAGE, "due_periods": READ, "mark_filed": MANAGE,
        "save": MANAGE,
    }

    def perform_create(self, serializer):
        serializer.save(company=self.get_company())

    @action(detail=False, methods=["put"], url_path="save")
    def save(self, request):
        """حفظ إعداد التقويم (مفرد لكل شركة — يُنشأ عند أول حفظ)."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."},
                            status=status.HTTP_400_BAD_REQUEST)
        from .models import TaxFilingSetting

        setting, _ = TaxFilingSetting.objects.get_or_create(company=company)
        serializer = self.get_serializer(
            setting, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    @action(detail=False, methods=["get"], url_path="due-periods")
    def due_periods(self, request):
        """فترات الإقرار غير المقدَّمة + إعداد التقويم الحالي."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."},
                            status=status.HTTP_400_BAD_REQUEST)
        data = tax_due_periods(company)
        setting = data["setting"]
        return Response({
            "setting": TaxFilingSettingSerializer(setting).data,
            "periods": data["periods"],
        })

    @action(detail=False, methods=["post"], url_path="mark-filed")
    def mark_filed(self, request):
        """تسجيل تقديم إقرار عن فترة: {period_key} — تُشتق تواريخها من التقويم."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."},
                            status=status.HTTP_400_BAD_REQUEST)
        period_key = request.data.get("period_key")
        if not period_key:
            return Response({"detail": "أدخل مفتاح الفترة."},
                            status=status.HTTP_400_BAD_REQUEST)
        data = tax_due_periods(company)
        period = next(
            (p for p in data["periods"] if p["period_key"] == period_key), None)
        if period is None:
            return Response(
                {"detail": "الفترة غير موجودة في الفترات المستحقة أو مقدَّمة بالفعل."},
                status=status.HTTP_400_BAD_REQUEST)
        record = TaxFilingRecord.objects.create(
            company=company, period_key=period_key,
            period_start=period["period_start"],
            period_end=period["period_end"],
            due_date=period["due_date"],
            filed_by=request.user,
            notes=request.data.get("notes", ""))
        return Response(TaxFilingRecordSerializer(record).data,
                        status=status.HTTP_201_CREATED)


class TaxFilingRecordViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = TaxFilingRecord.objects.all()
    serializer_class = TaxFilingRecordSerializer
    permission_map = {"list": READ, "retrieve": READ}
