"""حارس تسريب الشركات في مسارات كتابة السيارات — على مستوى الطلب الحقيقي.

كل مسار إدخال في `cartrade` كان بيقبل مفتاح كائن من شركة تانية (فاتورة،
عربية، عميل، حساب خزينة، مورد) لأن المسلسلات كانت `PrimaryKeyRelatedField`
باستعلام غير مضيَّق، والخدمة تفحص الشركة على مستندها لا على الطلب. النتيجة:
مستخدم «كل الفروع» في شركة أ ينشئ جدول أقساط أو مبادلة أو حجزًا في دفاتر
شركة ب.

الحل: `_CompanyScopedInputMixin` يضيّق كل مفتاح مرجعي إلى شركة الطلب،
**ويرفع AssertionError لو الـcontext ناقص** فلا رجوع صامت للسلوك القديم.

هذا الملف يثبت الأمرين لكل مسار: مفتاح شركة تانية يُرفض، ومفتاح شركته يمرّ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.parsers import JSONParser
from rest_framework.request import Request as DRFRequest
from rest_framework.test import APIClient, APIRequestFactory

from accounting.services import get_account, seed_default_chart
from cartrade import tests_cartrade as cartrade_base
from cartrade.serializers import (
    ConvertReservationSerializer,
    CreateInstallmentPlanSerializer,
    CreateTradeInSerializer,
    PayInstallmentSerializer,
    ReceiveSerializer,
    ReserveSerializer,
    SellSerializer,
)
from cartrade.services import create_vehicle, receive_vehicle_purchase, sell_vehicle
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_core_modules, activate_module
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import Product
from tax.models import TaxCode
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


def _company(name, username):
    company = create_company_with_setup(name=name, currency_code="EGP", country="EG")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_module(company, "cartrade")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    create_fiscal_year(company, 2026)
    customer = Customer.objects.create(company=company, name=f"عميل {name}")
    supplier = Supplier.objects.create(company=company, name=f"مورد {name}")
    product = Product.objects.create(
        company=company, name="شاحنة", sku=f"TRK-{username}", tracking_mode=Product.TrackingMode.SERIAL
    )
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
        amount=Decimal("2000000"),
        transaction_date=datetime.date(2026, 1, 1),
        description="تمويل",
        branch=branch,
    )
    tax = TaxCode.objects.create(company=company, code=f"VAT14-{username}", name="قيمة مضافة", rate=Decimal("14"))
    return {
        "company": company,
        "branch": branch,
        "user": user,
        "customer": customer,
        "supplier": supplier,
        "product": product,
        "cash": cash,
        "tax": tax,
    }


def _vehicle(ctx, chassis):
    vehicle = create_vehicle(
        company=ctx["company"],
        branch=ctx["branch"],
        product=ctx["product"],
        chassis_number=chassis,
        make="Mercedes",
        model_name="Actros",
        year=2020,
        user=ctx["user"],
    )
    receive_vehicle_purchase(
        vehicle,
        supplier=ctx["supplier"],
        purchase_date=datetime.date(2026, 1, 2),
        unit_cost=Decimal("400000"),
        user=ctx["user"],
    )
    return type(vehicle).objects.get(pk=vehicle.pk)


def _credit_sale(ctx, chassis="SALE-1"):
    vehicle = _vehicle(ctx, chassis)
    vehicle = sell_vehicle(
        vehicle,
        customer=ctx["customer"],
        sale_price=Decimal("600000"),
        sale_date=datetime.date(2026, 1, 5),
        payment_method="CREDIT",
        tax_code=ctx["tax"],
        user=ctx["user"],
    )
    invoice = vehicle.sale_invoice_line.invoice
    invoice.refresh_from_db()
    return vehicle, invoice


def _request(user, data):
    """طلب DRF حقيقي (مش Django خام) بمستخدم محدد — كما يبنيه DRF في الإنتاج."""
    raw = APIRequestFactory().post("/api/cartrade/x/", data, format="json")
    raw.user = user
    # بلا parsers صريحة، قراءة request.data (اللي company_from_request بيعملها)
    # ترمي UnsupportedMediaType خارج دورة الـview.
    request = DRFRequest(raw, parsers=[JSONParser()])
    # DRF يقرأ .user من _user قبل المصادقة — نضبطه صراحةً كما يفعل force_authenticate
    request._user = user
    return request


class CrossCompanyWriteGuardTests(TestCase):
    def setUp(self):
        cartrade_base.CartradeTests.setUp(self)
        activate_module(self.company, "cartrade")
        self.other = _company("شركة ب", "company-b")
        self.other_vehicle, self.other_invoice = _credit_sale(self.other, "B-SALE-1")
        self.my_vehicle = _vehicle(
            {
                "company": self.company,
                "branch": self.branch,
                "user": self.user,
                "supplier": self.supplier,
                "product": self.product,
            },
            "A-1",
        )

    def _assert_rejected(self, serializer_cls, data, field):
        serializer = serializer_cls(data=data, context={"request": _request(self.user, data)})
        self.assertFalse(serializer.is_valid(), f"{serializer_cls.__name__} قبل مفتاح شركة تانية")
        self.assertIn(field, serializer.errors)

    def _assert_accepted(self, serializer_cls, data):
        serializer = serializer_cls(data=data, context={"request": _request(self.user, data)})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_installment_plan_invoice_of_another_company_is_rejected(self):
        self._assert_rejected(
            CreateInstallmentPlanSerializer,
            {"invoice": self.other_invoice.pk, "installments_count": 6, "first_due_date": "2026-02-01"},
            "invoice",
        )

    def test_reservation_vehicle_of_another_company_is_rejected(self):
        self._assert_rejected(
            ReserveSerializer,
            {
                "vehicle": self.other_vehicle.pk,
                "customer": self.customer.pk,
                "deposit_amount": "10000",
                "reserved_until": "2026-03-01",
                "treasury_account": self.cash.pk,
            },
            "vehicle",
        )

    def test_sell_customer_of_another_company_is_rejected(self):
        self._assert_rejected(
            SellSerializer,
            {
                "customer": self.other["customer"].pk,
                "sale_price": "100000",
                "sale_date": "2026-01-05",
                "payment_method": "CREDIT",
            },
            "customer",
        )

    def test_receive_supplier_of_another_company_is_rejected(self):
        self._assert_rejected(
            ReceiveSerializer,
            {"supplier": self.other["supplier"].pk, "purchase_date": "2026-01-02", "unit_cost": "400000"},
            "supplier",
        )

    def test_pay_installment_treasury_of_another_company_is_rejected(self):
        self._assert_rejected(
            PayInstallmentSerializer,
            {"treasury_account": self.other["cash"].pk, "payment_date": "2026-02-05"},
            "treasury_account",
        )

    def test_trade_in_invoice_of_another_company_is_rejected(self):
        self._assert_rejected(
            CreateTradeInSerializer,
            {
                "sale_invoice": self.other_invoice.pk,
                "old_vehicle": self.other_vehicle.pk,
                "appraised_value": "400000",
                "trade_in_value": "400000",
                "appraisal_date": "2026-01-06",
            },
            "sale_invoice",
        )

    def test_convert_reservation_treasury_of_another_company_is_rejected(self):
        self._assert_rejected(
            ConvertReservationSerializer,
            {
                "sale_price": "100000",
                "sale_date": "2026-01-05",
                "payment_method": "CASH",
                "treasury_account": self.other["cash"].pk,
            },
            "treasury_account",
        )

    def test_same_company_keys_still_pass(self):
        self._assert_accepted(
            ReserveSerializer,
            {
                "vehicle": self.my_vehicle.pk,
                "customer": self.customer.pk,
                "deposit_amount": "10000",
                "reserved_until": "2026-03-01",
                "treasury_account": self.cash.pk,
            },
        )

    def test_serializer_without_context_fails_loudly(self):
        """بلا سياق: خطأ صريح لا رجوع صامت لاستعلام غير مضيَّق."""
        serializer = CreateInstallmentPlanSerializer(
            data={"invoice": self.other_invoice.pk, "installments_count": 6, "first_due_date": "2026-02-01"}
        )
        with self.assertRaisesMessage(AssertionError, "بلا سياق شركة"):
            serializer.is_valid()

    def test_api_creates_no_document_on_cross_company_key(self):
        """على مستوى الـAPI: ٤٠٠ ومفيش مستند في أي من الشركتين."""
        client = APIClient()
        client.force_authenticate(self.user)

        plan = client.post(
            "/api/cartrade/plans/",
            {"invoice": self.other_invoice.pk, "installments_count": 6, "first_due_date": "2026-02-01"},
            format="json",
        )
        reserve = client.post(
            "/api/cartrade/reservations/",
            {
                "vehicle": self.other_vehicle.pk,
                "customer": self.customer.pk,
                "deposit_amount": "10000",
                "reserved_until": "2026-03-01",
                "treasury_account": self.cash.pk,
            },
            format="json",
        )

        self.assertEqual(plan.status_code, 400, plan.content[:300])
        self.assertEqual(reserve.status_code, 400, reserve.content[:300])
        from cartrade.models import VehicleInstallmentPlan, VehicleReservation

        self.assertFalse(VehicleInstallmentPlan.objects.filter(invoice=self.other_invoice).exists())
        self.assertFalse(VehicleReservation.objects.filter(vehicle=self.other_vehicle).exists())
