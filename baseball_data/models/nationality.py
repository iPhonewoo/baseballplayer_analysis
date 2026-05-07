from django.db import models

class Nationality(models.Model):
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=10, unique=True) # TW, US, JP, etc.
    batting_avg = models.FloatField(null=True, blank=True)
    pitching_era = models.FloatField(null=True, blank=True)

    class Meta:
        verbose_name = "Nationality"
        verbose_name_plural = "Nationalities"

    def __str__(self):
        """
        功能：回傳國籍的文字表示。
        目的：在 Django admin 或 shell 中同時顯示國籍名稱與代碼。
        """
        return f"{self.name} ({self.code})"
