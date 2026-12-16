"""تقييم معادلة بند مرتب على الخادم بأمان.

المعادلة نص يكتبه المستخدم في الشاشة، لكنه **لا يُنفَّذ ككود**: يُحلَّل
بشجرة نحو مجردة (ast) ويُقيَّم بمشغّل صغير يقبل الأعداد والمتغيّرات
المعلنة والجمع والطرح والضرب والقسمة والأقواس فقط. أي عقدة أخرى (نداء
دالة، اسم غير معلن، أس، مقارنة، سمة) تُرفض برسالة عربية. الحساب كله
بـ Decimal حتى لا تدخل أخطاء الفاصلة العائمة في مرتبات.
"""

import ast
from decimal import Decimal, DivisionByZero, InvalidOperation

from django.core.exceptions import ValidationError

# المتغيّرات المسموحة في المعادلة — تُعرض في الشاشة كأزرار إدراج.
FORMULA_VARIABLES = {
    "basic": "الراتب الأساسي",
    "insurance_wage": "الأجر التأميني",
    "base": "أساس الاحتساب المختار",
    "allowances": "البدلات المحسوبة قبله",
    "gross": "إجمالي الاستحقاقات حتى الآن",
    "days": "أيام الاستحقاق في الشهر",
    "hours": "ساعات العمل الإضافي",
    "daily_rate": "قيمة اليوم (الأساسي ÷ مقسوم الأيام)",
    "friday_days": "أيام عمل الجمعة",
    "value": "قيمة البند المسندة",
    "percent": "قيمة البند كنسبة مئوية",
}

MAX_FORMULA_LENGTH = 300


def _reject(node):
    raise ValidationError("المعادلة تحتوي على عنصر غير مسموح. استخدم الأعداد والمتغيّرات المعلنة و+ - * / والأقواس فقط.")


def _eval_node(node, values):
    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, values)
        right = _eval_node(node.right, values)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise ValidationError("المعادلة تقسم على صفر؛ راجع قيمتها.")
            return left / right
        return _reject(node)
    if isinstance(node, ast.UnaryOp):
        operand = _eval_node(node.operand, values)
        if isinstance(node.op, ast.USub):
            return -operand
        if isinstance(node.op, ast.UAdd):
            return operand
        return _reject(node)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            return _reject(node)
        return Decimal(str(node.value))
    if isinstance(node, ast.Name):
        if node.id not in FORMULA_VARIABLES:
            raise ValidationError(
                f"«{node.id}» ليس متغيّرًا معروفًا في المعادلة. المتغيّرات المتاحة: " + "، ".join(sorted(FORMULA_VARIABLES))
            )
        return values.get(node.id, Decimal("0"))
    return _reject(node)


def evaluate_formula(expression, values):
    """قيمة المعادلة بقيم المتغيّرات المعطاة (Decimal)."""
    text = (expression or "").strip()
    if not text:
        raise ValidationError("اكتب المعادلة أولًا.")
    if len(text) > MAX_FORMULA_LENGTH:
        raise ValidationError(f"المعادلة أطول من {MAX_FORMULA_LENGTH} حرفًا.")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        raise ValidationError("صيغة المعادلة غير صحيحة؛ راجع الأقواس والعمليات.") from None
    try:
        result = _eval_node(tree.body, {key: Decimal(str(value)) for key, value in values.items()})
    except (InvalidOperation, DivisionByZero):
        raise ValidationError("تعذّر حساب المعادلة؛ راجع الأرقام والعمليات.") from None
    return result


def validate_formula(expression):
    """تحقق من الصيغة بلا تنفيذ حقيقي — يُستدعى عند حفظ البند."""
    evaluate_formula(expression, {key: Decimal("1") for key in FORMULA_VARIABLES})
