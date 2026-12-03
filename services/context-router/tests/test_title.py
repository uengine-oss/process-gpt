"""A new conversation's title written by a model (router/title.py): the request, the answer's cleaning, the fallbacks and
the configuration. The model is always a fake — no test calls a real one."""
import asyncio
import json
import time

import httpx
import pytest

from router import store
from router import title as T


def fake_llm(monkeypatch, reply):
    """Every chat request of the title model goes to ``reply(request) -> httpx.Response`` (recorded in the returned list)."""
    seen = []
    real = httpx.AsyncClient

    def handler(req: httpx.Request):
        seen.append(req)
        return reply(req)
    monkeypatch.setattr(T.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return seen


def answer(content):
    return lambda req: httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def titler(**env):
    return T.from_env({"DECIDE_LLM_BASE_URL": "http://proxy/v1", "DECIDE_LLM_API_KEY": "decide-key", **env})


async def test_the_title_is_asked_of_frentis_with_the_first_message_only(monkeypatch):
    seen = fake_llm(monkeypatch, answer('{"title": "부산 출장 숙소 예약"}'))
    t = titler()
    assert await t.write("다음 주 부산 출장 숙소 좀 잡아줘\n해운대 쪽이면 좋겠어") == "부산 출장 숙소 예약"
    (req,) = seen
    body = json.loads(req.content)
    assert str(req.url) == "http://proxy/v1/chat/completions" and req.headers["authorization"] == "Bearer decide-key"
    assert body["model"] == "frentis-ai-model" and body["temperature"] == 0
    assert body["response_format"] == {"type": "json_object"}
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    prompt = body["messages"][0]["content"]
    assert "부산 출장 숙소 좀 잡아줘" in prompt and "해운대 쪽이면" in prompt and "명사구" in prompt


async def test_an_english_chat_gets_the_english_prompt(monkeypatch):
    seen = fake_llm(monkeypatch, answer('{"title": "Q3 sales report for Acme"}'))
    assert await titler().write("Can you draft the Q3 sales report for Acme?", "en") == "Q3 sales report for Acme"
    assert "noun phrase" in json.loads(seen[0].content)["messages"][0]["content"]


async def test_its_own_model_and_endpoint_win_over_the_routing_ones(monkeypatch):
    seen = fake_llm(monkeypatch, answer('{"title": "견적 회신"}'))
    t = titler(TITLE_LLM_MODEL="claude-haiku-5-5", TITLE_LLM_BASE_URL="http://other/v1", TITLE_LLM_API_KEY="title-key",
               DECIDE_LLM_MODEL="claude-sonnet-5-5")
    assert await t.write("견적서 회신 메일 써줘") == "견적 회신"
    assert str(seen[0].url) == "http://other/v1/chat/completions" and seen[0].headers["authorization"] == "Bearer title-key"
    assert json.loads(seen[0].content)["model"] == "claude-haiku-5-5"


def test_the_routing_model_does_not_change_the_title_model():
    t = titler(DECIDE_LLM_MODEL="claude-sonnet-5-5")
    assert t.enabled and t.llm.model == "frentis-ai-model" and t.timeout == 3


async def test_off_turns_titles_off(monkeypatch):
    seen = fake_llm(monkeypatch, answer('{"title": "x"}'))
    t = titler(TITLE_LLM_MODEL="off")
    assert not t.enabled
    assert await t.write("무엇이든") is None and t.start("무엇이든") is None
    assert seen == []


async def test_a_slow_model_gives_up_at_the_timeout(monkeypatch):
    t = titler(TITLE_LLM_TIMEOUT="0.2")

    async def slow(prompt):
        await asyncio.sleep(5)
        return "늦은 제목"
    monkeypatch.setattr(t, "_ask", slow)
    started = time.perf_counter()
    assert await t.write("느린 모델에 묻는 말") is None
    assert time.perf_counter() - started < 1


@pytest.mark.parametrize("reply", [
    lambda req: httpx.Response(500, text="upstream down"),
    lambda req: (_ for _ in ()).throw(httpx.ConnectError("refused", request=req)),
    answer("제목을 생각해 보면 이렇습니다"),  # no JSON
    answer('{"title": ""}'),
    answer('{"title": "🙂"}'),
])
async def test_a_failed_or_unusable_answer_is_no_title(monkeypatch, reply):
    fake_llm(monkeypatch, reply)
    assert await titler().write("뭔가 해줘") is None


async def test_a_model_that_refuses_the_thinking_switch_is_asked_without_it_from_then_on(monkeypatch):
    def reply(req):
        if "chat_template_kwargs" in json.loads(req.content):
            return httpx.Response(400, json={"error": {"message": "chat_template_kwargs: Extra inputs are not permitted"}})
        return answer('{"title": "주간 회의록 정리"}')(req)
    seen = fake_llm(monkeypatch, reply)
    t = titler()
    assert await t.write("이번 주 회의록 정리해줘") == "주간 회의록 정리"
    assert await t.write("이번 주 회의록 정리해줘") == "주간 회의록 정리"
    assert ["chat_template_kwargs" in json.loads(r.content) for r in seen] == [True, False, False]


@pytest.mark.parametrize("raw, want", [
    ("「부산 출장 숙소」", "부산 출장 숙소"),
    ('"Acme Q3 report."', "Acme Q3 report"),
    ("📊 매출 보고서 정리 ✅", "매출 보고서 정리"),
    ("  경비   정산\n두 번째 줄", "경비 정산"),
    ("가" * 60, "가" * T.MAX_CHARS),
    ("Weekly sync notes for the platform team and the partner onboarding", "Weekly sync notes for the platform team"),
    ("ㅁ", None),
    (None, None),
    (42, None),
])
def test_the_answer_is_cleaned_for_the_list(raw, want):
    assert T.clean(raw) == want


def test_the_first_line_is_the_routers_own_title():
    assert T.first_line("  첫 줄 요청\n둘째 줄") == "첫 줄 요청"
    assert T.first_line("가" * 80) == "가" * 60
    assert T.first_line("   ") == ""


async def test_retitle_changes_only_a_title_that_is_still_the_first_line(monkeypatch):
    seen = []
    real = httpx.AsyncClient

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json=[{"conversation_id": "c1"}])
    monkeypatch.setattr(store.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setenv("SUPABASE_URL", "http://db")
    assert await store.retitle("t1", "u1", "c1", "부산 출장 숙소 예약", only_if="다음 주 부산 출장 숙소 좀 잡아줘") is True
    (req,) = seen
    assert req.method == "PATCH" and req.url.path == "/rest/v1/context_threads"
    q = dict(req.url.params)
    assert (q["tenant_id"], q["user_id"], q["conversation_id"]) == ("eq.t1", "eq.u1", "eq.c1")
    assert q["title"] == "eq.다음 주 부산 출장 숙소 좀 잡아줘"
    # only the title: the conversation's activity time and the rest of its row stay as they were
    assert json.loads(req.content) == {"title": "부산 출장 숙소 예약"}


async def test_retitle_reports_a_row_that_was_renamed_meanwhile(monkeypatch):
    real = httpx.AsyncClient
    monkeypatch.setattr(store.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[])), **kw))
    assert await store.retitle("t1", "u1", "c1", "모델 제목", only_if="첫 줄") is False


