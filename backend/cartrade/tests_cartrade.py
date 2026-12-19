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
    convert_reservation_to_sale,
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

    def test_convert_reservation_creates_invoice_and_links_it(self):
        """تحويل حجز فعّال لبيع: فاتورة بيع مرحّلة، رابط على الحجز، والعربية مباعة."""
        from .services import convert_reservation_to_sale

        v = self.vehicle("CH-CONV")
        r = reserve_vehicle(
            v,
            customer=self.customer,
            deposit_amount=Decimal("50000"),
            reserved_from=datetime.date(2026, 1, 3),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        self.assertEqual(r.reserved_from, datetime.date(2026, 1, 3))
        doc = convert_reservation_to_sale(
            r,
            sale_price=Decimal("600000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CASH",
            treasury_account=self.cash,
            tax_code=self.tax,
            user=self.user,
        )
        v.refresh_from_db()
        self.assertEqual(v.status, Vehicle.Status.SOLD)
        self.assertEqual(doc.status, VehicleReservation.Status.CONVERTED)
        self.assertIsNotNone(doc.sale_invoice_id)
        self.assertEqual(doc.sale_invoice.total, v.sale_invoice_line.invoice.total)
        with self.assertRaises(ValueError):
            convert_reservation_to_sale(
                doc,
                sale_price=Decimal("1"),
                sale_date=datetime.date(2026, 1, 6),
                payment_method="CASH",
                treasury_account=self.cash,
                user=self.user,
            )

    def test_cancel_vehicle_rules(self):
        """الإلغاء: مسموح لعربية غير مستلمة، ومرفوض للمباعة والمستلمة بفاتورة مرحّلة والمحجوزة."""
        from .services import cancel_vehicle

        v = self.vehicle("CH-CAN", receive=False)
        cancel_vehicle(v, user=self.user)
        v.refresh_from_db()
        self.assertEqual(v.status, Vehicle.Status.CANCELLED)
        with self.assertRaises(ValueError):
            cancel_vehicle(v, user=self.user)

        received = self.vehicle("CH-CAN2")
        with self.assertRaises(ValueError):
            cancel_vehicle(received, user=self.user)

        sold = self.vehicle("CH-CAN3")
        sell_vehicle(
            sold,
            customer=self.customer,
            sale_price=Decimal("600000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            user=self.user,
        )
        with self.assertRaises(ValueError):
            cancel_vehicle(sold, user=self.user)

        reserved = self.vehicle("CH-CAN4")
        reserve_vehicle(
            reserved,
            customer=self.customer,
            deposit_amount=Decimal("1000"),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        with self.assertRaises(ValueError):
            cancel_vehicle(reserved, user=self.user)

    def test_reservation_dates_must_be_ordered(self):
        """تاريخ نهاية الحجز قبل بدايته مرفوض برسالة عربية لا بخطأ خادم."""
        v = self.vehicle("CH-DATE")
        with self.assertRaises(ValueError):
            reserve_vehicle(
                v,
                customer=self.customer,
                deposit_amount=Decimal("1000"),
                reserved_from=datetime.date(2026, 2, 1),
                reserved_until=datetime.date(2026, 1, 20),
                treasury_account=self.cash,
                user=self.user,
            )

    def test_vehicle_serializer_exposes_active_reservation(self):
        """صف العربية يحمل حجزه الفعّال ليتحرر من نفس الشاشة."""
        from .serializers import VehicleSerializer

        v = self.vehicle("CH-ACT")
        self.assertIsNone(VehicleSerializer(v).data["active_reservation"])
        reservation = reserve_vehicle(
            v,
            customer=self.customer,
            deposit_amount=Decimal("5000"),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        data = VehicleSerializer(Vehicle.objects.prefetch_related("reservations__customer").get(pk=v.pk)).data
        self.assertEqual(data["active_reservation"]["id"], reservation.pk)
        self.assertEqual(data["active_reservation"]["customer_name"], "عميل")

    def test_deposit_posts_to_customer_advances_not_subcontractor_retention(self):
        """عربون العربية التزام للعميل: يُرحَّل على 2140 لا على 2300 «ضمان مقاولي الباطن».

        قبل الإصلاح كان القيد: 1000 النقدية مدين / 2300 دائن — أي عربون عميل
        على حساب وحدة المقاولات، فرصيد 2300 يبقى خليطًا بين موديولين.
        الاختبار يثبت أن 2300 لا يتغيّر من أي حركة عربية (حجز · رد · تحويل لبيع).
        """
        from django.db.models import Sum

        from accounting.models import ChartOfAccount, JournalLine

        def balance(code):
            account = ChartOfAccount.objects.filter(company=self.company, code=code).first()
            if account is None:
                return Decimal("0")
            total = JournalLine.objects.filter(account=account, entry__status="POSTED").aggregate(
                debit=Sum("debit"), credit=Sum("credit")
            )
            return (total["debit"] or Decimal("0")) - (total["credit"] or Decimal("0"))

        # حجز: العربون دائن على حساب دفعات العملاء، وصفر على حساب المقاولات.
        reserved = self.vehicle("CH-DEP1")
        reservation = reserve_vehicle(
            reserved,
            customer=self.customer,
            deposit_amount=Decimal("20000"),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        reservation.refresh_from_db()
        self.assertEqual(reservation.deposit_account.code, "2140")
        self.assertEqual(balance("2300"), Decimal("0.00"))
        self.assertEqual(balance("2140"), Decimal("-20000.00"))

        # رد العربون: يخرج من نفس الحساب الذي دخل عليه، والحسابان يعودان لصفر.
        cancel_reservation(reservation, user=self.user)
        self.assertEqual(balance("2300"), Decimal("0.00"))
        self.assertEqual(balance("2140"), Decimal("0.00"))

        # تحويل حجز لبيع: العربون يُطبَّق من 2140 على ذمة العميل، لا من 2300.
        sold = self.vehicle("CH-DEP2")
        second = reserve_vehicle(
            sold,
            customer=self.customer,
            deposit_amount=Decimal("30000"),
            reserved_until=datetime.date(2026, 1, 25),
            treasury_account=self.cash,
            user=self.user,
        )
        sell_vehicle(
            sold,
            customer=self.customer,
            sale_price=Decimal("600000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            user=self.user,
        )
        second.refresh_from_db()
        self.assertEqual(second.status, VehicleReservation.Status.CONVERTED)
        self.assertEqual(balance("2300"), Decimal("0.00"))
        self.assertEqual(balance("2140"), Decimal("0.00"))

    def test_deposit_account_must_be_inside_customer_advance_tree(self):
        """اختيار الشركة لحساب العربون محدود بشجرة 2140 — لا يُربط العربون بحساب مقاولات."""
        from django.core.exceptions import ValidationError

        vehicle = self.vehicle("CH-DEP3")
        with self.assertRaises(ValidationError):
            reserve_vehicle(
                vehicle,
                customer=self.customer,
                deposit_amount=Decimal("1000"),
                reserved_until=datetime.date(2026, 1, 20),
                treasury_account=self.cash,
                deposit_account=get_account(self.company, "2300"),
                user=self.user,
            )

    def test_vehicle_list_filters_status_and_search_on_server(self):
        """?status= و?search= يفلتران على الخادم لا في المتصفح."""
        from rest_framework.test import APIClient

        from modules.services import activate_module
        from permissions.services import assign_role as assign_role_again
        from permissions.services import seed_default_roles as seed_roles_again

        # موديول العربيات يُفعّل للشركة أولًا، وإلا فحارس الصلاحيات يرد 403.
        activate_module(self.company, "cartrade")
        roles = seed_roles_again(self.company)
        assign_role_again(self.user, roles["admin"], self.company, self.branch)
        self.user = User.objects.get(pk=self.user.pk)

        available = self.vehicle("CH-FLT-AVAIL")
        sold = self.vehicle("CH-FLT-SOLD2")
        sell_vehicle(
            sold,
            customer=self.customer,
            sale_price=Decimal("600000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CREDIT",
            user=self.user,
        )
        client = APIClient()
        client.force_authenticate(user=self.user)

        listed = client.get("/api/cartrade/vehicles/", {"status": "AVAILABLE"})
        self.assertEqual(listed.status_code, 200)
        rows = listed.json()
        rows = rows.get("results", rows) if isinstance(rows, dict) else rows
        self.assertEqual([row["chassis_number"] for row in rows], [available.chassis_number])

        searched = client.get("/api/cartrade/vehicles/", {"search": "SOLD2"})
        self.assertEqual(searched.status_code, 200)
        found = searched.json()
        found = found.get("results", found) if isinstance(found, dict) else found
        self.assertEqual([row["chassis_number"] for row in found], [sold.chassis_number])

        bad = client.get("/api/cartrade/vehicles/", {"status": "NOPE"})
        self.assertEqual(bad.status_code, 400)

    def test_active_reservation_serializes_empty_start_date_as_null(self):
        """تاريخ بداية فارغ يخرج null في الـJSON لا النص "None"."""
        from .serializers import VehicleSerializer

        vehicle = self.vehicle("CH-NULLDATE")
        reservation = reserve_vehicle(
            vehicle,
            customer=self.customer,
            deposit_amount=Decimal("1000"),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        VehicleReservation.objects.filter(pk=reservation.pk).update(reserved_from=None)
        data = VehicleSerializer(Vehicle.objects.prefetch_related("reservations__customer").get(pk=vehicle.pk)).data
        self.assertIsNone(data["active_reservation"]["reserved_from"])
        self.assertEqual(data["active_reservation"]["reserved_until"], "2026-01-20")


class CartradeRetailInvoiceGuardTests(TestCase):
    """بيع العربية من شاشة فاتورة البيع العادية: حارس الحجز وتطبيق العربون."""

    # نفس تهيئة اختبارات العربيات ومساعداتها بلا إعادة تشغيل تستاتها.
    setUp = CartradeTests.setUp
    vehicle = CartradeTests.vehicle

    def _invoice(self, customer, price="1000000"):
        from retail.models import InvoiceLineSerial, ProductSerial, SalesInvoice, SalesInvoiceLine
        from retail.services import post_sales_invoice

        serial = ProductSerial.objects.get(company=self.company, serial_number=self._chassis)
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            invoice_date=datetime.date(2026, 1, 6),
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
        )
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal(price),
            tax_rate=self.tax.rate,
            tax_code=self.tax,
        )
        InvoiceLineSerial.objects.create(invoice_line=line, serial=serial)
        return invoice, post_sales_invoice

    def _reserved_vehicle(self, deposit="200000"):
        v = self.vehicle(self._chassis)
        reserve_vehicle(
            v,
            customer=self.customer,
            deposit_amount=Decimal(deposit),
            reserved_from=datetime.date(2026, 1, 3),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        v.refresh_from_db()
        return v

    def test_retail_invoice_cannot_sell_a_vehicle_reserved_for_another_customer(self):
        self._chassis = "CH-GUARD1"
        v = self._reserved_vehicle()
        invoice, post = self._invoice(self.other_customer)

        with self.assertRaisesMessage(ValueError, "محجوزة لعميل آخر"):
            post(invoice, created_by=self.user)

        v.refresh_from_db()
        reservation = v.reservations.get()
        self.assertEqual(v.status, Vehicle.Status.RESERVED)
        self.assertEqual(reservation.status, VehicleReservation.Status.ACTIVE)
        self.assertIsNone(reservation.deposit_application_entry_id)

    def test_retail_invoice_for_the_reserving_customer_applies_the_deposit(self):
        from accounting.services import effective_journal_lines

        self._chassis = "CH-GUARD2"
        v = self._reserved_vehicle()
        invoice, post = self._invoice(self.customer)

        posted = post(invoice, created_by=self.user)

        v.refresh_from_db()
        reservation = v.reservations.get()
        self.assertEqual(posted.status, "POSTED")
        self.assertEqual(reservation.status, VehicleReservation.Status.CONVERTED)
        self.assertEqual(reservation.sale_invoice_id, posted.pk)
        self.assertIsNotNone(reservation.deposit_application_entry_id)
        self.assertEqual(v.status, Vehicle.Status.SOLD)
        self.assertEqual(v.sale_invoice_line_id, posted.lines.first().pk)
        advances = effective_journal_lines(self.company).filter(account__code="2140")
        debit = sum((line.debit for line in advances), Decimal("0"))
        credit = sum((line.credit for line in advances), Decimal("0"))
        self.assertEqual(debit, credit, "العربون لازم يتطبق على الفاتورة فيصفّر 2140")

    def test_retail_invoice_cannot_sell_an_already_sold_vehicle(self):
        self._chassis = "CH-GUARD3"
        v = self.vehicle(self._chassis)
        sell_vehicle(
            v,
            customer=self.customer,
            sale_price=Decimal("1000000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CASH",
            treasury_account=self.cash,
            tax_code=self.tax,
            user=self.user,
        )
        invoice, post = self._invoice(self.other_customer)

        with self.assertRaisesMessage(ValueError, "مباعة بالفعل"):
            post(invoice, created_by=self.user)

    def test_retail_invoice_sells_a_free_vehicle_and_marks_it_sold(self):
        self._chassis = "CH-GUARD4"
        v = self.vehicle(self._chassis)
        invoice, post = self._invoice(self.other_customer)

        posted = post(invoice, created_by=self.user)

        v.refresh_from_db()
        self.assertEqual(posted.status, "POSTED")
        self.assertEqual(v.status, Vehicle.Status.SOLD)
        self.assertEqual(v.sale_invoice_line.invoice_id, posted.pk)
        self.assertFalse(v.reservations.exists())

    def test_convert_path_applies_the_deposit_once(self):
        from accounting.services import effective_journal_lines

        self._chassis = "CH-GUARD5"
        v = self._reserved_vehicle()
        reservation = v.reservations.get()

        convert_reservation_to_sale(
            reservation,
            sale_price=Decimal("1000000"),
            sale_date=datetime.date(2026, 1, 5),
            payment_method="CASH",
            treasury_account=self.cash,
            tax_code=self.tax,
            user=self.user,
        )

        reservation.refresh_from_db()
        applications = effective_journal_lines(self.company).filter(entry__source_type="cartrade_reservation_apply")
        self.assertEqual(applications.count(), 2, "قيد تطبيق واحد فقط (مدين + دائن)")
        debit = sum((line.debit for line in applications), Decimal("0"))
        credit = sum((line.credit for line in applications), Decimal("0"))
        self.assertEqual(debit, credit)
        self.assertEqual(reservation.deposit_application_entry_id is not None, True)


class CartradeReviewFixesTests(TestCase):
    """مراجعة مستقلة: سقف العربون التراكمي، عكس البيع، الأقفال، مطابقة السيريال."""

    setUp = CartradeTests.setUp
    vehicle = CartradeTests.vehicle

    def _invoice_for(self, customer, vehicles, price="500000"):
        from retail.models import InvoiceLineSerial, ProductSerial, SalesInvoice, SalesInvoiceLine

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            invoice_date=datetime.date(2026, 1, 6),
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
        )
        for vehicle in vehicles:
            serial = ProductSerial.objects.get(company=self.company, serial_number=vehicle.chassis_number)
            line = SalesInvoiceLine.objects.create(
                invoice=invoice,
                product=self.product,
                quantity=Decimal("1"),
                unit_price=Decimal(price),
                tax_rate=self.tax.rate,
                tax_code=self.tax,
            )
            InvoiceLineSerial.objects.create(invoice_line=line, serial=serial)
        return invoice

    def _invoice_for_products(self, pairs, price="500000"):
        from retail.models import InvoiceLineSerial, ProductSerial, SalesInvoice, SalesInvoiceLine

        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date(2026, 1, 6),
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
        )
        for vehicle, product in pairs:
            serial = ProductSerial.objects.get(company=self.company, serial_number=vehicle.chassis_number)
            line = SalesInvoiceLine.objects.create(
                invoice=invoice,
                product=product,
                quantity=Decimal("1"),
                unit_price=Decimal(price),
                tax_rate=self.tax.rate,
                tax_code=self.tax,
            )
            InvoiceLineSerial.objects.create(invoice_line=line, serial=serial)
        return invoice

    def _reserve(self, chassis, deposit="200000"):
        vehicle = self.vehicle(chassis)
        reserve_vehicle(
            vehicle,
            customer=self.customer,
            deposit_amount=Decimal(deposit),
            reserved_from=datetime.date(2026, 1, 3),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        vehicle.refresh_from_db()
        return vehicle

    def _reserve_on_product(self, chassis, product, deposit="600000"):
        vehicle = create_vehicle(
            company=self.company,
            branch=self.branch,
            product=product,
            chassis_number=chassis,
            make="Mercedes",
            user=self.user,
        )
        receive_vehicle_purchase(
            vehicle,
            supplier=self.supplier,
            purchase_date=datetime.date(2026, 1, 2),
            unit_cost=Decimal("500000"),
            user=self.user,
        )
        vehicle = Vehicle.objects.get(pk=vehicle.pk)
        reserve_vehicle(
            vehicle,
            customer=self.customer,
            deposit_amount=Decimal(deposit),
            reserved_from=datetime.date(2026, 1, 3),
            reserved_until=datetime.date(2026, 1, 20),
            treasury_account=self.cash,
            user=self.user,
        )
        vehicle.refresh_from_db()
        return vehicle

    def test_deposit_cap_is_cumulative_across_the_invoice(self):
        """فاتورة فيها عربيتان: سقف العربون على إجمالي الفاتورة لا لكل عربية."""
        from retail.services import post_sales_invoice

        second_product = Product.objects.create(
            company=self.company, name="شاحنة ٢", sku="TRUCK2", tracking_mode=Product.TrackingMode.SERIAL
        )
        first = self._reserve_on_product("CH-CAP1", self.product)
        second = self._reserve_on_product("CH-CAP2", second_product)
        invoice = self._invoice_for_products([(first, self.product), (second, second_product)], price="500000")

        with self.assertRaisesMessage(ValueError, "إجمالي عربون الحجز أكبر من إجمالي البيع"):
            post_sales_invoice(invoice, created_by=self.user)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, Vehicle.Status.RESERVED)
        self.assertEqual(second.status, Vehicle.Status.RESERVED)
        self.assertFalse(
            VehicleReservation.objects.filter(deposit_application_entry__isnull=False).exists(),
            "ما ينفعش يطبّق عربون عربية ويسيب التانية",
        )

    def test_reversing_a_sale_invoice_restores_the_reservation(self):
        from accounting.services import effective_journal_lines
        from retail.services import post_sales_invoice, reverse_sales_invoice

        vehicle = self._reserve("CH-REV1")
        invoice = self._invoice_for(self.customer, [vehicle], price="1000000")
        posted = post_sales_invoice(invoice, created_by=self.user)
        vehicle.refresh_from_db()
        reservation = vehicle.reservations.get()
        self.assertEqual(vehicle.status, Vehicle.Status.SOLD)
        self.assertEqual(reservation.status, VehicleReservation.Status.CONVERTED)

        reverse_sales_invoice(posted, created_by=self.user, reason="اختبار عكس بيع عربية")

        vehicle.refresh_from_db()
        reservation.refresh_from_db()
        self.assertEqual(vehicle.status, Vehicle.Status.RESERVED)
        self.assertIsNone(vehicle.sale_invoice_line_id)
        self.assertEqual(reservation.status, VehicleReservation.Status.ACTIVE)
        self.assertIsNone(reservation.deposit_application_entry_id)
        self.assertIsNone(reservation.sale_invoice_id)
        advances = effective_journal_lines(self.company).filter(account__code="2140")
        debit = sum((line.debit for line in advances), Decimal("0"))
        credit = sum((line.credit for line in advances), Decimal("0"))
        self.assertEqual(credit - debit, Decimal("200000"), "بعد العكس يفضل قيد العربون الأصلي فقط")

    def test_second_invoice_for_the_same_vehicle_is_refused(self):
        """القفل والحارس: بيعتان لنفس العربية (حتى لنفس العميل) ما بيعدّوش."""
        from retail.services import post_sales_invoice

        vehicle = self._reserve("CH-LOCK")
        first = self._invoice_for(self.customer, [vehicle], price="1000000")
        post_sales_invoice(first, created_by=self.user)

        second = self._invoice_for(self.customer, [vehicle], price="1000000")
        with self.assertRaisesMessage(ValueError, "مباعة بالفعل"):
            post_sales_invoice(second, created_by=self.user)

    def test_vehicle_of_another_branch_is_refused(self):
        """عربية فرع من فاتورة فرع آخر: مرفوضة — حسابات الفرع تفضل مطابقة."""
        from core.models import Branch
        from retail.models import InvoiceLineSerial, ProductSerial, SalesInvoice, SalesInvoiceLine

        from .services import assert_vehicles_sellable_on_invoice

        vehicle = self._reserve("CH-BR")
        other_branch = Branch.objects.create(company=self.company, name="فرع تاني")
        invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=other_branch,
            customer=self.customer,
            invoice_date=datetime.date(2026, 1, 6),
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
        )
        serial = ProductSerial.objects.get(company=self.company, serial_number=vehicle.chassis_number)
        line = SalesInvoiceLine.objects.create(
            invoice=invoice,
            product=self.product,
            quantity=Decimal("1"),
            unit_price=Decimal("1000000"),
            tax_rate=self.tax.rate,
            tax_code=self.tax,
        )
        InvoiceLineSerial.objects.create(invoice_line=line, serial=serial)

        with self.assertRaisesMessage(ValueError, "فرع آخر"):
            assert_vehicles_sellable_on_invoice(invoice)


class CartradeSerialCostTests(TestCase):
    """تكلفة السيريال: طبقاته كلها، والشطب لا يتحمّل تكلفة عربية أخرى."""

    setUp = CartradeTests.setUp
    vehicle = CartradeTests.vehicle

    def _layers_for(self, vehicle, amounts):
        from retail.models import ProductSerial, StockCostLayer

        serial = ProductSerial.objects.get(company=self.company, serial_number=vehicle.chassis_number)
        for amount in amounts:
            StockCostLayer.objects.create(
                company=self.company,
                branch=self.branch,
                product=self.product,
                warehouse=None,
                quantity=Decimal("1"),
                unit_cost=Decimal(amount),
                serial=serial,
                source_type="purchase_invoice",
                source_id="T",
            )
        return serial

    def test_all_layers_of_one_serial_are_consumed(self):
        """سيريال بطبقتين (شراء + تكلفة واقعة): تُصرف الطبقتان معًا."""
        from retail.costing import consume_stock_detail
        from retail.models import ProductSerial, StockCostLayer

        vehicle = self.vehicle("CH-2LAY")
        # طبقة الشراء موجودة من الاستلام (CAR-1 يوسمها بالسيريال)، ونضيف
        # عليها طبقة التكلفة الواقعة لنفس الوحدة.
        self._layers_for(vehicle, ["20000"])
        serial = ProductSerial.objects.get(company=self.company, serial_number=vehicle.chassis_number)

        value, breakdown = consume_stock_detail(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            kind="SALE",
            source_type="test_serial_layers",
            source_id="T1",
            serials=[serial],
        )

        self.assertEqual(value, Decimal("520000.00"))
        self.assertEqual(
            StockCostLayer.objects.filter(serial=serial, quantity__gt=0).count(), 0, "طبقة فضلت على سيريال مباع"
        )
        self.assertEqual(len(breakdown), 2)

    def test_write_off_refuses_a_serial_without_its_own_cost_layer(self):
        """سيريال قديم بلا طبقة موسومة: لا يُشطب بتكلفة طبقة عربية أخرى."""
        from .services import write_off_damaged_vehicle

        vehicle = self.vehicle("CH-NOLAYER")
        from retail.models import ProductSerial, StockCostLayer

        serial = ProductSerial.objects.get(company=self.company, serial_number=vehicle.chassis_number)
        StockCostLayer.objects.filter(serial=serial).delete()

        with self.assertRaisesMessage(ValueError, "بلا طبقة تكلفة موسومة"):
            write_off_damaged_vehicle(vehicle, reason="تلف", user=self.user)

    def test_write_off_refuses_a_reserved_vehicle_without_active_reservation(self):
        """حالة «محجوزة» بلا حجز فعّال: لا شطب."""
        from .services import write_off_damaged_vehicle

        vehicle = self.vehicle("CH-RESNOSER")
        self._layers_for(vehicle, ["500000"])
        Vehicle.objects.filter(pk=vehicle.pk).update(status=Vehicle.Status.RESERVED)

        with self.assertRaisesMessage(ValueError, "محجوزة"):
            write_off_damaged_vehicle(vehicle, reason="تلف", user=self.user)

    def test_write_off_refuses_zero_cost(self):
        """قيمة صفر: الشطب بلا قيد يُخرج المخزون بلا خسارة مسجّلة."""
        from .services import write_off_damaged_vehicle

        vehicle = self.vehicle("CH-ZERO")
        from retail.models import ProductSerial, StockCostLayer

        serial = ProductSerial.objects.get(company=self.company, serial_number=vehicle.chassis_number)
        StockCostLayer.objects.filter(serial=serial).update(unit_cost=Decimal("0"))

        with self.assertRaisesMessage(ValueError, "صفر أو سالبة"):
            write_off_damaged_vehicle(vehicle, reason="تلف", user=self.user)
