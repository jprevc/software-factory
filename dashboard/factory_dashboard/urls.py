"""The dashboard's URL routes."""

from django.urls import path

from core import views

urlpatterns = [
    path("", views.now, name="now"),
    path("now/body", views.now_body, name="now-body"),
    path("activity", views.activity, name="activity"),
    path("metrics", views.metrics, name="metrics"),
    path("config", views.config, name="config"),
    path("report", views.report, name="report"),
    path("report/older", views.report_older, name="report-older"),
    path("api/report", views.api_report, name="api_report"),
    path("needs/<int:entry_id>/<str:action>", views.needs_action, name="needs-action"),
    path("retirement/approve", views.retirement_approve, name="retirement-approve"),
    path("tasks", views.tasks, name="tasks"),
    path("tasks/rollout", views.rollout_control, name="rollout-control"),
    path("tasks/discovery", views.discovery_control, name="discovery-control"),
    path("evaluation", views.evaluation_page, name="evaluation"),
    path("investigations", views.investigations, name="investigations"),
    path("tasks/<int:task_id>/settings", views.task_settings, name="task-settings"),
    path("tasks/<int:task_id>/answer", views.task_answer, name="task-answer"),
    path("github/notify", views.notify, name="notify"),
    path("healthz", views.healthz, name="healthz"),
]
