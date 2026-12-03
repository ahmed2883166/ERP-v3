from django.contrib import admin

from .models import Branch, Company, Currency, FiscalYear, Period, User

admin.site.register(Currency)
admin.site.register(Company)
admin.site.register(Branch)
admin.site.register(User)
admin.site.register(FiscalYear)
admin.site.register(Period)
