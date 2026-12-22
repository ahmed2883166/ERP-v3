from django.urls import path

from .views import (
    EntitiesView,
    ExportView,
    ImportRunView,
    OpeningEntitiesView,
    OpeningErrorsFileView,
    OpeningImportView,
    OpeningPreviewView,
    OpeningTemplateView,
    OpeningUploadView,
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
    # الأرصدة الافتتاحية: معاينة إلزامية، ملف أخطاء، ثم حفظ «الكل أو لا شيء».
    path("opening/entities/", OpeningEntitiesView.as_view(), name="opening-import-entities"),
    path("opening/preview/", OpeningPreviewView.as_view(), name="opening-import-preview"),
    path("opening/upload/", OpeningUploadView.as_view(), name="opening-import-upload"),
    path("opening/import/", OpeningImportView.as_view(), name="opening-import-run"),
    path("opening/errors-file/", OpeningErrorsFileView.as_view(), name="opening-import-errors-file"),
    path("opening/template/", OpeningTemplateView.as_view(), name="opening-import-template"),
]
