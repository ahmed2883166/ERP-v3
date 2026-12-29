"""حارس كشف الحساب: صفوف المستندات كلها بنفس عدد العناصر.

عيب كان على main: صفوف الدفعات المقدمة في `all_advance_events` كانت تخرج
بستة عناصر وسبعة في القائمة نفسها (الاعتراف/التخصيص/الاستهلاك لها سبعة)،
والمستهلك يفكّ ستة — فأي كشف حساب فيه دفعة مقدمة معترفًا بها أو مخصصة كان
يقع بـValueError قبل ما يُطبع. العيب عدّى لأن مفيش تست بيكشف كشفًا فيه
دفعة مقدمة.

الحارسان هنا:
١) كشف حقيقي فيه دفعة مقدمة واعتراف وردّ — يخرج سليمًا وكل سطر شايل
   نوع مستنده ومعرّفه.
٢) حارس على الكود نفسه بالـAST: كل `append` لأي قائمة صفوف في
   `partner_statement` بنفس عدد عناصر فكّ التغليف — فأي زيادة صف جديد بعدد
   مختلف تفشل في الـCI بدل ما تفشل عند أحمد.
"""

import ast
import datetime
import pathlib
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from partners.services import create_customer_with_opening
from reports.services import partner_statement
from retail.models import CustomerAdvance, CustomerAdvanceRecognition, CustomerAdvanceRefund
from retail.tests import make_company
from treasury.models import TreasuryAccount


class StatementAdvanceRowsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.customer = create_customer_with_opening(company=self.company, name="عميل دفعات", opening_balance=0)
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دفعات",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("500000"),
            current_balance=Decimal("500000"),
        )
        self.period_from = datetime.date(2026, 1, 1)
        self.period_to = datetime.date(2026, 12, 31)

    def _advance(self, amount="60000", day=datetime.date(2026, 3, 1)):
        return CustomerAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            treasury_account=self.bank,
            advance_date=day,
            amount=Decimal(amount),
            status=CustomerAdvance.Status.PARTIALLY_ALLOCATED,
        )

    def test_statement_with_advance_recognition_and_refund_renders(self):
        """دفعة مقدمة + اعتراف + ردّ: الكشف يخرج وكل سطر شايل مستنده."""
        advance = self._advance()
        CustomerAdvanceRecognition.objects.create(
            advance=advance,
            amount=Decimal("10000"),
            recognition_date=datetime.date(2026, 4, 1),
        )
        CustomerAdvanceRefund.objects.create(
            advance=advance,
            treasury_account=self.bank,
            refund_date=datetime.date(2026, 5, 1),
            amount=Decimal("5000"),
        )

        statement = partner_statement(self.company, "customer", self.customer, self.period_from, self.period_to)

        advance_rows = statement["advance_lines"]
        self.assertTrue(advance_rows, "الدفعة المقدمة واعترافها وردّها لازم يظهروا كسطور في الكشف")
        numbers = {row["number"] for row in advance_rows}
        self.assertIn(advance.number, numbers)
        for row in advance_rows:
            self.assertEqual(
                set(row),
                {"date", "doc_type", "number", "amount", "balance", "journal_entry_id"},
                row,
            )
        # كل سطر حركة في الذمم بنفس المفاتيح — لا سطر ناقص نوع مستنده.
        for line in statement["lines"]:
            self.assertIn("journal_entry_id", line, line)


class StatementRowArityGuardTests(TestCase):
    """حارس بنيوي: أعداد عناصر صفوف `partner_statement` لا تختلف أبدًا."""

    ROW_LISTS = {"events", "advance_events", "all_advance_events"}

    @staticmethod
    def _plain_tuple(target):
        """فكّ تغليف بعدد ثابت — `(a, *_rest)` ليس صفًا كاملًا فلا يُقارن."""
        return isinstance(target, ast.Tuple) and not any(isinstance(elt, ast.Starred) for elt in target.elts)

    def _partner_statement_node(self):
        source = pathlib.Path(__file__).with_name("services.py").read_text(encoding="utf-8")
        module = ast.parse(source)
        for node in ast.walk(module):
            if isinstance(node, ast.FunctionDef) and node.name == "partner_statement":
                return node
        self.fail("partner_statement لم تُوجد في reports/services.py")

    def test_every_row_list_has_one_tuple_length(self):
        node = self._partner_statement_node()
        appended = {}
        unpacked = {}
        for child in ast.walk(node):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) and child.func.attr == "append":
                target = child.func.value
                if isinstance(target, ast.Name) and target.id in self.ROW_LISTS and child.args:
                    first = child.args[0]
                    if isinstance(first, ast.Tuple):
                        appended.setdefault(target.id, set()).add(len(first.elts))
            # `for a, b, c in <list>`: فكّ التغليف
            if isinstance(child, ast.comprehension) and self._plain_tuple(child.target):
                source = child.iter
                if isinstance(source, ast.Name) and source.id in self.ROW_LISTS:
                    unpacked.setdefault(source.id, set()).add(len(child.target.elts))
            if isinstance(child, ast.For) and self._plain_tuple(child.target):
                source = child.iter
                if isinstance(source, ast.Name) and source.id in self.ROW_LISTS:
                    unpacked.setdefault(source.id, set()).add(len(child.target.elts))

        for name, lengths in appended.items():
            self.assertEqual(len(lengths), 1, f"{name}: صفوف بأطوال مختلفة {sorted(lengths)}")
        for name, lengths in unpacked.items():
            self.assertEqual(len(lengths), 1, f"{name}: فكّ تغليف بأطوال مختلفة {sorted(lengths)}")
        for name, lengths in appended.items():
            if name in unpacked:
                self.assertEqual(
                    lengths,
                    unpacked[name],
                    f"{name}: الصفوف تُبنى بـ{sorted(lengths)} وتُفكّ بـ{sorted(unpacked[name])}",
                )
