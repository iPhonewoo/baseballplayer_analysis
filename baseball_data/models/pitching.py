from django.db import models
from .player import Player
from .team import Team

class PitchingStat(models.Model):
    player = models.ForeignKey(
        Player,
        on_delete=models.CASCADE,
        related_name="pitching_stats"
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
    starts = models.PositiveIntegerField(default=0)
    relief_appearances = models.PositiveIntegerField(default=0)
    complete_games = models.PositiveIntegerField(default=0)
    shutouts = models.PositiveIntegerField(default=0)
    wins = models.PositiveIntegerField(default=0)
    loses = models.PositiveIntegerField(default=0)
    saves = models.PositiveIntegerField(default=0)
    blown_saves = models.PositiveIntegerField(default=0)
    holds = models.PositiveIntegerField(default=0)
    innings_pitched = models.DecimalField(
        max_digits=6, 
        decimal_places=1, 
        default=0.0
    )
    batters_faced = models.PositiveIntegerField(default=0)
    pitch_count = models.PositiveIntegerField(default=0)
    hits_allowed = models.PositiveIntegerField(default=0)
    homeruns_allowed = models.PositiveIntegerField(default=0)
    k = models.PositiveIntegerField(default=0)
    walks = models.PositiveIntegerField(default=0)
    intentional_walks = models.PositiveIntegerField(default=0)
    hit_by_pitch = models.PositiveIntegerField(default=0)
    wild_pitches = models.PositiveIntegerField(default=0)
    balks = models.PositiveIntegerField(default=0)
    runs = models.PositiveIntegerField(default=0)
    earned_runs = models.PositiveIntegerField(default=0)
    era = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="Derived field: (earned runs * 9) / innings pitched", 
        default=0.000
    )
    whip = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
        default=0.000
    )
    avg_allowed = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
        default=0.000
    )
    era_plus = models.IntegerField(
        default=0,
        help_text="ERA+ where 100 is league average and higher is better",
    )
    war = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        default=0.00,
        help_text="WAR for the pitching season when provided by the data source",
    )
    raw_data = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ("player", "season", "team_no")

    def __str__(self):
        """
        功能：回傳投手成績的文字表示。
        目的：在 Django admin 或 shell 中快速辨識球員、ERA、三振與賽季。
        """
        return f"{self.player} - ERA({self.era}) K({self.k}) in {self.season}"
