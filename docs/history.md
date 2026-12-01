# History 조회 — log, trace, diff, export

`HistoryQuery`는 저장된 ChangeSet과 실행 저널을 읽는다. 현재 모델로 과거 변경을
재실행하지 않으며 조회 중 모델·이력·검증 기록을 수정하지 않는다. 별도의 이력 사본은
저장하지 않는다. 목록 조회는 저널 헤더를 요약한
파생 인덱스 `cache/transactions-index.json`(`model_store.transaction_index`)을 쓰고 갱신할 수 있다.
이 파일은 지워도 저널에서 다시 만들며 이력의 근거가 아니다.

## CLI와 Python API

```bash
inspan log --project /path/to/my-project
inspan log --node n_REPLACE_WITH_ACTUAL_ID --limit 10 --offset 0
inspan log --entity edge --target e_REPLACE_WITH_ACTUAL_ID
inspan log --entity artifact --target a_REPLACE_WITH_ACTUAL_ID
inspan log --entity config --target project
inspan log --ref JIRA-123
inspan trace chg_REPLACE_WITH_ACTUAL_ID
inspan diff chg_REPLACE_WITH_ACTUAL_ID
inspan diff chg_REPLACE_WITH_ACTUAL_ID --entity node --target n_REPLACE_WITH_ACTUAL_ID
inspan export --out design-feed.jsonl
inspan export --since tx_REPLACE_WITH_CURSOR --entity node,edge
```

프로젝트 밖에서는 각 명령에 `--project`를 지정한다. ID는 모델 조회 또는 `log`에서
가져온다. 현재 삭제된 Edge·View·Artifact와 과거 참조도 기록이 남아 있으면 조회할 수 있다.
출력은 JSON이다.
Artifact의 전후 binding도 `log --node`의 관련 이력에 포함한다. 파일 바이트 관찰은 별도
`artifact-observation show`로 조회하며 모델 변경 저널에 섞지 않는다.

```python
from inspan.core.history import HistoryQuery, HistoryError

history = HistoryQuery("/path/to/my-project/.inspan")
page = history.list_changes(node_id="n_REPLACE_WITH_ACTUAL_ID", limit=10)
detail = history.trace("chg_REPLACE_WITH_ACTUAL_ID")
delta = history.diff("chg_REPLACE_WITH_ACTUAL_ID", entity="config", target_id="project")
```

생성할 때 Core 읽기 gate를 획득하고 한 시점의 기록을 읽는다. 사용 중인 잠금은
`STORE_BUSY`, 미완료·손상된 저널은 `RECOVERY_REQUIRED`로 차단한다. 이후 호출은 그
메모리 스냅샷을 조회하고 복사본을 반환한다. 새로운 적용을 보려면 새 인스턴스를 만든다.
현재 Node 내용이 손상되어도 이력 자체의 근거는 조회할 수 있지만, 저장소 경로 보호와
미완료 트랜잭션 차단을 우회하지 않는다. 조회는 현재 모델의 정합성 검사가 아니다.

