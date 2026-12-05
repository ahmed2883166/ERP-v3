from django.contrib import admin

from .models import (
    Accrual,
    AccrualInstallment,
    AccrualPayment,
    AccrualPaymentAllocation,
    Amortization,
    Prepayment,
)

admin.site.register(Accrual)
admin.site.register(AccrualPayment)
admin.site.register(Prepayment)
admin.site.register(Amortization)
admin.site.register(AccrualInstallment)
admin.site.register(AccrualPaymentAllocation)
