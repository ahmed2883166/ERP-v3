from django.contrib import admin

from .models import ActivityType, CompanyModule, Module

admin.site.register(ActivityType)
admin.site.register(Module)
admin.site.register(CompanyModule)
