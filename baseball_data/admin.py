from django.contrib import admin
from .models import (
    Nationality,
    Team,
    Player,
    Game,
    BattingStat,
    PitchingStat,
    AdvancedBattingStat,
    AdvancedPitchingStat,
    FieldingStat,
    ContractSalary,
)

admin.site.register(Nationality)
@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ("name", "mlb_id", "mlb_league", "city", "nationality")
    list_filter = ("mlb_league", "nationality")
    search_fields = ("name", "city")


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = ("first_name", "last_name", "league", "position", "career_status", "team")
    list_filter = ("league", "career_status", "position")
    search_fields = ("first_name", "last_name", "team__name")


admin.site.register(Game)
admin.site.register(BattingStat)
admin.site.register(PitchingStat)
admin.site.register(AdvancedBattingStat)
admin.site.register(AdvancedPitchingStat)
admin.site.register(FieldingStat)
@admin.register(ContractSalary)
class ContractSalaryAdmin(admin.ModelAdmin):
    list_display = (
        "player",
        "season",
        "signing_year",
        "team",
        "total_value",
        "contract_years",
        "annual_average_value",
        "currency",
    )
    list_filter = ("currency", "contract_type", "season", "signing_year")
    search_fields = ("player__first_name", "player__last_name", "team__name")

