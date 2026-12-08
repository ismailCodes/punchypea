"""Token generation, hashing, issuance, lookup, and revocation for ApiKey.

Token shape::

    bb_studio_<random32>_<lookup8>
    \\_______/ \\_______/ \\_____/
     prefix     secret     lookup

The secret part is what gets HMAC-hashed at rest. The lookup part is an
indexed plaintext column that makes verification O(1) without revealing
the secret. Verification then constant-time-compares the recomputed HMAC
against the stored hash.

A 30-second in-process revocation cache piggy-backs on Django's cache
framework so the next request after a revocation sees 401 quickly
without paying a DB round-trip on every authenticated call.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass

from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.api_keys.models import ApiKey

TOKEN_PREFIX = "bb_studio_"
LOOKUP_LEN = 8
REVOCATION_CACHE_TTL = 30  # seconds


# ---------------------------------------------------------------------------
# HMAC pepper derivation
# ---------------------------------------------------------------------------


def _derive_hmac_pepper() -> bytes:
    """Derive a 256-bit HMAC pepper from SECRET_KEY via HKDF.

    Distinct ``info`` bytes from the field-encryption key derivation in
    ``apps.common.encryption`` so a compromise of one secret never reveals
    the other.
    """
    secret = settings.SECRET_KEY.encode("utf-8")
    salt = getattr(settings, "ENCRYPTION_KEY_SALT", None)
    if not salt:
        raise ValueError(
            "ENCRYPTION_KEY_SALT must be set for ApiKey HMAC peppering. "
            "Generate a random value and add it to your environment."
        )
    if isinstance(salt, str):
        salt = salt.encode("utf-8")
    return HKDF(
        algorithm=SHA256(),
        length=32,
        salt=salt,
        info=b"brightbean-api-key-hmac",
    ).derive(secret)


# ---------------------------------------------------------------------------
# Token format helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ParsedToken:
    """Result of splitting a raw bearer string into its three parts."""

    random_part: str
    lookup_prefix: str


def _hmac_hex(random_part: str) -> str:
    return hmac.new(
        _derive_hmac_pepper(),
        random_part.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _make_lookup(random_part: str) -> str:
    return hashlib.sha256(random_part.encode("utf-8")).hexdigest()[:LOOKUP_LEN]


def parse_token(raw: str) -> ParsedToken | None:
    """Split a raw bearer string into its parts, or None on malformed input.

    Strict: exact prefix match, exact part count, lookup length, and a
    plausible secret length. Anything else is treated as an unparseable
    token (caller turns this into 401).
    """
    if not isinstance(raw, str) or not raw.startswith(TOKEN_PREFIX):
        return None
    body = raw[len(TOKEN_PREFIX) :]
    # secrets.token_urlsafe() emits A-Z, a-z, 0-9, '-' and '_' — so the
    # secret itself may contain underscores. Split only on the LAST '_'
    # so the lookup suffix is always isolated correctly.
    parts = body.rsplit("_", 1)
    if len(parts) != 2:
        return None
    random_part, lookup = parts
    if len(lookup) != LOOKUP_LEN:
        return None
    # token_urlsafe(32) yields ~43 chars; allow a sensible range so a
    # future tweak to the entropy size doesn't break parsing.
    if not (32 <= len(random_part) <= 64):
        return None
    if _make_lookup(random_part) != lookup:
        # The lookup is content-addressed to the random part, so a
        # mismatch is a sure sign of tampering or a typo.
        return None
    return ParsedToken(random_part=random_part, lookup_prefix=lookup)


# ---------------------------------------------------------------------------
# Issuance & revocation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class IssuedKey:
    """Return value of ``issue_api_key`` — the only place plaintext exists."""

    api_key: ApiKey
    plaintext_token: str


def issue_api_key(
    *,
    workspace=None,
    workspaces=None,
    organization=None,
    scope_mode: str = ApiKey.ScopeMode.SINGLE_WORKSPACE,
    account_scope: str = ApiKey.AccountScope.ALLOWLIST,
    social_accounts=(),
    issued_by,
    name: str,
    permissions: list[str],
    expires_at=None,
) -> IssuedKey:
    """Create a new ``ApiKey`` and return the plaintext token alongside.

    The plaintext lives only in the returned ``IssuedKey``. Callers must
    surface it to the user once and never store it.

    Supports three workspace scoping modes:
      * ``single_workspace`` (legacy default): bound to ``workspace``.
      * ``selected_workspaces``: bound to an explicit list of ``workspaces`` in
        the same organization.
      * ``all_workspaces``: dynamically resolves to all non-archived workspaces
        in ``organization`` where ``issued_by`` holds a live membership.

    Supports two account scoping modes:
      * ``allowlist`` (default): explicit non-empty ``social_accounts`` M2M.
      * ``workspace_only``: permits 0 social accounts for workspace-data-only
        automation (Boards, Shot Inspiration, Ideas, Media, Calendar).
    """
    from django.db import transaction

    from apps.members.models import PERMISSION_KEYS, OrgMembership, WorkspaceMembership, has_org_permission

    if scope_mode not in ApiKey.ScopeMode.values:
        raise ValueError(f"Unsupported scope_mode: {scope_mode!r}")
    if account_scope not in ApiKey.AccountScope.values:
        raise ValueError(f"Unsupported account_scope: {account_scope!r}")

    scoped_workspaces: list = []
    if scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
        if workspace is None:
            raise ValueError("workspace is required when scope_mode='single_workspace'.")
        org = organization or workspace.organization
        if workspace.organization_id != org.id:
            raise ValueError("Workspace does not belong to the specified organization.")
        scoped_workspaces = [workspace]
    elif scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
        seen_ids: set = set()
        for ws in list(workspaces or []):
            if ws.id not in seen_ids:
                seen_ids.add(ws.id)
                scoped_workspaces.append(ws)
        if not scoped_workspaces:
            raise ValueError("Select at least one workspace for a selected_workspaces API key.")
        org = organization or scoped_workspaces[0].organization
        for ws in scoped_workspaces:
            if ws.organization_id != org.id:
                raise ValueError(f"Workspace {ws.id} does not belong to organization {org.id}.")
            if ws.is_archived:
                raise ValueError(f"Workspace {ws.name} is archived and cannot be allowlisted.")
        if workspace is not None and workspace.id not in seen_ids:
            raise ValueError("Default workspace must be one of the selected workspaces.")
    else:  # ALL_WORKSPACES
        org = organization or (workspace.organization if workspace is not None else None)
        if org is None:
            raise ValueError("organization is required when scope_mode='all_workspaces'.")
        if workspace is not None and workspace.organization_id != org.id:
            raise ValueError("Default workspace does not belong to the specified organization.")

    # Org-level manage_api_keys gate — must be checked before any
    # workspace-permission logic so a non-admin who happens to have rich
    # workspace perms still can't mint a key.
    org_membership = OrgMembership.objects.filter(user=issued_by, organization_id=org.id).first()
    if not has_org_permission(org_membership, "manage_api_keys"):
        raise ValueError(
            f"User {issued_by} lacks the org-level 'manage_api_keys' permission "
            f"for organization {org.id}; cannot issue API keys."
        )

    # Workspace membership & permission union check across scoped workspaces.
    if scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
        try:
            membership = WorkspaceMembership.objects.select_related("custom_role").get(
                user=issued_by,
                workspace=workspace,
            )
        except WorkspaceMembership.DoesNotExist as exc:
            raise ValueError(
                f"User {issued_by} has no membership in workspace {workspace}; cannot issue an API key on their behalf."
            ) from exc
        granter_perms = {k for k, v in membership.effective_permissions.items() if v}
        accessible_ws_ids = {workspace.id}
    elif scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
        memberships = list(
            WorkspaceMembership.objects.select_related("custom_role").filter(
                user=issued_by,
                workspace_id__in=[w.id for w in scoped_workspaces],
            )
        )
        by_ws = {m.workspace_id: m for m in memberships}
        for ws in scoped_workspaces:
            if ws.id not in by_ws:
                raise ValueError(
                    f"User {issued_by} has no membership in workspace {ws}; cannot issue an API key on their behalf."
                )
        granter_perms = set()
        for m in memberships:
            granter_perms |= {k for k, v in m.effective_permissions.items() if v}
        accessible_ws_ids = {w.id for w in scoped_workspaces}
    else:  # ALL_WORKSPACES
        memberships = list(
            WorkspaceMembership.objects.select_related("workspace", "custom_role").filter(
                user=issued_by,
                workspace__organization_id=org.id,
                workspace__is_archived=False,
            )
        )
        if not memberships:
            raise ValueError(
                f"User {issued_by} has no active workspace memberships in organization {org.id}; "
                "cannot issue an all-workspaces API key."
            )
        granter_perms = set()
        for m in memberships:
            granter_perms |= {k for k, v in m.effective_permissions.items() if v}
        accessible_ws_ids = {m.workspace_id for m in memberships}

    sa_list = list(social_accounts or [])
    if account_scope == ApiKey.AccountScope.ALLOWLIST:
        if not sa_list:
            raise ValueError("An API key must allowlist at least one connected account.")
        for sa in sa_list:
            if scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
                if sa.workspace_id != workspace.id:
                    raise ValueError(f"SocialAccount {sa.id} does not belong to workspace {workspace.id}.")
            elif sa.workspace_id not in accessible_ws_ids:
                raise ValueError(f"SocialAccount {sa.id} does not belong to an accessible workspace in scope.")
    elif sa_list:
        raise ValueError("Cannot attach social accounts to a workspace_only API key.")

    requested = set(permissions or [])
    unknown = requested - set(PERMISSION_KEYS)
    if unknown:
        raise ValueError(f"Unknown permission key(s): {sorted(unknown)}")
    ungrantable = requested - granter_perms
    if ungrantable:
        raise ValueError(f"Issuer cannot grant permissions they don't hold: {sorted(ungrantable)}")

    random_part = secrets.token_urlsafe(32)
    lookup = _make_lookup(random_part)
    token_hash = _hmac_hex(random_part)
    plaintext = f"{TOKEN_PREFIX}{random_part}_{lookup}"

    with transaction.atomic():
        api_key = ApiKey.objects.create(
            organization=org,
            workspace=workspace if scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE else workspace,
            scope_mode=scope_mode,
            account_scope=account_scope,
            issued_by=issued_by,
            name=name,
            lookup_prefix=lookup,
            token_hash=token_hash,
            permissions=sorted(requested),
            expires_at=expires_at,
        )
        if scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
            api_key.workspaces.set(scoped_workspaces)
        if sa_list:
            api_key.social_accounts.set(sa_list)
    return IssuedKey(api_key=api_key, plaintext_token=plaintext)


def update_api_key(
    api_key: ApiKey,
    *,
    editor,
    permissions: list[str],
    social_accounts,
    expires_at=None,
    scope_mode: str | None = None,
    workspaces=None,
    account_scope: str | None = None,
) -> ApiKey:
    """Edit an existing key's scope, permissions, account allowlist, and expiry in place."""
    from django.db import transaction

    from apps.members.models import (
        PERMISSION_KEYS,
        OrgMembership,
        WorkspaceMembership,
        has_org_permission,
    )

    org_id = api_key.organization_id or (api_key.workspace.organization_id if api_key.workspace else None)
    if org_id is None:
        raise ValueError("API key is missing an organization.")

    new_scope_mode = scope_mode or api_key.scope_mode
    new_account_scope = account_scope or api_key.account_scope
    if new_scope_mode not in ApiKey.ScopeMode.values:
        raise ValueError(f"Unsupported scope_mode: {new_scope_mode!r}")
    if new_account_scope not in ApiKey.AccountScope.values:
        raise ValueError(f"Unsupported account_scope: {new_account_scope!r}")

    # Org-level gate first — same ordering as issue_api_key, so a non-admin
    # with rich workspace perms still can't edit a key.
    org_membership = OrgMembership.objects.filter(user=editor, organization_id=org_id).first()
    if not has_org_permission(org_membership, "manage_api_keys"):
        raise ValueError(
            f"User {editor} lacks the org-level 'manage_api_keys' permission "
            f"for organization {org_id}; cannot edit API keys."
        )

    scoped_workspaces: list = []
    if new_scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
        workspace = api_key.workspace
        if workspace is None:
            raise ValueError("Cannot switch a multi-workspace key without a bound workspace to single_workspace.")
        try:
            membership = WorkspaceMembership.objects.select_related("custom_role").get(user=editor, workspace=workspace)
        except WorkspaceMembership.DoesNotExist as exc:
            raise ValueError(
                f"User {editor} has no membership in workspace {workspace}; cannot edit an API key there."
            ) from exc
        memberships = [membership]
        accessible_ws_ids = {workspace.id}
    elif new_scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
        raw_ws = list(workspaces) if workspaces is not None else list(api_key.workspaces.filter(is_archived=False))
        seen_ids: set = set()
        for ws in raw_ws:
            if ws.id not in seen_ids:
                seen_ids.add(ws.id)
                scoped_workspaces.append(ws)
        if not scoped_workspaces:
            raise ValueError("Select at least one workspace for a selected_workspaces API key.")
        for ws in scoped_workspaces:
            if ws.organization_id != org_id:
                raise ValueError(f"Workspace {ws.id} does not belong to organization {org_id}.")
            if ws.is_archived:
                raise ValueError(f"Workspace {ws.name} is archived.")
        memberships = list(
            WorkspaceMembership.objects.select_related("custom_role").filter(
                user=editor,
                workspace_id__in=seen_ids,
            )
        )
        by_ws = {m.workspace_id: m for m in memberships}
        for ws in scoped_workspaces:
            if ws.id not in by_ws:
                raise ValueError(f"User {editor} has no membership in workspace {ws}; cannot edit an API key there.")
        accessible_ws_ids = seen_ids
    else:  # ALL_WORKSPACES
        memberships = list(
            WorkspaceMembership.objects.select_related("workspace", "custom_role").filter(
                user=editor,
                workspace__organization_id=org_id,
                workspace__is_archived=False,
            )
        )
        if not memberships:
            raise ValueError(
                f"User {editor} has no active workspace memberships in organization {org_id}; cannot edit API key."
            )
        accessible_ws_ids = {m.workspace_id for m in memberships}

    sa_list = list(social_accounts or [])
    if new_account_scope == ApiKey.AccountScope.ALLOWLIST:
        if not sa_list:
            raise ValueError("An API key must allowlist at least one connected account.")
        for sa in sa_list:
            if new_scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
                assert api_key.workspace_id is not None
                if sa.workspace_id != api_key.workspace_id:
                    raise ValueError(f"SocialAccount {sa.id} does not belong to workspace {api_key.workspace_id}.")
            elif sa.workspace_id not in accessible_ws_ids:
                raise ValueError(f"SocialAccount {sa.id} does not belong to an accessible workspace in scope.")
    elif sa_list:
        raise ValueError("Cannot attach social accounts to a workspace_only API key.")

    # Permissions: flip only within the editor's grantable set; preserve the rest.
    editor_grantable: set[str] = set()
    for m in memberships:
        editor_grantable |= {k for k, v in m.effective_permissions.items() if v and k in PERMISSION_KEYS}
    current = set(api_key.permissions or [])
    new_permissions = (set(permissions or []) & editor_grantable) | (current - editor_grantable)

    with transaction.atomic():
        api_key.scope_mode = new_scope_mode
        api_key.account_scope = new_account_scope
        api_key.permissions = sorted(new_permissions)
        api_key.expires_at = expires_at
        if new_scope_mode == ApiKey.ScopeMode.ALL_WORKSPACES:
            api_key.workspace = None
        api_key.save(update_fields=["scope_mode", "account_scope", "workspace", "permissions", "expires_at"])
        if new_scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
            api_key.workspaces.set(scoped_workspaces)
        else:
            api_key.workspaces.clear()
        api_key.social_accounts.set(sa_list)
    invalidate_api_key_cache(api_key)
    return api_key


