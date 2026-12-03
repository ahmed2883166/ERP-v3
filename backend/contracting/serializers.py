from rest_framework import serializers

from .models import BOQItem, Contract, ProgressBilling, Project, Subcontractor


class ProjectSerializer(serializers.ModelSerializer):
    client_name = serializers.CharField(source="client.name", read_only=True)

    class Meta:
        model = Project
        fields = [
            "id", "company", "name", "client", "client_name", "location",
            "start_date", "end_date", "budget", "status",
        ]
        read_only_fields = ["company"]


class ContractSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source="project.name", read_only=True)

    class Meta:
        model = Contract
        fields = [
            "id", "company", "project", "project_name", "number", "title",
            "amount", "start_date", "end_date", "status",
        ]
        read_only_fields = ["company"]


class BOQItemSerializer(serializers.ModelSerializer):
    total = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = BOQItem
        fields = [
            "id", "company", "project", "code", "description", "unit",
            "quantity", "unit_price", "total",
        ]
        read_only_fields = ["company"]


class SubcontractorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Subcontractor
        fields = ["id", "company", "name", "phone", "specialty", "tax_number", "is_active"]
        read_only_fields = ["company"]


class ProgressBillingSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source="project.name", read_only=True)

    class Meta:
        model = ProgressBilling
        fields = [
            "id", "company", "project", "project_name", "contract", "number",
            "billing_date", "amount", "status",
        ]
        read_only_fields = ["company"]
