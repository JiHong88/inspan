# Node 분할·병합의 책임·참조 재배분

일반 Proposal 연산에 `restructuring` 메타데이터를 붙여 실행한다. 별도 split/merge 실행기나
공식 모델 사본은 없다. **Compiler와 Apply가 각각 선언된 배정과 재구성한 최종 모델을 대조**하고,
일반 승인·트랜잭션·검증·이력·복구를 사용한다. 원본 JSON을 Agent가 직접 고치지 않는다.

## 책임 승계

| 종류 | ID와 결과 |
| --- | --- |
| split | `A → A + 새 Node들`. A의 content를 실제 수정하고, 선언한 새 Node만 생성한다. Node 삭제는 묶지 않는다. |
| merge | `A + 다른 source들 → A`. A가 계속되는 책임을 소유하고 다른 source들은 일반 휴지통으로 보낸다. 새 Node 생성은 묶지 않는다. |

한 Proposal에는 한 재구성 계획을 담는다. 결과 Node는 모두 draft여야 한다. 상태 전환
규칙을 우회하지 않는다. merge에서 이미 같은 내용을 가진 A는 수정 없이 유지할 수 있으나,
approved 상태를 그대로 유지할 수는 없다. 책임의 의미나 ID 승계가 불명확하면 먼저 질문한다.
원문 일부를 다른 Node가 이미 채택한 경우, 그 내용의 소유자는 채택한 Node다.

## 조회와 실행

```bash
# 실제 조회한 ID 사용. source가 하나면 분할, 여러 개면 병합의 검토 기준으로 사용한다.
inspan restructure-context n_REPLACE_WITH_SOURCE_ID --out baseline.json
inspan restructure-context n_REPLACE_WITH_A_ID n_REPLACE_WITH_B_ID --out merge-baseline.json

# Agent가 의미를 검토하여 operations와 restructuring을 작성한 뒤:
inspan compile proposal.json --out compiled.json
inspan prepare compiled.json --out prepared.json
# 결과·영향·정책을 검토하고 필요한 실제 승인을 받는다.
inspan apply prepared.json --approval approval.json
inspan trace chg_REPLACE_WITH_RESULT_ID
```

`restructure-context`는 읽기 전용이다. `--out`은 기존 파일을 덮어쓰지 않으며 `.inspan`
밖에 저장한다. Python에서는 `get_restructuring_context(store, node_ids)`를 사용한다.
반환값은 `sources`, `references`, `edges`이고 유지/이동 결정을 자동 추론하지 않는다.

`references`는 source를 참조하는 문서의 **모든** 참조 위치를 포함한다. 예를 들어
Artifact 하나에 A와 C의 binding이 있으면 재구성 대상이 A여도 C의 binding을 함께 확인한다.
Edge 양 끝, suggested/rejected/related_to, View의 반복 등장과 배열 위치도 포함한다.
미등록 관계나 자연어 속 Node 이름은 구조적 참조가 아니다.

## 입력 계약

Proposal 최상위에 선택 필드 `restructuring`을 둔다.
[정확한 Schema](../schemas/v0.0.1/restructuring.schema.json)를 기준으로 한다.

| 필드 | 내용 |
| --- | --- |
| schemaVersion | `0.0.1` |
| kind | `split` 또는 `merge` |
| retainedNodeId | 계속되는 기존 Node ID |
| sources | 조회한 `{nodeId, revision, hash}` 목록. 생략·중복·오래된 버전 거부 |
| targetNodeIds | 결과 책임을 소유할 Node ID 목록. Proposal의 새 Node는 `tmp:` 참조 |
| responsibilities | `{before: [{nodeId, path}], after: [{nodeId, path}], reason}` 목록 |
| references | `{decision, before: [...], after: [...], reason}` 목록 |
| edges | 최종 `{edgeId, from, to, type, status, watchPaths}` 목록 |

책임 anchor는 `/content` 또는 그 아래 실제 경로다. subtree 하나를 지정하면 그 안의 값들을
포함한다. 변경 전후 모든 content 값과 빈 컨테이너를 덮어야 하며 중복·겹치는 anchor는 거부한다.
같은 target에 합치는 책임은 하나의 배정 항목에 여러 before anchor로 적는다. 분기할 때는
하나의 before와 여러 after를 적는다. **이 검사는 자연어 의미가 보존됐다는 증명은 아니다.**

