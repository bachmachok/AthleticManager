# training_manager/dashboard/forms.py
from django import forms
from django.core.validators import RegexValidator
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from .models import AttemptCategory, AttemptVideo, SessionGoal, CoachVideoComment


# ---- Категорія ----
class AttemptCategoryForm(forms.ModelForm):
    class Meta:
        model  = AttemptCategory
        fields = ["attempt_type", "place", "date", "rank",
                  "weather_condition", "temperature_celsius", "notes"]
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}),
            "rank": forms.NumberInput(attrs={"min": 1}),
            "temperature_celsius": forms.NumberInput(attrs={"min": -50, "max": 60}),
            "notes": forms.Textarea(attrs={"rows": 3, "placeholder": _("General notes…")}),
        }
        labels = {
            "attempt_type":        _("Attempt type"),
            "place":               _("Place"),
            "date":                _("Date"),
            "rank":                _("Rank in protocol"),
            "weather_condition":   _("Weather / Conditions"),
            "temperature_celsius": _("Temperature (°C)"),
            "notes":               _("Notes"),
        }
        help_texts = {
            "weather_condition":   _("Conditions during the session"),
            "temperature_celsius": _("Approximate air temperature"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("attempt_type", "weather_condition"):
            f = self.fields.get(name)
            if hasattr(f, "empty_label"):
                f.empty_label = _("---------")

    def clean(self):
        data         = super().clean()
        attempt_type = data.get("attempt_type")
        rank         = data.get("rank")
        if attempt_type == AttemptCategory.AttemptType.COMPETITION and not rank:
            self.add_error("rank", _("Fill in 'Rank in protocol' for competition categories."))
        if attempt_type == AttemptCategory.AttemptType.TRAINING:
            data["rank"] = None
        return data


# ---- Відео ----
class AttemptVideoForm(forms.ModelForm):
    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        if self.user is not None:
            self.fields["category"].queryset = AttemptCategory.objects.filter(owner=self.user)
        for name in ("category", "event_type"):
            f = self.fields.get(name)
            if hasattr(f, "empty_label"):
                f.empty_label = _("---------")

    class Meta:
        model  = AttemptVideo
        fields = ["category", "video", "event_type", "result",
                  "attempt_number", "place_in_protocol", "time", "notes"]
        widgets = {
            "attempt_number":    forms.NumberInput(attrs={"min": 1}),
            "place_in_protocol": forms.NumberInput(attrs={"min": 1}),
            "time":              forms.TimeInput(attrs={"type": "time"}),
            "notes":             forms.Textarea(attrs={
                "rows": 3,
                "placeholder": _("Coach comments, technical observations…"),
            }),
        }
        labels = {
            "category":          _("Category"),
            "video":             _("Video"),
            "event_type":        _("Discipline"),
            "result":            _("Result"),
            "attempt_number":    _("Attempt number"),
            "place_in_protocol": _("Place in protocol"),
            "time":              _("Attempt time"),
            "notes":             _("Notes / Comments"),
        }
        help_texts = {
            "result": _("For runs — seconds (s); for jumps/throws — meters (m)."),
            "notes":  _("Optional. Visible to coaches who have access to this category."),
        }

    def clean(self):
        data              = super().clean()
        category          = data.get("category")
        place_in_protocol = data.get("place_in_protocol")
        if (category
                and category.attempt_type == AttemptCategory.AttemptType.COMPETITION
                and not place_in_protocol):
            self.add_error("place_in_protocol", _("Required for competition categories."))
        if category and category.attempt_type == AttemptCategory.AttemptType.TRAINING:
            data["place_in_protocol"] = None
        if self.user is not None and category and category.owner_id != self.user.id:
            raise ValidationError(_("You cannot use a category that is not yours."))
        return data


# ---- Цілі / підсумки сесії ----
class SessionGoalForm(forms.ModelForm):
    class Meta:
        model  = SessionGoal
        fields = ["goal_type", "technique_focus", "text"]
        widgets = {
            "text": forms.Textarea(attrs={
                "rows": 4,
                "placeholder": _("Describe your goals or summarise the session…"),
            }),
            "technique_focus": forms.TextInput(attrs={
                "placeholder": _("e.g. arm position at take-off"),
            }),
        }
        labels = {
            "goal_type":       _("Type"),
            "text":            _("Text"),
            "technique_focus": _("Technique focus"),
        }


# ---- Запрошення тренера ----
class CoachInviteForm(forms.Form):
    coach_email = forms.EmailField(
        label=_("Coach email"),
        widget=forms.EmailInput(attrs={
            "placeholder":  _("trainer@example.com"),
            "autocomplete": "email",
        }),
        help_text=_("The coach must be registered or will receive an invitation link."),
    )


# ---- Коментар тренера до відео ----
class CoachCommentForm(forms.ModelForm):
    class Meta:
        model  = CoachVideoComment
        fields = ["text"]
        widgets = {
            "text": forms.Textarea(attrs={
                "rows":        2,
                "placeholder": _("Technical observation or recommendation…"),
            }),
        }
        labels = {"text": _("Coach comment")}


# ---- OTP ----
class OTPRequestForm(forms.Form):
    email = forms.EmailField(label=_("Email"))


class OTPVerifyForm(forms.Form):
    code = forms.CharField(
        max_length=6,
        label=_("Verification code"),
        validators=[RegexValidator(r"^\d{6}$", _("The code must consist of 6 digits."))],
        widget=forms.TextInput(attrs={
            "placeholder":  _("Enter the 6-digit code"),
            "inputmode":    "numeric",
            "autocomplete": "one-time-code",
        }),
    )