from django.contrib import admin

from .models import Custody, CustodySettlement, CustodySettlementLine

admin.site.register(Custody)
admin.site.register(CustodySettlement)
admin.site.register(CustodySettlementLine)
