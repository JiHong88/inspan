# 기존 코드의 설계 복원, 질문, draft 정리와 이관

코드를 읽었다는 사실과 그 코드의 의도를 확정했다는 판단은 다르다. Inspan은 파일 인벤토리에서 출발해
설계의 골격을 먼저 정하고, 추정에는 질문을 남기며, draft를 정리한 뒤 이관 조건을 확인한다.
Core는 LLM을 호출하지 않는다. host AI가 의미를 해석하고 Proposal을 만들며, Core가 근거 형식·참조·승인·기록을 검사한다.

쉬운 사용 절차: [한국어 가이드](../guide/ko/scan-workflow.md) · [English guide](../guide/en/scan-workflow.md).
명령별 세부 사항: [scanner](scanner.md), [bulk input](bulk-input.md), [open-items](open-items.md),
[승인](operation-approval.md), [데이터 계약](contracts.md).

## 1. 인벤토리와 골격

```bash
inspan scan inventory . --out design/inventory.json
inspan scan outline design/inventory.json --depth 3 --out design/outline.json
inspan scan index design/inventory.json --out design/index.json
```

`scan outline`은 경로별 책임을 생각하기 위한 제한된 크기의 개요다. 제목을 의미적으로 정하거나 모델을 쓰지 않는다.
host AI가 인벤토리와 실제 코드를 읽고 L0의 프로젝트 개념과 L1의 책임 영역을 먼저 제안한다.

| 주석 | 위치와 내용 |
| --- | --- |
| `x-skeleton` | L0: `inventoryHash`, L1 영역의 `domains`, 용어 `terms`. L1: 영역 `slot`, 소유 파일 `modules`, 이후 만들 설계의 `plan` |
| `x-slot` | L2–L6 Node가 채우는 plan slot ID. Core가 `skeleton:<slot>` 근거에서 연결한다 |
| `skeleton:outside` | 골격 밖의 설계가 필요한 경우 연산에 명시하는 근거 |

plan 항목은 `slot`, `layer`, `type`, `title`과 선택적인 `modules`, `cardinality`를 가진다.
`cardinality: one`은 같은 slot을 여러 live Node가 채우는 것을 막는다. `many`는 여러 항목을 허용한다.
폴더 소유권이 겹치거나, 알려지지 않은 slot을 쓰거나, 채워진 slot을 골격에서 제거하면 Core가 진단한다.
골격을 바꾸거나 폐기·삭제하는 요청은 `skeleton_change`다. `standard`에서는 사람이 터미널에서 승인하고, 유효한 `all`에서는 AI가 이유·근거를 기록해 승인한다.
골격 적용 후 L0/L1 Node는 별도 `transition_node` Proposal로 `draft`에서 `review`로 올린다.
이 승격은 일반 승인 정책을 따르며, 내용 batch를 시작하기 전에 골격 자체의 초안 상태를 정리한다.

내용 batch는 기존 골격을 참조한다. 골격 변경과 내용 확장을 같은 batch로 섞지 않는다. 스캔 Proposal은
`--inventory`·`--index`로 검증하고 `scan:sf_…` 근거의 실제 파일·식별자와 출처 최신성을 확인한다.
명시적 근거로 설명할 수 없는 결론은 `inferred`와 열린 추정 질문으로 남긴다.

## 2. lifecycle과 standing

`lifecycle`은 저장된 작업 상태다. `standing`은 읽을 때 계산하는 설계의 확정 정도다.

| standing | 조건 | 구현 작업의 취급 |
| --- | --- | --- |
| `confirmed` | lifecycle이 `review` 또는 `approved` | 확정된 설계로 참조 |
| `draft` | draft이며 열린 구조화 추정 질문 없음 | 작성 중인 설계로 참조 |
| `estimate` | draft이며 열린 `x-inferred` 항목 존재 | 참고와 질문으로 취급; 코드와 다르다고 설계를 자동으로 맞추지 않음 |
| `deprecated` | lifecycle이 deprecated | 현재 설계 대상에서 제외 |

`content.x-inferred`는 항목 배열이다. 각 항목의 필수 필드는 `id`(`qi_…`), `status`, `blocking`,
`guess`, `question`이다. `path`와 `source: {kind, ref}`, `owner: human`을 선택적으로 둔다.
답한 항목은 `status: resolved`, `resolution: {text, sources, decidedBy?}`를 보관한다.
자유 문자열·자유 객체 형태의 과거 주석은 legacy 경고 대상이며 구조화 질문으로 간주하지 않는다.

차단 질문은 `questions`, 비차단 질문은 `estimates`에 나온다. 모델 질문은 장부를 읽지 않아도 보인다.
`owner: human` 질문은 `standard`에서 사람이 답하고, 유효한 `all`에서는 AI가 자기 결정으로 답할 수 있다. 열린 추정을 가진 Node는 review로 승격할 수 없다.
추정에서 생긴 코드 누락·규칙 위반·설계 지연은 해당 범주의 `advisory`로 구분하고 구현 게이트를 실패시키지 않는다.

