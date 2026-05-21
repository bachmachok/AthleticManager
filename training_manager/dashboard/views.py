# training_manager/dashboard/views.py
import json
import logging
import hmac
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import login as django_login, logout as django_logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import (
    HttpResponseBadRequest, HttpResponseForbidden,
    HttpResponseNotFound, HttpResponseRedirect, JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.crypto import get_random_string
from django.utils.translation import activate, get_language, gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from rest_framework_simplejwt.tokens import RefreshToken

from .models import (
    AttemptCategory, AttemptVideo, AttemptVideoAnnotation,
    OTPCode, SessionGoal,
    UserProfile, CoachAccess, CoachVideoComment,
)
from .utils import fetch_sport_news
from .gmail_api import send_gmail
from .forms import (
    AttemptCategoryForm,
    AttemptVideoForm,
    OTPRequestForm,
    OTPVerifyForm,
    SessionGoalForm,
    CoachInviteForm,
    CoachCommentForm,
)

logger = logging.getLogger(__name__)

ACCESS_MAX_AGE = int(
    getattr(settings, "SIMPLE_JWT", {})
    .get("ACCESS_TOKEN_LIFETIME", timedelta(minutes=30))
    .total_seconds()
)
REFRESH_MAX_AGE = int(
    getattr(settings, "SIMPLE_JWT", {})
    .get("REFRESH_TOKEN_LIFETIME", timedelta(days=7))
    .total_seconds()
)


# ─────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────

def _get_profile(user: User) -> UserProfile:
    """Повертає профіль, або створює порожній якщо ще немає."""
    profile, _unused = UserProfile.objects.get_or_create(user=user)
    return profile


def _is_coach(user: User) -> bool:
    return _get_profile(user).is_coach


def _coach_required(view_func):
    """Декоратор: перевіряє що user є тренером, інакше 403."""
    from functools import wraps

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(settings.LOGIN_URL)
        if not _is_coach(request.user):
            return HttpResponseForbidden(_("Доступ тільки для тренерів."))
        return view_func(request, *args, **kwargs)

    return wrapper


def _can_coach_access_category(coach: User, category: AttemptCategory) -> bool:
    """
    Перевіряє чи є у тренера прийнятий доступ до цієї категорії.
    Доступ є якщо є запис з category=category або category=None (всі категорії).
    """
    return CoachAccess.objects.filter(
        coach=coach,
        athlete=category.owner,
        status=CoachAccess.Status.ACCEPTED,
    ).filter(
        Q(category=category) | Q(category__isnull=True)
    ).exists()


def _send_coach_invite_email(
    request, coach_email: str, athlete_username: str,
    category_str: str, access_id: int
) -> None:
    """Допоміжна: надсилає email із посиланнями прийняти/відхилити."""
    accept_url = request.build_absolute_uri(
        reverse("coach_respond_invite", args=[access_id, "accept"])
    )
    decline_url = request.build_absolute_uri(
        reverse("coach_respond_invite", args=[access_id, "decline"])
    )

    logger.info("INVITE accept_url:  %s", accept_url)
    logger.info("INVITE decline_url: %s", decline_url)

    try:
        send_gmail(
            to_email=coach_email,
            subject=_("Запрошення до Athletic Manager"),
            body=_(
                "Спортсмен %(athlete)s запрошує вас переглядати %(cat)s.\n\n"
                "Прийняти: %(accept)s\n"
                "Відхилити: %(decline)s"
            ) % {
                "athlete": athlete_username,
                "cat":     category_str,
                "accept":  accept_url,
                "decline": decline_url,
            },
        )
    except Exception as e:
        logger.exception("Помилка надсилання запрошення тренеру: %s", e)


def _get_or_create_coach_user(coach_email: str) -> User:
    """Знаходить або створює User-тренера і виставляє is_coach=True."""
    coach_user = User.objects.filter(email__iexact=coach_email).first()
    if not coach_user:
        coach_user = User.objects.create(username=coach_email, email=coach_email)

    coach_profile, _created = UserProfile.objects.get_or_create(user=coach_user)
    if not coach_profile.is_coach:
        coach_profile.is_coach = True
        coach_profile.save(update_fields=["is_coach"])

    return coach_user


# ─────────────────────────────────────────────────────────────
# JWT helpers
# ─────────────────────────────────────────────────────────────

def set_jwt_cookies(response, user):
    refresh = RefreshToken.for_user(user)
    access = refresh.access_token
    secure_cookie = not settings.DEBUG
    response.set_cookie(
        key="access_token", value=str(access), max_age=ACCESS_MAX_AGE,
        httponly=True, samesite="Lax", secure=secure_cookie, path="/",
    )
    response.set_cookie(
        key="refresh_token", value=str(refresh), max_age=REFRESH_MAX_AGE,
        httponly=True, samesite="Lax", secure=secure_cookie, path="/",
    )
    return response


def clear_jwt_cookies(response):
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("refresh_token", path="/")
    return response


# ─────────────────────────────────────────────────────────────
# ПУБЛІЧНА ГОЛОВНА
# ─────────────────────────────────────────────────────────────

def index(request):
    """Головна: новини (RSS)."""
    lang = get_language() or settings.LANGUAGE_CODE
    feeds = getattr(settings, "SPORT_NEWS_FEEDS_MAP", {}).get(lang, settings.SPORT_NEWS_FEEDS)
    news = fetch_sport_news(limit=9, feeds=feeds)
    return render(request, "dashboard/index.html", {"news": news})


# ─────────────────────────────────────────────────────────────
# OTP-ЛОГІН
# ─────────────────────────────────────────────────────────────

def login_request_code(request):
    """Крок 1: email + роль → OTP."""
    next_url = request.GET.get("next")
    if request.method == "POST":
        form = OTPRequestForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data["email"]
            user, _created = User.objects.get_or_create(
                username=email, defaults={"email": email}
            )
            if not user.email:
                user.email = email
                user.save(update_fields=["email"])

            code = get_random_string(length=6, allowed_chars="1234567890")

            with transaction.atomic():
                otp = OTPCode.objects.create(user=user, code=code)
                request.session["otp_id"] = otp.id

                effective_next = request.POST.get("next") or next_url
                if effective_next:
                    request.session["next_url"] = effective_next

                role = request.POST.get("role", "athlete")
                request.session["pending_role"] = (
                    role if role in ("athlete", "coach") else "athlete"
                )

            try:
                send_gmail(
                    to_email=email,
                    subject=_("Ваш код підтвердження"),
                    body=_("Ваш код: %(code)s") % {"code": code},
                )
            except Exception as e:
                logger.exception("Не вдалося надіслати лист: %s", e)
                form.add_error(None, _("Не вдалося надіслати лист. Спробуйте ще раз."))
                return render(
                    request, "dashboard/request_code.html",
                    {"form": form, "mode": "login", "next": effective_next},
                )
            return redirect("verify_code")
    else:
        form = OTPRequestForm()

    return render(
        request, "dashboard/request_code.html",
        {"form": form, "mode": "login", "next": next_url},
    )


def verify_code(request):
    """Крок 2: OTP → застосовуємо роль → JWT cookies + session login."""
    otp_id = request.session.get("otp_id")
    if not otp_id:
        return redirect("login")

    next_url_ctx = request.session.get("next_url", "")

    if request.method == "POST":
        form = OTPVerifyForm(request.POST)
        if form.is_valid():
            code = form.cleaned_data["code"]
            otp = get_object_or_404(OTPCode, id=otp_id)
            user = otp.user

            logger.info(
                "[DEBUG] Введений код: %s; OTP існує: %s; прострочений: %s",
                code, bool(otp), otp.is_expired(),
            )

            valid = (not otp.is_expired()) and hmac.compare_digest(otp.code, code)
            if valid:
                django_login(request, user)

                pending_role = request.session.pop("pending_role", None)
                if pending_role:
                    profile, _unused = UserProfile.objects.get_or_create(user=user)
                    is_coach_new = (pending_role == "coach")
                    if profile.is_coach != is_coach_new:
                        profile.is_coach = is_coach_new
                        profile.save(update_fields=["is_coach"])

                next_url = request.session.pop("next_url", None)
                request.session.pop("otp_id", None)

                if _is_coach(user):
                    default_next = reverse("coach_dashboard")
                else:
                    default_next = reverse("index")

                response = redirect(next_url or default_next)
                set_jwt_cookies(response, user)
                return response

            form.add_error(None, _("Невірний або прострочений код."))
    else:
        form = OTPVerifyForm()

    return render(request, "dashboard/verify_code.html", {
        "form": form,
        "next": next_url_ctx,
    })


def logout_view(request):
    """Вихід: чистимо JWT-куки та сесію. Передаємо next якщо є."""
    next_url = request.GET.get("next", "")
    login_url = reverse("login")
    target = f"{login_url}?next={next_url}" if next_url else login_url
    response = redirect(target)
    clear_jwt_cookies(response)
    django_logout(request)
    return response


# ─────────────────────────────────────────────────────────────
# ВНУТРІШНІ СТОРІНКИ СПОРТСМЕНА
# ─────────────────────────────────────────────────────────────

@login_required
def dashboard_home(request):
    return render(request, "dashboard/home.html")


@login_required
def upload(request):
    """Додавання категорій та відео + список існуючих."""
    if request.method == "POST":
        if "create_category" in request.POST:
            category_form = AttemptCategoryForm(request.POST)
            video_form = AttemptVideoForm(user=request.user)
            if category_form.is_valid():
                cat = category_form.save(commit=False)
                cat.owner = request.user
                cat.save()
                return HttpResponseRedirect(reverse("upload") + "#categories")

        elif "add_video" in request.POST:
            category_form = AttemptCategoryForm()
            video_form = AttemptVideoForm(request.POST, request.FILES, user=request.user)
            if video_form.is_valid():
                with transaction.atomic():
                    video = video_form.save(commit=False)
                    if video.category.owner_id != request.user.id:
                        return HttpResponseBadRequest("Invalid category")
                    video.owner = request.user
                    video.save()
                return HttpResponseRedirect(reverse("upload") + "#videos")

        else:
            category_form = AttemptCategoryForm()
            video_form = AttemptVideoForm(user=request.user)
    else:
        category_form = AttemptCategoryForm()
        video_form = AttemptVideoForm(user=request.user)

    categories = AttemptCategory.objects.filter(owner=request.user).order_by("-date", "place")
    videos = (
        AttemptVideo.objects.select_related("category")
        .filter(owner=request.user)
        .order_by("-id")
    )
    categories_meta = list(
        AttemptCategory.objects.filter(owner=request.user).values("id", "attempt_type")
    )

    return render(request, "dashboard/upload.html", {
        "category_form":   category_form,
        "video_form":      video_form,
        "categories":      categories,
        "videos":          videos,
        "categories_meta": categories_meta,
    })


@login_required
def library_view(request):
    """Каталог категорій з фільтром і сортуванням."""
    filter_attempt_type = (request.GET.get("attempt_type") or "").strip()
    sort = (request.GET.get("sort") or "date_desc").strip()

    qs = AttemptCategory.objects.filter(owner=request.user)

    valid_types = {val for val, label in AttemptCategory.AttemptType.choices}
    if filter_attempt_type in valid_types:
        qs = qs.filter(attempt_type=filter_attempt_type)

    qs = qs.annotate(videos_count=Count("videos"))

    order_map = {
        "date_desc":   ("-date", "place"),
        "date_asc":    ("date", "place"),
        "place_asc":   ("place", "-date"),
        "place_desc":  ("-place", "-date"),
        "type_asc":    ("attempt_type", "-date"),
        "type_desc":   ("-attempt_type", "-date"),
        "videos_desc": ("-videos_count", "-date"),
        "videos_asc":  ("videos_count", "-date"),
    }
    qs = qs.order_by(*order_map.get(sort, ("-date", "place")))

    page_obj = Paginator(qs, 12).get_page(request.GET.get("page"))

    return render(request, "dashboard/library.html", {
        "categories":           page_obj,
        "attempt_type_choices": AttemptCategory.AttemptType.choices,
        "filter_attempt_type":  filter_attempt_type,
        "sort":                 sort,
    })


@login_required
def category_detail(request, pk: int):
    """Сторінка категорії зі списком відео, Goals та управлінням тренерами."""
    category = get_object_or_404(
        AttemptCategory.objects.filter(owner=request.user), pk=pk,
    )

    if request.method == "POST":
        if "add_goal" in request.POST:
            goal_form = SessionGoalForm(request.POST)
            if goal_form.is_valid():
                g = goal_form.save(commit=False)
                g.category = category
                g.author = request.user
                g.save()
            return redirect("category_detail", pk=pk)

        if "delete_goal" in request.POST:
            goal_id = request.POST.get("goal_id")
            SessionGoal.objects.filter(
                id=goal_id, category=category, author=request.user
            ).delete()
            return redirect("category_detail", pk=pk)

    filter_event = (request.GET.get("event") or "").strip()
    sort = (request.GET.get("sort") or "attempt_asc").strip()

    videos = (
        AttemptVideo.objects.select_related("category")
        .prefetch_related("coach_comments__coach")
        .filter(category=category, owner=request.user)
    )

    valid_events = {val for val, label in AttemptVideo.EventType.choices}
    if filter_event in valid_events:
        videos = videos.filter(event_type=filter_event)

    base_order_map = {
        "attempt_asc":  ("attempt_number", "id"),
        "attempt_desc": ("-attempt_number", "-id"),
        "time_asc":     ("time", "id"),
        "time_desc":    ("-time", "-id"),
        "created_desc": ("-id",),
        "created_asc":  ("id",),
    }

    result_sort_disabled = False
    if sort in ("result_best", "result_worst"):
        if not filter_event:
            order_fields = base_order_map["attempt_asc"]
            result_sort_disabled = True
        else:
            if filter_event == AttemptVideo.EventType.RUN:
                order_fields = ("result", "id") if sort == "result_best" else ("-result", "-id")
            elif filter_event in (AttemptVideo.EventType.JUMP, AttemptVideo.EventType.THROW):
                order_fields = ("-result", "-id") if sort == "result_best" else ("result", "id")
            else:
                order_fields = base_order_map["attempt_asc"]
    else:
        order_fields = base_order_map.get(sort, base_order_map["attempt_asc"])

    videos = videos.order_by(*order_fields)

    goals     = category.goals.select_related("author").order_by("goal_type", "-created_at")
    goal_form = SessionGoalForm()

    coach_accesses = CoachAccess.objects.filter(
        athlete=request.user,
    ).filter(
        Q(category=category) | Q(category__isnull=True)
    ).select_related("coach").order_by("-invited_at")

    invite_form = CoachInviteForm()

    return render(request, "dashboard/category_detail.html", {
        "category":             category,
        "videos":               videos,
        "event_choices":        AttemptVideo.EventType.choices,
        "filter_event":         filter_event,
        "sort":                 sort,
        "result_sort_disabled": result_sort_disabled,
        "goals":                goals,
        "goal_form":            goal_form,
        "coach_accesses":       coach_accesses,
        "invite_form":          invite_form,
    })


@require_http_methods(["GET", "POST"])
@login_required
def edit_category(request, category_id):
    category = get_object_or_404(
        AttemptCategory.objects.filter(owner=request.user), id=category_id,
    )
    if request.method == "POST":
        form = AttemptCategoryForm(request.POST, instance=category)
        is_comp = form.data.get("attempt_type") == AttemptCategory.AttemptType.COMPETITION
        if form.is_valid():
            form.save()
            return redirect("upload")
    else:
        form = AttemptCategoryForm(instance=category)
        is_comp = category.attempt_type == AttemptCategory.AttemptType.COMPETITION

    return render(request, "dashboard/edit_category.html", {
        "form": form, "is_comp": is_comp,
    })


@require_http_methods(["GET", "POST"])
@login_required
def edit_video(request, video_id):
    video = get_object_or_404(
        AttemptVideo.objects.select_related("category").filter(owner=request.user),
        id=video_id,
    )
    if request.method == "POST":
        form = AttemptVideoForm(request.POST, request.FILES, instance=video, user=request.user)
        if form.is_valid():
            form.save()
            return redirect("upload")
    else:
        form = AttemptVideoForm(instance=video, user=request.user)

    categories_meta = list(
        AttemptCategory.objects.filter(owner=request.user).values("id", "attempt_type")
    )
    return render(request, "dashboard/edit_video.html", {
        "form": form, "categories_meta": categories_meta,
    })


@require_POST
@login_required
def delete_category(request, category_id):
    """ТРАНЗАКЦІЯ 2: безпечне видалення категорії з усіма відео та анотаціями."""
    category = get_object_or_404(
        AttemptCategory.objects.filter(owner=request.user), id=category_id,
    )
    with transaction.atomic():
        category.delete()
    return redirect("upload")


@require_POST
@login_required
def delete_video(request, video_id):
    video = get_object_or_404(
        AttemptVideo.objects.filter(owner=request.user), id=video_id,
    )
    video.delete()
    return redirect("upload")


@login_required
def settings_view(request):
    """Налаштування мови/теми."""
    if request.method == "POST":
        language = request.POST.get("language")
        theme = request.POST.get("theme", "light")
        if language in dict(settings.LANGUAGES).keys():
            activate(language)
            response = HttpResponseRedirect(request.path)
            response.set_cookie(settings.LANGUAGE_COOKIE_NAME, language)
            request.session["theme"] = theme
            return response

    return render(request, "dashboard/settings.html", {
        "languages":        settings.LANGUAGES,
        "current_language": get_language(),
        "current_theme":    request.session.get("theme", "light"),
    })


# ─────────────────────────────────────────────────────────────
# DEBUG
# ─────────────────────────────────────────────────────────────

def debug_news(request):
    items = fetch_sport_news(limit=5)
    serialized = [
        {**i, "date": i["date"].isoformat() if i.get("date") else None}
        for i in items
    ]
    return JsonResponse({"ok": True, "count": len(serialized), "items": serialized})


# ─────────────────────────────────────────────────────────────
# АНОТАЦІЇ
# ─────────────────────────────────────────────────────────────

@login_required
def annotate_video(request, video_id):
    """
    Перегляд/редагування анотацій.
    Доступно власнику відео АБО тренеру з прийнятим доступом.
    """
    video = AttemptVideo.objects.select_related("category").filter(
        id=video_id, owner=request.user
    ).first()

    if video is None:
        video = get_object_or_404(
            AttemptVideo.objects.select_related("category"), id=video_id
        )
        if not _can_coach_access_category(request.user, video.category):
            return HttpResponseForbidden(_("Немає доступу до цього відео."))

    from_page = request.GET.get("from")
    back_url = None
    if from_page == "category":
        cat = request.GET.get("cat")
        if cat:
            if _is_coach(request.user):
                back_url = reverse("coach_category_detail", args=[cat])
            else:
                back_url = reverse("category_detail", args=[cat])
    elif from_page == "library":
        back_url = reverse("library")
    elif from_page == "coach":
        back_url = reverse("coach_dashboard")

    return render(request, "dashboard/annotate_video.html", {
        "video":    video,
        "back_url": back_url,
        "is_coach": _is_coach(request.user),
    })


@require_http_methods(["GET", "POST"])
@login_required
def annotations_api(request, video_id):
    """API анотацій — доступний власнику і тренеру."""
    video = AttemptVideo.objects.select_related("category").filter(
        id=video_id, owner=request.user
    ).first()

    if video is None:
        video = get_object_or_404(
            AttemptVideo.objects.select_related("category"), id=video_id
        )
        if not _can_coach_access_category(request.user, video.category):
            return HttpResponseForbidden(_("Немає доступу."))

    if request.method == "GET":
        ann = getattr(video, "annotation", None)
        shapes = ann.data.get("shapes", []) if ann and isinstance(ann.data, dict) else []
        return JsonResponse({"shapes": shapes})

    try:
        body = json.loads(request.body.decode("utf-8"))
    except Exception:
        return HttpResponseBadRequest(_("Невалідний JSON"))

    shapes = body.get("shapes", None)
    if not isinstance(shapes, list):
        return HttpResponseBadRequest(_("`shapes` має бути списком"))

    ann, _unused = AttemptVideoAnnotation.objects.get_or_create(video=video)
    ann.data = {"shapes": shapes}
    ann.updated_by = request.user
    ann.save(update_fields=["data", "updated_by", "updated_at"])
    return JsonResponse({"ok": True, "updated_at": ann.updated_at.isoformat()})


@login_required
def annotations_list(request):
    """Список відео з анотаціями — для спортсмена і тренера."""
    if _is_coach(request.user):
        accepted = CoachAccess.objects.filter(
            coach=request.user,
            status=CoachAccess.Status.ACCEPTED,
        )
        full_access_athletes = accepted.filter(
            category__isnull=True
        ).values_list("athlete_id", flat=True)

        specific_cats = accepted.exclude(
            category__isnull=True
        ).values_list("category_id", flat=True)

        videos = (
            AttemptVideo.objects.select_related("category", "category__owner")
            .prefetch_related("annotation")
            .filter(
                Q(category__owner_id__in=full_access_athletes) |
                Q(category_id__in=specific_cats)
            )
            .order_by("-category__date", "event_type", "attempt_number")
        )
        return render(request, "dashboard/annotations_list.html", {
            "videos":   videos,
            "is_coach": True,
        })

    videos = (
        AttemptVideo.objects.select_related("category")
        .prefetch_related("annotation")
        .filter(owner=request.user)
        .order_by("-category__date", "event_type", "attempt_number")
    )
    return render(request, "dashboard/annotations_list.html", {
        "videos":   videos,
        "is_coach": False,
    })


# ─────────────────────────────────────────────────────────────
# ТЕМА
# ─────────────────────────────────────────────────────────────

@require_POST
def set_theme(request):
    theme = request.POST.get("theme")
    if theme not in ("light", "dark"):
        return JsonResponse({"ok": False, "error": "invalid theme"}, status=400)

    request.session["theme"] = theme
    resp_json = JsonResponse({"ok": True, "theme": theme})
    resp_json.set_cookie(
        "theme", theme, max_age=60 * 60 * 24 * 365,
        samesite="Lax", secure=not settings.DEBUG,
    )

    is_ajax = (
        request.headers.get("x-requested-with", "").lower() == "xmlhttprequest"
        or "application/json" in request.headers.get("accept", "")
    )
    if not is_ajax and (nxt := request.POST.get("next")):
        return HttpResponseRedirect(nxt)

    return resp_json


# ─────────────────────────────────────────────────────────────
# DEMO ТРАНЗАКЦІЇ
# ─────────────────────────────────────────────────────────────

@login_required
def demo_move_video_between_categories(request, video_id, target_category_id):
    """ТРАНЗАКЦІЯ 1 (DEMO): перенесення відео між категоріями."""
    with transaction.atomic():
        video = get_object_or_404(
            AttemptVideo.objects.select_related("category").filter(owner=request.user),
            id=video_id,
        )
        target_category = get_object_or_404(
            AttemptCategory.objects.filter(owner=request.user),
            id=target_category_id,
        )
        video.category = target_category
        video.save()

    return redirect("category_detail", pk=target_category_id)


@require_POST
@login_required
def move_video_transaction(request, video_id):
    """ТРАНЗАКЦІЯ 1 (через UI): читає target_category з POST."""
    target_category_id = request.POST.get("target_category")
    if not target_category_id:
        return HttpResponseBadRequest("Target category is required")
    return demo_move_video_between_categories(request, video_id, target_category_id)


# ─────────────────────────────────────────────────────────────
# ЗАПРОШЕННЯ ТРЕНЕРА — зі сторінки категорії
# ─────────────────────────────────────────────────────────────

@require_POST
@login_required
def invite_coach(request, category_id):
    """Спортсмен запрошує тренера до конкретної категорії."""
    category = get_object_or_404(
        AttemptCategory.objects.filter(owner=request.user), id=category_id,
    )
    form = CoachInviteForm(request.POST)
    if not form.is_valid():
        return redirect("category_detail", pk=category_id)

    coach_email = form.cleaned_data["coach_email"].strip().lower()
    coach_user = _get_or_create_coach_user(coach_email)

    if coach_user == request.user:
        return redirect("category_detail", pk=category_id)

    access, _created = CoachAccess.objects.get_or_create(
        athlete=request.user,
        coach=coach_user,
        category=category,
        defaults={"status": CoachAccess.Status.PENDING},
    )
    if not _created and access.status == CoachAccess.Status.DECLINED:
        access.status = CoachAccess.Status.PENDING
        access.responded_at = None
        access.save(update_fields=["status", "responded_at"])

    _send_coach_invite_email(
        request, coach_email,
        athlete_username=request.user.username,
        category_str=f"категорію '{category}'",
        access_id=access.id,
    )

    return redirect("category_detail", pk=category_id)


@require_POST
@login_required
def revoke_coach_access(request, access_id):
    """Спортсмен відкликає доступ тренера."""
    access = get_object_or_404(CoachAccess, id=access_id, athlete=request.user)
    category_id = access.category_id
    access.delete()

    # якщо відкликали зі сторінки coaches_manage — повертаємось туди
    referer = request.META.get("HTTP_REFERER", "")
    if "coaches" in referer:
        return redirect("coaches_manage")

    if category_id:
        return redirect("category_detail", pk=category_id)
    return redirect("coaches_manage")


# ─────────────────────────────────────────────────────────────
# УПРАВЛІННЯ ТРЕНЕРАМИ — окрема сторінка спортсмена
# ─────────────────────────────────────────────────────────────

@login_required
def coaches_manage(request):
    """
    Окрема сторінка спортсмена для управління всіма тренерами:
    - глобальний доступ (всі категорії)
    - доступ до конкретних категорій
    """
    all_accesses = CoachAccess.objects.filter(
        athlete=request.user,
    ).select_related("coach", "category").order_by("-invited_at")

    global_accesses   = all_accesses.filter(category__isnull=True)
    specific_accesses = all_accesses.filter(category__isnull=False)

    categories = AttemptCategory.objects.filter(
        owner=request.user
    ).order_by("-date", "place")

    return render(request, "dashboard/coaches_manage.html", {
        "global_accesses":   global_accesses,
        "specific_accesses": specific_accesses,
        "categories":        categories,
    })


@require_POST
@login_required
def invite_coach_global(request):
    """
    Спортсмен запрошує тренера до ВСІХ своїх категорій.
    Створює CoachAccess з category=None.
    """
    form = CoachInviteForm(request.POST)
    if not form.is_valid():
        return redirect("coaches_manage")

    coach_email = form.cleaned_data["coach_email"].strip().lower()
    coach_user = _get_or_create_coach_user(coach_email)

    if coach_user == request.user:
        return redirect("coaches_manage")

    access, _created = CoachAccess.objects.get_or_create(
        athlete=request.user,
        coach=coach_user,
        category=None,
        defaults={"status": CoachAccess.Status.PENDING},
    )
    if not _created and access.status == CoachAccess.Status.DECLINED:
        access.status = CoachAccess.Status.PENDING
        access.responded_at = None
        access.save(update_fields=["status", "responded_at"])

    _send_coach_invite_email(
        request, coach_email,
        athlete_username=request.user.username,
        category_str="всі категорії",
        access_id=access.id,
    )

    return redirect("coaches_manage")


@require_POST
@login_required
def invite_coach_by_select(request):
    """
    Запрошення тренера до конкретної категорії обраної через select
    зі сторінки coaches_manage.
    """
    category_id = request.POST.get("category_id")
    if not category_id:
        return redirect("coaches_manage")

    category = get_object_or_404(
        AttemptCategory.objects.filter(owner=request.user), id=category_id,
    )
    form = CoachInviteForm(request.POST)
    if not form.is_valid():
        return redirect("coaches_manage")

    coach_email = form.cleaned_data["coach_email"].strip().lower()
    coach_user = _get_or_create_coach_user(coach_email)

    if coach_user == request.user:
        return redirect("coaches_manage")

    access, _created = CoachAccess.objects.get_or_create(
        athlete=request.user,
        coach=coach_user,
        category=category,
        defaults={"status": CoachAccess.Status.PENDING},
    )
    if not _created and access.status == CoachAccess.Status.DECLINED:
        access.status = CoachAccess.Status.PENDING
        access.responded_at = None
        access.save(update_fields=["status", "responded_at"])

    _send_coach_invite_email(
        request, coach_email,
        athlete_username=request.user.username,
        category_str=f"категорію '{category}'",
        access_id=access.id,
    )

    return redirect("coaches_manage")


# ─────────────────────────────────────────────────────────────
# ВІДПОВІДЬ ТРЕНЕРА НА ЗАПРОШЕННЯ (GET-посилання з email)
# ─────────────────────────────────────────────────────────────

def coach_respond_invite(request, access_id, action):
    """
    Тренер переходить по посиланню з email і приймає або відхиляє запрошення.
    Якщо не залогінений — редірект на логін з next.
    Якщо залогінений під іншим акаунтом — показуємо сторінку mismatch.
    """
    if not request.user.is_authenticated:
        return redirect(f"{reverse('login')}?next={request.path}")

    try:
        access = CoachAccess.objects.select_related(
            "athlete", "coach", "category"
        ).get(id=access_id)
    except CoachAccess.DoesNotExist:
        return HttpResponseNotFound(_("Запрошення не знайдено або вже було відхилено."))

    if access.coach != request.user:
        return render(request, "dashboard/coach_invite_mismatch.html", {
            "access":        access,
            "action":        action,
            "correct_email": access.coach.email,
        })

    if access.status != CoachAccess.Status.PENDING:
        return redirect("coach_dashboard")

    if action == "accept":
        access.accept()
    elif action == "decline":
        access.decline()

    return redirect("coach_dashboard")


# ─────────────────────────────────────────────────────────────
# ТРЕНЕРСЬКИЙ ІНТЕРФЕЙС
# ─────────────────────────────────────────────────────────────

@_coach_required
def coach_dashboard(request):
    """
    Головна тренера: список спортсменів з прийнятим доступом
    + очікуючі запрошення.
    """
    accepted = (
        CoachAccess.objects.filter(
            coach=request.user,
            status=CoachAccess.Status.ACCEPTED,
        )
        .select_related("athlete", "category")
        .order_by("athlete__username", "-invited_at")
    )
    pending = (
        CoachAccess.objects.filter(
            coach=request.user,
            status=CoachAccess.Status.PENDING,
        )
        .select_related("athlete", "category")
        .order_by("-invited_at")
    )

    athletes_map: dict = {}
    for acc in accepted:
        uid = acc.athlete_id
        if uid not in athletes_map:
            athletes_map[uid] = {"athlete": acc.athlete, "accesses": []}
        athletes_map[uid]["accesses"].append(acc)

    return render(request, "dashboard/coach/dashboard.html", {
        "athletes":        list(athletes_map.values()),
        "pending_invites": pending,
    })


@_coach_required
def coach_athlete_library(request, athlete_id):
    """
    Тренер бачить бібліотеку категорій конкретного спортсмена
    (тільки ті до яких є прийнятий доступ).
    """
    athlete = get_object_or_404(User, id=athlete_id)

    accepted_accesses = CoachAccess.objects.filter(
        coach=request.user,
        athlete=athlete,
        status=CoachAccess.Status.ACCEPTED,
    ).select_related("category")

    has_full_access = accepted_accesses.filter(category__isnull=True).exists()

    if has_full_access:
        categories = (
            AttemptCategory.objects.filter(owner=athlete)
            .annotate(videos_count=Count("videos"))
            .order_by("-date", "place")
        )
    else:
        category_ids = accepted_accesses.exclude(
            category__isnull=True
        ).values_list("category_id", flat=True)
        categories = (
            AttemptCategory.objects.filter(id__in=category_ids)
            .annotate(videos_count=Count("videos"))
            .order_by("-date", "place")
        )

    return render(request, "dashboard/coach/athlete_library.html", {
        "athlete":    athlete,
        "categories": categories,
    })


@_coach_required
def coach_category_detail(request, pk: int):
    """
    Тренер переглядає конкретну категорію спортсмена:
    відео, коментарі, анотації, цілі.
    """
    category = get_object_or_404(AttemptCategory, pk=pk)

    if not _can_coach_access_category(request.user, category):
        return HttpResponseForbidden(_("Немає доступу до цієї категорії."))

    if request.method == "POST":
        if "add_goal" in request.POST:
            goal_form = SessionGoalForm(request.POST)
            if goal_form.is_valid():
                g = goal_form.save(commit=False)
                g.category = category
                g.author = request.user
                g.save()
            return redirect("coach_category_detail", pk=pk)

        if "add_comment" in request.POST:
            video_id = request.POST.get("video_id")
            comment_form = CoachCommentForm(request.POST)
            if comment_form.is_valid() and video_id:
                video_obj = get_object_or_404(
                    AttemptVideo, id=video_id, category=category
                )
                CoachVideoComment.objects.create(
                    video=video_obj,
                    coach=request.user,
                    text=comment_form.cleaned_data["text"],
                )
            return redirect("coach_category_detail", pk=pk)

        if "delete_comment" in request.POST:
            comment_id = request.POST.get("comment_id")
            CoachVideoComment.objects.filter(
                id=comment_id, coach=request.user
            ).delete()
            return redirect("coach_category_detail", pk=pk)

        if "delete_goal" in request.POST:
            goal_id = request.POST.get("goal_id")
            SessionGoal.objects.filter(
                id=goal_id, category=category, author=request.user
            ).delete()
            return redirect("coach_category_detail", pk=pk)

    videos = (
        AttemptVideo.objects.select_related("category")
        .prefetch_related("coach_comments__coach")
        .filter(category=category)
        .order_by("attempt_number")
    )
    goals        = category.goals.select_related("author").order_by("goal_type", "-created_at")
    goal_form    = SessionGoalForm()
    comment_form = CoachCommentForm()

    return render(request, "dashboard/coach/category_detail.html", {
        "category":     category,
        "videos":       videos,
        "goals":        goals,
        "goal_form":    goal_form,
        "comment_form": comment_form,
        "is_coach":     True,
    })