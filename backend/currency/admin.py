from django.contrib import admin

from .models import ExchangeRate


@admin.register(ExchangeRate)
class ExchangeRateAdmin(admin.ModelAdmin):
    list_display = ("company", "currency", "rate_date", "rate")
    list_filter = ("currency", "rate_date")
    search_fields = ("currency__code",)
