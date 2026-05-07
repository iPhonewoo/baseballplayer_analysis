from django.db import models
from .team import Team

class Game(models.Model):
    date = models.DateField()
    home_team = models.ForeignKey(
        Team,
        on_delete=models.SET_NULL,
        null=True,
        related_name="home_games"
    )
    away_team = models.ForeignKey(
        Team,
        on_delete=models.SET_NULL,
        null=True,
        related_name="away_games"
    )
    venue = models.CharField(max_length=200)
    home_team_score = models.IntegerField()
    away_team_score = models.IntegerField()
    home_team_k = models.IntegerField(null=True, blank=True)
    away_team_k = models.IntegerField(null=True, blank=True)
    home_team_hr = models.IntegerField(null=True, blank=True)
    away_team_hr = models.IntegerField(null=True, blank=True)

    def __str__(self):
        """
        功能：回傳比賽的文字表示。
        目的：在 Django admin 或 shell 中顯示主客隊與比賽日期。
        """
        return f"{self.home_team} vs {self.away_team} ({self.date})"

