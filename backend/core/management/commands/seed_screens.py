"""seed_screens — شركة تجريبية شاملة تغطي الشاشات التي كانت «مستنية بيانات».

الغرض: زرع شركة عرض واحدة منفصلة تمامًا (اسمها يبدأ بـ«شركة تجريبية») فيها
حركات واقعية في كل الموديولات: تجارة، مشتريات، مخازن، خدمات، نقل، طبي،
مطعم، خزينة، شيكات، مطابقة بنك، ضرائب، مستحقات، عهد، نثريات، موازنات،
موافقات، عروض أسعار، قوائم أسعار، عملات، تكاملات.

الحراسة:
  * الأمر يعمل على قاعدة تطوير فقط (DEBUG=true). على أي وضع آخر يرفض.
  * اسم الشركة يجب أن يحتوي «تجريب» حتى لا يُزرع في شركة حقيقية بالخطأ.
  * لا يلمس أي شركة أخرى: كل استعلام مقصور على شركة العرض.
  * idempotent: كل قسم له علامة وجود (sentinel) — لو المستندات موجودة
    يُتخطّى القسم، وكل قسم داخل معاملة واحدة فلا يبقى نصف مستندات.

التشغيل:
  python manage.py seed_screens
  python manage.py seed_screens --only logistics,medical

الأمر idempotent: تشغيله مرة أخرى لا يكرر أي مستند. لإعادة البناء من الصفر
استخدم قاعدة تطوير جديدة (لا تحذف شركة فيها قيود محاسبية — الحذف محمي).
"""

from __future__ import annotations

import os

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Sum
from django.db import transaction
from django.utils import timezone

from accounting.models import AccountingSettings, ChartOfAccount, JournalEntry
from accounting.services import get_account, seed_default_chart
from accruals.services import pay_accrual, record_accrual, record_prepayment
from core.models import Branch, Company, Currency, User
from core.services import create_company_with_setup, create_fiscal_year
from custody.services import issue_custody, settle_custody
from hr.models import Department, Employee
from hr.services import seed_company_hr_defaults
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction
from warehouses.models import StorageLocation, Warehouse

COMPANY_NAME = "شركة تجريبية — بيانات اختبار"
DEMO_MARK = "بيانات اختبار"

CUSTOMERS = [
    ("شركة الدلتا للتجارة", "طنطا", "01001112233"),
    ("مؤسسة النخيل", "المحلة الكبرى", "01102223344"),
    ("سوبر ماركت الوفاء", "طنطا", "01203334455"),
    ("مصنع السلام للبلاستيك", "كفر الزيات", "01004445566"),
    ("مستشفى الرحمة", "المنصورة", "01105556677"),
    ("مطعم بيت الكشري", "زفتى", "01206667788"),
]

SUPPLIERS = [
    ("شركة النيل للأغذية", "القاهرة", "0223334444"),
    ("مطاحن وسط الدلتا", "طنطا", "0403334444"),
    ("شركة الصفا للزيوت", "الإسكندرية", "0344445555"),
    ("مؤسسة الريف للتعبئة", "المحلة", "0405556666"),
]

TRANSPORT_OWNERS = [
    ("حسن عبد الله — صاحب عربية", "طنطا", "01007778899"),
    ("محمد فتحي للنقل", "المحلة", "01108889900"),
]

# (كود، اسم، سعر بيع، سعر شراء، كمية افتتاحية، طريقة التكلفة، التتبع)
PRODUCTS = [
    ("RICE-5", "أرز مصري ٥ كجم", "185.00", "150.00", "240", "FIFO", "NONE"),
    ("SUGAR-1", "سكر أبيض ١ كجم", "38.00", "31.00", "600", "FIFO", "NONE"),
    ("OIL-1", "زيت طعام ١ لتر", "72.00", "60.00", "420", "FIFO", "NONE"),
    ("TEA-250", "شاي ناعم ٢٥٠ جم", "55.00", "44.00", "300", "AVG", "NONE"),
    ("PASTA-400", "مكرونة ٤٠٠ جم", "22.00", "17.00", "480", "AVG", "NONE"),
    ("MILK-1", "لبن بودرة ١ كجم", "210.00", "178.00", "120", "FIFO", "BATCH"),
    ("GHEE-1", "سمن نباتي ١ كجم", "98.00", "82.00", "150", "FIFO", "NONE"),
    ("SOAP-6", "صابون تواليت ٦ قطع", "64.00", "51.00", "180", "AVG", "NONE"),
    ("DETERG-1", "مسحوق غسيل ١ كجم", "88.00", "72.00", "200", "AVG", "NONE"),
    ("TOMATO-400", "صلصة طماطم ٤٠٠ جم", "26.00", "20.00", "420", "FIFO", "NONE"),
    ("SCALE-1", "ميزان مطبخ رقمي", "450.00", "360.00", "40", "STD", "SERIAL"),
    ("SRV-MAINT", "صيانة معدات", "0", "2500.00", "0", "AVG", "NONE"),
    ("MED-AMOX", "أموكسيسيلين ٥٠٠ مجم", "45.00", "30.00", "200", "FIFO", "NONE"),
    ("MED-PARA", "باراسيتامول ٥٠٠ مجم", "18.00", "11.00", "400", "FIFO", "NONE"),
]

# (كود، اسم، راتب، قسم، بنك، حساب) — الثلاثة الأولى بلا بنك (نقدي)
EMPLOYEES = [
    ("EMP-001", "أحمد السيد عبد الله", "12500", "الإدارة", "البنك الأهلي المصري", "1002003004005001"),
    ("EMP-002", "منى إبراهيم الشرقاوي", "9800", "المبيعات", "بنك مصر", "2003004005006002"),
    ("EMP-003", "مصطفى كمال الدين", "8400", "المخازن", "البنك الأهلي المصري", "1002003004005003"),
    ("EMP-004", "هالة محمد فتحي", "7600", "الحسابات", "بنك القاهرة", "3004005006007004"),
    ("EMP-005", "عمرو حسن البنا", "6900", "المخازن", "بنك القاهرة", "3004005006007005"),
    ("EMP-006", "سعاد علي منصور", "6200", "المبيعات", "بنك مصر", "2003004005006006"),
    ("EMP-007", "د. خالد منصور — طبيب عام", "18000", "العيادة", "", ""),
    ("EMP-008", "كريم عادل — فني صيانة", "7200", "الصيانة", "", ""),
]

DEPARTMENTS = [
    ("ADM", "الإدارة"),
    ("SAL", "المبيعات"),
    ("WH", "المخازن"),
    ("ACC", "الحسابات"),
    ("CLN", "العيادة"),
    ("MNT", "الصيانة"),
]

PATIENTS = [
    ("سعيد محمود عبد العال", "01012345678", 42, "MALE", "شركة مصر للتأمين", "80"),
    ("فاطمة أحمد زكي", "01098765432", 35, "FEMALE", "", "0"),
    ("يوسف إبراهيم حسن", "01155566677", 12, "MALE", "شركة مصر للتأمين", "70"),
    ("نجاة محمد صالح", "01277788899", 58, "FEMALE", "شركة الدلتا للتأمين", "90"),
]

MENU_ITEMS = [
    ("كشري كبير", "أطباق رئيسية", "45.00"),
    ("كشري وسط", "أطباق رئيسية", "30.00"),
    ("طاجن مكرونة", "أطباق رئيسية", "55.00"),
    ("سلطة خضراء", "مقبلات", "15.00"),
    ("حمام مشوي", "مشويات", "120.00"),
    ("كولا ٣٣٠ مل", "مشروبات", "12.00"),
    ("عصير مانجو", "مشروبات", "25.00"),
]


