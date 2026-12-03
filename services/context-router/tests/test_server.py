"""/chat/stream as a proxy: what the agent receives, and what the client gets back."""
import asyncio
import json

import httpx
import pytest
from starlette.testclient import TestClient

import server
from router.route import RouteResult
from router.title import Titler

SSE = b'event: metadata\ndata: {"conversation_id": "c1"}\n\ndata: {"type": "token", "content": "hi"}\n\n'


@pytest.fixture
def agent(monkeypatch):
    """The agent behind the router: records each request and answers with ``reply``."""
    seen = {"requests": [], "reply": lambda req: httpx.Response(200, content=SSE, headers={"content-type": "text/event-stream"})}

    def handler(req: httpx.Request):
        seen["requests"].append(req)
        return seen["reply"](req)

    real = httpx.AsyncClient
    monkeypatch.setattr(server.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    touched = []

    async def touch(*a, **kw):
        touched.append((a, kw))
    monkeypatch.setattr(server.store, "touch", touch)
    seen["touched"] = touched
    # titles are off unless a test turns them on (FakeTitler): no test reaches a real model
    monkeypatch.setattr(server, "titler", Titler(None))
    return seen


def body(**md):
    return {"message": "decorated prompt", "tenant_id": "t1", "user_uid": "u1", "conversation_id": "c0", "metadata": md}


def test_the_agent_gets_the_clients_headers(agent):
    r = TestClient(server.app).post("/chat/stream", json=body(), headers={
        "Authorization": "Bearer jwt", "X-Tenant-Id": "t1", "X-LLM-Key": "k", "X-LLM-Tags": "chat"})
    assert r.status_code == 200
    h = agent["requests"][0].headers
    assert (h["authorization"], h["x-tenant-id"], h["x-llm-key"], h["x-llm-tags"]) == ("Bearer jwt", "t1", "k", "chat")
    assert h["content-type"] == "application/json"
    assert json.loads(agent["requests"][0].content)["conversation_id"] == "c0"
    assert r.content == SSE


def test_a_refusal_keeps_its_status(agent):
    agent["reply"] = lambda req: httpx.Response(401, json={"detail": "invalid token"})
    r = TestClient(server.app).post("/chat/stream", json=body())
    assert r.status_code == 401
    assert r.json() == {"detail": "invalid token"}


def test_an_unreachable_agent_is_503(agent):
    def down(req):
        raise httpx.ConnectError("refused", request=req)
    agent["reply"] = down
    r = TestClient(server.app).post("/chat/stream", json=body())
    assert r.status_code == 503


def test_a_routed_message_says_where_it_went_first_and_is_recorded(agent, monkeypatch):
    async def fake_route(decider, **kw):
        assert kw["message"] == "what the user said"
        return RouteResult("c9", "continue", {"title": "출장 준비", "summary": "", "gist": "", "kind": "conversation"},
                           {"strategy": "fake", "choice": "c9", "confidence": 0.9})
    monkeypatch.setattr(server, "route", fake_route)
    r = TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text="what the user said"))
    first = r.content.split(b"\n\n")[0].decode()
    assert first.startswith("event: metadata") and '"conversation_id": "c9"' in first
    assert r.content.endswith(SSE)
    assert json.loads(agent["requests"][0].content)["conversation_id"] == "c9"
    (args, kw), = agent["touched"]
    assert args[:3] == ("t1", "u1", "c9") and kw["title"] == "출장 준비" and "hi" in kw["summary"]


