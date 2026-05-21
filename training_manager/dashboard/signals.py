# training_manager/dashboard/signals.py

from django.db.models.signals import pre_save, post_save, post_delete
from django.dispatch import receiver
from django.contrib.auth.models import User

from .models import AttemptVideo, AttemptCategory, UserProfile


def _recalc_category_rank(category: AttemptCategory):
    """
    Перерахувати rank категорії як мінімальне place_in_protocol
    серед усіх її відео. Якщо немає жодного place_in_protocol -> rank = None.
    """
    if category is None:
        return

    qs = category.videos.exclude(place_in_protocol__isnull=True)

    best_place = (
        qs.order_by("place_in_protocol")
          .values_list("place_in_protocol", flat=True)
          .first()
    )

    category.rank = best_place
    category.save(update_fields=["rank"])


# === "ТРИГЕР" 1: перед збереженням відео ===
@receiver(pre_save, sender=AttemptVideo)
def enforce_video_owner(sender, instance: AttemptVideo, **kwargs):
    """
    Перед збереженням відео забезпечуємо,
    що owner відео = owner категорії (аналог BEFORE UPDATE/INSERT).
    """
    if not instance.category_id:
        return

    if instance.category and instance.category.owner_id:
        instance.owner_id = instance.category.owner_id


# === "ТРИГЕР" 2: після збереження відео ===
@receiver(post_save, sender=AttemptVideo)
def update_category_rank_on_video_save(sender, instance: AttemptVideo, **kwargs):
    """
    Після створення/оновлення відео перерахувати rank категорії
    (аналог AFTER INSERT/UPDATE на таблицю відео).
    """
    _recalc_category_rank(instance.category)


# === "ТРИГЕР" 3: після видалення відео ===
@receiver(post_delete, sender=AttemptVideo)
def update_category_rank_on_video_delete(sender, instance: AttemptVideo, **kwargs):
    """
    Після видалення відео перерахувати rank категорії
    (аналог AFTER DELETE).
    """
    _recalc_category_rank(instance.category)


# === НОВИЙ: автоматично створювати UserProfile при реєстрації ===
@receiver(post_save, sender=User)
def create_user_profile(sender, instance: User, created: bool, **kwargs):
    """
    Після створення нового User — автоматично створити UserProfile.
    get_or_create захищає від дублів якщо profile вже існує.
    """
    if created:
        UserProfile.objects.get_or_create(user=instance)