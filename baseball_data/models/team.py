from django.db import models
from .nationality import Nationality

class Team(models.Model):
    name = models.CharField(max_length=100)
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
