from django.db import models
from .player import Player
from .team import Team

class BattingStat(models.Model):
    player = models.ForeignKey(
        Player,
        on_delete=models.CASCADE,
        related_name="batting_stats"
    )
    season = models.PositiveIntegerField(db_index=True)
    team_name = models.CharField(max_length=100, blank=True, default="")
    team_no = models.CharField(max_length=20, blank=True, default="")
    mlb_league = models.CharField(
        max_length=7,
        choices=Team.MLBLeague.choices,
        default=Team.MLBLeague.UNKNOWN,
        db_index=True,
    )
    games = models.PositiveIntegerField(default=0)
    plate_appearances = models.PositiveIntegerField(default=0)
    at_bats = models.PositiveIntegerField(default=0)
    runs = models.PositiveIntegerField(default=0)
    hits = models.PositiveIntegerField(default=0)
    single = models.PositiveIntegerField(default=0)
    double = models.PositiveIntegerField(default=0)
    triple = models.PositiveIntegerField(default=0)
    hrs = models.PositiveIntegerField(default=0)
    total_bases = models.PositiveIntegerField(default=0)
    rbi = models.PositiveIntegerField(default=0)
    walks = models.PositiveIntegerField(default=0)
    k = models.PositiveIntegerField(default=0)
    hit_by_pitch = models.PositiveIntegerField(default=0)
    sacrifice_hit = models.PositiveIntegerField(default=0)
    sacrifice_fly = models.PositiveIntegerField(default=0)
    stolen_bases = models.PositiveIntegerField(default=0)
    caught_stealing = models.PositiveIntegerField(default=0)
    ground_into_double_play = models.PositiveIntegerField(default=0)
    goao = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
        default=0.000
    )
    ops = models.DecimalField(
        max_digits=5,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="Derived field: obp + slg", 
        default=0.000
    )
    avg = models.DecimalField(
        max_digits=5,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="Derived field: hits / at_bat", 
        default=0.000
    )
    obp = models.DecimalField(
        max_digits=5,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="Derived field: (hits + walks + hit_by_pitch) / (at_bat + walks + hit_by_pitch + sacrifice_fly)", 
        default=0.000
    )
    slg = models.DecimalField(
        max_digits=5,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="Derived field: total_bases / at_bat", 
        default=0.000
    )
    ops_plus = models.IntegerField(
        default=0,
        help_text="OPS+ where 100 is league average and higher is better",
    )
    war = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        default=0.00,
        help_text="WAR for the batting season when provided by the data source",
    )
    raw_data = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ("player", "season", "team_no")

    def __str__(self):
        """
        功能：回傳打者成績的文字表示。
        目的：在 Django admin 或 shell 中快速辨識球員、OPS、全壘打與賽季。
        """
        return f"{self.player} - OPS({self.ops}) HR({self.hrs}) in {self.season}"
