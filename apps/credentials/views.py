"""Views for organization-level External Integrations (/organizations/integrations/)."""

from __future__ import annotations

import functools
from typing import Any
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from apps.credentials.integrations_registry import (
    IntegrationSpec,
    derive_integration_is_configured,
    get_integration_spec,
    list_integration_specs,
    mask_integration_credentials,
    resolve_integration_status,
)
from apps.credentials.models import ExternalIntegration
from apps.credentials.services import test_integration_connection
from apps.members.models import has_org_permission


def _require_manage_integrations(view_func):
    """Gate external integration management on the ``manage_integrations`` org permission."""

    @functools.wraps(view_func)
    def _wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        org_membership = getattr(request, "org_membership", None)
        if not has_org_permission(org_membership, "manage_integrations") or not getattr(request, "org", None):
            raise PermissionDenied("You need organization admin permissions to manage integrations.")
        return view_func(request, *args, **kwargs)

    return login_required(_wrapped)


def _safe_next_url(request: HttpRequest, raw_next: str) -> str:
    candidate = (raw_next or "").strip()
    if not candidate:
        return ""
    if url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return candidate
    return ""


def _build_card_context(
    org: Any,
    spec: IntegrationSpec,
    *,
    highlight: str = "",
    next_url: str = "",
    form_error: str = "",
    transient_notice: str = "",
    env_test_result: tuple[bool, str] | None = None,
) -> dict[str, Any]:
    status = resolve_integration_status(org, spec.slug)
    db_row = ExternalIntegration.objects.filter(organization=org, provider=spec.slug).first()
    masked = (
        mask_integration_credentials(spec.slug, status["credentials"])
        if status["configured"] and status["credentials"]
        else {}
    )
    current_values = status["credentials"] or {}

    fields_ctx = []
    for f in spec.fields:
        val = "" if f.secret else str(current_values.get(f.name) or f.default or "")
        fields_ctx.append(
            {
                "spec": f,
                "value": val,
                "masked_value": masked.get(f.name, ""),
                "has_saved": bool(current_values.get(f.name)),
            }
        )

    test_ok: bool | None
    if env_test_result is not None:
        test_ok, test_message = env_test_result
        tested_at = timezone.now()
    elif db_row is not None and db_row.tested_at is not None:
        test_ok = db_row.test_ok
        test_message = db_row.test_message
        tested_at = db_row.tested_at
    else:
        test_ok = None
        test_message = ""
        tested_at = None

    return {
        "spec": spec,
        "configured": status["configured"],
        "source": status["source"],  # "env" | "ui" | None
        "has_db_row": db_row is not None,
        "masked_credentials": masked,
        "fields": fields_ctx,
        "highlighted": highlight == spec.slug,
        "next_url": next_url,
        "form_error": form_error,
        "transient_notice": transient_notice,
        "test_ok": test_ok,
        "test_message": test_message,
        "tested_at": tested_at,
    }


def _redirect_to_list(highlight: str = "", next_url: str = "") -> HttpResponse:
    base = reverse("credentials:integrations_list")
    params = {}
    if highlight:
        params["highlight"] = highlight
    if next_url:
        params["next"] = next_url
    return redirect(f"{base}?{urlencode(params)}" if params else base)


@require_GET
@_require_manage_integrations
def integrations_list(request: HttpRequest) -> HttpResponse:
    """List org-level external integrations with status, masked values, and actions."""
    org = getattr(request, "org", None)
    highlight = request.GET.get("highlight", "").strip().lower()
    next_url = _safe_next_url(request, request.GET.get("next", ""))
    cards = [
        _build_card_context(org, spec, highlight=highlight, next_url=next_url) for spec in list_integration_specs()
    ]
    return render(
        request,
        "credentials/integrations.html",
        {
            "organization": org,
            "settings_active": "integrations",
            "cards": cards,
            "highlight": highlight,
            "back_url": next_url,
        },
    )


