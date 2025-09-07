from django.db import migrations
from django.db.models import OuterRef, Subquery, F

def forward(apps, schema_editor):
    User = apps.get_model("auth", "User")
    AttemptCategory = apps.get_model("dashboard", "AttemptCategory")
    AttemptVideo = apps.get_model("dashboard", "AttemptVideo")

    # дефолтний власник — суперюзер або перший користувач
    owner = User.objects.filter(is_superuser=True).first() or User.objects.first()
    if not owner:
        return  # немає жодного користувача — пропускаємо

    # 1) Категорії без власника -> дефолтний власник
    AttemptCategory.objects.filter(owner__isnull=True).update(owner=owner)

    # 2) Відео: підставляємо owner з пов'язаної категорії через Subquery
    cat_owner_sq = AttemptCategory.objects.filter(pk=OuterRef("category_id")).values("owner")[:1]
    AttemptVideo.objects.filter(owner__isnull=True).update(owner=Subquery(cat_owner_sq))

    # 3) Залишки без owner (раптом у категорії теж не було owner до кроку 1) -> дефолтний власник
    AttemptVideo.objects.filter(owner__isnull=True).update(owner=owner)


def reverse(apps, schema_editor):
    # повертаємо значення у NULL (поки що це дозволено схемою)
    AttemptCategory = apps.get_model("dashboard", "AttemptCategory")
    AttemptVideo = apps.get_model("dashboard", "AttemptVideo")
    AttemptCategory.objects.update(owner=None)
    AttemptVideo.objects.update(owner=None)


class Migration(migrations.Migration):
    dependencies = [
        ("dashboard", "0007_attemptcategory_owner_attemptvideo_owner_and_more"),
    ]

    operations = [
        migrations.RunPython(forward, reverse),
    ]
