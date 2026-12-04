from django.contrib import admin

from .models import Accrual, AccrualPayment, Amortization, Prepayment

admin.site.register(Accrual)
admin.site.register(AccrualPayment)
admin.site.register(Prepayment)
admin.site.register(Amortization)
