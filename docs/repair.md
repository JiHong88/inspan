# 깨진 모델 레코드 복구

외부 편집 등으로 깨진 모델 파일을 Core 쓰기로 고치는 계약이다. 저장 형식(ChangeSet 연산, transaction manifest, 저널 인덱스)에 닿으므로 복구·소거 규칙을 함께 둔다.
읽기 경로는 이미 깨진 레코드를 따로 보인다(`validate.partition_snapshot`, [cli.md](cli.md#깨진-레코드가-있을-때)). 이 문서는 Core 쓰기로 고치는 방법만 다룬다.

## 목표

- 외부 편집 등으로 스키마가 깨지거나 JSON이 깨진 Node·Edge·View를 Core 쓰기로 고친다.
- 다른 쓰기 경로로는 고칠 수 없다. compile(`proposal_compiler._compile_proposal`의 `validate_project`), prepare(`apply_engine._prepare`의
  `check_documents`), rollback(`rollback.prepare_rollback`의 `check_model`), erasure(`erasure._build`의 `check_model`)가 모두 변경 전
  모델의 오류로 거부하고, `agents/common.md`("Do not directly rewrite managed model files")가 AI의 파일 직접 편집을 금지한다.
- 고친 결과와 깨진 바이트를 모두 저널에 남긴다.

지키는 불변식(완화하지 않는다):

- 읽기는 자동 수리하지 않고 쓰지 않는다(`architecture.md` #9, #30).
- Apply의 최종 `check_model(after)`(`apply_engine._prepare`, apply 때는 `rebuild_request`가 다시 부른다)는 전체 유효성 검사로 남는다.
- 복구가 아닌 쓰기(compile/prepare/apply/rollback/erasure)는 오류가 있는 모델을 계속 거부한다.
- Core는 추측해 바꾸지 않는다([apply-engine.md](apply-engine.md) "코어가 경로를 추측해 바꾸거나"). 복구 내용은 저널 또는 사람이 확인한 Proposal에서만 온다.

범위: `model/nodes|edges|views/*.json`, 그리고 경로 1만 있는 Artifact·`trash/nodes/` 항목. 같은 파일을 등록한 Artifact 여럿은
[병합](#중복-artifact-path-병합merge)으로 고친다. `config.json`(승인 정책을 읽을 수 없다)은
별도 규칙으로 고친다([config 복구](apply-engine.md#config-복구)). `changes/`는 범위 밖이다.

## Core가 보관하는 것

| 위치 | 보관 내용 | 마지막 정상 바이트 복원 |
|---|---|---|
| `transactions/tx_*/manifest.json` `files[]` | 경로별 `before`/`after` 전체 바이트(base64)와 `beforeHash`/`afterHash`(`apply_engine._apply_changeset`, `pack`/`unpack`). `after`가 실제로 쓴 바이트다 | 가능. 유일한 정확한 출처 |
| `changes/*.json` | create/restore는 전체 `data`, update는 `patch`·`beforeHash`만 | 일반적으로 불가 |
| `validations/tx_*.json` | Node별 revision·상태만 | 불가 |
| `trash/nodes/*` | 삭제 시점 Node 전체 | 휴지통 Node 한정(`inspan restore`) |
| `cache/transactions-index.json` | transaction마다 status·changeSetId·createdAt·requestHash·targetIds, 경로별 before/after 해시(`files`) | 불가 |
| 소거된 manifest 항목 | 해시가 `None`, `erased` 표시만(`erasure._redact_manifest`) | 불가(tombstone이 Node 자체를 금지) |

init 이후 모델 파일을 쓰는 코드는 Apply, tx 복구 `_restore`, erasure뿐이다. 그래서 모델 파일은 마지막 커밋 쓰기의 `after`가
저널에 있거나, 저널을 한 번도 거치지 않은 baseline이다.

**마지막 정상 바이트 찾기(`model_repair.journal_head`).** 인덱스에서 그 경로의 커밋 쓰기를 저널 순서로 세우고 마지막 쓰기를 헤드로 삼는다.
저널 순서는 manifest `createdAt`(마이크로초 UTC), 같으면 transaction id다(`model_store.time_order`). 헤드의 before를 만든
마지막 앞 쓰기가 부모다. 부모 뒤에 다른 쓰기가 있으면 헤드는 그 쓰기를 보지 못하고 쓴 것이라 분기(두 브랜치가 각각 쓴 저널)이고
`ambiguous`다. 부모가 없으면 헤드와 before가 같은 다른 쓰기가 분기다. 헤드와 분기의 쓰기가 후보다. 후보가 모두 삭제면 마지막 쓰기는
삭제다. 분기 뒤에 쓰기가 하나 더 있으면 그 쓰기가 헤드다. repair도 쓰기 하나로 센다.

## 외부 편집 감지

- 인덱스의 `_index_entry`에 `files: {path: [beforeHash, afterHash]}`가 있다. 인덱스는 파생 데이터(#19)라 형식이 다르면 다시 만든다(`model_store._read_index`). 소거 항목(해시
  `None`)은 넣지 않는다.
- 판정은 현재 snapshot 바이트 해시와 인덱스만으로 끝낸다. 판정은 manifest를 decode하지 않는다(gate의 인덱스 재생성은 예외).

| 상태 | 조건 |
|---|---|
| `journaled` | 현재 바이트 해시 = 헤드 `afterHash` |
| `edited` | 다르다(저널 밖 편집, 형식만 바꾼 편집 포함). 마지막 쓰기가 삭제인데 파일이 다시 생긴 경우도 포함 |
| `unrecorded` | 그 경로의 저널 쓰기가 없다 |
| `ambiguous` | 헤드가 보지 못한 다른 쓰기가 있다(분기, `candidateTransactionIds`) |

- 없는 파일은 깨진 레코드가 아니다. 판정은 깨진 파일만 본다.
- 경로 1은 `edited`에서만 가능하다. `journaled`는 복원해도 그대로라 원인(스키마 변경·중복 key)을 안내한다.
  중복 id는 자기 경로의 파일을 남기고 사본을 discard한다(아래 [중복 id 사본 제거](#중복-id-사본-제거discard)).
  두 Node가 Core가 발급한 같은 key를 가지면 나중에 만든 쪽에 새 key를 준다(아래 [중복 key 새 key 발급](#중복-key-새-key-발급rekey)).
  두 Artifact가 같은 파일 path를 등록하면 먼저 만든 쪽이 나머지의 binding·unit을 받는다(아래 [중복 Artifact path 병합](#중복-artifact-path-병합merge)).
- `inspan repair --check`(읽기 전용)가 깨진 레코드마다 경로·원인·상태·가능한 경로(1/2)를 보인다.

### 유효한 파일의 손 편집

스키마에 맞는 Node·Edge·View·Artifact 파일이나 config.json이 `edited`이면(모델 JSON을 Core 밖에서 직접 고침)
`model_repair.outside_edits`가 찾는다. `inspan validate`는 경고 `edited_outside_core`를, `inspan open-items`는 범주 `edits`(담당
human)를 낸다. `--check`는 이 파일을 `edited` 목록에 따로 두며 `status`와 `--all`에는 넣지 않는다. 이름을 대면 두 경로 모두 받는다:
경로 1(`inspan repair <path>`)은 편집을 버리고 저널 값을 복원하고, 경로 2(`--draft-out`)는 지금 파일 값을 담은 replace_* 연산
(`basis: source_explicit`, 비차단 질문)으로 편집을 Core 이력에 남긴다. 원인은 `edited_outside_core`다. `unrecorded`(저널 쓰기 없음:
체크인 fixture, init의 config.json), `ambiguous`, 영구 삭제된 Node의 경로는 판정하지 않는다.

저널 머리가 쓴 Node·Edge·View·Artifact 파일이 없으면(손으로 지움) `outside_edits`가 `state: deleted`로 찾는다. `validate`는 경고
`deleted_outside_core`를, open-items `edits`는 `next` `inspan diff <chg> --entity E --target ID`(머리 쓰기의 바이트)를 낸다. repair는 없는
파일을 복원하지 않는다. 사람이 파일을 되돌리면(버전 관리나 그 바이트로) 항목이 빠지고, 지울 생각이면 그 뒤 Core로 지운다.

남은 한계: 저널 쓰기가 없는 경로는 판정하지 않는다. 그래서 손으로 새로 만든 모델 파일, 그리고 init 뒤 한 번도 `update_config`를 거치지
않은 config.json의 손 편집은 `edits`에 나오지 않는다. 그런 config의 승인 정책(`deferReview`, 층 모드, 명시 위험 목록)은 Apply가 그대로
읽는다. Core는 init의 config 바이트를 저널 밖에 기록하지 않아 이 편집을 구별할 근거가 없다. `approval.decider`와 `approval.aiScope`는 저널 머리와 같을 때만
인정한다([AI 결정 모드](operation-approval.md#ai-결정-모드)). 무인 루프는 Git의 config.json diff와 머지 게이트로 이 경로를 본다.

## 두 복구 경로, 하나의 연산

두 경로 모두 ChangeSet 연산 `action: repair` 하나로 compile된다. 이후 approve → apply는 일반 흐름과 같다.

```json
{"id": "op_…", "entity": "node", "action": "repair", "targetId": "n_…",
 "path": "model/nodes/n_….json", "beforeFileHash": "<64 hex>" | null,
 "source": "journal" | "proposal", "sourceTransactionId": "tx_…",
 "replacesTransactionId": "tx_…" | null, "data": {…}}
```

- 대상은 **경로**로 지정한다. 깨진 파일은 id를 읽을 수 없을 수 있다(`apply_engine.entity_paths`가 `decode_json(raw)['id']`로 실패).
  경로는 `model/<entity>s/<targetId>.json`이어야 한다(대소문자 구분, `validate.repair_operation_issues`). Engine은 경로를 호출자에게서 받지 않고 계산한다.
- `data.id`는 `targetId`와 같고, 다른 live 레코드와 겹치면 안 된다. 경로는 그대로 쓴다.
- `replacesTransactionId`는 그 경로의 마지막 커밋 쓰기(`repair --check`의 `headTransactionId`)이고 없거나 정할 수 없으면 null이다.
  `source: journal`이면 `sourceTransactionId`와 같다.
- 전제조건은 현재 파일의 바이트 해시 `beforeFileHash`다. 없는 파일은 repair하지 않는다(`INVALID_OPERATION`). `expectedRevision`·`beforeHash`는 쓰지 않는다.
  revision이 `"x"`처럼 깨졌으면 #23의 조건을 만족할 수 없기 때문이다. `beforeFileHash`·`byteHash`는 다른 계약처럼 접두어 없는 SHA-256 hex다.
- `revision` = 그 경로의 저널 before·after와 현재 파일 중 쓸 수 있는 정수 revision(1 이상 2^53−1 이하)의 최댓값 + 1이다(`apply_engine.repair_revision`).
- 대상 판정은 `model_repair.repair_target`, 연산 검사는 Engine의 `check_repair_operation`이다. compile·validate-proposal도 같은 검사를 쓴다.

### 경로 1 — 저널 버전으로 복원: `inspan repair <id|path>`

- prepare(`repair_restore.prepare_restore`)가 헤드 `after`를 `data`로 넣는다(`source: journal`, `sourceTransactionId`). 출력은 일반 prepared 요청이다.
- 여러 대상을 한 번에 받는다(`inspan repair <a> <b> …`, `--all`). 문제는 한 번에 모두 거부한다. `--all`은 경로 1이 없는 레코드가 있으면 거부한다.
- 복원은 저널 값의 lifecycle을 그대로 유지하고 revision만 올린다. rollback처럼 `draft`로 강등하지 않는다(최신 승인 상태로 돌아가는 것이다).
- 덮어쓰는 외부 편집은 `droppedEdits` 경고로 보인다.
- 쓸 수 없는 경우: `unrecorded`·`ambiguous`·`journaled`, 남기는 중복 id 파일, 소거된 Node. 가능하면 `--check`가 경로 2나 discard를 안내한다.
- `--draft-out <file>`: 경로 1이 가능한 대상은 저널 값을, 나머지는 깨진 파일의 유효한 필드(`basis: inferred`)를 채운
  경로 2 Proposal 초안을 쓴다. 못 채운 필드는 질문에 적고, 필수 필드가 빠지면 차단 질문이다. 두 경로를 한 ChangeSet에 섞을 때 쓴다.

### 경로 2 — Proposal로 다시 쓰기: `replace_node` / `replace_edge` / `replace_view`

- 관리 필드(id·revision·schemaVersion)를 뺀 전체 문서와 `path`, `baseFileHash`를 넣는다. Core가 관리 필드를 채운다.
- `expectedRevision`·`baseRevision`은 쓰지 않는다(`validate_proposal`과 `proposal_compiler._compile_proposal`이 revision을 비교한다).
- 용도: 외부 편집 내용을 살리며 고칠 때(예: 지운 title만 채움). compile 결과 `compileInfo.repairs`에 깨진 파일·저널 값과의 두 diff와
  파싱되지 않는 바이트 excerpt를 담는다.
- `validate_proposal`은 `partition_snapshot`으로 모델을 읽어 깨진 레코드마다 "… document is invalid: … (path); run inspan repair --check"를
  낸다(JSON 아님·id 없음 포함). `replace_*` Proposal은 compile과 같은 검사(`repair_proposal.plan_replace`)를 한다: 대상만 시작 검사에서 넘기고 나머지는 오류다.
- 관리 필드는 id·revision·schemaVersion보다 넓다. Node `key`·`lifecycle`, Edge `origin`, 시각도 Core가 정하며 입력하면 거부한다(update도 못 바꾼다).
  저널 값 → 깨진 파일의 유효한 값 → 새 레코드 순이다. Node key는 저널 key를 늘 유지하고(겹치면 최종 검사가 거부), 없으면
  레이어에 맞고 비어 있는 파일 key, 그것도 없으면 새로 발급한다. 저널 key 충돌에서 나중에 만든 보유 파일은 예외로 rekey처럼 새 key를 받는다
  ([rekey](#중복-key-새-key-발급rekey)). `layer`·`type`은 저널 값과 같아야 한다.
- 저널 값 그대로인 레코드는 `source: journal`로 compile되므로 두 경로가 한 ChangeSet에 들어간다. lifecycle은 일반 update 규칙을 따른다.
- repair Proposal은 repair 연산(`replace_*`(`replace_config` 포함), `discard_*`, `restore_journal_*`, `rekey_node`)만
  담는다. 파일마다 연산 하나다. 일반 연산과 섞으면 거부한다(repair ChangeSet 규칙과 같다).
- AI도 경로 2 Proposal을 쓸 수 있다. `standard`에서는 사람이 승인하고, 유효한 `all`에서는 AI가 실제 바이트·저널 diff를 읽고 이유·근거를 기록해 승인한다. 누락된 값을 추측하거나 사람의 확인을 꾸미지 않는다.

### `ambiguous` 재작성

- `ambiguous` 경로는 경로 2로만 고친다. 경로 1(저널 복원)은 마지막 쓰기가 하나일 때만이다.
- 기준 쓰기: Proposal `replace_*`의 `basisTransactionId` 또는 `inspan repair --draft-out FILE --from TX PATH`. Engine은 후보 하나의
  관리 필드를 요구하며(기준 쓰기 또는 후보 합의) 요약에 `basisTransactionId`를 보인다. 결과 lifecycle은 `draft`다.

### 중복 id 사본 제거(discard)

- ChangeSet repair `source: discard`, Proposal `discard_*`, `inspan repair --discard PATH`. prepared `repairs[]`에 `recordId`·`keptPaths`가 붙는다.
  자세한 실행은 [apply-engine.md](apply-engine.md#중복-id-사본-제거discard)에 있다.
- 지울 수 있는 파일: 중복 id 보유 파일 중 `unrecorded`이거나 마지막 쓰기가 삭제인 파일. 소거된 id는 제외하고, 한 파일은 남긴다.
- 남는 파일은 자기 경로의 `journaled`·`unrecorded` 파일이다. discard는 이름으로만 지정한다(`--discard`, `discard_*`). `--all`에는 넣지 않는다.
- 자기 경로 밖에서 저널에 기록된 보유 파일도 경로 1·2를 허용한다(소거 한계는 중복 key와 같다).

### 중복 key 새 key 발급(rekey)

두 브랜치가 같은 레이어에 Node를 하나씩 만들면 둘 다 같은 다음 key(`DOM-002`)를 받는다. Git은 깔끔히 병합하지만 그 뒤 모든 Core 쓰기가
중복 key로 실패하고, 경로 1·2는 저널 key를 되살리므로 이 겹침을 풀지 못한다. rekey는 그 key를 한 Node에만 남긴다.

- **대상(저널 key 충돌).** 같은 key를 가진 보유 파일 중 그 key가 Core가 저널에 쓴 key인 파일이 둘 이상인 경우다: `journaled`,
  또는 `edited`이고 마지막 저널 쓰기의 key가 같은 파일(편집은 key 밖이라 겹침의 원인이 아니다). 저널 값은 검사된 이력으로 읽는다
  (`model_repair.journaled_key`; 읽지 못하면 이 파일은 편집으로 겹친 파일로 본다). 이들을 만든 순서로 세워 첫 파일이 key를 유지하고
  나머지가 새 key를 받는다(`model_repair._key_groups`). 첫 파일은 편집됐어도 깨진 레코드가 아니라 그대로 남는다(편집은 다음 Core 쓰기가 경고한다).
  key를 손으로 바꿔 겹친 `edited`, 그리고 `ambiguous`·`unrecorded` 보유 파일은 경로 1·2를 쓴다(rekey 없음).
- **만든 순서.** 보유 파일의 생성은 그 경로를 만든(before 없음) 가장 이른 커밋 쓰기이고, 시각은 저널 인덱스의 그 transaction
  `createdAt`이다(`model_repair.creation`). 순서: 저널에 생성이 없는 보유 파일(첫 저널 쓰기 전부터 있던
  baseline)이 먼저 Node id 순, 그다음 저널 순서. 같은 시각이면 Node id 순이다. 브랜치 이름·커밋 시각·Node의 `createdAt` 필드는 보지 않는다.
- **연산.** ChangeSet repair `source: rekey`(`entity: node`, `sourceTransactionId` 없음). `data`는 마지막 쓰기의 저널 값에 새 `key`,
  `keyAliases` = 기존 `keyAliases` + 옛 key, revision = 최댓값 + 1이다. lifecycle·시각·내용은 저널 값 그대로다. 영향 후보를 만들지 않는다.
  `edited` 대상이면 저널 밖 편집을 버리고 `--check`·prepared `repairs[]`가 `droppedEdits`로, prepare 경고가 그 필드를 적는다.
  나중에 만든 보유 파일의 경로 1은 저널 key를 되살리므로 없다("restoring keeps the journaled key …; rekey it instead").
- **재작성(경로 2).** 나중에 만든 보유 파일은 `replace_node`로도 고친다. 편집을 지키려면 이 경로를 쓴다. compile은 rekey와 같이 새 key를 발급하고
  옛 key를 `keyAliases` 끝에 붙인다(`source: proposal`, `repairs[].rekey`). Engine은 key·`keyAliases`를 rekey와 같은 규칙으로 검사하고
  (`apply_engine.check_new_key`) 나머지 관리 필드는 일반 재작성처럼 저널 값을 유지한다.
- **새 key.** compile처럼 `keyScheme`으로 발급한다. 이미 쓰인 key는 모든 읽히는 Node·휴지통 파일의 key와 `keyAliases`이고, 한 요청의
  rekey는 경로 순으로 발급한다(`repair_restore.rekey_operation`). Engine은 저널 값과 key·`keyAliases`·revision 밖에서 다르면
  `INVALID_OPERATION`, `keyAliases`가 기존 값 + 옛 key가 아니거나 새 key가 레이어 접두어가 아니거나 옛 key와 같으면 `INVALID_ENTITY`,
  새 key가 이미 쓰였으면 `KEY_CONFLICT`(다시 prepare·compile)다(`apply_engine.check_rekey`). 쓰인 key 집합은 한 요청의 스냅샷마다 한 번
  읽는다(`apply_engine.reserved_keys`). 한 요청의 새 key끼리 같으면 최종 검사의 중복 key다.
- **명령.** `inspan repair <path>`·`--all`이 저널 복원과 같은 ChangeSet에 담는다. Proposal은 `rekey_node`(`path`, `baseFileHash`, `basis`)이고
  compile이 key를 발급한다. `--draft-out`은 rekey 대상에 `rekey_node`(`basis: source_explicit`)와 비차단 질문을 쓴다. `edited` 대상이면
  질문이 버려질 편집을 적고, 지키려면 그 연산을 `replace_node`로 바꾸라고 한다.
- **남기는 파일.** `--check`의 세 경로가 모두 "not broken: it keeps key … as the first-created holder"이고 대상이 아니다
  (`model_repair.first_holder`). `repair_blockers`는 보유 파일 중 하나만 대상 밖인 중복 key를 넘긴다.
- **옛 key(`keyAliases`).** Node 스키마의 선택 필드이며 rekey와 나중에 만든 보유 파일의 재작성만 바꾼다(update·다른 재작성은 그대로 유지). key 조회(`get`·`references` 등)는 현재 key를
  먼저 찾고, 그 key를 가진 live Node가 없으면 옛 key로 가진 Node 하나를 찾는다. 여럿이면 찾지 않고 오류가 그 Node들을 적는다. 그래서 rekey 뒤
  옛 key로 읽으면 남긴 Node가 나온다. 이때 CLI는 그 key가 rekey한 Node의 옛 key이기도 하다고 stderr 경고(`KEY_ALIAS_SHARED`)로 알린다.
  rekey한 Node는 새 key나 ID로 읽는다. `search`는
  옛 key 일치를 key 일치 바로 아래 점수로 센다. 보고서 Node 표는 key 뒤에 옛 key를 괄호로 적는다. 옛 key는 live·휴지통에 있는 동안
  어떤 할당기도 다시 발급하지 않는다. 자기 key를 `keyAliases`에 담은 Node 파일은 스키마 오류처럼 깨진 레코드(`cause: schema`,
  `/keyAliases`)라서 `--check`가 경로 1(저널의 `keyAliases`)과 경로 2를 보인다.
- **승인.** `node.repair`(항상 명시 승인, `standard`는 사람 터미널, `all`은 AI 결정 가능, `--non-interactive` 거부). prepared `repairs[]`에 `rekey: {from, to, keptPaths}`가 붙고
  `inspan approve`가 `REKEY from -> to` 줄로 보인다.
- **rollback·소거.** 다른 repair처럼 rollback은 거부한다. rekey의 before는 그 Node 자신의 저널 버전이라, 남긴 Node를 소거할 때
  같은 key를 가졌다는 이유로 거부하지 않는다(`erasure._build`).

### 중복 Artifact path 병합(merge)

두 브랜치(또는 worktree)가 같은 새 파일을 각각 등록하면 Artifact ID가 달라 Git은 두 레코드를 깔끔히 병합한다. 그 뒤 모델을
검사하는 명령(`validate`, `implementation-check`, `open-items`, compile·`change`)이 `duplicate artifact path: <path>`
(`INVALID_MODEL`)로 실패한다. 두 레코드는 각각 유효하므로 읽기에서는 깨진 레코드로 빼지 않는다: `get`·`log`·`artifacts` 같은
읽기는 동작하고, `repair --check`만 `cause: duplicate_path` 레코드로 보인다(`model_repair.path_clashes`).

- **남는 Artifact.** 그 path(대소문자·유니코드 정규화 무시, `artifact_model.path_key`)를 등록한 Artifact를 만든 순서로 세운다. 순서는
  rekey와 같다(저널에 생성이 없는 파일이 먼저 ID 순, 그다음 생성 transaction `createdAt`, 같으면 Artifact ID). 첫 Artifact가 남는다.
  남는 파일에 저널 생성이 없으면(`pathClash.keptTransactionId: null`, 손으로 넣은 파일) `--check` hint와 merge guard가
  "created first" 대신 "no journaled creation"이라고 적는다.
  - path 철자가 다르면(대소문자·정규화만 다름) 남는 Artifact의 철자가 남는다. `--check` hint와 prepare 경고가 두 철자를 적는다.
    파일시스템이 둘을 다른 파일로 보면 승인하지 말고 파일과 path를 먼저 고친다.
- **합치는 내용(`artifact_model.merge_artifacts`).** 남는 Artifact가 나머지의 unit과 binding을 받는다.
  - unit: `kind`·`name`이 같으면 같은 unit이다(남는 쪽 ID를 쓰고 binding의 `unitId`를 바꾼다). 없던 unit은 자기 ID로 더한다.
  - binding: 합집합이며 `(nodeId, relation, unitId, nodePath)`마다 하나다. 겹치면 `confirmed`가 `suggested`를 이기고, 같으면 먼저 것이 남는다.
    한 파일 부분이 한 Node를 `follows`와 `deviates`로 함께 가리키게 되면 같은 규칙으로 하나만 남긴다.
  - `description`·`condition`은 남는 Artifact 것을 쓰고, 없으면 나머지 중 첫 값을 받는다. id·path는 그대로, revision은 +1이다.
  - 합쳐지지 않는 것(다른 `description`·`condition`, unit의 다른 `locator`, 같은 binding의 다른 `reason`, 진 판정)이 있으면
    prepare 경고가 그 필드를 적고 위험 플래그 `destructive_change`가 붙는다. 버린 바이트는 저널에 남는다.
- **연산.** 남는 Artifact는 ChangeSet repair `source: merge`(`entity: artifact`, `data`는 합친 레코드, `sourceTransactionId` 없음),
  나머지는 각각 `source: discard`다. 한 ChangeSet에 모두 있어야 한다. Engine은 지금 파일들로 병합을 다시 계산해 `data`와 다르면
  `INVALID_OPERATION`으로 거부한다(`apply_engine.check_merge`). prepared `repairs[]`의 병합 항목에 `mergedPaths`, discard 항목에
  `recordId`·`keptPaths`가 붙는다. 파일은 저널 상태와 무관하게 지금 내용으로 합친다(둘 다 유효한 레코드다). 그래서 Core 밖에서
  고친 내용도 합쳐진다: `journaled`가 아닌 보유 파일(`edited`·`unrecorded`·`ambiguous`)이 있으면 prepare 경고가 파일과 state를 적는다.
- **명령.** `inspan repair --check`가 레코드마다 `inspan repair <남는 파일> --discard <나머지> … --out design/repair-<hash>.prepared.json`을,
  전체 명령(`commands`)으로 `inspan repair --all --discard <나머지> … --out …`을 보인다. 그다음
  `inspan apply design/repair-<hash>.prepared.json --approve`다(repair 명령은 이 줄을 출력하지 않는다. `--check`의 `hint`와 merge guard가 적는다). 일부만 지정하면 거부하고 전체 명령을 적는다(`incomplete_merge`).
  중복 key와 함께 생겼으면 같은 명령 하나가 rekey와 병합을 한 ChangeSet에 담는다. merge guard도 같은 명령을 출력한다.
- **승인.** `artifact.repair`(항상 명시 승인, `standard`는 사람 터미널, `all`은 AI 결정 가능, `--non-interactive` 거부). 승인 화면은 `MERGE`·`DISCARD` 줄에 `state=`와 함께 보인다.
- **관찰 기록.** 버린 Artifact ID의 관찰 기록(`artifact-observations/<id>/`)은 파일로 남지만 더는 등록이 없어 쓰이지 않는다
  (`unregistered`). 남는 Artifact는 binding이 바뀌어 관찰이 `changed`가 되므로 다시 관찰한다:
  `inspan artifact-observation record <id>`(바이트가 그대로면 `--reason`). prepare 경고와 `open-items`의 `code` 항목이 이 명령을 적는다.
  버린 Artifact ID를 테스트 코드로 묶은 test-run 기록은 `stale`이 된다(경고에는 없다). 테스트를 다시 실행해
  `inspan test-run record`로 기록한다.
- **Proposal.** 병합을 싣는 Proposal 연산은 없다. `--draft-out`은 거부하고 위 명령을 적는다.

### Artifact·휴지통 항목

- 경로 1만 있다(중복 path의 병합은 위): ChangeSet repair `entity: artifact|trash`, 승인 type `artifact.repair`·`trash.repair`, Proposal
  `restore_journal_artifact`·`restore_journal_trash`([apply-engine.md](apply-engine.md#artifact휴지통-항목-복원)).
- 경로 2 레코드와 함께 고칠 때는 Proposal의 `restore_journal_*`가 경로 1을 싣는다.

## 변경 전 모델 검사의 완화

- 현재 모델의 순환을 입력으로만 허용하는 선례([apply-engine.md](apply-engine.md) 순환 정책)를 따른다.
- compile·prepare는 시작 시점 오류가 **모두** 다음 중 하나일 때만 진행한다(`validate.repair_blockers`).
  - repair 대상 경로의 스키마·JSON 오류
  - 그 대상을 가리키는 Edge·View의 연쇄 오류(대상이 표에서 빠져 생기는 dangling. `validate._inspect`의 표 구성·Edge 끝점 검사)
  - 보유 Artifact가 모두 대상인 중복 Artifact path(병합과 discard)
- 그 밖의 오류가 하나라도 있으면 `INVALID_MODEL`이다. repair 연산이 없는 요청은 완화가 전혀 없다.
- 최종 `check_model(after)`는 완화하지 않는다. 그래서 깨진 레코드가 여럿이면 한 ChangeSet에서 모두 고친다. 하나씩 고치지 않는다.
  여러 대상·`--all`·`--draft-out`으로 한 번에 묶는다.
- 연쇄 판정은 `validate.partition_snapshot`(`broken`/`detached`)이 소유한다. repair는 그 결과를 그대로 쓴다.

## 저널과 저장 형식

- **opaque before.** 저널을 읽는 쪽(`apply_engine.snapshot_value`)은 before/after를 JSON으로 decode한다. 문법이 깨진 before는
  decode할 수 없으므로 Apply는 repair 경로의 그런 before에 `beforeOpaque: true`를 두고, 읽는 쪽은 decode 대신 `{opaque: true, byteHash}`를 보인다.
  - `beforeOpaque`는 Apply가 repair 연산의 경로에만 쓴다. manifest 무결성은 `manifestHash`가 덮는다.
  - JSON은 읽히지만 스키마가 깨진 before는 표시 없이 그대로 기록한다.
- **스키마.** ChangeSet `action` enum의 `repair`와 repair 필드(`source: journal | proposal | discard | rekey | merge`),
  prepared `repairs[]`의 `cause: duplicate_path`·`mergedPaths`, transaction `beforeOpaque`, Proposal의 repair 연산과
  `basisTransactionId`는 `schemas/v0.0.1`의 각 스키마에 있다. `0.0.1`이 아닌 `schemaVersion`은 각 스키마의
  const 검사에서 거부한다.
- **저널 순서.** manifest `createdAt`은 Apply가 저널을 쓴 시각(마이크로초 UTC)이다. 커밋 쓰기는 이 시각, 같으면 transaction id 순이다.
  manifest 항목은 앞 쓰기를 적지 않는다.
- **prepared `repairs[]`.** prepared-apply의 선택 필드이며 Core가 쓰는 repair 요청에는 늘 있다.
- **저널 인덱스.** 위 감지에 쓰는 경로별 before/after 해시와 `createdAt`을 담는다. 형식(`INDEX_FORMAT`)이 다른 인덱스는 자동 재생성된다.

## 승인

- operation type `node.repair`·`edge.repair`·`view.repair`·`artifact.repair`·`trash.repair`(그리고 [config 복구](apply-engine.md#config-복구)의 `config.repair`)가 `approval.OPERATION_TYPES`에 있다.
- 외부 편집 내용을 덮어쓰므로 정책(Balanced·autonomous 포함)과 무관하게 **항상 명시 승인**이다. `standard`에서는 사람 터미널 승인이며, 유효한 `all`에서는 이유·근거를 기록한 AI 승인을 받는다. `approve --non-interactive`로 기록할 수 없다.
- 승인 화면(prepared 요청 `repairs[]`)에 깨진 바이트 요약, 상태(`edited` 등), 복원할 값과의 diff를 담는다.

## rollback·이력·복구·소거

- **repair의 rollback은 거부한다.** 손상 상태를 되살리는 일이다. 깨진 바이트는 `log`·`trace`·`diff`로만 본다.
  - repair 이전 ChangeSet의 rollback은 대상이 그 결과와 달라 `ROLLBACK_CONFLICT`로 막힌다(`rollback.rollback_operations`).
  - 고친 휴지통 항목은 그 삭제 ChangeSet의 rollback이 `ROLLBACK_CONFLICT`다. `inspan restore`는 된다.
- **이력 읽기.** `history.committed_evidence`는 repair 경로의 스냅샷을 쓴 after의 id로 찾는다. before는 opaque·비dict·다른 id일 수 있다.
  `manifestHash`가 내용을 덮으므로 계획과 다시 맞춰 보지 않는다. `committed_snapshot`은 opaque before를 `{opaque: true, byteHash}`로 돌려준다. 바꾼 before는 옛 끝점·View 소속의 근거가 아니다.
- **recover.** 쓰기는 일반 write-ahead manifest(`apply_engine._apply_changeset`)를 탄다. `_restore`는 바이트 단위라 실패하면 깨진
  바이트를 그대로 되돌린다. recover(`_recover`)는 모델을 검증하지 않고 바이트만 되돌리므로 repair라고 다르게 다루지 않는다.
- **소거.**
  - 오류가 있는 모델에서 소거는 거부한다. 복구가 먼저다.
  - repair 경로의 항목은 decode하지 않고 그 경로의 repair 연산 `targetId`로 대상을 판정한다. 대상이면 항목 전체를
    `erased`로 가리고(`beforeOpaque`도 지운다) prepared `repairs[]`의 그 항목도 지운다. 정책 판정의 버전은 repair의 after뿐이다.
  - 다른 레코드의 repair before가 그 Node이거나 복사본이면 `UNSUPPORTED_OPERATION`으로 거부한다. 읽히는 before(문자열 `id`가 있는 객체)는
    자기·`node`의 `id`·`key` 필드로 판정하고 산문은 보지 않는다. 그 밖의 before(opaque 등)는 바이트 검색이라 우연히 같은 문자열도 거부한다(fail closed).
  - 소거된 Node는 repair 대상이 될 수 없다(tombstone).

## GUI·품질 점검

- GUI는 repair를 승인·적용하지 않는다(승인 대기 카드에서도 `TERMINAL_ONLY`, 복사할 명령만 보인다). repair용 쓰기 라우트는 없다.
- 개요의 깨진 레코드 카드와 깨진 레코드 상세에 명령만 보인다(`model_repair.record_command`·`combined_commands`, `gui.api.repair_commands`):
  레코드마다 `inspan repair <path>`, 경로 2만 되면 `inspan repair --draft-out repair.proposal.json <path>`, 둘 다 안 되면 사유.
  전체를 한 번에 고치는 명령과 `inspan repair --check`도 보인다. 복사 가능한 텍스트이며 실행하지 않는다. 상태 배너는 바꾸지 않는다(헤더 `· 깨짐 N`과 카드로 충분하다).
- 깨진 레코드는 이미 그래프·목록·개요에 깨진 것으로 그려진다([gui.md](gui.md#깨진-레코드)).
- 깨진 레코드가 있으면 quality는 `not_checked`(#32)다. 유효한 부분집합으로 계산하면 깨진 Node와 얽힌 경고가 조용히 빠지기 때문이다.
  `not_checked` 사유(`reason`)에 깨진 레코드 수(`brokenRecordCount`)와 `repair --check`를 안내한다.

## 한계

- 유효하지만 Core 밖에서 편집된 파일을 자동으로 이력에 합치지는 않는다. 사람이 편집 내용을 유지하려면
  [유효한 파일의 손 편집](#유효한-파일의-손-편집)의 `--draft-out` 경로로 재작성 Proposal을 검토·승인해 반영한다.
- Core 밖에서 지운 파일은 repair로 되살리지 않는다. 그 Node를 가리키는 Edge는 끊긴 Edge(`missing_endpoint`)이고 `validate` 오류다.
  지운 바이트는 저널에 남는다(`inspan trace`·`diff`).
- 손으로 옛 바이트를 되돌려 놓고 Core가 쓰면, 그 바이트를 만든 쓰기 뒤의 쓰기들이 분기(`ambiguous`)로 읽힌다. 다음 Core 쓰기가 헤드를 정한다.
- 한 브랜치의 쓰기가 모두 다른 브랜치 헤드의 부모보다 앞서면 분기로 보이지 않는다. 저널은 병합 뒤의 쓰기와 브랜치 안의 쓰기를 구분하지 않는다.
- discard는 중복 id 사본만 지운다. 다른 이유로 남은 미기록 파일은 범위 밖이다. 남길 파일이 없으면(모든 보유 파일이 자기 경로 밖이거나
  편집됨) Core가 고르지 않는다: `--check`는 묶음 명령을 주지 않고, 사람이 남길 파일을 정해 `--discard`로 이름을 댄다.
- 자기 경로 밖에서 저널에 기록된 보유 파일(state `journaled`, 파일명 ≠ id)은 파일명이 유효한 id가 아니면 경로가 없다. 경로 1·2로 고친
  보유 파일의 before가 Node X의 사본이면 X는 소거할 수 없다(중복 key 복구와 같은 한계).
- 파일명이 유효한 id가 아닌 파일은 경로 2로 다시 쓸 수 없다(쓰는 레코드의 id가 파일명이다). discard 연산의 `targetId`는 이 파일명이고
  저널 인덱스의 id 예약(`targetIds`)에도 그대로 남는다.
- 소거는 repair before를 가리지 않고, 위 판정으로 거부한다.
- rekey는 Core가 발급한 key의 겹침만 푼다. key를 손으로 바꿔 겹친 `edited`, `ambiguous` 보유 파일에는 rekey가 없고, live Node와 휴지통 항목의 key
  겹침(병합한 두 브랜치 중 한쪽이 그 Node를 휴지통에 넣은 경우 포함)은 경고다. 휴지통 Node는 자기 key로만 돌아오므로 그 복원은
  거부되고, 오류가 key·그 key를 가진 live Node·다음 단계(`inspan trash <id>`로 내용을 읽어 `create_node`로 새 key의 Node를 만든다)를 적는다.
  소거된 Node의 옛 key는 예약하지 않는다.
- append-only 기록 체인의 분기(두 브랜치가 같은 Node·Edge를 각각 바꾼 저널, ChangeSet 이력)는 다루지 않는다([브랜치와 병합](git-integration.md#브랜치와-병합)).
- 중복 id인 Artifact·휴지통 항목은 복구 범위 밖이다(`outOfScope`). ChangeSet 파일(`changes/`)은 복구 대상이 아니며 `--check`도 읽지 않는다. 이력 명령이 검사한다. `config.json`은 [config 복구](apply-engine.md#config-복구)로 고친다.
- Artifact·휴지통 항목의 미기록 파일은 경로가 없어 사람이 직접 고친다.
- 중복 Artifact path의 병합은 `inspan repair`만 만든다(Proposal 연산 없음). 그래서 Proposal로만 고칠 수 있는 깨진 레코드(경로 2)와
  함께 있으면 한 ChangeSet에 담을 수 없고, 나중에 만든 Artifact 파일을 사람이 직접 고친다. 서로 다른 unit이 같은 unit ID를 쓰거나
  Artifact 파일 이름이 ID와 다르면 Core는 합치지 않는다(`--check`가 사유를 적는다).
- 같은 path를 등록한 Artifact 파일 하나가 깨져 있으면(JSON·스키마) `--check`는 중복 path를 보지 못하고 그 파일의 저널 복원만
  보인다. 그 복원은 `INVALID_MODEL`(`duplicate artifact path`)로 거부되고 오류가 다음 단계를 적는다: 그 파일을 손으로(예: 버전
  관리에서) 유효하게 되돌린 뒤 `inspan repair --check`를 다시 실행하면 병합 명령이 나온다.
- GUI는 구조 검증이 실패한 모델에서만 복구 판정을 읽는다.
- 최종 검사 실패 메시지는 대상이 자기 재작성 뒤에도 깨져 있을 때도 "not repaired by this ChangeSet"라고 적는다.
