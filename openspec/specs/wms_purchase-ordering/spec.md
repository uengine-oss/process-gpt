# wms_purchase-ordering Specification

## Purpose
TBD - created by archiving change supabase-wms-erp-replacement. Update Purpose after archive.
## Requirements
### Requirement: RFQ 생성과 공급사 견적 (WMS-PO-001)
시스템은 승인된 구매 필요를 RFQ로 전환하고 공급사별 요청 품목·수량·납기·통화와 견적 응답을 SHALL 관리한다.

#### Scenario: 구매 제안에서 RFQ 생성
- **GIVEN** 검토가 완료된 재보충 제안이 있다
- **WHEN** 구매 담당자가 하나 이상의 공급사를 선택해 RFQ를 생성한다
- **THEN** 시스템은 제안과 공급 조건을 연결한 DRAFT RFQ를 생성한다
- **AND** 동일 제안 수량이 다른 열린 RFQ에 중복 반영되지 않게 한다

#### Scenario: 견적 비교
- **GIVEN** 둘 이상의 공급사 견적이 등록되어 있다
- **WHEN** 구매 담당자가 비교 화면을 연다
- **THEN** 시스템은 가격, 통화 환산, 리드타임, 최소 수량, 납기와 과거 성과를 같은 기준으로 표시한다

### Requirement: 정책 기반 구매 승인 (WMS-PO-002)
시스템은 금액, 상품군, 공급사 위험과 예외 조건에 따라 승인자를 결정하고 HITL 결정을 SHALL 요구한다.

#### Scenario: 승인 대상 RFQ
- **GIVEN** 선택 견적이 승인 임계값을 초과한다
- **WHEN** 구매 담당자가 구매 확정을 요청한다
- **THEN** 시스템은 TO_APPROVE 상태와 승인 작업을 생성한다
- **AND** 승인 완료 전 PO 확정과 공급사 주문 통지를 차단한다

#### Scenario: 구매 거절
- **GIVEN** 승인 대기 구매 문서가 있다
- **WHEN** 승인자가 사유와 함께 거절한다
- **THEN** 시스템은 문서를 REJECTED 또는 취소 상태로 전환한다
- **AND** 연결된 ProcessGPT 경로가 발주 취소 분기로 진행할 이벤트를 생성한다

### Requirement: PO 확정과 입하 예정 (WMS-PO-003)
시스템은 승인된 문서를 유일한 PO 번호로 확정하고 잔여 수량과 납기별 입하 예정을 SHALL 생성한다.

#### Scenario: 승인 후 PO 확정
- **GIVEN** 구매 문서의 필수 승인이 완료되고 공급사·가격·납기·수령 창고가 유효하다
- **WHEN** 인가된 사용자 또는 ProcessGPT가 PO를 확정한다
- **THEN** 시스템은 CONFIRMED_PO로 전환하고 예상 입고를 생성한다
- **AND** 같은 idempotency key의 재시도는 동일 PO를 반환한다

### Requirement: 공급사 통지 (WMS-PO-004)
시스템은 확정 PO를 이메일, 포털, EDI 또는 webhook 채널로 전달할 outbox 메시지를 SHALL 생성한다.

#### Scenario: 외부 통지 실패
- **GIVEN** PO 확정 트랜잭션이 성공했다
- **WHEN** 공급사 채널 전달이 실패한다
- **THEN** 시스템은 PO 확정을 유지하고 통지를 재시도 상태로 기록한다
- **AND** 담당자에게 실패와 다음 재시도 시각을 표시한다

### Requirement: 부분 입고와 주문 잔량 (WMS-PO-005)
시스템은 PO line별 주문·취소·실입고·합격·불합격·반품·미입고 잔량을 SHALL 구분한다.

#### Scenario: 부분 입고
- **GIVEN** PO line 주문 수량이 100이다
- **WHEN** 60을 입고 확정한다
- **THEN** 시스템은 PO를 PARTIALLY_RECEIVED로 표시하고 미입고 잔량 40을 유지한다
- **AND** 이후 입고는 잔량과 허용 초과 범위를 기준으로 검증한다

### Requirement: 확정 PO 변경 통제 (WMS-PO-006)
시스템은 확정 PO의 가격·수량·납기 변경 이력과 재승인 필요 여부를 SHALL 관리한다.

#### Scenario: 중요 조건 변경
- **GIVEN** 확정 PO의 수량 증가가 승인 임계값을 넘는다
- **WHEN** 구매 담당자가 변경안을 제출한다
- **THEN** 시스템은 기존 확정 버전을 보존하고 변경 버전을 승인 대기로 만든다
- **AND** 승인 전에는 신규 수량을 입하 예정에 반영하지 않는다

### Requirement: 취소와 종료 (WMS-PO-007)
시스템은 입고되지 않은 잔량의 취소와 모든 line 처리 후 PO 종료를 SHALL 지원한다.

#### Scenario: 일부 입고 후 잔량 취소
- **GIVEN** PO가 부분 입고 상태이고 열린 입고 작업이 없다
- **WHEN** 인가된 사용자가 사유와 함께 잔량을 취소한다
- **THEN** 시스템은 입고된 수량을 보존하고 잔량만 취소한다
- **AND** 연결된 재보충 수요를 다시 계산한다

