from django.urls import path

from .views import (
    EntitiesView,
    ExportView,
    ImportRunView,
    PreviewView,
    TemplateView,
    UploadView,
)

urlpatterns = [
    path("entities/", EntitiesView.as_view(), name="import-export-entities"),
    path("upload/", UploadView.as_view(), name="import-export-upload"),
    path("preview/", PreviewView.as_view(), name="import-export-preview"),
    path("import/", ImportRunView.as_view(), name="import-export-run"),
    path("export/", ExportView.as_view(), name="import-export-export"),
    path("template/", TemplateView.as_view(), name="import-export-template"),
]
