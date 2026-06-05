from django.contrib import admin
from .models import (
    Nationality,
    Team,
    Player,
    Game,
    BattingStat,
    PitchingStat,
    FieldingStat,
    ContractSalary,
)

admin.site.register(Nationality)
admin.site.register(Team)
admin.site.register(Player)
admin.site.register(Game)
admin.site.register(BattingStat)
admin.site.register(PitchingStat)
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

