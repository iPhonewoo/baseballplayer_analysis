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
    signing_year = models.PositiveIntegerField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Year the contract was signed. Used as the model cutoff year.",
    )
    contract_start_year = models.PositiveIntegerField(null=True, blank=True)
    contract_end_year = models.PositiveIntegerField(null=True, blank=True)
    team = models.ForeignKey(
        Team,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contract_salaries",
    )
    salary = models.DecimalField(max_digits=14, decimal_places=2)
    total_value = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Total guaranteed contract value",
    )
    contract_years = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Contract length in years",
    )
    annual_average_value = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Average annual contract value",
    )
    currency = models.CharField(max_length=10, default="TWD")
    contract_type = models.CharField(max_length=50, blank=True, default="")
    source_url = models.URLField(max_length=500, blank=True, default="")
    raw_data = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ("player", "season", "team")

    def __str__(self):
        return f"{self.player} - {self.season} {self.salary} {self.currency}"

    @property
    def model_year(self):
        """
        功能：回傳訓練模型使用的合約年份。
        目的：優先用簽約年，沒有時退回合約球季。
        """
        return self.signing_year or self.season
