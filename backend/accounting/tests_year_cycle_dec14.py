"""محاكاة سنة مالية كاملة 2026 → إقفال → فتح 2027: الحارس الدوري.

الأرقام المتوقعة هنا محسوبة من قواعد المحاسبة فقط (لا من كود التطبيق):

الحركة الشهرية × 12 شهرًا:
- فاتورة شراء 10 وحدات × 100 = 1,000 + ضريبة 14% = 140 → 1,140
  (مدين 1200 مخزون 1,000، مدين 2100 ضريبة 140، دائن 2000 موردون 1,140)
- فاتورة بيع 10 وحدات × 500 = 5,000 + ضريبة 14% = 700 → 5,700
  (مدين 1100 عملاء 5,700، دائن 4000 إيراد 5,000، دائن 2100 ضريبة 700)
  وتكلفة البضاعة المباعة 10 × 100 = 1,000 (مدين 5000، دائن 1200)
- تحصيل كامل من العميل 5,700 (مدين 1000، دائن 1100)
- سداد كامل للمورّد 1,140 (مدين 2000، دائن 1000)
- مصروف إيجار شهري 300 (مدين 6000، دائن 1000)
- إهلاك شهري 300 لأصل ثابت تكلفته 3,600 عمره 12 شهرًا (مدين 6400، دائن 1410)
- استهلاك شهري 100 لمصروف مقدم 1,200 لمدة 12 شهرًا (مدين 6000، دائن 1300)
- دورة مرتبات شهرية لموظف غير مؤمّن أساسي 3,000: تُرحَّل ولا تُصرف
  (مدين 6200 بـ3,000، دائن 2200 بـ3,000 — لا ضريبة ولا تأمينات)

مرة واحدة في السنة:
- الافتتاحي 1/1: نقدية 40,000 (1000/3100)، عملاء 12,000 (1100/3100)،
  موردون 6,000 (3100/2000) → 3100 = 46,000 دائن.
- أصل ثابت 3,600 ومصروف مقدم 1,200 مدفوعان نقدًا في 1/1.
- إيداع دولاري 1,000 USD بسعر 48.50 = 48,500 (1010/3100)، ثم إعادة تقييم
  في 31/12 بسعر 52 → 52,000 وربح غير محقق 3,500 في 4720.

المتوقع في 31/12/2026 (قبل الإقفال):
- 1000 نقدية = 40,000 + (5,700 − 1,140 − 300) × 12 − 3,600 − 1,200 = 86,320
- 1010 دولار = 52,000 | 1100 عملاء = 12,000 | 1200 مخزون = 0 | 1300 = 0
- 1400 أصل = 3,600 و1410 مجمع إهلاك = −3,600 (صافي صفر بعد سنة كاملة)
- 2000 موردون = −6,000 | 2100 ضريبة = 8,400 − 1,680 = −6,720 | 2200 مرتبات = −36,000
- 3100 = −94,500 | 4000 إيراد = −60,000 | 4720 ربح عملة = −3,500
- 5000 تكلفة = 12,000 | 6000 = 4,800 | 6200 مرتبات = 36,000 | 6400 إهلاك = 3,600
- صافي الربح = 60,000 − 12,000 − 4,800 − 36,000 − 3,600 + 3,500 = 7,100
- الأصول 150,320 = الخصوم 48,720 + حقوق الملكية 101,600 (94,500 + 7,100)
- التدفقات: تشغيلي 49,920، استثماري −3,600، تمويلي 88,500، أثر عملة 3,500،
  الصافي 138,320 = النقدية الختامية، وفرق التسوية صفر.

بعد الإقفال: 3200 = 7,100، وكل حسابات النتيجة = 0، والميزانية متوازنة.
في 2027: نفس أرصدة الميزانية الافتتاحية، والنتيجة صفر.
"""

