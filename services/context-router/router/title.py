"""A conversation's title, written once by a model when the router records a new conversation (M-1203-09).

The router's own title is the first line of the conversation's first message, 60 characters (``first_line``). A model
writes a short noun phrase from that same message instead — on a 44-conversation comparison (judged blind, 1–5) the first
line scored 3.0 and a model's title 4.5–4.75; the self-hosted ``frentis-ai-model`` 4.59 at about 256 ms
(uengine-platform/context-router-eval, titles.py).

The title never holds up the routing answer: it is asked for after the routing decision, while the agent answers, and
it is bounded by ``TITLE_LLM_TIMEOUT``. When it fails, times out or is unusable, the conversation keeps its first line.
It is written once, when the conversation's row is created; a title that is no longer the first line (a person or
another writer changed it) is never replaced.

  TITLE_LLM_MODEL     the model, default ``frentis-ai-model``; ``off`` turns titles off
  TITLE_LLM_BASE_URL  defaults to DECIDE_LLM_BASE_URL, then LLM_PROXY_URL; with none of the three titles are off
  TITLE_LLM_API_KEY   the key for that endpoint; the routing's key (DECIDE_LLM_API_KEY, then LLM_PROXY_API_KEY) only when
                      the endpoint is the routing's too — never sent to an endpoint of the title's own
  TITLE_LLM_TIMEOUT   seconds, default 3
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import unicodedata

import httpx

from decide.strategies import _NO_THINKING, _ChatLLM, _loose_json

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "frentis-ai-model"
#: a title longer than this is cut (the prompt asks for 30 characters)
MAX_CHARS = 40

# The prompt the comparison judged (titles.py), with only the first request — the answer does not exist yet when the
# conversation is created — and in the person's own language.
PROMPT_KO = """다음은 업무 채팅에서 새로 시작된 대화의 첫 요청이다.

요청: {message}

이 대화를 대화 목록에서 바로 알아볼 수 있게 제목을 지어라. 일과 대상(누구 · 무엇)을 담은 짧은 명사구로, 요청에 쓴 언어로 쓴다(한국어 요청이면 한국어 4~30자). 따옴표 · 마침표 · 이모지 없이.
JSON으로만 답한다: {{"title": "..."}}"""

PROMPT_EN = """Below is the first request of a new conversation in a work chat.

Request: {message}

Give the conversation a title that lets the person spot it in their conversation list at a glance: a short noun phrase
naming the task and its subject (who · what), in the language of the request (at most 30 characters). No quotes, no
final period, no emoji.
Reply with JSON only: {{"title": "..."}}"""

_QUOTES = set('"“”„‟«»「」『』《》〈〉`')
_EDGES = " '‘’-–—:·,"
#: emoji and other pictographs (So), private-use (Co), surrogates (Cs) and joiners / format marks (Cf)
_DROP_CATEGORIES = {"So", "Co", "Cs", "Cf"}

#: title tasks still running, so none is garbage-collected while it waits on the model
_running: set[asyncio.Task] = set()


def first_line(message: str) -> str:
    """The router's own title: the first line of the message, 60 characters ("" for a blank message)."""
    lines = (message or "").strip().splitlines()
    return lines[0][:60] if lines else ""