def revoke_api_key(api_key: ApiKey) -> None:
    """Mark a key revoked and bust the in-process cache.

    Worst-case revocation propagation after this returns is bounded by
    ``REVOCATION_CACHE_TTL`` (30s) — any cache hit on another worker that
    happened to land before this call will still see the key as active
    until that worker's cache entry expires. Acceptable for v1.
    """
    if api_key.revoked_at is None:
        api_key.revoked_at = timezone.now()
        api_key.save(update_fields=["revoked_at"])
    invalidate_api_key_cache(api_key)


def invalidate_api_key_cache(api_key: ApiKey) -> None:
    """Bust the cached ``ApiKey`` row immediately.

    Used by:
      * ``revoke_api_key`` (manual revocation)
      * The ``m2m_changed`` signal on ``ApiKey.social_accounts`` so an
        admin who removes an allowlisted account via the Django admin
        sees that change reflected at the very next API request, not 30s
        later. Without this, the pickled prefetch cache inside
        ``verify_token``'s cached row keeps serving the pre-removal
        allowlist for ``REVOCATION_CACHE_TTL`` seconds, allowing the
        agent to continue targeting an account the admin just removed.
      * The ``post_save`` signal when ``permissions`` or ``expires_at``
        changes — same reasoning, applied to the permissions intersection
        and expiry check.
    """
    cache.delete(_active_cache_key(api_key.lookup_prefix))


