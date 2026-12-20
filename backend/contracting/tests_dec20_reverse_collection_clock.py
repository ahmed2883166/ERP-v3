"""عكس التحصيل كان يسجّل الحركة العكسية بتاريخ اليوم الحقيقي بينما حارس
«التاريخ المستقبلي» يقرأ ساعة البرنامج (TEST_TODAY) — فيتضارب في أي تشغيل
ساعةً موحَّدة ويصير العكس «بتاريخ مستقبلي»."""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings

from .models import BillingLine, ProgressBilling
from .services import approve_billing, collect_billing, reverse_collection
from .tests_con1_fixes import ContractingCon1Tests

TODAY = datetime.date(2026, 6, 20)


@override_settings(TEST_TODAY=TODAY)
class ReverseCollectionClockTests(TestCase):
    def setUp(self):
        ContractingCon1Tests.setUp(self)
        # العقد بنسبة محجوز ٠: المستخلص هنا بنسبة ٠ (حارس بند ٦٩).
        self.contract.retention_rate = D("0")
        self.contract.save(update_fields=["retention_rate"])

    def test_reversing_a_collection_dated_today_passes(self):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date=datetime.date(2026, 6, 15),
            retention_rate=D("0"),
            tax_rate=D("0"),
        )
        BillingLine.objects.create(billing=billing, boq_item=self.boq, executed_quantity=D("10"), unit_price=D("1000"))
        approve_billing(billing.pk, company=self.company, actor=self.approver)
        collection = collect_billing(
            company=self.company,
            branch=self.branch,
            billing=billing,
            treasury_account=self.cash,
            collection_date=datetime.date(2026, 6, 15),
            amount=D("10000"),
            user=self.approver,
        )
        reversed_collection = reverse_collection(collection.pk, company=self.company, actor=self.approver)
        self.assertEqual(reversed_collection.status, "REVERSED")
        # تاريخ الحركة العكسية = ساعة البرنامج، لا تاريخ اليوم الحقيقي.
        self.assertEqual(reversed_collection.reversal_transaction.transaction_date, TODAY)
