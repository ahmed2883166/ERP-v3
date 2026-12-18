"""هجرة: حساب الدرج ياخد فرع الوردية التي استخدمته.

حساب خزينة بلا فرع يظهر في كل الفروع، فيُعدّ درجه في كل وردية (عدّ
مزدوج). الهجرة تربط كل حساب درج مستخدم بفرع أول وردية استخدمته.

تعارض الفروع (حساب واحد استُخدم كدرج في ورديتين على فرعين مختلفين)
لا يُحلّ صامتًا: الهجرة تختار فرع أول وردية (الأقدم) وتُسجّل الحالة
في السجل بعددها وتفاصيلها، ليراجعها المالك ويصحّحها يدويًا.
"""

import logging

from django.db import migrations

logger = logging.getLogger(__name__)


def forwards(apps, schema_editor):
    PosSession = apps.get_model("retail", "PosSession")
    TreasuryAccount = apps.get_model("treasury", "TreasuryAccount")
    sessions = (
        PosSession.objects.exclude(treasury_account__isnull=True)
        .exclude(branch__isnull=True)
        .order_by("opened_at", "pk")
        .values_list("pk", "treasury_account_id", "branch_id")
    )
    chosen = {}
    conflicts = {}
    for session_pk, account_id, branch_id in sessions.iterator():
        first_branch = chosen.setdefault(account_id, branch_id)
        if first_branch == branch_id:
            continue
        row = conflicts.setdefault(account_id, {"branches": {first_branch}, "sessions": []})
        row["branches"].add(branch_id)
        row["sessions"].append((session_pk, branch_id))
    for account_id, branch_id in chosen.items():
        TreasuryAccount.objects.filter(pk=account_id, branch__isnull=True).update(branch_id=branch_id)
    if not conflicts:
        logger.info("هجرة 0058: %s حساب درج اتربط بفرعه بلا تعارض.", len(chosen))
        return
    for account_id in sorted(conflicts):
        row = conflicts[account_id]
        logger.warning(
            "هجرة 0058: حساب الخزينة %s استُخدم كدرج في أكثر من فرع %s — سُجّل على فرع أول وردية (%s)؛ "
            "الورديات المتعارضة: %s. راجع الحساب وحدّد فرعه الصحيح.",
            account_id,
            sorted(row["branches"]),
            chosen[account_id],
            row["sessions"],
        )
    logger.warning(
        "هجرة 0058: %s حساب درج بتعارض فروع من إجمالي %s — تحتاج مراجعة يدوية.",
        len(conflicts),
        len(chosen),
    )


def backwards(apps, schema_editor):
    """بلا رجوع: إفراغ فرع حساب مستخدم كدرج يعيد حالة العدّ المزدوج."""


class Migration(migrations.Migration):
    dependencies = [
        ("retail", "0057_possession_z_report"),
        ("treasury", "0013_transfer_foreign_amount"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
