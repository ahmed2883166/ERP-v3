"""افتتاحي إقرار القيمة المضافة (١٨ ديسمبر ٢٠٢٦) — البند الحرج من تقرير السيناريوهات.

العيب المثبت: `vat_opening_balance` كان يخصم **صافي الإقرار السابق كاملًا**
بدل المستحق الباقي عليه، ويضيف سداد الإقرار السابق الواقع داخل الشهر.
النتيجة: سداد جزئي ٥٠٠ من إقرار ١٬٤٠٠ كان يخرج افتتاحي الشهر التالي −٥٠٠،
فيُعلن الشهر ٢٠٠ بدل ٧٠٠ ويضيع ٥٠٠ من الإقرارات (مجموع المتبقي + إقرار
الشهر ١٬١٠٠ مقابل ٢١٠٠ = ١٬٦٠٠).

القاعدة بعد الإصلاح: الافتتاحي = رصيد ٢١٠٠ قبل الفترة − **المستحق الباقي**
على الإقرارات السابقة لحظة أول الفترة، بلا إضافة سداد الإقرارات المستحقة
داخل الفترة. وكل حالة تُغلق بمطابقة موقّعة بين الإقرارات والدفتر:
رصيد ٢١٠٠ = مجموع صوافي الإقرارات المُعلنة − السداد النقدي الحيّ.
"""

import datetime
from decimal import Decimal

from django.db import models as dj_models
from django.db.models import Sum
from django.test import TestCase

from accounting.models import JournalLine
from accounting.services import get_account, post_journal, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from tax.models import VatReturn, VatReturnPayment
from tax.services import (
    cancel_vat_payment,
    create_vat_return,
    settle_vat_return,
    submit_vat_return,
    vat_opening_balance,
    vat_preview,
)
from treasury.models import TreasuryAccount

JAN_START = datetime.date(2026, 1, 1)
JAN_END = datetime.date(2026, 1, 31)
FEB_START = datetime.date(2026, 2, 1)
FEB_END = datetime.date(2026, 2, 28)
MAR_START = datetime.date(2026, 3, 1)
MAR_END = datetime.date(2026, 3, 31)

JAN_NET = Decimal("1400")
FEB_NET = Decimal("700")


class VatOpeningBalanceTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        # القيود الصناعية في يناير ٢٠٢٦: الشركة تُنشأ اليوم فتحصل على سنة
        # اليوم وحدها، فتُفتح سنة ٢٠٢٦ صريحًا كما كانت تُفتح قبل عبور السنة.
        create_fiscal_year(self.company, 2026)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("100000"),
        )

    # ————— بناء الحالة (بيانات صناعية بحتة) —————
    def _accrue(self, amount, day):
        """ضريبة مخرجات مستحقة: دائن 2100."""
        post_journal(
            company=self.company,
            entry_date=day,
            description="ضريبة مخرجات",
            lines=[
                {"account": get_account(self.company, "1100"), "debit": amount, "credit": Decimal("0")},
                {"account": get_account(self.company, "2100"), "debit": Decimal("0"), "credit": amount},
            ],
            created_by=self.user,
        )

    def _input(self, amount, day):
        """ضريبة مدخلات: مدين 2100."""
        post_journal(
            company=self.company,
            entry_date=day,
            description="ضريبة مدخلات",
            lines=[
                {"account": get_account(self.company, "2100"), "debit": amount, "credit": Decimal("0")},
                {"account": get_account(self.company, "1100"), "debit": Decimal("0"), "credit": amount},
            ],
            created_by=self.user,
        )

    def _prior_return(self, net=JAN_NET):
        """إقرار يناير المُعلن: صافي الضريبة في 2100 + صف الإقرار."""
        if net > 0:
            self._accrue(net, datetime.date(2026, 1, 20))
        else:
            self._input(-net, datetime.date(2026, 1, 20))
        return VatReturn.objects.create(
            company=self.company,
            period_start=JAN_START,
            period_end=JAN_END,
            status=VatReturn.Status.SUBMITTED,
            output_tax=net if net > 0 else Decimal("0"),
            input_tax=Decimal("0") if net > 0 else -net,
            opening_balance=Decimal("0"),
            net_payable=net,
            created_by=self.user,
        )

    def _feb_return(self):
        """إقرار فبراير: مخرجاته 700 في الدفتر، ثم الإقرار المقدَّم نفسه."""
        self._accrue(FEB_NET, datetime.date(2026, 2, 10))
        feb = create_vat_return(self.company, FEB_START, FEB_END, user=self.user)
        submit_vat_return(feb, user=self.user)
        feb.refresh_from_db()
        return feb

    def _pay(self, vat_return, amount, day, allow_credit_refund=False):
        settle_vat_return(
            vat_return,
            treasury_account=self.cash,
            settlement_date=day,
            amount=amount,
            user=self.user,
            confirm_negative_treasury=True,
            allow_credit_refund=allow_credit_refund,
        )
        vat_return.refresh_from_db()
        return vat_return

    # ————— قياسات مستقلة —————
    def _ledger(self, day):
        """رصيد 2100 الموقّع (دائن − مدين) حتى نهاية اليوم."""
        totals = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status__in=("POSTED", "REVERSED"),
            entry__entry_date__lte=day,
            account=get_account(self.company, "2100"),
        ).aggregate(credit=Sum("credit"), debit=Sum("debit"))
        return (totals["credit"] or Decimal("0")) - (totals["debit"] or Decimal("0"))

    def _assert_reconciles(self, day):
        """مطابقة موقّعة: رصيد 2100 = صوافي الإقرارات المُعلنة − السداد النقدي الحيّ."""
        declared = VatReturn.objects.filter(company=self.company, period_end__lte=day).exclude(
            status=VatReturn.Status.DRAFT
        ).aggregate(total=Sum("net_payable"))["total"] or Decimal("0")
        rows = (
            VatReturnPayment.objects.filter(
                vat_return__company=self.company,
                cancelled_at__isnull=True,
                treasury_account__isnull=False,
                payment_date__lte=day,
            )
            .filter(
                dj_models.Q(treasury_transaction__isnull=True)
                | dj_models.Q(treasury_transaction__journal_entry__status="POSTED")
            )
            .values_list("amount", flat=True)
        )
        paid = sum(rows, Decimal("0"))
        self.assertEqual(
            self._ledger(day),
            Decimal(declared) - Decimal(paid),
            f"الدفتر لا يطابق الإقرارات في {day}",
        )

    # ————— الحالات —————
    def test_unpaid_prior_return_keeps_opening_zero(self):
        self._prior_return()
        feb = self._feb_return()
        self.assertEqual(vat_opening_balance(self.company, FEB_START, FEB_END), Decimal("0.00"))
        self.assertEqual(feb.net_payable, FEB_NET)
        self._pay(feb, FEB_NET, datetime.date(2026, 2, 20))
        # يبقى مستحق يناير وحده في الدفتر.
        self.assertEqual(self._ledger(FEB_END), JAN_NET)
        self._assert_reconciles(FEB_END)

    def test_full_payment_inside_period_keeps_opening_zero(self):
        jan = self._prior_return()
        self._pay(jan, JAN_NET, datetime.date(2026, 2, 5))
        feb = self._feb_return()
        self.assertEqual(vat_opening_balance(self.company, FEB_START, FEB_END), Decimal("0.00"))
        self.assertEqual(feb.net_payable, FEB_NET)
        self._pay(feb, FEB_NET, datetime.date(2026, 2, 25))
        self.assertEqual(self._ledger(FEB_END), Decimal("0.00"))
        self._assert_reconciles(FEB_END)

    def test_partial_payment_inside_period_keeps_opening_zero(self):
        """العيب المبلَّغ عنه: ٥٠٠ من ١٬٤٠٠ داخل فبراير."""
        jan = self._prior_return()
        self._pay(jan, Decimal("500"), datetime.date(2026, 2, 5))
        feb = self._feb_return()
        self.assertEqual(vat_opening_balance(self.company, FEB_START, FEB_END), Decimal("0.00"))
        self.assertEqual(feb.net_payable, FEB_NET)
        self._pay(feb, FEB_NET, datetime.date(2026, 2, 25))
        # الباقي في الدفتر = باقي يناير ٩٠٠، لا أكثر ولا أقل.
        self.assertEqual(self._ledger(FEB_END), Decimal("900.00"))
        self._assert_reconciles(FEB_END)

    def test_cancelled_payment_inside_period_keeps_opening_zero(self):
        jan = self._prior_return()
        self._pay(jan, Decimal("500"), datetime.date(2026, 2, 5))
        payment = jan.payments.get(cancelled_at__isnull=True)
        cancel_vat_payment(payment, reason="سداد بالخطأ", user=self.user)
        feb = self._feb_return()
        self.assertEqual(vat_opening_balance(self.company, FEB_START, FEB_END), Decimal("0.00"))
        self.assertEqual(feb.net_payable, FEB_NET)
        self._pay(feb, FEB_NET, datetime.date(2026, 2, 25))
        # الدفعة الملغاة لا تُنقص المستحق: يناير كامل ما زال قائمًا. وقيد
        # الإلغاء مؤرخ يوم الإلغاء (اليوم) لا بتاريخ الدفعة، فالدفتر عند
        # نهاية فبراير ما زال يحمل الـ500 حتى تاريخ العكس — والمطابقة تُقاس
        # بعد تاريخ الإلغاء.
        self.assertEqual(self._ledger(FEB_END), Decimal("900.00"))
        self._assert_reconciles(datetime.date.today())

    def test_payment_before_period_start_reduces_only_the_outstanding(self):
        jan = self._prior_return()
        self._pay(jan, Decimal("500"), datetime.date(2026, 1, 25))
        feb = self._feb_return()
        self.assertEqual(vat_opening_balance(self.company, FEB_START, FEB_END), Decimal("0.00"))
        self.assertEqual(feb.net_payable, FEB_NET)
        self._pay(feb, FEB_NET, datetime.date(2026, 2, 25))
        self.assertEqual(self._ledger(FEB_END), Decimal("900.00"))
        self._assert_reconciles(FEB_END)

    def test_payment_after_period_end_does_not_change_the_period(self):
        jan = self._prior_return()
        feb = self._feb_return()
        self.assertEqual(vat_opening_balance(self.company, FEB_START, FEB_END), Decimal("0.00"))
        self.assertEqual(feb.net_payable, FEB_NET)
        self._pay(jan, Decimal("500"), datetime.date(2026, 3, 5))
        self._pay(feb, FEB_NET, datetime.date(2026, 3, 6))
        # أول مارس: إقرارا يناير وفبراير مُعلنان وما زالا مستحقين (السداد بعدهما)،
        # فلا يدخل شيء منهما افتتاحيًا وصافي مارس صفر.
        self.assertEqual(vat_opening_balance(self.company, MAR_START, MAR_END), Decimal("0.00"))
        self.assertEqual(self._ledger(MAR_END), Decimal("900.00"))
        self._assert_reconciles(MAR_END)

    def test_credit_refund_inside_period_is_consumed_once(self):
        jan = self._prior_return(net=Decimal("-1000"))
        self._pay(jan, Decimal("1000"), datetime.date(2026, 2, 5), allow_credit_refund=True)
        feb = self._feb_return()
        self.assertEqual(vat_opening_balance(self.company, FEB_START, FEB_END), Decimal("0.00"))
        self.assertEqual(feb.net_payable, FEB_NET)
        # الرصيد الدائن خرج نقدًا: لا يبقى منه شيء في 2100.
        self.assertEqual(self._ledger(FEB_END), FEB_NET)

    def test_credit_not_refunded_carries_forward(self):
        self._prior_return(net=Decimal("-1000"))
        feb = self._feb_return()
        # الرصيد الدائن لم يخرج نقدًا: يُرحّل ويخصم من إقرار فبراير.
        self.assertEqual(vat_opening_balance(self.company, FEB_START, FEB_END), Decimal("-1000.00"))
        self.assertEqual(feb.net_payable, FEB_NET - Decimal("1000"))
        # الإقرار نفسه هو ما يقوله الدفتر: مدخلات يناير 1,000 − مخرجات فبراير 700.
        self.assertEqual(self._ledger(FEB_END), feb.net_payable)

    def test_preview_and_return_agree_on_the_signed_opening(self):
        jan = self._prior_return()
        self._pay(jan, Decimal("500"), datetime.date(2026, 2, 5))
        self._accrue(FEB_NET, datetime.date(2026, 2, 10))
        preview = vat_preview(self.company, FEB_START, FEB_END)
        feb = create_vat_return(self.company, FEB_START, FEB_END, user=self.user)
        self.assertEqual(Decimal(preview["opening_balance"]), feb.opening_balance)
        self.assertEqual(Decimal(preview["net_payable"]), feb.net_payable)
        self.assertEqual(feb.net_payable, FEB_NET)
