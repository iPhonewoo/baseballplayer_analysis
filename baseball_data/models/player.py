from django.db import models
from .team import Team
from .nationality import Nationality

class Player(models.Model):
    LEAGUE_CHOICES = [
        ('MLB', 'Major League Baseball'),
        ('CPBL', 'Chinese Professional Baseball League'),
        ('NONE', 'Free Player')
    ]
    POSITION_CHOICES = [
        ('P', 'Pitcher'),
        ('C', 'Catcher'),
        ('1B', 'First Base'),
        ('2B', 'Second Base'),
        ('3B', 'Third Base'),
        ('SS', 'Shortstop'),
        ('LF', 'Left Field'),
        ('CF', 'Center Field'),
        ('RF', 'Right Field'),
        ('IF', 'Infielder'),
        ('OF', 'Outfielder'),
        ('DH', 'Designated Hitter'),
    ]

    first_name = models.CharField(max_length=60)
    last_name = models.CharField(max_length=60)
    position = models.CharField(max_length=3, choices=POSITION_CHOICES)
    team = models.ForeignKey(
        Team,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="players"
    )
    nationality = models.ForeignKey(
        Nationality,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="players"
    )
    birth_date = models.DateField(null=True, blank=True)

    reference_url = models.URLField(
        max_length=255,
        unique=True,
        null=True,
        blank=True,
        help_text="Baseball-Reference player page URL",
    )

    league = models.CharField(max_length=10, choices=LEAGUE_CHOICES, default='NONE')


    def __str__(self):
        """
        功能：回傳球員的文字表示。
        目的：讓 Django admin、shell 與統計資料顯示球員姓名。
        """
        return f"{self.first_name} {self.last_name}"
