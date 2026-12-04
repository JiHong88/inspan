# Apply Engine — 실행 계약과 복구

Python 코어의 결정적 실행 계층이다. JSON 모델 위에서 동작하며 Modeling Agent의 의미 판단과 실행·저장 책임을 분리한다.

## 채택한 정책

1. 로컬 파일시스템에서 단일 작성자 잠금을 사용한다. Core의 읽기도 같은 gate를 사용하며 미완료 작업이 있으면 차단한다. 읽기(`mode="read"`)는 서로 공유하고 쓰기는 배타적이다. 조회 API(`ModelQuery`, `validate_project`, `HistoryQuery`와 `log`/`trace`/`diff`, `render_view`, `inspect_quality`, `get_agent_context`, `check_proposal`, `get_git_status`/`get_git_links`/`get_node_git_links`, `get_impact_reviews`, `get_artifact_status`, `list_test_runs`)와 검토 준비(`prepare_impact_review`)는 읽기 gate를 쓴다. 검토 준비는 아무것도 쓰지 않고 gate는 prepare와 record 사이에 풀리므로, record가 쓰기 gate 아래에서 근거를 다시 검사한다. 관찰·테스트 실행·Git 연결 기록은 쓰기 gate 하나 안에서 근거를 읽고 바로 쓴다. compile·`prepare_apply`·rollback/삭제·복원/영구 소거 준비·apply·record·recover는 쓰기 gate를 쓴다. API 기본은 대기 없이 즉시 실패하며, `wait` 초(CLI `--wait`)만큼만 재시도한다. CLI는 저장소를 읽기만 하는 명령이면 기본 10초를 기다린다([CLI 문서](cli.md)).
2. 일반 Apply는 완료 마커 이전에 중단되면 변경 전 상태로 복원한다. 변경 전후 어느 상태와도 일치하지 않는 파일은 덮어쓰지 않는다. 별도 완전 삭제는 원문을 복원하지 않고 남은 삭제를 완료한다([소거 계약](node-restructuring.md)).
3. Strict는 명시적 승인, Balanced는 초안의 비파괴적 추가 작업을 자동 적용하고 중요한 변경은 승인, Autonomous는 설정이 허용한 범위에서 자동 실행한다.

## 입력과 출력

| API | 입력 | 결과 / 변경 |
| --- | --- | --- |
| `prepare_apply(project, changeset)` | `.inspan` 경로, ChangeSet dict | PreparedApply dict. 모델/이력/저널을 수정하지 않음 |
| `apply_changeset(project, prepared, approval=None)` | 검토한 PreparedApply 또는 prepared_erasure와 선택적 승인 기록 | 일반 ApplyResult 또는 erasure_result. 사전 거절은 ApplyError, 저장소 접근 불가 시 StoreError |
| `recover_transaction(project, transaction_id)` | 저널의 `tx_<UUID hex>` 또는 `er_<UUID hex>` | 일반 작업은 이전 상태로 복원, erasure는 삭제 완료 방향으로 복구. 충돌/복구 필요 상태 반환 |
| `prepare_rollback(project, change_set_id, reason)` (`rollback` 모듈) | 완료 변경 ID와 이유 | 보정 ChangeSet을 포함한 PreparedApply. 쓰기는 `apply_changeset`으로 실행 |

