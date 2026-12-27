"""ه١٤ — جرد ومعاينة دمج شريكين (قراءة فقط، بلا أي كتابة).

الجرد آلي من سجل تطبيقات Django (مش قائمة يدوية): أي علاقة جديدة على
العميل/المورّد تدخل تلقائيًا. المعاينة تعطي عدد المستندات التي ستنتقل،
عوائق المستندات المفتوحة، والرصيد قبل وبعد.
"""

import datetime
import json
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.services import (
    create_customer_with_opening,
    create_supplier_with_opening,
    partner_merge_preview,
    partner_relations,
)
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_opening_stock, post_sales_invoice


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first() or company.branches.first()
    user = User.objects.create_user(
        username="admin", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class PartnerMergeInventoryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.source = create_customer_with_opening(
            company=self.company, name="عميل مكرر", opening_balance=Decimal("1000")
        )
        self.target = create_customer_with_opening(
            company=self.company, name="العميل الأساسي", opening_balance=Decimal("2000")
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف دمج",
            sku="MRG-1",
            purchase_price=Decimal("10"),
            sale_price=Decimal("20"),
        )
        create_opening_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("20"),
            unit_cost=Decimal("10"),
            opening_date=datetime.date(2026, 12, 1),
            created_by=self.user,
        )

    def _invoice(self, customer, quantity="2", status="posted"):
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            invoice_date=datetime.date(2026, 12, 20),
            number=f"INV-{customer.pk}-{quantity}-{SalesInvoice.objects.count()}",
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal(quantity),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        if status == "posted":
            post_sales_invoice(invoice, created_by=self.user)
        return invoice

    def test_inventory_is_discovered_from_the_app_registry(self):
        relations = partner_relations()
        labels = {f"{model._meta.label}.{field}" for model, field in relations}

        # علاقات معروفة من تطبيقات مختلفة موجودة في الجرد بلا قائمة يدوية.
        self.assertIn("retail.SalesInvoice.customer", labels)
        self.assertIn("purchasing.PurchaseInvoice.supplier", labels)
        self.assertIn("cheques.Cheque.customer", labels)

    def test_preview_counts_documents_and_sums_balances(self):
        self._invoice(self.source)
        self._invoice(self.source)

        preview = partner_merge_preview(self.source, self.target)
        print("MERGE_PREVIEW", json.dumps(preview, ensure_ascii=False, default=str))

        self.assertGreaterEqual(preview["documents_to_move"], 2)
        invoice_row = next(row for row in preview["source_inventory"] if row["model"].endswith("SalesInvoice"))
        self.assertEqual(invoice_row["count"], 2)
        self.assertEqual(invoice_row["statuses"].get("POSTED"), 2)
        # الرصيد بعد = مجموع الرصيدين.
        self.assertEqual(
            Decimal(preview["balance_after"]),
            Decimal(preview["source"]["balance"]) + Decimal(preview["target"]["balance"]),
        )
        self.assertTrue(preview["can_merge"])

    def test_open_documents_block_the_merge(self):
        self._invoice(self.source, status="draft")

        preview = partner_merge_preview(self.source, self.target)

        self.assertFalse(preview["can_merge"])
        self.assertTrue(any(row["model"].endswith("SalesInvoice") for row in preview["blockers"]))

    def test_preview_is_read_only(self):
        self._invoice(self.source)
        before = (SalesInvoice.objects.filter(customer=self.source).count(), self.source.name)

        partner_merge_preview(self.source, self.target)

        self.assertEqual((SalesInvoice.objects.filter(customer=self.source).count(), self.source.name), before)

    def test_api_preview_and_cross_type_refusal(self):
        supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=Decimal("0"))
        ok = self.client.get(f"/api/partners/customers/{self.source.pk}/merge-preview/?into={self.target.pk}")
        self.assertEqual(ok.status_code, 200, ok.data)
        self.assertIn("documents_to_move", ok.data)

        wrong_type = self.client.get(f"/api/partners/customers/{self.source.pk}/merge-preview/?into={supplier.pk}")
        self.assertEqual(wrong_type.status_code, 404)
