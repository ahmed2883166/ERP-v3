"""بحث عام (Ctrl+K): نتيجة مجمّعة من شاشات البرنامج في استعلام واحد لكل نوع.

الغرض عملي: المحاسب يكتب رقم فاتورة أو باركود أو اسم عميل من أي شاشة
ويوصل للشاشة الصح، بلا تنقّل في القوائم. لذلك:

- كل نوع بيانات يُبحث في استعلام واحد بحد أقصى (LIMIT 5 لكل نوع) — لا
  استعلام لكل نتيجة ولا استعلام لكل حرف.
- الصلاحية تُفحص لكل نوع بموديوله (partners / retail / purchasing /
  accounting / cheques): المستخدم الذي لا يرى شاشة لا يرى نتائجها ولا
  يعرف بوجودها.
- النطاق نطاق القوائم نفسها: الشركة، والفرع النشط للمستندات الفرعية
  (فواتير البيع والشراء والشيكات والقيود) — لا تتسرّب أرقام فرع آخر.
- النتيجة بيانات فقط (kind/id/title/subtitle) والواجهة تبني المسار،
  فمعرفة المسارات تبقى في مكان واحد (الواجهة).

الحد الأدنى حرفان: حرف واحد يرجع آلاف الصفوف بلا فائدة.
"""

from django.db.models import Q
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from permissions.services import user_has_permission_in_request

from .permissions import branch_from_request, company_from_request

LIMIT = 5
MIN_LENGTH = 2


def _matches(fields, query):
    condition = Q()
    for field in fields:
        condition |= Q(**{f"{field}__icontains": query})
    return condition


def _subtitle(*parts):
    return " • ".join(str(part) for part in parts if part not in (None, ""))


