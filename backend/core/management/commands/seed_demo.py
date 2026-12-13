"""زرع بيانات تجريبية واقعية لشركة عرض واحدة: شركة النور للتجارة والتوزيع.

الغرض: يفتح المالك البرنامج على قاعدة فارغة فيجد شاشات فيها أرقام، لا «لا توجد
بيانات». كل البيانات تُبنى عبر خدمات البرنامج نفسها (post_journal،
create_opening_stock، approve/post_sales_invoice) فلا قيود يدوية ولا صفوف مخترعة.

الحراسة أولًا: لو فيه أي شركة أو أي قيد محاسبي في القاعدة، الأمر يرفض ولا يلمس
شيئًا، لأن الزرع على بيانات حقيقية يفسدها. `--force` للمطوّر على قاعدة اختبار
فقط، ومطبوع بتحذير صريح.

كل خطوة تُطبع بالعربي قبل تنفيذها، وأي فشل يقول في أي خطوة توقف وبأي رسالة.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import get_account, seed_default_chart
from core.models import Branch, Company, User
from core.services import create_company_with_setup, create_fiscal_year
from hr.models import Employee
from hr.services import seed_company_hr_defaults
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import (
    approve_sales_invoice,
    compute_invoice_totals,
    create_customer_receipt,
    create_opening_stock,
    post_sales_invoice,
    submit_sales_invoice,
)
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction
from warehouses.models import Warehouse

CUSTOMERS = [
    ("شركة الأمل للتجارة والتوزيع", "طنطا", "01001234567"),
    ("مؤسسة النخيل للمقاولات", "المحلة الكبرى", "01102345678"),
    ("سوبر ماركت الوفاء", "طنطا", "01203456789"),
    ("شركة الدلتا للتوريدات الغذائية", "المنصورة", "01004567890"),
    ("محمد عبد الرحمن - تاجر جملة", "كفر الزيات", "01105678901"),
    ("مؤسسة السلام للمطاعم", "زفتى", "01206789012"),
]

SUPPLIERS = [
    ("شركة النيل للصناعات الغذائية", "القاهرة", "0223456789"),
    ("مطاحن وسط الدلتا", "طنطا", "0403334455"),
    ("شركة الصفا للزيوت", "الإسكندرية", "0344556677"),
    ("مؤسسة الريف للتعبئة", "المحلة الكبرى", "0405556677"),
]

# (كود، الاسم، سعر البيع، سعر الشراء، الكمية الافتتاحية)
PRODUCTS = [
    ("RICE-5", "أرز مصري ٥ كجم", "185.00", "150.00", "240"),
    ("SUGAR-1", "سكر أبيض ١ كجم", "38.00", "31.00", "600"),
    ("OIL-1", "زيت طعام ١ لتر", "72.00", "60.00", "420"),
    ("TEA-250", "شاي ناعم ٢٥٠ جم", "55.00", "44.00", "300"),
    ("PASTA-400", "مكرونة ٤٠٠ جم", "22.00", "17.00", "480"),
    ("BEANS-1", "فول مدمس ١ كجم", "34.00", "27.00", "360"),
    ("LENTIL-1", "عدس أصفر ١ كجم", "46.00", "38.00", "240"),
    ("GHEE-1", "سمن نباتي ١ كجم", "98.00", "82.00", "150"),
    ("SOAP-6", "صابون تواليت ٦ قطع", "64.00", "51.00", "180"),
    ("DETERG-1", "مسحوق غسيل ١ كجم", "88.00", "72.00", "200"),
    ("TOMATO-400", "صلصة طماطم ٤٠٠ جم", "26.00", "20.00", "420"),
    ("MILK-1", "لبن بودرة ١ كجم", "210.00", "178.00", "120"),
]

EMPLOYEES = [
    ("EMP-001", "أحمد السيد عبد الله", "12500"),
    ("EMP-002", "منى إبراهيم الشرقاوي", "9800"),
    ("EMP-003", "مصطفى كمال الدين", "8400"),
    ("EMP-004", "هالة محمد فتحي", "7600"),
    ("EMP-005", "عمرو حسن البنا", "6900"),
    ("EMP-006", "سعاد علي منصور", "6200"),
]


class Command(BaseCommand):
    help = (
        "يزرع شركة عرض ببيانات عربية واقعية: دليل حسابات، عملاء وموردين، أصناف "
        "ومخزون افتتاحي، فواتير مبيعة معتمدة ومرحّلة بقيودها، وموظفين."
    )

    def add_arguments(self, parser):
        parser.add_argument("--name", default="شركة النور للتجارة والتوزيع", help="اسم شركة العرض")
        parser.add_argument("--password", default="Nour@2026", help="كلمة سر مستخدمي العرض")
        parser.add_argument(
            "--force",
            action="store_true",
            help="تجاوز الحراسة — للمطوّر على قاعدة اختبار فقط، ويفسد أي بيانات حقيقية.",
        )

    # ------------------------------------------------------------------ أدوات
    def _say(self, text):
        self.stdout.write("  " + text)

    def _step(self, text):
        self.stdout.write(self.style.MIGRATE_HEADING("• " + text))

    def _guard(self):
        """يرفض الزرع على أي قاعدة فيها بيانات، إلا بـ--force صريح."""
        if Company.objects.exists():
            return (
                "القاعدة فيها شركة بالفعل. الزرع التجريبي يعمل على قاعدة فارغة فقط، "
                "ولن يلمس بياناتك. للعرض: أنشئ قاعدة جديدة ثم شغّل الأمر عليها."
            )
        if JournalEntry.objects.exists():
            return "القاعدة فيها قيود محاسبية بالفعل. الزرع التجريبي لا يعمل على قاعدة فيها بيانات."
        return ""

    # ------------------------------------------------------------------ التنفيذ
    def handle(self, *args, **options):
        reason = self._guard()
        if reason and not options["force"]:
            raise CommandError(reason)
        if reason and options["force"]:
            self.stdout.write(self.style.WARNING("تحذير: تجاوزت الحراسة بـ--force على قاعدة فيها بيانات."))

        password = options["password"]
        name = options["name"]
        today = timezone.localdate()
        self._skipped = []

        with transaction.atomic():
            company = self._stage("بزرع الشركة ودليل الحسابات", lambda: self._company(name, today))
            branch = company.branches.filter(is_main=True).first()
            second = self._stage("بزرع فرعًا ثانيًا", lambda: self._second_branch(company))
            users = self._stage("بزرع المستخدمين والأدوار", lambda: self._users(company, branch, password))
            warehouse = self._stage("بزرع المخزن", lambda: self._warehouse(company, branch))
            treasury = self._stage("بزرع الخزينة النقدية", lambda: self._treasury(company, branch))
            self._stage("بزرع العملاء", lambda: self._customers(company))
            self._stage("بزرع الموردين", lambda: self._suppliers(company))
            products = self._stage(
                "بزرع الأصناف والمخزون الافتتاحي",
                lambda: self._products(company, branch, warehouse, users["owner"], today),
            )
            self._stage("بزرع الموظفين", lambda: self._employees(company, branch))
            invoices = self._stage(
                "بزرع الفواتير وأعتمدها وأرحّلها",
                lambda: self._invoices(company, branch, warehouse, products, users, today),
            )
            purchases = self._optional(
                "بزرع فواتير المشتريات (تزيد المخزون والذمم الدائنة)",
                lambda: self._purchases(company, branch, products, users["owner"], today),
            )
            receipts = self._optional(
                "بزرع مقبوضات نقدية من العملاء (تزيد الخزينة)",
                lambda: self._receipts(company, branch, treasury, users["owner"], today),
            )
            expenses = self._optional(
                "بزرع مصروفات تشغيلية (إيجار وكهرباء)",
                lambda: self._expenses(company, branch, treasury, users["owner"], today),
            )
            self._optional(
                "بزرع الموازنة السنوية (مخطط شهري لحسابات المصروفات)",
                lambda: self._budgets(company, today),
            )
            self._optional(
                "بزرع شيكات واردة وصادرة",
                lambda: self._cheques(company, branch, today),
            )
            self._optional(
                "بزرع التزامات نقدية مجدولة (ضرائب وإيجار ومرتبات)",
                lambda: self._cash_commitments(company, users["owner"], today),
            )
            # العرض التجريبي لا يُسلَّم ناقصًا: أي مرحلة تخطّيتها تُلغي الزرع
            # كله (تراجع كامل) بدل أن يفتح المالك برنامجًا نصفه فارغ ويظنه تامًّا.
            if self._skipped:
                raise CommandError(
                    "لم يكتمل الزرع، وتم التراجع عن كل ما زُرع. المراحل التي فشلت: " + " | ".join(self._skipped)
                )

        self._summary(name, users, invoices, second, purchases, receipts, expenses)

    def _stage(self, label, func):
        self._step(label + " ...")
        try:
            return func()
        except CommandError:
            raise
        except Exception as exc:  # noqa: BLE001 - رسالة عربية تقول أين توقفنا
            raise CommandError("توقفت عند: " + label + " — " + str(exc)) from exc

    def _company(self, name, today):
        company = create_company_with_setup(name=name, currency_code="EGP", country="EG")
        company.tax_number = "512-847-963"
        company.phone = "040-3331234"
        company.address = "شارع الجيش، طنطا، الغربية"
        company.save(update_fields=["tax_number", "phone", "address"])
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "retail")
        seed_company_hr_defaults(company)
        create_fiscal_year(company, today.year)
        self._say("الشركة: " + company.name + " — السنة المالية " + str(today.year))
        return company

    def _second_branch(self, company):
        return Branch.objects.create(company=company, name="فرع المحلة", address="شارع البحر، المحلة الكبرى")

    def _users(self, company, branch, password):
        roles = seed_default_roles(company)
        created = {}
        for username, role_key, label in (
            ("owner", "admin", "مدير النظام"),
            ("sales", "sales", "موظف مبيعات"),
        ):
            user = User.objects.create_user(
                username=username, password=password, role=User.Role.ADMIN, company=company, branch=branch
            )
            role = roles.get(role_key) or roles["admin"]
            assign_role(user, role, company, branch)
            created[username] = user
            self._say(label + ": " + username)
        return created

    def _warehouse(self, company, branch):
        warehouse = Warehouse.objects.filter(company=company, branch=branch).first()
        if warehouse:
            return warehouse
        warehouse = Warehouse.objects.create(
            company=company, branch=branch, code="MAIN", name="المخزن الرئيسي", is_default=True
        )
        self._say("المخزن: " + warehouse.name)
        return warehouse

    def _treasury(self, company, branch):
        """خزينة نقدية واحدة على حساب 1000 — لازمة للمقبوضات وللمصروفات."""
        account = get_account(company, "1000")
        treasury = TreasuryAccount.objects.filter(company=company, account=account).first()
        if treasury:
            return treasury
        treasury = TreasuryAccount.objects.create(
            company=company,
            name="الخزينة الرئيسية",
            kind=TreasuryAccount.Kind.CASH,
            account=account,
            branch=branch,
        )
        self._say("الخزينة: " + treasury.name)
        return treasury

    def _customers(self, company):
        created = []
        for name, city, phone in CUSTOMERS:
            created.append(
                Customer.objects.create(
                    company=company, name=name, address=city, phone=phone, credit_limit=Decimal("50000")
                )
            )
        self._say(str(len(created)) + " عميلًا")
        return created

    def _suppliers(self, company):
        created = []
        for name, city, phone in SUPPLIERS:
            created.append(Supplier.objects.create(company=company, name=name, address=city, phone=phone))
        self._say(str(len(created)) + " موردًا")
        return created

    def _products(self, company, branch, warehouse, user, today):
        created = []
        for sku, name, sale, cost, quantity in PRODUCTS:
            product = Product.objects.create(
                company=company,
                name=name,
                sku=sku,
                sale_price=Decimal(sale),
                purchase_price=Decimal(cost),
            )
            create_opening_stock(
                company=company,
                branch=branch,
                product=product,
                quantity=Decimal(quantity),
                unit_cost=Decimal(cost),
                opening_date=today - timedelta(days=60),
                warehouse=warehouse,
                notes="رصيد افتتاحي تجريبي",
                created_by=user,
            )
            created.append(product)
        self._say(str(len(created)) + " صنفًا بمخزون افتتاحي وقيده")
        return created

    def _employees(self, company, branch):
        created = []
        for code, full_name, basic in EMPLOYEES:
            created.append(
                Employee.objects.create(
                    company=company,
                    code=code,
                    full_name_ar=full_name,
                    full_name_en="",
                    branch=branch,
                    hire_date=date(2025, 3, 1),
                    basic_salary=Decimal(basic),
                    currency=company.currency,
                    is_insured=True,
                    insurance_wage=Decimal(basic),
                    payment_method="cash",
                    bank_name="",
                    bank_account="",
                    position=None,
                )
            )
        self._say(str(len(created)) + " موظفًا")
        return created

    def _invoices(self, company, branch, warehouse, products, users, today):
        customers = list(Customer.objects.filter(company=company).order_by("pk"))
        if not customers or not products:
            raise CommandError("لا عملاء أو لا أصناف — لا يمكن بناء فواتير.")
        created = []
        for index in range(12):
            customer = customers[index % len(customers)]
            invoice_date = today - timedelta(days=44 - (index * 4))
            invoice = SalesInvoice.objects.create(
                company=company,
                branch=branch,
                customer=customer,
                number="INV-" + str(1000 + index),
                invoice_date=invoice_date,
                due_date=invoice_date + timedelta(days=30),
                status=SalesInvoice.Status.DRAFT,
                payment_method=SalesInvoice.PaymentMethod.CREDIT,
                created_by=users["sales"],
                notes="فاتورة تجريبية",
            )
            for offset in range(2):
                product = products[(index + offset) % len(products)]
                SalesInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=Decimal("5") * (Decimal("1") + Decimal(str(index % 3))),
                    unit_price=product.sale_price,
                )
            compute_invoice_totals(invoice)
            submit_sales_invoice(invoice, user=users["sales"])
            approve_sales_invoice(invoice, user=users["owner"])
            post_sales_invoice(invoice, created_by=users["owner"], warehouse=warehouse)
            created.append(invoice)
            self._say("فاتورة " + invoice.number + " — " + customer.name + " — " + str(invoice.total) + " ج.م")
        return created

    def _optional(self, label, func):
        """مرحلة إضافية: تُنفَّذ، وفشلها يُسجَّل ليُلغي الزرع كله في النهاية."""
        self._step(label + " ...")
        try:
            return func()
        except Exception as exc:  # noqa: BLE001 - نكمل المراحل لنعرض كل الفشل مرة واحدة
            self._say("فشلت: " + str(exc))
            self._skipped.append(label + " — " + str(exc))
            return None

    def _purchases(self, company, branch, products, user, today):
        suppliers = list(Supplier.objects.filter(company=company).order_by("pk"))
        if not suppliers:
            raise CommandError("لا موردين")
        created = []
        for index in range(3):
            supplier = suppliers[index % len(suppliers)]
            invoice_date = today - timedelta(days=20 - (index * 5))
            invoice = PurchaseInvoice.objects.create(
                company=company,
                branch=branch,
                supplier=supplier,
                number="PINV-" + str(500 + index),
                invoice_date=invoice_date,
                due_date=invoice_date + timedelta(days=30),
                status=PurchaseInvoice.Status.DRAFT,
                created_by=user,
            )
            for offset in range(2):
                product = products[(index * 3 + offset) % len(products)]
                PurchaseInvoiceLine.objects.create(
                    invoice=invoice,
                    product=product,
                    quantity=Decimal("40"),
                    unit_cost=product.purchase_price,
                    line_total=product.purchase_price * Decimal("40"),
                )
            post_purchase_invoice(invoice, user=user)
            created.append(invoice)
            self._say("فاتورة مشتريات " + invoice.number + " — " + supplier.name + " — " + str(invoice.total) + " ج.م")
        return created

    def _receipts(self, company, branch, treasury, user, today):
        created = []
        invoices = list(
            SalesInvoice.objects.filter(company=company, status=SalesInvoice.Status.POSTED).order_by("pk")[:8]
        )
        for invoice in invoices:
            amount = invoice.total
            receipt = create_customer_receipt(
                company=company,
                branch=branch,
                customer=invoice.customer,
                treasury_account=treasury,
                amount=amount,
                receipt_date=min(today, invoice.invoice_date + timedelta(days=5)),
                notes="تحصيل تجريبي",
                allocations=[{"invoice": invoice.pk, "amount": amount}],
                created_by=user,
            )
            created.append(receipt)
            self._say("إيصال " + receipt.number + " — " + str(amount) + " ج.م")
        return created

    def _expenses(self, company, branch, treasury, user, today):
        # صرف من الخزينة عبر خدمة الخزينة لا بقيد مباشر: القيد المباشر على
        # حساب 1000 لا يحرّك رصيد الخزينة، فتصبح شاشة الخزينة (8,605) مخالفة
        # لدفتر الأستاذ (7,405) — عيب عرض لا يليق بزر تجريبي.
        general = get_account(company, "6000")
        entries = []
        for description, amount, days in (
            ("إيجار المقر - الشهر الحالي", Decimal("1000"), 6),
            ("كهرباء ومياه - الشهر الحالي", Decimal("200"), 3),
        ):
            entries.append(
                post_treasury_transaction(
                    company=company,
                    treasury_account=treasury,
                    kind=TreasuryTransaction.Kind.PAYMENT,
                    amount=amount,
                    transaction_date=today - timedelta(days=days),
                    description=description,
                    counterpart_account=general,
                    created_by=user,
                    branch=branch,
                )
            )
            self._say(description + " — " + str(amount) + " ج.م")
        return entries

    # ------------------------------------------------ موازنة وشيكات والتزامات
    def _budgets(self, company, today):
        """موازنة السنة: مبلغ مخطط شهري لكل حساب مصروف — تعطي شاشة الموازنة
        والشبكة أرقامًا حقيقية تُقارن بالمصروف الفعلي."""
        from budgets.models import BudgetLine

        fiscal_year = company.fiscal_years.order_by("-start_date").first()
        if fiscal_year is None:
            raise CommandError("لا سنة مالية للشركة")
        accounts = list(ChartOfAccount.objects.filter(company=company, kind="expense").order_by("code")[:4])
        if not accounts:
            raise CommandError("لا حسابات مصروفات في الدليل")
        monthly = [Decimal("18000.00"), Decimal("9000.00"), Decimal("45000.00"), Decimal("6000.00")]
        created = 0
        for index, account in enumerate(accounts):
            for month in range(1, 13):
                BudgetLine.objects.update_or_create(
                    company=company,
                    fiscal_year=fiscal_year,
                    account=account,
                    month=month,
                    defaults={"amount": monthly[index]},
                )
                created += 1
        self._say(f"سطور موازنة: {created} على {len(accounts)} حسابات")
        return created

    def _cheques(self, company, branch, today):
        """شيكات واردة من عملاء وصادرة لموردين بحالات مختلفة (منتظرة/مستحقة)."""
        from cheques.models import Cheque

        customers = list(Customer.objects.filter(company=company).order_by("pk")[:2])
        suppliers = list(Supplier.objects.filter(company=company).order_by("pk")[:2])
        if not customers or not suppliers:
            raise CommandError("لا عملاء أو موردين")
        bank = (
            TreasuryAccount.objects.filter(company=company, kind=TreasuryAccount.Kind.BANK).first()
            or TreasuryAccount.objects.filter(company=company).first()
        )
        rows = [
            (
                Cheque.Kind.RECEIVED,
                customers[0],
                "100245",
                "البنك الأهلي المصري",
                Decimal("12500.00"),
                10,
                Cheque.Status.PENDING,
            ),
            (Cheque.Kind.RECEIVED, customers[-1], "100311", "بنك مصر", Decimal("8400.00"), 25, Cheque.Status.DUE),
            (
                Cheque.Kind.ISSUED,
                suppliers[0],
                "550120",
                "البنك التجاري الدولي",
                Decimal("6750.00"),
                5,
                Cheque.Status.PENDING,
            ),
            (Cheque.Kind.ISSUED, suppliers[-1], "550187", "بنك القاهرة", Decimal("3200.00"), 18, Cheque.Status.DUE),
        ]
        created = 0
        for kind, party, number, bank_name, amount, days, status in rows:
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
                    "status": status,
                    "customer": party if kind == Cheque.Kind.RECEIVED else None,
                    "supplier": party if kind == Cheque.Kind.ISSUED else None,
                    "treasury_account": bank,
                },
            )
            created += 1
        self._say(f"شيكات: {created}")
        return created

    def _cash_commitments(self, company, user, today):
        """التزامات نقدية مجدولة: ضريبة وإيجار ومرتبات مستحقة على حسابات دائنة."""
        from cash_commitments.models import CashCommitment

        payable = (
            ChartOfAccount.objects.filter(company=company, code="2100").first()
            or ChartOfAccount.objects.filter(company=company, kind="liability").order_by("code").first()
        )
        if payable is None:
            raise CommandError("لا حساب دائن للالتزام")
        currency = company.currency
        rows = [
            (CashCommitment.Type.TAX, "ضريبة القيمة المضافة — نوفمبر 2026", Decimal("18500.00"), 8),
            (CashCommitment.Type.RENT, "إيجار المقر — ديسمبر 2026", Decimal("12500.00"), 2),
            (CashCommitment.Type.PAYROLL, "مرتبات نوفمبر 2026 — 8 موظفين", Decimal("79200.00"), 5),
            (CashCommitment.Type.OTHER, "أقساط تأمين اجتماعي — ديسمبر", Decimal("6400.00"), 14),
        ]
        created = 0
        for kind, title, amount, days in rows:
            CashCommitment.objects.update_or_create(
                company=company,
                title=title,
                defaults={
                    "type": kind,
                    "description": "التزام مجدول أُنشئ مع بيانات العرض التجريبي.",
                    "amount": amount,
                    "currency": currency,
                    "exchange_rate": Decimal("1"),
                    "due_date": today + timedelta(days=days),
                    "payable_account": payable,
                    "status": CashCommitment.Status.OPEN,
                    "created_by": user,
                },
            )
            created += 1
        self._say(f"التزامات نقدية: {created}")
        return created

    def _summary(self, name, users, invoices, second_branch, purchases=None, receipts=None, expenses=None):
        revenue = sum((invoice.total for invoice in invoices), Decimal("0"))
        purchase_total = sum((invoice.total for invoice in (purchases or [])), Decimal("0"))
        receipt_total = sum((receipt.amount for receipt in (receipts or [])), Decimal("0"))
        expense_total = sum((txn.amount for txn in (expenses or [])), Decimal("0"))
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("تم الزرع: " + name))
        self.stdout.write("  إيراد المبيعات: " + str(revenue) + " ج.م في " + str(len(invoices)) + " فاتورة")
        self.stdout.write("  المشتريات: " + str(purchase_total) + " ج.م في " + str(len(purchases or [])) + " فاتورة")
        self.stdout.write("  المقبوضات النقدية: " + str(receipt_total) + " ج.م")
        self.stdout.write("  المصروفات التشغيلية: " + str(expense_total) + " ج.م")
        self.stdout.write("  الفرع الثاني: " + second_branch.name)
        self.stdout.write("")
        self.stdout.write(self.style.WARNING("بيانات الدخول:"))
        self.stdout.write("  مدير النظام: owner")
        self.stdout.write("  مبيعات: sales")
        self.stdout.write("  كلمة السر للاثنين: (التي مررتها بـ--password، والافتراضي Nour@2026)")
        self.stdout.write("  غيّرها بعد العرض من شاشة المستخدمين.")
        self.stdout.write("")
        self.stdout.write("هذه بيانات عرض فقط. لا تستخدم هذه القاعدة لبيانات حقيقية.")