`compile_proposal(proposal, project) -> (changeset, metadata)` 계약은 유지한다. Python API는 `from inspan.core.proposal_compiler import compile_proposal`처럼 패키지에서 가져온다. CLI는 이 API의 얇은 어댑터이며 별도 실행 로직을 소유하지 않는다. 한 번에 실행하는 `inspan change`도 같은 `compile_proposal`·`prepare_apply`·`apply_changeset(project, prepared, None)`을 차례로 부르며, 승인이 필요한 요청은 apply 전에 멈춘다(종료 코드 4, [CLI](cli.md#한-번에-적용-change)).

PreparedApply는 다음을 포함한다.

- 원본 `changeSet`.
- 정규화된 로컬 `projectRoot`. 내용이 같은 다른 체크아웃에도 승인 기록을 재사용하지 않도록 실행 대상을 고정한다.
- 현재/변경예정 그래프에서 다시 계산한 영향 후보, 승인 요구사항, 콘텐츠 스키마 누락 등 경고.
  모델 경고는 이 ChangeSet이 쓰거나 검토하는(영향·승인 대상) 기록을 가리키는 줄만 남기고, 나머지는
  `N model warnings about records this ChangeSet neither writes nor reviews not listed` 한 줄로 접는다
  (전체 목록은 `inspan validate`). Config를 바꾸면 모든 Node의 줄을 남긴다. 모델 경고가 먼저, 이 요청 자체의
  경고(중복 id 사본 제거·재구성·rollback·repair 등)가 뒤에 온다.
- `changeSet.status`: 컴파일된 `awaiting_approval` 계획이 승인 불필요(`approvalRequirement.required: false`)면
  prepare가 `planned`로 기록한다. 승인 여부는 언제나 `approvalRequirement`와 승인 기록이 정한다.
- 상태가 바뀌는 경우 `lifecycleChanges`: Node ID, 전후 상태·revision, 명시적 전환/내용 수정/보정 복원 사유.
- 이 전체 요청을 정규화한 `requestHash`. 이 값으로 승인 대상 계획과 현재 상태를 함께 묶는다.

Apply는 쓰기 잠금 아래에서 현재 프로젝트로 요청을 다시 만들어(`rebuild_request`) 승인된 요청과 비교한다. 하나라도 다르거나 다시 만들 수 없으면 `PRECONDITION_CONFLICT`이고(`KEY_CONFLICT`는 그대로 둔다), 메시지는 처음 달라진 필드의 JSON Pointer(예: `/approvalRequirement/required`, `/projectRoot`)를 적는다. 다시 준비·승인한다. 요청이 읽지 않는 바이트(공백, 관련 없는 기록)는 결과를 바꾸지 않으므로 그대로 적용된다. 모델 경고는 다른 ChangeSet이 바꾸는 참고 정보라 비교하지 않고(요청에는 승인된 목록을 남기고, validation 보고서에는 현재 경고를 적는다) 이 요청 자체의 경고는 비교한다. 입력 자료·캐시·관찰·검토 기록·기존 validation 보고서는 요청을 바꾸지 않는다. GUI의 `stale`·`needs_re_prepare`도 같은 재구성(`request_holds`)으로 판정한다.

승인·PreparedApply는 서명된 capability가 아니다. Apply는 요청을 그대로 신뢰하지 않고 현재 모델에서 모든 연산과 요구사항을 재구성해 일치 여부를 확인한다. 로컬 승인 주체의 인증은 호출자 책임이며, 실제 사람의 승인을 AI가 대신 만들어서는 안 된다.

## 적용 범위

- Node create: 스키마에 맞는 ID와 데이터, revision 1, lifecycle draft.
- Node update: revision과 **필수 beforeHash** 검사, `add/replace/remove`, `/title`, `/summary`, `/content` 및 하위 경로. revision은 Core가 1 증가시킨다.
- Node transition: 현재 lifecycle·revision·beforeHash를 검사하고 허용된 설계 상태로 전환한다. revision은 1 증가한다.
- Edge create: revision 1, suggested/confirmed. endpoint·중복·자기 참조·확정 순환을 검사한다.
- Edge update: 기존 revision과 **필수 beforeHash**, 허용 필드의 Patch, 최종 그래프를 검사하고 revision을 1 증가시킨다.
- Edge delete: 기존 revision과 **필수 beforeHash**, 삭제 전 데이터를 저널에 보관한다.
- Artifact create/update/delete: 상대 경로·Node binding·중복 파일/연결·revision/hash를 검증하고 공동 저널·복구에 포함한다. 파일 존재·바이트 관찰은 별도다. [Artifact 계약](artifacts.md).
- View create/update/delete: Node 참조와 최종 Schema 검사, 수정·삭제의 revision과 **필수 beforeHash** 검사. Node·Edge와 같은 트랜잭션을 사용한다.
- Config update: `targetId: project`, 현재 revision·필수 beforeHash·Config Schema 검사. 변경 전 정책으로 승인하고 revision을 1 증가시킨다.
- Node delete/restore: Compiler가 만든 휴지통 쌍 또는 검증된 전체 rollback에서 실행한다. 삭제는 모든 현재 참조 처리가 필요하고 선택 복원은 같은 ID·증가한 revision·draft다. [휴지통 계약](node-restructuring.md)과 [보정 계약](rollback.md)을 따른다.
- Node split/merge: 일반 연산과 `restructuring` 배정 계획을 현재/최종 모델에서 독립 검증한다. source·공유 참조의 버전/해시, 책임/참조의 누락·중복, Edge/Artifact 기대 결과를 대조하고 `destructive_change` 정책과 공동 저널을 사용한다. [재배분 계약](node-restructuring-execution.md)을 따른다.

하나의 ChangeSet에서 같은 엔티티를 두 번 수정하지 않는다. 새 Node와 Edge는 입력 순서와 무관하게 전체 예정 모델을 검증한다. 임시 ID는 Compiler에서 이미 해결되어야 한다. ID와 실제 기존 파일명은 동일하다고 가정하지 않는다.

ChangeSet Schema가 표현하는 `test` Patch 연산, Config create/delete는 거부한다.
휴지통 쌍이나 검증된 전체 rollback 없는 Node 삭제·임의 restore는 거부한다. 범용 JSON Patch나
스키마 마이그레이션은 지원하지 않는다. `beforeHash`가 없는 update/delete 계획은
형식 검증을 통과해도 Apply에서 거부한다. 현재 모델에서 다시 컴파일해야 한다.

## Node 설계 상태 전환

설계 상태 `lifecycle`, 변경의 실행 승인 `approval`, 의미 검증 `validation`은 별개다.
`approved`는 설정된 정책에 따라 채택한 설계 상태다. Autonomous에서도 전환할 수 있으며,
이 경우 실행 이력의 승인은 `not_required`, 의미·구현 검증은 계속 `unverified`다.

| 현재 상태 | 전환할 수 있는 상태 |
| --- | --- |
| draft | review, deprecated |
| review | draft, approved, deprecated |
| approved | draft, review, deprecated |
| deprecated | draft |

같은 상태로의 전환과 draft → approved 생략은 거부한다. deprecated는 삭제가 아니며
ID·내용·관계·이력을 보존한다. 다시 사용하려면 draft로 명시적으로 전환한다.

Proposal의 다음 연산을 compile → prepare → apply 흐름에 넣는다.
아래 ID·revision·현재 상태는 실제 조회 결과로 대체해야 한다.

```json
{
  "opId": "op_request_review",
  "action": "transition_node",
  "basis": "user_explicit",
  "reason": "작성한 설계를 검토 단계로 전환한다.",
  "nodeId": "n_REPLACE_WITH_RETRIEVED_ID",
  "expectedRevision": 1,
  "fromLifecycle": "draft",
  "toLifecycle": "review"
}
```

Compiler는 `entity: node`, `action: transition`, `transition: {from, to}`와
revision·beforeHash 사전 조건을 가진 ChangeSet 연산을 생성한다. Apply도 현재 상태와
허용 전환을 재검사하므로 직접 작성한 ChangeSet으로 전환 규칙을 우회할 수 없다.
같은 Node의 내용 수정과 상태 전환을 한 ChangeSet에 넣지 않는다. 수정한 뒤 조회한 새
revision으로 검토·승인해야 하며, `/lifecycle`을 일반 Patch로 바꾸는 것은 계속 금지한다.

title·summary·content의 최종 JSON 값이 실제로 달라지면 review/approved는 **draft로 복귀**한다.
내용과 상태를 하나의 revision 증가와 트랜잭션으로 기록한다. 동일 값을 다시 쓰는 Patch는
상태를 해제하지 않지만 update이므로 revision은 증가한다. draft는 draft,
deprecated는 deprecated를 유지하므로 내용 수정만으로 폐기된 설계를 다시 활성화하지 않는다.

명시적 전환과 자동 초안 복귀는 Node 전체에 영향을 주므로 content watchPaths에 한정하지 않고
확정 의존 관계의 검토 후보를 계산한다. suggested/related_to는 전파에서 제외하며
연결된 Node의 내용이나 lifecycle을 자동 변경하지 않는다.

`lifecycleChanges`는 `nodeId`, `from`, `to`, `fromRevision`, `toRevision`, `reason`을 포함한다.
사유는 `explicit_transition`, `content_changed`, 보정 복원의 `rollback_restore`다. 요청 해시에 포함하고 적용 직전
재계산하므로 삭제·변조한 요청은 거부한다. 명시적 연산은 ChangeSet 이력에,
자동 복귀를 포함한 전후 바이트와 준비 결과는 같은 트랜잭션 저널에 남긴다.
실패·중단 시 저널 복구가 내용·상태·revision·이력을 함께 복원한다.

## Edge 관계 수정

compile → prepare → apply 흐름에 `update_edge`를 넣는다. 다음은 Proposal 연산이며
ID·revision은 조회한 값으로 대체한다. 제안의 `basis`나 목표 상태는 실행 승인을 대신하지 않는다.

```json
{
  "opId": "op_confirm_dependency",
  "action": "update_edge",
  "edgeId": "e_REPLACE_WITH_RETRIEVED_ID",
  "expectedRevision": 1,
  "basis": "user_explicit",
  "reason": "검토한 의존 관계의 상태와 변경 감시 범위를 반영한다.",
  "changes": [
    {"op": "replace", "path": "/status", "value": "confirmed"},
    {"op": "add", "path": "/watchPaths", "value": ["/content/states"]}
  ]
}
```

허용 경로는 `/from`, `/to`, `/type`, `/status`, `/reason`, `/watchPaths`와 watchPaths 배열
원소다. `add/replace/remove`의 경로·배열 규칙과 최종 Edge Schema를 모두 만족해야 한다.
status는 suggested/confirmed/rejected이며 필수 필드를 삭제할 수 없다. endpoint에 같은
Proposal의 `tmp:` Node를 쓸 수 있지만 Compiler가 해결한 영구 ID만 Apply에 전달한다.
Edge ID·origin·schemaVersion·시각 메타데이터는 패치하지 않고 revision은 Core가 증가시킨다.
origin은 최초 출처를 보존하며 이번 수정의 사유·실행 승인은 ChangeSet 이력에 기록한다.

watchPaths는 비어 있지 않은 고유 JSON Pointer 배열이다. 빈 문자열은 문서 전체를 뜻하고
`~0`/`~1` 이스케이프를 허용한다. 잘못된 이스케이프·중복·빈 배열은 거부한다.
필드 자체를 제거하면 경로 제한이 없어진다. 이 필터는 이후 Node 변경의 직접 영향에 적용하며,
관계 자체의 수정은 변경 전후 source 전체를 검토한다. 간접 영향은 경로를 모른다고 취급한다.

`A → B`를 `C → D`로 바꿀 때 다음을 유지한다.

- 영향 후보는 이전 source A와 새 source C, 그리고 이전·최종 그래프 각각의 의존 항목을 합친다.
  연결을 끊거나 상태를 rejected로 바꾸어도 이전 경로의 검토를 없애지 않는다.
- 승인 대상은 이전·새 endpoint A/B/C/D와 영향 후보를 포함한다. 분리된 Node의 엄격한 정책도 적용한다.
- `related_to`와 suggested/rejected 관계는 의존 전파를 만들지 않는다. 관계 수정 자체의 source 검토와
  양쪽 endpoint의 승인 평가는 계속 수행한다.
- 모든 연산을 합친 최종 모델의 참조·중복·확정 순환을 검사한다. 두 관계를 함께 옮기거나
  새 Node를 연결할 수 있지만 동일 Edge의 update/unlink를 중복 실행하지 않는다.
- Edge 수정만으로 Node 내용·lifecycle·revision을 바꾸지 않는다. 검토 후보와 미검증 상태를 남긴다.

같은 Edge ID의 의미가 바뀔 수 있으므로 과거 `viaEdgeIds`는 당시 Edge와 함께 해석한다.
변경 전후 데이터는 저널에, 수정 Patch·revision/hash·승인·영향은 ChangeSet에 보존한다.
부분 기록·실패 시 저널 복구가 새 Node, 수정 Edge, 이력까지 함께 되돌린다.
각 규칙의 실행 예는 [테스트 계약 안내](../tests/README.md)에 연결되어 있다.

## View 생성·수정·삭제

View는 제목·설명·섹션 순서와 Node ID 참조를 소유한다. 설계 내용은 Node에 남긴다.
다음 Proposal을 compile → prepare → apply로 처리한다.

| action | 공통 필드 외 입력 | ChangeSet 결과 |
| --- | --- | --- |
| `create_view` | `tempId`, `view: {title, description?, sections}` | Core가 ID를 발급한 View create, revision 1 |
| `update_view` | 조회한 `viewId`, `expectedRevision`, `changes` | View update, 현재 revision·beforeHash |
| `delete_view` | 조회한 `viewId`, `expectedRevision` | View delete, 현재 revision·beforeHash |

각 연산의 공통 필드는 `opId`, `action`, `reason`, `basis`다(Node·Edge·Artifact 연산은 선택 `sourceRefs`를 더 받는다). 생성 예시의 Node ID는 실제 조회값으로 대체한다.

```json
{
  "opId": "op_create_overview",
  "action": "create_view",
  "tempId": "tmp:overview",
  "reason": "설계 내용을 읽는 순서로 구성한다.",
  "basis": "user_explicit",
  "view": {
    "title": "프로젝트 설계",
    "sections": [
      {"title": "설계 의도", "nodeIds": ["n_REPLACE_WITH_RETRIEVED_ID"]}
    ]
  }
}
```

생성 데이터에 ID·revision·schemaVersion을 지정하지 않는다. `compileInfo.temporaryIds`에는
새 Node와 View의 ID 대응이 함께 나온다. 임시 ID 이름은 Proposal 전체에서 유일해야 하며,
`sections[*].nodeIds`에는 같은 Proposal의 **신규 Node** 임시 ID를 사용할 수 있다.
View는 다른 View를 참조하지 않는다. 제목·설명에 나타난 `tmp:` 문자열은 일반 텍스트로 보존한다.

View Patch는 `/title`, `/description`, `/sections` 및 sections 하위 경로의
`add/replace/remove`다. 섹션·Node ID 목록 교체와 배열 삽입·삭제를 지원하며 순서를 보존한다.
최종 View는 섹션을 하나 이상, 각 섹션은 Node ID를 하나 이상 가져야 한다. 같은 섹션의
중복 Node ID는 거부하고, 같은 Node를 여러 섹션이나 여러 View에서 참조하는 것은 허용한다.
ID·revision·schemaVersion 직접 변경과 Node content 복사는 허용하지 않는다.
새 Node와 View의 연산 순서와 무관하게 전체 예정 모델에서 참조를 검사한다.

배치 변경의 실행 경계는 다음과 같다.

- 생성·수정·삭제되는 View의 **변경 전후 참조 Node**를 승인 대상에 합친다. 참조를 제거해도
  이전 대상의 Strict 정책을 없앨 수 없다. Balanced는 `view_change`로 검토를 요구한다.
- View 변경 자체는 의존성 영향 탐색을 시작하지 않는다. Node·Edge 파일, lifecycle, revision은 유지한다.
  같은 ChangeSet에 실제 Node·Edge 변경이 있으면 그 변경의 영향 계산은 그대로 수행한다.
- View는 Node를 보여주는 표현이므로 View 수정·삭제는 `destructive_change`가 아니다. 이전 바이트는 저널에
  남고 rollback으로 되살릴 수 있다. Strict·Balanced의 검토 요구는 위와 같다.
- 같은 View의 update/delete는 한 ChangeSet에서 한 번만 실행한다. View 삭제가 참조 Node나
  다른 View를 함께 삭제하지 않는다.
- 전후 View 바이트와 이력을 같은 저널에 보관한다. Node·Edge·View를 함께 변경하다 중단되면
  함께 복원하며, 외부 편집이 있으면 복원 전 충돌을 보고한다.

`ModelQuery.get_view(view_id)`는 전체 View를, `get_views(node_id=None)`는 전체 또는 해당 Node를
참조하는 View 목록을 반환한다. CLI는 `inspan view <ID>`, `inspan views [--node <ID>]`다.
여러 섹션에서 같은 Node를 참조해도 조회 결과에 View를 중복 반환하지 않는다.
Node 내용이 바뀌어도 View의 참조 자체는 유지하며, [Renderer](view-renderer.md)는 현재 참조 내용을 Markdown/HTML로 출력한다.
테스트는 [View 계약](../tests/README.md#view-참조와-트랜잭션-계약)에 정리했다.

## Config 변경

프로젝트에는 `config.json` 하나만 있으며 ChangeSet의 고정 대상은 `entity: config`,
`targetId: project`다. Config 생성은 init에서 수행하며 Apply에서는 update만 지원한다.
`ModelQuery.get_config()` 또는 `inspan config`로 실제 설정과 revision을 먼저 조회한다.

Proposal의 `operations`에 다음 항목을 넣고 compile → prepare → apply를 사용한다.
`expectedRevision: 1`은 예시이며 조회한 값으로 바꾼다.

```json
{
  "opId": "op_config_update",
  "action": "update_config",
  "reason": "프로젝트 이름 변경",
  "basis": "user_explicit",
  "expectedRevision": 1,
  "changes": [
    {"op": "replace", "path": "/project/name", "value": "My Project"}
  ]
}
```

허용 경로는 `/project`, `/approval`, `/ai`, `/validation`, `/implementation` 및 그 하위 경로와 `/keyScheme`이다. `add/replace/remove`만
지원하고 최종 데이터는 Config Schema를 만족해야 한다. 없는 중간 객체는 자동 생성하지
않는다. `schemaVersion`·`revision`·임의 ID는 패치할 수 없으며 Core가 revision을 1 증가시킨다.
한 Proposal/ChangeSet에 Config update는 하나만 넣고 여러 필드 수정은 changes에 묶는다.
작업별 추가 승인 목록은 [선택 필드 계약](operation-approval.md)을 따른다.
Content 검증 선택은 [작성 규칙 계약](content-schemas.md)을 따른다. 임의 설정 필드는 받지 않는다.

승인과 적용 시점은 다음과 같다.

- Config 및 같은 ChangeSet의 Node·Edge·View 변경 전부를 **변경 전 Config**로 승인한다.
  연산 순서나 패치 중간값으로 승인 규칙을 바꿀 수 없다.
- Config는 프로젝트 전체 범위이므로 변경 전 프로젝트 기본 모드와 L0–L6의 유효 모드 중
  가장 엄격한 모드를 사용한다. Node가 없는 레이어도 포함하며 Strict override를 제거해도
  그 변경의 승인은 변경 전 Strict를 따른다. 이름·adapter 메타데이터 수정도 같은 범위다.
- Balanced에서는 `config_change`로 검토 승인을 요구한다. Autonomous는 레이어·위험·작업별 정책을
  따른다. Config 변경만을 위한 항상-수동 승인 규칙은 없다.
- Config에서는 기본/레이어 모드 완화, 명시 승인 위험·작업 항목 제거, `approval.deferReview` 추가·`maxOpen`
  상향·`destructive`의 `block`→`defer`만 `destructive_change`로 분류한다(`deferReview` 제거는 강화). 이름·adapter·검증 크기 같은 일반 설정 수정은 아니다. 생략된 위험 목록은 기본 보호 목록을 의미하므로 이를 `[]`로
  추가하는 것도 보호 제거다. 반대로 추가만으로 정책을 강화하면 그 자체는 파괴적 변경이 아니다.
- 변경이 완료 확정된 뒤 **다음 ChangeSet부터** 새 승인 정책을 적용한다. 완화·강화 모두 같다.
  이미 준비한 요청과 승인 기록은 Config 변경으로 무효화되므로 다시 준비하고 필요한 승인을 받는다.
- Content 검증은 같은 요청의 **최종 Config + 전체 최종 live Node**를 사용한다. 강화된 규칙과
  필요한 Node 수정을 함께 제출할 수 있다. 기존 binding의 제거·변경, `error`에서 `warn`으로의 완화,
  검사기 버전 변경은 `schema_migration` 위험으로 분류한다. 새 binding 추가와 `warn`에서 `error`로의
  강화는 최종 Node 전체가 이미 통과해야 하므로 마이그레이션이 아니다. 위험은 위험·모드·작업별 정책으로 승인하며 항상-수동 승인 규칙은 따로 없다.
- 준비 결과의 `contentValidation`은 선택 정책·스키마 정의·검사 버전을 요청 해시에 연결한다.
  검증 보고는 쓴 Node의 revision별 계약과 전체 live Node의 계약별 개수(`coverage`)를 남긴다.
- Config 변경 자체는 Node 내용·revision·lifecycle이나 의존성 영향 후보를 바꾸지 않는다.
  같은 계획의 실제 Node·Edge 변경은 일반 영향 분석을 그대로 따른다.

`ai.adapter`는 메타데이터다. 변경해도 Adapter를 설치하거나 AI를 실행하지 않는다.
설정 수정은 스키마 마이그레이션·코드 수정·의미 검증을 실행하지 않는다.

Config의 변경 전후 바이트·해시를 모델·이력·검증 결과와 같은 저널에 저장한다.
Config 기록 직후 프로세스가 종료되어도 Core 읽기는 복구 전까지 차단하며,
완료 마커 이전이면 설정과 모델을 함께 복원한다. Config의 외부 수정도 다른 파일과 같이
복구 충돌로 처리하고 어떤 파일도 임의로 덮어쓰지 않는다.
[Config 테스트 계약](../tests/README.md#config-정책과-트랜잭션-계약)에 경계별 실행 증거를 정리했다.

## 승인 평가

1. 직접 수정하는 Node, 변경하는 Edge의 변경 전후 양쪽 endpoint, 변경하는 View의 전후 참조 Node, 변경하는 Artifact의 binding Node, 재계산된 영향 후보와 제시된 추가 후보를 모은다.
   Artifact는 전후 binding의 Node를 모두 넣는다. 단 binding만 바꾸는 수정(`revision` 밖의 다른 필드가 같음)은 더하거나 바꾸거나 지운 binding(객체 전체 비교)의 Node만 넣는다(`artifact_model.artifact_policy_nodes`). 그대로 둔 Strict 레이어 binding만으로는 Strict가 걸리지 않는다. 경로·단위(`test` 단위 이름 포함)·`condition` 수정과 생성·삭제는 전후 binding의 Node를 모두 넣는다.
2. 변경 전 Config의 Node 레이어별 설정이 있으면 프로젝트 기본 모드를 대체한다. 영향을 받는 레이어 중 가장 엄격한 모드를 적용한다. Config 변경이 포함되면 프로젝트 기본 모드와 빈 레이어를 포함한 전체 레이어까지 합쳐 평가한다.
3. Strict는 항상 명시적 승인을 요구한다. Balanced는 아래 기준을 검사하며 Autonomous도 별도 위험 정책을 따른다. 모든 모드에서 선택 설정 `requiresExplicitApprovalForOperations`와 실제 작업이 일치하면 승인을 추가한다. 생략하거나 빈 목록이면 작업별 추가 승인은 없다.
4. `approvalRequirement.required: true`이면 `status: approved`, 해당 `requestHash`, 비어 있지 않은 `approvedBy`, 유효한 `approvedAt`이 필요하다. `false`이면 승인 파일 없이 실행하고 ChangeSet에 `approval.status: not_required`로 기록한다.
   Config에 `approval.deferReview`가 있으면 모드가 승인을 요구한 요청에 `deferral`이 붙는다. `deferral.status: deferred`면 `required: false`이지만 `requiredBy`는 그대로 남고, 승인 없이 적용한 ChangeSet은 `approval.status: deferred`로 기록한다(사람이 승인해 적용하면 `approved`). `blocked`면 `required: true`와 `blockedBy`를 둔다. 열린 사후 검토 수가 `maxOpen`에 닿았는지도 요청 해시에 들어가므로, prepare 뒤 큐가 차면 Apply는 `PRECONDITION_CONFLICT`로 거부한다([사후 검토](operation-approval.md#사후-검토-loop-모드)).
   `approvedAt`은 RFC 3339 `date-time`으로 검사한다. `not-a-date`나 `2026-13-45T99:99:99Z` 같은 값은 저널을 만들기 전에 `INVALID_CONTRACT`(`approval.schema.json`)로 거부한다. 이 검사는 선언된 의존성 `rfc3339-validator`가 제공하며, 없는 환경에서는 Core가 기동 시 `RuntimeError`로 멈춘다. 설치 환경에 따라 같은 승인 파일이 다르게 판정되는 일은 없다.
   선택 필드 `approvedVia`(`interactive_tty` | `non_interactive` | `gui` | `ai_decision`)는 결정을 받은 경로를 적는다
   (`interactive_tty`는 stdin·stderr가 TTY이고 host AI의 셸이 아닐 때만: `CLAUDECODE`가 있는 Claude Code의 셸은 의사 터미널 감싸기로 TTY가 생겨도
   사람의 터미널이 아니라 `NON_INTERACTIVE_APPROVAL`이다. 같은 판정이 `config loop-mode|ai-decides|migration`, `change-review accept`, `decisions ack`,
   지연 검토 프리셋의 `init`에도 쓰인다)(`gui`는 GUI 승인 대기 패널에서 사람이 승인·거부한 것). 있으면 ChangeSet과 저널 이력에 그대로 보존하고 `trace`에서 읽을 수 있다. 없는 승인 파일도 유효하며 Core는 이 값으로 승인 요구를 완화하지 않는다. `standard`의 repair 요청(`alwaysExplicit`)은 `interactive_tty`여야 한다. 유효한 `all`은 근거를 기록한 AI 승인도 받는다.
   `humanTerminal`(승인 정책을 약하게 바꾸는 Config 변경: `approval.decider`를 `ai`로, `approval.deferReview` 켜기·넓히기, `approval.policy` 모드 낮추기·명시 목록 줄이기)도
   `standard`에서 `interactive_tty`만 받는다(`APPROVAL_REQUIRED`). 이 요청은 모드와 관계없이 `required: true`다. `all` 활성화도 변경 전 정책으로
   승인하므로 새 권한을 자기 요청에 쓰지 못한다. 이미 유효한 `all`의 후속 요청은 그 범위의 AI 승인을 받는다. `approvedVia: ai_decision`은
   [AI 결정 모드](operation-approval.md#ai-결정-모드)의 AI 승인이다. Apply는 잠금 안에서 decider를 다시 읽어 `ai`가 아니면 `AI_DECIDES_OFF`,
   `approvalRequirement.aiDecision.decidable`이 아니면 `AI_NOT_DECIDABLE`로 거부한다. 완전 삭제의 AI 승인은 유효한 `all`에서만 받는다. ChangeSet에 `aiDecisions`가 있는데
   decider가 `ai`가 아니어도 `AI_DECIDES_OFF`다.
5. 명시적인 `rejected`는 모든 모드에서 거부한다. ChangeSet에 붙은 `approved` 표시만으로는 현재 준비 요청에 대한 승인을 대신하지 않는다.

작업별 추가 조건은 `approvalRequirement.operationReview`의 `detected`, `matched`,
`contextComplete`로 설명한다. 다른 승인 조건과 OR 결합하며 요청 하나에 승인 한 번만 요구한다.
분할·병합과 구성 연산, rollback의 실제 복원 효과, 완전 삭제도 검사한다.
Core가 적용 직전에 분류와 요구를 재구성하므로 호출자가 제출한 이유로 우회할 수 없다.
[분류 기준·설정](operation-approval.md)을 참고한다.

### Balanced의 자동 적용 기준

다음 조건을 **모두** 만족해야 한다.

- 직접 대상·관계 양 끝·영향 후보의 Node가 변경 전후 모두 `draft`다. 새 Node는 생성 후 상태를 본다.
- 연산은 Node 생성, 기존 값을 지우거나 덮어쓰지 않는 Node 추가 Patch, `suggested` Edge 생성뿐이다.
  suggested 연결만 더하는 파일 추적도 포함한다. Artifact 등록, 단위 추가, `suggested` binding 추가처럼
  기존 binding·단위·파일 필드를 바꾸거나 지우지 않는 Artifact 연산이다(`approval.artifact_review`. `test` 단위 이름 바꾸기도 단위 변경이다). 근거는 suggested Edge와 같다.
  확인되지 않은 추적을 더할 뿐 잃는 것이 없다. `confirmed` binding 추가·확정은 확정 Edge처럼, binding 변경·삭제와 Artifact
  삭제는 덮어쓰기처럼 계속 `artifact_change`로 검토한다. 연결된 Node가 draft가 아니면 `non_draft_node`다.
  관계 종류(`follows`·`deviates`·`consumes` 포함)는 판정에 쓰지 않고 status만 본다. 파일 `condition`(dead/stale)을
  붙이거나 바꾸거나 지우는 연산은 새 파일이어도 `artifact_change`다. condition에는 suggested 단계가 없고 테스트를 커버리지에서 빼기 때문이다.
  효과는 suggested만 더하는 흐름에 한정된다. `confirmed` binding을 더하는 Artifact 배치는 이 완화로 자동 적용되지 않고
  `requiredBy`가 이유를 보인다. 의도한 정책이다: 확정 연결은 사람이 본다.
  예외는 `basis: authored`로 compile한 연산이다. Apply가 이력과 `authoredFor.nodeIds`(살아 있는 구현 레이어 Node만, 파일을 고친 근거가 다시 확인될 때)에서 다시 계산한 범위 안의 Node에 confirmed binding을 더하거나
  suggested binding을 확정하는 것은 추가 작업이다([authored binding](operation-approval.md#authored-binding)).
- 계산된 위험 작업이 없고, 영향 후보에 `review` 또는 `update`가 남아 있지 않다.
- 영향받는 레이어에 더 엄격한 모드가 없다.

`review`·`approved`·`deprecated` Node에 영향을 주거나 `confirmed` Edge를 만들면 승인이 필요하다.
Node의 상태와 무관하게 삭제·덮어쓰기는 자동 추가 작업에 포함되지 않는다. 한 ChangeSet의
일부 연산만 자동으로 분리 적용하지 않으며, 중요한 변경이 하나라도 있으면 전체 요청을 승인받는다.
특정 레이어를 하드코딩하지 않는다. Foundation·Domain 등의 승인 강도는 `layerModes`로 설정한다.
레이어 override가 모두 Autonomous면 Autonomous 규칙, 하나라도 Strict면 Strict 규칙을 따른다.

코어는 변경 전후 모델, 실제 Patch의 삭제/덮어쓰기 여부, 다시 계산한 영향을 사용한다.
내용 수정으로 자동 draft 복귀하더라도 변경 전 review/approved 상태를 고려하여 승인을 요구한다.
명시적 상태 전환은 Balanced 자동 추가 작업에 포함되지 않는다. Strict는 항상 승인,
Autonomous는 영향 레이어와 별도 위험 정책 내에서 상태 전환을 자동 실행한다.
에이전트가 전달한 `basis`, `ready`, 빈 영향 목록이나 `decision: none`으로 계산된 검토를 없앨 수 없다.
기존 Node에서 출발하는 관계 추가·수정은 변경 전후 중 한쪽이 전파 Edge(`confirmed`, `related_to` 아님)일 때만
source를 검토 후보로 만든다. suggested 관계 추가는 후보를 만들지 않는다("suggested Edge는 전파 근거가 아니다",
제거 규칙과 같다). `watchPaths` 밖의 초안 필드 추가처럼 영향 후보가 없으면
자동 처리한다. `/content/x-*` 주석 키만 바꾼 편집도 후보를 만들지 않는다([주석 키](proposal-compiler.md#json-patch-지원-범위)).
그런 편집은 `review`·`approved` Node를 `draft`로 되돌리지도 않는다(`node_lifecycle.revise_node`). 설계 필드가
그대로라 승인 상태도 그대로이고, 상태 변경이 없으니 Node 전체 seed도 없다. 편집 자체는 초안이 아닌 Node의 수정이라 Balanced에서
`non_draft_node`로 계속 승인을 받는다.
이는 구조 기반 실행 분류이며, 의미적 중요도나 구현 정합성이 검증됐다는 뜻은 아니다.

Balanced의 준비 결과는 `approvalRequirement.balancedReviewReasons`에 다음 사유를 기록한다.
빈 배열은 Balanced 자체의 검토 사유가 없다는 뜻이다. 최종 실행 여부는 항상 `required`로 확인한다.
이 목록도 `requestHash`와 트랜잭션 저널의 원래 준비 요청에 포함된다.

| 코드 | 의미 |
| --- | --- |
| `non_draft_node` | 영향 대상에 초안이 아닌 Node가 있음 |
| `confirmed_relationship` | 확정 관계를 생성함 |
| `relationship_update` | 기존 Edge의 연결·유형·상태·근거·감시 경로를 수정함 |
| `view_change` | View 생성·수정·삭제로 문서 구성이나 참조를 변경함 |
| `config_change` | 프로젝트 설정을 변경함; 변경 전 기본·전체 레이어 정책으로 평가 |
| `lifecycle_transition` | Node의 설계 상태를 명시적으로 전환함 |
| `impact_review` | 영향 후보의 검토 또는 수정이 필요함 |
| `risky_change` | 삭제·덮어쓰기 등 위험 작업이 있음 |
| `incomplete_context` | 승인 평가를 직접 호출하면서 연산·영향 문맥을 생략함 |
| `artifact_change` | 추가 작업(suggested 연결만 더하기, 범위 안의 authored 연결)이 아닌 Artifact 변경(confirmed binding 추가, `gap`을 단 confirmed binding 추가(authored 범위 안이어도), binding·단위·파일 필드 변경·삭제, `condition` 설정·변경·삭제, Artifact 삭제) |
| `unclassified_operation` | 자동 허용 대상으로 분류되지 않은 연산 |

**승인 이유 설명.** `approvalRequirement.requiredBy`는 승인을 요구한 규칙마다 한 항목을 둔다.
`rule`은 `strict_mode`(레이어), `balanced_review`(`reason`과 그 사유를 낸 `operationIds`·`nodeIds`), `explicit_risk`,
`operation_review`, `always_explicit`이고 `message`가 한 문장으로 설명한다. `risky_change`와 `explicit_risk`의 `operationIds`는
다시 계산한 전후 상태가 파괴적인(`destructive_change`) 연산이다. 변경 전체의 위험(재배분, content 규칙 마이그레이션, 다른 버림)은
연산을 가리키지 않으므로 `operationIds`가 없을 수 있다. 승인이 필요 없으면 빈 배열이다.
결정은 `required`, `balancedReviewReasons` 등의 필드가 내리며 `requiredBy`는 그 근거를 보일 뿐이다.
prepared 요청은 이 필드와 `impactAnalysis`([영향 설명](proposal-compiler.md#영향-후보와-suggested-edge))를 늘 가진다.
`impactHops`는 계산된 hop이 있을 때만 둔다.

`approval_requirement(config, nodes, affected_ids, risks)`처럼 문맥 없이 호출하면 Balanced는
승인을 요구한다. Apply는 검증한 `operations`, `impacts`, `before_nodes`를
키워드 인자로 넘긴다. 직접 정책 API의 결과만으로 실행을 허용하지 않으며 Apply가 재구성한다.

위험 분류 `destructive_change`는 Patch 문구가 아니라 Core가 재구성한 **변경 전후 문서**로 판단한다. 모든 이전 값은 저널에 남고 rollback으로 되돌릴 수 있으므로 값 수정 자체는 손실이 아니다. 파괴적 변경은 다음과 같다. Node 삭제, Node `summary`·`content`에서 대신할 키 없이 기존 키 제거·배열 축소·객체나 배열을 스칼라로 바꾸는 것(`content`의 최상위 `x-*` 주석 키는 따로 본다. 주석 키를 더하거나 고치거나 지우는 것은 `annotation_only`로 손실이 아니고, 설계 키를 주석 키로 옮기면 설계에서 빠진 것이다), 열린 `x-conflicts` 항목을 `resolved`로 닫지 않고 숨기는 것(항목·키 삭제, ID 변경, 항목이 깨짐, `open`인 채 `path` 변경이나 기존 해석의 삭제·문구 변경. 해결·`inContent` 이동·해석이나 출처 추가·`topic`·`nodeIds` 수정은 아니다. 모양이 깨진(`malformed`) 항목은 다른 주석과 같다), `confirmed`이면서 `related_to`가 아닌(영향을 전파하는) Edge의 삭제나 `confirmed` 해제, Edge endpoint·유형 변경, Config의 승인 보호 완화, confirmed `verifies` binding 수가 줄어드는 Artifact 변경(등록 삭제나 binding 제거·확정 해제: Node가 테스트된다는 근거가 사라진다), Node split/merge, 영구 삭제다. 제목·값·배열 원소 수정, 키·원소 추가, 키 이름 변경(같은 자리에 더한 키가 지운 키 값의 구조를 그대로 가지면 이름 변경이다. 더한 키 하나는 지운 키 하나만 대신한다), `suggested` Edge의 거절·삭제·근거 수정, `watchPaths` 조정, View·휴지통 기록 변경, confirmed `verifies` 수를 줄이지 않는 Artifact 변경, rollback과 휴지통 복원은 그 자체로 파괴적이지 않다. 단 rollback이나 복원이 위 손실을 되돌리는 효과를 내면(예: 생성한 Node를 지우는 보정) 같은 기준으로 분류한다. `suggested`/`rejected` Edge를 `confirmed`로 올리는 `update_edge`(작업 유형 `edge.confirm`)도 손실이 아니다. 따로 `weakens_rule`은
변경 전 Node가 규칙(L0, 또는 `approval.RULE_TYPES` 유형의 L1)일 때 삭제·deprecated 전환·설계 값(`summary`·`content` 설계 키의 잎)
수정이나 제거를 표시한다(값 추가와 `x-*` 주석은 아니다. rollback·복원도 같은 기준)([승인 규칙](operation-approval.md)). Balanced는 확정 관계를 만드는 이 수정에 `confirmed_relationship`과 `relationship_update` 사유로 계속 승인을 요구하고, Autonomous는 레이어·`requiresExplicitApprovalForOperations`(`edge.confirm`) 정책 안에서 자동 적용할 수 있다. 변경 전 `requiresExplicitApprovalFor`에 해당 위험이 있으면 별도 명시적 승인이 필요하다. 설정이 생략되면 파괴적 변경·배포·스키마 마이그레이션을 명시 승인 대상으로 취급한다. 빈 배열은 프로젝트가 그 별도 요구를 명시적으로 해제한 설정이며, 이를 새로 추가하는 변경도 변경 전 정책의 승인을 따른다. 외부 배포와 마이그레이션은 실행 연산에 포함되지 않는다.

위험 `important_change`도 같은 자리에서 판정한다. update·transition·delete(휴지통)·복원(rollback 포함)의 재구성한 변경 전후 Node와,
split/merge(`validate_restructuring` 뒤 각 source Node)마다 `important.broken_important`를 부른다. 변경 전 Node의 `x-important` 항목이
깨지면(값이 성립하지 않게 됨, 항목 삭제·수정, Node 삭제·deprecated·merge·split) 그 연산 ID로 위험을 올리고 깨진 항목을
`approvalRequirement.importantChanges`(`[{nodeId, key, path, why, value, change, newValue?}]`, `change`는 `changed`·`removed`)와
요청 경고 `IMPORTANT_CHANGE: KEY PATH: 이전 -> 새 값 (change; important: "why"); explicit approval required (person, or AI with delegated all scope)`에 남긴다. 경고는 커밋 저널의 요청에도 남는다.
변경 전에도 성립하지 않던 값은 세지 않는다. 승인 판단은 [운영 승인](operation-approval.md#중요-값-important_change)을 따른다(모든 모드에서
필요, 미루지 않음, `standard`에서 AI 결정 불가). `approval_for`는 `standard`의 `importantChanges` 요청에 사람의 승인(`interactive_tty`·`gui`,
또는 그 사람의 말 `reason`이 든 `non_interactive`, `approvedBy`가 `ai:`가 아님)만 받는다(`important_approval_refusal`: AI 결정
`ai_decision`은 `AI_NOT_DECIDABLE`, 그 밖은 `APPROVAL_REQUIRED`, 메시지에 사람 줄).
유효한 `all`에서는 같은 변경에 `scope: all`을 기록한 AI 승인을 받는다. 전후 중요 값, 이유·근거, 요청 해시와 변경 전 Config를 다시 검사한다.

별도 위험 요구를 빈 배열로 해제해도 Balanced의 비파괴적 추가 작업 조건은 유지된다.
따라서 Node·Edge 삭제와 내용 손실은 Balanced에서 계속 승인이 필요하다. draft Node의 손실 없는 값 수정은
영향 검토가 없으면 자동 적용된다. Edge 수정은 새 watchPaths 추가처럼
비파괴적인 경우에도 `relationship_update`로 검토를 요구한다. Autonomous는
replace/remove/기존 키 덮어쓰기의 별도 위험 정책을 따른다.

의존성은 `confirmed`만 전파 후보로 사용하고 `related_to`는 제외한다. 배열 삽입/삭제는 뒤쪽 인덱스를 바꾸므로 배열 전체 경로로 영향을 보수적으로 계산한다. 생성·수정·삭제되는 Edge의 endpoint는 suggested 상태라도 정책 평가에 포함한다. 그래프 관계 자체를 바꾸는 승인과 의미적 변경 전파는 별개다.

## 깨진 레코드 복구(repair)

[복구](repair.md). Core 밖 편집으로 깨진 Node·Edge·View 파일을 ChangeSet의 `action: repair`로 고친다
(Artifact·휴지통 항목은 [아래](#artifact휴지통-항목-복원)).
journal repair ChangeSet은 `inspan repair <target>…`·`--all`이 만든다([cli.md](cli.md#저널-버전으로-복원)). 경로 2의 `replace_*` Proposal은
compile이 같은 연산 검사(`check_repair_operation`)를 거쳐 만든다([cli.md](cli.md#proposal로-다시-쓰기)).

- **repair만 담은 ChangeSet.** 다른 연산과 섞거나 `reverts`·`restructuring`을 두면 `INVALID_OPERATION`이다. repair ChangeSet은
  되돌리지 않으므로, 함께 묶인 일반 연산도 되돌릴 수 없게 되기 때문이다.
- **시작 검사 완화(이것뿐).** 현재 모델의 오류가 모두 대상 파일의 JSON·스키마 오류, 대상을 가리키는 Edge·View·Artifact의 연쇄 오류,
  대상이 고치는 중복 key·중복 id(보유 파일 중 하나만 대상 밖)일 때만 진행한다(`validate.repair_blockers`). 아니면 `INVALID_MODEL`이고,
  메시지는 고치지 않은 레코드와 그 밖의 처음 몇 개 오류(목록에 든 레코드의 오류는 다시 적지 않는다)를 적고 `inspan repair --check`를
  가리킨다. repair 연산이 없는 요청에는 이 완화가 없다.
- **최종 검사는 그대로.** `check_model(after)` 전체 검사다. 깨진 레코드가 남으면 같은 `INVALID_MODEL`로 그 목록과
  "한 ChangeSet에서 모두 고친다(`inspan repair --all --out design/repair-<hash>.prepared.json`)"를 안내한다.
- **대상 판정.** `model_repair.repair_target`이 `--check`와 같게 판정한다. 깨지지 않은 파일은 `INVALID_OPERATION`(update를 쓴다),
  소거된 Node는 `PERMANENTLY_ERASED`, 쓰는 경로(journal/proposal)가 불가하면 그 사유로 `INVALID_OPERATION`이다. 다른 Node가
  편집되어 key가 겹친 손대지 않은 쪽은 "not broken"으로 거부하고, 편집된 쪽을 고치면 겹침이 풀린다.
- **전제조건.** 현재 파일의 바이트 해시가 `beforeFileHash`와 같아야 하고, `replacesTransactionId`(journal이면
  `sourceTransactionId`도)가 그 경로의 마지막 커밋 쓰기여야 한다. 다르면 `PRECONDITION_CONFLICT`다. 없는 파일은 `INVALID_OPERATION`이다.
- **저널 값.** 마지막 쓰기는 캐시를 쓰지 않고 모든 manifest에서 다시 만든 인덱스로 정한다(`repair_journal`). 그 after를
  `HistoryQuery.committed_snapshot`으로 읽고 인덱스 해시와 맞춘다. 요약할 수 없는 저널이 있으면 거부한다.
- **revision.** 저널 쓰기(before·after)와 현재 파일의 정수 revision 중 최댓값 + 1이어야 한다(`INVALID_ENTITY`). 2^53−1보다 큰
  외부 revision과 `"x"` 같은 값은 무시한다.
- **lifecycle.** journal은 저널 값을 revision만 바꿔 그대로 복원한다. proposal은 update 규칙을 따른다(review·approved에서
  title·summary·content가 바뀌면 draft, 저널 값이 없으면 draft).
- **바꿀 수 없는 필드.** proposal도 update가 못 바꾸는 필드는 저널 값 그대로다(`KEPT`): `schemaVersion`, Node `key`·`keyAliases`·`layer`·`type`,
  Edge `origin`, `createdAt`·`updatedAt`(key 충돌로 새 key를 받는 재작성의 key·`keyAliases`는 [rekey](#중복-key-새-key-발급rekey) 규칙). 저널 값에 없는 필드는 깨진 파일의 값만 허용한다. 손으로 만든 ChangeSet도 같다(`INVALID_ENTITY`).
  `data.id`는 대상 id여야 한다(파일 이름과 id는 다른 곳에서 맞춰 보지 않는다).
- **`ambiguous` 재작성.** 저널 값이 하나가 아니면 레코드를 남긴 후보 쓰기 중 하나와 `KEPT` 필드가 모두 같아야 한다(아니면
  `INVALID_ENTITY` "a rewrite keeps <field> as one journaled version"). lifecycle은 draft다. 요약은 맞는 첫 후보(정렬 순)를
  `basisTransactionId`로, 그에 대한 diff를 `journalChanges`로 보인다. ChangeSet 연산에는 이 값을 두지 않는다.
- **승인.** `node|edge|view|artifact|trash.repair`는 모든 모드에서 명시 승인이 필요하다(`approvalRequirement.alwaysExplicit`). Balanced 사유는
  `repair`다. prepared `repairs[]`에 경로·상태·원인·처음 오류·바이트 해시·크기·마지막 쓰기·revision과 두 diff(`changes`: 깨진 문서 → data,
  `journalChanges`: 저널 값 → data)를 담는다. journal repair가 오류 필드 밖의 외부 편집을 버리면 `droppedEdits`(JSON Pointer)와
  `warnings`에 적는다. `inspan approve`는 repair 요청에 `--non-interactive`를 거부하고, Apply는 `approvedVia`가 `interactive_tty`가
  아닌 승인(없음, `gui` 포함)을 `APPROVAL_REQUIRED`로 거부한다. GUI는 repair 요청을 승인하지 않는다. 사고 방지 장치이지 증명은 아니다. 손으로 쓴 승인 파일은 터미널이라고 적을 수 있다.
- **영향.** journal repair는 마지막 승인 상태로 돌아가므로 영향 후보를 만들지 않는다. proposal repair는 update처럼 최종 그래프에서 계산한다.
- **저널.** JSON이 아닌 before는 `beforeOpaque: true`로 바이트 그대로 남는다. JSON이지만 스키마가 깨진 before는
  표시 없이 남는다. 복구(`recover`)는 바이트 단위라 깨진 바이트를 그대로 되돌린다.
- **바꿀 쓰기가 하나가 아닐 때.** `ambiguous` 경로의 repair는 `replacesTransactionId`가 null이다. repair가 저널 순서의 마지막 쓰기가 되므로
  고친 레코드는 다시 마지막 쓰기 하나를 갖는다([저널 순서](#저널-순서)).
- **소거.** repair 저널이 있어도 영구 소거할 수 있다. 소거는 repair 항목을 연산 `targetId`로 판정하고 opaque before를 decode하지
  않는다. 그 Node의 repair 항목과 `repairs[]` 항목은 지우고, 다른 레코드의 repair는 그대로 둔다([삭제 계약](node-restructuring.md)).

### 중복 id 사본 제거(discard)

ChangeSet의 repair `source: discard`. 같은 id를 가진 파일 중 사본 하나를 지운다(`data`·`sourceTransactionId` 없음).
`inspan repair --discard PATH`나 Proposal `discard_node|edge|view`가 만든다([cli.md](cli.md#중복-id-사본-제거)).
- **남기는 파일.** 자기 경로(파일명 = id)에서 `journaled`·`unrecorded`인 파일이다. `--check`는 이 파일을
  "not broken"으로 보이고, 나머지 보유 파일이 대상이다. 그런 파일이 없으면 Core가 고르지 않는다.
- **지울 수 있는 사본.** 저널 쓰기가 남기지 않은 파일만: `unrecorded`이거나 마지막 쓰기가 삭제다. 소거된 id·파일명은 거부한다.
  마지막 쓰기가 남긴 파일은 경로 1·2로 고친다. `--all`은 사본을 지우지 않는다. 이름으로만 지정한다.
- **연산.** `targetId`는 파일명(유효한 id가 아니어도 된다), `path`는 그 파일, `replacesTransactionId`는 마지막 쓰기(삭제) 또는 null이다.
  전제조건과 대상 판정은 다른 repair와 같다(`check_repair_operation`).
- **유지 규칙.** 지운 id는 남는 파일 하나가 계속 가져야 한다. 모든 보유 파일을 지우거나 다른 id로 다시 쓰면 `INVALID_OPERATION`
  "a discard keeps one holder of the id"다(`complete_discards`).
- **승인.** `node|edge|view.repair`(항상 명시 승인). `repairs[]`는 `recordId`(사본이 가진 id), `keptPaths`, `changes`(사본 → 남는
  레코드 diff), `revision.to: null`을 담는다. 내용이 다르면 경고와 `destructive_change`다. `inspan approve`도 이 diff를 보인다.
- **저널.** manifest 항목은 before 바이트와 `after: null`이다. 인덱스에서 그 경로의 마지막 쓰기는 삭제다.
  `inspan diff`는 파일 전체 제거로, `inspan log --entity … --target <recordId>`는 `operation`으로 보인다. 복구는 사본 바이트를 되돌린다.
- **rollback.** discard ChangeSet은 되돌리지 않는다.
- **소거.** 사본이 그 Node였으면 항목 전체를 `erased`로 가리고 연산도 `erased`, `repairs[]` 항목도 지운다. 다른 레코드의 사본은
  다른 repair before와 같이 검사한다.

### 중복 key 새 key 발급(rekey)

ChangeSet의 repair `source: rekey`(`entity: node`만). 같은 key를 가진 Node 중 나중에 만든 쪽의 마지막 저널 버전에 새 key를 준다.
`inspan repair <path>`·`--all`이나 Proposal `rekey_node`가 만든다([복구](repair.md#중복-key-새-key-발급rekey)).
- **대상.** `--check`의 `routes.rekey.available`인 파일(key가 저널 key인 보유 파일: `journaled`, 또는 마지막 저널 쓰기의
  key가 같은 `edited`, 처음 만든 보유 파일 밖)만. 남기는 파일은 `NOT_BROKEN` 접두어의 `INVALID_OPERATION`이다. 만든 순서는 저널 create의
  저널 순서, 같은 시각이면 Node ID 순이고 저널 create가 없는 보유 파일이 먼저다. `edited` 대상의 rekey는 저널 밖 편집을 버린다
  (`repairs[].droppedEdits`와 prepare 경고).
- **연산.** `data`는 저널 값에서 `key`·`keyAliases`(기존 + 옛 key)·`revision`(최댓값 + 1)만 바꾼다. `sourceTransactionId` 없음,
  전제조건 `beforeFileHash`·`replacesTransactionId`. 검사(`check_rekey`): 저널 key가 `routes.rekey.key`가 아니거나 다른 필드가 다르면
  `INVALID_OPERATION`, `keyAliases`·레이어 접두어·같은 key는 `INVALID_ENTITY`, 새 key가 읽히는 Node·휴지통 파일의 key나 `keyAliases`이면
  `KEY_CONFLICT`다(다시 prepare·compile). 쓰인 key 집합은 요청의 스냅샷마다 한 번 읽는다(`reserved_keys`). 새 key 검사(`check_new_keys`)는
  `keyAliases`도 쓰인 key로 센다.
- **재작성.** 같은 파일의 `source: proposal` repair도 새 key를 받아야 한다. key·`keyAliases`는 위와 같이 검사하고(`check_new_key`) 나머지 관리 필드는
  일반 재작성처럼 저널 값을 유지한다. `repairs[]`에 같은 `rekey`가 붙는다.
- **승인.** `node.repair`(항상 명시 승인). `repairs[]` 항목에 `rekey: {from, to, keptPaths}`가 붙고 `inspan approve`가 `REKEY` 줄로 보인다.
  영향 후보는 만들지 않는다.
- **rollback·소거.** 다른 repair처럼 rollback하지 않는다. 남긴 Node를 소거할 때 다른 Node의 rekey 항목은 소거를 막지 않는다.

### 중복 Artifact path 병합(merge)

ChangeSet의 repair `source: merge`(`entity: artifact`만)와 나머지 보유 Artifact의 `source: discard`. 같은 파일을 등록한 Artifact 중
먼저 만든 것이 나머지의 binding·unit을 받는다([복구](repair.md#중복-artifact-path-병합merge)). `inspan repair`가 만든다.
- **검사.** `check_merge`가 지금 파일들로 병합을 다시 계산해 `data`와 다르면 `INVALID_OPERATION`이다. 병합 없는 discard와
  나머지를 모두 discard하지 않는 병합도 `INVALID_OPERATION`이다(`complete_discards`). 시작 검사는 보유 Artifact가 모두 대상일 때만 통과한다.
- **승인.** `artifact.repair`(항상 명시 승인). `repairs[]`의 병합 항목에 `mergedPaths`, discard 항목에 `recordId`·`keptPaths`가 붙는다.
  합쳐지지 않는 필드가 있으면 경고와 `destructive_change`다.

### Artifact·휴지통 항목 복원

ChangeSet의 repair `entity: artifact|trash`. JSON·스키마가 깨진 `model/artifacts/a_*.json`·`trash/nodes/t_*.json`을 마지막
저널 쓰기로 되돌린다(경로 1만). `inspan repair PATH`·`--all`, 또는 Proposal `restore_journal_artifact|trash`가 만든다.
- **범위.** `source: proposal`은 `INVALID_OPERATION` "journal restore only"다. 미기록 파일은 경로가 없다. 중복 id는 `outOfScope`다.
- **연산.** 다른 journal repair와 같다: 저널 값, revision은 최댓값 + 1, 전제조건 `beforeFileHash`·`replacesTransactionId`.
- **승인.** `artifact.repair`·`trash.repair`(항상 명시 승인). 휴지통 항목의 Node는 저널 값의 `node`로 정책을 정한다.
- **rollback.** 고친 휴지통 항목의 삭제 ChangeSet rollback은 `ROLLBACK_CONFLICT`다. `inspan restore`는 된다.
- **소거.** 그 Node의 휴지통 항목 repair는 항목 전체를 `erased`(entity `trash`)로 가리고 연산·`repairs[]`도 지운다.

### config 복구

ChangeSet의 repair `entity: config`, `targetId: project`, `path: config.json`.
JSON·스키마가 깨졌거나 content policy가 거부되는 `config.json`을 고친다. 경로 1은 `inspan repair config.json`, 경로 2는 Proposal
`replace_config`(`inspan repair --draft-out FILE config.json`)다.
- **범위.** `config.json`이 없으면 저장소가 열리지 않으므로(초기화 미완료) 범위 밖이다.
- **시작 검사.** 깨진 config는 정책이 아니다. 시작 모델은 preset 없이 `init`이 쓰는 config(`project.default_config`: `balanced`, 명시 승인 위험 3종)를 읽고,
  승인 요구와 content policy 변경(`schema_migration`)을 그 기준으로 판정한다. 새 config의 정책은 사람이 승인한 그대로 쓴다.
- **승인.** `config.repair`(항상 명시 승인). 다른 깨진 레코드와 함께 있으면 한 ChangeSet에서 고친다.

## 저장 구조

```text
project/
├── .inspan.lock                 # 영구 경로, OS가 잠금 수명 관리
└── .inspan/
    ├── config.json
    ├── model/{nodes,edges,views,artifacts}/*.json
    ├── changes/<ChangeSet ID>.json   # 성공 시 status applied
    ├── validations/<transaction ID>.json
    ├── transactions/<transaction ID>/manifest.json
    ├── trash/nodes/*.json            # 휴지통; Apply가 Node 삭제·복원과 함께 쓴다
    ├── erasures/{nodes,events}/      # 영구 삭제 tombstone과 영수증(Apply 밖, erasure 모듈)
    ├── reviews/ artifact-observations/ test-runs/ git-links/ important-kept/   # append-only 기록(Apply 밖)
    └── cache/                        # 파생 인덱스. 안의 파일은 지워도 다시 만든다(폴더가 없으면 쓰지 않는다)
```

검증 보고(`validations/`)의 `nodes`는 이 트랜잭션이 쓴 live Node만 나열한다(`coverage.listed: written`).
Config 연산이 있으면 모든 Node의 계약이 바뀔 수 있으므로 모든 live Node를 나열한다(`all`). `coverage`는 같은 검사에서 모든
live Node를 `{status, contract, nodeCount}`로 센다. 바뀌지 않은 Node의 행은 그 Node를 마지막으로 쓴 보고서에 있다.
검증기 버전·추가 검사 버전·내장 스키마 정의 해시가 그 사이 바뀌었으면 옛 행은 옛 계약 기준이다.
현재 계약은 `coverage`에 있다([콘텐츠 검증 근거](content-schemas.md)).

영향 경로: Core가 Edge를 따라 영향 후보에 닿아 hop이 생기면 prepared 요청과 ChangeSet이 `impactHops`를 갖는다.
hop `{nodeId, edgeId, toNodeId}`는 계산 당시 Edge의 `from`→`to` 한 걸음이고, 후보마다 경로 목록 대신 표 하나를 공유한다.
후보의 경로는 그 Node에서 hop을 따라간 closure다(`impact_paths.edge_ids`). 크기는 Edge 수에 비례한다(1,200단계 chain 뿌리 수정: manifest 약 3 MB 미만).
- hop이 없으면(후보 없음, 또는 아무도 닿지 않는 Edge 변경 출발 Node만 후보) 요청과 ChangeSet에 `impactHops`가 없다.
- 계산된 후보는 `viaEdgeIds`를 갖지 않는다. 호출자가 적은 `viaEdgeIds`는 그대로 그 후보의 경로다.
- prepare는 계획의 hop마다 Edge가 시작·최종 그래프에 같은 끝점으로 있는지 보고, 아니면 `INVALID_REFERENCE`다. Core가 다시 계산하지
  않는 계획 전용 후보는 계획의 hop closure를 `viaEdgeIds`로 적는다.
- 이력 ChangeSet은 요청의 hop을 기록한다(rollback·저널 복원 계획 포함). 요청에 hop이 없으면 계획의 hop도 남기지 않는다.

### 저널 순서

manifest `createdAt`은 Apply가 저널을 쓴 시각이다(마이크로초 UTC, `timestamp('microseconds')`). 커밋 쓰기의 순서는 이 시각,
같으면 transaction id다(`model_store.time_order`). 경로의 마지막 쓰기(헤드)는 이 순서로 정한다(`model_repair.journal_writes`·`journal_head`).
- 헤드의 before를 만든 마지막 앞 쓰기가 부모다. 부모 뒤에 다른 쓰기가 있으면 분기라 `ambiguous`다. 부모가 없으면 헤드와 before가 같은 다른 쓰기가 분기다. 뒤에 쓰기가 하나 더 오면 그 쓰기가 헤드다.
- manifest 항목은 앞 쓰기를 적지 않는다. Core 밖 편집 위에 쓰면 그 바이트가 이번 쓰기의 before로 저널에 남는다.
  외부 편집은 승인 사유가 아니다. 승인 필요 여부는 이번 요청의 연산·영향으로만 정한다.

Apply 저널이 다루는 경로는 `config.json`, `model/`, `changes/`, `validations/`, `trash/`다. 나머지 경로의
목적과 각 경로를 쓰고 읽는 모듈은 [아키텍처 문서의 저장소 절](architecture.md#3-디스크-위-저장소inspan)에 있다.

저장된 계획이 다른 파일명으로 `changes/`에 저장되어 있으면 같은 파일을 갱신한다. 동일 ID에 다른 계획이 있거나 이미 실행한 이력이 있으면 충돌/중복으로 거부한다. committed 저널도 중복 실행 방지 근거로 사용한다. 복원 완료된 실패 작업의 같은 계획은 현재 사전 조건과 승인을 다시 검사한 후 새 transaction ID로 재시도할 수 있다.

각 manifest에는 상태, 원래 요청·승인, 변경 파일별 **변경 전후 원본 바이트(Base64)**, SHA-256 해시, 오류·충돌 정보가 들어간다. manifest 전체에도 체크섬을 둔다. JSON 공백·키 순서까지 이전 바이트로 복원할 수 있으며, before가 null이면 원래 없던 파일이다. `beforeOpaque: true`인 before는 JSON이 아닌 깨진 파일 바이트이며 decode하지 않는다. `load_manifest`는 decode·스키마·`manifestHash`·transaction ID·소거 표시·경로 안전만 검사한다. `manifestHash`가 나머지 내용을 덮는다. 복구는 이 바이트를 그대로 되돌린다. 저널은 캐시가 아니므로 삭제하거나 재생성 가능한 데이터로 취급하지 않는다. 설계의 과거 내용도 포함하므로 모델과 같은 접근 권한으로 관리한다.

`HistoryQuery`와 `inspan log/trace/diff`는 이 기록을 읽어 실행 시도·승인·영향·실제 전후 변경을
조회한다. 미완료 트랜잭션이 있으면 읽기 gate가 차단하므로 먼저 복구해야 한다.

`cache/transactions-index.json`은 저널의 **파생 인덱스**다. transaction ID마다 상태, ChangeSet ID,
생성 시각, requestHash, 연산 대상 ID, 경로별 전후 해시(`files`), 그리고 manifest 파일의 크기와 mtime을 적는다. 필요한 키가 있고 크기/mtime이 같은 종료 상태(`committed`,
`rolled_back`) 항목은 그대로 쓴다. gate는 나머지 manifest만 다시 읽어 상태와 transactionId를 검사하고, 인덱스는
gate가 갱신하며 원자적으로 쓴다. 인덱스가 없거나 손상되면 전체를 다시 읽어 재생성하고, 쓸 수
없으면 경고만 남기고 작업은 계속된다(`inspan init`이 만드는 `cache/` 디렉터리가 없는 저장소에는
기록하지 않는다). 인덱스는 유일한 원본이 아니다. 복구·rollback·diff·trace·소거처럼 특정 저널을
실제로 다루는 경로는 그 manifest를 스키마·manifestHash까지 검증(`load_manifest`)하며, 요약할 수 없는
manifest는 전부 읽어 검증한다. 준비 단계의 중복 실행 검사와 Node ID 예약도 이 인덱스를 쓰므로
무관한 과거 저널 하나의 계약 드리프트가 모든 작업을 막지 않는다. repair는 무엇을 쓸지 인덱스로 정하므로 캐시 항목을 쓰지 않고
모든 manifest 헤더를 다시 읽는다(`transaction_index(fresh=True)`).
복원된 실패 시도와 완료된 변경을 구분하며 조회 자체는 복구나 rollback을 수행하지 않는다.
[History 계약](history.md)에 근거 누락·충돌 처리와 과거 Edge 버전의 한계를 정의한다.

## 적용 순서와 완료 지점

1. 프로젝트 gate 획득. 다른 Core 쓰기·읽기 작업이나 미완료 저널이 있으면 중단한다. 대기를 지정하면 그 시간까지만 재시도한다.
2. 현재 스냅샷·스키마·그래프·계획 상태를 검사한다. update/delete의 revision과 beforeHash, create의 ID/Key/실제 파일 경로 충돌을 확인한다.
3. 전체 예정 모델을 메모리에서 구성하고 검증한다. 파일 적용 이전에 참조·중복·확정 순환·타입별 콘텐츠 규칙을 검사한다. 모델 검사는 ChangeSet 파일(`changes/`)을 읽지 않는다. 과거 ChangeSet은 이력 조회(`HistoryQuery`)가 검사하고, 새 이력 문서는 그 문서 하나만 ChangeSet 스키마와 문서 안 규칙(연산 ID 중복, `causedByOperationId`, repair 경로, 관리 필드 patch 금지)으로 검사한다. 검증 보고서는 이 단계의 콘텐츠 검사 결과를 그대로 쓴다. 한 번의 prepare/apply 안에서 같은 바이트를 같은 내장 스키마로, 같은 스냅샷을 모델 규칙으로 다시 검증하지 않도록 호출 범위 memo를 쓴다.
4. 준비 요청과 현재 재구성 결과가 동일한지 검사하고(`rebuild_request`) 승인 정책을 평가한다.
5. 변경 예정 바이트를 포함한 `prepared` manifest를 임시 파일에 기록·fsync·replace하여 먼저 보존한다. 이것이 durable staging 및 write-ahead 경계다.
6. 상태를 `applying`으로 기록하고 모델, ChangeSet 이력, validation 보고서를 파일별 임시 쓰기·fsync·replace로 반영한다. 삭제도 저널에 포함한다. 파일별 before는 2단계의 스냅샷 바이트다.
7. manifest의 `committed` 상태를 기록한다. **이 마커가 완료 지점**이다.

성공한 변경의 ChangeSet에는 `appliedAt`, 실제 승인 기록, 최신 영향 후보, 구조 검사 설명이 남는다. 영향 후보가 수정·의미 검증되었다고 주장하지 않으므로 `status: applied`, `validation.status: unverified`를 사용한다. 별도 validation 보고서는 Node revision마다 구조 검사 상태와 semantic/implementation의 미검증 상태를 보존한다.

적용 후 [영향 처리 기록](impact-review.md)을 별도로 추가할 수 있다. 이 기록은 저장된 승인·
검증 보고서를 바꾸지 않으며 준비 요청을 바꾸지 않는다. 검토 기록을 추가해도
준비된 설계 변경의 승인 범위를 완화하거나 Node·Edge를 자동 수정하지 않는다.

완료 이력도 모델과 같은 트랜잭션에 포함한다. 모델만 기록되거나 이력까지 기록되었어도 완료 마커 전에 중단되면 둘 다 복원한다. 완료 마커를 이미 publish한 뒤 디렉터리 fsync가 오류를 내는 경우에는 현재 디스크의 committed 마커를 존중하고 `applied`와 오류를 함께 반환한다. 이 경우 전원 장애 내구성은 확인된 것으로 간주하지 않는다.

## 실패 및 복구

상태 전이:

```text
prepared → applying → committed
    └────────┴──────→ rolling_back → rolled_back
                          └───────→ conflicted
```

- 일반 예외: 저장된 manifest를 다시 읽고 자동 복원을 시도한다.
- 프로세스 종료/KeyboardInterrupt: OS 잠금은 해제되지만 저널은 남는다. 다음 Core 호출은 새 작업을 시작하지 않고 recovery 필요 상태를 알린다.
- `transactions/` 안에서 `tx_<UUID hex>` 이름의 항목만 저널로 본다. 그 이름의 파일·symlink는 복구 필요 오류다. `.DS_Store`·`README.md`처럼 그 밖의 항목은 읽지 않고 접근도 막지 않는다.
- 복원: 모든 대상 파일이 before 또는 after 중 하나인지 **먼저 전체 검사**한다. 충돌이 있으면 이 단계에서 아무 파일도 복원하지 않는다.
- 검사 통과 후 before와 다른 파일만 역순으로 before 바이트로 되돌린다.
- 복원 중 디스크 오류: 상태를 완료 처리하지 않고 `recovery_required`를 반환한다. 접근 복구 후 같은 ID로 다시 실행한다.
- committed/rolled_back 재복구: 현재 모델을 덮어쓰지 않고 이미 완료된 결과를 반환한다. 반환된 validation은 해당 실행 시점에 대한 기록이며, 이후 모델의 상태를 다시 인증하는 결과가 아니다.

### 운영 절차

1. Core 오류에 표시된 transaction ID로 `recover`를 실행한다.
2. `rolled_back`이면 원래 계획을 다시 준비하고 필요한 승인을 받은 후 실행한다.
3. `conflicted`이면 `conflicts` 파일을 보존하고 manifest의 before/after와 비교한다. 외부 작업을 중단하고 그 파일을 기록된 상태 중 하나로 명시적으로 조정한 후 복구를 다시 실행한다. 외부 변경은 별도로 보존하여 복구 후 새 Proposal에 반영한다.
4. 저널이 손상되었다면 코어는 자동 복원하지 않는다. 온전한 저널/백업이 필요하다. 잠금 파일 또는 저널 삭제로 접근 차단을 우회하지 않는다.

완료된 변경을 되돌릴 때는 별도의 [rollback 준비 API](rollback.md)로 보정 ChangeSet을 만든다. `recover_transaction`은 그 기능이 아니다.

## 오류와 CLI 결과

ApplyError는 `.code`와 메시지를 갖는다. 실행 전 거절은 모델을 변경하지 않으며, 저널을 쓸 수 없는 초기 실패도 모델에 적용하지 않는다.

| 코드 예 | 의미 |
| --- | --- |
| `INVALID_CHANGESET`, `INVALID_ENTITY`, `INVALID_MODEL` | 스키마·콘텐츠·참조 규칙 위반 |
| `UNSUPPORTED_OPERATION`, `INVALID_PATCH`, `INVALID_TRANSITION` | 현재 실행 범위 밖이거나 잘못된 Patch·상태 전환 |
| `MISSING_PRECONDITION`, `PRECONDITION_CONFLICT` | hash/revision 누락 또는 준비 이후 상태 변화. 다시 만든 요청이 다르면 처음 달라진 필드의 JSON Pointer를 적는다(repair는 파일 바이트 해시·마지막 쓰기) |
| `TARGET_EXISTS`, `DUPLICATE_CHANGESET`, `CHANGESET_CONFLICT` | 생성 충돌(대소문자만 다른 경로 포함), 중복 실행, 저장 계획 불일치 |
| `KEY_CONFLICT` | 새 Node의 key를 이미 다른 live Node가 가짐. key는 compile 때 정하므로 대개 그 뒤 적용된 다른 변경이 가져간 것이다. 모델 손상이 아니며, Proposal을 다시 compile한 뒤 prepare·승인한다(prepare·apply 모두, 다시 prepare만으로는 해결되지 않는다) |
| `APPROVAL_REQUIRED`, `APPROVAL_REJECTED`, `APPROVAL_CONFLICT` | 승인 필요·거절·다른 요청에 대한 승인 |
| `AI_DECIDES_OFF`, `AI_NOT_DECIDABLE` | AI 결정 모드가 꺼져 있음, 또는 사람만 결정하는 요청 |
| `DEPENDENCY_CYCLE` | 최종 그래프의 확정 순환(순환 경로 포함) |
| `JOURNAL_WRITE_FAILED`, `INVALID_TRANSACTION` | 저널 준비 실패 또는 저널 무결성 오류. `INVALID_TRANSACTION`은 사유와 함께 `transactions/<ID>/manifest.json` 경로를 적는다 |

StoreBusyError는 다른 Core 프로세스가 작업 중임을(대기 시간이 끝난 뒤에만 발생), RecoveryRequiredError는 복구가 필요한 작업/저널이 있음을 뜻한다. ApplyResult의 실행 상태는 `applied`, `rolled_back`, `conflicted`, `recovery_required`이다. 실패 결과에는 오류와 transaction ID가 남으며, 그 결과를 성공으로 취급하면 안 된다.

RecoveryRequiredError(접근 차단)와 `RECOVERY_CONFLICT`(`recover_transaction`·`recover_erasure`)는 멈춘 저널을 `transaction_ids`·`erasure_ids`로
가진다. 완전 삭제가 멈췄으면 차단은 색인을 다시 쓰지 않고 읽은 미완료 트랜잭션도 함께 적는다. CLI 오류 봉투는 이를 `txIds`·`erasureIds`와
`nextArgv`(완전 삭제 먼저, 줄마다 `["inspan", "recover", <id>]`)로 내고 `action: recover`를 붙인다. CLI의 `apply`·`recover`·`change`는
`status: recovery_required`인 ApplyResult에 `txIds: [transactionId]`를 더한다([드라이버 출력](cli.md#출력종료-코드)).

## 이력과 예정 모델 검증

보정 계획은 [rollback 계약](rollback.md)을, Node 휴지통 삭제·선택 복원과 별도 영구 소거 요청은
[삭제 계약](node-restructuring.md)을 따른다. 소거된 이력 연산은 실행할 수 없다.

Edge watchPaths는 JSON Pointer 이스케이프를 엄격히 검사한다. `~2`·끝의 `~` 같은 잘못된 값은
모델 검증에서 거부한다. 실제 의도를 확인하여 수정해야 하며
코어가 경로를 추측해 바꾸거나 과거 이력을 소급 수정하지 않는다.

저널은 기록된 전후 바이트로 복구한다. 이미 완료된 변경은 다시
실행하지 않으며 과거 approved 상태를 소급 변경하지 않는다. 준비 요청은 정책 결과가 달라지면
다시 준비하고 필요한 승인을 받는다. 적용하지 않은 ChangeSet은
계획의 revision/hash가 맞으면 새 준비 요청의 효과를 확인하여 사용할 수 있다.

이력의 구조는 검증하되 적용 완료된 create·delete의 과거 참조를 현재 존재 조건(“대상이 없어야 함”·“대상이 있어야 함”)으로 검사하지 않는다. 미적용 계획이 다른 변경으로 오래되면 경고를 반환한다. 실행하려는 계획은 Apply가 최신 스냅샷에서 엄격하게 검사한다.

`validate_documents(snapshot)`은 원본 파일을 바꾸지 않고 예정 모델에도 동일한 구조 검증을 적용한다. 일반 validator의 순환 경고 정책은 유지한다. Compiler와 Apply는 **최종 그래프**의 확정 순환을 거부한다. 현재 모델의 순환(외부 import 등으로 들어온 것)은 준비를 막지 않으므로 순환을 끊는 Proposal은 compile·prepare·apply 모두 통과하고, 순환을 남기거나 만드는 변경은 `DEPENDENCY_CYCLE`로 거부한다. rollback 준비(`prepare_rollback`)와 소거 준비는 현재 모델의 순환을 거부한다.

## 보장 범위와 한계

- POSIX는 `flock`(읽기 `LOCK_SH`, 쓰기 `LOCK_EX`), Windows는 표준 라이브러리 `msvcrt.locking`을 사용한다. Windows에는 공유 잠금이 없으므로 쓰기는 0번 바이트부터 65바이트 영역을, 각 읽기는 1–64번 중 빈 바이트 하나를 잠근다. 따라서 Windows의 동시 읽기는 64개까지이며 그 이상은 STORE_BUSY다. 모든 gate는 nonblocking이고 `wait`는 50ms 간격의 재시도일 뿐 공정한 대기열이 아니다. parent 디렉터리에 잠금 파일을 생성할 권한이 필요하다.
- 로컬 단일 호스트가 대상이다. 외부 편집기·직접 파일 읽기·네트워크/동기화 폴더·분산 작성자는 트랜잭션 격리 보장 범위 밖이다.
- 파일 fsync 및 POSIX 디렉터리 fsync를 수행한다. Windows 디렉터리 fsync와 전원 장애 복구를 보장하지 않는다. OS/파일시스템별 실행 검증은 별도다.
- 만료 PID를 보고 잠금을 삭제하지 않는다. OS 잠금 수명을 사용하여 프로세스 종료 후 재접근한다. 같은 스레드의 중첩 호출은 gate를 재사용하고, 바깥 접근이 통과한 복구 장벽을 다시 검사하지 않는다(gate를 쥔 동안 다른 프로세스는 저널을 만들거나 끝낼 수 없다). `recovery=True`로 연 바깥 접근은 장벽을 통과하지 않았으므로 그 안의 일반 접근은 계속 검사한다. 쓰기 보유 중에는 읽기·쓰기를 중첩할 수 있고, 읽기 보유 중에는 읽기만 중첩할 수 있다. 읽기 보유 중 쓰기 요청은 승격하지 않고 StoreError로 거부한다(상대 읽기와의 교착 방지). 복구 장벽은 읽기에도 적용한다.
- 영구 ID를 경로로 해석하지 않으며 관리 경로의 symlink와 traversal을 거부한다. 외부 프로세스의 악의적인 파일 경로 교체까지 격리하는 보안 샌드박스는 아니다.
- 큰 프로젝트의 전체 스냅샷·누적 저널 비용, 저널 보관 최적화, 의미 검증, Node별 승인 정책 override, 인증·서명은 다루지 않는다. 작업별 추가 승인과 이미 만든 커밋의 별도 [Git 연결](git-integration.md)은 지원한다.
- 저널은 모두 보존한다. 자동 만료·삭제·압축·다른 위치로의 이동은 없다. `committed`는 중복 실행 방지·실제 Diff·rollback의 전후 바이트·승인 검증에,
  `rolled_back`은 실패·재시도 추적과 복원 결과 확인에 쓰이며 완전 삭제 때 과거 본문 소거 대상이다. `prepared`·`applying`·`rolling_back`·`conflicted`는
  미완료 작업의 접근 차단과 복구에 필요하므로 정리 대상이 아니다. 손상된 저널을 지워 접근을 다시 여는 방식은 지원하지 않는다.

테스트는 실제 임시 디렉터리에서 성공·거절·충돌·파일 교체 실패·검증 실패·복구 재실패·외부 편집·실제 별도 프로세스 종료·다른 프로세스의 읽기/쓰기 차단·CLI 전체 흐름을 검사한다. 프로세스 종료 테스트는 실제 전원 장애 시험을 대체하지 않는다.

## 추정·골격·보류의 재검사

Apply는 Node create/update의 `x-draftHold` 스탬프가 현재 ChangeSet과 허용된 heldSince를 가리키는지 다시 검사한다. 질문을 해결·제거하거나 Node를 삭제·폐기하는 효과는 `resolves_question`, 골격의 내용·존재 변경은 `skeleton_change`, 살아 있는 Node의 마지막 confirmed verifies를 잃는 효과는 `last_verifies`로 판정한다. 승인 요구는 하나의 `approval_requirement`로 모인다. [정리 계약](scan-workflow.md)을 참고한다.
