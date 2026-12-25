"""#676 — خصم منبع ١٪ على تسوية صاحب العربية وتأمين/ادخار مفصولين.

البند كان ناقصًا على main: تسوية صاحب العربية كانت تحمل إجمالي احتجاز
واحد (`withholding_total`) يُقيَّد كله على كود محفور، وبلا خصم المنبع
الذي يُلزم به القانون (١٪ على التعاقدات والتوريدات). هنا يُثبَّت:

- النسبة والأساس والمبلغ محفوظون على المستند، والخصم يُقيَّد التزامًا
  على الحساب المربوط (2130 قياسًا) ويُنقص النقد المدفوع.
- احتجاز التأمين والادخار مفصولان بمبلغيهما وحسابيهما من ربط الحسابات.
- غياب الربط يوقف التسوية برسالة تسمّي المفتاح الناقص (لا كود محفور).
- تقرير خصم المنبع وتقرير الربحية يقرآن الخصم، فلا يختلف تقرير عن الدفتر.
- تصفية صاحب العربية مطبوعة بنوع مستند `owner_settlement`.
"""

from decimal import Decimal

from accounting.models import ChartOfAccount
from accounting.services import accounting_settings
from partners.models import Supplier
from reports.services import owner_profitability_report
from tax.services import create_wht_settlement, withholding_tax_report

from .models import OwnerSettlement
from .services import insurance_balance

from .tests import LogisticsBase


