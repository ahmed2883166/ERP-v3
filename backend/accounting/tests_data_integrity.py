"""اختبارات أمر فحص سلامة البيانات: يمسك الفرق المتعمّد، ويخرج صفرًا على بيانات سليمة.

كل فحص له حالتان: بيانات سليمة (صفر فروق) وبيانات فيها فرق متعمّد
(صف واحد على الأقل بالفرق الصحيح). وفوق ذلك: الأمر قراءة فقط — عدد
الصفوف في الجداول لا يتغير بعد تشغيله.
"""

import datetime
import io
import json
from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from accounting.models import AccountingSettings, ChartOfAccount, JournalEntry, JournalLine
from accounting.services import get_account, seed_default_chart
from core.models import FiscalYear, Period
from core.services import create_company_with_setup
from core.testing import unique_company_name
from partners.models import Customer, Supplier
from retail.models import Product, Stock, StockCostLayer
from warehouses.models import Warehouse


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    return company


def make_entry(company, entry_date, lines, *, status=JournalEntry.Status.POSTED, source_type="", source_id=""):
    entry = JournalEntry.objects.create(
        company=company,
        entry_date=entry_date,
        status=status,
        source_type=source_type,
        source_id=source_id,
    )
    for account, debit, credit in lines:
        JournalLine.objects.create(entry=entry, account=account, debit=Decimal(debit), credit=Decimal(credit))
    return entry


def other_account(company, *exclude):
    """حساب من الدليل ليس من حسابات المراقبة ولا المخزون — لطرف القيد الثاني."""
    codes = {"1200", "1100", "2000", *exclude}
    return ChartOfAccount.objects.filter(company=company).exclude(code__in=codes).order_by("code").first()


class DataIntegrityBase(TestCase):
    def setUp(self):
        self.company = make_company()
        self.branch = self.company.branches.first()
        self.today = timezone.localdate()

    def run_command(self, *args):
        """تشغيل الأمر ورجوع مخرجاته.

        الأمر ينهي نفسه بكود خروج 1 عند وجود فروق (عقد الـCLI)، وSystemExit
        يمرّ من call_command ويقطع التست. نلتقطه هنا ونسجّل الكود، فالفحص
        نفسه ما يتغيّرش: كل التستات تقرأ التقرير وتؤكد أرقامه.
        """
        out = io.StringIO()
        err = io.StringIO()
        self.last_exit_code = 0
        try:
            call_command("check_data_integrity", *args, stdout=out, stderr=err)
        except SystemExit as exc:
            self.last_exit_code = exc.code if isinstance(exc.code, int) else 1
        return out.getvalue()

    def run_json(self, *args):
        return json.loads(self.run_command("--json", *args))

    def check_payload(self, payload, name):
        for report in payload["companies"]:
            if report["company_id"] == self.company.pk:
                return next(row for row in report["checks"] if row["check"] == name)
        raise AssertionError("الشركة غير موجودة في التقرير")

    def seed_stock(self, quantity="10", unit_cost="100", book_value="1000"):
        product = Product.objects.create(company=self.company, name="صنف فحص", sku=f"SKU-{Product.objects.count()}")
        warehouse = Warehouse.objects.create(
            company=self.company, branch=self.branch, code="W1", name="مخزن رئيسي", is_default=True
        )
        Stock.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=warehouse,
            product=product,
            quantity=Decimal(quantity),
            book_value=Decimal(book_value),
        )
        StockCostLayer.objects.create(
            company=self.company,
            branch=self.branch,
            warehouse=warehouse,
            product=product,
            quantity=Decimal(quantity),
            unit_cost=Decimal(unit_cost),
            received_date=self.today,
        )
        return product, warehouse


