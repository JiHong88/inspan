# 작업별 추가 승인 — 실행 계약

Config·승인 평가·Apply·이력·복구 경로를 그대로 쓰며 별도 실행기나 외부 의존성은 없다.

## 설정과 승인 의미

Config의 선택 필드 `approval.requiresExplicitApprovalForOperations`에 명시적 승인을
추가할 작업을 넣는다. **생략 또는 빈 배열이면 작업별 추가 승인이 없다.**
`init`(모든 `--preset` 포함)은 이 필드를 넣지 않는다.
아래는 Autonomous에서도 상태 전환과 관계 확정을 검토하도록 설정한 approval 섹션 예시다.

```json
{
  "defaultMode": "autonomous",
  "requiresExplicitApprovalForOperations": ["node.transition", "edge.confirm"]
}
```

프로젝트·레이어·위험 정책이 요구하는 승인과 작업별 요구를 **OR**로 결합한다.
여러 조건에 해당해도 준비 요청 전체의 `requestHash`에 대한 승인 한 번으로 처리한다.
`effectiveMode`는 실제 모드를 유지한다. 작업별 조건 때문에 Autonomous를 Strict로 표시하지 않는다.
조건에 해당하지 않는 작업도 모드·위험 정책이 승인을 요구하면 승인받아야 한다.

## 지원 작업과 분류 기준

| 설정값 | Core가 판정하는 작업 |
| --- | --- |
| `node.create`, `node.update` | Node 생성, 내용 수정 |
| `node.transition` | 명시적인 lifecycle 전환 |
| `node.delete`, `node.restore` | 일반 휴지통 삭제, 선택 복원 또는 rollback의 Node 복원 |
| `node.split`, `node.merge` | 검증한 `restructuring` 배정 계약이 있는 분할·병합 |
| `node.erase` | 별도 `delete --permanent` 흐름의 완전 삭제 |
| `edge.create`, `edge.update`, `edge.delete` | 모든 상태의 Edge 생성·수정·삭제 |
| `edge.confirm` | 확정 Edge 생성 또는 미확정 Edge의 확정 |
| `view.create`, `view.update`, `view.delete` | View 생성·수정·삭제 |
| `artifact.create`, `artifact.update`, `artifact.delete` | Artifact 메타데이터 생성·수정·삭제 |
| `config.update` | 프로젝트 Config 수정 |
| `rollback` | 완료된 ChangeSet 전체 보정 |

