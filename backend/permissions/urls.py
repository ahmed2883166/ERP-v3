from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    MyPermissionsView,
    PermissionViewSet,
    RoleViewSet,
    UserRoleViewSet,
)

router = DefaultRouter()
router.register("roles", RoleViewSet)
router.register("permissions", PermissionViewSet)
router.register("user-roles", UserRoleViewSet)

urlpatterns = [
    path("", include(router.urls)),
    path("me/", MyPermissionsView.as_view(), name="my-permissions"),
]
