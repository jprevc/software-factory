from django.urls import path

from core import views

urlpatterns = [
    path("", views.now, name="now"),
    path("now/body", views.now_body, name="now-body"),
    path("activity", views.activity, name="activity"),
    path("metrics", views.metrics, name="metrics"),
    path("report", views.report, name="report"),
    path("report/older", views.report_older, name="report-older"),
    path("healthz", views.healthz, name="healthz"),
]
