"""اختبارات أوراق المستندات المطبوعة: التفقيط + نقطة البيانات لكل نوع مستند.

كل نوع مستند جديد يُغطَّى هنا بمستند حقيقي (سطور وإجماليات)، فلا يُضاف
قالب بلا اختبار يثبت أن الورقة تحمل الترويسة والفرع والعملة والمبلغ
بالحروف، وأن الإجمالي المطبوع يطابق إجمالي المستند المحفوظ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules, activate_module
from permissions.services import assign_role, seed_default_roles
from printing.documents import DOCUMENTS
from printing.models import DOC_TYPES
from printing.services import set_template
from printing.tafqeet import amount_in_words, integer_words

TODAY = datetime.date(2026, 12, 1)
URL = "/api/printing/documents/{doc_type}/{pk}/"


def make_company(name="شركة الطباعة"):
    company = create_company_with_setup(name=name, currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    for code in ("retail", "purchasing", "cheques", "contracting", "logistics"):
        activate_module(company, code)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    return company, branch, roles


def make_user(company, branch, roles, username="printer", role_key="admin"):
    user = User.objects.create_user(
        username=username, password="<redacted>", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles[role_key], company, branch)
    return user


class TafqeetTests(TestCase):
    """تفقيط الأرقام — القواعد العربية للعشرات والمئات والمثنى والجموع."""

    def test_small_numbers(self):
        self.assertEqual(integer_words(0), "صفر")
        self.assertEqual(integer_words(1), "واحد")
        self.assertEqual(integer_words(11), "أحد عشر")
        self.assertEqual(integer_words(21), "واحد وعشرون")
        self.assertEqual(integer_words(99), "تسعة وتسعون")

    def test_hundreds_and_thousands(self):
        self.assertEqual(integer_words(200), "مائتان")
        self.assertEqual(integer_words(200000), "مائتا ألف")
        self.assertEqual(integer_words(3000), "ثلاثة آلاف")
        self.assertEqual(integer_words(11000), "أحد عشر ألفًا")
        self.assertEqual(integer_words(2000000), "مليونان")

    def test_amount_with_currency_and_piastres(self):
        self.assertEqual(
            amount_in_words("45250.75", "EGP"),
            "فقط خمسة وأربعون ألفًا ومائتان وخمسون جنيهًا مصريًا وخمسة وسبعون قرشًا لا غير",
        )
        self.assertEqual(amount_in_words("2", "EGP"), "فقط جنيهان مصريان لا غير")
        self.assertEqual(amount_in_words("0", "SAR"), "فقط صفر ريال سعودي لا غير")
        self.assertEqual(
            amount_in_words("12.5", "USD"),
            "فقط اثنا عشر دولارًا أمريكيًا وخمسون سنتًا لا غير",
        )

    def test_negative_and_invalid(self):
        self.assertTrue(amount_in_words("-100", "EGP").startswith("سالب "))
        with self.assertRaises(ValueError):
            amount_in_words("abc", "EGP")


class PrintDocumentTests(TestCase):
    """نقطة /printing/documents/<نوع>/<معرّف>/ لكل نوع مستند."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.roles = make_company()
        cls.user = make_user(cls.company, cls.branch, cls.roles)
        cls._build_documents()

    @classmethod
    def _build_documents(cls):
        from cheques.models import Cheque
        from contracting.models import Project, Subcontractor, SubcontractorCertificate, SubcontractorContract
        from logistics.models import Waybill
        from partners.models import Customer, Supplier
        from purchasing.models import (
            GoodsReceiptLine,
            GoodsReceiptNote,
            PurchaseInvoice,
            PurchaseInvoiceLine,
            PurchaseOrder,
            PurchaseOrderLine,
            PurchaseReturn,
            PurchaseReturnLine,
            SupplierPayment,
        )
        from retail.models import (
            CustomerReceipt,
            Product,
            SalesInvoice,
            SalesInvoiceLine,
            SalesOrder,
            SalesOrderLine,
            SalesQuotation,
            SalesQuotationLine,
            SalesReturn,
            SalesReturnLine,
        )
        from treasury.models import TreasuryAccount
        from warehouses.models import Warehouse

        company, branch = cls.company, cls.branch
        cls.customer = Customer.objects.create(company=company, name="عميل الطباعة", tax_number="123-456-789")
        cls.supplier = Supplier.objects.create(company=company, name="مورّد الطباعة", tax_number="987-654-321")
        cls.product = Product.objects.create(
            company=company, name="صنف الطباعة", sku="PRN-1", sale_price=Decimal("200")
        )
        cls.warehouse = Warehouse.objects.create(company=company, branch=branch, name="مخزن الطباعة")
        from accounting.models import ChartOfAccount

        cash = ChartOfAccount.objects.filter(company=company, code="1000").first()
        cls.account = TreasuryAccount.objects.create(
            company=company, branch=branch, name="خزينة الطباعة", kind="cash", account=cash, currency=company.currency
        )

        cls.invoice = SalesInvoice.objects.create(
            company=company,
            branch=branch,
            customer=cls.customer,
            number="INV-1",
            invoice_date=TODAY,
            payment_method="cash",
            status="DRAFT",
            subtotal=Decimal("1000"),
            discount_total=Decimal("50"),
            tax_total=Decimal("133"),
            total=Decimal("1083"),
            currency=company.currency,
            exchange_rate=Decimal("1"),
            subtotal_fc=Decimal("1000"),
            discount_total_fc=Decimal("50"),
            tax_total_fc=Decimal("133"),
            total_fc=Decimal("1083"),
        )
        SalesInvoiceLine.objects.create(
            invoice=cls.invoice,
            product=cls.product,
            quantity=Decimal("5"),
            unit_price=Decimal("200"),
            tax_rate=Decimal("14"),
            line_total=Decimal("1000"),
        )

        cls.quotation = SalesQuotation.objects.create(
            company=company,
            branch=branch,
            customer=cls.customer,
            number="QT-1",
            quotation_date=TODAY,
            status="DRAFT",
            subtotal=Decimal("500"),
            discount_total=Decimal("0"),
            tax_total=Decimal("70"),
            total=Decimal("570"),
        )
        SalesQuotationLine.objects.create(
            quotation=cls.quotation,
            product=cls.product,
            quantity=Decimal("2"),
            unit_price=Decimal("250"),
            tax_rate=Decimal("14"),
            line_total=Decimal("500"),
        )

        cls.sales_order = SalesOrder.objects.create(
            company=company,
            branch=branch,
            customer=cls.customer,
            number="SO-1",
            order_date=TODAY,
            status="DRAFT",
            subtotal=Decimal("250"),
            discount_total=Decimal("0"),
            tax_total=Decimal("35"),
            total=Decimal("285"),
        )
        SalesOrderLine.objects.create(
            order=cls.sales_order,
            product=cls.product,
            quantity=Decimal("1"),
            unit_price=Decimal("250"),
            tax_rate=Decimal("14"),
            line_total=Decimal("250"),
        )

        cls.sales_return = SalesReturn.objects.create(
            company=company,
            branch=branch,
            customer=cls.customer,
            sales_invoice=cls.invoice,
            treasury_account=cls.account,
            number="SR-1",
            return_date=TODAY,
            status="DRAFT",
            subtotal=Decimal("200"),
            discount_total=Decimal("0"),
            adjustments_total=Decimal("0"),
            adjustments_tax_total=Decimal("0"),
            tax_total=Decimal("28"),
            total=Decimal("228"),
        )
        SalesReturnLine.objects.create(
            sales_return=cls.sales_return,
            product=cls.product,
            quantity=Decimal("1"),
            unit_price=Decimal("200"),
            tax_rate=Decimal("14"),
            line_total=Decimal("200"),
        )

        cls.receipt = CustomerReceipt.objects.create(
            company=company,
            branch=branch,
            customer=cls.customer,
            treasury_account=cls.account,
            number="CR-1",
            receipt_date=TODAY,
            amount=Decimal("1083"),
        )

        cls.purchase_order = PurchaseOrder.objects.create(
            company=company,
            branch=branch,
            supplier=cls.supplier,
            number="PO-1",
            order_date=TODAY,
            status="DRAFT",
            subtotal=Decimal("400"),
            tax_total=Decimal("56"),
            total=Decimal("456"),
        )
        po_line = PurchaseOrderLine.objects.create(
            order=cls.purchase_order,
            product=cls.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
            line_total=Decimal("400"),
        )

        # فاتورة شراء: المستند الذي يصل للمورّد — تُطبع من الخادم مثل فاتورة البيع.
        cls.purchase_invoice = PurchaseInvoice.objects.create(
            company=company,
            branch=branch,
            supplier=cls.supplier,
            number="PUR-1",
            invoice_date=TODAY,
            due_date=TODAY,
            status="DRAFT",
            subtotal=Decimal("400"),
            tax_total=Decimal("56"),
            total=Decimal("456"),
            notes="توريد ديسمبر",
        )
        PurchaseInvoiceLine.objects.create(
            invoice=cls.purchase_invoice,
            product=cls.product,
            quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
            line_total=Decimal("400"),
        )

        cls.goods_receipt = GoodsReceiptNote.objects.create(
            company=company,
            branch=branch,
            supplier=cls.supplier,
            purchase_order=cls.purchase_order,
            warehouse=cls.warehouse,
            number="GRN-1",
            receipt_date=TODAY,
            status="DRAFT",
        )
        GoodsReceiptLine.objects.create(
            goods_receipt=cls.goods_receipt,
            purchase_order_line=po_line,
            product=cls.product,
            received_quantity=Decimal("4"),
            unit_cost=Decimal("100"),
            batch_number="B1",
        )

        cls.purchase_return = PurchaseReturn.objects.create(
            company=company,
            branch=branch,
            supplier=cls.supplier,
            number="PR-1",
            return_date=TODAY,
            status="DRAFT",
            subtotal=Decimal("100"),
            tax_total=Decimal("14"),
            total=Decimal("114"),
        )
        PurchaseReturnLine.objects.create(
            purchase_return=cls.purchase_return,
            product=cls.product,
            quantity=Decimal("1"),
            unit_cost=Decimal("100"),
            tax_rate=Decimal("14"),
            line_total=Decimal("100"),
        )

        cls.supplier_payment = SupplierPayment.objects.create(
            company=company,
            branch=branch,
            supplier=cls.supplier,
            treasury_account=cls.account,
            number="SP-1",
            payment_date=TODAY,
            amount=Decimal("456"),
        )

        cls.cheque = Cheque.objects.create(
            company=company,
            branch=branch,
            kind="RECEIVED",
            cheque_number="000123",
            bank_name="بنك مصر",
            amount=Decimal("5000"),
            issue_date=TODAY,
            due_date=TODAY,
            customer=cls.customer,
            status="PENDING",
        )

        cls.project = Project.objects.create(
            company=company,
            branch=branch,
            name="مشروع الطباعة",
            client=cls.customer,
            location="طنطا",
            start_date=TODAY,
            end_date=TODAY,
            budget=Decimal("500000"),
        )
        subcontractor = Subcontractor.objects.create(company=company, supplier=cls.supplier, name="مقاول الطباعة")
        contract = SubcontractorContract.objects.create(
            company=company,
            project=cls.project,
            subcontractor=subcontractor,
            number="SC-1",
            title="أعمال",
            amount=Decimal("100000"),
            retention_rate=Decimal("5"),
            start_date=TODAY,
            end_date=TODAY,
        )
        cls.certificate = SubcontractorCertificate.objects.create(
            company=company,
            contract=contract,
            number="CERT-1",
            certificate_date=TODAY,
            amount=Decimal("25000"),
            retention_amount=Decimal("1250"),
            status="DRAFT",
        )

        cls.waybill = Waybill.objects.create(
            company=company,
            branch=branch,
            number="WB-1",
            shipper=cls.customer,
            owner=cls.supplier,
            origin="طنطا",
            destination="القاهرة",
            pickup_date=TODAY,
            cargo_description="بضائع",
            pieces=Decimal("10"),
            weight=Decimal("500"),
            client_price=Decimal("3000"),
            tax_rate=Decimal("14"),
            status="DRAFT",
        )

        # تصفية صاحب عربية: النوع مسجَّل في DOCUMENTS منذ #676، ويلزمه كائن
        # حقيقي بأرقامه (تأمين/ادخار/خصم منبع) حتى يُنفَّذ بنّاء الورقة على
        # مسار الأرقام لا على هيكل فاضي.
        from logistics.models import OwnerSettlement

        cls.settlement = OwnerSettlement.objects.create(
            company=company,
            branch=branch,
            owner=cls.supplier,
            settlement_date=TODAY,
            number="OS-1",
            gross_entitlement=Decimal("4000"),
            commission_total=Decimal("400"),
            withholding_total=Decimal("150"),
            insurance_total=Decimal("100"),
            savings_total=Decimal("50"),
            wht_rate=Decimal("1"),
            wht_base=Decimal("3450"),
            wht_amount=Decimal("39"),
            net_paid=Decimal("3411"),
        )

        # قيد يومية للطباعة: الورقة الرسمية للقيد تحتاج قيدًا متوازنًا
        # (المبلغ بالحروف يُكتب للمتوازن وحده).
        cls.journal_entry = JournalEntry.objects.create(
            company=cls.company,
            branch=cls.branch,
            number="JV-PRINT-1",
            entry_date=TODAY,
            description="قيد اختبار الطباعة",
        )
        JournalLine.objects.create(
            entry=cls.journal_entry,
            account=get_account(cls.company, "1000"),
            debit=Decimal("1000"),
            credit=Decimal("0"),
            description="نقدية",
        )
        JournalLine.objects.create(
            entry=cls.journal_entry,
            account=get_account(cls.company, "3100"),
            debit=Decimal("0"),
            credit=Decimal("1000"),
            description="رأس المال",
        )
        cls.objects = {
            "journal_entry": cls.journal_entry,
            "sales_invoice": cls.invoice,
            "sales_quotation": cls.quotation,
            "sales_order": cls.sales_order,
            "sales_return": cls.sales_return,
            "customer_receipt": cls.receipt,
            "purchase_invoice": cls.purchase_invoice,
            "purchase_order": cls.purchase_order,
            "goods_receipt": cls.goods_receipt,
            "purchase_return": cls.purchase_return,
            "supplier_payment": cls.supplier_payment,
            "cheque": cls.cheque,
            "subcontractor_certificate": cls.certificate,
            "waybill": cls.waybill,
            "owner_settlement": cls.settlement,
        }
        cls.expected_total = {
            "journal_entry": Decimal("1000"),
            "sales_invoice": Decimal("1083"),
            "sales_quotation": Decimal("570"),
            "sales_order": Decimal("285"),
            "sales_return": Decimal("228"),
            "customer_receipt": Decimal("1083"),
            "purchase_invoice": Decimal("456"),
            "purchase_order": Decimal("456"),
            "goods_receipt": Decimal("400"),
            "purchase_return": Decimal("114"),
            "supplier_payment": Decimal("456"),
            "cheque": Decimal("5000"),
            "subcontractor_certificate": Decimal("23750"),
            "waybill": Decimal("3420"),
            "owner_settlement": Decimal("3411"),
        }

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _get(self, doc_type, obj=None):
        obj = obj or self.objects[doc_type]
        return self.client.get(URL.format(doc_type=doc_type, pk=obj.pk), {"company": self.company.pk})

    def test_every_new_doc_type_is_registered_in_print_templates(self):
        keys = {key for key, _label in DOC_TYPES}
        for doc_type in self.objects:
            self.assertIn(doc_type, keys)

    def test_each_document_type_prints_with_header_branch_currency_and_words(self):
        for doc_type in self.objects:
            with self.subTest(doc_type=doc_type):
                resp = self._get(doc_type)
                self.assertEqual(resp.status_code, 200, resp.content)
                data = resp.data
                self.assertEqual(data["doc_type"], doc_type)
                self.assertTrue(data["title"])
                self.assertEqual(data["company"]["name"], self.company.name)
                self.assertEqual(data["branch"]["name"], self.branch.name)
                self.assertEqual(data["currency"]["code"], "EGP")
                self.assertTrue(data["amount_in_words"].startswith("فقط "))
                self.assertTrue(data["meta"])
                self.assertEqual(data["template"], "classic")

    def test_printed_total_matches_saved_document_total(self):
        for doc_type, expected in self.expected_total.items():
            with self.subTest(doc_type=doc_type):
                resp = self._get(doc_type)
                strong_values = [total["value"] for total in resp.data["totals"] if total["strong"]]
                self.assertTrue(strong_values, f"{doc_type} بلا إجمالي")
                printed = Decimal(strong_values[-1].replace(",", ""))
                self.assertEqual(printed, expected)

    def test_amount_in_words_matches_the_printed_total(self):
        resp = self._get("sales_quotation")
        self.assertEqual(resp.data["amount_in_words"], amount_in_words(Decimal("570"), "EGP"))

    def test_purchase_invoice_sheet_has_supplier_totals_and_words(self):
        """فاتورة الشراء تطبع من الخادم: المورّد، الإجمالي، والمبلغ بالحروف."""
        resp = self._get("purchase_invoice")
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.data
        self.assertEqual(data["doc_type"], "purchase_invoice")
        self.assertIn("فاتورة شراء", data["title"])
        labels = [row["label"] for row in data["meta"]]
        self.assertIn("المورّد", labels)
        self.assertIn("الرقم الضريبي للمورّد", labels)
        # بند واحد بكمية ٤ × ١٠٠، وإجمالي ٤٥٦ مع الضريبة.
        self.assertEqual(len(data["rows"]), 1)
        totals = {row["label"]: row["value"] for row in data["totals"]}
        self.assertEqual(totals["الإجمالي"], "456.00")
        self.assertEqual(data["amount_in_words"], amount_in_words(Decimal("456"), "EGP"))
        # رمز الفاتورة الإلكترونية للمبيعات فقط.
        self.assertEqual(data["qr_svg"], "")

    def test_sales_invoice_carries_einvoice_qr(self):
        # الرمز الرسمي للمستند الصادر: الفاتورة تُطبع مرحّلة (كان الاختبار
        # يطبع مسودة ويتوقع رمزًا رسميًا عليها — وهو ما منعه إصلاح 16 ديسمبر).
        self.invoice.status = "POSTED"
        self.invoice.save(update_fields=["status"])
        resp = self._get("sales_invoice")
        self.assertTrue(resp.data["qr_svg"].startswith("data:image/svg+xml;base64,"))
        self.assertIn("ETA", resp.data["qr_note"])

    def test_draft_sales_invoice_has_no_einvoice_qr(self):
        """مسودة ليست مستندًا صادرًا: لا رمز رسمي ولا تسمية جهة."""
        self.assertEqual(self.invoice.status, "DRAFT")
        resp = self._get("sales_invoice")
        self.assertEqual(resp.data["qr_svg"], "")
        self.assertEqual(resp.data["qr_note"], "")

    def test_other_documents_have_no_qr(self):
        resp = self._get("sales_quotation")
        self.assertEqual(resp.data["qr_svg"], "")

    def test_template_setting_applies_to_the_sheet(self):
        set_template(self.company, "sales_order", "modern")
        resp = self._get("sales_order")
        self.assertEqual(resp.data["template"], "modern")

    def test_unknown_doc_type_is_404(self):
        resp = self.client.get(URL.format(doc_type="nope", pk=1), {"company": self.company.pk})
        self.assertEqual(resp.status_code, 404)

    def test_document_of_another_company_is_404(self):
        other_company, other_branch, other_roles = make_company(name="شركة أخرى")
        from partners.models import Customer

        other_customer = Customer.objects.create(company=other_company, name="عميل آخر")
        from retail.models import SalesQuotation

        foreign = SalesQuotation.objects.create(
            company=other_company,
            branch=other_branch,
            customer=other_customer,
            number="QT-X",
            quotation_date=TODAY,
            status="DRAFT",
            subtotal=Decimal("10"),
            discount_total=Decimal("0"),
            tax_total=Decimal("0"),
            total=Decimal("10"),
        )
        resp = self._get("sales_quotation", foreign)
        self.assertEqual(resp.status_code, 404)

    def test_document_of_another_branch_is_404_for_branch_user(self):
        from core.models import Branch
        from retail.models import SalesQuotation

        second_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        foreign = SalesQuotation.objects.create(
            company=self.company,
            branch=second_branch,
            customer=self.customer,
            number="QT-B2",
            quotation_date=TODAY,
            status="DRAFT",
            subtotal=Decimal("10"),
            discount_total=Decimal("0"),
            tax_total=Decimal("0"),
            total=Decimal("10"),
        )
        branch_user = make_user(
            self.company, self.branch, self.roles, username="branch-accountant", role_key="accountant"
        )
        client = APIClient()
        client.force_authenticate(user=branch_user)
        resp = client.get(URL.format(doc_type="sales_quotation", pk=foreign.pk), {"company": self.company.pk})
        self.assertEqual(resp.status_code, 404)
        # ونفس المستخدم يطبع مستند فرعه.
        own = client.get(URL.format(doc_type="sales_quotation", pk=self.quotation.pk), {"company": self.company.pk})
        self.assertEqual(own.status_code, 200, own.content)

    def test_user_without_module_permission_is_refused(self):
        viewer = make_user(self.company, self.branch, self.roles, username="viewer", role_key="viewer")
        client = APIClient()
        client.force_authenticate(user=viewer)
        # viewer يملك العرض في كل الموديولات، فالاختبار على موديول معطّل:
        from modules.models import CompanyModule

        CompanyModule.objects.filter(company=self.company, module__code="logistics").update(is_active=False)
        resp = client.get(URL.format(doc_type="waybill", pk=self.waybill.pk), {"company": self.company.pk})
        self.assertEqual(resp.status_code, 403)
        CompanyModule.objects.filter(company=self.company, module__code="logistics").update(is_active=True)

    def test_anonymous_is_refused(self):
        client = APIClient()
        resp = client.get(URL.format(doc_type="sales_invoice", pk=self.invoice.pk), {"company": self.company.pk})
        self.assertIn(resp.status_code, (401, 403))

    def test_every_registered_document_has_a_builder(self):
        self.assertEqual(set(DOCUMENTS), set(self.objects))
