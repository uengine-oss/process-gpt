## Why

대화 라우터는 새 대화를 기록할 때 그 대화의 첫 메시지에서 첫 줄(60자)을 제목으로 쓰고, 이후에는 바꾸지 않는다. 그래서 「…좀 잡아줘」처럼 요청 문장이 그대로 대화 목록에 남고, 대화가 여러 개면 각 대화가 어떤 일에 관한 것인지 알아보기 어렵다. 합성 대화 44개의 제목을 블라인드 방식으로 1~5점 채점한 비교에서 첫 줄 제목은 3.0점, 모델이 지은 제목은 4.5~4.75점이었다. 자체 호스팅 모델 `frentis-ai-model`은 4.59점을 받았고 약 256ms가 걸렸으며 추가 비용이 없다.

## What Changes

- 라우터가 대화를 처음 기록할 때(새 주제로 판단한 대화, 또는 기록이 없던 대화에 머문 경우) 모델이 그 대화의 첫 메시지를 바탕으로 제목을 한 번 짓는다. 제목은 사람이 쓴 언어로 일과 대상을 담은 짧은 명사구다. 이어지는 메시지로는 제목을 바꾸지 않는다.
- 제목은 라우팅 판단이 끝난 뒤 에이전트가 답하는 동안 따로 요청한다. 라우팅 이벤트(`metadata`)와 답은 제목을 기다리지 않는다. 시간 제한(기본 3초)을 넘기거나 실패하면 지금처럼 첫 줄이 제목으로 남는다.
- 답이 끝날 때까지 제목이 오지 않으면 대화는 첫 줄을 제목으로 기록된다. 응답이 끝난 뒤 제목이 오면 그 대화의 제목이 아직 그 첫 줄일 때만 바꾼다. 그사이 바뀐 제목은 덮어쓰지 않는다.
- 설정: `TITLE_LLM_MODEL`(기본 `frentis-ai-model`, `off`면 끔), `TITLE_LLM_BASE_URL` · `TITLE_LLM_API_KEY`(없으면 `DECIDE_LLM_*`), `TITLE_LLM_TIMEOUT`(초, 기본 3). 제목 모델은 라우팅 모델(`DECIDE_LLM_MODEL`, 운영 환경에서는 2026-12-03부터 `claude-sonnet-5-5`)과 따로 정하므로 한쪽을 바꿔도 다른 쪽은 바뀌지 않는다.

## Capabilities

### New Capabilities

(없음)

### Modified Capabilities

- `context-router_conversation-routing`: 「맥락 기억」에 새 대화의 제목을 모델이 한 번 짓는 요구 사항을 추가한다. 이 스펙의 본문은 아직 main에 없고 `feat/pgpt-lite` 브랜치에 있다. 이 변경에는 추가하는 요구 사항만 담는다.

## Impact

- `services/context-router`: `POST /chat/stream`이 기록하는 대화 행의 제목 값(`context_threads.title`)만 바뀐다. 공개 API, 응답, 스트림 이벤트, 테이블 스키마는 바뀌지 않는다.
- 운영: 새 대화마다 라우터의 서비스 키로 litellm-proxy의 `frentis-ai-model`을 한 번 호출한다. process-gpt-k8s `deployments/context-router.yaml`에 `TITLE_LLM_MODEL`을 명시한다(기본값과 같다).
- Process GPT Lite: 대화 목록은 이 제목을 그대로 읽는다. Lite가 `POST /route`만 호출하고 행을 직접 기록하는 경우(다른 턴이 진행되는 동안 보낸 메시지, 프로젝트의 하위 주제)는 이 변경의 범위에 포함되지 않으며 첫 줄 제목이 그대로 남는다.
