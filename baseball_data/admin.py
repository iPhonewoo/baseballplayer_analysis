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
admin.site.register(ContractSalary)

