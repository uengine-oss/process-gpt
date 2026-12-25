# wms_replenishment-planning Specification

## Purpose
TBD - created by archiving change supabase-wms-erp-replacement. Update Purpose after archive.
## Requirements
### Requirement: 부족 감지 계산 (WMS-RPL-001)
시스템은 상품·창고·재고범위별 forecasted 수량, Min, Max, 안전재고, 확정 수요와 리드타임을 사용해 부족을 SHALL 계산한다.

#### Scenario: Min 이하 재고
- **GIVEN** forecasted 수량이 18, Min이 20, Max가 80인 유효한 규칙이 있다
- **WHEN** 재보충 계산이 실행된다
- **THEN** 시스템은 주문 배수와 최소 주문량을 반영하여 Max까지 보충할 제안을 생성한다
- **AND** 현재 수량, 확정 입출고, Min/Max와 계산식을 근거로 저장한다

#### Scenario: 이미 확정된 입고가 부족을 해소
- **GIVEN** 현재 가용량은 Min 미만이나 리드타임 내 확정 입고를 포함한 forecasted 수량은 Min 이상이다
- **WHEN** 재보충 계산이 실행된다
- **THEN** 시스템은 중복 구매 제안을 만들지 않는다
- **AND** 기존 확정 입고를 해소 근거로 표시한다

### Requirement: 재보충 정책 모드 (WMS-RPL-002)
시스템은 규칙별로 제안 전용, 승인 후 생성, 허용 범위 내 자동 생성 모드를 SHALL 지원한다.

#### Scenario: 제안 전용 정책
- **GIVEN** 규칙이 SUGGEST 모드이다
- **WHEN** 부족이 감지된다
- **THEN** 시스템은 구매 문서를 확정하지 않고 검토 가능한 제안만 생성한다

#### Scenario: 자동 생성 범위 초과
- **GIVEN** 규칙이 AUTO 모드이나 제안 금액이 자동 한도를 초과한다
- **WHEN** 부족이 감지된다
- **THEN** 시스템은 자동 PO를 만들지 않고 승인 대기 구매 요청으로 전환한다

### Requirement: 중복 제안 통제 (WMS-RPL-003)
시스템은 동일한 상품·창고·수요 구간에 열린 제안 또는 구매 문서가 있으면 중복을 SHALL 병합하거나 차단한다.

#### Scenario: 계산 job 재실행
- **GIVEN** 동일 부족 원인에 대한 열린 제안이 있다
- **WHEN** 스케줄러 또는 ProcessGPT가 계산을 다시 실행한다
- **THEN** 시스템은 새 제안을 중복 생성하지 않고 기존 제안의 수량과 근거 버전을 갱신한다

### Requirement: 설명 가능한 구매 제안 (WMS-RPL-004)
시스템은 제안마다 수요 원천, 재고 스냅샷, 리드타임, 공급사, 주문 배수, 추천 수량과 예상 품절일을 SHALL 제공한다.

#### Scenario: 구매 담당자의 근거 조회
- **GIVEN** 재보충 제안이 생성되어 있다
- **WHEN** 구매 담당자가 상세를 연다
- **THEN** 시스템은 추천 결과와 함께 각 입력값과 기여 수요를 표시한다
- **AND** 수동 수정 시 수정자와 사유를 기록한다

### Requirement: 재보충 예외 알림 (WMS-RPL-005)
시스템은 유효 공급사 없음, 리드타임 내 조달 불가, 규칙 충돌과 품절 위험을 SHALL 예외로 발행한다.

#### Scenario: 공급 조건 누락
- **GIVEN** 부족 상품에 유효한 공급 조건이 없다
- **WHEN** 재보충 계산이 실행된다
- **THEN** 시스템은 구매 제안을 확정하지 않고 담당자에게 기준정보 보완 예외를 통지한다

