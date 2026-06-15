from django.db import models

from .player import Player
from .team import Team


class AdvancedBattingStat(models.Model):
    """MLB StatsAPI `seasonAdvanced` 年度打者進階數據。"""

    player = models.ForeignKey(
        Player,
        on_delete=models.CASCADE,
        related_name="advanced_batting_stats",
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
    age = models.PositiveIntegerField(null=True, blank=True)
    plate_appearances = models.PositiveIntegerField(null=True, blank=True)
    total_bases = models.PositiveIntegerField(null=True, blank=True)
    left_on_base = models.PositiveIntegerField(null=True, blank=True)
    sacrifice_bunts = models.PositiveIntegerField(null=True, blank=True)
    sacrifice_flies = models.PositiveIntegerField(null=True, blank=True)
    babip = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    extra_base_hits = models.PositiveIntegerField(null=True, blank=True)
    hit_by_pitch = models.PositiveIntegerField(null=True, blank=True)
    gidp = models.PositiveIntegerField(null=True, blank=True)
    gidp_opportunities = models.PositiveIntegerField(null=True, blank=True)
    number_of_pitches = models.PositiveIntegerField(null=True, blank=True)
    pitches_per_plate_appearance = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    walks_per_plate_appearance = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    strikeouts_per_plate_appearance = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    home_runs_per_plate_appearance = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    walks_per_strikeout = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    isolated_power = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    reached_on_error = models.PositiveIntegerField(null=True, blank=True)
    walkoffs = models.PositiveIntegerField(null=True, blank=True)
    flyouts = models.PositiveIntegerField(null=True, blank=True)
    total_swings = models.PositiveIntegerField(null=True, blank=True)
    swing_and_misses = models.PositiveIntegerField(null=True, blank=True)
    balls_in_play = models.PositiveIntegerField(null=True, blank=True)
    popouts = models.PositiveIntegerField(null=True, blank=True)
    lineouts = models.PositiveIntegerField(null=True, blank=True)
    groundouts = models.PositiveIntegerField(null=True, blank=True)
    fly_hits = models.PositiveIntegerField(null=True, blank=True)
    pop_hits = models.PositiveIntegerField(null=True, blank=True)
    ground_hits = models.PositiveIntegerField(null=True, blank=True)
    line_hits = models.PositiveIntegerField(null=True, blank=True)
    raw_data = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ("player", "season", "team_no")
        ordering = ("-season", "player__last_name", "player__first_name")

    def __str__(self):
        return f"{self.player} - advanced hitting in {self.season}"
