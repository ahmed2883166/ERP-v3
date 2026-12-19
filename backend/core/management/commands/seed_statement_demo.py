"""بيانات تجريبية لكشف حساب الطرف وعمود فواتير بند كشف البنك.

أمر واحد يبني السيناريو كاملًا على قاعدة نضيفة:

    python manage.py seed_statement_demo

ما يبنيه:
- شركة + فرع + مستخدم admin (كلمة السر demo1234) + دليل حسابات وموديول البيع.
- عميل «عميل العرض» + صنف + فاتورة مبيعات ١٠٠ مرحّلة.
- إيصال تحصيل ١٠٠ بتوزيع يدوي ٤٠ على الفاتورة + **دفعة مقدمة ٦٠** مولودة منه.
- مورّد «مورّد العرض» + فاتورة شراء ١٠٠ + شيك صادر ٦٠ مربوط بها ومصروف.
- مطابقة بنك لشهر اليوم فيها بند كشف مطابَق بقيد إيصال العميل (ليظهر
  عمود «الفواتير» على بند الكشف).

بعد التشغيل، الشاشات المتوقعة:
- تقارير ← كشف حساب طرف ← عميل «عميل العرض»: **٣ سطور** (فاتورة ١٠٠ ·
  إيصال ١٠٠ · دفعة مقدمة ٦٠) ورصيد ختامي ٦٠، والملخص: مستحق ٦٠ ·
  دفعات مقدمة ٦٠ · الصافي ٠.
- مطابقة البنك ← مطابقة الشهر: بند الإيداع ١٠٠ مطابَق، وفي عمود
  «الفواتير» رابط الفاتورة `S-DEMO-1` بحالتها.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from accounting.services import get_account
from cheques.services import clear_cheque, create_cheque
from core.clock import today as clock_today
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
from purchasing.services import post_purchase_invoice
from reconciliation.models import BankReconciliation, StatementLine
from retail.costing import receive_stock
from retail.models import Product, SalesInvoice, SalesInvoiceLine
from retail.services import create_customer_receipt, post_sales_invoice
from treasury.models import TreasuryAccount


DEMO_COMPANY_NAME = "شركة العرض"
DEMO_USERNAME = "demo_admin"


class Command(BaseCommand):
    help = "يبني سيناريو عرض: إيصال بتوزيع جزئي + دفعة مقدمة + شيك صادر + بند كشف بنك."

    @transaction.atomic
    def handle(self, *args, **options):
        from accounting.services import seed_default_chart
        from core.models import Company

        today = clock_today()
        # idempotent: شركة العرض والمستخدم بأسماء ثابتة، والبناء يتخطى
        # المستندات الموجودة — تشغيل الأمر أكثر من مرة لا يصطدم ولا يكرر.
        company = Company.objects.filter(name=DEMO_COMPANY_NAME).first()
        if company is None:
            company = create_company_with_setup(name=DEMO_COMPANY_NAME)
            seed_default_chart(company)
            activate_core_modules(company)
            activate_activity(company, "retail")
        roles = seed_default_roles(company)
        branch = company.branches.filter(is_main=True).first()
        user = User.objects.filter(username=DEMO_USERNAME, company=company).first()
        if user is None:
            user = User.objects.create_user(
                username=DEMO_USERNAME,
                password="demo1234",
                role=User.Role.ADMIN,
                company=company,
                branch=branch,
            )
        assign_role(user, roles["admin"], company, branch)
        if SalesInvoice.objects.filter(company=company, number="S-DEMO-1").exists():
            self.stdout.write(self.style.WARNING("بيانات العرض موجودة بالفعل — لم يُضف شيء."))
            self.stdout.write(f"الشركة: {company.name} · المستخدم: {user.username} / demo1234")
            return

        customer = create_customer_with_opening(company=company, name="عميل العرض", opening_balance=0)
        supplier = create_supplier_with_opening(company=company, name="مورّد العرض", opening_balance=0)
        product = Product.objects.create(
            company=company,
            name="صنف العرض",
            sku="DEMO-SKU-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            cost_method="AVG",
            tax_rate=Decimal("0"),
        )
        receive_stock(
            company=company,
            branch=branch,
            product=product,
            quantity=Decimal("100"),
            unit_cost=Decimal("50"),
            source_type="demo_seed",
            source_id="statement-demo",
        )
        bank = TreasuryAccount.objects.create(
            company=company,
            name="بنك العرض",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(company, "1010"),
            branch=branch,
        )

        # ١) فاتورة بيع ١٠٠ + إيصال ١٠٠ (توزيع يدوي ٤٠ + مقدمة ٦٠)
        sales_invoice = SalesInvoice.objects.create(
            company=company,
            branch=branch,
            customer=customer,
            number="S-DEMO-1",
            invoice_date=today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.APPROVED,
        )
        SalesInvoiceLine.objects.create(
            invoice=sales_invoice,
            product=product,
            quantity=Decimal("1"),
            unit_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_sales_invoice(sales_invoice, created_by=user)
        sales_invoice.refresh_from_db()
        receipt = create_customer_receipt(
            company=company,
            branch=branch,
            customer=customer,
            treasury_account=bank,
            amount=Decimal("100"),
            allocations=[{"invoice": sales_invoice.pk, "amount": "40"}],
            created_by=user,
            manual_allocations=True,
        )

        # ٢) شيك صادر ٦٠ لمورّد مربوط بفاتورة شراء ومصروف
        purchase_invoice = PurchaseInvoice.objects.create(
            company=company,
            branch=branch,
            supplier=supplier,
            number="P-DEMO-1",
            invoice_date=today,
            status=PurchaseInvoice.Status.DRAFT,
        )
        PurchaseInvoiceLine.objects.create(
            invoice=purchase_invoice,
            product=product,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        post_purchase_invoice(purchase_invoice, user=user)
        purchase_invoice.refresh_from_db()
        cheque = create_cheque(
            company=company,
            kind="ISSUED",
            cheque_number="DEMO-CHQ-1",
            bank_name="بنك العرض",
            amount=Decimal("60"),
            issue_date=today,
            due_date=today,
            supplier=supplier,
            treasury_account=bank,
            branch=branch,
            created_by=user,
            allocations=[{"invoice": purchase_invoice.pk, "amount": "60"}],
        )
        clear_cheque(cheque, user=user, treasury_account=bank, confirm_negative_treasury=True)

        # ٣) مطابقة بنك فيها بند الإيداع مطابَق بقيد الإيصال (عمود «الفواتير»)
        recon = BankReconciliation.objects.create(
            company=company,
            treasury_account=bank,
            year=today.year,
            month=today.month,
            statement_balance=Decimal("100"),
            created_by=user,
        )
        StatementLine.objects.create(
            reconciliation=recon,
            line_date=today,
            description="إيداع عميل العرض",
            amount=Decimal("100"),
            reference=receipt.number,
            matched_entry=receipt.treasury_transaction.journal_entry,
        )

        self.stdout.write(self.style.SUCCESS("تم بناء بيانات العرض."))
        self.stdout.write(f"الشركة: {company.name} · المستخدم: {user.username} / demo1234")
        self.stdout.write(f"عميل كشف الحساب: {customer.name} · فاتورة {sales_invoice.number} · إيصال {receipt.number}")
        self.stdout.write(f"شيك صادر: {cheque.cheque_number} على فاتورة {purchase_invoice.number}")
        self.stdout.write(
            f"مطابقة بنك: {recon} · بند الإيداع مطابَق بقيد {receipt.treasury_transaction.journal_entry.number}"
        )
        self.stdout.write(
            "المتوقع في كشف الحساب: ٣ سطور (فاتورة ١٠٠ · إيصال ١٠٠ · دفعة مقدمة ٦٠)، "
            "رصيد ختامي ٦٠، والملخص: مستحق ٦٠ · دفعات مقدمة ٦٠ · الصافي ٠."
        )
