"""context_threads through Supabase REST (service role)."""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone

import httpx

logger = logging.getLogger(__name__)


def _rest() -> tuple[str, dict]:
    url = (os.getenv("SUPABASE_URL") or "http://localhost:54321").rstrip("/") + "/rest/v1"
    key = os.getenv("SUPABASE_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY") or ""
    return url, {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}


#: contexts idle longer than this are not candidates; the newest SCAN are read and narrowed
DORMANT_DAYS = float(os.getenv("ROUTER_DORMANT_DAYS", "30"))
SCAN = int(os.getenv("ROUTER_SCAN", "200"))


async def recent(tenant_id: str, user_id: str, limit: int = SCAN) -> list[dict]:
    url, h = _rest()
    since = (datetime.now(timezone.utc) - timedelta(days=DORMANT_DAYS)).isoformat()
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"{url}/context_threads", headers=h, params={
                "tenant_id": f"eq.{tenant_id}", "user_id": f"eq.{user_id}", "updated_at": f"gte.{since}",
                "select": "conversation_id,title,summary,gist,kind,updated_at",
                "order": "updated_at.desc", "limit": str(limit)})
            r.raise_for_status()
            return r.json()
    except Exception as exc:  # noqa: BLE001 - no history means "no candidates", not an outage
        logger.warning("context_threads read failed: %s", exc)
        return []


async def search(tenant_id: str, user_id: str, terms: list[str], limit: int = 30) -> list[dict]:
    """Non-dormant contexts naming any of ``terms``, however old: the newest SCAN rows alone
    would miss a context that is three weeks and hundreds of chats back."""
    if not terms:
        return []
    url, h = _rest()
    since = (datetime.now(timezone.utc) - timedelta(days=DORMANT_DAYS)).isoformat()
    safe = [t.replace(",", "").replace("(", "").replace(")", "").replace("*", "") for t in terms]
    cond = ",".join(f"{col}.ilike.*{t}*" for t in safe if t for col in ("title", "gist"))
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"{url}/context_threads", headers=h, params={
                "tenant_id": f"eq.{tenant_id}", "user_id": f"eq.{user_id}", "updated_at": f"gte.{since}",
                "or": f"({cond})", "select": "conversation_id,title,summary,gist,kind,updated_at",
                "order": "updated_at.desc", "limit": str(limit)})
            r.raise_for_status()
            return r.json()
    except Exception as exc:  # noqa: BLE001
        logger.warning("context_threads search failed: %s", exc)
        return []


async def row_of(tenant_id: str, user_id: str, conversation_id: str) -> dict | None:
    """The row of that conversation as it is now ({title, summary, gist, kind}), or None (no row, or it could not be read)."""
    url, h = _rest()
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"{url}/context_threads", headers=h, params={
                "tenant_id": f"eq.{tenant_id}", "user_id": f"eq.{user_id}", "conversation_id": f"eq.{conversation_id}",
                "select": "title,summary,gist,kind", "limit": "1"})
            r.raise_for_status()
            rows = r.json()
            return rows[0] if rows else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("context_threads row read failed: %s", exc)
        return None


async def touch(tenant_id: str, user_id: str, conversation_id: str, *, title: str, summary: str, gist: str = "",
                kind: str = "conversation", turns: int = 1) -> bool | None:
    """Record a turn of the conversation: its summary, gist, kind and activity time. ``title`` is used only when the row is
    created here: an existing row keeps the title it has (a model's title written after the row was created, or a title
    a person or another writer changed, is never put back to what an earlier read saw). True when the row was created,
    False when an existing row was updated, None when the write failed."""
    url, h = _rest()
    key = {"tenant_id": f"eq.{tenant_id}", "user_id": f"eq.{user_id}", "conversation_id": f"eq.{conversation_id}"}
    turn = {"summary": summary[:600], "gist": gist[:200], "kind": kind, "turns": turns, "updated_at": "now()"}
    row = {"tenant_id": tenant_id, "user_id": user_id, "conversation_id": conversation_id, "title": title[:120], **turn}
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            async def update() -> bool:
                r = await c.patch(f"{url}/context_threads", headers={**h, "Prefer": "return=representation"},
                                  params={**key, "select": "conversation_id"}, json=turn)
                r.raise_for_status()
                return bool(r.json())
            if await update():
                return False
            r = await c.post(f"{url}/context_threads", headers={**h, "Prefer": "resolution=ignore-duplicates,return=representation"},
                             params={"on_conflict": "tenant_id,user_id,conversation_id", "select": "conversation_id"}, json=row)
            r.raise_for_status()
            if r.json():
                return True
            # another writer created the row in between: this turn updates it like any existing row
            await update()
            return False
    except Exception as exc:  # noqa: BLE001
        logger.warning("context_threads write failed: %s", exc)
        return None


async def retitle(tenant_id: str, user_id: str, conversation_id: str, title: str, *, only_if: str) -> bool:
    """Give the conversation ``title`` while its title is still ``only_if`` (the first line the router wrote when it created
    the row): a title changed meanwhile — by a person or another writer — is kept. Its activity time is not touched.
    True when the row was changed."""
    url, h = _rest()
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.patch(f"{url}/context_threads", headers={**h, "Prefer": "return=representation"}, params={
                "tenant_id": f"eq.{tenant_id}", "user_id": f"eq.{user_id}", "conversation_id": f"eq.{conversation_id}",
                "title": f"eq.{only_if[:120]}", "select": "conversation_id"}, json={"title": title[:120]})
            r.raise_for_status()
            return bool(r.json())
    except Exception as exc:  # noqa: BLE001 - the first line stays
        logger.warning("context_threads retitle failed: %s", exc)
        return False