`committed_snapshot(change_set_id)`는 완료 ChangeSet·transaction ID와 모델 파일별
검증된 전후 데이터·해시를 복사본으로 반환한다. 완료 저널이 없으면 `HISTORY_UNAVAILABLE`로
거부한다. 이 API는 보정 계획에 사용할 읽기 근거이며 파일 복원·실행 승인을 수행하지 않는다.
`node_sides(change_set_id, node_ids)`는 그 완료 저널이 쓴 Node의 `{Node ID: (before, after)}`를 복사본으로 반환한다(없던 쪽은 None,
완전 삭제된 파일과 repair 파일은 빠진다). [중요 값 이력](#중요-값-이력)이 읽는다.

## log — 무엇이 기록되어 있는가

`list_changes(*, node_id=None, entity=None, target_id=None, limit=20, offset=0, summary=False, ref=None)`은
`{items, total, offset, limit, hasMore}`를 반환한다. 필터 적용 후 페이지를 나누며
limit은 1–100, offset은 0 이상 정수다. entity는 node/edge/view/artifact/trash/config이고 target은
entity와 함께 사용한다. `--node`는 `--entity node --target …`의 단축형이며 함께 쓰지 않는다.
`ref`(CLI `--ref REF`)는 ChangeSet `externalRefs`에 REF가 그대로 든 항목만 남긴다(접두사가 아닌 정확한 일치). 다른 필터와 함께 쓴다.
빈 문자열은 `INVALID_QUERY`다. `externalRefs`는 Proposal의 티켓·링크를 compile이 복사한 값이다([규칙](proposal-compiler.md#티켓-연결-externalrefs)).

항목마다 변경 ID·원인·연산 요약·영향 Node·승인·검증 상태·실행 시도와 `externalRefs`(없으면 `[]`)를 반환한다.
`status`는 ChangeSet에 저장된 상태다. 실제 실행 근거는 별도 필드로 구분한다.

| 필드 | 의미 |
| --- | --- |
| `executionStatus: committed` | 완료 저널과 전후 스냅샷을 확인함 |
| `executionStatus: rolled_back` | 실행 시도가 복원 완료됐고 완료 저널은 없음 |
| `executionStatus: not_recorded` | ChangeSet 파일만 있고 실행 저널은 없음 |
| `source` | 선택한 기록의 위치: changeset, journal, attempt |
| `snapshotsAvailable` | 완료 저널의 실제 전후 데이터 사용 가능 여부 |
| `transactions` | 각 시도의 ID·상태·생성 시각·요청 해시·기록된 오류 |

`approval.status: deferred`(승인 없이 적용한 사후 검토 대상)인 committed 항목에만 `review: {state: open|accepted|reverted, …}`를
더한다. 수락 기록(`.inspan/change-reviews/`)과 rollback의 `reverts`에서 그때그때 계산하며 `trace` 결과에도 같은 `review`가 붙는다
([사후 검토](operation-approval.md#사후-검토-loop-모드)).

저널 없는 `applied` 기록을 실행 검증 완료로 바꾸지 않는다. 실패 후 재시도는
한 ChangeSet 아래 여러 transaction으로 묶고 완료된 시도의 결과를 선택한다.
정렬은 적용 시각, 없으면 최근 시도 시각, 없으면 ChangeSet 생성 시각 내림차순이다.
같은 시각은 완료 저널의 manifest `createdAt`(마이크로초) 내림차순, 그다음 ID 내림차순이며, 이 순서가 인과관계를 증명하지 않는다.

필터는 현재 그래프가 아닌 기록된 연관성을 찾는다. `matches`로 이유를 구분한다.

| 역할 | 근거 |
| --- | --- |
| `operation` / `trigger` | 직접 연산 대상 / 변경 시작 대상 |
| `impact` / `impact_reference` | 영향 후보 Node / viaEdgeIds 또는 impactHops에 기록된 Edge |
| `approval_scope` | 당시 준비 요청의 승인 대상 Node |
| `edge_endpoint` / `view_reference` | 기록된 전후 Edge의 endpoint / View의 Node 참조 |
| `attempt_…` | 실행 시도에 담긴 계획·정책·영향; 완료된 변경과 구분 |

여러 역할이 함께 나올 수 있다. 실패한 시도에만 포함됐던 Node도 검색되지만
`attempt_operation`을 실제 수정으로 해석하지 않는다. `impact`·`approval_scope` 역시
해당 Node의 수정이나 검증 완료를 뜻하지 않는다. Config 변경을 모든 Node의 변경으로
확장하지 않는다. 오래된 기록은 보존된 정보 안에서만 연관성을 찾을 수 있다.

`summary=True`(CLI `--summary`)는 log·trace·diff 공통으로 큰 목록을 개수로 줄인다.
- log·trace: ChangeSet의 `operations` 대신 `operationCount`·`operationCounts`(`entity.action`별), log 항목은 `impactNodeIds` 대신 `impactCount`.
- diff: 파일마다 `path`·전후 해시·`changes` 대신 `changeCount`·`changedPaths`, 최상위에 `fileCount`·`fileCounts`.
- 전체 근거가 필요하면 `--summary` 없이 다시 조회한다. `has_change_set(id)`는 ChangeSet 파일·실행 시도·완료 저널 중 하나라도 있는지만 답한다.

## trace — 왜 변경됐고 어떤 근거가 있는가

`trace(change_set_id, route=None, summary=False)`는 선택한 전체 ChangeSet, 시도별 원래 계획·승인 요구·승인 기록·
준비 영향·상태 전환·경고와 완료 당시 검증 보고서(쓴 Node 행과 `coverage`)를 반환한다. 현재 정책으로 과거의
승인을 다시 판정하지 않는다. 구조 검사 통과와 의미·구현 `unverified`를 그대로 유지한다.

`impactEvidence`는 기록된 영향과 `viaEdgeIds`를 보여준다. **viaEdgeIds는 순서 있는
전체 전파 경로가 아니다.** 그 트랜잭션에서 변경된 Edge만 저널에 전후 버전이 있으므로
`edgeEvidence.snapshotAvailable`을 확인한다. 변경되지 않았던 Edge는 당시 버전이 없을
수 있다. 오늘의 Edge를 읽어 과거 연결로 대신하거나 모든 경로를 복원했다고 주장하지 않는다.

Core가 계산한 경로는 hop 표 하나(`impactHops`)로 남는다([형식](apply-engine.md)).
- 각 후보의 `edgeEvidence`는 그 Node에서 나가는 hop만 담고, `impactHopEvidence`가 모든 hop을 Edge 스냅샷과 함께 한 번씩 준다.
- `trace --route <nodeId>`(`trace(id, route=…)`)는 후보 하나의 전체 경로 `route: {nodeId, source, hops, edgeIds}`를 더한다.
  경로는 hop closure다(`source: impactHops`). `viaEdgeIds`가 있는 후보는 `source: viaEdgeIds`, `hops: []`다.
  후보가 아니면 `NOT_IMPACT_CANDIDATE`.

`operationLinks`는 명시된 `causedByOperationId`만, `relatedChangeSets`는 기록된 `reverts`
연결만 반환한다. 같은 Node를 수정했다거나 시간이 이어진다는 이유로 원인 관계를 만들지
않는다. 없는 관련 ChangeSet은 `targetAvailable: false`로 남긴다. 이 조회는 rollback을
실행하지 않으며 기록된 Git Commit도 Git 저장소에서 확인하거나 생성하지 않는다.
로컬 커밋 검증과 별도 연결 기록은 [Git API](git-integration.md)를 사용한다.

## diff — 적용 당시 실제 변경 전후

`diff(change_set_id, *, entity=None, target_id=None, summary=False)`은 완료 저널의 바이트 스냅샷으로
Node·Edge·View·Artifact·휴지통 항목(`trash`)·Config의 변경을 계산한다. 나중에 모델이 수정·삭제되어도 결과는 같다.
실제 파일 경로, operation ID, 전후 바이트 해시·revision과 필드별 `changes`를 반환한다.
내부 ChangeSet·validation 파일은 설계 Diff에 섞지 않는다.

- 객체는 JSON Pointer로 비교하며 `~`와 `/`를 이스케이프한다.
- 배열은 순서 이동을 독립 수정으로 오해하지 않도록 배열 전체 값으로 비교한다.
- `beforeExists`/`afterExists`로 없는 필드와 JSON null을 구분하고 true와 1도 구분한다.
- 엔티티 생성·삭제는 문서 루트 경로 `""`로 표시한다. 내용이 같아도 revision 차이는 남는다.
- 필터에 맞는 실제 연산이 없으면 `available: true, files: []`다.
- `repair` 연산은 문서 전체 한 항목(`""`)으로 보인다. 바꾼 before가 JSON이 아니면(`beforeOpaque`) before는
  `{"opaque": true, "byteHash": …}`이고 `beforeRevision`은 null이다. `committed_snapshot`도 같은 표시를 쓴다. trace는 before 값을
  보이지 않고 시도마다 prepared 요청의 `repairs[]` 요약(바이트 해시, 오류, 두 diff, `droppedEdits`)을 보인다.
  repair ChangeSet의 trace는 `rollbackAvailable: false`다(repair는 되돌리지 않는다).
- discard 연산의 `targetId`는 파일 이름(stem)이다. diff 항목은 사본이 가졌던 id를 `recordId`로 함께 보이고,
  `--target`은 stem과 `recordId` 둘 다 맞춘다(`log --node`와 같은 기준).
  바꾼 before는 옛 끝점·View 소속의 근거로 쓰지 않는다(`log --node`).

완료 저널이 없는 계획·옛 이력·복원된 실패 시도는 `available: false`, 빈 files, 이유를
반환한다. 계획의 Patch나 오늘의 모델로 추측하지 않는다. 이 응답도 조회 성공이므로
CLI 종료 코드는 0이다. Diff는 표시용 데이터이며 실행 가능한 JSON Patch나 복구 계획이 아니다.

## export — 검색 색인·RAG용 JSON Lines

`inspan export [--since CURSOR] [--entity node,edge,view] [--out FILE]`(`core.export.export_events(project, since=None,
entities=('node','edge','view'))`)은 현재 Node·Edge·View를 JSON Lines로 낸다. 읽기 gate 아래에서 읽고 아무것도 쓰지 않는다.
출력은 항상 JSON Lines이고 `exitCode` 줄은 없다. `--out`이면 파일에 전부 쓰고(새 파일만, `.inspan` 밖) stdout에는 커서 줄에
`outputPath`를 더한 한 줄만 낸다. GUI의 문서 저장(`POST /api/export`, `gui/export.py`)과는 별개다.

저널 순서는 완료 transaction과 완료된 영구 소거 이벤트를 `createdAt`, 그다음 ID로 정렬한 순서다(`model_store.time_order`).
커서는 그중 가장 새 ID(`tx_…` 또는 `er_…`)이고, 저널이 없으면 null이다.

- `--since` 없음: 살아 있는 레코드마다 upsert 한 줄.
- `--since CURSOR`: 커서 뒤의 완료 transaction이 쓴 경로의 레코드를 현재 상태로 한 번씩 낸다. 파일이 있으면 upsert, 없으면 삭제
  tombstone이다. 커서 뒤의 영구 소거마다 erase 줄을 낸다. 완료 transaction·소거 ID가 아니면 `UNKNOWN_CURSOR`(종료 2, `fix_input`)다.
- `--entity`는 쉼표로 고른 종류만 낸다. 빈 값·중복·다른 종류는 `INVALID_QUERY`다. erase 줄은 node를 고를 때만 나온다.

| 줄 | 필드 |
| --- | --- |
| upsert | `{kind, op: "upsert", id, key?, revision, hash, changeSetId, transactionId, doc}`. `hash`는 `doc`의 `document_hash`다 |
| 삭제 tombstone | `{kind, op: "delete", id, changeSetId, transactionId, trashId?}`. 휴지통으로 간 Node는 `trashId`가 붙는다 |
| erase | `{kind: "node", op: "erase", id, erasureId}`. 소거 tombstone 레코드(`erasures/nodes/`)에서 읽고 내용은 없다 |
| 커서(마지막 줄) | `{kind: "cursor", cursor, count[, skipped]}`. `count`는 앞 줄 수, `skipped`는 id 있는 객체로 읽히지 않은 모델 경로다 |

레코드 줄은 종류(node, edge, view), id 순이다. `changeSetId`·`transactionId`는 그 경로를 마지막으로 쓴 완료 저널이고, 저널이 쓴 적
없는 파일(fixture, Core 밖에서 쓴 파일)은 null이다. Core 밖에서 바꾼 파일은 저널 쓰기가 없어 `--since` 결과에 나오지 않는다.
현재 상태만 내므로 소거된 내용은 어느 줄에도 없다([소거된 Node](rollback.md#완전-삭제와-export)). 소비자는 커서를 저장했다가
다음 `--since`에 넘기고, upsert는 `id`로 덮어쓰고, delete·erase는 지운다.

## AI 결정 피드

`inspan decisions`(`core.ai_decisions.decision_feed`)는 [AI 결정 모드](operation-approval.md#ai-결정-모드)에서 AI가 내린 결정을
저장된 기록에서 매번 다시 계산한다. 별도 피드 파일은 없다. `notifications`는 읽지 않은 기록의 전체·주의·일반 수와 종류·상태별 분포이며 원본 `items`를 줄이지 않는다.
기본 open-items 화면은 이를 작업 목록과 분리해 요약한다. 사람이 확인하지 않은 결정이 있으면 피드의 `reportLine`이 보고에 그대로 옮길 한 줄이다
([decisions](cli.md#ai-결정-모드-config-ai-decides-decisions)).

| `kind` | `decisionId` | 근거 기록 |
| --- | --- | --- |
| `approval` | `<chg>#approval` | ChangeSet `approval`(`approvedVia: ai_decision`), 그리고 Core가 decider를 `ai`로 센 요청의 `approvedVia: non_interactive` 승인(AI가 사람 이름으로 했을 수 있다). 항목에 `approvedVia`·`approvedAt`이 붙고, 커밋한 요청이 중요 값을 바꿨으면(`approvalRequirement.importantChanges`, [운영 승인](operation-approval.md#중요-값-important_change)) `important: true`와 그 `importantChanges`가 붙는다. 텍스트 출력은 `[approval, standing, important]`와 `IMPORTANT_CHANGE:` 줄을 보인다 |
| `conflict`·`question` | `<chg>#d<i>` | ChangeSet `aiDecisions[i]` |
| `change_review` | `crv_…` | `change-reviews/`의 `reviewedVia: ai_decision` 수락 |
| `impact_review` | `ir_…` | `ai:` 이름의 영향 검토, 지금 strict인 층 Node의 `actor.kind: agent` 검토(다른 이름이어도), 그리고 Core가 decider를 `ai`로 세는 동안 바깥 커밋을 인정한 관찰이 인용한 검토(행위자와 상관없이, `subject.outsideCommits`) |
| `observation` | `ao_…` | `designChange.aiDecision`이 있는 관찰 기록([AI 결정](artifacts.md#ai-결정)). `decision`은 `acknowledged`, `subject`는 `artifactId`·`path`·`outsideCommits`, 바깥 커밋을 인정했고 그 파일이 지금 묶인 Node에 중요 값(`x-important`)이 있으면 그 Node ID의 `importantNodeIds` |
| `erasure` | `<er_…>#approval` | 완료 소거의 AI 승인. `scope: all`, `irreversible: true`, `overrideArgv: []`. 삭제한 원문을 복원하지 않음 |
| `audit` | `aud_…` 또는 `av_…` | 표본 시작·판정의 실제 AI 기록. `scope: all`, `recordedVia: ai_decision`, 이유·근거 |

피드 최상위 `scope`는 설정값, `effectiveScope`는 저널로 신뢰한 범위다. 전체 위임으로 승인한 항목은 `scope: all`을 보존한다.
장부·카탈로그의 제외 결정은 해당 입력 문서의 판단 이력에 기록되며 이 피드 등록으로 대체하지 않는다.

`state`는 `standing`, `reverted`(그 ChangeSet이 rollback됨), `superseded`(충돌 항목이 다시 열리거나 바뀜, 같은 Node의 더 새 영향 검토,
같은 파일의 더 새 관찰)다. `overrideArgv`는 뒤집는 줄이다: ChangeSet 결정은 `rollback` 준비, 영향 검토는 사람의 새 `impact-review record`,
관찰은 그 파일을 살펴볼 `artifact-observation show <aid>`. 순서는 `(decidedAt, decisionId)`다.
`decidedAt`은 Core가 결정을 커밋하거나 기록한 시각이다. ChangeSet의 승인과 `aiDecisions`는 커밋한 저널의 `createdAt`(마이크로초, 쓰기 gate 안),
사후 검토·영향 검토·관찰은 기록 시각이다. 승인 파일의 `approvedAt`은 클라이언트가 찍으므로 순서에 쓰지 않는다. 그래서 일찍 만든(또는 날짜를
앞당긴) 승인 파일을 확인 뒤에 적용해도 `--since`와 확인 표시 뒤에 나온다.

사람의 확인(`decisions ack --through <decisionId>`)은 `.inspan/decision-acks/dack_<32hex>.json`([decision-ack 스키마](../schemas/v0.0.1/decision-ack.schema.json))에
추가만 한다. 가장 멀리 간 확인 뒤의 결정이 `unacknowledged`이고 open-items `decisions` 범주가 된다. 확인 기록은 모델 스냅샷 밖이라
revision·저널을 바꾸지 않고, 결정을 승인하거나 되돌리지 않는다. Core가 decider를 `ai`로 세는 동안 확인은 `acknowledgedVia: interactive_tty`만
받는다(`--non-interactive`는 `INVALID_ACK`). 한계: 손으로 쓴 확인 파일이나 승인 파일은 터미널을 주장할 수 있다. 이 장치는 AI 셸의 무인
기록을 막을 뿐 증명은 아니다.

## 중요 값 이력

`inspan important`(`core.important_kept.important_values`)는 중요로 표시된 값(`content.x-important`)마다 이벤트를 시간순으로 보인다.
`marked`·`changed`·`removed`는 그 Node를 쓴 완료 저널의 전후(`node_sides`)에서 다시 계산한다: 앞에 없던 항목이 뒤에 있으면 `marked`, Apply
Engine이 깬다고 판단한 항목(`important.broken_important`)은 `changed`(같은 경로에 새 값과 새 항목) 또는 `removed`이고, 그 ChangeSet의 승인자가
붙는다. `kept`·`kept_by_person`은 유지 기록이다.

유지 기록(`.inspan/important-kept/ik_<32hex>.json`, [important-kept 스키마](../schemas/v0.0.1/important-kept.schema.json))은 요청이 중요 값을
바꾸라고 했지만 그 값을 유지했다는 기록이다: Node ID·key, 항목의 `path`·`value`·`why`·`sourceRefs`, `keptBy`(`ai:<name>`, `session`, 사람 이름)와
`keptByKind`, `keptAt`, 요청의 말(`asked`, `requestedChange`, `requestedValue`), 유지한 이유(`reason`), 티켓(`refs`). `inspan change`(그리고 이를
부르는 `finish`·`fix`)가 중요 값 때문에 종료 4로 멈추면 Core가 항목과 requestHash마다 한 번 쓰고(`recordedVia: change`, `changeSetId`·`requestHash`·
`prepared`): 같은 ChangeSet을 같은 파일에 다시 준비해 그 항목을 같게 바꾸면 같은 기록이고, 다른 요청은 새 기록이라 사람의 줄은 가장 최근
요청을 가리킨다. Proposal을 쓰기 전에 유지했으면
세션이 `inspan important keep`으로 쓰고(`recordedVia: command`), 사람이 유지를 말하면 `--by`로 쓴다(`terminal`: TTY에서 입력했는지). 항목은
(Node, 경로, 값)으로 가린다: 한 경로에 항목이 여럿이면(배열 원소마다 하나) `--value`로 고르고, 기록·해소·사람이 고를 것도 값까지 맞춘다. 추가만 하고 모델 스냅샷·requestHash 밖이라 revision·저널을 바꾸지 않으며 아무것도
승인하지 않는다. 상태는 읽을 때 정한다([cli important](cli.md#중요-값과-유지-기록-important)): 그 뒤 커밋된 ChangeSet의 승인된 요청이 그 항목을
바꾸거나 지웠으면 `changed`·`removed`, 그 뒤 사람의 기록이 있으면 `kept_by_person`, 항목이 사라졌으면 `unmarked`, 아니면 `unresolved`다.
미해결 기록은 `inspan decisions`(`importantKept`), open-items `important`, `inspan context`, `inspan log`(`importantKept`)가 보인다.
Node를 완전 삭제하면([erasure](operation-approval.md)) 그 Node의 기록도 지운다.

## 근거 충돌과 보장 범위

분할·병합의 배정은 `trace`의 `changeSet.restructuring`에 보존한다. `log --node`는
수정되지 않은 source/target과 공유 참조 문맥도 `restructuring_context`로 찾는다.
이 기록은 현재 의존 Edge나 검증 통과 상태가 아니다. 전체 rollback은 `reverts`로 연결한다.
완전 삭제 시 관련 배정의 설명·경로·버전/해시를 제거하고 식별 관계와 `erased: true`만 남긴다.
별도 참조를 유지해 과거 영향을 현재 의무로 만들지 않는다. [재배분 계약](node-restructuring-execution.md)을 따른다.

명시적 완전 삭제 후 해당 Node/trash 연산은 payload 없는 `action: erased`로 남는다.
Diff는 해당 항목만 `available: false`, `reason: permanently_deleted`로 표시하고 다른 Node의
실제 Diff는 보존한다. trace/log의 `erasedNodeIds`와 `rollbackAvailable`로 소거 범위를 확인한다.
원문이 제거된 ChangeSet 전체 rollback은 불가능하며 독립 변경의 rollback은 유지한다.
repair ChangeSet에서도 같다. 소거된 Node의 repair 항목은 `erased`로, 같은 repair의 다른 레코드는 opaque 표시 그대로 보인다.
휴지통 포함 이력은 `--entity trash`와 Node 필터로 찾을 수 있다.

소거된 과거 requestHash·승인 값은 원래 값을 보존한다. 현재 정제된 본문을 원래
승인으로 다시 해싱하지 않는다. 정제된 저널은 다른 저널처럼 `manifestHash`로 검사한다.
제거한 영향 검토 근거는 `erased_evidence`로 표시한다. `erasure` 조회는 미완료 소거 중에도
상태와 처리 경로를 반환한다. [삭제 범위와 복구 계약](node-restructuring.md)을 따른다.

완료 저널은 `load_manifest`가 확인한 체크섬(`manifestHash`)이 내용 전체를 덮는다. 스냅샷은 파일 이름이 아니라
기록 정체성(entity, ID)으로 찾는다. 같은 ChangeSet에 여러 완료 저널이 있으면 임의로 선택하지 않는다.
체크섬은 서명이나 사용자 인증이 아니며 모든 파일을 함께 조작한 공격을 증명하는 수단은 아니다.

검사 시점은 두 단계다. `HistoryQuery` 생성과 필터 없는 `list_changes`(`inspan log`)는 기록된
ChangeSet 파일과 [파생 transaction 인덱스](apply-engine.md#저장-구조)만 읽는다. 이 단계에서도
중복 ChangeSet ID, 한 ChangeSet의 여러 완료 저널, ChangeSet 파일·validation 파일이 없다는 경고는
잡는다. ChangeSet 파일이 있으면 그것이 기록이다. 완료 저널의 전후 바이트 스냅샷
복호는 그 ChangeSet의 근거를 처음 쓰는 시점(`trace`, `diff`,
`committed_snapshot`, entity/Node 필터가 있는 `list_changes`)에 수행하며 조회당 한 번만 한다.
따라서 무관한 손상 저널의 `INVALID_HISTORY`는 목록이 아니라 해당 항목에 접근할 때 난다.
`verify()`는 모든 시도와 완료 저널을 즉시 전부 검사하며, 영구 소거는 이 경로로 손상된 이력을
먼저 거부한다. gate의 manifest 헤더 검사는 모든 저널에 적용된다.

| 상황 | 결과 |
| --- | --- |
| 완료 ChangeSet 파일이 없지만 저널 사본이 있음 | 저널 사본과 trace 경고; 파일을 복원하지 않음 |
| 별도 validation 파일이 없음 | 완료 저널의 보고서와 trace 경고 |
| 중복 ID·유효하지 않은 기록·서로 맞지 않는 근거 | `INVALID_HISTORY`(저널 스냅샷 문제는 해당 ChangeSet 접근 시) 또는 gate의 `RECOVERY_REQUIRED` |
| 없는 변경 ID / 잘못된 필터·페이지 | `UNKNOWN_CHANGESET` / `INVALID_QUERY` |
| export의 없는 커서 | `UNKNOWN_CURSOR` |

오류는 CLI에서 종료 코드 2와 구조화된 오류를 반환한다. 조회가 원본을 고치거나 이력을
새로 쓰지 않는다. 저널 생성 전 거부된 요청, 미기록 사용자 판단, 의미적 후속 검증 결과는
이 조회로 알아낼 수 없다. 완료 변경의 보정은 별도 [rollback API](rollback.md)를 사용한다.
영향 처리 상태는 별도 [추적 API](impact-review.md) 또는 `inspan trace <ID> --reviews`로
조회한다. 이 옵션만 유효한 현재 모델을 요구하며 원래의 검증 보고서를 바꾸지 않는다.
커밋 연결은 별도 [Git API](git-integration.md)로 제공하며(`inspan trace <ID> --git`이 기록된 연결과 현재 상태를 덧붙인다) History API의 동작을 바꾸지 않는다.
전체 과거 그래프 복원은 하지 않는다.

실행 근거는 [History 테스트](../tests/test_history.py), [export 테스트](../tests/test_export.py)와 [테스트 계약](../tests/README.md),
저널의 생성·복구 책임은 [Apply Engine](apply-engine.md)을 참고한다.

## 출처·draft 구간·감사

ChangeSet 생성·수정 연산의 basis·sourceRefs는 스캔 출처 판정과 감사 모집단의 근거다. `draft_age`는 커밋 순서와 lifecycle 사건으로 나이를 계산하며 모호한 update·restore에서만 저널 전후를 읽는다. `HistoryQuery(index=False)`는 파생 transaction index 쓰기를 생략한다. 감사 기록은 Apply snapshot 밖의 `.inspan/audits/`에 있으며 rollback하지 않는다. [구간·보류·감사 규칙](scan-workflow.md)을 참고한다.