# ---------------------------------------------------------------------------
# Verification (read path) — hot path; gets called on every API request.
# ---------------------------------------------------------------------------


def _active_cache_key(lookup_prefix: str) -> str:
    return f"apikey:active:{lookup_prefix}"


def verify_token(raw: str) -> ApiKey | None:
    """Resolve a raw bearer string to an active ``ApiKey``, or None.

    Returns None for: malformed token, unknown prefix, hash mismatch,
    revoked key, expired key, **issuer no longer a member of the key's
    workspace** (or issuer deleted). The caller turns None into 401.

    Constant-time compare on the hash defends against timing oracles on
    the secret part.
    """
    parsed = parse_token(raw)
    if parsed is None:
        return None

    # Cache miss-or-hit on the *active row*. A short TTL keeps stale
    # revocations from lingering more than ``REVOCATION_CACHE_TTL`` seconds.
    cache_key = _active_cache_key(parsed.lookup_prefix)
    api_key = cache.get(cache_key)
    if api_key is None:
        try:
            api_key = (
                ApiKey.objects.select_related("organization", "workspace", "issued_by")
                .prefetch_related("social_accounts", "workspaces")
                .get(lookup_prefix=parsed.lookup_prefix)
            )
        except ApiKey.DoesNotExist:
            return None
        # Only cache active rows — revocations should not be paper-tigered
        # by a stale "active" entry.
        if api_key.is_active:
            cache.set(cache_key, api_key, REVOCATION_CACHE_TTL)

    if not api_key.is_active:
        # Re-check (DB-fresh row may have been revoked since cache write)
        cache.delete(cache_key)
        return None

    expected_hash = _hmac_hex(parsed.random_part)
    if not hmac.compare_digest(expected_hash, api_key.token_hash):
        return None

    # Defense in depth: even an unrevoked, unexpired key must die if the
    # issuer was offboarded, deleted, or moved out of the workspace.
    # The model docstring promises this; the model property alone can't
    # express it without a DB hit, so we enforce it here on the auth path.
    # Indexed (user_id, workspace_id) lookup → single cheap query, run on
    # every authentication so a freshly offboarded user's key dies on the
    # very next call regardless of REVOCATION_CACHE_TTL.
    if not _issuer_still_authorized(api_key):
        cache.delete(cache_key)
        return None

    return api_key


