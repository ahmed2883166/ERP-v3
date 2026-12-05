from rest_framework import serializers

from .models import Driver, Shipment, Trip, Vehicle


class VehicleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Vehicle
        fields = [
            "id",
            "company",
            "plate_number",
            "model",
            "driver_name",
            "vehicle_type",
            "capacity_kg",
            "status",
        ]
        read_only_fields = ["company"]


class DriverSerializer(serializers.ModelSerializer):
    class Meta:
        model = Driver
        fields = ["id", "company", "name", "phone", "license_number", "is_active"]
        read_only_fields = ["company"]


class ShipmentSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)

    class Meta:
        model = Shipment
        fields = [
            "id",
            "company",
            "customer",
            "customer_name",
            "origin",
            "destination",
            "weight",
            "price",
            "shipment_date",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]


class TripSerializer(serializers.ModelSerializer):
    class Meta:
        model = Trip
        fields = [
            "id",
            "company",
            "vehicle",
            "driver",
            "driver_name",
            "origin",
            "destination",
            "trip_date",
            "status",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]
