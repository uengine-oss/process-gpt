## 1. 구현

- [x] 1.1 새 대화의 첫 메시지를 바탕으로 제목을 한 번 짓는다(「새 대화의 제목은 모델이 한 번 짓는다」) — `services/context-router/router/title.py`, `server.py`
- [x] 1.2 라우팅 판단 뒤에 제목을 요청하고, 답이 제목을 기다리게 하지 않으며, 시간 제한을 넘기거나 실패하면 첫 줄을 남긴다(「제목 짓기는 라우팅과 답을 늦추지 않는다」)
- [x] 1.3 늦게 온 제목은 행의 제목이 아직 첫 줄일 때만 반영한다(「그사이 바뀐 제목은 덮어쓰지 않는다」) — `router/store.py`
- [x] 1.4 `TITLE_LLM_MODEL` · `TITLE_LLM_BASE_URL` · `TITLE_LLM_API_KEY` · `TITLE_LLM_TIMEOUT`, `off`(「제목 모델은 라우팅 모델과 따로 정한다」) — README · `.env.example`
- [x] 1.5 턴 기록은 행을 만들 때만 제목을 쓰고, 이 턴에서 만든 행에만 제목을 요청한다(「그사이 바뀐 제목은 덮어쓰지 않는다」 · 「이어지는 턴이 이전 제목으로 되돌리지 않는다」) — `router/store.py`

## 2. 검증

- [x] 2.1 가짜 모델로 단위 시험: `cd services/context-router && python -m pytest -q tests/test_title.py tests/test_server.py` — 시나리오별 시험 이름은 design.md 「시험」 절 참고
- [x] 2.2 기존 라우터 시험 전체 통과: `python -m pytest -q`
- [ ] 2.3 운영 배포 뒤 새 대화 몇 개의 제목이 모델이 지은 제목인지, 답이 늦어지지 않았는지 확인(라우터 로그의 `title:` 줄)

## 3. 운영

- [ ] 3.0 Lite `touchContext`가 기존 행의 제목을 덮어쓰지 않도록 수정(후속 과제, 이번 변경에는 포함하지 않음)

- [ ] 3.1 process-gpt-k8s `deployments/context-router.yaml`에 `TITLE_LLM_MODEL=frentis-ai-model` 설정(기본값과 같음, 끄려면 `off`)
- [ ] 3.2 라우터 서비스 키(`LLM_PROXY_API_KEY`)로 litellm-proxy에서 `frentis-ai-model`을 쓸 수 있는지 확인(12-03 전까지 라우팅에 같은 키로 이 모델을 썼다)