@require_POST
@_require_manage_integrations
def integration_save(request: HttpRequest, provider: str) -> HttpResponse:
    """Create or update an org-level ExternalIntegration row."""
    spec = get_integration_spec(provider)
    if spec is None:
        raise Http404("Unknown integration provider.")

    org = getattr(request, "org", None)
    next_url = _safe_next_url(request, request.POST.get("next", ""))
    existing = ExternalIntegration.objects.filter(organization=org, provider=spec.slug).first()
    existing_creds = dict(existing.credentials or {}) if existing else {}

    new_creds: dict[str, str] = {}
    for field_spec in spec.fields:
        posted = request.POST.get(f"field_{field_spec.name}", "").strip()
        if not posted and field_spec.secret and existing_creds.get(field_spec.name):
            posted = str(existing_creds[field_spec.name])
        if posted:
            new_creds[field_spec.name] = posted

    if not derive_integration_is_configured(spec.slug, new_creds):
        err = f"Please complete all required fields for {spec.name}."
        if request.headers.get("HX-Request"):
            card = _build_card_context(org, spec, highlight=spec.slug, next_url=next_url, form_error=err)
            return render(request, "credentials/_integration_card.html", {"card": card}, status=400)
        messages.error(request, err)
        return _redirect_to_list(highlight=spec.slug, next_url=next_url)

    row, _ = ExternalIntegration.objects.get_or_create(organization=org, provider=spec.slug)
    row.credentials = new_creds
    row.tested_at = None
    row.test_ok = None
    row.test_message = ""
    row.save()

    notice = f"{spec.name} saved."
    if request.headers.get("HX-Request"):
        card = _build_card_context(org, spec, highlight=spec.slug, next_url=next_url, transient_notice=notice)
        return render(request, "credentials/_integration_card.html", {"card": card})

    messages.success(request, notice)
    return _redirect_to_list(highlight=spec.slug, next_url=next_url)


@require_POST
@_require_manage_integrations
def integration_remove(request: HttpRequest, provider: str) -> HttpResponse:
    """Delete an org-level ExternalIntegration row."""
    spec = get_integration_spec(provider)
    if spec is None:
        raise Http404("Unknown integration provider.")

    org = getattr(request, "org", None)
    next_url = _safe_next_url(request, request.POST.get("next", ""))
    ExternalIntegration.objects.filter(organization=org, provider=spec.slug).delete()

    notice = f"{spec.name} credentials removed."
    if request.headers.get("HX-Request"):
        card = _build_card_context(org, spec, highlight=spec.slug, next_url=next_url, transient_notice=notice)
        return render(request, "credentials/_integration_card.html", {"card": card})

    messages.success(request, notice)
    return _redirect_to_list(highlight=spec.slug, next_url=next_url)


@require_POST
@_require_manage_integrations
def integration_test(request: HttpRequest, provider: str) -> HttpResponse:
    """Test the resolved credentials for an external integration."""
    spec = get_integration_spec(provider)
    if spec is None:
        raise Http404("Unknown integration provider.")

    org = getattr(request, "org", None)
    next_url = _safe_next_url(request, request.POST.get("next", ""))
    status = resolve_integration_status(org, spec.slug)
    if not status["configured"] or not status["credentials"]:
        err = f"Configure {spec.name} before testing the connection."
        if request.headers.get("HX-Request"):
            card = _build_card_context(org, spec, highlight=spec.slug, next_url=next_url, form_error=err)
            return render(request, "credentials/_integration_card.html", {"card": card})
        messages.error(request, err)
        return _redirect_to_list(highlight=spec.slug, next_url=next_url)

    ok, msg = test_integration_connection(spec.slug, status["credentials"])
    db_row = status.get("integration")
    env_result: tuple[bool, str] | None = None
    if db_row is not None:
        db_row.tested_at = timezone.now()
        db_row.test_ok = ok
        db_row.test_message = msg
        db_row.save(update_fields=["tested_at", "test_ok", "test_message", "updated_at"])
    else:
        env_result = (ok, msg)

    if request.headers.get("HX-Request"):
        card = _build_card_context(
            org,
            spec,
            highlight=spec.slug,
            next_url=next_url,
            env_test_result=env_result,
        )
        return render(request, "credentials/_integration_card.html", {"card": card})

    if ok:
        messages.success(request, msg)
    else:
        messages.error(request, msg)
    return _redirect_to_list(highlight=spec.slug, next_url=next_url)
