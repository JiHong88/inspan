# Implementation Artifact 연결과 파일 관찰

구현 파일은 정식 Artifact 모델(연결)과 별도 파일 관찰 기록(바이트 기준선)으로 추적한다. 연결의 수정·승계·승인·복구는
모델 변경과 같은 흐름을 따른다. 외부 런타임 의존성은 없다.

## 책임과 저장 위치

- `.inspan/model/artifacts/a_<ID>.json`: 파일 하나의 안정된 ID, revision, 상대 경로와 Node 연결.
  Node→Node 관계는 기존 Edge가 소유한다. Artifact는 여덟 번째 레이어가 아니다.
- `.inspan/artifact-observations/<Artifact ID>/ao_<UUID>.json`: 당시 Artifact revision/hash,
  관련 설계 문맥, SHA-256 바이트 해시·크기와 기록 시각. 소스 내용은 복제하지 않는다.
- 실제 코드·테스트는 사용자 프로젝트의 기존 위치에 둔다. Core·Schema·지침은 설치 패키지에 있다.
  registry 변경·삭제·rollback은 실제 파일의 수정·이동·삭제·복원이 아니다.

```json
{
  "schemaVersion": "0.0.1",
  "id": "a_example",
  "revision": 1,
  "path": "src/todo.js",
  "bindings": [
    {
      "nodeId": "n_feature",
      "relation": "implements",
      "status": "confirmed",
      "reason": "할 일 추가 규칙을 구현하는 파일"
    }
  ]
}
```

