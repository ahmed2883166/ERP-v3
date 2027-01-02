from django.urls import path

from .views import (
    ActivateActivityView,
    ActivateModuleView,
    ActivityListView,
    AvailableModulesView,
    DeactivateModuleView,
    InactiveMenuPathsView,
    MyMenusView,
)

urlpatterns = [
    path("activities/", ActivityListView.as_view(), name="activities"),
    path("available/", AvailableModulesView.as_view(), name="available"),
    path("activate/", ActivateModuleView.as_view(), name="activate"),
    path("deactivate/", DeactivateModuleView.as_view(), name="deactivate"),
    path("activate-activity/", ActivateActivityView.as_view(), name="activate-activity"),
    path("my-menus/", MyMenusView.as_view(), name="my-menus"),
    path("inactive-menus/", InactiveMenuPathsView.as_view(), name="inactive-menus"),
]
