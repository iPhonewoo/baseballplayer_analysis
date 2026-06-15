from django.db import models

from .player import Player
from .team import Team


class AdvancedPitchingStat(models.Model):
    """MLB StatsAPI `seasonAdvanced` 年度投手進階數據。"""

    player = models.ForeignKey(
        Player,
        on_delete=models.CASCADE,
        related_name="advanced_pitching_stats",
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
    winning_percentage = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    runs_per_nine = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    batters_faced = models.PositiveIntegerField(null=True, blank=True)
    babip = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    obp_against = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    slg_against = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    ops_against = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    strikeouts_per_nine = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    walks_per_nine = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    home_runs_per_nine = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    hits_per_nine = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    strikeout_walk_ratio = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    stolen_bases = models.PositiveIntegerField(null=True, blank=True)
    caught_stealing = models.PositiveIntegerField(null=True, blank=True)
    quality_starts = models.PositiveIntegerField(null=True, blank=True)
    games_finished = models.PositiveIntegerField(null=True, blank=True)
    doubles = models.PositiveIntegerField(null=True, blank=True)
    triples = models.PositiveIntegerField(null=True, blank=True)
    gidp = models.PositiveIntegerField(null=True, blank=True)
    gidp_opportunities = models.PositiveIntegerField(null=True, blank=True)
    wild_pitches = models.PositiveIntegerField(null=True, blank=True)
    balks = models.PositiveIntegerField(null=True, blank=True)
    pickoffs = models.PositiveIntegerField(null=True, blank=True)
    total_swings = models.PositiveIntegerField(null=True, blank=True)
    swing_and_misses = models.PositiveIntegerField(null=True, blank=True)
    strikeout_minus_walk_percentage = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    gidp_percentage = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    batters_faced_per_game = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    bunts_failed = models.PositiveIntegerField(null=True, blank=True)
    bunts_missed_tipped = models.PositiveIntegerField(null=True, blank=True)
    whiff_percentage = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    balls_in_play = models.PositiveIntegerField(null=True, blank=True)
    run_support = models.PositiveIntegerField(null=True, blank=True)
    strike_percentage = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    pitches_per_inning = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    pitches_per_plate_appearance = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    walks_per_plate_appearance = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    strikeouts_per_plate_appearance = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    home_runs_per_plate_appearance = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    walks_per_strikeout = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    isolated_power_against = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    flyouts = models.PositiveIntegerField(null=True, blank=True)
    popouts = models.PositiveIntegerField(null=True, blank=True)
    lineouts = models.PositiveIntegerField(null=True, blank=True)
    groundouts = models.PositiveIntegerField(null=True, blank=True)
    fly_hits = models.PositiveIntegerField(null=True, blank=True)
    pop_hits = models.PositiveIntegerField(null=True, blank=True)
    line_hits = models.PositiveIntegerField(null=True, blank=True)
    ground_hits = models.PositiveIntegerField(null=True, blank=True)
    inherited_runners = models.PositiveIntegerField(null=True, blank=True)
    inherited_runners_scored = models.PositiveIntegerField(null=True, blank=True)
    bequeathed_runners = models.PositiveIntegerField(null=True, blank=True)
    bequeathed_runners_scored = models.PositiveIntegerField(null=True, blank=True)
    innings_pitched_per_game = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    flyball_percentage = models.DecimalField(max_digits=8, decimal_places=4, null=True, blank=True)
    raw_data = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ("player", "season", "team_no")
        ordering = ("-season", "player__last_name", "player__first_name")

    def __str__(self):
        return f"{self.player} - advanced pitching in {self.season}"
