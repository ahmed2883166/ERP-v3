"""بنود التقرير 10 و11 و12 و32 (تقرير 2026-12-22 على رأس a186f2c3).

- 10: مخزن افتراضي للفرع الثاني كان يُسقط تهيئة المخازن بخطأ قاعدة بيانات
  لأن قيد المخزن كان (company, code) وكود المخزن الافتراضي MAIN لكل فرع.
- 11: Stock.book_value كانت تنقص بقدر المصروفات المرسملة: التكاليف الإضافية
  ترفع طبقات التكلفة والقيد على حساب المخزون ولا تمسّ القيمة الدفترية.
  أرقام التقرير: مصروف مرسمل سنوي 4/8/12/16/20/24 ألفًا → فرق تراكمي
  4,000 / 12,000 / 24,000 / 40,000 / 60,000 / 84,000.
- 12: مرتجع شراء سيارة يخرجها من المخزون وسجل العربية يبقى AVAILABLE.
- 32: لا مسار لعكس شطب سيارة تالفة شُطبت بالخطأ.
"""

from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase

from accounting.services import effective_journal_lines
from core.models import Branch
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from retail.models import Product, ProductSerial, Stock

from .models import Vehicle
from .services import (
    mark_vehicles_returned_to_supplier,
    restore_vehicles_on_purchase_return_reversal,
    reverse_write_off_damaged_vehicle,
    write_off_damaged_vehicle,
)
from . import tests_car_write_off as _write_off_base

YEAR = 2026


def gl_balance(company, code):
    """رصيد حساب من القيود الفعّالة (الأصل + العكسي) — لا من POSTED وحدها."""
    lines = effective_journal_lines(company).filter(account__code=code)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return (debit - credit).quantize(Decimal("0.01"))


class DefaultWarehousePerBranchTests(TestCase):
    """بند 10: مخزن افتراضي لكل فرع بلا IntegrityError."""

    def setUp(self):
        from core.models import User

        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.main_branch = self.company.branches.filter(is_main=True).first()
        self.second_branch = Branch.objects.create(company=self.company, name="فرع طنطا")
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.main_branch
        )
        assign_role(self.user, roles["admin"], self.company, self.main_branch)

    def test_second_branch_gets_its_own_default_warehouse(self):
        from warehouses.services import ensure_default_warehouse, get_default_warehouse

        first = ensure_default_warehouse(self.company, self.main_branch)
        second = ensure_default_warehouse(self.company, self.second_branch)

        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(first.code, "MAIN")
        self.assertEqual(second.code, "MAIN")
        self.assertEqual(second.branch_id, self.second_branch.pk)
        self.assertTrue(second.is_default)
        # إعادة النداء لا تُنشئ مخزنًا ثانيًا لنفس الفرع.
        self.assertEqual(ensure_default_warehouse(self.company, self.second_branch).pk, second.pk)
        self.assertEqual(get_default_warehouse(self.company, self.second_branch).pk, second.pk)


class LandedCostBookValueTests(TestCase):
    """بند 11: القيمة الدفترية تتبع ما رُحّل على حساب المخزون."""

    def setUp(self):
        from core.models import User

        from procurement.services import _apply_landed_stock_value

        self._apply = _apply_landed_stock_value
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.product = Product.objects.create(company=self.company, name="سيارة", sku="CAR-BV")
        self.stock = Stock.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            book_value=Decimal("100000"),
        )
        self.doc = SimpleNamespace(company=self.company, branch=self.branch, total_amount=Decimal("0"))

    def _alloc(self, amount):
        return {
            "method": "FIFO",
            "unit_extra": Decimal(amount),
            "remaining_quantity": Decimal("1"),
            "consumed_quantity": Decimal("0"),
            "warehouse_id": None,
            "product": self.product,
            "allocated_amount": Decimal(amount),
        }

    def test_each_capitalized_expense_raises_book_value_and_reversal_undoes_it(self):
        # أرقام التقرير: 4 + 8 + 12 + 16 + 20 + 24 ألفًا = 84,000 تراكميًا.
        cumulative = Decimal("0")
        for year_amount in (4000, 8000, 12000, 16000, 20000, 24000):
            cumulative += Decimal(year_amount)
            self.doc.total_amount = Decimal(year_amount)
            self._apply(self.doc, [self._alloc(year_amount)])
            self.stock.refresh_from_db()
            self.assertEqual(self.stock.book_value, Decimal("100000") + cumulative)

        self.doc.total_amount = Decimal("24000")
        self._apply(self.doc, [self._alloc(24000)], reverse=True)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.book_value, Decimal("100000") + cumulative - Decimal("24000"))

    def test_standard_cost_does_not_touch_book_value(self):
        self.doc.total_amount = Decimal("5000")
        alloc = self._alloc(5000)
        alloc["method"] = "STD"
        self._apply(self.doc, [alloc])
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.book_value, Decimal("100000"))


