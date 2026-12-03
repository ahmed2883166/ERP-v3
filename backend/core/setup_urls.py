from django.urls import path

from .views import SetupView

urlpatterns = [
    path("", SetupView.as_view(), name="setup"),
]
