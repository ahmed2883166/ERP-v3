from django.contrib import admin

from .models import (
    Asset,
    AssetCategory,
    AssetComponent,
    AssetDepreciation,
    AssetDisposal,
    AssetImpairmentReversal,
    AssetMovement,
    AssetPhysicalInventory,
    AssetPhysicalInventoryLine,
    AssetReplacement,
)

admin.site.register(AssetCategory)
admin.site.register(Asset)
admin.site.register(AssetComponent)
admin.site.register(AssetDepreciation)
admin.site.register(AssetDisposal)
admin.site.register(AssetImpairmentReversal)
admin.site.register(AssetReplacement)
admin.site.register(AssetMovement)
admin.site.register(AssetPhysicalInventory)
admin.site.register(AssetPhysicalInventoryLine)
