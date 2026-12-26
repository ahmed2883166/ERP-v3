"""واجهات حزم البلدان — قائمة البلدان القابلة للاختيار لشاشة الشركة.

الشاشة لا تكتب قائمة بلدانها في الكود: تقرأها من هنا، والقائمة تُحسب من
جدول البلدان (متاح + له حزمة أو جسر مؤقت)، فلا يظهر بلد بلا قواعد.
"""

from rest_framework import viewsets
from rest_framework.response import Response

from .serializers import CountryOptionSerializer
from .services import selectable_country_options


class CountryOptionViewSet(viewsets.ViewSet):
    """GET /api/countries/options/ — البلدان القابلة للاختيار."""

    permission_map = {"list": ("core", "view")}

    def list(self, request):  # noqa: ARG002
        return Response(CountryOptionSerializer(selectable_country_options(), many=True).data)
