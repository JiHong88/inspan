# Node 휴지통·복원·완전 삭제

Node 삭제 의미와 실행 계약이다. **참조 조회, 일반 삭제, 선택 복원,
완전 삭제를 다룬다. 분할·병합은 별도 [재배분 실행 계약](node-restructuring-execution.md)을 따른다.**
전체 ChangeSet [rollback](rollback.md)은 선택 복원과 별개다.

## 사용 흐름

```bash
inspan references n_REPLACE_WITH_ACTUAL_ID
inspan delete n_REPLACE_WITH_ACTUAL_ID --out delete-prepared.json
# 준비 결과의 범위·영향·정책을 검토하고 필요한 실제 승인을 받는다.
inspan apply delete-prepared.json --approval delete-approval.json
inspan trash
inspan restore t_REPLACE_WITH_ACTUAL_ID --out restore-prepared.json
inspan apply restore-prepared.json --approval restore-approval.json

# 현재 모델 또는 휴지통의 Node와 Core가 관리하는 과거 원문까지 제거한다.
inspan delete n_REPLACE_WITH_ACTUAL_ID --permanent --out erase-prepared.json
inspan apply erase-prepared.json --approval erase-approval.json
inspan erasure --node n_REPLACE_WITH_ACTUAL_ID
# 중단 시 결과에 나온 실제 er_ ID로 남은 삭제를 완료한다.
inspan recover er_REPLACE_WITH_ACTUAL_ID
```

프로젝트 안에서 실행하거나 `--project /path/to/app`을 지정한다. `delete`·`restore`는
준비만 하고 `apply`가 기록한다. `approvalRequirement.required: false`일 때만 승인 파일을
생략한다. `--permanent`는 승인·참조·충돌 검사를 우회하는 force 옵션이 아니다.
영구 소거의 AI 승인은 유효한 `approval.aiScope: all`에서만 가능하다. `approve --ai NAME --reason TEXT --evidence REF DESC`로
준비 요청을 승인하고 `apply`하며, 영수증과 결정 피드에 AI 이름·범위·근거를 남긴다. 소거는 되돌릴 수 없고 피드도 rollback 명령을 만들지 않는다.

## 일반 삭제와 선택 복원

- Compiler의 `delete_node`는 Node delete와 trash create를 한 ChangeSet으로 만든다.
  `.inspan/trash/nodes/<trashId>.json`에 정확한 삭제 직전 Node와 `deletedBy`를 보관한다.
  휴지통은 cache가 아닌 검증·저널·이력·복구 대상이다. 휴지통 Node는 현재 모델 조회(`get`·`context` 등)에 없으므로
  그 ID나 key를 조회하면 "unknown node" 뒤에 휴지통 ID와 `inspan trash`·`inspan restore` 명령을 덧붙인다.
- live 목록·검색·그래프·변경 전파에서는 빠진다. `deprecated`는 live 설계 상태이므로
  휴지통과 다르다. 기존 Node ID는 은퇴한 뒤에도 일반 create에 재사용하지 않는다.
- `restore_node`는 `trashId`·`expectedRevision`으로 항목을 선택한다. Core가 **같은 Node ID,
  증가한 revision, draft 상태**를 만들고 해당 휴지통 항목을 함께 제거한다.
  Node ID/key 충돌은 덮어쓰지 않는다. 복원 내용·최종 ID를 Agent가 직접 만들지 않는다.
- 휴지통 Node의 key는 live key와 함께 예약한다. 삭제 뒤 대체 Node를 만들어도 새 key를 받으므로
  선택 복원과 삭제 ChangeSet rollback이 막히지 않는다. 외부 편집으로 생긴 live/trash key 충돌은
  `validate`가 경고하며 그 live Node를 삭제해야 복원할 수 있다.
- 옛 Edge·View·Artifact 연결은 자동으로 되살리지 않는다. 현재 필요한 연결을 명시한
  Proposal에 복원과 관계 변경을 함께 넣을 수 있다.
- Node 하나 복원은 원래 삭제 ChangeSet 전체 rollback이 아니다. 전체 rollback은 당시의
  연결 변경도 포함하므로 현재 상태·참조·이력 검사를 별도로 통과해야 한다.
  복원·보정·재복원에서도 revision이 증가하며 휴지통의 삭제 원인은 현재 보정 ID를 가리킨다.

