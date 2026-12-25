"""واجهات العملات الأجنبية: أسعار الصرف وإعادة التقييم."""

import datetime

from django.db.models import Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from audit.services import audit_changes, audit_values, log_action
from core.models import Currency
from core.permissions import (
    CompanyScopedMixin,
    CompanyWideWriteMixin,
    assert_company_wide_admin,
    branch_from_request,
    can_view_all_branches,
    company_from_request,
)

from .models import ExchangeRate
from .serializers import CurrencySerializer, ExchangeRateSerializer
from .services import (
    get_rate_for_date,
    revaluation_preview,
    revalue_currency,
)
from core.clock import today as clock_today

READ = ("currency", "view")
MANAGE = ("currency", "manage")


class CurrencyListView(APIView):
    """كل العملات — مع تمييز عملة الشركة الأساسية."""

    required_permission = READ

    def get(self, request):
        company = company_from_request(request)
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        currencies = Currency.objects.all().order_by("code")
        return Response(
            {
                "base_currency": CurrencySerializer(company.currency).data,
                "currencies": CurrencySerializer(currencies, many=True).data,
            }
        )


class ExchangeRateViewSet(CompanyWideWriteMixin, CompanyScopedMixin, viewsets.ModelViewSet):
    queryset = ExchangeRate.objects.select_related("currency").all()
    serializer_class = ExchangeRateSerializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "create": MANAGE,
        "update": MANAGE,
        "partial_update": MANAGE,
        "destroy": MANAGE,
        "rate_for_date": READ,
    }

    # حقول سعر الصرف في سطر التدقيق: السعر يحوّل كل فاتورة أجنبية.
    audit_fields = ("company_id", "currency_id", "rate_date", "rate")

    def _log_rate_change(self, action, instance, *, before=None):
        details = {"event": f"exchange_rate_{action}"}
        if action == "update":
            changes = audit_changes(before or {}, audit_values(instance, self.audit_fields))
            if not changes:
                return None
            details["changes"] = changes
        else:
            details["snapshot"] = audit_values(instance, self.audit_fields)
        return log_action(
            user=self.request.user,
            company=instance.company,
            action=action,
            resource_type="exchange_rate",
            object_id=instance.pk,
            label=str(instance),
            details={
                **details,
                "actor_id": self.request.user.pk,
                "actor_username": self.request.user.username,
            },
        )

    def perform_create(self, serializer):
        # سعر الصرف سطر واحد تعمل به كل الفروع: كتابته تحتاج نطاق الشركة
        # كلها (CompanyWideWriteMixin)، لا صلاحية الموديول وحدها.
        self.assert_company_wide_write("إدخال سعر صرف يخص الشركة كلها")
        company = self.get_company()
        currency = serializer.validated_data["currency"]
        if currency.pk == company.currency_id:
            from rest_framework import serializers as drf_serializers

            raise drf_serializers.ValidationError("عملة الشركة الأساسية لا تحتاج سعر صرف.")
        instance = serializer.save(company=company, created_by=self.request.user)
        self._log_rate_change("create", instance)

    def perform_update(self, serializer):
        from rest_framework import serializers as drf_serializers

        from .services import assert_exchange_rate_editable

        # سعر اعتمدت عليه إعادة تقييم أو مطابقة مكتملة تاريخي لا يُعدّل.
        try:
            assert_exchange_rate_editable(serializer.instance)
        except ValueError as exc:
            raise drf_serializers.ValidationError(str(exc)) from None
        before = audit_values(serializer.instance, self.audit_fields)
        instance = serializer.save()
        self._log_rate_change("update", instance, before=before)

    def perform_destroy(self, instance):
        from rest_framework import serializers as drf_serializers

        from .services import assert_exchange_rate_editable

        try:
            assert_exchange_rate_editable(instance, deleting=True)
        except ValueError as exc:
            raise drf_serializers.ValidationError(str(exc)) from None
        self._log_rate_change("delete", instance)
        instance.delete()

    @action(detail=False, methods=["get"], url_path="rate-for-date")
    def rate_for_date(self, request):
        """سعر عملة فعّال في تاريخ: ?currency=USD&date=YYYY-MM-DD."""
        company = self.get_company()
        if company is None:
            return Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        code = request.query_params.get("currency")
        raw_date = request.query_params.get("date")
        if not code or not raw_date:
            return Response({"detail": "أدخل العملة والتاريخ."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            currency = Currency.objects.get(code=code)
            on_date = datetime.date.fromisoformat(raw_date)
        except (Currency.DoesNotExist, ValueError):
            return Response({"detail": "العملة أو التاريخ غير صحيح."}, status=status.HTTP_400_BAD_REQUEST)
        rate = get_rate_for_date(company, currency, on_date)
        return Response(
            {
                "currency": code,
                "date": raw_date,
                "rate": str(rate) if rate is not None else None,
                "is_base": currency.pk == company.currency_id,
            }
        )


class RevaluationView(APIView):
    """معاينة إعادة التقييم وتنفيذها — GET للمعاينة، POST للترحيل."""

    required_permission = READ

    def _params(self, request):
        company = company_from_request(request)
        if company is None:
            return None, None, None, Response({"detail": "لا توجد شركة نشطة."}, status=status.HTTP_400_BAD_REQUEST)
        code = request.query_params.get("currency") or request.data.get("currency")
        raw_date = request.query_params.get("date") or request.data.get("date") or str(clock_today())
        if not code:
            return None, None, None, Response({"detail": "أدخل العملة."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            currency = Currency.objects.get(code=code)
            as_of = datetime.date.fromisoformat(raw_date)
        except (Currency.DoesNotExist, ValueError):
            return (
                None,
                None,
                None,
                Response({"detail": "العملة أو التاريخ غير صحيح."}, status=status.HTTP_400_BAD_REQUEST),
            )
        if currency.pk == company.currency_id:
            return (
                None,
                None,
                None,
                Response({"detail": "عملة الشركة الأساسية لا تُعاد تقييمها."}, status=status.HTTP_400_BAD_REQUEST),
            )
        return company, currency, as_of, None

    def get(self, request):
        company, currency, as_of, err = self._params(request)
        if err is not None:
            return err
        try:
            return Response(revaluation_preview(company, currency, as_of, branch=self._branch(request)))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    def post(self, request):
        company, currency, as_of, err = self._params(request)
        if err is not None:
            return err
        if not self._can_manage(request, company):
            return Response({"detail": "الصلاحية غير كافية."}, status=status.HTTP_403_FORBIDDEN)
        # إعادة التقييم إجراء على مستوى الشركة كلها (كأكواد الضرائب
        # والإعدادات المحاسبية): لا تكفيها currency:manage وحدها —
        # تُشترط صلاحية كل الفروع، ويوجّه صاحبها التشغيل لفرع واحد
        # بالفرع النشط (ترويسة X-Branch/?branch=).
        assert_company_wide_admin(request.user, company, action="إعادة تقييم العملات")
        branch = self._branch(request)
        try:
            entry, preview = revalue_currency(company, currency, as_of, user=request.user, branch=branch)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "preview": preview,
                "journal_number": entry.number if entry else None,
                "journal_id": entry.pk if entry else None,
                "posted": entry is not None,
            },
            status=status.HTTP_201_CREATED if entry else status.HTTP_200_OK,
        )

    def _branch(self, request):
        """نطاق الفرع للطلب — يُقرأ بعد نجاح _params (company موجودة)."""
        return branch_from_request(request)

    def _can_manage(self, request, company):
        from permissions.services import user_has_permission

        return user_has_permission(request.user, company, "currency", "manage")


class InvoiceRevaluationView(RevaluationView):
    """إعادة تقييم لكل فاتورة مفتوحة: GET معاينة، POST ترحيل.

    نفس معاملات إعادة تقييم الحساب (?currency=USD&date=...). هذه
    تحل محل جزء الذمم (1100/2000)؛ إعادة تقييم الحساب للخزينة فقط.
    """

    def get(self, request):
        from .services import invoice_revaluation_preview

        company, currency, as_of, err = self._params(request)
        if err is not None:
            return err
        try:
            return Response(invoice_revaluation_preview(company, currency, as_of, branch=self._branch(request)))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    def post(self, request):
        from .serializers import FxInvoiceRevaluationSerializer
        from .services import revalue_open_invoices

        company, currency, as_of, err = self._params(request)
        if err is not None:
            return err
        if not self._can_manage(request, company):
            return Response({"detail": "الصلاحية غير كافية."}, status=status.HTTP_403_FORBIDDEN)
        assert_company_wide_admin(request.user, company, action="إعادة تقييم العملات")
        branch = self._branch(request)
        try:
            rows, preview = revalue_open_invoices(company, currency, as_of, user=request.user, branch=branch)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "preview": preview,
                "posted": len(rows),
                "revaluations": FxInvoiceRevaluationSerializer(rows, many=True).data,
            },
            status=status.HTTP_201_CREATED if rows else status.HTTP_200_OK,
        )


