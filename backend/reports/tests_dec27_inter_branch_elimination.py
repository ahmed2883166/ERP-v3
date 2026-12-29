"""إفصاح جاري الفروع (1900) في الميزانية المجمّعة (٢٧ كانون الأول ٢٠٢٦).

كل فرع يحمل طرفه من الجاري: مدين (مستحق على الفرع المستلم) في المرسل،
دائن في المستلم. فمجموع ميزانيات الفروع يزيد عن الميزانية المجمّعة بمقدار
الجاري المدين، والمجمع يلغيه لأن الطرفين فيه — وكان الفرق يظهر بلا سطر
يُفسّره. الآن `balance_sheet` يُرجع `inter_branch_clearing` (رصيد 1900 في
نطاق التقرير) و`inter_branch_elimination` (الملغى في التجميع) مع نص إفصاح،
فتتساوى ميزانيات الفروع مع المجمع بعد خصم الملغى.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_or_create_account, post_journal
from core.models import Branch
from reports.services import balance_sheet
from retail.tests import make_company


class InterBranchEliminationTests(TestCase):
    def setUp(self):
        self.company, self.main_branch, self.user = make_company()
        self.second_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.today = datetime.date.today()
        self.clearing = get_or_create_account(self.company, "1900")

    def transfer_clearing(self, amount="150"):
        """أثر تحويل بين فرعين على 1900: مدين المرسل / دائن المستلم."""
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="تحويل بين فرعين",
            source_type="stock_transfer",
            source_id="T-1",
            lines=[
                {
                    "account": self.clearing,
                    "branch": self.main_branch,
                    "debit": Decimal(amount),
                    "credit": Decimal("0"),
                },
                {
                    "account": self.clearing,
                    "branch": self.second_branch,
                    "debit": Decimal("0"),
                    "credit": Decimal(amount),
                },
            ],
        )

    def test_branch_sheets_show_their_clearing_and_consolidated_shows_elimination(self):
        self.transfer_clearing()
        sender = balance_sheet(self.company, self.today, branch=self.main_branch)
        receiver = balance_sheet(self.company, self.today, branch=self.second_branch)
        consolidated = balance_sheet(self.company, self.today)
        self.assertEqual(sender["inter_branch_clearing"], "150.00")
        self.assertEqual(sender["inter_branch_elimination"], "0.00")
        self.assertEqual(receiver["inter_branch_clearing"], "-150.00")
        # المجمع يلغي الطرفين: صافي 1900 صفر، والملغى 150 معروض صراحةً.
        self.assertEqual(consolidated["inter_branch_clearing"], "0.00")
        self.assertEqual(consolidated["inter_branch_elimination"], "150.00")
        self.assertIsNotNone(consolidated["inter_branch_note_ar"])
        self.assertIn("1900", consolidated["inter_branch_note_ar"])

    def test_branch_totals_reconcile_with_consolidated_after_elimination(self):
        self.transfer_clearing()
        sender = balance_sheet(self.company, self.today, branch=self.main_branch)
        receiver = balance_sheet(self.company, self.today, branch=self.second_branch)
        consolidated = balance_sheet(self.company, self.today)
        eliminated = Decimal(consolidated["inter_branch_elimination"])
        assets_sum = Decimal(sender["assets"]) + Decimal(receiver["assets"])
        liabilities_sum = Decimal(sender["liabilities"]) + Decimal(receiver["liabilities"])
        # الجاري طرفان: أصل في المرسل والتزام في المستلم، والمجمع يلغي
        # الاثنين. بدون الإفصاح كان الفرق 150 بلا تفسير؛ بعده يتساوى الطرفان.
        self.assertEqual(assets_sum - eliminated, Decimal(consolidated["assets"]))
        self.assertEqual(liabilities_sum - eliminated, Decimal(consolidated["liabilities"]))

    def test_elimination_row_is_shown_inside_the_statement(self):
        """سطر الإلغاء داخل أقسام الميزانية لا في ملاحظة تحته."""
        self.transfer_clearing()
        consolidated = balance_sheet(self.company, self.today)
        eliminations = [section for section in consolidated["sections"] if section["key"] == "eliminations"]
        self.assertEqual(len(eliminations), 1)
        section = eliminations[0]
        # صافي القسم صفر: الطرف المدين والطرف الدائن يظهران ثم يلغيان.
        self.assertEqual(section["net_total"], "0.00")
        codes = [line["code"] for line in section["lines"]]
        self.assertEqual(codes, ["1900-1", "1900-2"])
        amounts = [Decimal(line["balance"]) for line in section["lines"]]
        self.assertEqual(sum(amounts, Decimal("0")), Decimal("0"))
        # فرع واحد لا يعرض سطر إلغاء: الإلغاء يخصّ التجميع وحده.
        sender = balance_sheet(self.company, self.today, branch=self.main_branch)
        self.assertEqual([s for s in sender["sections"] if s["key"] == "eliminations"], [])

    def test_no_clearing_means_no_disclosure(self):
        sheet = balance_sheet(self.company, self.today)
        self.assertEqual(sheet["inter_branch_clearing"], "0.00")
        self.assertEqual(sheet["inter_branch_elimination"], "0.00")
        self.assertIsNone(sheet["inter_branch_note_ar"])
        # ولا سطر إلغاء في القائمة: شكل تقرير شركة بفرع واحد كما هو.
        self.assertEqual([s for s in sheet["sections"] if s["key"] == "eliminations"], [])
