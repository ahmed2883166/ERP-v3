"""سباق البيع/إغلاق الوردية: بيع بدأ قبل الإغلاق لا يترحّل بعده.

الثغرة: `pos_sale` كان يقرأ الوردية المفتوحة بلا قفل، فيدخل بيع في نفس
اللحظة التي يقرأ فيها `close_pos_session` حركات الدرج. الإغلاق يحسب
المتوقع ثم يقفل، والبيع يزيد الخزينة بعده فيطلع فرق بين الدرج والمحضر.

الإصلاح: الطرفان يقفلان صف الوردية نفسه (`select_for_update`) — البيع
يستنى الإغلاق، وبعد القفل يعيد قراءة الحالة فيرفض إن كانت مغلقة.
"""

import threading
import time
from decimal import Decimal

from django.db import connection, transaction
from django.test import TransactionTestCase

from accounting.services import get_account
from retail.models import PosSession, Product, SalesInvoice, Stock
from retail.services import close_pos_session, pos_sale
from retail.tests import make_company
from treasury.models import TreasuryAccount


class PosShiftLockTests(TransactionTestCase):
    # قاعدة التست تُفرَّغ بعد كل TransactionTestCase؛ بلا هذا العلم تفقد
    # بيانات الهجرات (حزم البلد والأكواد الضريبية) فيفشل أي كلاس بعدها
    # في نفس القاعدة — أي أن نتيجة الشارد تعتمد على ترتيب التستات.
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="POS-LOCK-1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.session = PosSession.objects.create(company=self.company, branch=self.branch, treasury_account=self.cash)
        Stock.objects.create(company=self.company, branch=self.branch, product=self.product, quantity=Decimal("50"))

    def _sell(self):
        return pos_sale(
            company=self.company,
            branch=self.branch,
            payment_method=SalesInvoice.PaymentMethod.CASH,
            treasury_account=self.cash,
            items=[{"product": self.product, "quantity": "1"}],
            created_by=self.user,
        )

    def test_sale_waits_for_close_and_is_refused_after_it(self):
        holding = threading.Event()
        release = threading.Event()
        closer_errors, seller_errors = [], []

        def closer():
            try:
                with transaction.atomic():
                    PosSession.objects.select_for_update().get(pk=self.session.pk)
                    holding.set()
                    release.wait(15)
                    close_pos_session(PosSession.objects.get(pk=self.session.pk), counted_cash=Decimal("0"))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                closer_errors.append(exc)
            finally:
                connection.close()

        def seller():
            try:
                self._sell()
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                seller_errors.append(exc)
            finally:
                connection.close()

        closer_thread = threading.Thread(target=closer)
        closer_thread.start()
        self.assertTrue(holding.wait(15), "خيط الإغلاق لم يبدأ")
        seller_thread = threading.Thread(target=seller)
        seller_thread.start()
        # البائع لازم يكون واقفًا على قفل الوردية قبل الإغلاق.
        time.sleep(0.5)
        release.set()
        closer_thread.join(30)
        seller_thread.join(30)

        self.assertEqual(closer_errors, [], "الإغلاق نفسه فشل")
        self.assertEqual(len(seller_errors), 1, "البيع مرّ على وردية مغلقة")
        # Postgres يعيد تقييم شرط `status=OPEN` بعد الحصول على القفل، فالرسالة
        # قد تكون «لا توجد وردية مفتوحة» بدل «الوردية اتقفلت» — المهم أن
        # البيع اترفض وماوصلش للترحيل.
        self.assertIn("وردية", str(seller_errors[0]))
        self.assertEqual(SalesInvoice.objects.filter(company=self.company, branch=self.branch).count(), 0)
        self.assertEqual(
            SalesInvoice.objects.filter(
                company=self.company, branch=self.branch, status=SalesInvoice.Status.POSTED
            ).count(),
            0,
        )
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, PosSession.Status.CLOSED)

    def test_sale_still_posts_on_an_open_session(self):
        invoice = self._sell()
        self.assertEqual(invoice.status, SalesInvoice.Status.POSTED)