## 3. 질문에 답하기

```bash
inspan open-items --category questions,estimates,conflicts --details --format json
inspan answers design/answers.json --out design/answers-1.proposal.json
inspan change design/answers-1.proposal.json
```

보고서의 `answerTemplate`를 복사해 결정, 이유, 확인한 근거를 채운다. `itemKey`가 현재 행을 식별한다.
템플릿 자리표시자가 남으면 `ANSWER_PLACEHOLDER`, 이미 닫힌 항목이면 `skipped: not_open`이다.
답은 Node별 update 연산으로 묶이고 한 파트는 기본 최대 50개 답이다. 남은 `remaining`을 반복 처리한다.
충돌은 선택한 reading과 실제 설계 값의 변경을 함께 설명한다.

적용된 batch에 남은 비차단 장부 질문(`carried`)은 해당 batch의 Node로 답하거나 옮길 수 있다.
`move`는 질문을 닫지 않고 모델에 보관한다. 적용 전 질문과 stale 장부 복사본의 경로는 `answerVia: relink`이며
batch Proposal을 고친 후 다시 연결한다. GUI source-map 행에는 답 작성에 필요한 `batchNodeIds`가 없으므로 CLI 보고서를 사용한다.

AI 결정 모드에서는 `--ai ai:<name>`을 사용한다. 답의 근거는 `scan:` 참조, `path@commit`,
`intake:<brief>#q_…` 같은 검증 가능한 형식으로 기록한다. 답을 담은 Proposal도 기존 compile→prepare→approve/apply 경로를 따른다.
열린 질문·충돌을 숨기거나 마지막 confirmed 테스트 binding을 없애는 것은 일반 답과 다른 승인 사유를 만든다.

## 4. draft 정리와 보류

```bash
inspan open-items --category drafts --details --format json
inspan answers design/settle.json --max-ops 20 --out design/settle-1.proposal.json
inspan change design/settle-1.proposal.json
```

`settle` 입력은 `items` 답 입력과 함께 쓸 수 없다. 각 항목은 `nodeId`, 현재 `revision`, `action`, `reason`을 가진다.

```json
{"settle": [{"nodeId": "n_example", "revision": 3, "action": "promote", "reason": "실제 구현과 요구사항을 확인함"}], "to": "review"}
```

| action | 결과와 제한 |
| --- | --- |
| `promote` | draft→review. `to: approved`는 이미 review인 Node에 적용 |
| `deprecate` | 확정 이력이 있는 draft를 폐기. 한 번도 확정되지 않은 초안은 `DEPRECATE_NEVER_CONFIRMED`; trash로 정리 |
| `trash` | 참조가 없어야 삭제 가능. `into`가 있으면 Edge·View·Artifact 참조를 live 대상에 옮기는 일반 연산을 포함 |
| `hold` | `hold: {reason, until?}`로 draft 판단을 보류. estimate는 먼저 질문에 답해야 함 |
| `merge` | `SETTLE_MERGE_SEPARATE`; 책임·참조 분배를 명시하는 별도 restructuring Proposal 사용 |

파트는 실제 승인 요구가 같은 항목을 묶는다. 참조 이동도 `--max-ops` 한도에 포함한다. 사람 터미널 전용 변경,
중요 값·골격 변경은 별도로 안내한다. 다른 대기 요청에 묶인 Node는 제외한다. revision이 달라진 판단은
`SETTLE_STALE`; `--drop-stale`는 이를 보고하고 제외한다. 거부 항목이 있으면 부분 Proposal을 쓰지 않는다.

나이는 날짜가 아니라 draft 구간 시작 뒤 커밋된 ChangeSet 수다. `approval.drafts.graceChangeSets` 기본값은 20,
`maxHoldChangeSets` 기본값은 100이다. grace 안에 다시 draft가 되거나 구간 종료 변경을 rollback하면 시작 나이를 이어 받는다.

| 상태 | 의미 | drafts 게이트 실패 |
| --- | --- | --- |
| `fresh`, `estimate` | grace 이하 | 아니오 |
| `due`, `estimate_due` | grace 초과 또는 확인할 수 없는 구간 | 예 |
| `held` | 유효한 보류 | 아니오 |
| `hold_expired` | 기다리던 질문 해결 또는 confirmed 구현 binding 생성 | 예 |
| `hold_invalid` | 현재 구간의 승인된 update에서 온 보류가 아니며 이미 기한 초과 | 예 |
| `hold_exhausted` | heldSince 뒤 최대 ChangeSet 수 초과 | 예 |

`x-draftHold.changeSetId`·`heldSince`는 Core가 찍고 Apply가 다시 검사한다. 보류 사유를 바꿔도 같은 구간의
`heldSince`를 유지하므로 무제한 연장되지 않는다. `until.kind`는 `implementation`, 같은 Node의 열린 질문을 가리키는
`question`, 외부 티켓 같은 `external`이다. restore·repair로 되살아난 보류는 이력 조건을 다시 만족해야 한다.
구현을 기다리는 대상의 key가 바뀌어도 `keyAliases`가 이전 key를 가리키면 같은 Node의 구현 binding을 확인한다.
기한 완화는 `approval.drafts`의 승인 변경이다. `standard`에서는 사람 터미널 승인이 필요하고, 유효한 `all`에서는 AI 승인 경로를 따른다. 기본 보류 승인은 기존 strict/balanced/autonomous 정책을 따른다.