일반 삭제 전에 **모든 현재 참조를 명시적으로 이동·제거**해야 한다. 남은 참조가 하나라도
있으면 최종 모델 검증에서 전체를 거부한다. `inspan delete`는 관계를 자동 삭제하지 않으므로
참조가 있는 경우 Modeling Proposal에서 Node 삭제와 참조 재배분을 함께 계획한다. `inspan delete`(`prepare_node_deletion`)는
compile이 참조 때문에 거부하면 `REFERENCES_REMAIN`으로 바꿔 거부하고(현재 모델이 깨졌으면 그 거부가 먼저다) 남은 참조와 정리 방법을 메시지에 적는다.
공유 Artifact의 무관한 binding과 실제 소스 파일, 계속 쓰는 다른 Node는 보존한다.

Node·휴지통·연결·ChangeSet·검증 기록은 Apply 트랜잭션 하나로 함께 처리한다.
완료 전 실패는 변경 전 상태로 복구한다. 외부 수정과 충돌하면 덮어쓰지 않는다.

## 완전 삭제의 정확한 범위

완전 삭제는 일반 ChangeSet과 구분한 `prepared_erasure` 요청이다. 현재 참조가 없어야 하며
필요한 참조 정리는 먼저 별도 승인·Apply로 완료한다. 현재 모델·휴지통뿐 아니라 보존된
실패 시도까지 조사하고, 다음 파일 변경 목록과 전후 해시를 승인 대상에 포함한다.
준비 결과의 `reviews`는 삭제할 검토 기록 수, 문맥만 공유해 보존하는 기록 수,
체인이 지워지는 `(changeSetId, nodeId)` 범위를 요약한다.

| Core가 관리하는 데이터 | 처리 |
| --- | --- |
| live Node와 모든 해당 휴지통 항목 | 원문 제거 |
| ChangeSet의 해당 Node/trash data·Patch·복원 정보 | payload 없는 `erased` 연산으로 대체 |
| transactions의 모든 해당 before/after 스냅샷 | 원문·복원 해시 제거, 소거 표시 |
| 해당 변경의 원인·영향 설명, 검증 설명 | 해당 Node를 대상으로 했거나 영향 후보로 기록한 트랜잭션은 경고·사유·오류 메시지 전체 제거, 그 밖의 트랜잭션은 Node ID를 담은 경고 줄만 제거하고 나머지 바이트는 보존. 구조적 식별 정보 유지 |
| 무관한 트랜잭션의 경고·검증 보고서 | 보고서의 해당 Node 항목과 해당 ID를 언급한 경고 줄만 제거. 나머지 경고와 해당 Node가 없던 저널의 바이트는 그대로 보존 |
| 해당 Node가 후보이거나 해당 Node를 다룬 ChangeSet의 영향 검토 | 이전 기록을 포함한 검토 체인 제거 |
| 다른 후보의 검토 기록 | 사유·근거·후속 대상에 해당 ID가 있는 기록과 그 후속만 제거(체인 뒷부분만 지워지는 범위도 `deletedScopes`에 포함). 문맥(ID·revision·hash)에만 포함된 기록은 체인을 끊지 않도록 보존. ID 없이 제목·본문만 인용한 다른 후보의 기록은 감지하지 못하므로 보장 범위 밖이다 |
| 설계만 바뀐 재관찰의 근거(`designChange`)가 있는 Artifact 관찰 기록 | 근거가 해당 ID를 담았거나(이유 문장, 해당 Node의 검토), 해당 Node를 다룬 ChangeSet의 검토나 이번에 지우는 검토 기록을 인용했거나, 직전 기록 뒤 해당 Node의 문맥 항목이 바뀐 때 준 이유(`reason`)인 기록과 그 후속을 제거. 그 관찰을 파일 근거(`artifactEvidence`)로 쓴 검토 기록과 그 후속, 그 관찰에 묶인 테스트 실행 기록도 제거하고, 지운 검토를 인용한 관찰도 같은 규칙으로 지운다. 근거 없는(바이트·해시만 있는) 관찰과 다른 Node의 변경에 준 이유는 보존. ID 없이 옮긴 문장은 검토 기록처럼 보장 범위 밖이다 |
| 해당 Node의 중요 값 유지 기록(`important-kept/`) | 그 Node를 가리키는(`nodeId`) 기록 전부 제거. 값·`why`·요청의 말을 담기 때문이다 |
| cache와 알려진 Core 임시 파일 | 파생·잔여 데이터 제거 |
| `.DS_Store`·`Thumbs.db`·`desktop.ini`·`._*` | 읽거나 지우지 않음. 그 외 미지 파일은 경로를 지목해 거부하므로 제거 후 다시 준비한다 |
| 다른 Node의 data·Patch·스냅샷 | 보존, 실제 Diff 조회 가능 |

