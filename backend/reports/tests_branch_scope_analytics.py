"""نطاق الفرع في تقارير التحليل: النسب والمصروفات التحليلية والمشتريات.

القواعد المفحوصة (مستخدم محدود بفرع مقابل حامل branch:all):
- النسب المالية: مكوّناتها (الأصول/الإيراد) من فرع المستخدم وحده، فلا
  تختلط أصول فرع بإيراد فرع آخر.
- المصروفات التحليلية: مصروفات فرعه فقط.
- المشتريات حسب المورّد/الصنف، تباين الأسعار، التزام التوريد، وأكبر
  الموردين: وثائق فرعه فقط، والسعر المرجعي في التباين من فرعه هو.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal
from core.models import Branch, User
from core.services import create_fiscal_year
from partners.services import create_supplier_with_opening
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine, PurchaseOrder, PurchaseOrderLine
from retail.models import Product
from retail.tests import make_company

YEAR = 2026
DAY = datetime.date(YEAR, 6, 15)


class ReportBranchScopeAnalyticsTests(TestCase):
    def setUp(self):
        self.company, self.branch_a, self.admin = make_company()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        create_fiscal_year(self.company, YEAR)
        roles = seed_default_roles(self.company)
        branch_all_role = Role.objects.create(company=self.company, code="branch_all_mgr", name_ar="مدير كل الفروع")
        for rp in RolePermission.objects.filter(role=roles["accountant"]):
            RolePermission.objects.get_or_create(role=branch_all_role, permission=rp.permission)
        RolePermission.objects.get_or_create(
            role=branch_all_role, permission=Permission.objects.get(module__code="core", action="branch_all")
        )
        roles["branch_all_mgr"] = branch_all_role
        view_perm = Permission.objects.get(module__code="reports", action="view")
        RolePermission.objects.get_or_create(role=roles["accountant"], permission=view_perm)
        self.limited = self._user("limited", self.branch_a, roles["accountant"])
        self.everything = self._user("everything", self.branch_a, branch_all_role)

        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("100"),
            sale_price=Decimal("150"),
            tax_rate=Decimal("0"),
        )
        self.supplier_a = create_supplier_with_opening(company=self.company, name="مورّد أ", opening_balance=0)
        self.supplier_b = create_supplier_with_opening(company=self.company, name="مورّد ب", opening_balance=0)

        # أصول (مخزون 1200 مقابل ذمم 2000، بلا خزينة): 400 في فرع أ و900 في فرع ب.
        self._entry(self.branch_a, "1200", "2000", "400")
        self._entry(self.branch_b, "1200", "2000", "900")
        # مصروفات 6xxx: 300 في فرع أ و700 في فرع ب.
        self._entry(self.branch_a, "6100", "2000", "300")
        self._entry(self.branch_b, "6100", "2000", "700")

        # مشتريات: فاتورة 1000 في فرع أ و2000 في فرع ب (سعر 100 للوحدة).
        self.invoice_a = self._invoice("PI-A", self.branch_a, self.supplier_a, DAY - datetime.timedelta(days=10), "10")
        self.invoice_b = self._invoice("PI-B", self.branch_b, self.supplier_b, DAY - datetime.timedelta(days=10), "20")
        # أوامر شراء بعد الفواتير بسعر أعلى: 120 (فرع أ) و150 (فرع ب).
        self.order_a = self._order("PO-A", self.branch_a, self.supplier_a, DAY - datetime.timedelta(days=3), "120")
        self.order_b = self._order("PO-B", self.branch_b, self.supplier_b, DAY - datetime.timedelta(days=3), "150")
        self.invoice_a.purchase_order = self.order_a
        self.invoice_a.save(update_fields=["purchase_order"])
        self.invoice_b.purchase_order = self.order_b
        self.invoice_b.save(update_fields=["purchase_order"])

    def _user(self, username, branch, role):
        user = User.objects.create_user(
            username=username,
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=branch,
        )
        assign_role(user, role, self.company, branch)
        return user

    def _entry(self, branch, debit_code, credit_code, amount):
        post_journal(
            company=self.company,
            entry_date=DAY,
            description="قيد اختبار",
            lines=[
                {
                    "account": get_account(self.company, debit_code),
                    "debit": Decimal(amount),
                    "credit": Decimal("0"),
                },
                {
                    "account": get_account(self.company, credit_code),
                    "debit": Decimal("0"),
                    "credit": Decimal(amount),
                },
            ],
            created_by=self.admin,
            branch=branch,
        )

    def _invoice(self, number, branch, supplier, invoice_date, quantity):
        total = Decimal(quantity) * Decimal("100")
        invoice = PurchaseInvoice.objects.create(
            company=self.company,
            branch=branch,
            supplier=supplier,
            number=number,
            invoice_date=invoice_date,
            status=PurchaseInvoice.Status.POSTED,
            subtotal=total,
            total=total,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_cost=Decimal("100"),
            line_total=total,
        )
        return invoice

    def _order(self, number, branch, supplier, order_date, unit_cost):
        order = PurchaseOrder.objects.create(
            company=self.company,
            branch=branch,
            supplier=supplier,
            number=number,
            order_date=order_date,
            status=PurchaseOrder.Status.RECEIVED,
            subtotal=Decimal("1000"),
            total=Decimal("1000"),
        )
        PurchaseOrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=Decimal("10"),
            unit_cost=Decimal(unit_cost),
            line_total=Decimal("1000"),
        )
        return order

    def _get(self, user, path, **params):
        query = {"company": self.company.pk, "date_from": f"{YEAR}-05-01", "date_to": f"{YEAR}-07-01"}
        query.update(params)
        client = APIClient()
        client.force_authenticate(user=user)
        return client.get(f"/api/reports/{path}", query)

    def test_ratios_components_are_branch_scoped(self):
        resp = self._get(self.limited, "ratios/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["components"]["total_assets"]), Decimal("400.00"), resp.data["components"])
        resp = self._get(self.everything, "ratios/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["components"]["total_assets"]), Decimal("1300.00"), resp.data["components"])

    def test_analytical_expenses_are_branch_scoped(self):
        resp = self._get(self.limited, "analytical-expenses/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["grand_total"]), Decimal("300.00"), resp.data["grand_total"])
        resp = self._get(self.everything, "analytical-expenses/")
        self.assertEqual(Decimal(resp.data["grand_total"]), Decimal("1000.00"), resp.data["grand_total"])

    def test_purchase_by_supplier_is_branch_scoped(self):
        resp = self._get(self.limited, "purchase-by-supplier/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["grand_total"]), Decimal("1000.00"), resp.data["grand_total"])
        self.assertEqual({r["supplier_name"] for r in resp.data["rows"]}, {"مورّد أ"}, resp.data["rows"])
        resp = self._get(self.everything, "purchase-by-supplier/")
        self.assertEqual(Decimal(resp.data["grand_total"]), Decimal("3000.00"), resp.data["grand_total"])

    def test_purchase_by_product_is_branch_scoped(self):
        resp = self._get(self.limited, "purchase-by-product/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["grand_total"]), Decimal("1000.00"), resp.data["grand_total"])
        self.assertEqual(Decimal(resp.data["rows"][0]["quantity"]), Decimal("10"), resp.data["rows"])
        resp = self._get(self.everything, "purchase-by-product/")
        self.assertEqual(Decimal(resp.data["grand_total"]), Decimal("3000.00"), resp.data["grand_total"])

    def test_price_variance_uses_own_branch_prices_only(self):
        resp = self._get(self.limited, "purchase-price-variance/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["count"], 1, resp.data["rows"])
        self.assertEqual(resp.data["rows"][0]["order_number"], "PO-A", resp.data["rows"])
        self.assertEqual(Decimal(resp.data["rows"][0]["variance_percent"]), Decimal("20.00"), resp.data["rows"])
        resp = self._get(self.everything, "purchase-price-variance/")
        self.assertEqual(resp.data["count"], 2, resp.data["rows"])

    def test_on_time_delivery_is_branch_scoped(self):
        resp = self._get(self.limited, "purchase-on-time-delivery/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["order_count"], 1, resp.data["rows"])
        self.assertEqual(resp.data["rows"][0]["order_number"], "PO-A", resp.data["rows"])
        resp = self._get(self.everything, "purchase-on-time-delivery/")
        self.assertEqual(resp.data["order_count"], 2, resp.data["rows"])

    def test_top_suppliers_is_branch_scoped(self):
        resp = self._get(self.limited, "top-suppliers/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.data["grand_total"]), Decimal("1000.00"), resp.data["grand_total"])
        self.assertEqual({r["supplier_name"] for r in resp.data["rows"]}, {"مورّد أ"}, resp.data["rows"])
        resp = self._get(self.everything, "top-suppliers/")
        self.assertEqual(Decimal(resp.data["grand_total"]), Decimal("3000.00"), resp.data["grand_total"])
