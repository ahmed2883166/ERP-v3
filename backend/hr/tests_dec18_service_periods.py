"""فترات الخدمة المتعددة — دفعة أ: الموديل والهجرة وتكافؤ الأرقام.

الهجرة تنشئ فترة واحدة لكل موظف موجود = [تاريخ التعيين، نهاية الخدمة أو
مفتوحة]. تستات التكافؤ هنا تثبت أن أي رقم محسوب لم يتحرك بعد الهجرة:
سنوات الخدمة، بدل نهاية الخدمة، رصيد الإجازة، وبنود المسيّر — تُقاس قبل
إنشاء الفترة وبعدها على نفس الموظف، أو بين موظفين متطابقين أحدهما له فترة.

القرارات: الفجوة **تكسر** الأقدمية افتراضيًا، و`continuous_with_previous`
استثناء يدوي صريح — النظام يسجّل ولا يحكم.

وفي نفس الدفعة: تصحيحان صغيران من المراجعة — سنة الهجرة بـ`localdate`،
وتقييم عمل الجُمَع لكل سنة على حِدة في حساب الترحيل.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext

from hr.models import EmployeeServicePeriod, LeaveRequest, LeavePolicy
from hr.services import (
    _friday_worked_dates,
    _service_years,
    employee_service_spans,
    end_of_service_amount,
    friday_works_on,
    leave_balance,
    leave_policy_for,
    service_years_total,
)
from hr.tests import HrTestBase


class ServicePeriodEquivalenceTests(HrTestBase):
    """موظف بفترة واحدة = نفس أرقام اليوم بالحرف."""

    def test_single_period_keeps_years_and_eos_identical(self):
        employee = self._employee(code="E-SP1", basic="30000", hire="2020-03-15")
        as_of = datetime.date(2027, 3, 15)
        years_before = service_years_total(employee, as_of)
        eos_before = end_of_service_amount(employee, end_date=as_of, reason="resignation")

        EmployeeServicePeriod.objects.create(employee=employee, start_date=datetime.date(2020, 3, 15))

        self.assertEqual(service_years_total(employee, as_of), years_before)
        self.assertEqual(end_of_service_amount(employee, end_date=as_of, reason="resignation"), eos_before)
        # والرقم نفسه هو حساب تاريخ التعيين وحده.
        self.assertEqual(years_before, _service_years(datetime.date(2020, 3, 15), as_of))

    def test_closed_period_keeps_the_end_of_service_amount_identical(self):
        employee = self._employee(code="E-SP2", basic="30000", hire="2019-01-01")
        employee.termination_date = datetime.date(2027, 6, 30)
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=("termination_date", "employment_status"))
        end = datetime.date(2027, 6, 30)
        eos_before = end_of_service_amount(employee, end_date=end, reason="resignation")

        EmployeeServicePeriod.objects.create(
            employee=employee,
            start_date=datetime.date(2019, 1, 1),
            end_date=end,
            end_reason=EmployeeServicePeriod.EndReason.RESIGNATION,
        )

        self.assertEqual(end_of_service_amount(employee, end_date=end, reason="resignation"), eos_before)
        self.assertEqual(service_years_total(employee, end), _service_years(datetime.date(2019, 1, 1), end))

    def test_leave_balance_is_identical_with_and_without_a_period(self):
        employee = self._employee(code="E-SP3", basic="9000", insured=False, insurance_wage="0", hire="2025-01-01")
        policy = leave_policy_for(self.company)
        policy.carryover_max_days = None
        policy.carryover_start_year = 2026
        policy.save(update_fields=("carryover_max_days", "carryover_start_year"))
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=datetime.date(2026, 3, 2),
            end_date=datetime.date(2026, 3, 9),
            days=Decimal("5"),
            status=LeaveRequest.Status.APPROVED,
        )
        before = leave_balance(employee, 2027)["balances"]["annual"]

        EmployeeServicePeriod.objects.create(employee=employee, start_date=datetime.date(2025, 1, 1))

        after = leave_balance(employee, 2027)["balances"]["annual"]
        self.assertEqual(after, before)
        self.assertEqual(Decimal(after["carried_in"]), Decimal("16.00"))

    def test_payroll_lines_are_identical_for_two_identical_employees(self):
        plain = self._employee(code="E-PAY-A", basic="30000", hire="2026-01-01")
        with_period = self._employee(code="E-PAY-B", basic="30000", hire="2026-01-01")
        EmployeeServicePeriod.objects.create(employee=with_period, start_date=datetime.date(2026, 1, 1))

        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")

        from hr.models import PayrollCycle

        cycle = PayrollCycle.objects.get(pk=cycle_id)

        def snapshot(employee):
            result = cycle.results.get(employee=employee)
            return (
                result.basic_salary_snapshot,
                sorted((line.code_snapshot, line.amount) for line in result.lines.all()),
            )

        self.assertEqual(snapshot(with_period), snapshot(plain))

    def test_an_employee_without_periods_falls_back_to_the_hire_date(self):
        employee = self._employee(code="E-SP4", basic="9000", hire="2021-05-01")
        as_of = datetime.date(2026, 5, 1)
        self.assertEqual(employee_service_spans(employee, as_of), [(datetime.date(2021, 5, 1), None)])
        self.assertEqual(
            service_years_total(employee, as_of),
            _service_years(datetime.date(2021, 5, 1), as_of),
        )


class ServicePeriodGapTests(HrTestBase):
    """الفجوة تكسر الأقدمية إلا بعلم صريح."""

    def _two_periods(self, continuous=False):
        employee = self._employee(code="E-GAP", basic="30000", hire="2020-01-01")
        EmployeeServicePeriod.objects.create(
            employee=employee,
            start_date=datetime.date(2020, 1, 1),
            end_date=datetime.date(2021, 12, 31),
            end_reason=EmployeeServicePeriod.EndReason.RESIGNATION,
        )
        EmployeeServicePeriod.objects.create(
            employee=employee,
            start_date=datetime.date(2022, 7, 1),
            continuous_with_previous=continuous,
        )
        return employee

    def test_a_gap_breaks_the_seniority(self):
        employee = self._two_periods(continuous=False)
        as_of = datetime.date(2023, 7, 1)
        expected = _service_years(datetime.date(2020, 1, 1), datetime.date(2021, 12, 31)) + _service_years(
            datetime.date(2022, 7, 1), as_of
        )
        self.assertEqual(service_years_total(employee, as_of), expected)
        self.assertEqual(len(employee_service_spans(employee, as_of)), 2)

    def test_the_explicit_flag_merges_the_periods(self):
        employee = self._two_periods(continuous=True)
        as_of = datetime.date(2023, 7, 1)
        # مدمجة = خدمة متصلة من 2020-01-01 إلى اليوم، والفجوة داخلة.
        self.assertEqual(
            service_years_total(employee, as_of),
            _service_years(datetime.date(2020, 1, 1), as_of),
        )
        self.assertEqual(employee_service_spans(employee, as_of), [(datetime.date(2020, 1, 1), as_of)])


class ServicePeriodValidationTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-VAL", basic="9000", hire="2020-01-01")

    def test_overlapping_periods_are_refused(self):
        EmployeeServicePeriod.objects.create(
            employee=self.employee, start_date=datetime.date(2020, 1, 1), end_date=datetime.date(2021, 12, 31)
        )
        with self.assertRaises(ValidationError):
            EmployeeServicePeriod(
                employee=self.employee, start_date=datetime.date(2021, 6, 1), end_date=datetime.date(2022, 12, 31)
            ).full_clean()

    def test_a_second_open_period_is_refused(self):
        EmployeeServicePeriod.objects.create(employee=self.employee, start_date=datetime.date(2020, 1, 1))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeServicePeriod.objects.create(employee=self.employee, start_date=datetime.date(2022, 1, 1))

    def test_end_before_start_is_refused(self):
        # clean() هو الحارس في مسار التطبيق؛ full_clean() هنا غير صالح لأن
        # Django يقيّم تعبير قيد الاستبعاد بالقيم المقلوبة فيرفضها Postgres
        # قبل التحقق (قيد CHECK يمنع الصف من الأصل).
        with self.assertRaises(ValidationError):
            EmployeeServicePeriod(
                employee=self.employee, start_date=datetime.date(2022, 1, 1), end_date=datetime.date(2021, 1, 1)
            ).clean()

    def test_the_database_refuses_end_before_start(self):
        from django.db import DataError

        with self.assertRaises((IntegrityError, DataError)):
            with transaction.atomic():
                EmployeeServicePeriod.objects.bulk_create(
                    [
                        EmployeeServicePeriod(
                            employee=self.employee,
                            start_date=datetime.date(2022, 1, 1),
                            end_date=datetime.date(2021, 1, 1),
                        )
                    ]
                )

    def test_end_reason_without_end_date_is_refused(self):
        with self.assertRaises(ValidationError):
            EmployeeServicePeriod(
                employee=self.employee,
                start_date=datetime.date(2022, 1, 1),
                end_reason=EmployeeServicePeriod.EndReason.RESIGNATION,
            ).full_clean()


class ServicePeriodDatabaseGuardTests(HrTestBase):
    """التداخل مرفوض في قاعدة البيانات — bulk_create بيتخطى clean()."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-DB", basic="9000", hire="2020-01-01")

    def test_bulk_create_cannot_insert_overlapping_periods(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeServicePeriod.objects.bulk_create(
                    [
                        EmployeeServicePeriod(
                            employee=self.employee,
                            start_date=datetime.date(2020, 1, 1),
                            end_date=datetime.date(2021, 12, 31),
                        ),
                        EmployeeServicePeriod(
                            employee=self.employee,
                            start_date=datetime.date(2021, 6, 1),
                            end_date=datetime.date(2022, 12, 31),
                        ),
                    ]
                )
        self.assertEqual(EmployeeServicePeriod.objects.filter(employee=self.employee).count(), 0)

    def test_the_end_day_itself_counts_as_overlap(self):
        # [2020-01-01، 2021-12-31] و[2021-12-31، ...] يتقاطعان في يوم النهاية.
        EmployeeServicePeriod.objects.create(
            employee=self.employee, start_date=datetime.date(2020, 1, 1), end_date=datetime.date(2021, 12, 31)
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeServicePeriod.objects.bulk_create(
                    [
                        EmployeeServicePeriod(
                            employee=self.employee,
                            start_date=datetime.date(2021, 12, 31),
                            end_date=datetime.date(2022, 6, 30),
                        )
                    ]
                )

    def test_two_employees_can_share_the_same_dates(self):
        other = self._employee(code="E-DB2", basic="9000", hire="2020-01-01")
        EmployeeServicePeriod.objects.bulk_create(
            [
                EmployeeServicePeriod(employee=self.employee, start_date=datetime.date(2020, 1, 1)),
                EmployeeServicePeriod(employee=other, start_date=datetime.date(2020, 1, 1)),
            ]
        )
        self.assertEqual(EmployeeServicePeriod.objects.count(), 2)

    def test_a_back_to_back_period_is_accepted(self):
        EmployeeServicePeriod.objects.create(
            employee=self.employee, start_date=datetime.date(2020, 1, 1), end_date=datetime.date(2021, 12, 31)
        )
        EmployeeServicePeriod.objects.create(employee=self.employee, start_date=datetime.date(2022, 1, 1))
        self.assertEqual(EmployeeServicePeriod.objects.filter(employee=self.employee).count(), 2)


class ServicePeriodBackfillTests(HrTestBase):
    """الهجرة: فترة واحدة لكل موظف قائم، تنتهي عند أول خروج."""

    def test_backfill_creates_one_period_per_existing_employee(self):
        import importlib

        migration = importlib.import_module("hr.migrations.0026_employee_service_periods")

        leaver = self._employee(code="E-BF1", basic="9000", hire="2018-02-01")
        leaver.termination_date = datetime.date(2024, 5, 31)
        leaver.save(update_fields=("termination_date",))
        stayer = self._employee(code="E-BF2", basic="9000", hire="2021-09-15")

        migration.backfill_service_periods(django_apps, None)

        first = EmployeeServicePeriod.objects.get(employee=leaver)
        self.assertEqual(first.start_date, datetime.date(2018, 2, 1))
        self.assertEqual(first.end_date, datetime.date(2024, 5, 31))
        second = EmployeeServicePeriod.objects.get(employee=stayer)
        self.assertEqual(second.start_date, datetime.date(2021, 9, 15))
        self.assertIsNone(second.end_date)
        self.assertEqual(EmployeeServicePeriod.objects.filter(employee=stayer).count(), 1)


class CarryoverFridayTests(HrTestBase):
    """تصحيح المراجعة: حالة عمل الجُمَع تُقيَّم لكل سنة، من استعلام واحد."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-FRI", basic="9000", insured=False, insurance_wage="0", hire="2026-01-01")

    def test_each_year_sees_its_own_friday_window(self):
        from hr.models import AttendanceRecord

        # جمعة عملت فيها الشركة في آخر 2028 فقط (2028-12-29 جمعة).
        AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=datetime.date(2028, 12, 29),
            status=AttendanceRecord.Status.PRESENT,
            friday_worked=True,
        )
        dates = _friday_worked_dates(self.employee, datetime.date(2026, 1, 1), datetime.date(2028, 12, 31))
        self.assertTrue(friday_works_on(dates, datetime.date(2029, 1, 1)))
        self.assertFalse(friday_works_on(dates, datetime.date(2026, 1, 1)))

    def test_one_friday_record_marks_the_following_year_not_the_previous(self):
        from hr.models import AttendanceRecord

        # 2025-06-06 جمعة عملت فيها الشركة.
        AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=datetime.date(2025, 6, 6),
            status=AttendanceRecord.Status.PRESENT,
            friday_worked=True,
        )
        dates = _friday_worked_dates(self.employee, datetime.date(2025, 1, 1), datetime.date(2025, 12, 31))
        self.assertTrue(friday_works_on(dates, datetime.date(2025, 6, 6)))
        self.assertFalse(friday_works_on(dates, datetime.date(2025, 1, 1)))

    def test_the_per_year_window_moves_the_carryover(self):
        """الترحيل بيتحرك فعلًا: جمعة واحدة في 2025 تغيّر مُرحَّل 2026 بيوم."""
        from hr.models import AttendanceRecord

        policy = leave_policy_for(self.company)
        policy.carryover_max_days = None
        policy.carryover_start_year = 2024
        policy.save(update_fields=("carryover_max_days", "carryover_start_year"))

        worked = self._employee(code="E-FRI2", basic="9000", insured=False, insurance_wage="0", hire="2024-01-01")
        plain = self._employee(code="E-FRI3", basic="9000", insured=False, insurance_wage="0", hire="2024-01-01")
        # جمعة في 2024-06-07: نافذة سنة 2025 تبدأ 2025-01-01 وتمتد 365 يومًا
        # للخلف، فبتشملها؛ ونافذة 2024 لا تشملها (تسبقها) — وده بالظبط
        # معنى «كل سنة بنافذتها».
        AttendanceRecord.objects.create(
            employee=worked,
            work_date=datetime.date(2024, 6, 7),
            status=AttendanceRecord.Status.PRESENT,
            friday_worked=True,
        )
        for employee in (worked, plain):
            LeaveRequest.objects.create(
                employee=employee,
                kind=LeaveRequest.Kind.ANNUAL,
                start_date=datetime.date(2025, 3, 7),  # جمعة
                end_date=datetime.date(2025, 3, 7),
                days=Decimal("1"),
                status=LeaveRequest.Status.APPROVED,
            )

        carried_worked = Decimal(leave_balance(worked, 2026)["balances"]["annual"]["carried_in"])
        carried_plain = Decimal(leave_balance(plain, 2026)["balances"]["annual"]["carried_in"])
        # سنة البداية 2024 والهدف 2026: الحلقة تغطي 2024 و2025.
        # 2024: نافذتها [2023-01-02، 2024-01-01] فلا تشمل سجل 2024-06-07 (False).
        # 2025: نافذتها [2024-01-02، 2025-01-01] فتشمل السجل (True).
        # ⇒ 21 + 21 − يوم الجمعة = 41 للعامل الجُمَع، و42 لغيره.
        # وبالفلاج الواحد القديم (عند 2024-01-01) الاتنين 42 — يعني التست
        # بيسقط لو الفيكس اترجع.
        self.assertEqual(carried_worked, Decimal("41.00"))
        self.assertEqual(carried_plain, Decimal("42.00"))

    def test_the_friday_calendar_is_one_query_for_the_whole_span(self):
        with CaptureQueriesContext(connection) as captured:
            _friday_worked_dates(self.employee, datetime.date(2010, 1, 1), datetime.date(2028, 12, 31))
        self.assertEqual(len(captured.captured_queries), 1)


class CarryoverMigrationYearTests(HrTestBase):
    """تصحيح المراجعة: سنة الهجرة من localdate لا من now (رأس السنة)."""

    def test_the_backfill_uses_the_local_year_not_the_utc_year(self):
        import importlib

        migration = importlib.import_module("hr.migrations.0025_carryover_opt_in")
        leave_policy_for(self.company)
        LeavePolicy.objects.filter(company=self.company).update(carryover_start_year=1999)
        # 31 ديسمبر 23:30 UTC = 1 يناير بتوقيت القاهرة: now().year = 2026، localdate = 2027.
        fake_now = datetime.datetime(2026, 12, 31, 23, 30, tzinfo=datetime.timezone.utc)
        with mock.patch("django.utils.timezone.now", return_value=fake_now):
            migration.backfill_carryover_off(django_apps, None)
        policy = LeavePolicy.objects.get(company=self.company)
        self.assertEqual(policy.carryover_start_year, 2027)
        self.assertEqual(Decimal(str(policy.carryover_max_days)), Decimal("0.00"))


class BtreeGistExtensionTests(HrTestBase):
    """الامتداد ينشأ فعلًا، والدور بلا صلاحية بياخد رسالة قابلة للتنفيذ."""

    def test_the_extension_and_the_exclusion_constraint_exist(self):
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_extension WHERE extname = 'btree_gist'")
            self.assertIsNotNone(cursor.fetchone(), "btree_gist مش منصّب")
            cursor.execute("SELECT contype FROM pg_constraint WHERE conname = 'ex_hr_service_period_overlap'")
            row = cursor.fetchone()
        self.assertIsNotNone(row, "قيد الاستبعاد مش موجود")
        self.assertEqual(row[0], "x")

    def test_a_role_without_create_privilege_gets_an_actionable_message(self):
        import importlib

        from django.db import connection

        migration = importlib.import_module("hr.migrations.0027_btree_gist")
        with connection.cursor() as cursor:
            cursor.execute("DROP ROLE IF EXISTS erp_migrator_test")
            cursor.execute("CREATE ROLE erp_migrator_test NOSUPERUSER NOLOGIN")
            cursor.execute("REVOKE CREATE ON DATABASE %s FROM PUBLIC" % connection.settings_dict["NAME"])
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET ROLE erp_migrator_test")
            with mock.patch.object(migration, "_extension_installed", return_value=False):
                with self.assertRaises(RuntimeError) as caught:
                    migration.precheck(django_apps, None)
            message = str(caught.exception)
            self.assertIn("CREATE EXTENSION IF NOT EXISTS btree_gist", message)
            self.assertIn("erp_migrator_test", message)
            self.assertIn("manage.py migrate", message)
        finally:
            with connection.cursor() as cursor:
                cursor.execute("RESET ROLE")
                cursor.execute("DROP ROLE IF EXISTS erp_migrator_test")
                cursor.execute("GRANT CREATE ON DATABASE %s TO PUBLIC" % connection.settings_dict["NAME"])

    def test_a_superuser_without_the_extension_passes_the_precheck(self):
        import importlib

        migration = importlib.import_module("hr.migrations.0027_btree_gist")
        with mock.patch.object(migration, "_extension_installed", return_value=False):
            migration.precheck(django_apps, None)  # لا يرمي: المدير يملك CREATE

    def test_a_non_superuser_that_owns_the_database_passes_the_precheck(self):
        """حال عميل المثبّت: دور `erp` غير مدير لكنه مالك القاعدة."""
        import importlib
        import uuid

        import psycopg
        from django.db import connection
        from psycopg import sql

        migration = importlib.import_module("hr.migrations.0027_btree_gist")
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname = current_user")
            if not cursor.fetchone()[0]:
                self.skipTest("هذا التست يحتاج دورًا مديرًا أو CREATEROLE على عنقود محلي")

        # معاملات الاتصال كما يحلّها Django نفسه (host/port/user/password/dbname)
        # لا قيم مخترعة ولا افتراضيات.
        conn_kwargs = dict(connection.get_connection_params())
        conn_kwargs.pop("context", None)
        conn_kwargs.pop("cursor_factory", None)
        connection.settings_dict
        owner_role = "erp_owner_test"
        owner_db = "erp_owner_precheck_test"
        password = "erp_owner_test_" + uuid.uuid4().hex[:10]
        # DDL على مستوى العنقود لا يعمل داخل معاملة اختبار: اتصال مستقل بـautocommit.
        with psycopg.connect(autocommit=True, **conn_kwargs) as admin:
            admin.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % owner_db)
            admin.execute("DROP ROLE IF EXISTS %s" % owner_role)
            admin.execute(
                sql.SQL("CREATE ROLE {} NOSUPERUSER LOGIN PASSWORD {}").format(
                    sql.Identifier(owner_role), sql.Literal(password)
                )
            )
            admin.execute("CREATE DATABASE %s OWNER %s" % (owner_db, owner_role))
        try:
            with psycopg.connect(
                dbname=owner_db,
                user=owner_role,
                password=password,
                autocommit=True,
                host=conn_kwargs.get("host"),
                port=conn_kwargs.get("port"),
            ) as owned:
                with owned.cursor() as cursor:
                    cursor.execute(
                        "SELECT rolsuper, has_database_privilege(current_user, current_database(), 'CREATE') "
                        "FROM pg_roles WHERE rolname = current_user"
                    )
                    is_super, can_create = cursor.fetchone()
                self.assertFalse(is_super)
                self.assertTrue(can_create)
                # الـprecheck بيتنفّذ فعلًا تحت الدور المالك: الاتصال الحقيقي
                # هو اللي بيتحقن، ودالة الصلاحية بتشتغل كما هي. لو حد رجّع
                # فحص rolsuper بكرة، هيشوف false هنا ويرمي — وده اللي
                # التست موجود عشانه.
                with (
                    mock.patch.object(migration, "_extension_installed", return_value=False),
                    mock.patch.object(migration, "connection", owned),
                ):
                    migration.precheck(django_apps, None)
        finally:
            with psycopg.connect(autocommit=True, **conn_kwargs) as admin:
                admin.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % owner_db)
                admin.execute("DROP ROLE IF EXISTS %s" % owner_role)


class InsuranceGapsPensionTests(HrTestBase):
    def test_an_employee_retired_by_pension_date_is_not_a_gap(self):
        from hr.services import insurance_assignment_gaps

        employee = self._employee(code="E-PEN", basic="9000", insured=True, insurance_wage="9000", hire="2015-01-01")
        employee.pension_date = datetime.date(2026, 12, 1)
        employee.employment_status = employee.EmploymentStatus.RETIRED
        employee.save(update_fields=("pension_date", "employment_status"))
        gaps = insurance_assignment_gaps(
            self.company,
            period_start=datetime.date(2027, 1, 1),
            period_end=datetime.date(2027, 1, 31),
        )
        self.assertNotIn(employee.pk, [item[0].pk for item in gaps])

    def test_both_exit_dates_use_the_earlier_one(self):
        """الخروج = الأسبق من التاريخين، لا أي واحد فيهما."""
        from hr.services import insurance_assignment_gaps

        employee = self._employee(code="E-PEN2", basic="9000", insured=True, insurance_wage="9000", hire="2015-01-01")
        # معاش أسبق من الخروج، والاتنين قبل بداية الفترة.
        employee.pension_date = datetime.date(2026, 11, 1)
        employee.termination_date = datetime.date(2026, 12, 31)
        employee.employment_status = employee.EmploymentStatus.RETIRED
        employee.save(update_fields=("pension_date", "termination_date", "employment_status"))
        gaps = insurance_assignment_gaps(
            self.company,
            period_start=datetime.date(2027, 1, 1),
            period_end=datetime.date(2027, 1, 31),
        )
        self.assertNotIn(employee.pk, [item[0].pk for item in gaps])

    def test_an_employee_still_serving_in_the_period_is_reported(self):
        """الفلتر مش بيخفي اللي لسه في الخدمة."""
        from hr.services import insurance_assignment_gaps

        employee = self._employee(code="E-PEN3", basic="9000", insured=True, insurance_wage="9000", hire="2015-01-01")
        employee.termination_date = datetime.date(2027, 6, 30)
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=("termination_date", "employment_status"))
        # بلا إسناد نظامي = فجوة حقيقية، فنقيس الفلتر لا الإسناد.
        from hr.models import EmployeeComponent

        EmployeeComponent.objects.filter(employee=employee).delete()
        gaps = insurance_assignment_gaps(
            self.company,
            period_start=datetime.date(2027, 1, 1),
            period_end=datetime.date(2027, 1, 31),
        )
        self.assertIn(employee.pk, [item[0].pk for item in gaps])