class VehiclePurchaseReturnStatusTests(TestCase):
    """بند 12: مرتجع شراء سيارة يحوّل حالتها، وعكسه يرجّعها."""

    def setUp(self):
        from core.models import User

        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.product = Product.objects.create(
            company=self.company, name="تويوتا", sku="TOY-R", tracking_mode=Product.TrackingMode.SERIAL
        )
        self.vehicle = Vehicle.objects.create(
            company=self.company,
            branch=self.branch,
            product=self.product,
            chassis_number="CH-RET-1",
            make="تويوتا",
            status=Vehicle.Status.AVAILABLE,
        )

    def test_purchase_return_marks_the_vehicle_returned_and_reversal_restores_it(self):
        returned = mark_vehicles_returned_to_supplier(
            company=self.company, branch=self.branch, product=self.product, serial_numbers=["CH-RET-1"]
        )
        self.assertEqual(returned, [self.vehicle.pk])
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.status, Vehicle.Status.RETURNED)

        restored = restore_vehicles_on_purchase_return_reversal(
            company=self.company, product=self.product, serial_numbers=["CH-RET-1"]
        )
        self.assertEqual(restored, [self.vehicle.pk])
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.status, Vehicle.Status.AVAILABLE)


class ReverseVehicleWriteOffTests(_write_off_base.VehicleWriteOffTests):
    """بند 32: عكس شطب سيارة تالفة (نفس تهيئة شطب CAR-4)."""

    def test_reverse_write_off_restores_the_car_stock_and_the_ledger(self):

        damaged = self.receive("RV1", "240000")
        write_off_damaged_vehicle(damaged, reason="حادث", user=self.user)
        self.assertEqual(gl_balance(self.company, "5200"), Decimal("240000.00"))

        vehicle, value = reverse_write_off_damaged_vehicle(damaged, reason="شطب بالخطأ", user=self.user)

        self.assertEqual(value, Decimal("240000.00"))
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.status, Vehicle.Status.AVAILABLE)
        serial = ProductSerial.objects.get(company=self.company, serial_number="RV1")
        self.assertEqual(serial.status, ProductSerial.Status.AVAILABLE)
        self.assertEqual(gl_balance(self.company, "5200"), Decimal("0.00"))
        self.assertEqual(gl_balance(self.company, "1200"), Decimal("240000.00"))
        stock = Stock.objects.get(company=self.company, product=self.product)
        self.assertEqual(stock.quantity, Decimal("1.000"))
        self.assertEqual(stock.book_value, Decimal("240000.00"))

    def test_reverse_write_off_requires_a_reason(self):

        damaged = self.receive("RV2", "150000")
        write_off_damaged_vehicle(damaged, reason="حادث", user=self.user)
        with self.assertRaises(ValueError):
            reverse_write_off_damaged_vehicle(damaged, reason="   ", user=self.user)

    def test_reverse_write_off_refuses_a_car_that_is_not_written_off(self):

        car = self.receive("RV3", "120000")
        with self.assertRaises(ValueError):
            reverse_write_off_damaged_vehicle(car, reason="خطأ", user=self.user)
