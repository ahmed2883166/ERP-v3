"""تصفح افتراضي لكل القوائم — 100 صف في الصفحة.

القوائم المرجعية الصغيرة (فروع/عملات/أكواد ضريبة/دليل حسابات...)
تستثني نفسها صراحة بـ pagination_class = None، والتقارير APIView
بلا تصفح أصلًا. الواجهة تفك غلاف {count,next,previous,results}
وتتابع next حتى لا تضيع صفوف بعد أول 100.
"""

from rest_framework.pagination import PageNumberPagination


class DefaultPagination(PageNumberPagination):
    page_size = 100
    page_size_query_param = "page_size"
    max_page_size = 500
