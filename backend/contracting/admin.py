from django.contrib import admin

from .models import BOQItem, Contract, ProgressBilling, Project, Subcontractor

admin.site.register(Project)
admin.site.register(Contract)
admin.site.register(BOQItem)
admin.site.register(Subcontractor)
admin.site.register(ProgressBilling)
