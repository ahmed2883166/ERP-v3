"""بند ٣ (تقرير دورة الضرائب الكاملة، ٢٥ ديسمبر): مصادر ضريبة المدخلات.

قبل الإصلاح: `sales_tax` بيجمع المدخلات من فواتير الشراء ومرتجعاتها فقط،
فضريبة الاستيراد (البيان الجمركي) وضريبة المصروف المقدم الخاضع وضريبة شهادة
مقاول الباطن كانت كلها تظهر «حركات أخرى» في الإقرار — الصافي صحيح والتصنيف
غلط، والإقرار المطبوع يقرأ مدخلات أقل من الحقيقة.

بعد الإصلاح: الثلاثة في سطر المدخلات بتفصيل مصدرها، و«حركات أخرى» ترجع صفرًا،
وصافي الإقرار لا يتغير (لأنه كان يُصحَّح بـ«حركات أخرى» قبل الإصلاح).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import AccountingSettings
from accounting.services import effective_journal_lines, get_account, get_or_create_account
from accruals.services import record_prepayment
from contracting.models import Project, Subcontractor, SubcontractorContract
from contracting.services import approve_subcontractor_certificate, create_subcontractor_certificate
from core.services import create_fiscal_year
from foreigntrade.models import CustomsDeclaration, Shipment, ShipmentLine
from foreigntrade.services import post_customs_declaration
from partners.services import create_supplier_with_opening
from reports.services import sales_tax
from retail.models import Product
from tax.services import vat_preview
from contracting.tests import make_approver, make_company
from treasury.models import TreasuryAccount

D = Decimal
YEAR = 2026


def ledger_2100(company, upto):
    rows = effective_journal_lines(company).filter(
        account__code="2100", entry__entry_date__lte=upto, entry__status="POSTED"
    )
    credit = sum((row.credit for row in rows), D("0"))
    debit = sum((row.debit for row in rows), D("0"))
    return (credit - debit).quantize(D("0.01"))


class InputTaxSourcesTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        create_fiscal_year(self.company, YEAR)
        settings_row, _ = AccountingSettings.objects.get_or_create(company=self.company)
        settings_row.input_vat_account = get_account(self.company, "2100")
        settings_row.withholding_tax_account = get_account(self.company, "2130")
        settings_row.save(update_fields=["input_vat_account", "withholding_tax_account"])
        self.treasury = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        # تمويل الخزينة أولًا: الصرف من رصيد صفري يطلب تأكيدًا صريحًا،
        # ومسار المصروف المقدم لا يمرّره.
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        post_treasury_transaction(
            company=self.company,
            treasury_account=self.treasury,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=D("100000"),
            transaction_date=datetime.date(YEAR, 1, 2),
            description="رصيد افتتاحي للاختبار",
            counterpart_lines=[
                {"account": get_account(self.company, "3100"), "debit": D("0"), "credit": D("100000")},
            ],
            created_by=self.user,
        )

    def test_customs_import_tax_is_an_input_source_not_an_other_movement(self):
        self.company.customs_transit_account = get_or_create_account(self.company, "1235")
        self.company.save(update_fields=["customs_transit_account"])
        supplier = create_supplier_with_opening(company=self.company, name="مورّد استيراد", opening_balance=0)
        product = Product.objects.create(company=self.company, name="صنف مستورد", sku="IMP-1")
        shipment = Shipment.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=supplier,
            reference="شحنة مارس",
            origin_country="الصين",
            arrival_port="الإسكندرية",
            shipping_date=datetime.date(YEAR, 3, 1),
            arrival_date=datetime.date(YEAR, 3, 5),
            exchange_rate=D("50"),
            status=Shipment.Status.ARRIVED,
        )
        ShipmentLine.objects.create(shipment=shipment, product=product, quantity=D("100"), unit_price=D("10"))
        declaration = CustomsDeclaration.objects.create(
            shipment=shipment,
            declaration_no="CUS-MAR",
            declaration_date=datetime.date(YEAR, 3, 6),
            duty_amount=D("0"),
            vat_amount=D("7700"),
            treasury_account=self.treasury,
        )
        post_customs_declaration(declaration.pk, company=self.company, actor=self.user)

        month_start, month_end = datetime.date(YEAR, 3, 1), datetime.date(YEAR, 3, 31)
        summary = sales_tax(self.company, month_start, month_end)
        self.assertEqual(summary["input"]["customs_import_tax"], "7700.00")
        self.assertEqual(summary["input"]["customs_declarations"], 1)
        self.assertEqual(summary["input"]["net_input_tax"], "7700.00")
        # الصافي ما اتغيرش: الإقرار كان يضيفها «حركات أخرى»، والآن الحركات صفر
        # والصافي = رصيد 2100 الفعلي آخر الشهر.
        preview = vat_preview(self.company, month_start, month_end)
        self.assertEqual(preview["other_movements"], "0.00")
        self.assertEqual(D(preview["net_payable"]), ledger_2100(self.company, month_end))

    def test_prepayment_tax_is_an_input_source(self):
        record_prepayment(
            company=self.company,
            expense_account=get_account(self.company, "6300"),
            total_amount=D("1000"),
            months=12,
            start_month=datetime.date(YEAR, 2, 1),
            description="إيجار مقدم",
            treasury_account=self.treasury,
            record_date=datetime.date(YEAR, 2, 3),
            created_by=self.user,
            tax_amount=D("140"),
        )
        month_start, month_end = datetime.date(YEAR, 2, 1), datetime.date(YEAR, 2, 28)
        summary = sales_tax(self.company, month_start, month_end)
        self.assertEqual(summary["input"]["prepayment_tax"], "140.00")
        self.assertEqual(summary["input"]["net_input_tax"], "140.00")
        preview = vat_preview(self.company, month_start, month_end)
        self.assertEqual(preview["other_movements"], "0.00")
        self.assertEqual(D(preview["net_payable"]), ledger_2100(self.company, month_end))

    def test_subcontractor_certificate_tax_is_an_input_source(self):
        project = Project.objects.create(company=self.company, branch=self.branch, name="مشروع الباطن")
        subcontractor = Subcontractor.objects.create(company=self.company, name="مقاول باطن")
        contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=subcontractor,
            project=project,
            title="عقد",
            amount=D("1000000"),
            retention_rate=D("0"),
            status=SubcontractorContract.Status.ACTIVE,
        )
        certificate = create_subcontractor_certificate(
            company=self.company,
            contract=contract,
            certificate_date=datetime.date(YEAR, 6, 15),
            amount=D("100000"),
            tax_rate=D("14"),
            user=self.user,
        )
        approver = make_approver(self.company, self.branch, self.roles)
        approve_subcontractor_certificate(certificate.pk, company=self.company, actor=approver)

        month_start, month_end = datetime.date(YEAR, 6, 1), datetime.date(YEAR, 6, 30)
        summary = sales_tax(self.company, month_start, month_end)
        self.assertEqual(summary["input"]["subcontractor_certificate_tax"], "14000.00")
        self.assertEqual(summary["input"]["subcontractor_certificates"], 1)
        self.assertEqual(summary["input"]["net_input_tax"], "14000.00")
        preview = vat_preview(self.company, month_start, month_end)
        self.assertEqual(preview["other_movements"], "0.00")
        self.assertEqual(D(preview["net_payable"]), ledger_2100(self.company, month_end))