`node.repair`·`edge.repair`·`view.repair`·`artifact.repair`·`trash.repair`·`config.repair`(깨진 레코드 복구)는 설정값이 아니다. 모드·설정과 무관하게 항상 명시 승인이며
(`alwaysExplicit`) `inspan approve --non-interactive`로 기록할 수 없다([복구](repair.md)). 사람은 터미널에서 `inspan approve`나
승인과 적용을 한 번에 하는 `inspan apply <prepared.json> --approve`([CLI](cli.md#apply---approve))로 승인한다.
유효한 AI 범위 `all`에서는 같은 요청을 `approve --ai`로 승인할 수 있다. 명시 승인을 없애는 것이 아니라 승인 주체를 위임하는 설정이다.

20개 고정 값만 허용하며 중복·와일드카드·임의 문자열은 Schema에서 거부한다.
작업별로 Strict/Balanced/Autonomous 모드를 덮어쓰지는 않는다.
추가 승인 목록은 모드·위험 정책의 우선순위와 자동화 경계를 바꾸지 않는다.

- 분류는 Core가 재구성한 변경 전후 상태를 기준으로 한다. Agent가 보낸 분류나 Patch의
  단어만 믿지 않는다. 같은 최종 상태를 만드는 `replace`와 `remove`+`add`는 같은 확정 결과다.
- `edge.confirm`은 confirmed 생성과 suggested/rejected → confirmed를 포함한다.
  이미 confirmed인 Edge 수정은 `edge.update`다. Patch 중간에만 confirmed였다가
  최종 suggested로 끝나면 확정으로 분류하지 않는다.
- 내용 수정으로 review/approved Node가 자동 draft로 돌아가는 것은 `node.update`다.
  명시적인 상태 전환만 `node.transition`이며 변경 전 상태에 따른 승인 검사는 계속 적용한다.
- 분할·병합은 의미 태그와 실제 구성 연산을 모두 포함한다. 예를 들어 split에서 새 Node와
  Edge를 생성하면 `node.split`, `node.create`, `edge.create` 등의 조건을 함께 검사한다.
  배정 계약 없이 일반 수정에 담긴 업무상 분할 의도를 Core가 추측하지는 않는다.
- rollback은 `rollback`과 복원 효과를 함께 검사한다. 삭제했던 확정 Edge를 되살리면
  `edge.create`+`edge.confirm`, 기존 미확정 Edge를 확정 상태로 돌리면 `edge.update`+`edge.confirm`이다.
  기존 Node 내용 복원은 `node.restore`+`node.update`, 없는 Node 복원은 `node.restore`다.
  View·Artifact 복원은 존재 여부에 따라 create/update, Config 복원은 `config.update`다.
- 일반 삭제와 완전 삭제는 각각 `node.delete`, `node.erase`로 구분한다. 내부 trash 기록은
  별도 사용자 작업으로 세지 않는다. 완전 삭제도 현재 설정과 과거 버전의 레이어 정책을 검사한다.

`inspan approve`와 `inspan apply --approve`는 `yes <앞 8자리>`를 묻기 전에 쉬운 요약을 보인다. Proposal의 이유, Node 키·제목으로 적은 작업, 관계 문장,
이 요청에 걸린 승인 규칙(승인이 필요한 이유), 영향 후보 수다([CLI](cli.md#제안부터-적용까지)). 사람이 직접 실행하지 않은 요청
(예: AI가 `inspan change`로 준비한 `design/*.prepared.json`)은 GUI 전체 플로우의 「승인 대기」 카드가 모아 보이고,
복사할 `inspan apply … --approve` 한 줄을 준다([GUI](gui.md)). 카드의 「검토」 패널에서는 같은 요약을 보고 사람이 직접 승인하고 적용하거나 거부할 수 있다.
그 승인 기록은 `approvedVia: "gui"`로 남는다. GUI는 사람의 결정 경로다. 영구 삭제와 repair는 사람의 터미널 승인 또는
유효한 AI 범위 `all`의 AI 승인 경로를 사용한다.

## Artifact 정책 범위

Artifact 연산은 binding의 Node로 레이어 모드와 draft 여부를 정한다. 생성·삭제와 경로·단위·`condition`을 바꾸는 수정은
전후 binding의 Node를 모두 넣는다. binding만 바꾸는 수정은 더하거나 바꾸거나 지운 binding의 Node만 넣는다(binding 객체
전체 비교, `revision` 제외). 그래서 L0 Node에 binding이 이미 붙은 파일에 다른 Node의 binding만 더하는 수정은 Strict가 아니다.
L0 Node binding의 추가·변경·삭제와 그 파일의 경로 수정·삭제는 Strict다.

test 단위의 이름 바꾸기도 단위를 바꾸는 수정이다. Core는 JSON만으로 파일이 테스트 이름을 바꿨는지 알 수 없으므로 전후
binding의 Node를 모두 넣고, Balanced는 `artifact_change`로 검토한다. 그래서 Strict 레이어 Node의 `verifies` 단위를 승인 없이 다른 테스트로
돌릴 수 없다. 테스트 파일에서 이름이 바뀐 테스트(본문이 같거나, 같은 자리이거나, 본문이 비슷함)는 `finish`·`fix`가 이 수정을 연결 Proposal에 넣고
그 Proposal의 승인 경로를 탄다([이름이 바뀐 테스트](code-linking.md#이름이-바뀐-테스트)).

[생성 문서 표지](artifacts.md#생성-문서-표지)(`description`의 `inspan:generated view=…`)를 주고 바꾸고(`lang`만이라도) 지우는 연산은
binding이 없어도 `artifact_change`다(`approval.artifact_review`, 새 레코드 포함). 그 뒤 `inspan render --doc`이 파일 바이트를 View 렌더링으로
바꾸기 때문이다. 검토 사유의 why가 경로와 View를 적는다: `marks PATH as generated from View v_…: its bytes are replaced by the View rendering`,
해제는 `marks PATH as no longer generated from View v_…`. 사유 enum과 문구는 그대로라 Balanced·Strict는 승인이 필요하고, `artifact_change`는
AI가 결정할 수 있으므로 AI 결정 모드에서는 `change --ai-decide`로 적용한다. 문서마다 따로 묻는 단계는 없다. 표지 없는 무결합 등록은 그대로 자동이다.
표지가 생긴 뒤의 재생성은 승인이 없고, 손편집 덮어쓰기는 관찰 acknowledgement를 따른다([생성 문서](view-renderer.md#생성-문서)).

## authored binding

Balanced는 confirmed binding을 더하는 Artifact 연산을 `artifact_change`로 검토한다. `basis: authored`로 compile한
연산(ChangeSet 연산의 `authoredFor`)은 예외다. 사람이 설계 ChangeSet을 이미 승인했고, binding은 그 작업으로 쓴 코드의 출처 기록이기 때문이다.
코드만 고친 연결(`forNodes`)도 같다: 사람이 이미 승인한 설계의 Node에 AI가 실제로 고친 파일을 잇는다.

- **추가 작업으로 보는 것**
  - 범위 안의 Node에 confirmed binding을 더한다.
  - 범위 안 Node의 suggested binding을 confirmed로 확정한다(같은 Node·관계·단위·nodePath).
  - 범위 안 Node의 `deviates` binding을 gap 없는 confirmed `follows`·`implements` binding으로 바꾼다(같은 Node·단위·nodePath).
    고친 파일이 이제 설계를 따른다는 기록이다(`inspan fix --bind PATH=follows:KEY`, `inspan finish --bind PATH=follows:KEY`). 어김 기록은 현재 모델에서 빠지고
    ChangeSet 기록·저널에 남으며 rollback으로 되돌린다.
- **범위는 Apply가 다시 계산한다** (`apply_engine._authored_scopes`).
  - 이 ChangeSet이 바꾸는 Node(Edge 연산의 끝점 포함)
  - `authoredFor.changeSetId`의 ChangeSet이 바꾼 Node. 커밋됐고 revert되지 않았을 때만이다.
  - `authoredFor.nodeIds`(코드만 고친 연결의 `forNodes`) 중 적용 뒤에도 살아 있는 구현 레이어 Node. Apply가 파일을 고쳤다는 근거
    (새로 만드는 Artifact이거나 지금 바이트가 최신 관찰과 다름)를 다시 확인할 때만 든다([forNodes](artifacts.md#코드만-고친-연결-fornodes)).
  - ChangeSet에 `authoredFor`를 적는 것만으로는 통과하지 못한다. 범위 밖이면 `artifact_change`
    (`adds a confirmed binding to a Node outside the scope of its authoredFor`)로 검토한다.
- **예외가 아닌 것**
  - 연결된 Node가 draft가 아니면 `non_draft_node`다.
  - binding·단위·파일 필드(test 단위 이름 포함)의 변경과 삭제, `condition`, `gap`을 단 confirmed binding(확정하며 gap을 바꾸는 경우 포함)은
    `artifact_change`다.
  - Strict 레이어는 승인을 받는다.
  - 다른 basis의 confirmed binding은 검토한다. inferred는 compile이 suggested로 둔다([basis](proposal-compiler.md#artifact-연산의-basis)).
- **사람이 연결을 직접 보려면** `requiresExplicitApprovalForOperations`에 `artifact.create`, `artifact.update`를 넣는다.
- 승인 없이 적용된 연결은 ChangeSet 기록의 `authoredFor`로 남는다(`inspan trace <chg>`).

## 설정 변경 흐름

`inspan config`로 실제 revision과 기존 목록을 조회한다. 아래 Proposal의 revision과 목록을
확인해 `operation-policy.json`으로 저장한다. `add`는 기존 목록이 있으면 통째로 교체하므로
유지할 기존 항목도 포함한다. Proposal·계획·승인 파일은 `.inspan` 밖에 둔다.

```json
{
  "schemaVersion": "0.0.1",
  "kind": "modeling_proposal",
  "proposalId": "prop_operation_policy",
  "status": "ready",
  "summary": "상태 전환과 관계 확정에 추가 승인 설정",
  "questions": [],
  "operations": [{
    "opId": "op_config_update",
    "action": "update_config",
    "reason": "사용자가 선택한 작업을 명시적으로 검토",
    "basis": "user_explicit",
    "expectedRevision": 1,
    "changes": [{
      "op": "add",
      "path": "/approval/requiresExplicitApprovalForOperations",
      "value": ["node.transition", "edge.confirm"]
    }]
  }]
}
```

```bash
inspan compile operation-policy.json --out operation-policy-plan.json
inspan prepare operation-policy-plan.json --out operation-policy-prepared.json
# 준비 결과를 검토하고 필요한 실제 승인 기록을 받은 뒤 실행한다.
inspan apply operation-policy-prepared.json --approval operation-policy-approval.json
inspan config
```

`approvalRequirement.required`가 false인 요청만 `--approval`을 생략한다.
설정 변경과 함께 묶인 모델 변경 전체에 **변경 전 Config**를 적용하고 새 설정은 다음
트랜잭션부터 사용한다. 연산 순서를 바꿔도 같다. 모드를 낮추거나 명시 승인 목록에서 항목을 빼면
정책 완화인 `destructive_change`로 분류한다. 승인과 무관한 설정 수정은 아니다. 그 위험이 승인을 요구하는지는 위험 정책을
따른다. 별도의 무조건 수동 승인 규칙을 추가하지 않는다.

`content.x-*` 주석 키만 바꾼 `update_node`는 `node.update` 작업이지만 `destructive_change`는 아니다. 예외는 열린
`x-conflicts` 항목을 해결하지 않고 지우거나 고치는 편집이며, 그 기준은 [Apply 엔진](apply-engine.md)의 위험 분류를 따른다.

규칙(L0 Node, 또는 `RULE_TYPES`(`domain_rule`, `business_rule`, `calculation`, `permission`, `policy`, `workflow`,
`archive_policy`) 유형의 L1 Node)을 지우거나 deprecated로 바꾸거나, 그 설계 값(`summary`, `content`의 설계 키. `checks` 포함)을
바꾸거나 지우면 `weakens_rule` 위험이다. Core는 완화와 강화를 구별하지 못하므로 바꾸기만 해도 해당한다. 값 추가는 아니다.
Balanced는 `risky_change`로 검토한다. 명시 승인 목록 기본값(`DEFAULT_EXPLICIT_RISKS`)에는 들지 않으며
`requiresExplicitApprovalFor`에 넣을 수 있다.

### 중요 값 (`important_change`)

Node의 `content.x-important` 항목(사람이나 출처가 유지하라거나 중요하다고 한 값, [Content 규칙](content-schemas.md#중요-값-x-important))을
깨는 변경은 `important_change` 위험이다. 값이 더는 성립하지 않거나, 항목을 지우거나 고치거나, Node를 삭제·deprecated·merge·split하면
깨진다. Apply가 판정하고(rollback 포함) 깨진 항목을 `approvalRequirement.importantChanges`
(`[{nodeId, key, path, why, value, change, newValue?}]`)에 담는다. `change`는 `changed`(값과 항목을 함께 고침, [기준](content-schemas.md#중요-값-x-important)) 또는 `removed`(그 밖)다.

- 모드와 상관없이 `required: true`다(autonomous 층, 명시 위험 목록이 비어도). `requiredBy`에
  `{rule: important_change, nodeIds, operationIds, message: "changes a value marked important (x-important)"}`가 든다.
- 미루지 않는다(`deferral.blockedBy`에 `important_change`).
- `standard` 범위에서는 사람만 승인하거나 거절한다. decider가 `ai`여도 같다. 터미널(`apply --approve`, `approve --by`, `approvedVia: interactive_tty`),
  GUI 승인 대기 카드(`approvedVia: gui`), 또는 대화에서 동의한 것을 터미널 없이 기록한 승인(`approve --by 이름 --reason "그 사람의 말"
  --non-interactive`, `approvedVia: non_interactive`와 `reason`)이다. 세션(호스트 AI)은 사람에게 대화로 묻고, 동의한 뒤에만 출력된 사람
  줄로 그 이름과 말을 기록한다. AI는 결정할 수 없다(`aiDecision.notDecidable`에 `important_change`, `approve --ai`·`change --ai-decide`는
  `AI_NOT_DECIDABLE`, 메시지에 사람 줄). `changed`든 `removed`든 같다.
- apply(`apply_engine.important_approval_refusal`)는 `approvedVia`가 없는 기록, `reason` 없는 `non_interactive` 기록, `approvedBy`가
  `ai:`로 시작하는 사람 승인을 `APPROVAL_REQUIRED`로 거부한다. `approve --by`는 `ai:` 이름을 `INVALID_INPUT`으로, `--reason` 없는
  `--non-interactive`를 `INVALID_INPUT`으로, `--non-interactive` 없는 TTY 밖 실행을 `NON_INTERACTIVE_APPROVAL`로 거부한다(메시지에 사람 줄).
- 사람의 결정 전까지 값은 그대로이고, 바꾸지 않고 유지한 사실이 기록으로 남는다(`change`의 종료 4가 자동으로, Proposal 전이면
  `inspan important keep`). 사람의 유지나 승인된 적용이 해소한다([important](cli.md#중요-값과-유지-기록-important)).
- `standard`에서 승인 정책을 약하게 바꾸는 요청(`humanTerminal`)과 repair는 터미널 승인(`interactive_tty`)만 받는다.
- `standard`에서 apply(`important_approval_refusal`)는 `approvedVia: ai_decision`도 `AI_NOT_DECIDABLE`로 거부한다.
- 유효한 `all` 범위에서는 `approve --ai`·`change --ai-decide`로 중요 값의 변경을 승인한다. `ai:<이름>`·이유·근거와 승인 범위를
  기록하며 사람의 동의를 꾸미지 않는다. `importantChanges`, 요청 해시, 변경 전 정책 검사와 명시적 거절은 그대로 유지한다.
- 요청 경고 `IMPORTANT_CHANGE: KEY PATH: 이전 값 -> 새 값 (changed|removed; important: "why"); explicit approval required (person, or AI with delegated all scope)`가
  validate-proposal·compile·적용 결과와 커밋 저널(`inspan trace`의 `transactions[].warnings`, `approvalRequirement.importantChanges`)에 남는다.
  decider가 `ai`일 때 터미널 없이 기록한 사람 승인은 `inspan decisions`의 `kind: approval` 항목에 `important: true`와
  `importantChanges`가 붙고, open-items `decisions`에 `important: true`로 사람이 확인할 때까지 남는다.
- `requiresExplicitApprovalFor`에 넣는 위험이 아니다.

Config에 `approval.important`(`confirm`|`ai`)가 남아 있으면 Core는 무시한다. `inspan validate`가 권고 경고
`config.json: IMPORTANT_SETTING_IGNORED: approval.important (…) is ignored: …`를 내고(`--fail-on warning`이면 실패),
이 키를 지우는 `update_config`(`{"op": "remove", "path": "/approval/important"}`)는 승인을 약화하지 않는다(`humanTerminal` 없음).
일반 Config 변경처럼 정책대로 승인된다. 넣는 것도 약화가 아니다.

## 준비 결과·API·이력

목록이 비어 있지 않으면 `approvalRequirement`에 다음 판단 근거가 추가된다.
예시는 `edge.confirm`을 선택한 프로젝트에서 확정 Edge를 새로 만드는 경우다.

```json
{
  "detected": ["edge.confirm", "edge.create"],
  "matched": ["edge.confirm"],
  "contextComplete": true
}
```

위 객체의 경로는 `approvalRequirement.operationReview`다. `detected`는 실제 분류 전체,
`matched`는 설정 목록과 일치한 항목이다. 여러 사유가 있어도 최종 실행 여부는 `required`로 확인한다.
`prepare_apply`/`prepare_erasure`가 계산하고 Apply가 재구성하여 비교한다. 근거를 지우거나
`required`를 false로 바꾸고 해시를 다시 계산해도 실행할 수 없다.
승인 결과와 판단 근거는 저널·`inspan trace`·소거 영수증에서 확인한다.

`approval_requirement(...)`를 직접 호출할 수도 있다. 목록이 설정된
경우 `operation_types` 문맥이 누락되거나 알 수 없는 분류가 있으면 `contextComplete: false`와
승인 필요를 반환한다. 이 저수준 함수의 반환만으로 실행을 승인할 수 없으며 실제 Apply가
검증한 효과를 다시 계산한다. 모드·위험·Balanced 판단 근거도 함께 제공한다.

## 준비 요청과 복구

목록을 사용하지 않으면 준비 요청에 `operationReview`를 두지 않는다.
설정 변경 뒤에는 그 전에 만든 준비 요청과 승인이 오래된 상태가 되므로 다시 준비한다.
실패 복구는 원래 저널에 기록된 승인·정책·모델을 함께 복원한다.

## 사후 검토: loop 모드

무인 AI 루프용 설정이다. 모드가 사람의 승인을 요구한 요청을 **먼저 적용하고 사람이 나중에 검토**한다.
Config 선택 필드 `approval.deferReview`로 켠다. 없으면 승인이 필요한 요청은 늘 승인을 기다린다.

```json
{ "deferReview": { "maxOpen": 25, "destructive": "defer" } }
```

| 필드 | 의미 |
| --- | --- |
| `maxOpen` (1..500, 기본 25) | 열린 사후 검토 ChangeSet 상한. 닿으면 다음 요청은 미루지 않는다(`queue_full`) |
| `destructive` (`defer` 기본 \| `block`) | `block`이면 `destructive_change`·`weakens_rule` 요청은 미루지 않는다 |

모드는 그대로 `requiredBy`를 계산한다. 승인이 필요한 요청에 `approvalRequirement.deferral`이 붙는다.

- `{status: deferred}`: `required: false`. `inspan change`가 바로 적용하고(종료 0) 결과에 `deferredReview`
  (`reasons`·`open`·`maxOpen`)를 둔다. ChangeSet의 `approval.status`는 `deferred`다.
- `{status: blocked, blockedBy}`: `required: true`. 이전처럼 사람의 승인을 기다린다(종료 4).

| `blockedBy` | 미루지 않는 이유 |
| --- | --- |
| `strict_mode` | Strict 레이어가 걸린 요청 |
| `operation_review` | `requiresExplicitApprovalForOperations` 일치, 또는 분류 문맥 불완전 |
| `external_deploy`, `schema_migration` | 해당 위험 |
| `destructive_change`, `weakens_rule` | `destructive: block`일 때 |
| `important_change` | 중요 값(`x-important`)을 깨는 변경 |
| `repair` | repair 요청(`alwaysExplicit`) |
| `config_change` | Config 연산 (loop 모드 자체 변경 포함) |
| `restructuring` | 분할·병합, 또는 분류되지 않은 연산 |
| `queue_full` | 열린 항목이 `maxOpen`에 닿음 |

완전 삭제(erasure)는 미루지 않는다. 사람이 `apply --approve`나 GUI 승인 대기 카드로 승인해 적용한 요청은
`approved`로 기록되어 큐에 들어가지 않는다.

### 검토 큐

검토 상태는 이력에서 파생한다. `open`(미검토), `accepted`(사람이 수락), `reverted`(rollback이 되돌림).
수락 기록은 `.inspan/change-reviews/<chg>/crv_<32hex>.json`에 추가만 하며
([change-review.schema.json](../schemas/change-review.schema.json)), 모델 스냅샷과 요청 해시에 들어가지 않는다.
rollback은 같은 레코드를 나중에 쓴 committed ChangeSet이 없을 때만 바로 준비할 수 있다(`rollback.state`:
`available` | `blocked`(`blockedBy`) | `unavailable`).

```bash
inspan change-review list --format text
inspan change-review show chg_0123456789abcdef0123456789abcdef
inspan change-review accept chg_0123456789abcdef0123456789abcdef --by "이름"
inspan rollback chg_0123456789abcdef0123456789abcdef --reason "잘못된 관계" --out design/rollback.prepared.json
```

`accept`는 터미널에서 `yes N`(N은 수락할 ChangeSet 수)을 묻는다. 터미널이 아닌 셸은 거부한다
(`NON_INTERACTIVE_REVIEW`). 사람이 직접 돌리는 무인 실행만 `--non-interactive`를 쓴다.
GUI 승인 대기 카드의 사후 검토 섹션도 같은 수락·rollback 준비를 한다. rollback은 준비된 요청을 사람이 승인해 적용한다.
`inspan open-items`의 `deferred` 범주(담당 human)가 열린 항목을 보여 준다.

### 루프 게이트와 머지 게이트

두 게이트는 판정하는 대상이 다르다([루프 게이트와 머지 게이트](open-items.md#루프-게이트와-머지-게이트)).

- 루프 게이트(`--fail-on loop`, `MANAGED_GATE`: `code,implementation,coverage,tests,edits,lag,docs`): `finish`·`fix`가 보는 세션 자기 작업의
  게이트다. 사후 검토(`deferred`)·충돌·장부 질문처럼 사람의 결정을 기다리는 범주는 들지 않아, 미뤄 둔 검토가 루프를 멈추지 않는다.
  Core 밖 편집(`edits`)은 승인을 건너뛴 쓰기라 든다. 낡거나 손편집한 생성 문서(`docs`)도 든다.
- 머지 게이트(`--fail-on merge`, `MERGE_GATE`: 루프 게이트에 `questions,conflicts,deferred,rules,drafts`): CI가 보호 브랜치 앞에서 돌린다
  (`inspan guard ci`, `init --preset loop`가 쓰는 워크플로의 `--fail-on merge --no-ledger`). 사람이 수락하지 않은 사후 검토,
  열린 충돌, 규칙 hit가 남은 브랜치는 병합 전에 멈춘다.

루프는 시작할 때의 `open-items --format json`을 기준으로 남기고 `--owner ai --fail-on any --baseline <파일>`로 자기가 새로 만든
항목만 본다([기준](open-items.md#기준--baseline)).

### 켜고 끄기

```bash
inspan config loop-mode status
inspan config loop-mode on --max-open 10 --destructive block
inspan config loop-mode off
inspan init --preset loop
```

`on`/`off`는 `/approval/deferReview`를 바꾸는 `update_config` 한 건을 compile·prepare해
`design/loop-mode.prepared.json`에 쓰고, 터미널에서 승인자 이름과 `yes <hash8>`을 받아 적용한다. 켜기·완화는
`destructive_change`라 매번 승인을 묻고, 터미널이 아니면 `NON_INTERACTIVE_APPROVAL`로 거부한다.

Core도 같은 가드를 둔다. 승인 정책을 약하게 바꾸는 Config 변경(`approval.terminal_settings`)에는
`approvalRequirement.humanTerminal`이 붙는다. 값은 `approval.deferReview`(켜기, `maxOpen` 올리기, `destructive` block→defer),
`approval.decider`(`ai`로), `approval.policy`(기본·층 모드 낮추기, `requiresExplicitApprovalFor`·`requiresExplicitApprovalForOperations`에서
항목 빼기)다. 이 요청은 어느 모드에서나 `required: true`이고(모든 층이 autonomous이고 명시 위험 목록이 비어도), `requiredBy`에
`human_terminal` 규칙이 든다. `standard`에서는 Apply가 `approvedVia: interactive_tty` 승인만 받는다(`APPROVAL_REQUIRED`).
`approve --non-interactive`와 GUI 승인은 대체하지 못한다. 유효한 범위가 이미 `all`이면 같은 Config 요청을 AI가 이유·근거와 함께
승인할 수 있다. 새로 설정하는 `all`은 그 요청 자체를 승인하지 못하며 변경 전 정책으로 판단한다.
새로 켜는 `on`은 `{maxOpen: 25, destructive: block}`에서 시작하고 준 옵션만 바꾼다.
`init --preset loop`은 greenfield 정책에 `deferReview: {maxOpen: 25, destructive: block}`, `keyScheme: hashed`,
`ai: {adapter: auto, writeWait: 15}`를 더한다(`--key-scheme`이 있으면 그것). 이것도 사람이 고르는 설정이라 터미널이 아니면
`NON_INTERACTIVE_APPROVAL`로 거부하고 아무것도 만들지 않는다. 앱이 Git 작업 트리 안이면 머지 게이트를 돌리는 CI 워크플로를
작업 트리 루트의 `.github/workflows/inspan-validate.yml`에 쓴다(있으면 그대로 둔다. 출력 `ci.status: written|exists|no_git`).

AI 결정 모드가 아닌 루프 모드에서 관찰 경로는 호출자의 `--reason`을 받지 않는다(`LOOP_REASON_REFUSED`). 설계만 바뀐 파일과 세션 밖 커밋이 바꾼
파일은 영향 검토나 통과 테스트 실행으로만 기록한다([세션 밖 커밋](artifacts.md#세션-밖-커밋)). AI 결정 모드에서는 AI 결정
(`--ai ai:<name> --reason … --evidence …`, [AI 결정](artifacts.md#ai-결정))도 받고, 그 결정은 `inspan decisions`에 kind `observation`으로 오른다.

### 한계

- design rollback은 코드 변경을 되돌리지 않는다.
- 나중 변경이 같은 레코드를 썼으면 rollback이 막힌다. 나중 변경부터 되돌려야 한다.
- AI가 승인 없이 적용한 rollback도 승인이 필요한 요청이면 다시 미뤄진다.
- `deferred` 값을 모르는 이전 빌드는 이 이력을 읽지 못한다.

## AI 결정 모드

정책이 요구하는 결정을 AI나 오케스트레이터가 이유·근거와 함께 내리게 하는 설정이다.
Config 선택 필드는 `approval.decider`(`person` | `ai`, 기본 `person`)와 `approval.aiScope`(`standard` | `all`, 기본 `standard`)다.
승인이 필요한지와 누가 승인할 수 있는지는 별개다. `all`도 승인 기록을 생략하지 않는다.

| AI 범위 | 위임되는 결정 | 남는 경계 |
| --- | --- | --- |
| `standard` | 일반 정책 검토, 충돌·허용된 질문, 사후 검토 등 | 중요 값, Config, repair, 영구 소거, 사람 소유 질문, 골격, 마지막 verifies 제거 등 보호된 결정은 사람 |
| `all` | `standard`에 더해 보호된 승인, ledger 제외, migration 감사 | 명시적 거절, 불완전한 분류, 증거·참조·해시·스키마·복구 무결성 검사, 실제 사람 확인 기록 |

### 켜는 사람과 가드

```bash
inspan config ai-decides status
inspan config ai-decides on
inspan config ai-decides on --scope all
inspan config ai-decides off
```

- `on`/`off`는 loop 모드와 같은 흐름이다. `/approval/decider`와 명시한 `/approval/aiScope`를 바꾸는 `update_config` 한 건을
  `design/ai-decides[-N].prepared.json`에 준비하고, 터미널에서 승인자 이름과 `yes <hash8>`을 받아
  `.approval.json`(`approvedVia: interactive_tty`)을 쓴 뒤 적용한다. 켤 때 stderr에 경고를 낸다.
  터미널이 아니면 `NON_INTERACTIVE_APPROVAL`이고, `--non-interactive`는 없다. AI는 이 명령을 실행하지 않는다.
- `--scope`를 생략하면 저장된 범위를 유지하며, 필드가 없으면 `standard`다. 생략으로 전체 위임을 켜지 않는다.
- decider를 `ai`로 바꾸거나 범위를 `all`로 넓히는 것은 승인 약화다. 변경 전 정책이 사람 또는 `standard`이면
  사람의 터미널 승인(`interactive_tty`)이 필요하며, `--non-interactive`·GUI·새 범위의 AI 승인으로 대신하지 못한다.
  이미 유효한 `all`에서 요청한 후속 Config 변경은 이전 전체 범위로 승인할 수 있다.
- Core는 config.json이 저널 헤드와 같을 때만 `decider: ai`를 인정한다(`ai_decisions.effective_decider`).
  config.json을 직접 고쳐서는 모드나 전체 범위가 켜지지 않는다. Apply·compile·사후 검토·open-items·피드가 모두 유효한 값을 읽는다.
- `status`는 `{kind: ai_decides, decider, effective, scope, effectiveScope, decidable, notDecidable, unacknowledged}`다.
  `scope`는 설정값, `effectiveScope`는 저널로 신뢰한 실제 범위다. `all`의 준비 `aiDecision`, 승인 기록과 피드 항목에 `scope: all`이 남는다.
- `--scope`는 `config ai-decides on`에만 쓴다. `off`는 약화가 아니며 저장된 `aiScope`도 제거한다. 이미 기록된 AI 결정은 피드에 남는다.
- 한계: 이 가드는 무인 기록을 막는 장치이고 증명은 아니다. 손으로 쓴 승인 파일은 `approvedVia: interactive_tty`를 주장할 수 있다
  (repair의 같은 한계, [apply-engine](apply-engine.md)). 모드가 켜진 뒤 AI가 `approve --by <사람 이름> --non-interactive`로
  승인하면 기록은 사람 이름이다. 그래서 decider가 `ai`일 때 `non_interactive` 승인도 피드에 `kind: approval`(`approvedVia:
  non_interactive`)로 올린다. 사람이 터미널(`interactive_tty`)이나 GUI에서 한 승인은 올리지 않는다.

### 결정할 수 있는 것

승인이 필요한 요청(미루지 않은 `deferral.blocked` 포함)에 `approvalRequirement.aiDecision`
(`{decidable, rules, notDecidable}`)이 붙는다. decider가 `person`이면 붙지 않아 requestHash가 바뀌지 않는다.

아래는 `standard`의 분류다. `all`은 보호된 승인을 위임하지만 `incomplete_classification` 같은 무결성 차단을 해제하지 않는다.

| AI가 결정 | 사람이 결정(`notDecidable`) |
| --- | --- |
| `strict_mode`, `operation_review`(일치한 유형), `destructive_change`, `weakens_rule`, `restructuring`, `queue_full`, 모든 `balanced_review` 이유 | `config_change`(모든 Config 연산), `repair`·`always_explicit`, `external_deploy`, `schema_migration`, `important_change`(중요 값을 깨는 모든 변경), `incomplete_classification`(분류가 불완전한 `operation_review`), `erasure`(모든 `prepared_erasure`) |
| 사후 검토 수락, 열린 충돌, 장부 질문, strict 층의 영향 판단과 제안 Edge | Core 밖 편집(`edits`)의 repair |

### 결정과 기록

| 대상 | 명령 | 기록 |
| --- | --- | --- |
| 승인 | `inspan approve PREPARED --ai ai:NAME --reason TEXT --evidence REF DESC --out FILE`, 또는 `inspan change PROPOSAL --ai-decide ai:NAME --reason TEXT --evidence REF DESC` | 승인 파일과 ChangeSet `approval`(`approvedVia: ai_decision`, `reason`, `evidence`) |
| 사후 검토 | `inspan change-review accept CHG --ai ai:NAME --reason TEXT --evidence REF DESC` | change-review 기록(`reviewedVia: ai_decision`, `evidence`) |
| 충돌·장부 질문 | Proposal `aiDecisions`. decider `ai`에서는 Proposal이 해결하는 모든 충돌(open→resolved, 새로 resolved로 쓴 항목, `decidedBy`를 바꾼 항목)이 `resolution.decidedBy: ai:<이름>`과 `aiDecisions` 항목을 가져야 한다(사람이 내린 결정을 AI가 옮길 때도 이유에 그렇게 적는다). 없으면 `AI_DECISION_UNRECORDED` | ChangeSet `aiDecisions` |
| strict 층 영향 판단 | `impact-review record --actor ai:NAME --actor-kind agent` | 영향 검토 기록 |
| 제안 Edge | `update_edge` Proposal을 `change --ai-decide`로 적용 | ChangeSet `approval` |

- AI 행위자는 `ai:<이름>`이다. `--ai`·`--ai-decide`·영향 검토의 에이전트 `--actor`는 이름만 받아도(`claude`) `ai:<이름>`으로
  맞추고(`ai_decisions.normalize_actor`), 공백·괄호가 든 문구(`Claude (AI decision mode)`)는 `INVALID_INPUT`이다. 사람의 `--by`는
  맞추지 않고 `ai:` 이름을 거부한다.
- Apply의 `approval_for`는 `approvedBy`가 `ai:`로 시작하는데 `approvedVia`가 `ai_decision`이 아닌 기록(`approvedVia` 없음 포함)을
  요청과 상관없이 `APPROVAL_REQUIRED`로 거부한다. AI 행위자의 승인은 언제나 AI 결정으로만 들어온다.
- Apply의 `approval_for`는 재구성한 요청의 `aiDecision`만 본다. 없으면 `AI_DECIDES_OFF`, `decidable: false`이면
  `AI_NOT_DECIDABLE`이다. repair와 `humanTerminal`도 변경 전 유효한 범위를 검사한다.
- `approve --ai`는 `--by`·`--non-interactive`와 함께 쓸 수 없고, 프로젝트를 읽지 않고 준비 파일의 `aiDecision`을 먼저 본다(종료 2).
- `change --ai-decide`: 승인이 필요하고 결정할 수 있으면 승인 파일을 쓰고 적용한다. 결과에 `approval {status: approved,
  approvedVia: ai_decision}`과 `aiDecision {decisionId: "<chg>#approval"}`이 붙고 종료 0이다. 이때 `--reason`은 결정의 이유다.
  첫 호출에 주면 된다(앞선 실행·`--replace` 불필요). 결정할 수 없으면 플래그 없이와 같이 멈추고, 승인이 필요 없으면 결정을 기록하지 않는다.
- 플래그 없이 decider `ai`에서 멈추면(종료 4) `aiDecidable`, `notDecidable`, `blockedOn`(`ai_decision` 또는 `human_approval`),
  `nextArgv`(결정할 수 있으면 `--ai-decide ai:<name> --reason … --evidence …`를 넣은 `change`)와 `decideLine`(그 셸 한 줄)이 붙고,
  텍스트 출력은 AI가 결정해 실행할 그 줄을 먼저, 사람에게 넘길 줄을 그 뒤에 보인다. decider `person`에서는
  `blockedOn: ["human_approval"]`만 더해진다. `standard`에서 중요 값을 깨는 요청은 decider와 상관없이 `importantChanges`와 `personArgv`(사람 줄)가 붙고
  `blockedOn`은 `human_approval`이며, `nextSteps`가 사람 줄과 apply 줄이다. 텍스트는 "This changes a value marked important (KEY PATH: old
  -> new (removed; "why")): only the person decides it: ask them in the conversation …; never record it on your own; …" 다음에 그 두 줄과
  사람의 터미널 줄(`apply --approve`)만 보인다.
- `finish` 첫 호출의 `--ai`·`--reason`·`--evidence`는 연결 Proposal이 있으면 그 결정이다: 결정할 수 있는 연결 요청을 그 호출에서 승인·적용하고
  관찰까지 간다(본문도 바뀐 테스트 이름 바꾸기는 Core가 근거에 한 항목으로 더한다). AI가 본 요청만 결정한다: 멈춘 적 없는 초안의 본문도 바뀐
  테스트 이름 바꾸기와, 앞선 멈춤 뒤 달라진 초안은 결정하지 않고 종료 4로 멈춘다. `--bind`가 있으면 연결 Proposal이 없어도 같은 낱말은
  연결의 결정일 뿐 파일 관찰을 인정하지 않는다. 연결이 없는 호출의 `--ai`도 앞선 출력이 보인 바깥 커밋·설계만 바뀐 파일만 인정한다
  ([finish](cli.md#구현-마무리-finish)).
  `finish`의 연결 Proposal과 Edge 결정(`waitingOnPerson` 항목)은 결정할 수 있는 요청에 `decideArgv`(AI 결정 단어를 더한 같은 `finish` 호출)를
  싣는다. `fix`의 연결 Proposal과 `CHANGESET_PENDING_APPROVAL` 오류(`owner: ai`)는 `decideArgv`(`approve --ai`)와 `applyArgv`(그 승인 파일로
  `apply`)를 싣고, `fix`는 `decideArgv` 뒤 같은 명령을 다시 실행하면 그 승인 파일로 같은 연결 요청을 적용한다(`finish`도 그 승인 파일을 적용한다).
  `finish`·`fix`의 `blockedOn`은 그때 `approval` 대신 `ai_decision`이다([CLI](cli.md#구현-마무리-finish)).
- 영향 검토: decider `ai`에서 에이전트(`--actor-kind agent`, 또는 `ai:`로 시작하는 `--actor`)의 기록은 `ai:<이름>`으로 남아
  `inspan decisions`에 오른다([영향 검토](impact-review.md)).

### 통지와 뒤집기

- `inspan decisions`([이력](history.md#ai-결정-피드))가 모든 AI 결정을 이유·증거·뒤집는 명령(`overrideArgv`)과 함께 보여 준다.
- `inspan open-items`의 `decisions`는 읽지 않은 AI 활동 통지다. 원본 담당 `human`은 확인 주체를 뜻하며 처리할 작업 수 `activity`에는 포함하지 않는다.
  `notifications`는 일반 기록과 주의 기록을 나눠 요약한다([open-items](open-items.md#ai-결정-모드)).
  사람은 선택적으로 `inspan decisions ack --through ID --by NAME`으로 읽음 기록을 남긴다. 읽지 않은 일반 통지는 loop·merge 완료를 막지 않는다.
  decider가 `ai`인 동안 확인은 터미널에서만 받는다(`--non-interactive`는 `INVALID_ACK`). AI의 셸이 사람 이름으로 통지를 비우지
  못하게 하는 장치다. 손으로 쓴 확인 파일은 막지 못한다.
- 피드는 Core가 결정을 커밋·기록한 순서다. ChangeSet의 승인과 `aiDecisions`는 커밋한 저널의 시각(`decidedAt`)에 놓인다.
  승인 파일의 `approvedAt`은 `approvedAt` 필드로만 남아, 일찍 만든 승인 파일이 확인 표시 뒤에 숨지 않는다.
- 사람은 rollback이나 새 영향 검토로 결정을 뒤집는다. 뒤집힌 결정은 피드에서 `reverted`·`superseded`가 된다.

## 질문·골격·보류·이관의 승인

`node.hold`는 연산 분류이고 `draft_hold`는 balanced 검토 사유다. 보류는 별도의 승인 우회 경로가 없다.
`standard`에서 `owner: human` 질문·골격 변경·migration 설정·draft 기한 완화·`last_verifies`는 보호된 사람 승인 조건을 따른다.
`all`에서는 근거를 기록한 AI 결정이 가능하되 사후 검토로 명시 승인을 대신하지 않는다. `resolves_question`은 명시적 위험 목록의 적용을 받는다.
[정확한 조건과 예](scan-workflow.md)를 참고한다.