`repair` 저널([복구](repair.md))의 깨진 before는 decode하지 않는다. 대상은 그 경로 repair 연산의 `targetId`로 정한다.

- 소거할 Node의 repair 항목은 before·after 전체를 지우고 `erased`만 남긴다(`beforeOpaque` 표시도 지운다). prepared
  `repairs[]`의 그 Node 항목도 지운다. 다른 항목은 값을 두고 그 ID를 담은 오류 줄만 지운다.
- 다른 레코드의 repair 항목은 바이트 그대로 둔다(opaque before 포함). repair의 before는 정책 판정의 Node 버전이 아니다.
- 다른 레코드의 repair before가 이 Node이거나 그 복사본이면 `UNSUPPORTED_OPERATION`으로 거부한다. 지우면 그 repair의
  `beforeFileHash`가 깨지기 때문이다.
  - 읽히는 레코드(문자열 `id`가 있는 객체)는 구조로 본다. 자기 또는 감싼 `node`의 `id`가 이 Node이거나 `key`가 이 Node의 key면
    거부한다. 경로와 상관없다(Edge 파일에 복사한 Node도 거부). 산문 속 id·key는 일반 이력처럼 보지 않는다.
  - 그 밖의 before(JSON이 아님, 객체가 아님, 문자열 id 없음)는 바이트 검색이다. Node 경로의 id, 어느 경로든 key(`"KEY"`)가 있으면
    거부한다(fail closed). Edge·View before의 Node id는 참조라 허용한다.
- 이 Node의 중복 id 사본을 지운 discard 항목(같은 ChangeSet의 파일 이름으로 찾는다)은 before 전체를 지우고 `erased`만 남긴다.
  다른 레코드의 discard before는 위 repair before처럼 검사한다.
- 이 Node의 휴지통 항목을 고친 repair 항목(after의 `node.id`가 이 Node)도 전체를 지우고 `erased`(entity `trash`)만 남긴다. 연산과
  `repairs[]` 항목도 지운다. Artifact repair는 참조만 담아 다른 레코드의 repair처럼 둔다.
- 소거된 Node는 repair 대상이 아니다(`--check`·`inspan repair`·`replace_*`·`--discard`·Engine 모두 거부).

검토 근거가 제거된 후보는 `erased_evidence`로 표시한다. 검토한 적이 없거나 검증이
통과한 것으로 표시하지 않는다. 다른 Node의 독립적인 본문이나 Edge 설명에 복사한 문장은
소유자를 판별할 수 없으므로 일괄 문자열 삭제하지 않는다. 삭제 대상의 원문·구조화 이력
범위를 지우는 기능이지 프로젝트 전체의 의미 기반 개인정보 탐지 기능은 아니다.

완료 후 남는 것은 Node ID 재사용 방지용 tombstone(`schemaVersion`, `nodeId`, `erasureId`),
삭제 ID·시간·승인·처리한 경로/해시 등 감사 정보다. 완료 영수증에는 Node 원문이나 복원용
출력 본문을 남기지 않는다. 과거 승인 requestHash는 고쳐서 새 승인처럼 만들지 않는다.
정제된 저널은 다시 쓴 `manifestHash`로 검사한다.

원문이 제거된 **전체 ChangeSet은 rollback할 수 없다**. 일부 연산만 몰래 복구하지 않는다.
소거 대상이 없는 독립 ChangeSet의 Diff·rollback은 유지한다. 삭제 후 ID를 재발급하거나
소거된 연산을 일반 Apply에 넣어 부활시킬 수 없다.

원본 `inputs/`, 사용자가 내보낸 Proposal·준비 요청, 앱 소스, Git·백업·외부 사본은 범위 밖이다.
`git-links/`의 연결 기록은 본문을 복제하지 않아 최소 식별자·해시를 보존한다. 소거된 ChangeSet의
Git 본문은 자동 조회하지 않고 `history_erased`로 표시한다. 소거 전 준비 요청은 새 기록에 사용할 수 없다.
해당 디렉터리의 미완료 `.inspan-*.tmp`도 Core 소거 범위에 포함한다. [Git 계약](git-integration.md)을 따른다.
파일시스템의 과거 블록이나 스냅샷까지 지우는 디스크 보안 삭제를 보장하지 않는다.

## 완전 삭제의 중단 복구

