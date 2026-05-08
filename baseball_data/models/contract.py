from django.db import models
from .player import Player
from .team import Team


class ContractSalary(models.Model):
    player = models.ForeignKey(
        Player,
        on_delete=models.CASCADE,
        related_name="contract_salaries",
    )
    season = models.PositiveIntegerField(db_index=True)
    team = models.ForeignKey(
        Team,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contract_salaries",
    )
    salary = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=10, default="TWD")
    contract_type = models.CharField(max_length=50, blank=True, default="")
    source_url = models.URLField(max_length=500, blank=True, default="")
    raw_data = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ("player", "season", "team")

    def __str__(self):
        return f"{self.player} - {self.season} {self.salary} {self.currency}"
