# training_manager/dashboard/admin.py
from django.contrib import admin
from django.utils.translation import gettext_lazy as _
from .models import AttemptCategory, AttemptVideo, AttemptVideoAnnotation, OTPCode


class OwnedAdminMixin:
    """
    Дозволяє бачити й редагувати тільки свої об'єкти.
    Суперадмін бачить усе.
    """
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        # Моделі з полем owner
        if hasattr(qs.model, "owner"):
            return qs.filter(owner=request.user)
        # Спеціальні випадки без owner: фільтруємо через FK
        if qs.model is AttemptVideoAnnotation:
            return qs.filter(video__owner=request.user)
        if qs.model is OTPCode:
            return qs.filter(user=request.user)
        return qs

    def save_model(self, request, obj, form, change):
        # Автопроставлення власника при створенні
        if hasattr(obj, "owner") and not obj.owner_id:
            obj.owner = request.user
        # Для анотацій — оновлювач
        if isinstance(obj, AttemptVideoAnnotation) and not obj.updated_by_id:
            obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        # У випадаючих списках показуємо тільки «своє»
        if not request.user.is_superuser:
            if db_field.name == "category":
                kwargs["queryset"] = AttemptCategory.objects.filter(owner=request.user)
            if db_field.name == "video":
                kwargs["queryset"] = AttemptVideo.objects.filter(owner=request.user)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(AttemptCategory)
class AttemptCategoryAdmin(OwnedAdminMixin, admin.ModelAdmin):
    list_display = ("id", "owner", "attempt_type", "place", "date", "rank")
    list_filter = ("attempt_type", "date")
    search_fields = ("place",)
    ordering = ("-date", "place")
    autocomplete_fields = ()
    readonly_fields = ()
    fieldsets = (
        (None, {"fields": ("attempt_type", "place", "date", "rank")}),
        (_("Ownership"), {"fields": ("owner",), "classes": ("collapse",)}),
    )


@admin.register(AttemptVideo)
class AttemptVideoAdmin(OwnedAdminMixin, admin.ModelAdmin):
    list_display = ("id", "owner", "category", "event_type", "attempt_number", "result", "place_in_protocol", "time")
    list_filter = ("event_type",)
    search_fields = ("category__place",)
    ordering = ("-category__date", "event_type", "attempt_number")
    autocomplete_fields = ("category",)
    fieldsets = (
        (None, {"fields": ("category", "video", "event_type", "result", "attempt_number", "place_in_protocol", "time")}),
        (_("Ownership"), {"fields": ("owner",), "classes": ("collapse",)}),
    )


@admin.register(AttemptVideoAnnotation)
class AttemptVideoAnnotationAdmin(OwnedAdminMixin, admin.ModelAdmin):
    list_display = ("id", "video", "updated_by", "updated_at")
    search_fields = ("video__category__place",)
    autocomplete_fields = ("video",)
    readonly_fields = ("updated_at",)
    fieldsets = (
        (None, {"fields": ("video", "data")}),
        (_("Meta"), {"fields": ("updated_by", "updated_at")}),
    )


@admin.register(OTPCode)
class OTPCodeAdmin(OwnedAdminMixin, admin.ModelAdmin):
    list_display = ("id", "user", "code", "created_at")
    search_fields = ("user__username", "user__email", "code")
    list_filter = ("created_at",)
    readonly_fields = ("created_at",)
    ordering = ("-created_at",)
