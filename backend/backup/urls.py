from django.urls import path

from .views import (
    AutoBackupDownloadView,
    BackupDownloadView,
    BackupRestoreView,
    BackupStatusView,
    ResetConfirmView,
    ResetRequestView,
)

urlpatterns = [
    path("status/", BackupStatusView.as_view(), name="backup-status"),
    path("download/", BackupDownloadView.as_view(), name="backup-download"),
    path("auto/<str:filename>/", AutoBackupDownloadView.as_view(), name="backup-auto-download"),
    path("restore/", BackupRestoreView.as_view(), name="backup-restore"),
    path("reset/request/", ResetRequestView.as_view(), name="backup-reset-request"),
    path("reset/confirm/", ResetConfirmView.as_view(), name="backup-reset-confirm"),
]
