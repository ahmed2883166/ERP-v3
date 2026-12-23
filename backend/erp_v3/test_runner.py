"""حدّ زمني لكل تست: التست المعلّق يفشل بوضوح بدل أن يحرق الشارد كله.

شوهد شارد `Backend tests` يستهلك ٢٢ دقيقة، ومهلة الجوب ٦٠ دقيقة: تست واحد
معلّق كان كفيلًا بحرق المهلة كلها قبل أن يظهر أي خطأ باسمه. الحدّ هنا على
مستوى الـrunner، لا تعديل في التستات نفسها:

* المتسلسل: السقف يُطبَّق في `run_suite` قبل التشغيل.
* المتوازي: كل عامل يستقبل مجموعته بعد فكّ التسلسل، والسقف يُطبَّق هناك عبر
  `runner_class` الخاص بالمجموعة — فلا شيء غير قابل للتسلسل (closures) يدخل
  في كائنات التست التي تُمرَّر بين العمليات.

عند التجاوز يُرفع `TimeoutError` داخل التست فيُسجَّل فاشلًا باسمه، ويظهر في
التتبّع الإطار الذي كان معلّقًا. وشبكة أمان: لو ابتلع التست الاستثناء، تخرج
العملية بتتبّع كامل بعد ضعف السقف بدل أن تكمل صامتة.

السقف بالثواني من `TEST_TIMEOUT_SECONDS` (افتراضي ٣٠٠ = ٥ دقائق)، ويُضبط من
البيئة بـERP_TEST_TIMEOUT_SECONDS. القيمة صفر تعطّل الحدّ.
"""

import faulthandler
import signal
import threading

from django.conf import settings
from django.test.runner import DiscoverRunner, ParallelTestSuite, RemoteTestRunner

DEFAULT_TIMEOUT_SECONDS = 300


def _timeout_seconds():
    try:
        return int(getattr(settings, "TEST_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS) or 0)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SECONDS


def _timeout_error(seconds, test_id):
    def _handler(signum, frame):
        raise TimeoutError(
            f"التست {test_id} تجاوز السقف الزمني ({seconds} ثانية) — أوقفناه بدل أن "
            "يعلّق الشارد. الإطار الأعلى في هذا التتبّع هو مكان التعليق."
        )

    return _handler


def _run_with_deadline(original, result, seconds, test_id):
    """يشغّل التست داخل سقف زمني (SIGALRM) مع تتبّع احتياطي عند التجاوز."""
    if threading.current_thread() is not threading.main_thread():
        return original(result)
    previous = signal.signal(signal.SIGALRM, _timeout_error(seconds, test_id))
    faulthandler.dump_traceback_later(seconds * 2, exit=True)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        return original(result)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        faulthandler.cancel_dump_traceback_later()
        signal.signal(signal.SIGALRM, previous)


def _iter_tests(suite):
    for item in suite:
        if isinstance(item, DiscoverRunner.test_suite):
            yield from _iter_tests(item)
        else:
            yield item


def arm_suite(suite, seconds=None):
    """يضع سقفًا زمنيًا على كل تست في المجموعة بلا تعديل في التستات."""
    seconds = _timeout_seconds() if seconds is None else seconds
    if not seconds or seconds <= 0:
        return
    for test in _iter_tests(suite):
        if getattr(test, "_erp_deadline_armed", False):
            continue
        original = test.run
        test_id = test.id()

        def run(result=None, _original=original, _seconds=seconds, _id=test_id):
            return _run_with_deadline(_original, result, _seconds, _id)

        test.run = run
        test._erp_deadline_armed = True


class TimeoutRemoteTestRunner(RemoteTestRunner):
    """عامل التشغيل المتوازي: يضع السقف على مجموعته بعد فكّ التسلسل."""

    def run(self, suite):
        arm_suite(suite)
        return super().run(suite)


class TimeoutParallelTestSuite(ParallelTestSuite):
    runner_class = TimeoutRemoteTestRunner


class TimeoutDiscoverRunner(DiscoverRunner):
    parallel_test_suite = TimeoutParallelTestSuite

    def run_suite(self, suite, **kwargs):
        # المتوازي يضع السقف داخل العامل (الكائنات هنا تُسلسَل وتُرسَل)،
        # والمتسلسل يضعه هنا مباشرة.
        if not (self.parallel and self.parallel > 1):
            arm_suite(suite)
        return super().run_suite(suite, **kwargs)