class OwnerSettlementWhtTests(LogisticsBase):
    def _settle(self, waybills, **extra):
        payload = {
            "branch": self.branch.pk,
            "owner": self.owner.pk,
            "waybill_ids": waybills,
            "settlement_date": str(self.today),
            "treasury_account": self.treasury.pk,
            "confirm_negative_treasury": True,
        }
        payload.update(extra)
        return self.client.post("/api/logistics/owner-settlements/", payload, format="json")

    def _delivered_waybill(self, owner_price="9000", priced=True, **overrides):
        if priced:
            self.route_price(price="10000")
        wb = self.waybill(owner_price=owner_price, **overrides)
        self.deliver(wb["id"])
        return wb

    def test_one_percent_is_withheld_and_posted_to_its_account(self):
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        data = resp.data
        # الأساس إجمالي المستحق (9000) لا الصافي، والنسبة ١٪ افتراضيًا.
        self.assertEqual(Decimal(data["wht_rate"]), Decimal("1.00"))
        self.assertEqual(data["wht_base"], "9000.00")
        self.assertEqual(data["wht_amount"], "90.00")
        self.assertEqual(data["net_paid"], "8910.00")
        self.assertEqual(self.gl("2130"), Decimal("-90.00"))
        self.assertEqual(self.gl("2000"), Decimal("0.00"))
        settlement = OwnerSettlement.objects.get(pk=data["id"])
        self.assertEqual(settlement.wht_amount, Decimal("90.00"))
        self.assertEqual(settlement.wht_base, Decimal("9000.00"))

    def test_insurance_and_savings_totals_are_stored_separately(self):
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {"owner": self.owner.pk, "withholding_type": "INSURANCE", "withholding_rate": "5"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        data = resp.data
        self.assertEqual(data["insurance_total"], "450.00")
        self.assertEqual(data["savings_total"], "0.00")
        self.assertEqual(data["withholding_total"], "450.00")
        # الإجمالي = مجموع النوعين، والقيد على حسابه من الربط.
        self.assertEqual(self.gl("2320"), Decimal("-450.00"))
        self.assertEqual(self.gl("2321"), Decimal("0.00"))

    def test_savings_goes_to_savings_total(self):
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {"owner": self.owner.pk, "withholding_type": "SAVINGS", "withholding_rate": "5"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["insurance_total"], "0.00")
        self.assertEqual(resp.data["savings_total"], "450.00")
        self.assertEqual(self.gl("2321"), Decimal("-450.00"))
        # الاحتجاز المحفوظ يطابق رصيد الادخار المحسوب من السطور.
        owner = Supplier.objects.get(pk=self.owner.pk)
        self.assertEqual(insurance_balance(owner, self.company, kind="SAVINGS"), Decimal("450.00"))

    def test_zero_rate_is_no_withholding(self):
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]], wht_rate="0")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["wht_amount"], "0.00")
        self.assertEqual(resp.data["net_paid"], "9000.00")
        self.assertEqual(self.gl("2130"), Decimal("0.00"))

    def test_rate_override_is_snapshotted_on_the_document(self):
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]], wht_rate="3")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["wht_rate"]), Decimal("3.00"))
        self.assertEqual(resp.data["wht_amount"], "270.00")
        self.assertEqual(self.gl("2130"), Decimal("-270.00"))

    def test_missing_account_mapping_refuses_the_settlement(self):
        settings_row = accounting_settings(self.company)
        settings_row.owner_wht_account = None
        settings_row.save(update_fields=["owner_wht_account"])
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 400, resp.content)
        # الرسالة تسمّي الربط الناقص، ولا تُرحَّل تسوية على حساب لم يُختر.
        self.assertIn("خصم منبع أصحاب العربيات", str(resp.data))
        self.assertFalse(OwnerSettlement.objects.filter(owner=self.owner).exists())

    def test_mapped_account_is_used_instead_of_standard_code(self):
        custom = ChartOfAccount.objects.create(
            company=self.company,
            code="2199",
            name_ar="خصم منبع مقاولين (حساب الشركة)",
            kind=ChartOfAccount.Kind.LIABILITY,
        )
        settings_row = accounting_settings(self.company)
        settings_row.owner_wht_account = custom
        settings_row.save(update_fields=["owner_wht_account"])
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.gl("2199"), Decimal("-90.00"))
        self.assertEqual(self.gl("2130"), Decimal("0.00"))

    def test_withholding_report_includes_owner_settlement(self):
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        report = withholding_tax_report(self.company, self.today, self.today)
        rows = [row for row in report["suppliers"] if row.get("owner_id") == self.owner.pk]
        self.assertEqual(len(rows), 1, report["suppliers"])
        # صاحب العربية سجل مورّد: سطره بمفتاح مورّده، والتمييز للعرض.
        self.assertEqual(rows[0]["supplier_id"], self.owner.pk)
        self.assertEqual(rows[0]["owner_id"], self.owner.pk)
        self.assertEqual(rows[0]["owner_name"], "صاحب عربية أ")
        # الاسم للعرض كذلك، فشاشة خصم المنبع تقرأ supplier_name.
        self.assertEqual(rows[0]["supplier_name"], "صاحب عربية أ")
        self.assertEqual(Decimal(rows[0]["wht_amount"]), Decimal("90.00"))
        self.assertEqual(Decimal(rows[0]["base"]), Decimal("9000.00"))

    def test_party_who_is_supplier_and_owner_gets_one_row(self):
        """نفس الطرف: فاتورة شراء ٩٠ + تسوية ٩٠ ⇒ سطر واحد ١٨٠ في التقرير والمستند."""
        from purchasing.models import PurchaseInvoice

        PurchaseInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            supplier=self.owner,
            invoice_date=self.today,
            status=PurchaseInvoice.Status.POSTED,
            subtotal=Decimal("9000"),
            total=Decimal("9000"),
            wht_rate=Decimal("1"),
            wht_amount=Decimal("90"),
        )
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)

        report = withholding_tax_report(self.company, self.today, self.today)
        rows = [row for row in report["suppliers"] if row.get("supplier_id") == self.owner.pk]
        self.assertEqual(len(rows), 1, report["suppliers"])
        self.assertEqual(Decimal(rows[0]["wht_amount"]), Decimal("180.00"))
        self.assertEqual(Decimal(rows[0]["base"]), Decimal("18000.00"))
        self.assertEqual(rows[0]["supplier_name"], "صاحب عربية أ")

        settlement = create_wht_settlement(self.company, self.today, self.today)
        self.assertEqual(settlement.lines.count(), 1)
        line = settlement.lines.get()
        self.assertEqual(Decimal(line.wht_amount), Decimal("180.00"))
        self.assertEqual(
            sorted(doc["kind"] for doc in line.documents),
            ["owner_settlement", "purchase_invoice"],
        )

    def test_two_owners_keep_two_separate_report_rows(self):
        """كل صاحب عربية سطر مستقل — لا تجميع بمفتاح رقمي مشترك."""
        first = self._delivered_waybill(owner_price="9000")
        resp = self._settle([first["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        # صاحب عربية تاني بعربيته وسائقه على نفس الخط (سعر الخط متسجل بالفعل).
        vehicle = self.client.post(
            "/api/logistics/vehicles/",
            {"owner": self.owner2.pk, "branch": self.branch.pk, "plate_number": "س ص ع 777", "vehicle_type": "تريلا"},
            format="json",
        )
        self.assertEqual(vehicle.status_code, 201, vehicle.content)
        driver = self.client.post(
            "/api/logistics/drivers/",
            {"owner": self.owner2.pk, "vehicle": vehicle.data["id"], "branch": self.branch.pk, "name": "سائق ب"},
            format="json",
        )
        self.assertEqual(driver.status_code, 201, driver.content)
        second = self._delivered_waybill(
            owner_price="7000",
            priced=False,
            owner=self.owner2.pk,
            vehicle=vehicle.data["id"],
            driver=driver.data["id"],
        )
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner2.pk,
                "waybill_ids": [second["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        report = withholding_tax_report(self.company, self.today, self.today)
        owner_rows = {row["owner_id"]: row for row in report["suppliers"] if row.get("owner_id") is not None}
        self.assertEqual(set(owner_rows), {self.owner.pk, self.owner2.pk})
        self.assertEqual(Decimal(owner_rows[self.owner.pk]["wht_amount"]), Decimal("90.00"))
        self.assertEqual(Decimal(owner_rows[self.owner2.pk]["wht_amount"]), Decimal("70.00"))

    def test_wht_settlement_document_carries_the_owner_line(self):
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement = create_wht_settlement(self.company, self.today, self.today)
        line = settlement.lines.get()
        # السطر باسم صاحب العربية نفسه لا بنص فارغ، ومربوط بمورّده.
        self.assertEqual(line.supplier_name, "صاحب عربية أ")
        self.assertEqual(line.supplier_id, self.owner.pk)
        self.assertEqual(Decimal(line.wht_amount), Decimal("90.00"))
        self.assertEqual([doc["kind"] for doc in line.documents], ["owner_settlement"])

    def test_profitability_report_has_wht_and_reconciles_net(self):
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        report = owner_profitability_report(self.company, self.today, self.today, branch=self.branch)
        row = next(item for item in report["rows"] if item["owner_id"] == self.owner.pk)
        self.assertEqual(Decimal(row["wht"]), Decimal("90.00"))
        # الصافي المحسوب = الإجمالي − الخصم المنبع − الاحتجاز − بقية الخصومات.
        self.assertEqual(Decimal(row["settlement_difference"]), Decimal("0.00"))

    def test_settlement_prints_as_owner_settlement(self):
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {"owner": self.owner.pk, "withholding_type": "INSURANCE", "withholding_rate": "5"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        resp = self.client.get(f"/api/printing/documents/owner_settlement/{settlement_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        sheet = resp.data
        self.assertEqual(sheet["doc_type"], "owner_settlement")
        self.assertEqual(len(sheet["rows"]), 1)
        labels = {item["label"]: item["value"] for item in sheet["totals"]}
        self.assertIn("خصم منبع 1%", labels)
        self.assertEqual(labels["خصم منبع 1%"], "90.00")
        self.assertEqual(labels["تأمين محتجَز"], "450.00")
        self.assertEqual(labels["الصافي المدفوع"], "8,460.00")
        self.assertTrue(sheet["amount_in_words"])

    def test_reversed_settlement_clears_both_liabilities(self):
        wb = self._delivered_waybill()
        resp = self._settle([wb["id"]])
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement_id = resp.data["id"]
        resp = self.client.post(f"/api/logistics/owner-settlements/{settlement_id}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.gl("2130"), Decimal("0.00"))
        # قيد استحقاق البوليصة (دائن 2000) يبقى قائمًا بعد عكس التسوية،
        # فيرجع المستحق لصاحبه كما كان قبلها.
        self.assertEqual(self.gl("2000"), Decimal("-9000.00"))
