import datetime
from decimal import Decimal
from django.db import IntegrityError, transaction
from django.test import TestCase
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from retail.models import Product
from tax.models import TaxCode
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction
from .models import Vehicle, VehicleReservation
from .services import (
    add_vehicle_expense,
    cancel_reservation,
    create_vehicle,
    receive_vehicle_purchase,
    reserve_vehicle,
    reverse_vehicle_expense,
    reverse_vehicle_sale,
    sell_vehicle,
    vehicle_profitability,
)


class CartradeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.supplier = Supplier.objects.create(company=self.company, name="مورد")
        self.customer = Customer.objects.create(company=self.company, name="عميل")
        self.other_customer = Customer.objects.create(company=self.company, name="عميل آخر")
        self.product = Product.objects.create(
            company=self.company, name="شاحنة", sku="TRUCK", tracking_mode=Product.TrackingMode.SERIAL
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("1000000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
            branch=self.branch,
        )
        self.tax = TaxCode.objects.create(company=self.company, code="VAT14", name="قيمة مضافة", rate=Decimal("14"))

    def vehicle(self, chassis="CH1", receive=True):
        v = create_vehicle(
            company=self.company,
            branch=self.branch,
            product=self.product,
            chassis_number=chassis,
            make="Mercedes",
            model_name="Actros",
            year=2020,
            user=self.user,
        )
        if receive:
            receive_vehicle_purchase(
                v,
                supplier=self.supplier,
                purchase_date=datetime.date(2026, 1, 2),
                unit_cost=Decimal("500000"),
                user=self.user,
            )
        return Vehicle.objects.get(pk=v.pk)

    def test_non_serial_and_duplicate_chassis_rejected(self):
        plain = Product.objects.create(company=self.company, name="عادي", sku="PLAIN")
        with self.assertRaises(ValueError):
            create_vehicle(company=self.company, branch=self.branch, product=plain, chassis_number="X", make="M")
        self.vehicle("DUP", receive=False)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Vehicle.objects.create(
                    company=self.company, branch=self.branch, product=self.product, chassis_number="DUP", make="M"
                )

    def test_expense_requires_purchase_and_profitability(self):
        v = self.vehicle("CH2", receive=False)
        with self.assertRaises(ValueError):
            add_vehicle_expense(
                v,
                kind="TRANSPORT",
                amount=Decimal("1000"),
                expense_date=datetime.date(2026, 1, 3),
                supplier=self.supplier,
                user=self.user,
            )
        receive_vehicle_purchase(
            v,
            supplier=self.supplier,
            purchase_date=datetime.date(2026, 1, 2),
            unit_cost=Decimal("500000"),
            user=self.user,
        )
        v.refresh_from_db()
        e = add_vehicle_expense(
            v,
            kind="TRANSPORT",
            amount=Decimal("20000"),
            expense_date=datetime.date(2026, 1, 3),
            supplier=self.supplier,
            user=self.user,
        )
        v.refresh_from_db()
        self.assertEqual(v.total_cost, Decimal("520000.00"))
        reverse_vehicle_expense(e, user=self.user)
        v.refresh_from_db()
        self.assertEqual(v.total_cost, Decimal("500000.00"))
        e2 = add_vehicle_expense(
            v,
            kind="REPAIR",
            amount=Decimal("10000"),
            expense_date=datetime.date(2026, 1, 4),
            supplier=self.supplier,
            user=self.user,
        )
        sell_vehicle(
            v,
            customer=self.customer,
            sale_price=Decimal("600000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            tax_code=self.tax,
            user=self.user,
        )
        v.refresh_from_db()
        row = vehicle_profitability(self.company)[0]
        self.assertEqual(row["profit"], "90000.00")
        self.assertEqual(v.sale_invoice_line.tax_rate, Decimal("14.00"))
        with self.assertRaises(ValueError):
            add_vehicle_expense(
                v,
                kind="OTHER",
                amount=Decimal("1"),
                expense_date=datetime.date(2026, 1, 6),
                supplier=self.supplier,
                user=self.user,
            )
        with self.assertRaises(ValueError):
            reverse_vehicle_expense(e2, user=self.user)
        with self.assertRaises(ValueError):
            sell_vehicle(
                v,
                customer=self.customer,
                sale_price=Decimal("1"),
                sale_date=datetime.date(2026, 1, 6),
                payment_method="CREDIT",
                user=self.user,
            )

    def test_reservation_blocks_other_customer_and_converts(self):
        v = self.vehicle("CH3")
        r = reserve_vehicle(
            v,
            customer=self.customer,
            deposit_amount=Decimal("50000"),
            reserved_until=datetime.date(2026, 1, 10),
            treasury_account=self.cash,
            user=self.user,
        )
        with self.assertRaises(ValueError):
            sell_vehicle(
                v,
                customer=self.other_customer,
                sale_price=Decimal("600000"),
                sale_date=datetime.date(2026, 1, 5),
                payment_method="CREDIT",
                user=self.user,
            )
        sell_vehicle(
            v,
            customer=self.customer,
            sale_price=Decimal("600000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            user=self.user,
        )
        r.refresh_from_db()
        self.assertEqual(r.status, VehicleReservation.Status.CONVERTED)
        reverse_vehicle_sale(v, user=self.user)
        v.refresh_from_db()
        r.refresh_from_db()
        self.assertEqual(v.status, Vehicle.Status.RESERVED)
        self.assertEqual(r.status, VehicleReservation.Status.ACTIVE)
        cancel_reservation(r, user=self.user)
        v.refresh_from_db()
        self.assertEqual(v.status, Vehicle.Status.AVAILABLE)

    def test_expense_numbering_date_order(self):
        v = self.vehicle("CH4")
        add_vehicle_expense(
            v,
            kind="OTHER",
            amount=Decimal("100"),
            expense_date=datetime.date(2026, 1, 10),
            supplier=self.supplier,
            user=self.user,
        )
        with self.assertRaises(ValueError):
            add_vehicle_expense(
                v,
                kind="OTHER",
                amount=Decimal("100"),
                expense_date=datetime.date(2026, 1, 9),
                supplier=self.supplier,
                user=self.user,
            )

    def test_reservation_counter_increments(self):
        """عدّاد الحجز بيتعمل وبيتزوّد: حجزين متتاليين → رقمين مختلفين وغير فاضيين."""
        v1 = self.vehicle("CH-CNT-1", receive=True)
        v2 = self.vehicle("CH-CNT-2", receive=True)
        r1 = reserve_vehicle(
            v1,
            customer=self.customer,
            deposit_amount=Decimal("1000"),
            reserved_until=datetime.date(2026, 1, 10),
            treasury_account=self.cash,
            user=self.user,
        )
        cancel_reservation(r1, user=self.user)
        r2 = reserve_vehicle(
            v2,
            customer=self.customer,
            deposit_amount=Decimal("1000"),
            reserved_until=datetime.date(2026, 1, 11),
            treasury_account=self.cash,
            user=self.user,
        )
        r1.refresh_from_db()
        r2.refresh_from_db()
        self.assertTrue(r1.number)
        self.assertTrue(r2.number)
        self.assertNotEqual(r1.number, r2.number)

    def test_lists_expose_names_not_ids(self):
        """قوائم المصاريف والحجوزات تعرض اسم العميل ورمز العربية بدل المعرّف الرقمي."""
        from .serializers import VehicleExpenseSerializer, VehicleReservationSerializer

        v = self.vehicle("CH9")
        expense = add_vehicle_expense(
            v,
            kind="TRANSPORT",
            amount=Decimal("1000"),
            expense_date=datetime.date(2026, 1, 5),
            user=self.user,
        )
        reservation = reserve_vehicle(
            v,
            customer=self.customer,
            deposit_amount=Decimal("5000"),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        expense_data = VehicleExpenseSerializer(expense).data
        self.assertEqual(expense_data["vehicle_code"], "CH9")
        self.assertEqual(expense_data["vehicle_label"], "Mercedes Actros")
        reservation_data = VehicleReservationSerializer(reservation).data
        self.assertEqual(reservation_data["customer_name"], "عميل")
        self.assertEqual(reservation_data["vehicle_code"], "CH9")