class Command(BaseCommand):
    help = (
        "يزرع شركة عرض تجريبية منفصلة فيها بيانات كل الشاشات (تجارة، مشتريات، مخازن، "
        "خدمات، نقل، طبي، مطعم، خزينة، شيكات، مطابقة، ضرائب، مستحقات، عهد، نثريات). "
        "للتطوير فقط — لا يعمل إلا مع DEBUG=true."
    )

    def add_arguments(self, parser):
        parser.add_argument("--name", default=COMPANY_NAME, help="اسم شركة العرض (يجب أن يحتوي «تجريب»)")
        parser.add_argument(
            "--password",
            default="",
            help="كلمة سر مستخدمي العرض (أو SEED_SCREENS_PASSWORD). لا قيمة افتراضية: لا كلمة سر مكتوبة في الكود.",
        )
        parser.add_argument(
            "--only",
            default="",
            help="أقسام محددة مفصولة بفاصلة (مثلًا: logistics,medical) — الافتراضي كل الأقسام.",
        )

    # ------------------------------------------------------------------ أدوات
    def _say(self, text):
        self.stdout.write("    " + text)

    def _step(self, text):
        self.stdout.write(self.style.MIGRATE_HEADING("• " + text))

    def _guard(self, name):
        if not settings.DEBUG:
            raise CommandError(
                "seed_screens يعمل على قاعدة تطوير فقط (DEBUG=true). على قاعدة إنتاج يرفض الأمر ولا يلمس شيئًا."
            )
        if "تجريب" not in name:
            raise CommandError("اسم الشركة يجب أن يحتوي «تجريب» — حتى لا يُزرع في شركة حقيقية بالخطأ.")

    # ------------------------------------------------------------------ التنفيذ
    def handle(self, *args, **options):
        name = options["name"]
        password = (options["password"] or os.environ.get("SEED_SCREENS_PASSWORD") or "").strip()
        if not password:
            raise CommandError(
                "كلمة سر مستخدمي العرض مطلوبة: مرّرها بـ--password أو اضبط SEED_SCREENS_PASSWORD. "
                "لا توجد قيمة افتراضية مكتوبة في الكود."
            )
        self._guard(name)
        today = timezone.localdate()
        self._password = password
        self._company_name = name
        self._today = today
        self._skipped = []
        self._done = []

        wanted = [s for s in options["only"].split(",") if s.strip()]
        ctx = {}
        self._failed = []
        # كل قسم في معاملته المستقلة: فشل قسم لا يُلغي ما قبله. كان الأمر كله
        # في معاملة واحدة، فأي خطأ في قسم متأخر (مثلًا حارس فصل المهام في
        # المرتبات) كان يُرجع الشركة والمستخدمين والفواتير كلها إلى الصفر —
        # فيخرج الأمر بلا بيانات عرض أصلًا.
        ctx = self._run_sections(ctx, wanted)

        self._summary(ctx)

    def _run_sections(self, ctx, wanted):
        sections = [
            ("setup", "الشركة ودليل الحسابات والموديولات", self._setup_company),
            ("users", "المستخدمون والأدوار", self._users),
            ("branches", "الفروع والمخازن ومواقع التخزين", self._branches_warehouses),
            ("treasury", "الخزينة النقدية والبنك", self._treasury),
            ("partners", "العملاء والموردون وأصحاب السيارات", self._partners),
            ("hr", "الموظفون والأقسام", self._hr),
            ("products", "الأصناف والمخزون الافتتاحي والدفعات والأرقام التسلسلية", self._products),
            ("sales", "عروض الأسعار وأوامر البيع والفواتير والمقبوضات والمرتجعات", self._sales),
            ("stockops", "تحويلات المخزون والتسويات والجرد وتقييم NRV", self._stock_ops),
            ("purchasing", "فواتير المشتريات وقوائم الأسعار", self._purchasing),
            ("accruals", "المستحقات والمصروفات المقدمة", self._accruals),
            ("custody", "العهد وصناديق النثريات", self._custody_petty_cash),
            ("finance", "الموازنات والالتزامات النقدية والشيكات", self._budgets_commitments_cheques),
            ("currency", "أسعار الصرف", self._currency),
            ("reconciliation", "مطابقة البنك", self._reconciliation),
            ("tax", "إقرار القيمة المضافة والتقويم الضريبي", self._tax),
            ("zakat", "إقرار الزكاة", self._zakat),
            ("approvals", "طلبات الاعتماد", self._approvals),
            ("fingerprint", "أجهزة البصمة والبصمات غير المطابقة", self._fingerprint),
            ("logistics", "النقل: عربيات وسائقون وبوالص وتسويات ورحلات", self._logistics),
            ("medical", "الطبي: مرضى ومواعيد وزيارات وفواتير ومطالبات", self._medical),
            ("services", "الخدمات: عقود وأوامر شغل وفوترة", self._services),
            ("restaurant", "المطعم: قائمة وطلبات", self._restaurant),
            ("warehouses", "تحويلات المخازن", self._warehouse_transfers),
            ("assets", "الأصول الثابتة: اقتناء وإهلاك واستبعاد ونقل وجرد وتأمين", self._assets),
            ("payroll", "دورة مرتبات معتمدة ومرحّلة", self._payroll),
            ("saudi", "شركة تجريبية سعودية (زكاة وضريبة قيمة مضافة)", self._saudi_company),
        ]
        for key, label, func in sections:
            if wanted and key not in wanted:
                continue
            if getattr(func, "_sentinel", None) and func._sentinel(ctx):
                self._step(label + " — موجودة بالفعل، تخطٍّ")
                continue
            self._step(label + " ...")
            try:
                with transaction.atomic():
                    func(ctx)
            except Exception as exc:  # noqa: BLE001 - قسم فاشل لا يوقف بقية الأقسام
                self._failed.append((label, str(exc)))
                self.stderr.write(self.style.WARNING("تخطّي القسم: " + label + " — " + str(exc)))
                continue
            self._done.append(label)
        if ctx.get("company") is not None:
            self._clear_caches(ctx["company"])
        return ctx

    # -------------------------------------------------------------- 1) الشركة
    def _setup_company(self, ctx):
        name = self._name()
        company = Company.objects.filter(name=name).first()
        if company is None:
            company = create_company_with_setup(
                name=name,
                currency_code="EGP",
                country="EG",
                tax_number="100-200-300",
                phone="040-3330000",
                address="شارع البحر، طنطا، الغربية",
            )
            self._say("أُنشئت الشركة: " + company.name)
        # تاريخ إنشاء أقدم: التنبيهات الضريبية تتجاهل الفترات السابقة لإنشاء
        # الشركة، فشركة أُنشئت اليوم لا يظهر لها إقرار مستحق. شركة العرض
        # تحاكي شركة تعمل منذ أشهر.
        Company.objects.filter(pk=company.pk).update(created_at=timezone.now() - timedelta(days=200))
        seed_default_chart(company)
        activate_core_modules(company)
        for activity in ("retail", "services", "logistics", "medical", "restaurant", "contracting"):
            try:
                activate_activity(company, activity)
            except Exception as exc:  # noqa: BLE001 - نشاط غير معروف لا يوقف الزرع
                self._say("تخطّي النشاط " + activity + ": " + str(exc))
        seed_company_hr_defaults(company)
        create_fiscal_year(company, self._today.year)
        try:
            from tax.services import seed_tax_codes, seed_wht_rates

            seed_tax_codes(company)
            seed_wht_rates(company)
        except Exception as exc:  # noqa: BLE001
            self._say("أكواد الضريبة: " + str(exc))

        # ربط الحسابات المحاسبية الذي تحتاجه وحدات النقل والمقاولات.
        settings_row, _ = AccountingSettings.objects.get_or_create(company=company)
        settings_row.unbilled_revenue_account = get_account(company, "4000")
        settings_row.unbilled_receivable_account = get_account(company, "1100")
        settings_row.transport_cost_account = get_account(company, "6100")
        settings_row.owner_payable_account = get_account(company, "2000")
        settings_row.accrued_expense_account = get_account(company, "2120")
        settings_row.trip_expense_account = get_account(company, "6100")
        settings_row.save()
        ctx["company"] = company
        ctx["branch"] = company.branches.filter(is_main=True).first() or company.branches.first()
        self._say("دليل الحسابات وربط الحسابات جاهزان")

    def _name(self):
        return self._company_name

    # ------------------------------------------------------------- 2) المستخدمون
    def _users(self, ctx):
        company = ctx["company"]
        branch = ctx["branch"]
        roles = seed_default_roles(company)
        users = {}
        for username, role_key, label in (
            ("demo_owner", "admin", "مدير النظام"),
            ("demo_sales", "sales", "موظف مبيعات"),
            ("demo_accountant", "accountant", "محاسب"),
        ):
            user = User.objects.filter(username=username).first()
            if user is None:
                user = User.objects.create_user(
                    username=username,
                    password=self._password,
                    role=User.Role.ADMIN,
                    company=company,
                    branch=branch,
                )
                self._say(label + ": " + username)
            role = roles.get(role_key) or roles["admin"]
            assign_role(user, role, company, branch)
            users[username] = user
        ctx["users"] = users
        ctx["owner"] = users["demo_owner"]
        ctx["sales"] = users["demo_sales"]

    # --------------------------------------------------- 3) الفروع والمخازن
    def _branches_warehouses(self, ctx):
        company, branch = ctx["company"], ctx["branch"]
        second = Branch.objects.filter(company=company, name="فرع المحلة").first()
        if second is None:
            second = Branch.objects.create(company=company, name="فرع المحلة", address="شارع البحر، المحلة الكبرى")
            self._say("فرع ثانٍ: " + second.name)
        ctx["second"] = second

        main_wh, _ = Warehouse.objects.get_or_create(
            company=company,
            branch=branch,
            code="MAIN",
            defaults={"name": "المخزن الرئيسي", "is_default": True},
        )
        raw_wh, _ = Warehouse.objects.get_or_create(
            company=company,
            branch=branch,
            code="RAW",
            defaults={"name": "مخزن الخامات"},
        )
        br2_wh, _ = Warehouse.objects.get_or_create(
            company=company,
            branch=second,
            code="MAHALLA",
            defaults={"name": "مخزن المحلة", "is_default": True},
        )
        for wh in (main_wh, raw_wh, br2_wh):
            StorageLocation.objects.get_or_create(company=company, warehouse=wh, code="A1", defaults={"name": "رف A1"})
        ctx.update({"warehouse": main_wh, "raw_warehouse": raw_wh, "second_warehouse": br2_wh})
        self._say("مخازن: " + "، ".join(w.name for w in (main_wh, raw_wh, br2_wh)))

    # ---------------------------------------------------------------- 4) الخزينة
    def _treasury(self, ctx):
        company, branch = ctx["company"], ctx["branch"]
        cash, _ = TreasuryAccount.objects.get_or_create(
            company=company,
            name="الخزينة الرئيسية",
            defaults={
                "kind": TreasuryAccount.Kind.CASH,
                "account": get_account(company, "1000"),
                "branch": branch,
            },
        )
        bank, _ = TreasuryAccount.objects.get_or_create(
            company=company,
            name="البنك الأهلي — حساب جاري",
            defaults={
                "kind": TreasuryAccount.Kind.BANK,
                "account": get_account(company, "1010"),
                "branch": branch,
            },
        )
        # تمويل رأسمالي لمرة واحدة: بدونه أي صرف تجريبي يُنزل رصيد الخزينة
        # تحت الصفر ويوقف بقية الأقسام.
        if not TreasuryTransaction.objects.filter(
            company=company, description="تمويل رأس المال — " + DEMO_MARK
        ).exists():
            post_treasury_transaction(
                company=company,
                treasury_account=cash,
                kind=TreasuryTransaction.Kind.RECEIPT,
                amount=Decimal("400000"),
                transaction_date=self._today - timedelta(days=70),
                description="تمويل رأس المال — " + DEMO_MARK,
                counterpart_account=get_account(company, "3000"),
                created_by=ctx["owner"],
                branch=branch,
            )
            post_treasury_transaction(
                company=company,
                treasury_account=bank,
                kind=TreasuryTransaction.Kind.RECEIPT,
                amount=Decimal("250000"),
                transaction_date=self._today - timedelta(days=65),
                description="إيداع بالبنك — " + DEMO_MARK,
                counterpart_account=get_account(company, "3000"),
                created_by=ctx["owner"],
                branch=branch,
            )
            self._say("تمويل افتتاحي: 400,000 خزينة + 250,000 بنك")

        ctx.update({"treasury": cash, "bank": bank})
        self._say("خزينة نقدية + حساب بنكي")

    # --------------------------------------------------------------- 5) الأطراف
    def _partners(self, ctx):
        company = ctx["company"]
        customers = []
        for name, city, phone in CUSTOMERS:
            customer, _ = Customer.objects.get_or_create(
                company=company, name=name, defaults={"address": city, "phone": phone, "credit_limit": Decimal("80000")}
            )
            customers.append(customer)
        suppliers = []
        for name, city, phone in SUPPLIERS:
            supplier, _ = Supplier.objects.get_or_create(
                company=company, name=name, defaults={"address": city, "phone": phone}
            )
            suppliers.append(supplier)
        owners = []
        for name, city, phone in TRANSPORT_OWNERS:
            owner, _ = Supplier.objects.get_or_create(
                company=company, name=name, defaults={"address": city, "phone": phone}
            )
            owners.append(owner)
        ctx.update({"customers": customers, "suppliers": suppliers, "owners": owners})
        self._say(f"{len(customers)} عميلًا، {len(suppliers)} موردًا، {len(owners)} صاحب عربية")

    # ------------------------------------------------------------- 6) الموظفون
    def _hr(self, ctx):
        company, branch = ctx["company"], ctx["branch"]
        departments = {}
        for code, name in DEPARTMENTS:
            dept, _ = Department.objects.get_or_create(
                company=company, code=code, defaults={"name_ar": name, "branch": branch}
            )
            departments[code] = dept
        employees = []
        for code, full_name, basic, dept_code, bank_name, bank_account in EMPLOYEES:
            employee, _ = Employee.objects.get_or_create(
                company=company,
                code=code,
                defaults={
                    "full_name_ar": full_name,
                    "full_name_en": "",
                    "branch": branch,
                    "department": departments.get(dept_code),
                    "hire_date": date(2025, 3, 1),
                    "basic_salary": Decimal(basic),
                    "currency": company.currency,
                    "is_insured": True,
                    "insurance_wage": Decimal(basic),
                    "payment_method": "bank" if bank_account else "cash",
                    "bank_name": bank_name,
                    "bank_account": bank_account,
                    "position": None,
                },
            )
            # موظف موجود بلا حساب بنكي (تشغيل قديم): تُضاف بيانات البنك.
            if bank_account and not employee.bank_account:
                employee.payment_method = "bank"
                employee.bank_name = bank_name
                employee.bank_account = bank_account
                employee.save(update_fields=["payment_method", "bank_name", "bank_account"])
            employees.append(employee)
        # إسناد المكوّنات النظامية لكل موظف: بدون EmployeeComponent لا يحسب
        # المحرك إلا الراتب الأساسي — فلا ضريبة كسب عمل ولا تأمينات في
        # التقارير، وتظهر «لا توجد بيانات» رغم وجود دورة معتمدة.
        from hr.models import EmployeeComponent, PayrollComponent

        statutory = PayrollComponent.objects.filter(
            company=company,
            method__in=[
                PayrollComponent.Method.EMPLOYEE_INSURANCE,
                PayrollComponent.Method.EMPLOYER_INSURANCE,
                PayrollComponent.Method.PROGRESSIVE_TAX,
            ],
            is_active=True,
        )
        assigned = 0
        for employee in employees:
            for component in statutory:
                _, created = EmployeeComponent.objects.get_or_create(
                    employee=employee,
                    component=component,
                    effective_from=date(2025, 3, 1),
                    defaults={"is_active": True},
                )
                assigned += 1 if created else 0
        self._say(f"إسناد مكوّنات نظامية: {assigned} سطرًا")

        ctx.update({"employees": employees, "departments": departments, "doctor": employees[6]})
        self._say(f"{len(employees)} موظفًا على {len(departments)} أقسام")

    # --------------------------------------------------------------- 7) الأصناف
    def _products(self, ctx):
        company, branch, warehouse = ctx["company"], ctx["branch"], ctx["warehouse"]
        owner = ctx["owner"]
        from retail.models import Product, ProductBatch, ProductSerial
        from retail.services import create_opening_stock

        products = []
        for sku, name, sale, cost, qty, cost_method, tracking in PRODUCTS:
            product, _ = Product.objects.get_or_create(
                company=company,
                sku=sku,
                defaults={
                    "name": name,
                    "sale_price": Decimal(sale),
                    "purchase_price": Decimal(cost),
                    "cost_method": cost_method,
                    "tracking_mode": tracking,
                    "is_service": sku.startswith("SRV"),
                },
            )
            products.append(product)
            if tracking == "NONE" and Decimal(qty) > 0 and not self._has_opening_stock(product, warehouse):
                create_opening_stock(
                    company=company,
                    branch=branch,
                    product=product,
                    quantity=Decimal(qty),
                    unit_cost=Decimal(cost),
                    opening_date=self._today - timedelta(days=60),
                    warehouse=warehouse,
                    notes=DEMO_MARK,
                    created_by=owner,
                )

        # دفعات لمنتج متتبع بالدفعات، وأرقام تسلسلية لمنتج متتبع بالسيريال.
        batch_product = products[5]
        # الدفعة تُنشأ بكمية صفر ثم تُستلم استلامًا حقيقيًا: الكتابة المباشرة
        # على `ProductBatch.quantity` كانت تُنشئ رصيد تشغيلة بلا طبقة تكلفة
        # ولا صف مخزون، فأي صرف من بيانات العرض يفشل بـ«المتاح 0» (الطبقات
        # هي ما يقرأه محرك التكلفة). الاستلام يبني الطبقة والمخزون معًا.
        from retail.costing import receive_stock
        from retail.models import StockCostLayer
        from retail.tracking import set_batch_quantity

        for batch_number, expiry_days, batch_qty in (
            ("BATCH-2026-01", 300, Decimal("120")),
            ("BATCH-2026-02", 45, Decimal("60")),
        ):
            batch, _ = ProductBatch.objects.get_or_create(
                company=company,
                branch=branch,
                product=batch_product,
                batch_number=batch_number,
                defaults={
                    "expiry_date": self._today + timedelta(days=expiry_days),
                    "quantity": Decimal("0"),
                    "unit_cost": batch_product.purchase_price,
                },
            )
            layered = StockCostLayer.objects.filter(batch=batch).aggregate(total=Sum("quantity"))["total"] or Decimal(
                "0"
            )
            if layered == 0:
                # استلام حقيقي: يبني طبقة التكلفة وصف المخزون معًا.
                receive_stock(
                    company=company,
                    branch=branch,
                    product=batch_product,
                    quantity=batch_qty,
                    unit_cost=batch_product.purchase_price,
                    warehouse=warehouse,
                    batch=batch,
                    source_type="demo_batch",
                    source_id=batch_number,
                    movement_date=self._today - timedelta(days=30),
                    created_by=owner,
                )
                # `receive_stock` يحرّك الطبقات ولا يضبط رصيد التشغيلة.
                set_batch_quantity(batch, batch_qty)
            elif batch.quantity != layered:
                # بيانات قديمة كُتبت مباشرة على الكمية بلا طبقات كافية:
                # يُضبط الرصيد على الطبقات الفعلية بدل رصيد وهمي.
                set_batch_quantity(batch, layered)
        serial_product = products[10]
        for index in range(1, 6):
            ProductSerial.objects.get_or_create(
                company=company,
                branch=branch,
                product=serial_product,
                serial_number=f"SN-2026-{index:04d}",
                defaults={"status": "AVAILABLE"},
            )
        ctx["products"] = products
        self._say(f"{len(products)} صنفًا، دفعتان، 5 أرقام تسلسلية")

    def _has_opening_stock(self, product, warehouse):
        from retail.models import OpeningStock

        return OpeningStock.objects.filter(product=product, warehouse=warehouse, notes=DEMO_MARK).exists()

    # ---------------------------------------------------------------- 8) البيع
    def _sales(self, ctx):
        company, branch, warehouse = ctx["company"], ctx["branch"], ctx["warehouse"]
        owner, sales = ctx["owner"], ctx["sales"]
        customers, products = ctx["customers"], ctx["products"]
        treasury = ctx["treasury"]
        today = self._today
        from retail.models import (
            CustomerAdvance,
            CustomerReceipt,
            SalesInvoice,
            SalesInvoiceLine,
            SalesOrder,
            SalesOrderLine,
            SalesQuotation,
            SalesQuotationLine,
            SalesReturn,
            SalesReturnLine,
        )
        from retail.services import (
            accept_quotation,
            approve_sales_invoice,
            compute_invoice_totals,
            compute_order_totals,
            compute_quotation_totals,
            convert_quotation_to_order,
            create_customer_advance,
            create_customer_receipt,
            post_sales_invoice,
            post_sales_return,
            submit_sales_invoice,
        )

        def quotation(number, customer, days_ago, lines, status=SalesQuotation.Status.SENT):
            q, created = SalesQuotation.objects.get_or_create(
                company=company,
                number=number,
                defaults={
                    "branch": branch,
                    "customer": customer,
                    "quotation_date": today - timedelta(days=days_ago),
                    "valid_until": today + timedelta(days=15),
                    "status": SalesQuotation.Status.DRAFT,
                    "notes": DEMO_MARK,
                    "created_by": sales,
                },
            )
            if created:
                for product, qty, price in lines:
                    SalesQuotationLine.objects.create(
                        quotation=q,
                        product=product,
                        quantity=Decimal(qty),
                        unit_price=price,
                        line_total=(price * Decimal(qty)).quantize(Decimal("0.01")),
                    )
                compute_quotation_totals(q)
            return q

        def order(number, customer, days_ago, lines, quotation_row=None):
            o, created = SalesOrder.objects.get_or_create(
                company=company,
                number=number,
                defaults={
                    "branch": branch,
                    "customer": customer,
                    "quotation": quotation_row,
                    "order_date": today - timedelta(days=days_ago),
                    "status": SalesOrder.Status.CONFIRMED,
                    "notes": DEMO_MARK,
                    "created_by": sales,
                },
            )
            if created:
                for product, qty, price in lines:
                    SalesOrderLine.objects.create(
                        order=o,
                        product=product,
                        quantity=Decimal(qty),
                        unit_price=price,
                        line_total=(price * Decimal(qty)).quantize(Decimal("0.01")),
                    )
                compute_order_totals(o)
            return o

        # عروض أسعار: مُرسل، مقبول، ومرفوض — ثم تحويل المقبول إلى أمر بيع.
        _quote_sent = quotation("SQ-1001", customers[0], 6, [(products[0], "10", products[0].sale_price)])
        quote_accepted = quotation("SQ-1002", customers[1], 9, [(products[1], "20", products[1].sale_price)])
        quotation(
            "SQ-1003",
            customers[2],
            12,
            [(products[2], "15", products[2].sale_price)],
            status=SalesQuotation.Status.REJECTED,
        )
        if quote_accepted.status == SalesQuotation.Status.SENT:
            accept_quotation(quote_accepted, created_by=owner, branch=branch)
            convert_quotation_to_order(quote_accepted, created_by=owner, branch=branch)

        # أوامر بيع: مؤكد بلا فوترة، ومؤكد سُلمت منه كميات، ومفوتر.
        _order_open = order("SO-1001", customers[3], 5, [(products[4], "30", products[4].sale_price)])
        _order_partial = order("SO-1002", customers[4], 8, [(products[6], "12", products[6].sale_price)])

        # فواتير بيع معتمدة ومرحّلة (وقيودها).
        invoices = []
        for index in range(6):
            number = "INV-100" + str(index)
            if SalesInvoice.objects.filter(company=company, number=number).exists():
                continue
            invoice = SalesInvoice.objects.create(
                company=company,
                branch=branch,
                customer=customers[index % len(customers)],
                number=number,
                invoice_date=today - timedelta(days=30 - index * 4),
                due_date=today - timedelta(days=30 - index * 4) + timedelta(days=30),
                status=SalesInvoice.Status.DRAFT,
                payment_method=SalesInvoice.PaymentMethod.CREDIT,
                created_by=sales,
                notes=DEMO_MARK,
            )
            sellable = [p for p in products[:10] if p.tracking_mode == "NONE"]
            for offset in range(2):
                product = sellable[(index + offset) % len(sellable)]
                SalesInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=Decimal("4") + Decimal(str(index)),
                    unit_price=product.sale_price,
                )
            compute_invoice_totals(invoice)
            submit_sales_invoice(invoice, user=sales)
            approve_sales_invoice(invoice, user=owner)
            post_sales_invoice(invoice, created_by=owner, warehouse=warehouse)
            invoices.append(invoice)
            self._say("فاتورة بيع " + invoice.number + " — " + str(invoice.total) + " ج.م")

        posted = list(SalesInvoice.objects.filter(company=company, status=SalesInvoice.Status.POSTED).order_by("pk"))

        # إيصالات تحصيل على مرحّلتين.
        for invoice in posted[:3]:
            if CustomerReceipt.objects.filter(
                company=company, customer=invoice.customer, amount=invoice.total
            ).exists():
                continue
            create_customer_receipt(
                company=company,
                branch=branch,
                customer=invoice.customer,
                treasury_account=treasury,
                amount=invoice.total,
                receipt_date=min(today, invoice.invoice_date + timedelta(days=5)),
                notes=DEMO_MARK,
                allocations=[{"invoice": invoice.pk, "amount": invoice.total}],
                created_by=owner,
            )

        # مرتجع بيع على أول فاتورة مرحّلة.
        if posted and not SalesReturn.objects.filter(company=company, number="SR-1001").exists():
            invoice = posted[0]
            line = invoice.lines.select_related("product").order_by("pk").first()
            sales_return = SalesReturn.objects.create(
                company=company,
                branch=branch,
                customer=invoice.customer,
                sales_invoice=invoice,
                number="SR-1001",
                return_date=today - timedelta(days=2),
                status=SalesReturn.Status.DRAFT,
                notes=DEMO_MARK + " — تالف",
                created_by=sales,
            )
            qty = Decimal("1")
            SalesReturnLine.objects.create(
                sales_return=sales_return,
                product=line.product,
                invoice_line=line,
                quantity=qty,
                unit_price=line.unit_price,
                tax_rate=line.tax_rate,
                line_total=(line.unit_price * qty).quantize(Decimal("0.01")),
            )
            sales_return.subtotal = (line.unit_price * qty).quantize(Decimal("0.01"))
            sales_return.total = sales_return.subtotal
            sales_return.save(update_fields=["subtotal", "total"])
            post_sales_return(sales_return, created_by=owner, warehouse=warehouse, branch=branch)

        # دفعة مقدمة من عميل.
        if not CustomerAdvance.objects.filter(company=company, customer=customers[0]).exists():
            create_customer_advance(
                company=company,
                branch=branch,
                customer=customers[0],
                treasury_account=treasury,
                amount=Decimal("3000"),
                advance_date=today - timedelta(days=3),
                notes=DEMO_MARK,
                created_by=owner,
            )

        ctx["invoices"] = invoices
        self._say(f"{len(invoices)} فاتورة بيع جديدة، {len(posted)} مرحّلة إجمالًا")

    # ------------------------------------------------- 9) حركات المخزون
    def _stock_ops(self, ctx):
        company, branch, warehouse = ctx["company"], ctx["branch"], ctx["warehouse"]
        second, second_wh = ctx["second"], ctx["second_warehouse"]
        owner, products = ctx["owner"], ctx["products"]
        today = self._today
        from retail.models import (
            DeliveryNote,
            DeliveryNoteLine,
            InventoryValuationAssessment,
            SalesOrder,
            StockAdjustment,
            StockAdjustmentLine,
            StockCountLine,
            StockCountSession,
            StockTransfer,
            StockTransferLine,
        )
        from retail.services import (
            approve_count_session,
            post_delivery_note,
            post_nrv_assessment,
            post_stock_adjustment,
            post_stock_transfer,
            save_counted_quantities,
            start_count_session,
            submit_count_session,
        )
        from warehouses.services import post_warehouse_transfer
        from warehouses.models import WarehouseTransfer, WarehouseTransferLine

        # تحويل مخزون بين فرعين (مُرسل ومستلم).
        if not StockTransfer.objects.filter(company=company, number="ST-1001").exists():
            transfer = StockTransfer.objects.create(
                company=company,
                from_branch=branch,
                to_branch=second,
                number="ST-1001",
                transfer_date=today - timedelta(days=7),
                status=StockTransfer.Status.DRAFT,
                from_warehouse=warehouse,
                to_warehouse=second_wh,
                notes=DEMO_MARK,
                created_by=owner,
            )
            for product, qty in ((products[0], "10"), (products[1], "20")):
                StockTransferLine.objects.create(
                    transfer=transfer,
                    product=product,
                    quantity=Decimal(qty),
                    unit_cost=product.purchase_price,
                )
            post_stock_transfer(transfer, created_by=owner, from_warehouse=warehouse, to_warehouse=second_wh)
            self._say("تحويل مخزون " + transfer.number)

        # تسوية جرد يدوية على صنفين.
        if not StockAdjustment.objects.filter(company=company, number="ADJ-1001").exists():
            adjustment = StockAdjustment.objects.create(
                company=company,
                branch=branch,
                kind=StockAdjustment.Kind.ADJUSTMENT,
                number="ADJ-1001",
                adjustment_date=today - timedelta(days=5),
                status=StockAdjustment.Status.DRAFT,
                notes=DEMO_MARK + " — تالف",
                created_by=owner,
            )
            for product, counted in ((products[2], "415"), (products[3], "298")):
                system_qty = self._stock_qty(product, warehouse)
                StockAdjustmentLine.objects.create(
                    adjustment=adjustment,
                    product=product,
                    system_quantity=system_qty,
                    counted_quantity=Decimal(counted),
                    unit_cost=product.purchase_price,
                )
            post_stock_adjustment(adjustment, created_by=owner, warehouse=warehouse)
            self._say("تسوية مخزون " + adjustment.number)

        # جلسة جرد كاملة: بدء ثم عدّ ثم إرسال للمراجعة ثم اعتماد.
        if not StockCountSession.objects.filter(company=company, number="CNT-1001").exists():
            session = StockCountSession.objects.create(
                company=company,
                branch=branch,
                number="CNT-1001",
                count_date=today - timedelta(days=2),
                status=StockCountSession.Status.DRAFT,
                notes=DEMO_MARK,
                created_by=ctx["sales"],
            )
            # بنود الجرد تُنشأ قبل البدء (الخدمة ترفض جلسة بلا بنود).
            for product in [p for p in products[:8] if p.tracking_mode == "NONE"][:4]:
                StockCountLine.objects.create(
                    session=session,
                    product=product,
                    system_quantity=self._stock_qty(product, warehouse),
                )
            start_count_session(session, created_by=owner, branch=branch)
            session.refresh_from_db()
            counts = []
            for line in session.lines.select_related("product")[:4]:
                counts.append({"line_id": line.pk, "counted_quantity": line.system_quantity})
            if counts:
                save_counted_quantities(session, counts=counts, user=owner)
            submit_count_session(session, created_by=owner, branch=branch)
            approve_count_session(session, created_by=owner, reason=DEMO_MARK, branch=branch)
            self._say("جلسة جرد " + session.number)

        # تقييم NRV على صنف تكلفته أعلى من صافي قيمته البيعية.
        if not InventoryValuationAssessment.objects.filter(company=company).exists():
            product = products[3]
            assessment = InventoryValuationAssessment.objects.create(
                company=company,
                branch=branch,
                warehouse=warehouse,
                product=product,
                assessment_date=today - timedelta(days=1),
                nrv_per_unit=(product.purchase_price * Decimal("0.8")).quantize(Decimal("0.0001")),
                status=InventoryValuationAssessment.Status.DRAFT,
                notes=DEMO_MARK,
                created_by=owner,
            )
            post_nrv_assessment(assessment, created_by=owner, branch=branch)
            self._say("تقييم NRV على " + product.name)

        # إذن تسليم على أمر بيع مؤكد.
        order = SalesOrder.objects.filter(company=company, number="SO-1002").first()
        if order is not None and not DeliveryNote.objects.filter(company=company, sales_order=order).exists():
            note = DeliveryNote.objects.create(
                company=company,
                branch=branch,
                sales_order=order,
                warehouse=warehouse,
                delivery_date=today - timedelta(days=1),
                status=DeliveryNote.Status.DRAFT,
                notes=DEMO_MARK,
                created_by=owner,
            )
            for order_line in order.lines.select_related("product")[:2]:
                qty = min(order_line.quantity, Decimal("5"))
                DeliveryNoteLine.objects.create(
                    delivery_note=note,
                    order_line=order_line,
                    product=order_line.product,
                    quantity=qty,
                    unit_cost=order_line.product.purchase_price,
                    total_cost=(order_line.product.purchase_price * qty).quantize(Decimal("0.01")),
                )
            post_delivery_note(note, created_by=owner, warehouse=warehouse)
            self._say("إذن تسليم على " + order.number)

        # تحويل بين مخزنين داخل نفس الفرع (المخزن الرئيسي ← مخزن الخامات).
        raw_wh = ctx["raw_warehouse"]
        if not WarehouseTransfer.objects.filter(company=company).exists():
            wh_transfer = WarehouseTransfer.objects.create(
                company=company,
                branch=branch,
                from_warehouse=warehouse,
                to_warehouse=raw_wh,
                transfer_date=today - timedelta(days=4),
                status=WarehouseTransfer.Status.DRAFT,
                notes=DEMO_MARK,
                created_by=owner,
            )
            for product, qty in ((products[4], "25"), (products[6], "10")):
                WarehouseTransferLine.objects.create(
                    transfer=wh_transfer,
                    product=product,
                    quantity=Decimal(qty),
                    unit_cost=product.purchase_price,
                )
            post_warehouse_transfer(wh_transfer, created_by=owner)
            self._say("تحويل مخازن داخلي")

    def _stock_qty(self, product, warehouse):
        from retail.models import Stock

        row = Stock.objects.filter(product=product, warehouse=warehouse).first()
        return row.quantity if row is not None else Decimal("0")

    # ------------------------------------------------ 10) المشتريات والأسعار
    def _purchasing(self, ctx):
        company, branch, _warehouse = ctx["company"], ctx["branch"], ctx["warehouse"]
        owner, products, suppliers = ctx["owner"], ctx["products"], ctx["suppliers"]
        today = self._today
        from price_lists.models import PriceList, PriceListLine
        from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
        from purchasing.services import post_purchase_invoice

        for index, supplier in enumerate(suppliers[:3]):
            number = "PINV-70" + str(index)
            if PurchaseInvoice.objects.filter(company=company, number=number).exists():
                continue
            invoice_date = today - timedelta(days=18 - index * 4)
            invoice = PurchaseInvoice.objects.create(
                company=company,
                branch=branch,
                supplier=supplier,
                number=number,
                invoice_date=invoice_date,
                due_date=invoice_date + timedelta(days=30),
                status=PurchaseInvoice.Status.DRAFT,
                created_by=owner,
            )
            purchasable = [p for p in products[:10] if p.tracking_mode == "NONE"]
            for offset in range(2):
                product = purchasable[(index * 2 + offset) % len(purchasable)]
                PurchaseInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=Decimal("20"),
                    unit_cost=product.purchase_price,
                    line_total=(product.purchase_price * Decimal("20")).quantize(Decimal("0.01")),
                )
            post_purchase_invoice(invoice, user=owner)
            self._say("فاتورة مشتريات " + invoice.number)

        # قوائم أسعار: قائمة جملة وقائمة عملاء مميزين.
        wholesale, created = PriceList.objects.get_or_create(
            company=company,
            name="قائمة الجملة",
            defaults={"kind": "SALE", "valid_from": today - timedelta(days=30), "notes": DEMO_MARK},
        )
        if created:
            for product in products[:6]:
                PriceListLine.objects.create(
                    price_list=wholesale,
                    product=product,
                    price=(product.sale_price * Decimal("0.9")).quantize(Decimal("0.01")),
                    min_quantity=Decimal("10"),
                )
        retail_list, created = PriceList.objects.get_or_create(
            company=company,
            name="قائمة التجزئة",
            defaults={"kind": "SALE", "is_default": True, "notes": DEMO_MARK},
        )
        if created:
            for product in products[:4]:
                PriceListLine.objects.create(price_list=retail_list, product=product, price=product.sale_price)
        self._say("قائمتا أسعار")

    # ------------------------------------------------- 11) المستحقات والمقدم
    def _accruals(self, ctx):
        company, branch, treasury = ctx["company"], ctx["branch"], ctx["treasury"]
        owner = ctx["owner"]
        today = self._today
        from accruals.models import Accrual, Prepayment

        if not Accrual.objects.filter(company=company).exists():
            general = get_account(company, "6000")
            accrual = record_accrual(
                company=company,
                expense_account=general,
                amount=Decimal("4200"),
                description=DEMO_MARK + " — فاتورة كهرباء لم تُستلم",
                due_date=today + timedelta(days=10),
                record_date=today - timedelta(days=5),
                created_by=owner,
                branch=branch,
            )
            record_accrual(
                company=company,
                expense_account=general,
                amount=Decimal("9000"),
                description=DEMO_MARK + " — إيجار مستحق",
                due_date=today + timedelta(days=20),
                record_date=today - timedelta(days=2),
                created_by=owner,
                branch=branch,
            )
            pay_accrual(
                accrual,
                treasury_account=treasury,
                amount=Decimal("2000"),
                payment_date=today - timedelta(days=1),
                created_by=owner,
                branch=branch,
            )
            self._say("مستحقان ودفع جزئي")

        if not Prepayment.objects.filter(company=company).exists():
            record_prepayment(
                company=company,
                expense_account=get_account(company, "6000"),
                total_amount=Decimal("12000"),
                months=12,
                start_month=today.replace(day=1),
                description=DEMO_MARK + " — تأمين سنوي مدفوع مقدمًا",
                treasury_account=treasury,
                record_date=today - timedelta(days=20),
                created_by=owner,
                branch=branch,
            )
            self._say("مصروف مقدم 12 شهرًا")

    # ------------------------------------------------------ 12) العهد والنثريات
    def _custody_petty_cash(self, ctx):
        company, branch, treasury = ctx["company"], ctx["branch"], ctx["treasury"]
        owner, employees = ctx["owner"], ctx["employees"]
        today = self._today
        from custody.models import Custody
        from petty_cash.models import PettyCashFund
        from petty_cash.services import add_expense, create_fund

        if not Custody.objects.filter(company=company).exists():
            custody = issue_custody(
                company=company,
                employee=employees[2],
                amount=Decimal("5000"),
                purpose=DEMO_MARK + " — مصاريف نقل وشحن",
                treasury_account=treasury,
                issue_date=today - timedelta(days=12),
                created_by=owner,
                branch=branch,
            )
            settle_custody(
                custody,
                lines=[
                    {
                        "expense_account": get_account(company, "6100"),
                        "amount": Decimal("1800"),
                        "receipt_ref": "إيصال نقل 118",
                    },
                    {
                        "expense_account": get_account(company, "6000"),
                        "amount": Decimal("700"),
                        "receipt_ref": "إيصال متنوعات 220",
                    },
                ],
                returned_amount=Decimal("2500"),
                treasury_account=treasury,
                settlement_date=today - timedelta(days=4),
                created_by=owner,
                branch=branch,
            )
            issue_custody(
                company=company,
                employee=employees[4],
                amount=Decimal("3000"),
                purpose=DEMO_MARK + " — عهدة مخزن",
                treasury_account=treasury,
                issue_date=today - timedelta(days=6),
                created_by=owner,
                branch=branch,
            )
            self._say("عهدتان (واحدة مسوّاة)")

        if not PettyCashFund.objects.filter(company=company).exists():
            fund = create_fund(
                company=company,
                name="صندوق نثريات المكتب",
                code="PC-01",
                custodian=employees[3],
                approved_amount=Decimal("10000"),
                initial_funding_amount=Decimal("6000"),
                funding_treasury_account=treasury,
                funding_date=today - timedelta(days=20),
                created_by=owner,
                branch=branch,
            )
            add_expense(
                fund,
                expense_account=get_account(company, "6000"),
                amount=Decimal("350"),
                description=DEMO_MARK + " — أدوات مكتبية",
                receipt_ref="إيصال 551",
                expense_date=today - timedelta(days=8),
                created_by=owner,
                branch=branch,
            )
            add_expense(
                fund,
                expense_account=get_account(company, "6000"),
                amount=Decimal("180"),
                description=DEMO_MARK + " — ضيافة",
                receipt_ref="إيصال 552",
                expense_date=today - timedelta(days=3),
                created_by=owner,
                branch=branch,
            )
            self._say("صندوق نثريات بمصروفين")

    # --------------------------------- 13) الموازنات والالتزامات والشيكات
    def _budgets_commitments_cheques(self, ctx):
        company, branch, bank = ctx["company"], ctx["branch"], ctx["bank"]
        owner = ctx["owner"]
        today = self._today
        from budgets.models import BudgetLine
        from cash_commitments.models import CashCommitment
        from cheques.models import Cheque

        fiscal_year = company.fiscal_years.order_by("-start_date").first()
        if fiscal_year is not None:
            # بنود مصروفات وإيرادات معًا: تقرير الموازنة يقارن المخطط
            # بالفعلي في الاتجاهين، وموازنة مصروفات فقط تترك نصف الشاشة فارغًا.
            expense_accounts = list(ChartOfAccount.objects.filter(company=company, kind="expense").order_by("code")[:4])
            revenue_accounts = list(ChartOfAccount.objects.filter(company=company, kind="revenue").order_by("code")[:3])
            plan = {
                **{a.pk: Decimal("20000") + Decimal(i * 3000) for i, a in enumerate(expense_accounts)},
                **{a.pk: Decimal("60000") + Decimal(i * 15000) for i, a in enumerate(revenue_accounts)},
            }
            lines = 0
            for account in expense_accounts + revenue_accounts:
                for month in range(1, 13):
                    BudgetLine.objects.update_or_create(
                        company=company,
                        fiscal_year=fiscal_year,
                        account=account,
                        month=month,
                        defaults={"amount": plan[account.pk]},
                    )
                    lines += 1
            self._say(
                f"موازنة: {lines} سطرًا على {len(expense_accounts)} حسابات مصروفات "
                f"و{len(revenue_accounts)} حسابات إيرادات"
            )

        payable = get_account(company, "2100")
        for kind, title, amount, days in (
            (CashCommitment.Type.TAX, "ضريبة القيمة المضافة — الشهر الحالي", Decimal("26500"), 9),
            (CashCommitment.Type.RENT, "إيجار المقر — الشهر القادم", Decimal("15000"), 4),
            (CashCommitment.Type.PAYROLL, "مرتبات الشهر — 8 موظفين", Decimal("88400"), 6),
            (CashCommitment.Type.OTHER, "أقساط تأمين اجتماعي", Decimal("7200"), 15),
        ):
            CashCommitment.objects.update_or_create(
                company=company,
                title=title,
                defaults={
                    "type": kind,
                    "description": DEMO_MARK,
                    "amount": amount,
                    "currency": company.currency,
                    "exchange_rate": Decimal("1"),
                    "due_date": today + timedelta(days=days),
                    "payable_account": payable,
                    "status": CashCommitment.Status.OPEN,
                    "created_by": owner,
                },
            )
        self._say("4 التزامات نقدية")

        customers, suppliers = ctx["customers"], ctx["suppliers"]
        rows = [
            (Cheque.Kind.RECEIVED, customers[0], "200145", "البنك الأهلي المصري", Decimal("18500"), 12),
            (Cheque.Kind.RECEIVED, customers[2], "200211", "بنك مصر", Decimal("9400"), 3),
            (Cheque.Kind.ISSUED, suppliers[0], "660120", "البنك التجاري الدولي", Decimal("7750"), 7),
            (Cheque.Kind.ISSUED, suppliers[1], "660187", "بنك القاهرة", Decimal("4200"), 21),
        ]
        for kind, party, number, bank_name, amount, days in rows:
            Cheque.objects.update_or_create(
                company=company,
                cheque_number=number,
                defaults={
                    "branch": branch,
                    "kind": kind,
                    "bank_name": bank_name,
                    "amount": amount,
                    "issue_date": today - timedelta(days=3),
                    "due_date": today + timedelta(days=days),
                    "status": Cheque.Status.PENDING if days > 5 else Cheque.Status.DUE,
                    "customer": party if kind == Cheque.Kind.RECEIVED else None,
                    "supplier": party if kind == Cheque.Kind.ISSUED else None,
                    "treasury_account": bank,
                },
            )
        self._say("4 شيكات (واردة وصادرة)")

    # ------------------------------------------------------------ 14) العملات
    def _currency(self, ctx):
        company = ctx["company"]
        owner = ctx["owner"]
        today = self._today
        from currency.models import ExchangeRate

        rates = {"USD": [("48.50", 30), ("48.85", 12), ("49.10", 0)], "EUR": [("52.40", 20), ("52.95", 0)]}
        for code, series in rates.items():
            currency, _ = Currency.objects.get_or_create(code=code, defaults={"name_ar": code, "symbol": code})
            for rate, days_ago in series:
                ExchangeRate.objects.get_or_create(
                    company=company,
                    currency=currency,
                    rate_date=today - timedelta(days=days_ago),
                    defaults={"rate": Decimal(rate), "created_by": owner},
                )
        self._say("أسعار صرف للدولار واليورو")

    # ------------------------------------------------------ 15) مطابقة البنك
    def _reconciliation(self, ctx):
        company, bank, owner = ctx["company"], ctx["bank"], ctx["owner"]
        today = self._today
        from reconciliation.models import BankReconciliation
        from reconciliation.services import add_statement_line, create_reconciliation

        if BankReconciliation.objects.filter(company=company).exists():
            return
        recon = create_reconciliation(
            company=company,
            treasury_account=bank,
            year=today.year,
            month=today.month,
            statement_balance=Decimal("125000"),
            created_by=owner,
        )
        for line_date, description, amount, ref in (
            (today - timedelta(days=10), "تحصيل شيك عميل", Decimal("18500"), "TRX-9001"),
            (today - timedelta(days=8), "سداد مورد", Decimal("-7750"), "TRX-9002"),
            (today - timedelta(days=6), "مصروفات بنكية", Decimal("-320"), "TRX-9003"),
        ):
            add_statement_line(
                recon=recon,
                line_date=line_date,
                description=DEMO_MARK + " — " + description,
                amount=amount,
                user=owner,
                reference=ref,
            )
        self._say("مطابقة بنك بثلاثة بنود كشف")

    # ------------------------------------------------------------- 16) الضرائب
    def _tax(self, ctx):
        company, owner = ctx["company"], ctx["owner"]
        today = self._today
        from alerts.models import TaxFilingRecord, TaxFilingSetting
        from tax.models import VatReturn
        from tax.services import create_vat_return

        # الدورية بقيمة النموذج الصغيرة (monthly) لا بحروف كبيرة: المقارنة في
        # خدمة التنبيهات نصية، والقيمة الخاطئة تُسقط التقويم على الدورية السنوية.
        TaxFilingSetting.objects.update_or_create(
            company=company, defaults={"frequency": "monthly", "due_day": 15, "enabled": True}
        )

        previous_month_end = today.replace(day=1) - timedelta(days=1)
        previous_month_start = previous_month_end.replace(day=1)
        if not VatReturn.objects.filter(company=company, period_key=f"{previous_month_start:%Y-%m}").exists():
            create_vat_return(company, previous_month_start, previous_month_end, user=owner)
            self._say("إقرار ضريبة لشهر " + f"{previous_month_start:%Y-%m}")
        else:
            _vat = VatReturn.objects.filter(company=company).first()

        # سجل التقديم للشهر الأسبق فقط: الشهر الماضي يبقى غير مقدَّم فيظهر
        # «مستحق قريبًا» في التنبيهات (وفيه إقرار مسودة في شاشة الضرائب).
        older_end = previous_month_start - timedelta(days=1)
        older_start = older_end.replace(day=1)
        TaxFilingRecord.objects.get_or_create(
            company=company,
            period_key=f"{older_start:%Y-%m}",
            defaults={
                "period_start": older_start,
                "period_end": older_end,
                "due_date": older_end + timedelta(days=15),
                "filed_by": owner,
                "notes": DEMO_MARK,
            },
        )
        self._say("سجل تقديم ضريبي")

    # --------------------------------------------------------------- 17) الزكاة
    def _zakat(self, ctx):
        company, _treasury, owner = ctx["company"], ctx["treasury"], ctx["owner"]
        today = self._today
        from integrations.models import ZakatReturn
        from integrations.services import approve_zakat, compute_zakat

        if ZakatReturn.objects.filter(company=company).exists():
            return
        zakat = ZakatReturn.objects.create(
            company=company,
            period_start=date(today.year - 1, 1, 1),
            period_end=date(today.year - 1, 12, 31),
            equity=Decimal("850000"),
            long_term_liabilities=Decimal("120000"),
            provisions=Decimal("35000"),
            fixed_assets=Decimal("310000"),
            long_term_investments=Decimal("90000"),
            adjustments=Decimal("0"),
            rate=Decimal("2.5"),
            notes=DEMO_MARK,
            created_by=owner,
        )
        # إقرار الزكاة ميزة سعودية: الشركة التجريبية مصرية، فيبقى الإقرار
        # مسودة معبأة. المحاولة تجري وتُترك رسالة الخدمة إن رفضت.
        try:
            zakat = compute_zakat(zakat)
            zakat = approve_zakat(zakat, user=owner)
            self._say("إقرار زكاة معتمد — " + str(zakat.amount))
        except Exception as exc:  # noqa: BLE001 - قيد نظامي لا يوقف الزرع
            self._say("إقرار الزكاة بقي مسودة: " + str(exc))

    # ------------------------------------------------------------ 18) الموافقات
    def _approvals(self, ctx):
        company, branch, _owner, sales = ctx["company"], ctx["branch"], ctx["owner"], ctx["sales"]
        from approvals.models import FinancialApprovalRequest
        from approvals.services import create_approval_request, submit_approval_request
        from purchasing.models import PurchaseInvoice

        if FinancialApprovalRequest.objects.filter(company=company).exists():
            return
        # الاعتماد يسبق الترحيل: الطلب يُنشأ على مستند **مسودة**. قسم المشتريات
        # يرحّل كل فواتيره، فتُنشأ هنا فاتورة مسودة مخصّصة لطلب الاعتماد.
        invoice = (
            PurchaseInvoice.objects.filter(company=company, status=PurchaseInvoice.Status.DRAFT).order_by("-id").first()
        )
        if invoice is None:
            from decimal import Decimal

            from purchasing.models import PurchaseInvoiceLine

            supplier = ctx["suppliers"][0]
            products = [p for p in ctx["products"][:10] if p.tracking_mode == "NONE"]
            invoice = PurchaseInvoice.objects.create(
                company=company,
                branch=branch,
                supplier=supplier,
                number="PINV-79",
                invoice_date=self._today - timedelta(days=2),
                due_date=self._today + timedelta(days=28),
                status=PurchaseInvoice.Status.DRAFT,
                created_by=ctx["owner"],
            )
            for offset in range(2):
                product = products[offset % len(products)]
                PurchaseInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=Decimal("10"),
                    unit_cost=product.purchase_price,
                    line_total=(product.purchase_price * Decimal("10")).quantize(Decimal("0.01")),
                )
        req = create_approval_request(
            company,
            doc_type=FinancialApprovalRequest.DocType.PURCHASE_INVOICE,
            document_id=invoice.pk,
            user=sales,
            reason=DEMO_MARK + " — تجاوز حد الشراء للفرع",
            branch=branch,
        )
        submit_approval_request(req, user=sales)
        self._say("طلب اعتماد على " + invoice.number)

    # ------------------------------------------------------- 19) أجهزة البصمة
    def _fingerprint(self, ctx):
        company, branch, _owner = ctx["company"], ctx["branch"], ctx["owner"]
        employees = ctx["employees"]
        today = self._today
        from integrations.models import DeviceToken, RawPunch
        from integrations.services import issue_device_token

        if not DeviceToken.objects.filter(company=company).exists():
            issue_device_token(company, label="جهاز بصمة المدخل الرئيسي", branch=branch, serial_number="FP-001")
            self._say("جهاز بصمة مسجل")

        if not RawPunch.objects.filter(company=company).exists():
            base = timezone.make_aware(datetime.combine(today - timedelta(days=1), time(8, 0)))
            for index, employee in enumerate(employees[:4]):
                RawPunch.objects.create(
                    company=company,
                    employee=employee,
                    branch=branch,
                    device_code=employee.device_code or employee.code,
                    punched_at=base + timedelta(minutes=index * 7),
                    punch_type=RawPunch.PunchType.IN,
                    source=RawPunch.Source.IMPORT,
                    external_id=f"DEMO-{index}",
                )
            # بصمة موظف غير مطابق لكود جهاز (لتظهر في «غير المطابقة»).
            RawPunch.objects.create(
                company=company,
                employee=None,
                branch=branch,
                device_code="UNKNOWN-99",
                punched_at=base + timedelta(minutes=30),
                punch_type=RawPunch.PunchType.IN,
                source=RawPunch.Source.IMPORT,
                external_id="DEMO-UNKNOWN",
            )
            self._say("5 بصمات (منها واحدة غير مطابقة)")

    # ---------------------------------------------------------------- 20) النقل
    def _logistics(self, ctx):
        company, branch, treasury = ctx["company"], ctx["branch"], ctx["treasury"]
        owner_user, owners, customers = ctx["owner"], ctx["owners"], ctx["customers"]
        employees = ctx["employees"]
        today = self._today
        from logistics.models import Driver, OwnerAgreement, OwnerSettlement, ShipperProfile, Trip, Vehicle, Waybill
        from logistics.services import (
            create_owner_settlement,
            post_trip_expense,
            transition_waybill,
        )

        if OwnerSettlement.objects.filter(company=company).exists():
            return

        ShipperProfile.objects.get_or_create(
            company=company,
            customer=customers[0],
            defaults={"delegate": employees[0], "notes": DEMO_MARK},
        )
        agreement, _ = OwnerAgreement.objects.get_or_create(
            company=company,
            owner=owners[0],
            defaults={
                "withholding_type": "PERCENT",
                "withholding_rate": Decimal("5"),
                "release_month": 12,
                "release_day": 31,
                "notes": DEMO_MARK,
            },
        )

        vehicles = []
        for index, (plate, model_name, capacity) in enumerate(
            (("ط ن ع 1234", "إيسوزو 2020", "5000"), ("ط ن ع 5678", "مرسيدس 2018", "12000"))
        ):
            vehicle, _ = Vehicle.objects.get_or_create(
                company=company,
                plate_number=plate,
                defaults={
                    "owner": owners[index],
                    "branch": branch,
                    "model": model_name,
                    "driver_name": employees[4 + index].full_name_ar,
                    "vehicle_type": "نقل ثقيل",
                    "capacity_kg": Decimal(capacity),
                    "status": Vehicle.Status.ACTIVE,
                    "license_expiry": today + timedelta(days=200),
                    "insurance_policy_no": f"POL-{1000 + index}",
                    "insurance_expiry": today + timedelta(days=120),
                    "odometer_km": Decimal("120000") + Decimal(index * 45000),
                    "maintenance_interval_km": Decimal("10000"),
                    "last_maintenance_km": Decimal("115000") + Decimal(index * 45000),
                },
            )
            vehicles.append(vehicle)

        drivers = []
        for index, vehicle in enumerate(vehicles):
            driver, _ = Driver.objects.get_or_create(
                company=company,
                name=employees[4 + index].full_name_ar,
                defaults={
                    "owner": owners[index],
                    "vehicle": vehicle,
                    "branch": branch,
                    "phone": f"0100000000{index}",
                    "license_number": f"LIC-{2000 + index}",
                    "is_active": True,
                },
            )
            drivers.append(driver)

        # بوالص شحن: مسودة، مؤكدة، مسلمة (قابلة للتسوية) وأخرى مفوترة.
        waybills = []
        specs = [
            ("طنطا", "القاهرة", "1500", "1200", 0),
            ("المحلة", "الإسكندرية", "2200", "1750", 1),
            ("طنطا", "المنصورة", "1800", "1400", 0),
        ]
        for index, (origin, destination, client_price, owner_price, vehicle_index) in enumerate(specs):
            waybill = Waybill.objects.filter(company=company, number=f"WB-{1001 + index}").first()
            if waybill is None:
                waybill = Waybill.objects.create(
                    company=company,
                    branch=branch,
                    number=f"WB-{1001 + index}",
                    shipper=customers[0],
                    delegate=employees[0],
                    owner=owners[vehicle_index],
                    vehicle=vehicles[vehicle_index],
                    driver=drivers[vehicle_index],
                    origin=origin,
                    destination=destination,
                    pickup_date=today - timedelta(days=12 - index * 3),
                    cargo_description=DEMO_MARK + " — بضاعة جافة",
                    pieces=Decimal("40"),
                    weight=Decimal("2500"),
                    volume=Decimal("12"),
                    client_price=Decimal(client_price),
                    owner_price=Decimal(owner_price),
                    pricing_mode=Waybill.PricingMode.SPREAD,
                    tax_rate=Decimal("14"),
                    withholding_type="PERCENT",
                    withholding_rate=Decimal("1"),
                    status=Waybill.Status.DRAFT,
                    notes=DEMO_MARK,
                    created_by=owner_user,
                )
            waybills.append(waybill)
            # الترحيل فور الإنشاء وبالتاريخ التصاعدي: قاعدة «لا مستند مرحّل
            # قبل آخر مستند من نوعه» ترفض ترحيل بوليصة أقدم من بوليصة منشأة.
            if index == 0 and waybill.status == Waybill.Status.DRAFT:
                transition_waybill(waybill.pk, Waybill.Status.CONFIRMED, company=company, actor=owner_user)
                transition_waybill(waybill.pk, Waybill.Status.IN_TRANSIT, company=company, actor=owner_user)
            if index == 1 and waybill.status == Waybill.Status.DRAFT:
                transition_waybill(waybill.pk, Waybill.Status.CONFIRMED, company=company, actor=owner_user)
                transition_waybill(waybill.pk, Waybill.Status.IN_TRANSIT, company=company, actor=owner_user)
                transition_waybill(
                    waybill.pk,
                    Waybill.Status.DELIVERED,
                    company=company,
                    actor=owner_user,
                    delivery_date=today - timedelta(days=6),
                )

        second = waybills[1]
        second.refresh_from_db()
        settlement = create_owner_settlement(
            company=company,
            branch=branch,
            owner=owners[1],
            waybill_ids=[second.pk],
            settlement_date=today - timedelta(days=2),
            treasury_account=treasury,
            claim_items=[],
            custody_items=[],
            advance_items=[],
            notes=DEMO_MARK,
            actor=owner_user,
        )
        self._say("تسوية صاحب عربية " + settlement.number)

        # رحلات ومصروفاتها.
        if not Trip.objects.filter(company=company).exists():
            trip = Trip.objects.create(
                company=company,
                branch=branch,
                vehicle=vehicles[1],
                driver=drivers[1],
                driver_name=drivers[1].name,
                origin="طنطا",
                destination="الإسكندرية",
                trip_date=today - timedelta(days=5),
                status=Trip.Status.PLANNED,
                customer=customers[0],
                revenue=Decimal("2200"),
                distance_km=Decimal("190"),
            )
            post_trip_expense(
                company=company,
                branch=branch,
                trip=trip,
                kind="FUEL",
                amount=Decimal("850"),
                expense_date=today - timedelta(days=5),
                account=get_account(company, "6100"),
                payment_source="TREASURY",
                treasury_account=treasury,
                description=DEMO_MARK + " — سولار",
                odometer_km=Decimal("165500"),
                notes=DEMO_MARK,
                actor=owner_user,
            )
            post_trip_expense(
                company=company,
                branch=branch,
                trip=trip,
                kind="TOLLS",
                amount=Decimal("120"),
                expense_date=today - timedelta(days=5),
                account=get_account(company, "6100"),
                payment_source="TREASURY",
                treasury_account=treasury,
                description=DEMO_MARK + " — كارتة طريق",
                notes=DEMO_MARK,
                actor=owner_user,
            )
            self._say("رحلة بمصروفين")

    # --------------------------------------------------------------- 21) الطبي
    def _medical(self, ctx):
        company, branch, treasury = ctx["company"], ctx["branch"], ctx["treasury"]
        owner, patients_data = ctx["owner"], PATIENTS
        doctor = ctx["doctor"]
        today = self._today
        from medical.models import (
            Appointment,
            InsuranceClaim,
            LabOrder,
            Patient,
            Prescription,
            PrescriptionLine,
            VisitInvoice,
        )
        from medical.services import (
            collect_visit_payment,
            create_visit,
            create_visit_invoice,
            decide_insurance_claim,
            dispense_prescription,
            post_visit_invoice,
            record_lab_result,
            submit_insurance_claim,
        )

        if VisitInvoice.objects.filter(company=company).exists():
            self._ensure_adjustment_item(ctx)
            return

        patients = []
        for name, phone, age, gender, insurer, coverage in patients_data:
            patient, _ = Patient.objects.get_or_create(
                company=company,
                name=name,
                defaults={
                    "created_in_branch": branch,
                    "phone": phone,
                    "age": age,
                    "gender": gender,
                    "insurance_company": insurer,
                    "insurance_policy_number": f"INS-{age}{phone[-3:]}",
                    "insurance_coverage_pct": Decimal(coverage),
                    "created_by": owner,
                },
            )
            patients.append(patient)

        department = ctx["departments"].get("CLN")
        appointments = []
        for index, patient in enumerate(patients):
            moment = timezone.make_aware(datetime.combine(today + timedelta(days=index - 1), time(10 + index, 0)))
            appointment, _ = Appointment.objects.get_or_create(
                company=company,
                patient=patient,
                appointment_date=moment,
                defaults={
                    "doctor": doctor,
                    "department": department,
                    "duration_minutes": 30,
                    "status": Appointment.Status.BOOKED,
                    "notes": DEMO_MARK,
                    "created_by": owner,
                },
            )
            appointments.append(appointment)

        # زيارة مع روشتة مصروفة من المخزون وطلب تحليل نتيجته جاهزة.
        products = ctx["products"]
        visit = create_visit(
            company=company,
            branch=branch,
            patient=patients[0],
            doctor=doctor,
            visit_date=today - timedelta(days=3),
            appointment=appointments[0] if appointments[0].status == Appointment.Status.BOOKED else None,
            diagnosis_code="J06.9",
            diagnosis="التهاب حاد بالحلق",
            temperature=Decimal("38.2"),
            pulse=96,
            blood_pressure="120/80",
            weight_kg=Decimal("82.5"),
            notes=DEMO_MARK,
            user=owner,
        )
        prescription = Prescription.objects.create(
            company=company,
            visit=visit,
            status=Prescription.Status.DRAFT,
            notes=DEMO_MARK,
            created_by=owner,
        )
        PrescriptionLine.objects.create(
            prescription=prescription,
            product=products[12],
            medicine_name=products[12].name,
            dosage="كيس مرتين يوميًا",
            duration="5 أيام",
            quantity=Decimal("2"),
            unit_sale_price=products[5].sale_price,
            external=False,
        )
        dispense_prescription(prescription.pk, company=company, actor=owner)
        lab = LabOrder.objects.create(
            company=company,
            visit=visit,
            kind=LabOrder.Kind.LAB,
            test_name="صورة دم كاملة CBC",
            price=Decimal("120"),
            status=LabOrder.Status.ORDERED,
            created_by=owner,
        )
        record_lab_result(
            lab.pk, "نتائج طبيعية — لا يوجد ارتفاع في كرات الدم البيضاء", "", company=company, actor=owner
        )

        invoice = create_visit_invoice(
            company=company,
            branch=branch,
            visit=visit,
            invoice_date=today - timedelta(days=3),
            examination_fee=Decimal("200"),
            notes=DEMO_MARK,
            user=owner,
        )
        post_visit_invoice(invoice.pk, company=company, actor=owner)
        invoice.refresh_from_db()
        if invoice.patient_share and invoice.patient_share > 0:
            collect_visit_payment(
                company=company,
                branch=branch,
                invoice=invoice,
                treasury_account=treasury,
                payment_date=today - timedelta(days=2),
                amount=invoice.patient_share,
                kind="PATIENT",
                notes=DEMO_MARK,
                user=owner,
            )

        # زيارة ثانية على مريض بتأمين: فاتورة + مطالبة مقدَّمة + قرار اعتماد جزئي.
        insured_visit = create_visit(
            company=company,
            branch=branch,
            patient=patients[2],
            doctor=doctor,
            visit_date=today - timedelta(days=2),
            appointment=None,
            diagnosis_code="J45",
            diagnosis="ربو شعبي",
            temperature=Decimal("37.0"),
            pulse=88,
            blood_pressure="110/70",
            weight_kg=Decimal("38.0"),
            notes=DEMO_MARK,
            user=owner,
        )
        insured_invoice = create_visit_invoice(
            company=company,
            branch=branch,
            visit=insured_visit,
            invoice_date=today - timedelta(days=2),
            examination_fee=Decimal("300"),
            notes=DEMO_MARK,
            user=owner,
        )
        # بند تعديل واحد (خصم) على الفاتورة الثانية لتعرض شاشة الفواتير بنود التعديل.
        from medical.models import MedicalInvoiceAdjustmentItem
        from medical.services import apply_visit_invoice_adjustments

        adjustment_item = MedicalInvoiceAdjustmentItem.objects.filter(company=company).first()
        if adjustment_item is None:
            adjustment_item = MedicalInvoiceAdjustmentItem.objects.create(
                company=company,
                patient=patients[2],
                name=DEMO_MARK + " — خصم حملة",
                kind=MedicalInvoiceAdjustmentItem.Kind.DEDUCTION,
                calc_type=MedicalInvoiceAdjustmentItem.CalcType.FIXED,
                value=Decimal("25"),
                account=get_account(company, "4310")
                if ChartOfAccount.objects.filter(company=company, code="4310").exists()
                else None,
                is_active=True,
                sort_order=1,
            )
        apply_visit_invoice_adjustments(
            insured_invoice,
            adjustments=[{"item": adjustment_item.pk, "kind": "DEDUCTION", "value": "25"}],
        )

        post_visit_invoice(insured_invoice.pk, company=company, actor=owner)
        insured_invoice.refresh_from_db()
        claim = submit_insurance_claim(insured_invoice.pk, company=company, actor=owner)
        claim = decide_insurance_claim(
            claim.pk,
            InsuranceClaim.Status.PARTIALLY_APPROVED,
            approved_amount=(insured_invoice.insurance_share * Decimal("0.7")).quantize(Decimal("0.01")),
            notes=DEMO_MARK + " — اعتماد جزئي",
            company=company,
            actor=owner,
        )
        self._say("زيارتان، روشتة، تحليل، فاتورتان، ومطالبة تأمين")

    # -------------------------------------------------------------- 22) الخدمات
    def _services(self, ctx):
        company, branch = ctx["company"], ctx["branch"]
        owner, customers, employees = ctx["owner"], ctx["customers"], ctx["employees"]
        today = self._today
        from services.models import ServiceContract, ServiceOrder
        from services.services import (
            activate_contract,
            complete_order,
            create_invoice_from_orders,
            generate_billing_cycle,
        )

        if ServiceContract.objects.filter(company=company).exists():
            # القسم موجود: تأكيد وجود أمر بمبلغ ثابت تحت الاشتراك (يغذي
            # تقرير «أوامر ثابتة معلقة تحت الاشتراك») بلا تكرار.
            self._ensure_fixed_service_order(ctx)
            return

        monthly = ServiceContract.objects.create(
            company=company,
            branch=branch,
            customer=customers[3],
            title=DEMO_MARK + " — عقد صيانة سنوي",
            service_type="صيانة",
            category="عقود",
            description="صيانة شهرية لمعدات المصنع",
            start_date=today - timedelta(days=90),
            end_date=today + timedelta(days=275),
            billing_mode=ServiceContract.BillingMode.MONTHLY,
            price=Decimal("4500"),
            total_amount=Decimal("54000"),
            tax_rate=Decimal("14"),
            billing_day=1,
            status=ServiceContract.Status.DRAFT,
            notes=DEMO_MARK,
            created_by=owner,
        )
        activate_contract(monthly.pk, owner)
        cycle, _created = generate_billing_cycle(
            monthly.pk,
            period_day=today - timedelta(days=1),
            invoice_date=today - timedelta(days=1),
            actor=ctx["sales"],
        )
        # ترحيل فاتورة الاشتراك: تقارير الخدمات تقرأ إيرادًا مرحّلًا لا مسودة.
        if cycle is not None and getattr(cycle, "sales_invoice_id", None):
            from retail.models import SalesInvoice as _SalesInvoice
            from retail.services import (
                approve_sales_invoice as _approve,
                post_sales_invoice as _post,
                submit_sales_invoice as _submit,
            )

            billing_invoice = _SalesInvoice.objects.filter(pk=cycle.sales_invoice_id).first()
            if billing_invoice is not None and billing_invoice.status == _SalesInvoice.Status.DRAFT:
                _submit(billing_invoice, user=ctx["sales"])
                _approve(billing_invoice, user=owner)
                _post(billing_invoice, created_by=owner, warehouse=ctx["warehouse"])

        one_off = ServiceContract.objects.create(
            company=company,
            branch=branch,
            customer=customers[4],
            title=DEMO_MARK + " — تركيب أجهزة",
            service_type="تركيب",
            category="مشاريع",
            description="تركيب وتشغيل أجهزة",
            start_date=today - timedelta(days=30),
            end_date=today + timedelta(days=30),
            billing_mode=ServiceContract.BillingMode.ONE_OFF,
            price=Decimal("12000"),
            total_amount=Decimal("12000"),
            tax_rate=Decimal("14"),
            status=ServiceContract.Status.DRAFT,
            notes=DEMO_MARK,
            created_by=owner,
        )
        activate_contract(one_off.pk, owner)

        orders = []
        for index in range(3):
            order = ServiceOrder.objects.create(
                company=company,
                branch=branch,
                contract=one_off,
                customer=customers[4],
                technician=employees[7],
                title=DEMO_MARK + f" — أمر شغل {index + 1}",
                description="زيارة ميدانية للتركيب",
                status=ServiceOrder.Status.IN_PROGRESS,
                priority=ServiceOrder.Priority.NORMAL,
                amount=Decimal("3000"),
                hourly_rate=Decimal("150"),
                tax_rate=Decimal("14"),
                order_date=today - timedelta(days=10 - index * 3),
                scheduled_date=today - timedelta(days=5 - index * 2),
                checklist=["فحص الموقع", "التركيب", "التسليم"],
                created_by=owner,
            )
            orders.append(order)

        # الأمر الثاني يبقى منفّذًا بلا فاتورة (يظهر في «منفذة غير مفوترة»)،
        # والثالث مفتوح مسند لفني (يظهر في «أوامر مفتوحة حسب الفني»).
        complete_order(
            orders[1].pk,
            actual_hours=Decimal("4"),
            completion_notes=DEMO_MARK + " — تم الفحص",
            actor=owner,
        )
        complete_order(
            orders[0].pk,
            actual_hours=Decimal("6"),
            completion_notes=DEMO_MARK + " — تم التركيب",
            actor=owner,
        )
        create_invoice_from_orders(
            company=company,
            order_ids=[orders[0].pk],
            invoice_date=today - timedelta(days=1),
            actor=ctx["sales"],
            branch=branch,
        )
        # أمر بمبلغ ثابت تحت الاشتراك الشهري: يُنفَّذ ولا يُفوتر منفردًا،
        # فيظهر في تقرير «أوامر ثابتة معلقة تحت الاشتراك».
        fixed_order = ServiceOrder.objects.create(
            company=company,
            branch=branch,
            contract=monthly,
            customer=customers[3],
            technician=employees[7],
            title=DEMO_MARK + " — زيارة صيانة إضافية",
            description="زيارة خارج الجدول الشهري",
            status=ServiceOrder.Status.IN_PROGRESS,
            priority=ServiceOrder.Priority.HIGH,
            amount=Decimal("1500"),
            hourly_rate=Decimal("0"),
            tax_rate=Decimal("14"),
            order_date=today - timedelta(days=4),
            scheduled_date=today - timedelta(days=3),
            created_by=owner,
        )
        complete_order(
            fixed_order.pk,
            actual_hours=Decimal("2"),
            completion_notes=DEMO_MARK + " — زيارة إضافية",
            actor=owner,
        )
        self._say("عقدان، أمرا شغل، وفاتورة من أمر منفذ")

    # --------------------------------------------------------------- 23) المطعم
    def _restaurant(self, ctx):
        company, branch = ctx["company"], ctx["branch"]
        _today = self._today
        from restaurant.models import MenuItem, RestaurantOrder
        from restaurant.services import post_restaurant_order

        for name, category, price in MENU_ITEMS:
            MenuItem.objects.get_or_create(
                company=company, name=name, defaults={"category": category, "price": Decimal(price)}
            )
        if not RestaurantOrder.objects.filter(company=company).exists():
            _pending = RestaurantOrder.objects.create(
                company=company,
                branch=branch,
                table_number="4",
                status=RestaurantOrder.Status.PENDING,
                total_amount=Decimal("105"),
                notes=DEMO_MARK,
            )
            paid = RestaurantOrder.objects.create(
                company=company,
                branch=branch,
                table_number="7",
                status=RestaurantOrder.Status.PAID,
                total_amount=Decimal("180"),
                notes=DEMO_MARK,
            )
            post_restaurant_order(paid, user=ctx["owner"])
            self._say("طلبان: منتظر ومدفوع")
        self._say(f"{len(MENU_ITEMS)} صنفًا في القائمة")

    # ------------------------------------------------------ 24) تحويلات المخازن
    def _warehouse_transfers(self, ctx):
        from warehouses.models import WarehouseTransfer, WarehouseTransferLine
        from warehouses.services import post_warehouse_transfer

        company, branch = ctx["company"], ctx["branch"]
        if WarehouseTransfer.objects.filter(company=company).exists():
            return
        transfer = WarehouseTransfer.objects.create(
            company=company,
            branch=branch,
            from_warehouse=ctx["warehouse"],
            to_warehouse=ctx["raw_warehouse"],
            transfer_date=self._today - timedelta(days=2),
            status=WarehouseTransfer.Status.DRAFT,
            notes=DEMO_MARK,
            created_by=ctx["owner"],
        )
        product = ctx["products"][6]
        WarehouseTransferLine.objects.create(
            transfer=transfer,
            product=product,
            quantity=Decimal("5"),
            unit_cost=product.purchase_price,
        )
        post_warehouse_transfer(transfer, created_by=ctx["owner"])
        self._say("تحويل مخازن " + transfer.display_number)

    # ------------------------------------------------------------- 25) الأصول
    def _assets(self, ctx):
        company, branch, treasury = ctx["company"], ctx["branch"], ctx["treasury"]
        owner = ctx["owner"]
        today = self._today
        from assets.models import Asset, AssetCategory, AssetCount as AssetCountModel
        from assets.services import (
            acquire_asset_cash,
            approve_insurance_claim,
            complete_asset_movement,
            complete_physical_inventory,
            create_asset_movement,
            create_insurance_claim,
            create_physical_inventory,
            dispose_asset,
            resolve_asset_accounts,
            run_monthly_depreciation,
            seed_asset_categories,
            update_physical_line,
        )

        if Asset.objects.filter(company=company).exists():
            self._ensure_asset_count(ctx)
            self._ensure_component_replacement(ctx)
            return
        # تمويل إضافي مخصص لشراء الأصول (الشراء النقدي يمرّ على الخزينة،
        # وبدون رصيد كافٍ يرفض النظام الترحيل).
        if not TreasuryTransaction.objects.filter(
            company=company, description="تمويل إضافي لشراء الأصول — " + DEMO_MARK
        ).exists():
            post_treasury_transaction(
                company=company,
                treasury_account=treasury,
                kind=TreasuryTransaction.Kind.RECEIPT,
                amount=Decimal("600000"),
                transaction_date=today - timedelta(days=250),
                description="تمويل إضافي لشراء الأصول — " + DEMO_MARK,
                counterpart_account=get_account(company, "3000"),
                created_by=owner,
                branch=branch,
            )
        seed_asset_categories(company)
        category = AssetCategory.objects.filter(company=company).order_by("code").first()

        # أصول مشتراة نقدًا على شهور مختلفة — فالإهلاك الشهري يختلف من أصل لآخر.
        specs = [
            ("سيارة نقل — إيسوزو", "180000", "18000", 60, 240),
            ("ماكينة تعبئة", "95000", "9500", 48, 210),
            ("حاسب مكتبي — إدارة", "14000", "1400", 36, 180),
            ("تكييف مركزي — المخزن", "42000", "4200", 60, 150),
            ("رفوف تخزين", "26000", "2600", 48, 120),
        ]
        accounts = resolve_asset_accounts(company, category)
        assets = []
        for index, (name, cost, salvage, life, days_ago) in enumerate(specs):
            asset = Asset.objects.create(
                **accounts,
                company=company,
                branch=branch,
                category=category,
                code=f"AST-{index + 1:04d}",
                name_ar=name,
                acquisition_date=today - timedelta(days=days_ago),
                depreciation_start_date=today - timedelta(days=days_ago),
                base_cost=Decimal(cost),
                original_cost=Decimal(cost),
                salvage_value=Decimal(salvage),
                useful_life_months=life,
                depreciation_method=Asset.Method.STRAIGHT_LINE,
                created_by=owner,
            )
            acquire_asset_cash(asset, treasury.pk, user=owner)
            assets.append(asset)
            self._say("أصل: " + name)

        # إهلاك شهري متسلسل لثلاثة أشهر سابقة (تصاعديًا).
        first_of_month = today.replace(day=1)
        for back in (3, 2, 1):
            _period = first_of_month - timedelta(days=1) if back == 1 else first_of_month
            year = (first_of_month - timedelta(days=back * 28)).year
            month = (first_of_month - timedelta(days=back * 28)).month
            try:
                run_monthly_depreciation(company, year, month, owner, branch)
            except Exception as exc:  # noqa: BLE001 - شهر بلا إهلاك مستحق ليس خطأ
                self._say(f"إهلاك {year}-{month:02d}: {exc}")
        self._say("إهلاك شهري لثلاثة أشهر")

        # نقل أصل بين فرعين مكتمل.
        moved = assets[2]
        movement = create_asset_movement(
            company=company,
            asset=moved,
            to_branch=ctx["second"],
            to_location="مكتب المحلة",
            movement_date=today - timedelta(days=20),
            reason=DEMO_MARK + " — نقل إلى فرع المحلة",
            user=ctx["sales"],
            branch=branch,
        )
        complete_asset_movement(movement, owner, branch)
        self._say("نقل أصل مكتمل")

        # استبعاد أصل بيعًا نقديًا.
        disposed = assets[4]
        dispose_asset(
            disposed,
            disposal_date=today - timedelta(days=10),
            proceeds=Decimal("9000"),
            treasury_account_id=treasury.pk,
            user=owner,
        )
        self._say("استبعاد أصل بعائد 9,000")

        # جلسة جرد فعلي فيها فرق واحد (أصل غير موجود في موقعه).
        inventory = create_physical_inventory(
            company=company, count_date=today - timedelta(days=5), branch=branch, user=ctx["sales"], notes=DEMO_MARK
        )
        lines = list(inventory.lines.select_related("asset").all())
        for index, line in enumerate(lines):
            update_physical_line(
                line,
                counted_branch=line.expected_branch,
                counted_location=("موقع آخر — المخزن الفرعي" if index == 0 else line.expected_location),
                counted_custodian=line.expected_custodian,
                found=index != 0,
                user=ctx["sales"],
            )
        complete_physical_inventory(inventory, owner)
        self._say("جرد فعلي بفرق واحد")

        # جرد أصول مبسّط (شاشة «الجرد الفعلي» تقرأ AssetCount لا الجرد التفصيلي).
        from assets.services import complete_asset_count, create_asset_count

        if not AssetCountModel.objects.filter(company=company).exists():
            count = create_asset_count(
                company=company,
                count_date=today - timedelta(days=3),
                user=ctx["sales"],
                notes=DEMO_MARK,
                branch=branch,
            )
            for line in count.lines.select_related("asset").all():
                line.found = True
                line.save(update_fields=["found"])
            complete_asset_count(count, owner)
            self._say("جرد أصول معتمد")

        # مطالبة تأمين على أصل تلف.
        claim = create_insurance_claim(
            assets[1],
            incident_date=today - timedelta(days=15),
            claimed_amount=Decimal("12000"),
            incident_type="DAMAGE",
            description=DEMO_MARK + " — تلف جزء من الماكينة",
            damage_loss_amount=Decimal("12000"),
            user=ctx["sales"],
            branch=branch,
        )
        approve_insurance_claim(
            claim,
            approved_amount=Decimal("10000"),
            approval_date=today - timedelta(days=7),
            user=owner,
            branch=branch,
        )
        self._say("مطالبة تأمين معتمدة على أصل")

    # ------------------------------------------------------------ 26) المرتبات
    def _payroll(self, ctx):
        company, _branch, _treasury = ctx["company"], ctx["branch"], ctx["treasury"]
        _owner = ctx["owner"]
        today = self._today
        from hr.models import PayrollCycle

        # دورة للشهر الماضي وأخرى للشهر الحالي: تقريرا ضريبة كسب العمل
        # والتأمينات يفتحان افتراضيًا على الشهر الحالي، فدورة الماضي وحدها
        # تُظهر «لا توجد دورات مرتبات».
        if PayrollCycle.objects.filter(company=company, period_start=today.replace(day=1)).exists():
            return
        for months_back in (1, 0):
            self._payroll_cycle(ctx, months_back)

    def _payroll_cycle(self, ctx, months_back):
        company, _branch, treasury = ctx["company"], ctx["branch"], ctx["treasury"]
        owner = ctx["owner"]
        today = self._today
        from hr.models import PayrollCycle, PayrollRuleSet
        from hr.services import approve_cycle, calculate_payroll_cycle, pay_payroll_cycle, post_payroll_cycle

        if months_back == 0:
            period_start = today.replace(day=1)
            period_end = today
        else:
            period_end = today.replace(day=1) - timedelta(days=1)
            period_start = period_end.replace(day=1)
        if PayrollCycle.objects.filter(company=company, period_start=period_start).exists():
            return
        cycle = PayrollCycle.objects.create(
            company=company,
            period_start=period_start,
            period_end=period_end,
            payment_date=period_end + timedelta(days=2),
            status=PayrollCycle.Status.DRAFT,
            rule_set=PayrollRuleSet.objects.filter(company=company, is_active=True).first(),
            created_by=ctx["sales"],
        )
        # فصل المهام: من يحسب الدورة لا يعتمدها. المحاسب يحسب، والمالك يعتمد
        # ويرحّل — وإلا رفض الحارس «لا يمكن لمن احتسب دورة المرتبات اعتمادها بنفسه».
        accountant = (ctx.get("users") or {}).get("demo_accountant") or owner
        calculate_payroll_cycle(cycle.pk, actor=accountant)
        cycle.refresh_from_db()
        approve_cycle(cycle.pk, actor=owner)
        post_payroll_cycle(cycle.pk, actor=owner)
        cycle.refresh_from_db()
        if cycle.status == PayrollCycle.Status.POSTED:
            try:
                pay_payroll_cycle(cycle.pk, treasury.pk, actor=owner)
            except Exception as exc:  # noqa: BLE001 - الصرف ليس شرطًا لتقرير الضريبة
                self._say("ترحيل المرتبات تم، والصرف: " + str(exc))
        self._say("دورة مرتبات لشهر " + f"{period_start:%Y-%m}")

    # ------------------------------------------------- 27) شركة سعودية تجريبية
    def _saudi_company(self, ctx):
        name = "شركة تجريبية سعودية — بيانات اختبار"
        company = Company.objects.filter(name=name).first()
        if company is None:
            company = create_company_with_setup(
                name=name,
                currency_code="SAR",
                country="SA",
                tax_number="300123456700003",
                phone="0112345678",
                address="الرياض — حي العليا",
            )
            seed_default_chart(company)
            activate_core_modules(company)
            activate_activity(company, "retail")
            seed_company_hr_defaults(company)
            # سنة مالية للسنة الحالية والسابقة: إقرار الزكاة يخص السنة الماضية
            # وإقرار القيمة المضافة يخص الشهر الماضي — كلاهما يحتاج فترة مفتوحة.
            create_fiscal_year(company, self._today.year)
            create_fiscal_year(company, self._today.year - 1)
            self._say("أُنشئت الشركة السعودية: " + company.name)

        branch = company.branches.filter(is_main=True).first()
        owner = User.objects.filter(username="demo_sa_owner").first()
        if owner is None:
            roles = seed_default_roles(company)
            owner = User.objects.create_user(
                username="demo_sa_owner",
                password=self._password,
                role=User.Role.ADMIN,
                company=company,
                branch=branch,
            )
            assign_role(owner, roles.get("admin"), company, branch)
            self._say("مدير الشركة السعودية: demo_sa_owner")

        try:
            from tax.services import seed_tax_codes, seed_wht_rates

            seed_tax_codes(company)
            seed_wht_rates(company)
        except Exception as exc:  # noqa: BLE001
            self._say("أكواد الضريبة السعودية: " + str(exc))

        # إقرار زكاة معتمد — مسموح للشركات السعودية فقط.
        from integrations.models import ZakatReturn
        from integrations.services import approve_zakat, compute_zakat

        if not ZakatReturn.objects.filter(company=company).exists():
            zakat = ZakatReturn.objects.create(
                company=company,
                period_start=date(self._today.year - 1, 1, 1),
                period_end=date(self._today.year - 1, 12, 31),
                equity=Decimal("1200000"),
                long_term_liabilities=Decimal("150000"),
                provisions=Decimal("40000"),
                fixed_assets=Decimal("420000"),
                long_term_investments=Decimal("120000"),
                adjustments=Decimal("0"),
                rate=Decimal("2.5"),
                notes=DEMO_MARK,
                created_by=ctx["sales"] if ctx.get("sales") else None,
            )
            zakat = compute_zakat(zakat)
            zakat = approve_zakat(zakat, user=owner)
            self._say("إقرار زكاة معتمد — " + str(zakat.amount) + " ريال")

        # إقرار قيمة مضافة سعودي للشهر الماضي.
        from tax.models import VatReturn
        from tax.services import create_vat_return

        previous_end = self._today.replace(day=1) - timedelta(days=1)
        previous_start = previous_end.replace(day=1)
        if not VatReturn.objects.filter(company=company, period_key=f"{previous_start:%Y-%m}").exists():
            create_vat_return(company, previous_start, previous_end, user=owner)
            self._say("إقرار ضريبة قيمة مضافة سعودي لشهر " + f"{previous_start:%Y-%m}")

    def _ensure_component_replacement(self, ctx):
        """استبدال مكوّن أصل مرة واحدة — يغذي «سجل استبدالات المكونات»."""
        from assets.models import Asset, AssetComponent, AssetReplacement
        from assets.services import replace_component

        company, treasury = ctx["company"], ctx["treasury"]
        if AssetReplacement.objects.filter(asset__company=company).exists():
            return
        asset = Asset.objects.filter(company=company, status=Asset.Status.ACTIVE).order_by("code").first()
        if asset is None:
            return
        old = AssetComponent.objects.create(
            asset=asset,
            code="C-COMP",
            name_ar="ضاغط التبريد (قديم)",
            original_cost=Decimal("8000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_start_date=asset.depreciation_start_date,
            status=AssetComponent.Status.ACTIVE,
        )
        replace_component(
            asset,
            old,
            replacement_date=self._today - timedelta(days=12),
            new_code="C-COMP-N",
            new_name="ضاغط التبريد (جديد)",
            new_cost=Decimal("11000"),
            new_life_months=72,
            new_salvage=Decimal("0"),
            purchase_source="CASH",
            treasury_account_id=treasury.pk,
            warranty=False,
            user=ctx["owner"],
        )
        self._say("استبدال مكوّن أصل")

    def _ensure_asset_count(self, ctx):
        """جرد أصول (AssetCount) موجود حتى لو الأصول نفسها مزروعة بالفعل."""
        from assets.models import AssetCount
        from assets.services import complete_asset_count, create_asset_count

        company, branch = ctx["company"], ctx["branch"]
        if AssetCount.objects.filter(company=company).exists():
            return
        count = create_asset_count(
            company=company,
            count_date=self._today - timedelta(days=3),
            user=ctx["sales"],
            notes=DEMO_MARK,
            branch=branch,
        )
        for line in count.lines.all():
            line.found = True
            line.save(update_fields=["found"])
        complete_asset_count(count, ctx["owner"])
        self._say("جرد أصول معتمد")

    def _ensure_fixed_service_order(self, ctx):
        from services.models import ServiceContract, ServiceOrder
        from services.services import complete_order

        company, branch = ctx["company"], ctx["branch"]
        if ServiceOrder.objects.filter(company=company, title__contains="زيارة صيانة إضافية").exists():
            return
        contract = ServiceContract.objects.filter(
            company=company, billing_mode=ServiceContract.BillingMode.MONTHLY
        ).first()
        if contract is None:
            return
        order = ServiceOrder.objects.create(
            company=company,
            branch=branch,
            contract=contract,
            customer=contract.customer,
            technician=ctx["employees"][7],
            title=DEMO_MARK + " — زيارة صيانة إضافية",
            description="زيارة خارج الجدول الشهري",
            status=ServiceOrder.Status.IN_PROGRESS,
            priority=ServiceOrder.Priority.HIGH,
            amount=Decimal("1500"),
            hourly_rate=Decimal("0"),
            tax_rate=Decimal("14"),
            order_date=self._today - timedelta(days=4),
            scheduled_date=self._today - timedelta(days=3),
            created_by=ctx["owner"],
        )
        complete_order(order.pk, actual_hours=Decimal("2"), completion_notes=DEMO_MARK, actor=ctx["owner"])
        self._say("أمر ثابت تحت الاشتراك")

    def _ensure_adjustment_item(self, ctx):
        from medical.models import MedicalInvoiceAdjustmentItem, Patient

        company = ctx["company"]
        if MedicalInvoiceAdjustmentItem.objects.filter(company=company).exists():
            return
        patient = Patient.objects.filter(company=company).order_by("pk").first()
        if patient is None:
            return
        account = ChartOfAccount.objects.filter(company=company, code="4310").first() or get_account(company, "4100")
        MedicalInvoiceAdjustmentItem.objects.create(
            company=company,
            patient=patient,
            name=DEMO_MARK + " — خصم حملة",
            kind=MedicalInvoiceAdjustmentItem.Kind.DEDUCTION,
            calc_type=MedicalInvoiceAdjustmentItem.CalcType.FIXED,
            value=Decimal("25"),
            account=account,
            is_active=True,
            sort_order=1,
        )
        self._say("بند تعديل فاتورة طبية")

    def _clear_caches(self, company):
        """التنبيهات وفترات التقويم الضريبي مخزّنة: تعديل البيانات مباشرة من
        الأمر لا يمرّ على نقطة الحفظ التي تُفرّغ الكاش، فتبقى الشاشة فاضية."""
        from django.core.cache import cache

        from core.cache_utils import alerts_cache_key, tax_periods_cache_key

        cache.delete(tax_periods_cache_key(company.pk))
        for branch in company.branches.all():
            cache.delete(alerts_cache_key(company.pk, branch.pk))
        cache.delete(alerts_cache_key(company.pk, None))

    # ----------------------------------------------------------------- الملخص
    def _summary(self, ctx):
        company = ctx.get("company")
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("تم زرع شركة العرض: " + (company.name if company else self._company_name)))
        if self._done:
            self.stdout.write("  الأقسام التي نُفِّذت: " + "، ".join(self._done))
        if getattr(self, "_failed", None):
            self.stdout.write(self.style.WARNING("  أقسام لم تُنفَّذ (فشلت وتم تخطّيها):"))
            for label, message in self._failed:
                self.stdout.write(self.style.WARNING("   - " + label + ": " + message))
        if company is not None:
            counts = {
                "عملاء": Customer.objects.filter(company=company).count(),
                "موردون": Supplier.objects.filter(company=company).count(),
                "أصناف": company_products_count(company),
                "فواتير بيع": count_of(company, "retail", "SalesInvoice"),
                "أوامر بيع": count_of(company, "retail", "SalesOrder"),
                "عروض أسعار": count_of(company, "retail", "SalesQuotation"),
                "قيود محاسبية": JournalEntry.objects.filter(company=company).count(),
                "موظفون": Employee.objects.filter(company=company).count(),
                "مستشفى/مرضى": count_of(company, "medical", "Patient"),
                "بوالص نقل": count_of(company, "logistics", "Waybill"),
                "عقود خدمة": count_of(company, "services", "ServiceContract"),
            }
            self.stdout.write("  " + " | ".join(f"{k}: {v}" for k, v in counts.items()))
        self.stdout.write("")
        self.stdout.write(self.style.WARNING("بيانات الدخول:"))
        self.stdout.write("  مدير النظام: demo_owner")
        self.stdout.write("  مبيعات: demo_sales")
        self.stdout.write("  محاسب: demo_accountant")
        self.stdout.write("  كلمة السر: القيمة التي مرّرتها بـ--password (لا تُطبع هنا عمدًا).")
        self.stdout.write("")
        self.stdout.write("هذه بيانات عرض فقط على قاعدة تطوير — لا تُستخدم في الإنتاج.")


def count_of(company, app_label, model_name):
    from django.apps import apps

    return apps.get_model(app_label, model_name).objects.filter(company=company).count()


def company_products_count(company):
    from retail.models import Product

    return Product.objects.filter(company=company).count()
