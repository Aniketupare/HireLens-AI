from django.contrib import admin

from .models import AIArtifact, AssistantChatMessage


@admin.register(AIArtifact)
class AIArtifactAdmin(admin.ModelAdmin):
    list_display = (
        "output_type",
        "organization",
        "generation_status",
        "review_status",
        "model_identifier",
        "generated_at",
    )
    list_filter = ("output_type", "generation_status", "review_status")
    search_fields = ("model_identifier", "input_fingerprint")
    readonly_fields = ("generated_at", "updated_at")


@admin.register(AssistantChatMessage)
class AssistantChatMessageAdmin(admin.ModelAdmin):
    list_display = ("organization", "user", "role", "generation_status", "created_at")
    list_filter = ("role", "generation_status")
    readonly_fields = ("created_at",)