def clean(raw) -> str | None:
    """The model's title as a list shows it: one line, no quotes, emoji or final period, at most ``MAX_CHARS``.
    None when nothing usable is left."""
    if not isinstance(raw, str):
        return None
    line = next((s for s in raw.strip().splitlines() if s.strip()), "")
    kept = "".join(ch for ch in line if ch not in _QUOTES and ch not in "\ufe0e\ufe0f"
                   and unicodedata.category(ch) not in _DROP_CATEGORIES)
    kept = " ".join(kept.split()).strip(_EDGES).rstrip(".。．!！").strip(_EDGES)
    if len(kept) > MAX_CHARS:
        cut = kept[:MAX_CHARS]
        # an English title is cut at a word, a Korean one where the limit falls
        kept = (cut.rsplit(" ", 1)[0] if " " in cut[MAX_CHARS // 2:] else cut).strip(_EDGES)
    return kept if len(kept) >= 2 else None


def ready(task: asyncio.Task | None) -> str | None:
    """The title of a finished task (None when it is still running, failed or was cancelled)."""
    if task is None or not task.done() or task.cancelled() or task.exception() is not None:
        return None
    return task.result()


class Titler:
    """Writes a conversation's title from its first message with one chat call, or gives up (None)."""

    def __init__(self, llm: _ChatLLM | None, *, timeout: float = 3.0):
        self.llm = llm
        self.timeout = timeout
        #: whether the model is asked to skip thinking (vLLM / SGLang servers take it; others refuse it once and are
        #: asked without it from then on)
        self.think_off = True

    @property
    def enabled(self) -> bool:
        return self.llm is not None

    def start(self, message: str, language: str = "") -> asyncio.Task | None:
        """The title, asked for in the background (None when titles are off or there is nothing to name)."""
        if not self.enabled or not (message or "").strip():
            return None
        task = asyncio.create_task(self.write(message, language))
        _running.add(task)
        task.add_done_callback(_running.discard)
        return task

    async def write(self, message: str, language: str = "") -> str | None:
        """The model's title for a conversation that starts with ``message``, or None (off, failed, timed out, unusable)."""
        if not self.enabled or not (message or "").strip():
            return None
        prompt = (PROMPT_EN if (language or "").lower().startswith("en") else PROMPT_KO).format(message=message.strip()[:600])
        started = time.perf_counter()
        try:
            raw = await asyncio.wait_for(self._ask(prompt), self.timeout)
        except asyncio.TimeoutError:
            logger.info("title: no answer within %.1fs; the first line stays", self.timeout)
            return None
        except Exception as exc:  # noqa: BLE001 - a title is never worth an error: the first line stays
            logger.warning("title failed: %s", str(exc)[:200])
            return None
        title = clean(raw)
        # (no words of the conversation in the log: only whether a title came, and how fast)
        logger.info("title: %s in %d ms", "written" if title else "unusable answer, the first line stays",
                    (time.perf_counter() - started) * 1000)
        return title

    async def _ask(self, prompt: str) -> str:
        """The model's raw title (the JSON's ``title``)."""
        body = {"max_tokens": 80, "response_format": {"type": "json_object"}}
        try:
            resp = await self.llm.chat(prompt, **body, **(_NO_THINKING if self.think_off else {}))
        except httpx.HTTPStatusError as exc:
            if not (self.think_off and "chat_template_kwargs" in str(exc)):
                raise
            self.think_off = False
            resp = await self.llm.chat(prompt, **body)
        text = ((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        return (_loose_json(text) or {}).get("title")


def from_env(env=os.environ) -> Titler:
    """Titles from configuration (see the module's docstring); their own model, so changing the routing model does not
    change them."""
    model = (env.get("TITLE_LLM_MODEL") or DEFAULT_MODEL).strip()
    if model.lower() == "off":
        return Titler(None)
    # each endpoint with its own key: the routing's key goes only where the routing's requests go
    if env.get("TITLE_LLM_BASE_URL"):
        base, key = env["TITLE_LLM_BASE_URL"], env.get("TITLE_LLM_API_KEY", "")
    elif env.get("DECIDE_LLM_BASE_URL"):
        base = env["DECIDE_LLM_BASE_URL"]
        key = env.get("TITLE_LLM_API_KEY") or env.get("DECIDE_LLM_API_KEY") or env.get("LLM_PROXY_API_KEY", "")
    elif env.get("LLM_PROXY_URL"):
        base, key = env["LLM_PROXY_URL"], env.get("TITLE_LLM_API_KEY") or env.get("LLM_PROXY_API_KEY", "")
    else:
        # no endpoint configured: no title (never a public default with whatever key happens to be set)
        logger.info("titles off: no TITLE_LLM_BASE_URL / DECIDE_LLM_BASE_URL / LLM_PROXY_URL")
        return Titler(None)
    timeout = float(env.get("TITLE_LLM_TIMEOUT") or 3)
    return Titler(_ChatLLM(base, key, model, timeout=timeout), timeout=timeout)
