# Inspan Proposal Compiler 설계 기록

이 문서는 컴파일 계약을 기록한다. 적용·승인·복구 구현은
[Apply Engine](apply-engine.md)을 따른다.

## 실행 계약

`compile_proposal(proposal, project) -> (changeset, metadata)`는 모델을 수정하지 않는 변환 함수입니다. 변경된 모델을 저장하거나, 사용자 승인을 통과시켰다고 간주하거나, 코드를 수정하지 않습니다. 일관된 읽기를 위해 프로젝트 옆의 OS 잠금 파일을 사용하며 미완료 트랜잭션이 있으면 거부합니다.

### Query → Modeling → Compile 순서

1. `ModelQuery.search_nodes(text)`, `get_node(id)`, `get_edges(id)` 및 `context(id)`로 필요한 기존 Node와 관계만 에이전트에 제공.
2. 에이전트가 `proposal.schema.json`에 맞는 JSON을 제출.
3. 기존 모델을 `check_snapshot`으로 먼저 검증한다(오류가 있으면 Proposal 내용과 무관하게 `project model is invalid: …`로 거부). 이어 `validate_proposal`로 형식·중복·참조·revision 등 사전 확인. 프로젝트를 주면 Compiler와 같은 content 규칙도 검사한다([사전 검사 계약](#사전-검사-계약)).
4. 모든 blocking 질문과 미해결 `structuralSuggestions`를 해결했는지 확인.
5. Config update를 검사하고 Node 생성·복원·수정·상태 전환·삭제와 Edge/View/Artifact 변경을 컴파일한다. 신규 Node ID/Key는 Core가 발급하고 입력 순서와 무관하게 신규·복원 Node 참조를 해결한다.
6. 업데이트 패치를 현재 Node의 복제본에 시험 적용하고 타입별 JSON Schema까지 확인. 원본 파일은 변경하지 않음.
7. Edge 중복과 미존재 참조를 거부하고 **최종 그래프**의 확정 순환을 거부. 기존 순환도 같은 검사로 잡으므로 순환을 끊는 Proposal은 통과한다.
8. Graph Engine을 통해 `watchPaths`를 고려한 현재/변경예정 그래프의 영향 후보를 합산. 관계를 수정한 Node 자신도 재검토 대상으로 포함. suggested Edge로만 닿는 Node는 후보가 아닌 경고로 나열.
9. `restructuring`이 있으면 임시/연산 참조를 해결하고 source 해시, 책임·공유 참조의 전후 배정, 최종 Edge/Artifact 연결을 재구성한 모델과 대조한다. [분할·병합 계약](node-restructuring-execution.md)을 따른다.
10. `awaiting_approval`, `approval: pending`, `validation: unverified`인 ChangeSet을 생성. `beforeHash`는 정렬 키·UTF-8 기반의 JSON 직렬화를 SHA-256 처리하여 계산.

`awaiting_approval`는 기존 미적용 계획의 상태이며 명시적 사용자 승인이 반드시 필요하다는
최종 판정은 아니다. 실제 승인 필요 여부는 `prepare`의 `approvalRequirement.required`를 따르며,
승인이 필요 없으면 prepare 결과의 `changeSet.status`는 `planned`다.
신규 Node key는 compile 시점에 config `keyScheme`(같은 Proposal의 config 연산 결과 포함)으로 발급한다.
`sequential`(기본)은 레이어 접두어의 가장 큰 번호 + 1(`DOM-003`), `hashed`는 레이어 접두어 + Node ID SHA-256의 앞 16진 4자리
(`DOM-3F2A`)이고 충돌하면 한 자리씩 늘린다. 방식을 바꿔도 기존 key는 그대로다. live·휴지통 Node의 key와
`keyAliases`(rekey 전의 옛 key)는 모두 예약한다. 그 사이 다른 변경이 같은 key를 가져가면 prepare·apply가
`KEY_CONFLICT`로 거절하므로 Proposal을 다시 compile한다. 같은 모델에서 따로 compile한 `sequential` Proposal들은 같은 새 key를 받으므로,
여러 Proposal을 병렬로 compile할 때는 `keyScheme: hashed`를 먼저 적용하거나 순서대로 apply하고 다음 Proposal을 그 뒤에 compile한다.

### Node lifecycle 확장

`transition_node`는 공통 `opId`, `reason`, `basis`와 함께 조회한 `nodeId`,
`expectedRevision`, `fromLifecycle`, `toLifecycle`을 받는다. 새 Node의 임시 ID는 받지 않는다.
Compiler는 이를 `entity: node`, `action: transition`, `transition: {from, to}`인
ChangeSet 연산으로 변환하며 현재 revision과 beforeHash를 포함한다.

같은 상태로의 전환, draft에서 approved로의 생략, 현재 상태/revision 불일치,
동일 Node에 대한 내용 수정과 상태 전환의 동시 제안을 거부한다. 상태 변경은 Node 전체에
적용되므로 content watchPaths와 무관하게 확정 의존 관계의 검토 후보를 계산한다.
상태 전환만으로 의미 검증을 통과했다고 표시하지 않는다.

내용 수정으로 title·summary·content가 실제로 달라지면 review/approved는 draft로 복귀한다.
Compiler와 Apply가 같은 상태 규칙을 사용하며 일반 Patch의 `/lifecycle` 수정 금지는 유지한다.
상태 전환도 prepare → 승인 정책 → apply → 이력·복구로 실행한다. 허용 전환과 준비 결과는
[Apply의 상태 전환 계약](apply-engine.md#node-설계-상태-전환)을 따른다.

### JSON Patch 지원 범위

Node는 `add`, `replace`, `remove`만 지원. `/title`, `/summary`, `/content` 및 `/content/**` 경로만 허용. JSON Pointer의 `~0`, `~1` 및 배열에 대한 `-` 삽입을 처리. 중간 경로 자동 생성 금지. 모델이 생성한 패치라도 **원본 Node를 수정하지 않고** 복제본에 시험 적용.
끝 슬래시(`/content/`)나 연속 슬래시(`/content//x`)처럼 빈 토큰을 가진 경로는 `invalid JSON pointer: empty token`으로 거부한다. 빈 문자열 키는 만들지 않는다.

- **배열 끝 추가.** `{"op": "add", "path": "/content/knownGaps/-", "value": "…"}`처럼 `-`로 원소 하나를
  붙인다. 배열 전체를 `replace`하지 않는다. 전체 교체는 병렬 배치와 충돌하기 쉽고 기존 원소를 덮어써 손실 판정을 받을 수 있다.
  배열이 없으면 먼저 `{"op": "add", "path": "/content/knownGaps", "value": ["…"]}`로 만든다(중간 경로 자동 생성 없음).
  배열 삽입·삭제는 뒤 인덱스를 바꾸므로 영향 계산은 배열 전체 경로(`/content/knownGaps`)로 본다.
- **주석 키.** `/content/x-` 로 시작하는 최상위 content 키(`x-codeObservations`, `x-knownGaps`)는 설계가 아니라
  설계에 대한 메모다. 저장·저널·승인은 다른 content와 같지만, 이 키만 바꾼 편집은 `review`·`approved` Node를 `draft`로 되돌리지 않고
  영향 전파를 시작하지 않는다
  ([영향 후보](#영향-후보와-suggested-edge)). 설계 의미가 있는 값은 이 키에 두지 않는다.

### Node 휴지통 확장

`delete_node`는 공통 `opId`·`reason`·`basis`와 현재 `nodeId`·`expectedRevision`을 받는다.
Node delete와 정확한 직전 데이터를 담은 trash create를 함께 생성한다. Edge/View/Artifact의
모든 최종 참조를 검사하므로 필요한 재배분 연산을 같은 Proposal에 명시해야 한다.
`restore_node`는 `trashId`·`expectedRevision`을 받아 같은 Node ID·revision + 1·draft를
복원하고 trash delete를 묶는다. 옛 연결을 자동 복원하지 않으며 새 연결을 함께 제안할 수 있다.
live뿐 아니라 휴지통·완료 이력·소거 tombstone의 은퇴한 Node ID도 일반 create에서 예약한다.
휴지통 Node의 key와 `keyAliases`도 `reserved_node_keys`로 예약하므로 삭제 → 대체 Node 생성 뒤에도 복원과 삭제
ChangeSet rollback이 같은 key로 가능하다. 복원은 live key 점유만 거부한다.
`permanent: true`는 일반 Proposal에서 허용하지 않는다. 명시적 완전 삭제는 별도
`prepare_node_deletion(..., permanent=True)` 계약이다. [삭제·복원 계약](node-restructuring.md)을 따른다.

### Edge 수정 확장

`update_edge`는 공통 필드와 조회한 `edgeId`, `expectedRevision`, `changes`를 받는다.
`/from`, `/to`, `/type`, `/status`, `/reason`, `/watchPaths` 및 watchPaths 배열 원소만
수정한다. endpoint의 `tmp:` 참조는 같은 Proposal의 신규 Node ID로 해결한다.
Compiler는 `entity: edge`, `action: update`, `patch`, expectedRevision·beforeHash를
생성하며 Edge ID·origin·생성/수정 시각을 유지하고 revision만 1 증가시킨다.

동일 Edge의 update/unlink는 한 번만 허용한다. `validate_proposal`은 형식·참조·revision의
사전 검사이며, 수정 대상 Edge의 기존 중복 키는 최종 판단을 Compiler로 넘긴다.
Compiler는 모든 수정·삭제·생성을 합친 **최종 그래프**에서 중복·자기 참조·확정 순환을
검사한다. 따라서 두 Edge의 연결 교환이나 수정으로 비워진 관계 키의 재사용이 가능하지만,
각각 유효한 수정이 합쳐져 순환을 만들면 거부한다.

`rejected` Edge도 논리 키 `(type, from, to)`를 유지한다. 같은 관계의 `link_nodes`는
`redundant/duplicate link ... of <edgeId> (status rejected)`로 거부하며 메시지가 Edge ID와
재활성 경로를 안내한다. 거부된 관계는 `update_edge`의 `/status: confirmed`로 되살린다.

변경 전후 source와 각각의 그래프에서 연결된 검토 후보를 보존한다. 분리된 기존 endpoint도
Apply 승인 평가에서 빠지지 않는다. 상세 Patch·승인 규칙은
[Edge 관계 수정](apply-engine.md#edge-관계-수정), 기대 동작은
[연결 계약 테스트](../tests/README.md)를 따른다.

### 순환 검사와 해소

순환은 `related_to`를 제외한 모든 `confirmed` 타입(`depends_on`, `implements`, `verifies`,
`constrained_by`)을 합친 방향 그래프에서 검사한다. 타입이 섞인 왕복(`implements` + `verifies`)도
순환이다. 검사는 최종 그래프 한 번이며 기존 모델을 미리 거부하지 않는다.

| 상황 | 결과 |
| --- | --- |
| 순환의 Edge가 모두 현재 모델과 같다 | `pre-existing confirmed dependency cycle requires resolution: n_a -[e_1 depends_on]-> n_b -[e_2 implements]-> n_a; ...` |
| Proposal이 순환을 만들거나 남긴다 | `new confirmed dependency cycle: ...` |
| Proposal이 `unlink_nodes` 또는 `update_edge` `/status: rejected`로 모든 순환을 끊는다 | 컴파일 통과 |

오류는 순환의 Edge ID와 type을 hop마다 나열하고 해소 방법을 안내한다. 외부 import로
들어온 기존 순환은 그 Edge를 끊는 Proposal로 Core 경로에서 해소한다. Apply도 같은 기준으로
최종 그래프만 검사하므로 그 Proposal은 prepare·apply까지 통과하고, 순환을 남기는 다른 변경은
`DEPENDENCY_CYCLE`로 거부된다. 비전파 Edge(`suggested`·`rejected`·`related_to`)의 unlink가
후보를 만들지 않는 규칙도 Compiler와 Apply가 같이 적용하므로 compile 결과와 prepare의
재계산 영향이 일치한다.

### 영향 후보와 suggested Edge

`ModelQuery.impact(root, changed_paths=None, include_edge_ids=True, edges=None, include_suggested=False)`는
`confirmed`이면서 `related_to`가 아닌 Edge만 역방향으로 탐색한다. `viaEdgeIds`는 BFS 부모 포인터로
직렬화 시점에 만든다. `edges=`는 최종 그래프 주입용이다. `impact_tree()`는 같은 탐색의
`(order, parents)`를 준다.

ChangeSet의 후보는 `compute_impacts`가 만든다. 탐색마다 도달한 비수정 Node에서 부모 포인터를 뿌리나 이미 걸은 Node까지
올라가며 한 걸음씩 hop으로 모은다(수정된 중간 Node 포함). hop이 있으면 ChangeSet은 `impactHops`를 가지며
후보에는 `viaEdgeIds`가 없다([형식](apply-engine.md)). `inspan impact`와 `compileInfo.suggestedOnly`는 저장되지 않으므로
후보마다 `viaEdgeIds`를 낸다.

`include_suggested=True`는 확정 후보 계산을 끝낸 뒤 suggested Edge로만 닿는 Node를
`basis: suggested`로 뒤에 덧붙인다. 전파 근거는 아니며 확정 후보 목록은 달라지지 않는다.
`changed_paths` 필터는 같은 규칙으로 적용한다. Compiler는 이 후보를 ChangeSet `impacts`에
넣지 않고 `compileInfo.suggestedOnly`(`[{nodeId, viaEdgeIds}]`, nodeId 순)에 모두 담고, `compileInfo.warnings`에는
`<N> Nodes are reachable only through suggested Edges; …` 한 줄만 둔다(없으면 줄도 없다).
`inspan impact <nodeId> --include-suggested`가 이 옵션을 노출한다. `python -m inspan.core.impact <store> <nodeId>
[--changed-path p] [--include-suggested]`(store는 `.inspan` 디렉터리)는 같은 API를 호출해 같은 JSON을 출력하는
얇은 진입점이다.

같은 ChangeSet이 만드는 Edge로 발견한 후보는 그 Edge ID를 경로(hop)에 남긴다. validate와
Apply는 같은 ChangeSet의 `edge create` 대상 ID를 존재 예정으로 본다. `unlink_nodes`는 삭제하는
Edge가 `confirmed`이며 `related_to`가 아닐 때만 source Node를 `Outgoing dependency relation was
changed` 후보로 넣는다. suggested·rejected·related_to 제거는 후보를 만들지 않는다.

같은 규칙을 생성·수정에도 적용한다. `link_nodes`·`update_edge`는 변경 전후 중 한쪽이라도 전파 Edge
(`confirmed`이고 `related_to`가 아님)일 때만 source를 시드로 삼고 후보로 넣는다. 기존 Node에서 출발하는 suggested 링크는
그 Node와 그 의존자를 검토 후보로 만들지 않는다(근거: suggested Edge는 전파 근거가 아니며 제거와 대칭). 모델에 있는 관계를
확정만 하는 `update_edge`(suggested·rejected → confirmed, `from`·`to`·`type` 그대로. `finish --confirm-edge`, GUI Review 탭의 Edge 결정)도
시드를 만들지 않는다(`confirmation_only`): Node 내용이 바뀌지 않아 source의 의존자에게는 바뀐 것이 없다. source 자신은 후보다
(원인 `relation_change`, 시드 아님): Edge가 전파하지 않던 동안의 target 변경은 source에 suggested-only 경고로만 닿았으므로,
확정이 source를 target의 현재 내용에 비춰 보는 자리다. 뒤에 target이 바뀌면 확정된 Edge를 따라 source가 그 변경의 후보가 된다. endpoint·유형을 함께 바꾸거나 confirmed를
해제하는 수정은 그대로 source와 그 의존자를 후보로 만든다. 확정 관계를 만드는
변경은 Balanced에서 `confirmed_relationship`으로 승인받는다.

**영향 설명.** `compileInfo.impactAnalysis`와 prepared 요청의 `impactAnalysis`는 같은 구조다. `status: computed`이므로
빈 `impacts`는 "계산했고 없음"이다. `seeds`는 전파를 시작한 Node와 이유(`content` 경로, `lifecycle`, `delete`, `relation`의 Edge),
`notPropagated`는 분석했지만 전파하지 않은 변경(`annotation_only`, `non_propagating_relation`, `confirmation_only`), `causes`는 후보마다 원인이다.
`upstream_change`(시드 Node와 후보가 의존하는 첫 Edge의 ID·유형·방향 `outgoing`; 전체 경로는 `impactHops`),
`relation_change`(이 요청이 후보에서 나가는 전파 Edge를 만들거나 바꾸거나 지움), `plan_listed`(계획에만 있고 Core가 다시 찾지 못함).

### Node 문서 크기 상한

Compiler는 이 Proposal이 쓰는 각 Node(생성·수정·전환·복원)의 정규 JSON 바이트 수가
`validation.maxNodeBytes`(기본 262144, 최소 1024)를 넘으면 `<nodeId>: Node document is N bytes;
validation.maxNodeBytes allows M`으로 거부한다. Config의 `validation.maxNodeBytes`는 선택 필드이며
없으면 기본값이다. `validate`는 기존 데이터의 초과를 경고로만 보고하므로 이미 저장된 큰 Node가
다른 Proposal을 막지 않는다. 상한은 같은 Proposal의 `update_config` 결과 Config로 평가한다.

### View 확장

`create_view`는 `tempId`와 제목·설명·sections를, `update_view`는 조회한 `viewId`·revision·changes를,
`delete_view`는 조회한 `viewId`·revision을 받는다. 공통 필드는 다른 Proposal 연산과 같다.
수정·삭제는 현재 View의 beforeHash를 포함하고 생성 ID는 Core가 발급한다.

Node 생성이 먼저 해석되므로 View가 Proposal 앞에 있어도 신규 Node의 임시 ID를 참조할 수 있다.
임시 ID는 Node·View 전체에서 유일하며 View 임시 ID를 Node 참조에 사용할 수 없다.
section의 nodeIds 위치만 ID로 해석하고 제목·설명 문자열은 보존한다. 변경 후 View Schema와
전체 예정 Node 집합으로 참조를 검사한다. 동일 View의 update/delete 중복은 거부한다.
View-only 계획은 Node 의존성 영향 후보를 만들지 않는다. 승인 대상은 Apply가 전후 참조에서
재계산한다. [View 실행 계약](apply-engine.md#view-생성수정삭제)을 따른다.

### Artifact 연산의 basis

`create_artifact`·`update_artifact`의 `basis`는 binding을 확정(`confirmed`)으로 쓸 수 있는지를 정한다.

| basis | compile이 하는 일 |
| --- | --- |
| `user_explicit`, `source_explicit` | binding의 status를 쓴 그대로 둔다 |
| `inferred` | 확정하지 않는다. create는 모든 binding을 `suggested`로 둔다. update는 새로 확정하려는 binding만 `suggested`로 둔다: 그 파일에 confirmed binding이 없던 Node·관계의 binding(새 binding, Node나 관계를 바꾼 binding)과 suggested → confirmed. 이미 confirmed인 Node·관계의 binding은 `unitId`·`nodePath`로 좁히거나 넓히거나 나눠도 그대로 둔다 |
| `authored` | 호스트 AI가 그 Node를 구현하려고 이번 작업에서 직접 쓴 파일이다. 서브에이전트가 그 Node를 위해 썼다고 보고했고 호스트 AI가 읽은 파일도 같다. 아무도 보고하지 않은 파일은 `inferred`다([위임](code-linking.md#서브에이전트에-위임할-때)). 자기 신고이며 Core는 작성자를 기록하지도 검사하지도 않는다. 아래 검사를 통과하면 status를 쓴 그대로 둔다 |

inferred 연산이 confirmed로 적힌 binding을 내리면 create든 update든 `compileInfo.warnings`에
`<opId>: inferred_binding_downgraded: <N> binding(s) this inferred <action> would confirm stay suggested; …`를 낸다(`change`는 `warning:` 줄로 보인다).
update는 ChangeSet Patch 끝에 `replace /bindings/<i>/status suggested`도 덧붙인다. 내린 뒤 update에 남는 변화가 없으면(suggested → confirmed
승격만 담은 연산) 경고가 `the operation now changes nothing but the Artifact revision: no binding was confirmed`를 덧붙인다. 연산은 거부하지 않고
적용되므로(Artifact revision만 오른다) `applied`를 확정으로 읽지 않는다.
`restructuring` 계획(split·merge)이 있는 Proposal에서 confirmed binding을 source Node에서 target Node로 옮기기만 하는 inferred update(같은 관계·단위·nodePath, source의 binding은 없어짐)는 내리지 않는다. 새 주장이 아니라 있던 binding의 이동이고, 계획의 참조 검사가 판정한다.

basis `authored`인 `create_artifact`에 binding이 하나도 없으면 compile 경고
`<opId>: authored_without_binding: <path> is registered as a file written for a Node (basis authored) but binds none; …`를 낸다
(`unbound_authored_warning`. `change`는 `warning:` 줄로 보인다). 오류는 아니다. 연결 초안을 검토 없이 제출했을 때 나온다.

**authored 검사** (`check_authored`). 실패는 `CompileError`의 code이고 CLI 종료 코드는 2다.

- 파일이 앱 폴더에 없거나 읽을 수 없으면 `AUTHORED_FILE_MISSING`.
- 선택 필드 `forChangeSet`(`chg_…`, basis `authored`에서만 허용)의 ChangeSet 기록이 없으면 `UNKNOWN_CHANGESET`.
  메시지가 흔한 원인을 적는다: 다른 체크아웃·Git worktree에서 적용한 설계 변경은 커밋하고 병합해야 여기 있다(`inspan log`).
- 선택 필드 `forNodes`(Node ID 배열, basis `authored`에서만 허용)는 코드만 고친 연결이다. 살아 있는 Node가 아니면 `FIX_NODE_INVALID`.
  구현 레이어(`implementation.layers`, 기본 L3–L6) 밖의 살아 있는 Node는 범위를 주지 않는다: 경고 `fix_node_reviewed`를 내고 그 binding은
  일반 confirmed binding처럼 검토된다(사람이나 AI 결정 모드의 AI 결정이 승인). 구현 레이어 Node에 대해 등록 파일이 최신 관찰과 바이트가 같으면
  `FIX_FILE_UNWRITTEN`(고쳤다는 근거가 없음).
  등록됐지만 관찰이 없는 파일은 경고 `fix_binding_reviewed`를 내고 `nodeIds`를 남기지 않는다(그 binding은 검토 대상,
  [forNodes](artifacts.md#코드만-고친-연결-fornodes)).
- 연산이 쓰는 confirmed binding(create는 전부, update는 추가·변경분)의 Node가 범위 밖이면 `AUTHORED_BINDING_OUT_OF_SCOPE`.
  - 범위: 같은 Proposal이 바꾸는 Node, `forChangeSet`이 바꾼 Node(커밋됐고 revert되지 않은 ChangeSet만), 그리고 `forNodes`.
  - "바꾼 Node"는 `apply --observe`와 같은 판정이다(`artifact_observation.change_set_targets`): Node 연산의 대상과, 만들거나 바꾸거나 지운 Edge의 양 끝.
- suggested binding은 다른 basis처럼 범위를 보지 않는다.
- 통과한 ChangeSet 연산에 `authoredFor: {changeSetId, nodeIds?}`를 남긴다. `forChangeSet`이 없으면 `null`(같은 ChangeSet의 Node)이고,
  `nodeIds`는 `forNodes`다.
  Apply가 이 범위를 이력에서 다시 계산해 승인 판정에 쓴다([authored binding](operation-approval.md#authored-binding)).
- 다른 연산(Node·Edge·View·Config, `delete_artifact`)의 basis에 `authored`를 쓰면 스키마 오류다.

**생성 문서 표지** (`generated_doc_errors`). 이 Proposal이 쓰는 Artifact의 `description`이 `inspan:generated`로 시작하면 basis와 관계없이
형식(`view=<View ID>[ lang=en|ko]` 전체), binding·`units`·`condition` 없음, `.md`·`.html`(`.claude/rules/` 아래는 `.md`) 확장자,
최종 모델(같은 Proposal이 만든 View 포함)의 View를 확인한다. 어긋나면 `GENERATED_DOC_INVALID`(opId 포함)다([생성 문서 표지](artifacts.md#생성-문서-표지)).

### Config 확장

`update_config`는 공통 필드와 조회한 `expectedRevision`, `changes`를 받는다. ID를 받거나
발급하지 않으며 ChangeSet 대상은 `entity: config`, `targetId: project`로 고정한다.
현재 revision과 beforeHash를 포함하고 패치를 복제본에 적용해 기존 Config Schema를 검사한다.
한 Proposal에 Config update는 하나만 허용한다. Config-only 계획의 trigger는 `config/project`이며
Node 의존성 영향 후보를 추가하지 않는다. Query API는 `get_config()`로 Config를 읽는다.
정책 완화 여부와 승인 필요성은 Apply가 변경 전 정책으로 평가한다.
[Config 실행 계약](apply-engine.md#config-변경)을 따른다.

### 사전 검사 계약

`check_proposal(proposal, project=None) -> {status, scope, errors, warnings}`는 모델을 읽기만 한다.
`validate_proposal`은 같은 검사의 `errors`만 돌려준다. CLI는
`inspan validate-proposal proposal.json --project …`로 같은 JSON을 출력하며 오류가 있으면 코드 1,
입력·저장소 오류면 코드 2를 반환한다. 모델은 읽기 경로와 같은 `partition_snapshot`으로 읽는다. 깨진 저장 레코드(JSON 아님, id 없음,
스키마 실패)는 `<id>: Node document is invalid: <첫 오류> (<path>); run inspan repair --check`로, 그 레코드를 가리키는 연산은
`<opId>: node <id> is broken; run inspan repair --check`로 보고한다. `python -m inspan.core.validate_proposal`의 PASS/FAIL 평문도
같은 함수를 사용한다. 프로젝트를 주면 Config 변경을 반영한 최종 정책으로 **최종 모델의 모든 Node**
content를 Compiler와 같은 `ContentValidator`로 검사한다. 따라서 통과한 Proposal은 content 규칙
때문에 compile에서 거부되지 않는다. 작업이 만든 오류는 `opId: ` 접두사를 붙이고, 정책 변경으로
드러난 기존 Node 오류는 Node ID로 시작한다. 미등록 content는 compile처럼 `warnings`로 보고한다.
`update_*` 연산의 Patch도 현재 대상(존재하고 `expectedRevision`이 맞을 때)에 compile과 같은 함수로 적용해 본다. 없는 키의
`replace`/`remove` 같은 실패는 `opId: replace missing key: /description; use op add …`로 보고하고, Artifact 결과는 Artifact 스키마와
자기 단위(`binding references missing unit`)로 검사한다. 최종 Edge·View·Artifact도 compile처럼 검사한다: 이미 등록된 파일의
`create_artifact`는 `op_x: duplicate artifact path: … (also registered as a_…); to bind this file, update_artifact a_… (expectedRevision N)
instead of registering it again`(다른 쪽도 이 Proposal이 썼으면 해결 문구 없이), Edge·View·Artifact가 아직 가리키는 Node의
`delete_node`는 `op_del: deleting n_… leaves Edge e_… referencing it; …`이다(그 레코드를 이 Proposal이 썼으면 쓴 연산 이름).
compile은 이 검사를 먼저 거치므로 같은 줄을 `invalid proposal: …`로 내고, compile 자체의 최종 모델 오류도 연산 이름으로 시작한다.
연산 `reason`이나 Proposal `summary`가 출력된 자리표시 하나(앞뒤 공백을 뺀 값 전체가 `<`와 `>` 사이이고 안에 `<`·`>`가 없음,
`placeholder_errors`) 그대로면 `op_x: reason is the printed placeholder '<…>'; …`(summary는 `summary is the printed placeholder …`) 오류다.
연산이 새로 쓰는 `nodePath` binding은 경고만 받는다: Proposal 적용 뒤의 Node에서 풀리지 않는 경로(그대로 기록하고 apply 뒤 `quality`가
보고한다)와 목록 항목을 위치로 가리키는 경로(목록 순서가 바뀌면 다른 항목을 가리킨다).
Node `summary`도 경고만 받는다(`summary_warnings`, 프로젝트 없이도, compile도 같은 목록). `summary`는 먼저 보이는 개요이고
`content`는 세부다. 프로젝트가 있으면 `binding_semantic_warnings`가 Proposal이 쓰는 Artifact에 새로 생긴 binding 모순과 explicit basis로
유형·끝만 바꿔 suggested로 남는 Edge를 경고한다(compile도 같은 목록, [연결 관계](code-linking.md#연결-관계-확장과-규칙-범위)).
`check_proposal` 결과의 `checks`(`proposal_checks`)는 본 연산·summary·binding 수를 센다.
`create_node`·`update_node`가 `content.x-conflicts`를 새로 쓰거나 바꾸면 두 검사 모두 [충돌 기록](content-schemas.md#충돌-기록-x-conflicts)
규칙으로 오류를 낸다(`… (conflict record): …`, `nodeIds`는 최종 모델의 살아 있는 Node). 충돌 메모처럼 보이는 다른 `x-*` 키
(`CONFLICT_LIKE_KEY`), 열린 항목을 닫지 않고 지운 update(`OPEN_CONFLICT_REMOVED`), 열린 항목이 다투는 경로를 항목은 그대로 두거나
지운 채 바꾼 update(`DISPUTED_PATH_EDITED`)는 경고다.
Node가 쓰는 `content.x-important`([중요 값](content-schemas.md#중요-값-x-important))는 두 검사 모두 모양과, 새로 쓰거나 고친 항목의 값이
그 경로에 있는지를 본다(아니면 `INVALID_IMPORTANT`, compile은 그 코드로 실패한다). 살아 있는 Node의 `x-important` 항목을 깨는
update·transition·delete·split/merge는 두 검사가 같은 줄로 경고한다:
`op_x: IMPORTANT_CHANGE: <KEY> <path>: <이전 값> -> <새 값|nothing> (<changed|removed>; important: "<why>"); explicit approval required (person, or AI with delegated all scope)`. Apply가 같은 변경에 `important_change` 위험을 올리기 전의 신호다. 또 basis
`user_explicit`·`source_explicit`인 `create_node`·`update_node`의 `reason`이 값을 중요·원칙이라 하거나 앞으로도 유지하라는데 그 Node에 `x-important`를 쓰지 않으면
권고 경고 `op_x: IMPORTANT_UNMARKED: …`를 낸다([단어 목록](content-schemas.md#중요-값-x-important)). 새로 쓰거나 고친 항목이 `/summary`,
`description`·`summary`·`notes`·`text` 키, 120자를 넘는 문자열을 표시하면 권고 경고 `op_x: IMPORTANT_BROAD: …`를 낸다(좁은 값을 표시하라).

| 경우 | 경고 |
| --- | --- |
| `create_node`에 `summary`가 없음 | `op_x: tmp:x has no summary; add one or two sentences …` |
| `summary`가 300자 초과 | `op_x: tmp:x summary is 412 characters; keep it to one or two sentences (at most 300) …` |
| 공백 정규화 뒤 `title`이나 `content.description`과 같음 | `op_x: tmp:x summary repeats its title; …` / `… repeats its content.description; …` |

`update_node`는 `/summary`를 쓸 때 길이와(같은 연산이 쓰는) title·description만 본다. repair Proposal(`replace_node`)은 저장된
레코드를 되살리는 일이라 보지 않는다. CLI `--index <구역 색인>`을 주면 `verbatim_warnings`가 원문 복사도 경고한다:
`create_node`·`update_node`가 쓰는 title·summary·content 문자열 중 폭 80 이상(한글 등 전각 문자는 2로 센다. `examples`·`parameters`·`appliesTo`·`x-*` 키 제외)을
연산이 인용한 `sec_…` 구역(연산 인용이 없으면 Proposal의 `sourceRefs`)과 8글자 조각 포함률로 비교해 80% 이상이면
`op_x: /content/description repeats 92% of sec_… verbatim; restate it in the schema fields and keep the section in sourceRefs`다.
색인에 없는 구역과 읽지 못한 구역(`SOURCE_CHANGED` 등)은 비교하지 않았다고 경고한다.
두 검사 모두 경고를 20줄까지 보이고 나머지는 `<N> more …; fix the ones above and validate again` 한 줄로 센다.
통과는 구조 검사이며 의미·구현 검증이 아니다.

스키마 오류는 실패한 작업의 `action`으로 해당 `$defs` 분기를 골라 그 분기의 위반 필드를
`schema ['operations', i, 'field']: …`로 보고한다. `action`이 없거나 알 수 없으면 허용 목록을
보고하고, 객체가 아닌 작업만 oneOf 요약을 유지한다. 식별자 규칙은 아래 표와 같다. 패턴의 끝은
`$` 대신 `(?![\s\S])`를 써서 끝 줄바꿈을 거부한다(Python `re`의 `$`는 끝 `\n` 앞에서도 맞는다).
메시지(`schema_messages.describe`)는 이 끝 표시를 빼고 필요한 형식을 말로 덧붙인다(`'op_' does not match
'^op_[A-Za-z0-9_-]{1,64}': needs op_ followed by 1-64 letters, digits, _ or -`). 너무 긴 목록은 항목을 되풀이하지 않고
`the list of 100 items is too long: at most 50 allowed`처럼 개수와 한도를, 긴 값은 80자까지만 보인다. compile의 엔티티 스키마 오류도 같다.

| 필드 | 패턴 | 허용 문자와 길이 |
| --- | --- | --- |
| `proposalId` | `^prop_[A-Za-z0-9_-]{3,64}` | 접두사 뒤 영숫자·`_`·`-` 3~64자 |
| `opId`와 `op:` 참조 | `^op_[A-Za-z0-9_-]{1,64}` | 접두사 뒤 1~64자(`op_1`, `op_link_1`); Proposal 안에서 유일 |
| `tempId`와 `tmp:` 참조 | `^tmp:[A-Za-z][A-Za-z0-9_-]{2,63}` | 영문자로 시작, 전체 3~64자; 같은 Proposal의 신규 Node만 가리킨다 |
| `questions[].id` | `^q_[A-Za-z0-9_-]{3,64}` | 접두사 뒤 3~64자 |
| `questions[]` | `{id, text, blocking, relatedOpIds?}` | 질문 본문은 `text`(1자 이상), `blocking`은 boolean. `questions`는 필수(없으면 `[]`) |
| `assumptions[]` (선택) | — | 문자열 배열(각 1자 이상). 객체를 넣지 않는다 |
| 기존 ID (`nodeId`, `edgeId`, `viewId`, `artifactId`, `trashId`) | `^n_`/`^e_`/`^v_`/`^a_`/`^t_` + `[A-Za-z0-9_-]{3,64}` | 조회 결과의 ID를 그대로 사용 |
| `node.type` | `^[a-z][a-z0-9_]*` | 소문자 시작의 snake_case |
| `summary`, `reason` | — | 1~4000자 |
| `node.title`, `node.summary` | — | title 1~200자, summary 최대 2000자 (Node 문서와 동일) |
| 연산 `sourceRefs`(선택) | — | View·Config 연산을 뺀 모든 연산. 1~500자 문자열, 중복 없이 최대 50개 |

Node·Edge 연산(`create_node`·`update_node`·`transition_node`·`delete_node`·`restore_node`·`link_nodes`·`unlink_nodes`·
`update_edge`), Artifact 연산(`create_artifact`·`update_artifact`·`delete_artifact`)과 repair 연산의 `sourceRefs`는 그 연산이 만든 ChangeSet 연산 모두(삭제·복원은 trash 연산 포함)에 그대로 복사된다. 없으면 키도
없다. Core는 해시·승인·apply에서 데이터로만 다루고, `inspan bulk where`가 구역 ID로 읽는다.
rollback의 보상 연산과 소거된 Node의 연산에는 남지 않는다.

### 깨진 레코드 다시 쓰기

repair 연산(`replace_*`·`discard_*`·`restore_journal_*`·`rekey_node`)만 담은 Proposal은
`_compile_repair`로 compile한다. 그 밖의 Proposal은 일반 경로다(모델 검사 먼저, `check_snapshot`). `repair_proposal.plan_replace`가
`validate-proposal`과 compile에 같은 검사를 준다.

- 시작 검사: Apply의 완화와 같다(`validate.repair_blockers`). 대상 파일의 JSON·스키마 오류와 그 연쇄만 넘긴다.
- 연산마다 `model_repair.repair_target`(깨졌거나 사라짐, 경로 2 가능), `baseFileHash` = 현재 바이트 해시, 저널 값은 checked history로 읽는다.
- 관리 필드: 저널 값 → 깨진 파일의 유효한 값 → 새 레코드 순. Node key는 저널 key를 늘 유지하고, 없으면 파일의 key(레이어 접두어가 맞고
  비어 있을 때), 그것도 없으면 새로 발급한다. 단 `routes.rekey`가 열린 Node(저널 key 충돌의 나중 보유 파일)는 새 key를 받고 저널 key를
  `keyAliases` 끝에 붙인다. lifecycle은 update 규칙, revision은 알려진 값 중 최대 + 1.
- 각 연산은 Apply Engine의 `check_repair_operation`을 그대로 통과해야 한다. 저널 값과 같으면 `source: journal`, 아니면 `proposal`.
- `rekey_node`(`path`·`baseFileHash`·`basis`·`reason`)는 `routes.rekey`가 열린 중복 key Node만 받는다. 데이터는 받지 않고
  `repair_restore.rekey_operation`이 저널 데이터에 새 key·`keyAliases`(옛 key 추가)·revision만 바꿔 `source: rekey`로 만든다.
  새 key는 `replace_node`의 새 key 다음에 경로 순으로 발급한다. 한 파일에 다른 repair 연산과 함께 쓸 수 없다.
- 결과 모델은 `check_snapshot` 전체 검사·순환·`maxNodeBytes`를 통과해야 한다. 영향 후보는 Apply처럼 최종 그래프에서 계산한다.
- ChangeSet은 repair 연산만 담고, trigger는 `{entity: external, targetId: proposalId}`. `compileInfo.repairs`에 diff와 excerpt를 담는다.
- `validate-proposal`은 관리 필드를 스키마보다 먼저 이름으로 거부한다(`'key' is managed by Core; omit it from replace_node`).

### 컴파일 실패 예

- unresolved blocking question 또는 미해결 `structuralSuggestions`
- 분할·병합 source/참조 기준 변경, 책임·참조 배정 누락/중복, 선언한 최종 연결과 실제 결과 불일치
- Node·Edge·View·Config 구조 불일치, 존재하지 않는 Node 또는 임시 ID
- revision 충돌(오류가 `expectedRevision` 불일치뿐이면 code `STALE_REVISION`과 `staleRevisions`), 존재하지 않는 필드의 replace, 잘못된 배열 인덱스
- 중복 Node Key, 중복 논리 Edge(rejected 포함), 자기 자신과의 관계, 최종 그래프의 확정 순환(기존 순환 포함)
- 빈 토큰을 가진 JSON Pointer, `validation.maxNodeBytes`를 넘는 Node 문서
- 이미 컴파일·적용된 proposalId의 재사용([재시도와 proposalHash](#재시도와-proposalhash))
- Node 공통·등록된 Content Schema 불일치, 알 수 없는 도메인 상태 전이

### 재시도와 proposalHash

compile한 ChangeSet은 원본 Proposal 전체의 `document_hash`(정규 JSON의 SHA-256)를 선택 필드 `proposalHash`로 담는다. 적용하면
`changes/<chg>.json` 기록에도 남는다. `proposalId`의 ChangeSet 기록(`applied_record`)은 Proposal 검사 맨 앞에서 본다(일반 Proposal은 모델·
revision 검사보다 먼저, repair Proposal은 구조 검사 바로 뒤). 그래서 적용한 Proposal의 재시도가 자기 적용 때문에 `STALE_REVISION`으로
거부되지 않는다.

| 기록 | 결과 |
| --- | --- |
| 기록 없음 | 평소대로 compile |
| 같은 `proposalHash`, `status`가 `applied`·`verified`·`reverted` | `ALREADY_APPLIED`(`changeSetId`). 할 일이 없다 |
| 다른 `proposalHash` | `PROPOSAL_ID_REUSED`(`changeSetId`). 새 `proposalId`로 다시 쓴다 |
| `proposalHash`가 없는 기록, 그 밖의 `status` | `COMPILE_ERROR`(`ChangeSet ID already exists: …`) |

`inspan change`는 같은 검사를 validate-proposal보다 먼저 하고 `ALREADY_APPLIED`이면 `status: already_applied`(종료 0)를 낸다
([change](cli.md#한-번에-적용-change)). `compile`은 오류(2, `action: none`)로 알린다. 이미 실행 기록이 있는 ChangeSet의 `prepare`는
`DUPLICATE_CHANGESET`(2) 그대로다.

### 티켓 연결 externalRefs

Proposal의 선택 필드 `externalRefs`는 Inspan 밖 티켓·링크(`JIRA-123`, `gh:org/repo#12`)다. 1–20개, 서로 다른 문자열이고 각각
공백 없는 1–200자(`^\S{1,200}$`)다. 어긋나면 스키마 오류(`COMPILE_ERROR`)다. compile은 순서 그대로 ChangeSet `externalRefs`(선택 필드)에
복사하고, 일반·repair Proposal 모두 같다. 어떤 규칙도 이 값을 읽지 않는다. `inspan log --ref JIRA-123`이 그 ChangeSet을 찾는다([log](history.md#log--무엇이-기록되어-있는가)).

관례: 티켓에서 나온 Proposal은 `proposalId`를 `prop_<ticket>-<n>`(예: `prop_JIRA-123-1`, n은 그 티켓의 몇 번째 Proposal인지)으로 쓴다.
ChangeSet ID는 `proposalId`의 uuid5(`new_id`)라서 드라이버가 티켓과 n에서 chg ID를 계산할 수 있다. 같은 Proposal을 다시 보내면
[재시도 규칙](#재시도와-proposalhash)대로 `ALREADY_APPLIED`이므로 재시도가 멱등이다. 내용을 바꾼 재작성은 n을 올린다. 이 관례는
문서 규약이고 Core가 검사하지 않는다.

### Apply Engine의 불변식

- 컴파일된 ChangeSet은 실행 승인과 동일하지 않음.
- 최신 모델 revision / beforeHash / 새로운 ID, Key 중복을 원자적으로 재검증.
- 준비 요청을 현재 모델에서 다시 만들어 비교하고 승인 정책을 검사. Git 상태/권한 정책과는 연동하지 않음.
- 변경된 Node/Edge와 전체 JSON 그래프를 구조 검증. 연결된 실제 구현·테스트는 검증하지 않고 unverified로 남김.
- 부분 적용은 저널과 접근 차단으로 복구. 외부 변경 충돌 시 복원을 중단하며, 여러 파일을 한 번에 원자적으로 되돌린다고 가정하지 않음.
- 성공 후 ChangeSet 기록과 모델 저장을 하나의 일관된 작업 단위로 처리.

## 한계와 설계상 선택

- 안정적인 ID는 `proposalId + opId`에서 파생. 동일 Proposal의 재컴파일 시 ID는 같고 `createdAt`은 달라질 수 있습니다. **proposalId는 프로젝트 이력 전체에서 유일해야 합니다.** 적용·실패·충돌로 `changes/`에 남은 ChangeSet과 같은 proposalId를 다시 쓰면 같은 내용의 적용 재시도는 `ALREADY_APPLIED`, 다른 내용은 `PROPOSAL_ID_REUSED`, `proposalHash` 없는 옛 기록은 `ChangeSet ID already exists: chg_… was compiled from proposalId …; use a new proposalId`로, 은퇴한 Node·Edge ID를 재생성하면 `allocated id already exists: … (proposalId … with opId … regenerates an ID …; use a new proposalId)`로 거부합니다. 수정 재시도도 새 proposalId를 사용합니다.
- `sequential` 신규 Key는 컴파일 시점 프로젝트의 레이어별 최대 숫자에서 계산하므로, **컴파일 직후 다른 사용자가 Node를 생성하면** Apply Engine에서 `KEY_CONFLICT`로 충돌할 수 있습니다.
- 변경된 관계의 직접 source Node는 콘텐츠 수정이 없어도 영향 검토 대상이 됩니다.
- 모든 blocking 질문을 해결하기 전 부분 컴파일을 허용하지 않아 일관성과 구현 단순성을 우선합니다.
- 직접 수정한 프로젝트 JSON에 대한 승인 전파 추적, LLM 연동, 자동 코드 수정은 하지 않습니다.
- 미지원 Patch `test`를 명시적으로 거부하며 배열 add/remove로 이동하는 인덱스도 영향 후보 계산에 반영합니다.

## 스캔 근거와 답·보류

Compiler는 구조화 추정과 slot 출처, 열린 질문의 보존, 스캔 출처 최신성, draft 보류를 함께 검사한다. `check_holds`는 host의 스탬프를 덮어쓰며 같은 미정리 구간의 heldSince를 이어 받는다. `answers`와 settle가 만든 문서도 같은 Compiler를 쓴다. [스캔·정리 계약](scan-workflow.md)에 입력과 오류를 정한다.
