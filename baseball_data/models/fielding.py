from django.db import models
from .player import Player
from .team import Team


class FieldingStat(models.Model):
    player = models.ForeignKey(
        Player,
        on_delete=models.CASCADE,
        related_name="fielding_stats"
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
    position = models.CharField(max_length=20, blank=True, default="")
    games = models.PositiveIntegerField(default=0)
    total_year_games = models.PositiveIntegerField(default=0)
    chances = models.PositiveIntegerField(default=0)
    putouts = models.PositiveIntegerField(default=0)
    assists = models.PositiveIntegerField(default=0)
    errors = models.PositiveIntegerField(default=0)
    double_plays = models.PositiveIntegerField(default=0)
    triple_plays = models.PositiveIntegerField(default=0)
    passed_balls = models.PositiveIntegerField(default=0)
    caught_stealing = models.PositiveIntegerField(default=0)
    stolen_bases_allowed = models.PositiveIntegerField(default=0)
    caught_stealing_pct = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
        default=0.000
    )
    fielding_pct = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
        default=0.000
    )
    raw_data = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ("player", "season", "team_no", "position")

    def __str__(self):
        """
        功能：回傳守備成績的文字表示。
        目的：在 Django admin 或 shell 中快速辨識球員、守備位置、守備率與賽季。
        """
        return f"{self.player} - {self.position} FPCT({self.fielding_pct}) in {self.season}"