def _issuer_still_authorized(api_key: ApiKey) -> bool:
    """True iff ``api_key.issued_by`` still belongs to the org and holds at least
    one live ``WorkspaceMembership`` inside the key's workspace scope.

    Returns False when the issuer was deleted (FK set to NULL by
    ``on_delete=SET_NULL``), removed from the organization, or removed from
    every workspace this key can reach.
    """
    from apps.members.models import OrgMembership, WorkspaceMembership

    if api_key.issued_by_id is None:
        return False

    org_id = api_key.organization_id or (api_key.workspace.organization_id if api_key.workspace else None)
    if org_id is None:
        return False
    if not OrgMembership.objects.filter(user_id=api_key.issued_by_id, organization_id=org_id).exists():
        return False

    if api_key.scope_mode == ApiKey.ScopeMode.SINGLE_WORKSPACE:
        if api_key.workspace_id is None:
            return False
        return WorkspaceMembership.objects.filter(
            user_id=api_key.issued_by_id,
            workspace_id=api_key.workspace_id,
        ).exists()

    if api_key.scope_mode == ApiKey.ScopeMode.SELECTED_WORKSPACES:
        ws_ids = [w.id for w in api_key.workspaces.all() if not w.is_archived and w.organization_id == org_id]
        if not ws_ids:
            return False
        return WorkspaceMembership.objects.filter(
            user_id=api_key.issued_by_id,
            workspace_id__in=ws_ids,
        ).exists()

    # ALL_WORKSPACES
    return WorkspaceMembership.objects.filter(
        user_id=api_key.issued_by_id,
        workspace__organization_id=org_id,
        workspace__is_archived=False,
    ).exists()


