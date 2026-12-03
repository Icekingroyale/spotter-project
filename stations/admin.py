from django.contrib import admin

from .models import FuelStation


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = ("opis_id", "name", "city", "state", "price", "price_observations", "location_confidence")
    list_filter = ("location_confidence", "country", "state")
    search_fields = ("name", "city", "address", "opis_id")
    readonly_fields = [f.name for f in FuelStation._meta.fields]
