"""شاشة أقساط السيارات — البند العالي ٥ من تقرير المراجعة العميقة 2026-12-26.

`GET /api/cartrade/installments/` كان ينهار 500
(FieldError: Cannot resolve keyword 'company') لأن `VehicleInstallmentViewSet`
يرث `Base` الذي يفلتر بـ`company` ثم `branch`، ونموذج `VehicleInstallment`
لا يحمل الحقلين: الشركة والفرع على الخطة (`plan__company` / `plan__branch`).
فلا قائمة أقساط في الشاشة ولا سداد قسط منها، رغم سلامة محرك التقسيط.

الاختبار يفتح القائمة، ويسدد قسطًا من نفس المسار الذي تستدعيه الشاشة،
ويتحقق أن العزل بالشركة والفرع يعمل عبر الخطة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from accounting.tests import make_company
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import Product
from tax.models import TaxCode
from treasury.services import post_treasury_transaction
from cartrade.models import VehicleInstallmentPlan
from cartrade.services import create_installment_plan, create_vehicle, receive_vehicle_purchase, sell_vehicle
from cartrade import services
from cartrade import tests_cartrade as cartrade_base
from cartrade.models import VehicleTradeIn
from core.models import Branch, User
from treasury.models import TreasuryAccount
from modules.services import activate_core_modules, activate_module


def _second_cartrade_company():
    """شركة سيارات كاملة (دليل، موديول، دور، فرع، عميل، صنف، خزينة، ضريبة)."""
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_module(company, "cartrade")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="cartrade-other", password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    create_fiscal_year(company, 2026)
    Customer.objects.create(company=company, name="عميل الشركة التانية")
    Product.objects.create(company=company, name="شاحنة", sku="TRUCK-OTHER", tracking_mode=Product.TrackingMode.SERIAL)
    cash = TreasuryAccount.objects.create(
        company=company,
        name="الصندوق",
        kind=TreasuryAccount.Kind.CASH,
        account=get_account(company, "1000"),
        branch=branch,
    )
    post_treasury_transaction(
        company=company,
        treasury_account=cash,
        kind="RECEIPT",
        amount=Decimal("1000000"),
        transaction_date=datetime.date(2026, 1, 1),
        description="تمويل",
        branch=branch,
    )
    TaxCode.objects.create(company=company, code="VAT14", name="قيمة مضافة", rate=Decimal("14"))
    return company, branch, user


def _vehicle_in(company, branch, user, chassis):
    product = Product.objects.get(company=company, sku="TRUCK-OTHER")
    supplier = Supplier.objects.create(company=company, name="مورد الشركة التانية")
    vehicle = create_vehicle(
        company=company,
        branch=branch,
        product=product,
        chassis_number=chassis,
        make="Mercedes",
        model_name="Actros",
        year=2020,
        user=user,
    )
    receive_vehicle_purchase(
        vehicle,
        supplier=supplier,
        purchase_date=datetime.date(2026, 1, 2),
        unit_cost=Decimal("400000"),
        user=user,
    )
    return type(vehicle).objects.get(pk=vehicle.pk)


class InstallmentScreenTests(TestCase):
    vehicle = cartrade_base.CartradeTests.vehicle

    def setUp(self):
        cartrade_base.CartradeTests.setUp(self)
        # موديول السيارات غير مفعّل في CartradeTests (نواة فقط)، وحارس
        # الموديول يرد 403 قبل أي فلترة.
        activate_module(self.company, "cartrade")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _plan(self, chassis="INST-SCR-1", price="600000", **kwargs):
        v = self.vehicle(chassis)
        v = sell_vehicle(
            v,
            customer=self.customer,
            sale_price=Decimal(price),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            tax_code=self.tax,
            user=self.user,
        )
        invoice = v.sale_invoice_line.invoice
        invoice.refresh_from_db()
        params = {"installments_count": 6, "first_due_date": datetime.date(2026, 2, 1)}
        params.update(kwargs)
        plan = create_installment_plan(invoice, user=self.user, **params)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        return plan

    def test_list_returns_installments_instead_of_500(self):
        plan = self._plan()

        res = self.client.get("/api/cartrade/installments/")

        self.assertEqual(res.status_code, 200, res.content[:500])
        body = res.json()
        rows = body["results"]
        self.assertEqual(body["count"], 6)
        self.assertEqual({row["plan"] for row in rows}, {plan.pk})
        self.assertEqual(rows[0]["customer_name"], self.customer.name)
        self.assertEqual(rows[0]["plan_number"], plan.display_number)
        # المتبقي معروض للشاشة (عمود السداد) = كامل القسط قبل السداد
        self.assertEqual(Decimal(rows[0]["remaining_amount"]), Decimal(rows[0]["amount"]))

    def test_pay_installment_from_the_screen_path(self):
        plan = self._plan(chassis="INST-SCR-2", finance_charge=Decimal("60000"), interest_method="FLAT")
        first = plan.installments.order_by("sequence").first()

        res = self.client.post(
            f"/api/cartrade/installments/{first.pk}/pay/",
            {
                "treasury_account": self.cash.pk,
                "payment_date": "2026-02-05",
                "amount": str(first.amount),
            },
            format="json",
        )

        self.assertEqual(res.status_code, 201, res.content[:500])
        body = res.json()
        self.assertEqual(body["status"], "PAID")
        self.assertTrue(body["receipt_number"])
        # القائمة بعد السداد تعكس الحالة، فالشاشة تُحدَّث من نفس المسار
        rows = {row["id"]: row for row in self.client.get("/api/cartrade/installments/").json()["results"]}
        self.assertEqual(rows[first.pk]["status"], "PAID")
        self.assertEqual(Decimal(rows[first.pk]["remaining_amount"]), Decimal("0"))

    def test_pay_rejects_treasury_account_of_another_branch(self):
        """سداد القسط يُقبض في خزينة فرع الجدول: خزينة فرع آخر تُرفض.

        مسار الأصل يمرّ بإيصال عميل فيه حارس فرع، لكن الفائدة وحدها تُرحَّل
        بحركة خزينة مباشرة بلا حارس، فسداد فائدة قسط من خزينة فرع آخر كان
        يمرّ ويضع النقد في خزينة فرع غير فرع الجدول.
        """
        plan = self._plan(chassis="INST-SCR-7", finance_charge=Decimal("60000"), interest_method="FLAT")
        first = plan.installments.order_by("sequence").first()
        other_branch = Branch.objects.create(company=self.company, name="فرع الخزينة")
        other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق فرع آخر",
            kind=TreasuryAccount.Kind.CASH,
            account=self.cash.account,
            branch=other_branch,
        )

        res = self.client.post(
            f"/api/cartrade/installments/{first.pk}/pay/",
            {
                "treasury_account": other_cash.pk,
                "payment_date": "2026-02-05",
                "amount": str(first.interest_amount),
            },
            format="json",
        )

        self.assertEqual(res.status_code, 400, res.content[:400])
        first.refresh_from_db()
        self.assertEqual(first.status, "PENDING")
        self.assertEqual(first.paid_interest, Decimal("0"))

    def test_plan_cannot_be_built_on_another_company_invoice(self):
        """مفتاح فاتورة شركة أخرى يُرفض عند التحقق لا يُنشئ جدولًا في دفاترها."""
        other_company, other_branch, other_user = _second_cartrade_company()
        other_vehicle = _vehicle_in(other_company, other_branch, other_user, "OTHER-CO-1")
        other_vehicle = sell_vehicle(
            other_vehicle,
            customer=Customer.objects.get(company=other_company, name="عميل الشركة التانية"),
            sale_price=Decimal("500000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            user=other_user,
        )
        other_invoice = other_vehicle.sale_invoice_line.invoice
        other_invoice.refresh_from_db()

        res = self.client.post(
            "/api/cartrade/plans/",
            {"invoice": other_invoice.pk, "installments_count": 6, "first_due_date": "2026-02-01"},
            format="json",
        )

        self.assertEqual(res.status_code, 400, res.content[:400])
        self.assertFalse(VehicleInstallmentPlan.objects.filter(invoice=other_invoice).exists())

    def test_reserve_rejects_treasury_account_of_another_branch(self):
        """عربون الحجز يُقبض في خزينة فرع العربية — لا فرع آخر."""
        vehicle = self.vehicle("INST-SCR-8")
        other_branch = Branch.objects.create(company=self.company, name="فرع العربون")
        other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق فرع العربون",
            kind=TreasuryAccount.Kind.CASH,
            account=self.cash.account,
            branch=other_branch,
        )

        with self.assertRaisesMessage(ValueError, "في فرع آخر"):
            services.reserve_vehicle(
                vehicle,
                customer=self.customer,
                deposit_amount=Decimal("10000"),
                reserved_until=datetime.date(2026, 3, 1),
                treasury_account=other_cash,
                user=self.user,
            )
        self.assertEqual(vehicle.reservations.count(), 0)

    def test_trade_in_lien_rejects_treasury_account_of_another_branch(self):
        """سداد تمويل العربية القديمة من خزينة فرع فاتورة البيع."""
        new_vehicle = self.vehicle("INST-SCR-9")
        sold = sell_vehicle(
            new_vehicle,
            customer=self.customer,
            sale_price=Decimal("600000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            tax_code=self.tax,
            user=self.user,
        )
        invoice = sold.sale_invoice_line.invoice
        invoice.refresh_from_db()
        old_vehicle = self.vehicle("INST-SCR-10", receive=False)
        other_branch = Branch.objects.create(company=self.company, name="فرع المبادلة")
        other_cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق فرع المبادلة",
            kind=TreasuryAccount.Kind.CASH,
            account=self.cash.account,
            branch=other_branch,
        )

        with self.assertRaisesMessage(ValueError, "في فرع آخر"):
            services.create_trade_in(
                invoice,
                old_vehicle=old_vehicle,
                appraised_value=Decimal("400000"),
                trade_in_value=Decimal("400000"),
                appraisal_date=datetime.date(2026, 1, 6),
                lien_amount=Decimal("200000"),
                lien_holder="بنك القاهرة",
                treasury_account=other_cash,
                user=self.user,
            )
        self.assertEqual(VehicleTradeIn.objects.count(), 0)

    def test_aging_report_is_routed(self):
        """تقرير أعمار الأقساط: الزخرفة كانت على `_as_of` فضاع المسار (404)."""
        plan = self._plan(chassis="INST-SCR-5")
        expected = sum((row.amount for row in plan.installments.all()), Decimal("0"))

        res = self.client.get("/api/cartrade/installments/aging/")

        self.assertEqual(res.status_code, 200, res.content[:500])
        body = res.json()
        self.assertEqual(set(body["buckets"]), {"current", "1_30", "31_60", "61_90", "over_90"})
        self.assertEqual(Decimal(body["total"]), expected)
        self.assertEqual(len(body["rows"]), 6)
        self.assertEqual({row["customer_name"] for row in body["rows"]}, {self.customer.name})
        # المعرّف المساعد لا يُنشر كمسار
        self.assertEqual(self.client.get("/api/cartrade/installments/_as_of/").status_code, 404)

    def test_due_and_overdue_reports_answer(self):
        plan = self._plan(chassis="INST-SCR-6")
        expected = sum((row.amount for row in plan.installments.all()), Decimal("0"))

        due = self.client.get("/api/cartrade/installments/due/", {"days": 400})
        overdue = self.client.get("/api/cartrade/installments/overdue/")

        self.assertEqual(due.status_code, 200, due.content[:300])
        self.assertEqual(overdue.status_code, 200, overdue.content[:300])
        self.assertEqual(Decimal(due.json()["total"]), expected)
        self.assertEqual(Decimal(overdue.json()["total"]), expected)

    def test_other_company_sees_no_installments(self):
        plan = self._plan(chassis="INST-SCR-3")
        other_company, other_user = make_company(username="other-admin")
        activate_module(other_company, "cartrade")
        client = APIClient()
        client.force_authenticate(other_user)

        res = client.get("/api/cartrade/installments/")

        self.assertEqual(res.status_code, 200, res.content[:500])
        self.assertEqual(res.json()["count"], 0)
        self.assertEqual(res.json()["results"], [])
        # والتفاصيل/السداد لا يصلان إلى قسط شركة أخرى
        first = plan.installments.order_by("sequence").first()
        self.assertEqual(client.get(f"/api/cartrade/installments/{first.pk}/").status_code, 404)
        # الرفض قد يقع على المسلسل (حساب الخزينة من شركة أخرى = 400) أو على
        # get_object (404) — المهم ألا يمرّ السداد.
        self.assertIn(
            client.post(
                f"/api/cartrade/installments/{first.pk}/pay/",
                {"treasury_account": self.cash.pk, "payment_date": "2026-02-05"},
                format="json",
            ).status_code,
            (400, 404),
        )

    def test_installments_filtered_by_active_branch(self):
        plan = self._plan(chassis="INST-SCR-4")
        second_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")

        other_branch = self.client.get("/api/cartrade/installments/", {"branch": second_branch.pk})
        own_branch = self.client.get("/api/cartrade/installments/", {"branch": self.branch.pk})

        self.assertEqual(other_branch.status_code, 200, other_branch.content[:500])
        self.assertEqual(other_branch.json()["count"], 0)
        self.assertEqual(other_branch.json()["results"], [])
        self.assertEqual(own_branch.status_code, 200, own_branch.content[:500])
        self.assertEqual(own_branch.json()["count"], 6)
        self.assertTrue(VehicleInstallmentPlan.objects.filter(pk=plan.pk, branch=self.branch).exists())
