"""خدمات موديول المطعم — ترحيل «مدفوع» إلى المحاسبة.

طلب الطاولة إجماليه مكتوب يدويًا بلا بنود، لكنه مبلغ حقيقي يُدفع.
عند الانتقال إلى PAID تُنشأ حركة خزينة (قبض) على خزينة فرع الطلب:
مدين الخزينة / دائن إيرادات المبيعات (4000). لا ضريبة على الطلب
(لا بنود ولا أكواد ضريبية). الترحيل مرة واحدة: الحركة المحفوظة على
الطلب تمنع التكرار.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import models, transaction
from django.utils import timezone

from accounting.services import get_account
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import RestaurantOrder


class RestaurantPostingError(ValueError):
    """خطأ ترحيل مفهوم للمستخدم (لا خزينة، مبلغ غير صالح…)."""


@transaction.atomic
def post_restaurant_order(order: RestaurantOrder, user=None) -> RestaurantOrder:
    """يرحّل طلبًا مدفوعًا مرة واحدة إلى الخزينة والإيراد."""
    # of=("self",): الفرع قابل للفراغ (طلبات قديمة) فيصير join خارجي،
    # وPostgreSQL يرفض FOR UPDATE على الجانب الأيمن من outer join.
    order = RestaurantOrder.objects.select_for_update(of=("self",)).select_related("company", "branch").get(pk=order.pk)
    if order.treasury_transaction_id:
        return order
    if order.status != RestaurantOrder.Status.PAID:
        raise RestaurantPostingError("لا يُرحَّل إلا طلب مدفوع.")
    amount = Decimal(str(order.total_amount or 0))
    if amount <= 0:
        raise RestaurantPostingError("إجمالي الطلب صفر — لا قيد لطلب بلا مبلغ.")
    # الخزينة الصالحة: نقدية، نشطة، وبعملة الشركة الأساسية (فارغة = الأساسية).
    # اختيار أول خزينة بلا فحص كان يقع على خزينة موقوفة أو بعملة أخرى
    # فيرفضها الترحيل الداخلي بخطأ غير ملتقط (500) بدل رسالة مفهومة.
    treasuries = TreasuryAccount.objects.filter(
        company=order.company,
        kind=TreasuryAccount.Kind.CASH,
        is_active=True,
    ).filter(models.Q(currency__isnull=True) | models.Q(currency=order.company.currency))
    if order.branch_id:
        treasuries = treasuries.filter(branch_id=order.branch_id)
    treasury = treasuries.order_by("pk").first()
    if treasury is None:
        raise RestaurantPostingError(
            "لا خزينة نقدية نشطة بعملة الشركة لهذا الفرع — اضبط حساب خزينة أولًا ليُرحَّل الطلب المدفوع."
        )
    revenue = get_account(order.company, "4000")
    try:
        txn = post_treasury_transaction(
            company=order.company,
            treasury_account=treasury,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=amount,
            transaction_date=timezone.localdate(),
            description=f"طلب مطعم — طاولة {order.table_number}",
            counterpart_account=revenue,
            created_by=user,
            branch=order.branch,
        )
    except ValueError as exc:
        # أي رفض من طبقة الخزينة (حساب موقوف، مبلغ، فرع…) يصير رسالة
        # ترحيل مفهومة تُرجع الطلب لحالته، لا خطأ 500.
        raise RestaurantPostingError(str(exc)) from exc
    order.treasury_transaction = txn
    order.save(update_fields=["treasury_transaction"])
    return order
