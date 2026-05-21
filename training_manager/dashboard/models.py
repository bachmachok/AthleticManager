# training_manager/dashboard/models.py
from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone
from django.core.validators import MinValueValidator, RegexValidator, FileExtensionValidator
from django.conf import settings
from django.utils.translation import gettext_lazy as _
import datetime


# ── НОВИЙ: профіль користувача (роль тренер/спортсмен) ──────────────────────
class UserProfile(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='profile',
        verbose_name=_('User'),
    )
    is_coach = models.BooleanField(
        default=False,
        verbose_name=_('Is coach'),
        help_text=_('If checked, this user has a coach interface'),
    )
    display_name = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_('Display name'),
    )

    class Meta:
        verbose_name        = _('User profile')
        verbose_name_plural = _('User profiles')

    def __str__(self):
        role = _('Coach') if self.is_coach else _('Athlete')
        return f"{self.user.username} ({role})"


# ── НОВИЙ: доступ тренера до категорій спортсмена ───────────────────────────
class CoachAccess(models.Model):
    """
    Спортсмен (owner категорії) надає доступ тренеру (coach).
    Тренер може переглядати категорії, залишати нотатки,
    анотації та цілі — але НЕ може видаляти чи переміщувати відео.
    """
    class Status(models.TextChoices):
        PENDING  = 'pending',  _('Pending')
        ACCEPTED = 'accepted', _('Accepted')
        DECLINED = 'declined', _('Declined')

    athlete  = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='coach_accesses_as_athlete',
        verbose_name=_('Athlete'),
    )
    coach = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='coach_accesses_as_coach',
        verbose_name=_('Coach'),
    )
    # Якщо category=None — тренер бачить ВСІ категорії спортсмена
    # Якщо вказано — тільки одну конкретну
    category = models.ForeignKey(
        'AttemptCategory',
        on_delete=models.CASCADE,
        null=True, blank=True,
        related_name='coach_accesses',
        verbose_name=_('Category (optional)'),
        help_text=_('Leave blank to grant access to all categories'),
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name=_('Status'),
        db_index=True,
    )
    invited_at  = models.DateTimeField(auto_now_add=True, verbose_name=_('Invited at'))
    responded_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Responded at'))

    class Meta:
        verbose_name        = _('Coach access')
        verbose_name_plural = _('Coach accesses')
        # не можна двічі запросити того самого тренера до тієї самої категорії
        unique_together = [('athlete', 'coach', 'category')]
        ordering = ['-invited_at']

    def __str__(self):
        cat = self.category or _('all categories')
        return f"{self.coach.username} → {self.athlete.username} ({cat})"

    def accept(self):
        self.status = self.Status.ACCEPTED
        self.responded_at = timezone.now()
        self.save(update_fields=['status', 'responded_at'])

    def decline(self):
        self.status = self.Status.DECLINED
        self.responded_at = timezone.now()
        self.save(update_fields=['status', 'responded_at'])


# ── НОВИЙ: коментар тренера до відео ────────────────────────────────────────
class CoachVideoComment(models.Model):
    """
    Тренер залишає текстовий коментар до конкретного відео.
    Спортсмен бачить усі коментарі своїх тренерів.
    """
    video = models.ForeignKey(
        'AttemptVideo',
        on_delete=models.CASCADE,
        related_name='coach_comments',
        verbose_name=_('Video'),
    )
    coach = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='coach_comments',
        verbose_name=_('Coach'),
    )
    text = models.TextField(verbose_name=_('Comment'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created'))
    updated_at = models.DateTimeField(auto_now=True,     verbose_name=_('Updated'))

    class Meta:
        verbose_name        = _('Coach comment')
        verbose_name_plural = _('Coach comments')
        ordering = ['-created_at']

    def __str__(self):
        return f"Comment by {self.coach.username} on video {self.video_id}"


# ── Існуючі моделі (без змін) ────────────────────────────────────────────────

class OwnedQuerySet(models.QuerySet):
    def for_user(self, user):
        return self.filter(owner=user)

class OwnedManager(models.Manager):
    def get_queryset(self):
        return OwnedQuerySet(self.model, using=self._db)
    def for_user(self, user):
        return self.get_queryset().for_user(user)


class AttemptCategory(models.Model):
    class AttemptType(models.TextChoices):
        TRAINING   = 'training',   _('Training')
        COMPETITION= 'competition', _('Competition')

    class WeatherCondition(models.TextChoices):
        SUNNY    = 'sunny',   _('Sunny')
        CLOUDY   = 'cloudy',  _('Cloudy')
        OVERCAST = 'overcast',_('Overcast')
        RAINY    = 'rainy',   _('Rainy')
        WINDY    = 'windy',   _('Windy')
        COLD     = 'cold',    _('Cold')
        HOT      = 'hot',     _('Hot')
        INDOOR   = 'indoor',  _('Indoor')

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='attempt_categories',
        db_index=True,
        verbose_name=_('Owner'),
        null=True, blank=True,
    )
    attempt_type = models.CharField(
        max_length=20, choices=AttemptType.choices, db_index=True,
        verbose_name=_('Attempt type'),
    )
    place = models.CharField(max_length=100, verbose_name=_('Place'))
    date  = models.DateField(verbose_name=_('Date'), db_index=True)
    rank  = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)],
        verbose_name=_('Rank in protocol'),
    )
    weather_condition = models.CharField(
        max_length=20, choices=WeatherCondition.choices, blank=True,
        verbose_name=_('Weather / Conditions'),
        help_text=_('Environmental conditions during the session'),
    )
    temperature_celsius = models.SmallIntegerField(
        null=True, blank=True,
        verbose_name=_('Temperature (°C)'),
        help_text=_('Approximate air temperature'),
    )
    notes = models.TextField(
        blank=True,
        verbose_name=_('Notes'),
        help_text=_('General notes about this session or competition'),
    )

    objects = OwnedManager()

    class Meta:
        verbose_name        = _('Attempt category')
        verbose_name_plural = _('Attempt categories')
        ordering = ['-date', 'place']
        indexes  = [models.Index(fields=['owner', 'date'])]

    def __str__(self):
        return f"{self.get_attempt_type_display()} ({self.place}, {self.date:%Y-%m-%d})"

    WEATHER_EMOJI = {
        'sunny':'☀️','cloudy':'⛅','overcast':'☁️',
        'rainy':'🌧️','windy':'💨','cold':'🥶','hot':'🌡️','indoor':'🏛️',
    }
    @property
    def weather_emoji(self):
        return self.WEATHER_EMOJI.get(self.weather_condition, '')