def test_an_unsure_message_that_stays_keeps_the_conversations_row(agent, monkeypatch):
    """A "stay" whose conversation was not among the candidates carries no context: the row it has is the previous context, whole —
    its title and kind kept, its last request folded into the gist — not the message's first line as a new title (Process GPT Lite
    2026-11-27 — 「…로 해서 보내」 became the conversation's title)."""
    async def fake_route(decider, **kw):
        return RouteResult("c0", "stay", None, {"strategy": "fake", "choice": "__new__", "confidence": 0.4})

    async def row_of(tenant, user, conv):
        assert (tenant, user, conv) == ("t1", "u1", "c0")
        return {"title": "의자 견적 회신", "summary": "최근 요청: 사무용 의자 견적 정리\n최근 답: 정리했어요", "gist": "납품", "kind": "mail"}
    monkeypatch.setattr(server, "route", fake_route)
    monkeypatch.setattr(server.store, "row_of", row_of)
    TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text="900101으로 해서 보내"))
    (args, kw), = agent["touched"]
    assert args[:3] == ("t1", "u1", "c0") and kw["title"] == "의자 견적 회신" and kw["kind"] == "mail"
    assert "견적" in kw["gist"] and "납품" in kw["gist"]
    assert "900101으로 해서 보내" in kw["summary"]


def test_a_stay_in_a_conversation_with_no_row_yet_is_named_after_the_message(agent, monkeypatch):
    async def fake_route(decider, **kw):
        return RouteResult("c0", "stay", None, {"strategy": "fake", "choice": "__new__", "confidence": 0.4})

    async def row_of(*_a):
        return None
    monkeypatch.setattr(server, "route", fake_route)
    monkeypatch.setattr(server.store, "row_of", row_of)
    TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text="처음 하는 말"))
    (_args, kw), = agent["touched"]
    assert kw["title"] == "처음 하는 말"


class FakeTitler(Titler):
    """A title model that answers ``title`` after ``delay`` seconds (None: it fails); what happens around it is logged in ``log``."""

    def __init__(self, title, *, delay=0.0, timeout=3.0, log=None):
        super().__init__(object(), timeout=timeout)
        self.title, self.delay, self.log, self.asked = title, delay, log if log is not None else [], []

    async def _ask(self, prompt):
        self.asked.append(prompt)
        await asyncio.sleep(self.delay)
        self.log.append("title answered")
        if self.title is None:
            raise RuntimeError("model down")
        return self.title


@pytest.fixture
def titles(agent, monkeypatch):
    """New conversations (the router decides "new"), a title model to set, and every row write and retitle in order."""
    log = []

    async def fake_route(decider, **kw):
        log.append("routed")
        return RouteResult("c-new", "new", None, {"strategy": "fake", "choice": "__new__", "confidence": 0.95})

    async def touch(*a, **kw):
        log.append(("touch", kw["title"]))
        agent["touched"].append((a, kw))

    async def retitle(tenant, user, conv, title, *, only_if):
        log.append(("retitle", (tenant, user, conv), title, only_if))
        return True
    monkeypatch.setattr(server, "route", fake_route)
    monkeypatch.setattr(server.store, "touch", touch)
    monkeypatch.setattr(server.store, "retitle", retitle)
    real_reply = agent["reply"]

    def reply(req):
        log.append("agent asked")
        return real_reply(req)
    agent["reply"] = reply
    agent["log"] = log

    def use(t):
        t.log = log
        monkeypatch.setattr(server, "titler", t)
        return t
    agent["use"] = use
    return agent


FIRST = "다음 주 부산 출장 숙소 좀 잡아줘"


def test_a_new_conversation_is_titled_by_the_model_when_its_title_is_ready(titles):
    t = titles["use"](FakeTitler("부산 출장 숙소 예약"))
    r = TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text=FIRST + "\n해운대 쪽"))
    assert r.status_code == 200 and r.content.endswith(SSE)
    (args, kw), = titles["touched"]
    assert args[:3] == ("t1", "u1", "c-new") and kw["title"] == "부산 출장 숙소 예약"
    # from the person's own words (route_text), not the decorated agent prompt, and asked once
    assert len(t.asked) == 1 and FIRST in t.asked[0] and "decorated prompt" not in t.asked[0]
    assert not any(e[0] == "retitle" for e in titles["log"] if isinstance(e, tuple))


