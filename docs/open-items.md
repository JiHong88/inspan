# 남은 일 목록(open-items)과 CI 게이트

`inspan open-items`는 변경을 적용한 뒤 프로젝트 전체에 아직 남은 일과 읽지 않은 AI 활동을 구분해 보인다. 범주별 항목마다
다음에 실행할 정확한 명령(`next`)을 싣는다. 판정은 각 규칙을 가진 Core 함수(장부 질문 읽기, 영향 처리, Artifact 관찰, 구현 확인, 코드 연결 판정, 테스트 실행 기록 읽기, 충돌 기록 읽기)가
하고 이 명령은 그 결과를 모을 뿐 다시 판정하지 않는다. 읽기 전용 보고서이며 `--fail-on`을 주면 CI 게이트가 된다.

## 사용 흐름

```bash
inspan open-items
inspan open-items --format json
inspan open-items --fail-on any
inspan open-items --fail-on unreviewed,stale --fail-on edges --format json
inspan open-items --base main --fail-on implementation
inspan open-items --fail-on loop
inspan open-items --fail-on merge --no-ledger
inspan open-items --changed-file src/app.py --changed-file tests/test_app.py
inspan open-items --since chg_REPLACE_WITH_ACTUAL_ID
inspan open-items --owner ai --fail-on any --format json
inspan open-items --owner ai --fail-on any --baseline design/open-items-start.json --format json
inspan open-items --category code --details
inspan open-items --summary
inspan open-items --ledger design/ledger-3.json --index design/index.json
inspan open-items --ledger work/b2-harness/ledger-4.json --ledger work/s1-inbound/ledger-2.json
inspan open-items --ledger work
inspan open-items --no-ledger --fail-on any
```

프로젝트 밖에서는 `--project /path/to/project`를 지정한다. 그러면 출력하는 모든 `next` 명령에 같은 `--project`가 붙어
같은 폴더에서 그대로 실행된다. 변경을 끝냈다고 말하기 전에 이 명령을 실행하고, 남은 항목을 처리하거나 남겨 두는
이유를 사용자에게 말한다.

## 범주

