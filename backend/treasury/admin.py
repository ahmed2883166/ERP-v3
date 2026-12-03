from django.contrib import admin

from .models import TreasuryAccount, TreasuryTransaction

admin.site.register(TreasuryAccount)
admin.site.register(TreasuryTransaction)
