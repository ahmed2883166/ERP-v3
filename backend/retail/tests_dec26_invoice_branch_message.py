"""فاتورة فرع آخر: 404 برسالة تقول أي فرع، لا «No SalesInvoice matches the given query»."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, SalesInvoice, SalesInvoiceLine


class InvoiceBranchMessageTests(TestCase):
    def test_detail_of_other_branch_names_the_branch(self):
        company = create_company_with_setup(name="شركة رسالة الفرع")
        activate_core_modules(company)
        activate_activity(company, "retail")
        roles = seed_default_roles(company)
        main_branch = company.branches.filter(is_main=True).first()
        other = company.branches.create(name="فرع العبور")
        user = User.objects.create_user(
            username="inv-branch", password="pass12345", role=User.Role.ADMIN, company=company, branch=main_branch
        )
        assign_role(user, roles["admin"], company, main_branch)
        customer = Customer.objects.create(company=company, name="عميل")
        product = Product.objects.create(company=company, name="صنف", sku="BR-1", sale_price=Decimal("100"))
        invoice = SalesInvoice.objects.create(
            company=company,
            branch=other,
            customer=customer,
            number="INV-BR-1",
            invoice_date=datetime.date.today(),
        )
        SalesInvoiceLine.objects.create(
            invoice=invoice, product=product, quantity=Decimal("1"), unit_price=Decimal("100")
        )
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.get(f"/api/retail/invoices/{invoice.pk}/", HTTP_X_BRANCH=str(main_branch.pk))
        print("STATUS:", resp.status_code)
        body = resp.json()
        print("BODY:", body)
        self.assertEqual(resp.status_code, 404)
        text = str(body.get("detail") or body)
        self.assertIn("فرع العبور", text)
        self.assertNotIn("matches the given query", text)
