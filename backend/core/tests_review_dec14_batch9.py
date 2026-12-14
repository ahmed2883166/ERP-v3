"""مراجعة 14/12/2026 — الدفعة 9: RESTRICT يسقط 500، وسباق اسم المستخدم 500."""

from unittest import mock

from django.db import IntegrityError
from django.db.models.deletion import RestrictedError
from django.test import SimpleTestCase, TestCase
from rest_framework import serializers as drf_serializers

from core.exceptions import erp_exception_handler
from core.serializers import UserCreateSerializer


class _Row:
    def __str__(self):
        return "إسناد دور — فرع"


class RestrictedDeleteTests(SimpleTestCase):
    def test_restricted_error_is_400_not_500(self):
        response = erp_exception_handler(RestrictedError("cannot delete", [_Row()]), {})
        self.assertEqual(response.status_code, 400)
        self.assertIn("مرتبط", response.data["detail"])
        self.assertIn("إسناد دور", response.data["detail"])


class UsernameRaceTests(TestCase):
    def test_integrity_error_on_save_is_400(self):
        serializer = UserCreateSerializer()
        with mock.patch("core.models.User.save", side_effect=IntegrityError("duplicate key value")):
            with self.assertRaises(drf_serializers.ValidationError) as ctx:
                serializer.create({"username": "ahmed", "password": "pass1234"})
        self.assertIn("username", ctx.exception.detail)