async def test_the_routing_key_is_not_sent_to_an_endpoint_of_the_titles_own(monkeypatch):
    seen = fake_llm(monkeypatch, answer('{"title": "견적 회신"}'))
    t = titler(TITLE_LLM_BASE_URL="http://elsewhere/v1")
    assert await t.write("견적서 회신 메일 써줘") == "견적 회신"
    assert str(seen[0].url) == "http://elsewhere/v1/chat/completions" and "decide-key" not in seen[0].headers["authorization"]


def test_the_proxy_endpoint_goes_with_the_proxy_key():
    t = T.from_env({"LLM_PROXY_URL": "http://proxy/v1", "LLM_PROXY_API_KEY": "proxy-key", "DECIDE_LLM_API_KEY": "decide-key"})
    assert (t.llm.base_url, t.llm.api_key) == ("http://proxy/v1", "proxy-key")


@pytest.mark.parametrize("env", [{}, {"DECIDE_LLM_API_KEY": "k", "OPENAI_API_KEY": "k2"}, {"TITLE_LLM_API_KEY": "k"}])
def test_no_endpoint_means_no_titles(env):
    # never a public default endpoint with whatever key is set
    assert not T.from_env(env).enabled


def rest(monkeypatch, replies):
    """Supabase REST answering ``replies`` in order; the requests are recorded in the returned list."""
    seen = []
    real = httpx.AsyncClient

    def handler(req):
        seen.append(req)
        return replies.pop(0)
    monkeypatch.setattr(store.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setenv("SUPABASE_URL", "http://db")
    return seen


async def touch(title="첫 줄"):
    return await store.touch("t1", "u1", "c1", title=title, summary="최근 요청: …", gist="출장")


async def test_a_turn_in_an_existing_conversation_keeps_its_title(monkeypatch):
    seen = rest(monkeypatch, [httpx.Response(200, json=[{"conversation_id": "c1"}])])
    assert await touch("옛 첫 줄") is False
    (req,) = seen
    q = dict(req.url.params)
    assert req.method == "PATCH" and (q["tenant_id"], q["user_id"], q["conversation_id"]) == ("eq.t1", "eq.u1", "eq.c1")
    sent = json.loads(req.content)
    assert "title" not in sent and sent["summary"] == "최근 요청: …" and sent["gist"] == "출장"


async def test_the_turn_that_creates_the_row_gives_it_its_title(monkeypatch):
    seen = rest(monkeypatch, [httpx.Response(200, json=[]), httpx.Response(201, json=[{"conversation_id": "c1"}])])
    assert await touch("부산 출장 숙소 예약") is True
    _patch, post = seen
    assert post.method == "POST" and json.loads(post.content)["title"] == "부산 출장 숙소 예약"
    assert "resolution=ignore-duplicates" in post.headers["prefer"]
    assert dict(post.url.params)["on_conflict"] == "tenant_id,user_id,conversation_id"


async def test_a_row_another_writer_created_in_between_is_updated_without_its_title(monkeypatch):
    seen = rest(monkeypatch, [httpx.Response(200, json=[]), httpx.Response(201, json=[]),
                              httpx.Response(200, json=[{"conversation_id": "c1"}])])
    assert await touch() is False
    assert [r.method for r in seen] == ["PATCH", "POST", "PATCH"] and "title" not in json.loads(seen[2].content)


async def test_a_failed_write_is_none(monkeypatch):
    rest(monkeypatch, [httpx.Response(500, text="down")])
    assert await touch() is None