원문을 되살리는 복구 사본은 만들지 않는다. 적용 전에 전체 결과의 Schema·그래프·이력
정합성을 검사하고, 해시와 **원문을 제거한 출력만** 담은 저널을 먼저 기록한다.

1. 저널 게시 전 실패: 원본을 변경하지 않는다.
2. 저널 게시 후 실패·프로세스 중단: 일반 Core 접근을 막고 `recover er_…`로 남은 삭제를 완료한다.
3. 외부 파일이 예상 전/후 상태와 다르면 `conflicted`로 보존하며 임의 덮어쓰기하지 않는다.
4. 모든 결과 확인 후 완료 마커를 기록하고 복구용 출력 본문을 영수증에서 제거한다.

완료한 삭제의 동일 요청 재실행은 중복 삭제하지 않는다. 이 흐름은 되돌리는 rollback과
다르며, 승인된 삭제가 일부 실행된 뒤 취소하여 원문을 복원하는 기능은 없다.
여러 파일의 rename을 전체 원자적 변경이라고 주장하지 않는다.

## API

```python
from inspan.core.node_trash import prepare_node_deletion, prepare_node_restore
from inspan.core.apply_engine import apply_changeset, recover_transaction
from inspan.core.query import ModelQuery
from inspan.core.erasure import get_erasure_status

store = "/path/to/app/.inspan"
prepared = prepare_node_deletion(store, node_id)  # permanent=True이면 별도 소거 요청
# 필요한 실제 승인 후 apply_changeset(store, prepared, approval)
entries = ModelQuery(store).get_trash()
# prepare_node_restore(store, entries[0]["id"])
```

프로젝트의 승인 모드와 위험 정책을 사용한다. 완전 삭제는 현재 Config와 보관된 Node 버전들의
레이어 정책 중 더 엄격한 요구를 따른다. Autonomous에서도 별도 위험 승인 요구를 우회하지 않는다.
준비 후 관리 대상 파일이나 정책이 달라지면 다시 준비·검토해야 한다.

휴지통·소거 요청·소거 영수증·tombstone은 `schemas/v0.0.1`의 `trash`·`prepared-erasure`·`erasure-event`·
`erasure-tombstone` 계약이다. 외부 런타임 의존성은 없다.

## 참조 조회와 분할·병합

`ModelQuery.get_node_references(node_id)` / `inspan references <ID>`는 Node revision/hash와
모든 참조의 `entity`, `targetId`, JSON Pointer `path`, 소유 문서 revision/hash를 반환한다.
모든 Edge의 from/to·상태·종류, View의 반복 등장 위치, Artifact binding을 포함한다.
정렬된 조회 시점 스냅샷이며 의미적 영향이나 미등록 연결의 완전성을 증명하지 않는다.

분할·병합은 계속되는 책임의 ID를 유지한다(`A → A + 새 B`, `A + B → A`). 일반 Proposal 연산에
`restructuring` 배정 계획을 붙이고 `inspan restructure-context`로 공유 문서의 모든 참조와
source 버전을 조회한다. 책임 배정·참조별 결정·watchPaths·Artifact binding의 최종 결과를
Compiler와 Apply가 대조한다. 의미 검토는 별도로 남기며 소비자 본문의 옛 책임 설명도 확인한다.
폐기한 의존성을 현재 그래프에 남기지 않는다. [실행·승인·보정 계약](node-restructuring-execution.md)을 따른다.
완전 삭제 시 해당 Node가 참여한 재배분 설명·경로·해시도 제거하고 ID 관계와 소거 표시만 남긴다.

[test_node_deletion.py](../tests/test_node_deletion.py)는 연결 재배분, 원문 제거, 무관한 이력
보존, 매 파일 경계 실패, 실제 프로세스 종료, 복구 재중단·외부 충돌을 임시 파일시스템에서 검사한다.
macOS·Linux·Windows CI 실행은 [CI 워크플로](../.github/workflows/core.yml)를 따른다.
전원 장애·대형 이력의 성능은 검사하지 않는다.

## 초안 정리에서의 삭제

settle의 trash도 일반 delete_node를 사용한다. `into`는 Edge·View·Artifact 참조 이동 연산을 만들며 최종 그래프 검사를 통과해야 한다. 확정 이력이 없는 draft는 deprecate 대신 trash로 정리한다. 열린 질문·중요 값·골격이 있으면 그 효과에 맞는 승인이 필요하다. [정리 절차](scan-workflow.md)를 따른다.