class CleanDataTests(DataIntegrityBase):
    def test_clean_company_reports_zero_differences(self):
        _, _warehouse = self.seed_stock()
        inventory = get_account(self.company, "1200")
        make_entry(self.company, self.today, [(inventory, "1000", "0"), (other_account(self.company), "0", "1000")])

        payload = self.run_json("--company", str(self.company.pk))
        report = next(r for r in payload["companies"] if r["company_id"] == self.company.pk)

        self.assertEqual(report["rows_with_difference"], 0, report["checks"])
        for check in report["checks"]:
            self.assertTrue(check["ok"], check)

    def test_supplier_and_customer_with_matching_ledger_are_clean(self):
        supplier = Supplier.objects.create(company=self.company, name="مورّد سليم", opening_balance=Decimal("500"))
        customer = Customer.objects.create(company=self.company, name="عميل سليم", opening_balance=Decimal("200"))
        make_entry(
            self.company,
            self.today,
            [
                (other_account(self.company), "500", "0"),
                (get_account(self.company, "2000"), "0", "500"),
            ],
        )
        entry = make_entry(
            self.company,
            self.today,
            [(get_account(self.company, "1100"), "200", "0"), (other_account(self.company), "0", "200")],
        )
        JournalLine.objects.filter(entry=entry, account__code="2000").update(supplier=supplier)
        JournalLine.objects.filter(entry=entry, account__code="1100").update(customer=customer)
        # سطر المورد في القيد الأول بلا طرف: نوسمه بالمورّد.
        first = JournalEntry.objects.exclude(pk=entry.pk).filter(source_type="").order_by("-pk").first()
        JournalLine.objects.filter(entry=first, account__code="2000").update(supplier=supplier)

        payload = self.run_json(
            "--company", str(self.company.pk), "--check", "supplier_balance", "--check", "customer_balance"
        )

        supplier_check = self.check_payload(payload, "supplier_balance")
        customer_check = self.check_payload(payload, "customer_balance")
        self.assertTrue(supplier_check["ok"], supplier_check)
        self.assertTrue(customer_check["ok"], customer_check)

    def test_command_writes_nothing(self):
        self.seed_stock()
        before = {
            "entries": JournalEntry.objects.count(),
            "lines": JournalLine.objects.count(),
            "settings": AccountingSettings.objects.count(),
            "accounts": ChartOfAccount.objects.count(),
        }
        self.run_command("--company", str(self.company.pk))
        after = {
            "entries": JournalEntry.objects.count(),
            "lines": JournalLine.objects.count(),
            "settings": AccountingSettings.objects.count(),
            "accounts": ChartOfAccount.objects.count(),
        }
        self.assertEqual(before, after)


