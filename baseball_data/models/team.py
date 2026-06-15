from django.db import models
from .nationality import Nationality

class Team(models.Model):
    class MLBLeague(models.TextChoices):
        AMERICAN = "AL", "American League"
        NATIONAL = "NL", "National League"
        UNKNOWN = "UNKNOWN", "Unknown"

    name = models.CharField(max_length=100)
    mlb_id = models.PositiveIntegerField(null=True, blank=True, unique=True)
    mlb_league = models.CharField(
        max_length=7,
        choices=MLBLeague.choices,
        default=MLBLeague.UNKNOWN,
        db_index=True,
    )
    city = models.CharField(max_length=100, null=True, blank=True)
    nationality = models.ForeignKey(
        Nationality,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="teams"
    )

    def __str__(self):
        """
        功能：回傳球隊的文字表示。
        目的：讓 Django admin、shell 與關聯資料顯示球隊名稱。
        """
        return self.name