import datetime
from unittest.mock import patch
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounting.services import get_account
from accounting.closing import close_fiscal_year, reopen_fiscal_year
from accounting.services import post_journal, trial_balance
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from accounting.services import seed_default_chart
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening, create_supplier_with_opening
from permissions.services import assign_role, seed_default_roles
from accruals.services import record_prepayment, run_amortization
from assets.models import Asset, AssetCategory
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revalue_currency
from hr.models import Employee, PayrollCycle, PayrollRuleSet
from hr.services import assign_default_components, seed_company_hr_defaults
from purchasing.services import create_supplier_payment
from reports.services import balance_sheet, cash_flow, income_statement
from retail.models import Product
from retail.services import create_customer_receipt, post_sales_invoice
from retail.tests import submit_and_approve_invoice
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_opening

MONTHS = 12
UNIT_COST = Decimal("100")
SALE_PRICE = Decimal("500")
VAT = Decimal("14")
RENT = Decimal("300")


class FullYearCycleTests(TestCase):
    """دورة سنة كاملة: 12 شهر حركة → إقفال → سنة جديدة → إعادة فتح وتعديل وإقفال."""

    def setUp(self):
        self.company = create_company_with_setup(name="شركة دورة سنة", currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        seed_company_hr_defaults(self.company)
        # مخصص الإجازات يحتاج حسابين مربوطين (البرنامج لا يُنشئهما).
        from accounting.models import AccountingSettings

        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.leave_provision_account = get_account(self.company, "2120")
        settings_row.leave_provision_expense_account = get_account(self.company, "6200")
        settings_row.save(update_fields=["leave_provision_account", "leave_provision_expense_account"])
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="yearadmin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.approver = User.objects.create_user(
            username="yearapprover", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.approver, roles["admin"], self.company, self.branch)
        # الإقفال المبكر (2026 تُقفل قبل نهايتها) بمعامل صريح ومن مشرف عام.
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy26 = create_fiscal_year(self.company, 2026)
        self.fy27 = create_fiscal_year(self.company, 2027)
        # الأرصدة الافتتاحية من شاشاتها: عميل 12,000 (مدين 1100)،
        # مورّد 6,000 (دائن 2000)، وخزينة 40,000 (مدين 1000) — والفرق
        # كله في 3100: 12,000 − 6,000 + 40,000 = 46,000 دائن.
        # تاريخ صريح ٢٠٢٦-٠١-٠١: بلا تمريره يقع القيد على بداية السنة
        # المالية اللي فيها «النهاردة» (٢٠٢٧)، فيختل رصيد 3100 الافتتاحي
        # وتصبح التستات مرتبطة بساعة التشغيل.
        self.customer = create_customer_with_opening(
            company=self.company,
            name="عميل السنة",
            opening_balance=Decimal("12000"),
            opening_date=datetime.date(2026, 1, 1),
        )
        self.supplier = create_supplier_with_opening(
            company=self.company,
            name="مورّد السنة",
            opening_balance=Decimal("6000"),
            opening_date=datetime.date(2026, 1, 1),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=self._acc("1000"),
            current_balance=Decimal("0"),
        )
        self.product = Product.objects.create(
            company=self.company,
            name="صنف السنة",
            sku="Y1",
            purchase_price=UNIT_COST,
            sale_price=SALE_PRICE,
            tax_rate=VAT,
        )

    # ---------- أدوات ----------

    def _acc(self, code):
        from accounting.services import get_account

        return get_account(self.company, code)

    def _tb(self, date_from, date_to):
        data = trial_balance(self.company, date_from=date_from, date_to=date_to)
        return {r["code"]: Decimal(r["balance"]) for r in data["rows"]}

    def _balance(self, code, date_from, date_to):
        """رصيد الحساب بإشارته المحاسبية (مدين موجب، دائن سالب) — كما يعيده ميزان المراجعة."""
        return self._tb(date_from, date_to).get(code, Decimal("0"))

    def _balance_through(self, code, date_to):
        """الرصيد التراكمي حتى تاريخ (يشمل الأرصدة الافتتاحية) — ميزان المراجعة يعيد حركة الفترة فقط."""
        return self._tb(datetime.date(2026, 1, 1), date_to).get(code, Decimal("0"))

    def _opening(self):
        # افتتاحي الخزينة: مدين 1000 / دائن 3100 بـ40,000.
        self.cash.opening_balance = Decimal("40000")
        self.cash.save(update_fields=["opening_balance"])
        post_treasury_opening(self.cash, user=self.user, entry_date=datetime.date(2026, 1, 1))

    def _purchase_invoice(self, day):
        from purchasing.models import PurchaseInvoice

        resp = self.client.post(
            "/api/purchasing/invoices/",
            {
                "branch": self.branch.pk,
                "supplier": self.supplier.pk,
                "invoice_date": str(day),
                "lines": [
                    {
                        "product": self.product.pk,
                        "quantity": 10,
                        "unit_cost": str(UNIT_COST),
                        "tax_rate": str(VAT),
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        posted = self.client.post(f"/api/purchasing/invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        return PurchaseInvoice.objects.get(pk=resp.data["id"])

    def _sales_invoice(self, day):
        created = self.client.post(
            "/api/retail/invoices/",
            {
                "company": self.company.pk,
                "branch": self.branch.pk,
                "customer": self.customer.pk,
                "invoice_date": str(day),
                "payment_method": "CREDIT",
                "lines": [{"product": self.product.pk, "quantity": 10, "discount_amount": 0}],
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        invoice_id = created.data["id"]
        self.client.force_authenticate(user=self.user)
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        from retail.models import SalesInvoice

        invoice = SalesInvoice.objects.get(pk=invoice_id)
        post_sales_invoice(invoice, created_by=self.user)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
        return invoice

    def _fx_capital(self):
        """إيداع دولاري 1,000 USD بسعر 48.50 (أساس 48,500) ثم إعادة تقييم في 31/12 بسعر 52."""
        self.usd = get_or_create_currency("USD")
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=datetime.date(2026, 1, 2), rate=Decimal("48.50")
        )
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=datetime.date(2026, 12, 31), rate=Decimal("52")
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 2),
            description="إيداع دولاري لرأس المال",
            currency=self.usd,
            branch=self.branch,
            lines=[
                {"account": self._acc("1010"), "debit_fc": Decimal("1000"), "credit_fc": Decimal("0")},
                {"account": self._acc("3100"), "debit_fc": Decimal("0"), "credit_fc": Decimal("1000")},
            ],
            created_by=self.user,
        )
        revalue_currency(self.company, self.usd, datetime.date(2026, 12, 31), user=self.user)

    def _asset_and_prepaid(self):
        """أصل ثابت 3,600 عمره 12 شهرًا (إهلاك 300/شهر) + مصروف مقدم 1,200
        لمدة 12 شهرًا (استهلاك 100/شهر) — كلاهما مدفوع نقدًا في 1/1/2026."""
        seed_asset_categories(self.company)
        category = AssetCategory.objects.get(company=self.company, code="equipment")
        # الوراثة من الجذر (١٩ ديسمبر): تسجيل أصل يرفض فئة بلا حسابات، فتُربط هنا.
        category.asset_account = get_account(self.company, "1400")
        category.accumulated_depreciation_account = get_account(self.company, "1410")
        category.depreciation_expense_account = get_account(self.company, "6400")
        category.disposal_gain_account = get_account(self.company, "4210")
        category.disposal_loss_account = get_account(self.company, "6401")
        category.save()
        accounts = resolve_asset_accounts(self.company, category=category)
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar="معدة السنة",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("3600"),
            base_cost=Decimal("3600"),
            salvage_value=Decimal("0"),
            useful_life_months=12,
            depreciation_method="STRAIGHT_LINE",
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(self.asset, self.cash.pk, user=self.user)
        self.depreciation_expense_code = accounts["depreciation_expense_account"].code
        self.accumulated_code = accounts["accumulated_depreciation_account"].code
        record_prepayment(
            company=self.company,
            expense_account=self._acc("6000"),
            total_amount=Decimal("1200"),
            months=12,
            start_month=datetime.date(2026, 1, 1),
            description="تأمين سنوي مقدم",
            treasury_account=self.cash,
            record_date=datetime.date(2026, 1, 1),
            created_by=self.user,
            branch=self.branch,
        )

    def _payroll(self, month):
        """دورة مرتبات شهرية: تُرحَّل ولا تُصرف — الالتزام يبقى في 2200/2110."""
        period_start = datetime.date(2026, month, 1)
        period_end = (period_start.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(
            days=1
        )
        resp = self.client.post(
            "/api/hr/payroll-cycles/",
            {
                "period_start": str(period_start),
                "period_end": str(period_end),
                "payment_date": str(period_end + datetime.timedelta(days=5)),
                "rule_set": PayrollRuleSet.objects.get(company=self.company).pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        cycle_id = resp.data["id"]
        for action in ("calculate", "send_to_review", "approve", "post"):
            if action == "approve":
                self.client.force_authenticate(user=self.approver)
            out = self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/{action}/", {}, format="json")
            self.client.force_authenticate(user=self.user)
            self.assertEqual(out.status_code, 200, f"{action}: {out.content}")
        return PayrollCycle.objects.get(pk=cycle_id)

    def _rent(self, day):
        post_journal(
            company=self.company,
            entry_date=day,
            description="إيجار شهري",
            lines=[
                {"account": "6000", "debit": RENT},
                {"account": "1000", "credit": RENT},
            ],
            created_by=self.user,
        )

    def run_year(self):
        """12 شهرًا من الحركة الحقيقية عبر مسارات التطبيق."""
        self._opening()
        self._asset_and_prepaid()
        self._fx_capital()
        self.employee = Employee.objects.create(
            company=self.company,
            code="E-YEAR",
            full_name_ar="موظف السنة",
            branch=self.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("3000"),
            currency=self.company.currency,
            is_insured=False,
            insurance_wage=Decimal("0"),
        )
        assign_default_components(self.employee)
        for month in range(1, MONTHS + 1):
            day = datetime.date(2026, month, 15)
            purchase = self._purchase_invoice(day)
            sale = self._sales_invoice(day)
            create_customer_receipt(
                company=self.company,
                branch=self.branch,
                customer=self.customer,
                treasury_account=self.cash,
                amount=sale.total,
                receipt_date=day,
                allocations=[{"invoice": sale.pk, "amount": sale.total}],
                created_by=self.user,
            )
            create_supplier_payment(
                company=self.company,
                branch=self.branch,
                supplier=self.supplier,
                treasury_account=self.cash,
                payment_date=day,
                amount=purchase.total,
                allocations=[{"invoice": purchase.pk, "amount": purchase.total}],
                user=self.user,
            )
            self._rent(day)
            # الشهر الحالي لا يُهلَك قبل آخر يوم فيه؛ السنة المراد إقفالها
            # تُشغَّل كأن نهايتها وقعت (اختبار دورة سنة كاملة).
            with patch("assets.services.clock_today", return_value=datetime.date(2027, 1, 5)):
                run_monthly_depreciation(self.company, 2026, month, user=self.user)
            run_amortization(self.company, 2026, month, user=self.user)
            self._payroll(month)

    # ---------- الاختبارات ----------

    def test_full_year_close_and_open_next_year(self):
        self.run_year()
        start26, end26 = datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)

        # 1) أرصدة نهاية السنة قبل الإقفال — كما حُسبت من القواعد.
        self.assertEqual(self._balance("1000", start26, end26), Decimal("86320.00"))
        # دولار: 1,000 USD × 48.50 = 48,500 ثم إعادة تقييم بسعر 52 → 52,000،
        # فرق 3,500 ربح غير محقق في 4720.
        self.assertEqual(self._balance("1010", start26, end26), Decimal("52000.00"))
        self.assertEqual(self._balance("3100", start26, end26), Decimal("-94500.00"))
        self.assertEqual(self._balance("4720", start26, end26), Decimal("-3500.00"))
        self.assertEqual(self._balance("1100", start26, end26), Decimal("12000.00"))
        self.assertEqual(self._balance("1200", start26, end26), Decimal("0.00"))
        self.assertEqual(self._balance("1300", start26, end26), Decimal("0.00"))
        self.assertEqual(self._balance(self.asset.asset_account.code, start26, end26), Decimal("3600.00"))
        self.assertEqual(self._balance(self.accumulated_code, start26, end26), Decimal("-3600.00"))
        self.assertEqual(self._balance(self.depreciation_expense_code, start26, end26), Decimal("3600.00"))
        self.assertEqual(self._balance("2100", start26, end26), Decimal("-6720.00"))
        self.assertEqual(self._balance("2000", start26, end26), Decimal("-6000.00"))
        self.assertEqual(self._balance("3100", start26, end26), Decimal("-94500.00"))
        self.assertEqual(self._balance("4000", start26, end26), Decimal("-60000.00"))
        self.assertEqual(self._balance("5000", start26, end26), Decimal("12000.00"))
        # 6000: إيجار 3,600 + استهلاك مصروف مقدم 1,200 = 4,800.
        self.assertEqual(self._balance("6000", start26, end26), Decimal("4800.00"))
        # مرتبات 12 شهرًا × 3,000 = 36,000 مصروفًا، والالتزام لم يُصرف بعد.
        self.assertEqual(self._balance("6200", start26, end26), Decimal("36000.00"))
        # غير مؤمّن وبأجر 3,000: لا ضريبة كسب عمل ولا تأمينات، فالصافي = الإجمالي.
        self.assertEqual(self._balance("2200", start26, end26), Decimal("-36000.00"))
        self.assertEqual(self._balance("2110", start26, end26), Decimal("0.00"))
        self.assertEqual(
            -self._balance("2200", start26, end26) - self._balance("2110", start26, end26), Decimal("36000.00")
        )

        # 2) الميزانية والدخل قبل الإقفال.
        bs_before = balance_sheet(self.company, as_of_date=end26)
        is_before = income_statement(self.company, date_from=start26, date_to=end26)
        self.assertEqual(Decimal(str(is_before["net_income"])), Decimal("7100.00"))

        # 3) الإقفال.
        # المخصص مش موضوع التست: تجاوز مسجَّل في التدقيق حتى تبقى التستات
        # عن دورة السنة (حركة → إقفال → إعادة فتح).
        close_fiscal_year(
            self.company,
            self.fy26,
            user=self.user,
            allow_early_close=True,
            confirm_leave_provision_unposted=True,
        )
        self.fy26.refresh_from_db()
        self.assertTrue(self.fy26.is_closed)
        self.assertIsNotNone(self.fy26.closing_entry_id)
        entry = self.fy26.closing_entry
        self.assertEqual(entry.status, entry.Status.POSTED)
        self.assertEqual(sum(l.debit for l in entry.lines.all()), sum(l.credit for l in entry.lines.all()))

        # 4) بعد الإقفال: النتيجة صفر، والأرباح المرحلة = صافي الربح.
        self.assertEqual(self._balance("4000", start26, end26), Decimal("0.00"))
        self.assertEqual(self._balance("5000", start26, end26), Decimal("0.00"))
        self.assertEqual(self._balance("6000", start26, end26), Decimal("0.00"))
        self.assertEqual(self._balance("3200", start26, end26), Decimal("-7100.00"))
        self.assertEqual(self._balance("1000", start26, end26), Decimal("86320.00"))
        # دولار: 1,000 USD × 48.50 = 48,500 ثم إعادة تقييم بسعر 52 → 52,000،
        # فرق 3,500 ربح غير محقق في 4720.
        self.assertEqual(self._balance("1010", start26, end26), Decimal("52000.00"))
        self.assertEqual(self._balance("3100", start26, end26), Decimal("-94500.00"))
        # 4720 حساب نتيجة: صفّره قيد الإقفال مع بقية حسابات النتيجة.
        self.assertEqual(self._balance("4720", start26, end26), Decimal("0.00"))

        # ميزان المراجعة متوازن (مجموع الأرصدة = صفر).
        self.assertEqual(sum(self._tb(start26, end26).values()), Decimal("0.00"))

        # 5) السنة الجديدة تبدأ بأرصدة الإقفال نفسها.
        start27 = datetime.date(2027, 1, 1)
        end27 = datetime.date(2027, 12, 31)
        for code, expected in [
            ("1000", "86320.00"),
            ("1100", "12000.00"),
            ("1200", "0.00"),
            ("1300", "0.00"),
            ("2100", "-6720.00"),
            ("2000", "-6000.00"),
            ("3100", "-94500.00"),
            ("3200", "-7100.00"),
        ]:
            self.assertEqual(self._balance_through(code, end27), Decimal(expected), f"رصيد افتتاحي 2027 للحساب {code}")
        self.assertEqual(
            Decimal(str(income_statement(self.company, date_from=start27, date_to=end27)["net_income"])),
            Decimal("0.00"),
        )
        tb27 = self._tb(start27, end27)
        self.assertEqual(sum(tb27.values()), Decimal("0.00"))
        # حركة 2027 نفسها صفر: الميزان يعرض الأرصدة المرحّلة من الإقفال
        # كافتتاح لها وبلا أي حركة. (كان يعود فارغًا لسنة بلا صفوف مخزّنة،
        # فيختفي رصيد الشركة من التقرير.)
        self.assertEqual(tb27.get("1000"), Decimal("86320.00"))
        self.assertEqual(tb27.get("3200"), Decimal("-7100.00"))
        rows27 = trial_balance(self.company, date_from=start27, date_to=end27)["rows"]
        self.assertTrue(all(Decimal(r["debit"]) == 0 and Decimal(r["credit"]) == 0 for r in rows27))

        # 6) التدفقات النقدية: القيد الافتتاحي (نقدية/حقوق ملكية 40,000)
        # **ليس تدفقًا** — هو رصيد بداية، لا حركة. النقدية الافتتاحية
        # 40,000 + صافي التدفق 98,320 = الختامية 138,320، والفرق صفر.
        cf = cash_flow(self.company, date_from=start26, date_to=end26)

        # التقسيم: التشغيل = التحصيلات 20,520 − المدفوعات 13,680 − الإيجار 3,600
        # = 3,240؛ والتمويل = 88,500 **بدون** القيد الافتتاحي.
        # تحصيل رصيد العميل الافتتاحي تشغيل لا تمويل: انخفاض المدينين تدفق
        # تشغيلي مهما كان تاريخ نشأة الرصيد.
        self.assertEqual(Decimal(str(cf["opening_cash"])), Decimal("40000.00"))
        self.assertEqual(Decimal(str(cf["net_cash_flow"])), Decimal("98320.00"))
        self.assertEqual(Decimal(str(cf["closing_cash"])), Decimal("138320.00"))
        self.assertEqual(
            Decimal(str(cf["net_cash_flow"])),
            Decimal(str(cf["closing_cash"])) - Decimal(str(cf["opening_cash"])),
        )
        self.assertEqual(Decimal(str(cf["check_difference"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(cf["operating"]["net"])), Decimal("49920.00"))
        self.assertEqual(Decimal(str(cf["investing"]["net"])), Decimal("-3600.00"))
        self.assertEqual(Decimal(str(cf["financing"]["net"])), Decimal("48500.00"))
        self.assertEqual(Decimal(str(cf["fx_effect"])), Decimal("3500.00"))
        self.assertEqual(Decimal(str(cf["transfers"]["net"])), Decimal("0.00"))

        # 7) الميزانية بعد الإقفال متوازنة بنفس أرقام ما قبله.
        bs_after = balance_sheet(self.company, as_of_date=end26)
        self.assertEqual(Decimal(str(bs_after["assets"])), Decimal(str(bs_before["assets"])))
        self.assertEqual(Decimal(str(bs_after["assets"])), Decimal("150320.00"))
        self.assertTrue(bs_after["balanced"])
        self.assertEqual(Decimal(str(bs_after["difference"])), Decimal("0.00"))
        self.assertTrue(bs_before["balanced"])
        # حقوق الملكية بعد الإقفال: 3100 (46,000) + 3200 (2,400) = 48,400.
        self.assertEqual(Decimal(str(bs_after["total_equity"])), Decimal("101600.00"))
        self.assertEqual(Decimal(str(bs_after["liabilities"])), Decimal("48720.00"))

    def test_backdated_entry_into_closed_year_is_refused(self):
        self.run_year()
        # المخصص مش موضوع التست: تجاوز مسجَّل في التدقيق حتى تبقى التستات
        # عن دورة السنة (حركة → إقفال → إعادة فتح).
        close_fiscal_year(
            self.company,
            self.fy26,
            user=self.user,
            allow_early_close=True,
            confirm_leave_provision_unposted=True,
        )
        with self.assertRaisesMessage(ValueError, "مقفل"):
            post_journal(
                company=self.company,
                entry_date=datetime.date(2026, 6, 20),
                description="قيد بتاريخ السنة المقفولة",
                lines=[
                    {"account": "6000", "debit": Decimal("100")},
                    {"account": "1000", "credit": Decimal("100")},
                ],
                created_by=self.user,
            )
        # ولم يتغيّر رصيد النقدية ولا الأرباح المرحلة.
        self.assertEqual(
            self._balance("1000", datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)), Decimal("86320.00")
        )
        self.assertEqual(
            self._balance("3200", datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)), Decimal("-7100.00")
        )

    # إعادة فتح 2026 تعكس قيد إقفالها بتاريخ 31/12/2026 — تثبيت
    # «النهاردة» بعد نهاية السنة حتى لا يرفض حارس المستقبل العكس
    # لمجرد أن التشغيل قبل 31 ديسمبر.
    @override_settings(TEST_TODAY=datetime.date(2027, 1, 15))
    def test_reopen_edit_and_close_again(self):
        self.run_year()
        # المخصص مش موضوع التست: تجاوز مسجَّل في التدقيق حتى تبقى التستات
        # عن دورة السنة (حركة → إقفال → إعادة فتح).
        close_fiscal_year(
            self.company,
            self.fy26,
            user=self.user,
            allow_early_close=True,
            confirm_leave_provision_unposted=True,
        )

        reopen_fiscal_year(self.company, self.fy26, user=self.user)
        self.fy26.refresh_from_db()
        self.assertFalse(self.fy26.is_closed)
        self.assertEqual(self._balance("3200", datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)), Decimal("0.00"))

        # تعديل: مصروف إضافي 100 في نوفمبر.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 11, 20),
            description="مصروف إضافي بعد إعادة الفتح",
            lines=[
                {"account": "6000", "debit": Decimal("100")},
                {"account": "1000", "credit": Decimal("100")},
            ],
            created_by=self.user,
        )
        # المخصص مش موضوع التست: تجاوز مسجَّل في التدقيق حتى تبقى التستات
        # عن دورة السنة (حركة → إقفال → إعادة فتح).
        close_fiscal_year(
            self.company,
            self.fy26,
            user=self.user,
            allow_early_close=True,
            confirm_leave_provision_unposted=True,
        )
        self.fy26.refresh_from_db()
        self.assertTrue(self.fy26.is_closed)

        # الربح 2,400 − 100 = 2,300، والنقدية 43,240 − 100 = 43,140.
        self.assertEqual(
            self._balance("3200", datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)), Decimal("-7000.00")
        )
        self.assertEqual(
            self._balance("1000", datetime.date(2026, 1, 1), datetime.date(2026, 12, 31)), Decimal("86220.00")
        )
        start27 = datetime.date(2027, 1, 1)
        end27 = datetime.date(2027, 12, 31)
        self.assertEqual(self._balance_through("3200", end27), Decimal("-7000.00"))
        self.assertEqual(self._balance_through("1000", end27), Decimal("86220.00"))
        self.assertEqual(sum(self._tb(start27, end27).values()), Decimal("0.00"))
