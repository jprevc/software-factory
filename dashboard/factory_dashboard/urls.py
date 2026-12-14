from django.urls import path

from core import views

urlpatterns = [
    path("", views.now, name="now"),
    path("now/body", views.now_body, name="now-body"),
    path("activity", views.activity, name="activity"),
    path("metrics", views.metrics, name="metrics"),
    path("config", views.config, name="config"),
    path("config/model", views.config_model, name="config_model"),
    path("report", views.report, name="report"),
    path("report/older", views.report_older, name="report-older"),
    path("worktrees", views.worktrees, name="worktrees"),
    path("api/report", views.api_report, name="api_report"),
    path("healthz", views.healthz, name="healthz"),
]
