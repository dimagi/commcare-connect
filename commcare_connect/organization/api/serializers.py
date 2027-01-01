from rest_framework import serializers

from commcare_connect.organization.models import Contact, Organization


class ContactSerializer(serializers.ModelSerializer):
    organization = serializers.PrimaryKeyRelatedField(
        queryset=Organization.objects.all(), help_text="The organization's id."
    )
    organization_slug = serializers.SlugRelatedField(source="organization", slug_field="slug", read_only=True)

    class Meta:
        model = Contact
        fields = [
            "contact_id",
            "organization",
            "organization_slug",
            "name",
            "title",
            "email",
            "phone",
            "is_main_poc",
            "notes",
            "is_archived",
            "date_created",
            "date_modified",
        ]
        read_only_fields = ["contact_id", "is_archived", "date_created", "date_modified"]
        # The services enforce the one-main-contact and unique-email rules, with the same messages as the UI.
        validators = []