class InvoiceRevaluationViewSet(CompanyScopedMixin, viewsets.ReadOnlyModelViewSet):
    """سجل إعادة تقييم الفواتير + عكس صف واحد."""

    from .models import FxInvoiceRevaluation as _Model
    from .serializers import FxInvoiceRevaluationSerializer as _Serializer

    queryset = _Model.objects.select_related(
        "currency", "sales_invoice", "purchase_invoice", "shipment", "journal_entry", "reversal_journal"
    ).all()
    serializer_class = _Serializer
    permission_map = {
        "list": READ,
        "retrieve": READ,
        "reverse": MANAGE,
    }

    def get_queryset(self):
        """سجل إعادة التقييم بنطاق الفرع — الفرع من فاتورة الصف نفسه.

        الصف يخص فاتورة بيع أو شراء (أحدهما فقط)، فلا يكفي مرشّح حقل
        واحد: النطاق اتحاد الفرعين. صاحب «كل الفروع» يرى الشركة كلها.
        """
        qs = super().get_queryset()
        branch = branch_from_request(self.request)
        if branch is None:
            if can_view_all_branches(getattr(self.request, "user", None), self.get_company()):
                return qs
            return qs.none()
        return qs.filter(
            Q(sales_invoice__branch=branch) | Q(purchase_invoice__branch=branch) | Q(shipment__branch=branch)
        )

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        from .services import reverse_invoice_revaluation

        row = self.get_object()
        # تماثل مع الإجراء: العكس يرحّل قيدًا عكسيًا على الدفاتر، فلا يكفيه
        # currency:manage وحده كما لا يكفي الترحيل.
        assert_company_wide_admin(request.user, row.company, action="عكس إعادة تقييم عملة")
        try:
            row = reverse_invoice_revaluation(row.pk, user=request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(row).data)
