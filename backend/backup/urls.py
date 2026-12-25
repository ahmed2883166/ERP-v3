from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AutoBackupDownloadView,
    CompanyBackupViewSet,
    CompanyRestoreUploadView,
    BackupDownloadView,
    BackupRestoreCancelView,
    BackupRestoreConfirmView,
    BackupRestoreView,
    BackupRunViewSet,
    BackupSettingsTestNotificationView,
    BackupSettingsTestRemoteView,
    BackupSettingsView,
    BackupScheduleViewSet,
    BackupStatusView,
    PreviousDatabasesView,
    ResetCompanyBackupDownloadView,
    ResetCompanyBackupReceivedView,
    ResetConfirmView,
    ResetRequestView,
)

router = DefaultRouter()
router.register("schedules", BackupScheduleViewSet, basename="backup-schedules")
router.register("runs", BackupRunViewSet, basename="backup-runs")
router.register("company-backups", CompanyBackupViewSet, basename="company-backups")

urlpatterns = [
    path("status/", BackupStatusView.as_view(), name="backup-status"),
    path("settings/", BackupSettingsView.as_view(), name="backup-settings"),
    path(
        "settings/test-notification/",
        BackupSettingsTestNotificationView.as_view(),
        name="backup-settings-test-notification",
    ),
    path("settings/test-remote/", BackupSettingsTestRemoteView.as_view(), name="backup-settings-test-remote"),
    path("download/", BackupDownloadView.as_view(), name="backup-download"),
    path("auto/<str:filename>/", AutoBackupDownloadView.as_view(), name="backup-auto-download"),
    path("restore/", BackupRestoreView.as_view(), name="backup-restore"),
    path("restore/confirm/", BackupRestoreConfirmView.as_view(), name="backup-restore-confirm"),
    path("restore/cancel/", BackupRestoreCancelView.as_view(), name="backup-restore-cancel"),
    path("previous-databases/", PreviousDatabasesView.as_view(), name="backup-previous-databases"),
    path(
        "previous-databases/<str:name>/",
        PreviousDatabasesView.as_view(),
        name="backup-previous-database-delete",
    ),
    path(
        "reset/<int:pk>/company-backup/",
        ResetCompanyBackupDownloadView.as_view(),
        name="backup-reset-company-backup",
    ),
    path(
        "reset/<int:pk>/company-backup/received/",
        ResetCompanyBackupReceivedView.as_view(),
        name="backup-reset-company-backup-received",
    ),
    path("reset/request/", ResetRequestView.as_view(), name="backup-reset-request"),
    path("reset/confirm/", ResetConfirmView.as_view(), name="backup-reset-confirm"),
    path("company-backups/upload-restore/", CompanyRestoreUploadView.as_view(), name="company-backup-upload-restore"),
    path("", include(router.urls)),
]
