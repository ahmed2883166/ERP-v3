# فك قيد «المبلغ موجب» على دفعات إقرار القيمة المضافة + توثيق الاستردادات.
#
# لماذا: صف الدفعة صار يحمل الحركة النقدية **الموقعة** على الإقرار — موجب
# سداد، سالب استرداد رصيد دائن. قيد `ck_vat_payment_amount_positive` كان
# يمنع صف الاسترداد، فمسار الاسترداد يُرحّل قيد خزينة ويترك السجل بلا صف،
# ويبقى هذا النقص موثّقًا في تعليق داخل الكود لا في البيانات (كان يظهر
# كأن الإقرار الدائن لم يُسوَّ).
#
# والهجرة تُكمل الأثر للبيانات القديمة: كل استرداد قائم (VatReturnRefund)
# بلا صف دفعة مقابل يُنشأ له صف سالب بنفس تاريخه وخزينته وقيده، فلا يبقى
# استرداد قديم بلا أثر في سجل الدفعات.

from django.db import migrations


def backfill_refund_payments(apps, schema_editor):
    VatReturnRefund = apps.get_model("tax", "VatReturnRefund")
    VatReturnPayment = apps.get_model("tax", "VatReturnPayment")
    refunds = VatReturnRefund.objects.filter(cancelled_at__isnull=True)
    for refund in refunds:
        exists = VatReturnPayment.objects.filter(
            vat_return_id=refund.vat_return_id,
            treasury_transaction_id=refund.treasury_transaction_id,
            amount=-refund.amount,
        ).exists()
        if exists:
            continue
        VatReturnPayment.objects.create(
            vat_return_id=refund.vat_return_id,
            amount=-refund.amount,
            payment_date=refund.refund_date,
            treasury_account_id=refund.treasury_account_id,
            treasury_transaction_id=refund.treasury_transaction_id,
            created_by_id=refund.created_by_id,
            note=("استرداد رصيد دائن — " + (refund.note or ""))[:300],
        )


def drop_backfill(apps, schema_editor):
    """الرجوع: حذف صفوف الاسترداد السالبة التي أنشأتها هذه الهجرة."""
    VatReturnRefund = apps.get_model("tax", "VatReturnRefund")
    VatReturnPayment = apps.get_model("tax", "VatReturnPayment")
    for refund in VatReturnRefund.objects.all():
        VatReturnPayment.objects.filter(
            vat_return_id=refund.vat_return_id,
            treasury_transaction_id=refund.treasury_transaction_id,
            amount=-refund.amount,
            note__startswith="استرداد رصيد دائن — ",
        ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("tax", "0011_alter_vatreturn_status_vatreturnrefund"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="vatreturnpayment",
            name="ck_vat_payment_amount_positive",
        ),
        migrations.RunPython(backfill_refund_payments, drop_backfill),
    ]
