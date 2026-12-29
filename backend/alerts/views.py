"""واجهات مركز التنبيهات والتقويم الضريبي.

التنبيهات للقراءة فقط ومحسوبة عند الطلب؛ إعدادات التقويم وسجلات
التقديم قابلة للتعديل من الإدارة.
"""

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from django.core.cache import cache

from audit.mixins import AuditLogMixin
from audit.services import audit_values
from core.cache_utils import (
    ALERTS_TTL,
    alerts_cache_key,
    tax_periods_cache_key,
)
from core.permissions import CompanyScopedMixin, CompanyWideWriteMixin, branch_from_request

from .models import TaxFilingRecord, TaxFilingSetting
from .serializers import TaxFilingRecordSerializer, TaxFilingSettingSerializer
from permissions.services import user_has_permission

from .services import collect_alerts, tax_due_periods

READ = ("alerts", "view")
MANAGE = ("alerts", "manage")

BACKUP_ERROR_MASK = "فشلت النسخة الاحتياطية — التفاصيل في سجل التدقيق."


def _mask_backup_errors(data):
    """نص خطأ النسخ الخام (فيه مسار الوجهة الثانية) لمستخدم بلا backup:manage.

    الكاش لكل (شركة، فرع) لا لكل مستخدم، فالحجب هنا عند التسليم لا عند
    البناء: النسخة المخزّنة تبقى كما هي، وكل طالب يُحجب حسب صلاحيته.
    """
    return {
        **data,
        "alerts": [
            {**alert, "detail": BACKUP_ERROR_MASK} if alert.get("kind") == "backup_failed" else alert
            for alert in data["alerts"]
        ],
    }


class AlertsView(APIView):
    """قائمة التنبيهات المفتوحة للشركة في نطاق الفرع النشط.

    الفرع يأتي من X-Branch/?branch= وإلا فرع المستخدم، و«كل الفروع»
    (None) لمن يملك branch:all فقط — branch_from_request يرفض غيره.
    الفرع جزء من مفتاح التخزين المؤقت: نتيجة محسوبة لفرع لا تُقدَّم
    لفرع آخر ولا لنطاق كل الفروع.
    """

    required_permission = READ

    def get(self, request):
        from core.permissions import company_from_request

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_from_request(request)
        # قراءة محسوبة عند الطلب وتُخزَّن 300 ثانية — تنبيهات لا أرصدة،
        # فتأخر 5 دقائق مقبول وموثّق.
        key = alerts_cache_key(company.pk, branch.pk if branch is not None else None)
        data = cache.get(key)
        if data is None:
            data = collect_alerts(company, branch)
            cache.set(key, data, ALERTS_TTL)
        if not user_has_permission(request.user, company, "backup", "manage"):
            data = _mask_backup_errors(data)
        return Response(data)


class DashboardAlertCardsView(APIView):
    """بطاقات تنبيهات لوحة التحكم: عدد + لينك الشاشة المفلترة.

    البوابة هنا `core:view` (كل دور يملكها) لأن كل بطاقة تحمل صلاحية
    شاشتها وتُصفَّى بها: من لا يملك cheques:view لا يرى بطاقة الشيكات
    ولو كان عددها كبيرًا، ومن لا يملك backup:view لا يرى بطاقة النسخ.
    """

    required_permission = ("core", "view")

    def get(self, request):
        from core.permissions import company_from_request
        from permissions.services import user_has_permission_in_request

        from .services import dashboard_alert_cards

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_from_request(request)
        data = dashboard_alert_cards(
            company,
            branch=branch,
            allowed=lambda module, action: user_has_permission_in_request(request, company, module, action),
        )
        return Response(data)


class DueBoardView(APIView):
    """لوحة الاستحقاقات: كل ما يستحق خلال ٣٠ يومًا مقسّمًا بالاستحقاق.

    البوابة `core:view` (كل دور يملكها) لأن كل صف يحمل صلاحية شاشته
    ويُصفّى بها: من لا يملك cheques:view لا يرى صفوف الشيكات ولو كانت
    مبالغها كبيرة. الفرع النشط يصفّي المستندات التابعة لفرع.
    """

    required_permission = ("core", "view")

    def get(self, request):
        from core.permissions import company_from_request
        from permissions.services import user_has_permission_in_request

        from .dues import due_board

        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        branch = branch_from_request(request)
        data = due_board(
            company,
            branch=branch,
            allowed=lambda module, action: user_has_permission_in_request(request, company, module, action),
        )
        return Response(data)


