"""BaseballDataAnalysis URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/3.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path

from baseball_data import views

urlpatterns = [
    path('', views.training_dashboard, name='training_dashboard'),
    path('api/features/', views.feature_options_api, name='feature_options_api'),
    path('api/contract-players/', views.contract_players_api, name='contract_players_api'),
    path('api/player-filter-options/', views.player_filter_options_api, name='player_filter_options_api'),
    path('api/player-search/', views.player_search_api, name='player_search_api'),
    path('api/player-stats/', views.player_stats_api, name='player_stats_api'),
    path('api/train-salary-model/', views.train_salary_model_api, name='train_salary_model_api'),
    path('admin/', admin.site.urls),
]
