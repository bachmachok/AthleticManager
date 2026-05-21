from django.apps import AppConfig


class DashboardConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "dashboard"

    def ready(self):
        # Імпортуємо сигнали, щоб вони підписались на події save/delete
        from . import signals  # noqa
