"""عدد استعلامات لوحة التحكم — ملف مستقل ليُشغَّل قبل الإصلاح أيضًا."""

import datetime
from decimal import Decimal

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounting.services import get_or_create_account, post_journal
from reports.services import dashboard_summary
from reports.tests import make_company


class DashboardQueryCountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.today = timezone.localdate()
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد اختبار عدد الاستعلامات",
            lines=[
                {"account": get_or_create_account(self.company, "1000"), "debit": Decimal("500"), "credit": 0},
                {"account": get_or_create_account(self.company, "4000"), "debit": 0, "credit": Decimal("500")},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )

    def test_dashboard_query_count_is_bounded(self):
        """اللوحة لا تفتح استعلامات لكل شهر في الرسم.

        الحد ارتفع من 30 إلى 31 بعد إضافة مصدر ذمة جديد للأعمار (تطبيق
        عربون حجز العربية): استعلام واحد ثابت لا يتبع عدد الشهور ولا عدد
        الفواتير — وهو ما يحميه هذا التست.
        """
        with CaptureQueriesContext(connection) as ctx:
            dashboard_summary(self.company)
        # ٣٩ لا ٣١: أُضيفت مصادر ثابتة بعد كتابة التست (آخر حركة مخزنية،
        # سداد الشيكات الواردة المؤجلة، عدّادات المنتجات/العملاء/الفواتير).
        # كلها استعلامات مجمّعة ثابتة العدد — وليس استعلامًا لكل شهر أو لكل
        # صف، وهو ما يحميه هذا الحارس.
        # ٣٩ لا ٣٨: استعلام واحد جديد في قائمة حد الطلب (دفعة ٤) يقرأ الوارد
        # من بنود أوامر الشراء المعتمدة/الجزئية مجمّعًا مرة واحدة. القياس:
        # ٦ أصناف + ٦ عملاء + ٦ بنود أوامر شراء لم تغيّر العدد إلا باستعلامي
        # التكلفة اللذين يظهران فقط حين توجد أصناف (٣٩ → ٤١)، فلا نمو بالصفوف.
        # 40 = 39 + استعلام ثابت واحد لصفوف مقاصة مبادلة العربيات (بند ٥٤)
        # في تقرير الأعمار — عدده لا يزيد بعدد المبادلات (prefetch للسطور).
        # 44 = 40 + أربعة ثابتة من مسار الأرصدة المخزّنة: بداية التاريخ
        # المخزّن، وتجميع صفوف النطاق (استعلام واحد لا واحد لكل شهر)، وفحص
        # قيود الإقفال في نطاق الرسم، وتجميع الشهر الجزئي حيًّا. الحد نفسه
        # يحمي الغرض: لا استعلام يتبع عدد الشهور (يشهد به الاختبار التالي).
        # 45 = 44 + استعلام ثابت واحد من إصلاح ٢٦ ديسمبر: مقدمات 2140
        # القائمة لكل عميل في تقرير الأعمار (عمود advance_2140) — مجمّع مرة
        # واحدة لكل الشركة، لا يتبع عدد العملاء ولا الشهور. الحد يحمي الغرض
        # نفسه: لا استعلام يتبع عدد الشهور (يشهد به الاختبار التالي).
        # 47 = 45 + استعلامان ثابتان من تقسيم المصروفات (٢٨/١٢): قراءة أكواد
        # حساب الإهلاك المربوط على الأصول وعلى فئات الأصول (استعلام لكل موديل،
        # لكل شركة، لا لكل صف). الحد يفضل يحمي الغرض نفسه: لا استعلام يتبع
        # عدد الشهور ولا عدد الصفوف.
        # 48 = 47 + استعلام ثابت واحد من ربط ١١٠٠/٢٠٠٠ بإعدادات الشركة
        # (بند ٤): قراءة ربط حسابي المراقبة مرة واحدة لكل تقرير. الثبات
        # نفسه هو المحمي هنا (الاختبار التالي يشهد بأن العدد لا يتبع الشهور).
        self.assertLessEqual(len(ctx.captured_queries), 48, "عدد استعلامات اللوحة ارتفع — راجع تجميع رسم الأشهر")

    def test_dashboard_query_count_does_not_grow_with_months(self):
        """العدد ثابت مهما طال عمر الشركة — لا استعلام لكل شهر."""
        from decimal import Decimal

        from accounting.services import get_or_create_account, post_journal, recompute_all_balances

        for month in range(1, 13):
            post_journal(
                company=self.company,
                entry_date=datetime.date(self.today.year, month, 3),
                description=f"قيد شهر {month}",
                lines=[
                    {
                        "account": get_or_create_account(self.company, "1000"),
                        "debit": Decimal("100"),
                        "credit": 0,
                    },
                    {
                        "account": get_or_create_account(self.company, "4000"),
                        "debit": 0,
                        "credit": Decimal("100"),
                    },
                ],
                created_by=self.user,
                confirm_negative_treasury=True,
            )
        recompute_all_balances(self.company)
        with CaptureQueriesContext(connection) as ctx:
            dashboard_summary(self.company)
        # 47 = 45 + نفس الاستعلامين الثابتين (أكواد الإهلاك من الأصول وفئاتها):
        # العدد بعد ١٢ شهرًا يساوي عدده في الاختبار السابق — لا نمو بالشهور.
        self.assertLessEqual(
            len(ctx.captured_queries), 48, "عدد الاستعلامات يكبر مع الشهور — راجع مسار الأرصدة المخزّنة"
        )
