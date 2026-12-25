# 프로세스 워크아이템 생성·제출 명세

## Purpose
클라이언트가 프로세스 인스턴스를 시작하고, 폼 값을 담아 워크아이템을 제출하며, 프로세스 역할을 사용자 계정으로 해소받는 능력을 보장한다. 이 명세는 프로세스 실행을 시작하고 사람이 수행한 작업을 시스템에 제출하는 외부 API 계약을 다룬다.
## Requirements
### Requirement: 프로세스 인스턴스 시작
시스템은 `POST /initiate`로 프로세스 정의 식별자를 받으면 초기 활동에 해당하는 워크아이템을 `status` `TODO`로 생성하고 해당 워크아이템 정보를 SHALL 반환한다.

#### Scenario: 신규 인스턴스 시작 성공
- **GIVEN** 유효한 `process_definition_id`가 존재하고 담당 사용자 이메일을 해소할 수 있다
- **WHEN** 클라이언트가 `POST /initiate`에 `{input:{process_definition_id, ...}}`를 제출한다
- **THEN** 시스템은 `proc_inst_id`, `proc_def_id`, `activity_id`, `status`가 `TODO`인 워크아이템 정보를 반환한다
- **AND** 생성된 인스턴스와 워크아이템은 이후 인가된 조회와 제출에서 사용할 수 있다

#### Scenario: 초기 활동을 찾을 수 없음
- **WHEN** 클라이언트가 초기 활동이 없는 프로세스 정의로 `POST /initiate`를 호출한다
- **THEN** 시스템은 `400` 상태와 `No initial activity found` 메시지를 반환한다

#### Scenario: 담당 사용자 이메일을 해소할 수 없음
- **GIVEN** 요청에 `email`이 없고 역할 기본값으로도 사용자를 정할 수 없다
- **WHEN** 클라이언트가 `POST /initiate`를 호출한다
- **THEN** 시스템은 `400` 상태와 `No default user email found` 메시지를 반환한다

### Requirement: 워크아이템 제출
시스템은 `POST /complete` 또는 `POST /vision-complete`로 프로세스 인스턴스 식별자와 폼 값을 받으면 워크아이템을 `status` `SUBMITTED`로 생성하거나 갱신하고 그 결과를 SHALL 반환한다.

#### Scenario: 폼 값을 담은 워크아이템 제출 성공
- **GIVEN** 유효한 `process_instance_id`가 존재한다
- **WHEN** 클라이언트가 `POST /complete`에 `{input:{process_instance_id, activity_id, form_values, role_mappings, ...}}`를 제출한다
- **THEN** 시스템은 `status`가 `SUBMITTED`이고 제출한 폼 값이 `output`에 반영된 워크아이템 정보를 반환한다
- **AND** 제출된 워크아이템은 이후 자동 처리 대상으로 보존된다

#### Scenario: 기존 워크아이템 갱신 제출
- **GIVEN** 요청에 기존 워크아이템을 가리키는 `task_id`가 포함된다
- **WHEN** 클라이언트가 `POST /complete`를 호출한다
- **THEN** 시스템은 동일 워크아이템을 갱신하고 `status`를 `SUBMITTED`로 전이한 결과를 반환한다

#### Scenario: 프로세스 인스턴스 식별자 누락
- **WHEN** 클라이언트가 `process_instance_id` 없이 `POST /complete`를 호출한다
- **THEN** 시스템은 `400` 상태와 `Process instance id is required` 메시지를 반환한다

### Requirement: 프로세스 역할 바인딩
시스템은 `POST /role-binding`으로 역할 매핑 정보를 받으면 각 프로세스 역할을 사용자 계정 식별자에 연결한 결과를 SHALL 반환한다.

#### Scenario: 역할 매핑 해소 성공
- **GIVEN** 클라이언트가 프로세스 정의와 역할 매핑(`roles`)을 제공한다
- **WHEN** 클라이언트가 `POST /role-binding`을 호출한다
- **THEN** 시스템은 `roleName`과 `userId` 쌍으로 구성된 `roleBindings` 결과를 반환한다