class AttemptVideo(models.Model):
    class EventType(models.TextChoices):
        JUMP  = 'jump',  _('Jumps')
        THROW = 'throw', _('Throw/Shot put')
        RUN   = 'run',   _('Run')

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='attempt_videos',
        db_index=True,
        verbose_name=_('Owner'),
        null=True, blank=True,
    )
    category = models.ForeignKey(
        AttemptCategory,
        on_delete=models.CASCADE,
        related_name='videos',
        verbose_name=_('Category'),
        db_index=True,
    )
    video = models.FileField(
        upload_to='attempt_videos/',
        validators=[FileExtensionValidator(allowed_extensions=['mp4','mov','m4v','avi','mkv'])],
        verbose_name=_('Video'),
    )
    event_type = models.CharField(
        max_length=20, choices=EventType.choices,
        verbose_name=_('Discipline'), db_index=True,
    )
    result = models.CharField(
        max_length=20, help_text=_('Result (m or s)'), verbose_name=_('Result'),
    )
    attempt_number = models.PositiveIntegerField(
        validators=[MinValueValidator(1)], verbose_name=_('Attempt number'),
    )
    place_in_protocol = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)],
        verbose_name=_('Place (protocol)'), db_column='place',
    )
    time = models.TimeField(
        blank=True, null=True,
        help_text=_('Attempt time (optional)'), verbose_name=_('Attempt time'),
    )
    notes = models.TextField(
        blank=True,
        verbose_name=_('Notes'),
        help_text=_('Technical observations, coach comments, etc.'),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created'))
    updated_at = models.DateTimeField(auto_now=True,     verbose_name=_('Updated'))

    objects = OwnedManager()

    class Meta:
        verbose_name        = _('Attempt video')
        verbose_name_plural = _('Attempt videos')
        ordering = ['-category__date', 'event_type', 'attempt_number']
        indexes  = [
            models.Index(fields=['owner']),
            models.Index(fields=['event_type']),
            models.Index(fields=['category', 'attempt_number']),
        ]

    def __str__(self):
        return f"{self.get_event_type_display()} — #{self.attempt_number} ({self.category})"

    def save(self, *args, **kwargs):
        if self.category_id and not self.owner_id:
            self.owner_id = self.category.owner_id
        super().save(*args, **kwargs)


class AttemptVideoAnnotation(models.Model):
    video = models.OneToOneField(
        AttemptVideo,
        on_delete=models.CASCADE,
        related_name='annotation',
        verbose_name=_('Video'),
    )
    data = models.JSONField(default=dict, verbose_name=_('Annotation data'))
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        verbose_name=_('Updated by'),
    )
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated'))

    class Meta:
        verbose_name        = _('Video annotations')
        verbose_name_plural = _('Video annotations')

    def __str__(self):
        return f"Annotations for AttemptVideo {self.video_id}"


class SessionGoal(models.Model):
    class GoalType(models.TextChoices):
        PRE_SESSION  = 'pre',  _('Before session — goals')
        POST_SESSION = 'post', _('After session — summary')

    category = models.ForeignKey(
        AttemptCategory,
        on_delete=models.CASCADE,
        related_name='goals',
        verbose_name=_('Category'),
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='session_goals',
        verbose_name=_('Author'),
    )
    goal_type = models.CharField(
        max_length=10, choices=GoalType.choices,
        default=GoalType.PRE_SESSION, verbose_name=_('Type'),
    )
    text = models.TextField(verbose_name=_('Text'))
    technique_focus = models.CharField(
        max_length=255, blank=True,
        verbose_name=_('Technique focus'),
        help_text=_('Key technical aspect to work on'),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created'))
    updated_at = models.DateTimeField(auto_now=True,     verbose_name=_('Updated'))

    class Meta:
        verbose_name        = _('Session goal / summary')
        verbose_name_plural = _('Session goals / summaries')
        ordering = ['goal_type', '-created_at']

    def __str__(self):
        return f"[{self.get_goal_type_display()}] {self.category} — {self.author}"


class OTPCode(models.Model):
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='otp_codes',
        verbose_name=_('User'),
    )
    code = models.CharField(
        max_length=6,
        validators=[RegexValidator(r'^\d{6}$', _('Code must contain 6 digits.'))],
        verbose_name=_('Code'),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created'))

    class Meta:
        verbose_name        = _('One-time code')
        verbose_name_plural = _('One-time codes')
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['user','code'], name='unique_user_otp_code'),
        ]
        indexes = [models.Index(fields=['user','created_at'])]

    def __str__(self):
        return f"OTP for {self.user_id} created {self.created_at:%Y-%m-%d %H:%M:%S}"

    def is_expired(self) -> bool:
        return timezone.now() > self.created_at + datetime.timedelta(minutes=10)