class GlobalSearchView(APIView):
    """GET /api/core/global-search/?q=… — نتائج مجمّعة حسب النوع."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = company_from_request(request)
        query = (request.query_params.get("q") or "").strip()
        if company is None or len(query) < MIN_LENGTH:
            return Response({"query": query, "groups": []})
        # فرع الطلب نفسه الذي تُبنى به القوائم: الفرع النشط في الترويسة.
        branch = branch_from_request(request)
        checks = (
            ("partners", self._partners),
            ("retail", self._products),
            ("retail", self._sales_invoices),
            ("purchasing", self._purchase_invoices),
            ("accounting", self._journal_entries),
            ("accounting", self._accounts),
            ("cheques", self._cheques),
        )
        groups = []
        for module, builder in checks:
            if not user_has_permission_in_request(request, company, module, "view"):
                continue
            for group in builder(company, branch, query):
                if group["items"]:
                    groups.append(group)
        return Response({"query": query, "groups": groups})

    # — الشركاء: العملاء والموردون مجموعة واحدة لكل نوع —
    def _partners(self, company, branch, query):
        from partners.models import Customer, Supplier

        customers = (
            Customer.objects.filter(company=company)
            .filter(_matches(["name", "phone", "email", "tax_number"], query))
            .order_by("name")[:LIMIT]
        )
        suppliers = (
            Supplier.objects.filter(company=company)
            .filter(_matches(["name", "phone", "email", "tax_number"], query))
            .order_by("name")[:LIMIT]
        )
        return [
            {
                "key": "customers",
                "label": "العملاء",
                "items": [
                    {
                        "kind": "customer",
                        "id": row.pk,
                        "title": row.name,
                        "subtitle": _subtitle(row.phone, row.email),
                    }
                    for row in customers
                ],
            },
            {
                "key": "suppliers",
                "label": "الموردون",
                "items": [
                    {
                        "kind": "supplier",
                        "id": row.pk,
                        "title": row.name,
                        "subtitle": _subtitle(row.phone, row.email),
                    }
                    for row in suppliers
                ],
            },
        ]

    # — الأصناف: الاسم أو الكود أو الباركود —
    def _products(self, company, branch, query):
        from retail.models import Product

        rows = (
            Product.objects.filter(company=company)
            .filter(_matches(["name", "sku", "barcode"], query))
            .order_by("name")[:LIMIT]
        )
        return [
            {
                "key": "products",
                "label": "الأصناف",
                "items": [
                    {
                        "kind": "product",
                        "id": row.pk,
                        "title": row.name,
                        "subtitle": _subtitle(
                            f"كود {row.sku}" if row.sku else "",
                            f"باركود {row.barcode}" if row.barcode else "",
                        ),
                    }
                    for row in rows
                ],
            }
        ]

    # — فواتير البيع: رقم الفاتورة أو اسم العميل —
    def _sales_invoices(self, company, branch, query):
        from retail.models import SalesInvoice

        rows = SalesInvoice.objects.filter(company=company).select_related("customer")
        if branch is not None:
            rows = rows.filter(branch=branch)
        rows = rows.filter(_matches(["number", "customer__name"], query)).order_by("-invoice_date", "-id")[:LIMIT]
        return [
            {
                "key": "sales_invoices",
                "label": "فواتير البيع",
                "items": [
                    {
                        "kind": "sales_invoice",
                        "id": row.pk,
                        "title": row.number or f"#{row.pk}",
                        "subtitle": _subtitle(
                            row.customer.name if row.customer else "",
                            row.get_status_display(),
                            row.invoice_date,
                        ),
                    }
                    for row in rows
                ],
            }
        ]

    # — فواتير الشراء: رقم الفاتورة أو اسم المورّد —
    def _purchase_invoices(self, company, branch, query):
        from purchasing.models import PurchaseInvoice

        rows = PurchaseInvoice.objects.filter(company=company).select_related("supplier")
        if branch is not None:
            rows = rows.filter(branch=branch)
        rows = rows.filter(_matches(["number", "supplier__name"], query)).order_by("-invoice_date", "-id")[:LIMIT]
        return [
            {
                "key": "purchase_invoices",
                "label": "فواتير الشراء",
                "items": [
                    {
                        "kind": "purchase_invoice",
                        "id": row.pk,
                        "title": row.number or f"#{row.pk}",
                        "subtitle": _subtitle(
                            row.supplier.name if row.supplier else "",
                            row.get_status_display(),
                            row.invoice_date,
                        ),
                    }
                    for row in rows
                ],
            }
        ]

    # — القيود: الرقم أو البيان —
    def _journal_entries(self, company, branch, query):
        from accounting.models import JournalEntry

        rows = JournalEntry.objects.filter(company=company)
        if branch is not None:
            # القيود القديمة بلا فرع (NULL) تظهر في «كل الفروع» فقط،
            # وهنا الفرع محدد: تُعرض مع قيود الفرع لأنها ليست فرعًا آخر.
            rows = rows.filter(Q(branch=branch) | Q(branch__isnull=True))
        rows = rows.filter(_matches(["number", "description"], query)).order_by("-entry_date", "-id")[:LIMIT]
        return [
            {
                "key": "journal_entries",
                "label": "القيود",
                "items": [
                    {
                        "kind": "journal_entry",
                        "id": row.pk,
                        "title": row.number or f"#{row.pk}",
                        "subtitle": _subtitle(row.description, row.entry_date),
                    }
                    for row in rows
                ],
            }
        ]

    # — دليل الحسابات: الكود أو الاسم —
    def _accounts(self, company, branch, query):
        from accounting.models import ChartOfAccount

        rows = (
            ChartOfAccount.objects.filter(company=company)
            .filter(_matches(["code", "name_ar", "name_en"], query))
            .order_by("code")[:LIMIT]
        )
        return [
            {
                "key": "accounts",
                "label": "دليل الحسابات",
                "items": [
                    {
                        "kind": "account",
                        "id": row.pk,
                        "title": f"{row.code} — {row.name_ar}",
                        "subtitle": row.get_kind_display(),
                    }
                    for row in rows
                ],
            }
        ]

    # — الشيكات: رقم الشيك أو البنك أو الشريك —
    def _cheques(self, company, branch, query):
        from cheques.models import Cheque

        rows = Cheque.objects.filter(company=company).select_related("customer", "supplier")
        if branch is not None:
            rows = rows.filter(branch=branch)
        rows = rows.filter(
            _matches(["cheque_number", "bank_name", "customer__name", "supplier__name"], query)
        ).order_by("-due_date", "-id")[:LIMIT]
        return [
            {
                "key": "cheques",
                "label": "الشيكات",
                "items": [
                    {
                        "kind": "cheque",
                        "id": row.pk,
                        "title": row.cheque_number,
                        "subtitle": _subtitle(
                            row.bank_name,
                            row.partner_name,
                            row.get_status_display(),
                        ),
                    }
                    for row in rows
                ],
            }
        ]