설명용 데이터이며 실제 ID는 Core가 발급한다. 선택 필드 `description`을 둘 수 있다(`inspan:generated`로 시작하면 [생성 문서 표지](#생성-문서-표지)).
한 파일을 여러 Node에 연결하고, 한 Node를 여러 파일에 연결할 수 있다. 관계는
`implements|verifies`와 `follows`(규칙 준수)·`deviates`(알고 어김, `reason`에 이유)·`consumes`(구현하지 않는 계약 사용), 상태는 `suggested|confirmed`다. `verifies`는 테스트 통과를 뜻하지 않는다.
파일 상태는 `condition: {state: dead|stale, reason}`으로 둔다([규칙](code-linking.md#연결-관계-확장과-규칙-범위)).
`implements`·`consumes` binding은 선택 필드 `gap: {kind: partial|mismatch|broken, evidence?: read|executed, detail}`로 구현이 모자란 점을
적는다(다른 관계에 두면 스키마 오류. [규칙](code-linking.md#연결-관계-확장과-규칙-범위)). `gap`은 중복 판정 키에 들지 않는다.
같은 `(nodeId, relation, unitId, nodePath)` 바인딩 중복을 거부한다(`artifact_model.binding_key`). 같은 Node·relation이라도 unit이나 nodePath가 다르면 허용하고, 파일 전체 바인딩과 unit 바인딩이 겹치는 것은 품질 경고(`artifact.binding_overlap`)다. 빈 bindings는 연결 없는 파일 등록을 뜻한다.

파일마다 하나의 Artifact를 사용한다. 대소문자나 Unicode 정규화만 다른 경로도 충돌로 거부해
운영체제 이동 시 같은 파일에 별도 ID가 생기지 않게 한다. 저장한 경로를 임의로 고치지는 않는다.
ID는 파일 이동 메타데이터 수정에도 유지한다. 내용 해시로 이동·복사·동일 책임을 추론하지 않는다.
파일이 없어도 설계 등록은 가능하며 관찰 상태는 missing이다. 일반 validate는 파일을 읽지 않는다.

## Proposal → 승인 → Apply

| Proposal action | 추가 필드 | 변경 범위 |
| --- | --- | --- |
| `create_artifact` | `tempId`, `artifact: {path, bindings, description?, units?, condition?}`, `forChangeSet?`·`forNodes?`(basis `authored`) | Core가 ID·revision 1·단위 ID 발급 |
| `update_artifact` | `artifactId`, `expectedRevision`, `changes`, `forChangeSet?`·`forNodes?`(basis `authored`) | `/path`, `/description`, `/condition`, `/units`, `/bindings`와 그 하위(단위의 `id`·`kind` 제외) |
| `delete_artifact` | `artifactId`, `expectedRevision` | 등록 메타데이터 제거 |

공통 `opId/action/reason/basis`와 선택 `sourceRefs`(최대 50개, compile이 ChangeSet 연산에 복사)는 Node·Edge 연산과 같은 Proposal 계약을 따른다. Patch는 add/replace/remove이며
하나의 Artifact에 한 연산만 허용한다. 현재 revision·beforeHash, 최종 Schema·경로·Node 참조·
중복을 다시 검사한다. 같은 Proposal의 새 Node를 `tmp:`로 연결할 수 있다. 임시 ID는
bindings의 nodeId 위치에서만 해석하며 경로·설명·근거 문자열은 그대로 둔다. inferred 연산은
binding을 확정하지 않는다(create는 전부, update는 새로 확정하려는 binding을 suggested로 두고 compile 경고를 낸다. 이미 confirmed인 Node·관계를 `unitId`·`nodePath`로 좁히는 것은 그대로 둔다).
기존 연결 확정은 실제 근거에 따른 명시적 수정으로 제안한다. 호스트 AI가 이번 작업에서 직접 쓴 파일은 basis `authored`와
선택 필드 `forChangeSet`으로 등록한다([basis별 규칙](proposal-compiler.md#artifact-연산의-basis)).

### 코드만 고친 연결: forNodes

설계가 이미 맞고 코드만 고친 경우(`inspan fix`, `finish --bind`로 이 ChangeSet이 건드리지 않은 Node를 지정)에는 basis `authored`
연산에 `forNodes`(Node ID 배열)를 단다. 그 Node들에 대한 confirmed binding도 authored 범위가 된다. 조건은 셋이다.

- Node는 살아 있어야 한다(아니면 compile `FIX_NODE_INVALID`). 범위가 되는 것은 구현 레이어(`implementation.layers`, 기본 L3–L6) Node뿐이다.
  그 밖의 Node(테스트가 확인하는 업무 규칙)는 경고 `fix_node_reviewed`와 함께 받되 범위를 주지 않아, 그 binding은 일반 confirmed binding처럼
  검토된다(`finish --bind`는 이 호출의 AI 결정이 있을 때만 쓴다).
- 파일은 미등록이거나, 최신 관찰과 바이트가 달라야 한다(Core가 확인하는 '고친 파일'의 근거). 관찰과 바이트가 같으면 `FIX_FILE_UNWRITTEN`.
- 등록됐지만 한 번도 관찰되지 않은 파일은 Core가 편집 여부를 알 수 없다. compile은 경고 `fix_binding_reviewed`를 내고 `nodeIds`를
  기록하지 않으므로 그 binding은 일반 confirmed binding처럼 검토된다.

ChangeSet 연산에는 `authoredFor: {changeSetId, nodeIds}`로 남는다. Apply(prepare 포함)는 `nodeIds`를 믿지 않고 범위를 다시 계산한다:
파일 근거(새로 만드는 Artifact이거나 지금 바이트가 최신 관찰과 다름)가 다시 확인될 때만, 적용 뒤에도 살아 있는 구현 레이어 Node를 범위에 넣는다.
고친 파일에 그 Node의 `deviates` binding이 있으면 `inspan fix`·`inspan finish`의 `--bind PATH=follows:KEY`(또는 `implements:KEY`)는 그 binding 자리를
`follows`로 바꾸는 `replace` 연산을 쓴다(같은 unit·nodePath, 옛 이유는 새 `reason`에 남김). 범위 안이면 Balanced는 이 교체도 추가
작업으로 본다([authored binding](operation-approval.md#authored-binding)).
ChangeSet에 손으로 넣은 `nodeIds`나, compile 뒤 파일이 관찰된 바이트로 돌아간 경우 그 binding은 일반 confirmed binding처럼 검토된다. strict 레이어, `requiresExplicitApprovalForOperations`의 artifact 연산, 기존 binding의 변경·삭제는 그대로 승인 대상이다.

예시 operation(기존 Proposal의 operations에 포함):

```json
{
  "opId": "op_register_todo",
  "action": "create_artifact",
  "basis": "source_explicit",
  "reason": "읽은 구현에서 담당 설계를 확인했다.",
  "tempId": "tmp:todo_file",
  "artifact": {
    "path": "src/todo.js",
    "bindings": [{"nodeId": "tmp:todo_feature", "relation": "implements", "status": "confirmed", "reason": "할 일 추가 구현"}]
  }
}
```

`tmp:todo_feature`는 **같은 Proposal의 create_node**가 정의해야 한다.
조회한 기존 Node ID도 사용할 수 있다. 이미 등록된 파일은 새 Artifact를 만들지 말고 수정한다.
책임 이전 시 바뀌는 binding만 재배분하고 남는 책임·소비자·테스트 연결을 함께 확인한다.

- 변경 **전후** 연결 Node의 정책을 모두 검사한다. Strict는 승인, Balanced는 `artifact_change`
  사유로 승인(등록·단위·`suggested` binding만 더하는 추가 작업은 suggested Edge처럼 자동,
  [기준](apply-engine.md#balanced의-자동-적용-기준). 범위 안의 authored confirmed binding도 자동,
  [authored binding](operation-approval.md#authored-binding)), Autonomous는 기존 레이어·위험 정책을 따른다.
  `test` 단위 이름 바꾸기도 단위 수정이다([Artifact 정책 범위](operation-approval.md#artifact-정책-범위)). Artifact는 설계 내용이 아닌 추적 기록이므로 수정·삭제가 destructive_change는 아니다.
  예외는 confirmed `verifies` binding 수를 줄이는 변경(등록 삭제, binding 제거·확정 해제)이다. Node가 테스트된다는 근거가 사라지므로
  `destructive_change`다. 커밋으로 테스트 파일을 지우고 등록을 정리하는 경로가 autonomous 층에서 승인 없이 지나가지 않는다.
- Artifact 변경은 Node 내용·lifecycle·revision을 바꾸거나 Node 영향 전파를 새로 만들지 않는다.
  기존 검토의 파일 연결 범위가 달라지면 아래 최신성 검사에서 드러난다.
- Node·Edge·View·Artifact·Config를 같은 ChangeSet에서 변경할 수 있다. 같은 저널로 공동 적용·
  실패 복원·재시작 복구를 수행한다. `log/diff --entity artifact`, `log --node`로 전후 연결을 추적한다.
- 완료 변경의 전체 rollback도 메타데이터를 보정한다. 복원 Artifact의 ID는 유지하고 revision은
  증가한다. 만들어진 Node의 보정 삭제가 남은 Artifact 참조를 끊으면 전체를 거부한다.
- 관찰 기록은 승인이나 모델 변경이 아니다. 관찰 자체는 준비된 Apply 요청을 바꾸지 않는다.

## 파일 관찰 API와 CLI

```python
from inspan.core.query import ModelQuery
from inspan.core.artifact_observation import (
    record_artifact_observation, record_artifact_observations, get_artifact_status,
)
query = ModelQuery(store)  # store = 사용자의 .inspan 경로
artifact = query.get_artifact(artifact_id)
files = query.get_artifacts(node_id=node_id)  # path=상대경로 필터도 가능
receipt = record_artifact_observation(store, artifact_id)
batch = record_artifact_observations(store, states=['unobserved'])
status = get_artifact_status(store, artifact_id)
```

```bash
inspan artifacts --node n_REPLACE_WITH_ACTUAL_ID
inspan artifact a_REPLACE_WITH_ACTUAL_ID
inspan artifact-observation record a_REPLACE_WITH_ACTUAL_ID
inspan artifact-observation show a_REPLACE_WITH_ACTUAL_ID
inspan artifact-observation record --state unobserved            # 묶음: 관찰 없는 등록 파일 전부
inspan artifact-observation record a_ONE a_TWO --path 'src/**'   # ID 여러 개·경로 glob·상태
inspan artifact-observation record a_REPLACE_WITH_ACTUAL_ID --impact-review ir_REPLACE_WITH_ACTUAL_ID   # 설계만 바뀐 파일
inspan artifact-observation record a_REPLACE_WITH_ACTUAL_ID --reason "규칙 문구만 바뀌었고 이 파일은 한도 값을 읽지 않는다"
```

`record`는 쓰기 잠금 안에서 설계를 읽고 파일 해시를 계산해 관찰 하나를 바로 기록한다(`status: recorded`). 최신 관찰이
이미 `current`인 파일은 새 기록 없이 그 기록을 돌려준다(`status: current`). 없는 등록은 `MISSING_ARTIFACT`다.
생성 문서는 `GENERATED_DOC`(`nextArgv`: `inspan render --doc PATH`)으로 거부한다.

**묶음**: ID를 둘 이상 주거나 `--path <glob>`(반복, `**` 지원)·`--state unobserved|changed`(반복)를 주면 한 번의 설계
읽기와 쓰기 잠금 하나 안에서 고른 파일을 파일마다 따로 기록한다(한 트랜잭션이 아님). 이름을 준 ID는 상태와 관계없이
고르고, 필터는 `--state`가 없으면 `unobserved`·`changed`(current가 아닌 파일)를 고른다. 파일이 없거나 읽을 수 없는
등록과 생성 문서(`generated_doc`, 이름을 준 ID도)는 `skipped`에 남는다. 관찰 이력을 읽을 수 없는 등록은 필터로 고른 경우 `skipped`(`unreadable_history`, `reason`에
오류 코드)에 남고, 이름을 준 ID는 그 ID와 경로를 붙인 오류로 실패한다. 영수증은 `kind: artifact_observation_batch_receipt`,
`status: recorded | partial | failed`, 파일별 `results`(`recorded`·`current`·`error`), `skipped`, `counts`다. 기록하지 못한
파일은 `results`에 오류로 남고 나머지는 기록한다. CLI는 `status`가 `recorded`가 아니면 종료 코드 1이다. scan으로 대량
등록한 뒤의 기준선이나, 고친 파일 여러 개의 재관찰에 쓴다. 관찰은 바이트 기준선일 뿐이라 묶음도 파일 내용을 판단하지
않는다. 어떤 파일을 기준선으로 삼을지는 호스트 AI가 정한다. API는
`record_artifact_observations(store, artifact_ids, paths=..., states=..., impact_review=..., reason=...)`다.

**적용 직후 관찰**: `inspan apply … --observe`와 `inspan change … --observe`는 적용이 `applied`로 끝난 뒤
`observe_change_set(store, change_set_id, reason=None)`을 부른다(`--reason`). 대상은 그 ChangeSet이 닿은 살아 있는 Node에 묶인 등록 파일과
ChangeSet이 등록·수정한 Artifact다(생성 문서는 빠진다). 닿은 Node는 Node 연산의 대상과 Edge 연산의 양 끝이며, Edge는 커밋 저널의 이전·이후 버전
(`committed_edge_versions`)으로 보므로 지운 Edge와 옛 endpoint도 들어간다. 관계 변경은 endpoint 파일의 설계 기준을 바꾸기
때문이다. 영향 후보의 파일은 넣지 않는다(그 코드는 새 설계를 따라 고쳐야 할 수 있다). 쓰기 잠금 하나 안에서 설계를 한 번 읽고
`current`가 아닌 대상마다 관찰을 기록한다(이미 `current`면 그대로 둔다. 없음·읽기 실패·이력 손상은 `skipped`이고, `skipped`가 있으면 `error`처럼 `complete`가 아니다). 결과는 `kind: change_set_observations`
(`status: none | complete | partial | failed`, `nodeIds`, `items`, `counts`)이며 apply 출력의 `observations`에 실린다.
없는 ChangeSet은 `UNKNOWN_CHANGESET`이다. 관찰 실패는 적용을 되돌리지 않고 CLI 종료 코드 5로만 알린다([CLI](cli.md#한-번에-적용-change)).
기록한 파일은 `current`가 되어 drift의 설계 변경 신호가 사라지므로, 코드가 이미 새 설계와 맞을 때만 쓴다. 설계 기준만
바뀌고 바이트가 그대로인 파일은 단일 기록과 같은 규칙으로 `reason`이 있어야 하며, 없으면 그 항목만
`DESIGN_CHANGE_UNACKNOWLEDGED` 오류다. 예외는 둘이다. 이 ChangeSet의 authored 연산이 binding만 바꾼 파일(직전 관찰 뒤 달라진 설계 문맥이 그
binding뿐)은 `reason` 없이 기록하고 기록의 `designChange.reason`에 그 사실을 남긴다. 모든 연산이 Edge의 `/status`만 바꾸는 ChangeSet(Edge 결정:
`finish --confirm-edge`, GUI Review 탭)도 `reason` 없이 바이트가 그대로인 파일을 기록하고, `designChange.reason`에 결정 목록과 ChangeSet의
`trigger.reason`을 담는다(`EDGE_DECISION_REASON`). 그래서 사람이 나중에 Edge 결정을 적용해도 `apply --observe` 한 번으로 재관찰이 끝난다.

관찰의 설계 기준에는 연결 Node와 현재 확정 의존 Edge를 따라 도달하는 Node·Edge가
포함된다. 새 의존성은 감지하고 관계 없는 분기는 제외한다. 끊어진 옛 의존 관계를 재관찰 후에도
현재 의무로 남겨 두지 않는다. suggested binding도 문맥에 포함하지만 관찰로 confirmed가 되지 않는다.

| 상태 | 뜻 |
| --- | --- |
| unobserved | 파일을 읽었지만 저장된 관찰 없음 |
| current | 선택된 관찰과 현재 등록·관련 설계·파일 바이트가 같음 |
| changed | 등록·설계 또는 파일이 달라짐; staleReasons 확인 |
| missing / unreadable | 파일 없음 / 읽기 실패·안전하지 않은 경로 |
| unregistered | 등록이 없음; 과거 관찰은 보존 |

관찰은 **bytes_only**다. current도 구현 완료·테스트 통과를 의미하지 않는다. 같은 내용으로
돌아오면 파일 해시는 일치할 수 있으며 중간 편집 이력을 증명하지 않는다. show는 실제 파일을
읽는 시점의 상태다. 여러 파일의 동시 스냅샷이나 외부 편집기의 잠금을 보장하지 않는다.

기존 프로젝트 잠금과 미완료 트랜잭션 차단을 사용한다. 새 관찰은 한 파일로 원자 게시하고
expectedPreviousRecordId에 그때의 최신 기록을 적는다. 이력은 `recordedAt`(마이크로초 UTC), 같으면 기록 ID 순서로 읽는다.
Git 브랜치 둘이 같은 기록 뒤에 관찰을 더한 뒤 병합해도 이력은 읽히고, 다음 관찰은 가장 늦은 기록 뒤에 붙는다.
스키마에 맞지 않거나 파일 이름과 ID가 다른 기록은 `INVALID_OBSERVATION`이다.

### 세션 밖 커밋

최신 관찰 뒤의 커밋이 파일을 아무도 확인하지 않은 바이트로 바꿨으면(`code/outside_commits.committed_outside`: 그 파일을 고친
커밋이 관찰보다 나중이고 HEAD 바이트가 관찰한 바이트와 다름. 커밋하지 않은 세션 자신의 편집, 확인한 바이트의 커밋, checkout이
바이트를 바꾸는 파일(eol, LFS)은 아님) 모든 관찰 경로(`record`, `apply|change --observe`, `finish`, `fix`)는 그 파일을 근거와
함께만 기록한다. 근거는 영향 검토, 커밋 뒤에 기록된 통과 테스트 실행, 루프 모드 밖에서 호출자의 `--reason`, 또는 AI 결정
모드에서 AI 결정(`--ai`, 아래 [AI 결정](#ai-결정))이다. Core가 만든 이유(binding 추가, Edge 결정 등)는 근거가 되지 않는다. 근거가 없으면 `COMMITTED_OUTSIDE`(`commits`, `keys`)로 거부하고,
있으면 기록에 `designChange`와 `outsideCommits`(짧은 SHA 1~5개)를 둔다. `commits`·`outsideCommits`에는 그 파일의 바이트를 최신 관찰이 기록한 지문(`request.file.sha256`)과
다르게 만든 커밋만 든다. 세션이 확인한 작업을 사람이나 하네스가 그대로 커밋한 것처럼 확인한 바이트를 담은 커밋은 관찰보다 나중이어도 빠지고,
그 뒤에 바이트를 바꾼 다른 사람의 커밋만 남는다. 어긋나는 커밋을 되돌릴지는 decider가 정한다: person decider와
루프 모드는 보고만, AI 결정 모드는 기록된 결정을 깬 부분을 되돌리고 알린다([Git 연동](git-integration.md)). Core는 Git을 읽지 않으므로 API는 필수 키워드
`outside`(CLI는 `committed_outside`, Git 밖이나 테스트는 `None`)를 받는다.

### 설계만 바뀐 파일의 재관찰

최신 관찰 뒤 파일 바이트는 같고 설계 문맥이 바뀐 파일(`staleReasons`에 `design_context_changed`가 있고 `file_changed`가
없음. 등록이 함께 바뀌어 `artifact_changed`가 있어도 같다)을 다시 관찰하면, 고치지 않은 파일을 새 설계의 기준선으로 삼게
된다. 이때 `record`는 근거 하나를 받아야 한다: `--impact-review <ir_id>`(API `impact_review=`), `--test-run <tr_id>`(API
`test_run=`) 또는 `--reason <text>`(API `reason=`). 없으면 `DESIGN_CHANGE_UNACKNOWLEDGED`로 거부하고 아무것도 쓰지 않는다.
AI 결정 모드에서는 네 번째 근거인 AI 결정(`--ai`, API `ai_decision=`)도 받는다.
AI 결정 모드가 아닌 루프 모드(config `approval.deferReview`, 또는 Core가 세지 않는 `decider: ai`)에서는 호출자의 `--reason`을
`LOOP_REASON_REFUSED`(종료 코드 2)로 거부한다. 검토나 테스트 실행을 인용한다. 이 판정은 config.json 값을 그대로 읽는다. 손으로
`decider`를 `ai`로 바꾼 config는 Core가 AI 결정 모드로 세지 않으므로(`decider` 보고는 `person`) `--reason`을 거부하고 AI 결정도
`AI_DECIDES_OFF`로 거부한다. 손 편집은 관찰 경로를 더 엄격하게만 만든다.

- 영향 검토: 저장된 검토 기록의 ID여야 한다. 없으면 `UNKNOWN_IMPACT_REVIEW`다. 어느 검토를 인용할지는 기록하는 쪽이
  판단한다(`--reason`과 같은 수준의 진술이다).
- 근거 둘 이상을 함께 주거나, 빈 이유·4,000자를 넘는 이유·`implementation-check`가 출력하는 자리표시 `<what you inspected>` 그대로인
  이유·`ir_`+32자리 16진이 아닌 ID는 `INVALID_OBSERVATION`이다.
- 테스트 실행: 통과했고(`passed`), 지금도 유효하고(`current`), 그 파일의 최신 관찰(과 바깥 커밋) 뒤에 기록됐고, 검증한
  Node가 그 파일이 묶인 Node와 겹치고, 그 파일이 실행 자신의 테스트 파일이 아니어야 한다. 아니면 `TEST_RUN_NOT_EVIDENCE`다.
- 기록은 `designChange`에 `{"impactReview": {"id", "changeSetId", "nodeId"}}`, `{"testRun": {"id", "nodeIds"}}`,
  `{"reason": "…"}` 또는 `{"aiDecision": {"decidedBy", "reason", "evidence"}}` 하나를 둔다(관찰 스키마 `record`). 확인은 기록할 때 한 번이며, 그 뒤 검토가 `stale`이 되어도 관찰을
  바꾸거나 다시 판정하지 않는다.
- 바이트가 바뀌었으면(`file_changed`) 근거가 필요 없다. 파일을 고친 것이 응답이며, `implementation-check`도 바뀐 파일을
  완료로 센다. 등록 수정(binding 추가·사유 수정 등)은 파일을 고친 것이 아니므로 근거를 대신하지 않는다. 첫 관찰도 필요
  없다. 필요 없을 때 준 근거도 같은 검사를 거쳐 저장한다.
- 묶음 `record`는 고른 파일 중 `current`가 아닌 것이 있을 때 근거를 한 번 확인해 이번에 쓰는 모든 기록에 둔다. 그
  확인이 실패하면(`UNKNOWN_IMPACT_REVIEW`) 묶음 전체를 거부한다. 근거 인자 자체가 틀리면(`INVALID_OBSERVATION`) 아무것도
  읽기 전에 거부한다. 근거가 필요한데 없는 파일은 `results`의 오류로 남고 나머지는 기록한다.
- 이미 `current`인 파일은 단건이든 묶음이든 근거를 확인하지 않고 최신 기록을 돌려준다. 모든 파일이 `current`인 묶음은
  근거를 읽지 않는다.

### AI 결정

AI 결정 모드(Core가 `approval.decider: ai`를 셀 때, [AI 결정 모드](operation-approval.md#ai-결정-모드))에서는 AI가 바깥 커밋과
설계만 바뀐 파일을 직접 판단해 기록한다. `record`, `finish`·`fix` 첫 호출의 `--ai <name> --reason <비교한 것> --evidence <참조>
<보인 것>`(API `ai_decision={"decidedBy", "reason", "evidence"}`)이 그 근거다. 예외: `--bind`가 있는 `finish` 첫 호출에서는
같은 낱말이 연결의 결정일 뿐 어떤 파일도 인정하지 않는다. `finish`·`fix`의 `--ai`는 앞선 출력(멈춤, `unedited` 정보)이 보인 파일과 그때 보인
바깥 커밋만 인정한다(`design/shown-<stem>.json`). 아직 보이지 않은 파일은 결정 없이 멈춰 보이고 다음 호출이 인정한다([finish](cli.md#구현-마무리-finish)).

- `decidedBy`는 `ai:<name>`이다(이름만 주면 `ai:`를 붙인다). `reason`은 1~1,000자, `evidence`는 `{reference, description}`
  1~20개다. `--ai`에는 `--reason`과 `--evidence`가 모두 필요하고 `--evidence`는 `--ai`와만 쓴다(`INVALID_INPUT`). 자리표시
  `<what you compared>`·`<commit>`·`<what it showed>` 그대로인 값은 `INVALID_OBSERVATION`이고, CLI는 값 전체가 출력된 자리표시 하나(`<why>` 등)인
  `--reason`·`--evidence`를 기록 전에 `INVALID_INPUT`으로 거부한다.
- 받는 쪽은 Core가 세는 AI decider뿐이다. person decider와 손으로 고친 decider는 `AI_DECIDES_OFF`(종료 코드 2)로 거부하고
  아무것도 쓰지 않는다.
- 어떤 파일이든 인정한다. 실행 자신의 테스트 파일, 어떤 테스트도 검증하지 않는 파일도 포함된다. 기록은 `outsideCommits`를 그대로 둔다.
- AI 결정은 근거가 필요한 파일(바깥 커밋, 설계만 바뀐 파일)에만 저장한다. 세션이 고친 파일에는 두지 않는다.
- AI 결정 모드에서 `--ai` 없는 `--reason`은 `INVALID_INPUT`이다. 메시지와 `nextArgv`(argv 줄 하나의 목록)가 `--ai ai:<name>`과
  `--evidence`를 더한 같은 명령을 준다.
- `inspan decisions`는 이 기록을 kind `observation`으로 보인다([history](history.md#ai-결정-피드)). 바깥 커밋을 인정한 기록이고 그 파일이
  중요 값(`x-important`)이 있는 Node에 묶였으면 항목의 `subject.importantNodeIds`가 그 Node를 밝힌다. Core는 그 커밋이 중요 값을 깼는지 판단하지
  않는다. 깨진 부분을 되돌리는 일은 AI의 몫이고(`OUTSIDE_NOTE_AI`), 사람은 피드에서 그 표시를 본다.
- `--track-artifacts` 검토는 범위 안 파일마다 현재 관찰이 먼저 있어야 한다. `no_change` 검토는 바이트가 바뀌지 않은 파일(이 변경과
  무관한 미관찰 파일, 설계 문맥만 바뀐 파일)을 같은 쓰기 gate에서 검토의 이유로 먼저 관찰한다([영향 처리](impact-review.md#플래그로-기록)).
  바이트가 바뀐 파일은 검토한 뒤 다시 관찰하고 그 관찰 ID로 검토를 기록한다. 파일 추적 없는 검토는 먼저 기록하고 그 ID로 다시 관찰할 수 있다.
- `inspan finish`·`inspan fix`는 `--reason` 없이 바뀐 설계 아래 바이트가 그대로인 파일을 관찰하지 않고 `unedited` 정보로 보이며
  멈추지 않는다. 그중 실행할 테스트 코드만 Core 이유(기록될 테스트 실행이 새 설계에 대한 확인)로 관찰한다([CLI](cli.md#구현-마무리-finish)).
- 이유는 바이트가 아닌 글이라 설계를 인용할 수 있다. 영구 삭제는 그 Node를 담은 근거(ID를 쓴 이유, 그 Node나 그 Node를
  다룬 ChangeSet의 검토, 지워지는 검토를 인용한 근거)와, 직전 기록 뒤 그 Node의 문맥 항목이 바뀐 때 준 이유가 있는 관찰
  기록을 뒤 기록과 함께 지우고, 그 관찰을 파일 근거로 쓴 검토·테스트 실행 기록도 지운다
  ([완전 삭제 범위](node-restructuring.md#완전-삭제의-정확한-범위)). 그 밖의 이유에 ID 없이 옮긴 설계 문장은 찾지 못하므로,
  이유에는 설계 본문이 아니라 파일에서 확인한 것을 쓴다.

## 생성 문서 표지

`bindings: []`이고 `units`·`condition`이 없는 Artifact의 `description` 전체가 `inspan:generated view=<View ID>[ lang=en|ko]`이면
그 파일은 View 하나의 렌더링인 [생성 문서](view-renderer.md#생성-문서)다(`artifact_model.generated_marker`, 상수 `GENERATED_MARKER`).
스키마는 그대로이고 같은 0.0.1의 옛 Core는 일반 등록 파일로 읽는다. 접두어(`GENERATED_PREFIX`)만 맞고 형식이 틀리거나, binding·`units`·`condition`이
있거나, `.md`·`.html`이 아니거나, `.claude/rules/`(`RULES_FOLDER`) 아래 `.html`이거나, 경로에 `-->`가 있으면 `invalid`다(`generated_marker_issue`가 까닭을 준다).

```json
{
  "opId": "op_generate_flow",
  "action": "create_artifact",
  "basis": "user_explicit",
  "reason": "docs/flow.md를 업무 흐름 View의 렌더링으로 바꾼다. 대조 diff에서 남은 차이: …",
  "tempId": "tmp:flow_doc",
  "artifact": {"path": "docs/flow.md", "bindings": [], "description": "inspan:generated view=v_REPLACE_WITH_VIEW_ID lang=ko"}
}
```

이미 등록된 파일은 `update_artifact`로 `/description`을 바꾸고 binding을 비운다.

- compile: 이 Proposal이 쓰는 Artifact의 표지가 `invalid`이거나 최종 모델(같은 Proposal이 만든 View 포함)에 없는 View를 가리키면
  `GENERATED_DOC_INVALID`(opId 포함)다. 기존 표지가 가리키던 View를 지우는 Proposal은 막지 않는다: 그 문서는 `orphan`이 된다.
- 승인: 표지를 주고 바꾸고(`lang`만 바꿔도) 지우는 연산은 `artifact_change`로 검토한다([운영 승인](operation-approval.md#artifact-정책-범위)).
- 관찰: 기준선은 `inspan render --doc`만 만든다(`observe_generated`). 단일 `record`는 `GENERATED_DOC`, 묶음은 `skipped`(`generated_doc`),
  `apply|change --observe`와 `finish`의 관찰 대상(`change_set_targets`)에서는 빠지고, open-items `code`에도 들지 않는다.
  표지를 준 ChangeSet의 `--observe`가 손글 원본을 기준선으로 삼지 않기 위해서다.
- 표지 JSON을 Core 밖에서 지우면 open-items `edits`가 잡는다.

## 영향 검토와 연결

```bash
inspan impact-review prepare chg_REPLACE_WITH_ACTUAL_ID n_REPLACE_WITH_CANDIDATE_ID \
  --track-artifacts --out review.json
```

준비 결과의 `artifactScope`는 관련 설계 문맥에 연결된 **모든 등록 파일**의 ID·revision/hash다.
`artifactEvidence`에 각 파일의 실제 `{"artifactId": "a_...", "observationId": "ao_..."}`를 한 번씩
넣고 실제 수행한 assessment를 추가한다. 임의로 scope/basis를 축소·갱신하지 않는다. 범위 누락·
중복·없는 관찰은 거부하며 모든 참조 관찰이 현재여야 기록한다. 관찰 ID는 보고의 `artifactEvidence`에 묶인다.

조회 항목의 `implementationFreshness`는 current/stale/untracked다. 새 파일 연결, 연결 제거·
재배분, 관련 설계·파일의 변경·누락·읽기 실패는 재검토 사유다. 원래 보고는 보존하되 현재
`validation.implementation`은 unverified로 바꿔 표시한다. 파일만 달라졌다면 설계 state와 의미
보고는 유지한다. 새 관찰을 작성해도 기존 검토가 그 관찰로 자동 교체되지 않는다.

빈 scope는 구현 검증을 현재라고 할 근거가 없으므로 untracked/unverified다. `--track-artifacts` 없이 준비한
검토(`artifactScope` 없음)는 reported 상태를 유지하되 **untracked**이며 파일 최신성을 뜻하지 않는다.
최상위 implementationFreshness는 추적 보고가 있으면 per_item이므로 각 항목을 확인한다.
파일 외 evidence.reference 문자열·명령·URL은 계속 자동 열기/실행 대상이 아니다.
미등록 파일·환경·의존 패키지·테스트 실행 결과의 최신성을 보장하지 않는다.

## 단위

파일 안의 API·컴포넌트·상태 저장소·테스트 케이스·심볼을 **단위**로 선언할 수 있다. 단위는 설계 Node가 아니라
파일 안의 잎이다. 레이어·Edge·lifecycle이 없고 단위끼리의 관계도 두지 않는다. 연결은 계속 Artifact가 소유한다.

```json
{
  "schemaVersion": "0.0.1", "id": "a_routes", "revision": 2, "path": "src/api/bookings.py",
  "units": [{"id": "u_7f3a91c2d0e14b55", "kind": "api", "name": "POST /bookings", "locator": "create_booking"}],
  "bindings": [
    {"nodeId": "n_api", "relation": "implements", "status": "confirmed", "reason": "생성 엔드포인트",
     "unitId": "u_7f3a91c2d0e14b55", "nodePath": "/content/endpoints/0"},
    {"nodeId": "n_timezone", "relation": "implements", "status": "confirmed", "reason": "파일 전체"}
  ]
}
```

- `kind`는 `api | component | store | test | symbol`이다. 같은 Artifact에서 `(kind, name)`은 유일하다.
- 단위 ID(`u_`)는 Core가 Proposal ID·연산 ID·`tempId`에서 결정적으로 발급하고(`proposal_compiler.unit_id`) 이름이 바뀌어도 유지한다. Proposal은 `units[].tempId`로 새 단위를 만들고 같은
  연산의 `bindings[].unitId`가 그 임시 ID를 가리킨다. 단위의 `id`와 `kind`는 Patch로 바꿀 수 없다.
- 연결의 `unitId`는 같은 Artifact의 단위만 가리킨다. 연결이 남은 단위는 지울 수 없다. 다른 파일로 옮기는 단위는
  이전 Artifact에서 지우고 새 Artifact에 다시 선언한다. 이름이 같다고 잇지 않는다.
- 연결의 `nodePath`(`/title`, `/summary`, `/content...`)는 검증 시 해석하지 않는다. Node 수정으로 경로가 사라지면
  품질 점검의 `artifact.node_path_missing` 경고가 된다. 같은 Node의 파일 전체 연결과 단위 연결이 함께 있으면
  `artifact.binding_overlap`, 파일 전체로 5개를 넘는 Node에 묶인 파일은 `artifact.broad_file`(info)이다.
  한 Node에 한 관계로 파일 전체 50개를 넘게 묶였고 그 Node에 `content.appliesTo`가 없으면 `node.broad_binding`(info)이다.
- 연결은 볼 곳을 좁히는 길잡이다. 설계 영향 전파·승인·적용 차단·구현 판정의 근거가 아니다.
- `inspan code-targets <Node> [--changed-path P]... [--path GLOB]`(API `code_targets`, 순수 조회 `ModelQuery.get_code_targets`)는 그 Node에
  묶인 파일·단위를 근거 수준과 함께 보인다. 바뀐 경로와 겹치는 `nodePath` 연결이 먼저(`match: path`), 경로 없는 연결이
  다음(`unscoped`), 다른 경로 연결이 마지막(`other_path`)이며 아무것도 걸러 내지 않는다. 근거 수준은 최신 관찰이
  current면 `observed`, 아니면 `declared`이고 관찰은 단위 연결이어도 파일 단위다. 단위 연결에는 소스 스캔 결과
  `unitState`(`found | missing | not_checked`)가 붙는다. `related`는 대상 파일을 import하는 파일(등록 파일과, Git이 있으면
  대상 파일 폴더의 파일)로 `evidence: inferred`인 "볼 곳"이지 연결이 아니다. 연결이 없으면 `no_links`이며 구현이
  없다는 뜻이 아니다. `--path`가 대상을 모두 거르면 `filtered_out`(`path`, `filteredOut`)이다.
- `inspan drift`(API `drift_report`)는 읽기 전용 보고서다. 최신 관찰이 없거나(`unobserved`, info. 기본 출력은 개수 하나로
  접고 `--details`면 파일마다 나열) 낡았거나(`changed`)
  파일이 없거나 읽을 수 없는 등록 파일, 등록 파일이 있는 폴더의 미등록 파일(Git 추적·미추적, `--root`로 하위 폴더까지
  넓힘. scanner 숨김 경로와 `.env`·`.env.*`는 빼고 개수만 세며(등록 Artifact가 있는 숨김 폴더는 열린 폴더로 본다), 코드 파일(`source`·`test`, 또는 등록 Artifact와 확장자가
  같은 `asset`)이 아니면 info), `--since <commit>` 이후 바뀌었지만 같은 범위의 Git 연결 ChangeSet이 그 파일의 Node를 바꾸거나 영향 후보로
  두지 않은 등록 파일(`unlinked_change`)을 보인다. 작업 트리 변경은 필터를 끈 status로 읽는다. `--suggest-out`은 미등록
  코드 파일을 연결 없이 등록하고 미선언 단위 후보를 선언하는 Proposal 초안을 새 파일로 쓰고, `--fail-on warning`은 경고가 있으면 종료 코드 1을 낸다.
  managed 프로젝트(`implementation.managed`)에서는 등록 폴더 대신 `managed.roots`를 재귀로 보고 Git이 없으면 폴더를 직접 훑는다.
  모델과 파일은 바꾸지 않는다. 단위 확인은 내장 소스 스캔이 한다: 등록 파일(Python·JavaScript/TypeScript·Java)의 텍스트에서
  `test`·`symbol` 단위의 이름을 찾아 `found | missing`으로 두고, 못 찾으면 `missing_unit` 경고를 낸다. `api`·`component`·
  `store`는 `not_checked`다. 선언되지 않은 export 이름·테스트 케이스는 `units.files[].candidates`에 나열하고
  `--suggest-out` 초안에 `update_artifact`(단위 추가)로 넣는다. 찾았다는 것은 이름이 텍스트에 있다는 뜻이지 구현 증명이 아니다.
  같은 검사를 적용 전에도 한다: `validate-proposal`·`change`·`compile`은 Proposal이 선언하는 `test`·`symbol` 단위와 새 binding이
  가리키는 기존 단위의 이름이 파일 텍스트에 없으면 경고(`unit … is not found in …`)를 낸다(`unit_scan.proposal_unit_warnings`). 아직 없는 파일,
  읽지 못하는 파일, 스캔하지 않는 확장자는 건너뛴다. 결과의 `checks.unitNames`가 확인한 단위 수다.
- `inspan implementation-check <ChangeSet> [--base <commit> | --changed-file F ...]`(API `implementation_check`)는
  Inspan 흐름 안의 구현 인계 조건이다. 완료된 ChangeSet과 실제로 바뀐 파일(Git 기준 커밋부터 HEAD와 작업 트리, 첫 커밋
  전이면 Git이 무시하지 않는 모든 파일, 또는 직접 준 목록)을 대조한다. 오류는 미등록 변경 파일(구현 레이어 Node를 바꾼 ChangeSet일 때. scanner 관례 역할이
  `doc`·`config`·`generated`인 파일, 등록 Artifact에 없는 확장자의 `asset`, 설계·등록 전용 ChangeSet의 미등록 파일은
  `unregistered_other_change` 경고다. 코드 판정은 drift와 같다), 현재 관찰이 없는 변경 파일, 구현 대상 레이어의 바뀐 Node에 파일·단위
  연결이 없음, 바뀐 L6 Node에 verifies 테스트 코드가 없음, 구현 대상 레이어 밖 Node(L1 규칙·L2 요구 등)를 바꾼 ChangeSet의
  구현 대상 레이어 영향 후보에 연결된 파일이 이번 범위에서 바뀌지 않았고 그 후보의 현재 `no_change`·`addressed` 영향 검토도
  없음(`unaddressed_impact`, 후보·원인 Node·Edge 경로·검토 명령을 싣는다. [전이 범위](code-linking.md#설계-레이어-변경의-전이-범위))이다. 경고는 이번 변경과 무관한 Node에 묶인 변경 파일, 이번에
  손대지 않은 테스트로만 검증되는 L6 Node, 바뀐 파일의 텍스트에서 안 보이는 선언 단위(`missing_unit`)다. 오류가 없으면 `complete`(종료 코드 0), 있으면 `incomplete`(1)다.
  Config `implementation.layers`(기본 L3–L6)와 `implementation.ignore`(기본 `design/**`와 `AGENTS.md`·`CLAUDE.md` 같은
  AI 지침 파일, fnmatch)로 범위를 정하고, 등록되지 않은 scanner 숨김 경로(`.agents/`, `.codex/`, `.env` 등)는 늘 뺀다.
  숨김 폴더의 등록 Artifact(`.storybook/preview.ts` 등)와 등록된 AI 지침 파일은 그대로 검사하고, 그런 숨김 폴더의 다른 파일은 drift처럼 숨김으로 보지 않는다.
  `implementation.findings: warn`(lite 프리셋)이면 오류 항목도 `severity: warning`(`ruleSeverity: error`)으로 내어 늘 `complete`다.
  `implementation.managed: {roots, lifecycles}`가 있으면 처음부터 inspan으로 관리하는 프로젝트다(`roots`는 앱 기준 glob이고 `"."`는 앱 전체,
  `lifecycles` 기본값은 `draft`·`review`·`approved`). 이때는 confirmed 연결만 코드·테스트로 세고(suggested만 있으면 `suggestedOnly: true`.
  Node의 코드는 `implements`·`follows`뿐이다), `roots`의 미등록 코드 파일과 binding이 없는 등록 코드 파일(`unbound_file`)을 디스크에서도 찾아 Git 없이 돈다. `open-items`의 `coverage` 범주가 같은 판정을 프로젝트 전체에 한다
  ([남은 일](open-items.md#코드-연결-범위coverage)). 키가 없으면 연결의 status를 보지 않는다.
  `--suggest-out FILE`은 미등록 코드 파일의 등록과 이 ChangeSet의 Node에 대한 binding을 담은 Proposal 초안(basis `authored`)을
  새 파일에 쓴다. 후보 Node가 하나일 때만 confirmed binding을 채우고, 이미 등록된 파일은 잇지 않고 후보로만 보인다([연결 초안](code-linking.md#연결-초안--suggest-out)).
  Apply·Git 연결을 막지 않고 테스트를 실행하지 않는다.
- 테스트 실행 근거: 1차 근거는 verifies로 등록된, 다시 실행할 수 있는 테스트 코드다. 세션이 실행한 결과는
  `inspan test-run record <run.json>` 한 번으로 `test-runs/`에 남긴다. 실행 보고는 `nodeIds`, 테스트 코드
  `artifactIds`, `command{argv,cwd}`, 시작·종료 시각, `exitCode`, 선택 `summary{passed,failed,skipped}`다. Core는
  명령을 실행하지 않고(`attestation: session_reported`), 나열한 테스트 파일의 최신 관찰이 current이고 그 코드가 각 Node를
  verifies할 때만 받는다. 결과(`passed | failed | no_tests`)는 종료 코드와 요약에서 Core가 정한다. 같은 보고를 같은
  관찰로 다시 기록하면 `already_recorded`로 원래 기록을 돌려준다. 기록은 설계 스냅샷 밖이라
  준비된 Apply를 바꾸지 않는다. `test-run show`는 기록과 현재성(관찰이 여전히 최신·current면 `current`)을 보인다.
  `implementation-check`는 바뀐 L6 Node에 이번 ChangeSet의 실행 기록이 없거나, 최신 기록이 통과가 아니거나 낡았으면
  경고한다. Node 영구 삭제는 그 Node를 이름으로 가진 실행 기록을 지운다.
- 단위·연결 변경은 Artifact 변경이므로 `destructive_change`가 아니다(confirmed `verifies`가 줄면 예외). 관찰은 단위가 있어도 파일 바이트 단위다.
  drift 보고, 흐름 안 대조, 테스트 근거는 [구현 코드 연결](code-linking.md)에 있다.

## 경계

관찰과 변경 감지는 파일 단위다. 단위는 선언까지 지원한다. 라인 범위·glob(묶음 기록의 `--path` glob은 등록 파일을 고르는 방법일 뿐 연결이 아니다)·URL·외부 저장소 연결,
파일 감시, 자동 rename 추론, 코드 수정·테스트 실행·변경 전파 자동화는 하지 않는다. 애플리케이션 상대 `/` 경로만 허용하고
상위/절대 경로·관리 폴더·Git 내부·심볼릭 링크·특수 파일·Windows 비호환 이름 등을 거부한다.
공백·한글·애플리케이션 숨김 파일은 허용한다. [판독 코드](../src/inspan/core/file_fingerprint.py)는 경로 구성요소마다
`lstat`으로 심볼릭 링크와 일반 파일이 아닌 것을 거부하고, `O_NOFOLLOW`·`O_NONBLOCK`(POSIX)으로 열어 연 시점 크기까지만 읽는다.
읽는 중이나 읽은 뒤에 바뀐 파일은 다음 관찰에서 `changed`로 드러난다. Windows도 [CI](../.github/workflows/core.yml)에서 검사한다.
로컬 단일 호스트, 내구성 한계는 [Apply](apply-engine.md)와 같다.

Proposal/ChangeSet은 Artifact action/entity를, PreparedApply는 Artifact 검토 사유를 담는다.
artifacts 폴더가 없는 프로젝트도 지원한다.

구조적 참조 검사는 필요한 업무 연결을 AI가 전부 발견했다는 증명이 아니다.
