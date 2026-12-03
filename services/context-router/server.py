"""context-router: decides which conversation a chat message belongs to, in front of the agents.

  POST /decide       generic typed decision (judge → logprob → json), for any service
  POST /route        which conversation a message belongs to (no forwarding)
  POST /chat/stream  route, then forward the chat request to the agent and stream its answer
                     back unchanged, after one leading ``metadata`` event carrying the routing
  GET  /router/health
  *    anything else   passed through to the default agent unchanged

The agents themselves are untouched: they receive an ordinary chat request whose
``conversation_id`` the router chose. A conversation the router records for the first time is
titled once by a model from its first message (router/title.py), off the routing path.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os

import httpx
import uvicorn
from dotenv import load_dotenv
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("context-router")

from decide import Option, from_env  # noqa: E402
from router import route  # noqa: E402
from router import store  # noqa: E402
from router.select import gist_of  # noqa: E402
from router.title import first_line, ready  # noqa: E402
from router.title import from_env as titler_from_env  # noqa: E402

decider = from_env()
#: a new conversation's title, by its own model (TITLE_LLM_*), so changing the routing model does not change it
titler = titler_from_env()
THRESHOLD = float(os.getenv("ROUTER_THRESHOLD", "0.55"))
#: agent type → its chat endpoint; a request may name one in metadata.agent
TARGETS = json.loads(os.getenv("ROUTER_TARGETS") or json.dumps({
    "deepagents": "http://localhost:8888/chat/stream",
    "cliagents": "http://localhost:8890/chat/stream",
}))
DEFAULT_TARGET = os.getenv("ROUTER_DEFAULT_TARGET", "deepagents")
#: Routing is opt-in per request (metadata.auto_route): a client whose rooms are already fixed
#: conversations (process-gpt chat rooms) must not have them switched underneath it.
AUTO_ROUTE_DEFAULT = os.getenv("ROUTER_AUTO_ROUTE_DEFAULT", "false").lower() == "true"


#: request headers that belong to this hop, not to the agent's
_HOP = ("host", "content-length", "connection", "transfer-encoding", "keep-alive", "upgrade")


def _forwarded(request: Request, *drop: str) -> dict:
    skip = _HOP + tuple(d.lower() for d in drop)
    return {k: v for k, v in request.headers.items() if k.lower() not in skip}


async def decide_ep(request: Request):
    b = await request.json()
    opts = [Option(str(o["key"]), str(o.get("label", o["key"])), str(o.get("hint", ""))) for o in b.get("options", [])]
    d = await decider.decide(b.get("state", ""), b.get("question", ""), opts)
    return JSONResponse(d.as_dict())


async def route_ep(request: Request):
    b = await request.json()
    md = b.get("metadata") or {}
    r = await route(decider, message=b.get("message", ""), tenant_id=b.get("tenant_id", ""), user_id=b.get("user_uid") or b.get("user_id", ""),
                    current=b.get("conversation_id"), client_contexts=md.get("contexts"), threshold=THRESHOLD)
    return JSONResponse(r.as_dict())


async def chat_ep(request: Request):
    b = await request.json()
    md = dict(b.get("metadata") or {})
    tenant, user = b.get("tenant_id", ""), b.get("user_uid") or b.get("user_id", "")
    # the client may decorate the agent prompt; route on what the user actually said
    message = md.get("route_text") or b.get("message") or b.get("text") or ""
    routing = None
    current = b.get("conversation_id")
    #: the title of a new conversation, asked for once the routing is decided and while the agent answers (never awaited
    #: before the answer: the row gets it at the end if it is ready, or a moment after the response otherwise)
    titling: asyncio.Task | None = None
    if md.get("auto_route", AUTO_ROUTE_DEFAULT) and message:
        r = await route(decider, message=message, tenant_id=tenant, user_id=user, current=current,
                        client_contexts=md.get("contexts"), threshold=THRESHOLD)
        b["conversation_id"] = r.conversation_id
        routing = r.as_dict()
        logger.info("routed → %s (%s, %s %.2f)", r.conversation_id[:12], r.action, r.decision.get("strategy"), r.decision.get("confidence", 0))
        # only a conversation of its own: a "new" answer can also keep the conversation the person is in (no candidates),
        # which may have a row and a title already — that one is asked about once its row turns out to be new
        if r.action == "new" and r.conversation_id != current and tenant and user:
            titling = titler.start(message, md.get("language") or "")
    target = TARGETS.get(md.get("agent") or DEFAULT_TARGET, TARGETS[DEFAULT_TARGET])
    # the agent gets what the client sent it (the tenant, a person's own model key...), as if called directly
    headers = {**_forwarded(request, "content-type", "accept-encoding"), "Content-Type": "application/json"}
    client = httpx.AsyncClient(timeout=None)
    try:
        up = await client.send(client.build_request("POST", target, headers=headers, json=b), stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        if titling:
            titling.cancel()
        logger.warning("agent %s unreachable: %s", target, exc)
        return JSONResponse({"error": "agent unreachable"}, status_code=503)
    # a refusal (401, 429, 5xx...) keeps its status, so the client handles it as from the agent itself
    if up.status_code >= 400:
        body = await up.aread()
        await up.aclose()
        await client.aclose()
        if titling:
            titling.cancel()
        return Response(body, status_code=up.status_code, media_type=up.headers.get("content-type"))
    #: a title still being written when the row was recorded: (its task, the first line the row was given meanwhile)
    late: dict = {}

    async def stream():
        answer, buf = "", ""
        ended = False
        try:
            if routing:
                yield f"event: metadata\ndata: {json.dumps({'conversation_id': b['conversation_id'], 'routing': routing}, ensure_ascii=False)}\n\n".encode()
            async for chunk in up.aiter_bytes():
                yield chunk
                buf += chunk.decode("utf-8", "ignore")
                *lines, buf = buf.split("\n")
                for line in lines:
                    if line.startswith("data:"):
                        try:
                            j = json.loads(line[5:])
                        except Exception:  # noqa: BLE001
                            continue
                        if j.get("type") in ("token", "text") and j.get("content"):
                            answer += j["content"]
                        elif j.get("type") == "done" and j.get("content"):
                            answer = j["content"]
            ended = True
        finally:
            await up.aclose()
            await client.aclose()
            # the answer broke off or the client went away: no row is recorded, so no title is wanted
            if not ended and titling:
                titling.cancel()
        if routing and tenant and user:
            prev = routing.get("context") or {}
            # An unsure message stays in the conversation the user is in ("stay"); when that conversation was not among the
            # candidates the routing carries no context — the row it already has is the previous context, whole (title, summary,
            # gist, kind), never this message's first line as a new title (Process GPT Lite 2026-11-27: a conversation was renamed
            # to the follow-up 「…로 해서 보내」, and the next answer's label read as if it answered that message again).
            if not prev and routing.get("action") == "stay":
                prev = await store.row_of(tenant, user, b["conversation_id"]) or {}
            # (the title is used only if this turn creates the row: an existing row keeps its own — router/store.py touch)
            named = prev.get("title")
            made = None if named else ready(titling)
            title = named or made or first_line(message)
            summary = f"최근 요청: {message.strip()[:200]}\n최근 답: {answer.strip()[:300]}"
            # the request being replaced survives as keywords in the gist
            gist = gist_of(prev.get("gist") or "", prev.get("summary") or "")
            created = await store.touch(tenant, user, b["conversation_id"], title=title, summary=summary, gist=gist,
                                        kind=prev.get("kind") or "conversation")
            if created is True and not named and not made:
                # this turn created the row with the first line: the model's title replaces it once it comes (a "stay" in a
                # conversation that had no row yet is titled here, from the same message)
                task = titling or titler.start(message, md.get("language") or "")
                if task:
                    late.update(task=task, first=title)
            if titling and late.get("task") is not titling:
                # the row was there already (or could not be written): its title stays, and none is asked for
                titling.cancel()

    async def title_late():
        """After the response: the title that was not ready when the row was recorded replaces its first line — unless the
        title has changed since (bounded by TITLE_LLM_TIMEOUT)."""
        if not late:
            return
        await asyncio.wait({late["task"]})
        made = ready(late["task"])
        if made and made != late["first"]:
            await store.retitle(tenant, user, b["conversation_id"], made, only_if=late["first"])

    return StreamingResponse(stream(), media_type="text/event-stream", background=BackgroundTask(title_late))


async def passthrough(request: Request):
    """Everything else goes to the default agent unchanged, so the gateway can point the agent's
    route at the router (attach, skills, files... keep working)."""
    base = TARGETS[DEFAULT_TARGET].rsplit("/chat/stream", 1)[0]
    url = f"{base}/{request.path_params['path']}"
    if request.url.query:
        url += f"?{request.url.query}"
    headers = _forwarded(request)
    body = await request.body()
    client = httpx.AsyncClient(timeout=None)
    up = await client.send(client.build_request(request.method, url, headers=headers, content=body), stream=True)

    async def relay():
        try:
            async for chunk in up.aiter_raw():
                yield chunk
        finally:
            await up.aclose()
            await client.aclose()
    keep = {k: v for k, v in up.headers.items() if k.lower() not in ("content-length", "transfer-encoding", "content-encoding", "connection")}
    return StreamingResponse(relay(), status_code=up.status_code, headers=keep)


async def health(_):
    return JSONResponse({"status": "ok", "strategies": [s.name for s in decider.strategies], "targets": list(TARGETS)})


app = Starlette(routes=[
    Route("/decide", decide_ep, methods=["POST"]),
    Route("/route", route_ep, methods=["POST"]),
    Route("/chat/stream", chat_ep, methods=["POST"]),
    Route("/router/health", health),
    Route("/{path:path}", passthrough, methods=["GET", "POST", "PUT", "PATCH", "DELETE"]),
])

if __name__ == "__main__":
    uvicorn.run(app, host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8895")))
