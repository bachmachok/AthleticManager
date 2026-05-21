# training_manager/dashboard/db_triggers.py

from .models import AttemptVideo, AttemptCategory


def recalc_category_rank(category: AttemptCategory):
    """
    Перерахувати rank категорії як мінімальне place_in_protocol
    серед усіх відео цієї категорії.
    Якщо немає жодного place_in_protocol -> rank = None.
    """
    # videos = related_name з AttemptVideo.category
    qs = category.videos.exclude(place_in_protocol__isnull=True)

    best_place = (
        qs.order_by("place_in_protocol")
          .values_list("place_in_protocol", flat=True)
          .first()
    )

    category.rank = best_place
    category.save(update_fields=["rank"])


def recalc_category_rank_for_video(video: AttemptVideo):
    """
    Зручна обгортка: беремо категорію з відео і перераховуємо rank.
    """
    if video.category_id:
        recalc_category_rank(video.category)


def enforce_video_owner(video: AttemptVideo, user) -> bool:
    """
    Перевіряє, що відео належить тому ж власнику, що й категорія.
    Повертає True, якщо категорія належить цьому користувачу.
    Використовується у вʼюхах як "псевдо-тригер" перевірки.
    """
    if not video.category_id:
        return False
    return video.category.owner_id == user.id