## 5. scan과 cutover 게이트

```bash
inspan open-items --fail-on scan --ledger design/ledger.json
inspan config migration on --legacy-root legacy/
inspan open-items --fail-on cutover --ledger design/ledger.json --details
inspan audit start --seed migration-review --by reviewer
inspan audit record EX-001 --verdict pass --by reviewer
```

`scan`은 비어 있거나 넘친 slot, 덮이지 않은 폴더, 미완료·미연결 batch, 분기한 장부, 전달되지 않은 AI 판단,
아직 정리되지 않은 slot을 모은다. `--category scan`은 이 범주 하나를, `--fail-on scan`은
`questions,conflicts,scan,drafts`를 선택한다. `loop`는 작업 범위의 구현 완료, `merge`는 프로젝트의 병합 조건이다.

코드 이관은 `config.migration`의 journal로 승인된 설정만 사용한다. `legacyRoots`는 앱 상대 폴더이며,
cutover는 추정 비율, 골격 밖 비율, 파일 coverage, slot 채움, 비차단 질문, 품질 진단, 표본 감사를 함께 본다.
기본 임계값은 전체 추정 10%, L0–L2 추정 0%, 골격 밖 5%, 파일 coverage 98%, slot 채움 100%,
비차단 질문 20개, 감사 표본 30개, 감사 fail 0개다. 품질 한도는 중복 제목 10개, 피해야 할 용어 0개, 초과 slot 0개다.

cutover는 `questions,estimates,conflicts,important,decisions,scan,migration,drafts`를 검사한다.
추정 관련 지표가 한도 안이면 cutover가 선택한 estimates는 허용하지만, `--fail-on estimates`를 직접 지정하면 모두 센다.
cutover에는 `--owner`, `--baseline`, `--no-ledger`를 함께 쓰지 않는다. 파일 coverage를 생략한 요약의 판정은 최대 `draft`다.

감사는 scan 출처의 Node에서 결정적으로 표본을 뽑는다. `standard`에서는 사람이 자기 터미널에서 시작·판정한다. 유효한 `all`에서는 `audit start`·`audit record`에 `--ai NAME --reason TEXT --evidence REF DESC`를 주어 AI가 판단한다. AI 기록은 `startedVia`·`recordedVia: ai_decision`, `startedBy`·`recordedBy: ai:<이름>`, `scope: all`, 이유·근거를 담으며 사람 감사로 표시하지 않는다.
표본의 설계 내용이 달라지거나 사라지면 자동 fail이며, 모집단이 기준보다 커지거나 현재 auditSize가 요구하는 표본 수보다 기존 표본이 작으면 다시 표본을 뽑도록 알린다.
감사 기록은 `.inspan/audits/`에 append-only로 쓴다. Apply의 snapshot·requestHash 밖에 있으며 rollback 대상이 아니다.
영구 삭제는 해당 감사의 Node 정보도 소거한다.

레거시 파일에만 있던 용어의 lag는 해당 slot이 이관되기 전에는 `migration.legacy_lag`로 묶는다.
새 코드로 이관된 뒤 발생한 누락은 일반 lag이며, 관찰 기록이나 보류만으로 사라지지 않는다.

## 6. 저장·호환성·구현 경계

저장 데이터의 `schemaVersion`은 `0.0.1`이며 패키지 버전과 별개다. 구조화 질문, 골격, 보류, 이관 설정, 감사 필드를 지원하는 설치본이 필요하다.
과거 기록에서 선택 필드가 없으면 기본값을 사용하며, 모호한 출처를 확정된 근거로 승격하지 않는다.
`cache/drafts.json`은 재생을 빠르게 하는 파생 캐시이며 JSON 모델의 의미를 바꾸지 않는다.
기존 `cache/` 폴더가 있을 때만 `model_store.atomic_write`로 임시 파일을 교체하며, 캐시 폴더나 대상이 symlink이면 쓰지 않는다.
교체 직전에 대상이 symlink로 바뀌어도 링크가 가리키는 파일에는 쓰지 않는다. 캐시 저장 실패는 나이 계산을 실패시키지 않으며, 교체 전 실패하면 이전 캐시를 보존한다.

`inferred_record`는 추정과 질문, `answers`는 답 조립, `skeleton`·`scan_refs`는 골격과 출처 검사,
`draft_hold`·`draft_age`·`draft_settle`은 보류·나이·정리 Proposal, `migration`·`migration_audit`는 이관·감사를 담당한다.
승인은 `approval_requirement` 한 곳에서 정한다. [아키텍처](architecture.md)의 파일 표와
[테스트 목록](../tests/README.md)에서 각 경계를 확인할 수 있다.