### Requirement: 프로세스 정의 버전 해소
시스템은 워크아이템 생성·제출 시 요청에 지정된 버전 정보 또는 운영 버전 규칙에 따라 적용할 프로세스 정의 버전을 SHALL 결정한다.

#### Scenario: 명시한 버전으로 처리
- **GIVEN** 요청에 `version_tag`와 `version`이 포함된다
- **WHEN** 클라이언트가 워크아이템 생성·제출 API를 호출한다
- **THEN** 시스템은 지정된 버전의 프로세스 정의를 적용하여 워크아이템을 처리한다

#### Scenario: 버전 미지정 시 운영 버전 적용
- **GIVEN** 요청에 버전 정보가 없다
- **WHEN** 클라이언트가 워크아이템 생성·제출 API를 호출한다
- **THEN** 시스템은 운영 버전 또는 최신 버전 규칙에 따라 적용할 정의를 결정한다

### Requirement: 테넌트 격리
시스템은 워크아이템 생성·제출 요청을 요청 subdomain이 가리키는 테넌트 범위로 SHALL 격리하여 처리한다.

#### Scenario: 테넌트별 데이터 분리
- **GIVEN** 요청이 특정 테넌트 subdomain으로 들어온다
- **WHEN** 클라이언트가 워크아이템 생성·제출 API를 호출한다
- **THEN** 시스템은 해당 테넌트의 프로세스 정의와 인스턴스만 사용하여 처리한다

### Requirement: WMS 문서 문맥 보존 (WMS-COMP-HITL-001)
시스템은 구매 승인, 품질 처분, 폐기 또는 재고 조정 HITL workitem에 WMS 문서 ID, 유형, 상태, 버전, correlation과 deep link를 SHALL 보존한다.

#### Scenario: 구매 승인 화면 열기
- **GIVEN** WMS가 승인 필요 PO를 반환했다
- **WHEN** 승인자가 ProcessGPT workitem을 연다
- **THEN** 시스템은 PO 번호, 금액, 공급사, 변경 요약과 WMS deep link를 표시한다
- **AND** 제출 payload에 보이지 않는 문서 ID와 expected version을 포함한다

### Requirement: 최신 WMS 버전 검증 제출 (WMS-COMP-HITL-002)
시스템은 사람 결정을 WMS에 적용하기 전에 연결된 문서의 현재 버전과 workitem의 expected version을 SHALL 검증한다.

#### Scenario: 승인 대기 중 PO 변경
- **GIVEN** 승인자가 workitem을 연 뒤 WMS PO 버전이 변경되었다
- **WHEN** 승인자가 이전 버전을 승인한다
- **THEN** 시스템은 결정을 적용하지 않고 stale version 응답과 변경 요약을 표시한다
- **AND** 최신 조건을 확인한 새 제출을 요구한다

### Requirement: 결정과 프로세스 전이의 일관성 (WMS-COMP-HITL-003)
시스템은 WMS 업무 결정이 성공적으로 확정된 후에만 해당 승인·거절 BPMN 분기로 SHALL 진행한다.

#### Scenario: 구매 승인 성공
- **GIVEN** workitem과 WMS PO 버전이 일치하고 승인자가 권한을 가진다
- **WHEN** 승인 결정을 제출한다
- **THEN** 시스템은 같은 correlation과 idempotency key로 WMS 승인을 먼저 확정한다
- **AND** WMS가 반환한 새 상태·버전을 output에 기록한 후 승인 분기로 진행한다

#### Scenario: WMS 결정 적용 실패
- **GIVEN** 승인 제출 중 WMS가 권한 또는 상태 오류를 반환한다
- **WHEN** ProcessGPT가 응답을 처리한다
- **THEN** 시스템은 workitem을 완료 처리하지 않고 오류를 사용자에게 표시한다
- **AND** BPMN의 승인 또는 거절 분기로 진행하지 않는다

