"""زرع بيانات تجريبية واقعية لشركة عرض واحدة: شركة تجريبية للعرض.

الغرض: يفتح المالك البرنامج على قاعدة فارغة فيجد شاشات فيها أرقام، لا «لا توجد
بيانات». كل البيانات تُبنى عبر خدمات البرنامج نفسها (post_journal،
create_opening_stock، approve/post_sales_invoice) فلا قيود يدوية ولا صفوف مخترعة.

الحراسة أولًا: لو فيه أي شركة أو أي قيد محاسبي في القاعدة، الأمر يرفض ولا يلمس
شيئًا، لأن الزرع على بيانات حقيقية يفسدها. `--force` للمطوّر على قاعدة اختبار
فقط، ومطبوع بتحذير صريح.

كل خطوة تُطبع بالعربي قبل تنفيذها، وأي فشل يقول في أي خطوة توقف وبأي رسالة.
"""

from __future__ import annotations

import os

from datetime import date, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import get_account, seed_default_chart
from core.entitlements import EntitlementError
from core.models import Branch, Company, Period, User
from core.services import create_company_with_setup, create_fiscal_year
from hr.models import Employee
from hr.services import seed_company_hr_defaults
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier
from permissions.services import assign_role, seed_default_roles
from procurement.models import (
    CustomerRefund,
    LandedCostDocument,
    LandedCostLine,
    PurchaseRequisition,
    PurchaseRequisitionLine,
    PurchaseServiceAcceptance,
    PurchaseServiceAcceptanceLine,
    SupplierRefund,
)
from procurement.services import (
    accept_service_acceptance,
    convert_requisition_to_order,
    post_customer_refund,
    post_landed_cost,
    post_supplier_refund,
    review_requisition,
    submit_requisition,
)
from purchasing.models import (
    BranchPurchasePolicy,
    GoodsReceiptLine,
    GoodsReceiptNote,
    PurchaseInvoice,
    PurchaseInvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseReturn,
    PurchaseReturnLine,
    SupplierQuote,
    SupplierQuoteLine,
    SupplierRFQ,
    SupplierRFQLine,
)
from purchasing.services import (
    approve_purchase_order,
    award_rfq,
    compute_totals,
    create_supplier_advance,
    create_supplier_payment,
    post_goods_receipt,
    post_purchase_invoice,
    post_purchase_return,
)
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
        parser.add_argument("--name", default="شركة تجريبية للعرض", help="اسم شركة العرض")
        parser.add_argument(
            "--password",
            default="",
            help="كلمة سر مستخدمي العرض (أو ADMRAIL_DEMO_PASSWORD). لا قيمة افتراضية: لا كلمة سر مكتوبة في الكود.",
        )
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

        password = (options["password"] or os.environ.get("ADMRAIL_DEMO_PASSWORD") or "").strip()
        if not password:
            raise CommandError(
                "كلمة سر مستخدمي العرض مطلوبة: مرّرها بـ--password أو اضبط ADMRAIL_DEMO_PASSWORD. "
                "لا توجد قيمة افتراضية مكتوبة في الكود."
            )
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
            self._stage(
                "بزرع مستندات دورة الشراء (أوامر، استلام، مرتجعات، عروض أسعار، مدفوعات)",
                lambda: self._purchase_documents(
                    company, branch, second, warehouse, treasury, products, users, purchases, today
                ),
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

    def _opening_date(self, company, today, days_back=60):
        """تاريخ الرصيد الافتتاحي داخل فترة مفتوحة فعلًا.

        كان «النهاردة − ٦٠ يوم»؛ في أول ٦٠ يوم من سنة جديدة يقع في السنة
        السابقة التي لا فترات مفتوحة لها، فيرفض الترحيل. التاريخ يُقصّ على
        بداية أول فترة مفتوحة، ولو مفيش فترة مفتوحة يُترك كما هو (الشركة
        تُنشأ بسنة مالية مفتوحة قبل هذه المرحلة).
        """
        computed = today - timedelta(days=days_back)
        first_open = (
            Period.objects.filter(fiscal_year__company=company, is_closed=False)
            .order_by("start_date")
            .values_list("start_date", flat=True)
            .first()
        )
        if first_open is None:
            return computed
        return max(computed, first_open)

    def _company(self, name, today):
        company = create_company_with_setup(name=name, currency_code="EGP", country="EG")
        company.tax_number = "512-847-963"
        company.phone = "040-3331234"
        company.address = "شارع الجيش، طنطا، الغربية"
        company.save(update_fields=["tax_number", "phone", "address"])
        seed_default_chart(company)
        activate_core_modules(company)
        # كل الأنشطة مفعّلة: شركة العرض تُفحص على كل الشاشات، وموديول غير
        # مفعّل يرد 403 فيبدو كأن صلاحيات المالك ناقصة.
        blocked = []
        for activity in ("retail", "services", "logistics", "medical", "restaurant", "contracting"):
            try:
                activate_activity(company, activity)
            except EntitlementError as exc:
                # الترخيص مش عيب بيانات: الشركة بتطلع بلا موديولات، فالرسالة
                # لازم تبان لوحدها مش تتوه وسط سطور الزرع.
                blocked.append(activity + " — " + str(exc))
            except Exception as exc:  # noqa: BLE001 - نشاط غير معروف لا يوقف الزرع
                self._say("تخطّي النشاط " + activity + ": " + str(exc))
        self._warn_blocked_activities(blocked)
        # الترخيص مش عيب بيانات: شركة بلا موديول retail تُنشئ فواتير لا يمكن
        # اعتمادها (user_has_permission تُرجع False لموديول غير مفعّل قبل أن
        # تقرأ الصلاحية)، فينتهي الزرع برسالة صلاحيات مضللة وقاعدة نصف مزروعة.
        # نرفض الآن: الزرع كله في معاملة واحدة فيتراجع، والرسالة تقول السبب
        # الحقيقي والخطوة المطلوبة.
        if blocked:
            raise CommandError(
                "الزرع لم يبدأ: أنشطة لازمة للعرض لم تُفعّل — "
                + " | ".join(blocked)
                + "\nركّب ترخيصًا يشملها (أو شغّل بـLICENSE_ENFORCEMENT=off على قاعدة اختبار) ثم أعد الزرع."
            )
        seed_company_hr_defaults(company)
        # السنة السابقة مفتوحة أيضًا: كل تواريخ الزرع مشتقة من «النهاردة − N»
        # (رصيد افتتاحي −٦٠، فواتير −٤٤)، وفي أول أسابيع السنة الجديدة تقع في
        # السنة السابقة، فبلا فترات مفتوحة لها يرفض الترحيل.
        previous_year = today.year - 1
        if not company.fiscal_years.filter(start_date__year=previous_year).exists():
            create_fiscal_year(company, previous_year)
        create_fiscal_year(company, today.year)
        self._say("الشركة: " + company.name + " — السنة المالية " + str(today.year))
        return company

    def _warn_blocked_activities(self, blocked):
        """تحذير واضح: شركة بلا موديولات بسبب الترخيص — مش خطأ بيانات صامت."""
        if not blocked:
            return
        self.stdout.write(
            self.style.WARNING(
                "\n"
                "="
                * 72
                + "\nتحذير: أنشطة لم تُفعّل — ترخيص الجهاز مش بيشملها.\n"
                + "الشركة اتعملت، لكن موديولات الأنشطة دي **ناقصة**:\n  "
                + "\n  ".join(blocked)
                + "\nركّب ترخيصًا يشملها ثم فعّلها من شاشة الأنشطة.\n"
                + "=" * 72
                + "\n"
            )
        )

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
                opening_date=self._opening_date(company, today),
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

    def _purchase_documents(self, company, branch, second, warehouse, treasury, products, users, invoices, today):
        """مستندات دورة الشراء كاملة على شركة العرض.

        كل مستند يُنشأ عبر خدمة البرنامج نفسها (اعتماد أمر، ترحيل استلام،
        ترحيل مرتجع، ترسية عرض…) فلا حالة مخترعة ولا قيد يدوي. المنشئ
        «sales» والمعتمد «owner» حتى لا يصطدم المستند بحارس فصل الأدوار
        (prevent_self_approval مفعّل افتراضيًا).
        """
        creator = users["sales"]
        approver = users["owner"]
        suppliers = list(Supplier.objects.filter(company=company).order_by("pk"))
        if len(suppliers) < 4 or len(invoices) < 3:
            raise CommandError("بيانات الموردين أو فواتير الشراء غير كافية لدورة الشراء")

        def new_order(supplier, specs, days_ago, approve=True):
            order = PurchaseOrder.objects.create(
                company=company,
                branch=branch,
                supplier=supplier,
                order_date=today - timedelta(days=days_ago),
                status=PurchaseOrder.Status.DRAFT,
                created_by=creator,
            )
            for product, quantity in specs:
                quantity = Decimal(quantity)
                PurchaseOrderLine.objects.create(
                    order=order,
                    product=product,
                    quantity=quantity,
                    unit_cost=product.purchase_price,
                    line_total=(product.purchase_price * quantity).quantize(Decimal("0.01")),
                )
            totals = compute_totals(list(order.lines.all()))
            order.subtotal, order.tax_total, order.total = totals["subtotal"], totals["tax_total"], totals["total"]
            order.save(update_fields=["subtotal", "tax_total", "total"])
            if approve:
                approve_purchase_order(order, user=approver)
            return order

        # 1) أوامر شراء: معتمد بلا استلام، معتمد باستلام جزئي، ومسودة.
        order_open = new_order(suppliers[0], [(products[0], "30"), (products[1], "60")], 9)
        order_partial = new_order(suppliers[1], [(products[2], "50"), (products[3], "40")], 14)
        order_draft = new_order(suppliers[2], [(products[4], "80")], 3, approve=False)
        self._say("أوامر شراء: " + ", ".join(o.display_number for o in (order_open, order_partial, order_draft)))

        # 2) إذن استلام جزئي على الأمر الثاني (نصف الكميات).
        grn = GoodsReceiptNote.objects.create(
            company=company,
            branch=branch,
            supplier=order_partial.supplier,
            purchase_order=order_partial,
            warehouse=warehouse,
            receipt_date=today - timedelta(days=6),
            received_by=creator,
            received_by_name="أمين المخزن",
            status=GoodsReceiptNote.Status.DRAFT,
            created_by=creator,
        )
        for pol in order_partial.lines.all():
            GoodsReceiptLine.objects.create(
                goods_receipt=grn,
                purchase_order_line=pol,
                product=pol.product,
                received_quantity=(pol.quantity / 2).quantize(Decimal("0.001")),
                unit_cost=pol.unit_cost,
            )
        post_goods_receipt(grn, user=approver)
        self._say("إذن استلام " + grn.display_number + " على " + order_partial.display_number)

        # 3) مرتجع موردين على أول فاتورة شراء (5 وحدات من أول بند).
        invoice = invoices[0]
        invoice_line = invoice.lines.select_related("product").order_by("pk").first()
        if invoice_line is None:
            raise CommandError("فاتورة الشراء الأولى بلا بنود")
        return_qty = Decimal("5")
        purchase_return = PurchaseReturn.objects.create(
            company=company,
            branch=branch,
            supplier=invoice.supplier,
            purchase_invoice=invoice,
            return_date=today - timedelta(days=4),
            status=PurchaseReturn.Status.DRAFT,
            notes="مرتجع تجريبي — تالف أثناء النقل",
            created_by=creator,
        )
        return_line_total = (invoice_line.unit_cost * return_qty).quantize(Decimal("0.01"))
        PurchaseReturnLine.objects.create(
            purchase_return=purchase_return,
            product=invoice_line.product,
            invoice_line=invoice_line,
            quantity=return_qty,
            unit_cost=invoice_line.unit_cost,
            tax_rate=invoice_line.tax_rate,
            line_total=return_line_total,
        )
        return_tax = (return_line_total * invoice_line.tax_rate / Decimal("100")).quantize(Decimal("0.01"))
        purchase_return.subtotal = return_line_total
        purchase_return.tax_total = return_tax
        purchase_return.total = return_line_total + return_tax
        purchase_return.save(update_fields=["subtotal", "tax_total", "total"])
        post_purchase_return(purchase_return, user=approver)
        self._say("مرتجع موردين " + purchase_return.display_number + " على " + invoice.display_number)

        # 4) دفعة موردين على الفاتورة الثانية.
        invoice_two = invoices[1]
        payment_amount = Decimal("1000")
        payment = create_supplier_payment(
            company=company,
            branch=branch,
            supplier=invoice_two.supplier,
            treasury_account=treasury,
            payment_date=today - timedelta(days=2),
            amount=payment_amount,
            notes="دفعة تجريبية على الحساب",
            user=approver,
            allocations=[{"invoice": invoice_two.pk, "amount": payment_amount}],
        )
        self._say("دفعة موردين " + payment.display_number + " — " + str(payment_amount) + " ج.م")

        # 5) دفعة مقدمة لمورّد رابع.
        advance = create_supplier_advance(
            company=company,
            branch=branch,
            supplier=suppliers[3],
            treasury_account=treasury,
            amount=Decimal("1500"),
            advance_date=today - timedelta(days=8),
            notes="دفعة مقدمة تجريبية قبل التوريد",
            user=approver,
        )
        self._say("دفعة مقدمة " + advance.display_number + " — 1500 ج.م")

        # 6) طلب عروض أسعار بعروض من ثلاثة موردين ثم ترسية الأفضل.
        rfq = SupplierRFQ.objects.create(
            company=company,
            branch=branch,
            number="RFQ-1001",
            title="خامات تعبئة — الربع الأول",
            rfq_date=today - timedelta(days=12),
            needed_by=today + timedelta(days=10),
            status=SupplierRFQ.Status.SENT,
            notes="مقارنة سعر ومدة توريد",
            created_by=creator,
        )
        rfq_lines = [
            SupplierRFQLine.objects.create(rfq=rfq, product=products[5], quantity=Decimal("120")),
            SupplierRFQLine.objects.create(rfq=rfq, product=products[6], quantity=Decimal("80")),
        ]
        quotes = []
        for index, supplier in enumerate(suppliers[:3]):
            quote = SupplierQuote.objects.create(
                rfq=rfq,
                supplier=supplier,
                status=SupplierQuote.Status.SENT,
                delivery_days=3 + index,
                valid_until=today + timedelta(days=15),
            )
            for rfq_line in rfq_lines:
                SupplierQuoteLine.objects.create(
                    quote=quote,
                    rfq_line=rfq_line,
                    unit_price=(rfq_line.product.purchase_price + Decimal(index * 2)).quantize(Decimal("0.01")),
                )
            quotes.append(quote)
        rfq.status = SupplierRFQ.Status.QUOTED
        rfq.save(update_fields=["status"])
        awarded_order = award_rfq(rfq, quote_id=quotes[0].pk, user=approver)
        self._say("طلب عروض أسعار " + rfq.display_number + " — 3 عروض، رُسّي على " + quotes[0].supplier.name)

        # 7) طلب عروض ثانٍ مُرسل بلا عروض بعد (حالة «مُرسل»).
        rfq_sent = SupplierRFQ.objects.create(
            company=company,
            branch=branch,
            number="RFQ-1002",
            title="مستلزمات نظافة — دفعة ثانية",
            rfq_date=today - timedelta(days=5),
            needed_by=today + timedelta(days=20),
            status=SupplierRFQ.Status.SENT,
            created_by=creator,
        )
        SupplierRFQLine.objects.create(rfq=rfq_sent, product=products[8], quantity=Decimal("200"))
        self._say("طلب عروض أسعار " + rfq_sent.display_number + " (مُرسل)")

        # 8) طلبات شراء داخلية: مقدَّم ومراجَع، وثالث محوَّل إلى أمر شراء.
        def new_requisition(department, purpose, product, quantity, days_ago):
            req = PurchaseRequisition.objects.create(
                company=company,
                branch=branch,
                requisition_date=today - timedelta(days=days_ago),
                department=department,
                purpose=purpose,
                status=PurchaseRequisition.Status.DRAFT,
                requester=creator,
                created_by=creator,
            )
            line_total = (product.purchase_price * Decimal(quantity)).quantize(Decimal("0.01"))
            PurchaseRequisitionLine.objects.create(
                requisition=req,
                product=product,
                quantity=Decimal(quantity),
                estimated_unit_cost=product.purchase_price,
                line_total=line_total,
            )
            req.total = line_total
            req.save(update_fields=["total"])
            return req

        req_submitted = new_requisition("المخازن", "نقص مخزون السكر قبل الموسم", products[1], "100", 10)
        submit_requisition(req_submitted, user=creator)
        req_reviewed = new_requisition("المبيعات", "تغطية طلبات العملاء على الزيت", products[2], "60", 8)
        submit_requisition(req_reviewed, user=creator)
        review_requisition(req_reviewed, user=approver)
        req_converted = new_requisition("المخازن", "إعادة طلب المكرونة", products[4], "150", 3)
        submit_requisition(req_converted, user=creator)
        review_requisition(req_converted, user=approver)
        convert_requisition_to_order(req_converted, suppliers[4 % len(suppliers)], user=approver)
        self._say("طلبات شراء داخلية: مقدَّم، مراجَع، ومحوَّل إلى أمر شراء")

        # 9) سياسة شراء لفرع المحلة: مفعّلة على موردين معتمدين فقط.
        policy = BranchPurchasePolicy.objects.create(
            company=company,
            branch=second,
            purchasing_enabled=True,
            notes="الشراء من موردين معتمدين فقط",
        )
        policy.allowed_suppliers.set(suppliers[:2])
        self._say("سياسة شراء فرع المحلة — موردان معتمدان")

        # 10) تكاليف إضافية على الفاتورة الثالثة (شحن).
        invoice_three = invoices[2]
        landed = LandedCostDocument.objects.create(
            company=company,
            branch=branch,
            purchase_invoice=invoice_three,
            supplier=invoice_three.supplier,
            document_date=today - timedelta(days=1),
            allocation_basis=LandedCostDocument.Basis.VALUE,
            status=LandedCostDocument.Status.DRAFT,
            notes="نقل من الإسكندرية",
            created_by=creator,
        )
        LandedCostLine.objects.create(
            document=landed,
            kind=LandedCostLine.Kind.FREIGHT,
            description="نقل وشحن",
            amount=Decimal("300"),
        )
        landed.total_amount = Decimal("300")
        landed.save(update_fields=["total_amount"])
        post_landed_cost(landed, user=approver)
        self._say("تكاليف إضافية " + landed.display_number + " — 300 ج.م على " + invoice_three.display_number)

        # 11) استلام خدمة: أمر شراء لخدمة صيانة ثم اعتماد استلامها.
        service_product = Product.objects.create(
            company=company,
            sku="SRV-MAINT",
            name="صيانة معدات المخزن",
            sale_price=Decimal("0"),
            purchase_price=Decimal("2500"),
            is_service=True,
        )
        service_order = new_order(suppliers[0], [(service_product, "1")], 11)
        acceptance = PurchaseServiceAcceptance.objects.create(
            company=company,
            branch=branch,
            supplier=service_order.supplier,
            purchase_order=service_order,
            acceptance_date=today - timedelta(days=2),
            status=PurchaseServiceAcceptance.Status.DRAFT,
            notes="تمت الصيانة واختبار المعدات",
            created_by=creator,
        )
        for pol in service_order.lines.all():
            PurchaseServiceAcceptanceLine.objects.create(
                acceptance=acceptance,
                purchase_order_line=pol,
                quantity_accepted=pol.quantity,
            )
        accept_service_acceptance(acceptance, user=approver)
        self._say("استلام خدمة " + acceptance.display_number + " — صيانة معدات المخزن")

        # 12) استرداد نقدي لعميل من أول إيصال تحصيل.
        receipt = SalesInvoice.objects.filter(company=company, status=SalesInvoice.Status.POSTED).order_by("pk").first()
        if receipt is not None:
            from retail.models import CustomerReceipt

            first_receipt = CustomerReceipt.objects.filter(company=company).order_by("pk").first()
            if first_receipt is not None:
                refund = CustomerRefund.objects.create(
                    company=company,
                    branch=branch,
                    customer=first_receipt.customer,
                    receipt=first_receipt,
                    treasury_account=treasury,
                    refund_date=today - timedelta(days=1),
                    amount=Decimal("100"),
                    status=CustomerRefund.Status.DRAFT,
                    notes="رد فرق لعميل",
                    created_by=creator,
                )
                post_customer_refund(refund, user=approver)
                self._say("استرداد عميل " + refund.display_number + " — 100 ج.م")

        # 13) استرداد نقدي من المورّد مقابل المرتجع — بحدود الرصيد المدين
        # القائم على المورّد. مرتجع على فاتورة لم تُسدد يتركنا مدينين له،
        # فقبض نقد منه يعيد فتح ذمة لم يسددها؛ الحالة دي بتتخطّى برسالة
        # واضحة بدل ما تفشل الدورة كلها وتُرجع الزرع فاضي.
        from purchasing.services import supplier_outstanding

        supplier_position = supplier_outstanding(company, purchase_return.supplier)
        debit_room = (-supplier_position).quantize(Decimal("0.01")) if supplier_position < 0 else Decimal("0")
        refund_amount = min(Decimal("100"), debit_room)
        if refund_amount <= 0:
            self._say(
                "استرداد مورد: اتخطّى — مفيش رصيد مدين قائم على "
                + purchase_return.supplier.name
                + " (المرتجع على فاتورة لم تُسدد، فالسقف صفر)"
            )
        else:
            self._create_supplier_refund(
                company, branch, treasury, purchase_return, approver, creator, today, refund_amount
            )

        return {
            "orders": [order_open, order_partial, order_draft, awarded_order],
            "return": purchase_return,
            "rfq": rfq,
        }

    def _create_supplier_refund(self, company, branch, treasury, purchase_return, approver, creator, today, amount):
        supplier_refund = SupplierRefund.objects.create(
            company=company,
            branch=branch,
            supplier=purchase_return.supplier,
            purchase_return=purchase_return,
            method=SupplierRefund.Method.CASH,
            treasury_account=treasury,
            refund_date=today - timedelta(days=1),
            amount=amount,
            status=SupplierRefund.Status.DRAFT,
            notes="تحصيل قيمة جزء من المرتجع",
            created_by=creator,
        )
        post_supplier_refund(supplier_refund, user=approver)
        self._say("استرداد مورد " + supplier_refund.display_number + " — " + str(amount) + " ج.م")
        return supplier_refund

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
        self.stdout.write("  كلمة السر للاثنين: القيمة التي مرّرتها بـ--password (لا تُطبع هنا عمدًا).")
        self.stdout.write("  غيّرها بعد العرض من شاشة المستخدمين.")
        self.stdout.write("")
        self.stdout.write("هذه بيانات عرض فقط. لا تستخدم هذه القاعدة لبيانات حقيقية.")
