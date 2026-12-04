from django.contrib import admin

from .models import PriceList, PriceListLine


class PriceListLineInline(admin.TabularInline):
    model = PriceListLine
    extra = 0


@admin.register(PriceList)
class PriceListAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "kind", "is_default")
    list_filter = ("kind", "is_default")
    inlines = [PriceListLineInline]