| 범주 | 항목 | 항목의 `next` |
| --- | --- | --- |
| `important` | 요청이 중요 값(`x-important`)을 바꾸라고 했지만 세션이나 AI가 유지해 사람의 결정을 기다리는 것(값마다 하나, [유지 기록](#유지한-중요-값important)). 없으면 `off` | `inspan important keep <key> --path <path> --by <name> --reason <their words>`(사람이 유지를 말했을 때 그 이름과 말로) |
| `questions` | 취소되지 않은 장부 질문과 live Node의 차단 `x-inferred` 질문. 장부가 없어도 모델 질문은 읽는다 | 모델 질문·carried는 `answers`; 적용 전·stale 장부 질문은 `answerVia: relink` |
| `estimates` | live Node의 비차단 열린 `x-inferred` 질문. `owner: human`은 `standard`에서 사람 몫이고, 유효한 `all`에서는 AI 결정 가능 | `answerTemplate`를 채워 `inspan answers` |
| `unreviewed` | 완료 ChangeSet의 영향 후보 중 처리 기록이 없는 것(`impact-review show`의 `state: unreviewed`) | `inspan impact-review prepare <chg> <node> --out review-<chg>-<node>.json` |
| `stale` | 처리 기록이 현재 기준과 맞지 않는 영향 후보: `state: stale`이거나, 파일 범위를 둔 검토의 `implementationFreshness`가 `stale` | 같은 `prepare`이고 파일은 `review-<chg>-<node>-after-<latestRecordId>.json`. 마지막 검토가 파일 범위를 두었으면 `--track-artifacts`를 붙인다 |
| `code` | 마지막 관찰이 `current`가 아닌 등록 파일: `unobserved`·`changed`·`missing`·`unreadable`·`unreadable_history` | `unobserved`·`changed`는 `inspan artifact-observation record <aid>`. 설계만 바뀐 `changed`는 그 뒤에 `--reason '<what you inspected>'`가 붙는다. 그 밖은 `inspan artifact-observation show <aid>`(`missing`은 옮긴 파일이면 `update_artifact`의 `/path`, 없앤 파일이면 `delete_artifact`로 푼다) |
| `lag` | 설계 지연: Node가 적은 식별자 중 anchor 커밋의 코드에는 있었고 지금 live 코드에는 없는 것(Node마다 항목 하나, [설계 지연](#설계-지연lag)). Git이 없거나 등록 폴더가 없으면 `off` | `inspan get <key>`. 푸는 방법은 그 Node를 Proposal로 고치거나 `content.x-notInCode`에 `{term, why}`를 Proposal로 더하는 것이다 |
| `docs` | View의 렌더링이 아닌 [생성 문서](#생성-문서docs): `invalid`·`orphan`·`missing`·`unrecorded`·`stale`·`unwritten`·`edited`. 표지 Artifact가 없으면 `off` | `inspan render --doc PATH`. `edited`는 결정자의 acknowledgement 낱말이 붙고 `diff`(`git diff -- PATH`)가 함께 나온다. `invalid`·`orphan`은 `inspan artifact <aid>` |
| `implementation` | 최근 완료 ChangeSet의 구현 확인(`implementation-check`)이 `incomplete`인 까닭: 바뀐 파일 자체의 오류는 파일마다 항목 하나, 그 밖의 오류가 있는 ChangeSet은 ChangeSet마다 항목 하나 | 관찰이 낡은 파일은 `code` 항목과 같은 명령, 그 밖은 `inspan implementation-check <chg>`와 이번 실행의 바뀐 파일 옵션 |
| `coverage` | managed 프로젝트(config `implementation.managed`)의 현재 상태: 등록되지 않은 코드 파일, 등록됐지만 binding이 없는 코드 파일, confirmed 코드 연결(`implements`·`follows`)이 없는 Node, confirmed 테스트 연결이 없는 L6 Node. 키가 없으면 `off`(항목 없음) | 미등록 파일은 구현 층 Node를 바꾼 최신 완료 ChangeSet의 `inspan implementation-check <chg> --suggest-out design/bind-<chg8>-<n>.proposal.json`(그런 ChangeSet이 없으면 `inspan drift --suggest-out design/register-<n>.proposal.json`), binding 없는 등록 파일은 `inspan artifact <aid>`, Node는 그 Node를 마지막으로 바꾼 ChangeSet의 같은 `implementation-check … --suggest-out` 명령(연결 초안을 그 파일에 쓴다) |
| `tests` | 읽을 수 있는 테스트 실행 기록이 가리키는 살아 있는 Node 중 가장 최근 실행(`finishedAt`·`recordedAt`·ID 순)이 통과하지 못한 것. 실행 기록이 하나도 없으면 `off` | `inspan context <key>` |
| `rules` | 규칙 Node의 `content.checks`([규칙 검사](code-linking.md#규칙-검사contentchecks))가 범위 안 등록 파일에서 찾은 hit 중 confirmed `deviates`가 known으로 만들지 않은 것(규칙·check·파일마다 항목 하나). check가 하나도 없으면 `off` | `inspan rules --check <rule key> --path <file>`. 범주의 `next`는 suggested `deviates` 초안 명령 `inspan rules --check --suggest-out design/rule-checks.proposal.json` |
| `unguarded` | deprecated가 아닌 L0·L1 규칙 Node(type이 `approval.RULE_TYPES`) 중 `content.checks` 항목도, 어느 Artifact의 confirmed `verifies` binding도 없는 것. 없으면 `off` | `inspan get <key>` |
| `scan` | 미충족·초과 slot, 미정리 slot, 덮이지 않은 폴더, 미완료·미연결 batch, 장부 분기·전달되지 않은 AI 판단 | 행의 batch·slot 작업 명령 |
| `conflicts` | deprecated가 아닌 Node의 [충돌 기록](content-schemas.md#충돌-기록-x-conflicts) 중 `open`인 항목과 읽을 수 없는(`malformed`) 항목 | `open`은 `inspan get <key>`, `malformed`는 `inspan content-schemas --node <key>` |
| `drafts` | 모든 live draft의 나이와 fresh·due·estimate·held 등 정리 상태. 이력이 없으면 나이를 확정할 수 없는 due | `settle` 입력으로 `inspan answers` |
| `edges` | suggested Edge | `inspan edge <id>`. 확정·거절은 `update_edge` Proposal이나 GUI 검토 탭에서 한다 |
| `deferred` | `approval.deferReview`로 승인 없이 적용돼 사후 검토를 기다리는 ChangeSet(`open`). 설정이 없고 열린 항목도 없으면 `off` | `inspan change-review show <chg>`. 기본은 사람이 수락·rollback을 판단하고, AI 결정 모드의 수락은 AI 이름·이유·근거를 기록한다 |
| `pending` | `<app>/design`과 그 바로 아래 폴더에 남은 prepared 요청 중 아무도 적용하지 않은 것(`change` 종료 4가 남긴 `NAME.prepared.json` 등). 없으면 `off` | 승인을 기다리면 `inspan apply <prepared> --approve --approval <NAME.approval.json>`(사람이 실행), 승인이 이미 있으면 `inspan apply <prepared> --approval <approval>`, 승인이 필요 없으면 `inspan apply <prepared>`, `stale`이면 `inspan change <Proposal> --replace`, `superseded`면 `inspan log --entity E --target ID` |
| `edits` | Core 밖에서 직접 고친 유효한 모델 파일(Node·Edge·View·Artifact·config.json. 마지막 저널 쓰기와 바이트가 다름)과 Core 밖에서 지운 Node·Edge·View·Artifact 파일(저널 머리가 쓴 파일이 없음). 없으면 `off` | 고친 파일은 `inspan repair <path>`(복원) 또는 `inspan repair --draft-out FILE <path>`(편집 유지). 사람이 고른다. 지운 파일은 `inspan diff <chg> --entity E --target ID`(마지막 저널 쓰기의 바이트). 사람이 파일을 되돌리고, 지울 생각이면 Core로 지운다 |
| `decisions` | [AI 결정 모드](#ai-결정-모드)에서 AI가 내린 결정 중 사람이 아직 확인하지 않은 것(`inspan decisions`). decider가 `person`이고 남은 것이 없으면 `off` | `inspan decisions ack --through <decisionId> --by '<your name>'`(사람이 실행) |
| `migration` | 승인된 이관 설정의 임계값·감사·레거시 설계 지연. 설정이 없으면 off | 모델 보강 또는 사람의 `audit` 명령 |

### 누가 하는가(`owner`)

항목마다 `owner`(`human`·`ai`)가 붙는다(`open_items.owner`). 범주와 항목의 상태, 승인 모드만으로 정하고 새로 판정하지 않는다.
판단이 필요한 항목(`unreviewed`, `stale` 중 `state`가 `unreviewed`·`stale`인 것, `edges`, `lag`)은 그 Node 층의 승인 모드를 따른다.
모드는 Apply와 같은 규칙이다: 층마다 `approval.layerModes`, 없으면 `defaultMode`이고, Edge는 두 끝 Node 중 엄격한 쪽,
Node가 없으면 `defaultMode`다. 이런 항목에는 `approvalMode`와 `askWhenUnclear`도 붙는다.

| 항목 | `approvalMode` | `owner` | `askWhenUnclear` | 하는 일 |
| --- | --- | --- | --- | --- |
| 판단이 필요한 항목 | `strict` | `human`(내가 할 일) | `false` | 사람이 판단한다. AI는 항목의 `record`(없으면 `next`) 줄과 함께 넘긴다 |
| 판단이 필요한 항목 | `balanced` | `ai` | `true` | AI가 판단해 기록한다. 판단이 애매하면 기록하기 전에 사람에게 묻는다 |
| 판단이 필요한 항목 | `autonomous` | `ai` | `false` | AI가 판단해 기록한다 |
| `conflicts`의 `open` 항목 | 없음 | `human`(모든 승인 모드) | 없음 | 사람이 어느 해석이 맞는지 정한다. AI는 결정을 `resolve` 변경으로 기록한다 |
| `questions`의 `open`·`carried` 항목 | 없음 | `human`(모든 승인 모드) | 없음 | 사람이 답한다. 설계가 바뀌면 AI가 답을 Proposal에 넣고, 질문을 뺀 Proposal 파일로 batch를 다시 연결한다 |
| `deferred` | 없음 | `human`(모든 승인 모드) | 없음 | 사람이 수락하거나 rollback을 승인한다. AI는 ID와 이유를 보고만 한다 |
| `edits` | 없음 | `human`(모든 승인 모드) | 없음 | 사람이 복원할지 편집을 남길지 고른다. AI는 경로를 보고만 한다 |
| `pending`의 `approval_required` | 없음 | `human` | 없음 | 사람이 자기 터미널에서 승인해 적용한다(또는 `inspan gui`). AI는 그 줄을 넘긴다 |
| `pending`의 `approved`·`not_applied` | 없음 | `ai` | 없음 | AI가 `next`로 적용한다 |
| `pending`의 `stale`·`superseded` | 없음 | `ai` | 없음 | `stale`은 AI가 Proposal의 `expectedRevision`을 맞춘 뒤 `next`로 다시 준비한다(기다리던 결정은 다시 묻는다). `superseded`는 적용할 것이 없다: 보고하고 prepared 파일을 `design/` 밖으로 옮긴다 |
| `questions`의 `stale` 항목 | 없음 | `ai` | 없음 | 이미 답한 차단 질문의 사본이다. 답을 반영한 Proposal 파일로 batch를 다시 연결한다 |
| `stale` 중 `state`가 `current`(파일 범위만 낡음)·`unreadable`인 것, `code`, `implementation`, `coverage`, `rules`, `conflicts`의 `malformed` 항목 | 없음 | `ai` | 없음 | 파일을 다시 관찰하거나 확인을 다시 돌리고, 기록 초안이나 등록·연결 Proposal을 준비한다 |
| `tests` | 없음 | `ai` | 없음 | 코드나 테스트를 고치고 다시 돌려 통과한 실행을 기록한다 |
| `docs`의 `edited` | 없음 | `human`(AI 결정 모드면 `ai`) | 없음 | 손편집은 편집한 사람의 의도일 수 있다. 결정한 내용을 Node Proposal로 옮길지, 이유를 남기고 버릴지 사람이 정한다 |
| `docs`의 나머지 | 없음 | `ai` | 없음 | `render --doc`으로 다시 쓴다. `invalid`·`orphan`은 Artifact나 View를 고치는 Proposal을 준비한다 |
| `unguarded` | 없음 | `ai` | 없음 | `content.checks`를 더하는 `update_node` Proposal을 준비하거나, 테스트 코드를 쓰고 confirmed `verifies`로 잇는다 |
| `scan` | 미충족·초과 slot, 미정리 slot, 덮이지 않은 폴더, 미완료·미연결 batch, 장부 분기·전달되지 않은 AI 판단 | 행의 batch·slot 작업 명령 |

AI 몫이라도 모델을 바꾸는 Proposal의 승인과 적용은 승인 정책을 따른다. `--fail-on`은 `approvalMode`·`askWhenUnclear`를 읽지 않고,
`--owner`를 함께 줄 때만 `owner`를 읽는다(그 owner의 항목만 센다).

**완료 ChangeSet**은 committed이고 되돌려지지 않은 ChangeSet이다. 되돌림은 장부와 같은 규칙(`ledger.reverted_change_sets`)으로
정한다: 살아 있는 ChangeSet이 `reverts`로 가리키고 그 되돌림 자체가 되돌려지지 않았으면 되돌려진 것이다. 되돌림을 다시
되돌리면 처음 ChangeSet이 다시 완료 ChangeSet이 된다. 계획만 있거나 실패 후 복원된 시도는 들지 않는다.

### 장부 질문(`questions`)

Modeling이 Proposal에 남긴 질문은 `bulk link --proposal-file`이 장부의 batch에 복사한다([대량 입력](bulk-input.md)).
이 범주는 그 사본을 읽는다(`ledger_sources.open_questions`). 장부는 `--ledger`(와 `--index`)로 주거나, 주지 않으면
`inspan gui`처럼 `<app>/design/`과 그 아래 폴더(3단계, 32개까지), `<app>/`, 현재 폴더에서 찾는다(`ledger_find.resolve_ledger`).
`--ledger`만 주면 색인은 장부 폴더, 그 옆 폴더(부모의 하위 폴더, 32개까지), `<app>/design/`과 그 아래, `<app>/`, 현재 폴더
순서로 찾는다(`ledger_find.find_index`, 폴더마다 JSON 200개까지): 장부의 `indexHash`가 맞는 `section_index`가 먼저고, 없으면
`indexContentHash`(같은 파일·구역을 다른 폴더에서 읽은 색인)가 맞는 것이다. 어디에도 없을 때만 `NO_INDEX`다. `--no-ledger`는 찾지 않는다.

`--ledger`는 여러 번 줄 수 있고 폴더도 받는다. 폴더는 그 폴더와 바로 아래 폴더들의 장부 가운데 다른 장부가 이어받지 않은
마지막 판들(`previousHash`·`mergedHashes`, `ledger_find.ledgers_in`)이다. 프로젝트는 따지지 않는다. 장부가 둘 이상이면 각각을 위처럼 읽고
질문을 한 목록으로 합친다(`ledger_sources.merge_questions`): 같은 batch·질문 ID는 한 행이고, revision이 가장 높은 장부의 행을 쓴다
(같으면 먼저 준 것). 그보다 revision이 높은 장부가 같은 batch(같은 `batchId`·`sectionIds`)를 그 질문 없이 가지면(다시 연결했거나 취소)
행을 빼고 `superseded`에 적는다. `--index`를 주면 모든 장부에 쓴다.

| 장부 | `status` | 수 |
| --- | --- | --- |
| 없음, 또는 `--no-ledger` | `off`(항목 없음, 텍스트에서 뺀다) | 0 |
| 찾았거나 주었고 읽음 | `checked`(`ledger`, `index`, `revision`, `byState`) | 항목 수 |
| 장부 여럿을 합침 | `checked`(`ledger`·`index`·`revision`은 `null`, `byState`, `ledgers` `[{ledger, index, revision, questions}]`, 읽지 못한 장부 `unread` `[{ledger, status, reason, message}]`, `superseded` `[{questionId, batchId, ledger}]`) | 합친 항목 수 |
| 장부 여럿을 하나도 읽지 못함 | `not_checked`(첫 장부의 `reason`, 모든 `message`를 이은 `message`, `ledgers`) | `null` |
| 최신 장부가 둘 이상(`LEDGER_AMBIGUOUS`. `message`는 마지막 판마다의 `--ledger`로 질문을 합치는 옵션도 적는다), 폴더의 JSON이나 `<app>/design/` 아래 폴더가 너무 많음(`LEDGER_TRUNCATED`), 맞는 색인 없음(`NO_INDEX`), 읽을 수 없음(`LEDGER_UNREADABLE`) | `not_checked`(`reason`, 넘길 옵션을 적은 `message`) | `null` |

항목 필드: `questionId`, `batchId`, `proposalId`, `changeSetId`, `batchState`, `state`, `blocking`, `text`, `sectionIds`(질문 글에 적힌 구역 ID),
`paths`(그 구역들, 없으면 batch 구역의 문서. 3개까지), `relatedNodeIds`, `ledger`(그 행의 장부), `next`. 합친 목록이면 `index`, `revision`과
`ledgers`(그 질문을 가진 장부들)도 붙고, `next`는 그 행의 장부를 쓴다. `state`는 batch 상태로만 정한다(`ledger_sources.question_state`,
GUI도 같은 규칙):

| `state` | 뜻 |
| --- | --- |
| `open` | batch가 아직 적용되지 않음(연결 전, 적용 전, 되돌림, 살아 있지 않은 ChangeSet) |
| `carried` | 적용됐고 아무것도 막지 않은 질문. 답은 아직 기록되지 않았다 |
| `stale` | 적용됐는데 차단 질문이 남은 사본. compile은 차단 질문을 거부하므로 답하기 전 사본이다 |

취소된(`withdrawn`) batch의 질문은 빠진다. 장부는 답을 기록하지 않으므로, 질문을 뺀 Proposal 파일로 batch를 다시 연결해야 목록에서 빠진다.
루프 게이트(`loop`, `MANAGED_GATE`)는 이 범주를 고르지 않는다. 머지 게이트(`merge`), `--fail-on questions`, `any`가 고른다. 충돌 항목에 접힌 질문(`inConflicts`)도 답하기 전이라 이 게이트를 실패시킨다. `inConflicts`의 각 항목에도 `owner`와 `itemKey`가 붙는다.
owner는 접힌 충돌과 같다: decider `person`에서는 `human`, [AI 결정 모드](#ai-결정-모드)에서는 `ai`(`aiDecision: true`, `decideVia: proposal_ai_decisions`).
`--owner`를 준 게이트는 그 owner의 항목만 센다.

### 영향 후보(`unreviewed`, `stale`)

후보는 ChangeSet 기록의 `impacts`, 곧 Apply 당시의 실제 결과다. 오늘의 그래프로 다시 만들지 않는다. `impacts`가 없는
ChangeSet(되돌림 ChangeSet 포함)은 남길 것이 없다. 상태는 `inspan impact-review show <chg>`와 같은 함수
(`impact_review.ReviewStatus`)가 정하며, 의존 문맥 색인을 ChangeSet마다가 아니라 한 번 만든다.
`state: current`이고 `implementationFreshness`가 `stale`이 아니면 남은 일이 아니다. **current는 기록 이후 설계 기준이
같다는 뜻이며 검증 통과가 아니다**([영향 처리 계약](impact-review.md)). 그래서 `state: current`인데 파일 범위가
`stale`인 후보도 `stale` 항목이다(`state`는 `current` 그대로, `implementationStaleReasons`에 `<aid>:changed` 등).

- 완전 삭제가 처리 기록을 지운 후보(`erased_evidence`)는 나열하지 않고 `scope.erasedEvidence`로 센다.
- 같은 Node의 더 새 처리 기록(다른 ChangeSet의 후보로 나중에 기록된 것)이 유지되면(`state: current`, 파일 범위가 `stale`이 아님) 그 Node의
  오래된 `stale` 기록은 대체된 것으로 보고 나열하지 않는다: Node의 가장 새 판단이 살아 있는 판단이다. 그 수는 `scope.supersededReviews`다.
  등록 파일이 바뀐 기록(`implementationFreshness: stale`)은 파일을 추적한 더 새 기록(`implementationFreshness: current`)만 대체한다.
  `--track-artifacts` 없이 남긴 더 새 기록은 그 파일을 본 적이 없으므로 그 행은 남는다.
  기록은 지우지 않으므로 `inspan impact-review show <chg>`는 그대로 `stale`을 보인다. 처리 기록이 없는 `unreviewed` 후보는 대체되지 않는다.
- ChangeSet 하나의 저널이나 처리 기록 이력을 읽을 수 없으면 명령을 멈추지 않는다. 그 ChangeSet은 `stale` 항목 하나
  (`state: unreadable`, `nodeId: null`, CLI와 같은 `error`)가 되고 `next`는 `inspan impact-review show <chg>`다. 나머지는 그대로 나열한다.
- 항목 필드: `changeSetId`, `occurredAt`, `nodeId`, `key`(Node가 없으면 null), `nodeExists`, `state`, `staleReasons`,
  `implementationFreshness`, `implementationStaleReasons`, `disposition`, `latestRecordId`, `next`, `record`(Node가 있는 후보만),
  판단이 필요한 항목은 `approvalMode`, `askWhenUnclear`([누가 하는가](#누가-하는가owner)).
- `record`는 파일 없이 한 줄로 기록하는 명령이다: `inspan impact-review record --change-set <chg> --node <node> --disposition '<disposition>'
  --reason '<why>' --actor '<your name>' --actor-kind '<human|agent>' --evidence '<what you checked>' '<what it showed>'`(`stale`의
  파일 범위 검토는 `--track-artifacts`도). 자리표시를 그대로 두면 기록을 거부한다(`INVALID_INPUT`, `--disposition`·`--actor-kind`는 선택지 오류).

### 등록 파일(`code`)

`drift`·`artifact-observation show`와 같은 관찰 상태다(`artifact_observation.observation_status`). 설계 변경으로 바인딩한
Node가 바뀐 파일은 바이트가 같아도 `changed`(`design_context_changed`)다. 관찰 이력을 읽을 수 없는 파일은
`unreadable_history`이며 `staleReasons`에 오류 코드가 있다. 다시 관찰해서 풀리는 항목(`unobserved`·`changed`)이 하나라도
있으면 범주에 한꺼번에 처리하는 `next`가 붙는다:
`inspan artifact-observation record --state unobserved --state changed`.

**설계만 바뀐 파일**(`changed`이고 `staleReasons`에 `design_context_changed`가 있고 `file_changed`가 없음,
`artifact_observation.unedited_design_change`)의 기록은 `--reason`이나 `--impact-review`가 있어야 한다
([재관찰 계약](artifacts.md#설계만-바뀐-파일의-재관찰)). 그래서 그 항목의 `next`는
`inspan artifact-observation record <aid> --reason '<what you inspected>'`이고, 한꺼번에 처리하는 명령도 따로 둔다. 이런 파일이
있으면 나머지 파일의 명령은 `--state` 대신 Artifact ID를 경로 순서로 나열하고(나머지가 없으면 빠진다), 그 뒤에
`inspan artifact-observation record <aid…> --reason '<what you inspected>'`가 붙는다. 자리표시는 실행 전에 파일에서 확인한 내용으로 바꾸거나 `--reason` 대신 그 변경을 본 검토의
`--impact-review <ir_id>`를 준다. 자리표시 그대로면 기록을 거부한다(`INVALID_OBSERVATION`).
AI 결정 모드가 아닌 루프 모드에서는 `--reason` 대신 `--impact-review '<IR>'`가 붙는다. Core가 decider를 `ai`로 세면 AI 결정
`--ai 'ai:<name>' --reason '<what you compared>' --evidence '<commit>' '<what it showed>'`이 붙는다([AI 결정](artifacts.md#ai-결정)).
`implementation`의 관찰이 낡은 파일 항목도 같은 명령이다. 항목 필드: `artifactId`, `path`, `state`, `staleReasons`, `next`.

### 설계 지연(`lag`)

Node가 말하는 식별자를 코드가 버렸는데 Node는 그대로인 경우를 잡는다(`design_lag.vanished`, 읽기 전용). (Node, 용어)마다 다음이 모두 참이면 지연이다.

1. 용어가 Node의 어휘에 있다(`not_in_code.vocabulary`): title·summary·content 문자열의 식별자 모양 단어(UPPER_SNAKE, 네 글자 이상
   ALLCAPS, snake_case, camelCase. `table.column`은 두 부분 모두). 하이픈 참조(`RULE-C3`)와 경로 조각은 빼고, `x-*` 키는 읽지 않되
   `x-codeValues`의 값(코드 철자)은 넣는다.
2. live 코드에 없다. live 코드는 working tree의 tracked·untracked(무시되지 않은) 파일 중 등록 Artifact가 있거나 있었던 최상위 폴더
   (또는 루트 파일) 아래, scanner 역할이 `source`·`config`인 파일(또는 그 Artifact들의 확장자인 `asset`)이다. 있었던 폴더는 committed
   ChangeSet이 만들거나 옮긴 Artifact의 경로로 안다: Artifact를 지워도 그 폴더는 corpus에 남는다. 숨은 폴더, 서드파티 폴더, migration 폴더
   (`scanner.MIGRATION_FOLDERS`), 심볼릭 링크, 2 MB(`MAX_FILE_BYTES`) 넘는 파일은 빼고, 파일 전체를 문법에 맞춰 주석을 지운 뒤 읽는다
   (`strip_comments`: C 계열·JSON·Prisma는 `//`·`/* */`, CSS는 `/* */`, SQL은 `--`·`/* */`, Python·Ruby·TOML은 `#`, 셸·YAML·INI 계열은
   단어 앞의 `#`. 문자열 안의 표시는 주석이 아니고, 다른 문법의 파일은 그대로 읽는다). 테스트·문서·migration·주석은 용어를 살려 두지 않는다.
3. 같은 corpus 규칙으로 어떤 anchor 커밋에는 있었다. anchor는 committed ChangeSet마다 `committedAt` 직전 커밋과 HEAD이고, 모두 읽는다:
   지연은 ChangeSet이 쌓여도 사라지지 않는다. 최신 anchor부터 찾고, 그 뒤 anchor는 앞 anchor와 달라진 corpus 파일만 본다.
   코드에 한 번도 없던 이름(아직 만들지 않은 설계)은 뜨지 않는다.
4. Node의 `content.x-notInCode`에 그 용어의 올바른 항목이 없다([content-schemas](content-schemas.md#코드에-없는-용어-x-notincode)).

지우는 길은 셋뿐이다: Node를 고치는 Proposal(어휘에서 용어가 빠짐), live 코드에 용어가 다시 나타남, `x-notInCode` 항목을 쓰는
Proposal. 관찰 기록(`--reason`·`--ai`·`--impact-review`·`--test-run` 포함), binding, 테스트 실행, 영향 검토, Git link, `fix --why`는
읽지 않고, Artifact 삭제는 corpus를 줄이지 않는다. 용어별 항목이라 같은 Node의 다른 용어가 나중에 사라지면 다시 뜬다. deprecated Node는 보지 않는다.

항목 필드: `nodeId`, `key`, `layer`, `terms`(`[{term, lastSeenAnchor, lastSeenPaths}]`: 용어를 가진 가장 최근 anchor와 그 anchor에서 용어를
가진 경로 전부), `next`(`inspan get <key>`), `owner`(판단 항목이라 층의 승인 모드). 범주에 `anchors`(anchor 수)가 붙는다. 아무것도 인정하지 않는
저장된 `x-notInCode` 항목은 범주의 `malformed`(`{nodeId, key, index, problem}`)에 남고 항목이 아니다. Git worktree·Git·등록 폴더가 없으면
`off`(`reason`: `NOT_GIT_WORKTREE`·`GIT_UNAVAILABLE`·`NO_REGISTERED_FOLDERS`)다. Git 읽기가 시간을 넘기면 `not_checked`(`GIT_TIMEOUT`: 확인하지
못한 Node가 있으니 게이트는 `draft`), ChangeSet 직전 커밋이 없는 얕은 clone은 `not_checked`(`GIT_SHALLOW`: CI는 `fetch-depth: 0`), 그 밖의
Git 실패도 `not_checked`, 보고서의 `--no-drift`면 `not_checked`(`DISABLED`)다. 루프 게이트와 머지 게이트 모두 고르고, 접을 수 있는 범주(`FOLDABLE`, 층별)다.
기준선은 자동으로 만들지 않는다: 기존 지연이 있는 프로젝트는 `--fail-on loop`가 실패한다.

텍스트 줄: `DOM-015 n_dom_015 states APPROVED, CREATED; code had them at <anchor 12자>, live code does not`.

### 생성 문서(`docs`)

[생성 문서](view-renderer.md#생성-문서)(표지 `inspan:generated view=…`가 있는 Artifact)마다 `generated_docs.doc_state`로 판정하고 `current`가 아닌 것을
경로 순으로 낸다. 생성 문서마다 렌더링하므로 문서 수에 비례해 느려진다.

- 항목 필드: `path`, `artifactId`, `viewId`, `nodeIds`(View의 Node), `state`, `reason`(`invalid`·`orphan`), `sha256`·`diff`(`edited`), `next`.
- `next`: `edited`는 `inspan render --doc PATH`에 결정자의 acknowledgement 낱말(`generated_docs.edit_words`)을 붙인 줄이다. person decider는
  `--reason '<why>'`, AI 결정 모드는 `--ai … --reason … --evidence …`, loop 모드는 낱말이 없다(render가 거부하고 사람이 파일을 복원하거나 편집을 Node로 옮긴다).
  먼저 `diff` 줄로 손편집을 읽고 그 결정을 Node Proposal로 옮긴다. `invalid`·`orphan`은 `inspan artifact <aid>`(Artifact나 View를 고치는 Proposal), 나머지는 `inspan render --doc PATH`다.
- 표지 Artifact는 `code` 범주와 `implementation`의 바뀐 파일에서 빠진다. 기준선은 `render --doc`만 남기기 때문이다.
- 루프·머지 게이트 모두 고른다. 모델을 바꾸고 다시 쓰지 않은 문서(`stale`)도 게이트를 막는다: 한 명령으로 풀린다.
- 항목 키는 상태와 상관없이 같다. `edited` 항목은 `itemKeys`에 손편집 키(`docs_edit_keys`: Artifact와 파일 SHA-256)를 더해, 기준선 게이트는
  기준에 없던 손편집(`stale`에서 `edited`가 된 문서, 다른 손편집)을 새 일로 센다.
- 텍스트 줄: `docs/flow.md (a_…) from v_… [edited]`, `edited` 항목은 `next` 위에 `first: git diff -- PATH`.

### 구현 확인(`implementation`)

바뀐 파일 범위는 `implementation-check`와 같고, 한 번 읽어서 모든 ChangeSet에 쓴다.

| 옵션 | 바뀐 파일 |
| --- | --- |
| 없음 | Git의 HEAD와 작업 트리의 차이(커밋하지 않은 변경만). 첫 커밋 전이면 Git이 무시하지 않는 모든 파일(`source: unborn`) |
| `--base <commit>` | `<commit>`부터 HEAD까지와 작업 트리 |
| `--changed-file <path>`(여러 번) | 준 목록. Git을 읽지 않는다 |

옵션 없이 Git 작업 트리가 아니면(또는 Git을 읽지 못하면) 이 범주만 `not_checked`이고 `reason`은 Git 오류 코드
(`NOT_GIT_WORKTREE` 등)다. 나머지 범주는 그대로 계산한다. managed 프로젝트는 Git 작업 트리가 아니어도 확인한다
(`source: filesystem`): 바뀐 파일은 알 수 없어 0개이고, 미등록 코드 파일은 `managed.roots`를 디스크에서 훑어 찾는다. 서드파티 폴더의 미등록 파일은 `coverage`처럼 바뀐 파일에서도 뺀다. `--base`를 주었는데 Git을 읽지 못하거나 커밋을 찾지 못하면
`implementation-check`처럼 명령 전체가 그 오류로 실패한다(첫 커밋 전의 `--base HEAD`도 `INVALID_COMMIT`). `--base`와
`--changed-file`을 함께 주면 `INVALID_INPUT`이다.

확인은 지금의 바뀐 파일로 한다. 오류 가운데 넷은 ChangeSet이 아니라 **파일 자체**의 것이다: 등록되지 않은 바뀐 코드
파일(`unregistered_change`, 구현 층 Node를 바꾼 ChangeSet의 확인마다), 관찰이 current가 아닌 바뀐 등록 파일
(`stale_observation`, 모든 ChangeSet의 확인마다), managed 프로젝트에서 binding이 없는 등록 코드 파일(`unbound_file`, 구현 층
Node를 바꾼 ChangeSet의 확인마다), `severity: error`인 규칙 검사가 바뀐 등록 파일에서 새로 찾은 hit(`rule_violation`, 모든 ChangeSet의
확인마다). 이들은 창 안의 여러 확인을 똑같이 실패시키므로 ChangeSet마다가 아니라
(파일, 종류)마다 항목 하나다. 그 밖의 오류(구현 층 Node에 코드 연결이 없음 `node_without_code`, L6 Node에 테스트 코드가
없음 `spec_without_test_code`, 구현 층 밖 Node를 바꾼 ChangeSet의 영향 후보 파일이 바뀌지도 검토로 정리되지도 않음
`unaddressed_impact`)는 그 ChangeSet의 것이고, 이런 오류가 하나라도 있는 ChangeSet이 ChangeSet 항목이다. `unaddressed_impact`의
후보는 `unreviewed`·`stale` 범주에도 나오므로 그 `impact-review prepare` 명령으로 함께 풀린다. config
`implementation.findings: warn`(lite)이면 확인은 오류를 경고로 바꿔 `complete`가 되지만, `ruleSeverity: error`인 항목은 여기서
오류와 같이 센다(남은 일이다). 그런 항목의 `errors`는 확인의 `summary`대로 0일 수 있다.
`content.x-*` 주석 키만 고친 ChangeSet은 확인할 Node가 없어(`annotationOnly`) 항목도 창의 기준(anchor)도 되지 않는다.

**최근**의 기준(창):

- 기본: 최신 완료 ChangeSet부터 거슬러 올라가며 하나씩 확인하고 **기준점**(anchor)에서 멈춘다. 기준점은 구현 층
  (`implementation.layers`, 기본 L3–L6) Node를 바꾸었고 확인에 바뀐 파일 자체의 오류 말고는 오류가 없는 가장 최근 완료
  ChangeSet, 곧 오늘의 바뀐 파일을 빼면 지금도 유지되는 마지막 구현 인계다. 그래서 추적하지 않은 파일 하나나 낡은 관찰
  하나는 창을 늘리지 않는다. 기준점은 ChangeSet 항목이 되지 않지만 그 확인의 바뀐 파일 오류는 파일 항목에 든다. 구현 층
  Node를 바꾸지 않은 ChangeSet은 기준점이 되지 않고 건너뛴다. 기준점이 없으면 모든 완료 ChangeSet을 확인한다.
- `--since <chg>`: 그 committed ChangeSet보다 뒤에 적용된(`inspan log` 순서로 앞에 있는) 모든 완료 ChangeSet을 확인한다.
  `<chg>` 자신은 들지 않고 기준점으로 멈추지 않는다. 없는 ID는 `UNKNOWN_CHANGESET`, 있지만 committed가 아니면
  `HISTORY_UNAVAILABLE`이다. 이 검사는 구현 확인을 하지 않는 경우에도 한다.

항목은 파일 항목(경로, 같으면 종류 순서)이 먼저이고 ChangeSet 항목(최신 먼저)이 뒤다. 테스트 실행 기록은 한 번 읽어
ChangeSet별로 나눈다.

- 파일 항목 필드: `path`, `kind`(`unregistered_change`·`stale_observation`), `artifactId`, `state`(관찰 상태),
  `role`(drift의 파일 역할), `staleReasons`, `changeSetId`(그 오류로 실패하는 가장 최근 확인의 ChangeSet), `next`. 등록되지
  않은 파일은 `artifactId`·`state`가 null이고 `staleReasons`가 비었으며, 관찰이 낡은 파일은 `role`이 null이다. 관찰이 낡은 파일의
  `next`는 같은 파일의 `code` 항목 명령(다시 관찰하면 두 범주가 함께 풀린다)이고, 등록되지 않은 파일의 `next`는 `changeSetId`의
  `inspan implementation-check <chg>`다. 등록은 그 파일을 구현하는 Node에 연결한 `create_artifact` Proposal로 한다.
- ChangeSet 항목 필드: `changeSetId`, `occurredAt`, `errors`·`warnings`(`implementation-check`의 `summary`와 같은 전체 수),
  `errorKinds`(바뀐 파일 자체의 것을 뺀 오류의 종류별 수, 이름순), `changedFileErrors`(그 확인의 바뀐 파일 오류 수. 위 파일
  항목으로 나열한다), `changedNodes`(바꾼 구현 층 Node 수), `next`.

범주에는 `scope: {source: git|unborn|explicit|filesystem, base, changedFiles, ignoredFiles}`와 `window: {since, anchor, checked}`(확인한
ChangeSet 수, 기준점 포함)가 붙는다.

### 코드 연결 범위(`coverage`)

config에 `implementation.managed`가 있는 프로젝트(처음부터 inspan으로 관리)만 확인한다. 키가 없으면
`{"status": "off", "items": []}`이고 수는 `null`이 아니라 0이라, `--fail-on any`나 `coverage`를 골라도 통과한다.

**상태 기반**이다. ChangeSet 창, 기준점(anchor), 커밋, diff와 상관없이 지금의 디스크와 모델만 본다. 그래서 기준점 뒤에
가려진 앞선 ChangeSet의 빚, Git이 없거나 커밋이 없는 저장소, 어느 ChangeSet에도 걸리지 않은 미등록 코드도 여기서 잡힌다.

| `kind` | 대상 |
| --- | --- |
| `unmanaged_file` | `managed.roots` 안의 코드 파일인데 등록 Artifact가 없음 |
| `unbound_file` | `managed.roots` 안의 등록 코드 파일인데 binding이 하나도 없음(`condition`이 붙은 파일은 제외) |
| `node_without_code` | `managed.lifecycles`에 드는 구현 층(`implementation.layers`) Node에 confirmed `implements`·`follows` 연결이 없음 |
| `spec_without_test_code` | 그런 L6 Node에 confirmed `verifies` 연결이 없음 |

- 파일 목록(`implementation_check.managed_files`): Git이 있으면 Git이 추적하거나 무시하지 않는 파일(`source: git`, 첫 커밋 전에도),
  없으면 폴더를 직접 훑는다(`source: filesystem`. `.gitignore`를 모른다). `roots`는 앱 기준 glob이고(`implementation.ignore`와
  같은 fnmatch. 경로나 그 상위 폴더가 맞으면 포함) `"."`는 앱 전체다. 코드 판정은 drift와 같다(`source`·`test`, 또는 등록
  Artifact와 확장자가 같은 `asset`. `config`·`doc`·`generated`는 아님). 숨김 경로, `node_modules`·`vendor` 같은 서드파티 폴더,
  `dist`·`build` 같은 생성 폴더, `implementation.ignore`, 디스크에 없는 파일, 심볼릭 링크, 빈 코드 파일(0바이트 또는 공백뿐)은 뺀다.
- 프롬프트·에이전트 정의·eval 파일(`.md`는 `doc`, `.yaml`·`.jsonl`은 `asset`, `.claude/` 같은 숨김 폴더의 파일)은 그래서 이 범주에
  나오지 않는다. Node가 그 파일을 명시하면 손으로 등록·연결한다(`create_artifact`, basis `authored`, `forChangeSet`). `asset` 하나를
  등록하면 `roots`의 같은 확장자 파일이 모두 코드로 세어진다([위임 규칙](code-linking.md#서브에이전트에-위임할-때)).
- Node 판정은 `implementation-check`와 같은 함수(`implementation_check.node_coverage`)가 한다: suggested 연결,
  `condition`(dead·stale)이 붙은 파일은 세지 않는다. Node의 코드는 `implements`·`follows` 연결뿐이라, 테스트(`verifies`)나
  `deviates`·`consumes`만 있는 Node는 `node_without_code`다. suggested 연결만 있어서 걸린 Node는 `suggestedOnly: true`다.
  `lifecycles` 기본값은 `draft`·`review`·`approved`이고 `deprecated` Node는 늘 뺀다. Node 범위는 `roots`와 상관없이 프로젝트 전체다.
- `severity`는 `error`이고, `implementation.findings: warn`(lite)이면 `warning`이다. 어느 쪽이든 `ruleSeverity: error`라 항목으로 센다.
- 항목은 파일(경로 순서)이 먼저, Node(층·key 순서)가 뒤다. 파일 항목 필드: `kind`, `severity`, `ruleSeverity`, `path`, `role`, `next`
  (`unbound_file`은 `artifactId`도).
  Node 항목 필드: `kind`, `severity`, `ruleSeverity`, `nodeId`, `key`, `layer`, `lifecycle`, `suggestedOnly`, `changeSetId`(그 Node를
  마지막으로 바꾼 완료 ChangeSet. 없으면 null이고 `next`는 `inspan get <node>`), `next`. L6 Node는 두 종류 모두 나올 수 있다.
- `next`: 미등록 파일의 명령은 코드가 빚진 완료 ChangeSet(아래 Node 항목의 `changeSetId`)과 구현 층 Node를 바꾼 최신 완료
  ChangeSet(이하 최신)으로 정한다. 편집 hook도 같은 것을 고른다(`implementation_check.draft_change`).

  | 코드가 빚진 완료 ChangeSet | 미등록 파일의 `next` |
  | --- | --- |
  | 없음, 또는 최신 하나뿐 | 최신의 `implementation-check <chg> --suggest-out <초안>`. 모든 미등록 파일이 같은 명령이다(초안 하나가 전부 등록한다). 최신이 없으면 `drift --suggest-out <초안>` |
  | 최신이 아닌 것이 있다(하나여도) | ChangeSet을 고르지 않는다. 파일마다 `inspan implementation-check '<chg>' --suggest-out design/bind-<파일 이름>-<n>.proposal.json --file <경로>`. `<chg>`를 그 파일을 쓴 ChangeSet으로 바꿔야 실행된다(그대로면 `UNKNOWN_CHANGESET`) |

  고르지 않는 까닭: 파일이 빚진 작업의 코드일 수도, 최신 작업에 더 쓴 파일일 수도 있고, 어느 쪽인지는 파일을 쓴 쪽만 안다.
  이때 범주에 `owing: {total, newest, changeSets}`가 붙는다. `newest`는 최신 ChangeSet,
  `changeSets`는 최신순으로 최대 5개이고 항목은 `{changeSetId, nodes: [{nodeId, key, title}]}`(그 ChangeSet이 마지막으로 바꾼, 코드가
  빚진 Node)다. 텍스트 출력은 범위 줄 아래 한 줄로 적는다. `--file`은 초안을 지목한 파일로 좁힌다([연결 초안](code-linking.md#연결-초안--suggest-out)).
  미등록 파일이 있고 앱이 linked Git worktree(`git worktree add`) 안이면 범주에 `worktree: {root, note}`가 붙는다
  ([worktree](git-integration.md#worktree에서-일할-때)). 텍스트 출력은 범위 줄 아래 한 줄이다.
  - 최신 ChangeSet이 없으면(`drift` 초안뿐) `note`는 원인을 적는다: 이 사본에는 구현 층 Node를 바꾼 ChangeSet이 없고, 이 코드의
    설계 변경이 여기 커밋·병합되지 않았을 가능성이 높다.
  - 있으면 `note`는 언제 여기서 연결할지 적는다: 과제가 지목한 ChangeSet이 이 사본에 있을 때만(`inspan log`) 연결하고, 아니면
    코드만 쓰고 병합 뒤 메인 체크아웃에서 연결한다. `next`가 고른 ChangeSet은 이 사본의 것이라, 다른 체크아웃에서 적용만 하고
    커밋하지 않은 설계 변경의 코드일 수 있기 때문이다.
  `implementation-check` 초안은 basis `authored`라 confirmed binding을 담을 수 있다. drift 초안은 basis `inferred`라 등록만 하고, 넣은
  binding은 `suggested`로 저장된다(compile 경고 `inferred_binding_downgraded`). 다른 ChangeSet의 Node를 위해 쓴 파일은 그 ChangeSet을
  `forChangeSet`으로 적은 `authored` 연산으로 잇는다. binding 없는 등록 파일은 그 Artifact를 읽는 `inspan artifact <aid>`를 싣는다(잇는 것은 `update_artifact`
  Proposal이다). 같은 ChangeSet이 마지막으로 바꾼 Node들은 그 ChangeSet의 확인 명령 하나를 싣는다. 초안 파일은 ChangeSet과 회차마다
  하나이고 편집 hook 메모의 초안 명령과 같은 이름이다(`change`·`apply`의 `next`는 초안을 스스로 써서 제출하는 `inspan finish <chg>`다. [이름 규칙](code-linking.md#초안-파일-이름과-제출-명령),
  [파일을 쓰는 `next`](#파일을-쓰는-next)). 제출은 `inspan change <초안> --observe --wait 30`이다(`--wait`: 다른 세션이 저장소를
  쥐고 있으면 기다린다).
  어느 Node를 위해 쓴 것도 아닌 코드 파일(빌드 스크립트 등)은 Node에 잇지 않는다. 초안에서 빼고 `update_config` Proposal로
  `implementation.ignore`에 경로를 넣는다(목록을 처음 적으면 기본값을 대신하므로 `inspan config --effective`가 보이는 항목을 함께 적는다).
- 범주에는 `scope: {source: git|filesystem, roots, emptyRoots, lifecycles, layers, files, nodes}`가 붙는다(`files`는 범위 안의 코드·등록 파일 수,
  `nodes`는 확인한 Node 수). `emptyRoots`는 맞는 파일이 하나도 없는 root다(오타, 대소문자 차이: 매칭은 대소문자를 구분한다. `"."`는 넣지 않는다).
  항목도 종료 코드도 아니고, 텍스트 출력이 한 줄로 알린다. `owner`는 늘 `ai`다. 초안을 검토해 `inspan change <초안> --observe --wait 30`으로 제출하면 항목이 풀린다.
- `managed.lifecycles`는 이 범주가 보는 Node만 좁힌다. ChangeSet의 `implementation-check`는 lifecycle과 상관없이 그 ChangeSet이 바꾼
  Node를 확인하므로, 여기서 빠진 Node(`deprecated` 포함)가 그 확인에서는 오류로 남을 수 있다.
- Git이 없는 managed 프로젝트는 바뀐 파일을 알 수 없다. 고친 등록 파일의 낡은 관찰은 `implementation`(`stale_observation`)이 아니라
  `code` 범주가 알린다.
- 코드가 없는 Node는 코드를 먼저 쓴다. 초안은 자기가 등록하는 파일만 잇는다([연결 초안](code-linking.md#연결-초안--suggest-out)):
  이미 등록된 파일(다른 Node에 연결된 바뀐 파일, binding이 없는 파일)은 `candidates`에 후보 Node와 함께 나올 뿐이므로, 그 Node를
  위해 고친 파일이면 `update_artifact` Proposal로 직접 잇는다. 초안을 그대로 제출해도 코드 없는 Node의 항목은 풀리지 않는다.

### 규칙 검사(`rules`)

drift와 같은 판정이다(`rule_check.run_checks`, 등록 파일만, 캐시 사용). 항목 필드: `kind: rule_hit`, `nodeId`, `key`, `checkId`,
`checkMessage`, `checkSeverity`, `path`, `artifactId`, `hitCount`, `lines`(hit 줄 번호, 20개까지), `judgement`, 있으면 `deviation: suggested`
(severity info)나 `contradicts: follows`, `severity`, `next`. 범주에는 `scope`(`rules`·`checks`·`files`·`cache`), `summary`, `checkIssues`가 붙는다.
hit는 위반 후보이지 판정이 아니다. 코드를 고치거나, 의도한 예외면 `nodePath: /content/checks/<i>`인 `deviates` binding을, 검사가 틀렸으면
고친 check를 Proposal로 낸다. 루프 게이트(`MANAGED_GATE`, `finish`·`fix`의 게이트)는 이 범주를 고르지 않는다: 이미 있던 hit가 인계를 막지
않게 하려는 것이고, 변경이 새로 만든 hit는 `implementation`(`rule_violation`)이 잡는다. 머지 게이트(`MERGE_GATE`, CI)와 `--fail-on rules`, `any`가 고른다.

### 테스트 실행(`tests`)

`test_runs.node_test_states`가 Node마다 가장 최근 실행을 고른다(`implementation-check`와 같은 순서: `finishedAt`, `recordedAt`, ID).
그 실행이 `passed`가 아닌 Node가 항목이다. 항목 필드: `nodeId`, `key`, `layer`, `runId`, `outcome`(`failed`·`no_tests`),
`regression`, 있으면 `lastPassedRunId`와 `failures`, `next`(`inspan context <key>`), `owner: ai`.

- `regression`: 최근 실행이 통과하지 못했고, 그 Node의 더 이른 실행 중 통과한 것이 있다. `lastPassedRunId`는 그중 가장 최근 것이다.
  처음부터 실패한 Node는 `false`다.
- `failures`: 최근 실행 기록의 `summary.failures`(세션이 보고한 실패 테스트 이름, `finish --failed-test`). Core는 출력에서 뽑지 않는다.
- 회귀가 먼저, 그다음 층·key 순서다. 통과한 실행이 새로 기록되면 항목이 빠진다.
- 읽지 못한 기록은 범주의 `issues`(`{path, code, message}`)에 남는다. 기록이 하나도 없으면(읽지 못한 것도 없으면) `off`다.
- `implementation-check`의 `failing_test_run`은 그 ChangeSet의 경고로 남는다. 실패는 이 범주로 드러난다.
- `finish`·`fix`는 범위 Node의 항목을 자기 것으로 센다(owner `ai`라 `done`이 아니다). 루프 게이트와 머지 게이트 모두 이 범주를 고른다.

### 무방비 규칙(`unguarded`)

항목 필드: `kind: unguarded_rule`, `nodeId`, `key`, `layer`(`L0`·`L1`), `type`, `next`(`inspan get <key>`), `owner: ai`. 층·key 순서다.
대상은 살아 있고 deprecated가 아닌 L0·L1 Node 중 type이 `approval.RULE_TYPES`(`domain_rule`, `business_rule`, `calculation`, `permission`,
`policy`, `workflow`, `archive_policy`)인 것이다(`UNGUARDED_LAYERS`). L0 카탈로그 type(`principle`·`goal`·`vision`·`concept`)은 검사할 규칙이
아니라 보지 않고, L0 Node는 규칙 type일 때만 든다. `glossary`·`role` 같은 다른 type과 L2 이하 층은 보지 않는다. 비어 있지 않은 `content.checks`나,
`condition`이 없는 Artifact의 confirmed `verifies` binding이 하나라도 있으면 지켜진 규칙이다(suggested binding은 세지 않는다).

조언이다. `finish`·`fix`는 이 범주 항목을 자기 범위로 세지 않고(`scope_gate.UNSCOPED`) `elsewhere`에만 센다. 그래서 `done`을 막지 않는다.
루프 게이트와 머지 게이트 모두 고르지 않는다. `--fail-on unguarded`나 `any`가 고른다. 접을 수 있는 범주(`FOLDABLE`)다.

### 충돌 기록(`conflicts`)

항목 필드: `nodeId`, `key`, `layer`, `conflictId`, `index`(`x-conflicts` 안 위치), `state`(`open`·`malformed`), `topic`, `path`,
`expectedRevision`, `next`. `open`이면 `readings`(각 `text`는 200자까지, `sources`, `inContent`), `involved`(`nodeIds` 중 있는 Node의
`{nodeId, key}`), `resolve`가, `malformed`면 `problem`이 붙는다. `resolve`는 그 항목을 닫는 `update_node` 변경 목록 텍스트다:
`status`를 `resolved`로, `resolution`을 추가하고, `path`가 있으면 그 경로를 결정된 값으로 바꾼다. 자리 표시 `<the decision>`·
`<where the person decided>`·`<index of the chosen reading>`·`<the decided value>`는 모두 따옴표 없이 있어 하나라도 남으면 JSON이 아니다.
각각 JSON 값(글은 따옴표째)으로 바꾼다(content가 이미 결정된 값이면 마지막 변경은, 고른 해석이 없으면 `reading`은 뺀다).
자리 표시 글을 따옴표에 넣어 그대로 낸 `resolution`은 [충돌 기록](content-schemas.md#충돌-기록-x-conflicts) 쓰기 검사가 거부한다.

열린 항목의 해석 출처가 장부 질문 ID(`q_<id>`나 `ledger:q_<id>`, `conflict_record.cited_questions`)를 적으면 같은 결정이다.
그 질문 행은 `questions`에서 빠져 이 항목에 들어간다(`fold_cited_questions`): 항목에 `questions`
`[{questionId, batchId, state, blocking, ledger, relink}]`와 `relink`(batch를 답한 Proposal로 다시 연결하는 명령들)가 붙고, 한 번만
센다(owner `human`). 읽은 장부에 없는 질문 ID는 `state`·`relink`가 `null`이다. `questions` 범주에는 `inConflicts`
`[{questionId, batchId, conflictId, key}]`가 남는다. 두 항목이 같은 질문을 적으면 첫 항목에 접히고 둘 다 그 질문을 싣는다. 결정을 `resolve`로
기록한 뒤 답을 batch의 Proposal에 넣고 `relink` 명령을 실행해야 질문도 목록에서 빠진다.
루프 게이트(`MANAGED_GATE`)는 이 범주를 고르지 않는다. 머지 게이트(`inspan guard ci`의 `--fail-on merge`)와 `--fail-on conflicts`가 고른다.

### 사후 검토(`deferred`)

항목 필드: `changeSetId`, `appliedAt`, `summary`, `reasons`(`requiredBy` 문장), `operationCount`, `impactCount`,
`rollback{state, blockedBy?}`, `next`, `owner`. 오래된 것이 먼저다. 범주에 `open`·`maxOpen`이 붙는다.
루프 게이트(`MANAGED_GATE`)는 이 범주를 고르지 않는다. 머지 게이트(`MERGE_GATE`), `--fail-on deferred`, `any`가 고르며, `--owner ai`는 이 항목을 세지 않는다
([사후 검토](operation-approval.md#사후-검토-loop-모드)).

### 준비된 요청(`pending`)

`core/prepared_requests.waiting_requests`가 찾는다. `<app>/design`과 그 바로 아래 폴더(링크는 따라가지 않고 `.`로 시작하는 폴더는 빼며 이름 4,000개까지)의
`*.prepared.json`·`prepared.json`을 최신 수정 시각부터 읽고(파일 32MiB까지, 적용되지 않은 파일 100개까지), 다음을 모두 만족하는 것만 넣는다:
이 프로젝트의 `prepared_apply`이고, prepare 뒤로 바뀌지 않았고(`requestHash`), 그 ChangeSet이 이력에 없고(`changes/<id>.json` 없음),
옆의 결정 파일(`NAME.approval.json`, 그 밖의 prepared 파일은 공유 `approval.json`)이 거절하지 않았다. 지금 모델에서 자기 자신으로 다시 만들어지지
않는 요청(`apply_engine.rebuild_request`가 `PRECONDITION_CONFLICT`·`KEY_CONFLICT`·`AI_DECIDES_OFF`. apply가 거부할 요청이다)은 빼지 않고
`stale`로 넣는다. 그 효과가 이미 모델에 있다고 Core가 결정적으로 알 수 있으면 `superseded`다(`prepared_requests.superseded`: 모든 연산이
지금 있는 Node·Edge·View·Artifact·Config의 `update`이고, 그 patch를 지금 엔티티에 적용해도 바뀌는 것이 없음. 생성·전환·삭제·재구성·배열 삽입은
판정하지 않고 `stale`이다).

항목 필드: `path`(앱 기준), `changeSetId`, `hash8`, `summary`(Proposal 요약, 200자까지), `preparedAt`, `state`, `aiDecidable`, `prepared`·`approval`(명령에 쓰는 경로),
`next`, `owner`, 그리고 요청이 중요 값을 깨면 `importantChanges`(`approvalRequirement.importantChanges` 사본). `state`는 `approval_required`(승인이 필요하고
이 `requestHash`의 승인 기록이 옆에 없음), `approved`(있음), `not_applied`(승인이 필요 없음: `approvalRequirement.required: false`, 사후 검토 포함),
`stale`, `superseded` 중 하나다. `stale` 항목은 `staleReason`(거부 코드와 메시지, 300자까지)을 싣고 `next`는 다시 준비하는 줄
`inspan change <Proposal> --replace`다. Proposal은 prepared 파일 옆의 `NAME.proposal.json`, 없으면 `NAME.json`이고, 둘 다 없으면 자리표시
`<proposal>`이다. `superseded` 항목의 `next`는 첫 연산 대상의 `inspan log --entity E --target ID`다. 둘 다 owner `ai`이고 `aiDecidable`은 거짓이다.
`approval_required` 항목이 중요 값을 깨면(AI는 결정하지 않는다) `personArgv`(`inspan approve <prepared> --non-interactive --out <approval> --by <name>
--reason <their words>`: 사람이 대화에서 동의한 것을 그 이름과 말로 기록하는 줄)와 `applyArgv`가 붙고, 텍스트는 `next` 아래
`the person decides it: ask them in the conversation; only on their yes, with their name and words: <그 줄>`과 `then apply: <명령>`을 쓴다. [AI 결정 모드](#ai-결정-모드)에서 요청의 `approvalRequirement.aiDecision.decidable`이
참이면 `approval_required` 항목도 AI 몫이다. 루프 게이트와 머지 게이트 어느 쪽도 고르지 않는다. 적용하기 전까지 아무것도 바꾸지 않기 때문이다.
`--fail-on pending`과 `any`가 고른다.

### Core 밖 편집(`edits`)

항목 필드: `path`, `entity`, `targetId`, `nodeId`·`key`(Node 파일), `state`(`edited` | `deleted`), 지운 파일의 `changeSetId`(머리 쓰기의
ChangeSet), `next`(`edited`는 `inspan repair <path>`, `deleted`는 `inspan diff <chg> --entity E --target ID`), `owner: human`.
`model_repair.outside_edits`가 찾는다. 저널 쓰기가 없는 파일(손으로 새로 만든 파일 포함), `ambiguous`, 영구 삭제된 Node는 넣지 않는다
([유효한 파일의 손 편집](repair.md#유효한-파일의-손-편집)). 저장소를 읽지 못하면 `not_checked`다. 손 편집은 승인을 건너뛴 쓰기라
루프 게이트와 머지 게이트 모두 이 범주를 고른다: 세션이 자기 범위 Node를 직접 고치면 그 `finish`가 `done`이 되지 않는다.

### AI 결정 모드

`approval.decider: ai`이고 Core가 그 값을 인정하면([AI 결정 모드](operation-approval.md#ai-결정-모드)) 보고서 최상위
`decider`가 `ai`이고 `aiScope`는 유효한 범위(`standard`|`all`)다. 범위가 허용한 항목이 AI 몫이 된다. 그 항목은 `owner: ai`, `aiDecision: true`이고 `decideArgv`나
`decideVia` 중 하나가 붙는다.

| 항목 | 결정 방법 |
| --- | --- |
| `conflicts`의 `open`, `questions`의 `open`·`carried`, 충돌에 접힌 질문(`inConflicts`) | `decideVia: proposal_ai_decisions`: `resolution.decidedBy`와 Proposal `aiDecisions` |
| `deferred` | `decideArgv`: `inspan change-review accept <chg> --ai ai:<name> --reason … --evidence …` |
| strict 모드의 `unreviewed`·`stale` 판단 | `decideArgv`: `inspan impact-review record … --actor ai:<name> --actor-kind agent …` |
| strict 모드의 `lag` | `decideVia: proposal`: Node를 고치거나 `x-notInCode`를 더하는 Proposal을 다른 Proposal처럼 결정 |
| `docs`의 `edited` | `decideVia: proposal`: 편집 내용을 Node Proposal로 옮겨 결정하고, `next`의 AI 결정 낱말로 다시 쓴다(`inspan decisions`에 남는다) |
| strict 모드의 `edges` | `decideVia: change_ai_decide`: `update_edge` Proposal을 `change --ai-decide`로 적용(`finish --confirm-edge`도 받는다) |
| AI가 결정할 수 있는 `pending`의 `approval_required` | `decideArgv`: `inspan approve <prepared> --ai ai:<name> --reason … --evidence … --out <approval>`, 그 뒤 `applyArgv`: `inspan apply <prepared> --approval <approval>` |

`standard`에서 `edits`, `decisions`, `important`는 `human`이다. `all`에서는 보호된 승인·사람 소유 질문·migration 감사도
AI 경로를 제공한다. `decisions` 확인과 기존 `important` 유지 기록에 대한 사람의 확인은 여전히 `human`이다.
전체 범위에서 승인 가능한 새 중요 값 변경은 유지 기록을 만들며 멈추지 않고 AI 승인 경로로 보낸다.
`finish`가 strict 층 후보를 사람에게 넘기는 동작은 decider `person`에서만 한다.
`finish`·`fix`의 `blockedOn`은 AI가 결정할 수 없는 사람 몫 항목이 남을 때만 `human_decision`을 더한다.

`decisions` 범주 항목 필드: `decisionId`, `kind`(피드의 kind: `approval`·`conflict`·`question`·`change_review`·`impact_review`·`observation`),
`decidedBy`, `decidedAt`, `state`, `changeSetId`·`nodeId`(있을 때), `important: true`(중요 값을 바꾼 승인: `standard`에서 사람 동의를 기록한 승인이나 `all`에서 허용된 AI 승인, [운영 승인](operation-approval.md#중요-값-important_change). 텍스트는 `[standing, important]`), `overrideArgv`, `next`, `owner: human`, `notificationPriority`(`attention`·`routine`). 범주에 `acknowledgedThrough`와 `reportLine`(호스트 AI가 보고에 그대로 옮기는 한 줄, `inspan decisions`의 것과 같다. config `ai.decisionsReport: false`면 `null`)이 붙는다. 통지일 뿐이라 루프 게이트와 머지 게이트 어느 쪽도 고르지 않고,
`finish`·`fix`는 작업 범위 밖(`elsewhere`)으로 센다. 확인(`decisions ack`)은 이 범주만 줄이고, `inspan decisions`는 모든 결정을 보여 준다.
`--fail-on decisions`, `any`, `cutover`처럼 이 범주를 명시적으로 고른 게이트는 읽지 않은 기록이 있으면 실패한다.
기본 화면은 이 범주를 실제 처리할 일에서 분리해 AI 활동 알림으로 요약한다. 읽지 않은 알림 수가 사람의 할 일 수는 아니다.
`attention`은 중요한 변경·명시적 판단 등 따로 살펴볼 기록이고, `routine`은 일반 등록·변경 없음 검토·일반 관찰의 요약 대상이다.
요약·접기는 승인 상태, 감사 기록, 사람의 확인 여부를 바꾸지 않는다.

### 유지한 중요 값(`important`)

요청이 중요 값을 바꾸라고 했을 때 세션이나 AI가 값을 유지한 기록(`.inspan/important-kept/`, [cli important](cli.md#중요-값과-유지-기록-important))
중 아직 사람이 결정하지 않은 것을 값(Node·경로)마다 한 항목으로 보인다. 최신 기록이 먼저다. 항목 필드: `nodeId`, `key`, `path`, `value`, `why`,
`keptIds`, `latest`(가장 최근 기록: `id`·`keptBy`·`keptByKind`·`keptAt`·`asked`·`requestedChange`·`requestedValue`·`reason`·`refs`·`state`),
`choice`(사람이 고를 것: `KEY PATH: keep <value> ("why") or change it to <requested>`), `decidedBy: the person`, `keepArgv`(사람의 유지를 기록하는 줄),
준비 파일이 남아 있으면 `personArgv`·`applyArgv`(사람의 동의를 기록하고 적용하는 줄), 없으면 `changeHow`, `kind: kept`, `next`(`keepArgv`를
한 줄로), `owner: human`. decider와 상관없이 사람 몫이고(AI가 결정하지 않는다) 루프·머지 게이트는 고르지 않고 `--fail-on important`와 `any`가 고른다.
범주는 맨 앞에 있어 텍스트와 `--summary`의 첫 줄에 온다. 사람이 유지를 말하거나(`important keep --by`) 그 값을 바꾸는 사람의 승인이
적용되거나 표시가 없어지면 빠진다. 기록을 읽을 수 없으면 `not_checked`(`IMPORTANT_KEPT_UNREADABLE`)다.

### suggested Edge(`edges`)

항목 필드: `edgeId`, `type`, `from`, `to`, `fromKey`, `toKey`, `fromLayer`, `toLayer`, `origin`, `next`, `approvalMode`, `askWhenUnclear`.
항목이 있으면 범주 `next`는 모두를 보이는 `inspan edges --status suggested`다.
결정은 선택이다. 변경을 마무리하는 일이 아니고 아무것도 기다리지 않으므로, 작업에 필요할 때만 정하고 아니면 남겨 둔다. 범주 제목은
`Suggested Edges (deciding them is optional)`이고 안내 문구는 `finish`와 같은 `open_items.EDGES_OPTIONAL`(`optional: deciding a suggested Edge is not part of
finishing a change and nothing waits on it; …`)로 시작한다. 정한다면 누가 정하는지는 `owner`가 말한다: `human`(` (for you to decide)`)은 사람이,
`ai`는 작업에 필요하고 근거로 정할 수 있을 때 AI가 정한다(balanced는 애매하면 먼저 묻는다).
`finish`의 `deferredEdges`(`optional: true`)는 그 작업 근처의 `ai` 몫 Edge를 같은 뜻으로 보인다.
결정은 `update_edge` Proposal, `finish --confirm-edge|--reject-edge`(AI 결정 모드에서는 `--ai`·`--reason`·`--evidence`와 함께 한 호출로 기록·적용),
GUI 검토 탭 중 하나로 하며, 어느 쪽도 `finish`를 막지 않는다. 확정은 Node 내용을 바꾸지 않아 source만 영향 후보로 만든다(`confirmation_only`: 그 의존자로 전파하지 않음).

## 순서

결정적이다. ChangeSet은 `inspan log`처럼 최신이 먼저(같은 시각이면 ID 역순)이고, 한 ChangeSet의 영향 후보는 Node ID
순서다. 파일은 경로(같으면 Artifact ID, `implementation`에서는 종류) 순서, Edge는 ID 순서다. `implementation`은 파일 항목
다음에 ChangeSet 항목, `coverage`는 파일 항목 다음에 Node 항목(층·key)이다. 범주는 항상 `important`, `questions`, `unreviewed`, `stale`, `code`,
`implementation`, `coverage`, `tests`, `rules`, `unguarded`, `conflicts`, `edges`, `deferred`, `pending`, `edits`, `decisions` 순서다. 준비된 요청은 최신 수정 시각부터다. 장부 질문은 `stale`, `open`(차단 질문 먼저), `carried` 순서이고 그 안에서 장부의 batch 순서다. 충돌 기록은 층·key, 그 안에서 충돌 ID 순서다.

## 파일을 쓰는 `next`

`impact-review prepare`는 `--out`에 있는 파일을 덮어쓰지 않는다(`OUTPUT_WRITE_FAILED`).
그래서 파일 이름은 앞선 회차가 쓴 이름과 겹치지 않게 정한다. 처음 하는 검토는 대상 이름만 쓰고, 다시 하는 것은
바꿀 기록의 ID를 붙인다(`-after-<기록 ID>`). 기록하면 그 ID는 마지막 기록이 아니게 되므로 다음 회차의 이름은 새 이름이다.
그래서 앞 회차를 기록한 폴더에서 출력된 명령을 그대로 실행할 수 있다. 준비만 하고 기록하지 않은 파일이 있으면 같은 이름이
다시 나오고 `prepare`는 그 파일을 지키려고 거부한다. 그 파일에 판단을 더해 기록하면 된다. 파일 관찰은 파일을 쓰지 않고
`artifact-observation record` 한 번으로 기록한다.

`coverage`의 `--suggest-out`도 기존 파일을 거부하므로 같은 원칙이다. 초안 이름 `design/bind-<chg8>-<n>.proposal.json`의 `n`은 커밋된
ChangeSet 수라, 초안을 제출하면(ChangeSet이 하나 더 커밋되면) 다음 회차는 새 이름이다. 쓰기만 하고 제출하지 않은 초안이 있으면 같은
이름이 다시 나오고 명령이 거부한다. 자기가 쓴 초안이면 제출하거나, 코드가 더 생겼으면 지우고 다시 만든다. 다른 세션의 초안일 수
있으면 지우지 말고 다른 이름을 준다([병렬 규칙](code-linking.md#여러-세션이-같은-앱에서-일할-때)). 경로는 앱 폴더 기준이고
`--project P`로 실행했으면 `P/design/…`이다.

## JSON 출력

`--format json`은 다음 모양이다. 키 순서도 이와 같다.

```json
{
  "kind": "open_items",
  "status": "open",
  "counts": {"unreviewed": 2, "stale": 0, "code": 1, "implementation": null, "coverage": 0, "conflicts": 0, "edges": 0, "total": 3},
  "owners": {"human": 2, "ai": 1},
  "activity": {"status": "open", "total": 3, "owners": {"human": 2, "ai": 1}, "notChecked": ["implementation"]},
  "notifications": {"status": "checked", "total": 0, "attention": 0, "routine": 0, "byKind": {}, "byState": {}},
  "digest": "3f9c0a1b2c3d4e5f",
  "itemKeys": ["0a1b2c3d4e5f6a7b", "9f8e7d6c5b4a3f2e", "c0ffee0123456789"],
  "categories": {
    "questions": {"status": "off", "items": []},
    "unreviewed": {"status": "checked", "items": [{"changeSetId": "chg_…", "nodeId": "n_…", "next": "inspan impact-review prepare …", "owner": "human", "approvalMode": "strict", "askWhenUnclear": false, "itemKey": "0a1b2c3d4e5f6a7b"}]},
    "stale": {"status": "checked", "items": []},
    "code": {"status": "checked", "items": [{"artifactId": "a_…", "path": "src/app.py", "state": "changed", "next": "…", "owner": "ai", "itemKey": "9f8e7d6c5b4a3f2e"}],
             "next": ["inspan artifact-observation record --state unobserved --state changed"]},
    "implementation": {"status": "not_checked", "reason": "NOT_GIT_WORKTREE", "message": "…", "items": []},
    "coverage": {"status": "off", "items": []},
    "conflicts": {"status": "checked", "items": []},
    "edges": {"status": "checked", "items": []}
  },
  "scope": {"completedChangeSets": 12, "revertedChangeSets": 1, "impactCandidates": 9, "erasedEvidence": 0, "supersededReviews": 0,
            "registeredFiles": 4, "openConflicts": 0, "suggestedEdges": 0, "openQuestions": 0, "managed": false},
  "authority": "report_only",
  "note": "A report, not a gate of Core: …",
  "shown": {"categories": ["questions", "unreviewed", "…"], "owner": null, "details": false},
  "gate": {"failOn": ["unreviewed", "stale", "code", "implementation", "coverage", "conflicts", "edges"], "failed": ["unreviewed", "code"],
           "notChecked": ["implementation"], "baseline": {"digest": "5e6f7a8b9c0d1e2f", "known": 1, "new": 2}, "status": "failed"}
}
```

(항목은 줄였다. 필드 전체는 위 범주 절에 있다.)

- `counts[범주]`는 그 범주의 항목 수이고, 확인하지 않은 범주(`status: not_checked`)는 `null`이다. `total`은 확인한 범주의 합이다.
  꺼진 범주(`status: off`, managed가 아닌 프로젝트의 `coverage`)는 `null`이 아니라 0이다.
- `owners`는 `owner`별 전체 항목 수다(합은 `total`). `decisions` 통지도 포함하는 원본 집계다.
- `activity`는 `decisions` 통지를 제외한 처리할 일의 집계다: `status`, `total`, `owners{human, ai}`, 확인하지 않은 범주 `notChecked`.
  CLI·GUI의 남은 일 머리줄은 이 값을 사용한다. 알림만 남으면 `activity.status: clear`일 수 있다. 알림 이력을 읽지 못한 경우도 `notChecked`에 남겨 확인 완료로 오인하지 않는다.
- `notifications`는 읽지 않은 AI 활동 알림의 집계다: `status: checked|off|not_checked`, `total`, `attention`, `routine`, 종류별 `byKind`, 상태별 `byState`.
  읽지 못하면 세 수는 `null`이며 빈 알림으로 단정하지 않는다. 원본 `categories.decisions.items`와 사람의 확인 기록은 그대로다.
- `status`: `open`(`total` > 0), `clear`(모든 범주를 확인했고 항목 없음), `not_checked`(항목은 없지만 확인하지 않은 범주가 있음).
  이 값은 통지를 포함하는 전체 보고서 상태다. 처리할 일의 유무는 `activity.status`로 구분한다.
- `scope`: 완료 ChangeSet 수, 되돌려진 committed ChangeSet 수, 읽은 영향 후보 수, `erased_evidence` 수, 등록 파일 수, 열린 충돌 기록 수, suggested Edge 수, 장부 질문 수, managed 프로젝트 여부.
- `digest`: 남은 항목의 정체(범주마다 `status`, 항목마다 `changeSetId`·`nodeId`·`artifactId`·`path`·`kind`·`state`·`edgeId`·`conflictId`·`batchId`·`questionId`·`checkId`·`hitCount`·`runId`·`regression` 등)를
  정렬해 sha256한 앞 16자다. 두 번 실행한 결과의 `digest`가 같으면 그 사이 남은 일이 바뀌지 않은 것이다(반복 작업의 진척 확인).
- `itemKey`(항목마다): 범주와 항목이 무엇에 관한 것인지를 가리키는 필드(`changeSetId`·`nodeId`·`artifactId`·`path`·`kind`·`edgeId`·`conflictId`·`index`·
  `batchId`·`questionId`·`checkId`·`runId`·`decisionId`, `open_items.ITEM_KEY_FIELDS`)를 sha256한 앞 16자다(`item_key`). 진행 필드(`state`·`errors`·`errorKinds`·
  `implementationFreshness`·`hitCount`·`regression`)는 넣지 않아, 항목의 상태가 바뀌어도 키는 그대로다. `lag` 항목의 키는 Node의 것이라 용어가
  늘거나 줄어도 같다. `digest`는 이 키를 읽지 않고 용어를 읽는다.
- `itemKeys`: 보고서 전체 항목의 `itemKey`(충돌에 접힌 질문 `inConflicts` 포함), `lag` 항목의 용어 키(`lag_term_keys`: Node와 용어마다
  하나), `edited` `docs` 항목의 손편집 키(`docs_edit_keys`)를 정렬해 한 번씩 담는다. 기준선 게이트에서 `lag` 항목은 기준에 없던 Node나 용어가 있을 때만 새 항목이다: 용어 하나를 인정해 줄어든 항목은
  그대로 아는 항목이다. 접은 출력에도 전체가 남아, 어떤
  `--format json` 출력이든 그대로 `--baseline` 파일이 된다.
- `shown`: CLI가 출력한 범위(`--category`, `--owner`, `--details`). 아래 [접기와 필터](#접기와-필터)가 `categories`를 줄인다.
- `gate`는 `--fail-on`을 주었을 때만 있다. `failed`는 항목이 있는 고른 범주, `notChecked`는 확인하지 않은 고른 범주, `status`는 `passed|draft|failed`(아래). `--owner`를 주면 `owner`가 붙고 그 owner의 항목만 센다.
  `--baseline`을 주면 `baseline{digest, known, new}`가 붙는다: 기준 파일의 `digest`, 고른 범주(와 owner)의 항목 중 기준에 있던 수와 새 수다.

### 작업 범위로 나누기(finish·fix)

`finish`·`fix`는 같은 보고서를 작업 범위로 나눈다(`report/scope_gate.attribute`). 보고서와 `--fail-on` 판정은 바뀌지 않는다.

- 범위: 그 작업의 ChangeSet(마무리한 ChangeSet, 첫 호출의 `--include-change`로 포함한 ChangeSet, bind·Edge ChangeSet), 관찰·연결한 파일, 바꾼 Node.
- `unreviewed`·`stale`은 범위의 ChangeSet 항목만, `code`·`implementation`·`coverage`의 파일 항목은 범위 파일만, 그 밖의 항목(Node·ChangeSet 항목,
  `tests`, `conflicts`, `deferred`)은 범위의 ChangeSet이나 Node 것만 범위에 든다. `questions`, `edges`, `unguarded`는 들지 않는다.
  `lag`는 바꾼 Node, 범위 파일에 binding된 Node(`scope_gate.lag_bound`, `boundNodeIds`: `lag`만 센다)의 항목이거나 `lastSeenPaths`가 범위 파일과
  겹치는 항목이다. 그래서 `fix --why`로 끝내는 작업도 제 Node에 지연이 남으면 통과하지 못한다.
  `docs`는 `nodeIds`가 바꾼 Node와 겹치거나 경로·Artifact가 범위인 항목이다. 그래서 View Node를 바꾼 `finish`는 그 생성 문서를 다시 쓸 때까지 `done`이 아니다.
  범위 줄(`open_items.docs_line`)은 `edited`면 `read the hand edit (git diff …), carry what it decides into the Nodes by Proposal, then <render 줄>`이다.
- 결과는 `scopeGate`(범위 항목으로 본 루프 게이트 `code,implementation,coverage,tests,edits,lag,docs`), `projectGate`(이 문서의 `--fail-on loop` `gate`와 같음), `elsewhere{범주: 개수}`다.

## 접기와 필터

CLI 출력만 바꾼다(`open_items.fold_report`). `counts`, `owners`, `digest`, `itemKeys`, `gate`는 접기 전 전체 보고서의 값이다. GUI와 `finish`는
Core 함수를 직접 불러 모든 항목을 받는다.

- 접기: `questions`, `code`, `lag`, `docs`, `unguarded`, `edges`(`FOLDABLE`)의 항목이 10개(`FOLD_AT`)를 넘으면 앞 5개(`FOLD_ROWS`)만 남기고 범주에
  `folded: {total, shown, by, details}`를 붙인다. `by`는 전체 항목의 분포다: `code`·`docs`는 `state`별, `lag`는 층별, `unguarded`는 `type`별, `edges`는 `type`별과 층 쌍(`layers`, `L3->L2`)별,
  `questions`는 `state`별과 `blocking`별. `details`는 전부 보이는 명령(`inspan open-items --category code --details`)이다. JSON과 텍스트 모두 접는다.
- AI 활동 알림은 기본 텍스트에서 전체·주의·일반 수와 상태별 수를 요약하고 주의 기록을 5개까지 보인다. 현재 기록을 먼저, 같은 상태 그룹에서는 최신 기록부터 고른다. 일반 알림은 반복 행으로 펼치지 않는다.
  `--category decisions` 또는 `--details`는 전체 행을 보이며, JSON의 원본 `decisions.items`는 기본 출력에서도 유지한다. 중요한 변경은 superseded여도 주의 기록이다.
- `--details`: 접지 않는다.
- `--category NAME[,...]`(반복 가능, `any`는 전부): 그 범주만 출력한다. 이름 검사는 `--fail-on`과 같다.
- `--owner human|ai`: 그 owner의 항목만 출력한다. `--fail-on`과 함께 주면 게이트도 그 owner의 항목만 센다.

반복 작업은 시작할 때 `inspan open-items --format json`을 파일로 남기고(기준), `inspan open-items --owner ai --fail-on any --baseline <그 파일> --format json`이
0으로 끝날 때까지 돈다. 기준에 있던 빚은 루프를 실패시키지 않고, 루프가 새로 만든 AI 몫 항목만 실패시킨다(`gate.baseline.new`). `digest`가 두 번 연속 같으면 멈추고 남은 항목을 보고한다.

## 요약(`--summary`)

`--summary`는 접은 목록 대신 짧은 요약을 낸다(`open_items.summary_report`·`summary_text`). 보고서와 게이트는 같다.

- JSON: `{kind: "open_items_summary", status, total, counts, owners, decider, digest, activity, notifications, activityFirst, activityMore, notificationItems, notificationMore, notificationsShown, notificationDetails, gates{loop, merge, scan, cutover?}, gate?, first, more, details}`.
  `counts`는 항목이 있는 범주와 확인하지 않은 범주(`null`)만 싣는다. `gates`는 `loop`·`merge`·`scan` 게이트마다 `{failed, notChecked, status}`이고, `migration`이 `off`가 아니면 `cutover`도 포함한다.
  `--fail-on`을 주면 `gate`(위와 같은 모양)가 붙고 종료 코드도 같다. `first`는 `SUMMARY_ITEMS`(5)개까지의 `{category, owner, line, next}`다:
  범주마다 첫 항목을 먼저 고르고 남는 자리는 보고서 순서로 채운 뒤 보고서 순서로 싣는다. `line`은 텍스트 출력의 항목 줄과 같다.
  `more`는 나머지 수, `details`는 전부 보는 명령이다. 기존 `first`·`more`와 원본 수는 유지한다.
  `activityFirst`·`activityMore`는 알림을 뺀 작업 목록이고, `notificationItems`는 기본 주의 알림 앞 5개다. 명시한 범주에서는 일반 알림도 후보로 고른다.
  `notificationMore`는 남은 알림 수, `notificationsShown`은 알림 표시 여부, `notificationDetails`는 전체 기록 명령이다.
  `itemKeys`는 없으므로 `--baseline` 파일로는 전체 `--format json` 출력을 쓴다.
- 텍스트: `Open items: 18 (edges 17, pending 1); for you 1, for the AI 17`, `Gates: loop passed, merge passed, scan passed`, AI 알림은 별도 `AI notifications: 21 unread (…)` 줄이다. 작업 항목마다
  `  - <범주>: <줄>`, 끝에 `  … N more: inspan open-items`(나머지가 없으면 `  commands: …`)와 `--fail-on`이면 `Gate --fail-on …: <status>`.
- `--category`·`--owner`는 표시할 작업·알림 후보를 줄이고 집계는 전체 값을 유지한다. `--details`와는 함께 줄 수 없다(`INVALID_INPUT`).

## 텍스트 출력

기본 출력은 첫 줄에 `activity`의 합계와 알림을 뺀 범주별 수(`Open items: 3 (unreviewed 2, stale 0, code 1, implementation not checked, edges 0)`)를
쓰고, 처리할 일이 있으면 둘째 줄에 `activity.owners`의 몫별 수(`  for you to decide 2, for the AI to do or prepare 1`)를 쓴다. 그 뒤 범주마다 제목과 수, 처리 방법 한 줄, 항목마다 한 줄 설명과 그 아래 `next` 명령을 쓴다. 판단이 필요한 항목의 설명 끝에는 누가 판단하는지가 붙는다(`strict`는 ` (for you to decide)`, `balanced`는 ` (the AI decides; it asks you when unclear)`, `autonomous`는 ` (the AI decides)`). `code` 범주의 한꺼번에
처리하는 명령은 `all at once:`로, `implementation` 범주의 창과 바뀐 파일 범위는 수 아래 한 줄
(`checked 1 ChangeSet(s) down to <chg>, the newest implementation-layer change whose check has no error of its own; changed files from git since <oid> (2)`)로
쓴다. `implementation`의 파일 항목은 `src/helper.py [unregistered_change]`, `src/app.py (a_…) [stale_observation: changed]`, `src/loose.py (a_…) [unbound_file]`이고
ChangeSet 항목은 `<chg> [incomplete: node_without_code 1]`이다. `coverage`는 수 아래 한 줄에 범위
(`checked 3 code file(s) under . from git and 4 Node(s) of L3, L4, L5, L6 (draft, review, approved); confirmed bindings only`)를 쓰고
항목은 `src/helper.py [unmanaged_file]`, `src/loose.py [unbound_file]`, `ARC-008 n_… [node_without_code: suggested only]`이고 그 아래 `next` 명령이다. `conflicts` 항목은 `BR-002 cf_stock 'available stock formula' at /content/formula [open: 2 readings]`, `BR-003 n_… x-conflicts/1 [malformed: <problem>]`이다.
`pending` 항목은 `design/t10.prepared.json chg_… [approval_required] <요약>`이다. 중요 값을 깨면 괄호 안에 `, important KEY PATH`가,
`stale`이면 `: <staleReason>`이 붙는다. `decideArgv`가 있는 항목은 `next` 아래 `decide: <명령>`을, `applyArgv`가 있으면 그 아래 `then apply: <명령>`을 쓴다.
미등록 파일의 ChangeSet을 고르지 않았으면(`owing`) 범위 줄 아래에
`nothing says which ChangeSet an unregistered file was written for, so no command picks one (still owing code: <chg> (<key> <title>), …; the newest ChangeSet …, <chg>, owes none). …`를
쓴다(최신 ChangeSet 구절은 그것이 빚진 목록에 없을 때만). 꺼진 범주(`off`)는 첫 줄과 본문
모두에서 뺀다. 확인하지 않은 범주는 `not checked (<reason>: <message>)`다. `questions`는 수 아래에 `ledger: <path> (revision N)`을 쓰고, 항목은
`b_access q_days [open, blocking] <질문 글 160자까지>`다. 합친 목록이면 `ledgers: N, their questions merged …`와 장부마다
`- <path> (revision N, M question(s))`, 읽지 못한 장부(`not read: …`), 빠진 질문(`N left out: …`)을 쓰고, 여러 장부에 있는 항목은
`(in N ledgers)`를 붙인다. 충돌에 접힌 질문은 `N more listed under conflicts (the same decision): q_x in KEY cf_x`이고, 그 충돌 항목은
`[open: 2 readings, question q_x]`와 `next` 아래 `then relink: <명령>`이다. 접힌 범주는 남긴 항목 뒤에 `… 188 more of 193 (unobserved 190, changed 3): inspan open-items --category code --details`를
쓴다. `--owner`로 항목이 줄어든 범주의 제목은 `<제목>: 3 for the AI (5 in all)`이다. `--fail-on`을 주면 마지막 줄이 `Gate --fail-on <범주>[ --owner <owner>]: passed|draft|failed (<실패한 범주>; not checked: <확인하지 않은 범주>)`다. `--baseline`이면 괄호 끝에 `baseline <digest>: N known, M new`가 붙는다.

## `--fail-on`과 종료 코드

`--fail-on`은 범주 이름(`questions`, `unreviewed`, `stale`, `code`, `lag`, `docs`, `implementation`, `coverage`, `tests`, `rules`, `unguarded`, `conflicts`, `edges`, `deferred`, `pending`, `edits` 등 `open_items.CATEGORIES`),
게이트 별칭 `loop`·`merge`(`GATE_ALIASES`, 아래)와 `any`(모두)를 받는다. 쉼표로 묶거나 여러 번 줄 수 있다.
모르는 이름이나 빈 값은 아무것도 읽기 전에 `INVALID_INPUT`이다. `gate.status`는 셋 중 하나다.

### 루프 게이트와 머지 게이트

| 별칭 | 범주 | 누가 쓰나 |
| --- | --- | --- |
| `loop` | `code,implementation,coverage,tests,edits,lag,docs` (`project.MANAGED_GATE`) | `finish`·`fix`의 게이트(`scopeGate`·`projectGate`), init `next`의 인계 전 게이트. 세션 자기 작업의 결과다 |
| `merge` | `loop` + `questions,conflicts,deferred,rules,drafts` (`project.MERGE_GATE`) | CI(`inspan guard ci` 워크플로의 `--fail-on merge --no-ledger`). 보호 브랜치가 기다리는 사람의 결정과 규칙 hit까지 본다 |
| `scan` | `questions,conflicts,scan,drafts` (`project.SCAN_GATE`) | 스캔 장부와 골격·draft 정리 |
| `cutover` | `questions,estimates,conflicts,important,decisions,scan,migration,drafts` (`project.CUTOVER_GATE`) | 이관 임계값, 파일 coverage와 사람의 표본 감사 |

`unreviewed`·`stale`·`edges`·`unguarded`·`pending`은 어느 게이트에도 없고 `any`에만 든다. `edits`는 승인을 건너뛴 직접 편집이라 두 게이트 모두 고른다(owner `human`).

### 기준(`--baseline`)

`--baseline FILE`은 `--fail-on`과 함께만 쓴다. FILE은 이전 `inspan open-items --format json` 출력이고, 그 `itemKeys`를 읽는다. 기준이 있으면
고른 범주는 `itemKey`가 기준에 없는 항목이 있을 때만 실패한다. 결과의 `gate.baseline`은 `{digest, known, new}`다. `digest` 하나로는
항목을 나열할 수 없어서 기준은 digest가 아니라 파일이다. 읽을 수 없거나 JSON이 아니거나 `itemKeys`(문자열 목록)가 없는 파일은
아무것도 읽기 전에 `BASELINE_UNREADABLE`(종료 2, `action: fix_input`)이다.

| `gate.status` | 뜻 | 종료 코드 |
| --- | --- | --- |
| `failed` | 고른 범주 중 하나 이상에 항목이 있음(`failed`) | 1 |
| `draft` | 항목은 없지만 고른 범주 중 확인하지 않은 것(`not_checked`)이 있음(`notChecked`). 통과가 아니라 검증이 덜 된 초안이다 | 0 |
| `passed` | 고른 범주를 모두 확인했고 비었음 | 0 |

확인하지 않은 범주는 실패시키지 않는다. 예를 들어 Git이 없는 CI에서 `--fail-on any`는 `implementation`이 `notChecked`에 남아
`draft`로 끝난다. 이 범주까지 검증하려면 `--changed-file`이나 `--base`를 함께 준다. `coverage`는 Git이 없어도 확인하므로
managed 프로젝트에서는 `draft`가 아니라 `failed`나 `passed`다(managed가 아니면 꺼져 있어 늘 통과). 장부가 없으면 `questions`도 꺼져 있어 통과하고,
열린 질문이 있는 장부를 찾거나 받으면 `any`가 실패한다. 최신 장부를 고르지 못하면(포크 등) `questions`는 `notChecked`라 `draft`다. CI가 실행 폴더에 따라
달라지지 않게 하려면 `--no-ledger`나 `--ledger`/`--index`를 준다. `--fail-on`이 없으면 항목이 있어도 종료 코드는 0이다.

| 코드 | 의미 |
| --- | --- |
| 0 | 보고 성공. `--fail-on`이면 고른 범주에 항목이 없음(`passed` 또는 `draft`) |
| 1 | `--fail-on`으로 고른 범주에 항목이 있음(`failed`). 결과는 stdout에 그대로 나온다 |
| 2 | 입력·저장소·모델 오류(stderr의 `{"error": {code, message}}`) |

```bash
# CI: 남은 일이 하나라도 있으면 실패. Git을 읽지 못하면 implementation은 확인하지 않고 draft로 보고한다
inspan open-items --fail-on any --base origin/main --format json > open-items.json
# managed 프로젝트의 루프 게이트(인계 전): 낡은 관찰, 설계 지연, 낡거나 손편집한 생성 문서, 구현 확인 오류, 등록·연결이 빠진 코드, 실패한 테스트 실행, Core 밖 편집이 있으면 실패
inspan open-items --fail-on loop
# 머지 게이트(`inspan guard ci`가 워크플로에 넣는 단계): 루프 게이트에 열린 충돌, 사후 검토, 규칙 hit까지
inspan open-items --fail-on merge --no-ledger
```

managed 프로젝트의 게이트에 `code`가 드는 이유: 고친 등록 파일을 커밋했거나 Git이 없으면 `implementation`은 그 파일을 바뀐 파일로
보지 않아, 낡은 관찰은 `code`에만 남는다. 게이트는 한 체크아웃의 그 순간 상태만 보므로, 위임한 에이전트가 모두 끝나고 그 작업을 병합한 뒤
메인 체크아웃에서 실행한다([연결 흐름](code-linking.md#managed-프로젝트의-연결-흐름)). 서브에이전트가 보고한 "확인 통과"는 게이트를
대신하지 않는다([위임 규칙](code-linking.md#서브에이전트에-위임할-때)).

## 오류

| 코드 | 언제 |
| --- | --- |
| `INVALID_INPUT` | `--base`와 `--changed-file`을 함께 줌, `--fail-on`의 모르는 이름, `--fail-on` 없는 `--baseline`, `--summary`와 `--details`를 함께 줌 |
| `BASELINE_UNREADABLE` | `--baseline` 파일을 읽을 수 없거나 `itemKeys` 목록이 없음 |
| `INVALID_FILE_PATH` | `--changed-file`이 정규화된 앱 상대 경로가 아니거나 `.inspan`·`.git` 안(`implementation-check`와 같은 규칙) |
| `UNKNOWN_CHANGESET`, `HISTORY_UNAVAILABLE` | `--since`가 없는 ID이거나 committed가 아닌 ChangeSet |
| `NOT_GIT_WORKTREE`, `INVALID_COMMIT`, `GIT_READ_FAILED` 등 | `--base`를 주었는데 Git을 읽지 못함 |
| `INVALID_MODEL` | 현재 모델이 구조 검사를 통과하지 못함. `inspan validate`로 원인을 본다. 확정 순환은 validate처럼 경고일 뿐 막지 않는다 |
| `STORE_BUSY`, `RECOVERY_REQUIRED` | 다른 쓰기가 진행 중이거나 미완료 트랜잭션이 있음(다른 조회와 같다) |

ChangeSet 하나의 이력을 읽지 못하는 것은 오류가 아니라 `stale`의 `unreadable` 항목이다(위).

## 읽기 전용

읽기 게이트 하나 안에서 모델·이력·처리 기록·관찰 기록·테스트 실행 기록과 등록 파일의 바이트를 읽는다. 모델, 기록,
앱 파일, Git 어느 것도 쓰지 않고 `--out`도 없다. 테스트를 실행하거나 Edge를 확정하지 않는다. `authority: report_only`는
Core의 승인·적용 규칙이 아니라는 뜻이며, CI가 실패시키는 것은 `--fail-on`을 고른 호출자의 결정이다.

## 성능

모든 ChangeSet을 한 번의 이력 읽기(`HistoryQuery.committed_changes`), 한 번의 의존 문맥 색인, 한 번의 바뀐 파일 계산과
한 번의 테스트 실행 기록 읽기로 처리한다. 영향 후보가 있는 ChangeSet은 저마다 그 저널을 한 번 읽고 검사한다(`impact-review
show`와 같은 `committed_snapshot`. 한 `HistoryQuery` 안에서는 저널마다 한 번이다). 완료 ChangeSet 301개인 두 합성 프로젝트에서
측정한 값(프로세스 시작 포함, Git 없음):

| 측정 | 시간 |
| --- | --- |
| 드문 모델(영향 후보 64개가 ChangeSet 61개에): `inspan open-items --format json` | 1.28–1.43초 |
| 같은 프로젝트, `--changed-file`과 `--since <가장 오래된 ChangeSet>`으로 ChangeSet 300개 모두 구현 확인 | 1.2–1.4초 |
| 같은 프로젝트, 함수 `open_items`만 | 1.15초 |
| 빽빽한 모델(영향 후보 1,200개가 ChangeSet 300개에 4개씩): `inspan open-items --format json` | 3.6–3.8초 |
| 같은 빽빽한 모델, 함수 `open_items`만 | 3.3초 |
| 같은 빽빽한 모델: `inspan report design-status` | 4.3초 |
| 비교: ChangeSet마다 `get_impact_reviews`를 부를 때(드문 모델) | 219초 |
| 비교: `inspan log --limit 1` | 0.73초 |

남은 시간은 대부분 Core 저널의 스키마 검사다. 드문 모델에서는 이력 읽기와 `check_model`이, 빽빽한 모델에서는 후보가 있는
ChangeSet마다의 저널 검사(`ReviewStatus.status` → `committed_snapshot` → manifest와 스냅샷 검사)가 대부분이다. 그래서 시간은
후보가 있는 ChangeSet 수에 비례한다. Git이 있으면 `lag`가 Git 읽기를 더한다: working tree에 `git grep -l -w -F`(용어를 가진 파일만 읽음), `rev-list` 한 번,
첫 anchor에 `git grep`, 그 뒤 anchor마다 `git diff --raw`와 바뀐 파일에만 `git grep`, 찾은 blob을 한 번씩 읽는 `cat-file --batch`
(실제 프로젝트 사본, Node 73개·anchor 9개에서 `vanished` 0.4초). 보고서의 `--no-drift`는 이 읽기를 건너뛴다. GUI의 `HistoryCache`는 메모리를 위해 저널 내용을 최근 ChangeSet 4개분만 들고 있으므로
`/api/open-items`도 요청마다 이 검사를 다시 한다. 전체 플로우 탭(`/api/overview`)은 남은 일을 계산하지 않는다(아래).

## 보고서와 GUI

- `inspan report design-status`의 「남은 일」(Open items) 절이 같은 목록이다. 범주별 수와 합계, 구현 확인의 창, 범주·ChangeSet·대상·
  상태·다음 명령의 표(50행까지, 나머지는 수만)를 싣는다. 합계와 작업 표에서 `decisions`를 빼고 AI 활동 수·주의 기록·전체 조회 경로를 별도로 싣는다. 보고서의 명령에는 `--project`가 없다. `--no-drift`이면 Git을 읽지 않으므로
  `implementation`, `lag`, managed 프로젝트의 `coverage`는 `not_checked`(`DISABLED`)다. 꺼진 `coverage`는 수와 표에서 뺀다. 모델이 최종 검사를 통과하지 못하거나 이력을 읽지 못하면 절은 계산하지 않은 까닭만 쓴다.
  보고서와 같은 집계(`design_overview.collect`)는 GUI 전체 플로우 탭에서 남은 일을 계산하지 않는다. 그 탭의 남은 일 카드는
  `/api/open-items`를 따로 읽는다(`with_open_items`는 보고서와 저장한 보고서의 최신 여부 계산만 켠다). [보고서 계약](report.md)
- `inspan gui`의 연결 탭 Home과 전체 플로우 탭이 같은 「남은 일」 카드(`open-items.mjs`)를 그린다. 남은 일의 출처는 이 명령 하나다.
  - `GET /api/open-items`: `result`는 이 JSON에서 범주의 `items`·`next`를 뺀 것(원본 수, `status`, `owners`, `activity`, `notifications`, 범주의 상태·까닭·범위)이고,
    알림을 뺀 작업은 `work.human`·`work.ai`에 `{total, offset, byCategory, folded, listed, rows}`로 각 10행까지 싣는다. 한 묶음에서 `questions`·`code`·`lag`·`docs`·`unguarded`·`edges`
    항목이 10개를 넘는 범주는 `folded`의 한 항목 `{category, total, by, details, next}`가 되고 그 행은 `rows`에 넣지 않는다(`listed`는 접지 않은 행 수).
    `?who=human|ai&offset=N`이면 그 묶음만 50행씩, `&category=NAME`을 더하면 그 범주만이다
    (`offset`이나 `category`만 주면 `INVALID_INPUT`). 기본 `notificationItems{total, listed, offset, rows}`는 주의 알림을 10행까지 따로 싣고,
    `?who=human&category=decisions&offset=N`은 일반 알림도 포함해 읽지 않은 전체 알림을 읽는다. 알림 행의 명령은 전체 기록 조회이며 읽음 처리를 하지 않는다. 질문은 서버의 장부(`--ledger`로 준 것이나 따라가는 것)에서 캐시한 출처 지도로 읽는다(CLI와 같은 행).
    장부가 없으면 `off`, 마지막으로 찾은 결과가 고르지 못한 것이면 그 까닭으로 `not_checked`, 읽을 수 없으면 `LEDGER_UNREADABLE`이다. 답은 16,384바이트까지이고, 넘으면 긴 묶음의 끝 행부터 다음 쪽으로 넘긴다(`total`은 그대로). 사람 행의 `command`는 영향 후보면 `record` 한 줄, 그 밖은 `next`다. `gui`에는 카드 명령과 `--fail-on any` 명령.
  - 카드는 「내가 할 일」과 「AI에게 맡길 일」 두 묶음이다. 사람 행은 명령을 복사하고, 제안 Edge 행은 검토 탭을 연다. AI 행은 그 항목을
    맡기는 한 문장 요청(화면 언어. `inspan open-items` 줄과 대상, 할 일)을 복사하고, 묶음 머리에서 전부 맡기는 요청도 복사한다.
    AI 몫의 판단 항목은 판단해 달라는 요청이고, `askWhenUnclear`이면 애매할 때 먼저 물어 달라는 말이 붙는다. 묶음마다 10행이고 넘치면 "전체 N ›"으로 50행씩 넘긴다.
  - 머리의 합계는 `activity.status: clear`일 때만 「남은 일 없음」이고, 그 밖에는 항목 수와 확인하지 않은 범주 수(`0개 남음 · 1개 확인 안 함`)다.
    확인하지 않은 범주는 까닭과 함께 한 줄로 남는다(관문의 `draft`와 같은 뜻). 꺼진 `coverage`는 확인 안 함으로 세지 않는다.
    AI 활동은 작업 묶음 아래에서 수와 주의 기록을 보여 준다. 중요 값의 전후 값·이유·근거·복구 불가 표시를 남기고, 긴 미리보기의 원본은 전체 기록 명령으로 읽는다.
  - 열린 `conflicts` 항목은 「내가 할 일」에 들고, 행은 질문(주제·경로·각 해석과 출처)과 `inspan get` 명령을 복사한다. `malformed` 항목은 다시 쓰라는 AI 요청이다.
  - 장부 질문 행은 글, 상태 배지, batch 링크(Focus)와 `bulk map` 명령이다. `stale` 질문은 다시 연결하라는 AI 요청이다.
  - 접힌 범주는 행 하나다: 수와 분포, 범주의 일괄 명령(없으면 `details` 명령) 복사, 그 범주만 넘기는 "전체 N ›".
  - `docs` 항목(대상 `경로 · 상태`)은 다시 쓰라는 요청이고, `edited`는 편집을 Node로 옮긴 뒤 다시 쓰라는 「내가 할 일」(AI 결정 모드면 AI 몫)이다.
  - `coverage` 항목은 「AI에게 맡길 일」에 든다: 미등록 파일 행은 등록 요청, Node 행은 구현 확인을 보고 연결을 준비하라는 요청이다.
  - 명령에는 앱 폴더의 `--project`가 붙는다. 카드는 아무것도 실행하거나 쓰지 않으며, AI 요청에도 승인·적용은 넣지 않는다. [GUI 문서](gui.md)

## 질문 답, draft 정리와 코드 이관

각 행은 처리 경로 `route`를 가진다: `answers`(questions·estimates·conflicts·drafts), `ai_decidable`
(unreviewed·stale·edges·deferred·pending), `work`(code·lag·docs·implementation·coverage·tests·rules·unguarded·scan),
`human_only`(기본 범위의 important·edits·decisions·migration). 실제 담당은 `owner`와 `aiScope`를 함께 읽는다.
`all`의 migration 감사와 보호된 승인은 AI 결정 경로가 생기며, 사람의 확인 기록은 위임되지 않는다.
답할 수 있는 행에는 `answerTemplate`, 다시 연결해야 할 장부 질문에는 `answerVia: relink`가 붙는다.
`route`·템플릿·나이 숫자는 itemKey에 들어가지 않는다.

`drafts`는 모든 초안을 보여 주되 게이트는 `due`, `estimate_due`, `hold_expired`, `hold_invalid`,
`hold_exhausted`만 센다(`gate.selected.drafts`). baseline에는 Node·구간 시작·실패 상태의 보조 키를 남기므로
fresh→due와 새 구간의 기한 초과를 새로운 일로 구분한다. 같은 상태의 나이 증가만으로 digest가 바뀌지 않는다.

추정 Node의 lag·coverage·규칙 hit·unguarded 진단은 범주의 `advisory`에 두고 counts·gate·digest에서 제외한다.
`questions`가 장부 읽기 실패로 not_checked여도 모델 차단 질문을 함께 보이며 그 질문은 게이트를 실패시킨다.

`--category scan`은 범주 하나이고 `--fail-on scan`은 별칭이다. cutover는 owner·baseline으로 좁히지 않으며
scan 장부가 필요하다. 추정 비율·L0–L2 추정 비율·비차단 질문 수가 한도 안이면 cutover가 고른 estimates는
세지 않는다(`selected.estimates: beyond_migration_limits`). estimates를 직접 지정하면 전부 센다.
파일 coverage를 계산하지 않은 요약은 migration이 partial이므로 cutover를 passed로 표시하지 않는다.

[입력 형식·보류 효력·임계값·감사의 상세 계약](scan-workflow.md)과
[쉬운 작업 가이드](../guide/ko/scan-workflow.md)를 참고한다.