def test_the_title_is_not_awaited_before_the_answer_and_replaces_the_first_line_after_it(titles):
    """The model is slower than the agent: the routing event and the answer go out and the row is recorded with the first
    line; the model's title replaces it after the response, only while the row still has that first line."""
    titles["use"](FakeTitler("부산 출장 숙소 예약", delay=0.3))
    r = TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text=FIRST))
    first = r.content.split(b"\n\n")[0].decode()
    assert first.startswith("event: metadata") and '"conversation_id": "c-new"' in first
    assert titles["log"] == ["routed", "agent asked", ("touch", FIRST), "title answered",
                             ("retitle", ("t1", "u1", "c-new"), "부산 출장 숙소 예약", FIRST)]


def test_a_title_past_its_timeout_keeps_the_first_line(titles):
    titles["use"](FakeTitler("너무 늦은 제목", delay=2, timeout=0.2))
    TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text=FIRST))
    assert titles["log"] == ["routed", "agent asked", ("touch", FIRST)]


def test_a_failed_title_keeps_the_first_line(titles):
    titles["use"](FakeTitler(None))
    TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text=FIRST))
    assert ("touch", FIRST) in titles["log"]
    assert not any(isinstance(e, tuple) and e[0] == "retitle" for e in titles["log"])


def test_titles_off_keep_the_first_line(titles):
    titles["use"](Titler(None))
    TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text=FIRST))
    assert titles["log"] == ["routed", "agent asked", ("touch", FIRST)]


def test_a_conversation_that_has_a_title_is_never_retitled(titles, monkeypatch):
    t = titles["use"](FakeTitler("다른 제목"))

    async def fake_route(decider, **kw):
        return RouteResult("c9", "continue", {"title": "출장 준비", "summary": "", "gist": "", "kind": "conversation"},
                           {"strategy": "fake", "choice": "c9", "confidence": 0.9})
    monkeypatch.setattr(server, "route", fake_route)
    TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text="해운대 쪽이면 좋겠어"))
    assert titles["log"] == ["agent asked", ("touch", "출장 준비")] and t.asked == []


def test_a_stay_in_a_conversation_with_a_row_keeps_its_title_without_asking(titles, monkeypatch):
    t = titles["use"](FakeTitler("다른 제목"))

    async def fake_route(decider, **kw):
        return RouteResult("c0", "stay", None, {"strategy": "fake", "choice": "__new__", "confidence": 0.4})

    async def row_of(*_a):
        return {"title": "의자 견적 회신", "summary": "", "gist": "", "kind": "mail"}
    monkeypatch.setattr(server, "route", fake_route)
    monkeypatch.setattr(server.store, "row_of", row_of)
    TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text="900101으로 해서 보내"))
    assert titles["log"] == ["agent asked", ("touch", "의자 견적 회신")] and t.asked == []


def test_a_stay_in_a_conversation_with_no_row_yet_is_titled_too(titles, monkeypatch):
    titles["use"](FakeTitler("첫 대화 정리"))

    async def fake_route(decider, **kw):
        return RouteResult("c0", "stay", None, {"strategy": "fake", "choice": "__new__", "confidence": 0.4})

    async def row_of(*_a):
        return None
    monkeypatch.setattr(server, "route", fake_route)
    monkeypatch.setattr(server.store, "row_of", row_of)
    TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text="처음 하는 말"))
    # asked only when the row turns out to be new (at the end of the answer): recorded with the first line, retitled after
    assert titles["log"] == ["agent asked", ("touch", "처음 하는 말"), "title answered",
                             ("retitle", ("t1", "u1", "c0"), "첫 대화 정리", "처음 하는 말")]


def test_a_refused_turn_writes_no_title(titles):
    t = titles["use"](FakeTitler("부산 출장 숙소 예약", delay=0.1))
    titles["reply"] = lambda req: httpx.Response(429, json={"detail": "slow down"})
    r = TestClient(server.app).post("/chat/stream", json=body(auto_route=True, route_text=FIRST))
    assert r.status_code == 429
    assert titles["touched"] == [] and "title answered" not in titles["log"] and len(t.asked) <= 1


def test_an_unrouted_chat_asks_for_no_title(titles):
    t = titles["use"](FakeTitler("제목"))
    TestClient(server.app).post("/chat/stream", json=body())
    assert t.asked == [] and titles["touched"] == []
