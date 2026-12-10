"""تدقيق مستندات الشركاء — العملاء والموردون وأرصدتهم الافتتاحية.

إنشاء شريك برصيد افتتاحي يرحّل قيدًا فعليًا (post_journal يسجّل القيد
نفسه)، وهنا يُسجَّل حدث إنشاء الشريك بقيمته الافتتاحية ومن أنشأه.
تعديل الرصيد الافتتاحي بعده يمرّ من `_adjust_opening_balance` وحده
وهو يسجّل قديم ← جديد والسبب ورقم قيد الفرق.
"""

CUSTOMER_AUDIT_FIELDS = (
    "name",
    "phone",
    "email",
    "address",
    "tax_number",
    "credit_limit",
    "opening_balance",
    "discount_percent",
    "discount_fixed",
    "payment_term",
    "price_list",
    "is_active",
)

SUPPLIER_AUDIT_FIELDS = (
    "name",
    "phone",
    "email",
    "address",
    "tax_number",
    "opening_balance",
    "payment_term",
    "price_list",
    "is_active",
)


def opening_balance_created(before, after, result):
    return {"opening_balance": str(result.opening_balance or 0)}