class DifferenceTests(DataIntegrityBase):
    def test_layer_quantity_difference_is_caught(self):
        product, warehouse = self.seed_stock()
        StockCostLayer.objects.filter(product=product).update(quantity=Decimal("7"))

        payload = self.run_json("--company", str(self.company.pk), "--check", "layer_quantity")
        check = self.check_payload(payload, "layer_quantity")

        self.assertFalse(check["ok"])
        self.assertEqual(len(check["rows"]), 1)
        row = check["rows"][0]
        self.assertEqual(row["stock_quantity"], "10.000")
        self.assertEqual(row["layers_quantity"], "7.000")
        self.assertEqual(row["difference"], "-3.000")
        self.assertEqual(row["warehouse_id"], warehouse.pk)

    def test_inventory_valuation_difference_is_caught(self):
        self.seed_stock(quantity="10", unit_cost="100", book_value="1000")
        inventory = get_account(self.company, "1200")
        make_entry(self.company, self.today, [(inventory, "1000", "0"), (other_account(self.company), "0", "1000")])
        StockCostLayer.objects.all().update(unit_cost=Decimal("70"))

        payload = self.run_json("--company", str(self.company.pk), "--check", "inventory_value")
        check = self.check_payload(payload, "inventory_value")

        self.assertFalse(check["ok"])
        row = next(r for r in check["rows"] if r["branch_id"] == self.branch.pk)
        self.assertEqual(row["layers_value"], "700.00")
        self.assertEqual(row["book_value"], "1000.00")
        self.assertEqual(row["gl_balance"], "1000.00")
        self.assertEqual(row["difference_layers_vs_book"], "-300.00")
        self.assertEqual(row["difference_book_vs_gl"], "0.00")

    def test_supplier_statement_difference_is_caught(self):
        Supplier.objects.create(company=self.company, name="مورّد بلا رصيد بالدفتر", opening_balance=Decimal("300"))

        payload = self.run_json("--company", str(self.company.pk), "--check", "supplier_balance")
        check = self.check_payload(payload, "supplier_balance")

        self.assertFalse(check["ok"])
        row = check["rows"][0]
        self.assertEqual(row["statement_balance"], "300.00")
        self.assertEqual(row["gl_balance"], "0.00")
        self.assertEqual(row["difference"], "300.00")

    def test_customer_balance_difference_is_caught(self):
        Customer.objects.create(company=self.company, name="عميل برصيد قديم", opening_balance=Decimal("150"))

        payload = self.run_json("--company", str(self.company.pk), "--check", "customer_balance")
        check = self.check_payload(payload, "customer_balance")

        self.assertFalse(check["ok"])
        row = check["rows"][0]
        self.assertEqual(row["statement_balance"], "150.00")
        self.assertEqual(row["difference"], "150.00")

    def test_unbalanced_entry_is_caught(self):
        account = other_account(self.company)
        entry = make_entry(self.company, self.today, [(account, "100", "0"), (account, "0", "90")])

        payload = self.run_json("--company", str(self.company.pk), "--check", "unbalanced_entries")
        check = self.check_payload(payload, "unbalanced_entries")

        self.assertFalse(check["ok"])
        row = next(r for r in check["rows"] if r["entry_id"] == entry.pk)
        self.assertEqual(row["total_debit"], "100.00")
        self.assertEqual(row["total_credit"], "90.00")
        self.assertEqual(row["difference"], "10.00")

    def test_posted_document_without_journal_is_caught(self):
        from retail.models import SalesInvoice

        invoice = SalesInvoice.objects.create(
            company=self.company, branch=self.branch, invoice_date=self.today, status=SalesInvoice.Status.POSTED
        )

        payload = self.run_json("--company", str(self.company.pk), "--check", "documents")
        check = self.check_payload(payload, "documents")

        self.assertFalse(check["ok"])
        row = next(r for r in check["rows"] if r["document_id"] == invoice.pk)
        self.assertEqual(row["issue"], "مستند بلا قيد")
        self.assertEqual(row["document_type"], "فاتورة بيع")

    def test_journal_pointing_at_missing_document_is_caught(self):
        account = other_account(self.company)
        entry = make_entry(
            self.company,
            self.today,
            [(account, "50", "0"), (account, "0", "50")],
            source_type="sales_invoice",
            source_id="999999",
        )

        payload = self.run_json("--company", str(self.company.pk), "--check", "documents")
        check = self.check_payload(payload, "documents")

        row = next(r for r in check["rows"] if r["journal_entry_id"] == entry.pk)
        self.assertEqual(row["issue"], "قيد بلا مستند")

    def test_entry_in_closed_period_is_caught(self):
        account = other_account(self.company)
        make_entry(self.company, self.today, [(account, "10", "0"), (account, "0", "10")])
        period = Period.objects.filter(
            fiscal_year__company=self.company, start_date__lte=self.today, end_date__gte=self.today
        ).first()
        if period is None:
            year = FiscalYear.objects.create(
                company=self.company,
                name="سنة الفحص",
                start_date=self.today.replace(month=1, day=1),
                end_date=self.today.replace(month=12, day=31),
            )
            period = Period.objects.create(
                fiscal_year=year, name="فترة الفحص", start_date=year.start_date, end_date=year.end_date
            )
        Period.objects.filter(pk=period.pk).update(is_closed=True)

        payload = self.run_json("--company", str(self.company.pk), "--check", "periods")
        check = self.check_payload(payload, "periods")

        self.assertFalse(check["ok"])
        self.assertTrue(any("فترة مقفلة" in row["issue"] for row in check["rows"]))

    def test_future_dated_entry_is_caught(self):
        account = other_account(self.company)
        make_entry(self.company, self.today + datetime.timedelta(days=30), [(account, "10", "0"), (account, "0", "10")])

        payload = self.run_json("--company", str(self.company.pk), "--check", "periods")
        check = self.check_payload(payload, "periods")

        self.assertTrue(any(row["issue"] == "قيد بتاريخ مستقبلي" for row in check["rows"]))

    def test_text_output_shows_arabic_headers_and_differences(self):
        self.seed_stock()
        StockCostLayer.objects.all().update(quantity=Decimal("7"))

        output = self.run_command("--company", str(self.company.pk), "--check", "layer_quantity")

        self.assertIn("كمية طبقات التكلفة", output)
        self.assertIn("فرق -3.000", output)

    def test_unknown_company_is_a_command_error(self):
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            self.run_command("--company", "999999")
