"""حارس التاريخ المستقبلي على استرداد العميل واسترداد المورّد.

الاستردادان كانا يقبلان `refund_date` من الـAPI بلا فحص، فيُسجَّل مستند
مالي بتاريخ لم يأت بعد (حركة خزينة وقيد على تاريخ مستقبلي). الحارس
الموحّد `core.posting_dates.assert_not_future` يُطبَّق الآن على الاثنين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from modules.services import activate_activity, activate_core_modules
from partners.services import create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from procurement.models import CustomerRefund, SupplierRefund
from procurement.services import post_customer_refund, post_supplier_refund
from purchasing.models import PurchaseReturn
from treasury.models import TreasuryAccount


def make_company():
    company = create_company_with_setup(name="شركة تاريخ الاسترداد")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin", password="pass1234", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class RefundFutureDateTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = datetime.date.today()
        create_fiscal_year(self.company, self.today.year)
        self.supplier = create_supplier_with_opening(company=self.company, name="مورّد", opening_balance=0)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )

    def test_supplier_refund_with_future_date_is_rejected(self):
        purchase_return = PurchaseReturn.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            return_date=self.today,
        )
        refund = SupplierRefund.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.supplier,
            purchase_return=purchase_return,
            method=SupplierRefund.Method.CASH,
            treasury_account=self.cash,
            refund_date=self.today + datetime.timedelta(days=5),
            amount=Decimal("10"),
        )
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            post_supplier_refund(refund, user=self.user)

    def test_customer_refund_with_future_date_is_rejected(self):
        from partners.services import create_customer_with_opening
        from retail.models import CustomerReceipt

        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        receipt = CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=self.cash,
            number="CR-FUT-1",
            receipt_date=self.today,
            amount=Decimal("100"),
        )
        refund = CustomerRefund.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            receipt=receipt,
            treasury_account=self.cash,
            refund_date=self.today + datetime.timedelta(days=5),
            amount=Decimal("10"),
        )
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            post_customer_refund(refund, user=self.user)
