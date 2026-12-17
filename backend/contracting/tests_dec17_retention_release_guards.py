"""صرف محجوز مقاول الباطن: لا تاريخ مستقبلي، ولا انفجار على مشروع بلا فرع.

- صرف بتاريخ مستقبلي يُقيّد نقدية وذمة في فترة لم تحدث.
- مشروع بلا فرع يجعل المستند بلا فرع، فيسقط الإدخال على قيد NOT NULL
  برسالة 500 بدل رفض مفهوم.
"""

import datetime
from decimal import Decimal as D

from contracting.models import Subcontractor, SubcontractorContract
from contracting.services import (
    approve_subcontractor_certificate,
    create_subcontractor_certificate,
    release_subcontractor_retention,
)

from .tests_con1_fixes import ContractingCon1Tests

YEAR = 2026


class RetentionReleaseGuardsTests(ContractingCon1Tests):
    def _contract_with_retention(self):
        sub = Subcontractor.objects.create(company=self.company, supplier=self.supplier, name="مقاول باطن")
        contract = SubcontractorContract.objects.create(
            company=self.company,
            subcontractor=sub,
            project=self.project,
            number="SC-REL",
            title="أعمال",
            amount=D("200000"),
            retention_rate=D("5"),
            status="ACTIVE",
        )
        cert = create_subcontractor_certificate(
            company=self.company,
            contract=contract,
            certificate_date=datetime.date(YEAR, 6, 15),
            amount=D("120000"),
            user=self.user,
        )
        approve_subcontractor_certificate(cert.pk, actor=self.approver, company=self.company)
        return contract

    def test_future_release_date_is_refused(self):
        contract = self._contract_with_retention()
        future = datetime.date.today() + datetime.timedelta(days=10)
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            release_subcontractor_retention(
                company=self.company,
                contract=contract,
                treasury_account=self.cash,
                release_date=future,
                amount=D("1000"),
                user=self.user,
            )

    def test_project_without_branch_is_refused_cleanly(self):
        contract = self._contract_with_retention()
        self.project.branch = None
        self.project.save(update_fields=["branch"])
        with self.assertRaisesMessage(ValueError, "فرع"):
            release_subcontractor_retention(
                company=self.company,
                contract=contract,
                treasury_account=self.cash,
                release_date=datetime.date(YEAR, 9, 1),
                amount=D("1000"),
                user=self.user,
            )
