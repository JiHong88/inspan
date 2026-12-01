# Data contracts

## 코어 모델

1. **Node**: 설계 내용의 유일한 원본. 각 Node는 독립 파일, 내부 `id`는 영구 식별자, `key`는 읽기용 별칭.
2. **Edge**: Node와 Node 사이 연결의 유일한 원본. `from`은 의존하는 노드, `to`는 의존 대상. `related_to`만 대칭 참조로 해석하되 저장 순서는 정규화하여 중복 방지.
3. **View**: 표시할 Node ID/순서만 기록. 콘텐츠 복제 불가.
4. **ChangeSet**: 변경 계획과 영향 후보/승인·검증 결과를 연결한 작업 단위. 적용 완료된 이력은 임의 수정하지 않고 새 ChangeSet으로 보정.
5. **Artifact**: 구현 파일의 경로·종류와 Node binding을 등록. 파일 관찰과 검증 보고는 별도 기록하며 파일 본문을 모델에 복제하지 않음.
6. **Config**: 프로젝트 메타데이터·승인·검증 정책. 모든 프로젝트 데이터와 설정은 JSON이며 YAML·Markdown과 양방향 동기화하지 않음.

## 식별자 및 버전

- `schemaVersion`: 각 데이터 계약의 구조 버전. `schemas/`에 계약마다 스키마가 하나 있고, 모든 계약(중첩된 `restructuring` 계획 포함)이 `0.0.1`을 쓴다. 다른 값은 스키마 오류(`'0.0.1' was expected`)로 거부한다. 패키지 버전·모델 `revision`과 별도다. 스키마 파일의 위치 변경이나 패키지 배포는 이 값을 바꾸지 않는다. 다른 규격 지원에는 기존 기록의 호환성과 변환 경로를 별도로 정해야 한다.
- `id`: 불변, 경로/레이어/파일 이름에 의존하지 않음. 예시는 읽기 쉬운 짧은 ID이며 Compiler는 Proposal ID와 operation ID를 바탕으로 UUID5 기반 ID를 발급한다. 최종 발급은 Core가 담당한다.
- `key`: 프로젝트 내 유일한 표시용 별칭이며 참조 식별자가 아니다. Core는 생성 시 config `keyScheme`(`sequential` 기본 `DOM-001`, `hashed` `DOM-3F9A`)으로 발급한다. 바꾸는 길은 중복 key 복구(rekey)뿐이고, 옛 key는 선택 필드 `keyAliases`에 남아 조회에서 계속 풀린다([복구](repair.md#중복-key-새-key-발급rekey)). 휴지통 Node의 key와 모든 `keyAliases`도 예약하므로 새 Node에 재발급하지 않는다. live/trash key 충돌은 `validate`가 경고로 보고한다.
- `revision`: Node·Edge·View·Artifact·Config에 부여되며 엔진이 변경 확정 시 1 증가, 외부 패치가 수동으로 올릴 수 없음.
- 모든 참조는 `key`나 제목이 아닌 `id`를 사용.
- Node lifecycle은 별도 `transition_node` 제안으로 변경한다. 내용 수정 시 review/approved는 draft로 복귀하며, lifecycle과 실행 승인·의미 검증은 독립이다. [실행 규칙](apply-engine.md#node-설계-상태-전환)을 따른다.

## Edge의 변경 영향

| type | `from` → `to` 의미 | `to` 변경 시 |
| --- | --- | --- |
| `depends_on` | from depends on to | from 재검토 |
| `implements` | from implements to | from 구현 검토 |
| `verifies` | from verifies to | from 검증 재실행 후보 |
| `constrained_by` | from constrained by to | from 제약 검토 |
| `related_to` | 방향 없는 참고 연결 | 자동 변경 전파 금지 |

- `confirmed` Edge만 자동 영향 **후보** 탐색의 근거로 사용하며 `suggested` Edge는 경고/검토 대상으로 표시. Compiler는 suggested Edge로만 닿는 Node를 `impacts`가 아닌 경고로 나열하고, Query API는 `include_suggested=True`로 `basis: suggested` 후보를 덧붙인다.
- `watchPaths`가 정의되면 `to` Node 내에서 해당 JSON Pointer 경로가 변경된 경우만 그 Edge가 직접 영향 후보. 미정의 시 의미 있는 내용 변경은 모두 대상.
- lifecycle 전환·내용 수정 후 draft 복귀는 Node 전체의 상태 변경이므로 content watchPaths에 한정하지 않고 확정 의존 관계를 검토한다.
- **후보 탐색과 수정 실행은 다른 단계**. 자동 전파 경로상의 모든 Node를 무조건 수정하지 않는다.
- 참조 무결성·중복 ID/Edge·자기 의존·순환 관계는 JSON Schema만으로 확인할 수 없고 코어의 그래프 무결성 검사가 필요. 이는 AI의 의미적 설계 검토와 별개다.
- 순환은 `related_to`를 제외한 모든 `confirmed` 타입을 합친 하나의 방향 그래프에서 검사한다. `implements`와 `verifies`처럼 타입이 섞인 왕복도 순환이다. Compiler와 Apply는 최종 그래프에서 검사하며 기존 순환은 그 Edge를 끊는 Proposal로 해소한다.
- `suggested`/`rejected` Edge를 `confirmed`로 올리는 `update_edge`(`edge.confirm`)는 데이터를 잃지 않으므로 `destructive_change`가 아니다. Balanced는 확정 관계 생성과 같이 `confirmed_relationship` 사유로 승인을 요구하고, Autonomous는 정책 범위 안에서 자동 적용할 수 있다. 파괴적 변경은 영향을 전파하는 확정 Edge의 삭제나 `confirmed` 해제, endpoint·유형 변경이다. `suggested` Edge의 거절·삭제, 근거·`watchPaths` 수정은 아니다.
- Node 문서의 정규 JSON 크기는 `validation.maxNodeBytes`(기본 262144)를 넘을 수 없다. Compiler는 거부하고 `validate`는 기존 데이터를 경고한다.
- `related_to`는 조회 시 양방향으로 다루지만 영향 전파는 하지 않는다.
- `update_edge`는 ID·출처를 유지하며 연결·유형·상태·근거·watchPaths를 수정한다. 이전·최종 그래프의 영향과 변경 전후 endpoint의 승인 정책을 함께 평가한다. Node 내용·상태를 자동 수정하지 않는다.
- watchPaths는 유효한 JSON Pointer의 고유 배열이다. `~0`/`~1` 이스케이프와 빈 문자열(전체 문서)을 허용하며 잘못된 이스케이프·빈 배열은 거부한다. 필드 제거는 경로 제한 해제다.
- Edge ID가 같아도 관계는 revision에 따라 달라질 수 있다. 과거 전파 경로는 당시 변경 이력과 저널의 전후 Edge를 기준으로 해석한다. [수정 규칙](apply-engine.md#edge-관계-수정)을 따른다.

## View 변경

View 생성·수정·삭제는 동일한 Proposal/Apply 트랜잭션으로 처리한다. 전후 참조 Node의 정책을
적용하지만 View 편집 자체를 Node 설계 변경으로 전파하지 않는다. Node 변경 후에도 참조와
View revision은 유지한다. 섹션별 중복 ID는 거부하고 여러 섹션·View에서의 재사용은 허용한다.
Query의 `get_view`/`get_views`로 참조를 조회하며 출력 렌더링은 별도다.
[View 실행 계약](apply-engine.md#view-생성수정삭제)을 참고한다.

## Config 변경

`config.json`은 고정 대상 `project`로 조회·수정한다. `update_config`는 기존 Config Schema와
revision/hash를 검사하고 다른 모델과 같은 트랜잭션·이력·중단 복구를 사용한다. Config create/delete는
Apply 범위 밖이다(init이 만들며 `--mode` 또는 `--preset`이 시작 승인 정책을 정한다,
[시작 프리셋](cli.md#시작-프리셋)). 변경 전 기본 모드·전체 레이어 정책으로 승인하고 새 승인 정책은 다음 ChangeSet부터
적용한다. 보호를 해제하는 선택 필드 추가도 정책 완화로 검사한다. Config 자체는 Node 영향 전파를
시작하지 않는다. [상세 실행 계약](apply-engine.md#config-변경)을 따른다.

선택 필드 `approval.requiresExplicitApprovalForOperations`는 작업별 명시 승인을 추가한다.
기존 정책과 OR로 결합하며 생략/빈 목록이면 작업별 추가 승인이 없다. 작업 분류는 검증한 전후
효과로 Core가 계산한다. 목록 축소도 정책 완화로 검사하고 현재 변경에는 기존 목록을 적용한다.
[20개 지원 작업과 복원·rollback 분류](operation-approval.md)를 따른다.

선택 필드 `approval.deferReview {maxOpen, destructive}`는 모드가 승인을 요구한 요청을 먼저 적용하고 사람이 나중에 검토하게 한다
(`approvalRequirement.deferral`, ChangeSet `approval.status: deferred`). 추가·완화는 정책 완화로 검사한다. 수락 기록은
`.inspan/change-reviews/<chg>/crv_*.json`([change-review.schema.json](../schemas/change-review.schema.json))에 추가만 하고
모델 스냅샷에 들지 않는다. [사후 검토](operation-approval.md#사후-검토-loop-모드)를 따른다. `destructive: block`이면
`destructive_change`와 `weakens_rule`(규칙 Node의 삭제·deprecated 전환·설계 값 수정이나 제거) 요청은 미루지 않는다.
루프 모드에서 관찰 경로는 호출자의 `--reason`을 받지 않고 영향 검토나 통과 테스트 실행만 근거로 받는다
([세션 밖 커밋](artifacts.md#세션-밖-커밋)). config 선택 필드 `ai.writeWait`(0..120초)는 `--wait` 없는 쓰기 명령의 gate 대기다.
선택 필드 `ai.decisionsReport`(boolean, 기본 true)가 false면 확인되지 않은 AI 결정을 보고하라는 한 줄(`reportLine`·`decisionsReport`)을 빼고,
결정 목록과 승인은 그대로다. 이 값은 저널에 기록된 config 쓰기(`inspan config`)와 같을 때만 따르고, 손으로 고친 config.json 값은 무시한다([decisions](cli.md#ai-결정-모드-config-ai-decides-decisions)).

선택 필드 `approval.decider`(`person`|`ai`, 없으면 `person`)와 `approval.aiScope`(`standard`|`all`, 없으면 `standard`)는
[AI 결정 모드](operation-approval.md#ai-결정-모드)를 정한다. `standard`는 중요 값·Config·repair·영구 소거 등 보호된 결정을 사람에게 남긴다.
`all`은 그 승인도 AI 이름·이유·근거를 기록해 내리도록 위임한다. `inspan config ai-decides on --scope all`로 명시적으로 켠다.
활성화와 범위 확대는 변경 전 정책으로 평가하므로 `standard` 또는 사람 모드에서 사람의 터미널 승인이 필요하다.
새 Config가 자기 요청의 승인 권한을 만들지 않는다. 이미 유효한 `all`에서 후속 Config 변경은 기존 전체 범위의 AI 승인 경로를 따른다.
명시적 거절과 무결성·참조·해시·증거 검사는 범위와 관계없이 유지하며, 사람의 확인 기록을 AI가 대신 만들지는 않는다. 남아 있는
`approval.important`는 Core가 무시하고 `inspan validate`가 `IMPORTANT_SETTING_IGNORED`로 알린다. 저널에 커밋된 요청의
`humanTerminal`에 든 `approval.important`는 스키마가 받아 그대로 읽고, Core가 새로 붙이지는 않는다. Core는
config.json 바이트가 저널 머리와 같을 때만 `ai`와 그 범위를 인정한다(Core 밖 편집으로 권한을 넓힐 수 없음). 이 모드에서만 쓰이는 선택 필드:

- prepared-apply `approvalRequirement.aiDecision {decidable, rules, notDecidable, scope?}`(승인이 필요하고 decider가 `ai`일 때)와 `humanTerminal`.
  전체 범위이면 `scope: all`이며, AI 승인 파일·ChangeSet `approval`와 결정 피드 항목에도 그 범위를 기록한다.
- 승인·ChangeSet `approval`의 `approvedVia: ai_decision`과 `reason`·`evidence[{reference, description}]`(1..20). `ai_decision`이면
  `approvedBy`가 `ai:<이름>`이고 둘 다 필수다. change-review `reviewedVia: ai_decision`도 같다. 사람 승인의 `reason`은 그 사람의 말이고,
  중요 값을 깨는 요청의 `approvedVia: non_interactive` 승인에는 필요하다([운영 승인](operation-approval.md#중요-값-important_change)).
- Proposal·ChangeSet 최상위 `aiDecisions[]`(≤50): `{kind: conflict|question, decidedBy: ai:<이름>, decision, reason, evidence, nodeId·conflictId | questionId·batchId?}`.
  decider가 `ai`가 아니면 `AI_DECIDES_OFF`, 쓰기와 맞지 않으면 `AI_DECISION_MISMATCH`·`AI_DECISION_UNRECORDED`로 compile을 거부한다.
  decider가 `ai`이면 Proposal이 해결하는 모든 충돌이 `ai:` `decidedBy`와 `aiDecisions` 항목을 가져야 한다(`AI_DECISION_UNRECORDED`).
- 충돌 항목 `resolution.decidedBy`(≤200자).
- 사람의 확인 기록 `.inspan/decision-acks/dack_*.json`([decision-ack.schema.json](../schemas/decision-ack.schema.json)): 추가만 하고
  모델 스냅샷에 들지 않는다([AI 결정 피드](history.md#ai-결정-피드)).
- 중요 값 유지 기록 `.inspan/important-kept/ik_*.json`([important-kept.schema.json](../schemas/important-kept.schema.json)): 요청이 바꾸라고 한
  중요 값을 세션·AI·사람이 유지했다는 기록. 추가만 하고 모델 스냅샷에 들지 않으며, Node 완전 삭제가 그 Node의 기록을 지운다([중요 값 이력](history.md#중요-값-이력)).

## Content 확장

- 공통 Node envelope는 `schemas/node.schema.json`으로 검증.
- 타입별 세부 `content`는 정확한 `layer + type` → 버전 있는 내장 스키마로 추가 검증.
- 기본 `L1/domain_rule`은 `core.state-machine@0.0.1`이다. 선택 Config
  `validation.contentSchemas`로 `core.description`·`core.acceptance-criteria`와 상태 없는 규칙용
  `core.business-rule`·`core.permission-matrix`·`core.policy`도 연결할 수 있다.
- `init`은 새 프로젝트의 Config에 타입 카탈로그의 모든 (layer, type) 연결을 쓴다. 기존 프로젝트는
  `update_config`로 고를 때까지 그대로다([새 프로젝트의 연결](content-schemas.md#새-프로젝트의-연결)).
- 미등록은 기본 경고·미검증이며 `unmappedContent: error`로 거부할 수 있다. 없는 버전·중복 연결은 오류다.
- 이전 승인 정책으로 허가하고 최종 content 정책으로 전체 live 모델을 검사한다. 설정만 바뀌어도
  관련 검토 최신성을 다시 판단하며 Node revision/내용/Edge는 자동 변경하지 않는다.
- 검증 기록은 Node revision과 schemaId/version/hash·추가 검사 버전을 연결한다. [조회 API](content-schemas.md)를 따른다.
- 정형화된 필드와 자연어 설명은 `content` 내부에 함께 보관할 수 있음.

## 출력 언어 정책

- 기계용 출력(stdout/stderr JSON, `validate`·`quality`·오류 응답)은 영어로 고정한다. 로케일별 메시지 번역은 범위 밖이다.
- 계약은 `code`, `ruleId`, `status` 같은 값과 필드 이름이다. 호스트 AI와 스크립트는 이 값으로 분기한다.
- `message`·`suggestion`·경고 문장은 사람이 읽는 비계약 자유 문자열이다. 문구는 예고 없이 바뀔 수 있으며 파싱 대상이 아니다.
- 사람용 보고는 Renderer 출력이나 호스트 AI가 사용자의 언어로 옮긴다. Core는 번역하지 않는다.
- 계약 문서는 한국어, Agent 지침과 README 영어판은 영어다. 두 README는 기능·명령·한계를 같은 내용으로 유지한다.

## 검증과 기록

- 프로젝트별 모델링 지침은 기존 Node가 본문을 소유하고 선택한 View가 참조한다.
  `get_agent_context` / `agent context`는 현재 근거를 읽으며 새 저장 모델·의존성·승인 권한을 만들지 않는다.
  revision/hash·생략 본문·deprecated 제외를 확인하고 변경 후 다시 읽는다. [조회 계약](project-modeling-guidance.md)을 따른다.
- JSON Schema로 형태를 검증한 뒤 그래프 무결성, 승인 정책, 의미적 설계·구현 검증을 구분하여 수행.
- `inspect_quality` / `inspan quality`는 기존 구조 검증 후 별도의 품질 경고를 조회한다. 구조 오류를
  경고로 낮추지 않으며, 품질 경고는 승인·Apply 정책이나 모델을 바꾸지 않는다. 경고가 없어도
  의미·구현은 unverified다. [읽기 전용 보고 계약](design-quality.md)을 따른다. `not_checked` 보고에만 선택 필드
  `reason`과 `brokenRecordCount`가 있다(`reported`에는 둘 다 금지).
- `.inspan/cache`는 파생 인덱스만(`cache/transactions-index.json`). 재생성 가능한 캐시를 유일한 원본으로 사용하지 않음. 손상·부재 시 저널·원본 파일에서 다시 만들고, 쓸 수 없어도 작업은 실패하지 않음.
- 구현 파일·테스트 연결과 관찰은 [Artifact 계약](artifacts.md), 실제 검사와 보고 순서는 [구현 작업 흐름](implementation-workflow.md)으로 분리.
- 테스트 실행 기록([test-run.schema.json](../schemas/test-run.schema.json))의 `summary`는 실행 보고와 기록의 `request` 두 곳 모두
  선택 필드 `failures`(문자열 1–200개, 각 1–500자)를 가진다. 세션이 보고한 실패 테스트 이름이며 Core는 출력에서 뽑지 않는다.
  요청과 기록의 `request`는 선택 `coverage{changeSetIds, nodeIds, artifactIds, observations, designHash}`로 실제 실행 전에 고정한
  여러 변경의 검증 범위를 담을 수 있다. 기존 기록에는 필수가 아니며 스키마 버전은 유지한다. [테스트 근거](code-linking.md#테스트-근거)를 따른다.
- 외부 JSON 수정을 미검토 변경으로 가져와 ChangeSet으로 통합하지 않음. Core는 준비 이후의 외부 변경을 해시 충돌로 감지하며 자동으로 승인 이력을 만들지 않음.

이력 기록은 Apply가 소유하고 `HistoryQuery`는 기존 ChangeSet·저널·검증 스냅샷을 읽는다.
조회 중 과거 기록을 수정하거나 현재 모델로 과거 상태를 추정하지 않는다. 직접 수정·영향 후보·
승인 대상·실패 시도를 구분하며 당시 Edge 버전이 없는 전파 근거는 불완전하다고 표시한다.
완료 저널 없는 기록에는 실제 전후 Diff를 만들지 않는다. [History 조회 계약](history.md)을 따른다.

완료 변경의 보정은 새 ChangeSet의 `reverts`로 연결한다. 저널 근거와 현재 상태로 전체 역연산을
재구성한다. restore·Node delete는 검증된 전체 보정 또는 Core가 구성한 휴지통 쌍에서만 실행한다.
revision은 증가하고 복원 Node는 draft다. 원래 이력과 승인 기록을 보존하고 현재 정책으로
새 승인을 평가한다. [rollback 실행 계약](rollback.md)을 따른다.

일반 삭제는 별도 휴지통으로 보관하고 현재 Edge/View/Artifact 참조를 모두 명시적으로
처리한다. 선택 복원은 같은 ID·증가한 revision·draft이며 옛 연결을 자동 복원하지 않는다.
명시적 완전 삭제는 별도 `prepared_erasure`로 Core 소유 원문·Patch·복구 사본을 소거한다.
최소 감사 정보와 ID 예약만 남기고 중단 시 삭제 완료 방향으로 복구한다. 소거된 전체
ChangeSet rollback은 거부한다. [삭제 범위](node-restructuring.md)를 따른다.

분할·병합은 기존 연산에 선택적 `restructuring` 계획을 붙인다. 계속되는 Node ID를
유지하며 전후 content 책임과 공유 문서의 모든 참조를 배정한다. Compiler·Apply가 독립적으로
source/참조 버전과 최종 결과를 검사한다. 승계 기록은 현재 의존 Edge를 대신하지 않으며
완전 삭제 때 관련 설명을 소거한다. [재배분 계약](node-restructuring-execution.md)을 따른다.

영향 후보의 처리 판단·근거·후속 완료 변경·검증 보고는 별도 계약으로 추가 기록한다.
Node·Edge 및 기존 ChangeSet·validation을 덮어쓰지 않는다. 현재 의존 문맥이 달라지면
재검토하며 보고된 검증 결과와 Core 구조 검증을 구분한다. [영향 처리 계약](impact-review.md)을 따른다.

## 실행 계약

- 실행 데이터(준비 요청·승인·실행 결과·저널·검증 보고)도 `schemas`에서 정의.
- 완료 이력의 참조는 과거 상태를 가리킬 수 있음. 미적용 계획의 오래된 참조·revision은 경고이며 실행할 때 Apply가 다시 검사.
- 구조 검사 통과와 의미/구현 검증을 구분. 성공한 적용은 `applied`이고 전체 검증은 `unverified`로 유지.
- 상세 승인·잠금·저널·복구 계약은 [Apply Engine](apply-engine.md)에 정의.
- prepared-apply는 선택 필드로 repair를 담는다: 최상위 `repairs[]`(경로·상태·원인·처음 오류·
  `byteHash`·`size`·`headTransactionId`·`revision {from, to}`·`changes`·`journalChanges`), `approvalRequirement.alwaysExplicit`,
  `balancedReviewReasons`의 `repair`, `operationReview`의 `node|edge|view|artifact|trash|config.repair`. Core가 쓰는 repair 요청에는 항상
  `repairs`가 있다. [깨진 레코드 복구](apply-engine.md#깨진-레코드-복구repair)를 따른다.
  영구 소거는 소거한 Node의 `repairs[]` 항목을 지우고(남는 것이 없으면 키도), 다른 항목에서는 그 ID를 담은 오류 줄만 지운다.

- ChangeSet `trigger`는 변경 시작 원인 타입(`entity`)과 대상(`targetId`)을 사용하므로 그래프 간선(Edge) 자체만 수정하는 변경도 표현 가능.
- ChangeSet의 선택 필드 `proposalHash`(`^[a-f0-9]{64}`)는 compile이 넣는 원본 Proposal의 `document_hash`다. 요청 해시에 들어가고 적용 기록에
  남는다. 같은 Proposal의 재시도를 `ALREADY_APPLIED`로, 같은 `proposalId`의 다른 내용을 `PROPOSAL_ID_REUSED`로 가른다
  ([재시도와 proposalHash](proposal-compiler.md#재시도와-proposalhash)). 없는 기록(rollback·Core가 만든 ChangeSet, 옛 기록)도 유효하다.
- Proposal과 ChangeSet의 선택 필드 `externalRefs`는 Inspan 밖 티켓·링크다: 1–20개, 서로 다른 문자열, 각각 공백 없는 1–200자.
  compile이 Proposal의 값을 ChangeSet에 복사하고 `inspan log --ref`가 정확히 같은 값으로 거른다. 요청 해시에 들어가고 어떤 규칙도 읽지 않는다
  ([티켓 연결](proposal-compiler.md#티켓-연결-externalrefs)).

## 설계의 확정 정도와 스캔 기록

`standing`은 `confirmed`·`draft`·`estimate`·`deprecated`로 계산하며 저장된 lifecycle을 대체하지 않는다. 열린 구조화 `x-inferred`가 있는 draft는 estimate다. `x-skeleton`·`x-slot`은 계획한 설계 자리, `x-draftHold`는 Core가 이력 스탬프를 붙인 보류다. ChangeSet의 Node 생성·수정 연산은 `basis`·`sourceRefs`를 보존한다. 답 입력과 `.inspan/audits/`의 감사 기록은 각각 answers·audit-record 스키마를 따른다. 필드와 호환성은 [스캔 계약](scan-workflow.md)을 따른다.