참조 `before` 항목은 baseline에서 받은 `entity`, `targetId`, `path`, `nodeId`, `revision`,
`hash`를 유지한다. `after`는 같은 위치 정보에서 revision/hash를 뺀 최종 값이다.
Artifact 항목에는 `artifactPath`와 `binding`(`relation`, `status`, binding에 있으면 `unitId`·`nodePath`)도 포함한다.
다른 파일로 바꾸거나 relation(implements·verifies·follows·deviates·consumes)·status를 바꾸면 최종 기대값에도 명시해야 한다.

| decision | before → after | 의미 |
| --- | --- | --- |
| keep | 1 → 1 | 같은 문서·Node 유지. View/Artifact 배열 위치 이동 허용, Edge endpoint 반전 불가 |
| move | 1 → 1 | 참조 재배분 |
| branch | 1 → 여러 개 | 참조 분기 |
| combine | 여러 개 → 1 | 중복/통합 참조를 명시적으로 합침 |
| remove | 하나 이상 → 0 | 필요 없어진 참조 제거 |
| add | 0 → 하나 이상 | 새 참조의 명시적 추가 |

변경 전과 후의 각 참조 위치는 정확히 한 번씩 등장해야 한다. 새 결과 Node가 연결된 새 문서와,
source 연결을 모두 잃은 기존 공유 문서도 최종 대조 대상이다. 문서 삭제는 그 안의 모든 참조에
remove 결정을 요구한다. 삭제한 문서의 소비자 Node까지 자동으로 삭제하지 않는다.

`edges`는 해당 문서 범위의 최종 관계 방향·종류·상태·watchPaths를 선언한다. watchPaths가
없는 Edge는 기대값에 `[]`로 표현한다(실제 Edge에 빈 배열을 쓰라는 뜻이 아니다).
등록된 watchPaths는 최종 `to` Node의 실제 경로여야 한다. 존재하는 경로라도 의미가 달라졌다면
Agent가 고쳐야 한다. 범위 밖 Edge의 watch 정책은 바꾸지 않는다.

새 Node/View/Artifact 참조는 Proposal의 `tmp:`를 해석한다. 새 Edge에는 Proposal tempId가 없으므로
메타데이터의 문서 ID/edgeId에 `op:<opId>`를 사용한다. 최종 ID 발급은 Core만 한다.
예를 들어 `opId: "op_notify_link"`인 `link_nodes`의 참조 문서는 `op:op_notify_link`다.
reason과 content 문자열은 치환하지 않는다. `link_nodes`는 watchPaths를 받지 않으므로 필요하면
생성된 Edge ID를 조회하여 `update_edge` 후속 제안을 만든다.

## API 예: 참조 없는 책임을 나누는 계획

아래 예시는 `inspan init`이 만든 프로젝트의 L6 feature_specification Node를 전제한다. content는 그 타입에
연결된 `core.acceptance-criteria`가 요구하는 description·acceptanceCriteria(업무 책임만 다룬다)와 task·notification
두 책임이고, 등록된 참조는 없다. 새 Node도 같은 규칙을 통과해야 하므로 description·acceptanceCriteria를 함께 쓴다.
참조가 있는 실제 프로젝트에서는 위 표대로 각 참조 결정을 작성해야 한다.

```python
from inspan.core.query import ModelQuery
from inspan.core.restructuring import get_restructuring_context
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.apply_engine import prepare_apply

def prepare_split(store, source_id, proposal_id):
    baseline = get_restructuring_context(store, [source_id])
    source = ModelQuery(store).get_node(source_id)
    assert not baseline["references"] and set(source["content"]) == {
        "description", "acceptanceCriteria", "task", "notification"}
    common = {"basis": "user_explicit", "reason": "사용자가 확정한 알림 책임 분리"}
    kept = [{"nodeId": source_id, "path": f"/content/{key}"} for key in ("description", "acceptanceCriteria", "task")]
    proposal = {
        "schemaVersion": "0.0.1", "kind": "modeling_proposal", "proposalId": proposal_id,
        "status": "ready", "summary": "알림 책임 분리", "questions": [],
        "operations": [
            {**common, "opId": "op_retained", "action": "update_node", "nodeId": source_id,
             "expectedRevision": source["revision"],
             "changes": [{"op": "remove", "path": "/content/notification"}]},
            {**common, "opId": "op_notification", "action": "create_node", "tempId": "tmp:notification",
             "node": {"layer": "L6", "type": "feature_specification", "title": "알림",
                      "content": {"description": "작업 변경을 담당자에게 알린다",
                                  "acceptanceCriteria": ["변경된 작업의 담당자가 알림을 받는다"],
                                  "notification": source["content"]["notification"]}}},
        ],
        "restructuring": {
            "schemaVersion": "0.0.1", "kind": "split", "retainedNodeId": source_id,
            "sources": baseline["sources"], "targetNodeIds": [source_id, "tmp:notification"],
            "responsibilities": [
                {"before": kept, "after": kept, "reason": "기존 업무 책임 유지"},
                # 새 Node의 content 전체(설명·인수 조건 포함)가 옛 notification 책임을 승계한다.
                {"before": [{"nodeId": source_id, "path": "/content/notification"}],
                 "after": [{"nodeId": "tmp:notification", "path": "/content"}], "reason": "알림 분리"},
            ],
            "references": [], "edges": [],
        },
    }
    change, info = compile_proposal(proposal, store)
    return prepare_apply(store, change), info  # 아직 적용·승인하지 않음
```