# ---------------------------------------------------------------------------
# Debounced last_used update — fired from the auth layer post-verification.
# ---------------------------------------------------------------------------


_LAST_USED_DEBOUNCE_SECONDS = 60


def _last_touched_cache_key(api_key_pk) -> str:
    return f"apikey:last_touched:{api_key_pk}"


def touch_last_used(api_key: ApiKey, *, ip: str | None) -> None:
    """Update ``last_used_at`` / ``last_used_ip`` at most once per 60s.

    Uses a raw ``UPDATE`` (no signals, no full save).

    The debounce is **cache-keyed**, not state-keyed: we previously gated
    on ``api_key.last_used_at`` but ``verify_token`` caches the row for
    ``REVOCATION_CACHE_TTL`` seconds, so the in-memory ``last_used_at``
    is frozen at cache-set time. Every subsequent request would have seen
    the stale value and re-issued the UPDATE, defeating the debounce
    under active use. The cache key (`apikey:last_touched:<pk>`) sidesteps
    that problem and works correctly across workers, since the cache is
    shared.
    """
    debounce_key = _last_touched_cache_key(api_key.pk)
    # `add` is an atomic set-if-not-exists — only the first caller in the
    # window wins the right to do the UPDATE; everyone else short-circuits.
    if not cache.add(debounce_key, "1", _LAST_USED_DEBOUNCE_SECONDS):
        return
    now = timezone.now()
    ApiKey.objects.filter(pk=api_key.pk).update(last_used_at=now, last_used_ip=ip)
