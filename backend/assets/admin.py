from django.contrib import admin

from .models import (
    Asset, AssetCategory, AssetComponent, AssetDepreciation, AssetDisposal,
    AssetReplacement,
)

admin.site.register(AssetCategory)
admin.site.register(Asset)
admin.site.register(AssetComponent)
admin.site.register(AssetDepreciation)
admin.site.register(AssetDisposal)
admin.site.register(AssetReplacement)
