"""سجل مركزي لدوال الخدمات المخدومة بالتدقيق + فحص تغطية آلي.

المشكلة التي يحلها: التدقيق كان يُكتب يدويًا في كل دالة، فأي مسار تعديل
جديد (أو دالة قائمة نُسي تسجيلها) يغيّر أرصدة بلا أثر. هنا:

- `AUDITED`: كل دالة مغلّفة بـ`audit.decorators.audited` تُسجّل نفسها
  بمفتاح `module.function`، فالآلية الجديدة لا تحتاج تعديلًا في مكان آخر.
- `audit_gaps`: يقرأ شجرة كل موديول ويقارن دوال التعديل فيه بما هو
  مسجَّل أو يكتب سجله بنفسه (`log_action` / `log_model_change` / `_log`).
  اختبار التغطية (audit/tests_coverage.py) يُفشل التشغيل عند أي فجوة،
  فإضافة دالة تعديل جديدة بلا تدقيق لا تمرّ صامتة.

دالة تُعدّ «دالة تعديل» إذا كانت `@transaction.atomic` (عُرف المشروع:
كل تعديل داخل معاملة) أو كان اسمها يبدأ بفعل تعديل معروف. الاستثناء
يجب أن يكون مكتوبًا صراحةً في اختبار التغطية مع سببه.
"""

import ast
import importlib
from pathlib import Path

# الدوال التي تُعتبر كاتبة لحدث تدقيق عند استدعائها داخل جسم الدالة.
LOG_CALLS = frozenset({"log_action", "log_model_change", "_log", "audit_event", "log_model_event"})

# أفعال التعديل في أسماء دوال الخدمات — أي دالة تبدأ بأحدها دالة تعديل
# ولو نسيت معاملة صريحة.
MUTATING_PREFIXES = (
    "activate_",
    "adjust_",
    "apply_",
    "approve_",
    "assign_",
    "cancel_",
    "close_",
    "collect_",
    "complete_",
    "confirm_",
    "consume_",
    "convert_",
    "create_",
    "decide_",
    "delete_",
    "dispense_",
    "dispute_",
    "generate_",
    "issue_",
    "mark_",
    "match_",
    "post_",
    "record_",
    "reject_",
    "release_",
    "reopen_",
    "resubmit_",
    "restore_",
    "reverse_",
    "send_",
    "settle_",
    "start_",
    "submit_",
    "transition_",
    "update_",
    "write_off_",
    "writeoff_",
)

# السجل نفسه: "module.qualname" ← وصف الحدث.
AUDITED = {}


def register_audited(func, *, resource_type, action):
    """تسجيل دالة مغلّفة بالتدقيق — يستدعيه decorator.audited تلقائيًا."""
    AUDITED[f"{func.__module__}.{func.__qualname__}"] = {
        "resource_type": resource_type,
        "action": action,
        "function": func,
    }
    return func


def audited_functions():
    """نسخة للقراءة من السجل (للاختبارات والتقارير)."""
    return dict(AUDITED)


def _module_source(module_name):
    module = importlib.import_module(module_name)
    return Path(module.__file__).read_text(encoding="utf-8")


def _decorator_name(node):
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _is_atomic(node):
    return any(_decorator_name(item) in ("atomic", "transaction.atomic") for item in node.decorator_list)


def _is_audited(node):
    return any(_decorator_name(item) == "audited" for item in node.decorator_list)


def _calls_log(node):
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        # `_log` وما شابهه (‎_log_x) مساعدات كتابة سجل داخل الموديول نفسه.
        if name in LOG_CALLS or name.startswith("_log"):
            return True
    return False


def module_functions(module_name):
    """دوال المستوى الأعلى في الموديول مع خصائصها المستخرجة من الشجرة."""
    tree = ast.parse(_module_source(module_name))
    functions = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions[node.name] = {
                "atomic": _is_atomic(node),
                "audited": _is_audited(node),
                "logs": _calls_log(node),
                "lineno": node.lineno,
            }
    return functions


def is_mutating(name, info):
    return info["atomic"] or info["audited"] or name.startswith(MUTATING_PREFIXES)


def audit_gaps(module_name, exempt=()):
    """دوال التعديل في الموديول بلا تدقيق: قائمة (اسم، سطر).

    الدوال الخاصة (بشرطة سفلية) تُستثنى: أثرها يظهر في الدالة العامة
    التي تستدعيها، وهي الملزَمة بالتسجيل.
    """
    exempt = set(exempt)
    gaps = []
    for name, info in module_functions(module_name).items():
        if name.startswith("_") or name in exempt:
            continue
        if not is_mutating(name, info):
            continue
        if info["audited"] or info["logs"]:
            continue
        gaps.append((name, info["lineno"]))
    return gaps
