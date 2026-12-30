"""حارس تطابق طريقة الدفع ونوع حساب الخزينة.

طريقة «نقدي» لا تُقبض إلا على صندوق نقدي، و«بنكي» لا تُقبض إلا على حساب
بنكي — في كل سطر دفعة، وفي الدفعات المختلطة كذلك. الحارس هنا لا في
المسلسل وحده: شاشة البيع، والاستيراد، وأي كتابة خدمية تتجاوز المسلسل.
الفرق بين الطريقة ونوع الحساب لا يظهر خطأً وقت البيع، بل في مطابقة
الدرج بعد شهور (الدفعة تُقيَّد بنكًا والنقد يدخل الدرج فعلًا أو العكس).
"""

from treasury.models import TreasuryAccount

from .models import SalesPayment

METHOD_LABELS = {
    SalesPayment.Method.CASH: "نقدي",
    SalesPayment.Method.BANK: "بنكي",
}

KIND_LABELS = {
    TreasuryAccount.Kind.CASH: "صندوق نقدي",
    TreasuryAccount.Kind.BANK: "حساب بنكي",
}

# نوع حساب الخزينة الذي تفرضه كل طريقة دفع.
METHOD_KINDS = {
    SalesPayment.Method.CASH: TreasuryAccount.Kind.CASH,
    SalesPayment.Method.BANK: TreasuryAccount.Kind.BANK,
}


class PaymentLineError(ValueError):
    """رفض يخص سطر دفع — يُعرض في الـAPI تحت مفتاح payments لا detail."""


def payment_method_account_error(method, account):
    """رسالة الرفض إن كانت الطريقة لا تطابق نوع الحساب، وإلا None.

    method: CASH أو BANK. account: كائن حساب خزينة (أو None).
    الرسالة تسمّي الطريقة والحساب معًا، فيعرف الكاشير أي الاثنين يغيّر.
    """
    method_key = str(method or "").upper()
    expected_kind = METHOD_KINDS.get(method_key)
    if expected_kind is None or account is None:
        return None
    kind = getattr(account, "kind", None)
    if kind is None or kind == expected_kind:
        return None
    method_label = METHOD_LABELS.get(method_key, method_key)
    account_name = getattr(account, "name", None) or str(account)
    return (
        f"طريقة الدفع «{method_label}» على حساب «{account_name}» غير مطابقة: "
        f"«{method_label}» يحتاج {KIND_LABELS[expected_kind]}، "
        f"والحساب المختار {KIND_LABELS.get(kind, kind)}."
    )