class TaxFilingSettingViewSet(AuditLogMixin, CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    """إعداد التقويم الضريبي: صف واحد لكل شركة، بلا فرع.

    تغييره من مستخدم فرعي يغيّر مواعيد إقرارات الشركة كلها، فلا تكفيه
    صلاحية alerts:manage وحدها — نفس قاعدة الكيانات بلا فرع
    (تقرير 16 ديسمبر، البند ٦/٥). القراءة تبقى كما هي.
    """

    queryset = TaxFilingSetting.objects.all()
    serializer_class = TaxFilingSettingSerializer
    # تغيير التقويم يغيّر مواعيد كل إقرارات الشركة: حدث تدقيق إلزامي (16 ديسمبر، ٦/٩).
    audit_resource_type = "tax_filing_setting"
    audit_fields = ("frequency", "due_day", "enabled")
    settings_action = "تعديل التقويم الضريبي"
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": MANAGE,
        "update": MANAGE,
        "partial_update": MANAGE,
        "destroy": MANAGE,
        "due_periods": READ,
        "mark_filed": MANAGE,
        "save": MANAGE,
    }

    def create(self, request, *args, **kwargs):
        self.assert_company_wide_write("إنشاء تقويم ضريبي")
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        # OneToOne + get_or_create يعالجان الطلب المكرر حتى مع الإنشاء المتزامن.
        setting, created = TaxFilingSetting.objects.get_or_create(
            company=self.get_company(), defaults=serializer.validated_data
        )
        if not created:
            raise ValidationError(
                {"detail": "يوجد إعداد تقويم ضريبي لهذه الشركة بالفعل. عدّل الإعداد الحالي بدلًا من إنشاء آخر."}
            )
        serializer.instance = setting
        self.log_audit("create", setting)
        cache.delete(tax_periods_cache_key(setting.company_id))

    def perform_update(self, serializer):
        """تعديل الإعداد يغيّر الفترات المستحقة، فلا تبقى نسخة قديمة مخزّنة."""
        self.assert_company_wide_write("تعديل التقويم الضريبي")
        before = audit_values(serializer.instance, self.audit_fields)
        setting = serializer.save()
        self.log_audit("update", setting, before=before)
        cache.delete(tax_periods_cache_key(setting.company_id))

    def perform_destroy(self, instance):
        # مفتاح الشركة يُحفظ قبل الحذف لأن الصف يختفي بعده.
        self.assert_company_wide_write("حذف تقويم ضريبي")
        company_id = instance.company_id
        super().perform_destroy(instance)
        cache.delete(tax_periods_cache_key(company_id))

    @action(detail=False, methods=["put"], url_path="save")
    def save(self, request):
        """حفظ إعداد التقويم (مفرد لكل شركة — يُنشأ عند أول حفظ)."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        self.assert_company_wide_write("حفظ التقويم الضريبي")
        serializer = self.get_serializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        setting, created = TaxFilingSetting.objects.get_or_create(company=company, defaults=serializer.validated_data)
        before = None
        if not created:
            before = audit_values(setting, self.audit_fields)
            serializer.instance = setting
            setting = serializer.save()
        self.log_audit("create" if created else "update", setting, before=before)
        # تغيّر التقويم فيبطل حساب الفترات المخزّن.
        cache.delete(tax_periods_cache_key(company.pk))
        return Response(self.get_serializer(setting).data)

    @action(detail=False, methods=["get"], url_path="due-periods")
    def due_periods(self, request):
        """فترات الإقرار غير المقدَّمة + إعداد التقويم الحالي."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        key = tax_periods_cache_key(company.pk)
        data = cache.get(key)
        if data is None:
            data = tax_due_periods(company)
            cache.set(key, data, ALERTS_TTL)
        setting = data["setting"]
        return Response(
            {
                "setting": TaxFilingSettingSerializer(setting).data,
                "periods": data["periods"],
            }
        )

    @action(detail=False, methods=["post"], url_path="mark-filed")
    def mark_filed(self, request):
        """تسجيل تقديم إقرار عن فترة: {period_key} — تُشتق تواريخها من التقويم."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        # تقديم إقرار يخص الشركة كلها: يسجّل التزامًا ضريبيًا واحدًا لها.
        self.assert_company_wide_write("تسجيل تقديم إقرار ضريبي")
        period_key = request.data.get("period_key")
        if not period_key:
            return Response({"detail": "أدخل مفتاح الفترة."}, status=status.HTTP_400_BAD_REQUEST)
        data = tax_due_periods(company)
        period = next((p for p in data["periods"] if p["period_key"] == period_key), None)
        if period is None:
            return Response(
                {"detail": "الفترة غير موجودة في الفترات المستحقة أو مقدَّمة بالفعل."}, status=status.HTTP_400_BAD_REQUEST
            )
        record = TaxFilingRecord.objects.create(
            company=company,
            period_key=period_key,
            period_start=period["period_start"],
            period_end=period["period_end"],
            due_date=period["due_date"],
            filed_by=request.user,
            notes=request.data.get("notes", ""),
        )
        # تقديم إقرار يغيّر الفترات المستحقة فيبطل المخزّن منها.
        cache.delete(tax_periods_cache_key(company.pk))
        return Response(TaxFilingRecordSerializer(record).data, status=status.HTTP_201_CREATED)


class TaxFilingRecordViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    queryset = TaxFilingRecord.objects.all()
    serializer_class = TaxFilingRecordSerializer
    permission_map = {"list": READ, "retrieve": READ}
