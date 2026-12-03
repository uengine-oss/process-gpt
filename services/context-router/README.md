# context-router

에이전트(deepagents, cliagents) 앞에서 동작하는 두 가지 기능을 제공한다.

1. **판단 전략** (`POST /decide`): 선택지 중 하나와 확률. 전략 패턴 — 판단 모델(judge) → logprob → JSON 순으로 시도하고, 측정된 확신도가 `DECIDE_ESCALATE_BELOW` 미만이면 다음 전략으로 에스컬레이션한다.
2. **대화 맥락 라우팅** (`POST /route`, `POST /chat/stream`): 채팅 메시지가 어느 대화의 후속인지/새 주제인지 판단해 `conversation_id` 를 정하고 에이전트로 전달한다(요청별 `metadata.auto_route`). 그 밖의 경로는 기본 에이전트로 그대로 전달한다.

스펙: `openspec/specs/context-router_decision-strategies`, `openspec/specs/context-router_conversation-routing` (측정 결과·시연 영상 포함).

## 실행
```bash
uv venv .venv && uv pip install --python .venv/bin/python -r requirements-dev.txt
psql ... < sql/001_context_threads.sql
cp .env.example .env   # DECIDE_*, SUPABASE_*
.venv/bin/python server.py            # :8895
.venv/bin/python -m pytest -q         # 단위 검증
```

### 참조 판단 서버 (선택)
```bash
uv venv .venv-judge --python 3.12
uv pip install --python .venv-judge/bin/python "git+https://github.com/ikermoel/open-alternative-jev" torch transformers accelerate starlette uvicorn
JUDGE_MODEL=Qwen/Qwen3-4B-Instruct-2507 JUDGE_PERMUTATIONS=2 .venv-judge/bin/python judge_server.py   # :8896
```
`DECIDE_JUDGE_URL=http://localhost:8896/judge` 로 연결한다. 같은 계약(`{state, question, options}` → `{choice, probabilities}`)을 지키는 다른 판단 모델(예: TypeSafe JEV 어댑터)로 바꿀 수 있다.

`EMBED_MODEL=BAAI/bge-m3` 을 함께 주면 같은 서버가 OpenAI 형식 `POST /embeddings` 도 제공한다(후보 좁히기용, `ROUTER_EMBED_URL=http://localhost:8896`).

## 대화 제목
라우터가 대화를 처음 기록할 때(새 주제로 판단한 대화, 또는 기록이 없던 대화에 머문 경우) 모델이 첫 메시지를 바탕으로 제목을 한 번 짓는다(`router/title.py`). 사람이 쓴 언어로 일과 대상을 담아 30자 안팎의 명사구로 짓고, 따옴표 · 이모지 · 마침표는 넣지 않는다. 이어지는 메시지로는 제목을 바꾸지 않는다.
- 라우팅 판단이 끝난 뒤 에이전트가 답하는 동안 제목을 따로 요청하므로 라우팅 이벤트와 답을 늦추지 않는다. 답이 끝났을 때 제목이 와 있으면 그 제목으로 기록하고, 아직 오지 않았으면 첫 줄(60자)로 기록한다. 응답이 끝난 뒤 제목이 오면 그 대화의 제목이 아직 그 첫 줄일 때만 바꾼다(그사이 바뀐 제목은 그대로 두고, 활동 시각도 바꾸지 않는다).
- 실패하거나 `TITLE_LLM_TIMEOUT`을 넘기면 지금처럼 첫 줄이 제목으로 남는다.
- 제목은 행을 만들 때만 쓴다. 기존 대화의 행은 턴마다 요약 · 요지 · 활동 시각만 갱신하고 제목은 그대로 둔다. 라우팅이 제목 없이 끝난 경우(후보가 없어 현재 대화를 「새 주제」로 둔 경우, 행을 읽지 못한 「머묾」)에도 행이 이미 있으면 제목을 요청하지 않는다.

| 설정 | 기본값 | 설명 |
|---|---|---|
| `TITLE_LLM_MODEL` | `frentis-ai-model` | 제목을 짓는 모델. `off`로 설정하면 끈다(첫 줄 제목). 라우팅 모델(`DECIDE_LLM_MODEL`)과는 따로 정한다 |
| `TITLE_LLM_BASE_URL` | `DECIDE_LLM_BASE_URL` | OpenAI 형식의 엔드포인트(없으면 `LLM_PROXY_URL`). 세 값이 모두 없으면 제목을 생성하지 않는다 |
| `TITLE_LLM_API_KEY` | 엔드포인트에 따름 | `TITLE_LLM_BASE_URL`을 설정하면 이 키만 쓴다. 라우팅 엔드포인트를 사용할 때만 라우팅 키(`DECIDE_LLM_API_KEY`, 없으면 `LLM_PROXY_API_KEY`)를 쓴다 |
| `TITLE_LLM_TIMEOUT` | `3` | 제목을 기다리는 최대 시간(초) |

`frentis-ai-model`을 기본값으로 정한 근거: 대화 44개를 블라인드 방식으로 1~5점 채점한 비교에서 첫 줄 제목은 3.0점, 모델 제목은 4.5~4.75점이었다. frentis는 4.59점 · 약 256ms이며 추가 비용이 없다. 스펙 변경: `openspec/changes/context-router-conversation-titles`.

## 맥락이 많을 때
판단 모델에는 대화 이력이 아니라 후보 6개 이하의 짧은 설명만 간다(`router/select.py`).
- 저장소: 30일 넘게 잠든 맥락 제외(`ROUTER_DORMANT_DAYS`), 최근 200개(`ROUTER_SCAN`) + 메시지 단어로 제목·요지 검색
- 좁히기: 진행 중 작업과 최근 2개(`ROUTER_KEEP_RECENT`) 고정, 나머지는 단어 겹침 + 의미 유사도(`ROUTER_EMBED_URL`, 선택) + 최근성으로 `ROUTER_TOP_K`(6)까지, 같은 제목은 한 자리
- 압축: 하루 이내 160자, 일주일 이내 100자, 그 뒤 60자. 요약을 바꿀 때 이전 요청은 요지(`gist`)로 접힌다(`sql/002_context_gist.sql`)
- 판단 모델이 근거(겹치는 단어, 유사도 `ROUTER_EVIDENCE_SIM`) 없는 대화를 고르면 판단 모델을 건너뛰고 다시 판단한다

## 측정
- `eval/bench.py` (문항 `eval/cases.json`) → `eval/results.json`, `eval/report.py` → HTML 보고서.
- `eval/scale.py [N ...]` → `eval/scale.json`: 무관한 대화 N개를 섞어 기존·전부 넣기·좁히기 비교. `eval/report_scale.py out.html [브라우저 게이트 결과.json]` → HTML 보고서.
