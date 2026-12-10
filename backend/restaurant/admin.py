from django.contrib import admin

from .models import MenuItem, RestaurantOrder


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    list_display = ["name", "company", "category", "price", "is_available"]
    list_filter = ["company", "is_available"]


@admin.register(RestaurantOrder)
class RestaurantOrderAdmin(admin.ModelAdmin):
    list_display = ["table_number", "company", "branch", "status", "total_amount"]
    list_filter = ["company", "branch", "status"]