## 안전성·이력·보정

- 준비 때 현재 원본과 최종 모델을 다시 검증한다. source revision/hash, 참조 소유 문서
  revision/hash, 누락된 새 참조, 결과와 다른 배정은 거부한다. prepare 이후의 변경은 Apply가
  요청을 현재 모델에서 다시 만들어 비교해 `PRECONDITION_CONFLICT`로 거부한다. 단순 `ready`나 컴파일 성공은 승인이 아니다.
- `destructive_change` 위험 정책을 사용한다. source/target과 전후 참조 Node,
  공유 문서의 다른 Node도 승인 평가에 포함한다. Autonomous도 위험 승인 요구를 우회하지 않는다.
- Node·Edge·View·Artifact·휴지통·이력·검증 결과가 같은 Apply 저널에 묶인다. 완료 전
  중단은 이전 상태로 복구하며 외부 파일 변경은 덮어쓰지 않는다. 여러 파일 쓰기의 물리적
  원자성을 주장하지 않으며 Core 접근 차단/복구 범위를 따른다.
- ChangeSet에 배정 근거를 저장한다. `trace`로 조회하고 `log --node`의
  `restructuring_context`로 변경되지 않은 책임/공유 참조도 찾는다. 폐기한 의존성을 현재
  Edge로 남기지 않는다. 이 메타데이터 자체는 변경 전파 경로가 아니다.
- 전체 rollback은 기록된 역연산과 현재 상태로 별도 보정을 만든다. 원래 재배분 메타데이터를
  새 실행 계획으로 복사하지 않으며 `reverts`로 연결한다. 나중에 새 Node를 참조한 소비자가
  생겼다면 이를 고아로 만드는 rollback은 거부한다.
- 병합 후 휴지통에서 한 Node만 복원하면 현재 A나 옛 연결을 자동으로 되돌리지 않는다.
  완전 삭제 때 해당 Node가 배정 source/target/참조 문맥에 있었다면 그 배정의 설명·경로·해시를
  제거하고 `erased: true`와 식별 관계만 남긴다. 원문이 소거된 전체 변경의 rollback은 거부한다.
  A가 현재 소유한 내용·독립 이력은 보존한다. [정확한 소거 범위](node-restructuring.md)를 따른다.

등록된 연결 누락과 계획/실행 불일치를 검사한다. Agent가 잘못된 keep를 명시한 경우,
문장 속 낡은 책임 설명, 등록되지 않은 의존성, 실제 소스의 의미는 자동으로 증명하지 않는다.
후속 의미·구현 검토는 계속 `unverified`이며 Implementation/영향 처리 흐름으로 확인한다.
선언 없이 일반 연산으로 작성한 제안의 의미를 추측하여 분할/병합으로 자동 판별하지 않는다.

## 계약 범위와 검증

`restructuring`은 Proposal/ChangeSet의 선택 필드이며 공개 연산·Node/Edge/View/Artifact 스키마·승인 체계를
그대로 쓴다. 외부 의존성은 없다. `structuralSuggestions`는
검토 전용이고, 해결된 책임/참조 계획으로 바꿔야 컴파일할 수 있다.

[연결 계약 테스트](../tests/test_restructuring.py)는 독립적으로 선언한 기대 결과로 분기·통합·
반복 참조·공유 binding 보존·실패 복구·이력·rollback·소거를 검사한다. CLI 테스트는 같은
공개 인터페이스로 분할→병합을 실행한다. 실제 사용자 모델을 수정하거나 승인을 생성하지 않는다.
CI가 Linux·macOS·Windows에서 실행한다. 전원 장애·대규모 모델 성능과 독립 Agent 의미 평가는 검사하지 않는다.
