"""التخزين المؤقت للقراءات الساخنة — قراءة فقط، بفترات قصيرة.

لا يُخزَّن أي رصيد مرحّل حديثًا بلا إبطال: ميزان المراجعة يُخزَّن
60 ثانية ويُبطَل عند كل ترحيل/عكس قيد (رفع رقم إصدار الشركة في
post_journal). التنبيهات والتقويم الضريبي تُخزَّن 300 ثانية —
تنبيهات لا أرصدة، فتأخر 5 دقائق مقبول وموثّق.
"""

from django.core.cache import cache

TRIAL_BALANCE_TTL = 60
ALERTS_TTL = 300


def _version_key(company_id):
    return f"erp-v3:company-version:{company_id}"


def company_cache_version(company_id):
    """رقم إصدار ذاكرة الشركة — يرتفع عند كل ترحيل/عكس قيد."""
    return cache.get(_version_key(company_id)) or 0


def bump_company_cache_version(company_id):
    """إبطال كل قراءات الشركة المخزّنة (يُستدعى من post_journal)."""
    try:
        cache.incr(_version_key(company_id))
    except ValueError:
        cache.set(_version_key(company_id), 1, None)


def trial_balance_cache_key(company_id, date_from, date_to, branch_id=None):
    return f"erp-v3:tb:{company_id}:v{company_cache_version(company_id)}:{date_from}:{date_to}:b{branch_id or 'all'}"


def alerts_cache_key(company_id, branch_id=None):
    """مفتاح تنبيهات الشركة في فرع واحد.

    الفرع جزء من المفتاح: نتيجة محسوبة بفرع واحد لا تُقدَّم لفرع آخر
    ولا لنطاق «كل الفروع». branch_id=None تعني كل الفروع (لمن يملك
    branch:all فقط — الحارس في branch_from_request).
    """
    return f"erp-v3:alerts:{company_id}:b{branch_id or 'all'}"


def tax_periods_cache_key(company_id):
    return f"erp-v3:tax-periods:{company_id}"
