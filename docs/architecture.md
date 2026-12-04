# Inspan 아키텍처

이 문서는 Inspan 전체 설계를 처음 합류한 개발자 눈높이로 설명한다. 무엇을 저장하는지, 누가 무엇을 바꿀 수 있는지,
명령 하나가 어떤 모듈을 거쳐 어떤 파일을 쓰는지, 제품과 개발 하네스의 소스가 어떻게 이어지는지를 다룬다.
세부 계약은 각 주제 문서에 있고 이 문서는 그 지도다. 문서와 코드가 다르면 코드가 기준이다.
처음 읽는다면 [쉬운 가이드](../guide/README.md)에서 예시와 큰 흐름을 먼저 보고, 이 문서에서 함수·파일을 찾는다.

기준은 `main` 브랜치이며 패키지 버전은 [`__init__.py`](../src/inspan/__init__.py)의 `__version__`이 정한다. 코드 이름은 실제 함수·클래스
이름 그대로 적는다.

## 목차

1. [한눈에 보기](#1-한눈에-보기)
2. [7-레이어 모델과 데이터 계약](#2-7-레이어-모델과-데이터-계약)
3. [디스크 위 저장소(.inspan/)](#3-디스크-위-저장소inspan)
4. [소스 모듈 구조](#4-소스-모듈-구조)
5. [핵심 흐름](#5-핵심-흐름)
6. [파일별 역할과 연결](#6-파일별-역할과-연결)
7. [경계와 불변식](#7-경계와-불변식)
8. [어디서부터 읽을까](#8-어디서부터-읽을까)

---

## 1. 한눈에 보기

Inspan은 앱의 설계를 7개 레이어(L0 Foundation부터 L6 Feature Specification까지)의 그래프로 저장하고 바꾸는
Python CLI다. 설치하면 `inspan` 명령이 생긴다(`pyproject.toml`의 `[project.scripts]` →
`inspan.cli.entry:main`: PreToolUse 가드 hook만 바로 답하고 나머지는 `inspan.cli.main:main`으로). 설계의 원본은 앱 폴더 안 `.inspan/` 아래 JSON 파일이다. Node 하나가 파일 하나이고,
Edge는 Node 사이 의존을, View는 Node를 읽을 순서와 묶음을 담는다.

Inspan은 LLM을 부르지 않는다. 자연어 해석, 레이어 분류, 영향이 정말 있는지에 대한 판단, 코드 수정은 사용자가 쓰는
host AI(Claude Code, Codex, Cursor, Gemini, Copilot)가 한다. Core는 host AI가 쓴 **Proposal**을 결정적으로 검증하고,
미적용 **ChangeSet**으로 컴파일하고, 영향과 승인 요구를 계산한 **prepared 요청**으로 만든다. 승인이 필요하면 요청의 `requestHash`에 묶인 결정을 받고, 정책이 허용하면 Apply Engine이 쓰기 잠금 아래에서 모든 것을 다시 계산하고, 복구 저널을 먼저 쓴 뒤 파일을 바꾼다.

### 세 행위자와 각자의 규칙

| 행위자 | 하는 일 | 지키는 규칙 하나 | 강제하는 곳 |
| --- | --- | --- | --- |
| 사람 | 요구를 말하고 질문에 답한다. prepared 요청을 읽고 승인한다 | 승인은 특정 `requestHash`에 묶인다. 기본 결정 주체는 사람이며, 사람이 켠 AI 결정 모드에서는 허용된 결정을 AI가 이유·근거와 함께 기록한다 | [`cli/apply.py`](../src/inspan/cli/apply.py) `approve_request`(TTY에서 `yes <hash8>` 입력), [`core/apply_engine.py`](../src/inspan/core/apply_engine.py) `approval_for` |
| host AI | 인터뷰, Proposal 작성, 영향 판단, 구현, 증거 기록 | 정식 JSON을 직접 고치지 않는다. 모델은 Proposal과 `inspan` 명령으로만 바꾼다 | [`agents/common.md`](../agents/common.md), [`adapters/common.md`](../adapters/common.md) 관리 블록 |
| Core | 조회, 검증, 컴파일, 준비, 적용, 복구, 기록 | 호출자가 준 결과·영향·분류를 믿지 않고 현재 스냅샷에서 다시 계산한다 | [`core/apply_engine.py`](../src/inspan/core/apply_engine.py) `_prepare`, [`core/model_store.py`](../src/inspan/core/model_store.py) `project_access` |

### 전체 그림

```mermaid
flowchart LR
    H["사람"]
    AI["host AI<br/>Claude Code · Codex · Cursor 등"]
    AG["agents/*.md<br/>adapters/common.md"]
    CLI["inspan CLI<br/>cli/main.py"]
    H -->|"요구 · 답변"| AI
    AG -->|"inspan agent show<br/>앱 루트 관리 블록"| AI
    AI -->|"Proposal JSON<br/>design/ 폴더"| CLI
    subgraph CORE["Core 모듈 (src/inspan)"]
        Q["조회 · 검증<br/>core.query · validate"]
        P["변경 파이프라인<br/>compile → prepare"]
        G{"승인 게이트<br/>approval_for"}
        A["Apply Engine<br/>저널 트랜잭션"]
        L["코드 연결<br/>관찰 · drift · test-run · git"]
    end
    CLI --> Q
    CLI --> P
    CLI --> L
    P -->|"prepared.json<br/>requestHash"| H
    H -->|"inspan approve<br/>approval.json"| G
    P --> G
    G -->|"requestHash 일치"| A
    S[(".inspan/<br/>JSON 저장소")]
    A -->|"저널 후 쓰기"| S
    Q -->|"읽기 gate"| S
    L -->|"append-only 기록"| S
    S --> O["출력<br/>render · report · gui"]
    O --> H
```

변경 한 번의 전체 경로는 다음과 같다. 각 단계는 [5. 핵심 흐름](#5-핵심-흐름)에서 함수 단위로 다시 설명한다.

1. 입력 수집: `inspan ingest`, `inspan interview ...`로 원본 파일과 대화를 작업 문서로 만든다(모델에 쓰지 않음).
2. 모델링: host AI가 Modeling 지침을 따라 Proposal을 쓴다. `inspan validate-proposal`로 미리 검사한다.
3. 컴파일: `inspan compile`이 Proposal을 미적용 ChangeSet(`awaiting_approval`)으로 바꾼다.
4. 준비: `inspan prepare`가 영향, 위험, 승인 요구, `requestHash`를 계산한다.
5. 승인: 사람이 `inspan approve`로 그 `requestHash`를 승인한다(승인이 필요 없는 정책이면 생략).
6. 적용: `inspan apply`가 잠금 아래에서 다시 계산하고 저널(`transactions/tx_*/manifest.json`)을 먼저 쓴 뒤 파일을 바꾼다.
7. 사후: `inspan log/trace/diff`로 이력을 보고, `inspan impact-review`로 영향 후보마다 판단을 기록한다.
8. 구현: host AI가 코드를 고치고, Artifact 관찰·테스트 실행 기록·`implementation-check`·Git 연결로 근거를 남긴다.
9. 출력: `inspan render`, `inspan report design-status`, `inspan gui`로 사람이 읽는다.

---

## 2. 7-레이어 모델과 데이터 계약

### 레이어

레이어는 Node가 "어떤 종류의 결정인가"를 나타낸다. 레이어 번호가 높을수록 구현에 가깝다. 권장 type 어휘는
[`schemas/type-catalog.json`](../schemas/type-catalog.json)에 있고 스키마가 강제하지는 않는다(`inspan quality`의
`node.unknown_type` 경고 근거로만 쓰인다). 레이어 표시 이름(en/ko)과 색은 [`gui/palette.json`](../src/inspan/gui/palette.json)이 정한다.

| 레이어 | 이름 | 담는 것 | 권장 type |
| --- | --- | --- | --- |
| L0 | Foundation | 철학, 컨셉, 목표, 핵심 원칙 | `principle`, `goal`, `vision`, `concept` |
| L1 | Domain | 업무 흐름, 역할, 개념, 업무 규칙 | `domain_rule`, `business_rule`, `calculation`, `permission`, `policy`, `workflow`, `glossary`, `role`, `archive_policy` |
| L2 | Product | 제품 범위, 기능 요구사항, 제품별 책임 | `product_requirement`, `requirement`, `user_story`, `capability` |
| L3 | Experience & Design | 사용자 흐름, UX/UI, 디자인 원칙 | `user_flow`, `component_specification`, `design_principle`, `design_token` |
| L4 | System Design | 시스템 구성, 데이터 모델, API, 통합 | `data_model`, `api_contract`, `service`, `integration` |
| L5 | Engineering | 기술 선택, 개발 환경, 코딩·테스트 규칙 | `engineering_rule`, `coding_rule`, `test_policy`, `environment`, `modeling_guideline` |
| L6 | Feature Specification | 기능 상세 로직, 예외, 인수 조건 | `feature_specification`, `feature_spec`, `acceptance_scenario` |

레이어는 승인 정책의 단위이기도 하다. `config.json`의 `approval.defaultMode`(init 기본값 `balanced`)와
`approval.layerModes`가 레이어별 모드(`strict` / `balanced` / `autonomous`)를 정한다. 변경이 닿는 레이어 중 가장 엄격한
모드가 그 변경의 모드다([`core/approval.py`](../src/inspan/core/approval.py) `approval_requirement`).

| 모드 | 승인 필요 조건 |
| --- | --- |
| `strict` | 항상 필요 |
| `balanced` | `_balanced_review_details`가 사유를 하나라도 내면 필요. 사유 예: 확정 Edge 생성(`confirmed_relationship`), draft가 아닌 Node(`non_draft_node`), 영향 후보(`impact_review`), View·Artifact·Config 변경, 삭제·복원·lifecycle 전이, repair(`repair`), 위험 플래그 |
| `autonomous` | `requiresExplicitApprovalFor`(기본 `destructive_change`, `external_deploy`, `schema_migration`)에 걸리는 위험이 있을 때만 필요 |
| 모든 모드 | repair(`node.repair`·`edge.repair`·`view.repair`·`artifact.repair`·`trash.repair`)가 있으면 항상 필요(`alwaysExplicit`). `inspan approve`는 TTY에서만 기록한다 |

모든 모드 위에 `requiresExplicitApprovalForOperations`(작업별 추가 승인, 예: `node.delete`)가 OR로 더해진다.
Config를 바꾸는 변경은 L0–L6 전체와 기본 모드를 함께 평가하고, 항상 **변경 전** Config로 평가한다.

### 정식 모델 레코드

| 레코드 | 파일 | 스키마 | 핵심 필드 | 바뀌는 길 |
| --- | --- | --- | --- | --- |
| Config | `config.json` | `config.schema.json` | `schemaVersion`, `revision`, `project.name`, `approval{defaultMode, layerModes, requiresExplicitApprovalFor, requiresExplicitApprovalForOperations}`, `ai.adapter`, 선택 `keyScheme`(`sequential`/`hashed`), 선택 `validation{maxNodeBytes, unmappedContent, contentSchemas}`, 선택 `implementation{layers, ignore, findings, managed{roots, lifecycles}}` | init이 처음 쓰고, 이후 `update_config` Proposal → Apply |
| Node | `model/nodes/<n_id>.json` | `node.schema.json` | `id`(`n_...`, 영구), `key`(`ABC-001`, 읽기용 별칭), 선택 `keyAliases`(rekey 전 key), `layer`, `type`, `title`, `summary`, `revision`, `lifecycle`, `content`(객체) | `create_node`/`update_node`/`transition_node`/`delete_node`/`restore_node` |
| Edge | `model/edges/<e_id>.json` | `edge.schema.json` | `from`, `to`, `type`(`depends_on`/`implements`/`verifies`/`constrained_by`/`related_to`), `status`(`suggested`/`confirmed`/`rejected`), `origin`(`human`/`ai`/`import`/`scanner`), `reason`, `watchPaths`(JSON Pointer) | `link_nodes`/`update_edge`/`unlink_nodes` |
| View | `model/views/<v_id>.json` | `view.schema.json` | `title`, `description`, `sections[{title, nodeIds}]` | `create_view`/`update_view`/`delete_view` |
| Artifact | `model/artifacts/<a_id>.json` | `artifact.schema.json` | `path`(앱 파일 1개), 선택 `units[{id u_..., kind, name, locator}]`, `bindings[{nodeId, relation implements/verifies/follows/deviates/consumes, status, reason, unitId?, nodePath?}]`, 선택 `condition{state dead/stale, reason}` | `create_artifact`/`update_artifact`/`delete_artifact` |
| ChangeSet | `changes/<chg_id>.json` | `changeset.schema.json` | `status`, `trigger`, `operations[]`(선택 `sourceRefs`), `impacts[]`, 선택 `impactHops`, `approval`, `validation`, `appliedAt`, 선택 `proposalHash`(원본 Proposal의 `document_hash`), `reverts`, `restructuring`, `erasedNodeIds` | compile이 만들고(파일 아님), Apply가 `applied`로 기록 |
| Trash 항목 | `trash/nodes/<t_id>.json` | `trash.schema.json` | `node`(삭제 직전 원본), `deletedBy`(ChangeSet ID), `revision` | 일반 삭제·복원이 쌍 연산으로 만든다 |
| Erasure tombstone | `erasures/nodes/<n_id>.json` | `erasure-tombstone.schema.json` | `nodeId`, `erasureId` | 영구 삭제가 만든다. 같은 ID 재사용을 막는다 |

Edge의 방향은 "의존"이다. `from`이 `to`에 기댄다. 그래서 `to` Node가 바뀌면 `from` Node가 영향 후보가 된다.
영향 전파는 `confirmed`이면서 `related_to`가 아닌 Edge만 따라 역방향으로 퍼진다. `watchPaths`가 있으면 `to` Node의 그
JSON Pointer 경로가 바뀔 때만 그 Edge가 직접 후보가 된다(뿌리에서 한 단계, depth 0에서만 적용). `suggested` Edge는
경고로만 드러나고 영향을 만들지 않는다([`core/query.py`](../src/inspan/core/query.py) `ModelQuery.impact`,
[`core/proposal_compiler.py`](../src/inspan/core/proposal_compiler.py) `compute_impacts`). 후보의 경로는 hop 표 하나(`impactHops`)에 두고
[`core/impact_paths.py`](../src/inspan/core/impact_paths.py)가 읽는다. 순환은 confirmed·non-`related_to` Edge를
모두 합친 한 방향 그래프에서 판정하며([`core/graph_traversal.py`](../src/inspan/core/graph_traversal.py)), Compiler와 Apply는
최종 그래프에 남은 확정 순환을 모두 거부한다(새 순환이든, 끊지 않은 기존 순환이든). 현재 모델의 순환은 `validate`에서
경고일 뿐이라서 그 순환을 끊는 Proposal은 통과한다.

Node `lifecycle` 전이는 `draft → review/deprecated`, `review → draft/approved/deprecated`, `approved → draft/review/deprecated`,
`deprecated → draft`를 허용한다
([`core/node_lifecycle.py`](../src/inspan/core/node_lifecycle.py) `TRANSITIONS`). `title`·`summary`·`content`의 정규 해시가 바뀌면
`review`/`approved` Node는 `draft`로 돌아간다(`revise_node`). lifecycle은 실행 승인과 별개다.

### 실행 계약 레코드

모델 밖에서 단계를 잇는 문서다. 대부분 `--out`으로 앱 폴더(관례상 `design/`)에 새 파일로 쓰이고, 다음 명령의 입력이 된다.

| 레코드 | `kind` / 위치 | 스키마 | 만드는 곳 | 쓰는 곳 |
| --- | --- | --- | --- | --- |
| Input bundle | `input_bundle`, `--out` 파일 | `intake.schema.json` `$defs.bundle` | `intake.ingest_sources` | `interview start --input` |
| Input catalog | `input_catalog`, `--out` 파일 | `bulk-input.schema.json` `$defs.catalog` | `bulk_input.scan_folder`, `classify_by_rules`, `classify_files` | `bulk classify/status/index` |
| Section index | `section_index`, `--out` 파일 | `bulk-input.schema.json` `$defs.index`(`origin`·`unindexed` 포함, 구역의 선택 `factIds`) | `bulk_input.build_index`, `scanner.inventory_index`(`bulk_input.attach_scan_facts`) | `bulk sections/section/ledger init/batch/split/decide/status` |
| Ledger | `ledger`, `--out` 파일 | `bulk-input.schema.json` `$defs.ledger`(`indexContentHash` 포함, 선택 `previousFileIds`) | `ledger.ledger_init`, `make_batch`, `link_batch`(Proposal의 질문·가정 복사), `decide`, `rebase_ledger` | `bulk status`(reflected는 `changes/`에서 계산), `bulk map` |
| Batch brief | `batch_brief`, `--brief-out` 파일 | `bulk-input.schema.json` `$defs.brief`(scan 색인이면 구역의 `fileId`·`factIds`) | `ledger.make_batch` | host AI(Scanner) |
| Scan inventory | `scan_inventory`, `--out` 파일 | `scan-inventory.schema.json` | `scanner.scan_inventory` | `scan status/index`, `validate-proposal --inventory`, host AI(Scanner) |
| Interview brief | `interview_brief`, `--out` 파일 | `intake.schema.json` `$defs.brief` | `intake.start_interview` 등 | host AI(Modeling) |
| Modeling handoff | `modeling_handoff`, stdout 또는 `--out` 파일 | 없음(검증하지 않음) | `intake.interview_handoff` | host AI(Modeling) |
| Proposal | `modeling_proposal`, `design/*.proposal.json` | `proposal.schema.json` | host AI | `validate-proposal`, `compile` |
| Plan | `{changeSet, compileInfo}` | ChangeSet 스키마 | `proposal_compiler.compile_proposal` | `prepare` |
| Prepared apply | `prepared_apply` | `prepared-apply.schema.json`(`impactAnalysis`·`requiredBy` 포함) | `apply_engine.prepare_apply` | `approve`, `apply` |
| Prepared erasure | `prepared_erasure` | `prepared-erasure.schema.json` | `erasure.prepare_erasure` | `approve`, `apply` |
| Approval | `status: approved`(또는 `rejected`), `requestHash`, `approvedBy`, `approvedAt`, `approvedVia`(`interactive_tty`·`non_interactive`·`gui`·`ai_decision`), 거부나 사람 승인의 선택 `reason`(그 사람의 말. 중요 값을 깨는 요청의 `non_interactive` 승인에는 필요), `ai_decision`의 `reason`·`evidence` | `approval.schema.json` | `cli.apply.approve_request`, `gui.approve`(승인 대기 카드) | `apply --approval`, `gui.pending`(`prepared_requests.rejection_of`와 같은 규칙의 거부면 목록에서 뺌: `NAME.approval.json`은 requestHash와 상관없이, 공유 `approval.json`은 같은 requestHash만), `cli.apply.refuse_rejected`(결정 자리의 거부면 `apply`·`change`를 거절), `gui.approve`(`blockedBy`·`canReject`) |
| Apply result | `apply_result` | `apply-result.schema.json` | `apply_engine.result_for` | 사람, host AI |
| Erasure result | `erasure_result`(`transactionId`는 `er_` ID, `irreversible: true`) | 없음 | `erasure._result` | 사람, host AI |
| Transaction manifest | `transactions/tx_<32hex>/manifest.json` | `transaction.schema.json`(선택 `beforeOpaque`) | `apply_engine.save_manifest` | 복구, 이력 |
| Validation report | `validations/tx_<32hex>.json` | `validation.schema.json` | `apply_engine._apply_changeset` | `history` |
| Erasure event | `erasures/events/er_<32hex>.json` | `erasure-event.schema.json` | `erasure._save_event` | 복구 장벽, `inspan erasure` |
| Decision ack | `decision-acks/dack_<32hex>.json` | `decision-ack.schema.json` | `ai_decisions.record_ack`(`inspan decisions ack`) | `ai_decisions`(피드의 확인 위치), `open_items`(`decisions`) |
| Migration audit | `audits/aud_<32hex>.json`, `audits/av_<32hex>.json` | `audit-record.schema.json` | `migration_audit.start`, `migration_audit.record` | `migration_audit.state`, `open_items`(`migration`), `erasure`(표본 식별자 정제·해당 판정 삭제) |
| Important kept | `important-kept/ik_<32hex>.json` | `important-kept.schema.json` | `important_kept.record_stop`(`inspan change` 종료 4), `important_kept.keep_value`(`inspan important keep`) | `important_kept`(상태, `inspan important`), `ai_decisions`(`importantKept`), `open_items`(`important`), `session_start`, `cli.history`(`log`), `erasure`(삭제) |
| Impact review | `reviews/<chg>/<n_id>/ir_<uuid>.json` | `impact-review.schema.json` | `impact_review.record_impact_review` | `impact-review show`, `trace --reviews`, implementation-check, 관찰 record(`--impact-review`) |
| Artifact observation | `artifact-observations/<a_id>/ao_<hex>.json` | `artifact-observation.schema.json`(선택 `designChange`) | `artifact_observation.record_artifact_observation` | drift, code-targets, implementation-check, test-run |
| Test run | `test-runs/tr_<hex>.json` | `test-run.schema.json` | `test_runs.record_test_run` | implementation-check, 보고서 |
| Git link | `git-links/<chg>/gl_<hex>.json` | `git-link.schema.json` | `git_integration.record_git_link` | drift `--since`, View 문서, `trace --git` |
| Restructuring | ChangeSet/Proposal의 `restructuring` 필드 | `restructuring.schema.json` | host AI | `restructuring.validate_restructuring` |
| Quality report | `quality_report`(stdout) | `quality-report.schema.json` | `design_quality.inspect_quality` | 테스트만 스키마로 검사 |

`requestHash`가 단계를 묶는다. prepared 요청 자체의 정규 JSON 해시이고(`apply_engine.request_hash`) 승인은 이 값에 묶인다.
Apply는 현재 프로젝트로 요청을 다시 만들어 같은지 확인한다(`apply_engine.rebuild_request`). 관찰·테스트·Git·검토 기록은
요청을 바꾸지 않는다.

### 관계도

```mermaid
erDiagram
    CONFIG ||--o{ NODE : "approval 정책"
    NODE ||--o{ EDGE : "from (의존하는 쪽)"
    NODE ||--o{ EDGE : "to (의존 대상)"
    VIEW }o--o{ NODE : "sections.nodeIds"
    ARTIFACT ||--o{ BINDING : "bindings"
    BINDING }o--|| NODE : "nodeId"
    ARTIFACT ||--o{ UNIT : "units"
    BINDING }o--o| UNIT : "unitId"
    CHANGESET ||--o{ OPERATION : "operations"
    OPERATION }o--|| NODE : "대상 (entity node)"
    CHANGESET ||--o{ IMPACT : "impacts"
    IMPACT }o--|| NODE : "후보 Node"
    CHANGESET ||--o| TRANSACTION : "적용 저널 tx_"
    TRANSACTION ||--|| VALIDATION : "validations/tx_"
    CHANGESET ||--o{ IMPACT_REVIEW : "reviews/chg/node"
    CHANGESET ||--o{ GIT_LINK : "git-links/chg"
    ARTIFACT ||--o{ OBSERVATION : "artifact-observations"
    TEST_RUN }o--o{ OBSERVATION : "observations"
    TEST_RUN }o--o{ NODE : "nodeIds (verifies)"
    TRASH ||--|| NODE : "삭제된 원본"
    TOMBSTONE ||--|| NODE : "영구 삭제된 ID"
    NODE {
        string id PK
        string key
        string layer
        string type
        int revision
        string lifecycle
        object content
    }
    EDGE {
        string id PK
        string from FK
        string to FK
        string type
        string status
        array watchPaths
    }
    VIEW {
        string id PK
        int revision
        array sections
    }
    ARTIFACT {
        string id PK
        string path
        string schemaVersion
        int revision
    }
    CHANGESET {
        string id PK
        string status
        object trigger
        object approval
        string reverts
    }
    TRANSACTION {
        string transactionId PK
        string status
        string manifestHash
    }
    TEST_RUN {
        string id PK
        string outcome
        int exitCode
    }
    GIT_LINK {
        string id PK
        string commitOid
        string actor
    }
```

### 스키마 폴더

`schemaVersion`이 있는 계약과 레코드는 모두 `0.0.1`이고, 스키마는 종류마다 하나씩 [`schemas`](../schemas)에 있다
(파일별 대상은 [6.3](#63-schemas)). 쓰는 쪽은 모두 `core.resources.SCHEMA_VERSION`을 적고, 읽는 쪽은 모두 `schema_directory()`의
스키마로 검사한다. 스키마마다 `schemaVersion`을 const로 두므로 다른 버전의 레코드는 스키마 검사에서 거부된다(오류 문구는
`schema_messages`가 만든다). Proposal 스키마 하나가 일반 연산
Proposal과 repair 연산(`replace_*`, `discard_*`, `restore_journal_*`, `rekey_node`)만 담는 repair Proposal을 함께 정의하고, 둘을 섞으면 거부한다.
스키마로 쓸 수 없는 repair 규칙(경로 = 대상 파일, journal repair는 `sourceTransactionId`를 바꾼다)은 `validate.repair_operation_issues`가
검사한다.
스키마 파일은 버전 하위 폴더 없이 `schemas/` 바로 아래에 둔다. `schema_directory()`는 설치된 wheel 안(`inspan/schemas`)을 먼저 보고, 없으면 원본 checkout의 `schemas/`를 찾는다(`resource_directory`).
패키지 버전은 `inspan.__version__`, 저장 데이터 규격은 `SCHEMA_VERSION`으로 구분한다. 패키지 배포만으로 데이터 규격을 올리지 않으며,
다른 데이터 규격을 지원하려면 호환성 검사와 변환 경로를 별도로 정해야 한다. 현재 읽기·쓰기는 `schemaVersion: "0.0.1"`만 지원한다.

---

## 3. 디스크 위 저장소(.inspan/)

### 트리

`inspan init`이 만드는 것과, 이후 명령이 처음 쓸 때 생기는 것을 함께 보인다. `(init)` 표시는 init이 빈 폴더로 만든다는 뜻이다.

```text
<app>/                                      사용자의 앱 폴더 (없으면 init이 빈 폴더 하나만 만든다. 앱은 만들지 않는다)
├── .inspan.lock                       Core 전체가 공유하는 OS 잠금 파일. 지우지 않는다
├── .inspan-init-*/                    init staging. 정상이면 사라지고, 강제 종료 때만 남는다
├── AGENTS.md | CLAUDE.md | GEMINI.md       init --adapter 또는 adapter install의 관리 블록
├── .cursor/rules/inspan.mdc           (cursor 전용 파일)
├── .github/copilot-instructions.md         (copilot)
├── AGENTS.override.md                      사용자 파일. 내용이 있으면 codex 블록이 shadowed
├── design/                                 관례상 작업 파일 폴더(--out 대상). Core가 강제하지 않는다
│   ├── *.proposal.json *.plan.json *.prepared.json *.approval.json ...
│   ├── docs/                               inspan gui 기본 export 폴더
│   │   └── .exports.json                   GUI 저장 이력과 sourceHash
│   └── gui/                                inspan gui 기본 작업 폴더(--work-dir). --read-only로 띄운 서버는 쓰지 않는다
│       ├── <세션 ID>/                       준비한 검토 배치: draft · proposal · plan · prepared · session(.json), 버리면 abandon.json
│       │   └── approval.json               사람이 inspan apply --approve나 approve --out으로 만든다. GUI는 읽지도 쓰지도 않는다
│       └── defers/*.json                   보류와 보류 해제 기록(요청 하나에 파일 하나)
└── .inspan/
    ├── config.json                         (init) 프로젝트 설정, 승인 정책
    ├── model/
    │   ├── nodes/<n_id>.json               (init) Node
    │   ├── edges/<e_id>.json               (init) Edge
    │   ├── views/<v_id>.json               (init) View
    │   └── artifacts/<a_id>.json           (init) Artifact
    ├── changes/<chg_id>.json               (init) ChangeSet 이력
    ├── transactions/tx_<32hex>/manifest.json   (init) Apply write-ahead 저널
    ├── validations/tx_<32hex>.json         (init) 적용 시점 구조 검증 보고
    ├── trash/nodes/<t_id>.json             휴지통 항목
    ├── erasures/
    │   ├── nodes/<n_id>.json               영구 삭제 tombstone
    │   └── events/er_<32hex>.json          영구 삭제 저널·영수증
    ├── reviews/<chg>/<n_id>/ir_<uuid>.json 영향 검토 기록(append-only)
    ├── artifact-observations/<a_id>/ao_<hex>.json  파일 관찰 기록(append-only)
    ├── test-runs/tr_<hex>.json             테스트 실행 기록(append-only)
    ├── git-links/<chg>/gl_<hex>.json       Git 커밋 연결 기록(append-only)
    ├── change-reviews/<chg>/crv_<32hex>.json  사후 검토 수락 기록(append-only, approval.deferReview)
    ├── decision-acks/dack_<32hex>.json    AI 결정 확인 기록(append-only, approval.decider ai)
    ├── important-kept/ik_<32hex>.json     바꾸라는 요청에도 유지한 중요 값의 기록(append-only)
    ├── audits/aud_<32hex>.json           코드 이관 표본 감사 시작 기록(append-only)
    ├── audits/av_<32hex>.json            표본의 사람 판정 기록(append-only)
    ├── cache/                              (init) 파생 파일. 안의 파일은 지워도 다시 만든다(폴더가 없으면 쓰지 않는다)
    │   ├── transactions-index.json
    │   └── drafts.json                    ChangeSet 기반 draft 구간과 저널 사실
    └── inputs/                             (init) 사람용 관례 폴더. Core가 자동으로 읽지 않는다
        ├── inbox/
        └── 00-foundation/ 01-domain/ 02-product/ 03-design/ 04-architecture/ 05-engineering/ 06-features/
```

### 경로별 목적, 쓰는 곳, 읽는 곳

| 경로 | 목적 | 쓰는 곳 | 읽는 곳 |
| --- | --- | --- | --- |
| `<app>/.inspan.lock` | 공유(읽기)/배타(쓰기) OS 잠금. `fcntl.flock`, Windows는 `msvcrt` 바이트 범위(64 reader slot) | `model_store.project_lock`(`O_CREAT\|O_NOFOLLOW`, 0o600) | 모든 `project_access`, `project.init_project`, `agent_adapter.install_adapter` |
| `<app>/.inspan-init-*/` | init 임시 staging | `project.init_project`(`TemporaryDirectory`) | 없음 |
| `config.json` | 설정·승인·content·구현 정책 | `init_project`(`atomic_write`), Apply(`update_config`) | `read_snapshot` → 거의 모든 모듈, `project._check_store`(존재 확인) |
| `model/nodes`, `model/edges`, `model/views`, `model/artifacts` | 정식 설계 그래프 | `apply_engine._apply_changeset`, `apply_engine._restore`, `erasure._resume`(Node 삭제) | `model_store.read_snapshot` → `ModelQuery`, `validate`, compile/prepare/apply, 렌더러, GUI. `validate_proposal`도 `partition_snapshot`으로 읽는다 |
| `changes/<chg>.json` | ChangeSet 이력(계획과 applied 기록) | Apply(같은 저널 안), `erasure`(정제 재작성) | `history.HistoryQuery`(스키마와 문서 안 규칙까지 검사하는 유일한 곳), `apply_engine._prepare`(중복 검사), `node_trash.reserved_node_ids`, `proposal_compiler`(ID 재사용 검사). 현재 모델을 읽는 쪽은 `model_store.recorded_changes`로 읽고 모양이 아닌 파일은 건너뛴다 |
| `transactions/tx_*/manifest.json` | write-ahead 저널. `request`(prepared 전체), `approval`, `files[path, before, after(Base64), 해시]`, `status`, `manifestHash` | `apply_engine.save_manifest`, `erasure`(정제) | `model_store.transaction_index`(복구 장벽), `apply_engine.load_manifest`, `history`, `rollback`, `git_integration` |
| `validations/tx_*.json` | 쓴 Node별(Config 연산이면 전체) `structural: passed`, `semantic: unverified`, contentValidation, 전체 live Node의 계약별 개수 `coverage` | Apply(저널 포함), `erasure`(정제) | `history.HistoryQuery._load`(파일이 없으면 저널 사본을 경고와 함께 보인다), `erasure._build`(정제) |
| `trash/nodes/<t_id>.json` | 삭제 직전 Node 원본 | Apply(trash create/delete), `erasure` | `read_snapshot`, `ModelQuery.get_trash`, `node_trash`, `rollback` |
| `erasures/nodes/<n_id>.json` | 영구 삭제 ID 예약 | `erasure._resume` | `read_snapshot`, `validate`, `node_trash.reserved_node_ids` |
| `erasures/events/er_*.json` | 영구 삭제 영수증. `committed`가 아니면 복구 장벽 | `erasure._save_event` | `erasure.pending_erasures`(`model_store.project_access`가 lazy 호출), `erasure.get_erasure_status`(`inspan erasure`) |
| `reviews/...` | 영향 후보별 판단 체인 | `impact_review.record_impact_review` | `impact_review`(`candidate_reviews` → implementation_check, artifact_observation), `erasure._review_updates`(삭제) |
| `artifact-observations/...` | 파일 바이트와 설계 기준 해시, 설계만 바뀐 재관찰의 근거(`designChange`) | `artifact_observation.record_artifact_observation`, `artifact_observation.observe_generated`(생성 문서: `render --doc`만), `erasure._observation_updates`(근거가 소거 Node를 담을 수 있는 기록 삭제) | `observation_records`/`observation_status` → drift, code_targets, implementation_check, test_runs, impact_review, design_overview, generated_docs, gui |
| `test-runs/tr_*.json` | 세션이 보고한 테스트 실행 | `test_runs.record_test_run`, `erasure`(삭제) | `test_runs`, `implementation_check`, `design_overview`, `gui.api` |
| `git-links/<chg>/gl_*.json` | ChangeSet과 Git 커밋의 귀속 연결 | `git_integration.record_git_link` | `git_integration`, `drift._covered_nodes`, `view_renderer._linked_commits` |
| `change-reviews/<chg>/crv_*.json` | 승인 없이 적용된(`approval.status: deferred`) ChangeSet의 사람의 수락. 스냅샷·요청 해시 밖 | `change_review.record_change_review`(`inspan change-review accept`, `gui.deferred`) | `change_review`(큐·열린 수 → `apply_engine._prepare`), `history`(`review`), `open_items`(`deferred`), `gui.pending`, `cli.loop_mode` |
| `decision-acks/dack_*.json` | 사람이 AI 결정 피드를 어디까지 확인했는지. 스냅샷·요청 해시 밖 | `ai_decisions.record_ack`(`inspan decisions ack`) | `ai_decisions`(`decision_feed`, `decider_status`), `open_items`(`decisions`) |
| `important-kept/ik_*.json` | 요청이 바꾸라고 한 중요 값(`x-important`)을 세션·AI·사람이 유지했다는 기록(누가·언제·값·`why`·요청의 말·이유·티켓). 스냅샷·요청 해시 밖 | `important_kept.record_stop`(`change` 종료 4), `important_kept.keep_value`(`inspan important keep`), `erasure`(그 Node의 기록 삭제) | `important_kept`(`kept_records`, `important_values`), `ai_decisions.decision_feed`, `open_items`(`important`), `session_start`, `cli.history`(`log`) |
| `cache/transactions-index.json` | 저널 파생 인덱스(status, changeSetId, requestHash, targetIds, createdAt, 경로별 `files: {path: [beforeHash, afterHash]}`(소거 항목 제외), partial, size/mtime). 형식이 다르면 다시 만든다 | `model_store._write_index`(gate 진입, apply·recover·erasure 완료 후) | `model_store.pending_transactions`, `apply_engine._prepare`, `history._load`, `node_trash`, `model_repair`(`files`), `gui.api.ModelCache`(구조 검증 실패 때만, 저장 없음) |
| `cache/drafts.json` | draft 구간과 모호한 이력의 저널 판독 결과. ChangeSet 수·최신 이력·grace가 바뀌면 구간을 다시 계산한다 | `draft_age.draft_rows`(기존 cache 폴더에서만, hook은 저장하지 않음) | `draft_age` → `open_items`, `session_start`, `claude_hook` |
| `audits/aud_*.json`, `audits/av_*.json` | 승인된 이관 설정 아래 결정적 표본과 사람 또는 all 범위 AI 판정. Apply 스냅샷·요청 해시 밖의 append-only 기록 | `migration_audit.start`, `migration_audit.record`(사람 터미널 또는 all 범위 AI); `erasure`(표본 식별자 정제·해당 판정 삭제) | `migration_audit.state` → `open_items`, `cli.audit` |
| `inputs/*` | 원본 자료를 사람이 분류해 두는 곳 | init(빈 폴더), 사람 | 사용자가 `inspan ingest`에 지정할 때만 |
| `**/.inspan-*.tmp` | `atomic_write` 임시 파일 | `model_store.atomic_write` | `erasure`(남은 것 정리) |
| `design/*.json` 등 `--out` 대상 | 단계 사이 작업 문서 | `cli.common.write_output_bytes`(`open('xb')` + fsync) | `cli.common.load_object` |
| `<export_dir>/...`, `.exports.json` | GUI가 저장한 문서와 그 색인 | `gui.export.export_document` | `gui.export.exports_payload` |
| `<work_dir>/<세션 ID>/*.json`, `<work_dir>/defers/*.json` | GUI 검토 배치(세션)와 보류 기록. 모델 레코드가 아니고 Core는 읽지 않는다. 세션의 `prepared.json`만 사람이 `inspan approve`·`inspan apply`에 넘긴다 | `gui.sessions.create_session`, `abandon_session`, `save_defers`(`--read-only`로 띄운 서버에는 없음. `cli.common.write_output_bytes`로 배타 생성하고 고쳐 쓰지 않는다) | `gui.sessions.WorkFolder`(모든 `inspan gui` 서버) |

### 저장소 gate

모든 Core 읽기·쓰기는 `model_store.project_access(project, mode, wait, recovery)` 안에서 일어난다. 이 함수가 저장소
일관성의 중심이다.

1. `.inspan`을 `resolve(strict=True)`로 확인하고 `project_lock`으로 형제 파일 `.inspan.lock`을 잠근다.
   `mode='read'`는 공유, `mode='write'`(기본값)는 배타다. 같은 스레드의 read→write 승격은 `StoreError`로 막는다.
2. 잠금이 바쁘면 0.05초 간격으로 `wait`초(API 기본 0, `inspan --wait`; CLI는 읽기만 하는 명령이면 기본 10초, 쓰는 명령은 0)까지 재시도하고, 넘으면 `StoreBusyError`(`STORE_BUSY`)다.
3. `recovery=True`가 아니면 복구 장벽을 검사한다. 먼저 `erasure.pending_erasures`, 다음 `pending_transactions`.
   미완료 작업이 있으면 읽기 명령까지 모두 `RecoveryRequiredError`(`RECOVERY_REQUIRED`)로 막힌다. 이 검사는 manifest의
   `status`와 `transactionId`만 본다. `manifestHash`와 전체 계약은 그 저널을 쓰는 작업이 `apply_engine.load_manifest`로 검사한다.
4. 같은 스레드의 중첩 호출은 이미 통과한 장벽을 다시 검사하지 않는다(`_barrier_roots`).

파일 하나는 `atomic_write`(같은 폴더 `mkstemp` → fsync → `os.replace` → 디렉터리 fsync)로 원자적으로 바뀐다. 여러 파일의
일관성은 Apply 저널이 책임진다. JSON은 `encode_json`(sort_keys, indent 2, `ensure_ascii=False`, NaN 거부)이 정규형을 만들고,
`decode_json`은 중복 키와 NaN을 거부한다.

---

## 4. 소스 모듈 구조

`src/inspan`은 하위 패키지 일곱 개로 나뉜다. 맨 위에는 `__init__`(버전)과 `__main__`(`python -m inspan`)만 둔다.
외부 런타임 의존성은 `jsonschema`와 `rfc3339-validator` 두 개다. 이 문서의 본문은 접두어가 없는 모듈을 파일 이름으로만 적는다(`apply_engine`은 `core/apply_engine.py`). `cli/`·`gui/`의 모듈과 이름만으로 어느 것인지 흐린 모듈은 패키지를 붙여 적는다(`cli.history`, `gui.history`, `core.query`, `core.resources`, `report.renderer`, `report.text`, `report.tokens`. 접두어 없는 `history`는 `core/history.py`, `intake`는 `intake/intake.py`).

| 패키지 | 모듈 | 한 줄 설명 |
| --- | --- | --- |
| `core/` | `model_store`, `resources`, `query`, `project`, `file_fingerprint`, `artifact_model`, `artifact_observation`, `content_validation`, `content_shape`, `schema_messages`, `validate`, `validation_report`, `approval`, `apply_engine`, `proposal_compiler`, `validate_proposal`, `view_model`, `node_lifecycle`, `node_trash`, `erasure`, `history`, `export`, `rollback`, `record_order`, `restructuring`, `impact`, `impact_paths`, `impact_review`, `graph_traversal`, `model_repair`, `repair_proposal`, `repair_restore`, `rule_scope`, `rule_checks`, `conflict_record`, `not_in_code`, `important`, `important_kept`, `request_summary`, `prepared_requests`, `bulk_input`, `change_review`, `ai_decisions`, `inferred_record`, `answers`, `proposal_questions`, `skeleton`, `scan_refs`, `draft_hold`, `draft_age`, `draft_settle`, `migration`, `migration_audit` | 잠금·원자적 쓰기·정규 JSON, 스냅샷 조회와 구조 검증, Proposal → ChangeSet → prepared → 저널 적용, 이력·보정·삭제·재배분·영향 기록, 중요 값 유지 기록, standard/all AI 승인 범위와 실제 결정 피드, 깨진 레코드 복구, 번들 리소스 찾기 |
| `code/` | `scanner`, `source_scan`, `text_scan`, `unit_scan`, `code_targets`, `drift`, `rule_check`, `implementation_check`, `test_runs`, `outside_commits`, `design_lag`, `git_read`, `git_integration`, `merge_guard` | 설계 Node와 앱 파일·테스트·Git을 잇는 스캔, 기록, 점검, 설계 지연. 여러 ChangeSet의 명시적 범위를 실행 전에 고정한 단일 테스트 기록도 확인한다. |
| `intake/` | `intake`, `ledger`(`ledger_core`, `ledger_records`, `ledger_inflight`, `ledger_progress`, `ledger_sources`, `ledger_drift`, `ledger_find`, `ledger_fork`), `source_report` | 모델 밖 입력 작업 문서와 대량 입력 장부, 골격 발췌·scan 상태·AI 판단 전달 |
| `ai/` | `agent_adapter`, `agent_context`, `claude_hook`, `claude_guard` | host AI 지침 연결(`init --adapter`의 순차 설치 포함), 역할 문맥, Claude Code hook과 승인·저장소 가드 |
| `report/` | `view_renderer`, `generated_docs`, `renderer`, `text`, `tokens`, `design_overview`, `design_quality`, `graph_layout`, `open_items`, `scope_gate`, `session_start` | View 문서와 생성 문서, 설계 점검 보고서, 공용 집계, 레이아웃, 색 토큰, 품질 조언, 남은 일과 작업 범위 게이트, 세션 시작 묶음. 남은 작업(`activity`)과 AI 활동 알림(`notifications`)을 별도 집계한다. |
| `cli/` | `entry`, `main`, `common`, `setup`, `intake`, `bulk`, `apply`, `check`, `finish`, `fix`, `history`, `query`, `loop_mode`, `render`, `answers`, `audit` | 명령 파싱과 명령별 실행. 콘솔 스크립트는 `inspan.cli.entry:main`(PreToolUse 가드 hook만 바로 답하고 나머지는 `main.main`으로). `finish --include-change`는 실제 실행 전 관련 변경의 검증 범위를 고정한다. |
| `gui/` | `server`, `api`, `overview`, `find`, `focus`, `lens`, `reach`, `source`, `history`, `search`, `steps`, `structure`, `review`, `sessions`, `pending`, `approve`, `deferred`, `export`, `static/*` | 로컬 HTTP 서버, 읽기 API, 연결·전체 플로우·업무 단계·구조·검토 탭, 승인 대기 카드, 문서 저장, 브라우저 모듈 |

의존 방향은 대체로 `cli`·`gui` → `report`·`intake`·`code`·`ai` → `core`다. 예외로 `core.artifact_observation`이 함수 안에서
`intake.ledger`를 늦게 import한다(장부 모듈이 Compiler와 Apply를 import하므로).

### 층 사이 주요 import

화살표는 "import한다"는 뜻이다. 전체 그래프는 너무 촘촘해 층 단위로 접었고, 모듈별 정확한 import 목록은
[6.1](#61-srcinspanpy)의 표에 있다. 점선은 함수 안에서 하는 lazy import다.

```mermaid
flowchart TB
    subgraph ENTRY["입구"]
        MAIN["__main__"]
        CLI["cli"]
        PRJ["project"]
        RES["core.resources"]
        ADP["agent_adapter · agent_context · intake"]
    end
    subgraph BASE["저장소 기반"]
        MS["model_store"]
        FP["file_fingerprint"]
    end
    subgraph QUERY["질의 · 검증"]
        CQ["core.query"]
        VAL["validate · content_validation"]
        HELP["graph_traversal · node_lifecycle<br/>view_model · artifact_model"]
        DQ["design_quality"]
    end
    subgraph PIPE["변경 파이프라인"]
        VP["validate_proposal"]
        PC["proposal_compiler"]
        AE["apply_engine"]
        APR["approval"]
        HIS["history"]
        SIDE["rollback · node_trash · restructuring<br/>erasure · impact_review"]
    end
    subgraph LINK["코드 연결"]
        AO["artifact_observation · record_order"]
        SCAN["source_scan · text_scan · unit_scan"]
        DR["drift · code_targets<br/>implementation_check · test_runs"]
        GIT["git_read · git_integration"]
    end
    subgraph OUT["출력"]
        DO["design_overview"]
        RR["view_renderer · report.renderer<br/>report.text"]
        LAY["graph_layout · report.tokens"]
    end
    subgraph GUI["GUI"]
        GS["gui.server"]
        GA["gui.api · gui.overview · gui.export"]
        GW["gui.review · gui.sessions"]
        GP["gui.pending · gui.approve"]
    end
    MAIN --> CLI
    CLI --> PRJ
    CLI --> ADP
    CLI --> PIPE
    CLI --> QUERY
    CLI --> LINK
    CLI --> RR
    CLI -.->|"lazy"| GS
    GS --> CLI
    GS --> GA
    GS --> GW
    GW --> GA
    GW -->|"cycle_path · compile_proposal"| PC
    GW -->|"prepare_apply"| AE
    GS --> GP
    GP --> GA
    GP -->|"apply_changeset"| AE
    GP -->|"decision_path · rejection_of"| CLI
    GA --> QUERY
    GA --> LINK
    GA --> DO
    GA --> RR
    PC --> VP
    PC --> CQ
    PC --> VAL
    PC --> HELP
    AE --> PC
    AE --> APR
    AE --> VAL
    AE -->|"node_trash"| SIDE
    AE -.->|"lazy rollback · restructuring · erasure"| SIDE
    SIDE --> AE
    HIS --> AE
    VAL --> HELP
    CQ --> MS
    VAL --> MS
    AE --> MS
    MS -.->|"lazy pending_erasures"| SIDE
    AO --> AE
    AO --> FP
    SCAN --> FP
    DR --> AO
    DR --> SCAN
    DR --> GIT
    GIT --> HIS
    DO --> DQ
    DO --> DR
    DO --> HIS
    RR --> DO
    RR --> LAY
    ADP --> RES
    PRJ --> VAL
```

### 눈여겨볼 순환

순환은 모두 한쪽이 함수 안 lazy import라 import 시점에는 문제가 없다. 새 코드를 넣을 때 top-level로 바꾸면 순환이 터진다.

| 순환 | top-level 쪽 | lazy 쪽 | 이유 |
| --- | --- | --- | --- |
| `cli.main`·`cli.setup` ⇄ `gui.server` | `gui.server` → `cli.main`(`CLIError`, `HANDLED_ERRORS`, `error_envelope`), `cli.setup`(`found_lines`) | `cli.setup.run`의 `gui` 분기 → `gui.server.serve` | GUI가 CLI 오류 봉투를 재사용한다 |
| `model_store` ⇄ `erasure` | `erasure` → `model_store` | `model_store.project_access`/`inspect_pending` → `erasure.pending_erasures` | 소거 영수증이 복구 장벽에 들어간다 |
| `apply_engine` ⇄ `erasure` | 없음(양쪽 모두 lazy) | `apply_engine` → `erasure.apply_erasure/recover_erasure`, `erasure` → `apply_engine.check_model` 등 | prepared_erasure와 `er_` 복구 위임 |
| `apply_engine` ⇄ `rollback` | `rollback` → `apply_engine` | `apply_engine._prepare` → `rollback.validate_rollback` | 보정 ChangeSet을 Apply가 다시 검증한다 |
| `apply_engine` ⇄ `node_trash` ⇄ `proposal_compiler` | `apply_engine` → `node_trash`, `proposal_compiler` → `node_trash` | `node_trash` → `proposal_compiler.compile_proposal`, `apply_engine.prepare_apply` | delete/restore 편의 API가 일반 파이프라인을 다시 탄다 |
| `proposal_compiler` ⇄ `validate_proposal` | `proposal_compiler` → `validate_proposal` | `validate_proposal._content_errors` → `proposal_compiler.config_patch/json_patch` | 최종 Config 기준 content 사전 검사에 패치 함수를 재사용 |
| `artifact_observation` ⇄ `ai_decisions` | 없음(양쪽 모두 lazy) | `artifact_observation.ai_decides` → `ai_decisions.effective_decider`, `ai_decisions._observation_entries` → `artifact_observation.observation_records` | 관찰의 AI 결정(`aiDecision`)은 Core가 세는 decider에서만 받고, 결정 피드가 그 기록을 kind `observation`으로 읽는다 |

순수 모듈(다른 패키지 모듈을 import하지 않음)은 `approval`, `core.resources`, `file_fingerprint`, `git_read`, `graph_layout`,
`graph_traversal`, `report.tokens`, `impact_paths`, `report.text`, `schema_messages`, `text_scan`, `view_model`이다(`source_scan`은 `text_scan`만 import한다). 규칙을 바꿀 때 가장 먼저 테스트하기 쉬운 곳이다.

### 브라우저 모듈 import

```mermaid
flowchart LR
    APP["app.mjs"] --> API["api.mjs"]
    APP --> DET["detail.mjs"]
    APP --> OV["overview.mjs"]
    APP --> STP["steps.mjs"]
    APP --> SVS["structure.mjs"]
    APP --> PEN
    SVS --> API
    SVS --> DET
    SVS --> DOM
    SVS --> I18N
    APP --> REV["review.mjs"]
    APP --> DOCS["docs.mjs"]
    APP --> PAN["panels.mjs"]
    APP --> WIR["wiring.mjs"]
    APP --> FOC["focus.mjs"]
    APP --> FND["find.mjs"]
    APP --> OIT["open-items.mjs"]
    OIT --> API
    OIT --> DOM
    OIT --> I18N
    OV --> OIT
    APP --> SRCH["search.mjs"]
    APP --> BLK["bulk.mjs"]
    WIR --> SRCH
    SRCH --> API
    SRCH --> DOM
    SRCH --> I18N
    BLK --> API
    OV --> BLK
    WIR --> ST["status.mjs"]
    WIR --> STP
    WIR --> REV
    WIR --> FND
    FND --> FOC
    APP --> DOM["dom.mjs"]
    APP --> I18N["i18n.mjs"]
    DET --> API
    DET --> CON["content.mjs"]
    OV --> API
    STP --> API
    STP --> DOM
    STP --> I18N
    REV --> API
    REV --> DET
    REV --> FOC
    REV --> DOM
    REV --> I18N
    REV --> RVB["review-batch.mjs"]
    REV --> RVR["review-rules.mjs"]
    REV --> RVD["review-decisions.mjs"]
    REV --> RVE["review-evidence.mjs"]
    REV --> RVT["review-tray.mjs"]
    REV --> RVS["review-sessions.mjs"]
    REV --> RVW["review-writes.mjs"]
    RVR --> FOC
    RVR --> RVB
    RVD --> RVR
    RVD --> RVB
    RVE --> RVR
    RVE --> API
    RVE --> CON
    RVE --> SRC["source.mjs"]
    RVT --> RVR
    RVT --> RVB
    RVS --> RVR
    RVS --> RVB
    RVS --> API
    RVW --> RVR
    RVW --> RVB
    RVR --> DOM
    RVR --> I18N
    RVE --> DOM
    RVE --> I18N
    RVT --> DOM
    RVT --> I18N
    RVS --> DOM
    RVS --> I18N
    RVD --> I18N
    RVW --> I18N
    RVB --> DOM
    RVB --> I18N
    SRC --> API
    SRC --> DOM
    SRC --> I18N
    DET --> SRC
    DET --> BRK["broken.mjs"]
    OV --> BRK
    OV --> DET
    OV --> HAR["harness.mjs"]
    OV --> PEN["pending.mjs"]
    PEN --> API
    PEN --> DOM
    PEN --> I18N
    PEN --> PRV["pending-review.mjs"]
    PRV --> API
    PRV --> DOM
    PRV --> I18N
    HAR --> API
    HAR --> DOM
    HAR --> I18N
    FOC --> API
    FOC --> GRP["groups.mjs"]
    FOC --> FOR["focus-rules.mjs"]
    FOC --> FRE["focus-reach.mjs"]
    FOC --> FSC["focus-scope.mjs"]
    FOC --> FSO["focus-source.mjs"]
    FOC --> FLE["focus-ledger.mjs"]
    FOR --> GRP
    FRE --> FOR
    FSC --> FOR
    FSO --> FOR
    FLE --> FOR
    FOR --> DOM
    FOR --> I18N
    FRE --> DOM
    FRE --> I18N
    FSC --> DOM
    FSC --> I18N
    FSO --> DOM
    FSO --> I18N
    FLE --> DOM
    FLE --> I18N
    FND --> API
    FND --> DET
    STP --> PAN
    PAN --> DOM
    DOCS --> API
    ST --> API
    CON --> DOM
    DET --> DOM
    OV --> DOM
    DOCS --> DOM
    ST --> DOM
    FOC --> DOM
    FND --> DOM
    DOM --> I18N
    CON --> I18N
    DET --> I18N
    DOCS --> I18N
    OV --> I18N
    ST --> I18N
    FOC --> I18N
    FND --> I18N
    I18N --> EN["strings.en.mjs"]
    I18N --> KO["strings.ko.mjs"]
```

`panels.mjs`는 `dom.mjs`의 `keyLetter`만 import한다. 외부 라이브러리는 없다. 그림은 `static/*.mjs`의 import를 빠짐없이 그린다.

---

## 5. 핵심 흐름

모든 흐름은 같은 입구를 지난다. [`cli.main.main`](../src/inspan/cli/main.py)이 `parser().parse_args`로 명령을 읽고,
`select_project`로 명령 앞뒤 `--project`가 같은 저장소를 가리키는지 확인한 뒤 `run(args)`를 부른다. `run`은
`model_store.set_default_wait(--wait)`를 설정하고(없으면 `default_wait`: 읽기만 하는 명령 10초, `apply`·`change`·`recover`·`init`·`gui`·`adapter`·`finish`·`* record`는 0; `main`이 끝나면 0으로 되돌린다) 명령을 그 모듈(`COMMANDS`)의 `run`에 넘긴다. 명령 모듈은 대부분 `project.find_project`로 `.inspan`을 찾은 다음
Core 함수를 그대로 호출한다. 결과는 `emit`이 stdout에 쓰고(UTF-8 JSON `print_json`, 텍스트 결과는 `print_text`), 예외는 `error_envelope`가
stderr의 `{"error": {"code", "message"}}`로 바꾼다. 쓰는 명령(`writes`)을 `--project` 없이 실행했는데 상위 탐색으로 찾은 `.inspan`이
현재 폴더의 Git worktree 밖이면 `main`이 실행 전에 stderr에 `{"warning": {"code": "PROJECT_OUTSIDE_WORKTREE", …}}` 한 줄을 내고
계속한다(`outside_worktree`).

| 종료 코드 | 뜻 |
| --- | --- |
| 0 | 성공 |
| 1 | `validate` 실패, `repair --check`가 깨진 레코드를 찾음, `validate-proposal` 오류, `quality` `not_checked`, `render`(stdout)의 `validation.structural: failed`, `implementation-check` `incomplete`, `drift --fail-on warning`·`bulk drift --fail-on warning`에 경고 있음, `open-items --fail-on`으로 고른 범주에 항목이 있음(확인하지 않은 범주는 `draft`, 0), `artifact-observation record` 묶음에 기록하지 못한 파일이 있음, `change`의 Proposal 오류, `finish`가 멈춤(관찰 이유·binding 필요, 관찰 실패)이나 남은 일(`status: open`) |
| 2 | 처리된 오류(INVALID_INPUT, STORE_ERROR, RECOVERY_REQUIRED, COMPILE_ERROR, BROKEN_RECORD, ApplyError 코드 등), apply 결과가 `applied`가 아님, recover가 `conflicted`/`recovery_required`, `adapter status`가 `installed`가 아님, `guard install`의 `conflict`, `OUTPUT_WRITE_FAILED` |
| 3 | `INTERNAL_ERROR`(예상하지 못한 예외, `INSPAN_DEBUG`가 있으면 traceback). `cli.common.HANDLED_ERRORS`는 `ValueError`, `OSError`, `NotFoundError`와 구조화 오류만 잡고, 그 밖의 `KeyError`·`TypeError` 등은 Core 버그로 보아 여기로 온다(GUI는 500) |
| 4 | `change`(그리고 `finish`가 내는 `change`)가 승인이 필요해 prepare 뒤 멈춤(`CHANGE_APPROVAL`) |
| 5 | `apply`·`change --observe`가 적용은 했지만 관찰을 다 기록하지 못함(`OBSERVE_INCOMPLETE`: `error` 또는 `skipped` 항목) |
| 64 | argparse 사용법 오류(`main.Parser.error`, `USAGE_ERROR`). 오류 봉투 없는 일반 텍스트 |
| 75 | `retryable`인 처리된 오류(`STORE_BUSY`, `GENERATED_DOC_CHANGED`, `AUDIT_SAMPLE_MOVED`; `main.error_status`, `RETRY_LATER`). `change`의 `StepError`도 같다 |
| 130 | `INTERRUPTED`(Ctrl-C) |
| 141 | stdout을 읽는 쪽이 먼저 닫힘(파이프). 오류 봉투 없음 |

`--out`이 있는 명령은 `cli.common.emit_output` → `write_output_bytes`로 새 파일만 배타적으로 만든다(`open('xb')` + fsync).
이미 있는 경로(끊긴 symlink 포함), 부모 없는 경로, `.inspan` 안, 경로 부분에 `.inspan`/`.inspan.lock`/`.git`이
있는 경로는 거부한다. Core 계산은 끝났는데 파일 쓰기만 실패하면 결과는 stdout에 그대로 내고 `OUTPUT_WRITE_FAILED`(2)로
따로 알린다(`OutputError`). 파일 바이트는 stdout과 같다(`cli.common.encode_json`, 키 순서 유지). 큰 데이터 문서(`LARGE_OUTPUTS`: scan inventory·index,
bulk scan·index·map·status)는 계산 전에 `precheck_outputs`로 대상을 검사하고, `--out`이면 stdout에 `written_summary`(배열을 뺀 요약)만 낸다.

### 5.0 프로젝트 초기화 (`inspan init`)

```mermaid
sequenceDiagram
    participant U as 사람
    participant C as cli.setup.run
    participant P as project.init_project
    participant A as agent_adapter
    participant V as validate.validate_documents
    participant M as model_store
    U->>C: inspan init DIR --name N --mode balanced | --preset greenfield
    C->>P: init_project(directory, name, mode | preset, key_scheme)
    P->>V: 기본 config 검증
    P->>M: project_lock(app/.inspan)
    P->>M: TemporaryDirectory .inspan-init-* 안에 폴더 트리, config.json atomic_write
    P->>M: staged.rename(root), sync_directory(parent)
    opt --adapter를 선택한 경우
        C->>A: install_init_adapters(result, adapter)
        A->>A: install_adapter (both는 codex 다음 claude)
        A-->>C: adapters 또는 INIT_ADAPTER_FAILED + 초기화 결과·복구 명령
    end
    C-->>U: status initialized, projectRoot, config, preset, next, ci, adapters(선택한 경우)
```

1. `cli.setup.run`은 init에 전역 `--project`가 있으면 거부한다. 대상은 위치 인자 `DIRECTORY`(기본 `.`)다.
2. `init_project`는 존재하는 앱 디렉터리만 받는다. 앱을 스캐폴딩하지 않는다.
3. config(`schemaVersion 0.0.1`, `revision 1`, `project.name`(`--name`, 기본은 앱 디렉터리 이름), `approval.defaultMode`·`layerModes`,
   `requiresExplicitApprovalFor` 3종, `ai.adapter: auto`, `validation.contentSchemas`(타입 카탈로그 전체의 (layer, type) 연결,
   `content_validation.new_project_bindings`, [새 프로젝트의 연결](content-schemas.md#새-프로젝트의-연결))를
   만들어 `validate_documents`로 검사한다. `--mode`는 `defaultMode`만 정하고 `layerModes`는 빈 객체다. 배타적인 `--preset`은
   `project.INIT_PRESETS`의 `defaultMode`·`layerModes`를 쓴다(`greenfield`: L0 strict, L1–L2 balanced, L3–L6 autonomous).
   두 프리셋은 `implementation.managed: {roots: ["."]}`도 넣고(lite는 `findings: warn`도), 결과에 `next`(`managed_next`: hook 설치 권장,
   연결 순서, 게이트, `.gitignore` 안내. `guard ci` 명령 줄은 앱이나 그 위에 `.git`이 있을 때만 적고, 없으면 Git 작업 트리가 생긴 뒤에 쓰라고 적는다)를 싣는다. 두 프리셋 모두 앱의
   `.gitignore`에 표준 제외 줄을 덧붙인다(`add_gitignore_entries`).
   `--key-scheme`을 주면 `keyScheme`도 쓴다(`proposal_compiler.issue_key`: `sequential`은 층 접두어의 다음 번호, `hashed`는 Node ID의 SHA-256 앞 hex라 브랜치마다 만든 key가 잘 겹치지 않는다).
4. `project_lock` 아래에서 `.inspan`이 파일이 하나도 없는 실제 폴더이면(`_empty_store`) 빈 폴더를 `rmdir`로 지운다. 그 밖에 `.inspan`이 이미 있으면(파일·symlink 포함) 거부한다.
5. 임시 폴더에 `model/{nodes,edges,views,artifacts}`, `changes`, `transactions`, `validations`, `cache`, `inputs/inbox`,
   `inputs/00-foundation`..`06-features`를 만들고 3단계에서 검사한 `config.json`을 쓴다.
6. `rename` 한 번으로 완성본만 게시한다. 예외로 실패하면 `TemporaryDirectory`가 staging을 지운다. 그래서 `.inspan.lock`만 남고, 프로세스가 강제 종료될 때만 `.inspan-init-*`가 남는다.
7. `--preset loop`면 `init_project`가 돌아온 뒤 `cli.setup.write_ci_workflow`가 `merge_guard.ci_snippet`(머지 게이트 단계 포함)을 작업 트리
   루트의 `.github/workflows/inspan-validate.yml`에 쓴다. Git 작업 트리 밖이면 `no_git`, 파일이 있으면 `exists`로 그대로 두고, 결과에 `ci`를 싣는다.
8. `--adapter`가 있으면 `agent_adapter.install_init_adapters`가 선택한 도구를 연결하고 결과에 `adapters`를 싣는다.
   `both`는 Codex 다음 Claude 순서여서 `AGENTS.md`의 공통 블록을 `CLAUDE.md`가 import한다. 알려진 현재 Claude 본문의 import 형태가 맞지 않으면 `upgrade_adapter`로 정리한다.
   hook은 자동 설치하지 않는다. `next`의 호스트 연결 권장은 선택한 호스트의 시작·재로드 안내로 바꾸고 다른 안내는 유지한다.
   연결 실패는 `INIT_ADAPTER_FAILED`(2)이며 `initialized`(완료된 `adapters` 포함)·`failedAdapter`·`cause`·`nextArgv`·`next`를 돌려준다.
   초기화와 연결 전체를 되돌리는 트랜잭션은 없으며, 저장소와 완료 블록을 보존하고 남은 `adapter install` 또는 `adapter upgrade` 명령으로 이어간다.

### 5.1 입력 수집과 인터뷰 → Modeling Proposal

```mermaid
sequenceDiagram
    participant U as 사람
    participant AI as host AI
    participant C as inspan CLI
    participant I as intake
    participant F as file_fingerprint
    participant D as design 폴더
    U->>AI: 기획서 파일과 요구
    AI->>C: inspan ingest spec.md --out design/bundle.json
    C->>I: ingest_sources(paths, max_chars)
    I->>F: read_source_file (sha256, 크기, 안정성)
    I-->>C: input_bundle
    C->>D: write_output_bytes (배타 생성)
    AI->>C: inspan interview start --input bundle --out brief1
    C->>I: start_interview → iv_ ID, revision 1
    AI->>C: inspan interview ask brief1 --question q.json --out brief2
    C->>I: add_question (미응답 최대 2개)
    AI->>U: 선택지 질문
    U->>AI: 답
    AI->>C: inspan interview answer brief2 QID --choice opt --actor 이름 --out brief3
    AI->>C: inspan interview read brief3 SRC --coverage full --anchor 절 --actor 이름 --out brief4
    AI->>C: inspan interview handoff brief4
    C->>I: interview_handoff → readyForModeling, blockingQuestionIds, sourceGapIds
    AI->>D: design/x.proposal.json 작성 (agents/modeling.md)
    AI->>C: inspan validate-proposal x.proposal.json
    C-->>AI: errors 없으면 exit 0
```

1. `ingest`, `interview`, `agent show`, `approve`는 프로젝트를 고르지 않는다. 전역 `--project`가 있으면 거부하고,
   `find_project`도 부르지 않으므로 init 전에도 동작한다.
2. [`intake.ingest_sources`](../src/inspan/intake/intake.py)는 1–20개 파일(각 20 MiB 이하)을 `file_fingerprint.read_source_file`로
   읽어 sha256·크기와 UTF-8 미리보기(모든 파일에 합산해 적용되는 `--max-chars` 예산, 기본 12,000자)를 담는다. 텍스트가 아닌 확장자는 `kind: external_reader`로 둔다.
3. `start_interview`는 `revision: 1`, `previousHash: null`인 새 brief를 만든다. `add_question`/`answer_question`/`record_source_reading`은 `_next`로 brief의 `revision`을 올리고
   `previousHash`(이전 brief의 `document_hash`)로 잇는다. 원본 brief는 그대로 두고 새 파일을 만든다.
4. `add_question`은 미응답 질문이 이미 2개면 `TOO_MANY_QUESTIONS`, 같은 문구면 `DUPLICATE_QUESTION`이다.
   `answer_question`의 `--choice`는 안정 옵션 ID이고, 기본값이나 침묵은 답으로 저장하지 않는다(`_answer`).
5. `record_source_reading`과 `interview_handoff`는 원본을 다시 해시한다. 바뀌었으면 `SOURCE_CHANGED`이거나
   handoff의 `sourceGapIds`에 드러난다. `readyForModeling`이 false여도 종료 코드는 0이다.
6. input bundle, brief, question은 `schemas/intake.schema.json`으로 검증된다. `interview_handoff`의 결과(`kind: modeling_handoff`)에는 스키마 정의가 없어 검증하지 않는다(입력 brief만 `_checked`로 검사). `.inspan`에는 아무것도 쓰지 않는다.
7. host AI는 [`agents/modeling.md`](../agents/modeling.md)를 따라 Proposal을 쓴다. 필요한 현재 모델은
   `inspan list/get/search/edges/references/related/impact/context`, 프로젝트별 모델링 지침은 `inspan agent context <View>`로 읽는다
   (`agent_context.get_agent_context`가 View의 Node를 글자 수 예산 안에서 돌려준다).
8. `inspan validate-proposal`(`validate_proposal.check_proposal`)은 스키마(oneOf 분기 지목), 출력된 자리표시 그대로인 연산 `reason`·`summary`, 중복 opId/tempId, blocking 질문,
   `tmp:` 참조, revision, 최종 Config 기준 content를 읽기 gate 아래에서 미리 검사한다. 컴파일하지 않는다. 모델은
   `read_snapshot` + `partition_snapshot`으로 읽어 깨진 레코드를 오류(`… document is invalid: … (path); run inspan repair --check`)로 보인다.
   Node `summary`(없음·너무 김·title 반복)와 `--index` 구역의 원문 복사는 경고만 낸다.

실패: `IntakeError`(INVALID_INTAKE, TOO_MANY_QUESTIONS, DUPLICATE_QUESTION, INVALID_ANSWER, UNKNOWN_QUESTION, UNKNOWN_SOURCE,
SOURCE_CHANGED)와 `FingerprintError`는 종료 코드 2다. 복구할 저장소 상태가 없으므로 고쳐서 다시 실행하면 된다.

### 5.2 Proposal → compile → prepare → 승인 → apply(저널) → history

```mermaid
sequenceDiagram
    participant AI as host AI
    participant U as 사람
    participant C as cli
    participant PC as proposal_compiler
    participant AE as apply_engine
    participant AP as approval
    participant MS as model_store
    participant S as .inspan
    AI->>C: inspan compile x.proposal.json --out plan.json
    C->>PC: compile_proposal(proposal, project)
    PC->>MS: project_access, read_snapshot
    PC-->>C: changeSet awaiting_approval, compileInfo
    AI->>C: inspan prepare plan.json --out prepared.json
    C->>AE: prepare_apply(project, changeSet)
    AE->>AE: _prepare 모든 연산 재구성
    AE->>AP: approval_requirement(변경 전 Config, ...)
    AE-->>C: prepared_apply (requestHash)
    U->>C: inspan approve prepared.json --by 이름 --out approval.json
    C->>U: describe_request 요약, yes hash8 입력 요청
    U->>C: yes 1a2b3c4d
    C-->>U: approval.json (approvedVia interactive_tty)
    AI->>C: inspan apply prepared.json --approval approval.json
    C->>AE: apply_changeset
    AE->>MS: project_access write
    AE->>AE: rebuild_request(_prepare 재실행·비교), approval_for
    AE->>S: manifest prepared 저장
    AE->>S: manifest applying, 파일 쓰기
    AE->>S: manifest committed
    AE-->>C: apply_result applied
    AI->>C: inspan log, inspan trace CHG, inspan diff CHG
```

**compile** ([`proposal_compiler.compile_proposal`](../src/inspan/core/proposal_compiler.py))

repair Proposal(`replace_*`, `discard_*`, `restore_journal_*`, `rekey_node`)은 아래 순서 대신 `_compile_repair`로 간다: shape 검사 →
`repair_proposal.plan_replace`(Apply와 같은 시작 검사, 연산마다 `apply_engine.check_repair_operation`, 결과 모델 전체 검사) → repair ChangeSet.

1. `project_access`(쓰기 gate) 아래에서 `read_snapshot`을 한 번 읽고 `validate.check_snapshot`으로 현재 모델이 유효한지 먼저 확인한다.
   오류가 있으면 Proposal과 무관하게 같은 `project model is invalid` 메시지다.
2. 같은 스냅샷과 검사 결과로 `validate_proposal` 사전 검사를 하고 `ModelQuery.from_snapshot`을 만든다. `status != ready`이거나
   blocking 질문, `structuralSuggestions`가 있으면 `CompileError`다.
3. `node_trash.reserved_node_ids`/`reserved_node_keys`로 은퇴한 ID·Key를 예약한다.
4. 연산을 고정 순서로 처리한다. `restore_node` → `update_config` → `create_node`(ID는 `uuid5(proposalId:opId)`, Key는
   `issue_key`(`keyScheme`), draft, revision 1) → `update_node`(`json_patch` + `revise_node`) → `transition_node` → `delete_node`(Node delete와
   trash create 쌍) → `unlink_nodes` → `update_edge` → `link_nodes`(basis가 inferred면 `suggested`/`ai`) → View → Artifact.
   Artifact 연산은 basis를 따른다: inferred는 binding을 확정하지 않고(update는 `unconfirm_inferred`. create든 update든 내린 binding이 있으면 경고 `inferred_binding_downgraded`, `downgrade_warning`),
   authored는 `check_authored`가 파일과 confirmed binding의 범위를 검사한 뒤 ChangeSet 연산에 `authoredFor`를 남긴다([basis](proposal-compiler.md#artifact-연산의-basis)). binding이 없는 authored `create_artifact`는 경고 `authored_without_binding`(`unbound_authored_warning`)이다.
   Node·Edge·Artifact 연산의 선택 `sourceRefs`는 만들어진 ChangeSet 연산마다 복사한다(`source_refs`).
5. 최종 그래프의 dangling·self·중복 Edge, 최종 그래프에 남는 확정 순환(새로 생긴 순환과 끊지 않은 기존 순환 모두, `cycle_path`/`cycle_error`), 참조 잔존, Node 크기(`maxNodeBytes`),
   최종 Config 기준 content(`ContentValidator`)를 검사한다.
6. `compute_impacts`로 원래 그래프와 최종 그래프의 합집합에서 영향 후보(`decision: review`)와 hop을 계산한다(`set_impacts`). suggested로만 닿는
   후보는 `compileInfo.suggestedOnly`에 담고 `compileInfo.warnings`에는 개수 한 줄만 둔다(`suggested_only_warning`).
7. `restructuring`이 있으면 `resolve_restructuring` + `validate_restructuring`을 실행한다.
8. `changes/<chg_id>.json`이 이미 있으면 거부하고, `validate_entity`(ChangeSet 스키마와 문서 안 규칙)로 검증해 `{changeSet, compileInfo}`를 돌려준다.
   모델은 쓰지 않는다.

**prepare** ([`apply_engine.prepare_apply`](../src/inspan/core/apply_engine.py) → `_prepare`)

1. ChangeSet 스키마와 repair 연산 규칙(`INVALID_CHANGESET`), 상태(`planned`/`awaiting_approval`/`approved`)를 확인한다. `rejected` 승인 표시는 거부한다. 연산 ID 중복(`DUPLICATE_OPERATION`), `causedByOperationId`(`INVALID_REFERENCE`), patch(`INVALID_PATCH`)는 4단계가 검사한다.
2. 같은 ID의 ChangeSet이 이미 committed이면 `DUPLICATE_CHANGESET`이다(`transaction_index`).
3. `reverts`가 있으면 `rollback.validate_rollback`, trash 쌍은 `node_trash.validate_trash_operations`로 검사한다.
4. 연산마다 현재 스냅샷에서 결과를 다시 만든다. update/delete/transition은 `expectedRevision`과 `beforeHash`가 필수이고,
   create는 revision 1·draft·빈 경로·은퇴하지 않은 ID여야 한다.
5. `removes_design_content`(키 제거, 배열 축소, 전파 Edge 삭제·비확정화, endpoint·type 변경, 승인 보호 완화, confirmed `verifies`가 줄어드는 Artifact 변경)로
   `destructive_change`, `migrates_content_policy`로 `schema_migration` 위험을 판정한다. 연산 하나가 낸 위험은
   `_Effects.risk`가 그 연산 ID와 함께 `risk_operations`에 남긴다.
6. `check_model(after)`로 최종 순환을 거부한다. 계획의 hop은 `check_hops`로 확인하고, 제출된 `impacts`는 `compute_impacts` 재계산으로 덮어쓴다.
7. `approval.approval_requirement`와 `classify_operations`로 승인 요구를 정한다. `authoredFor`가 붙은 Artifact 연산의 범위는
   `_authored_scopes`가 이력과 파일에서 다시 계산해 넘긴다(`artifact_observation.authored_scope`, `nodeIds`는 `fix_written`이 파일을 고친 근거를
   다시 확인할 때만, [authored binding](operation-approval.md#authored-binding)).
8. `{kind: prepared_apply, changeSet, projectRoot, impacts, impactHops, approvalRequirement, warnings,
   contentValidation, lifecycleChanges, repairs}`에 `requestHash`를 붙인다. 이 출력이 `prepared-apply.schema.json`에 맞는지는
   테스트가 확인하고(`test_apply_engine`), apply가 제출된 요청을 그 스키마로 검사한다.
9. repair ChangeSet(repair 연산만)은 시작 검사를 `_repair_start`(`validate.repair_blockers`)로 대신하고, 연산마다 `check_repair_operation`(compile도 쓴다)이 바이트 해시·`--check` 판정·마지막 쓰기·
   revision·lifecycle·바꿀 수 없는 필드(`KEPT`)를 확인한다. 마지막 쓰기는 캐시 없이 다시 만든 인덱스로 정하고(`repair_journal`), 저널 값은
   `HistoryQuery.committed_snapshot`으로 읽는다. `repairs[]`에 깨진 바이트 요약과 두 diff(깨진 문서→data, 저널 값→data)를 담는다.

**approve** ([`cli.apply.approve_request`](../src/inspan/cli/apply.py))

1. 저장소를 열지 않는다. `--project`를 거부한다.
2. `kind`가 `prepared_apply`/`prepared_erasure`이고 `requestHash`가 64자리 hex이며 내용의 해시와 같은지, `--by`가 비어 있지 않은지 확인한다.
3. stdin과 stderr가 모두 TTY이고 host AI의 셸이 아니면(`host_shell`: `CLAUDECODE`가 있으면 Claude Code의 셸. 의사 터미널 감싸기로 TTY가 생겨도
   사람의 터미널로 보지 않는다) `confirm_interactively`가 `describe_request`(모드, 위험, 연산 최대 20개, 영향 수)를 stderr에
   쓰고 `yes <hash 앞 8자>` 입력을 요구한다. 맞으면 `approvedVia: interactive_tty`다.
4. 그렇지 않으면(거부 문구는 `no_terminal`: TTY가 아님 또는 host AI의 셸) 사람이 명시한 `--non-interactive`가 있어야 `approvedVia: non_interactive`로 기록한다. 없으면
   `NON_INTERACTIVE_APPROVAL`이고, 문구는 사람이 자기 터미널에서 실행할 `inspan approve` 줄과 GUI 승인만 안내한다. `--by ai:<name>`은
   `INVALID_INPUT`이다. repair 요청과 승인 정책을 약하게 바꾸는 요청(`humanTerminal`)은 `--non-interactive`이거나 TTY가 아니면 같은
   코드로 거부한다. 중요 값을 깨는 요청(`importantChanges`, `important_keys`)은 `--non-interactive`에 사람의 말 `--reason`이 있어야
   기록하고(`reason`, 없으면 `INVALID_INPUT`), `--non-interactive` 없이 TTY가 아니면 `NON_INTERACTIVE_APPROVAL`에 사람 줄(`ASK_PERSON`,
   `person_approve_line`)을 싣는다. apply의 `approval_for`(`important_approval_refusal`)는 중요 값을 깨는 요청에 `approvedVia`가
   `interactive_tty`·`gui`인 승인과 `reason`이 있는 `non_interactive` 승인(`approvedBy`가 `ai:`가 아님)만 받는다. AI 결정은
   `AI_NOT_DECIDABLE`이다. `--yes` 같은 옵션은 없다.
5. 레코드를 `approval.schema.json`으로 검증해 `--out`에 쓴다.

`apply --approve`([`cli.apply.approval_at_terminal`](../src/inspan/cli/apply.py))는 승인과 적용을 한 명령으로 잇는다. TTY가 아니거나
`--non-interactive`면 `NON_INTERACTIVE_APPROVAL`이다. 승인이 필요 없으면 바로 apply한다. `--approval`(기본 prepared 옆 `approval.json`)에
사람이 터미널에서 남긴(`approvedVia: interactive_tty`) 이 `requestHash`의 `approved` 기록이 있으면 요약과 `yes <hash 앞 8자>`를 다시 받고
재사용한다(이름은 묻지 않는다). 그 밖의 기록은 `APPROVAL_CONFLICT`이고 덮어쓰지 않는다. 없으면 승인자 이름(`git config user.name`이
기본값)을 묻고 `approve_request`로 위 3·5를 거쳐 배타 생성한 뒤 apply한다.

GUI 승인 대기 카드의 「승인하고 적용」([`gui.approve.apply_pending`](../src/inspan/gui/approve.py))도 같은 일을 사람의 브라우저에서
한다. 준비 파일을 다시 읽어 사람이 본 requestHash인지, 아직 기다리는지 확인하고, 승인이 필요하면 같은 자리(`NAME.approval.json`,
`prepared.json`이면 `approval.json`)에 `approvedVia: gui` 기록을 배타 생성한 뒤 `apply_changeset`을 부른다. 이 requestHash에 사람이 남긴
`gui`·`interactive_tty` 승인은 다시 쓰고, 그 밖의 파일은 덮어쓰지 않는다(409 `APPROVAL_EXISTS`). 「거부」는 `status: rejected` 기록만 쓴다.
`gui` 승인이 남은 요청의 터미널 줄은 `apply --approve`가 아니라 `apply --approval FILE`이다(`apply --approve`는 `interactive_tty`만 다시 쓴다).
erasure와 repair 요청은 받지 않는다(409 `TERMINAL_ONLY`).

**거부 기록.** 준비 파일 옆 결정 자리([`prepared_requests.decision_path`](../src/inspan/core/prepared_requests.py): `NAME.approval.json`, 그 밖에는 `approval.json`)에
사람의 거부 기록(`status: rejected`)이 그 요청을 막으면(`prepared_requests.rejection_of`: `NAME.approval.json`은 requestHash와 상관없이, 여러 준비 파일이 함께 쓰는
`approval.json`은 그 requestHash의 거부만) 그 준비 파일은 어디서도 적용하지 않는다. `apply`(`--approve`·`--approval` 유무, 승인 필요 여부와
상관없이 TTY 검사보다 먼저)와 `change`(`apply_refused`, 종료 코드 2)는 `cli.apply.refuse_rejected`로 `APPROVAL_REJECTED`를 낸다. GUI는 같은 규칙으로
그 요청을 승인 대기 목록에서 뺀다(`gui.pending.rejected`, 적용 요청은 409 `NOT_PENDING`). 이 경우는 위의 `APPROVAL_CONFLICT`가 아니다. Inspan은 그 기록을 옮기지 않는다.

**apply** ([`apply_engine.apply_changeset`](../src/inspan/core/apply_engine.py) → `_apply_changeset`)

1. `kind: prepared_erasure`이면 `erasure.apply_erasure`로 넘긴다(5.5).
2. 쓰기 gate 아래에서 `rebuild_request`가 `_prepare`를 현재 스냅샷으로 다시 실행해 제출된 prepared와 비교한다. 다르거나 다시 만들 수
   없으면 `PRECONDITION_CONFLICT`다(`_first_difference`가 첫 JSON Pointer를 알려 준다). 앞쪽의 모델 경고는 참고 정보라 비교하지 않고 요청 자신의 경고는 비교한다
   ([입력과 출력](apply-engine.md#입력과-출력)). `KEY_CONFLICT`는 그대로 낸다.
3. `approval_for`가 승인의 스키마·`requestHash` 일치를 확인한다. 승인이 필요한데 없으면 `APPROVAL_REQUIRED`다. `approvedBy`가 `ai:`인데
   `approvedVia`가 `ai_decision`이 아니면 사람 전용 검사들 뒤에 `APPROVAL_REQUIRED`로 거부한다.
4. 만들 파일(before 없음)의 경로가 이미 차 있으면 `TARGET_EXISTS`다. 대소문자(또는 유니코드 정규화)만 다른 경로가 시작 모델이나 같은 요청의 다른 생성에 있어도
   `TARGET_EXISTS`다. macOS·Windows 기본 파일시스템에서는 한 파일이라 기록 하나가 사라지기 때문이다(`_refuse_folded_collision`).
5. `tx_<uuid4 hex>` 트랜잭션 ID를 정하고, history 레코드(`status: applied`, approval, `appliedAt`, impacts, 요청의 `impactHops`,
   `validation: unverified`)와 `validations/tx_*.json` 보고를 만든다. 모델은 `_prepare`가 검사한 결과(`final_query`)를 그대로 쓰고,
   history 레코드만 `validate_entity`로 검사한다. 보고는 그 검사의 content 결과를 다시 쓴다(`build_report`).
6. 파일마다 `before`/`after` 바이트(Base64)와 해시를 담아 `save_manifest(status: prepared)`를 쓴다. 이 시점 전에는 정식 파일을
   하나도 바꾸지 않는다(write-ahead 경계). JSON이 아닌 repair before는 `beforeOpaque`로 표시한다.
7. `status: applying`을 저장하고 파일마다 `write_file`로 쓴다. `before`는 2단계 스냅샷의 바이트다.
8. `status: committed`를 저장한다. 이것이 유일한 완료 지점이다. 이어 `refresh_transaction_index`를 한다.
9. 도중 예외가 나면 durable 상태를 본다. manifest가 없으면 `JOURNAL_WRITE_FAILED`, committed이면 `applied`+error,
   그 밖이면 `_recover` → `_restore`로 되돌려 `rolled_back`/`conflicted`, 복구마저 실패하면 `recovery_required`다.

**history** ([`history.HistoryQuery`](../src/inspan/core/history.py))

1. 읽기 gate 아래에서 `changes/*.json`과 `cache/transactions-index.json`을 읽는다.
2. `list_changes`(`inspan log`)는 필터(`--node`, `--entity`, `--target`)와 페이지(`--limit` 1..100, `--offset`)를 지원한다.
3. `trace`(`inspan trace`)는 시도별 승인 요구·승인·영향·lifecycleChanges·영향 근거 Edge(`impactHops`가 있으면 `impactHopEvidence`)·연산 링크·rollback 가능 여부를 보인다. `--route NODE`는 후보 하나의 경로를 더한다.
   `--reviews`는 `impact_review.get_impact_reviews`, `--git`은 `git_integration.summarize_git_links`를 덧붙인다.
4. `diff`(`inspan diff`)는 완료 저널의 전후 스냅샷으로 JSON Pointer 단위 변경을 보인다. 과거 패치를 현재 모델에 재실행하지 않는다.
5. ChangeSet 파일이 있으면 그것이 기록이다. 없으면 완료 저널의 사본을 경고와 함께 보인다. committed가 둘이면 `INVALID_HISTORY`다.
6. `list_changes(ref=…)`(`inspan log --ref`)는 ChangeSet `externalRefs`(compile이 Proposal에서 복사한 티켓)에 그 값이 든 항목만 남긴다.
7. `export.export_events`(`inspan export`)는 같은 읽기 gate 아래에서 완료 transaction과 완료된 영구 소거를 `time_order`로 정렬한
   저널 순서를 만들고, 현재 Node·Edge·View를 JSON Lines(upsert, 삭제 tombstone, erase, 커서 줄)로 낸다. `--since`는 커서 뒤에 쓰인
   경로만 현재 상태로 낸다. 과거 스냅샷을 내지 않으므로 소거된 내용은 나오지 않는다.

실패와 재시도: compile·prepare 실패는 아무것도 쓰지 않으므로 Proposal을 고쳐 다시 실행한다. apply의 `PRECONDITION_CONFLICT`는
"prepare 이후 모델이나 정책이 바뀌었다"는 뜻이므로 prepare와 승인을 새로 받아야 한다. `rolled_back`은
모델이 원래대로 돌아왔다는 뜻이고, `conflicted`/`recovery_required`는 5.3으로 간다.

### 5.3 중단된 작업 복구 (`inspan recover`)

```mermaid
sequenceDiagram
    participant U as 사람
    participant C as cli
    participant AE as apply_engine
    participant ER as erasure
    participant MS as model_store
    participant S as .inspan
    U->>C: 아무 inspan 명령
    C->>MS: project_access
    MS-->>C: RecoveryRequiredError (tx 또는 er 미완료)
    U->>C: inspan recover tx_ID
    C->>AE: recover_transaction(project, id)
    alt er_ 접두사
        AE->>ER: recover_erasure → _resume (완료 방향)
    else tx_
        AE->>MS: project_access(recovery=True)
        AE->>S: load_manifest (스키마, manifestHash, 경로)
        AE->>AE: _recover
        AE->>S: _restore 각 파일 before로 (역순)
        AE->>S: manifest rolled_back
    end
    AE->>MS: refresh_transaction_index
    AE-->>C: applied / rolled_back / conflicted / recovery_required
```

1. 미완료 저널이 있으면 `project_access`가 읽기 명령까지 막고 `RECOVERY_REQUIRED`를 낸다. GUI 상태 배너도 같은 정보를
   `model_store.inspect_pending`으로 읽어 `inspan recover <id>` 명령을 보여 준다(GUI는 실행하지 않는다).
2. `recover_transaction`은 `er_`로 시작하면 `erasure.recover_erasure`로 넘긴다. 그 밖에는 `project_access(recovery=True)`로
   장벽을 건너뛰어 들어간다. 다른 미완료 작업(특히 소거)이 있으면 `RECOVERY_CONFLICT`다.
3. `load_manifest`가 decode, 스키마, `manifestHash`, transaction ID, 소거 표시, 허용 경로를 검사한다.
4. `_recover`: `committed`면 되돌리지 않고 `applied`, `rolled_back`이면 그대로, 그 밖이면 `_restore`.
5. `_restore`: 모든 파일이 `before` 또는 `after` 중 하나와 같은지 먼저 본다. 다른 바이트가 있으면 아무것도 쓰지 않고
   `conflicted`와 `conflicts`를 저장한다(외부 편집을 덮어쓰지 않는다). 아니면 `rolling_back` → before와 다른 파일만 역순 복원 →
   `rolled_back`.
6. 소거 복구는 반대로 **전진 전용**이다. `_load_event`가 영수증의 ID·`manifestHash`·`requestHash`와, 완료되지 않은 영수증이면
   쓸 출력 바이트가 `afterHash`와 같은지 확인하고(`INVALID_ERASURE`), `_resume`이 정제된 출력을 끝까지 쓰고 `committed`로 닫는다.

`conflicted`가 나오면 사람이 conflicts 목록의 파일을 `before`나 `after` 중 하나로 맞춘 뒤 다시 `recover`한다.

**깨진 레코드 점검 (`inspan repair --check`).** 중단된 저널이 아니라 Core 밖 편집으로 깨진 모델 파일을 다룬다([repair.md](repair.md)).
`model_repair.check_repairs`가 read gate 아래에서 스냅샷과 인덱스만 읽는다. `validate.partition_snapshot`의 깨진 Node·Edge·View(와 경로 1만 있는 Artifact·휴지통 항목)마다
그 경로의 커밋 쓰기를 저널 순서(manifest `createdAt` 마이크로초, 같으면 transaction id)로 세워 마지막 쓰기를 찾는다(`journal_head`).
마지막 쓰기의 before를 만든 쓰기 뒤에 다른 쓰기가 있으면(그런 쓰기가 없으면 before가 같은 다른 쓰기가 있으면) 분기라 `ambiguous`다. 현재 바이트와 비교해 `journaled`·`edited`·`unrecorded`·`ambiguous`로
나누고 복구 경로를 적는다. 저널 복원이 밖에서 고친 필드를 잃으면 그 필드를 `droppedEdits`로 적는다(`mark_dropped_edits`). 없는 파일은 대상이 아니다. 다른 key 보유자가 편집된 중복 key의 손대지 않은 쪽은 대상이 아니다("not broken").
repair 실행(3단계)은 Apply가 같은 판정(`repair_target`)을 다시 쓴다. `inspan repair <target>…`·`--all`(4단계)은
`repair_restore.prepare_restore`가 write gate 아래에서 같은 판정(`model_repair.repair_records`)으로 대상을 풀고, 저널 값을
`HistoryQuery.committed_snapshot`으로 읽어 repair ChangeSet 하나를 `prepare_apply`에 넘긴다. 쓰지 않는다. 문제 있는 대상은 한 번에
`INVALID_INPUT`(`targets[]`)으로 거부한다. 경로 2(5단계)는 `replace_*` Proposal이다. `inspan repair --draft-out`은 read gate 아래에서
같은 대상 판정(`repair_restore.select_records`, route `proposal`)으로 초안을 만들어 파일로만 쓴다. compile과 validate-proposal은
`repair_proposal.plan_replace`를 같이 쓴다. 저널 값과 같은 연산은 `source: journal`이라 두 경로가 한 ChangeSet에 들어간다.
Artifact·휴지통 항목의 `restore_journal_*`도 journal repair로 compile된다(`repair_restore.journal_operation`).

### 5.4 롤백 (`inspan rollback`)

```mermaid
sequenceDiagram
    participant U as 사람
    participant C as cli
    participant RB as rollback
    participant H as history
    participant AE as apply_engine
    U->>C: inspan rollback CHG --reason 이유 --out rb.prepared.json
    C->>RB: prepare_rollback(project, CHG, reason)
    RB->>AE: check_model (현재 순환도 거부)
    RB->>H: committed_snapshot(CHG)
    RB->>RB: op_rollback_NNN 역연산 생성
    RB->>AE: prepare_apply(새 ChangeSet reverts CHG)
    AE->>RB: _prepare 안에서 validate_rollback
    AE-->>C: prepared_apply
    U->>C: inspan approve, inspan apply (5.2와 같음)
```

1. 보정은 기존 ChangeSet을 고치지 않고 **새 ChangeSet**(`trigger: external`, `reverts: <원본>`, `impacts: []`)을 만든다.
2. `rollback_operations`가 원본의 완료 저널 전후 스냅샷을 읽는다. 소거된 ChangeSet은 `PERMANENTLY_ERASED`, repair ChangeSet은
   `UNSUPPORTED_OPERATION`, 완료된 ChangeSet 가운데 `reverts`가 원본인 것이 있으면 `ALREADY_REVERTED`다.
3. 원본이 건드린 파일마다 현재 문서 해시(revision 포함)가 저널의 `after` 해시와 같아야 한다. 다르면 `ROLLBACK_CONFLICT`다.
   원본 저널 밖의 이력은 읽지 않는다.
4. 역연산: 원래 없던 것은 delete, 있던 것은 restore(`data=before`, revision은 `max(이전, 현재)+1`, Node는 항상 draft).
   Config 생성·삭제는 보정할 수 없다.
5. `prepare_apply(..., inverse=)`로 준비만 한다. 준비는 역연산을 한 번 만든다. Apply 시 `_prepare`가 `validate_rollback`으로 같은 재구성과 정확히 일치하는지 다시 본다.
   부분 rollback이나 손으로 만든 restore는 받지 않는다.

### 5.5 삭제 · 복원 · 영구 삭제 · 분할/병합

```mermaid
sequenceDiagram
    participant U as 사람
    participant C as cli
    participant NT as node_trash
    participant PC as proposal_compiler
    participant AE as apply_engine
    participant ER as erasure
    U->>C: inspan delete N --out del.json
    C->>NT: prepare_node_deletion(project, N)
    NT->>PC: compile_proposal(단일 delete_node Proposal)
    PC-->>NT: node delete + trash create 쌍
    NT->>AE: prepare_apply
    U->>C: inspan restore T --out res.json
    C->>NT: prepare_node_restore → restore_node (draft, revision+1)
    U->>C: inspan delete N --permanent --out er.json
    C->>NT: prepare_node_deletion(permanent=True)
    NT->>ER: prepare_erasure → _build
    ER-->>C: prepared_erasure (irreversible)
    U->>C: inspan approve er.json, inspan apply er.json --approval a.json
    C->>AE: apply_changeset
    AE->>ER: apply_erasure → 이벤트 applying → _resume → committed
```

**일반 삭제와 복원** ([`core/node_trash.py`](../src/inspan/core/node_trash.py))

1. `prepare_node_deletion`은 단일 연산 Proposal(`prop_<uuid>`, basis `user_explicit`)을 만들어 일반 compile/prepare를 다시 탄다.
2. Compiler는 `delete_node`를 Node delete(`beforeHash`)와 trash create(`t_` ID, 원본 복사, `deletedBy` = ChangeSet ID) 쌍으로
   만든다. 최종 그래프에 Edge·View·Artifact 참조가 남으면 `CompileError`다. 참조는 자동으로 지우지 않으므로 먼저
   `inspan references N`으로 확인하고 Proposal에서 정리한다.
3. `prepare_node_restore`는 restore(`restored_node`: revision+1, draft, `sourceTrashId`)와 trash delete 쌍을 만든다.
   옛 연결은 자동으로 되살리지 않는다.
4. Apply의 `validate_trash_operations`가 쌍, `deletedBy`, 원본 해시, draft 복원을 검사한다.

**영구 삭제** ([`core/erasure.py`](../src/inspan/core/erasure.py))

1. `prepare_erasure` → `_build`: tombstone이 이미 있으면 `PERMANENTLY_ERASED`, live 참조가 남으면 `REFERENCES_REMAIN`이다.
   `HistoryQuery.verify()`로 이력이 손상되지 않았는지 먼저 본다.
2. `_scope_snapshot`이 관리 폴더 전체를 훑는다(모르는 파일이 있으면 `INVALID_ERASURE`). 해당 Node가 나오는 manifest,
   ChangeSet, 검증 보고를 `_redact_manifest`/`_redact_change`/`_redact_report`로 정제하고, 관련 review 체인·test-run·cache·
   임시 파일을 지우고, tombstone을 더하는 파일 목록을 만든다. repair 저널의 항목은 연산 `targetId`로 판정한다. 그 Node의 repair
   항목은 통째로 `erased`, 다른 레코드의 repair before는 decode하지 않고 그대로 둔다. 다른 Node 경로의 repair before에 이 Node의
   id가, 어느 repair before에든 key가 남으면 `UNSUPPORTED_OPERATION`이다(`_check_replaced`).
3. 각 과거 버전의 레이어로 `approval_requirement(destructive_change, node.erase)`를 평가해 가장 엄격한 것을 고른다.
   결과는 `prepared_erasure`(`irreversible: true`, `files[path, beforeHash, afterHash]`, `requestHash`)다.
4. `apply_erasure`는 같은 요청 이벤트가 이미 있으면 멱등하게 `applied`를 돌려준다. 아니면 다시 계산해 비교하고
   (`PRECONDITION_CONFLICT`), 승인을 확인하고, `erasures/events/er_*.json`(`status: applying`)을 저장한다. 이 순간이
   되돌릴 수 없는 지점이다.
5. `_resume`이 파일을 쓰고 결과 해시를 확인한 뒤 `committed`로 닫고 이벤트의 `after` 본문을 지운다. 영수증에는 원문이 남지 않는다.
   과거 `requestHash`/승인은 고치지 않는다.

**분할·병합** ([`core/restructuring.py`](../src/inspan/core/restructuring.py))

1. `inspan restructure-context <id>...`(`get_restructuring_context`)가 source Node의 revision·hash와 모든 참조 슬롯(Edge 양끝,
   View `nodeIds`, Artifact binding), 최종 Edge 기대값을 돌려준다.
2. host AI는 기존 연산(update/create/delete/link/unlink/view/artifact)에 `restructuring` 계획을 붙인 Proposal을 쓴다.
   별도 split/merge 실행기는 없다.
3. Compiler와 Apply가 각각 `validate_restructuring`을 실행한다. retained ID 유지, source 해시 최신성(`STALE_RESTRUCTURING`),
   책임 anchor가 content 전체를 겹치지 않게 덮는지(`RESPONSIBILITY_COVERAGE`), 참조 슬롯 전후 정확 커버
   (`REFERENCE_COVERAGE`), 최종 Edge 일치(`REFERENCE_RESULT_MISMATCH`), 결과 Node가 모두 draft인지 검사한다.
4. Apply에서 `destructive_change` 위험과 `node.split`/`node.merge` 작업 유형이 붙는다.

### 5.6 영향 검토 (`inspan impact-review`)

```mermaid
sequenceDiagram
    participant AI as host AI
    participant C as cli
    participant IR as impact_review
    participant H as history
    participant S as reviews 폴더
    AI->>C: inspan trace CHG (impacts 확인)
    AI->>C: inspan impact-review prepare CHG NODE --out r.json
    C->>IR: prepare_impact_review
    IR->>H: committed_snapshot(CHG)
    IR->>IR: _context, basis(contextHash, nodeRevision, nodeHash)
    IR-->>AI: baseline + expectedPreviousRecordId
    AI->>AI: assessment 추가 (disposition, 근거, followUps)
    AI->>C: inspan impact-review record r.json
    C->>IR: record_impact_review
    IR->>IR: basis 재계산, 체인 head 확인, followUps 검증
    IR->>S: ir_uuid.json atomic_write
    AI->>C: inspan impact-review show CHG
    C->>IR: get_impact_reviews → current / stale / unreviewed / erased_evidence
```

1. 대상은 완료된 ChangeSet에 기록된 영향 후보다. 후보가 아니면 `NOT_IMPACT_CANDIDATE`다.
2. `prepare_impact_review`는 후보 Node의 현재 문맥(초기 변경 대상, 현재 Edge endpoint, 확정 의존 BFS)을 해시해 `basis`를
   만든다. `--track-artifacts`이면 등록 파일 범위(`artifactScope`)도 묶는다.
3. `record_impact_review`는 `_assessment`를 검사한다(`addressed`는 후속 ChangeSet 필요, 없는 Node에 `no_change` 금지,
   `passed`/`failed` 보고는 근거 필요). 같은 `requestHash`면 `already_recorded`, 체인 head가 다르면 `REVIEW_CONFLICT`,
   basis가 바뀌었으면 `STALE_REVIEW`다. 플래그 기록(`assess_impact`)의 `--track-artifacts` `no_change`는 같은 쓰기 gate에서
   바이트가 바뀌지 않은 범위 파일을 먼저 관찰한다(`_unchanged_baselines`, 결과의 `observed`).
4. 기록은 append-only이고 모델·승인·저널을 바꾸지 않는다. 의미·구현 검증 결과는 "보고된 것"(`reported_*`)으로만 보인다.
5. `get_impact_reviews`는 최신 기록 대비 basis·후속 결과가 바뀌었으면 `stale`로 계산한다.

### 5.7 구현 연결: Artifact 등록 → 관찰 → drift → code-targets → implementation-check → test-run

```mermaid
sequenceDiagram
    participant AI as host AI
    participant C as cli
    participant AE as apply_engine
    participant AO as artifact_observation
    participant DR as drift
    participant CT as code_targets
    participant IC as implementation_check
    participant TR as test_runs
    AI->>C: Proposal create_artifact (path, units, bindings)
    C->>AE: compile, prepare, approve, apply
    AE-->>C: model/artifacts/a_ID.json
    AI->>AI: 코드 수정 (Core 밖)
    AI->>C: inspan artifact-observation record a_ID
    C->>AO: record_artifact_observation (fingerprint_file, basis)
    AI->>AI: 테스트 실행 (Core 밖, 파일 바이트를 바꾸지 않음)
    AI->>C: inspan test-run record run.json
    C->>TR: record_test_run (관찰 current, verifies 확인)
    AI->>C: inspan code-targets NODE
    C->>CT: code_targets (observed / declared, related)
    AI->>C: inspan drift --since BASE --suggest-out d.json
    C->>DR: drift_report
    AI->>C: inspan implementation-check CHG --base BASE
    C->>IC: implementation_check → complete / incomplete
```

1. **Artifact 등록**: Artifact는 정식 모델이라 일반 파이프라인으로만 바뀐다. Compiler가 `a_` ID를 발급하고 unit ID는
   `unit_id`(= `u_` + `uuid5(proposalId:opId:tempId)` hex 16자)로 만든다. `check_artifacts`가 경로 NFC+casefold 충돌, unit 중복, binding 키
   `(nodeId, relation, unitId, nodePath)` 중복, 없는 Node·unit을 거부한다. Artifact 변경은 영향 전파 seed를 만들지 않고,
   binding Node를 승인 대상에 넣으며(`artifact_policy_nodes`: binding만 바꾸는 수정은 바뀐 binding의 Node만) 승인 사유는 `artifact_change`다(draft Node에 suggested binding·단위·파일 기록만 더하는
   연산과 범위 안의 authored confirmed binding은 Balanced 자동 적용, [기준](apply-engine.md#balanced의-자동-적용-기준)).
2. **관찰**: `record_artifact_observation`은 write gate 안에서 `file_fingerprint.fingerprint_file`로 앱 파일의 sha256·크기를
   읽고, Artifact revision/hash와 binding Node에서 확정 Edge로 닿는 문맥 해시를 `basis`로 묶어 최신 기록(`expectedPreviousRecordId`)
   뒤에 `ao_*.json`을 쓴다(`_observe`). 기록 순서는 `record_order`(`recordedAt` 마이크로초, 같으면 기록 ID)다. 최신 관찰이 이미 `current`면 쓰지 않는다. `observation_status`는 `current`/`changed`/`unobserved`/
   `missing`/`unreadable`/`unregistered`를 판정하며 다른 모듈이 모두 이 판정을 쓴다. `record_artifact_observations`는 여러
   파일(ID 여러 개, 경로 glob, `unobserved`/`changed` 상태)을 설계 한 번 읽기·write gate 하나로 기록하는 묶음이다. 기록은
   파일마다 따로 쓴다(한 트랜잭션이 아님).
   직전 관찰 뒤 바이트는 같고 문맥 해시가 다르면(`_needs_acknowledgement`, 상태로는 `unedited_design_change`. 등록 수정은
   상관없다) `record`는 근거(저장된 `impact_review` ID / `reason`)를 기록의 `designChange`에 두고, 없으면
   `DESIGN_CHANGE_UNACKNOWLEDGED`로 거부한다. 검토 조회는 `impact_review.find_review`(lazy import)다. 묶음은 `current`가 아닌
   파일이 있을 때 근거를 한 번 확인한다.
3. **test-run**: Core는 테스트를 실행하지 않는다. `record_test_run`은 write gate 안에서 나열된 테스트 Artifact의 최신 관찰이
   `current`이고(아니면 `STALE_OBSERVATION`) 각 `nodeIds`가 그 코드의 `verifies` binding 대상인지 확인한 뒤 `outcome`
   (`passed`/`failed`/`no_tests`)을 Core가 계산해 `tr_*.json`을 쓴다. 같은 보고와 관찰이면 `already_recorded`다. 조회 때마다
   `freshness`(current/stale)를 다시 계산하고, 읽지 못한 기록은 `issues`로 따로 보인다.
4. **code-targets**: `ModelQuery.get_code_targets`가 Node의 binding을 `path`/`unscoped`/`other_path` 순으로 정렬하고(거르지 않음),
   `code_targets`가 최신 관찰이 current이면 `observed`, 아니면 `declared`를 붙인다. `unit_scan.check_artifact_units`로 unit
   상태, `importers_of`로 대상 파일을 import하는 관련 파일(`inferred`)을 덧붙인다. 권한은 `pointer_only`다.
5. **drift**: 흐름 밖에서 생긴 어긋남을 보고한다. 관찰 상태가 current가 아닌 파일, 선언 unit 누락(`missing_unit`),
   등록 폴더나 `--root` 안 미등록 파일(`unregistered`), `--since` 이후 바뀌었는데 Git 연결된 ChangeSet이 다루지 않은 파일
   (`unlinked_change`)이다. 미등록 파일은 scanner의 숨김 규칙(`scanner.hidden_path`, `.env`·`.env.*` 포함)으로 걸러 개수만
   세되 등록 Artifact가 있는 숨김 폴더(`scanner.opened_folders`)는 열린 폴더로 본다. 코드 파일(`drift.code_role`: scanner
   관례 역할 `source`·`test`, 또는 등록 Artifact와 확장자가 같은 `asset`)이면 warning, 그 밖은 info다. 기본 출력은
   `unobserved`를 `folded` 개수 하나로 접고 `units.files`도 빠진 단위·읽지 못한 파일만 남긴다(`--details`면 전부).
   `--suggest-out`은 코드 파일의 `create_artifact`와 unit 후보 `update_artifact`를 담은 Proposal 초안을 쓴다.
   CLI stdout은 초안 대신 개수(`suggestion`)만 싣는다. managed 프로젝트(`config.implementation.managed`)에서는 등록 폴더 대신
   `managed.roots`(또는 `--root`)를 `implementation_check.managed_listing`으로 읽는다(Git 파일 목록, 없으면 폴더를 직접 훑음.
   `scope.unregistered.source`). 코드 항목은 `open-items` `coverage`의 `unmanaged_file`과 같고 초안 ID는 연산에서 나온다.
6. **implementation-check**: 커밋된 ChangeSet 하나와 실제로 바뀐 파일(Git `--base`부터 HEAD와 작업 트리, 첫 커밋 전이면
   Git이 무시하지 않는 모든 파일, 또는 `--changed-file`)을 대조한다. 오류(`unregistered_change`, `stale_observation`, `node_without_code`,
   `spec_without_test_code`, `unaddressed_impact`, 바뀐 테스트 코드 파일에서 선언 단위가 사라진 `test_unit_missing`. 이름이 바뀐 테스트면 `renamedTo`, 후보가 여럿이면 `renameCandidates`)가 있으면 `incomplete`(종료 코드 1)이고, 경고(`out_of_scope_change`, `test_code_unchanged`,
   `no_test_run`, `failing_test_run`, `stale_test_run`, 그 밖의 파일의 `missing_unit`)도 낸다. 대상 레이어는 `config.implementation.layers`
   (기본 L3–L6), 무시 패턴은 `implementation.ignore`(기본 `design/**`와 `AGENTS.md`·`CLAUDE.md`·`GEMINI.md` 같은 AI 지침
   파일)다. 등록되지 않은 scanner 숨김 경로(`.agents/`, `.codex/`, `.env` 등)는 늘 무시하고, 숨김 폴더의 등록 Artifact와
   등록이 있는 숨김 폴더의 새 파일은 검사한다. 미등록 변경 파일은 코드 파일(`drift.code_role`)이고 ChangeSet이 구현 레이어 Node를 바꿨을 때 오류
   (`unregistered_change`)다. 그 밖의 파일(`doc`·`config`·`generated`, 등록 Artifact와 확장자가 다른 `asset`)이나 설계·등록
   전용 ChangeSet이면 경고(`unregistered_other_change`)다. 관찰이 낡은 파일이 있으면 기록 명령을 `next`로 알려 준다.
   구현 대상 레이어 밖 Node를 바꾼 ChangeSet은 기록된 영향 후보 중 구현 대상 레이어 Node 전부에 연결된 파일마다, 바뀌었거나
   후보의 최신 검토가 `accepted_review`여야 한다(`impactScope`). 경로는 `impactHops`(`impact_paths.hop_index`)나 `viaEdgeIds`와
   이 ChangeSet이 바꾼 Edge(완료 저널의 before·after, `_relations`)에서 너비 우선으로 가장 가까운 원인(구현 대상 레이어 밖 바뀐
   Node, 없으면 다른 바뀐 Node, 없으면 바뀐 Edge)까지이고, 검토는 `impact_review.candidate_reviews`로 같은 read gate와
   `HistoryQuery` 안에서 계산한다(후보들이 공유하는 의존 색인·문맥 항목은 한 번 만든다). 아니면 `unaddressed_impact`이며 항목
   `next`에 검토 기준별 파일 이름의 `impact-review prepare`·`record` 명령을 둔다. Apply나 Git 연결을 막지 않는다(`handoff_condition`).
   `content.x-*` 주석 키만 고친 Node 연산(`impact_paths.annotation_only_operation`)은 바뀐 Node로 세지 않고
   (`implementation_check.design_targets`) 구현 레이어의 것만 `annotationOnly`에 적는다. 같은 ChangeSet의 설계 변경이 확정 Edge로
   닿는 Node는 예외로 바뀐 Node로 센다(Compiler가 건드린 Node를 `impacts`에서 빼기 때문).
      `config.implementation.findings: warn`이면 오류 항목을 `severity: warning`·`ruleSeverity: error`로 바꿔
      `complete`로 끝낸다(`scope.findings`).
      `config.implementation.managed`(처음부터 inspan으로 관리하는 프로젝트. `managed_settings`)가 있으면 confirmed 연결만 코드·테스트로
      세고(suggested만 있으면 같은 오류에 `suggestedOnly`. Node의 코드는 `implements`·`follows`뿐: `node_coverage`의 `built_only`),
      `managed.roots`의 binding 없는 등록 코드 파일을 `unbound_file` 오류로 내고, 미등록 판정을 `managed.roots`의 코드 파일 전체(`managed_files`: Git 파일 목록,
      없으면 폴더를 직접 훑음)에도 해서 Git 없이 돈다(`scope.source: filesystem`, `scope.managed`). 프로젝트 전체의 같은 판정은
      `open-items`의 `coverage` 범주다. 심볼릭 링크·빈 코드 파일·없는 파일은 어느 판정에서도 뺀다(`linkable_file`). 키가 없으면 달라지는 것이 없다.
      `--suggest-out`(`suggest=True`)은 `binding_draft`의 초안을 낸다: 미등록 코드 파일의 `create_artifact`와 등록 파일의 suggested 승격
      `update_artifact`. 모두 basis `authored`·`forChangeSet`이고, 새로 등록하는 파일에만, 이 ChangeSet이 바꾼 Node 중
      `artifact_observation.authored_scope`가 받는 후보가 하나일 때만 confirmed binding을 채운다(아니면 `suggestedProposal.candidates`).
      managed 프로젝트에서는 이 ChangeSet 밖에 코드가 빚진 Node(`code_debts`)가 없고 더 최신 ChangeSet이 구현 층 Node를 바꾸지
      않았을 때만 채우고, 아니면 `warning`으로 알린다.
      `--file`(`files`)로 파일을 지목하면 초안이 그 파일만 담고 이 조건을 보지 않는다.
      이미 등록된 파일(binding이 없는 파일, 다른 Node에만 연결된 바뀐 파일 `out_of_scope_change`)에는 binding을 더하지 않고
      후보로만 남긴다: 이 ChangeSet을 위해 쓴 파일인지 알 수 없고, 더하면 코드 없이 Node의 빚이 풀린다.

이 흐름 전체를 실제로 돌리는 재현 스크립트가 [`tests/fixtures/implementation-workflow/run.py`](../tests/fixtures/implementation-workflow/run.py)다.

### 5.8 Git 연결 (`inspan git`)

```mermaid
sequenceDiagram
    participant AI as host AI
    participant C as cli
    participant GI as git_integration
    participant GR as git_read
    participant H as history
    participant S as git-links 폴더
    AI->>C: inspan git status
    C->>GI: get_git_status
    GI->>GR: repository_layout, repository_context, worktree_status
    AI->>AI: 사용자가 직접 커밋 (Core는 커밋하지 않음)
    AI->>C: inspan git record CHG --commit HEAD --actor 이름
    C->>GI: record_git_link
    GI->>H: committed_snapshot, load_manifest
    GI->>GR: repository_context, resolve_commit, history_evidence (blob 비교)
    GI->>S: gl_hex.json atomic_write
    AI->>C: inspan git links CHG 또는 --node N
```

1. [`git_read.git_read`](../src/inspan/code/git_read.py)는 허용 하위명령(`rev-parse`, `symbolic-ref`, `show-ref`, `status`,
   `ls-tree`, `ls-files`, `diff`, `rev-list`, `check-ignore`, `cat-file`(필터·textconv 없는 blob 바이트), `grep`(커밋된 tree만, 프로그램을 띄우는
   `-O`·`--open-files-in-pager`는 거부))만 실행한다. 설정 파일 위치를 정하는 세 변수를 뺀 `GIT_*` 환경 변수를
   지우므로 Git은 사용자의 system·global·저장소 설정(`core.excludesFile`, `safe.directory`, `core.hooksPath` 포함)을 그대로 읽는다. fsmonitor·자동 maintenance·lazy fetch·replace refs를 끄며
   30초 타임아웃을 둔다(호출자가 `timeout`으로 줄일 수 있다). Git에는 쓰지 않는다.
2. `record_git_link`는 write gate 안에서 기준(`transactionId`)과 저장소 배치(`projectPath`, `objectFormat`)를 한 번 읽는다.
   저널에 든 `changes/<id>.json` 바이트로 blob ID를 계산해 커밋 tree의 blob과 비교한다(`history_evidence`: matched/mismatch/
   not_available, 소거된 경우 `history_erased`).
3. 같은 transaction·commit·format·projectPath 연결이 있으면 `already_recorded`다. 기록은 `record_order` 순서로 읽는다.
4. 연결은 귀속일 뿐 구현 증명이 아니다(`implementation: not_checked`). drift `--since`와 View 문서의 연결 커밋 표시가 이 기록을 읽는다.

### 5.9 View 렌더와 설계 점검 보고서

```mermaid
sequenceDiagram
    participant U as 사람
    participant C as cli
    participant VR as view_renderer
    participant RR as report.renderer
    participant DO as design_overview
    participant GL as graph_layout
    participant T as report.tokens
    U->>C: inspan render VIEW --format html --lang ko --out v.html
    C->>VR: render_view(project, view_id, format, lang)
    VR->>VR: read gate, check_snapshot, get_view, get_node
    VR->>VR: _linked_commits (git-links 있을 때만)
    VR->>T: render_css(document)
    VR-->>C: rendered_view (sourceHash, content)
    U->>C: inspan report design-status --lang ko --out r.md
    C->>RR: render_report(project, kind, format, options)
    RR->>DO: collect(root, snapshot, opts) 같은 read gate 안
    DO-->>RR: validation, layers, relations, impact, quality, implementation, recent
    RR->>GL: layout(nodes, edges)
    RR->>RR: _sections 10절, Mermaid 또는 SVG
    RR-->>C: design_report (snapshotHash, sourceHash, content)
```

1. **View 문서**([`view_renderer.render_view`](../src/inspan/report/view_renderer.py))는 설계 "내용"이다. View 레코드가 유효하면
   모델에 오류가 있어도 만든다. 깨지거나 없는 Node는 자리표시로 두고 결과에 `brokenReferences`와 `validation.structural: failed`를
   담으며, 안내 문구도 실패 문구(`noticeFailed`)로 바뀐다. 이런 문서는 `--out`과 GUI 저장이 거부한다(`INVALID_MODEL`). section 순서대로 Node 본문을 내고, 두 번째로 나오는 공유 Node는 `#node-<id>` 링크로만 둔다. content는 정렬된
   JSON 코드 블록이다. Node를 직접 편집한 committed ChangeSet의 Git 연결이 있으면 표시한다. `sourceHash`는 View, 참조 Node,
   표시된 연결 커밋만 해시하므로 관계없는 변경에는 바뀌지 않는다. 고정 문구는 `TEXT[lang]`(en·ko)에서 오고, `format`처럼
   `lang`도 `sourceHash` 밖이다.
2. **설계 점검 보고서**([`report.renderer.render_report`](../src/inspan/report/renderer.py))는 설계 "상태"다.
   [`design_overview.collect`](../src/inspan/report/design_overview.py)가 한 읽기 gate 안에서 검증·품질·레이어 흐름·관계·순환·
   영향 상위·content 스키마 누락·구현 연결(관찰, drift, unit, 테스트 실행)·L6 기능 추적·남은 일(`open_items_from`, 보고서만: `with_open_items=True`.
   GUI 전체 플로우 탭의 집계는 남은 일을 계산하지 않는다)·최근 변경을 집계한다. 구조 오류가 있어도
   보고서는 나오고 `validation.structural: failed`로 표시한다. 깨진 레코드(스키마 오류 포함)는 모든 수치에서 빠지고 개요의
   "깨진 레코드" 표와 `broken` 필드에만 나온다. 품질은 `not_checked`, drift·테스트 실행은 "확인 안 함"이다.
3. `_sections`가 11절(개요, 다이어그램, 레이어, 관계, 파급, 품질, 구현 연결, 테스트 근거, 최근 변경, 남은 일, 확인되지 않은 것)을
   형식 중립 블록으로 만들고 Markdown과 HTML이 같은 블록을 쓴다. 문구는 `report.text.TEXT[lang]`(en/ko)에서 온다.
4. 다이어그램은 `graph_layout.layout`이 계산한 7-레이어 열 좌표를 쓴다. `--diagram auto`는 Node가 300개 넘거나 열이 60행을
   넘으면 summary, 아니면 full이다. HTML은 inline SVG, Markdown은 Mermaid다.
5. HTML은 스크립트와 외부 요청이 없다(CSP meta `default-src 'none'; style-src 'unsafe-inline'`). 색은
   `report.tokens.render_css('document')`를 인라인한다. 모든 모델 문자열은 escape한다.
6. 옵션: `--top-impact`/`--recent`는 1..100, `--no-drift`는 Git을 읽지 않는다(남은 일의 구현 확인 분류도 확인 안 함). `report_identity`는 렌더 없이 `sourceHash`만
   계산해 GUI 저장본의 최신 여부 판단에 쓴다.
7. `--out`이 있으면 본문만 파일에 쓰고 stdout에는 `contentOmitted`, `contentBytes`, `outputPath`를 낸다.
8. **생성 문서**([`generated_docs`](../src/inspan/report/generated_docs.py))는 표지(`description: inspan:generated view=…`)가 있는
   등록 파일이다. `inspan render --doc PATH`·`--docs`가 쓰기 gate 하나 안에서 `doc_state`로 판정하고 `render_snapshot(generated=…)`
   바이트로 교체한 뒤 `observe_generated`로 기준선을 남긴다. 손편집(`edited`)은 acknowledgement가 있어야 덮어쓴다. 표지 부여는
   `artifact_change` 검토이고, 다른 관찰 경로는 생성 문서를 기록하지 않는다. open-items `docs`·SessionStart 줄·편집 hook이 같은 판정을 읽는다.

### 5.10 GUI

GUI는 로컬 웹 화면이다. `inspan gui`로 띄운 서버는 기본으로 검토 탭에서 고른 결정을 배치로 준비하고
(compile과 prepare까지) 그 결과와 보류 기록을 작업 폴더에 새 파일로 적는다. `design/`의 준비 요청은 승인 대기 패널에서 사람이
승인·적용·거부한다(`gui.approve`). 사후 검토에서는 적용된 변경을 수락하거나 rollback 요청을 준비한다(`gui.deferred`).
준비한 rollback은 승인 대기 카드에서 적용한다. `inspan gui --read-only`로 띄운 서버는 이 쓰기를 모두 하지 않는다.
`cli/setup.py`의 `gui` 파서만 기본을 켜고, `make_server`·`serve`·`GuiContext`의 `edit` 기본값은 거짓 그대로다(코드로 만든 서버는 요청해야 쓴다).
검토 배치의 승인·적용, 영구 삭제, repair 요청, 복구 실행은 어느 모드에도 없고 터미널에서 한다([gui.md](gui.md)).

#### 서버 시작과 요청 처리

```mermaid
sequenceDiagram
    participant U as 사람
    participant C as cli.setup.run
    participant GS as gui.server
    participant GA as gui.api
    participant B as 브라우저
    U->>C: inspan gui --port 0
    C->>GS: serve(project, port, open_browser, export_dir, bulk, edit, work_dir) lazy import
    GS->>GS: make_server → find_project, 127.0.0.1 바인드
    GS->>GA: App → GuiContext(check_export_dir, ModelCache)
    GS->>GS: secrets.token_urlsafe 토큰, index.html 치환
    GS-->>U: stderr에 URL, 프로젝트와 export folder, 검토 쓰기 상태와 작업 폴더
    B->>GS: GET / (index.html, meta inspan-token)
    B->>GS: GET /api/project (X-Inspan-Token)
    GS->>GS: _host_ok, _api_allowed, CORE_GATE
    GS->>GA: project_payload
    GA-->>B: result + gui
```

1. `cli.setup.run`의 `gui` 분기는 `find_project`보다 먼저 `gui.server.serve`를 lazy import한다(순환 회피).
2. `make_server`는 프로젝트를 고정하고 `ThreadingHTTPServer`를 `127.0.0.1`에만 바인드한다(`--host` 없음). 포트가 쓰이면
   `GUI_PORT_IN_USE`다.
3. `App`은 `GuiContext`(export 폴더와 작업 폴더 `--work-dir` 검증, 검토 쓰기 여부 `edit`(`--read-only`가 아니면 참), `ModelCache`), 시작마다 새 토큰, `OverviewCache`, `Currency`를 만들고 `index.html`의
   `{{INSPAN_TOKEN}}`과 첫 화면 자리 `{{INSPAN_LANDING}}`(`--ledger`가 있으면 `overview`, 없으면 `focus`)을 치환해 메모리에 둔다.
4. 모든 요청은 `Handler._dispatch`에서 Host가 `127.0.0.1:<port>`/`localhost:<port>`인지 본다(DNS rebinding 방어).
   `/api/*`는 Origin·`Sec-Fetch-Site`가 같은 출처이고 `X-Inspan-Token`이 맞아야 한다(CSRF 방어).
5. Core 호출은 프로세스 전역 `CORE_GATE`로 직렬화한다(10초, 실패하면 423 `GUI_BUSY`). `/api/status`만 1초 기다리고
   `{state: busy}`로 답한다. `Handler._api`는 경로와 메서드가 모두 맞는 라우트를 고른다(경로만 맞으면 405, 없으면 404).
   POST 본문은 게이트를 잡기 전에 읽고 검사해(JSON 객체, 4 MiB) 핸들러에 넘긴다. 쓰기 라우트 일곱(`WriteRoute`: 검토 쓰기 셋, 승인 대기 결정 `/api/pending/apply`·`/reject`, 사후 검토 `/api/deferred/accept`·`/rollback`)은
   `CORE_GATE` 바깥의 쓰기 게이트 `WRITE_GATE`를 기다리지 않고 먼저 잡는다(`Handler._write`). 이미 잡혀 있으면 바로 423 `GUI_BUSY`이고,
   쓰기가 끝나면 응답을 보내기 전에 놓는다.
6. 응답은 Core 결과를 `result`에, GUI가 파생한 값(좌표, 이웃 라벨, 같은 결과를 내는 CLI 명령)을 `gui`에 나눠 담는다.
   오류는 `cli.common.error_envelope` 코드를 HTTP 상태로 바꾼다(`http_status`: `CONFLICT_CODES`(CONFLICT 계열과
   `RECOVERY_REQUIRED`, `OUTPUT_EXISTS`, 검토 쓰기의 `STALE_REVISION`·`REVIEW_BLOCKED`·`SESSION_CLOSED`·`DEFERS_FULL`, 승인 대기 결정의 `NOT_PENDING`·`REQUEST_CHANGED`·`TERMINAL_ONLY`·`APPROVAL_EXISTS`) 409, STORE_BUSY·GUI_BUSY 423, FORBIDDEN_ORIGIN 403, METHOD_NOT_ALLOWED 405,
   PAYLOAD_TOO_LARGE 413, STORE_ERROR·INTERNAL_ERROR·WORK_WRITE_FAILED 500, 그 밖 400, 없는 ID(`core.query.NotFoundError`)만 404 NOT_FOUND).
   검토 쓰기의 오류는 본문에 필드를 더 싣는다(`gui.sessions.ReviewError`: `blocked`, `cycle`, `sessionId`, `folder`, `written`, `files`, `limit`, 거절된 메모의 자리 `at` 등. `STALE_REVISION`은 CLI처럼 `staleRevisions`).
   응답은 모두 `allow_nan=False`로 직렬화한다(`Handler._json`). JSON이 아닌 수(`NaN`, `Infinity`)가 든 응답은 보내지 않고 500 `INTERNAL_ERROR`로 답한다.
7. 모든 응답에 `no-store`, `nosniff`, `no-referrer`, CSP(`script-src 'self'`, `frame-ancestors 'none'`)를 붙인다.
   정적 파일은 `STATIC` 허용 목록과 symlink 검사를 통과한 것만 낸다.

#### 페이지 부팅, 연결 탭의 선택, 전체 플로우(추적 서랍), 문서 저장, 상태 폴링

```mermaid
sequenceDiagram
    participant B as app.mjs
    participant F as focus.mjs
    participant D as detail.mjs
    participant O as overview.mjs
    participant DS as docs.mjs
    participant ST as status.mjs
    participant S as gui.server
    B->>S: GET /api/project
    B->>F: openRoute(#focus) → 시작 화면의 Home(find.mjs)이 GET /api/home
    B->>F: openRoute(#focus/node/id) → GET /api/focus/node/id
    B->>ST: start (10초 폴링 /api/status)
    F->>B: 행 클릭 → walk → onTarget(id)
    B->>D: show(id) → GET /api/nodes/id
    D->>S: lazy GET code-targets, history, quality
    B->>O: setView overview → GET /api/overview
    O->>O: 기능 이름 클릭 → select(id)
    O->>D: 서랍 DetailPanel(ov-) show(id)
    B->>DS: setView docs → GET /api/views, /api/exports
    DS->>S: iframe /reports/design-status/render.html
    DS->>S: POST /api/export
    ST->>S: GET /api/status
    S-->>ST: ok snapshotHash
    ST->>B: 해시가 다르면 model-changed 버튼만 켬
```

1. **부팅**: `app.start`가 `applyStrings`로 문구를 채우고 `DetailPanel`, `StatusMonitor`, 검색 상자를 만든다.
   `/api/project`로 레이어 이름·CLI용 project 경로·export 경로를 받고, `HomeScreen`·`FocusScreen`·`FindScreen`·`Panels`와
   `OverviewScreen`·`DocsScreen`·`StepsScreen`·`ReviewScreen`을 만든다. 페이지 자신은 모델에서 그 밖의 것을 읽지 않는다.
   연결 화면(`focus.mjs`)은 대상 Node마다 `/api/focus/node/{id}`를 읽고, 그 답을 그린 뒤에 도달 사다리 두 방향(`/api/focus/node/{id}/reach?dir=down`·`up`)을 읽는다.
   규칙 범위 렌즈일 때만 `/api/focus/rule/{id}`를 읽는다. 대상 카드를 그린 뒤에는 출처 줄과 출처 렌즈가 쓰는 `/api/focus/node/{id}/source`를, 그다음 「이력 N」의 수(`/api/find?kind=changes&node=<id>&limit=1`)를 읽는다.
   파일 화면(`#focus/file/<id>`)은 `/api/focus/file/{id}`를 읽고(그린 뒤에 그 경로의 원장 문서 `/api/focus/file/{id}/doc`), 그 목록 하나를 펼치면 50행씩 `/api/focus/file/{id}/group`을 읽는다.
   문서·입력 묶음·ChangeSet 화면(`#focus/doc|batch|change/<id>`)은 `/api/focus/doc|batch|change/{id}`를 읽고 그룹 하나를 펼치면 그 `/group`을 50행씩 읽는다. 대상이 없는 시작 화면에서는 Home(`find.mjs` `HomeScreen`)이 `/api/home`을 읽고,
   수가 여는 목록(`FindScreen`)은 `/api/find`를 한 쪽씩 읽는다.
   옛 지도 주소는 `wiring.movedAddress`가 연결 탭의 주소로 바꾸고, `readHash`가 이력 항목을 더하지 않고 그 자리에서 바꾼다.
   마지막에 `readHash`가 `wiring.addressOf`로 주소를 읽어 `#focus/node/<id>`(도달 렌즈는 `/down`·`/up`, 출처 렌즈는 `/source`), `#focus/rule/<id>`, `#focus/file/<id>`, `#focus/doc|batch|change/<id>`, 목록 주소 `#find/<종류>?<인자>`, `#overview/<id>`, `#steps/<id>`, `#docs`, `#review/…` 딥링크를 복원한다.
   옛 지도 주소 `#flow[/<id>]`·`#explore[/<id>]`는 그것이 가리키던 연결 탭 주소로 바꿔 연다(`wiring.movedAddress`: ID가 없으면 Home, `a_` 파일 ID는 파일 화면 `#focus/file/<id>`, 그 밖은 `#focus/node/<id>`. 이력 항목은 바꿔 쓴다).
   주소가 없으면 서버가 `inspan-landing`에 적은 첫 화면을 따른다(`wiring.landingAddress`: `overview`면 전체 플로우, 아니면 연결 탭의 시작).
   `/api/bulk`는 `bulk.mjs` 로더 하나가 읽는다: 전체 플로우 탭이 자기 답(`/api/overview`)을 그린 뒤에 요청하고, 다른 탭은 읽지 않는다. 어느 탭도, 어느 주소에서도 모든 Node를 한 번에 읽지 않는다(`tests/first-load.test.mjs`).
   상단 검색 상자(`search.mjs`)는 `/api/search`로 Node·등록 파일·문서 구역·ChangeSet·Edge의 근거를 찾고, 페이지가 연 Node를 `SearchBox.remember`로 받아 최근 Node로 보인다.
   등록 파일, ChangeSet, 펼친 구역의 문서를 고르면 그 화면을 새 이력 항목으로 연다(`wiring.openSearchAddress`). Edge를 고르면 그 출발 Node를 연결 렌즈로 연다.
2. **연결 탭의 선택**: 가운데 목록의 Node 행·검색·다른 탭·상세의 링크는 `selectNode`로 모이고, 그 Node에서 새 길을 시작한다(`focus.start`).
   주소(`#focus/node/<id>`, 뒤로 가기와 앞으로 가기)는 `readHash` → `focus.openRoute`가 열고, 이력 항목에 적어 둔 길(`history.state`)이 있으면 그 길을 되살린다.
   연결 화면의 행을 누르거나 길의 걸음을 누르거나 Alt+←를 누르면 화면이 스스로 대상을 옮기고(`walk`·`back`, 이력에 항목 하나) `onTarget` → `followTarget`이 상세를 맞춘다.
   Node가 어느 렌즈로 열리는지는 들어온 길이 정한다(`wiring.defaultLens`, 한 곳): 걷기·링크·검색은 연결, 업무 흐름 목록의 행은 도달 ↓, 규칙 목록의 행은 규칙 범위,
   문서 화면과 입력 묶음 화면의 Node 행은 출처, ChangeSet 화면의 행과 Node 이력 목록 머리의 Node는 연결이다(`wiring.LENS_ENTRIES`. 출처 렌즈의 길 `source`는 표에만 있고 출처 렌즈에 Node 행이 없어 부르는 곳이 없다).
   렌즈마다 주소가 있어(`#focus/node/<id>/down`·`/up`·`/source`, `#focus/rule/<id>`) 렌즈를 바꾸면 이력 항목이 하나 생기고, 뒤로 가기는 앞 렌즈로 돌아간다.
   파일 화면의 Node 행은 그 Node를 걷기의 렌즈(연결)로 새 길에 열고, 상세는 구현 탭에서 그 파일을 표시한다(`followTarget(id, {tab, file})`).
   끊김의 검토 입구는 검토 탭을 `#review/reach/<dir>/<target>/<node>`로 열고, 두 Node의 이름을 `review.knowNames`로 건넨다(그 주소는 ID만 싣는다).
   `DetailPanel`은 8탭(content, links, impact, code, refs, source, history, quality)이고 Node payload를 LRU 20개로 캐시한다.
   code/source/history/quality 탭은 처음 열 때 불러온다. 이력 탭은 `/api/history`를 20개씩 읽는다.
3. **전체 플로우**: `/api/overview`는 `gui.overview.OverviewCache`가 `(snapshotHash, records_signature, 옵션, 남은 일 여부)` 키로
   `design_overview.collect` 결과를 60초까지 캐시한다(탭은 남은 일 없이, 저장한 보고서의 최신 여부는 남은 일을 더해 읽는다). `OverviewScreen.render`가 깨진 레코드(있을 때), 레이어 구조, 손볼 것, 최근 변경, 문서에서 모델로,
   기능별 추적 카드(`traceCard`: 행=빈 곳이 있는 L6 기능 `CARD_ROWS`개까지, 열=레이어), 기록된 질문, 제안 Edge, 경고, 접힌 세부 수치를 그린다.
   기능 이름이나 코드·테스트 칸을 누르면 오른쪽 서랍의 두 번째 `DetailPanel`(idPrefix `ov-`)이 열리고 누른 기능 이름이 눌린 상태가 된다
   (`paintSelection`). 서랍의 「연결에서 열기」는 `openNode`로 연결
   탭에 같은 Node를 연다. 맨 위 하네스 띠는 `harness.mjs`가 그린다(전체 플로우·bulk 결과를 받아 쓰고 `/api/status`·`/api/history`만 더 읽는다).
   그리드 첫 자리는 승인 대기 카드(`pending.mjs`, `/api/pending`)다. `design/`에 남은 준비 요청이 있을 때만 보인다.
   요청마다 「검토」가 패널(`pending-review.mjs`, `/api/pending/item`)을 열고, 사람이 그 자리에서 「승인하고 적용」·「적용」·「거부」를
   한다(`POST /api/pending/apply`·`/reject`, `gui.approve`). 적용 뒤에는 화면이 모델을 다시 읽는다. erasure·repair 요청은 터미널에 남는다.
4. **문서 저장**: `DocsScreen`은 왼쪽에 보고서·View·저장 이력(현재성 배지), 가운데에 sandbox iframe 미리보기
   (`/views/{id}/render.html`, `/reports/design-status/render.html`, 토큰 불필요), 오른쪽에 저장 폼과 같은 결과를 내는 CLI 명령을
   둔다. `POST /api/export` → `gui.export.export_document`가 경로 규칙(`target_path`)을 검사하고 렌더한 뒤
   `cli.common.write_output_bytes`로 export 폴더에 배타 생성하고 `.exports.json`을 `atomic_write`로 갱신한다. `--read-only`로 띄운 서버의 유일한 디스크 쓰기다.
   현재성은 `Currency`가 모델 상태마다 한 번 계산해 둔 지금의 `sourceHash`를 저장 당시 값과 비교한다(`/api/exports?budgetMs=`: 아는 값은 바로, 나머지는 `pending`).
   미리보기는 `X-Inspan-Preview: check` 요청으로 먼저 받아 렌더됐을 때만 iframe에 싣고(`PreviewHandoff`가 그 문서를 프레임 요청에 넘겨 한 번만 렌더), 실패하면 오류 상자를 보인다.
   이 요청은 탭에 `PREVIEW_DWELL`(0.4초) 머문 뒤에만 보내고, 탭을 떠나면 `GUI_BUSY` 재시도를 멈춘다(렌더는 `CORE_GATE`를 쥔다).
   `.exports.json`을 읽을 수 없으면 목록에 경고를 보이고, 저장은 문서만 쓰고 색인은 그대로 둔 채 `indexed: false`와 경고를 답한다.
5. **상태 폴링**: `StatusMonitor`는 탭이 보이는 동안 10초마다 `/api/status`를 부른다. `gui.api.status_payload`는
   `inspect_pending`으로 미완료 작업을 보고 `recovery_required`면 빨간 배너와 `inspan recover` 명령 복사 버튼을 보인다.
   `snapshotHash`가 마지막으로 읽은 값과 다르면 `#model-changed` 버튼만 켜고 자동으로 다시 읽지 않는다. Home과 목록(`find.mjs`)은 받은 답의
   `gui.snapshotHash`를 같은 함수(`StatusMonitor.saw`)에 넘기므로, 다른 스냅샷에서 온 답은 다음 폴링을 기다리지 않고 버튼을 켠다. 버튼을 누르면
   `reloadAll`이 캐시를 비우고 다시 읽는다. GUI 자신의 긴 요청 때문에 상태를 못 읽은 `busy`는 `source: "gui"`로 와서 배지가 "계산 중"이 되고,
   사용 중·복구 필요·연결 끊김에서 정상으로 돌아오면 그 사이 지나가는 오류로 실패한 화면만 한 번 다시 읽는다(`retryFailed`).
6. **깨진 레코드의 복구 명령**: 구조 검증이 실패한 스냅샷이면 `ModelCache.refresh`가 read gate 안에서 저널 인덱스를 저장 없이 읽어
   `model_repair.repair_records`(= `inspan repair --check`)를 `cache.repairs`에 둔다. `gui.api.repair_commands`가 레코드마다
   `record_command`(`inspan repair <path>` 또는 `--draft-out … <path>`)와 `combined_commands`(`--all`)를 `ctx.cli`로 만들어
   (`--out`이 있으면 `repair_line`이 작업 폴더 `repairs/` 아래 절대 경로로 바꾸고 `inspan apply … --approve`까지 잇는다)
   `/api/project`·`/api/overview`·깨진 레코드 상세의 `gui`에 싣는다. 브라우저는 복사 버튼으로만 보이고 실행하지 않는다.
7. **검토 탭**: `ReviewScreen`(`review.mjs`)은 탭의 수 배지를 위해 `/api/review/summary`를 모델을 읽을 때마다 한 번 읽고(`count`·`reload`),
   목록은 탭이 열려 있을 때만 `/api/find?kind=suggested_edges`로 50행씩 읽는다. 순서·묶음·수는 `gui.review.ReviewIndex`가 스냅샷 세대마다
   한 번 계산한다(영향 이득은 `ModelQuery.impact`, 순환은 `proposal_compiler.cycle_path`). 요약의 수치는 영향 탐색 없이 세고,
   이득과 순서는 그 세대의 첫 목록·근거 요청이 계산하므로 검토 탭을 열지 않으면 그 값을 내지 않는다. 화면은 받은 순서를 다시 정렬하지 않는다.
   고른 행에 커서가 150ms 머물면 `/api/review/edges/{id}`로 근거(양 끝 Node, 만든 ChangeSet, 인용 구역)를 읽어 `DetailPanel`의 편집 자리에 그린다.
   결정은 localStorage 초안(`inspan:review-draft:<프로젝트 폴더>`)에 모인다. 이 세 라우트는 GET이고 디스크에 쓰지 않는다.
   `/api/project`의 `gui.edit`가 참인 서버에서만 화면이 초안을 8번의 POST 셋으로 보낸다. [배치 준비] (`ReviewScreen.prepareBatch`)는
   확정·거절·다시 열기를 그때 본 revision과 메모와 함께(`review-batch.mjs` `draftParts`·`prepareBody`), [보류 저장](`sendDefers`,
   `defersBody`)은 보류와 보류 풀기를 요청 하나에 `DEFER_MAX`(1,000)개씩 차례로(`deferChunks`), 카드의 [배치 버리기] (`abandonBatch`)는 물음에 답한 뒤에 보낸다. 셋은 `post` 하나를
   거치므로 한 번에 하나만 가고, `api.mjs`는 POST를 다시 보내지 않는다. POST는 그 버튼을 누를 때만 간다. 언제 누를 수 있는지는 `prepareState`·`defersState`가 정한다
   (`gui.edit`, 요약의 `canPrepare`·`batchMax`, 초안의 '다시 확인'). 요청이 가는 동안 그 요청에 실린 Edge의 결정과 메모는 그 창에서 잠긴다
   (`ReviewScreen.sending`). 성공하면 보낸 Edge만 초안에서 빼고 세대를 올려 요약을 다시 읽으며
   (큐와 배치 목록은 다음에 보일 때 다시 읽는다), POST의 응답인 배치 카드를 `#review/batch/<세션 ID>`에 그린다(`sessionCard`).
   그사이 다른 창이 바꾼 결정은 `changedAfter`가 가려 카드나 결정 칸에 적는다(`changedLines`).
   거절은 `refusalOf`가 서버의 오류 본문(`ApiError.details`)에서 읽어 행과 결정 칸에 글로 적고(`blockedWords`·`refusalWords`) 초안은 그대로 둔다.
   답이 오지 않은 요청(`lostAnswer`)은 말하기 전에 작업 폴더를 GET으로 다시 읽어 견준다(`findPrepared`와 `lostCandidates`·`holdsSent`,
   `findDeferred`와 `lostDefers`, [배치 버리기]는 카드 하나). 요약은 보는 사람이 목록 사이를 옮길 때, 모르던 배치가 이름으로 나올 때,
   `GUI_BUSY` 뒤에도 한 번 다시 읽는다(`refreshSummary`. 타이머는 없다). 다른 창이 초안에서 결정을 뺐을 때는(`storageChanged`) 작업 폴더가
   바뀐 것으로 보아 요약과 함께 보이는 목록도 다시 읽는다(`refreshWork`). 답이 오지 않은 [배치 준비]는 메모까지 같은 배치만 준비된 것으로 치고
   (`holdsSent`·`noteStored`), 답이 오지 않은 [보류 저장]은 이번 읽기에서 서버가 준 레인으로만 견준다(`ReviewScreen.lanes`).
   초안의 Edge 가운데 화면이 읽은 쪽에 없는 것은 한도 안에서만 하나씩 견주고(`verifyDrafts`·`dueChecks`: 배치 하나만큼의 결정과 보류 50개,
   한 번에 4개), 다른 배치가 쥔 Edge의 결정은 보내지 않는다(`readHeld`, `standing`). 쥐었는지는 읽을 때마다의 답이 정한다: 끝까지 읽은 배치 대기
   목록은 화면이 알던 것을 바꾸고(`noteRows`), 닫힌 배치를 보인 카드나 배치 목록은 그 배치가 쥐었던 Edge를 푼다(`freeHeld`·`dropOverlaps`).
   배치 목록(`GET /api/review/sessions`)과 카드(`GET /api/review/sessions/{id}`)는 화면이 모델을 다시 읽을 때마다 다시 읽으므로,
   터미널에서 적용한 배치는 「모델이 바뀌었습니다」 뒤에 적용됨으로 보인다. 배치 목록은 보는 사람이 그 목록으로 옮길 때마다도 다시 읽어
   (`readingKey`: 읽은 세대와 옮긴 횟수) 다른 창이 준비한 배치가 한 번 옮기면 보인다. [다시 준비]는 요청이 아니다: `restoreParts`가 Edge의 revision이
   그대로인 결정만 초안에 되돌리고, 다음 [배치 준비]가 `supersedes`를 싣는다. 화면에는 승인 입력이 없고, 카드의 두 줄은 복사만 된다
   (`copyOrSelect`: 클립보드, 안 되면 그 줄을 선택). 응답이 늦게 와서 보는 사람이 탭을 떠났거나 페이지의 프로젝트가 바뀌었으면
   지금 화면의 초안과 주소는 건드리지 않고, 보냈던 프로젝트의 저장된 초안만 고친다(`draftSettle`).
   응답과 요청 본문의 꼴은 `static/tests/review-contract.json`의 표본을 서버 테스트와 화면 테스트가 함께 붙든다
   (화면 테스트의 대역 서버 `review-standin.mjs`는 표본에 없는 요청 본문을 결함으로 친다).
   연결 탭의 두 라우트는 같은 방식으로 `static/tests/focus-contract.json`이 붙든다(폴더 묶음 규칙의 예도 이 파일에 있다).
   `/api/home`과 `/api/find`의 목록은 `static/tests/home-contract.json`이 붙든다(표본 읽기는 `home-contract.mjs`, 서버 쪽은 `tests/test_gui_home.py`의 `ContractTests`).
   Focus 렌즈의 네 라우트, `kind=reach`의 목록, `workflows`의 `breaks`와 행의 도달 수, 검토 큐의 `reach` 인자는 `static/tests/lens-contract.json`이 붙든다
   (표본 읽기는 `lens-contract.mjs`, 서버 쪽은 `tests/test_gui_lens.py`의 `ContractTests`).
   출처·문서·입력 묶음·ChangeSet 라우트, 목록 `documents`·`batches`·`questions`·`changes`, 검색의 `change`·`edge` 묶음은 `static/tests/source-contract.json`이 붙든다
   (표본 읽기는 `source-contract.mjs`, 서버 쪽은 `tests/test_gui_source.py`의 `ContractTests`).

8. **검토 배치 준비(`inspan gui`. `--read-only`이면 없음)**: `POST /api/review/sessions` → `gui.sessions.create_session`. 차례는 본문 검사(`parse_batch`),
   `supersedes`가 가리키는 세션 확인, 모델에 이미 있는 확정 순환(`proposal_compiler.cycle_path`), 항목 검사 여섯 가지
   (`blocked_items`: 없음·중복·revision·상태·겹침, `cycle_blocks`: 확정 Edge와 이 배치·다른 배치가 확정하려는 Edge(아직 `suggested`인 것만)를 합친 그래프를
   `graph_traversal.confirmed_dependencies`로 만들고 확정 항목마다 to Node에서 from Node로 가는 길을 한 번 찾는다. 순환에 든 Edge 가운데
   다른 세션이 확정하려고 쥔 것은 `cycle.waiting`에 그 세션과 함께 싣는다)다.
   막힌 항목은 409 `REVIEW_BLOCKED` 하나에 모두 담고 아무것도 쓰지 않는다. 통과하면 검토 Proposal(`review_proposal`: 결정마다 `/status`만 바꾸는
   `update_edge`, 메모는 `sourceRefs`의 `gui:note:`)을 메모리에서 만들어 `compile_proposal`과 `apply_engine.prepare_apply`를 부른다.
   둘은 모델 레코드를 쓰지 않지만 저장소의 쓰기 모드 gate를 잡는다. 둘 다 성공하면 파일 다섯의 바이트와 응답(카드)을 먼저 만들고
   (쓴 뒤에는 저장소도 작업 폴더도 다시 읽지 않으므로 파일이 디스크에 있으면 응답은 200이다), 그 뒤에만 작업 폴더를 만들고(관리 경로 안이거나
   만들 수 없으면 500 `WORK_WRITE_FAILED`) 세션 폴더를 배타 `mkdir`로 만들고
   `draft.json`, `proposal.json`, `plan.json`, `prepared.json`, `session.json` 순으로 `cli.common.write_output_bytes`(배타 생성)로 쓴다.
   `plan.json`과 `prepared.json`은 `inspan compile --out`·`inspan prepare --out`과 같은 바이트다. `session.json`이 없는 폴더는 세션이 아니다.
   응답은 배치 카드(`card`)다: 결정 행, `requestHash`와 `hash8`, `prepared.json`의 `approvalRequirement` 그대로, 복사할
   명령(`commands`: 경로는 `shlex.quote`. `run`은 승인자 없는 한 줄 `inspan apply … --approve`, 단계별 `inspan approve`·`inspan apply`의 승인자는 줄의 맨 끝에 둔 자리표시 `<name>`. 바꾸지 않고 붙여 넣은 줄은 셸이 문법 오류로 거부한다).
   세션 상태(적용됨·버림·대체됨·다시 준비 필요·열림)는 파일에 적지 않고 읽을 때마다 `session_state`가 정한다. 재료는 `ModelCache`가
   같은 스냅샷에서 뽑아 둔 `change_paths`(세션의 ChangeSet이 커밋됐는가), `prepared.json`이 지금 모델에서 그대로 다시 만들어지는가
   (`prepared_holds` → `apply_engine.request_holds`, 스냅샷·파일마다 한 번), 그리고 `abandon.json`과 다른 세션의 `supersedes`다. `POST /api/review/sessions/{id}/abandon`은
   `abandon.json` 하나를, `POST /api/review/defers`는 `defers/` 아래 파일 하나를 쓴다. 새 보류 기록의 `recordedAt`은 폴더의 모든 기록보다
   늦게 잡아(`record_moment`: 시계와 가장 늦은 기록 + 1마이크로초 가운데 늦은 쪽) '가장 최근 기록'이 요청의 순서를 따르게 하고,
   응답의 `inForce`가 쓰고 난 뒤 유효한 것을 알린다. `defers/`의 기록 파일은 5,000개까지다(`DEFER_FILES_MAX`, 넘으면 409 `DEFERS_FULL`).
   `gui.sessions.WorkFolder`는 요청마다 작업 폴더의 목록만 읽고 새 파일이나 크기·시각이 바뀐 파일만 다시 읽는다. 카드와 상태가 읽는
   필드의 타입만 본다(`session_record`·`abandon_record`·`defers_record`: 그 필드가 있고 타입이 맞을 때만 기록이고, 그 필드만 담은 사본을 쓴다.
   그래서 망가진 파일 하나가 GET을 500으로 만들지 않는다). 보류 파일은 한 번 읽어 (Edge ID, revision)마다 가장 최근 기록만 남긴다(`WorkFolder.latest`).
   링크로 놓인 세션 폴더, `defers`, 기록 파일은 읽지 않는다. `gui.review.ReviewIndex._split`은 그 결과(`WorkState`)로
   열림·다시 준비 필요 세션이 쥔 Edge를 `batched`에, 보류가 유효한 Edge를 `deferred`에 두고 큐와 탭의 수에서 뺀다.
   기록이 달라지면 보기별 순서는 다음 목록 요청이 다시 만들고, 영향 이득은 모델에만 달려 있어 그대로 쓴다(영향 탐색 없음).
   `GET /api/review/sessions[/{id}]`는 `--read-only`로 띄운 서버에서도 같은 기록을 읽는다.

GUI 라우트 전체 표는 [gui.md](gui.md)와 [6.2](#62-gui-패키지와-정적-파일)에 있다.

---

## 6. 파일별 역할과 연결

### 6.1 src/inspan/*/*.py

표의 "import"는 `inspan` 패키지 안 import다. 굵게 쓴 것 없이 나열한 것은 top-level, `lazy:` 뒤는 함수 안 import다.
"읽고 쓰는 것"의 경로는 `.inspan/` 기준이다.

#### 입구

| 파일 | 역할 | 주요 함수·클래스 | 읽고 쓰는 것 | import | 쓰이는 곳 |
| --- | --- | --- | --- | --- | --- |
| [`__init__.py`](../src/inspan/__init__.py) | 패키지 docstring과 패키지 버전의 단일 원본 `__version__`. setuptools가 이 값으로 배포 버전을 읽는다 | `__version__` | 없음 | 없음 | `cli.main.parser`(`--version`) |
| [`__main__.py`](../src/inspan/__main__.py) | `python -m inspan` 진입점. `SystemExit(main())` 한 줄 | 없음 | 없음 | `cli.main` | `python -m inspan` |
| [`cli/entry.py`](../src/inspan/cli/entry.py) | 콘솔 스크립트와 `python -m inspan`의 입구. `hook claude-pre-tool`은 `cli.main`의 import(명령 모듈 전부, jsonschema) 없이 `claude_guard.run`으로 답하고(도구 호출마다 실행되는 hook), 그 밖의 인자는 그대로 `cli.main.main`에 넘긴다 | `main` | 없음 | lazy `claude_guard`, `cli.main` | `pyproject.toml` `[project.scripts]`, `__main__` |
| [`cli/main.py`](../src/inspan/cli/main.py) | 설치형 CLI 입구. 명령 모듈들로 파서를 만들고(`COMMANDS`: `--help` 순서와 명령별 모듈, `HIDDEN_COMMANDS`: `--help` 목록에서 빼고 끝에 이름만 적는 명령) 명령을 그 모듈의 `run`으로 보낸다. 종료 코드, stderr 오류 봉투(`{error, exitCode}`), 드라이버 결과 stdout의 마지막 키 `exitCode`(`EXIT_CODE_COMMANDS`, artifact-observation record, config loop-mode·ai-decides·migration; 문서 출력에는 붙이지 않는다), 읽기 대기, 상위 탐색으로 찾은 `.inspan`이 현재 폴더의 Git worktree 밖일 때 쓰기 명령의 stderr 경고(`PROJECT_OUTSIDE_WORKTREE`), argparse 사용법 오류의 `hint:` 줄(모르는 인자는 그 하위 명령의 usage로), 파싱 전 한 단어로 합쳐진 옵션들(`joined_options`: `--이름`으로 시작하고 공백이 든 단어 중 첫 부분이 옵션 이름이거나 뒤에 `--` 부분이 있는 것. `--opt=값`과 옵션의 값 자리는 빼고, 값 개수는 `option_arity`)의 `INVALID_INPUT`을 맡는다. 다른 행의 "used by" `cli.main`는 이 파일과 `cli/` 명령 모듈을 함께 가리킨다 | `main`, `parser`, `Parser`(사용법 오류에 `hint:`, `parse_known_args`는 `finish`·`fix`의 남은 `--` 뒤 테스트 명령을 `argv`로 받으며 `_get_values`는 명령 안의 추가 `--`를 보존), `command_parser`, `usage_hint`(값 없는 `--project`, 가까운 명령 이름, 그 밖은 `<prog> --help`), `joined_options`, `option_arity`, `JOINED_HINT`, `run`, `select_project`, `default_wait`, `write_wait`(`--wait` 없는 쓰기 명령의 config `ai.writeWait`. init·gui·adapter 제외), `WRITE_WAIT_COMMANDS`, `writes`(저장소·승인·출력 파일을 쓰는 명령인지), `outside_worktree`(그 경고), `stdout_closed`, `driver_result`, `with_exit_code`, `error_output`, `EXIT_CODE_COMMANDS`, `COMMANDS`, `HIDDEN_COMMANDS`, `READ_WAIT`, `IMMEDIATE_COMMANDS`; 다시 내보냄: `CLIError`, `HANDLED_ERRORS`, `error_envelope`, `print_json`, `encode_json`, `write_output_bytes`, `emit_output`, `node_ref`, `approve_request`, `describe_request`, `approval_at_terminal`, `observe_after`, `review_assessment`, `summarize_unmapped`, `UNMAPPED`, `PREPARED_KINDS`, `COMPACT_FIELDS`, `LARGE_OUTPUTS`, `MAX_JSON_DEPTH`, `CHANGE_APPROVAL`, `OBSERVE_INCOMPLETE` | 읽기: 쓰기 명령을 앱 폴더 밖에서 `--project` 없이 실행하면 현재 폴더의 Git worktree 루트(`git rev-parse`). 그 밖에는 없음(명령 모듈이 읽고 쓴다) | `cli.apply`, `cli.bulk`, `cli.check`, `cli.common`, `cli.finish`, `cli.history`, `cli.intake`, `cli.query`, `cli.render`, `cli.setup`, `git_read`(`repository_layout`), `merge_guard`(`run_post_merge`: `hook git-post-merge`), `model_store`, `project`; lazy: `claude_hook`(`run_post_edit`) | `__main__`, 콘솔 스크립트 `inspan`, `gui.server`, `gui.export`, `gui.sessions`(`CLIError`, `encode_json`, `write_output_bytes`), `gui.overview`(`UNMAPPED`, `error_envelope`) |
| [`cli/common.py`](../src/inspan/cli/common.py) | 명령 모듈이 함께 쓰는 입력 읽기, `--out` 쓰기, stdout 출력, 오류 봉투 | `load_object`, `json_depth`, `in_loop_mode`, `ai_decides`(Core가 decider를 `ai`로 세는가), `ai_acknowledgement`(`--ai`·`--reason`·`--evidence` → 관찰의 `aiDecision`. 빠진 플래그는 `nextArgv`(argv 줄 하나를 담은 목록)를 담은 `INVALID_INPUT`), `add_ai_decision`(그 두 플래그: `artifact-observation record`, `finish`·`fix` 첫 호출), `loop_reason_refused`(AI 결정 모드가 아닌 루프 모드의 `--reason`은 `LOOP_REASON_REFUSED`. AI 결정 모드에서 `--ai` 없는 `--reason`은 고친 argv를 `nextArgv`(argv 줄의 목록)에 담은 `INVALID_INPUT`. `change`는 `--ai-decide`의 이유, `apply --observe`는 `--test-run`만 받고 바깥 커밋은 `artifact-observation record --ai`로 기록한다고 말한다), `test_run_arg`(`--test-run` → `test_run_evidence` resolver), `reason_words`(루프 모드면 `--impact-review <IR>`, AI 결정 모드면 `AI_DECISION_WORDS`), `encode_json`(stdout과 같은 `--out` 바이트), `emit_output`, `finish`(프로젝트 명령의 `--out`과 결과), `write_output_bytes`, `replace_output_bytes`, `replace_target`, `output_target`, `check_outputs`, `precheck_outputs`, `check_plan_output`, `design_folder`, `written_summary`, `shown_path`, `node_ref`, `key_alias_warning`, `path_filter`, `print_json`, `print_text`, `emit`, `error_envelope`(모든 갈래에 `action`·`retryable`, 복구 오류는 `txIds`·`erasureIds`·`nextArgv`), `ERROR_ACTIONS`·`ERROR_ACTION_NAMES`(코드별 `(action, retryable)`, 고정 어휘. `GENERATED_DOC_CHANGED`는 `retry`), `error_action`, `with_action`(GUI 오류 본문도 쓴다), `recovery_ids`, `CLIError`(`details`: `nextArgv` 등), `PendingApprovalError`(`CHANGESET_PENDING_APPROVAL`: `prepared`, `owner`, `next`, `then`. AI가 결정할 수 있는 요청이면 `decideArgv`·`applyArgv`와 `owner: ai`, AI가 결정하지 않는 중요 값 요청이면 `personArgv`·`applyArgv`와 대화로 물으라는 메시지), `OutputError`, `StepError`(`change`의 apply 거부: 결과는 stdout, 오류는 stderr), `StdoutClosed`, `STRUCTURED_ERRORS`, `HANDLED_ERRORS`, `LARGE_OUTPUTS`, `MAX_JSON_DEPTH` | 입력 JSON 파일(64단 중첩 제한), `--out` 새 파일(`open('xb')` + fsync. 검사와 쓰기 사이에 생긴 파일도 `output already exists: …`로 거부한다. `--replace`는 형제 임시 파일 → `os.replace`) | `agent_adapter`, `apply_engine`, `artifact_observation`, `bulk_input`, `core.query`, `file_fingerprint`, `git_integration`, `history`, `impact_review`, `intake`, `model_store`, `proposal_compiler`, `test_runs` | `cli.main`, `cli.apply`, `cli.bulk`, `cli.check`, `cli.history`, `cli.intake`, `cli.query`, `cli.render`, `cli.setup`, `gui.approve`(`CLIError`, `HANDLED_ERRORS`, `encode_json`, `error_envelope`, `write_output_bytes`), `gui.server`(`with_action`) |
| [`cli/setup.py`](../src/inspan/cli/setup.py) | `init`, `agent`, `adapter`, `hook`(파서만, 실행은 `cli.main.main`), `guard`, `gui`. `init --preset loop`는 CI 워크플로도 쓰고, `--adapter`는 초기화 뒤 AI 연결 API를 호출한다 | `PARSERS`, `run`, `agent_markdown`, `gui_ledger`(`gui`의 장부 자동 찾기, stderr 안내. 안내 줄은 `ledger_find.found_lines`이고 여기서도 import된다), `write_ci_workflow`(loop init 뒤 `merge_guard.ci_snippet`을 작업 트리 루트의 `merge_guard.CI_PATH`에 `O_EXCL`로 쓴다. 결과 `ci{status: written·exists·no_git, path}`. core가 code를 import하지 못해 CLI에 있다) | 쓰기: loop init의 `<worktree>/.github/workflows/inspan-validate.yml`(없을 때만). 그 밖은 Core가 쓴다 | `agent_adapter`, `agent_context`, `cli.common`, `git_read`(`repository_layout`, `GitError`), `ledger`, `merge_guard`(`ci_snippet`, `install_guard`, `CI_PATH`), `project`, `proposal_compiler`; lazy: `gui.server` | `cli.main`, `gui.server`(`found_lines`, `ledger_find`의 것) |
| [`cli/intake.py`](../src/inspan/cli/intake.py) | `ingest`, `interview`, `scan`: 프로젝트 밖 입력 작업 문서. `scan inventory`는 생성 문서 경로를 `<path>=generated` 규칙으로 사용자 `--role` 앞에 둔다 | `PARSERS`, `run`, `registered_artifact_paths`, `generated_role_rules` | 입력 파일, `--out`·`--suggest-out` 새 파일, 스캔한 폴더의 `.inspan`(읽기) | `artifact_model`(`generated_marker`), `cli.common`, `core.query`, `intake`, `model_store`, `project`, `scanner` | `cli.main` |
| [`cli/bulk.py`](../src/inspan/cli/bulk.py) | `bulk`: 카탈로그·분류·구역 색인과 장부 | `PARSERS`, `run`(장부 쓰기의 `--out` 실패에 새 판 파일 이름 힌트), `ledger_written`, `warn_forks`(장부를 쓰는 명령의 `LEDGER_NOT_NEWEST`·`LEDGER_FORKED` stderr 경고), `read_section_ids`(`--sections-file`), `replayed_batch`(`--from-ledger`), `STATUS_OMITS`, `SUMMARIZED`(`inflight`·`split`·`where`의 `--out` 요약) | 카탈로그·색인·장부 파일, `--sections-file`, `--with-ledger`·`merge`의 다른 장부, `--out`·`--brief-out`·`--text-out`·`--suggest-out` 새 파일 | `bulk_input`, `cli.common`, `ledger`, `source_report` | `cli.main` |
| [`cli/apply.py`](../src/inspan/cli/apply.py) | 변경 흐름: `compile`, `prepare`, `apply`, `change`, `approve`, `recover`, `rollback`·`delete`·`restore`의 prepared 요청. 승인 기록을 직접 구현한다 | `PARSERS`, `run`, `kept_record`(`change`이 중요 값에서 종료 4로 멈추면 `important_kept.record_stop`으로 유지 기록을 남기고 `importantKept` id와 `importantKeepArgv`를 싣는다. 저장소 오류는 `importantKeptError`), `approve_request`(repair·`humanTerminal` 요청은 TTY에서만. 중요 값 요청은 TTY 밖이면 `--non-interactive`와 사람의 말 `--reason`이 필요하고, `--by`에 `ai:` 이름은 거부), `person_words`, `person_approve_line`(대화에서 받은 사람의 동의를 기록하는 줄, 자리표시는 따옴표 없이 끝에), `ASK_PERSON`, `important_keys`(요청이 깨는 중요 값의 Node key), `important_said`·`important_text`(`change` 텍스트의 `IMPORTANT_CHANGE` 문장과 사람에게 대화로 묻는 안내. 결과에 `personArgv`, `nextSteps`는 사람 줄과 apply 줄), `confirm_interactively`, `describe_request`, `interactive`, `approval_at_terminal`(`apply --approve`), `ask_approver`, `git_user_name`, `run_change`(한 번에 하는 `change`), `already_applied`(같은 Proposal의 재시도: `status: already_applied`, 종료 0, 아무것도 쓰지 않음), `already_applied_text`, `with_recovery_ids`(`recovery_required` ApplyResult의 `txIds`), `change_files`, `change_text`, `changed_nodes`·`node_lines`(`change` 결과의 `nodes`: Node 연산별 tempId→key·제목, 텍스트는 20줄까지, `NODE_ACTIONS`, `NODE_LINES`), `linking_next`(managed 프로젝트에서 `change`·`apply` 적용 뒤의 연결 명령 `next`. AI 결정 모드면 `FINISH_AI_WORDS`를 붙이고, `ChainedLine.chain`은 테스트와 `--ran` 호출을 이은 한 줄(`finish.test_chain`)로 텍스트가 보인다), `observe_after`(`--observe`), `check_observe_reason`(`--reason`은 `--observe`와 함께, 적용 전에 검사), `no_observations`, `waiting_request`(`<앱>/design`과 바로 아래 폴더에서 그 ChangeSet의 적용 안 된 prepared 파일 찾기, 읽기만), `pending_approval`(그 파일이 있으면 `PendingApprovalError`. 요청의 `aiDecision.decidable`이면 `decideArgv`·`applyArgv`를, AI가 결정하지 않는 중요 값 요청이면 `personArgv`·`applyArgv`를 싣는다), `ai_decide_args`(`change --ai-decide`의 이름·이유·근거. 빠지면 전체 명령 틀을 담은 `INVALID_INPUT`. 첫 `change`에 주면 결정할 수 있는 요청을 그 호출에서 결정·적용하고, 승인이 필요 없었으면 노트로 말한다), `FIRST_CALL_NOTE`(AI 결정 모드의 종료 4 노트: 다음에는 첫 호출에 `--ai-decide`), `approval_blocked`(종료 4의 `blockedOn`·`aiDecidable`·`notDecidable`·`nextArgv`·`decideLine`), `ai_approve_argv`(`approve --ai` 줄, 자리표시 `AI_NAME`=`ai:<name>`, `AI_DECIDE_WORDS`), `refuse_rejected`(거부 기록이면 `APPROVAL_REJECTED`), `PREPARED_KINDS`, `CHANGE_APPROVAL`(종료 코드 4), `OBSERVE_INCOMPLETE`(종료 코드 5) | 승인 JSON(`apply --approve`), `change`의 `design/` 작업 파일(`.plan.json`·`.prepared.json`) | `apply_engine`, `artifact_observation`, `cli.common`, `core.query`(`ModelQuery`, `changed_nodes`), `drift`, `history`(`HistoryQuery`), `implementation_check`(`changes_code`), `model_store`, `node_trash`, `prepared_requests`(`decision_path`, `rejection_of`, `person_approve_argv`), lazy: `important_kept`(`record_stop`, `SESSION`, `person_line`), `project`, `proposal_compiler`, `request_summary`, `rollback`, `validate_proposal` | `cli.main`, `cli.check`·`cli.finish`(`pending_approval`, `decision_path`), `gui.approve`(`git_user_name`, `repairs_in`) |
| [`cli/check.py`](../src/inspan/cli/check.py) | `validate`, `repair`, `validate-proposal`, `quality`, `drift`, `implementation-check`(`--format json`은 받기만 한다: 출력은 늘 JSON), `open-items` | `PARSERS`, `run`, `summarize_unmapped`, `summarize_suggested`(`validate`의 suggested Edge 경고를 `info` 한 줄과 `suggestedEdges`로), `SUGGESTED`, `edited_warnings`(`validate`의 `edited_outside_core`·`deleted_outside_core` 경고), `deleted_warning`, `deleted_argv`(지운 파일의 `diff <chg> --entity --target`), `EDITED_WARNING`, `draft_files`(`implementation-check --file` 값을 앱 기준 경로로: 앱 폴더 기준, 없으면 현재 폴더 기준), `draft_place`(`proposalId`에 섞는 초안 파일의 앱 기준 경로), `new_draft`(이미 있는 `--suggest-out` 파일의 거부에 `DRAFT_EXISTS`를 붙인다: `implementation-check`와 `drift`), `read_baseline`(`open-items --baseline` 파일의 `{digest, itemKeys}`. 못 읽거나 `itemKeys`가 없으면 `BASELINE_UNREADABLE`), `open-items --summary`(`summary_report`·`summary_text`, `--details`와 함께면 `INVALID_INPUT`), `UNMAPPED`, `DRAFT_EXISTS`(그 거부 문구) | 읽기: `--baseline` 파일. 쓰기: `--out`·`--draft-out`·`--suggest-out` 새 파일 | `apply_engine`, `cli.common`, `core.query`, `design_quality`, `drift`, `cli.apply`(`pending_approval`: prepare만 된 ChangeSet은 `CHANGESET_PENDING_APPROVAL`), `history`(`HistoryError`: managed 프로젝트의 `implementation-check` `UNKNOWN_CHANGESET`에 원인을 덧붙인다), `implementation_check`, `ledger_sources`(`ledger_questions`), `model_repair`, `open_items`(`fold_report`, `summary_report`, `summary_text` 포함), `project`, `repair_proposal`, `repair_restore`, `scanner`, `validate`, `validate_proposal` | `cli.main`, `gui.overview`(`SUGGESTED`) |
| [`cli/finish.py`](../src/inspan/cli/finish.py) | `finish`: 커밋된 ChangeSet 하나의 코드를 테스트 실행 앞뒤 두 번의 호출로 잇는다. 첫 호출은 `implementation-check` 초안으로 그 ChangeSet을 위해 쓴 코드 파일을 등록·연결하고(`--bind PATH=KEY`, `--file`; 건드리지 않은 구현 레이어 Node는 `forNodes` 연결. conforming 관계는 같은 Node의 `deviates` binding을 제자리에서 바꾸고(`conforming_changes`, `replacedDeviates`), `--bind PATH=REL:KEY`로 이름 댄 `asset` 파일과 작업 커밋이 바꾸지 않은 미등록 코드 파일도 등록한다(뒤의 것은 발견한 파일 `source_explicit`이라 binding이 검토된다: `registeredUnchanged`). 범위 밖이고 구현 레이어 밖인 Node는 이 호출의 AI 결정이 `--reason`·`--evidence`로 그 파일이나 KEY를 이름 댈 때만(`names_binding`) 검토 binding으로 묶고 결정 기록에 그 목록을 남기며(`reviewed_evidence`), 아니면 `outside_refusal`이 실행할 `nextArgv`를 준다(AI 줄은 `--test-run`·기존 결정을 빼고 파일·KEY를 자리표시에 채운다. `first_call_words`). 이름이 바뀐 테스트(본문이 같거나, 같은 자리이거나, 본문이 비슷함)의 단위는 같은 Proposal에서 이름을 바꾼다: `rename_operations`, `unitRenames`. 본문도 바뀌었으면 승인 노트와 `decideArgv`의 이유 자리가 그것을 말하게 한다: `rename_decision`), 이 변경의 파일(바꾼 Node·연결한 Node의 파일, 테스트 코드, 바이트가 바뀐 영향 후보 파일)을 관찰하고, 바꾼 Node에 연결된 관찰 기록 없는 `condition` 파일은 첫 관찰만 baseline으로 남긴 뒤(`baselines`, 토큰 밖) 토큰(`design/finish-<chg8>.json`)을 쓴다. 제안 Edge 중 open-items가 AI 몫으로 두는 것(strict가 아닌 층, AI 결정 모드에서는 strict 층도)은 `deferredEdges`로만 보이고(정하는 것은 선택: `open_items.EDGES_OPTIONAL`, 막지 않음), `--confirm-edge`·`--reject-edge`(어느 호출에나)는 별도 Proposal로 낸다. AI 결정 모드에서 `--ai`·`--reason`·`--evidence`가 함께면 그 AI 결정으로 연결·Edge 요청을 승인해 그 호출에서 적용하고(`submit`의 `decide`, 결과의 `aiDecision`. 연결 요청의 결정은 손대지 않은 파일·바깥 커밋을 인정하지 않는다), 승인 대기면 `waitingOnPerson`에 두고 계속한다(AI가 결정할 수 있으면 그 항목의 `decideArgv`가 AI 결정을 더한 같은 호출: `same_call`). 앞선 멈춤 뒤 승인된 이 변경의 Edge 요청은 다음 호출이 플래그 없이도 적용한다(`approved_edges`). `--ran`에서 적용한 Edge는 실행 기록 전에 적용하고 같은 바이트로 다시 관찰된 토큰 관찰을 새 관찰로 옮긴다(`_decide_edges_after`). 바뀐 Node 아래 바이트가 그대로인 파일은 `--reason` 없이 관찰하지 않고 `unedited` 정보로 보이며(`split_unedited`, 실행할 테스트 코드는 `TEST_CODE_REASON`으로 관찰), 그런 파일과 `condition` 파일은 게이트 범위 밖이다(`finish_scope`의 quiet). 두 번째 호출(`--ran EXIT -- ARGV`)은 등록만 바뀐 토큰 관찰을 옮기고(`_carry`, `carried_note`: `artifact_observation.carry_observations`) 관찰한 파일이 그대로인지 보고 그 사이의 실행을 기록하고(`session_reported`, 테스트 코드가 없으면 `not_recorded`. `--failed-test NAME`은 `summary.failures`로), `--review`의 후보 파일을 그 이유로 관찰한 뒤 검토를 기록하고(`STALE_OBSERVATION`이면 `blocking` 파일만 기록 줄로 준다), 이 변경 범위의 게이트(`scopeGate`)와 `projectGate`·`elsewhere`, 확인 안 된 AI 결정의 보고 줄(`decisionsReport`), `done`이면 바뀐 파일의 규칙 검사 한 줄(`ruleCheck`), 남은 항목의 명령 줄(`next`·`nextArgv`)을 낸다. 테스트는 실행하지 않는다. 모든 쓰기는 `change`·`artifact-observation record`·`test-run record`·`impact-review record`와 같은 Core 경로를 지나고, 연결 승인이 필요하면 멈춘다(종료 코드 4). `fix`가 쓰는 공용 조각(`submit`, `bind_choices`, `conforming_changes`, `rename_operations`, `rename_lines`, `rename_output`, `rename_decision`, `test_next`, `next_argv`, `run_counts`, `output_after`, `scoped_gate`, `split_unedited`, `unedited_items`, `unedited_lines`)도 여기 있다 `--include-change`(첫 호출만)는 명시한 여러 변경의 입력을 고정해 실제 한 번의 실행을 공유한다. 사후 범위 추가나 입력 변경은 거부한다. | `PARSERS`, `add_finish`, `run`, `finish_text`, `first_call_words`, `names_binding`, `reviewed_evidence`, `REVIEWED_EVIDENCE`, `ELSEWHERE_QUIET`(텍스트 `elsewhere`에서 빼는 범주: 범위 밖 제안 Edge), `next_lines`(finish·fix 텍스트의 끝 줄: AI 결정 줄(`decideArgv`) 먼저, 사람의 `next`는 그 뒤. 줄에 `chain`이 있으면 그것), `test_chain`(첫 호출 뒤에 붙는 ` && { <테스트> > design/test.out 2>&1; inspan finish CHG --ran $? …; }`. `apply.linking_next`도 쓴다), `chain_stop`(멈춘 첫 호출의 텍스트 `decideArgv`(`ChainedArgv`)와 첫 호출을 다시 하는 `next` 줄(`Cmd.chain`)에 `test_chain`), `decision_words`(AI 결정 모드 `needs_binding`의 `next` 끝: 이 호출의 `--ai`·`--reason`·`--evidence`, 없으면 자리표시), `shown_file`·`read_shown`·`remember_shown`·`shown_ack`·`SHOWN_CODES`·`UNSHOWN_NOTE`(AI 결정 모드에서 멈춤·`unedited`로 보인 파일과 바깥 커밋을 `design/shown-<stem>.json`에 두고, 다음 호출의 `--ai`는 그 파일만 인정: 먼저 결정 없이 기록하고 거부된 파일 중 보인 것만 결정으로 다시 기록. 보이지 않은 파일은 멈춰 보인다. `fix`도 쓴다), `diff_partial`(이름 바꾸기의 `bodyDiff`가 잘렸거나 빔: `body: partial …` 줄과 노트), `submit`(연결·Edge Proposal을 `change`로: 같은 초안의 커밋 안 된 파일은 다시 쓰고, 그 승인 파일이 prepared 요청을 승인했으면 `apply --approval`과 같은 호출로 적용. `decide`가 있으면 `change --ai-decide`처럼 AI 결정으로 승인), `apply_decided`, `approved_requests`(이 stem의 커밋 안 된 Proposal 중 승인 파일이 요청을 승인한 것을 적용), `_uncommitted`, `_pending_proposal`(초안의 `operations`가 같고 ChangeSet이 커밋되지 않은 가장 최근 `design/<stem>-N.proposal.json`), `_decided`, `edge_draft`(proposalId는 연산 해시를 단다), `approved_edges`, `deferred_edges`, `edge_waiting`, `waiting_note`, `same_call`, `_decide_edges_after`, `EDGE_WORDS`, `EDGE_AI_WORDS`, `ai_decide_steps`(`fix`의 연결 Proposal이 종료 4이고 `aiDecidable`이면 `decideArgv`(`approve --ai … --out <이름>.approval.json`)와 `applyArgv`. `finish`의 연결 멈춤은 같은 호출 + `--ai … --reason … --evidence …`인 `decideArgv`와 `decideSameCall`), `rename_evidence`(AI가 결정한 연결 Proposal에 본문도 바뀐 이름 바꾸기를 Core 근거 한 쌍 `RENAME_EVIDENCE`로 더한다), `withheld_bind`·`WITHHELD_RENAMED`·`WITHHELD_RENAMED_PARTIAL`(`bodyDiff`가 잘렸거나 빔: `diff_partial`)·`WITHHELD_CHANGED`(첫 호출의 `--ai`가 AI가 보지 못한 연결 요청을 결정하지 않게 한다: 멈춘 적 없는 초안의 본문도 바뀐 이름 바꾸기, 앞선 멈춤 뒤 달라진 초안은 종료 4. `--bind`가 있는 호출의 `--ai`는 연결 Proposal이 없어도 연결의 결정이라 파일을 인정하지 않고, 바깥 커밋 멈춤의 AI 줄은 `--bind` 없이 낸다), `bind_words`·`first_call_line`(토큰 없는 `--ran`의 `INVALID_INPUT`이 `nextArgv`로 주는 첫 호출 줄: 최신 연결 Proposal의 `--bind`, 결정 전이면 AI 낱말), `approval_note`(종료 4 노트: 사람의 승인, 또는 AI 결정 모드의 두 줄), `ai_observation_next`(AI 결정 모드에서 바깥 커밋·설계만 바뀐 파일로 멈춘 첫 호출의 한 줄 `next`: 같은 호출 + `--ai … --reason … --evidence …`), `blocked_on`(finish·fix 결과의 `blockedOn`: `done`이 아닌 이유를 `BLOCKED_ON` 순서로(`decideArgv`가 있으면 `approval` 대신 `ai_decision`), `humanItems`), `BLOCKED_ON`, `Cmd`, `next_argv`, `scoped_gate`(`lag` 줄은 `open_items.lag_line`, 범위의 binding Node는 `scope_gate.lag_bound`), `finish_scope`, `conforming_changes`, `unedited_files`, `split_unedited`, `rename_operations`(`renamedTo`가 붙은 test 단위의 `replace /units/<i>/name`: 그 파일의 연결 연산에 더하거나 `basis: inferred` 연산 하나. `reason`에 이유), `rename_lines`(`unit renamed: … (이유)`, 본문이 바뀌었으면 그 아래 `body:` 줄로 `bodyDiff`), `rename_output`(`unitRenames` 항목), `renamed_summary`·`body_changed`·`rename_decision`(본문도 바뀐 이름 바꾸기: Proposal `summary`는 `RENAMED_CHANGED`, 종료 4면 노트 한 줄과 `decideArgv`의 이유 자리 `RENAME_DECIDE_WHY`), `RENAMED_SUMMARY`, `RENAMED_CHANGED`, `RENAME_DECIDE_WHY`, `TEST_CODE_REASON`, `edge_lines`(`deferredEdges` 텍스트: 개수 한 줄과 이 ChangeSet이 만든 Edge·`askWhenUnclear` Edge만), `owed_bind`·`FOLLOWS_LAYER`(`needs_binding`의 `next`가 코드가 빠진 Node마다 붙이는 `--bind` 자리표시: L5는 `follows:KEY`, 테스트가 빠진 명세는 `<test file>=KEY`. 같은 파일의 `--bind` 여럿은 `bind_choices`가 합친다), `changed_rule_check`(`done`인 finish·fix의 `ruleCheck`: `rules --check --changed` 한 줄 요약, 판정은 바꾸지 않음), `GATE`(루프 게이트 `MANAGED_GATE`의 범주: `code,implementation,coverage,tests,edits,lag,docs`), `TEST_OUT`, `EDGE_STATES`, `REVIEW_DISPOSITIONS`, `BIND_RELATIONS` | 읽기: `changes/*.json`과 저널(read gate), 앱 파일, `--output` 파일, 토큰, `design/shown-finish-<chg8>.json`. 쓰기: `design/` 아래 Proposal·토큰·`shown-finish-<chg8>.json`(`write_output_bytes`·`replace_output_bytes`), 관찰·테스트 실행·검토 기록(Core 함수가 쓴다), `change`를 거친 모델 변경 | `apply_engine`(`ApplyError`, `check_documents`), `approval`(`CONFORMING`), `artifact_observation`, `cli.apply`(`run_change`, `run`(결정된 연결 요청의 `apply --approval`), `CHANGE_APPROVAL`, `OBSERVE_INCOMPLETE`, `pending_approval`, `ai_approve_argv`, `decision_path`), `cli.check`(`draft_files`), `cli.common`, `cli.history`(lazy `review_actor`: `--review --actor`), `drift`, `git_read`, `history`, `impact_review`, `implementation_check`, `ledger`(`reverted_change_sets`), `ledger_sources`(`ledger_questions`: 게이트의 `questions` 요약 행), `model_store`, `open_items`, `scope_gate`, `project`, `test_runs`; lazy: `rule_check`(`check_rules`) | `cli.main`, `cli.fix` |
| [`cli/fix.py`](../src/inspan/cli/fix.py) | `fix`: 설계 ChangeSet 없이 코드만 고친 작업을 두 번의 호출로 잇는다. 첫 호출은 고친 파일(`--file`, 없으면 Git 변경 파일)마다 confirmed binding이 있으면 그 Node를 범위로 삼고, 없으면 `--bind`로 구현 레이어 Node에 잇는 `basis: authored`·`forNodes` Proposal을 `change --observe`로 내고(`--bind PATH=follows:KEY`는 그 Node의 `deviates` binding 자리를 바꾼다: `finish.conforming_changes`), HEAD 이후 이름이 바뀐 테스트의 단위는 같은 Proposal에서 이름을 바꾸고(`implementation_check.unit_renames`, `unitRenames`, 본문도 바뀌었으면 `finish.rename_decision`), 고친 파일과 그 Node의 테스트 코드를 관찰해 토큰(`design/fix-<id8>.json`)을 쓴다. 바뀐 설계 아래 바이트가 그대로인 파일은 `finish`처럼 `unedited` 정보로 남기고 게이트 밖에 둔다. 두 번째 호출은 등록만 바뀐 토큰 관찰을 옮긴 뒤(`artifact_observation.carry_observations`, `finish.carried_note`) 실행을 `changeSetId` 없이 기록하고(테스트 코드가 없으면 `not_recorded`) 고친 파일 범위의 게이트를 낸다(`done`이면 `finish.changed_rule_check`의 `ruleCheck` 한 줄). 결과의 `blockedOn`·`humanItems`는 `finish.blocked_on`이 만든다 범위 게이트가 `lag`로 실패하면 `notes`에 `LAG_NOTE`(`--why`는 지연을 지우지 않는다), `docs`로 실패하면 `DOCS_NOTE` | `PARSERS`, `add_fix`, `run`, `fix_text`, `LAG_NOTE`, `DOCS_NOTE` | 읽기: 모델(read gate), 앱 파일, Git 변경 목록, `--output`, 토큰, `design/shown-fix-<id>.json`. 쓰기: `design/` 아래 Proposal·토큰·`shown-fix-<id>.json`(AI 결정 모드에서 출력이 보인 파일, `finish.remember_shown`. `--ai`는 그 파일만 인정: `finish.shown_ack`), 관찰·테스트 실행 기록(Core 함수가 쓴다), `change`를 거친 Artifact 변경 | `apply_engine`, `artifact_observation`(`fix_scope`, `carry_observations`), `cli.apply`, `cli.check`, `cli.common`, `cli.finish`(`conforming_changes`, `rename_operations`, `rename_output`, `rename_decision` 등), `drift`, `git_read`, `implementation_check`(`changed_scope`, `unit_renames`), `model_store`, `project`, `scope_gate`, `test_runs` | `cli.main` |
| [`cli/history.py`](../src/inspan/cli/history.py) | `log`(`--ref`, 위치 인자 NODE는 `--node`와 같다), `trace`, `diff`(Node를 주면 `UNKNOWN_CHANGESET`이 `log --node`를 적는다), `export`, `impact-review`, `git`, `artifact-observation`, `test-run`, `change-review`(`accept --ai`), `decisions`(`ack`) | `PARSERS`, `run`, `run_important`(`important`: 중요 값과 이벤트, `--node`·`--unresolved`·`--format`. `important keep`: `--ai`·`--by`·세션의 유지 기록, `--value`, `--format text|json`(기본 text: 한두 줄 `keep_text`, JSON은 `--format json`일 때만)), `important_waiting_lines`(`decisions` 텍스트 맨 앞 블록), `logged_kept`(`log`의 `importantKept`. 읽지 못하면 `importantKeptError`), `observation_lag`(`artifact-observation record`의 `designLag`: 기록한 파일에 묶인 Node의 `design_lag.vanished`, `LAG_BUDGET_MS`, 실패하면 없음), `run_decisions`, `decisions_text`(`designKept`는 `design kept KEY: term — why` 줄, 중요 값을 바꾼 승인은 `important`와 `IMPORTANT_CHANGE:` 줄, 보고용 한 줄 `reportLine`), `run_export`(JSON Lines를 stdout에, `--out`이면 파일에 쓰고 stdout에는 커서 줄), `review_assessment`(`impact-review record` 플래그), `review_actor`(검토 행위자를 `ai_decisions.review_actor`로 맞춤. 못 맞추면 `--actor ai:<name>`을 말하는 `INVALID_INPUT`), `review_flags`, `unknown_history_target`, `node_given`(trace·diff에 준 Node) | `--out` 새 파일. log/trace/diff만 직접 `project_access(mode='read')`를 잡는다 | `artifact_observation`, `cli.common`, `core.query`, `git_integration`, `history`, `impact_review`, `model_store`, `open_items`, `project`, `test_runs`; lazy: `export`, `important_kept`, `design_lag` | `cli.main` |
| [`cli/query.py`](../src/inspan/cli/query.py) | 현재 모델 읽기: Node·Edge·View·Artifact·trash·설정·이웃·영향·코드 대상·규칙 범위와 규칙 검사(`rules --check`), 그리고 `schema`와 `content-schemas`·`types --builtin`(프로젝트 없이 번들 카탈로그)·`types --content`(작성용 한 번 읽기) | `PARSERS`, `run`, `model_read`, `builtin_read`, `BUILTIN_READS`, `content_arg`(`types --content [TYPE…]`: 없음·전부·이름 목록), `SEARCH_SUMMARY`(`search --summary`), `keyed_bindings`(`artifact`·`artifacts` binding의 `nodeKey`), `rule_checks`(`rules --check`, `--suggest-out` 초안), `page`·`compact`·`COMPACT_FIELDS`·`COMPACT_OMITS`·`COMPACT_BINDING`(`list`·`edges`·`views`·`artifacts`의 기본 출력: 정체·상태·한 줄 요약, `--details`는 전체 문서), `UNIT_FILES`(`artifacts --path`가 그 수 이하 파일이면 기본 출력에 `units` 문자열), `get_record`(`get`: Node, 또는 Edge·View·Artifact ID면 그 문서. ID 여럿이면 그 순서의 목록, `--brief`는 `BRIEF` 필드만, `--path POINTER`는 `selected_values`: `BRIEF` 필드와 `values{POINTER: 값}`·`missing`. `--as-update`는 `update_operation`: Node마다 `update_node` 연산(지금 값의 `replace`, 자리표시 `UPDATE_REASON`·`UPDATE_BASIS`, 늘 목록. `update_pointer`). 출력은 `compact_json`(문서마다 한 줄). 없는 `e_`·`v_`·`a_`·`chg_` ID는 맞는 명령을 적는다), `context_options`·`session_bundle`(NODE 없는 `context`: 세션 시작 묶음, 텍스트 또는 `--format json`, 텍스트만 더 줄이는 `--summary`), `CONTEXT_DEPTH`·`CONTEXT_MAX_CHARS`·`CONTEXT_UNBOUNDED`(`context NODE --details`), `effective_config`, `config_summary`(`config --summary`: `session_start.approval_summary`), `LISTINGS` | `restructure-context --out`·`rules --check --suggest-out` 새 파일 | `cli.common`, `code_targets`, `content_validation`, `core.query`, `erasure`, `important`(`resolve`), `implementation_check`, `model_store`, `project`, `proposal_compiler`, `restructuring`; lazy: `rule_scope`, `rule_check`(`check_rules`), `ai_decisions`(`effective_decider`), `session_start`(`session_start`, `session_start_text`, `approval_summary`), `ledger_sources`(`ledger_questions`) | `cli.main` |
| [`cli/loop_mode.py`](../src/inspan/cli/loop_mode.py) | `config loop-mode on\|off\|status`·`config ai-decides on\|off\|status`: `approval.deferReview`·`approval.decider`·`approval.aiScope`를 켜고 끄는 `update_config` 한 건을 준비해 터미널에서 사람의 승인(`yes <hash8>`)을 받고 적용(`_policy_change`). `ai-decides on --scope standard\|all`로 범위를 명시하고, 생략하면 저장된 범위를 유지한다. 터미널이 아니면 `NON_INTERACTIVE_APPROVAL` | `run_loop_mode`, `run_ai_decides`, `loop_status`, `WARNING`, `AI_WARNING` | 쓰기: `design/loop-mode[-N]`·`design/ai-decides[-N]`의 `.prepared.json`·`.approval.json`, Apply. 읽기: `config.json`, `change-reviews/` | `cli.apply`(`interactive`, `ask_approver`, `approve_request`), `apply_engine`, `approval`(`DEFER_MAX_OPEN`), `change_review`, `proposal_compiler`, `core.query` | `cli.query`(`config` 명령) |
| [`cli/render.py`](../src/inspan/cli/render.py) | `render`, `report`: 현재 JSON에서 Markdown·HTML 문서(`--compact`는 Markdown 전용). `render --doc PATH`(반복)·`--docs`는 생성 문서를 쓴다(`run_docs` → `generated_docs.write_generated_docs`. View ID·`--out`·`--format`·`--lang`·`--compact`와 함께면 `INVALID_INPUT`, loop 모드 person `--reason`은 `LOOP_REASON_REFUSED`, 종료 1은 `partial`·`refused`) | `PARSERS`, `run`, `run_docs` | `--out` 새 파일. `--doc`·`--docs`: 생성 문서 파일과 그 관찰(`generated_docs`가 쓴다) | `cli.common`, `file_fingerprint`, `project`, `core.query`(`artifact_path`), `report.renderer`, `report.text`, `view_renderer`; lazy: `generated_docs` | `cli.main` |
| [`core/project.py`](../src/inspan/core/project.py) | 프로젝트 탐색과 비침습 초기화. 없는 `--project` 경로는 `ValueError`(`INVALID_INPUT`), `.inspan` 없는 폴더는 `StoreError`, 둘 다 다음 할 일을 말한다. 빈 `.inspan`은 init이 대체 | `find_project`, `init_project`, `default_config`(init의 config, 깨진 config 복구의 시작 정책), `managed_next`(managed 프로젝트로 시작한 init 출력의 `next`. `guard ci` 안내는 `.git`이 있을 때만), `MANAGED_GATE`(루프 게이트, `--fail-on loop`: `code,implementation,coverage,tests,edits,lag,docs`. `finish`·`fix`의 게이트, init `next`·`change`의 `Next:`가 쓴다), `MERGE_GATE`(머지 게이트, `--fail-on merge`: 루프 게이트에 `questions,conflicts,deferred,rules`. `guard ci` 워크플로가 쓴다), `program_name`, `_check_store`, `_empty_store`(파일 없는 `.inspan`), `_resolve_explicit`, `add_gitignore_entries`, `gitignore_hint`, `MODEL_DIR`, `DEFAULT_APPROVAL_MODE`, `INPUT_LAYERS`, `INIT_PRESETS`, `GITIGNORE_ENTRIES` | 읽기: `config.json` 존재, 앱 `.gitignore`. 쓰기: init의 폴더 트리와 `config.json`(타입 카탈로그 전체의 content 연결 포함), `.inspan.lock`, staging 폴더, 프리셋(greenfield·lite)의 앱 `.gitignore`(끝에 빠진 줄만 추가) | `content_validation`(`new_project_bindings`), `core.resources`, `model_store`, `validate` | `cli.main`(`cli.main.main`의 `outside_worktree`, 명령 모듈의 `run`), `agent_adapter`, `apply_engine`(lazy `default_config`), `gui.server.make_server`, `claude_hook`, `ledger_core`(`MODEL_DIR`), `merge_guard`(`find_project`, `MERGE_GATE`), `open_items`(`MANAGED_GATE`, `MERGE_GATE`), `cli.finish`·`cli.apply`·`cli.check`(`MANAGED_GATE`), `validate_proposal`(lazy `MODEL_DIR`), `tests/fixtures/implementation-workflow/run.py`, `tests/evals/inspan_evals/build.py` |
| [`core/resources.py`](../src/inspan/core/resources.py) | 번들 리소스(schemas/agents/docs/adapters/gui) 위치 찾기와 번들 스키마 검증기(프로세스마다 한 번 만든다). import 때 date-time 검사기가 없으면 실패시킨다 | `resource_directory`, `schema_directory`, `bundled_validator`, `schema_messages`, `require_date_time_format`, `SCHEMA_VERSION` | wheel의 `inspan/<kind>` 또는 checkout 루트 폴더 존재 확인, 번들 스키마 | 없음 | `agent_adapter`, `apply_engine`, `artifact_observation`, `bulk_input`, `content_validation`, `core.query`, `design_quality`, `drift`, `erasure`, `git_integration`, `gui.server`, `gui.sessions`, `impact_review`, `gui.structure`, `intake`, `ledger_core`, `ledger_drift`, `ledger_records`, `model_repair`, `node_trash`, `project`, `proposal_compiler`, `repair_proposal`, `repair_restore`, `restructuring`, `rollback`, `scanner`, `test_runs`, `validate`, `validate_proposal`, `validation_report` |
| [`ai/claude_guard.py`](../src/inspan/ai/claude_guard.py) | Claude Code PreToolUse 가드. host AI가 기록할 수 없는 승인(`--approve`, 의사 터미널 감싸기, `approve` 밖의 `--non-interactive`, GUI 결정 경로·토큰)과 `.inspan/`·`*.approval.json` 쓰기(편집 도구, 셸 리디렉션·쓰기 명령·`sed -i`, `bash -c`·`eval` 안까지)는 `deny`, `approve --non-interactive`(사람 줄)와 `.inspan/`을 쓸 수 있는 git·인터프리터·`find` 명령, 읽을 수 없는 명령은 `ask`. 그 밖은 출력 없음. 표준 라이브러리만 import, 항상 종료 0, 실패하면 통과(fail open) | `run`, `decide`, `bash_decision`, `edit_decision`, `guard_output`, `_store_decision`, `_parts`, `_head` | 읽기: stdin hook JSON. 쓰기: 없음(stdout만) | 없음(표준 라이브러리) | `cli.entry.main`(import 전 `hook claude-pre-tool` → `run`), `cli.main.main`(같은 분기, 직접 호출용) |
| [`ai/agent_adapter.py`](../src/inspan/ai/agent_adapter.py) | 역할 지침 조회와 host AI 지침 파일에 관리 블록 설치, init 결과를 받는 선택 adapter 순차 연결(`both`: Codex 다음 Claude, 부분 실패 결과 보존), 선택한 Claude Code hook(PostToolUse 편집·Bash·SessionStart·UserPromptSubmit·PreToolUse 가드, `MANAGED_HOOKS`)과 권한 규칙(`PERMISSION_DENY`, `permissions.deny` 끝에 더하고 remove가 그것만 뺌) 병합. hook은 모두 있고 규칙이 빠진 설치도 `partial`. 편집 hook만 있는 설치와 이전 빌드 matcher(`EARLIER_HOOK_MATCHERS`: Bash 없는 PostToolUse)의 설치는 `partial`(`outdated`), install이 matcher를 그 자리에서 바꾼다. `install --hook`이 거부할 CLAUDE.md 블록(이전 빌드 본문 등)이 있으면 `partial`의 `reason`(`_instructions_first`)과 install 오류가 그 해결(`adapter upgrade claude`) 다음 `install --hook`을 적는다. 인식하는 이전 빌드 블록 본문(`EARLIER_BODY_HASHES`)도 `known` | `show_agent`, `instruction_sections`, `_section_view`(없는 구역 id는 `AGENT_SECTION_UNKNOWN`, 그 id를 단어로 다루는 구역 `SECTION_HINTS`개까지 `mentionedIn`), `adapter_status`, `install_adapter`, `install_init_adapters`(`INIT_ADAPTER_FAILED`, 초기화·완료 연결·원인·복구 명령), `upgrade_adapter`, `remove_adapter`, `hook_status`, `hook_entry`, `hook_entries`, `hook_command`, `_hook_events`, `_instructions_first`, `_earlier_group`, `MANAGED_HOOKS`, `EARLIER_HOOK_MATCHERS`, `EARLIER_BODY_HASHES`, `block_body`, `block_hash`, `_inspect`, `_find_block`, `_known_block`, `_managed_block`, `_without_block`, `_inspect_hook`, `_prepare_hook`, `_publish_hook`, `_names_hook_command`, `_prepare_hook_removal`, `_publish_hook_removal`, `_publish`, `_block`, `_target`, `_ordinary_path`, `_read_regular`, `_crlf`, `AgentError`, `ROLES`, `ADAPTERS`, `INIT_ADAPTERS`, `START`, `END`, `BLOCK_VERSION`, `TEMPLATE_START`, `TEMPLATE_END`, `SECTION_ANCHOR`, `HOOK_SETTINGS`, `HOOK_COMMAND`, `HOOK_MATCHER` | 읽기: 번들 `agents/*.md`, `adapters/common.md`, 앱 루트 지침 파일, `.claude/settings.json`. 쓰기: 개별 설치는 앱 루트 지침 파일 하나, init의 `both`는 Codex·Claude 순서. `--hook`이면 `.claude/settings.json`(lock 아래 mkstemp → fsync → `os.replace`, remove가 비운 파일은 삭제) | `core.resources`, `model_store`, `project` | `cli.main`(agent show, init --adapter, adapter install/status/upgrade/remove), `tests/evals/inspan_evals/build.py`(`install_adapter`) |
| [`ai/claude_hook.py`](../src/inspan/ai/claude_hook.py) | Claude Code hook. SessionStart(`session_start_feedback`): 모델이 하네스라는 안내와 `context --task` 명령. UserPromptSubmit(`prompt_feedback`): 프롬프트 글로 `ModelQuery.task_subgraph`(작은 예산 `PROMPT_*`)가 고른 Node를 `session_start.task_text` 줄로, 맞는 Node가 없으면 조용함. 둘 다 세션 폴더의 프로젝트에 lock 파일이 있을 때만 읽는다. PostToolUse: 편집된 파일 하나(Bash면 아래)의 단위 누락·새 후보·미등록 파일과 연결 Node 메모. managed 프로젝트에서는 그 파일 하나가 `managed.roots`의 코드인지만 보고(등록 폴더·Git 불필요) 미등록 파일에 초안 명령(`implementation-check <chg> --suggest-out <초안>`, 제출은 `inspan change <초안> --observe --wait 30`. `<chg>`는 구현 층 Node를 바꾼 최신 완료 ChangeSet이고, 그 밖의 완료 ChangeSet이 코드를 빚지고 있으면 고르지 않고 목록과 `--file` 명령 꼴을 낸다)을, binding 없는 등록 파일에 Proposal로 이으라고 알린다. 서브에이전트의 편집(입력의 `agent_id`)이면 managed 메모가 명령 없는 보고형이 되고, linked worktree나 세션의 것이 아닌 Git worktree의 파일이면 `.inspan` 사본임을 알리는 줄을 더한다. 그 파일을 다스리는 규칙 검사(`content.checks`)에서 이 편집이 HEAD 이후 들인 hit를 최대 5줄 더한다(Git이 없거나 HEAD에 없는 파일은 모든 hit. 캐시는 읽기만 한다). lock 파일이 없거나 저장소가 바쁘면 모델을 읽지 않고 managed 프로젝트의 코드 파일에 고정된 한 줄만 낸다. 설계 지연(`design_lag`, 읽기 잠금 밖, 잠금 안에서 저널 색인과 ChangeSet 기록만 읽은 `JournalTimes`, Git·파일 읽기를 묶는 예산 `POST_LAG_MS`·`SESSION_LAG_MS`·`PROMPT_LAG_MS`): PostToolUse는 `edit_vanished`로 이 편집이 live 코드에서 없앤 식별자와 그것을 적은 Node를 머리줄 바로 뒤에 한 줄씩(`Edit`·`MultiEdit`은 바꾼 글에 있던 용어만, `LAG_TERMS`·`LAG_NODES`), SessionStart는 예산 안에 `checked`로 끝날 때만 `Design lag:` 한 줄(Node마다 용어 `LAG_TERMS`개, 메모는 `MAX_CONTEXT`까지), UserPromptSubmit은 고른 Node의 지연과 `bound_code_changed`를 `task_text` 표식으로. 실패·예산 초과는 그 줄만 뺀다. Bash(`bash_feedback`): 모양이 읽기 전용인 명령(`read_only_command`: 쓰거나 다른 명령을 실행하는 옵션·`uniq`/`xxd`의 출력 피연산자·`git --output`은 쓰기, `env`는 떼고 그 뒤 명령을 봄, `#`는 단어 첫 글자일 때만 주석 `_without_comments`)은 조용하고, 그 밖에는 `bash_changed`가 Git status(HEAD 대비, `rev-parse`·status 각 `BASH_GIT_SECONDS`)의 파일 중 Inspan 앱 안(`_in_project`)이고 mtime·ctime이 `BASH_WINDOW`초 안인 것(지운 파일은 명령이 그 파일·폴더·glob을 들 때만 `_named`(세션 기준 운영체제 경로를 `/`로 바꾼 뒤 glob과 비교), 명령이 든 파일·코드 파일·최근 순, `BASH_FILES`개까지)을 골라 파일마다 편집 글 없는 편집과 같은 메모(`_file_lines`, 지운 파일은 지연 줄만, 지연 줄은 이 명령 탓으로 단정하지 않는 문구)를 낸다. 다음 파일은 `BASH_MS`의 남은 시간이 가장 느린 파일의 시간 이상일 때만 시작하고, 확인 못 한 파일 수는 다른 메모가 없어도 낸다. 상태 파일 없음. 프로세스는 `HOOK_DEADLINE`초 뒤 출력 없이 끝난다(`_watchdog`, stdout을 넘긴 호출에는 없음). 항상 종료 코드 0 | `run_hook`, `HOOK_FEEDBACK`, `session_start_feedback`, `prompt_feedback`, `run_post_edit`, `post_edit_feedback`, `_file_lines`(표지가 있는 등록 파일이면 Core가 쓰지 않은 바이트에만 `_generated_note` 한 줄: `generated_docs.written_by_core`), `_generated_note`, `_docs_summary`(SessionStart의 `Generated docs …` 줄과 손편집 목록, 렌더 없음), `DOCS_SHOWN`, `bash_feedback`, `bash_changed`, `read_only_command`, `_without_comments`, `_named`, `_in_project`, `_watchdog`, `clock`, `monotonic`, `edited_path`, `hook_output`, `no_node`(어느 Node를 위해 쓴 것도 아닌 파일의 안내), `HOOK_TOOLS`, `SESSION_FOLDER`(`CLAUDE_PROJECT_DIR`), `MANAGED_RULE`, `AGENT_TYPE`, `LAG_TERMS`, `LAG_NODES`, `POST_LAG_MS`, `SESSION_LAG_MS`, `PROMPT_LAG_MS`, `BASH_WINDOW`, `BASH_FILES`, `BASH_ENTRIES`, `BASH_GIT_SECONDS`, `BASH_MS`, `HOOK_DEADLINE` | 읽기: stdin hook JSON, 환경 변수 `CLAUDE_PROJECT_DIR`, 모델(`project_access` read, `index=False`: 트랜잭션 인덱스를 다시 쓰지 않음, 0.5초 대기. lock 파일이 없거나 바쁘면 `config.json`만), 앱 파일 하나, Git 파일 목록(폴더 하나)과 managed 메모의 worktree 확인(`rev-parse`, `ls-files`), 규칙 검사 hit의 HEAD blob(`ls-tree`, `cat-file`. 모두 읽기 잠금 밖), Bash 호출이면 `cwd` 저장소의 `git rev-parse`·`git status`와 바뀐 파일의 `lstat`, 그 폴더의 `.inspan` 탐색, managed 메모를 낼 때 ChangeSet 파일과 트랜잭션 인덱스(캐시를 쓰지 않음), 규칙 검사가 있으면 `cache/rule-checks.json`. 쓰기: 없음(stdout만) | `apply_engine`, `drift`(`code_role` 등), `file_fingerprint`, `git_read`(`GitError`, `git_read`, `repository_layout`), `implementation_check`, `model_store`, `project`, `rule_check`(`edit_hits`, `edit_lines`), `scanner`(`hidden_path`, `opened_folders`), `source_scan`, `unit_scan`, `core.query`(`task_subgraph`), `design_lag`(`vanished`, `edit_vanished`, `JournalTimes`, `bound_code_changed`, `CODE_WORD`), `artifact_model`(`generated_marker`), lazy `report.session_start`(`task_text`, `usual_lifecycle`), lazy `generated_docs`(`generated_artifacts`, `hand_edited`) | `cli.main.main`(파싱 전 `hook claude-post-edit`·`claude-session-start`·`claude-prompt` → `run_hook`, lazy) |
| [`ai/agent_context.py`](../src/inspan/ai/agent_context.py) | `inspan agent context <View>`. View가 고른 Node의 메타데이터·hash는 모두, 본문은 예산 안에서 준다 | `get_agent_context` | 읽기: 스냅샷 전체(read gate) | `core.query`, `model_store`, `validate`, `conflict_record`(`notice_entries`, `bounded`) | `cli.main` |
| [`intake/intake.py`](../src/inspan/intake/intake.py) | 모델 밖 작업 문서(input bundle, interview brief, handoff)를 순수 함수로 만든다 | `ingest_sources`, `start_interview`, `add_question`, `answer_question`, `record_source_reading`, `interview_handoff`, `IntakeError`, `MAX_BYTES`, `TEXT_SUFFIXES` | 읽기: 사용자 지정 원본 파일, `schemas/intake.schema.json`. 쓰기: 없음(cli가 `--out`) | `apply_engine`(`timestamp`), `core.resources`, `file_fingerprint`, `model_store` | `cli.main`(ingest, interview) |
| [`core/bulk_input.py`](../src/inspan/core/bulk_input.py) | 폴더 전체의 결정적 카탈로그와 사람 분류(설계/참고/제외), 제목 단위 구역 색인(고정 ID·본문 해시). 대량 입력 ①②단계 | `scan_folder`, `classify_by_rules`, `classify_files`, `replay_classification`, `catalog_status`, `glob_regex`, `parse_rule`, `split_markdown`, `cut_text`, `build_index`, `checked_index`, `list_sections`, `path_sections`, `section_text`, `descendants`, `section_key`, `is_text`, `nfc_path`, `shown_path`, `source_path`, `read_indexed_file`, `with_root`, `index_content_hash`, `from_scan`, `reindex_hint`, `whole_file_ids`, `section_label`, `attach_scan_facts`, `counted_section`, `whole_file_section_id`, `duplicate_files`, `section_copies`(같은 바이트의 파일과, `MIN_COPY_BYTES` 이상인 구역을 다른 파일의 앞선 구역과 짝짓는다), `MIN_COPY_BYTES`, `BulkInputError`, `CLASSIFICATIONS`, `MAX_FILES`, `MAX_FILE_BYTES`, `MAX_PATH`, `SECTION_NAMESPACE` | 읽기: 지정 폴더 아래 일반 파일, `schemas/bulk-input.schema.json`. 쓰기: 없음(cli가 `--out`) | `core.resources`, `file_fingerprint`, `model_store` | `cli.bulk`(lazy `with_root`), `cli.common`(`BulkInputError`, lazy `glob_regex`), `scanner`(lazy `attach_scan_facts`), `ledger_core`, `ledger_records`, `ledger_inflight`, `ledger_progress`, `ledger_sources`, `ledger_drift`, `gui.overview`(`section_label`, `section_text`, `whole_file_ids`), `gui.review`(`whole_file_ids`), `artifact_observation`(`glob_regex`), `rule_scope`(`glob_regex`, `BulkInputError`), `gui.source`(`whole_file_ids`), `validate_proposal`(lazy `checked_index`, `section_text`, `BulkInputError`) |
| [`intake/source_report.py`](../src/inspan/intake/source_report.py) | `source_map` 결과를 Markdown·HTML 문서로 그린다(en·ko). `bulk map --format`과 GUI `source-map` 보고서가 같이 쓴다 | `render_source_map`, `source_identity`, `TEXT`, `NOTES`, `LANGUAGES`, `FORMATS` | 읽기·쓰기 없음 | `model_store`(`document_hash`), `report.renderer`(`REPORT_STYLE`), `view_renderer`(`html_page`); lazy: `apply_engine`(`timestamp`) | `ledger_sources`(lazy), `cli.bulk`, `gui.overview`, `gui.export` |
| [`intake/ledger.py`](../src/inspan/intake/ledger.py) | 대량 입력의 묶음(구역 → Proposal)과 Node가 되지 않는 판단을 적는 장부, 묶음 지시서, 진척 계산, 원문 변경 추적(drift)과 색인 교체(rebase). 대량 입력 ③④⑤단계. 코드 없이 아래 `ledger_*` 모듈의 이름을 다시 내보내는 입구이고, GUI·테스트가 읽는 밑줄 이름(`_changes`, `_checked`, `_units`, `_app_path`, `_citing_changes` 등)은 별칭으로 둔다. 함수를 바꿔 끼우는 테스트는 그 함수를 정의한 모듈을 patch한다 | `ledger_init`, `reverted_change_sets`(롤백 장부: 되돌려진 ChangeSet 집합), `make_batch`, `split_batches`, `link_batch`, `proposal_questions`, `proposal_plan`, `inflight_batches`, `decide`, `decide_many`, `file_units`, `ledger_status`, `index_match`, `root_warning`, `project_root_warning`, `bulk_where`, `citation_targets`, `source_map`, `source_map_markdown`, `bulk_drift`, `rebase_ledger`, `find_ledger`(`inspan gui`·`bulk ledger latest`가 프로젝트의 마지막 장부와 그 색인을 찾는다), `ledger_places`, `chain_ledgers`, `ledger_family`, `fork_warnings`, `merge_ledgers`, `proposal_targets`, `places_stamp`, `LEDGER_PLACES`, `expected_change_set_id`, `DECISION_STATES`, `STATES`, `DEFAULT_MAX_CHARS` | 읽기: 색인이 가리키는 원본, `changes/*.json`(읽기 gate), 스냅샷(`bulk_where`·`source_map`이 `ModelQuery`로, read gate), `find_ledger`가 `<앱>/design/`·`<앱>/`·실행 폴더의 JSON(모두 아래 모듈이 읽는다). 쓰기: 없음(cli가 `--out`·`--brief-out`·`--suggest-out`) | `ledger_core`, `ledger_records`, `ledger_inflight`, `ledger_progress`, `ledger_sources`, `ledger_drift`, `ledger_find`, `ledger_fork` | `cli.bulk`(lazy `split_batches`, `inflight_batches`, `project_root_warning`), `cli.setup`(`find_ledger`), `gui.overview`, `gui.review`(`citation_targets`, `expected_change_set_id`, `LIVE_STATUSES`, 그리고 `_cited_section`·`_app_path`·`_artifacts_by_path`), `gui.source`(`source_map`, `STATES`, `expected_change_set_id`, `_artifacts_by_path`, `_app_path`, `nfc`), `gui.history`(`LIVE_STATUSES`), `open_items`(`reverted_change_sets`), `artifact_observation`(lazy, `reverted_change_sets`), `implementation_check`(lazy, `reverted_change_sets`), `cli.finish`(`reverted_change_sets`) |
| [`intake/ledger_core.py`](../src/inspan/intake/ledger_core.py) | 장부의 공통 바탕: 스키마 검사, 색인 일치 검사, 장부 개정, 프로젝트 ChangeSet 읽기와 Proposal별 반영 상태, 구역별 상태 | `checked_ledger`, `validate_part`, `nfc`, `store_path`, `recorded_store`, `counted_units`, `index_match`, `matching_units`, `root_warning`, `project_root_warning`, `next_revision`, `latest_decisions`, `batched_sections`, `common_folder`, `expected_change_set_id`, `project_records`, `project_changes`, `is_reverted`, `reverted_change_sets`, `change_state`, `linked_nodes`, `retired_applied`, `section_states`, `DECISION_STATES`, `STATES`, `LIVE_STATUSES`, `DEFAULT_MAX_CHARS`, `MAX_BATCH_CHARS` | 읽기: `schemas/bulk-input.schema.json`, 스냅샷(`project_records`, read gate). 쓰기: 없음 | `artifact_model`(`bound_node_ids`), `bulk_input`, `core.resources`, `model_store`, `project`, `proposal_compiler`(`new_id`) | `ledger`, `ledger_records`·`ledger_inflight`(`project_records`는 모듈 속성으로), `ledger_progress`, `ledger_sources`, `ledger_drift`, `ledger_find` |
| [`intake/ledger_records.py`](../src/inspan/intake/ledger_records.py) | 장부 개정을 만드는 쪽: 장부 시작, 판단(decide), 묶음과 묶음 지시서, 폴더 단위 나누기(split, 읽기 전용), Proposal 연결·해제, 철회 | `ledger_init`, `decide`, `decide_many`, `file_units`, `brief_parts`, `make_batch`, `split_batches`, `proposal_questions`, `proposal_plan`(계획 Node의 `sourceRefs` 포함), `proposal_targets`(초안이 잇는·고치는 Edge와 Artifact), `cited_sources`, `link_batch`, `withdraw_batch`, `PLAN_KEYS`, `MAX_RETIRED` | 읽기: 색인이 가리키는 원본, `changes/*.json`(read gate). 쓰기: 없음(cli가 `--out`·`--brief-out`) | `apply_engine`(`timestamp`), `bulk_input`, `core.resources`, `ledger_core`, `ledger_inflight`, `model_store`; lazy: `scanner`(`brief_facts`) | `ledger` |
| [`intake/ledger_inflight.py`](../src/inspan/intake/ledger_inflight.py) | 아직 적용되지 않은 묶음(`bulk inflight`, 지시서의 `inflight`): 연결된 초안이 만들 Node·Edge·Artifact, 겹치는 계획(`contested`), 같은 Node·Edge·Artifact를 고치는 묶음(`contestedUpdates`), 같은 구역을 인용하는 다른 묶음의 계획 Node(`sharedSources`), 이미 있는 Node(`alreadyCreated`) | `inflight_batches`(`ledger_path`가 있으면 갈래 경고), `inflight_notes`, `MAX_INFLIGHT_FILES` | 읽기: `changes/*.json`과 Node(스냅샷, read gate), `ledger_path`가 있으면 `ledger_fork`가 찾는 장부. 쓰기: 없음 | `bulk_input`(`MIN_COPY_BYTES`), `ledger_core`, `ledger_fork`, `model_store` | `ledger`, `ledger_records` |
| [`intake/ledger_progress.py`](../src/inspan/intake/ledger_progress.py) | 구역 단위 진척(`bulk status`): 상태 집계, 묶음별 상태, 경고, 원본 해시 점검 | `ledger_status`(`ledger_path`가 있으면 갈래 경고), `source_warnings` | 읽기: 색인이 가리키는 원본(해시만), `changes/*.json`(read gate), `ledger_path`가 있으면 `ledger_fork`가 찾는 장부. 쓰기: 없음 | `bulk_input`, `file_fingerprint`, `ledger_core`, `ledger_fork`, `model_store` | `ledger` |
| [`intake/ledger_sources.py`](../src/inspan/intake/ledger_sources.py) | 원문과 모델의 대응: `bulk where`(참조 하나), `bulk map`(`source_map`, 모든 구역), `sourceRefs` 인용 풀이 | `bulk_where`, `citation_targets`, `source_map`(질문 행에 `state`), `source_map_markdown`, `cited_sections`, `cited_section`, `citing_changes`, `app_path`, `artifacts_by_path`, `question_state`(질문 상태 규칙 한 곳: `open`·`stale`·`carried`·`withdrawn`), `open_questions`(대응표 없이 장부 질문 행, 취소 제외·정렬), `questions_from_map`(대응표에서 같은 행), `ledger_questions`(open-items의 `questions` 입력: 장부를 고르고 읽는다. 장부 파일·폴더 목록이면 각각 읽어 합친다), `merge_questions`(여러 장부의 행을 batch·질문 ID로 한 행씩, revision이 가장 높은 장부의 것. 더 새 장부가 질문 없이 가진 batch의 질문은 `superseded`) | 읽기: `changes/*.json`, 스냅샷(`ModelQuery`, read gate), 장부·색인 JSON. 쓰기: 없음 | `bulk_input`, `core.query`(`ModelQuery`, `NotFoundError`, `BrokenRecordError`, `term_score`, `text_terms`), `ledger_core`, `model_store`; lazy: `source_report`, `ledger_find`(`resolve_ledger`, `read_resolved`, `ledgers_in`, `not_chosen`, `absolute`) | `ledger`, `cli.check`·`cli.finish`(`ledger_questions`), `gui.api`(`questions_from_map`, `source_map`) |
| [`intake/ledger_drift.py`](../src/inspan/intake/ledger_drift.py) | 대량 입력 ⑤단계: 원문 변경 추적(`bulk drift`, 갱신 Proposal 초안)과 새 색인으로 장부 옮기기(`bulk rebase`) | `bulk_drift`, `rebase_ledger` | 읽기: 색인이 가리키는 원본, `changes/*.json`(read gate). 쓰기: 없음(cli가 `--out`·`--suggest-out`) | `bulk_input`, `core.resources`, `file_fingerprint`, `ledger_core`, `model_store` | `ledger` |
| [`intake/ledger_find.py`](../src/inspan/intake/ledger_find.py) | `inspan gui`가 `--ledger` 없이, `bulk ledger latest`가 프로젝트의 마지막 장부와 그 색인을 찾는다(`bulk merge`가 흡수한 `mergedHashes`의 판은 마지막이 아니다). 실행 중 새 판은 `places_stamp`가 바뀌었을 때 다시 찾는다. `open-items --ledger`의 폴더에서 마지막 판들을, 장부 하나에 맞는 색인을 장부 근처에서 찾는다 | `find_ledger`, `ledger_places`(찾는 폴더와 후보 파일: `<앱>/design/`과 그 아래 `FIND_DEPTH`단계·`FIND_FOLDERS`개, 넘으면 `truncated`), `places_stamp`(후보 파일의 이름·mtime·크기, 내용은 읽지 않음), `resolve_ledger`(`open-items`: 준 쌍, `--ledger`만 주면 `find_index`, 아니면 `find_ledger`. 고르지 못하면 `reason`·`message`), `find_index`·`index_folders`(장부 폴더, 옆 폴더, `ledger_places` 순서로 `indexHash`, 없으면 `indexContentHash`가 맞는 색인), `ledgers_in`(폴더와 바로 아래 폴더의 마지막 판들), `absolute`, `read_resolved`(두 문서를 읽고 검사), `not_chosen`, `found_lines`(고른 장부나 못 고른 까닭을 말하는 줄: `inspan gui`의 stderr, open-items의 `message`. open-items는 마지막 판이 여럿이면 `--ledger`를 판마다 적는다), `NOT_CHOSEN`, `LEDGER_PLACES`, `FIND_FILES`, `FIND_BYTES`, `FIND_DEPTH`, `FIND_FOLDERS`, `WORKING_NAMES` | 읽기: `<앱>/design/`과 그 아래·`<앱>/`·실행 폴더의 JSON(`places_stamp`는 stat만), `--ledger`의 폴더와 바로 아래 폴더, 장부의 옆 폴더. 쓰기: 없음 | `bulk_input`(`checked_index`, `index_content_hash`), `ledger_core`(`store_path`, `checked_ledger`), `model_store` | `ledger`(`cli.bulk`의 `ledger latest`), `ledger_fork`(`FIND_FILES`, `FIND_BYTES`), `gui.server`(`places_stamp`, `find_ledger`, `found_lines`), `cli.setup`(`found_lines`), `ledger_sources`(lazy), `gui.api`(`not_chosen`, `NOT_CHOSEN`) |
| [`intake/ledger_fork.py`](../src/inspan/intake/ledger_fork.py) | 같은 장부에서 갈라진 판 찾기(`ledger_not_newest`·`ledger_forked` 경고)와 합치기(`bulk merge`, `bulk inflight --with-ledger`). `previousHash`와 `mergedHashes`로 이어진 판을 장부 폴더와 그 하위·상위 폴더, `<앱>/design/`·`<앱>/`에서 찾는다(장부 스키마를 통과한 파일만). `inflight --with-ledger`는 `lenient`로 충돌을 거부 대신 `conflicts`에 적는다 | `fork_places`, `chain_ledgers`, `ledger_family`, `fork_warnings`, `merge_ledgers`, `MAX_SIBLING_FOLDERS`, `MAX_MERGED` | 읽기: 그 폴더들의 JSON(`FIND_FILES`·`FIND_BYTES` 한도, `"ledger"`가 든 파일만 해석), `changes/*.json`(read gate). 쓰기: 없음(cli가 `--out`) | `ledger_core`, `ledger_find`(`FIND_FILES`, `FIND_BYTES`), `model_store` | `ledger`, `ledger_inflight`, `ledger_progress`, `cli.bulk` |
| [`code/scanner.py`](../src/inspan/code/scanner.py) | 기존 앱 폴더의 인벤토리: 파일 역할(관례 → Git → 규칙), 얕은 사실(manifest·unit·import·heading·config), 대량 입력 호환 색인(설정 파일은 선택, 묶을 수 없는 파일은 `unindexed`), Artifact 등록 초안(이미 등록된 경로 제외), Proposal의 `scan:` 근거 검사, 감싸는 Git 저장소가 무시하는 폴더·안쪽 저장소와 건너뛴 하네스 폴더(`.claude` 등, 단일 파일이면 파일 규칙)의 경고(`--role` 규칙 제시). 파일 ID 접미사는 원본 파일이 먼저 | `scan_inventory`, `harness_hint`, `harness_skipped`, `HARNESS_FOLDERS`, `MAX_HARNESS_WARNINGS`, `inventory_status`, `inventory_index`, `artifact_suggestion`, `check_scan_refs`, `fact_label`, `brief_facts`, `conventional_role`, `hidden_path`, `hidden_folder`, `opened_folders`, `parse_role_rule`, `checked_inventory`, `ROLES`, `THIRD_PARTY_FOLDERS`, `GENERATED_FOLDERS`, `MIGRATION_FOLDERS`·`in_migration_folder`(설계 지연 corpus만 쓴다), `DEFAULT_MAX_FILES`, `MAX_SECTION_CHARS` | 읽기: 앱 폴더 아래 일반 파일, import 해석용 tsconfig/jsconfig(최대 1 MB, 숨김 폴더 포함), `git ls-files`, `schemas/scan-inventory.schema.json`. 쓰기: 없음(cli가 `--out`·`--suggest-out`) | `bulk_input`, `core.resources`, `file_fingerprint`, `git_read`, `model_store`, `source_scan` | `cli.intake`(scan), `cli.check`(validate-proposal `check_scan_refs`), `drift`(`conventional_role`, `hidden_path`, `opened_folders`), `implementation_check`(`hidden_path`, `hidden_folder`, `opened_folders`, `THIRD_PARTY_FOLDERS`, `GENERATED_FOLDERS`), `claude_hook`(`hidden_path`, `opened_folders`), `ledger_records`(lazy `brief_facts`), `design_lag`(`THIRD_PARTY_FOLDERS`, `in_migration_folder`) |

#### 저장소 기반

| 파일 | 역할 | 주요 함수·클래스 | 읽고 쓰는 것 | import | 쓰이는 곳 |
| --- | --- | --- | --- | --- | --- |
| [`core/model_store.py`](../src/inspan/core/model_store.py) | 저장소 프리미티브. 경로 안전성, OS 잠금 gate, 복구 장벽, 원자적 쓰기, 정규 JSON·해시, 저널 인덱스 | `project_access`(`index=False`: 복구 장벽만 보고 파생 인덱스를 다시 쓰지 않음, host hook용), `project_lock`, `set_default_wait`, `read_snapshot`, `read_documents`(저장소 폴더 하나: 폴더 경로는 `safe_path`로 한 번, 파일은 자기 symlink만 확인. `read_snapshot`과 이력의 `changes/` 읽기가 쓴다), `snapshot_hash`, `atomic_write`, `write_file`, `read_optional`, `safe_path`, `ensure_directory`, `sync_directory`, `encode_json`, `decode_json`, `document_hash`, `byte_hash`, `manifest_checksum`, `time_order`(저널과 기록 이력의 순서: 시각, 같으면 ID), `transaction_index`, `refresh_transaction_index`, `pending_transactions`, `inspect_pending`, `recorded_changes`(현재 모델을 읽는 쪽이 쓰는 ChangeSet 파일 목록, 모양이 아닌 파일은 건너뜀), `StoreError`, `StoreBusyError`, `RecoveryRequiredError`(`transaction_ids`·`erasure_ids`: 복구 장벽이 찾은 미완료 저널) | 읽기: 스냅샷 대상 전체, `transactions/tx_*/manifest.json` 헤더, `cache/transactions-index.json`. 쓰기: `.inspan.lock`, `cache/transactions-index.json`, `write_file`로 호출자 대신 임의 관리 경로 | lazy: `erasure` | 거의 모든 모듈 |
| [`core/file_fingerprint.py`](../src/inspan/core/file_fingerprint.py) | 앱 파일 하나를 안전하게 읽어 sha256·크기 계산. 경로 규칙, 구성요소별 `lstat`(링크 거부, 일반 파일만), `O_NOFOLLOW`·`O_NONBLOCK` 열기, 연 시점 크기까지만 읽기, `max_bytes` | `fingerprint_file`, `read_application_file`, `read_source_file`, `relative_file_path`, `FingerprintError` | 읽기: 앱 파일(읽기 전용) | 없음 | `artifact_model`, `artifact_observation`, `bulk_input`, `scanner`, `unit_scan`, `implementation_check`, `claude_hook`, `impact_review`, `rule_scope`, `intake`, `ledger_progress`, `ledger_drift`, `cli.main`, `core.query`(lazy, `artifact_path`), `proposal_compiler`(basis `authored`의 파일 확인) |

#### 질의·검증

| 파일 | 역할 | 주요 함수·클래스 | 읽고 쓰는 것 | import | 쓰이는 곳 |
| --- | --- | --- | --- | --- | --- |
| [`core/query.py`](../src/inspan/core/query.py) | 읽기 전용·결정적 조회 API. `reserved_annotations`는 `content-schemas`의 `reservedAnnotations`(`x-conflicts`, `x-important`, `x-notInCode`). 한 번 읽은 스냅샷 위에서 모든 조회를 한다 | `ModelQuery`(`from_snapshot`, `broken`, `detached`, `annotations`, `incomplete`, `reference_slots`, `get_node`, `get_edge`, `get_types`(`content=True`: `types_content`, type 이름이나 그 목록이면 그 type들만), `get_config`, `get_content_schemas`, `get_trash`, `get_view`, `get_views`, `list_nodes`, `get_artifact`, `get_artifacts`, `get_code_targets`, `search_nodes`(`scored`: 점수와 일치 필드), `get_edges`, `get_node_references`, `impact`, `related`, `context`(`fit`: 필수 관계 정보가 예산을 넘으면 예산을 올리고 `maxCharsRaised`), `node_id`(Node key → ID), `task_seeds`(작업 글의 용어를 IDF로 가중해 제목·본문 점수, 글에 적힌 key 가점, deprecated 제외), `task_subgraph`(`context --task`: 시작 Node와 확인된 이웃, 내용 예산, Edge·열린 충돌·생략 목록)), `task_terms`(한국어 조사·어미를 뗀 줄기를 낱말 옆에), `NotFoundError`, `BrokenRecordError`, `InputFileError`, `bundled_schema`, `text_terms`, `term_score`, `types_content`(`types --content`: 규칙별 한 줄 모양·`contentExamples`·Edge type·충돌 항목·type별 한 줄), `CONTENT_EXAMPLES`·`content_examples`(자주 틀리는 content 필드의 유효한 예시: `core.business-rule` parameters. `content-schemas --type`·`--node`의 `examples`), `MODELING_SCHEMAS`, `LAYERS`, `NODE_KEY`, `load`(패키지·Core 문서, 번들 스키마 포함), `load_input`·`read_input`(사용자가 지정한 입력 파일, 없으면 `InputFileError`), `artifact_path`, `matching` | 읽기: 스냅샷(read gate), 번들 스키마(`bundled_schema`), 입력 문서(`load_input`·`read_input`). 쓰기 없음 | `content_validation`, `content_shape`, `conflict_record`(`notice_entries`, `bounded`, `reserved_annotation`, `ENTRY_SCHEMA`, `FIELD`), `important`(`reserved_annotation`: `reservedAnnotations`의 `x-important`), `core.resources`, `model_store`, `validate`; lazy: `file_fingerprint`(`artifact_path`) | `cli.main`, `agent_context`, `apply_engine`, `design_overview`, `design_quality`, `gui.api`, `gui.server`(`NotFoundError`), `gui.overview`(`load`, `read_input`), `gui.review`(`NotFoundError`, `InputFileError`), `gui.sessions`(`NotFoundError`), `gui.focus`(`LAYERS`), `gui.reach`(`LAYERS`), `gui.lens`(`LAYERS`), `impact`, `ledger_sources`(bulk where), `repair_proposal`, `rule_scope`(`artifact_path`), `request_summary`(lazy), `gui.approve`·`gui.history`(`NotFoundError`), `gui.find`·`gui.source`·`gui.structure`(`LAYERS`, `NotFoundError`), `node_trash`, `proposal_compiler`, `report.renderer`, `restructuring`, `view_renderer`, `code_targets`·`erasure`(import 없음, `apply_engine.check_model`이 돌려준 `ModelQuery` 경유) |
| [`core/validate.py`](../src/inspan/core/validate.py) | 현재 모델의 구조 검증. 스키마 → 중복 → content → 참조 무결성 → 순환 경고. Core가 무시하는 config `approval.important`는 권고 경고(`IMPORTANT_SETTING_IGNORED`). ChangeSet 파일은 읽지 않는다(`HistoryQuery`가 검사). 모델 레코드를 읽을 수 있는 것·깨진 것·끊긴 Edge로 나눈다 | `validate_documents`, `check_snapshot`, `partition_snapshot`, `ModelPartition`, `invalid_model_message`, `DUPLICATE_PATH_ERROR`(중복 Artifact path 오류의 접두어), `repair_blockers`, `repair_incomplete_message`, `repair_files`(제안하는 repair 파일 이름, `design/repair-<hash>`), `naming_repairs`·`printing_in`·`printed_design_path`(그 파일을 출력한 곳에서 실행되는 `<앱>/design/` 경로로 적는다), `compact_broken`, `validate_project`, `changeset_issues`(ChangeSet 한 문서의 스키마 밖 규칙, `proposal_compiler.validate_entity`가 쓴다), `repair_operation_issues`, `max_node_bytes`, `load_json` | 읽기: 스냅샷(`changes/` 제외), 번들 스키마. 쓰기 없음 | `artifact_model`, `content_validation`, `conflict_record`, `important`(`setting_warning`), `core.resources`, `graph_traversal`, `model_store`; lazy: `model_repair`(`check_repairs`) | `cli.main`(validate), `gui.api`, `gui.overview`(`check_snapshot`), `proposal_compiler`, `apply_engine`, `agent_context`, `design_quality`, `view_renderer`, `project`, `core.query`(`partition_snapshot`, `compact_broken`, `compact_detached`), `validate_proposal`(`partition_snapshot`), `design_overview`, `gui.steps`(`compact_broken`), `merge_guard`, `model_repair`, `repair_proposal`, `repair_restore`(`naming_repairs`) |
| [`core/content_validation.py`](../src/inspan/core/content_validation.py) | (layer, type)별 내장 content 스키마 정책과 Node content 검사, 새 프로젝트의 연결 | `ContentValidator`(`validate`: `x-important`가 있는 Node는 `important.check_important`로 검사, `before`를 주면 쓰기가 더하거나 고친 항목의 값까지, `describe`, `evidence`, `policy`, `contract`, `binding`, `declares`), `ContentValidationError`, `VALIDATOR_VERSION`, `STATE_CHECK`, `CHECKS`(추가 검사 ID/version → 검사 함수), `new_project_bindings`, `NEW_PROJECT_SCHEMAS`, `NEW_PROJECT_LAYER_SCHEMAS`, `NEW_PROJECT_FALLBACK` | 읽기: `config.schema.json`, `content-registry.json`, content 스키마 6종(프로세스마다 한 번, `_bundle`. 번들의 유효성은 `test_content_validation`이 검사한다), `type-catalog.json`(`new_project_bindings`) | `core.resources`, `model_store`, `important` | `validate`, `core.query`, `proposal_compiler`, `validate_proposal`, `apply_engine`, `erasure`, `impact_review`, `design_overview`, `cli.main`(`ContentValidator`), `project`(`new_project_bindings`), `model_repair`, `repair_proposal` |
| [`core/content_shape.py`](../src/inspan/core/content_shape.py) | JSON Schema를 한 줄 모양으로 줄이는 순수 함수(`types --content`의 보기, 검증 계약 아님). 담지 못한 키워드는 `omitted`로 돌려준다 | `content_shape`, `ANNOTATION_PATTERN` | 없음 | 없음 | `core.query`(`types_content`) |
| [`core/graph_traversal.py`](../src/inspan/core/graph_traversal.py) | 비재귀 그래프 순회. 확정 의존 인접 리스트와 back edge 순환 탐지 | `confirmed_dependencies`, `cycle_trails` | 없음 | 없음 | `validate`, `proposal_compiler`, `design_overview`, `gui.sessions`(`confirmed_dependencies`) |
| [`core/node_lifecycle.py`](../src/inspan/core/node_lifecycle.py) | lifecycle 전이 표와 내용 수정 시 draft 복귀 | `TRANSITIONS`, `check_transition`, `transition_node`, `revise_node`, `LifecycleError` | 없음 | `model_store` | `apply_engine`, `proposal_compiler`, `validate_proposal`, `repair_proposal`(`revise_node`) |
| [`core/view_model.py`](../src/inspan/core/view_model.py) | View 참조 위치(`sections[*].nodeIds[*]`)의 단일 정의 | `referenced_nodes`, `proposal_view_references`, `resolve_view_references`, `resolve_view_patches` | 없음 | 없음 | `apply_engine`, `proposal_compiler`, `validate_proposal` |
| [`core/artifact_model.py`](../src/inspan/core/artifact_model.py) | Artifact 레지스트리 불변식과 Proposal 참조 슬롯, 같은 파일을 등록한 Artifact의 병합 | `check_artifacts`, `generated_marker`·`generated_marker_issue`(생성 문서 표지: `{viewId, lang, format, frontmatter}`, `None`, `'invalid'`와 까닭), `GENERATED_PREFIX`, `GENERATED_MARKER`, `GENERATED_FORMATS`, `RULES_FOLDER`, `shared_paths`(같은 path의 Artifact들), `merge_artifacts`·`merge_losses`(binding·unit 합집합과 합쳐지지 않는 필드), `resolve_units`, `resolve_artifact`, `proposal_artifact_references`, `binding_key`, `referenced_nodes`, `artifact_policy_nodes`(Artifact 연산이 승인 정책에 넣는 Node: binding만 바꾸는 수정은 더하거나 바꾸거나 지운 binding의 Node만, 그 밖은 전후 binding의 Node 모두), `unnamed_test_units`(test 단위 `name`을 뺀 Artifact: 이름 바꾸기만 다른 두 판을 같게 본다), `binding_semantic_findings`(binding 모순: 규칙 아닌 Node의 판단, implements+deviates, dead 파일의 연결), `is_rule_node`, `RULE_TYPES`, `JUDGED`, `EXTRA_RELATIONS` | 없음 | `file_fingerprint` | `proposal_compiler`, `validate`, `validate_proposal`, `apply_engine`(`artifact_policy_nodes`, `merge_artifacts`), `model_repair`·`repair_restore`(`merge_artifacts`), `impact_review`, `artifact_observation`, `code_targets`(`EXTRA_RELATIONS`), `rule_scope`(`JUDGED`), `gui.lens`(`JUDGED`), `ledger_core`(`bound_node_ids`), `approval`·`claude_hook`·`implementation_check`·`cli.intake`(`generated_marker`), `generated_docs` |
| [`report/design_quality.py`](../src/inspan/report/design_quality.py) | 조언용 품질 보고(규칙 11종). 구조 오류가 있으면 `not_checked`(사유와 깨진 레코드 수) | `inspect_quality`, `quality_documents`, `not_checked_reason`, `type_catalog`, `broad_relations`, `RULE_SET_VERSION`, `BROAD_FILE_NODES`, `BROAD_NODE_FILES` | 읽기: 스냅샷, `type-catalog.json` | `core.query`, `core.resources`, `model_store`, `validate` | `cli.main`(quality), `gui.api`, `design_overview`, `report.renderer`(`broad_relations`, `BROAD_NODE_FILES`) |
| [`core/impact.py`](../src/inspan/core/impact.py) | `inspan impact`와 같은 JSON을 내는 독립 진입점(`python -m`, `.inspan` 디렉터리 인수). 테스트가 함수로 쓴다 | `impact`, `main` | 읽기: 스냅샷 | `core.query` | `python -m inspan.core.impact`, `tests/test_compiler_graph.py`, `tests/test_contracts.py` |

#### 변경 파이프라인

| 파일 | 역할 | 주요 함수·클래스 | 읽고 쓰는 것 | import | 쓰이는 곳 |
| --- | --- | --- | --- | --- | --- |
| [`core/validate_proposal.py`](../src/inspan/core/validate_proposal.py) | Proposal 사전 검사(스키마, 중복, blocking 질문, `tmp:` 참조, revision, 최종 content, repair Proposal은 repair 연산 검사, 쓰는 `x-notInCode`는 compile과 같은 `not_in_code.write_errors`). 컴파일하지 않는다 | `check_proposal`, `validate_proposal`, `placeholder_errors`·`is_placeholder`·`PLACEHOLDER`(연산 `reason`·Proposal `summary`가 출력된 자리표시 `<…>` 하나면 오류. `ai_decisions`도 쓴다), `inventory_root_warnings`, `binding_semantic_warnings`(쓰는 Artifact의 새 binding 모순과 suggested로 남는 Edge, compile도 같음), `proposal_checks`(결과의 `checks`), `summary_warnings`(`summary` 없음·300자 초과·title 반복 경고, compile도 같음), `verbatim_warnings`(`--index` 구역 원문 복사 경고. `VERBATIM_EXEMPT_KEYS`(`examples`, `parameters`, `appliesTo`, `checks`)는 제외), `scope_unverified`, `broken_record_errors`, `REPLACE_ACTIONS`, `_schema_errors`, `_content_errors`, `read` | 읽기: `config.json`, `model/*`, `trash/nodes`(read gate, 직접 glob), `proposal.schema.json`, `--index`면 인용한 구역의 원본 파일(`section_text`) | `artifact_model`, `content_validation`, `core.resources`, `model_store`, `node_lifecycle`, `schema_messages`(`describe`), `validate`(`partition_snapshot`), `view_model`; lazy: `bulk_input`(`--index` 구역 읽기), `proposal_compiler`, `project`(`MODEL_DIR`), `repair_proposal`(`plan_replace`, `managed_field_errors`) | `proposal_compiler`(`summary_warnings`), `cli.main`(validate-proposal; lazy `inventory_root_warnings`, `verbatim_warnings`), `repair_proposal`(repair 연산 이름, `scope_unverified`) |
| [`core/schema_messages.py`](../src/inspan/core/schema_messages.py) | JSON 스키마 오류를 읽을 수 있는 한 줄로 바꾼다: 규칙을 말로 한계와 함께 적고, 틀린 값은 짧게 줄인다. jsonschema 메시지의 첫 낱말은 그대로 둔다 | `describe`, `short`, `pattern_words` | 없음 | 없음 | `validate_proposal`, `proposal_compiler`(lazy) |
| [`core/proposal_compiler.py`](../src/inspan/core/proposal_compiler.py) | Proposal → 미적용 ChangeSet. ID·Key 발급, 엔티티별 제한 JSON Patch, 최종 그래프 검사, 영향 후보 계산. 쓰는 `x-notInCode`는 `check_not_in_code`(`not_in_code.write_errors`, why 중복은 Proposal 전체에서)가 검사한다 | `compile_proposal`, `generated_doc_errors`(이 Proposal이 쓰는 Artifact의 표지가 `invalid`이거나 최종 모델에 없는 View: `GENERATED_DOC_INVALID`), `CompileError`(선택 `detail`: `changeSetId`), `proposal_hash`(ChangeSet `proposalHash`), `copy_external_refs`(Proposal `externalRefs` → ChangeSet), `applied_record`(Proposal 검사 맨 앞: `ALREADY_APPLIED`·`PROPOSAL_ID_REUSED`·옛 기록의 `COMPILE_ERROR`), `applied_facts`(`change`의 `already_applied`: 커밋 트랜잭션, `appliedAt`, `reverted`), `APPLIED_STATUSES`, `json_patch`, `edge_patch`, `view_patch`, `config_patch`, `artifact_patch`, `changed_patch_paths`, `validate_entity`, `scope_errors`(`content.appliesTo`의 `/content/appliesTo/<i>` 오류와, 값이 바뀐 `content.checks`의 `/content/checks/<i>/<key>` 오류), `check_scope`, `cycle_path`, `cycle_error`, `compute_impacts`, `suggested_candidates`, `suggested_only_warning`, `unconfirm_inferred`, `downgrade_warning`(inferred Artifact 연산이 binding을 내렸다는 compile 경고), `restructured_nodes`(split·merge 계획의 source·target Node: confirmed binding의 이동은 내리지 않는다), `check_authored`(basis `authored`의 파일·범위 검사, `forNodes`의 `FIX_NODE_INVALID`·`FIX_FILE_UNWRITTEN`, 구현 레이어 밖 Node는 범위 없이 경고 `fix_node_reviewed`), `unbound_authored_warning`(binding 없는 authored `create_artifact`의 compile 경고 `authored_without_binding`), `check_ai_decisions`(Proposal `aiDecisions`와 충돌 해결의 대조. decider `ai`에서는 해결하는 모든 충돌에 `ai:` `decidedBy`와 그 항목), `source_refs`, `new_id`, `unit_id`, `key_for`, `edge_key`, `digest`, `main` | 읽기: 스냅샷, 저널 인덱스, 스키마, basis `authored`인 연산의 앱 파일(있는지), `forChangeSet`의 `changes/*`·커밋 저널. 쓰기 없음 | `artifact_model`, `content_validation`, `core.query`, `core.resources`, `file_fingerprint`, `graph_traversal`, `impact_paths`, `model_store`, `node_lifecycle`, `node_trash`, `restructuring`, `validate`, `validate_proposal`(`scope_unverified`, `summary_warnings` 포함), `view_model`; lazy: `schema_messages`(`describe`), `change_review`(`reverted_ids`), `artifact_observation`(`authored_scope`, `change_set_targets`, `OTHER_CHECKOUT`), `repair_proposal`(`plan_replace`), `rule_scope`(`FIELD`, `applies_to_errors`), `rule_checks`(`checks_errors`) | `cli.main`(compile), `apply_engine`(패치·영향 함수 재사용), `node_trash`, `validate_proposal`, `history`, `erasure`, `gui.review`(`cycle_path`, `cycle_edges`), `gui.sessions`(`compile_proposal`, `CompileError`, `cycle_path`, `cycle_edges`), `repair_proposal`, `repair_restore`, `ledger_core`(`new_id`) |
| [`core/approval.py`](../src/inspan/core/approval.py) | 결정적 승인 요구 계산(레이어 모드, Balanced 사유, 명시 위험, 작업별 추가 승인, 사후 검토 `deferral`. `destructive: block`은 `destructive_change`·`weakens_rule`을 막는다) | `RULE_TYPES`(`weakens_rule`의 L1 규칙 유형), `WEAKENS_RULE_TEXT`, `approval_requirement`(`authored_scopes`: Apply가 다시 계산한 authored 범위, `risk_operations`: 위험별 연산 ID → `requiredBy`의 `operationIds`, `open_deferred`: Apply가 준 열린 사후 검토 수), `deferral`, `DEFER_BLOCKS`, `DEFER_MAX_OPEN`, `artifact_review`(authored 범위 안이면 confirmed binding 추가, suggested 확정, `deviates` → `follows`·`implements` 교체는 추가 작업. test 단위 이름 바꾸기는 단위 변경이 아니다. 생성 문서 표지를 주고 바꾸고 지우면 새 레코드도 `artifact_change`이고 why가 경로와 View를 적는다), `CONFORMING`, `classify_operations`, `weakens_approval`, `terminal_settings`(약해진 승인 설정 `approval.decider`·`approval.aiScope`·`approval.deferReview`·`approval.policy`: `humanTerminal`과 모든 모드의 `required`, requiredBy `human_terminal`), `IMPORTANT_CHANGE`·`IMPORTANT_CHANGE_TEXT`(위험 `important_change`: 모든 모드의 `required`, requiredBy `important_change`, `importantChanges`, `DEFER_BLOCKS`·`NOT_DECIDABLE`에 듦: standard에서는 AI 결정 불가, all은 명시적 AI 승인 가능. `approval_requirement`의 `important`는 Apply가 준 깨진 항목), `ai_decision`, `NOT_DECIDABLE`, `turns_ai_decider`, `weakens_deferral`, `OPERATION_TYPES`, `DEFAULT_EXPLICIT_RISKS`, `RANK` | 없음(받은 dict만) | `artifact_model`(`generated_marker`) | `apply_engine`, `erasure`, `open_items`(`RANK`), `change_review`, `cli.loop_mode`, `cli.fix`(`CONFORMING`) |
| [`core/apply_engine.py`](../src/inspan/core/apply_engine.py) | 유일한 일반 쓰기 엔진. prepare, 승인 판정, 잠금 아래 재계산, write-ahead 저널, 적용, 복구 | `prepare_apply`, `_prepare`, `rebuild_request`, `request_holds`, `apply_changeset`, `_apply_changeset`, `approval_for`, `important_approval_refusal`(중요 값 요청의 사람 승인: `PERSON_VIA`, `non_interactive`면 `reason`, `ai:` 이름 거부, `ai_decision`은 `AI_NOT_DECIDABLE`), `IMPORTANT_PERSON_PATH`, `PERSON_VIA`, `recover_transaction`, `recover_pending`(ID 없는 `recover`: 하나면 그것을 복구, 없으면 `nothing_to_recover`, 여럿이면 `RECOVERY_CONFLICT`, 완전 삭제 없이 읽지 못하는 트랜잭션 저널은 `RECOVERY_REQUIRED`), `_recover`, `_restore`, `check_model`, `check_documents`, `validate_contract`, `validation_memo`(한 prepare/apply·대기 요청 조회 안에서 같은 문서 바이트·스키마와 같은 스냅샷의 검증을 한 번만 수행하는 context manager. 호출 사이에는 결과를 보관하지 않는다), `load_manifest`, `save_manifest`, `manifest_path`, `result_for`, `request_hash`, `entity_paths`, `removes_design_content`(confirmed `verifies` 수가 줄어드는 Artifact 변경 포함), `migrates_content_policy`, `pack`, `unpack`, `snapshot_value`, `opaque_marker`, `repair_operations`, `check_repair_operation`, `check_merge`(중복 Artifact path 병합의 재계산), `repair_journal`, `repair_reference`, `repair_revision`, `readable_document`, `dropped_edits`, `timestamp`, `ApplyError`(`RECOVERY_CONFLICT`은 `transaction_ids`·`erasure_ids`), `SUPPORTED`, `main` | 읽기: 스냅샷, 저널, 인덱스, 스키마. 쓰기: `transactions/tx_*/manifest.json`, `model/*`, `trash/nodes`, `config.json`, `changes/*`, `validations/*`, `cache/*` | `approval`, `artifact_model`(`artifact_policy_nodes`: Artifact 연산이 승인 정책에 넣는 Node, `merge_artifacts`, `merge_losses`), `conflict_record`(`hides_open_conflict`), `important`(`broken_important`, `important_records`, `warning_text`: 연산마다 `_Effects.important_change`가 위험 `important_change`와 `importantChanges`·요청 경고 `IMPORTANT_CHANGE`를 만든다), `content_validation`, `core.query`, `core.resources`, `impact_paths`(`ANNOTATION_PREFIX` 포함), `model_repair`, `model_store`, `node_lifecycle`, `node_trash`, `proposal_compiler`, `validate`, `validation_report`, `view_model`; lazy: `erasure`, `history`, `project`(`default_config`), `restructuring`, `rollback`, `artifact_observation`(`authored_scope`, `change_set_targets`) | `cli.main`, `rollback`, `repair_restore`, `node_trash`, `history`, `erasure`, `impact_review`, `artifact_observation`, `code_targets`, `design_overview`, `drift`, `git_integration`, `gui.export`, `gui.pending`(`request_holds`), `prepared_requests`(`validation_memo`, `rebuild_request`, `entity_paths`, `validate_contract`, `ApplyError`), `gui.sessions`(`prepare_apply`, `describe_stale`, `request_holds`), `implementation_check`, `intake`, `report.renderer`, `test_runs`, `open_items`(`check_model`), `model_repair`·`repair_proposal`(repair 판정 함수), `rule_scope`·`claude_hook`(`check_documents`), `gui.api`(`ApplyError`), `gui.approve`(`apply_changeset`), `record_order`·`ledger_records`·`source_report`(`timestamp`) |
| [`core/impact_paths.py`](../src/inspan/core/impact_paths.py) | 영향 경로 hop 표 읽기·쓰기: 후보 경로 closure, 전체 Edge 합집합, hop 확인, 저장 규칙. 영향 설명(prepared 요청의 `impactAnalysis`) | `ImpactAnalysis`(`relation_change`: 전파 버전이 없는 Edge 변경은 `non_propagating_relation`, 모델에 있는 관계의 확정만은 `confirmation_only`로 시드 없이 source만 후보(`direct`)), `annotation_path`, `annotation_only_operation`(`x-*` 키만 고친 Node update: 구현 의무 없음), `propagates`, `confirmation_only`(suggested·rejected → confirmed, endpoint·유형 그대로), `edge_ids`, `all_edge_ids`, `route_hops`, `check_hops`, `set_impacts`, `sorted_hops`, `hop_index`, `mentions` | 없음 | 없음 | `proposal_compiler`, `apply_engine`, `history`, `impact_review`, `implementation_check`, `erasure` |
| [`core/validation_report.py`](../src/inspan/core/validation_report.py) | Apply 검증 보고 작성: 쓴 live Node 행(Config 연산이면 전체)과 전체 live Node의 계약별 개수 | `build_report`, `written_node_ids` | 없음(호출자가 준 최종 모델·updates) | `core.resources`, `model_store` | `apply_engine` |
| [`core/history.py`](../src/inspan/core/history.py) | 읽기 전용 이력(log/trace/diff)과 완료 스냅샷 | `HistoryQuery`(`list_changes`(`ref`: `externalRefs` 필터), `trace`, `diff`(셋 다 `summary`), `committed_snapshot`, `verify`, `has_change_set`, `committed_changes`(`committedAt`: 커밋 저널의 마이크로초 `createdAt`), `committed_request`, `node_sides`(완료 저널이 쓴 Node의 전후: 중요 값 이력)), `committed_evidence`, `field_changes`, `_field_changes`, `summarize_operations`, `HistoryError` | 읽기: `changes/*`, 인덱스, manifest, `validations/*`(있는지) | `apply_engine`, `impact_paths`, `model_store`, `proposal_compiler`; lazy: `restructuring` | `cli.main`(log/trace/diff, `cli.check`의 `HistoryError`), `export`(`HistoryError`), `rollback`, `apply_engine`(lazy, repair), `impact_review`, `erasure`, `git_integration`, `test_runs`, `implementation_check`, `design_overview`, `view_renderer`, `gui.api`, `open_items`(`committed_changes`), `repair_proposal`(`field_changes`), `gui.find`·`gui.source`(`HistoryError`) |
| [`core/export.py`](../src/inspan/core/export.py) | 검색 색인·RAG용 JSON Lines(`inspan export`). 완료 transaction과 완료된 영구 소거의 저널 순서(`time_order`), 커서, `--since` 뒤에 쓰인 레코드의 현재 상태, 삭제 tombstone, erase 줄. 과거 스냅샷은 내지 않는다 | `export_events`, `encode_lines`, `entity_kinds`, `ENTITIES`, `FOLDERS`, `_journal`, `_deleted`(삭제한 저널의 before에서 id와 `trashId`) | 읽기(읽기 gate): 스냅샷(`model/*`, `erasures/nodes/*`), 저널 인덱스, 삭제를 쓴 manifest, `erasures/events/*`. 쓰기 없음(인덱스 캐시 갱신은 `transaction_index`) | `apply_engine`(`load_manifest`, `snapshot_value`), `erasure`(`get_erasure_status`), `history`(`HistoryError`), `model_store` | `cli.history`(lazy) |
| [`core/change_review.py`](../src/inspan/core/change_review.py) | 사후 검토 큐: 승인 없이 적용된 ChangeSet(`approval.status: deferred`)의 상태(`open`·`accepted`·`reverted`)를 이력·수락 기록·`reverts`에서 계산하고, 사람의 수락을 추가 기록한다. rollback 가능 여부(나중 committed ChangeSet이 같은 레코드를 썼는지) | `deferred_queue`, `record_change_review`, `open_deferred`(Apply의 열린 수), `review_state`, `review_records`, `settings` | 쓰기: `change-reviews/<chg>/crv_*.json`. 읽기: `changes/`, 저널(`HistoryQuery`), `config.json` | `history`, `model_store`, `approval`(`DEFER_MAX_OPEN`) | `apply_engine`(lazy), `history`, `open_items`, `cli.apply`, `cli.history`(`change-review`), `cli.loop_mode`, `cli.finish`, `gui.deferred`, `gui.pending` |
| [`core/ai_decisions.py`](../src/inspan/core/ai_decisions.py) | AI 결정 모드: Core가 신뢰한 decider와 standard/all 범위(config.json 바이트가 저널 머리와 같을 때만 AI 권한 인정), AI 이름·이유·근거 검사, 저장된 기록에서 다시 계산하는 결정 피드(승인·충돌·질문·사후 검토·영향 검토·관찰의 AI 결정. Core가 커밋·기록한 순서, decider `ai`에서의 `non_interactive` 승인 포함)와 사람의 확인 기록(decider `ai`에서는 터미널 확인만) 읽지 않은 기록의 `notification_summary`와 `notification_priority`는 주의·일반 통지를 구분하며 원본 피드와 사람의 확인을 바꾸지 않는다. | `effective_decider`, `effective_ai_scope`, `project_ai_scope`, `configured_decider`, `project_decider`, `is_actor`, `normalize_actor`(AI 플래그의 이름: `ai:<이름>`은 그대로, 이름만 주면 `ai:`를 붙이고 그 밖은 `ValueError`), `check_actor`(`normalize_actor`), `review_actor`(영향 검토 행위자: decider `ai`에서 에이전트나 `ai:` 이름을 맞추고, `ai:` 이름은 kind가 없으면 `agent`), `evidence_items`, `decision_text`(둘 다 출력된 자리표시 `<…>` 그대로인 값을 `refuse_placeholder`로 거부), `refuse_placeholder`, `decision_feed`(결과에 `importantKept`: 미해결 유지 기록 수와 값마다 사람이 고를 것. 확인 기록으로 줄지 않는다. 기록을 읽지 못하면 `error`), `feed_from`(`_erasure_entries`: 되돌릴 수 없는 all 범위 AI 소거 승인, `_audit_entries`: all 범위 AI 감사, `_observation_entries`: `designChange.aiDecision`이 있는 관찰 기록을 kind `observation`으로, 파일의 최신 기록이면 `standing`, 아니면 `superseded`. 바깥 커밋을 인정한 기록은 묶인 Node 중 `x-important`가 있는 것을 `importantNodeIds`로(`_important_node_ids`). `_change_entries`: 커밋한 요청이 `importantChanges`를 가진 승인은 `important: true`와 그 목록을 붙인다. AI 결정으로 승인한 ChangeSet이 `x-notInCode` 항목을 더하면 `designKept[{nodeId, key, term, why}]`(`kept_entries`: 저널의 Node 전후(`history.node_sides`)를 비교해 전에 없던 항목만). `_review_entries`: decider `ai`에서 바깥 커밋을 인정한 영향 검토는 행위자와 상관없이 `outsideCommits`와 함께), `kept_entries`, `unacknowledged`, `report_line`(확인할 AI 결정 수와 `decisions ack` 명령을 한 줄로: 피드·open-items·context의 `reportLine`. config `ai.decisionsReport: false`면 없음. 그 값은 저널된 config(`journaled_config`, effective_decider와 같은 기준)일 때만 따르고 손으로 고친 config.json은 무시), `report_enabled`, `journaled_config`, `latest_ack`, `record_ack`, `decider_status`, `rollback_argv`, `KINDS`, `DECIDABLE` | 쓰기: `decision-acks/dack_*.json`. 읽기: `config.json`, 저널(`model_repair.journaled_file`), `changes/`, `change-reviews/`, `reviews/`, `artifact-observations/`, `important-kept/` | `apply_engine`(`ApplyError`, `timestamp`; lazy `check_documents`), `model_store`, `core.resources`; lazy: `model_repair`(`journaled_file`), `change_review`, `history`, `impact_review`(`review_chain`), `approval`, `artifact_observation`(`observation_records`), `important_kept`(`kept_records`, `waiting_values`), `not_in_code`(`FIELD`) | lazy: `apply_engine`, `proposal_compiler`, `change_review`, `artifact_observation`(`ai_decides`), `open_items`, `cli.apply`, `cli.common`, `cli.history`, `cli.loop_mode`, `cli.query`(`config --summary`: `effective_decider`), `session_start`(`configured_decider`) |
| [`core/rollback.py`](../src/inspan/core/rollback.py) | 완료 ChangeSet 전체를 되돌리는 보정 ChangeSet을 결정적으로 만든다 | `prepare_rollback`, `rollback_operations`, `validate_rollback` | 읽기: 스냅샷, 이력(HistoryQuery). 쓰기 없음 | `apply_engine`, `core.resources`, `history`, `model_store` | `cli.main`(rollback), `apply_engine._prepare`(lazy) |
| [`core/model_repair.py`](../src/inspan/core/model_repair.py) | 깨진 Node·Edge·View 파일과 깨진 Artifact·휴지통 항목·`config.json`의 저널 상태와 복구 경로(1: 저널 복원, 2: Proposal, 저널 key 충돌의 rekey, 중복 Artifact path의 병합) 판정. [config 복구](apply-engine.md#config-복구) | `check_repairs`(유효한 손 편집은 `edited`에 따로), `outside_edits`(Core 밖에서 고친 유효한 모델 파일과 저널 머리가 쓴 뒤 Core 밖에서 지운 파일(`state: deleted`): `validate`의 `edited_outside_core`·`deleted_outside_core`, open-items `edits`), `EDITED`, `DELETED`, `EDIT_FOLDERS`, `repair_records`, `repair_target`, `config_entry`, `needs_repair`, `rekeyable`, `mergeable`, `restorable`, `creation`, `path_clashes`·`path_entries`(같은 파일을 등록한 Artifact), `merge_argv`·`merge_command`(그 병합 명령), `record_command`, `combined_commands`, `restore_argv`, `record_key`, `prepared_file`, `draft_argv`, `journal_head`, `journal_writes`(`JournalWrites`, 생성 시각 `created`), `SCOPE`, `HINTS`, `DRAFT_FILE`, `NOT_REKEYABLE`, `DUPLICATE_PATH`, `NOT_MERGEABLE` | 읽기: 스냅샷, 인덱스 `createdAt`·`files`. manifest는 decode하지 않는다. 쓰기 없음 | `artifact_model`, `core.resources`, `model_store`, `validate`; lazy: `apply_engine`(`repair_journal`, `dropped_edits` 등), `content_validation` | `cli.main`(repair --check), `apply_engine`(repair 연산), `repair_restore`, `repair_proposal`, `gui.api`(복구 명령); lazy: `merge_guard`, `validate` |
| [`core/repair_restore.py`](../src/inspan/core/repair_restore.py) | `inspan repair <target>…`·`--all`: 저널 버전 복원(복구 경로 1)과 rekey, 중복 Artifact path 병합 repair ChangeSet을 만들어 prepare한다 | `prepare_restore`, `select_records`, `rekey_operation`, `merge_operation`, `rekey_keys`, `draft_command`, `RepairTargetError`, `MERGED_ROUTE`(중복 Artifact path가 있을 때 저널 경로를 부르는 말) | 읽기: 스냅샷, 인덱스, 이력(HistoryQuery). write gate만 잡고 쓰지 않는다 | `apply_engine`, `artifact_model`, `core.resources`, `model_repair`, `model_store`, `node_trash`, `proposal_compiler`, `validate` | `cli.main`(repair), `repair_proposal` |
| [`core/repair_proposal.py`](../src/inspan/core/repair_proposal.py) | 경로 2: `replace_*`·`rekey_node` Proposal 검사·연산 생성(compile·validate-proposal 공용), `inspan repair --draft-out` 초안 | `plan_replace`, `draft_repair_proposal`, `draft_next`, `managed_field_errors`, `replace_operations`, `excerpt`, `MANAGED` | 읽기: 스냅샷, 인덱스, 이력. 인덱스를 저장하지 않는 읽기 가능(`write=False`). 쓰기 없음 | `apply_engine`, `content_validation`, `core.query`, `core.resources`, `model_repair`, `model_store`, `node_lifecycle`, `node_trash`, `proposal_compiler`, `repair_restore`, `validate`, `validate_proposal`; lazy: `history`(`field_changes`) | `cli.main`(repair --draft-out); lazy: `proposal_compiler`, `validate_proposal` |
| [`core/restructuring.py`](../src/inspan/core/restructuring.py) | 분할·병합 배정 계획 검증과 문맥 조회 | `get_restructuring_context`, `resolve_restructuring`, `validate_restructuring`, `restructuring_node_ids`, `redact_restructuring`, `edge_expectations`, `RestructuringError` | 읽기: 모델(ModelQuery), `restructuring.schema.json` | `core.query`, `core.resources`, `model_store` | `proposal_compiler`, `apply_engine`(lazy), `cli.main`(restructure-context), `erasure`, `history`(lazy) |
| [`core/node_trash.py`](../src/inspan/core/node_trash.py) | 휴지통 삭제·복원 계획 편의 API와 쌍 연산 검증, 은퇴 ID·Key 예약 | `prepare_node_deletion`(참조가 남으면 `REFERENCES_REMAIN`), `prepare_node_restore`, `_prepare_node_operation`, `_refuse_references`, `validate_trash_operations`, `reserved_node_ids`, `reserved_node_keys`(key와 `keyAliases`), `node_keys`, `restored_node` | 읽기: 스냅샷, 인덱스, 일부 manifest. 쓰기 없음 | `core.resources`, `model_store`; lazy: `apply_engine`, `core.query`, `erasure`, `proposal_compiler` | `cli.main`(delete/restore), `proposal_compiler`, `apply_engine`, `repair_restore`, `repair_proposal` |
| [`core/prepared_requests.py`](../src/inspan/core/prepared_requests.py) | `<앱>/design`에 남아 아무도 적용하지 않은 prepared 요청과 준비 파일의 결정 자리. 결정 자리는 `NAME.prepared.json`이면 `NAME.approval.json`, 그 밖은 공유 `approval.json`이고, 거부 기록은 apply·change·GUI의 적용을 모두 막는다. `waiting_requests`는 호출자의 읽기 gate 안에서 `design/`과 바로 아래 폴더(링크·점 폴더 제외, 이름 4,000개)의 준비 파일을 최신부터(파일 32MiB, 적용 안 된 파일 100개까지) 읽어 이 프로젝트의 `prepared_apply`이고 prepare 뒤 그대로이며 ChangeSet이 이력에 없고 거부되지 않은 것을 `state`(`approval_required`·`approved`·`not_applied`, 지금 모델에서 다시 만들어지지 않으면 `stale`(`staleReason`, 옆 Proposal `proposal`), 그 효과가 이미 모델에 있다고 결정적으로 알 수 있으면 `superseded`)와 `importantChanges`와 함께 돌려준다. `person_approve_argv`는 중요 값을 깨는 요청에 사람이 대화에서 동의한 것을 그 이름과 말로 기록하는 `approve --non-interactive` 줄이다 | `waiting_requests`, `superseded`, `proposal_of`, `person_approve_argv`, `decision_path`, `decision_record`, `own_decision_place`, `rejection_of`, `SCAN_NAMES`, `READ_FILES`, `FILE_BYTES`, `DECISION_BYTES`, `STATES`, `STALE_CHARS`, `SUPERSEDED_KEYS`, `PERSON_NAME`, `PERSON_WORDS` | 읽기: `<앱>/design`의 준비 파일과 옆 결정 파일·Proposal 파일 유무, 스냅샷. 쓰기 없음 | `apply_engine`(`rebuild_request`, `entity_paths`, `validate_contract`, `validation_memo`, `ApplyError`), `model_store`(`decode_json`, `document_hash`, `StoreError`); lazy: `proposal_compiler`(엔티티별 patch 함수) | `cli.apply`, `gui.pending`, `open_items`(`pending`) |
| [`core/erasure.py`](../src/inspan/core/erasure.py) | 영구 삭제의 전진 전용 엔진. 정제, 관련 기록 삭제, tombstone, 원문 없는 영수증 | `prepare_erasure`, `apply_erasure`, `recover_erasure`(`RECOVERY_CONFLICT`은 미완료 저널 ID를 담는다), `get_erasure_status`, `erasure_events`(읽기 전용 소거 이벤트, AI 결정 피드), `pending_erasures`, `erased_review_scopes`, `_build`, `_check_replaced`, `_resume`, `_redact_change`, `_redact_manifest`, `_redact_report`, `_review_updates`, `_observation_updates`, `_scope_snapshot`, `_load_event`, `_save_event` | 읽기: 관리 폴더 전체. 쓰기: `erasures/events/*`, `erasures/nodes/*`, 정제된 `changes`/`transactions`/`validations`, 삭제되는 `model/nodes`·`trash`·`reviews`·`artifact-observations`(소거 Node를 담을 수 있는 근거의 기록)·`test-runs`·`important-kept`(그 Node의 기록)·`cache`·임시 파일 | `approval`, `content_validation`, `core.resources`, `impact_paths`, `model_store`, `restructuring`; lazy: `apply_engine`, `history`, `proposal_compiler` | `apply_engine`, `node_trash`, `cli.main`(erasure), `impact_review`, `model_store`(lazy) |
| [`core/impact_review.py`](../src/inspan/core/impact_review.py) | 완료 ChangeSet의 영향 후보별 판단 기록(append-only 체인)과 최신성 계산 | `prepare_impact_review`, `record_impact_review`, `assess_impact`(플래그 기록: 준비와 기록을 쓰기 gate 하나에서. `no_change`의 파일 범위는 바이트가 그대로인 파일을 먼저 관찰해 `observed`로 돌려준다: `_unchanged_baselines`, `NO_CHANGE_REASON`. `_baseline_plan`이 그 판정을 읽기 전용으로 내고, `STALE_OBSERVATION`은 `blocking`·`autoBaseline`으로 파일을 나눈다: `_current_observations`), `get_impact_reviews`, `ReviewStatus`(`status`: 이력 하나·검사한 모델 하나로 여러 ChangeSet의 상태를 읽는다. 소거 범위와 `_ModelIndex`는 처음 한 번), `candidate_reviews`(호출자의 read gate 안에서 후보 몇 개의 검토 상태), `accepted_review`(현재 `no_change`·`addressed`로 후보가 정리됐는지), `ACCEPTED_DISPOSITIONS`, `find_review`(검토 ID → ChangeSet·후보), `node_reviews`(Node 하나의 검토 사슬마다 최신 기록), `ImpactReviewError`, `DISPOSITIONS`, `VALIDATION_STATES`, `_ModelIndex`(모델 하나의 의존 색인·content 검사기), `_Shared`(한 ChangeSet의 후보들이 공유하는 hop 표·closure·문맥 항목), `_context`, `_basis`, `_records`, `_follow_ups`, `_assessment`, `_artifact_scope`, `_review_item` | 읽기: 이력, 스냅샷, `reviews/*`, 관찰 기록. 쓰기: `reviews/<chg>/<n>/ir_*.json` | `apply_engine`, `artifact_model`, `artifact_observation`, `content_validation`, `core.resources`, `file_fingerprint`, `history`, `impact_paths`, `model_store`, `record_order`; lazy: `erasure` | `cli.main`(impact-review, trace --reviews), `implementation_check`, `artifact_observation`(lazy `find_review`), `open_items`(`ReviewStatus`) |

#### 스캔 설계·질문·정리·감사

| 파일 | 역할 | 주요 함수·클래스 | 읽고 쓰는 것 | import | 쓰이는 곳 |
| --- | --- | --- | --- | --- | --- |
| [`core/inferred_record.py`](../src/inspan/core/inferred_record.py) | 구조화 추정 질문, standing, 질문 해결·제거 검사 | `read_inferred`, `open_inferred`, `standing`, `question_changes` | Node content | `conflict_record`, `schema_messages` | `query`, `compiler`, `approval`, `reports` |
| [`core/proposal_questions.py`](../src/inspan/core/proposal_questions.py) | Proposal 질문의 모델 보존, AI 결정 근거가 인계에서 사라지지 않는지 검사 | `unkept_questions` | Proposal·최종 Node; 쓰기 없음 | `inferred_record` | `proposal_compiler`, `validate_proposal` |
| [`core/answers.py`](../src/inspan/core/answers.py) | 현재 답 행을 Node별 Proposal·AI 판단으로 조립 | `answer_kind`, `answer_template`, `check_items`, `assemble` | 입력 문서; 쓰기 없음 | `inferred_record`, `conflict_record` | `cli.answers`, `open_items` |
| [`core/skeleton.py`](../src/inspan/core/skeleton.py) | L0/L1 골격과 plan slot, 파일 소유권·채움 검사 | `read_skeleton`, `fills`, `scan_rows`, `write_errors` | Node content; 쓰기 없음 | `scan_refs`, `resources` | `compiler`, `quality`, `open_items` |
| [`core/scan_refs.py`](../src/inspan/core/scan_refs.py) | scan 근거 형식·현재 파일·명시적 출처 검증 | `checked_inventory`, `stale_refs`, `explicit_unsupported` | 인벤토리·색인; 쓰기 없음 | `resources` | `compiler`, `validate_proposal`, `scanner`, `audit` |
| [`core/draft_hold.py`](../src/inspan/core/draft_hold.py) | draft 보류 검증과 Core 이력 스탬프 | `read_hold`, `check_holds`, `stamp_errors` | Node content; 컴파일 결과 patch | `draft_age`, `history` | `compiler`, `apply_engine`, `approval` |
| [`core/draft_age.py`](../src/inspan/core/draft_age.py) | ChangeSet 수로 draft 구간·보류 상태 계산 | `draft_spans`, `draft_rows`, `drafts_digest`, `unsettled_slots` | 이력·선택 저널; 파생 cache/drafts.json(기존 폴더에 원자 교체, symlink 거부, 쓰기 실패는 계산을 막지 않음) | `history`, `draft_hold`, `inferred_record`, `model_store`(`atomic_write`) | `open_items`, `session_start`, `claude_hook` |
| [`core/draft_settle.py`](../src/inspan/core/draft_settle.py) | 같은 승인 요구의 draft 정리를 일반 Proposal 한 파트로 조립 | `read_settle`, `settle_part`, `item_operations` | 현재 모델·대기 요청·이력; 모델 쓰기 없음 | `compiler`, `apply_engine`, `draft_age` | `cli.answers` |
| [`core/migration.py`](../src/inspan/core/migration.py) | 승인된 코드 이관 설정, 진척·임계값·lag 분리 | `effective`, `metrics`, `threshold_rows`, `split_lag` | config·이력·모델; 쓰기 없음 | `ai_decisions`, `skeleton`, `inferred_record` | `open_items`, `migration_audit` |
| [`core/migration_audit.py`](../src/inspan/core/migration_audit.py) | 결정적 가중 표본과 사람 또는 all 범위 AI의 감사 기록(행위자·경로·범위·이유·근거) | `preview`, `start`, `record`, `state`, `design_hash`, `records` | audits/aud_*.json·av_*.json | `migration`, `history`, `model_store`; lazy `ai_decisions`(전체 범위·행위자·근거) | `cli.audit`, `open_items`, `erasure` |
| [`cli/answers.py`](../src/inspan/cli/answers.py) | 질문 답·draft 정리 입력을 검증하고 새 Proposal 파일 저장 | `run` | 모델 읽기·입력; 외부 Proposal 쓰기 | `answers`, `draft_settle`, `open_items` | `cli.main` |
| [`cli/audit.py`](../src/inspan/cli/audit.py) | 감사 시작·판정: 사람 터미널 또는 `--ai`·이유·근거가 있는 all 범위 AI | `run` | 실제 행위자 확인; Core 감사 API | `migration_audit` | `cli.main` |

#### 코드 연결

| 파일 | 역할 | 주요 함수·클래스 | 읽고 쓰는 것 | import | 쓰이는 곳 |
| --- | --- | --- | --- | --- | --- |
| [`core/artifact_observation.py`](../src/inspan/core/artifact_observation.py) | 파일 바이트와 설계 기준을 묶은 관찰 기록, 상태 판정, 여러 파일 묶음 기록. 생성 문서는 단일 기록이 `GENERATED_DOC`, 묶음은 `skipped`(`generated_doc`), `change_set_targets`에서 빠진다: 기준선은 `render --doc`만 | `generated_refused`, `observe_generated`(`generated_docs`가 쓴 바이트의 관찰), `acknowledgement`·`acknowledgement_arguments`(관찰 근거 검사와 `designChange` 생성: `generated_docs`도 쓴다), `record_artifact_observation`, `record_artifact_observations`(둘 다 `impact_review`/`test_run`/`reason`/`ai_decision` 중 하나 → `designChange`, 필수 키워드 `outside`: 세션 밖 커밋 판정 callable. 근거 없으면 `COMMITTED_OUTSIDE`, 루프 모드면 호출자 이유는 근거가 아님. `ai_decision`은 Core가 세는 AI decider에서만 받고(아니면 `AI_DECIDES_OFF`) 어떤 파일이든 인정하며, 근거가 필요한 파일에만 저장한다), `ai_decides`(`ai_decisions.effective_decider`가 `ai`인가), `loop_mode`, `IMPACT_REVIEW_PLACEHOLDER`, `AI_DECISION_WORDS`(AI 결정 모드의 `next` 낱말: `--ai ai:<name> --reason … --evidence …`), `carry_observations`(finish·fix 토큰의 관찰 중 등록만 바뀐 것(`artifact_changed`뿐)은 같은 바이트로 다시 관찰하고, 같은 바이트의 current 관찰이 뒤에 있으면 그것으로 옮긴다), `observe_change_set`(`--observe`: ChangeSet이 닿은 Node의 파일, `reason`. authored 연산의 binding만 달라진 파일은 `AUTHORED_BINDING_REASON`, Edge 결정만 한 ChangeSet은 `EDGE_DECISION_REASON`으로 기록), `edge_decisions`, `check_observation_reason`, `change_set_targets`, `authored_scope`(커밋되고 revert되지 않은 ChangeSet이 바꾼 Node: basis `authored`의 범위), `fix_scope`·`implementation_layers`(`forNodes`의 범위: 살아 있는 구현 레이어 Node), `written_since_observed`(`FIX_FILE_UNWRITTEN` 판정), `committed_edge_versions`(저널의 Edge 이전·이후), `get_artifact_status`, `observation_records`, `observation_status`, `observe_unchanged`(호출자의 쓰기 gate 안에서 바이트가 그대로인 파일 관찰: `assess_impact`의 `no_change`), `unedited_design_change`(상태 사유로 근거가 필요한지), `OTHER_CHECKOUT`(없는 ChangeSet의 흔한 원인 한 구절: 다른 체크아웃·worktree에서 적용한 설계 변경. Compiler·`implementation-check`·open-items·편집 hook이 함께 쓴다), `REASON_PLACEHOLDER`, `ArtifactObservationError` | 읽기: 모델, `artifact-observations/*`, 앱 파일, 근거로 든 검토 ID의 `reviews/*` 경로, `changes/<chg>.json`, `--observe`의 Edge 연산·authored Artifact 연산이면 그 커밋 저널(`transactions/<tx>/manifest.json`). 쓰기: `artifact-observations/<a>/ao_*.json` | `apply_engine`, `artifact_model`, `bulk_input`(`glob_regex`), `core.resources`, `file_fingerprint`, `model_store`, `record_order`; lazy: `impact_review`(`find_review`), `ledger`(`reverted_change_sets`), `ai_decisions`(`effective_decider`) | `cli.common`(`ArtifactObservationError`), `cli.apply`(`--observe`), `cli.history`, `proposal_compiler`·`apply_engine`(lazy, `authored_scope`, `fix_scope`), `drift`, `code_targets`, `implementation_check`, `test_runs`, `impact_review`, `design_overview`, `gui.api`, `open_items`(`observation_records`, `observation_status`), `generated_docs`, `cli.finish`, `tests/evals/inspan_evals/build.py`(`record_artifact_observations`, `setup.outsideCommit`) |
| [`core/record_order.py`](../src/inspan/core/record_order.py) | 관찰·test-run·Git 연결·영향 검토 기록 이력의 순서 한 곳. `recordedAt`(어떤 정밀도든, Core는 마이크로초로 쓴다), 같으면 기록 ID. 새 기록의 `recordedAt`은 최신 기록보다 늦다 | `ordered`, `recorded_at` | 없음 | `apply_engine`(`timestamp`), `model_store`(`time_order`) | `artifact_observation`, `test_runs`, `git_integration`, `impact_review` |
| [`code/source_scan.py`](../src/inspan/code/source_scan.py) | Python·JS/TS·Java 정규식 텍스트 스캔(정의, export, 테스트 케이스와 `describe` 경로, Java 패키지·최상위 타입·`@Test`, import)과 import 해석(상대 경로, tsconfig/jsconfig 별칭, Java 소스 루트) | `scan_source`, `case_texts`(테스트 케이스마다 이름 뒤 본문: 주석을 빼고 공백을 줄인 텍스트, `scan_source`의 `tests`와 같은 순서), `case_bodies`(그 sha256), `unit_presence`, `undeclared_units`, `blank_comments`(주석을 공백으로 지운 텍스트, 문자열은 둔다: 규칙 검사 `ignore: ["comments"]`), `resolve_import`, `ImportContext`, `java_package`, `parse_jsonc`, `language_of`, `MAX_SOURCE_BYTES`, `MAX_CONFIG_BYTES`, `CHECKED_KINDS`, `LANGUAGES` | 없음(파일 접근 없음. 설정 텍스트는 호출자의 `read`로 받는다) | `text_scan`(`unit_key`, `blank_text_comments`) | `unit_scan`, `scanner`, `claude_hook`, `rule_check`(`blank_comments`) |
| [`code/text_scan.py`](../src/inspan/code/text_scan.py) | 코드가 아닌 파일의 선언 단위 확인용 텍스트 스캔: SQL DDL 객체 이름, CSS 사용자 정의 속성·선택자, 설정 키 경로(JSON·YAML·TOML·`.properties`·`.env.example`, 값은 읽지 않음), 셸 함수·export 변수. 후보·인벤토리 사실은 내지 않는다 | `scan_text`, `text_language_of`, `unit_key`, `blank_text_comments`(SQL·CSS/SCSS·셸·설정 파일의 주석 지우기), `TEXT_LANGUAGES` | 없음(파일 접근 없음) | 없음 | `source_scan`(`unit_key`, `blank_text_comments`), `unit_scan` |
| [`code/unit_scan.py`](../src/inspan/code/unit_scan.py) | 등록 파일을 읽어 unit 존재·후보·import 관계 계산. 기준 텍스트가 주어지면 이름이 바뀐 test 단위를 찾는다 | `check_artifact_units`(`base`: 기준 커밋의 텍스트를 주는 함수. 이름이 바뀐 단위에 `renamedTo{name, line, why, similarity?, bodyDiff?}`, 후보가 여럿이면 `renameCandidates`), `renamed_test_units`(같은 본문(`same_body`), 같은 기준 테스트 사이의 순서 보존 짝(`same_position`, 유사도 `POSITION_FLOOR` 이상), 파일에 하나뿐인 비슷한 본문(`similar_body`, `SIMILAR_BODY` 이상이고 다른 사라진 테스트가 더 비슷하지 않음) 순서. 본문이 바뀐 짝은 제목이 드문 단어를 나눠야 하고(`_name_words`: ASCII 단어와 다른 문자의 두 글자 이상 묶음, `_same_word`·`STEM`: 다른 문자는 앞 두 글자로 같은 단어. `same_position` 정렬도 이 조건을 통과한 쌍만 맞춘다), 다른 사라진 테스트와 본문이 같은 새 테스트는 짝이 되지 않는다. 비슷한 복사본이 있거나 두 단위가 한 테스트를 가리키면 짝 없음), `_align`(구간의 순서 보존 최대 유사도 짝짓기, `ALIGN_LIMIT`), `body_diff`(본문이 바뀐 짝의 단어 단위 비교 줄: `DIFF_CONTEXT`·`DIFF_HUNKS`·`DIFF_CHARS`), `body_similarity`(토큰 difflib 비율, `SIMILARITY_TOKENS`. `RATIO_TOKENS`를 넘는 본문과 `RATIO_LIMIT` 뒤에는 토큰 개수 비율), `SIMILAR_BODY`, `POSITION_FLOOR`, `RATIO_TOKENS`, `RATIO_LIMIT`, `scan_artifact`, `summarize_units`, `unit_candidate_operations`, `importers_of`, `proposal_unit_warnings`(적용 전 단위 이름 확인), `add_unit_warnings`(검사 결과에 더함: `validate-proposal`·`change`·`compile`), `CANDIDATE_LIMIT` | 읽기: 앱 파일(최대 4 MB, 실제 `.env`는 읽지 않음), import 해석용 tsconfig/jsconfig(최대 1 MB) | `file_fingerprint`, `source_scan`(`case_texts` 등), `text_scan`; lazy: `model_store`, `validate` | `drift`, `implementation_check`, `code_targets`, `claude_hook`(`scan_artifact`), `cli.check`·`cli.apply`(`add_unit_warnings`) |
| [`code/drift.py`](../src/inspan/code/drift.py) | 흐름 밖 코드·설계 어긋남 보고와 Proposal 초안. 규칙 검사가 있으면 `ruleChecks` 구역과 `rule_hit`·`rule_cleared` 항목을 더한다. 공용 Git 헬퍼 제공 | `drift_report`, `drift_from`, `drift_cli_view`, `changed_app_files`(첫 커밋 전에 `base` 없이 부르면 Git이 무시하지 않는 모든 파일, 커밋은 None), `application_files`, `folders_of`, `app_repository`, `path_key`, `code_role`(미등록 파일이 코드인지: 관례 역할 `source`·`test` 또는 등록 확장자의 `asset`), `registered_suffixes`, `project_option`·`observe_hint`(출력하는 다음 명령에 `--project` 유지), `proposal_draft`(보고서가 내는 Proposal 초안의 틀), `SEVERITY`, `MESSAGES` | 읽기: 모델, 관찰, `git-links`, Git, managed 프로젝트는 앱 폴더의 파일 이름. 쓰기 없음(`--suggest-out`은 cli) | `apply_engine`, `artifact_observation`, `core.resources`, `git_integration`, `git_read`, `model_store`, `scanner`(`conventional_role`, `hidden_path`, `opened_folders`), `unit_scan`; lazy: `implementation_check`(`managed_listing`, `linkable_file`), `rule_check`(`drift_section`, `has_checks`) | `cli.check`(drift), `cli.apply`(`project_option`), `design_overview`, `gui.api`, `implementation_check`(`code_role`, `registered_suffixes`, `application_files`, `project_option`, `proposal_draft` 등), `claude_hook`(`code_role`, `registered_suffixes` 등), `code_targets`, `open_items`(`project_option`), `session_start`(`project_option`), `cli.finish`, `cli.fix` |
| [`code/code_targets.py`](../src/inspan/code/code_targets.py) | Node에 묶인 파일·unit에 근거 수준과 관련 파일을 붙인다 | `code_targets`(대상마다 binding의 `gap`, `summary.gaps`), `NOTE` | 읽기: 모델, 관찰, Git ls-files, 앱 파일 | `apply_engine`, `artifact_model`(`EXTRA_RELATIONS`), `artifact_observation`, `drift`, `model_store`, `unit_scan` | `cli.main`(code-targets), `gui.api` |
| [`core/conflict_record.py`](../src/inspan/core/conflict_record.py) | 충돌 기록(`content.x-conflicts`): 항목 모양과 쓰기 검사(Proposal이 키를 쓰거나 바꿀 때만 오류), 저장값의 관대한 읽기(`malformed`)와 validate 경고, `CONFLICT_LIKE_KEY`·`OPEN_CONFLICT_REMOVED`·`DISPUTED_PATH_EDITED` 경고, `resolve` 틀 자리 표시가 남은 `resolution` 거부, 열린 항목을 해결 없이 숨기는 편집의 판정(`hides_open_conflict`: Apply의 `destructive_change`), 열린 기록이 가리키는 Node 색인과 읽기 명령의 `OPEN_CONFLICTS` 알림, 예산 안의 `conflicts`(`bounded`: 글→항목→수 순으로 줄이고 `conflictsCut`) | `FIELD`, `ENTRY_SCHEMA`, `CONFLICT_LIKE`, `PLACEHOLDERS`, `QUESTION_SOURCE`, `cited_questions`(출처 `q_<id>`·`ledger:q_<id>`가 적은 장부 질문 ID), `reserved_annotation`, `conflict_errors`, `write_errors`, `write_warnings`, `hides_open_conflict`, `read_conflicts`, `stored_warnings`, `conflict_index`, `open_count`, `notice_entries`, `fitted_entries`, `bounded`, `CUTS`, `SHOWN_ENTRIES`, `notice`, `in_content` | 없음(받은 Node만 읽는다) | `schema_messages`(`describe`) | `core.query`, `validate`, `rule_scope`, `apply_engine`(`hides_open_conflict`), `proposal_compiler`(lazy), `validate_proposal`(lazy), `code_targets`, `cli.common`(lazy `notice`), `claude_hook`, `agent_context`, `gui.focus`, `open_items`, `design_quality`, `design_overview` |
| [`core/not_in_code.py`](../src/inspan/core/not_in_code.py) | 코드에 없는 용어(`content.x-notInCode`): 설계 지연이 코드와 비교하는 Node 어휘(title·summary·content의 식별자 모양 단어, `x-*` 제외, `x-codeValues` 값 포함), 항목 모양 `{term, why}`, Proposal 쓰기 검사(더하거나 고친 항목만: 어휘에 있는 term, 빈말·자리표시가 아닌 why, Proposal 전체에서 why 중복 금지, Node당 50개), 저장값의 관대한 읽기(깨진 항목은 `malformed`, 아무것도 인정하지 않음) | `FIELD`, `CODE_VALUES`, `IDENT`, `CODE_WORD`, `ENTRY_SCHEMA`, `EXAMPLE`, `EMPTY_WHYS`, `MAX_ENTRIES`, `MAX_WHY`, `vocabulary`, `reserved_annotation`, `entry_problems`, `read_acks`, `write_errors` | 없음(받은 Node만 읽는다) | `schema_messages`(`describe`); lazy: `validate_proposal`(`is_placeholder`) | `core.query`(`reserved_annotation`), `design_lag`; lazy: `proposal_compiler`(`check_not_in_code`), `validate_proposal`, `ai_decisions`(`FIELD`) |
| [`core/important.py`](../src/inspan/core/important.py) | 중요 값(`content.x-important`): 사람이나 출처가 유지하라거나 중요하다고 한 설계 값의 항목 모양(`path`·`value`·`why`·`sourceRefs`)과 쓰기 검사(새로 쓰거나 고친 항목은 값이 그 경로에 있어야 한다, `INVALID_IMPORTANT`), 변경이 깨는 항목의 판정(`broken_important`: 값이 성립하지 않게 됨, 항목 삭제·수정, Node 삭제·deprecated·merge·split·완전 삭제. 이전에도 성립하지 않던 값은 세지 않는다)과 그 종류(`change_kind`: 이 변경이 더하거나 고친 같은 경로의 항목이 새 값에서 성립하면 `changed`(배열은 같은 원소이거나 새 원소, 후계 하나에 깨진 항목 하나), 아니면 `removed`), `IMPORTANT_CHANGE` 경고, 권고 경고 `IMPORTANT_UNMARKED`(명시 연산의 `reason`이 값을 중요·원칙이라 하거나 앞으로도 유지하라는데 항목이 없음. `유지`·`그대로`·`keep`만 있는 이번 변경의 제약은 내지 않음)와 `IMPORTANT_BROAD`(새로 쓰거나 고친 항목이 `/summary`, `description`·`summary`·`notes`·`text` 키, 120자 넘는 문자열 같은 자유 글 전체를 표시함). `INVALID_IMPORTANT` 메시지는 받는 경로 모양(`PATH_FORMS`)을 싣는다 | `FIELD`, `ENTRY_SCHEMA`, `EXAMPLE`, `MAX_ENTRIES`, `WHY_CHARS`, `CODE`, `WARNING`, `UNMARKED`, `BROAD`, `BROAD_KEYS`, `BROAD_CHARS`, `PATH_FORMS`, `SETTING`, `IGNORED`, `KEEP_WORDS`, `KEEP_VERBS`, `KEEP_LASTING`, `KEEP_WORDS_KO`, `KEEP_VERBS_KO`, `KEEP_LASTING_KO`, `STORED`, `ImportantError`, `setting_warning`(남은 `approval.important`의 권고 경고 `IMPORTANT_SETTING_IGNORED`), `reserved_annotation`, `important_entries`, `resolve`, `holds`, `check_important`, `broken_important`, `change_kind`, `important_records`, `same_value`, `warning_text`, `change_warnings`, `says_keep`, `unmarked_warnings`, `broad_problem`, `broad_warnings` | 없음(받은 Node·config만 읽는다) | lazy: `proposal_compiler`(`json_patch`) | `content_validation`(`check_important`), `apply_engine`, `proposal_compiler`(`change_warnings`, `unmarked_warnings`, `broad_warnings`, `CODE`), `validate_proposal`(lazy), `core.query`(`reserved_annotation`), `validate`(`setting_warning`), `important_kept`(`broken_important`, `important_records`, `holds`, `same_value`), `cli.query`(`resolve`: `get --path`) |
| [`core/important_kept.py`](../src/inspan/core/important_kept.py) | 요청이 바꾸라고 한 중요 값을 바꾸지 않고 유지했다는 기록(`important-kept/`, append-only, 스냅샷 밖)과 모든 중요 값의 이력. 항목은 (Node, 경로, 값)으로 가린다(배열 원소마다 하나). `change` 종료 4의 자동 기록(항목·requestHash마다 한 번, 같은 ChangeSet·파일·변경이면 미해결 기록을 다시 씀, 항목의 값·`why` 그대로, 사람의 keep 줄 `keep_argv`도 돌려준다), `inspan important keep`의 기록(세션·AI·사람, 한 경로에 항목이 여럿이면 `--value`, 같은 내용은 `already_recorded`, 사람의 기록 ID에는 해소하는 미해결 기록, `terminal`), 읽을 때 정하는 상태(`changed`·`removed`: 그 뒤 커밋된 승인 요청의 `importantChanges`, `kept_by_person`(`terminal` 포함), `unmarked`, 아니면 `unresolved`와 사람이 고를 것 `waiting`: 준비 파일이 같은 ChangeSet으로 그 항목의 같은 변경을 물을 때만 `personArgv`), 완료 저널의 전후로 다시 계산하는 이벤트(`marked`·`changed`·`removed`) | `FOLDER`, `SCHEMA`, `CODE`(`INVALID_IMPORTANT_KEPT`), `SESSION`, `KINDS`, `OUTCOMES`, `STOP_REASON`, `RECENT`, `ANY`, `stored_records`, `keep_value`(`NOT_IMPORTANT`), `record_stop`, `kept_records`, `unresolved`, `waiting_values`, `brief`, `kept_by_text`, `kept_line`, `keep_argv`, `person_line`, `choice_text`, `important_values`, `important_text` | 읽기: 모델, `important-kept/*`, 이력(`committed_request`, `node_sides`), `<app>/design`의 준비 파일(ChangeSet ID, `importantChanges`). 쓰기: `important-kept/ik_*.json` | `apply_engine`, `core.resources`, `important`, `model_store`; lazy: `history`, `prepared_requests` | `cli.apply`(`record_stop`, `person_line`), `cli.history`(`important`, `log`), `ai_decisions`(lazy), `open_items`(lazy), `erasure`(import 없음, `important-kept/` 파일 삭제) |
| [`core/rule_scope.py`](../src/inspan/core/rule_scope.py) | 규칙 범위(`content.appliesTo` glob)와 `follows`/`deviates` 판단을 나눠 보이는 읽기 전용 조회 | `rules_for_path`, `files_for_rule`, `list_rules`, `scope_index`(`ScopeIndex`: 이미 읽은 모델의 규칙 Node와 컴파일한 glob, 경로순 등록 파일. 어느 규칙이 어느 파일을 다스리는지는 처음 물을 때 한 번 맞춰 본다: `inside`, `governing`, `bound`), `rules_for_path_query`, `files_for_rule_query`(이미 읽은 `ModelQuery`로 같은 답을 낸다. `rules_for_path`·`files_for_rule`·`list_rules`는 모델을 읽은 뒤 이 셋을 부르므로 `inspan rules`의 출력은 그대로다), `scope_of`, `applies_to_errors`, `compile_pattern`, `expand_braces`, `FIELD` | 읽기: 모델 | `apply_engine`, `artifact_model`, `bulk_input`(`glob_regex`, `BulkInputError`), `core.query`, `file_fingerprint`, `model_store`, `rule_checks`(`check_summary`: 규칙 행의 `checks`·`checkIssues`, 규칙 검사가 있는 Node만) | `cli.main`(rules), `proposal_compiler`(lazy `FIELD`, `applies_to_errors`), `rule_checks`(lazy `applies_to_errors`, `compile_pattern`, `scope_of`), `gui.find`(`scope_index`, `files_for_rule_query`), `gui.lens`(`scope_of`, `files_for_rule_query`, `rules_for_path_query`), `session_start`(`scope_index`, `rules_for_path_query`) |
| [`core/rule_checks.py`](../src/inspan/core/rule_checks.py) | 규칙 Node의 `content.checks`(한 줄 정규식 검사) 검증. 파일은 읽지 않는다. 중첩 무한 반복(`(a+)+`)은 거부한다 | `checks_errors`(Proposal이 쓰는 값, `/content/checks` 아래 포인터), `check_errors`, `compile_regex`, `checks_of`(저장된 값 → 쓸 수 있는 check와 `checkIssues`), `applies`, `check_hash`(check와 `ENGINE_FORMAT`의 sha256: 캐시 무효화), `check_summary`, `FIELD`, `ENGINE_FORMAT`, `MAX_CHECKS`, `KEYS` | 없음 | lazy: `rule_scope`(`applies_to_errors`, `compile_pattern`, `scope_of`) | `rule_scope`(`check_summary`), `proposal_compiler`(lazy `checks_errors`), `rule_check` |
| [`code/rule_check.py`](../src/inspan/code/rule_check.py) | 규칙 검사 엔진: 범위 안 파일의 줄마다 `pattern`을 맞춰 위반 후보(hit)를 낸다. hit는 판정이 아니다. Git 밖 파일 탐색(`_all_files`)은 운영체제 경로를 앱 기준 `/` 경로로 바꾼 뒤 제외·범위 패턴을 적용한다. `deviates`/`follows`(`nodePath: /content/checks/<i>`)로 known·contradicts·cleared를 나누고, `--base`면 그 커밋의 blob과 비교해 바뀐 hit(`introduced`)를 표시한다 | `run_checks`, `check_rules`(`inspan rules --check`), `scan_text`, `scan_file`, `suggestion`(deviates 제안 초안), `drift_section`, `changed_violations`(implementation-check), `edit_hits`·`edit_lines`(편집 hook), `next_command`, `has_checks`, `rule_checks`, `Cache`, `CACHE_PATH`, `MAX_HITS`, `MAX_FILES` | 읽기: 모델(read gate), 앱 파일, Git(`ls-files`, `ls-tree`, `cat-file`), `cache/rule-checks.json`. 쓰기: `.inspan/cache/`가 있을 때만 `cache/rule-checks.json`(실패는 무시) | `artifact_model`(`JUDGED`), `drift`(`application_files`, `changed_app_files`, `proposal_draft` 등), `file_fingerprint`, `git_read`, `model_store`, `rule_checks`, `rule_scope`(`scope_of`, `judgement`), `scanner`(`hidden_path`, `opened_folders` 등), `source_scan`(`blank_comments`); lazy: `apply_engine`(`check_documents`), `core.query`(`artifact_path`) | `cli.query`(`check_rules`), `drift`, `implementation_check`, `open_items`, `claude_hook` |
| [`code/implementation_check.py`](../src/inspan/code/implementation_check.py) | 커밋된 ChangeSet과 실제 변경 파일 대조, 구현 인계 조건. 바뀐 파일의 규칙 검사 hit는 `rule_violation`(그 변경이 들인 hit만 check의 severity). 바뀐 테스트 코드 파일(confirmed `verifies`, `condition` 없음)에서 사라진 선언 단위는 `missing_unit` 경고 대신 `test_unit_missing` 오류(이름이 바뀐 테스트면 `renamedTo`, 후보가 여럿이면 `renameCandidates`. 항목 `message`가 새 이름·후보를 든다: `renamed_message`) | `implementation_check`, `changed_scope`(바뀐 파일과 그 관찰·단위 확인을 한 번 읽는다. 바뀐 생성 문서는 `changedArtifacts`에서 뺀다: open-items `docs` 몫. 단위 확인은 `_base_reader`로 기준 커밋의 텍스트(없으면 index의 이름 바꾸기 옛 경로)와 비교한다), `unit_renames`(경로 목록의 이름이 바뀐 test 단위: `fix`), `renamed_message`, `rename_label`(`same test body`, `same position, body changed, similarity 0.96` 등), `rename_fields`, `RENAME_WHY`, `check_change`(한 ChangeSet 보고서. 전이 범위의 기록과 영향 검토만 읽는다), `node_verification`(Node 하나의 내용 검토·구현 상태: GUI 상세 배지), `binding_gaps`(binding의 `gap` 목록: `implementation_gap` 경고와 Node 결과의 `gaps`), `node_coverage`(Node마다 코드·테스트로 세는 파일과 기대하는데 없는 관계. 이 판정의 한 곳: `check_change`, 설계 현황, GUI 표시가 함께 쓴다), `binding_counts`(binding 하나를 코드·테스트로 세는지: `condition` 파일과 `gap.kind: broken` 제외, `confirmed_only`), `managed_settings`(config `implementation.managed`의 `{roots, lifecycles}`, 없으면 None), `managed_files`(managed 프로젝트의 지금 디스크 상태: `roots` 안의 코드 파일 수, 미등록 파일, binding 없는 등록 파일, 맞는 파일이 없는 root. Git 파일 목록, 없으면 폴더를 직접 훑는다), `managed_listing`(`roots` 안의 파일 목록과 출처: `managed_files`와 drift가 함께 읽는다), `managed_code`(파일 하나가 managed 프로젝트가 등록하는 코드인지: 편집 hook), `linkable_file`(연결할 것이 있는 파일인지: 심볼릭 링크·빈 파일·없는 파일 제외. 확인·초안·coverage·drift·hook 공통), `design_targets`(ChangeSet 연산이 설계를 바꾼 Node: 삭제와 `x-*` 주석 키만 고친 연산(`impact_paths.annotation_only_operation`)은 빼며, 이 모듈의 바뀐 Node 판정이 모두 이것을 쓴다. 같은 ChangeSet의 설계 변경이 확정 Edge로 닿는 주석 Node는 남긴다. `check_change`는 빠진 구현 레이어 Node를 `annotationOnly`에 적는다), `completed_changes`(완료 ChangeSet 기록, 최신순), `latest_implementation_change`(구현 대상 레이어 Node를 바꾼 최신 완료 ChangeSet), `code_debts`(managed 프로젝트에서 코드가 빚진 Node와 그 Node를 마지막으로 바꾼 완료 ChangeSet: `coverage`와 같은 판정. 초안·open-items·편집 hook이 함께 쓴다), `draft_change`(파일만 알 때 초안을 만들 ChangeSet: 구현 층 Node를 바꾼 최신 완료 ChangeSet. 그 밖의 완료 ChangeSet이 코드를 빚지고 있으면 고르지 않고 목록), `open_choice`(고르지 않았을 때 무엇 중에서 고를지 적는 구절: 빚진 ChangeSet과, 거기 없으면 최신 ChangeSet), `owing_text`·`node_label`(빚진 ChangeSet 목록 한 줄, 최대 `OWING_SHOWN`개), `in_roots`(경로가 `roots` glob 안인지), `binding_draft`(`--suggest-out`의 연결 초안: basis `authored`, 새로 등록하는 파일에만, 후보 Node가 하나일 때만 confirmed binding. managed 프로젝트에서는 이 ChangeSet 밖에 빚진 Node가 없고 더 최신 ChangeSet이 구현 층 Node를 바꾸지 않았을 때만 채우고 아니면 `warning`. `files`(`--file`)로 지목한 파일만 담는다. `assets`(`finish --bind` 경로, `_named_assets`)의 `asset` 파일은 범위를 좁히지 않고 단위·binding 없이 등록한다. 그중 작업 커밋이 바꾸지 않은 미등록 코드 파일은 `--file` 규칙(`_named_files(flag='--bind')`)으로 basis `source_explicit`, `forChangeSet` 없이 등록하고 `registeredUnchanged`에 싣는다: 그 binding은 Balanced가 검토한다), `third_party_summary`(바뀐 서드파티 경로를 `unregistered_other_change` 대신 세는 `thirdParty` 한 줄), `binding_next`(초안 뒤에 실행할 명령), `submit_command`(제출 명령 `inspan change <초안> --observe --wait <SUBMIT_WAIT>`), `changes_code`(managed 프로젝트에서 방금 적용한 ChangeSet이 코드로 짓는 구현 대상 레이어 Node를 바꿨는지. `change`·`apply`의 `next`(`inspan finish <chg>`)를 정한다. managed가 아니면 config만 읽고 끝낸다), `binding_loop`(그 ChangeSet의 수동 연결 명령: 초안 작성 뒤 `binding_next`), `binding_draft_path`(초안 파일 경로를 정하는 한 곳: `<앱>/design/bind-<chg8>-<n>.proposal.json`, ChangeSet이 없으면 `register-<n>`, ChangeSet을 비워 둔 명령은 코드 파일 이름을 딴 `bind-<파일 이름>-<n>`. `n`은 커밋된 ChangeSet 수), `binding_draft_arg`(그 경로를 출력 명령에 적는 꼴: 앱 폴더 기준, `--project`가 있으면 그 아래, 실행 폴더(`cwd`)가 앱의 하위 폴더면 절대 경로. open-items와 편집 hook), `registration_draft`(managed 프로젝트의 등록 전용 drift 초안 경로: `inspan drift` 힌트), `is_managed`(config.json만 읽어 managed인지), `managed_code_unread`(config.json과 파일만으로 managed 프로젝트의 코드 파일인지: 모델을 읽지 못한 편집 hook), `model_tracked`(그 worktree의 `.inspan`이 Git이 추적하는 체크아웃 사본인지), `linked_worktree`(앱이 linked Git worktree 안이고 `.inspan`이 체크아웃 사본이면 그 루트), `no_design_here`(그 worktree에 구현 층 ChangeSet이 없을 때의 원인 문장: open-items와 편집 hook), `design_copy_here`(구현 층 ChangeSet이 있을 때 언제 그 사본에서 연결할지 적는 문장: open-items와 세션 자신의 linked worktree의 편집 hook), `unknown_change`(managed 프로젝트의 `implementation-check` `UNKNOWN_CHANGESET`에 덧붙이는 구절), `OWING_SHOWN`, `SUBMIT_WAIT`, `CHANGE_PLACEHOLDER`(ChangeSet을 고르지 않은 출력 명령의 ChangeSet 자리 `<chg>`), `DRAFT_FOLDER`, `CONFIRMABLE`, `EXPECTED`, `SPEC_LAYER`, `CODE_GAPS`, `RULES`, `DEFAULT_LAYERS`, `DEFAULT_IGNORE`, `DEFAULT_FINDINGS`, `DEFAULT_LIFECYCLES`, `FINDINGS`, `MANAGED` | 읽기: 모델, config `implementation`, 이력, 관찰, `reviews/*`, `test-runs`, Git, managed 프로젝트는 앱 폴더의 파일 이름 | `apply_engine`, `artifact_observation`(`unedited_design_change`, `REASON_PLACEHOLDER`, `OTHER_CHECKOUT`, `authored_scope` 등), `drift`(`code_role`, `registered_suffixes`, `application_files`, `proposal_draft` 등), `file_fingerprint`, `git_read`, `history`, `impact_paths`(`hop_index`, `annotation_only_operation`), `impact_review`(`candidate_reviews`, `accepted_review`), `model_store`, `scanner`(`hidden_path`, `hidden_folder`, `opened_folders`, `THIRD_PARTY_FOLDERS`, `GENERATED_FOLDERS`), `source_scan`(`MAX_SOURCE_BYTES`), `test_runs`, `unit_scan`; lazy: `ledger`(`reverted_change_sets`), `rule_check`(`changed_violations`) | `cli.query`(`DEFAULT_LAYERS`, `DEFAULT_IGNORE`, `DEFAULT_FINDINGS`, `managed_settings`), `cli.check`(`implementation_check`, `binding_next`, `is_managed`, `registration_draft`, `unknown_change`), `cli.apply`(`changes_code`), `drift`(`managed_listing`, `linkable_file`), `design_overview`(`DEFAULT_LAYERS`, `node_coverage`), `gui.focus`(`DEFAULT_LAYERS`, `node_coverage`, `binding_counts`, `EXPECTED`, `SPEC_LAYER`), `claude_hook`(`DEFAULT_IGNORE`, `MANAGED`, `managed_settings`, `managed_code`, `managed_code_unread`, `model_tracked`, `no_design_here`, `design_copy_here`, `owing_text`, `completed_changes`, `latest_implementation_change`, `code_debts`, `draft_change`, `open_choice`, `submit_command`, `binding_draft_arg`, `CHANGE_PLACEHOLDER`, `OWING_SHOWN`), `open_items`(`changed_scope`, `check_change`, `managed_settings`, `managed_files`, `node_coverage`, `binding_draft_arg`, `code_debts`, `draft_change`, `latest_implementation_change`, `open_choice`, `linked_worktree`, `no_design_here`, `design_copy_here`, `RULES`, `CHANGE_PLACEHOLDER`, `OWING_SHOWN`, `SUBMIT_WAIT`), `gui.api`(`node_verification`), `gui.overview`(`binding_counts`, `EXPECTED`), `gui.find`(`binding_counts`), `cli.finish`(`rename_fields`, `rename_label` 등), `cli.fix`(`changed_scope`, `unit_renames`) |
| [`report/open_items.py`](../src/inspan/report/open_items.py) | 프로젝트 전체의 남은 일(`inspan open-items`): 유지해 사람의 결정을 기다리는 중요 값(`important`: `important_kept.waiting_values`, 값마다 한 항목, 늘 `human`, 루프·머지 게이트 밖(`any`·`--fail-on important`만), 첫 범주, 없으면 `off`, 못 읽으면 `not_checked`), 장부 질문(`questions`: 호출자가 넘긴 `ledger_questions`. 없으면 `off`, 못 고르거나 못 읽으면 `not_checked`. `open`·`carried`는 늘 `human`, `stale`은 `ai`), 완료 ChangeSet의 미검토·무효 영향 후보(같은 Node에 나중에 기록된 current 검토가 있으면 그보다 앞선 stale 검토는 빼고 수를 `scope.supersededReviews`에. 등록 파일이 바뀐 검토는 파일을 추적한 더 새 검토만 대신한다. 이력은 그대로), 현재 관찰이 없는 등록 파일(설계만 바뀐 파일의 기록 명령 낱말은 `acknowledgement_words`: `--reason`, 루프 모드면 `--impact-review`, Core가 decider를 `ai`로 세면 `--ai … --reason … --evidence …`), 최근 ChangeSet의 미완료 구현 확인, managed 프로젝트의 코드 연결 범위(`coverage`: 미등록 코드 파일, binding 없는 등록 코드 파일, confirmed 연결이 없는 Node. ChangeSet 창·Git과 무관한 현재 상태이고 managed가 아니면 `off`. 구현 층 Node를 바꾼 최신 완료 ChangeSet이 아닌 완료 ChangeSet이 코드를 빚지고 있으면 미등록 파일의 `next`는 ChangeSet을 고르지 않고 `owing` 목록과 `--file` 명령 꼴을 낸다. 미등록 파일이 있는 linked worktree면 `worktree.note`가 구현 층 ChangeSet이 없을 때는 원인을, 있을 때는 언제 그 사본에서 연결할지를 적는다), 열린·읽지 못한 충돌 기록(`conflicts`: 열린 것은 늘 `human`, `resolve` 변경 텍스트. 출처로 장부 질문을 적은 기록은 `fold_cited_questions`가 그 질문 행을 `questions`에서 빼 품고 `relink` 명령을 싣는다), 규칙 검사 hit(`rules`: owner `ai`, 규칙 검사가 없으면 `off`), 최근 테스트 실행이 통과하지 못한 Node(`tests`: `test_runs.node_test_states`, 회귀 먼저, owner `ai`, 실행 기록이 없으면 `off`), 검사도 confirmed `verifies`도 없는 L0·L1 규칙 Node(`unguarded`: `approval.RULE_TYPES`, `UNGUARDED_LAYERS`, owner `ai`, 접기 대상, 없으면 `off`), 설계 지연(`lag`: `design_lag.vanished`, Node마다 항목 하나, 판단 항목이라 층의 승인 모드로 owner, decider `ai`면 `decideVia: proposal`, 항목 키는 Node의 것이고 `itemKeys`에 용어 키(`lag_term_keys`)를 더해 기준선 게이트는 새 용어만 새 일로 셈, digest에 정렬한 용어 이름을 더함, 층별 접기, Git·등록 폴더가 없으면 `off`, 그 밖의 Git 실패·시간 초과(`GIT_TIMEOUT`)·얕은 clone(`GIT_SHALLOW`)은 `not_checked`, 깨진 `x-notInCode`는 범주의 `malformed`), View의 렌더링이 아닌 생성 문서(`docs`: `generated_docs.doc_state`, 문서마다 렌더, `current`가 아닌 것을 경로 순으로. `edited`는 `diff`(`git diff -- PATH`)와 결정자의 낱말(`edit_words`)을 붙인 `render --doc` 줄, owner는 person decider면 `human`·AI decider면 `ai`+`decideVia: proposal`, 나머지는 `ai`. `invalid`·`orphan`의 `next`는 `inspan artifact ID`. 상태별 접기, 두 게이트 모두, 표지 Artifact가 없으면 `off`. `edited`는 `itemKeys`에 손편집 키(`docs_edit_keys`)를 더해 기준선 게이트가 새 손편집을 새 일로 셈. 표지 Artifact는 `code`에서 뺀다), 제안 Edge(정하는 것은 선택: `EDGES_OPTIONAL`, `finish`와 같은 문구), 아무도 적용하지 않은 prepared 요청(`pending`: `prepared_requests.waiting_requests`. 승인 대기는 `human`, 승인됐거나 승인이 필요 없으면 `ai`, AI 결정 모드에서 `aiDecision.decidable`이면 `decideArgv`(`approve --ai`)·`applyArgv`, AI가 결정하지 않는 중요 값 요청이면 `personArgv`·`applyArgv`, 다시 만들어지지 않는 `stale`은 `change <Proposal> --replace`, `superseded`는 `log` 명령으로 `ai`. 어느 게이트에도 없고 없으면 `off`). 판정은 각 규칙의 Core 함수가 하고 여기서는 모으기만 한다. 항목마다 진행 필드를 뺀 정체 키 `itemKey`, 보고서에 전체 `itemKeys`. `--fail-on` 관문(별칭 `loop`·`merge`, 기준 보고서를 주면 그 `itemKeys`에 없는 항목만 실패) `activity`는 decisions를 뺀 작업 집계이고 `notifications`는 읽지 않은 AI 활동 집계다. 기본 텍스트는 일반 통지를 접고 상세·JSON은 기록을 보존한다. | `open_items`, `open_items_from`, `_docs`, `docs_line`(finish·fix의 `docs` 범위 줄), `fail_on_categories`(`GATE_ALIASES`: `loop`=`project.MANAGED_GATE`, `merge`=`project.MERGE_GATE`), `gate`(`owner`를 주면 그 owner 항목만, `baseline`을 주면 기준에 없는 항목만. 결과 `baseline{digest, known, new}`), `item_key`·`item_keys`·`ITEM_KEY_FIELDS`(항목 정체 키 16자, 상태가 바뀌어도 같다), `digest`(남은 항목의 정체 해시 16자), `fold_report`·`fold_by`(CLI 출력의 접기·`--category`·`--owner`; `FOLDABLE`, `FOLD_AT`, `FOLD_ROWS`), `fold_cited_questions`, `relink_command`, `next_ledger`, `open_items_text`, `summary_report`·`summary_text`(`--summary`: 수, owner, `loop`·`merge` 게이트 상태, 범주마다 첫 항목부터 `SUMMARY_ITEMS`개의 한 줄), `lag_names`·`lag_line`(`LAG_RESOLVE`: finish·fix의 지연 줄), `lag_term_keys`, `docs_edit_keys`, `LAG_OFF`, `owner`·`needs_judgement`·`approval_mode`(판단 항목은 층의 승인 모드로 `human`·`ai`), `work`, `CATEGORIES`, `EDGES_OPTIONAL`, `FAIL_ON`, `IDENTITY`(digest가 읽는 항목 필드: `runId`·`regression` 포함), `UNGUARDED_LAYERS`(충돌에 접힌 질문 `inConflicts`도 decider를 따라 owner를 갖고 `gate`의 `--owner`가 거른다) | 읽기: 스냅샷, 이력, `reviews/*`, 관찰, `test-runs/*`(한 번 읽어 `implementation`과 `tests`가 함께 쓴다), 앱 파일, `<앱>/design`의 준비 파일, Git, managed 프로젝트는 트랜잭션 인덱스(초안 이름의 회차. 캐시를 쓰지 않음). 쓰기 없음 | `apply_engine`(`check_model`), `approval`(`RANK`, `RULE_TYPES`), `artifact_observation`, `project`(`MANAGED_GATE`, `MERGE_GATE`), `drift`(`project_option`), `git_read`(`GitError`), `history`, `impact_review`(`ReviewStatus`), `implementation_check`(`changed_scope`, `check_change`, `managed_settings`, `managed_files`, `node_coverage`, `binding_draft_arg`, `code_debts`, `draft_change`, `latest_implementation_change`, `open_choice`, `linked_worktree`, `no_design_here`, `design_copy_here`, `RULES`, `CHANGE_PLACEHOLDER`, `OWING_SHOWN`, `SUBMIT_WAIT`), `ledger`(`reverted_change_sets`), `model_store`, `rule_check`(`has_checks`, `next_command`, `run_checks`), `test_runs`(`runs_from`, `node_test_states`), `conflict_record`(`read_conflicts`, `PLACEHOLDERS`, `cited_questions`), `prepared_requests`(`waiting_requests`, `decision_path`, `person_approve_argv`), `design_lag`(`vanished`), `generated_docs`(`doc_state`, `edit_words`, `generated_artifacts`); lazy: `important_kept`(`kept_records`, `waiting_values`, `person_line`) | `cli.main`(open-items), `cli.finish`, `design_overview`(`open_items_from`), `report.renderer`(`CATEGORIES`), `gui.api`(`open_items`, `fold_by`, `FOLDABLE`, `FOLD_AT`), `session_start`(`open_items_from`, `summary_report`, `summary_text`, `lag_names`), `scope_gate`, `cli.finish`(`lag_line`) |
| [`report/scope_gate.py`](../src/inspan/report/scope_gate.py) | `open-items` 보고서를 한 작업(`finish`·`fix`)의 범위와 나머지로 나눈다: 범위의 ChangeSet·파일·Node 항목, 범위 밖 범주별 개수, 범위 항목으로 본 게이트. `lag` 항목은 바꾼 Node, 범위 파일에 binding된 Node(`boundNodeIds`: `lag`만 센다), `lastSeenPaths`가 범위 파일과 겹치는 것이 범위다. `docs` 항목은 `nodeIds`(View Node)가 바꾼 Node와 겹치거나 경로·Artifact ID(`artifactIds`)가 범위인 것이다. `questions`·`edges`·`unguarded`(`UNSCOPED`)는 범위에 들지 않아 `done`을 막지 않는다. 보고서와 `--fail-on` 판정은 바꾸지 않는다 | `work_scope`(`bound_node_ids`), `lag_bound`, `owned`, `attribute`, `scope_gate`, `REVIEW_CATEGORIES`, `UNSCOPED`, `FILE_CATEGORIES` | 없음(넘겨받은 보고서만 읽음) | `open_items`(`CATEGORIES`) | `cli.finish`, `cli.fix` |
| [`report/session_start.py`](../src/inspan/report/session_start.py) | 세션 시작 묶음(NODE 없는 `inspan context`): 한 읽기 gate 안에서 승인 상태(`config --summary`), 범위(`content.appliesTo`)를 둔 deprecated 아닌 규칙 Node의 key·title, 층별 Node type 이름과 Edge type 이름, 모델 크기, 같은 보고의 `open-items --summary`, Node 색인(Node마다 key·층·type·제목·lifecycle·`x-important` 경로와 값(`PATH=VALUE`, `VALUE_CHARS`) 한 줄. 중요 값이 있으면 `important keep` 줄)과 제안 Edge 한 줄씩(각각 바이트 예산 `INDEX_BYTES`·`EDGE_BYTES`. 넘치면 범위 Node 먼저, 그다음 층마다 차례로 넣고 남은 수와 명령), 적용 안 된 prepared 요청(`pending` 범주의 앞 5개, 중요 값·`stale` 이유·사람 줄 포함), 상세를 읽는 명령(`details.values`: 고칠 값만 읽는 `get KEY --path /content/FIELD`. 텍스트 끝 줄은 `schema proposal --example`과 `types --content TYPE`을 먼저 적는다). `paths`는 파일마다 등록 여부·연결 Node·다스리는 규칙과 판단(`rules_for_path_query`), `nodes`는 Node마다 revision과 연결된 content 규칙의 한 줄 모양을 더한다. 설계 지연은 같은 보고의 `lag` 범주에서 옮긴다(`designLag{status, nodes, top, details}`와 텍스트·`--summary`의 `Design lag:` 한 줄). 생성 문서가 있으면 `generatedDocs{documents, paths, open, openCount, details}`(같은 보고의 `docs` 범주)와 `Generated docs …` 한 줄. `task`의 Node에는 `lag`(`{key: [terms]}`)와 `boundCodeChanged`(`design_lag.bound_code_changed`)를 붙이고 텍스트는 `WRITE_DESIGN` 줄과 ` [lag: … not in code]`·` [bound code changed since last check]` 표식을 낸다. 판단은 각 Core 함수가 하고 여기서는 모으기만 한다 작업과 알림 집계를 함께 싣고 같은 세션의 상태 재확인은 요약을 사용한다. | `session_start`(`task`: `scope.task`와 글에 적힌 파일 경로), `task_text`(`lag`, `moved`), `task_signals`, `design_lag_summary`, `lag_line`, `generated_docs_summary`, `generated_docs_line`, `DOCS_SHOWN`, `WRITE_DESIGN`, `LAG_SHOWN`, `usual_lifecycle`, `session_start_text`(`summary=True`면 `context --summary`: 규칙·색인·수와 게이트 줄만), `approval_summary`(`config --summary`와 공용), `ai_first_call`(decider `ai`일 때 묶음의 `aiFirstCall`: 결정을 첫 호출에 싣는 `change --ai-decide`·`finish --ai` 줄. 묶음의 `decisionsReport`는 decisions 범주의 `reportLine`), `PENDING_SHOWN`, `KEPT_SHOWN`(묶음의 `importantKept`: 사람의 결정을 기다리는 유지한 중요 값 수와 최근 몇 개, 텍스트에서는 open-items 요약 앞),  `INDEX_BYTES`, `EDGE_BYTES`, `TITLE_CHARS`, `REASON_CHARS`, `VALUE_CHARS` | 읽기: 스냅샷과 `open_items_from`이 읽는 기록, `type-catalog.json`. 쓰기 없음 | `apply_engine`(`check_documents`), `content_validation`, `core.query`(`LAYERS`, `shape_line`, `artifact_path`), `core.resources`(`schema_directory`), `drift`(`project_option`), `model_store`, `open_items`(`open_items_from`, `summary_report`, `summary_text`, `lag_names`), `design_lag`(`bound_code_changed`), `rule_scope`(`rules_for_path_query`, `scope_index`), `important`(`important_entries`), `generated_docs`(`generated_artifacts`); lazy: `ai_decisions`(`configured_decider`) | `cli.query`(context, `config --summary`) |
| [`code/test_runs.py`](../src/inspan/code/test_runs.py) | 세션이 보고한 테스트 실행 기록과 freshness 선택 `coverage`는 changeSetIds·nodeIds·artifactIds·observations·designHash를 고정한다. 같은 불변 실행을 명시한 각 변경에서 읽으며 설계·소스·테스트 현재성을 검사한다. | `record_test_run`(선택 `summary.failures`: 세션이 보고한 실패 테스트 이름, 종료 코드 0이면 거부), `list_test_runs`, `test_run_evidence`(`--test-run`이 인용한 실행의 근거 필드), `runs_from`(읽지 못한 기록은 `issues`), `node_test_states`(Node마다 최신 실행·`regression`·`lastPassedRunId`·`failures`: open-items `tests`), `run_order`(실행 순서 `finishedAt`·`recordedAt`·ID), `run_targets`(ChangeSet 없는 fix는 `extra` Node만; 테스트 코드가 없으면 `no_test_code`), `parse_counts`(출력에 든 node:test·pytest·unittest·vitest·Jest 요약의 합, ANSI 색 무시, 하나라도 맞지 않으면 None), `summaries`(요약마다 개수), `TestRunError` | 읽기: 모델, 관찰, `test-runs/*`, 이력. 쓰기: `test-runs/tr_*.json` | `apply_engine`, `artifact_observation`, `core.resources`, `history`, `model_store`, `record_order` | `cli.main`, `implementation_check`, `design_overview`, `gui.api`, `erasure`(import 없음, `test-runs/` 파일 삭제), `open_items`(`runs_from`, `node_test_states`) |
| [`code/outside_commits.py`](../src/inspan/code/outside_commits.py) | 세션 밖 커밋 판정: 최신 관찰 뒤의 커밋이 파일을 확인되지 않은 바이트로 바꿨는가. 그 파일의 바이트가 최신 관찰의 지문(`request.file.sha256`)과 같은 커밋(확인한 작업을 하네스·사람이 커밋한 것)은 `commits`에서 빠진다(`_commits_checked`). 관찰 경로가 `outside` callable로 받아 쓰기 gate 안에서 부른다(Core는 Git을 읽지 않는다) | `committed_outside`(`commits`, `committedAt`, `keys`), `OUTSIDE_NOTE`, `OUTSIDE_NOTE_LOOP`, `OUTSIDE_NOTE_AI`(AI 결정 모드: 기록된 결정(`basis` `user_explicit`·`source_explicit`)을 깬 부분만 새 변경으로 되돌리고 테스트를 돌린 뒤 한 줄 `--ai`로 남긴 것과 되돌린 것을 기록하고 사람에게 알린다. `OUTSIDE_NOTE`·`OUTSIDE_NOTE_LOOP`는 되돌리지 않고 보고) | 읽기: 관찰 기록, Git(`rev-list`, `ls-files --eol`, `cat-file`: HEAD와 관찰 뒤 커밋마다의 파일 blob). 쓰기: 없음 | `artifact_observation`(`observation_records`), `drift`(`app_repository`), `git_read` | `cli.apply`, `cli.finish`, `cli.fix`, `cli.history` |
| [`code/design_lag.py`](../src/inspan/code/design_lag.py) | 설계 지연: Node가 적은 식별자 중 anchor 커밋(committed ChangeSet마다 `committedAt` 직전 커밋 전부와 HEAD)의 코드에는 있었고 live 코드에는 없으며 `x-notInCode`로 인정하지 않은 것. corpus는 등록 Artifact가 있거나 있었던(committed ChangeSet이 만들거나 옮긴 경로) 최상위 폴더 아래 역할 `source`·`config`(또는 그 확장자의 `asset`) 파일이고 숨김·서드파티·migration 폴더, 심볼릭 링크, 2 MB 넘는 파일을 빼고 파일 전체를 문법별로 주석을 지워 읽는다(`strip_comments`, live와 anchor가 같은 규칙). `git grep -l -w -F`가 찾은 파일만 읽고, 첫 anchor 뒤로는 `git diff --raw`로 바뀐 파일만 보며 blob은 한 번씩 읽는다. Git이 없거나 등록 폴더가 없으면 `off`, ChangeSet 직전 커밋이 없는 얕은 clone은 `off`(`GIT_SHALLOW`), 예산(모든 Git·파일 읽기)을 넘기면 `partial`(찾은 것만). 관찰·binding·테스트 실행·영향 검토는 읽지 않는다 | `vanished`(`nodes`, `history`, `budget_ms`), `edit_vanished`(편집 하나가 live 코드에서 없앤 식별자와 그것을 적은 Node, `history`; 운영체제의 절대·상대 경로를 앱 기준 `/` 경로로 바꾼 뒤 범위·HEAD 조회), `JournalTimes`(캐시를 쓰지 않는 트랜잭션 인덱스의 `committedAt`과 ChangeSet 기록: hook용 이력), `bound_code_changed`(`CODE_RELATIONS` 파일의 최신 관찰에 `file_changed`가 있는 Node: 게이트 밖 신호), `anchors`, `artifact_paths`, `strip_comments`, `syntax`, `code_words`, `corpus_file`, `MAX_FILE_BYTES`, `CORPUS_ROLES` | 읽기: 앱 파일, Git(`rev-list --timestamp HEAD`, `rev-parse`, `grep`, `ls-tree`, `diff --raw`, `cat-file --batch`), 트랜잭션 인덱스(`write=False`), ChangeSet 기록, 관찰 기록. 쓰기: 없음 | `model_store`(`transaction_index`, `decode_json`, `safe_path`), `not_in_code`, `drift`(`app_repository`, `code_role`, `registered_suffixes`), `git_read`, `scanner`(`THIRD_PARTY_FOLDERS`, `in_migration_folder`); lazy: `artifact_observation`, `history` | `open_items`, `session_start`(`bound_code_changed`), `claude_hook`, `gui.api`; lazy: `cli.history`(`observation_lag`) |
| [`code/git_read.py`](../src/inspan/code/git_read.py) | 읽기 전용 Git runner(허용 명령: `grep`은 `-O`·`--open-files-in-pager` 거부, `stdin`은 `cat-file --batch`의 객체 이름. 사용자 설정 위치를 정하는 셋을 뺀 `GIT_*` 환경 변수 제거, 타임아웃(기본 30초, `timeout`으로 줄임. `repository_layout`도 받는다)). 사용자의 Git 설정을 그대로 읽는다 | `git_read`, `repository_layout`, `repository_context`, `resolve_commit`, `worktree_status`, `lock_tracked`, `history_evidence`, `unsafe_repository`, `GitError` | 읽기: Git 메타데이터 | 없음 | `git_integration`, `drift`, `implementation_check`, `design_overview`(`GitError`), `open_items`(`GitError`), `claude_hook`(`GitError`, `repository_layout`), `cli.main`(`repository_layout`), `scanner`, `merge_guard`, `design_lag` |
| [`code/merge_guard.py`](../src/inspan/code/merge_guard.py) | 선택 병합 가드: post-merge·post-commit(병합 커밋만) hook 설치(없는 파일만, 저장소 밖 `core.hooksPath`면 쓰지 않음), CI 워크플로 텍스트(managed 프로젝트면 머지 게이트 `open-items --fail-on merge --no-ledger` 단계와 전체 이력 체크아웃 `fetch-depth: 0` 포함, `project.MERGE_GATE`. `init --preset loop`는 `cli.setup.write_ci_workflow`가 파일로 쓴다), 병합 직후 검사와 복구 명령 출력(중복 Node key의 rekey, 중복 Artifact path의 병합. 항상 종료 코드 0) | `install_guard`, `ci_snippet`, `run_post_merge`, `post_merge_lines`, `hook_script`, `hook_command` | 읽기: 모델(validate, `repair --check`), `config.json`(`guard ci`의 managed 여부), Git(`rev-parse`, `ls-files`, `check-ignore`). 쓰기: hook 파일 둘(`O_EXCL`, 0755) | `git_read`, `model_store`, `project`; lazy: `model_repair`, `validate` | `cli.main`(guard, hook git-post-merge), `cli.setup`(`ci_snippet`, `CI_PATH`: loop init) |
| [`code/git_integration.py`](../src/inspan/code/git_integration.py) | 완료 ChangeSet과 기존 커밋의 귀속 연결 기록·조회 | `get_git_status`, `record_git_link`, `get_git_links`, `get_node_git_links`, `summarize_git_links`, `git_link_records` | 읽기: `git-links/*`, 이력, manifest, Git. 쓰기: `git-links/<chg>/gl_*.json` | `apply_engine`, `core.resources`, `git_read`, `history`, `model_store`, `record_order` | `cli.main`(git, trace --git), `drift`, `view_renderer` |

#### 출력

| 파일 | 역할 | 주요 함수·클래스 | 읽고 쓰는 것 | import | 쓰이는 곳 |
| --- | --- | --- | --- | --- | --- |
| [`report/view_renderer.py`](../src/inspan/report/view_renderer.py) | View 하나를 Markdown/독립 HTML로 렌더(`compact`: 목차·앵커·배지 없는 간결 Markdown). 생성 문서 모드(`generated`: 간결 Markdown, 첫 줄 `GENERATED_NOTICE`, `.claude/rules`면 `paths:` frontmatter, 연결 커밋과 `sourceHash`의 `gitLinks` 제외). 공유 HTML 골격과 escape 헬퍼 제공 | `render_view`(read gate 안에서 `render_snapshot`), `render_snapshot`, `rule_paths`(View Node `content.appliesTo`를 `rule_scope.scope_of`처럼 읽은 쓸 수 있는 glob의 순서 유지 합집합), `GENERATED_NOTICE`, `html_page`, `FORMATS`, `TEXT`, `LANGUAGES`, `DOCUMENT_CSP`, `DOCUMENT_STYLE`, `_linked_commits`, `markdown_text`, `compact_markdown_text`(닫히지 않는 backtick 묶음·끝 `\`도 escape), `plain_text` | 읽기: 스냅샷, `git-links`, 이력 | `core.query`, `rule_scope`(`scope_of`), `git_integration`, `report.tokens`, `history`, `model_store`, `validate` | `cli.main`(render), `generated_docs`(`render_snapshot`, `rule_paths`), `report.renderer`, `gui.export`, `gui.server`, `source_report`(`html_page`) |
| [`report/generated_docs.py`](../src/inspan/report/generated_docs.py) | 생성 문서: 표지(`inspan:generated view=…`)가 있는 등록 파일의 바이트를 View 렌더링으로 쓰고 관찰한다. 상태 판정 순서 `invalid` → `orphan` → `missing` → `current`·`unrecorded` → `stale`(기준선 관찰의 SHA) → `unwritten`(기준선 관찰 없음) → `edited`. 기준선은 지금 Artifact(`basis.artifactHash`)로 남긴 관찰뿐이라 표지 전 관찰은 세지 않는다. 쓰기 gate 하나 안에서 판정·재확인(`GENERATED_DOC_CHANGED`)·교체(없는 폴더 생성, 링크·비정규 파일 거부, sibling 임시 파일 fsync·`os.replace`, 운영체제가 지원하는 권한 비트 유지: `fchmod`가 없으면 임시 경로 `chmod`, 실패 시 descriptor·임시 파일 정리)·렌더 SHA를 대조하는 `observe_generated`(쓴 뒤 바뀌면 기록 없이 `GENERATED_DOC_CHANGED`). `edited`는 acknowledgement(person `reason`, AI decider의 `ai_decision`)가 있어야 쓰고 `designChange`로 남긴다 | `STATES`, `WRITES`, `GeneratedDocError`, `generated_artifacts`, `render_document`, `doc_state`, `write_generated_docs`, `edit_words`, `baseline`, `written_by_core`(렌더 없이 기준선 관찰과 SHA 비교: `written`·`unwritten`·`edited`), `hand_edited`, `_replace_file` | 읽기: 스냅샷, 관찰 이력, 앱 파일. 쓰기: 생성 문서 파일, 그 관찰(`artifact-observations/`) | `artifact_model`(`generated_marker_issue`, `path_key`), `artifact_observation`(`observe_generated`, `acknowledgement`·`acknowledgement_arguments` 등), `file_fingerprint`, `model_store`, `core.query`, `validate`, `view_renderer` | `cli.render`(lazy), `open_items`(`doc_state`, `edit_words`, `generated_artifacts`), `session_start`(`generated_artifacts`), `claude_hook`(lazy `generated_artifacts`, `hand_edited`, `written_by_core`) |
| [`report/renderer.py`](../src/inspan/report/renderer.py) | design-status 보고서. 섹션 블록 → Markdown/HTML, Mermaid/SVG 다이어그램. 「남은 일」 표는 `tests`(실행 결과, 회귀 표시)·`unguarded`(규칙 type)·`pending`(준비 파일과 상태)·`lag`(Node와 용어)·`docs`(경로·상태) 행도 그린다 처리할 일 합계에서 decisions를 제외하고 AI 활동 알림·주의 기록 미리보기를 별도 표시한다. | `render_report`, `parse_options`, `report_identity`, `KINDS`, `DIAGRAMS`, `SUMMARY_NODES`, `FILE_ROWS`, `REPORT_STYLE`, `_sections`, `_open_items`, `_mermaid`, `_svg_full`, `_svg_summary` | 읽기: 스냅샷과 `collect`가 읽는 기록 | `core.query`, `design_overview`, `design_quality`(`broad_relations`, `BROAD_NODE_FILES`), `graph_layout`, `report.tokens`, `model_store`, `open_items`(`CATEGORIES`), `report.text`, `view_renderer`; lazy: `apply_engine` | `cli.main`(report), `gui.server`, `gui.export`, `source_report`(`REPORT_STYLE`) |
| [`report/text.py`](../src/inspan/report/text.py) | 보고서 언어별 문구 표(설계 품질 규칙 메시지의 언어별 문장 `ruleMessages`, 남은 일 범주 이름 `openCategories` 포함) | `TEXT`, `LANGUAGES` | 없음 | 없음 | `report.renderer`, `cli.main`(`--lang` choices) |
| [`core/request_summary.py`](../src/inspan/core/request_summary.py) | 승인 화면의 쉬운 요약: 준비 요청의 작업을 Node 키·제목, 관계 문장, 승인 이유로 적는다(30줄 상한). 언어는 `INSPAN_LANG`·`LC_ALL`·`LC_MESSAGES`·`LANG` 순 | `plain_summary`, `Names`(`read`, `of` = 이미 읽은 ModelQuery로), `summary_language`, `operation_counts`, `operation_kind`, `operation_line`, `required_lines`(`important_change` 규칙은 `important_words`로 키·경로·이전 값 -> 새 값·종류·`why`를 적는다), `important_words`, `TEXT` | 읽기: `Names.read`가 모델(ModelQuery). 쓰기 없음 | lazy: `core.query`(`ModelQuery`) | `cli.main`(`confirm_interactively`), `gui.pending`, `gui.approve` |
| [`report/design_overview.py`](../src/inspan/report/design_overview.py) | 한 스냅샷의 전체 설계 상태 집계(보고서와 GUI 개요 공용). 호출자가 read gate를 잡는다 | `collect`, `options`, `DEFAULT_OPTIONS`, `_layers`, `_relations`, `_impact`, `_content_schemas`, `_observations`, `_test_runs`, `_drift`, `_final`, `_implementation`, `_open_items`, `_traces`, `rests_on_reach`(기능 추적의 위쪽 탐색을 꺼낸 함수. `rests_on_reach(query, statuses)`가 Edge를 한 번 읽고 `reach(node_id, via=None)`을 돌려준다. `statuses`에 든 상태의 Edge 가운데 `related_to`가 아니고 `to`가 스냅샷의 Node인 것을 `from`에서 `to`로 너비 우선으로 따라간다. `_traces`는 `('confirmed',)`로 부르고 `collect`의 바이트는 그대로다. GUI의 위쪽 도달도 같은 함수다), `_recent` | 읽기: 스냅샷, 관찰, test-run, `reviews/*`, Git(drift·남은 일), 이력 | `apply_engine`, `artifact_observation`, `content_validation`, `core.query`, `design_quality`, `drift`, `git_read`, `graph_layout`, `graph_traversal`, `history`, `implementation_check`, `model_store`, `open_items`(`open_items_from`), `test_runs`, `validate`(`check_snapshot`, `compact_detached`) | `report.renderer`, `gui.overview`, `gui.find`(`options`), `gui.reach`(`rests_on_reach`) |
| [`report/graph_layout.py`](../src/inspan/report/graph_layout.py) | 7-레이어 열 배치(barycenter sweep 2회, 동률은 key 다음 Node ID 순서, 교차 증가 시 key 순서 유지, 열 접기, 파일 열) | `layout`, `file_column`, `crossings`, `LAYERS`, `OTHER`, `SWEEPS` | 없음 | 없음 | `report.renderer`, `design_overview`, `gui.api` |
| [`report/tokens.py`](../src/inspan/report/tokens.py) | `palette.json`에서 CSS 토큰 생성, WCAG 대비 검사, 레이어 이름 | `render_css`, `load_palette`, `layer_names`, `check_contrast`, `contrast_failures`, `contrast`, `mix`, `LANGUAGES`, `SCOPES` | 읽기: `gui/palette.json` | 없음 | `view_renderer`, `report.renderer`, `gui.api`, `tools/build_tokens.py` |

#### GUI 서버

| 파일 | 역할 | 주요 함수·클래스 | 읽고 쓰는 것 | import | 쓰이는 곳 |
| --- | --- | --- | --- | --- | --- |
| [`gui/server.py`](../src/inspan/gui/server.py) | `inspan gui` HTTP 서버. Host/Origin/토큰 검사(문서 렌더 라우트는 `Sec-Fetch-Site`), 정적 허용 목록, 보안 헤더, 라우팅 표(경로와 메서드를 함께 맞춘다. 검토 쓰기 셋·승인 대기 결정 둘·사후 검토 둘은 `--read-only`가 아닐 때만 표에 든다), 오류→HTTP 매핑, `CORE_GATE`와 기다리지 않는 쓰기 게이트 `WRITE_GATE` | `serve`, `make_server`, `App`(`routes`, `report_payload`, `report_options`, `rendered`, `bulk`(= `ctx.bulk`), `follow_ledger`(자동으로 찾은 장부: 요청마다 `CORE_GATE` 안에서(`/api/status` 제외, `FOLLOW_SECONDS`에 한 번까지) `places_stamp`가 바뀌면 다시 찾아 `ctx.bulk`를 새 판으로 바꾼다. `--ledger`면 하지 않는다. 시작 때 뺀 짝이 다시 골라지면 장부 없이 두고 `ledger_left_out`과 뺀 줄을 다시 낸다)), `left_out_line`, `pair_stats`, `FOLLOW_SECONDS`, `PreviewHandoff`(미리보기 확인 요청(`X-Inspan-Preview: check`)이 렌더한 문서를 같은 주소의 프레임 요청에 한 번 넘겨 문서를 한 번만 렌더), `Handler`(`_dispatch`, `_api`, `_static`, `_document`, `_body`(JSON 객체만 받아 POST 핸들러에 넘긴다), `_gate`, `_write`(`WRITE_GATE`를 기다리지 않고 잡은 뒤 `_gate`), `_api_allowed`, `_host_ok`, `send_error` = 표준 라이브러리가 디스패치 전에 내는 요청 줄 오류도 JSON 오류 봉투로), `Server`(`request_queue_size = 128`: 연결 수락 전 backlog, `handle_error`: 끊긴 클라이언트 연결은 traceback 없이 닫음), `http_status`, `error_for`, `ApiError`, `WriteRoute`, `CORE_GATE`, `WRITE_GATE`, `CONFLICT_CODES`, `HTTP_STATUS`, `CSP`, `DOCUMENT_HEADER_CSP`, `STATIC` | 읽기: 번들 `gui/static`, 자동 장부면 `ledger_find`가 찾는 폴더(stat, 바뀌었을 때만 JSON). 쓰기: 직접 없음(`/api/export`는 `gui.export`에, 기본으로 켜지는 검토 쓰기 셋은 `gui.sessions`에, 승인·적용·거부는 `gui.approve`에, 사후 검토 수락·rollback 준비는 `gui.deferred`에 위임) | `cli.main`, `cli.common`(`with_action`: 오류 본문의 `action`·`retryable`), `cli.setup`(`found_lines`), `core.query`(`NotFoundError`), `core.resources`, `gui.api`, `gui.approve`, `gui.deferred`, `gui.export`, `gui.find`, `gui.focus`, `gui.history`, `gui.lens`, `gui.overview`, `gui.pending`, `gui.review`, `gui.sessions`, `gui.source`, `gui.steps`, `gui.structure`, `ledger_find`, `project`, `report.renderer`, `view_renderer` | `cli.main.run`(lazy) |
| [`gui/api.py`](../src/inspan/gui/api.py) | HTTP와 무관한 읽기 API. 라우트별 payload, 스냅샷 캐시, 이력 캐시 | `GuiContext`(`export_dir`, `work_dir`, `edit`, `port`, `gui_options` = 이 서버를 다시 띄우는 `inspan gui` 옵션: `--port`, 준 `--export-dir`·`--work-dir`, `--read-only`), `ModelCache`(`refresh`, `probe`, `current`; `change_paths` = ChangeSet 파일 경로. 검토 세션의 상태 판정에 쓴다), `HistoryCache`(`HistoryQuery` 하나를 snapshotHash·`history_signature`로 보관), `signature`, `records_signature`(`RECORDS`; `NESTED_RECORDS`인 `reviews`는 후보 폴더까지), `history_signature`, `check_export_dir`, `check_work_dir`(`--work-dir`에 같은 규칙. 폴더가 아닌 것이 있는 경로와 상위 경로가 폴더가 아닌 경로도 거부한다), `canvas_layout`, `project_payload`(`gui.edit`, `gui.workDir`), `validation_status`(`/api/project`와 `/api/review/summary`가 같이 쓰는 `passed`·`failed`), `status_payload`, `edges_payload`(층 쌍 `from`·`to`, `limit`·`offset`, `gui.groups`), `search_payload`, `node_detail`(`gui.designLag{status[, reason], terms}`: 이 Node의 `design_lag.vanished`, 캐시한 이력, 예산 `LAG_BUDGET_MS`, 실패하면 `unavailable`. 목록마다 앞 `DETAIL_ROWS`(200)행과 모든 행의 수 `gui.lists`, Edge는 연결 탭 순서 `_detail_edges`; `gui.neighborSummaries`: 실은 연결 이웃의 `brief`), `node_list`(`/api/nodes/{id}/list`: 상세 목록 `DETAIL_LISTS` 하나의 한 쪽), `brief`(summary, 없으면 content.description 첫 문장. 160자), `impact_payload`(앞 200행과 `gui.lists.impact`), `related_payload`, `code_targets_payload`, `broken_payload`, `broken_summary`, `history_list`(`limit`·`offset` 쪽), `history_counts`, `history_trace`, `history_diff`, `quality_payload`, `repair_commands`, `repair_line`(복원·discard를 `apply --approve`까지 한 줄로, `REPAIR_FOLDER`), `views_payload`, `view_payload`, `artifacts_payload`, `artifact_payload`, `drift_payload`, `open_items_payload`(`/api/open-items`: 두 묶음, `who`·`category`·`offset` 쪽), `ledger_questions_of`(서버 장부의 질문: 캐시한 대응표의 `questions_from_map`. 없으면 `off`, 마지막 찾기가 고르지 못했으면 그 까닭), `work_row`, `flag`, `integer`, `json_body`(서버가 응답 본문을 만드는 인코더 한 곳. `gui.server._json`이 보내는 바이트와 `gui.focus`가 16,384바이트 상한을 재는 바이트가 같다), `MAX_AGE`, `WATCHED`, `RECORDS`, `EDGE_LIST`, `SEARCH_LIMIT` | 읽기: 관리 폴더 stat 서명, 스냅샷, 미완료 저널, 저널 인덱스(구조 검증 실패 때만, 저장 없음), 이력, 앱 파일·Git(Core 경유). 쓰기 없음 | `apply_engine`(`ApplyError`), `artifact_observation`, `code_targets`, `core.query`, `design_quality`, `drift`, `graph_layout`, `gui.search`, `report.tokens`, `history`, `implementation_check`, `ledger_find`, `ledger_sources`, `model_repair`, `model_store`, `open_items`, `test_runs`, `validate`; lazy: `gui.overview`(`_bulk_documents`) | `gui.server`, `gui.overview`, `gui.review`(`validation_status`, `signature`, `integer`, `EDGE_LAYERS`, 그리고 `_choice`·`_edge_layers`), `gui.sessions`(`check_work_dir`, `integer`, `REPAIR_FOLDER`), `gui.focus`(`json_body`, `integer`, 그리고 `_choice`), `gui.find`, `gui.lens`(`json_body`, `integer`), `tools/benchmark_gui.py`, `gui.export`(import 없음, `GuiContext` 객체를 인자로 받음), `gui.source`, `gui.history`, `gui.pending`(`json_body`), `gui.approve`(`json_body`), `gui.structure` |
| [`gui/overview.py`](../src/inspan/gui/overview.py) | `/api/overview`(전체 플로우 탭이 그리는 만큼 자른 답: 카드마다 `CARD_ROWS` 10행), `/api/bulk`(장부 진행 상태와 장부 카드 둘의 목록 첫 쪽과 수. 대응표와 배치 표는 보내지 않는다), `/api/bulk/nodes/{id}`, `/api/bulk/sections/{id}`, 출처 보고서. `collect` 결과 캐시(옵션 세트 4개, 60초) | `OverviewCache`(`get` = 보고서 sourceHash에 쓰는 `collect` 그대로, `display` = `binding_display`를 더한 화면용), `binding_display`(제안 바인딩만 있는 파일 `suggestedImplements`·`suggestedVerifies`와 확정 커버리지 수; 보고서 해시에 넣지 않음), `overview_view`(답을 카드의 행 수로 자른다: 빈 곳이 있는 기능 `feature_gaps`·`trace_rows`, 제안 Edge의 층 쌍 `suggested_pairs`, 접은 경고 `folded_warnings`: `inspan validate`처럼 스키마 없는 Node 줄은 하나로, suggested Edge 줄은 빼고 센다; 기능 행렬 전체와 층마다의 Node ID, `recentChanges`는 보내지 않는다), `repair_view`, `overview_payload`(구조 검증 실패 때 `gui.repair`), `BulkCache`(`get`, `status`, `cited_refs`), `bulk_payload`(읽지 못하면 예외), `bulk_read`(장부·색인을 읽는 단계의 오류만 「읽을 수 없음」으로 가른다. 시작 검사와 라우트가 같이 쓴다), `bulk_answer`(라우트: 읽을 수 없으면 200 `gui.unavailable` `ledger_unreadable`에 CLI의 오류 객체, 저장소 오류와 다른 단계의 오류는 그대로), `first_rows`·`bulk_lists`(장부 카드의 행과 수를 `/api/find`와 같은 함수 `gui.find.find_list`로 한 스냅샷에서 만든다), `bulk_node_payload`, `bulk_section_payload`, `bulk_source_map`, `bulk_search_sources`, `source_report_payload`, `cited_refs`(구역으로 풀리지 않는 Node 연산 `sourceRefs`; `ledger.citation_targets`가 있으면 그것으로 푼 ref는 뺌), `NODE_ACTIONS`, `CARD_ROWS`, `LIMIT` | 읽기: 스냅샷, 기록 폴더 서명, 살아 있는 ChangeSet(`ledger._changes`·`_citing_changes`) | `bulk_input`, `cli.check`(`SUGGESTED`), `cli.main`(`UNMAPPED`, `error_envelope`), `core.query`, `design_overview`, `gui.api`, `implementation_check`(`binding_counts`, `EXPECTED`), `ledger`, `model_store`, `source_report`, `validate`(`check_snapshot`); lazy: `gui.find`(`find_list`), `gui.source`(`unavailable`: 장부 없는·읽지 못한 `/api/bulk`의 말) | `gui.server`, `gui.export`(lazy `bulk_source_map`; `Currency`는 `OverviewCache` 객체를 받음), `gui.search`(lazy `bulk_search_sources`), `gui.review`(`_bulk_documents`: `--ledger`·`--index` 문서를 `--root`까지 적용해 읽는 한 곳), `gui.find`(`bulk_source_map`: `kind=ids`의 문서 행 목록, `OverviewCache.display`: `kind=ids`의 목록), `gui.source`(`_bulk_documents`, `_root_args`: 장부와 색인을 읽는 한 곳, `--root` 인자, `NODE_ACTIONS`: Node 연산의 인용, 서버의 `BulkCache`: 같은 대응표) |
| [`gui/search.py`](../src/inspan/gui/search.py) | `/api/search` 통합 검색(GUI 전용, `inspan search`와 다른 결과). Node(key·title·summary·content 값)·등록 파일(경로·파일 이름·단위 이름)·문서 구역(경로·제목)을 NFC·casefold 부분 문자열로 찾고, 모든 단어 일치를 앞에, 일부 일치를 뒤에 둔다. 행마다 일치 이유 snippet 하나 | `search`, `scan`, `snippet`, `match_ranges`, `cut`, `query_terms`, `content_leaves`, `node_entries`, `file_entries`, `section_entries`, `SearchIndex`(`tables`: 모델 generation·장부/색인 파일 stat이 바뀔 때만 다시 만듦), `Entry`, `shown`, `fold`, `KINDS`, `TOP`, `PAGE`, `MAX_TERMS`, `SNIPPET` | 읽기: 캐시된 스냅샷(`ModelQuery`의 nodes·edges·artifacts), 장부 대응표(`bulk_source_map`), 장부·색인 파일 stat. 쓰기 없음 | `model_store`(`StoreError`); lazy: `gui.overview`, `gui.history`(`records`: 검색 묶음 `change`) | `gui.api`, `gui.review`(`_stat`), `gui.source`(`_stat`) |
| [`gui/steps.py`](../src/inspan/gui/steps.py) | `/api/steps`. L1 레인의 단계 추출(steps·상태 머신·목록), `next`, L3 하위 흐름, `watchPaths`·`nodePath`로만 단계에 붙인 링크·파일, 기대는 Node(`dependents`)와 단계마다 따로 따라간 `stepDependents`. 레인마다 따로 계산하고, 단계를 못 읽은 레인은 `broken`을 달되 링크는 그대로 따라간다 | `steps_payload`, `steps_flows`, `extract`, `station`, `anchor`, `anchors`, `step_dependents`, `FlowError`, `LANE_TYPES` | 읽기: 캐시된 스냅샷. 쓰기 없음 | `validate` | `gui.server`, `gui.structure`(`lane`, `dependents`, `StepIndex`, `broken_lane`, `broken_record_lanes`, `read_steps`, `FlowError`, `LANE_TYPES`) |
| [`gui/structure.py`](../src/inspan/gui/structure.py) | `/api/structure*`. 구조 탭: 업무 흐름(L1 레인)을 업무 단계 탭 순서(`flow_order`)로, 흐름마다 기대는 Node 수와 type별 수, 흐름 하나의 단계별·흐름 전체 묶음(깊이 1 박스, 더 깊은 Node는 박스의 `below`), 흐름의 `nodes`와 박스의 `below`가 여는 목록(`structure_rests`, 수를 센 행 그대로), 하위 흐름, 앞뒤 흐름, 어느 흐름에도 기대지 않는 Node. 단계 추출과 기대는 Node 걷기는 `gui.steps`를 그대로 쓴다. 층별 보기는 층·type별 Node 목록. 스냅샷마다 층 표와(첫 흐름 요청 때) 흐름 표를 캐시하고 모든 답을 16,384바이트 안에 맞춘다 | `structure_flows`, `structure_flow`, `structure_rests`, `structure_unassigned`, `structure_layers`, `structure_layer`, `structure_area`, `structure_node`, `structure_index`, `StructureIndex`, `flow_order`, `natural`, `summary`, `STRUCTURE_BYTES`, `PAGE` | 읽기: 캐시된 스냅샷, 번들 type 카탈로그. 쓰기 없음 | `gui.api`, `core.query`, `core.resources`, `gui.focus`, `gui.steps`, `model_store` | `gui.server` |
| [`gui/pending.py`](../src/inspan/gui/pending.py) | `/api/pending`. `design/`와 그 바로 아래 폴더에서 아직 적용되지 않은 준비 요청(`inspan change`의 `NAME.prepared.json`)을 찾아 요약, 작업 수, 승인 여부, 복사할 `inspan apply … --approve` 한 줄(사람이 남긴 같은 요청의 승인이 있으면 `--approval FILE`로 적용하는 줄)을 싣는다. 적용됨·낡음·고쳐짐·거부됨(옆 승인 파일의 거부가 이 요청을 막음, `prepared_requests.rejection_of`)·다른 프로젝트·다른 종류·읽을 수 없음·너무 큼은 이유로 센다. 이름 4,000개, 파일 100개, 16,384바이트 상한. `gui.edit`를 싣는다 | `pending_payload`, `command`, `approval_path`, `read_decision`, `reusable`, `rejected`, `waiting`, `load`, `kept`, `is_prepared`, `when`, `REASONS`, `REUSED_VIA`, `PENDING_BYTES`, `DECISION_BYTES` | 읽기: 준비 파일, 목록에 오를 요청 옆의 승인 파일(있을 때만, 64KiB까지), 캐시된 스냅샷, 낡음 판정의 읽기 gate(`request_holds`). 쓰기 없음 | `apply_engine`(`validate_contract`, `request_holds`, `ApplyError`), `prepared_requests`(`decision_path`, `rejection_of`), `gui.api`, `gui.sessions`, `model_store`, `request_summary` | `gui.server`, `gui.approve` |
| [`gui/approve.py`](../src/inspan/gui/approve.py) | 승인 대기 카드의 검토 패널과 사람의 결정. `GET /api/pending/item`(모든 서버): 요청 하나의 쉬운 요약(`plain_summary`), 작업 줄, 승인 이유, 영향 후보, 경고, 단계 변화, requestHash, 옆 승인 파일, `canAct`·`blockedBy`(`repair`, `approval_file`: 승인이 필요한 요청인데 GUI가 쓸 수 없는 승인 파일), `canReject`(승인 파일 자리가 비었을 때만), 기본 이름(`git config user.name`), 터미널 한 줄. `POST /api/pending/apply`·`/reject`(`--read-only`면 없음, `WRITE_GATE`): 준비 파일을 다시 읽어 requestHash가 본 것과 다르면 409 `REQUEST_CHANGED`, 더는 기다리지 않으면 409 `NOT_PENDING`(이유), erasure·repair면 409 `TERMINAL_ONLY`. 승인이 필요하면 `approvedVia: gui` 승인 기록을 승인 파일 자리에 배타 생성한 뒤(이 requestHash에 사람이 남긴 `gui`·`interactive_tty` 승인이 있으면 그것을 쓰고, 다른 파일이면 409 `APPROVAL_EXISTS`, 덮어쓰지 않는다) Core의 `apply_changeset`으로 적용한다. 거부는 `status: rejected` 기록(선택 `reason`)만 쓴다 | `item_payload`, `apply_pending`, `reject_pending`, `waiting_request`, `locate`, `blocked_by`, `can_reject`, `DecisionError`, `OPERATIONS_SHOWN`, `IMPACTS_SHOWN`, `ITEM_BYTES` | 읽기: 준비 파일과 옆 승인 파일, 캐시된 스냅샷. 쓰기: 승인 파일 자리의 새 파일(배타 생성), 적용은 Core가 저널로 | `apply_engine`(`apply_changeset`, `timestamp`), `cli.apply`(`git_user_name`, `repairs_in`), `cli.common`(`write_output_bytes`, `encode_json`, `error_envelope`), `core.query`(`NotFoundError`), `gui.api`(`json_body`), `gui.pending`, `model_store`(`StoreError`), `request_summary` | `gui.server` |
| [`gui/deferred.py`](../src/inspan/gui/deferred.py) | 승인 대기 카드의 사후 검토 섹션. `GET /api/deferred`(큐 10행), `POST /api/deferred/accept`(수락 기록, `reviewedVia: gui`), `POST /api/deferred/rollback`(rollback 요청을 `design/rollback-<chg8>[-N].prepared.json`에 씀). POST 둘은 `--read-only`면 없다 | `deferred_block`, `deferred_payload`, `accept_deferred`, `rollback_deferred`, `SHOWN` | 쓰기: `change-reviews/`(Core 경유), `design/rollback-*.prepared.json` | `change_review`, `rollback`, `cli.apply`(`git_user_name`), `cli.common` | `gui.server`, `gui.pending`(`deferred`) |
| [`gui/review.py`](../src/inspan/gui/review.py) | `/api/find?kind=suggested_edges`, `/api/review/summary`, `/api/review/edges/{id}`. 제안 Edge 검토 큐의 읽기 쪽. 검토 레인 (from 층, to 층, 유형)과 허브(to Node)로 묶어 일곱 정렬 키로 고정한 순서, Edge마다의 영향 이득(그 Edge 하나만 확정으로 바꾼 목록을 `ModelQuery.impact`의 `edges` 인자로 넘겨 센다), 반대 방향 Edge, 그 Edge 하나의 확정이 확정 Edge들과 닫는 순환(`closesCycle`: `impact(from)`에 to가 있는지), 레인별 수와 진행, `canPrepare`(검증 상태와 `cycle_path`로 찾은 확정 순환), Edge를 만든 ChangeSet과 그 근거 구역(`--ledger`가 있을 때만 구역 이름과 묶음 대체 근거, 코드는 파일·단위 이름까지). 전파·순환 판정을 따로 구현하지 않는다. `ModelCache` generation마다 한 번, 두 부분으로 계산한다: 레인 수치와 `canPrepare`는 그 세대의 첫 요청이 영향 탐색 없이(`current`), 이득·`closesCycle`·순서는 첫 목록·근거 요청이(`ranked`). 보기 넷은 작업 폴더의 기록(`gui.sessions.WorkState`)으로 나눈다(`_split`): 열림·다시 준비 필요 세션이 쥔 Edge는 상태와 무관하게 `batched`, 보류가 유효한 제안 Edge는 `deferred`이고 둘 다 큐·배지·레인의 `remaining`에서 빠진다. 작업 폴더가 바뀌면 나누기와 순서만 다시 하고 영향 탐색은 다시 하지 않는다. `reach=<dir>.<target>.<node>` 인자는 끊김 하나의 검토 입구다. 그 끊김까지의 경로(`gui.reach.Reach.path`)에 있는 제안 Edge의 행만 대상에 가까운 것부터 준다. 이 인자는 `pair`·`type`·`node`와 함께 받지 않고 정해진 꼴 하나에만 맞춰 보며, 이 인자가 없는 답은 바이트가 그대로다 | `find_payload`, `summary_payload`, `edge_payload`, `ReviewIndex`(`current`, `_split`, `ranked`, `impact_now`, `gain`, `closes_cycle`, `reverses`, `row`, `ordered`, `creator`, `source_tables`), `review_index`, `current_index`, `evidence`, `impact_ids`, `lane_of`, `lane_id`, `lane_key`, `creating_changesets`, `read_changes`, `content_error`, `REVIEW_BATCH_MAX`(`gui.sessions`의 값), `PAGE`, `REASON_CHARS`, `SECTION_LIMIT`, `UNIT_LIMIT`, `KINDS`, `VIEWS`, `VIEW_STATUS`, `EDGE_TYPES`, `FIND_ARGS`, `REACH`, `REACH_ALONE` | 읽기: 캐시된 스냅샷(`ModelQuery`), `changes/*.json`(read gate; generation의 첫 근거 요청 때 한 번), `--ledger`·`--index` 문서(generation마다 한 번, 그 사이 파일 stat이 바뀌면 다시; 읽지 못한 결과는 두 파일의 내용이 원인일 때만 같은 키로 보관: `content_error`). 쓰기 없음 | `bulk_input`(`whole_file_ids`), `core.query`(`NotFoundError`, `InputFileError`), `gui.api`, `gui.overview`, `gui.reach`(`reach_index`, `Reach`), `gui.search`, `gui.sessions`(`work_state`, `REVIEW_BATCH_MAX`), `ledger`, `model_store`, `proposal_compiler`(`cycle_path`, `cycle_edges`) | `gui.server`, `gui.find`(`find_payload`로 넘기기, `current_index`의 레인 수, `KINDS`, `FIND_ARGS`, `NODE_ID`), `gui.source`(`change_batches`, `content_error`), `gui.history`(`read_changes`) |
| [`gui/focus.py`](../src/inspan/gui/focus.py) | `/api/focus/node/{id}`, `/api/focus/node/{id}/group`. 판정 줄의 표시(`marks`)에는 열린 충돌 기록 수 `disputed`(`conflict_record.conflict_index`)도 있다. 연결 탭의 읽기 쪽: Node 하나에서 한 걸음 떨어진 연결을 묶음으로 답한다. 방향은 `ModelQuery.impact`와 같다(`from`이 `to`에 기댄다). 위쪽(`up`)은 그 Node가 `from`인 Edge를 `to`의 층으로, 아래쪽(`down`)은 그 Node가 `to`인 Edge를 `from`의 층으로 묶고, 그 뒤에 등록 파일의 바인딩을 관계별 코드 묶음으로 둔다. `related_to`는 방향이 없어 위쪽의 한 묶음이다. 거절된 Edge, 자기 자신을 잇는 Edge, 끊긴 Edge, 읽을 수 없는 레코드는 어느 묶음에도 넣지 않고 `left`에 센다. 판정 줄의 표시는 따로 정하지 않고 Core의 규칙을 따른다: `isolated`는 `design_overview`의 규칙, `suggestedOnly`는 `design_quality`의 `node.suggested_only`, `missing`은 Config `implementation.layers` 층의 Node에 확정 implements 바인딩이 없을 때와 L6 Node에 verifies 바인딩이 없을 때다(`condition`이 붙은 파일은 세지 않는다. managed 프로젝트는 verifies도 확정만 센다: `confirmed_only`). Node 응답의 본문은 16,384바이트를 넘지 않는다. 넘으면 글자를 먼저 줄이고 그다음에 행을 줄이며, 수는 줄이지 않고 무엇을 줄였는지 `cut`에 적는다. 코드 묶음의 폴더 행은 서버가 만든다(`_code_tree` 한 곳이 `folder_tree`를 부른다). 폴더 나무는 묶음마다 요청당 한 번 만들고, 행 수를 줄일 때는 `tree_rows`로 그 나무에서 행만 다시 고른다. 코드는 파일 경로와 단위 이름까지만 싣고 파일 내용과 줄 번호는 싣지 않는다. 펼친 코드 묶음의 행은 바인딩 하나이고 그 바인딩이 가리키는 Node의 부분(`nodePath`, 없으면 null)을 120자까지 싣는다. 같은 파일의 같은 단위를 한 Node의 두 부분에 건 바인딩은 이 값만 다른 두 행이다. 펼친 쪽은 50행과 65,536바이트(`gui.find.LIST_BYTES`)까지이고, 넘치면 글자를 `CUT_CHARS` 단계로 줄이고 `cut`에 적는다 | `focus_node`, `focus_group`, `FocusIndex`(`current`, `node_rows`, `file_rows`, `groups`), `focus_index`, `folder_groups`(= `tree_rows(folder_tree(items), most)`), `folder_tree`, `tree_rows`, `implementation_layers`, `confirmed_only`, `marks`(Node 하나의 표시. 판정 줄과 `gui.find`의 목록이 함께 쓴다), `binding_status`, `counted_bindings`, `review_entry`, `FOCUS_BYTES`, `GROUP_ROWS`, `PAGE`, `KEY_CHARS`, `NODE_PATH_CHARS`, `CUT_CHARS`, `ELLIPSIS`, `ELAPSED_ROOM`, `SIDES`, `GROUPS`, `CODE_RELATIONS`, `VERDICT_RELATIONS`, `EXPECTATIONS`, `STATUSES`, `GROUP_ARGS` | 읽기: 캐시된 스냅샷(`ModelQuery`의 nodes·edges·artifacts·config·broken과 `incomplete`)뿐이다. 작업 폴더, 장부, 앱 파일은 읽지 않는다. `FocusIndex`는 모델 스냅샷마다 첫 Focus 요청이 Edge와 Artifact를 한 번씩 훑고 Core의 `node_coverage`(`missing` 판정)를 한 번 불러 만들고, `ModelCache.generation`이나 스냅샷 해시가 바뀌면 버린다. 다른 라우트는 이 색인을 만들지도 읽지도 않는다. 행의 순서는 요청마다 그 Node의 것만 정한다. 쓰기 없음 | `core.query`(`LAYERS`), `gui.api`, `implementation_check`(`DEFAULT_LAYERS`, `node_coverage`, `binding_counts`, `EXPECTED`, `SPEC_LAYER`); lazy: `gui.find`(`LIST_BYTES`, `list_cut`) | `gui.server`, `gui.find`, `gui.reach`(`marks`, `focus_index`, `counted_bindings`), `gui.lens`(`folder_tree`, `tree_rows`, `CUT_CHARS`, `FOCUS_BYTES`), `gui.source`, `gui.history`, `gui.structure`(`FOCUS_BYTES`, `ELAPSED_ROOM`, `ELLIPSIS`, `KEY_CHARS`) |
| [`gui/find.py`](../src/inspan/gui/find.py) | `/api/home`, `/api/find`. 모델 전체를 수로 답하고 그 수가 여는 목록을 한 쪽씩 답하는 읽기 쪽이다. `home_payload`는 매트릭스 96칸(층 7행과 깨진 레코드 행 × 층 7열과 코드 관계 5열)과 런처 7개의 수만 싣는다. `find_list`는 라우트의 모든 `kind`를 받는다: `suggested_edges`는 `gui.review.find_payload`로 그대로 넘기고, `nodes`·`features`·`rules`·`files`·`gaps`·`workflows`·`suggested`·`broken`·`ids`·`reach`는 여기서 답하고, `documents`·`batches`·`questions`는 `gui.source`, `changes`는 `gui.history`의 행으로 같은 쪽 나누기와 자르기를 한다(`documents`와 `changes` 런처가 그 둘을 연다). `reach`는 도달 사다리의 수와 끊김이 여는 목록이고 `gui.reach.Reach.members`가 사다리와 같은 집합을 준다. `workflows`는 행마다 그 업무의 아래쪽 도달 수와 끊김 수를 싣고 `breaks`(`some`·`none`)로 좁힌다. `workflows` 런처의 수는 끊김이 있는 업무 수다. 수와 그 수가 여는 목록을 같은 함수가 내므로(`HomeIndex.members`, `rule_nodes`) 둘이 다를 수 없다. 세는 규칙은 Core의 것이다. 층 칸은 연결 탭과 같은 방향으로 센다(`rests_on`: 행의 Node가 `from`이고 `to`가 열의 층). 코드 칸과 표시는 `gui.focus`의 `binding_status`와 `marks`다. '없음'은 Core가 기대를 정한 칸(`implements` 열의 Config `implementation.layers` 층, `verifies` 열의 L6)에서만 센다. 규칙의 판정 수는 `rule_scope.files_for_rule_query`의 `coverage` 그대로다. 깨진 레코드 행의 칸에는 수가 없다. 층 열이 세지 않는 Edge 유형은 `MATRIX_EXCLUDED_TYPES`(`related_to`) 한 곳에 있고 칸과 칸의 검토 입구가 함께 읽는다. 목록의 머리는 같은 수를 내는 CLI 명령 하나를 `GuiContext.cli`로 만들어 싣고, 없으면 null이다. 인자는 고정된 목록과 ID 꼴과 범위로만 검사한다. Home 본문은 16,384바이트, 목록 한 쪽은 50행과 65,536바이트를 넘지 않는다. 넘치는 쪽은 글자를 줄이고 `cut`에 적으며(`list_cut`), 행마다 바인딩을 싣는 도달 목록의 파일 쪽은 그다음에 행의 바인딩을 `BINDING_STEPS`(3, 1)로 줄인다. 그래도 들지 않으면 보내지 않는다. 코드는 파일 경로와 단위 이름까지만 싣는다 | `home_payload`, `find_list`, `HomeIndex`(`current`, `members`, `rule_nodes`, `rule_files`), `home_index`, `rests_on`, `review_entries`, `changes_number`, `overview_items`, `MATRIX_EXCLUDED_TYPES`, `OPEN_SECTION_STATES`, `LAUNCHERS`, `KIND_ARGS`, `KINDS`, `FIND_ARGS`, `HOME_ROWS`, `HOME_COLUMNS`, `MARKS`, `GAPS`, `ITEMS`, `FILE_JUDGEMENTS`, `HOME_BYTES`, `LIST_BYTES`, `PAGE`, `KEY_CHARS`, `ID_CHARS`, `PATH_CHARS`, `UNIT_CHARS`, `PATTERN_CHARS`, `BINDINGS_MAX`, `BINDING_STEPS`, `list_cut`, `MATCHED_MAX`, `BREAKS` | 읽기: 캐시된 스냅샷과 그 위의 `FocusIndex`, 같은 스냅샷의 `gui.reach.ReachIndex`(업무의 도달 수와 `kind=reach`). 칸의 검토 입구는 작업 폴더의 세션·보류 기록(`gui.review`의 요약), `documents` 런처와 문서 행의 목록은 서버의 장부·색인(`BulkCache`의 대응표), `kind=ids`는 `OverviewCache`의 수치, ChangeSet 행의 목록은 `gui.api`가 읽는 이력이다. `HomeIndex`는 모델 스냅샷마다 첫 Home 요청이나 첫 목록 요청이 만들고 `ModelCache.generation`이나 스냅샷 해시가 바뀌면 버린다. 규칙과 파일을 맞춰 보는 일은 그 스냅샷의 첫 `rules`·`files` 목록이 한 번 한다. 답을 만드는 동안 모델이 바뀌면 답을 다시 만들어(많아야 3번, 그래도 바뀌면 `STORE_BUSY`) 답 하나가 스냅샷 하나의 것이게 한다. 다른 라우트는 이 집계를 만들지도 기다리지도 않는다. 쓰기 없음 | `core.query`(`LAYERS`, `NotFoundError`), `design_overview`(`options`), `gui.api`, `gui.focus`, `gui.overview`, `gui.reach`, `gui.review`, `history`(`HistoryError`), `implementation_check`(`binding_counts`), `model_store`(`StoreBusyError`), `rule_scope`; lazy: `gui.source`, `gui.history` | `gui.server`, `gui.focus`(lazy: `LIST_BYTES`, `list_cut`), `gui.lens`(`home_index`, `_file_row`, 글자 상한, `BINDING_STEPS`, `list_cut`), `gui.source`·`gui.history`(`_of_one_snapshot`, `document_nodes`, `list_cut`, `FILE_ID`, `NODE_ID`, 글자 상한), `gui.overview`(lazy) |
| [`gui/reach.py`](../src/inspan/gui/reach.py) | Node 하나의 도달: 아래쪽(이 Node에 기대는 것)과 위쪽(이 Node가 기대는 것)을 층마다 센다. 아래쪽은 `ModelQuery.impact_tree(id, include_suggested=True)`(`inspan impact <id> --include-suggested`의 탐색) 그대로이고, 위쪽은 `design_overview.rests_on_reach`를 `('confirmed',)`와 `('confirmed', 'suggested')`로 두 번 부른다. 앞의 것이 확정 부분, 뒤의 것에만 든 Node가 제안 부분이다. 끊김은 도달한 Node 가운데 `gui.focus.marks`의 `missing`이 있는 것이고(판정 줄과 Home 빈틈 목록 `kind=gaps&gap=missing`과 같은 함수) 위쪽에서 L0은 끊김이 아니다. Home 매트릭스의 `verifies` 열 '—'는 `verifies`가 빠진 L6 Node와 같은 집합이고, `implements` 열은 제안 바인딩만 있는 Node를 '—'가 아닌 ◌로 센다. 사다리의 수와 `kind=reach` 목록은 `Reach.members` 한 함수가 낸다. 대상에서 도달한 Node까지의 경로는 아래쪽이 Core의 `viaEdgeIds`, 위쪽이 `via` 사슬이다 (같은 두 Node 사이의 Edge가 여럿이면 ID가 가장 작은 것). 위쪽 제안 부분 Node의 깊이와 사슬은 `ReachIndex.beyond`가 `impact_tree`의 둘째 탐색처럼 대상과 확정 부분의 Node를 그 깊이에서 출발점으로 삼아 정한다. 그래서 경로가 제안 Edge로 확정 부분의 Node에 들어가지 않는다. 집합은 `rests_on_reach`의 것 그대로다. 끊김 행의 검토 입구가 그 경로의 제안 Edge 수를 싣는다 | `ReachIndex`(`current`, `reach`, `upward`, `beyond`, `step`, `bound`, `marks`, `workflow_numbers`), `reach_index`, `Reach`(`members`, `missing`, `numbers`, `path`, `review`, `closing`), `Entry`, `node_row`, `break_row`, `reached_row`, `DIRS`, `BASES`, `MARKS`, `FOLLOWED`, `UP_STATUSES`, `NOT_BREAKS`, `BREAKS_MAX`, `REACH_KEPT`, `WORKFLOW_LAYER` | 읽기: 캐시된 스냅샷(`ModelQuery`의 nodes·edges·artifacts·config)과 같은 스냅샷의 `FocusIndex`. `ReachIndex`는 스냅샷마다 하나이고(`FocusIndex`와 같은 열쇠) 위쪽 탐색 두 개, 물은 표시, 마지막으로 물은 도달 16개(`REACH_KEPT`), 모든 업무의 수를 보관한다. 쓰기 없음 | `core.query`(`LAYERS`), `design_overview`(`rests_on_reach`), `gui.focus` | `gui.find`, `gui.review`(`reach_index`, `Reach`), `gui.lens` |
| [`gui/lens.py`](../src/inspan/gui/lens.py) | Focus 렌즈의 읽기 쪽. `GET /api/focus/node/{id}/reach`(한 방향의 사다리와 앞의 끊김 10개), `GET /api/focus/rule/{id}`(규칙 하나의 범위를 `rule_scope.files_for_rule_query`가 판정한 그대로: 패턴, 범위 문제, 판정 수, 어긋난 파일, 판정하지 못한 파일의 폴더 행), `GET /api/focus/file/{id}`(등록 파일 하나: 단위 이름, 층별로 묶인 Node, 그 경로를 다스리는 규칙 = `rules_for_path_query`, 곧 `inspan rules --path`), `GET /api/focus/file/{id}/group`(그 답의 묶음 하나를 50행씩). 파일이 모델에 없는 Node를 `follows`·`deviates`로 가리키면 Core가 그 경로의 규칙을 답하지 못하므로 `rules`는 null이다. 답은 16,384바이트를 넘지 않는다. 넘치면 글자를 `CUT_CHARS` 단계로 먼저 줄이고 그다음에 목록의 행을 20·12·6·3·0으로 줄이며 `cut`에 적는다. 묶음 라우트의 쪽은 50행과 65,536바이트까지이고 글자를 줄인 뒤에도 넘치면 `rules` 쪽은 행의 바인딩을 `gui.find.BINDING_STEPS`로 줄인다. 수는 줄이지 않는다. 코드는 경로와 단위 이름까지만 싣는다 | `focus_reach`, `focus_rule`, `focus_file`, `focus_file_group`, `FOCUS_BYTES`, `PAGE`, `ROW_STEPS`, `DEVIATES_ROWS`, `PATTERNS_MAX`, `ISSUES_MAX`, `FOLDERS_MAX`, `UNITS_MAX`, `RULES_MAX`, `GROUP_ROWS`, `PROBLEM_CHARS`, `FILE_GROUPS`, `FILE_GROUP_ARGS` | 읽기: 캐시된 스냅샷 하나(답마다 `ctx.cache.current()`를 한 번 부른다), 같은 스냅샷의 `ReachIndex`와 `HomeIndex`(규칙과 파일을 맞춰 본 `ScopeIndex`, 규칙마다의 `rule_files`). 쓰기 없음 | `artifact_model`(`JUDGED`), `core.query`(`LAYERS`), `gui.api`, `gui.find`, `gui.focus`, `gui.reach`, `rule_scope` | `gui.server`, `gui.source`·`gui.history`(`_fitted`, `_target`) |
| [`gui/source.py`](../src/inspan/gui/source.py) | 출처의 읽기 쪽. `GET /api/focus/node/{id}/source`(카드의 출처 줄 = 그 Node를 만든 ChangeSet을 기대한 배치, 마지막 ChangeSet 줄, 출처 렌즈: 그 Node의 연산이 인용한 구역, 묶인 Artifact의 연산만 인용한 구역, 행마다 `best`를 단 추정 출처를 문서별로), `GET /api/focus/doc/{id}`(색인 문서 하나: 구역 상태 수 = `inspan bulk map --file`, 열린 구역, 층별 Node, 배치와 질문, 같은 경로의 등록 파일), `GET /api/focus/batch/{id}`(입력 배치 하나: `inspan bulk status`의 상태, ChangeSet의 실행 상태(이력을 읽을 수 없으면 `historyError`), 구역, 만든 Node, 질문, 가정), `GET /api/focus/file/{id}/doc`(등록 파일 경로의 색인 문서)와 그 묶음 라우트, `/api/find`의 `documents`·`batches`·`questions` 행과 Home의 `documents` 런처 수. 수는 모두 `ledger.source_map` 그대로이고 ChangeSet → 배치 규칙은 `gui.review.change_batches` 하나다. 답은 16,384바이트, 170행, 문서 묶음 20개 이하이고 넘치면 글자(`CUT_CHARS`), 그다음 행(6·3·1·0)을 줄인다. 수는 줄이지 않는다 | `SourceIndex`, `Tables`, `source_index`, `tables_of`, `unavailable`, `focus_source`, `focus_source_group`, `focus_doc`, `focus_doc_group`, `focus_batch`, `focus_batch_group`, `focus_file_doc`, `batch_of_change`, `documents_numbers`, `list_entries`, `list_title`, `checked`, `page_answer`, `focus_steps`, `focus_cut`, `PARTS`, `DOC_GROUPS`, `BATCH_PARTS`, `BATCH_STATES`, `STATES`, `ROW_STEPS`, `GROUPS_MAX`, `BATCH_GROUPS`, `TEXT_CHARS` | 읽기: 서버의 장부·색인 두 파일(`--ledger`·`--index` 또는 자동으로 고른 판; 요청마다 stat, 바뀌었을 때만 다시 읽음), 캐시된 스냅샷, 같은 스냅샷의 ChangeSet 기록(`gui.history.records`), 이력 표(`gui.history.table_of`). `SourceIndex`가 대응표를 서버의 `BulkCache`(`get`)에서 받아 표와 함께 스냅샷·두 경로·두 파일의 stat 키로 보관한다(대응표는 스냅샷마다 한 번). 쓰기 없음 | `bulk_input`(`whole_file_ids`), `core.query`(`LAYERS`, `NotFoundError`), `gui.api`, `gui.find`, `gui.focus`, `gui.lens`, `gui.overview`(`_bulk_documents`, `_root_args`, `NODE_ACTIONS`, `BulkCache`), `gui.review`, `gui.search`, `history`(`HistoryError`), `ledger`, `model_store`(`StoreError`); lazy: `gui.history` | `gui.server`, `gui.find`(lazy: 목록 셋과 `documents` 런처), `gui.history`(`batch_of_change`, `page_answer`, `focus_steps`, `focus_cut`), `gui.overview`(lazy) |
| [`gui/history.py`](../src/inspan/gui/history.py) | 이력의 읽기 쪽. `GET /api/focus/change/{id}`(이력 항목 하나 = `inspan trace`: 승인자와 방법, requestHash, 실행 상태와 시도, `reverts` 연결, 엔터티·동작별 연산과 대상의 지금 모습, 경고, 기대한 배치)와 그 묶음 라우트, 카드의 마지막 ChangeSet 줄(그 Node의 레코드를 쓴 가장 새 committed 항목), `/api/find`의 `changes` 행(`HistoryQuery.list_changes`, `node`면 `inspan log --node`), ChangeSet 기록에서 Node를 만든 ChangeSet 표(`Records`)와 검색 묶음 `change`의 레코드 | `Records`, `records`, `HistoryTable`, `table_of`, `last_write`, `focus_change`, `focus_change_group`, `changes_entries`, `change_row`, `changes_title`, `request_hash`, `approval_of`, `target_row`, `operation_groups`, `ENTITIES`, `ACTIONS`, `WRITES`, `STEP`, `GROUPS_MAX`, `ROW_STEPS`, `TEXT_CHARS`, `ID_CHARS`, `CHANGE_GROUP_ARGS`, `CHANGE_TITLES` | 읽기: `gui.api._history`의 `HistoryQuery`(이력 상태마다 한 번 모든 쪽을 읽어 `HistoryTable`로 보관; Node로 거른 목록은 Core의 역할 탐색을 그 상태에서 한 번), `changes/*.json`(read gate, 스냅샷마다 한 번). 쓰기: 없음(`HistoryQuery`가 `cache/transactions-index.json`을 `/api/history`처럼 갱신한다) | `core.query`(`NotFoundError`), `gui.api`, `gui.find`, `gui.focus`, `gui.lens`, `gui.review`, `gui.source`, `ledger`, `model_store`(`decode_json`, `project_access`) | `gui.server`, `gui.find`(lazy: 목록 `changes`), `gui.search`(lazy `records`), `gui.source`(lazy `table_of`, `last_write`, `records`) |
| [`gui/sessions.py`](../src/inspan/gui/sessions.py) | 검토 큐의 쓰기 쪽: 준비한 배치(세션)와 보류 기록. `POST /api/review/sessions`·`/api/review/defers`·`/api/review/sessions/{id}/abandon`(`--read-only`로 띄운 서버에는 없음)과 `GET /api/review/sessions[/{id}]`(모든 서버). 본문의 모든 필드를 먼저 검사하고, 항목 검사 여섯 가지(없음·중복·revision·상태·겹침·순환)에 걸린 것을 409 `REVIEW_BLOCKED` 하나에 담는다. 통과하면 검토 Proposal → `compile_proposal` → `prepare_apply`를 거친 뒤에만 세션 폴더를 만든다. 세션 상태 다섯 가지는 읽을 때마다 계산한다. 작업 폴더의 기록은 카드와 상태가 읽는 필드의 타입이 맞을 때만 기록으로 읽고, 링크로 놓인 세션 폴더·`defers`·기록 파일은 읽지 않는다. 응답은 파일을 쓰기 전에 만든다. 승인·적용을 하지 않고 `approval.json`을 읽지도 쓰지도 않는다. 세션 ID는 서버만 만든다 | `create_session`, `abandon_session`, `save_defers`, `sessions_payload`, `session_payload`, `parse_batch`, `parse_defers`, `blocked_items`, `cycle_blocks`, `review_proposal`, `commands`, `card`, `session_state`, `prepared_holds`, `session_notes`, `session_record`, `abandon_record`, `defers_record`, `record_moment`, `WorkFolder`(`refresh`: 요청마다 목록만 읽고 새 파일이나 크기·시각이 바뀐 파일만 다시 읽는다. `latest` = (Edge ID, revision)마다 유효한 보류 기록, `defers_refused`), `WorkState`(`sessions`, `held`, `deferred`, `ignored`), `work_state`, `ReviewError`(오류 본문에 `blocked`·`cycle`·`sessionId`·`folder`·`at` 등을 더 싣는다), `node_keys`(순환의 Node ID 옆에 싣는 키), `utc_now`, `new_token`, `session_name`, `defer_name`, `REVIEW_BATCH_MAX`, `BATCH_DECISIONS`, `DEFER_MAX`, `DEFER_FILES_MAX`, `HOLDING_STATES`, `SESSION_STATES`, `APPROVER_PLACEHOLDER`, `NOTE_CHARS`, `SESSION_FILES` | 읽기: 캐시된 스냅샷(`ModelQuery`, `ModelCache.change_paths`), 열린 배치의 `prepared.json`(`request_holds`), 작업 폴더의 `session.json`·`abandon.json`·`defers/*.json`. 쓰기: `<work_dir>/<세션 ID>/`(배타 `mkdir`)와 그 안의 `draft`·`proposal`·`plan`·`prepared`·`session`·`abandon`(.json), `<work_dir>/defers/*.json`. 모두 배타 생성이고 고쳐 쓰지 않는다. 모델 레코드는 쓰지 않는다(compile·prepare가 Core의 파생 캐시만 쓴다) | `apply_engine`(`prepare_apply`, `describe_stale`, `request_holds`), `cli.main`(`CLIError`, `encode_json`, `write_output_bytes`), `core.query`(`NotFoundError`), `core.resources`(`SCHEMA_VERSION`), `graph_traversal`(`confirmed_dependencies`), `gui.api`, `model_store`(`StoreError`), `proposal_compiler`(`compile_proposal`, `CompileError`, `cycle_path`, `cycle_edges`) | `gui.server`, `gui.review`, `gui.pending`(`work_state`, `HOLDING_STATES`) |
| [`gui/export.py`](../src/inspan/gui/export.py) | 문서 저장(`POST /api/export`)과 저장본 현재성. `--read-only`로 띄운 서버의 유일한 디스크 쓰기다 | `export_document`, `exports_payload`(`budget`, `pending`, `index`, `warnings`, `gui.sourceMap`), `target_path`, `load_index`(읽을 수 없는 색인은 빈 색인이 아니라 `problem`. 저장은 쓰기 직전에 다시 읽어 그때는 색인을 건너뛴다), `Currency`(`state`, `lookup`, `remember`, `source_hash`: 모델 상태마다 한 번 계산), `INDEX`, `EXTENSIONS`, `CURRENCY_LIMIT` | 쓰기: `<export_dir>/<path>`(배타 생성), `<export_dir>/.exports.json`(`atomic_write`) | `cli.main`, `gui.api`(`MAX_AGE`, `records_signature`), `model_store`, `report.renderer`, `source_report`, `view_renderer`; lazy: `apply_engine`, `gui.overview` | `gui.server` |

### 6.2 GUI 패키지와 정적 파일

`src/inspan/gui/`는 wheel의 `inspan.gui` 패키지 데이터다. 빌드 단계가 없는 ES module이다.

| 파일 | 역할 | 부르는 API / 쓰는 저장 | 쓰이는 곳 |
| --- | --- | --- | --- |
| [`gui/__init__.py`](../src/inspan/gui/__init__.py) | 패키지 표식(palette와 static을 package-data로 싣기 위함) | 없음 | `core.resources.resource_directory('gui')` |
| [`gui/palette.json`](../src/inspan/gui/palette.json) | 레이어 표시 이름과 접근성 대비 검사의 입력 | 없음 | `report.tokens.load_palette` |
| [`static/index.html`](../src/inspan/gui/static/index.html) | 단일 페이지 골격. `meta inspan-token`(서버가 치환), 상단 바, 연결(`#view-focus`: 가운데 자리를 연결 화면 `#focus-screen`과 목록 `#find-screen`이 번갈아 쓴다)/전체 플로우(+`#ov-drawer`, `#ov-harness`)/업무 단계/문서/검토(`#view-review`, 탭 `#nav-review`) 다섯 `<main>` | `/tokens.css`, `/app.css`, `/app.mjs` | `gui.server`(`/`, `/index.html`) |
| [`static/app.mjs`](../src/inspan/gui/static/app.mjs) | 부트스트랩과 연결 탭 컨트롤러. hash 라우팅(`readHash`. 뒤로·앞으로·링크로 읽는 주소는 `readAddress`: 함께 숨은 컨트롤의 키보드를 보이는 제목으로), 첫 탭 가운데의 두 화면(`showCenter`: 연결 화면, 목록), 가운데 위 막대의 Node·Edge 수와 깨진 레코드 수(`loadProject`), 목록 열기(`openList`, `openBroken`, `openBrokenPath`), 검색 상자 연결(`setupSearch`: 고른 파일, ChangeSet, 문서는 `wiring.mjs` `openSearchAddress`로 그 화면을 연다), `readHash`가 읽는 연결 탭의 주소(`#focus/node/<id>/source`, `#focus/doc|batch|change/<id>`도 연결 화면 `FocusScreen.openRoute`로 간다), `selectNode`(어디서 고른 Node든 연결 화면에서 연다), `followTarget`(연결 화면이 옮겨 간 Node에 상세를 맞춘다. 파일 화면에서 연 Node는 구현 탭에서 그 파일을 표시한다), `openReview`(답이 적은 검토 탭 주소를 연다. 끊김의 검토 입구가 아는 두 Node의 이름은 `review.knowNames`로 건넨다), 좁은 창의 두 부분(`setMobileTab`), 상세 동기화, `reloadAll`(검토 탭에는 `review.reload()`, 연결 화면에는 `focus.reload()`). 부품 사이의 규칙은 `wiring.mjs`의 함수에 페이지의 요소를 넘겨 부른다. 검토 탭은 `ReviewScreen`에 요소와 콜백만 넘긴다 | `/api/project`(페이지가 직접 묻는 것은 이것 하나다) | `index.html` |
| [`static/search.mjs`](../src/inspan/gui/static/search.mjs) | 상단 검색 상자 `SearchBox`(combobox + 그룹 listbox). 그룹·줄 구성(`searchLines`: Node, 파일, 구역, ChangeSet, Edge 그룹. 펼친 구역의 첫 줄은 그 문서다. `headText`), 강조(`markParts`, `sliceRanges`, `labelRanges`), 옛 결과 잠금(`ResultGuard`: 기다리는 Enter는 Esc·초점 이동·선택에 버린다), 최근에 연 Node(`recentAdd`·`recentRead`·`recentWrite`, 프로젝트마다 따로 `useProject`·`recentKey`; `remember`·`forget`은 페이지가 `wiring.mjs` `reportOpened`로 알린다; 라벨은 그 Node를 마지막으로 연 때의 것이고 다시 열 때 고쳐진다. 목록이 바뀌면 `onRecent`로 페이지에 알리고, 대상이 없는 연결 탭이 같은 목록 `recent`를 보인다), 등록 파일 행을 고르면 그 파일 화면을 연다(`openFile`. 펼치는 것은 문서 구역 행뿐이다). ChangeSet 행은 그 ChangeSet 화면(`openChange`), 구역의 문서 줄은 문서 화면(`openDocument`), Edge 행은 출발 Node를 연결 렌즈로 연다(`choose`, 들어온 길 `search`). Edge의 상태는 기호와 말이다(● 확정, ◌ 제안, ✕ 거절됨: `dom.mjs`의 `STATUS_MARK`·`edgeStatus` 한 표를 Focus와 목록도 쓴다. `snippetInPlace`: 근거는 발췌로만 보인다), 모델을 다시 읽은 뒤 다시 묻기(`invalidate`), 실패한 요청(`ResultGuard.failed`, `showFailed`의 다시 시도 행, 페이지가 부르는 `retry`) | `/api/search`, localStorage `inspan:search-recent:<프로젝트 루트>` | `app.mjs`, `wiring.mjs` |
| [`static/bulk.mjs`](../src/inspan/gui/static/bulk.mjs) | `/api/bulk`의 하나뿐인 로더 `BulkLoader`(`loadBulk`, 보관한 답을 버리는 `dropBulk`). 동시에 온 요청은 하나로 합치고, 답은 `gui.snapshotHash`가 같은 동안 다시 쓰며, 실패한 답은 남기지 않는다(`ledger_unreadable`인 200 답도 오류로 거절하고 남기지 않는다, `unreadable`). `force`는 이미 가고 있는 요청의 답을 받지 않고 그 뒤에 한 번 더 읽는다 | `/api/bulk` | `app.mjs`(「모델이 바뀌었습니다」에서 `dropBulk`만), `overview.mjs`(문서에서 모델로 카드·하네스) |
| [`static/source.mjs`](../src/inspan/gui/static/source.mjs) | 출처 쪽 순수 함수와 그리기. 구역 제목(`heading`), 인용 나누기(`splitRef`), 상세의 출처 탭(`renderSource`), 펼치면 원문을 읽는 구역 줄(`sectionBlock`) | `/api/bulk/sections/{id}` | `detail.mjs`, `review-evidence.mjs` |
| [`static/api.mjs`](../src/inspan/gui/static/api.mjs) | fetch 래퍼. 토큰 헤더, 오류 봉투 → `ApiError`, GET 30초/쓰기 60초 타임아웃, busy 코드 GET만 최대 5회 재시도, `latest` 채널 abort | meta 토큰 | 모든 화면 모듈 |
| [`static/detail.mjs`](../src/inspan/gui/static/detail.mjs) | Node 상세 `DetailPanel`(머리의 설계 지연 배지 `lagBadge`: `gui.designLag.terms`가 있을 때만. 요약 머리 `brief`·수 줄, 8탭, LRU 20, lazy 탭, 두 인스턴스 가능). 내용 구획·연결 묶음(`edgeGroups`)·이웃 행은 접히고 펼친 것은 Node마다 남는다(`openSet`). 깨진 레코드는 기록·연결·이력 3탭. 이력 탭은 20개씩 넘기고 줄을 펼치면 trace 요약과 diff를 함께 읽는다. 카드의 명령은 보이는 줄을 출력하는 `gui.shown`을 따르고, 승인 사유는 `reasonLabel`·`approvalReason`이 규칙·사유 코드를 화면 언어 라벨로 바꾼다. `slot` 옵션으로 받은 요소를 편집 자리(`editSlot()`)에 세운다(검토 탭의 근거 패널; 없으면 빈 자리표시). 앞 200행만 실은 목록은 제목에 `gui.lists`의 전체 수를 쓰고 「더 보기」(`moreRows`)가 다음 쪽을 화면의 작업 사본(`workingCopy`·`appendPage`)에 붙인다. 캐시는 서버의 첫 답 그대로라 붙인 행은 다른 Node·새 모델이면 사라지고, 쪽의 `snapshotHash`가 다르면 붙이지 않고 다시 읽는다(`reloadNode`). 읽는 중인 쪽은 버튼이 아니라 목록마다(`paging`) 기억해, 탭을 다시 그려도 같은 쪽을 두 번 붙이지 않는다 | `/api/nodes/{id}`, `/api/nodes/{id}/list`, `/api/broken`, `.../impact`, `.../code-targets`, `/api/bulk/nodes/{id}`, `/api/history?limit=&offset=`, `/api/history/{chg}`, `/api/history/{chg}/diff`, `/api/quality`, localStorage `inspan:content-view` | `app.mjs`, `overview.mjs`, `review.mjs` |
| [`static/content.mjs`](../src/inspan/gui/static/content.mjs) | Node content 구조 보기(값 모양별 레이아웃, 상태 기계 묶음). `fold`면 최상위 구획을 `<details>`로 접고 한 줄 미리보기(`sectionPreview`)를 단다. `content.x-conflicts`는 맨 위 충돌 블록(`conflictBlock`)으로 그리고, 항목의 열림·닫힘·읽지 못함(`conflictStates`)은 Core `read_conflicts`의 규칙을 따른다 | 없음 | `detail.mjs`, `review-evidence.mjs` |
| [`static/overview.mjs`](../src/inspan/gui/static/overview.mjs) | 전체 플로우 `OverviewScreen`. 카드마다 `CARD_ROWS` 10행(`capped`)이고 행은 한 줄이다. 레이어 구조(`ladderRows`), 기능 추적(빈 곳이 있는 기능, `traceCounts`, `gapWords`), 남은 일(`work`: `open-items.mjs`의 `OpenItemsCard`, 깨진 레코드 바로 뒤), 장부 카드 둘(`/api/bulk`가 보낸 목록 `documents`, `questions`, `assumptions`의 첫 쪽, `bulkView`. 질문과 가정은 한 카드이고 질문 상태는 `questionState`), 최근 변경(목록 `changes`의 첫 10행), 모델 점검(`attentionLines`, `splitAttention`), 제안 Edge(층 쌍 10개, 결정은 검토 탭), 서랍. 수와 "전체 N ›"은 이름만 넘겨 연결 탭의 목록을 연다(`list`, `openItem`). 문서, 입력 묶음, ChangeSet은 연결 탭의 그 화면을 연다(`focusLink`, `openFocus`). 모델 점검의 제안 Edge 줄은 같은 화면의 카드로 내려간다(`revealCard`). 뒤로 가기로 돌아오면 키보드를 목록을 연 버튼에 돌려준다 | `/api/overview`, `/api/bulk`(`bulk.mjs`), `/api/find?kind=changes&limit=10` | `app.mjs` |
| [`static/focus.mjs`](../src/inspan/gui/static/focus.mjs) | 연결 탭의 가운데 화면 `FocusScreen`: Node 하나의 대상 카드와 양쪽 이웃 그룹, 그리고 렌즈. 렌즈 막대(`lensBar`: 연결·도달 ↓·도달 ↑, 사다리 답이 `rule: true`라고 말한 Node에는 규칙 범위도, 끝에 출처. 렌즈마다 주소가 있다), 읽기(Node의 답을 그린 뒤에 사다리 두 방향, 규칙 범위, `/source`와 「이력 N ›」의 수를 묻는다), 끊김 행(`breakRow`. 다른 Node로 가는 길은 모두 이 모듈에 있다), 파일·문서·입력 묶음·ChangeSet 화면의 자리(`showOther`, `otherScreen`, 주소 `otherAddress`, 그룹의 쪽 `otherRoute`. 그룹 하나를 50행씩 펼친다 `expandGroup`·`turnGroup`·`foldGroup`. 문서·입력 묶음·ChangeSet 화면의 Node 행은 들어온 길 `doc`·`batch`·`change`로 연다 `walkFromOther`), 파일 화면(`fileScreen`·`fileShown`: 경로, 단위, 층별로 묶은 연결 Node와 관계·상태, 그 경로의 규칙과 판정과 CLI 줄. Node 행은 걷기의 렌즈로 새 길에 연다 `walkFromFile`. 주소 `fileAddress`), 주소(`parseFocusRoute`, `focusAddress`), 걸어온 길(`trailStart`·`trailWalk`·`trailBack`·`crumbs`, 이력 항목에서 읽는 `trailOfState`, 관계와 방향 `viaOf`·`viaText`), Alt+←(`isBackKey`). 서버의 수와 순서를 그대로 보이고 스스로 세지 않는다. 펼친 그룹은 하나이고 늦게 온 답은 버린다. 펼친 그룹의 쪽이 대상의 답과 다른 스냅숏이면 대상을 다시 읽고 그 쪽으로 다시 펼친다(`reopenGroup`). 쪽 넘김 실패 뒤 [다시 시도]는 실패한 쪽을 읽는다. 주소와 이력은 `browserTrail`로 받아서 테스트가 바꿔 끼운다. 그리는 메서드 일부는 `focus-reach.mjs`·`focus-scope.mjs`·`focus-source.mjs`·`focus-ledger.mjs`에 두고 `FocusScreen`의 prototype에 붙인다. 화면 없는 규칙은 `focus-rules.mjs`에 있고, 다른 모듈과 테스트가 쓰는 이름은 여기서 다시 export한다 | `/api/focus/node/{id}`, `/api/focus/node/{id}/group`, `/api/focus/node/{id}/reach`, `/api/focus/rule/{id}`, `/api/focus/file/{id}`, `/api/focus/file/{id}/group`, `/api/focus/file/{id}/doc`, `/api/focus/node/{id}/source`, `/source/group`, `/api/focus/doc|batch|change/{id}`와 그 `/group`, `/api/find?kind=changes&node=<id>&limit=1`(「이력 N」의 수), `history.state`(걸어온 길) | `app.mjs`, `find.mjs`, `review.mjs`, `review-rules.mjs` |
| [`static/focus-rules.mjs`](../src/inspan/gui/static/focus-rules.mjs) | 연결 탭의 화면 없는 규칙(`focus.mjs`가 다시 export한다): 그룹과 쪽의 한도(`ROWS`, `PAGE`, `LENS_CAPS`, `SOURCE_CAPS`), 판정 줄(`verdictLine`), 그룹의 순서와 행(`sideGroups`·`closedRows`·`pageRows`: 서버가 글자를 줄인 파일 쪽은 폴더로 묶지 않는다), 화면마다 행 170개(`SCREEN_ROWS`. ChangeSet 화면과 출처 렌즈는 목록 하나를 펼친 동안 끝쪽 목록이 행을 덜 그린다 `fitRows`. 연결 화면은 카드의 사다리 요약 6행 `LADDER_ROWS`까지 세어 코드 그룹을 펼친 동안 끝쪽 그룹이 덜 그린다. 쪽의 행 수는 `pageDrawn`), 줄인 응답의 안내(`cutWords`), 그룹에 없는 것(`leftOver`), 줄인 답의 안내(`focusCutWords`, `ledgerCutWords`), 사다리(`reachQuery`, `breakWords`, `ladderState`), 규칙 범위의 수(`scopeCounts`), 출처(`newSource`, `historyQuery`, `approvalWords`, `operationTarget`, `lensParts`), 그리고 화면마다 쓰는 작은 조각(`counts`, `statusMark`, `layerPill`, `bindingWords`) | 없음 | `focus.mjs`, `focus-reach.mjs`, `focus-scope.mjs`, `focus-source.mjs`, `focus-ledger.mjs` |
| [`static/focus-reach.mjs`](../src/inspan/gui/static/focus-reach.mjs) | 연결 화면의 도달 그리기(`FocusScreen`의 메서드): 카드의 도달 사다리(두 방향, Node의 답을 그린 뒤 묻는다. 0보다 큰 수는 그 도달 목록을 연다), 도달 렌즈(층별 표, 가장 가까운 끊김 10개. 끊김 행 `breakRow`와 그 검토 입구는 `focus.mjs`) | 없음(`focus.mjs`가 읽은 사다리) | `focus.mjs` |
| [`static/focus-scope.mjs`](../src/inspan/gui/static/focus-scope.mjs) | 연결 화면의 규칙 범위 렌즈(`scopeBody`: 상태, 서버가 적은 CLI 줄, glob과 그 문제, 수 여덟 `scopeCounts`. 0보다 큰 수는 그 판정의 파일 목록을 연다. 어긋난 파일 20행은 파일 화면을 열고 그보다 많으면 전부의 목록으로 간다. 판정하지 못한 파일은 폴더로 묶는다)와 화면이 보이는 것을 출력하는 명령 줄(`command`). `FocusScreen`의 메서드 | 없음(`focus.mjs`가 읽은 답) | `focus.mjs` |
| [`static/focus-source.mjs`](../src/inspan/gui/static/focus-source.mjs) | 연결 화면이 그리는 카드의 출처 줄과 마지막 ChangeSet 줄(`cardSource`, `sourceLine`, `notFromLedger`, `lastLine`, `approvalWords`: Node의 답을 그린 뒤 `/source`를 묻고 그 뒤에 「이력 N ›」의 수 `historyQuery`를 묻는다), 출처 렌즈(`sourceLens`, `sourceBody`, `sourcePart`, `lensParts`: 인용, 파일을 거친 인용, 추정 부분을 문서별 그룹으로, 만든 입력 묶음과 그 기록된 질문 `sourceBatches`·`sourceQuestions`). `FocusScreen`의 메서드 | 없음(`focus.mjs`가 읽은 답. 출처 렌즈 그룹의 쪽은 `/api/focus/node/{id}/source/group`) | `focus.mjs` |
| [`static/focus-ledger.mjs`](../src/inspan/gui/static/focus-ledger.mjs) | 연결 탭의 원장 화면 그리기(`FocusScreen`의 메서드): 문서·입력 묶음·ChangeSet 화면(`docShown`, `batchShown`, `changeShown`), 원장 판 줄 `ledgerNote`, 원장이 없거나 읽지 못할 때의 화면(`unavailable`), 출처 렌즈와 함께 쓰는 행(`sectionRow`, `madeRow`, `batchRow`, `questionRow`) | 없음(`focus.mjs`가 읽은 답) | `focus.mjs` |
| [`static/find.mjs`](../src/inspan/gui/static/find.mjs) | 연결 탭의 Home `HomeScreen`(행렬 96칸과 런처 7개. 수마다 버튼이고 0은 글자다. 표 안의 화살표 키 `matrixStep`)과 목록 화면 `FindScreen`(한 쪽 `PAGE` 50행, 머리의 제목·전체 수·좁히기·CLI 줄, 행마다 까닭, 쪽 넘김 `pagerOf`·`pageRange`). 주소(`findAddress`, `parseFindAddress`, `findQuery`: 종류마다 받는 인자는 `KIND_ARGS`, 값은 `VALUES`), 요청(`requestOf`), 이력 항목의 스크롤 자리(`scrollOfState`). 도달 목록(`kind=reach`: 대상, 방향, 층, 표시)과 업무 흐름 목록(`kind=workflows`, `breaks`). 원장과 이력의 목록: `documents`(`every`), `batches`(`state`, `document`), `questions`(`blocking`, `batch`, `document`), `changes`(`every`, `node`; 둘을 함께 쓰면 목록이 없다). 값은 `VALUES`(`batchStates`, `blocking`, `every`)와 ID 꼴로 요청 전에 검사하고, 고르는 값은 `choicesOf`, 제목은 서버의 이름 `titleOfQuery`다. 머리는 좁힌 대상(문서, 입력 묶음과 그 상태, Node), 서버가 보낸 명령, 장부 없이는 까닭과 시작 줄(이 서버의 옵션을 담은 줄, `dom.mjs` `restartButton`이 "이 서버를 먼저 멈춘 뒤"와 함께 보인다. 0을 적지 않는다)이다. 문서 행은 문서 화면, 입력 묶음 행과 질문 행은 입력 묶음 화면, 이력 행은 ChangeSet 화면을 연다(`other`). 한 Node의 이력 머리는 그 Node를 들어온 길 `changes`로 연다. Home의 런처는 서버가 답에 적은 목록(`opens`)을 연다(문서 런처는 `documents`와 `documents&every=true`, ChangeSet 런처는 `changes`). Node 행은 들어온 길을 말해 연다(규칙 목록은 `rules`, 업무 흐름은 `workflows`, 그 밖은 `link`). 파일 행(규칙의 파일 목록, 도달의 파일)은 파일 화면을 연다(`file`). 규칙의 파일 목록 머리는 그 규칙의 범위로 돌아간다. 끊김 행에는 검토 입구가 있다(`breakReview`). 서버의 수와 순서를 그대로 보이고 스스로 세지 않는다. Home 아래에 둘 카드(`card`: `open-items.mjs`의 `OpenItemsCard`)를 받으면 Home의 상자에 그리고, Home이 답을 받을 때마다 그것을 읽게 한다. 늦게 온 답은 버린다. 검토 탭이 쓴 뒤에는 `reload`로 표시해 두었다가 다음에 보일 때 다시 읽는다 | `/api/home`, `/api/find`(원장과 이력의 목록 넷 포함), `history.state`(목록의 스크롤) | `app.mjs`, `wiring.mjs`(`isFindAddress`) |
| [`static/open-items.mjs`](../src/inspan/gui/static/open-items.mjs) | 남은 일 카드 `OpenItemsCard`(연결 탭 Home 아래와 전체 플로우가 같은 렌더러). 「내가 할 일」·「AI에게 맡길 일」 두 묶음(`OWNERS`)마다 10행(`WORK_ROWS`), "전체 N ›"은 50행씩(`WORK_PAGE`). 사람 행은 복사할 명령 한 줄, AI 행은 복사할 한 문장 요청(`askText`, `askButton`. managed 프로젝트의 `coverage` 행은 파일 등록이나 Node 연결 요청, `tests` 행은 고쳐서 통과한 실행을 기록하라는 요청, `unguarded` 행은 규칙 검사나 테스트 코드를 붙이라는 요청, `pending` 행은 준비된 변경을 그 줄로 적용하라는 요청, `lag` 행은 Node를 고치거나 `x-notInCode`를 기록하라는 요청(`revise`), `docs` 행은 `경로 · 상태`(`S.find.open.docState`)와 다시 쓰라는 요청(`render`), 손편집이면 편집을 Node로 옮기라는 요청(`carry`), 쓸 수 없으면 Artifact·View를 고치라는 요청(`fixDoc`)), 제안 Edge 행은 검토 탭 입구, 장부 질문 행은 상태 배지와 batch 링크. 서버가 접은 범주(`folded`)는 요약 행 하나(`foldRow`: 수·분포, 일괄 명령 복사, 그 범주만 넘기는 "전체 N ›"). 카드 머리의 `inspan open-items`와 CI 관문 명령(`--fail-on any`). 서버의 수와 명령을 그대로 보이고 스스로 세지 않으며, 명령은 복사만 한다. 늦게 온 답은 버린다 | `/api/open-items`(`who`, `category`, `offset`) | `app.mjs`(`HomeScreen`의 `card`, `OverviewScreen`의 `work`), `overview.mjs`(`askButton`) |
| [`static/groups.mjs`](../src/inspan/gui/static/groups.mjs) | 폴더 묶음 순수 함수(DOM 없음). `folderGroups`가 파일 행 목록을 폴더 나무로 만들어 묶음 `max`개 이하(기본 `GROUPS_MAX` 40)로 자른다. 자식이 하나뿐인 폴더 사슬은 합치고, 넘치는 것은 나머지 묶음에 둔다. 묶음의 수를 더하면 받은 행 수와 같다. 규칙은 서버의 `gui.focus.folder_groups`와 같고 둘 다 `focus-contract.json`의 예를 따른다. `below`(폴더 아래 경로), `byCodePoint`(서버와 같은 문자열 순서) | 없음 | `focus.mjs`, `focus-rules.mjs`(펼친 코드 묶음의 한 쪽) |
| [`static/harness.mjs`](../src/inspan/gui/static/harness.mjs) | 전체 플로우 맨 위 하네스 띠 `HarnessBand`. 단계 수치(`harnessStages`), 최근 ChangeSet | `/api/status`, `/api/history?limit=6` | `overview.mjs` |
| [`static/pending.mjs`](../src/inspan/gui/static/pending.mjs) | 승인 대기 카드 `pendingCard`: 전체 플로우 첫 자리, 연결 탭 Home에서는 남은 일 위(`PendingSlot`, 카드 둘을 한 자리에 세우는 `stackCards`). 요청마다 요약, 작업 수(`countWords`), 승인 여부, 복사할 apply 한 줄, 「검토」(`pendingReview`가 주인마다 만드는 검토 컨트롤러). 아래에 사후 검토 섹션(`deferredSection`: 수락·여기까지 수락·되돌리기, `postDeferred`). 기다리는 것도 보일 결정도 없으면 그리지 않는다 | `/api/pending`, `POST /api/deferred/accept`·`/api/deferred/rollback` | `overview.mjs`, `app.mjs` |
| [`static/pending-review.mjs`](../src/inspan/gui/static/pending-review.mjs) | 승인 대기 카드의 검토 패널 `PendingReview`: 요청 하나를 다 보여 주고(`readItem`), 쓰는 서버(`gui.edit`)이고 `canAct`면 이름 칸(기본 이름 채움), 「승인하고 적용」 또는 「적용」, 「거부」(선택 이유, `canReject`가 거짓이면 그리지 않는다). 누르면 한 번 더 묻고(누구로 승인, 어느 ChangeSet, hash8) 「예」에 POST 하나. 결과(ChangeSet, 승인 파일)는 카드 맨 위(`top`), 거절(409)은 말하고 카드를 다시 읽는다(`refusalWords`). 경고의 `IMPORTANT_CHANGE: …` 줄은 「중요 값」 표시를 붙여 그린다(`warningRow`). 패널은 이름 붙은 region이고 열면 제목이, Esc는 질문을 닫고 다시 누르면 패널을 닫아 「검토」로 돌아간다 | `/api/pending/item`, `POST /api/pending/apply`, `POST /api/pending/reject` | `pending.mjs` |
| [`static/steps.mjs`](../src/inspan/gui/static/steps.mjs) | 업무 단계 `StepsScreen`. 레인 순서(`laneOrder`), 정거장 글(`stationText`), 화살표(`laneArrows`), 재생 순서(`stepWaves`)와 점 애니메이션, 주소(`parseStepsRoute`·`openRoute`; `isStepsAddress`가 아닌 주소에서는 아무것도 열거나 고치지 않는다) | `/api/steps` | `app.mjs`, `wiring.mjs` |
| [`static/structure.mjs`](../src/inspan/gui/static/structure.mjs) | 구조 `StructureScreen`. 흐름 지도(`mapArrows`, `flowLines`, 배치는 `stepLayout`에 `FLOWBOX`), 흐름 차트(단계 옆 Node 박스와 잇는 선 `flowLayout`, 박스가 많은 단계는 `foldGroups`로 접음), 단계 차트(`stepArrows`, `stepLayout`), 흐름 밖 Node와 층별 Node 목록(관계는 그리지 않는다), 흐름의 수가 여는 목록(`#structure/rests/<흐름>[/<박스>@<단계>]`), 주소 `#structure[/flow/<id>\|/rests/<id>[/<박스>@<단계>]\|/unassigned\|/layers/<층>/<type>][/<id>]`(`parseStructureRoute`, `badPart`, `above`; 옛 `#structure/<층>/...`은 바꿔 씀). 오른쪽 패널은 `DetailPanel`(`idPrefix: 'sv-'`) | `/api/structure`, `/api/structure/flow/{id}`, `/api/structure/flow/{id}/rests`, `/api/structure/unassigned`, `/api/structure/layers`, `/api/structure/layer/{L}`, `/api/structure/area`, `/api/structure/node/{id}` | `app.mjs` |
| [`static/review.mjs`](../src/inspan/gui/static/review.mjs) | 검토 탭 `ReviewScreen`. 목록 넷의 입구(큐·배치 대기·보류됨·거절됨)·레인·50행 목록(허브 묶음 `hubGroups`, 서버 순서 그대로)·근거 패널(`DetailPanel`의 편집 자리)·결정 칸, 결정 칸의 Edge 이름이 여는 목록과 행(`openEdge`·`seekRow`), 요약 다시 읽기(`refreshSummary`), 행이 치워질 때 목록이 키보드를 쥐기(`amongRows`), 같은 목록을 다시 읽으면 스크롤 자리를 지키기(`drawnParams`), 끊김의 길(머리가 두 Node와 방향을 말하고, 큐가 끊김의 수보다 적게 보일 수 있다고 말한다. 도달 렌즈와 첫 레인으로 돌아가는 길 `reachWays`. 모델에 없는 Node나 서버가 받지 않은 길은 목록에 글로 말한다. Node 이름은 행에서, 없으면 여는 쪽이 준 이름 `knowNames`에서, 그것도 없으면 ID), 순환 표시(`closesCycle`). 모델을 읽을 때마다, 그리고 작업 폴더를 바꾼 요청이 성공할 때마다 세대를 올려 앞 세대의 응답을 버리고, 다른 레인·쪽·행·탭으로 옮긴 뒤 온 응답은 그리지 않는다. 자기 주소(`#review…`)가 아니면 주소를 고치지 않는다. 승인·적용에 쓰이는 입력이나 요청은 없다. 화면의 메서드는 부분별로 `review-decisions.mjs`·`review-evidence.mjs`·`review-tray.mjs`·`review-sessions.mjs`·`review-writes.mjs`에 두고 `ReviewScreen`의 prototype에 붙인다. 화면 없는 규칙은 `review-rules.mjs`에 있고, 다른 모듈과 테스트가 쓰는 이름은 여기서 다시 export한다 | `/api/review/summary`, `/api/find?kind=suggested_edges`, `/api/review/sessions`(배치 목록과 카드), localStorage `inspan:review-draft:<프로젝트 루트>`(결정과 그 Edge의 양 끝 키·레인, [다시 준비]가 정한 대체할 배치(해시 앞 8자 `hash8`, 되돌린 결정 그대로 `holds`)와 그때 뺀 결정 `leftOut`) | `app.mjs`, `wiring.mjs` |
| [`static/review-rules.mjs`](../src/inspan/gui/static/review-rules.mjs) | 검토 탭의 화면 없는 규칙(`review.mjs`가 다시 export한다): 초안(`draftKey`·`draftRead`·`draftWrite`·`draftReplaces`·`draftCheck`·`draftCounts`·`draftSettle`, `entryNames`(초안 항목이 갖는 양 끝 키와 레인), `clampNote` 490자), 버튼 구성(`toggles`), 주소(`parseReviewRoute`·`resolveScope`·`reviewAddress`·`isReviewAddress`; `#review/view/batched`, `#review/batch/<세션 ID>`, 끊김의 검토 입구 `#review/reach/<dir>/<target>/<node>` 포함), 한 쪽의 요청(`listParams`, `PAGE` 50. 끊김의 길은 `reach=<dir>.<target>.<node>` 하나로 묻는다 `reachValue`), 자리 설명(`whyWords`), 목록과 요청의 한도(`LIST_FOLD`, `LIST_CAP`, `CHECK_DEFERS`, `HELD_PAGES`, `SEEK_PAGES`, `LOST_PAGES`, `STORED_MAX`), 그리고 화면의 부분마다 쓰는 작은 조각(`layerPill`, `edgeName`, `adrift`) | 없음 | `review.mjs`, `review-decisions.mjs`, `review-evidence.mjs`, `review-tray.mjs`, `review-sessions.mjs`, `review-writes.mjs` |
| [`static/review-decisions.mjs`](../src/inspan/gui/static/review-decisions.mjs) | 검토 탭의 결정(`ReviewScreen`의 메서드): 토글(`decide`), 초안 저장(`keep`), [다시 준비]가 되돌린 결정을 바꿨는지(`changedRestored`), 초안 견주기(`verifyDrafts`·`dueChecks`·`readHeld`)와 그 결과로 막힌 이유 풀기(`unblock`) | `/api/review/edges/{id}`(초안 견주기), `/api/find?kind=suggested_edges&view=batched`(`readHeld`) | `review.mjs` |
| [`static/review-evidence.mjs`](../src/inspan/gui/static/review-evidence.mjs) | 검토 탭의 근거 패널(`ReviewScreen`의 메서드): 커서가 행에 머문 뒤 묻고 읽기마다 보관하는 근거(`wantEvidence`, `readEvidence`), 양 끝 Node 카드, 만든 ChangeSet, 인용 구역(`sectionsCard`) | `/api/review/edges/{id}`, `/api/bulk/sections/{id}`(`source.mjs` `sectionBlock`, 문서 구역만) | `review.mjs` |
| [`static/review-tray.mjs`](../src/inspan/gui/static/review-tray.mjs) | 검토 탭의 결정 칸(`ReviewScreen`의 메서드): 결정 칸의 목록(`trayList`: 앞 5줄, 모두 보기, 모두 지우기; Edge 이름의 링크 `entryName`), 메모 칸(`drawNote`, `noteTyped`), 초안 지우기(`drawClear`, `clearDraft`), 거절된 요청(`drawRefused`), 대체할 배치(`drawReplace`), 좁은 창에서 결정 칸 접기(`drawFold`) | 없음 | `review.mjs` |
| [`static/review-sessions.mjs`](../src/inspan/gui/static/review-sessions.mjs) | 검토 탭의 배치(`ReviewScreen`의 메서드): 배치 목록(`readSessions`)과 카드(`readCard`·`drawCard`, [배치 버리기]의 물음 `arm`, 명령 복사 `copyCommand`). 그리기는 `review-batch.mjs` | `/api/review/sessions`, `/api/review/sessions/{id}` | `review.mjs` |
| [`static/review-writes.mjs`](../src/inspan/gui/static/review-writes.mjs) | 검토 탭의 쓰는 요청(`ReviewScreen`의 메서드, `gui.edit`일 때만): [배치 준비] (`prepareBatch`), [보류 저장] (`sendDefers`), 레인 묶어 보류(`deferLane`), [다시 준비] (`prepareAgain`·`keepBatch`), [배치 버리기] (`abandonBatch`), 거절된 요청(`refuse`), 답이 오지 않은 요청 뒤의 다시 읽기(`findPrepared`·`findDeferred`). 쓰는 요청은 `post` 하나를 거쳐 한 번에 하나만 간다 | `POST /api/review/sessions`·`/api/review/defers`·`/api/review/sessions/{id}/abandon`, 답이 오지 않은 뒤의 `/api/find`·`/api/review/sessions` 다시 읽기 | `review.mjs` |
| [`static/review-batch.mjs`](../src/inspan/gui/static/review-batch.mjs) | 검토 탭 쓰는 쪽의 규칙과 배치 그리기. 서버에 아무것도 묻지 않는다(화면이 초안과 응답을 넘긴다). 초안 나누기(`draftParts`: 배치에 드는 확정·거절·다시 열기와 보류 기록에 드는 보류·보류 풀기; 큐를 떠난 Edge의 결정은 어느 쪽도 아니다), 요청 본문(`prepareBody`, `defersBody`, 보류를 요청 하나의 한도로 나누기 `deferChunks`), 메모 규칙(`noteFit`, 칸에 친 글을 커서 자리에서 맞추는 `noteFitAt`, 서버가 저장하는 꼴 `noteStored`: 계약 파일의 `values.noteChars`와 같은 `NOTE_CHARS`), 두 버튼의 상태와 이유(`prepareState`, `defersState`), 누른 뒤에 바뀐 결정(`changedAfter`, `changedLines`), 답이 오지 않은 요청(`lostAnswer`, `lostCandidates`, `holdsSent`, `lostDefers`), 거절 읽기(`refusalOf`, `refusalFacts`)와 그 글(`refusalWords`, 막힌 이유 `blockedWords`, 순환의 길 `cycleWay`), [다시 준비]가 되돌릴 결정(`restoreParts`), 복사(`copyOrSelect`, `selectContents`), 배치 한 줄(`sessionItem`, `stateBadge`)과 카드(`sessionCard`: 해시 앞 8자 `hashParts`, 다음에 일어날 일, 승인 요건(`approvalBlock`: 한 규칙이 이른 ID가 `RULE_ITEMS`(5)개를 넘으면 수만 적고 닫힌 목록에 둔다), 열린 배치에만 복사할 두 줄, 닫힌 배치에는 파일이 폴더에 남아 있다는 문장, `PRECONDITION_CONFLICT` 안내, 결정 표). 서버의 `gui/sessions.py`와 같은 값의 상수(`BATCH_DECISIONS`, `DEFER_MAX`, `SESSION_STATES`, `HOLDING_STATES`, `BLOCKED_REASONS`, `SESSION_NOTES`, `SESSION_PAGE`, `SESSION_ID`, `NOTE_CHARS`)는 화면 테스트가 표본(`review-contract.json`)과 견준다 | 없음 | `review.mjs`, `review-rules.mjs`, `review-decisions.mjs`, `review-tray.mjs`, `review-sessions.mjs`, `review-writes.mjs` |
| [`static/broken.mjs`](../src/inspan/gui/static/broken.mjs) | 깨진 레코드 순수 함수. 이름(`brokenName`), 첫 오류(`firstError`), 유효 모델이 필요한 조회의 빈 사유(`unavailable`), 복구 명령(`repairFor`, `repairCommands`, `othersToRepair`) | 없음 | `detail.mjs`, `overview.mjs` |
| [`static/docs.mjs`](../src/inspan/gui/static/docs.mjs) | 문서 화면 `DocsScreen`. 목록(키보드 listbox), 미리보기(탭에 머물 때만 요청(`PREVIEW_DWELL`), 먼저 `X-Inspan-Preview: check`로 받아 렌더됐을 때만 iframe에 싣고, 실패하면 오류 상자와 다시 시도), 저장 폼, `exportCommand`(폴더가 없으면 `mkdir -p <폴더> && ` 접두, `folderMissing`, `mkdirFolder` = Windows 경로면 '') | `/api/views`, `/api/exports?budgetMs=`(`gui.sourceMap`으로 대응표 보고서를 목록에 올림), `*/render.html`, `POST /api/export` | `app.mjs` |
| [`static/panels.mjs`](../src/inspan/gui/static/panels.mjs) | 옆 패널 크기 조절·숨김(`Panels`. 지금 쓰는 화면은 모두 오른쪽 패널 하나만 넘긴다), 서랍 너비(`Resizer`). 화면마다 범위·키를 받는다. 그리는 너비는 창에 맞춘다(`fitWidths`, 가운데 최소 `CENTER_MIN` 320 px; 저장한 값은 그대로) | localStorage `inspan:flow-panels`, `inspan:steps-panels`, `inspan:overview-drawer` | `app.mjs`, `steps.mjs` |
| [`static/status.mjs`](../src/inspan/gui/static/status.mjs) | `StatusMonitor`. 10초 폴링, 배지(`badgeState`: 다른 Core 작업의 `busy`와 GUI 자신의 `gui_busy`를 가름), 복구 배너, model-changed 버튼(`saw`: 폴링이나 Home·목록의 답이 페이지가 선 스냅샷과 다른 스냅샷을 말하면 켠다), 정상으로 돌아오면 `onRecovered`(`recovered`, `PASSING_CODES`로 실패했던 화면만 다시 읽음) | `/api/status` | `wiring.mjs`(`pageStatus`) |
| [`static/wiring.mjs`](../src/inspan/gui/static/wiring.mjs) | 페이지 부품 사이의 규칙을, 부품을 인자로 받는 함수로 둔다(`app.mjs`는 import하면 페이지를 시작하므로 Node 테스트가 돌릴 수 없다). `projectFacts`(탭이 쓰는 프로젝트 값, `exportDir`·`edit` 포함), `showNodeCount`(가운데 위 막대의 Node 수: 0이면 꺼서 누를 수 없는 글자로 둔다), `retryPlan`·`RetryOnce`(회복 뒤 무엇을 다시 읽나: 실패한 칸과 실패한 검색 요청, 사용자 동작 한 번에 자동 재시도 한 번), `failedPanes`(실패한 칸은 화면에 보이는 오류 상자뿐, 숨긴 부분의 상자는 세지 않음), `pageStatus`, `reportOpened`(연 Node를 검색 상자에 알림, `NOT_FOUND`는 목록에서 지움), `openSearchPick`(검색에서 고른 Node를 들어온 길 `search`로 연결 화면에서 열고 초점을 대상 제목으로 옮긴다. 상세의 탭을 정해 열었으면 그 탭 패널로 옮긴다), `openSearchAddress`(검색에서 고른 파일, ChangeSet, 문서의 화면을 새 이력 항목으로 열고, 검색을 이어 가지 않으면 그 제목에 초점을 둔다), `defaultLens`·`LENS_ENTRIES`(Node가 열리는 렌즈를 들어온 길로 정하는 한 곳: 걷기·링크·검색·ChangeSet 화면·이력 목록은 연결, 업무 흐름은 도달 ↓, 규칙은 규칙 범위, 문서 화면·입력 묶음 화면·출처는 출처 렌즈), `readStepsAddress`(업무 단계 탭이 열려 있고 주소가 `#steps`일 때만 주소의 레인을 연다), `readReviewAddress`(검토 탭도 같다: 탭이 열려 있고 주소가 `#review`일 때만, 보이는 것과 다른 주소만 연다), `paneFailed`(칸이 지나가는 오류로 실패하면 상태를 바로 읽는다), `markTab`(열린 탭 표시, 좁은 탭 줄에서 보이는 자리로 옮김), `firstDrawn`(탭 이름 옆 수의 읽기가 기다릴 것: 첫 탭 가운데가 처음 그리는 것, 검토 탭의 첫 목록), `firstOfCenter`(가운데가 처음 그리는 것: Node의 답과 Home의 수, 목록의 첫 쪽), `keyboardToCenter`(가운데 화면이 바뀌면 숨은 화면에 있던 키보드를 보이는 화면의 제목으로), `keyboardToShown`(주소가 바뀌어 누른 컨트롤이 탭이나 가운데와 함께 숨으면 키보드를 지금 보이는 제목으로), `detailsTakeKeyboard`(좁은 창에서 가운데 행이 상세를 열면 상세가 키보드를 받는다), `TABS`·`addressOf`(주소가 가리키는 탭, 연결 화면 `#focus`. 옛 지도 주소 `#flow`·`#explore`는 `movedAddress`가 말하는 곳과 그 자리에 쓸 주소 `rewrite`), `isFileId`·`movedAddress`(옛 지도 주소가 가는 곳: ID가 없으면 Home, `a_` 파일 ID는 `#focus/file/<id>`, 그 밖은 `#focus/node/<id>`), `landingAddress`(주소가 없을 때 서버가 적은 첫 화면), `writeTabEntry`(탭 버튼이 이력에 적는 항목: 탭이 보이는 것의 주소. 연결 화면의 항목에는 걸어온 길도 적는다), `wireTabs`(탭 버튼을 잇는다), `keepFocus`(누른 버튼이 숨겨지면 포커스를 탭 제목으로), `languageSelect`(언어를 바꿔 페이지를 다시 열어도 헤더의 언어 선택이 포커스를 지킨다. 탭의 sessionStorage `inspan:lang-focus`에 한 번 적고 읽으면 지운다) | 없음 | `app.mjs` |
| [`static/dom.mjs`](../src/inspan/gui/static/dom.mjs) | DOM 헬퍼. 모델 텍스트는 항상 text node(`innerHTML` 없음). 오류 상자(`errorBox`, `errorLines`: 화면 언어 문장 + 코드와 Core 문장, `data-code`). Edge와 바인딩 상태의 기호와 말 한 표(`STATUS_MARK`, `edgeStatus`: ● 확정, ◌ 제안, ✕ 거절됨). 명령 버튼(`cliButton`, 라벨은 `cliLabel`: `&&`·`||`로 이은 각 명령 끝의 `--project`만 뺀다)과 장부 시작 줄(`restartButton`: "이 서버를 먼저 멈춘 뒤") | 클립보드 | 화면 모듈 전부 |
| [`static/i18n.mjs`](../src/inspan/gui/static/i18n.mjs) | 언어 선택(기본 en), `ERROR_POLICY`(언어 무관 재시도·동작 정책) | localStorage `inspan:lang` | 화면 모듈 전부 |
| [`static/strings.en.mjs`](../src/inspan/gui/static/strings.en.mjs), [`strings.ko.mjs`](../src/inspan/gui/static/strings.ko.mjs) | UI 문자열 `S`와 오류 메시지 `MESSAGES`. 두 파일은 키·인자 수가 같아야 한다 | 없음 | `i18n.mjs` |
| [`static/app.css`](../src/inspan/gui/static/app.css) | 컴포넌트 스타일. 토큰만 쓰고 색 리터럴이 없다. 1023px 이하 모바일 배치. 그 폭에서 손가락으로 누르는 것은 가운데 너비와 관계없이 24 px 이상 | 없음 | `index.html` |
| [`static/tokens.css`](../src/inspan/gui/static/tokens.css) | `palette.json`에서 생성한 CSS 변수(직접 수정 금지) | 없음 | `index.html`, `app.css` |

**화면 테스트**(`static/tests/*.test.mjs`, `node --test`. CI가 돌린다). 파일마다 한 행이다.

| 파일 | 붙드는 것 | 함께 쓰는 대역·표본 |
| --- | --- | --- |
| [`static/tests/api.test.mjs`](../src/inspan/gui/static/tests/api.test.mjs) | `api.mjs`: 읽기만 busy 코드에서 다섯 번까지 간격을 두고 다시 시도하고, 쓰기는 다시 시도하지 않으며 서버의 오류 봉투를 지킨다 | 없음 |
| [`static/tests/broken.test.mjs`](../src/inspan/gui/static/tests/broken.test.mjs) | 깨진 레코드의 이름과 첫 오류(`broken.mjs`), 하네스의 모델 단계, 미리보기 실패의 오류 봉투 | 없음 |
| [`static/tests/bulk.test.mjs`](../src/inspan/gui/static/tests/bulk.test.mjs) | `/api/bulk`의 로더 하나(`bulk.mjs`): 함께 온 요청은 한 번, 스냅샷마다 답 하나, 실패한 답(`ledger_unreadable`인 200 답 포함)은 남기지 않는다 | 없음 |
| [`static/tests/content.test.mjs`](../src/inspan/gui/static/tests/content.test.mjs) | content 구조 보기(`content.mjs`): 값 모양별 그리기, 키 순서, 상태 기계의 전이 묶음, 접힌 구획과 미리보기, 충돌 항목의 판정이 `conflict-cases.json`(Core 쪽은 `tests/test_conflict_record.py`)과 같음 | 없음 |
| [`static/tests/detail.test.mjs`](../src/inspan/gui/static/tests/detail.test.mjs) | 상세 패널(`detail.mjs`): 이력 탭의 쪽과 「N개 더 보기」, 카드 명령이 보이는 줄을 출력하는 것, 읽기 실패, 요약 머리, 접힌 내용·연결이 탭을 오가도 남는 것, 「더 보기」(쪽 붙이기·연결 묶음 다시 짓기·키보드 위치·실패 재시도·다른 snapshot이면 다시 읽기·다시 그려도 읽는 중이면 꺼진 채 한 번만 붙이기·맞지 않는 offset 버리기) | `fake-dom.mjs` |
| [`static/tests/display.test.mjs`](../src/inspan/gui/static/tests/display.test.mjs) | 화면 글자: 제안 바인딩을 함께 셀 때 확정 수를 적는 커버리지, 말로 옮긴 상태 값, 지역 날짜, 표의 열 | 없음 |
| [`static/tests/docs.test.mjs`](../src/inspan/gui/static/tests/docs.test.mjs) | 문서·보고서 탭(`docs.mjs`): 미리보기 주소의 옵션, 탭에 머문 뒤에만 보내는 미리보기 요청, 저장 버튼과 같은 파일을 쓰는 명령, 기본 파일 이름, 언어 | `fake-dom.mjs` |
| [`static/tests/find-lists.test.mjs`](../src/inspan/gui/static/tests/find-lists.test.mjs) | 목록 화면의 원장과 이력의 목록 넷(`documents`, `batches`, `questions`, `changes`): 인자, 머리, 행의 까닭, 쪽, 장부 없음 | `fake-dom.mjs`, `home-standin.mjs`, `source-contract.mjs` |
| [`static/tests/find.test.mjs`](../src/inspan/gui/static/tests/find.test.mjs) | Home과 목록(`find.mjs`): 96칸과 런처 7개를 넘게 그리지 않고, 수마다 그만큼의 행을 가진 목록을 열며, 한 쪽은 50행이다. 계약에 없는 요청·값·필드는 결함이다 | `fake-dom.mjs`, `focus-standin.mjs`, `home-contract.mjs`, `home-standin.mjs`, `lens-contract.mjs`, `source-contract.mjs` |
| [`static/tests/first-load.test.mjs`](../src/inspan/gui/static/tests/first-load.test.mjs) | 페이지가 시작할 때 묻는 것: 어느 주소도 모든 Node를 한 번에 읽지 않고 `/api/bulk`는 전체 플로우만 읽는다. 옛 지도 주소가 가는 곳 | `fake-dom.mjs`, `focus-standin.mjs`, `home-standin.mjs` |
| [`static/tests/flow.test.mjs`](../src/inspan/gui/static/tests/flow.test.mjs) | 하네스 단계의 수치, 첫 화면과 사라진 지도의 흔적 검사 | `fake-dom.mjs` |
| [`static/tests/focus-contract.test.mjs`](../src/inspan/gui/static/tests/focus-contract.test.mjs) | `focus-contract.json`의 표본이 `focus-contract.mjs`의 검사를 지나고 검사마다 제 결함을 잡는다. 실제 라우트는 `tests/test_gui_focus.py`가 같은 파일로 붙든다 | `focus-contract.mjs`, `focus-standin.mjs` |
| [`static/tests/focus-ledger.test.mjs`](../src/inspan/gui/static/tests/focus-ledger.test.mjs) | 문서 화면, 입력 묶음 화면, ChangeSet 화면과 문서와 등록 파일 사이의 길. 가장 큰 답에서 문서·입력 묶음·ChangeSet 화면은 모두 접은 채로도, 목록 하나를 한 쪽 50행으로 펼쳐도 행 170개와 선 20개 이하다. ChangeSet 화면은 연산 그룹, 20개 밖의 그룹, 시도, 경고를 하나씩 펼치고 다른 목록마다 `+N ▸`이 남는지 본다 | `fake-dom.mjs`, `focus-standin.mjs`, `home-standin.mjs`, `lens-contract.mjs`, `source-contract.mjs` |
| [`static/tests/focus-source.test.mjs`](../src/inspan/gui/static/tests/focus-source.test.mjs) | 대상 카드의 출처 줄과 마지막 ChangeSet 줄, 이력 수, 출처 렌즈와 그 주소, `source-contract.json`이 이름 댄 `defaultLens`의 길(`doc`, `batch`, `change`, `changes`, `search`, `source`). 가장 큰 출처 렌즈는 문서 그룹이나 부분의 모든 구역을 한 쪽 50행으로 펼쳐도 행 170개와 선 20개 이하이고, 행을 덜 그린 그룹마다 `+N ▸`이 남는다. `fitRows`의 규칙과 `SCREEN_ROWS` = 계약의 `focusRows` | `fake-dom.mjs`, `focus-standin.mjs`, `home-standin.mjs`, `source-contract.mjs`, `source-standin.mjs` |
| [`static/tests/focus.test.mjs`](../src/inspan/gui/static/tests/focus.test.mjs) | 연결 화면(`focus.mjs`)의 규칙과 그리기: 그룹마다 6행, 펼친 한 쪽 50행, 가장 큰 답에서 카드의 사다리 6행까지 세어 행 170개와 선 20개 이하(코드 그룹을 펼치면 끝쪽 그룹이 덜 그린다), 연결 탭의 CSS 블록에 움직임이 없다. 연결 탭을 그리는 모듈(`focus.mjs`, `find.mjs`, `groups.mjs`와 그것이 import하는 모듈)은 움직임 API를 부르지 않고 `app.css`가 움직이는 클래스를 그리지 않는다(정적 검사) | `fake-dom.mjs`, `focus-contract.mjs`, `focus-standin.mjs` |
| [`static/tests/groups.test.mjs`](../src/inspan/gui/static/tests/groups.test.mjs) | 폴더 묶음(`groups.mjs`): 계약 파일의 예를 서버와 함께 따르고 묶음은 40개 이하다 | `focus-contract.mjs` |
| [`static/tests/harness.test.mjs`](../src/inspan/gui/static/tests/harness.test.mjs) | 하네스 띠가 이력의 첫 쪽이 아니라 모든 ChangeSet을 세고, 적용 단계가 최근 ChangeSet을 연다 | `fake-dom.mjs`, `source-contract.mjs` |
| [`static/tests/home-contract.test.mjs`](../src/inspan/gui/static/tests/home-contract.test.mjs) | `home-contract.json`의 표본이 `home-contract.mjs`의 검사를 지난다. 실제 라우트는 `tests/test_gui_home.py`가 붙든다 | `home-contract.mjs`, `source-contract.mjs` |
| [`static/tests/lens-contract.test.mjs`](../src/inspan/gui/static/tests/lens-contract.test.mjs) | `lens-contract.json`의 표본이 `lens-contract.mjs`의 검사를 지난다. 실제 라우트는 `tests/test_gui_lens.py`가 붙든다 | `lens-contract.mjs` |
| [`static/tests/lens.test.mjs`](../src/inspan/gui/static/tests/lens.test.mjs) | 렌즈, 카드의 도달 사다리, 도달 렌즈, 도달 목록과 업무 목록, 렌즈를 고르는 규칙 하나(`defaultLens`). 대역이 한 도달에서 사다리와 목록을 모두 만들어 누를 수 있는 수가 그 목록의 전체와 같다. 가장 큰 도달 렌즈는 아래쪽과 위쪽 모두 행 170개와 선 20개 이하다 | `fake-dom.mjs`, `focus-standin.mjs`, `home-standin.mjs`, `lens-contract.mjs`, `lens-standin.mjs`, `source-contract.mjs` |
| [`static/tests/open-items.test.mjs`](../src/inspan/gui/static/tests/open-items.test.mjs) | 남은 일 카드(`open-items.mjs`): `inspan open-items`의 분류 순서, 수와 확인하지 않은 까닭, 접은 범주 행과 장부 질문 행, 첫 항목의 명령(`--project` 없이 보이고 통째로 복사), 유효하지 않은 모델과 읽기 실패, Home이 자기 답 뒤에 카드를 읽는 것 | `fake-dom.mjs` |
| [`static/tests/overview-cut.test.mjs`](../src/inspan/gui/static/tests/overview-cut.test.mjs) | 전체 플로우의 카드는 답이 무엇이든 `CARD_ROWS` 행까지이고 「전체 N ›」의 N은 그 목록의 `total`이다. 접힌 세부 수치는 처음 펼칠 때 그린다. `CARD_ROWS`는 값 10으로 고정한다(서버 쪽은 `tests/test_gui_overview_cut.py`의 `CardRowsTests`) | `fake-dom.mjs` |
| [`static/tests/overview-docs.test.mjs`](../src/inspan/gui/static/tests/overview-docs.test.mjs) | 장부 카드의 목록과 수, 장부 없이 띄우는 법, `/api/bulk`가 실패해도 그리는 손볼 것, 읽지 못한 장부(200 `ledger_unreadable`)의 오류 카드와 [다시 시도] | `fake-dom.mjs` |
| [`static/tests/overview-issues.test.mjs`](../src/inspan/gui/static/tests/overview-issues.test.mjs) | 제안 Edge 막대와 두 입구는 목록이 아니라 검토 탭을 연다 | `fake-dom.mjs` |
| [`static/tests/overview-lists.test.mjs`](../src/inspan/gui/static/tests/overview-lists.test.mjs) | 목록 카드 셋(열린 구역이 있는 문서, 기록된 질문, 최근 변경)의 첫 `CARD_ROWS` 행과 「전체 N ›」, 장부 없이 띄운 서버의 말 | `fake-dom.mjs`, `source-contract.mjs` |
| [`static/tests/overview-openers.test.mjs`](../src/inspan/gui/static/tests/overview-openers.test.mjs) | 전체 플로우의 수가 여는 목록: 계약 표가 이름 댄 요청이 그 수만큼의 목록을 연결 탭의 가운데에 연다 | `fake-dom.mjs`, `home-contract.mjs`, `home-standin.mjs` |
| [`static/tests/overview.test.mjs`](../src/inspan/gui/static/tests/overview.test.mjs) | 전체 플로우의 순수 함수: 추적 행, 카드의 `CARD_ROWS`, 손볼 것의 순서, 빈 곳의 말 | 없음 |
| [`static/tests/pending.test.mjs`](../src/inspan/gui/static/tests/pending.test.mjs) | 승인 대기 카드: 기다리는 것이 없으면 그리지 않고, 요청마다 요약·작업 수·승인 여부·복사할 한 줄, 빠진 파일의 이유, 늦은 답은 버린다 | `fake-dom.mjs` |
| [`static/tests/pending-review.test.mjs`](../src/inspan/gui/static/tests/pending-review.test.mjs) | 검토 패널: 「검토」가 요청 전체와 기본 이름을 보이고, 「승인하고 적용」·「적용」·「거부」가 한 번 묻은 뒤 POST 하나를 보내며, 결과·409 거절·이름 없음·Esc·`--read-only`·repair·이미 있는 승인, Home 자리의 다시 읽기 | `fake-dom.mjs` |
| [`static/tests/pending-deferred.test.mjs`](../src/inspan/gui/static/tests/pending-deferred.test.mjs) | 사후 검토 섹션: 항목이 없으면 그리지 않고 이것만으로 카드를 그리며, 행마다 요약·작업 수·이유·rollback이 막힌 까닭, 「수락」·「여기까지 모두 수락」이 보내는 ID, 이유 없는 「되돌리기」는 보내지 않음, `--read-only`·꺼진 설정·409 | `fake-dom.mjs` |
| [`static/tests/panels.test.mjs`](../src/inspan/gui/static/tests/panels.test.mjs) | 옆 패널 너비의 범위, 저장한 상태 되살리기, 화면마다의 범위(`panels.mjs`) | 없음 |
| [`static/tests/review-batch.test.mjs`](../src/inspan/gui/static/tests/review-batch.test.mjs) | 검토 탭 쓰는 쪽의 규칙(`review-batch.mjs`)과 배치 카드, 쓰는 요청 | `fake-dom.mjs`, `review-contract.mjs`, `review-standin.mjs` |
| [`static/tests/review-rules.test.mjs`](../src/inspan/gui/static/tests/review-rules.test.mjs) | 쓰는 쪽의 마지막 고침의 규칙: 두 번째 [다시 준비], 배치가 쥔 Edge 풀기, 답이 오지 않은 요청의 견주기, 메모의 커서와 조합, 다른 창의 `storage` 이벤트 | `fake-dom.mjs`, `review-contract.mjs`, `review-standin.mjs` |
| [`static/tests/review-write.test.mjs`](../src/inspan/gui/static/tests/review-write.test.mjs) | 쓰는 쪽의 화면: 잠금, 답이 오지 않은 요청, 결정 칸의 목록, 포커스, 두 창 | `fake-dom.mjs`, `review-contract.mjs`, `review-standin.mjs` |
| [`static/tests/review.test.mjs`](../src/inspan/gui/static/tests/review.test.mjs) | 검토 탭 읽는 쪽(`review.mjs`)의 규칙과 화면 | `fake-dom.mjs`, `lens-contract.mjs`, `review-contract.mjs`, `review-standin.mjs` |
| [`static/tests/scope.test.mjs`](../src/inspan/gui/static/tests/scope.test.mjs) | 규칙 범위 화면과 파일 화면, 그 입구들. 가장 큰 답에서 규칙 범위와 파일 화면(층 하나를 한 쪽 50행으로 펼친 것까지)은 행 170개와 선 20개 이하다 | `fake-dom.mjs`, `focus-standin.mjs`, `home-standin.mjs`, `lens-contract.mjs`, `source-contract.mjs` |
| [`static/tests/search.test.mjs`](../src/inspan/gui/static/tests/search.test.mjs) | 상단 검색 상자(`search.mjs`): 강조 범위, 줄인 경로, 그룹 머리의 수, ChangeSet과 Edge 그룹 | `fake-dom.mjs`, `source-contract.mjs` |
| [`static/tests/source-contract.test.mjs`](../src/inspan/gui/static/tests/source-contract.test.mjs) | `source-contract.json`의 표본이 `source-contract.mjs`의 검사를 지난다. 실제 라우트는 `tests/test_gui_source.py`가 붙든다 | `source-contract.mjs` |
| [`static/tests/source.test.mjs`](../src/inspan/gui/static/tests/source.test.mjs) | 제목 경로가 없는 구역의 이름(`source.mjs`: 코드는 파일 전체, Markdown은 서문) | 없음 |
| [`static/tests/status.test.mjs`](../src/inspan/gui/static/tests/status.test.mjs) | 상태 배지, 문제에서 OK로 돌아온 알림, 「모델이 바뀌었습니다」(`status.mjs`) | 없음 |
| [`static/tests/steps.test.mjs`](../src/inspan/gui/static/tests/steps.test.mjs) | 업무 단계(`steps.mjs`): 레인 순서, 정거장, 재생 순서, 상태 기계 | `fake-dom.mjs` |
| [`static/tests/structure.test.mjs`](../src/inspan/gui/static/tests/structure.test.mjs) | 구조(`structure.mjs`): 주소와 옛 주소 바꿈, 흐름 지도 화살표(suggested 점선), 단계 옆 Node 박스 배치, 층 사이 수, 단계 차트, 화면의 토글·흐름·흐름 전체 묶음·단계 박스 접기·접힌 깊은 Node·하위 흐름·앞뒤 흐름·흐름 밖 목록·쪽·없는 흐름/층/type/Node 처리·옆 패널, 두 언어 문자열 | `fake-dom.mjs` |
| [`static/tests/strings.test.mjs`](../src/inspan/gui/static/tests/strings.test.mjs) | 두 언어의 문자열 키와 함수 인자 수가 같고, `index.html`의 `data-s` 키가 두 언어에 있다 | 없음 |
| [`static/tests/wiring.test.mjs`](../src/inspan/gui/static/tests/wiring.test.mjs) | 부품 사이의 규칙(`wiring.mjs`)과, `app.mjs`가 그 규칙을 제 부품으로 부르는지 | `fake-dom.mjs`, `focus-standin.mjs` |

대역과 표본은 같은 폴더에 있고 테스트가 아니다: `fake-dom.mjs`(DOM 대역), 계약 파일 다섯(`focus-`, `home-`, `lens-`, `review-`, `source-contract.json`. 서버 테스트와 화면 테스트가 함께 붙든다)과
그 표본 읽기(`*-contract.mjs`: 표본에 없는 요청·인자·필드를 결함으로 친다. 꼴을 견주는 함수는 다섯이 함께 쓰는 `contract-shape.mjs`에 있다), 대역 서버(`focus-standin.mjs`,
`home-standin.mjs`, `ledger-standin.mjs`, `lens-standin.mjs`, `review-standin.mjs`, `source-standin.mjs`).

**GUI 라우트 표**(`gui.server.App.routes`)

| 메서드·경로 | 핸들러 | Core 호출 | 화면 |
| --- | --- | --- | --- |
| `GET /api/project` | `gui.api.project_payload` | `ModelQuery.get_config`, 캐시된 `check_snapshot`(`result.broken`), `report.tokens.layer_names` | `app.loadProject` |
| `GET /api/broken?path=` | `gui.api.broken_payload` | 캐시된 `check_snapshot`의 깨진 레코드(모델 폴더·`trash/nodes` 경로만) | 깨진 Edge·View·Artifact·휴지통 항목 상세 |
| `GET\|HEAD /api/status` | `gui.api.status_payload`(1초 gate) | `model_store.inspect_pending`, `ModelCache.probe` | `status.poll` |
| `GET /api/search` | `gui.api.search_payload` | `gui.search.SearchIndex.tables`(캐시된 스냅샷의 Node·Edge·Artifact, ChangeSet 레코드와 Edge의 근거는 그 그룹을 답하는 첫 요청에서 스냅샷마다 한 번, `--ledger`면 `gui.overview.bulk_search_sources`), `gui.search.search`. `ModelQuery.search_nodes`는 부르지 않는다 | 검색 상자(`search.mjs`) |
| `GET /api/nodes/{id}` | `gui.api.node_detail` | `get_node`, `get_edges`, `impact`, `get_node_references`, `get_views`, `get_artifacts`, `get_content_schemas` | `DetailPanel.load` |
| `GET /api/nodes/{id}/impact` | `gui.api.impact_payload` | `ModelQuery.impact` | 영향 탭 |
| `GET /api/nodes/{id}/list` | `gui.api.node_list` | `get_edges`, `impact`, `get_node_references`, `get_views`, `get_artifacts` | `DetailPanel.moreRows`(상세의 「더 보기」) |
| `GET /api/nodes/{id}/related` | `gui.api.related_payload` | `ModelQuery.related` | 화면에서 부르지 않음(API 전용) |
| `GET /api/nodes/{id}/code-targets` | `gui.api.code_targets_payload` | `code_targets.code_targets`, `test_runs.list_test_runs` | 구현 탭 |
| `GET /api/history?node=&entity=&target=&limit=&offset=`, `/api/history/{chg}`, `/api/history/{chg}/diff` | `history_list`, `history_trace`, `history_diff` | `HistoryCache`가 보관한 `HistoryQuery` 하나(`list_changes`의 `limit`·`offset`, `gui.counts`는 `history_counts`, `gui.shown`은 카드에 보이는 줄 전체의 명령) | 이력 탭(20개씩 더 보기, 줄을 펼치면 trace 요약 + diff), 하네스 띠(`limit=6`) |
| `GET /api/quality` | `gui.api.quality_payload` | `design_quality.inspect_quality` | 품질 탭 |
| `GET /api/views`, `/api/views/{id}` | `views_payload`, `view_payload` | `ModelQuery.get_views`/`get_view` | 문서 화면 |
| `GET /api/artifacts`, `/api/artifacts/{id}` | `artifacts_payload`, `artifact_payload` | `get_artifacts`, `artifact_observation.get_artifact_status` | 목록도 `{id}`도 화면에서 부르지 않는다. 옛 파일 주소 `#flow/<artifact id>`는 파일 화면 `#focus/file/<id>`로 간다 |
| `GET /api/overview` | `gui.overview.overview_payload` | `design_overview.collect`(캐시) | 전체 플로우 |
| `GET /api/drift` | `gui.api.drift_payload` | `drift.drift_report` | 화면에서 부르지 않음 |
| `GET /api/pending/item?path=&lang=` | `gui.approve.item_payload` | 같은 목록 규칙으로 고른 준비 파일 하나와 옆 승인 파일, 캐시된 스냅샷(`Names.of`), `plain_summary`·`operation_line`·`required_lines`, `cli.apply.git_user_name`. 본문 256KiB 이하 | 승인 대기 카드의 검토 패널 |
| `GET /api/pending` | `gui.pending.pending_payload` | `design/`와 그 바로 아래 폴더의 `*.prepared.json`·`prepared.json`(링크·작업 폴더 제외, 목록에 오를 요청 옆의 승인 파일만 읽음), 이력의 ChangeSet 경로, 요청 재구성(`request_holds`). 16,384바이트 상한 | 전체 플로우의 승인 대기 카드(`pending.mjs`) |
| `GET /api/open-items` | `gui.api.open_items_payload` | `open_items.open_items`(명령의 `--project`는 앱 폴더, 이력 색인은 `HistoryCache`의 것. 유효하지 않은 모델은 `gui.unavailable`). 질문은 `ledger_questions_of`. `activity`는 작업 수, `notifications`는 AI 활동 수이며 기본 작업에서 `decisions`를 뺀다. `notificationItems`는 주의 알림 미리보기 10행이다. 전체 알림은 `who=human&category=decisions`로 읽는다. 작업은 `work.human`·`work.ai`로 묶어 10행, `FOLDABLE` 범주가 `FOLD_AT`개를 넘으면 `folded` 요약 한 행. `who`·`offset`이면 그 묶음 50행, `category`(`who`와 함께)면 그 범주만 | Home과 전체 플로우의 남은 일 카드(`open-items.mjs`) |
| `GET /api/steps` | `gui.steps.steps_payload` | `ModelQuery`(캐시)의 nodes·edges·artifacts·broken | 업무 단계 |
| `GET /api/structure`, `/api/structure/flow/{id}`, `/api/structure/flow/{id}/rests`, `/api/structure/unassigned`, `/api/structure/layers`, `/api/structure/layer/{L}`, `/api/structure/area`, `/api/structure/node/{id}` | `gui.structure.structure_flows`·`structure_flow`·`structure_rests`·`structure_unassigned`·`structure_layers`·`structure_layer`·`structure_area`·`structure_node` | `ModelQuery`(캐시)의 nodes·edges·artifacts·broken(흐름은 `gui.steps`), type 카탈로그 | 구조 |
| `GET /api/bulk` | `gui.overview.bulk_answer`(`bulk_payload`, `BulkCache`) | `ledger.ledger_status`, `ledger.source_map`(`inspan gui --ledger --index`로 받은 두 작업 문서를 매번 다시 읽음; `--root`면 `bulk_input.with_root`로 옮긴 폴더에서 원본을 읽음; 진행 상태와 대응표를 파일 바이트·snapshotHash로 함께 60초 캐시하고, 둘 다 캐시에서 온 답만 `gui.cached`가 `true`. 답은 대응표와 배치 표를 싣지 않고, 장부 카드의 목록 첫 쪽과 수를 `gui.overview.bulk_lists`가 `gui.find.find_list`로 만든다) | `bulk.mjs` 로더만 부른다: 전체 플로우 화면의 "문서에서 모델로" 카드·하네스. 옵션이 없으면 `result: null`. 읽지 못하면 200 `result: null`, `gui.unavailable`(`ledger_unreadable`). `gui.snapshotHash`는 답을 만든 스냅샷 |
| `GET /api/edges?status=&from=&to=&limit=&offset=` | `gui.api.edges_payload` | `ModelQuery.get_edges`(양끝 Node의 층으로 거르고 id 순서의 한 쪽, `limit` 0–500; `gui.groups`는 그 status의 모든 Edge를 층 쌍으로 셈) | 페이지에는 부르는 곳이 없다(전체 플로우의 제안 Edge 카드는 `/api/overview`의 층 쌍 수를 쓴다). CLI `inspan edges`와 같은 답(`origin`은 `--details`의 것)을 내도록 남겨 둔다 |
| `GET /api/bulk/nodes/{id}` | `gui.overview.bulk_node_payload` | 같은 캐시의 `source_map` | 상세의 출처 탭(정확·추정 출처, 걸린 질문) |
| `GET /api/bulk/sections/{id}` | `gui.overview.bulk_section_payload` | `bulk_input.section_text` | 출처 탭에서 구역 원문 펼치기 |
| `GET /api/reports/{kind}` | `App.report_payload` | `report.renderer.render_report` | 화면에서 부르지 않음 |
| `GET /api/exports?budgetMs=` | `gui.export.exports_payload` | `load_index`, `Currency.lookup`(모르는 값만 예산 안에서 계산, 남은 것은 `pending`) | 문서 화면(저장 목록과 현재성 배지, `gui.sourceMap`, 폴더가 없을 때의 명령 카드 안내와 `mkdir -p` 접두 `exportDirExists`) |
| `GET /api/find?kind=suggested_edges&view=&pair=&type=&node=&reach=&limit=&offset=` | `gui.review.find_payload` | `ReviewIndex.ranked`(캐시된 스냅샷의 Edge; 이득은 `ModelQuery.impact(edges=)`, `closesCycle`은 `ModelQuery.impact(from)`, 반대 방향 쌍의 순환은 `proposal_compiler.cycle_path`), `node`가 있으면 `ModelQuery.get_node`, `reach`가 있으면 `gui.reach`의 경로 | 검토 탭의 목록(50행씩) |
| `GET /api/review/summary` | `gui.review.summary_payload` | 같은 `ReviewIndex`의 요약 부분(`current`; `ModelQuery.impact`를 부르지 않는다): 캐시된 `check_snapshot`(`gui.api.validation_status`), `cycle_path`·`cycle_edges`(모델의 Edge 전체) | 검토 탭 배지 숫자, 레인 목록과 진행, 배치 준비 가능 여부 |
| `GET /api/review/edges/{id}` | `gui.review.edge_payload` | `ModelQuery.get_edge`, `ReviewIndex.creator`(`changes/*.json`을 `project_access` read로), `--ledger`면 `ledger.citation_targets`·`expected_change_set_id`, `bulk_input.whole_file_ids` | 검토 탭의 근거 패널 |
| `GET /api/review/sessions?limit=&offset=` | `gui.sessions.sessions_payload` | 작업 폴더의 기록, 캐시된 스냅샷의 `change_paths`, 열린 배치의 요청 재구성(`request_holds`)으로 상태를 계산한다 | 검토 탭의 배치 목록 |
| `GET /api/review/sessions/{id}` | `gui.sessions.session_payload` | 같음. 카드 행의 `current`는 캐시된 `ModelQuery`의 지금 Edge | 배치 카드, [다시 준비] |
| `GET /api/focus/node/{id}` | `gui.focus.focus_node` | `ModelQuery.get_node`, `FocusIndex`(캐시된 스냅샷의 Edge와 Artifact를 스냅샷마다 한 번 훑는다), `ModelQuery.incomplete`. Core의 다른 조회는 부르지 않는다. 본문은 16,384바이트 이하, 묶음 20개 이하, 묶음마다 행 6개 이하 | 연결 탭: 대상 Node, 판정 줄, 위·아래 묶음 |
| `GET /api/focus/node/{id}/group?side=&group=&offset=&limit=` | `gui.focus.focus_group` | 같은 `FocusIndex`. `side`와 `group`은 꼭 있어야 하고, 한 쪽은 50행까지다. 파일 행은 바인딩 하나이고 `nodePath`를 싣는다 | 연결 탭에서 묶음 하나 펼치기 |
| `GET /api/focus/node/{id}/reach?dir=` | `gui.lens.focus_reach` | `gui.reach.ReachIndex`: 아래쪽은 `ModelQuery.impact_tree(include_suggested=True)`, 위쪽은 `design_overview.rests_on_reach`, 끊김은 `gui.focus.marks`. `dir`(`down`·`up`)은 꼭 있어야 한다. 본문 16,384바이트 이하, 단계 7개, 끊김 행 10개 이하 | Focus의 아래·위 도달 렌즈 |
| `GET /api/focus/rule/{id}` | `gui.lens.focus_rule` | `HomeIndex.rule_files`(`rule_scope.files_for_rule_query`), `rule_scope.scope_of`, `gui.focus.folder_tree`·`tree_rows`(나무는 요청당 한 번). 본문 16,384바이트 이하 | Focus의 규칙 범위 렌즈 |
| `GET /api/focus/file/{id}` | `gui.lens.focus_file` | 캐시된 스냅샷의 Artifact 레코드와 Node, `rule_scope.rules_for_path_query`(`HomeIndex`의 `ScopeIndex`). 본문 16,384바이트 이하 | Focus의 파일 |
| `GET /api/focus/file/{id}/group?group=&offset=&limit=` | `gui.lens.focus_file_group` | 같은 것. `group`은 `L0`–`L6`, `units`, `rules` 가운데 하나이고 한 쪽은 50행까지다 | 파일의 묶음 하나 펼치기 |
| `GET /api/focus/node/{id}/source` | `gui.source.focus_source` | `SourceIndex`(서버의 장부·색인과 `ledger.source_map`, 스냅샷과 두 파일의 stat 키), `gui.history.records`(Node를 만든 ChangeSet), `gui.history.table_of`(마지막으로 쓴 committed 항목). 장부가 없거나 읽을 수 없으면 출처 줄이 그렇다고 말하고 렌즈는 null. 본문 16,384바이트 이하 | Focus 카드의 출처 줄과 출처 렌즈 |
| `GET /api/focus/node/{id}/source/group?part=&document=&offset=&limit=` | `gui.source.focus_source_group` | 같은 것. `part`는 `own`, `file`, `approximate`; `document`는 그 가운데 한 문서 | 출처 렌즈의 묶음 펼치기 |
| `GET /api/focus/doc/{id}`, `/api/focus/doc/{id}/group?group=&offset=&limit=` | `gui.source.focus_doc`, `focus_doc_group` | 같은 `SourceIndex`. 문서 ID는 색인 파일 ID(`gui.find.FILE_ID` 꼴, 나뉜 파일의 `.2`도). 장부가 없으면 `result: null`과 `gui.unavailable` | 문서 Focus |
| `GET /api/focus/batch/{id}`, `/api/focus/batch/{id}/group?group=&document=&offset=&limit=` | `gui.source.focus_batch`, `focus_batch_group` | 같은 `SourceIndex`, ChangeSet의 실행 상태는 `gui.history.table_of` | 배치 Focus |
| `GET /api/focus/change/{id}`, `/api/focus/change/{id}/group?group=&offset=&limit=` | `gui.history.focus_change`, `focus_change_group` | `HistoryTable`(이력 상태마다 한 번), `HistoryQuery.trace`(ChangeSet마다 한 번), 캐시된 스냅샷(대상의 지금 모습), 기대한 배치는 `SourceIndex`. 본문 16,384바이트 이하 | ChangeSet Focus |
| `GET /api/focus/file/{id}/doc` | `gui.source.focus_file_doc` | 캐시된 스냅샷의 Artifact, `SourceIndex`의 경로 표(`ledger._app_path`, NFC) | 파일 Focus에서 문서로 |
| `GET /api/home` | `gui.find.home_payload` | `HomeIndex`(스냅샷마다 한 번, `FocusIndex` 위에서 만든다), `workflows` 런처는 `ReachIndex.workflow_numbers`(스냅샷마다 한 번, 모든 L1 Node의 아래쪽 도달), `gui.review`의 레인 수, `--ledger`면 `documents` 런처는 `gui.source.SourceIndex`. Core의 조회를 더 부르지 않는다. 본문 16,384바이트 이하, 칸 96개, 런처 7개 | 모델 전체의 연결 현황 매트릭스와 런처 |
| `GET /api/find?kind=&…&offset=&limit=` (`kind`가 `suggested_edges`가 아닐 때) | `gui.find.find_list` | 같은 `HomeIndex`. `rules`·`files`는 `rule_scope.scope_index`와 `files_for_rule_query`, `kind=ids`는 `OverviewCache`의 `design_overview.collect` 수치·`BulkCache`의 대응표·`gui.api`가 읽는 이력, `kind=reach`와 `workflows`의 수는 같은 스냅샷의 `ReachIndex`. `documents`·`batches`·`questions`는 `gui.source.SourceIndex`(장부의 `ledger.source_map`), `changes`는 `gui.history.HistoryTable`(`HistoryQuery.list_changes`; `node`면 Core의 역할 탐색). 한 쪽은 50행, 65,536바이트까지다 | Home의 수와 전체 플로우의 수가 여는 목록 |
| `POST /api/review/sessions` (`--read-only`이면 없음) | `gui.sessions.create_session` | `proposal_compiler.cycle_path`, `graph_traversal.confirmed_dependencies`, `compile_proposal`, `apply_engine.prepare_apply`(실패가 `STALE_REVISION`이면 `describe_stale`), `cli.common.write_output_bytes` | [배치 준비] |
| `POST /api/review/sessions/{id}/abandon` (`--read-only`이면 없음) | `gui.sessions.abandon_session` | Core 호출 없음. `cli.common.write_output_bytes` | 배치 버리기 |
| `POST /api/review/defers` (`--read-only`이면 없음) | `gui.sessions.save_defers` | Core 호출 없음(항목 검사는 캐시된 스냅샷으로). `cli.common.write_output_bytes` | [보류 저장] |
| `POST /api/pending/apply` (`--read-only`이면 없음) | `gui.approve.apply_pending` | `gui.pending.load`·`waiting`, 승인 기록은 `cli.common.write_output_bytes`(배타 생성), `apply_engine.apply_changeset`(Core 프로젝트 잠금) | 검토 패널의 「승인하고 적용」·「적용」 |
| `POST /api/pending/reject` (`--read-only`이면 없음) | `gui.approve.reject_pending` | 같은 검사, `rejected` 기록을 `cli.common.write_output_bytes`로. 모델은 건드리지 않는다 | 검토 패널의 「거부」 |
| `GET /api/deferred` | `gui.deferred.deferred_payload` | `change_review.deferred_queue` | 승인 대기 카드의 사후 검토 목록 |
| `POST /api/deferred/accept` (`--read-only`이면 없음) | `gui.deferred.accept_deferred` | `change_review.record_change_review`(사람의 수락, `reviewedVia: gui`) | 사후 검토 수락 |
| `POST /api/deferred/rollback` (`--read-only`이면 없음) | `gui.deferred.rollback_deferred` | `rollback.prepare_rollback`, `cli.common.write_output_bytes`(`design/`에 새 준비 파일) | 사후 검토의 rollback 준비 |
| `POST /api/export` | `gui.export.export_document` | `render_view`/`render_report`, `cli.common.write_output_bytes`, `load_index`(쓰기 직전에 다시 읽어 읽을 수 없으면 색인을 건너뛰고 경고), `atomic_write` | 저장 폼 |
| `GET /views/{id}/render.html`, `/reports/{kind}/render.html` | `Handler._document`(토큰 불필요; `X-Inspan-Preview: check`면 실패를 오류 봉투 JSON으로 답하고 렌더한 문서를 `PreviewHandoff`에 둠) | `render_view`/`render_report`(html), `App.rendered` | 미리보기(확인 요청 뒤 iframe) |

### 6.3 schemas/

모든 파일은 [`schemas`](../schemas)에 있다. 버전 규칙은 [2절](#스키마-폴더)에 있다.

| 파일 | 검증 대상 |
| --- | --- |
| [`node.schema.json`](../schemas/node.schema.json) | Node envelope(id, key, layer, type, lifecycle, content 객체). `model/nodes`, trash의 `node` |
| [`edge.schema.json`](../schemas/edge.schema.json) | Edge(type, status, origin, reason, watchPaths) |
| [`view.schema.json`](../schemas/view.schema.json) | View(sections[{title, nodeIds}]) |
| [`config.schema.json`](../schemas/config.schema.json) | `config.json`. `validation` 하위 스키마는 `ContentValidator`도 재사용 |
| [`artifact.schema.json`](../schemas/artifact.schema.json) | Artifact(선택 units, binding `implements`·`verifies`·`follows`·`deviates`·`consumes`와 선택 `unitId`·`nodePath`, 선택 `condition`) |
| [`changeset.schema.json`](../schemas/changeset.schema.json) | ChangeSet(status 9종, trigger, operations(repair 연산 포함), impacts, 선택 `impactHops`, 선택 `proposalHash`, approval, validation, reverts, gitCommits, erasedNodeIds, restructuring) |
| [`proposal.schema.json`](../schemas/proposal.schema.json) | Modeling Proposal(kind, proposalId, operations, questions, structuralSuggestions, impactHints, restructuring). 일반 연산만, 또는 repair 연산(`replace_*`, `discard_*`, `restore_journal_*`, `rekey_node`)만 담는다. 저장하지 않는 입력 계약 |
| [`trash.schema.json`](../schemas/trash.schema.json) | 휴지통 항목 |
| [`erasure-tombstone.schema.json`](../schemas/erasure-tombstone.schema.json) | 영구 삭제 ID 예약 |
| [`restructuring.schema.json`](../schemas/restructuring.schema.json) | 분할·병합 배정 계획(활성 또는 소거된 계획). Artifact 참조는 binding의 다섯 관계를 모두 받는다 |
| [`content-registry.json`](../schemas/content-registry.json) | 내장 content 스키마 카탈로그, 스키마별 추가 검사 ID/version과 기본 바인딩(L1 `domain_rule` → `core.state-machine@0.0.1`) |
| [`state-machine.content.schema.json`](../schemas/state-machine.content.schema.json) | `core.state-machine`: description, states, transitions, rules, 최상위 `x-` 주석 키 |
| [`description.content.schema.json`](../schemas/description.content.schema.json) | `core.description`: 비어 있지 않은 description |
| [`acceptance-criteria.content.schema.json`](../schemas/acceptance-criteria.content.schema.json) | `core.acceptance-criteria`: description과 acceptanceCriteria 배열 |
| [`business-rule.content.schema.json`](../schemas/business-rule.content.schema.json) | `core.business-rule`: description, parameters, conditions, formula, examples, exceptions, appliesTo, 최상위 `x-` 주석 키 |
| [`permission-matrix.content.schema.json`](../schemas/permission-matrix.content.schema.json) | `core.permission-matrix`: description, roles, actions, resources, grants, appliesTo, 최상위 `x-` 주석 키 |
| [`policy.content.schema.json`](../schemas/policy.content.schema.json) | `core.policy`: description, statements, exceptions, appliesTo, 최상위 `x-` 주석 키 |
| [`type-catalog.json`](../schemas/type-catalog.json) | 레이어별 권장 type과 한 줄 설명(검증 아님, 품질 경고 근거, `init`이 쓰는 content 연결의 대상), Edge type별 의미(`edgeTypes`, `types --content`) |
| [`prepared-apply.schema.json`](../schemas/prepared-apply.schema.json) | prepare 결과(`impactAnalysis`·`approvalRequirement.requiredBy` 포함, 선택 `impactHops`) |
| [`approval.schema.json`](../schemas/approval.schema.json) | 승인 기록 |
| [`change-review.schema.json`](../schemas/change-review.schema.json) | 사후 검토 수락 기록(`decision: accepted`, `reviewedVia`, `ai_decision`이면 `reason`·`evidence`) |
| [`decision-ack.schema.json`](../schemas/decision-ack.schema.json) | 사람의 AI 결정 확인 기록(`through`, `acknowledgedBy`, `acknowledgedVia`) |
| [`important-kept.schema.json`](../schemas/important-kept.schema.json) | 중요 값을 바꾸지 않고 유지한 기록(`nodeId`·`path`·`value`·`why`, `keptBy`·`keptByKind`, `asked`·`requestedValue`, `reason`, `refs`) |
| [`transaction.schema.json`](../schemas/transaction.schema.json) | Apply 저널 manifest(선택 `files[].beforeOpaque`, 마이크로초 `createdAt`) |
| [`validation.schema.json`](../schemas/validation.schema.json) | 적용 후 검증 보고(쓴 Node 행 + `coverage`) |
| [`apply-result.schema.json`](../schemas/apply-result.schema.json) | apply 명령 출력 |
| [`prepared-erasure.schema.json`](../schemas/prepared-erasure.schema.json) | 영구 삭제 준비 결과 |
| [`erasure-event.schema.json`](../schemas/erasure-event.schema.json) | 영구 삭제 저널·영수증 |
| [`artifact-observation.schema.json`](../schemas/artifact-observation.schema.json) | 관찰 요청·기록 |
| [`impact-review.schema.json`](../schemas/impact-review.schema.json) | 영향 검토 준비·요청·기록 |
| [`test-run.schema.json`](../schemas/test-run.schema.json) | 테스트 실행 요청·기록 |
| [`git-link.schema.json`](../schemas/git-link.schema.json) | Git 연결 요청·기록 |
| [`intake.schema.json`](../schemas/intake.schema.json) | input bundle, interview brief, question |
| [`bulk-input.schema.json`](../schemas/bulk-input.schema.json) | 폴더 카탈로그(`input_catalog`), 구역 색인(`section_index`), 장부(`ledger`), 묶음 지시서(`batch_brief`) |
| [`scan-inventory.schema.json`](../schemas/scan-inventory.schema.json) | 기존 앱 인벤토리(`scan_inventory`): 파일 역할과 사실(manifest·unit·import·heading·config) |
| [`quality-report.schema.json`](../schemas/quality-report.schema.json) | `inspan quality` 출력(런타임은 쓰지 않고 테스트만 사용) |
| [`answers.schema.json`](../schemas/answers.schema.json) | 질문 답 items 또는 draft settle 입력. 두 모드는 혼합하지 않는다 |
| [`audit-record.schema.json`](../schemas/audit-record.schema.json) | 사람 터미널 또는 all 범위 AI의 표본 시작·판정 append-only 레코드 |

### 6.4 agents/와 adapters/

두 폴더는 `__init__.py` 없는 데이터 폴더이며 wheel 안 `inspan/agents`, `inspan/adapters`로 실린다.

| 파일 | 역할 | 읽는 곳 |
| --- | --- | --- |
| [`agents/README.md`](../agents/README.md) | 역할 목차(한국어), 사용 명령 | 사람 |
| [`agents/common.md`](../agents/common.md), [`common.brief.md`](../agents/common.brief.md) | 모든 역할 공통 규칙. 레이어 분류, Core 조회 우선, 정식 JSON 직접 수정 금지, 승인 준수, 거부·충돌·복구 처리, 코드 binding·repair·근거 강도의 정본, 출처 충돌(`conflicts-open`: 묻기, 요청이 통일을 원하면 근거가 가장 강한 해석으로 맞추고 항목은 연 채 확인 질문), 사후 검토(`deferred-review`)와 무인 반복(`ai-loop`), 작업 파일은 `design/`. brief는 한 줄 매 턴 규칙과 `(id)` 구역 가리킴(약 2.8 KB) | `agent_adapter.show_agent`(항상 첫 파일: 전체면 `common.md`, `--brief`면 `common.brief.md`), `tests/test_agent_docs.py` |
| [`agents/interview.md`](../agents/interview.md), [`interview.brief.md`](../agents/interview.brief.md) | 의도·근거 추출, 1–2개 선택 질문 | `inspan agent show interview [--brief]` |
| [`agents/modeling.md`](../agents/modeling.md), [`modeling.brief.md`](../agents/modeling.brief.md) | 레이어·Node 경계·Edge 판단과 Proposal 작성(바뀌는 필드만, 짧은 reason, `x-important`는 원칙·중요·앞으로도 유지라고 한 값에만) | `inspan agent show modeling [--brief]` |
| [`agents/change-planning.md`](../agents/change-planning.md), [`change-planning.brief.md`](../agents/change-planning.brief.md) | 영향 후보 판단과 prepare 인계 | `inspan agent show change-planning [--brief]` |
| [`agents/implementation.md`](../agents/implementation.md), [`implementation.brief.md`](../agents/implementation.brief.md) | 승인된 적용, 코드 수정, 실제 검사, 관찰·영향 보고. 요청한 결과를 무력화하는 관측까지가 범위(`requested-outcome`), 설계가 맞는 버그 수정(`code-only-fix`), `finish` 결과 읽기. 서브에이전트에 코드를 맡길 때의 규칙(`delegation` 구역: 누가 쓰고 누가 연결하는지, worktree, 병렬 세션) 검토된 설계 정리·알려진 연결을 테스트 전에 마치고, 명시적 다중 변경 범위와 후보별 묶음 검토를 사용한다. | `inspan agent show implementation [--brief]`, `tests/test_delegation_guidance.py` |
| [`agents/scanner.md`](../agents/scanner.md), [`scanner.brief.md`](../agents/scanner.brief.md) | 폴더 단위 묶음(문서 카탈로그·기존 앱 인벤토리)을 읽고 사실(`source_explicit`)과 해석(`inferred`)을 구분해 설계 복원 Proposal 작성. 대량 입력·병렬 묶음 규칙은 여기에만 있다 | `inspan agent show scanner [--brief]` |
| [`adapters/README.md`](../adapters/README.md) | 공통 진입 지침과 도구별 설치 형식의 경계 설명 | 사람 |
| [`adapters/common.md`](../adapters/common.md) | 공통 본문 템플릿(`<!-- inspan:template:start -->` … `<!-- inspan:template:end -->`). 설치 시 도구별 마커와 `inspan.__version__`을 붙인다. 역할 brief로 가는 라우터: brief 명령, `inspan context`와 `git ls-files ':!.inspan' ':!design'`로 방향 잡기(앱 변경 요청은 파일 목록, `context`, 두 brief를 셸 호출 하나로), brief를 읽기 전에도 지킬 규칙(덜 정해진 요청, `x-important`, Proposal로만 쓰기)과 코드 위임 규칙의 요약(지침 파일을 받는 서브에이전트가 읽는다) | `agent_adapter._block`, `block_body` |

기본 적재량(`agent show <role> --brief` = 공통 브리프 + 역할 브리프)은 역할마다 10 KiB 이내다.
전체 지침 파일은 제목 뒤 전부가 `<!-- section: <id> -->` 구역으로 나뉘고 id는 모든 파일에서 유일하며, 지침·문서의
`--section` 명령은 실제 id만 가리킨다. 문서의 `inspan` 명령은 실제 파서와 대조된다(`tests/test_agent_docs.py`).
brief 파일이 없으면 `--brief`는 `AGENT_BRIEF_MISSING`이고, 메시지가 전체 지침을 보는 명령(`inspan agent show <role>`)을 알려 준다.

| adapter | 설치 위치 | 특이점 |
| --- | --- | --- |
| `codex` | `AGENTS.md` | `adapters/common.md`의 본문에 Codex 마커와 패키지 버전을 붙임. nonempty `AGENTS.override.md`가 있으면 shadowed로 거부 |
| `claude` | `CLAUDE.md` | 기존 nonempty `AGENTS.md`가 있으면 `@AGENTS.md` import를 앞에 넣는다 |
| `cursor` | `.cursor/rules/inspan.mdc` | `alwaysApply` frontmatter가 있는 전용 파일 |
| `gemini` | `GEMINI.md` | 마커만 바꿈 |
| `copilot` | `.github/copilot-instructions.md` | 마커만 바꿈 |

### 6.5 docs/

| 문서 | 한 줄 설명 |
| --- | --- |
| [README.md](README.md) | 문서 목차(영문). 무엇이 wheel에 실리고 무엇이 checkout에만 있는지 |
| [architecture.md](architecture.md) | 이 문서. 전체 설계 지도 |
| [cli.md](cli.md) | CLI 사용 계약. 실행 환경, init, `--project`/`--wait`, 조회·이력·Git·삭제·Artifact·파이프라인·출력·종료 코드 |
| [contracts.md](contracts.md) | 데이터 계약(Node/Edge/View/ChangeSet/Artifact/Config, id·key·revision, Edge 영향 의미, cache) |
| [modeling-protocol.md](modeling-protocol.md) | Interview → Modeling → Proposal → compile → Planning → prepare/approve/apply 역할 경계와 연산 대응 |
| [intake.md](intake.md) | `ingest`/`interview` 계약 |
| [bulk-input.md](bulk-input.md) | `inspan bulk` 계약(폴더 카탈로그·분류, 구역 색인, 묶음, 장부, 원문 변경 추적, 갈라진 장부와 `bulk merge`) |
| [scanner.md](scanner.md) | `inspan scan` 계약(기존 앱 인벤토리, 파일 역할과 사실, Scanner 역할의 입력, `validate-proposal --inventory`) |
| [ai-adapters.md](ai-adapters.md) | init --adapter와 부분 실패 복구, adapter install/status/upgrade/remove, agent show(--brief/--toc/--section)/context 계약 |
| [project-modeling-guidance.md](project-modeling-guidance.md) | 프로젝트별 모델링 지침을 Node와 View에 두고 `agent context`로 읽는 방법 |
| [proposal-compiler.md](proposal-compiler.md) | Compiler 설계 기록 |
| [apply-engine.md](apply-engine.md) | Apply Engine 실행·승인·복구 계약 |
| [repair.md](repair.md) | 깨진 모델 레코드를 `repair` ChangeSet 연산으로 복원·재작성하는 계약(외부 편집 판정, 저널 형식, 두 복구 경로) |
| [operation-approval.md](operation-approval.md) | 작업별 추가 승인(`requiresExplicitApprovalForOperations`)과 사후 검토(loop 모드, `approval.deferReview`) 계약 |
| [content-schemas.md](content-schemas.md) | 내장 content 스키마 선택·검증 계약, 예약 주석(`x-conflicts` 충돌 기록), 규칙 검사 `checks` 필드 |
| [history.md](history.md) | `log`/`trace`/`diff` 계약 |
| [rollback.md](rollback.md) | 보정 ChangeSet 실행 계약 |
| [node-restructuring.md](node-restructuring.md) | 휴지통·복원·영구 삭제 계약 |
| [node-restructuring-execution.md](node-restructuring-execution.md) | 분할·병합의 책임·참조 재배분 계약 |
| [impact-review.md](impact-review.md) | 영향 처리와 후속 검증 기록 |
| [lite-workflow.md](lite-workflow.md) | 가벼운 작업 흐름: `init --preset lite`, 한 번에 적용하는 `change`, `--observe`, `impact-review record` 플래그, lite에서 생략할 수 있는 단계 |
| [open-items.md](open-items.md) | `inspan open-items` 계약(변경 뒤 남은 일: 질문·추정·구현·골격·draft·이관 범주, 다음 명령, JSON 모양, `--fail-on` CI 게이트) |
| [design-quality.md](design-quality.md) | `inspan quality` 계약 |
| [artifacts.md](artifacts.md) | Artifact 모델과 파일 관찰 계약 |
| [code-linking.md](code-linking.md) | 구현 코드 연결 계약(단위, drift, implementation-check, 테스트 근거, 연결 강도, 규칙 검사 `rules --check`) |
| [implementation-workflow.md](implementation-workflow.md) | Implementation 역할 실행 순서(관찰 → 테스트 → 기록 → 검토), `finish`와 코드만 고치는 `fix` |
| [git-integration.md](git-integration.md) | Git 연동 실행 계약 |
| [view-renderer.md](view-renderer.md) | `inspan render` 계약 |
| [report.md](report.md) | `inspan report design-status` 계약 |
| [gui.md](gui.md) | GUI 사용 문서(화면, 저장, 보안, API, 오류 코드, 캐시) |
| [evals.md](evals.md) | 호스트 행동 평가 하네스(`tests/evals/`). 과제 형식, 실행, 채점 검사, 결과·비교 형식, 오류 코드 |
| [`scan-workflow.md`](scan-workflow.md) | 골격·구조화 추정·답·draft 정리·보류·코드 이관·표본 감사의 통합 계약 |

### 6.6 tests/fixtures/

테스트 데이터다. wheel에 실리지 않는다. 원본을 직접 열어 잠그지 않는다(테스트는 임시 복사본을 쓴다).

| 경로 | 내용 | 쓰는 곳 |
| --- | --- | --- |
| [`minimal/`](../tests/fixtures/minimal) | 가장 작은 사건 처리 모델(Node 5, Edge 4, View 1, `awaiting_approval` ChangeSet 1, 입력 메모, `proposals/`) | `tests/project_support.py`(기본 fixture) |
| [`todolist/`](../tests/fixtures/todolist) | 실제 TodoList 웹앱(`dist/`)과 7-레이어 설계(Node 8, Edge 13, 실제 승인 ChangeSet 2건), `design/`의 Proposal 2개(`bootstrap`, `hold`), `serve.py`(127.0.0.1:7407), `check_design.py`, `tests/`, `implementation-map.json`, 설치된 `AGENTS.md` | `tests/test_cli.py`, `test_design_quality.py`, `test_graph_layout.py`, `implementation-workflow/run.py` |
| [`implementation-workflow/`](../tests/fixtures/implementation-workflow) | TodoList 제목 제한 120→160 변경을 설계부터 implementation-check까지 재현(`run.py`, `title-limit.test.mjs`) | `tests/test_implementation_workflow.py` |
| [`modeling-guidance/proposal.json`](../tests/fixtures/modeling-guidance/proposal.json) | 용어·모델링 기준을 Node/View로 만드는 Proposal | `tests/test_cli.py` |
| [`agent-evaluation/`](../tests/fixtures/agent-evaluation) | 실제 대화 한 번의 Interview → Modeling → Planning 기록(`brief.md`, `interview.json`, Proposal 3개) | `tests/test_agent_workflow.py`, `test_balanced_approval.py`, `test_cli.py` |
| [`overview-traces/collect.json`](../tests/fixtures/overview-traces/collect.json) | `design_overview.collect` 출력의 저장본 | `tests/test_design_overview_reach.py` |
| [`p4-kept/answers.json`](../tests/fixtures/p4-kept/answers.json) | GUI 읽기 답(Focus, 목록, 렌즈, Home, 이력, 검색)의 저장본 | `tests/test_gui_kept_p4.py` |
| [`review-queue/answers.json`](../tests/fixtures/review-queue/answers.json) | `reach` 인자가 없는 검토 큐 답의 저장본 | `tests/test_gui_review_reach.py` |
| [`rule-scope/rules-output.json`](../tests/fixtures/rule-scope/rules-output.json) | `inspan rules` 출력의 저장본 | `tests/test_rule_scope_query.py` |
| [`test-output/`](../tests/fixtures/test-output) | 테스트 러너 출력 저장본(vitest 통과·ANSI 색 실패, Jest 실패, vitest + node:test 한 출력) | `tests/test_finish.py`(`ParseCountsTests`) |

### 6.7 tools/

| 파일 | 역할 | 쓰는 곳 |
| --- | --- | --- |
| [`check_harness.py`](../tools/check_harness.py) | `tests/harness_quick.json`의 고정된 검사만 실행하고 `runs/`의 새 폴더에 JSON·Markdown 결과 저장. 실제 LLM 호출과 전체 discovery 없음 | 빠른 CI, CONTRIBUTING, `tests/test_harness_runner.py` |
| [`check_distribution.py`](../tools/check_distribution.py) | 격리 wheel 빌드 또는 `--wheel`·`--dist-dir`의 기존 wheel 검사·바이트 대조(GUI 데이터 파일은 `gui_data_files`가 고른다. `__pycache__`·`*.pyc`는 배포물이 아니므로 찾지 않는다)·격리 설치 후 진입점·GUI smoke·설치형 CLI로 `JOURNEY_MODULES` 중 CLI를 자식 프로세스로 띄우는 테스트만 재실행(`wheel_journeys`). 기존 wheel을 주면 재빌드하지 않는다. 먼저 `check_tracked`로 경고한다 | CI, CONTRIBUTING, `tests/test_check_distribution.py` |
| [`ci_plan.py`](../tools/ci_plan.py) | 전체 Git diff의 변경 경로로 `docs`·`standard`·`full` 검사 범위와 matrix를 정한다. 삭제·이동도 포함하며, 변경 목록을 확정할 수 없거나 수동 실행이면 `full` | Core CI, `tests/test_ci_plan.py` |
| [`run_ci_tests.py`](../tools/run_ci_tests.py) | 전체 unittest를 모듈 단위로 별도 프로세스에 나누고 시간·결과를 기록한다. 발견한 test ID와 결과를 대조해 누락·중복·실패·프로세스 오류를 거부한다. 시간 가중치는 실행 순서에만 사용한다 | Core CI, CONTRIBUTING, `tests/test_ci_runner.py` |
| [`check_release_ci.py`](../tools/check_release_ci.py) | 지정 Core 실행의 성공과 정확한 커밋 일치, 또는 최신 main Core 실행의 성공과 조상 관계·Core 입력 불변을 검사한다. 여섯 전체 플랫폼 job의 성공이 필요하며 축소 검사 성공은 릴리스 근거로 쓰지 않는다 | 배포 검증, `tests/test_release_ci.py` |
| [`prepare_release.py`](../tools/prepare_release.py) | 패키지 버전·수동 입력을 대조하고 PyPI의 기존 버전 여부를 읽는다. 기존 버전은 건너뛰며 조회 오류·잘못된 응답은 미게시로 간주하지 않는다. 업로드는 하지 않는다 | 배포 검증, `tests/test_prepare_release.py` |
| [`check_tracked.py`](../tools/check_tracked.py) | `src`·`schemas`·`agents`·`adapters`·`docs`(wheel) 아래 Git 미추적 파일(무시 파일 제외)을 stderr에 경고만. Git 체크아웃이 아니거나 `git`이 없으면 건너뜀 | `check_distribution.py`, CONTRIBUTING, `tests/test_check_distribution.py` |
| [`build_tokens.py`](../tools/build_tokens.py) | `palette.json` → `gui/static/tokens.css` 생성. `--check`는 다르면 exit 1 | CI, `tests/test_gui_tokens.py` |

### 6.8 tests/

`python -m unittest discover -s tests`로 실행한다. 테스트는 `src/`를 `sys.path`에 넣고 체크아웃 소스를 import한다.
자세한 계약 설명은 [tests/README.md](../tests/README.md)에 있다.

`tools/run_ci_tests.py`는 같은 테스트를 모듈 단위의 별도 프로세스로 실행한다. `tests/ci_timings.json`의
모듈별 시간 추정값으로 부하를 나누며, 새 모듈은 테스트 수를 가중치로 쓴다. 검사 선택이나 통과 판단에는 시간 값을 쓰지 않는다.

[`http_support.py`](../tests/http_support.py)는 공유 GUI fixture의 HTTP 요청 헤더와 본문을 모아 전송한다.
[`test_http_support.py`](../tests/test_http_support.py)가 바이트 보존과 실패 전파를 고정한다. 제품 서버와 전용 소켓 검사는 이 도우미를 사용하지 않는다.

[`harness_quick.json`](../tests/harness_quick.json)은 빠른 검사의 정확한 test ID와 보호 범위를 관리한다.
[`test_harness_host.py`](../tests/test_harness_host.py)는 모델 전달·실제 앱 테스트·완료 기록을 연결하고,
[`test_harness_runner.py`](../tests/test_harness_runner.py)는 선택·보고·Git 제외를 검증한다. 비공개 실험 파일을 import하지 않는다.

| 영역 | 파일 |
| --- | --- |
| 지원 모듈 | `run_module.py`(자식 프로세스에서 src만 추가해 모듈 실행), `fs_support.py`(`symlink_or_skip`), `project_support.py`(`example_copy`, `minimal_project`), `git_support.py`(`GitFixture`), `_paths.py`(체크아웃 `src/`를 `sys.path` 맨 앞에), `impact_oracle.py`(후보별 영향 계산을 고정한 오라클) |
| Apply·승인·저장소 | `test_apply_engine.py`, `test_balanced_approval.py`, `test_operation_approval.py`, `test_risk_classification.py`, `test_config_transactions.py`, `test_store_access.py`, `test_journal_index.py`, `test_graph_scale.py`(합성 그래프는 `synthetic_graph.py`), `test_prepare_golden.py`(준비한 요청의 고정본), `test_deferred_review.py`(사후 검토·loop 모드), `test_ai_decides.py`(기본 AI 결정 모드), `test_ai_scope.py`(전체 위임·저널 신뢰·기존 보호·승인 범위 기록), `test_ai_scope_cli.py`(범위 CLI·상태·context·AI 감사·직접 제외 기록), `test_important_kept.py`(중요 값 유지 기록: `change` 종료 4의 한 번 기록, `decisions`·open-items `important`·`context`·`log`·`inspan important`에 보임, 사람의 유지와 승인된 변경이 해소, `important keep`의 세션·AI·사람 기록과 거부, (Node, 경로, 값) 단위의 배열 원소 기록·해소, 고친 요청의 새 기록, 터미널 밖 사람 기록의 표시, 읽지 못하는 기록에도 나오는 `log`·`decisions`, 소거가 기록 삭제), `test_important.py`(중요 값 `x-important`: 모양 검사와 경로 모양을 담은 메시지, 깨짐 판정과 `changed`·`removed`, `IMPORTANT_UNMARKED`·`IMPORTANT_BROAD` 힌트, 모든 모드의 승인·미루지 않음, AI 결정 불가와 `change`의 사람 줄, 대화에서 받은 사람의 동의를 이름과 말로 기록한 `non_interactive` 승인의 적용과 말 없는 기록·`ai:` 이름의 거부, open-items `pending`·`CHANGESET_PENDING_APPROVAL`의 `personArgv`, standard에서 AI 결정 불가(`changed` 포함), 남은 `approval.important: ai`의 무시·`IMPORTANT_SETTING_IGNORED`·지우는 Config 변경, 값을 되살리는 rollback) |
| 복구·깨진 레코드 | `test_repair_check.py`, `test_repair_engine.py`, `test_repair_restore.py`, `test_repair_proposal.py`, `test_repair_erasure.py`, `test_repair_review.py`, `test_repair_display.py`, `test_repair_discard.py`, `test_repair_artifact_trash.py`, `test_repair_config.py`, `test_repair_storage.py`, `test_ambiguous_rewrite.py`, `test_broken_records.py`, `test_journal_order.py`, `test_rekey_merge.py`, `test_artifact_path_merge.py`(Git 병합 뒤 중복 Artifact 경로의 repair와 merge guard) |
| 벌크 입력·스캐너 | `test_bulk_input.py`, `test_bulk_map.py`, `test_bulk_scan_flow.py`, `test_bulk_where_decide.py`, `test_bulk_cli_fixes.py`, `test_bulk_ledger_fixes.py`, `test_bulk_scan_fixes.py`, `test_rework_inflight.py`, `test_operation_source_refs.py`, `test_scanner.py`, `test_scan_inventory_fixes.py`, `test_scan_bulk_field_fixes.py` |
| Compiler·Proposal·스키마·Content | `test_compiler_graph.py`, `test_compiler_query.py`, `test_proposal.py`, `test_proposal_summary.py`(Node 글 사전 경고: summary 없음·300자 초과·제목 반복, 인용한 구역을 옮겨 적은 글, `validate-proposal`과 compile의 같은 경고), `test_schema_patterns.py`, `test_contracts.py`, `test_content_validation.py`, `test_content_policy.py`, `test_trash_schema.py`, `test_proposal_warning_scope.py`, `test_suggested_warning_summary.py`, `test_rule_content_schemas.py`, `test_conflict_record.py`(충돌 기록의 모양·쓰기 오류·경고(열린 항목 지우기 포함), `resolve` 자리 표시, open-items 항목과 몫, 읽기 알림·context의 예산 안 줄이기·code-targets·rules, hook 줄, GUI와 함께 쓰는 `conflict-cases.json`) |
| 스캔 질문·골격·정리·이관 | `test_inferred_record.py`, `test_question_approval.py`, `test_answers.py`, `test_answers_cli.py`, `test_answer_inputs.py`, `test_answer_surfaces.py`, `test_proposal_questions.py`, `test_scan_outline.py`, `test_skeleton.py`, `test_draft_hold.py`, `test_draft_age.py`, `test_drafts_approval.py`, `test_answers_settle.py`, `test_open_items_estimates.py`, `test_open_items_scan.py`, `test_open_items_drafts.py`, `test_migration.py`, `test_migration_gate.py`, `test_migration_audit.py` |
| 그래프 엔티티 변경 | `test_edge_update.py`, `test_view_transactions.py`, `test_node_lifecycle.py`, `test_node_references.py`, `test_node_deletion.py`, `test_restructuring.py` |
| 이력·보정·Git | `test_history.py`, `test_export.py`(`inspan export`의 전체·`--since` 줄, 삭제 tombstone, 내용 없는 erase 줄, 없는 커서), `test_rollback.py`, `test_git_integration.py`, `test_git_cli.py` |
| 영향 처리·구현 연결 | `test_activity_notifications.py`(작업·알림 분리, 원본 피드·게이트·확인 보존), `test_finish_shared_runs.py`(실행 전 다중 변경 범위 고정, 단일 실행과 변경 입력 거부), `test_impact_review.py`, `test_artifact_model.py`, `test_artifact_observation.py`, `test_artifact_units.py`, `test_file_fingerprint.py`, `test_code_targets.py`, `test_drift.py`, `test_implementation_check.py`, `test_open_items.py`(남은 일의 분류마다 그 규칙의 Core 함수와 같은 답, 롤백한 ChangeSet 제외, base가 바뀐 준비 요청의 `stale`·`superseded`, managed 프로젝트의 `coverage`, `--fail-on` 종료 코드, 읽기 전용, `/api/open-items`), `test_artifact_observation_batch.py`, `test_observation_merge.py`(Git 병합 뒤 관찰 이력의 순서와 상태, 파일을 건너뛴 `--observe`), `test_open_items_questions.py`(장부 질문 범주: 상태 규칙·정렬, 장부 찾기와 `--ledger`·`--no-ledger`, 접기·`--category`·`--owner`·`digest`, `validate`의 suggested Edge 요약, `/api/open-items`의 접기와 범주 쪽), `test_finish.py`(`inspan finish`의 두 호출), `test_outside_commits.py`(세션 밖 커밋의 관찰 근거, 루프 모드의 `--reason` 거부), `test_outside_edits.py`(Core 밖 모델 JSON 편집), `test_finish_fix.py`(`inspan fix`, `forNodes`의 compile 검사, 제안 Edge를 멈추지 않는 finish, 승인 대기 Edge 결정과 재실행, `--review` 시점의 후보 파일 관찰, 테스트 코드가 없을 때의 `not_recorded`, 변경 범위 게이트, finish `--bind`의 `deviates` 제자리 교체와 asset 등록, 커밋이 바꾸지 않은 미등록 테스트 등록과 구현 레이어 밖 Node의 거부(`nextArgv`)·AI 결정 승인, `condition` 파일의 첫 baseline과 `STALE_OBSERVATION`의 `blocking`·`autoBaseline`), `test_test_runs.py`, `test_source_scan.py`, `test_implementation_workflow.py`, `test_rule_checks.py`(`content.checks` 검증, `rules --check`의 hit·known·cleared·introduced, 캐시, drift·`implementation-check`·`open-items`의 규칙 항목, hook 줄), `test_rule_scope_query.py`(`rule_scope`의 공개 함수와 `_query` 함수가 같은 답을 내고, `rules`의 출력이 저장해 둔 `tests/fixtures/rule-scope/rules-output.json`과 바이트 단위로 같다), `test_impact_hops.py`(`impact_oracle.py`와 같은 후보·경로), `test_validation_report.py`, `test_design_lag.py`(설계 지연: 사라진 용어, 테스트·migration·문서·주석·미등록 폴더는 살려 두지 않음, 코드에 없던 용어, `x-codeValues`, Node 수정·재등장·`x-notInCode`로 해소, 관찰로는 해소 안 됨, `partial`·`off`, `edit_vanished`), `test_not_in_code.py`(어휘, `x-notInCode` 쓰기 검사와 compile·validate-proposal의 같은 거부, 저장값의 관대한 읽기, `reservedAnnotations`), `test_lag_surfaces.py`(open-items `lag`와 게이트·키·접기, finish·fix 범위, 관찰 기록의 `designLag`, context `designLag`와 task 표식, 세 hook의 지연 줄과 `.inspan` 무변경, `designKept`, GUI `designLag`), `test_generated_docs.py`(생성 문서: 표지 문법, 생성 렌더, `doc_state` 8상태, `render --doc` 쓰기·거부·acknowledgement, 관찰 제외, 표지 승인, compile `GENERATED_DOC_INVALID`, CLI), `test_docs_surfaces.py`(open-items `docs`와 게이트·owner·접기, finish 범위, `implementation-check` 제외, context `generatedDocs`, hook 노트와 SessionStart 줄의 `.inspan` 무변경, scan `generated` 역할) |
| 품질·프로젝트 지침 | `test_design_quality.py`, `test_agent_context.py` |
| 모듈 경계 | `test_module_boundaries.py`(다른 모듈의 `_` 이름 import 금지, 함수 안 지연 import 포함), `test_import_paths.py`(테스트 모듈마다 `_paths.py`만으로 따로 import) |
| CI·배포 검증 | `test_ci_plan.py`(변경 범위와 전체·축소 matrix 선택), `test_ci_runner.py`(프로세스 분리·test ID 완전성·결과 집계와 실패 전파), `test_release_ci.py`(실행·커밋·전체 플랫폼 성공 근거), `test_prepare_release.py`(게시 버전 건너뛰기·조회 실패 거부), `test_check_distribution.py`(공유 wheel 선택·재빌드 없음·내용 대조) |
| AI 연결·입력 | `test_init_adapter.py`, `test_agent_adapter.py`, `test_portable_adapters.py`, `test_agent_docs.py`, `test_delegation_guidance.py`(위임 규칙 문구와 그 근거 동작), `test_agent_workflow.py`, `test_intake.py`, `test_intake_cli.py`, `test_claude_hook.py`, `test_claude_hook_install.py`, `test_task_context.py`(`context --task`의 용어·선택·이웃·예산, `context NODE`의 루트 우선, 프롬프트·세션 시작 hook) |
| 호스트 행동 평가 | `test_evals_scorer.py`(합성 상태로 채점 검사마다), `test_evals_tasks.py`(과제 생성·reference 통과·빈 실행 실패·가짜 호스트 배관) |
| CLI | `test_cli.py`(`TemporaryProject`, `CLI` 상수 정의), `test_cli_driver.py`(드라이버 출력: 오류 `action`·`retryable`, 복구 오류의 `txIds`·`erasureIds`·`nextArgv`, 드라이버 결과와 stderr의 `exitCode`, 문서 출력에는 없음, `change` 재시도의 `already_applied`·`PROPOSAL_ID_REUSED`), `test_request_summary.py`(승인 화면의 쉬운 요약: 언어 선택, Node 키·제목, 관계 문장, 앞→뒤, 30줄 상한, 터미널 제어 문자 제거), `test_cli_encoding.py`, `test_render_cli.py`, `test_view_renderer.py`, `test_cli_query_fixes.py`, `test_cli_read_fixes.py`(추측한 명령 꼴과 사용법 오류의 `hint:`), `test_session_start.py`(세션 시작 묶음, Node 색인과 제안 Edge의 예산, 목록 명령의 요약 기본 출력), `test_init_preset.py`, `test_lite_mode.py`, `test_cli_fixes.py`(없는 `--project`, 빈 `.inspan`의 init, `--builtin`, `search --summary`, `nodeKey`, 승인 대기 ChangeSet의 `CHANGESET_PENDING_APPROVAL`) |
| E2E·설계 공백 회귀 | `test_e2e_fix_apply.py`, `test_e2e_fix_artifact.py`, `test_e2e_fix_cli.py`, `test_e2e_fix_review.py`, `test_e2e_fix_scan.py`, `test_gap_bulk.py`, `test_gap_impact.py`, `test_gap_integration.py`, `test_gap_relations.py`, `test_gap_review.py`, `test_gap_units.py` |
| GUI·보고서 | `test_gui_api.py`, `test_gui_server.py`, `test_gui_overview.py`, `test_gui_steps.py`, `test_gui_structure.py`(구조 탭: 흐름 순서와 다음 흐름, 단계별·흐름 전체 Node, 접힌 깊은 Node, 하위 흐름, 흐름 밖 Node, 레인 없는 모델, 쪽, 큰 모델에서 바이트 상한, 층별 type 목록, 깨진 레코드, 없는 흐름·층·type), `test_gui_pending.py`(승인 대기 목록: 적용된·낡은·고쳐진·다른 프로젝트 요청은 이유로 세고, `design/` 한 단계 아래까지만 링크 없이 읽으며, 답은 상한 안이고 아무것도 쓰지 않는다), `test_gui_approve.py`(승인 대기 카드의 결정: 검토 답, 승인하고 적용이 `approvedVia: gui` 승인 파일을 쓰고 적용, 승인 불필요 요청은 파일 없이 적용, requestHash 불일치·낡음·적용됨은 409, 거부 기록과 목록에서 빠짐, repair·erasure는 터미널만, 승인 파일을 덮어쓰지 않음, `--read-only`에는 라우트 없음, 토큰·Origin, 두 번째 쓰기는 423), `test_gui_review.py`, `test_gui_focus.py`, `test_gui_detail_lists.py`(상세 답의 목록이 앞 200행과 모든 행의 수를 싣고, `/api/nodes/{id}/list`의 쪽을 이으면 전체 목록이며(changedPath 영향도), 인자 오류·깨진 Node·쓰기 없음, 허브 Node의 답 크기), `test_gui_home.py`, `test_gui_reach.py`(도달의 집합이 모든 Node에서 Core의 `impact`·`rests_on_reach`와 같고, 사다리의 수마다 그만큼의 행이 열리며, 끊김이 판정 줄의 `missing`이다), `test_gui_lens.py`(규칙 Focus는 `files_for_rule`, 파일 Focus는 기록 파일과 `rules_for_path`, 모든 답은 `lens-contract.json`), `test_gui_review_reach.py`(검토 큐의 `reach` 인자), `test_gui_source.py`(모든 Node의 출처 줄이 ChangeSet 기록과 장부에서 따로 센 배치와 같고, 마지막 ChangeSet 줄이 `HistoryQuery`와 같으며, 목록 `documents`·`batches`·`questions`가 `ledger.source_map`과 그 머리의 CLI와 같고, 모든 답이 `source-contract.json`과 상한 안이다. 고정물은 `gui_source_fixture.py`, 상한의 장부는 `gui_ledger_fixture.py`), `test_gui_history.py`(모든 이력 항목의 ChangeSet Focus가 `HistoryQuery`·`trace`와 같고, 목록 `changes`가 이력 전체를 쪽으로 덮으며, 검색 묶음 `change`·`edge`), `test_gui_kept_p4.py`(GUI 읽기 답이 저장해 둔 `tests/fixtures/p4-kept/answers.json`과 바이트 그대로), `test_gui_overview_cut.py`(`/api/overview`가 카드마다 `CARD_ROWS` 행까지 싣고, 카드의 수가 그 수가 여는 목록의 `total`이다. `CardRowsTests`는 `CARD_ROWS`를 값 10으로 고정한다), `test_gui_overview_lists.py`(`/api/bulk`가 싣는 장부 카드의 첫 행과 수가 `gui.find.find_list`가 만든 목록 `documents`·`questions`의 것이고, Home의 런처 `documents`·`changes`와 Overview의 모든 수가 그 수가 여는 목록의 `total`이며, 장부가 커도 카드가 자라지 않는다), `test_gui_review_defers.py`(보류 기록과, 작업 폴더가 큐에서 빼는 것), `test_gui_review_sessions.py`(검토 쓰기: 배치 준비, 버리기, 세션 읽기), `test_gui_search.py`(통합 검색), `test_design_overview_reach.py`(`rests_on_reach`, 그리고 `collect`의 출력이 저장해 둔 `tests/fixtures/overview-traces/collect.json`과 바이트 단위로 같다), `test_gui_export.py`, `test_gui_tokens.py`, `test_graph_layout.py`, `test_report_renderer.py`, `test_report_folding.py`, `test_check_distribution.py`(wheel에서 찾는 GUI 파일 목록) |

`INSPAN_TEST_CLI`를 설치된 `inspan` 경로로 주면 CLI 테스트가 설치본을 대상으로 돈다(`check_distribution.py`가 쓴다).
`tests/fixtures/`는 패키지가 아니어서(`__init__.py` 없음) `discover -s tests`에 잡히지 않으므로 `tests/fixtures/todolist/tests`는 수동으로만 돈다.
`tests/evals/`(호스트 행동 평가 하네스 `run.py`, `inspan_evals/`, `prompts/`, `projects/`, `tasks/`)도 같은 이유로 잡히지 않는다.
하네스는 Core를 `from inspan.x import ...`로만 쓴다(예: `project.init_project`, `agent_adapter.install_adapter`, `proposal_compiler.compile_proposal`,
`apply_engine.prepare_apply`·`apply_changeset`, `artifact_observation.record_artifact_observations`, `model_store.transaction_index`, `model_repair.journal_writes`·`journal_head`). [호스트 행동 평가](evals.md)를 본다.

### 6.9 CI

[`.github/workflows/core.yml`](../.github/workflows/core.yml) "Core contracts"는 제품·번들 계약·검사·패키지 입력이 바뀐
`main` push와 pull_request, 수동 실행에서 돈다. 같은 ref의 새 실행이 돌던 실행을 취소한다.
`ci_plan.py`는 Git diff 전체를 읽어 검사 범위를 정한다. 경로 이름 변경은 옛 경로와 새 경로를 모두 보며,
변경 범위를 확정할 수 없을 때는 전체 검사를 고른다.

| 범위 | 선택 조건 | 플랫폼 검사 |
| --- | --- | --- |
| `docs` | 문서·호스트 지침만 변경 | Linux·Python 3.10에서 문서·어댑터 계약과 설치 wheel 검사 |
| `standard` | 일반 소스·테스트 변경 | Linux·Python 3.10/3.14 전체 검사, macOS·Windows·Python 3.14 경로·인코딩·파일 쓰기·CLI 검사 |
| `full` | Core/code/intake/AI, 스키마, 버전·패키징·CI 도구, 공통 HTTP 테스트 전송, 지정된 저장·이식성 테스트 변경 또는 수동 실행 | Linux/macOS/Windows × Python 3.10/3.14 전체 검사 |

`harness-quick`은 Ubuntu·Python 3.10·Node 22에서 문서·릴리스·init 계약과 `python tools/check_harness.py`를
실행한다. 이 빠른 검사 뒤 플랫폼 검사를 시작한다. 전체 검사 job은 `run_ci_tests.py --workers 3`으로
전체 unittest를 모듈 단위로 나눠 실행한다. 각 프로세스 안에서는 unittest가 직렬 실행되며 fixture 경계를 유지한다.
발견한 test ID가 결과에 정확히 한 번씩 있어야 한다. 검사 실패·오류, 프로세스 실패, 결과 누락·중복이 있으면 job이 실패한다.
시간·검사 결과·worker 로그는 실패했을 때도 Actions artifact로 보관한다.

`test_git_*`도 포함하므로 별도 사전 검사로 반복하지 않는다. 병렬 프로세스가 모두 통과한 뒤 설치 wheel을 한 번 검사하며,
기존 여섯 `Full / OS / Python` job의 성공 조건은 유지한다.

Core CI는 소스 배포본과 그 안에서 빌드한 wheel을 한 번 만든다. 각 플랫폼 job은 같은 wheel을 내려받아
`check_distribution.py --dist-dir`로 격리 설치·리소스 대조·CLI 사용 흐름을 검사한다.
전체 matrix는 fail-fast를 끄며, 플랫폼 검사에는 `PYTHONUTF8=1`과 Node 22를 쓴다.

OS·Python에 따라 달라지지 않는 `python tools/build_tokens.py --check`와 `node --test src/inspan/gui/static/tests/*.test.mjs`는
별도 job `gui-assets`(ubuntu, Python 3.14, Node 22, 15분)에서 한 번만 돈다.

액션은 커밋 SHA로 고정하고 Core 권한은 `contents: read`다. 릴리스 근거에는 여섯 환경의 전체 검사 성공이
모두 필요하며, 축소 검사나 건너뛴 job은 대신하지 않는다. 배포 연결과 운영 절차는
[CONTRIBUTING.md](../CONTRIBUTING.md#publish-through-github-actions)에 있다.

### 6.10 루트 파일

| 파일 | 역할 |
| --- | --- |
| [`pyproject.toml`](../pyproject.toml) | setuptools 빌드. 이름 `inspan`, 버전은 `inspan.__version__`에서 동적으로 읽고 Python ≥3.10, 의존성 `jsonschema>=4.18,<5`, `rfc3339-validator`. 콘솔 스크립트 `inspan`(`inspan.cli.entry:main`). `package-dir`로 루트 `schemas/agents/docs/adapters`를 `inspan.*` 데이터 패키지로 싣고 `gui` 데이터도 싣는다 |
| [`MANIFEST.in`](../MANIFEST.in) | 소스 배포본에서 테스트·로컬 실험·결과·개인 설정을 제외한다. 제품 소스와 번들 계약은 포함한다 |
| [`requirements.txt`](../requirements.txt) | 런타임 의존성 두 개(CI가 사용) |
| `.gitattributes` | `* text=auto eol=lf`. OS마다 증거 해시 대상 바이트가 달라지지 않게 한다 |
| `.gitignore` | `.venv`, `__pycache__`, `.inspan.lock`, `build/`, `dist/`, `*.egg-info`, `.inspan-init-*/`, `.claude/*`(`.claude/skills/` 제외), 로컬 전용 `TODO.md`, 평가 실행 결과 `/runs/` 등 |
| [`README.md`](../README.md), [`README.ko.md`](../README.ko.md) | 영문/한글 소개, Quick start, 현재 범위. 본문과 펜스의 `inspan` 명령(하위 명령·옵션)과 상대 링크는 테스트가 대조한다 |
| [`CONTRIBUTING.md`](../CONTRIBUTING.md) | 개발 환경, 소스 레이아웃, import 규칙, 검증 명령, 문서 갱신 규칙 |
| [`CLAUDE.md`](../CLAUDE.md), `.claude/skills/*/SKILL.md` | 이 저장소에서 일하는 AI의 진입점: 문서 위치 표, 규칙, 검증 명령, 작업별 스킬(검증·문서 동기화·계약 변경·CLI·지침·GUI). 링크와 `inspan` 명령은 `test_agent_docs`가 대조한다 |
| [`guide/README.md`](../guide/README.md), [`guide/README.ko.md`](../guide/README.ko.md), [`guide/en/`](../guide/en/README.md), [`guide/ko/`](../guide/ko/README.md) | 두 언어의 목차와 각각 8개 가이드: 개요·시작·Core·코드 연결·생성 문서·GUI·위임·개발. wheel 제외. `test_agent_docs`가 명령·링크·언어별 파일 구성을 확인한다 |
| `build/`, `dist/`, `site/`, `inspan.egg-info/`, `.venv/`, `.venv-docs/` | 추적하지 않는 로컬 산출물 |

---

## 7. 경계와 불변식

각 항목 끝에 그 규칙을 강제하는 파일·함수를 적었다. 이 목록을 깨는 변경은 계약 변경이므로 문서와 테스트를 함께 바꾼다.

**Core가 하지 않는 것**

1. Core는 LLM을 부르지 않고 자연어를 해석하지 않는다. Proposal은 host AI가 쓴다. — `cli.main.parser`(model/proposal 생성 명령 없음), [modeling-protocol.md](modeling-protocol.md)
2. Core는 사람 대신 승인하지 않는다. 사람의 승인 기록은 TTY에서 `yes <hash8>`를 입력하거나, 사람이 명시한 `--non-interactive`로, 또는 사람이 `inspan gui`의 승인 대기 카드에서 누를 때만 만들어지고 `approvedVia`(`interactive_tty`·`non_interactive`·`gui`)가 남는다. GUI 승인은 브라우저 검사(루프백 Host, Origin, 시작마다의 토큰)만 거치며, 셸이 있는 AI도 `inspan approve`를 부를 수 있으니 더한 장치는 두지 않고 기록을 정직하게 남긴다(`gui.approve`). repair 요청은 TTY에서만 승인하고(`--non-interactive` 거부), Apply도 `approvedVia: interactive_tty` 승인만 받는다(사고 방지이지 증명은 아니다). 승인할 파일은 내용이 자기 requestHash와 맞아야 한다. `--yes` 옵션은 없다. `apply --approve`도 TTY에서 같은 확인을 거친다. 사람이 켠 [AI 결정 모드](operation-approval.md#ai-결정-모드)에서는 허용된 요청에 한해 AI가 이유·근거와 함께 결정하고 `approvedVia: ai_decision`으로 구분해 기록한다. — `cli.apply.approve_request`, `cli.apply.confirm_interactively`, `cli.apply.interactive`, `cli.apply.approval_at_terminal`, `apply_engine.approval_for`
3. Core는 앱 구현 코드를 고치지 않고 테스트를 실행하지 않는다. 구현 소스·테스트 파일은 `O_RDONLY`로 읽는다. 생성 문서로 등록된 파일은 `inspan render --doc`·`--docs`가 View에서 다시 쓴다. — `file_fingerprint`, `test_runs`(실행 결과는 `attestation: session_reported`), `report.generated_docs.write_generated_docs`
4. Core는 Git에 쓰지 않는다(커밋, reset, fetch 없음). 허용 하위명령만 실행한다. 예외는 사람이 고른 `inspan guard install` 하나로, 없는 post-merge·post-commit hook 파일만 만들고 있는 hook은 바꾸지 않는다. — `git_read.git_read`, `merge_guard.install_guard`
5. 의미 검증과 구현 검증은 주장하지 않는다. 적용 기록의 `validation`은 항상 `semantic: unverified`, 보고서·문서도 `unverified`로 표시한다. — `apply_engine._apply_changeset`, `view_renderer.render_view`, `report.renderer.render_report`
6. CLI는 승인·영향·트랜잭션 로직을 복제하지 않는다. Core 함수만 부른다. — `cli.main.run`(명령 모듈의 `run`으로 넘긴다)
7. `init`은 기존 앱 디렉터리에만 동작하고 기존 `.inspan`을 덮어쓰지 않는다. staging 후 rename으로 완성본만 게시한다. — `project.init_project`
8. `adapter install`은 사용자 바이트와 권한을 보존하고 블록만 끝에 붙인다. conflict/shadowed/32 KiB 초과와 중복 키가 있는 `.claude/settings.json`은 거부하고(링크 파일은 대상 파일에 쓴다), Config와 모델은 건드리지 않는다. `upgrade`·`remove`는 버전 표식과 본문 해시로 알려진 블록(현재 본문·`EARLIER_BODY_HASHES`·Claude의 import 전용 블록)만 바꾸거나 지우고, 사용자 수정 블록은 diff만 내고 쓰지 않는다. — `agent_adapter.install_adapter`, `upgrade_adapter`, `remove_adapter`, `_inspect`, `_managed_block`, `_read_regular`

**쓰기 경로와 저널**

9. 정식 모델(`config.json`, `model/*`, `trash`, `changes`)은 Apply Engine과 영구 삭제 엔진만 바꾼다. 오류가 있는 모델은 쓰기(compile·prepare·apply·rollback·erasure)가 거부하고, 거부 메시지는 깨진 레코드의 경로와 첫 오류를 적고 `inspan validate`를 가리킨다. 예외는 repair 연산만 담은 ChangeSet 하나와 그것을 만드는 repair Proposal의 compile이다. 시작 검사에서 그 대상 파일의 JSON·스키마 오류와 대상을 가리키는 연쇄 오류(대상이 고치는 중복 key 포함)만 넘기고, 최종 `check_model(after)`는 전체 검사 그대로다. — `apply_engine._apply_changeset`, `_repair_start`, `repair_proposal.plan_replace`, `erasure._resume`, `validate.invalid_model_message`, `repair_blockers`
10. Apply는 호출자가 준 결과·영향·분류를 믿지 않고 모든 연산을 현재 스냅샷에서 다시 만든다. 제출된 impacts는 재계산으로 덮어쓴다. — `apply_engine._prepare`
11. Apply는 현재 프로젝트로 요청을 다시 만들어 비교한다. 다르거나 다시 만들 수 없으면 `PRECONDITION_CONFLICT`다. — `apply_engine.rebuild_request`, `_first_difference`
12. manifest(`status: prepared`)를 저장하기 전에는 정식 파일을 바꾸지 않는다. `committed` 마커만이 완료 지점이다. — `apply_engine._apply_changeset`, `save_manifest`
13. 복구는 `before`/`after` 어느 쪽과도 다른 파일을 덮어쓰지 않고 `conflicted`로 멈춘다. committed 저널은 되돌리지 않는다. — `apply_engine._restore`, `_recover`
14. 영구 삭제는 전진 전용이다. 영수증에 원문을 남기지 않고, 과거 `requestHash`/승인을 고치지 않으며, repair 항목은 연산 `targetId`로 판정하고 깨진 before는 decode하지 않는다. 지울 수 없는 다른 repair before에 그 Node의 id·key가 남으면 거부한다. — `erasure._resume`, `_redact_manifest`, `_check_replaced`
15. 미완료 저널이나 소거가 있으면 읽기를 포함한 모든 Core 접근이 `RECOVERY_REQUIRED`로 막힌다. 소거를 먼저 검사한다. — `model_store.project_access`
16. 읽기는 공유, 쓰기는 배타 잠금이다. 같은 스레드의 read→write 승격은 금지다. 잠금 파일은 지우지 않는다. — `model_store.project_lock`
17. 관리 경로는 절대 경로, `..`, 중간 symlink를 거부한다. — `model_store.safe_path`, `ensure_directory`
18. 파일 하나는 원자적으로(`mkstemp` → fsync → `os.replace` → 디렉터리 fsync) 바뀐다. — `model_store.atomic_write`
19. `cache/`는 파생 데이터다. 폴더가 없으면 쓰지 않고, 쓰기 실패가 작업을 실패시키지 않으며, 지워도 manifest에서 다시 만든다. repair는 쓸 값을 저널 인덱스로 정하므로 캐시 항목을 쓰지 않고 모든 manifest에서 다시 만든다. — `model_store._write_index`, `transaction_index(fresh=True)`

**승인과 해시**

20. 승인은 정확한 `requestHash`에 대한 `approved` 레코드여야 한다. ChangeSet 안의 approval 표시는 승인이 아니다. `rejected`는 모든 모드에서 거부한다. — `apply_engine.approval_for`, `_prepare`
21. 승인 요구는 변경 전 Config로 평가한다. Config 변경은 L0–L6 전체와 기본 모드를 포함한다. 작업별 추가 승인은 OR이고 분류 문맥이 없으면 승인이 필요하다. repair(`node`·`edge`·`view`·`artifact`·`trash`의 `.repair`)는 모든 모드(autonomous 포함)에서 명시 승인이 필요하다(`alwaysExplicit`). — `approval.approval_requirement`
22. `destructive_change`는 Patch 문구가 아니라 재구성한 전후 문서로 판정한다. — `apply_engine.removes_design_content`, `approval.weakens_approval`
23. update/delete/transition은 `expectedRevision`과 `beforeHash`가 필수다. create는 revision 1, Node는 draft, 빈 경로, 은퇴하지 않은 ID여야 한다. repair의 전제조건은 현재 파일의 바이트 해시 `beforeFileHash`와 그 경로의 마지막 쓰기(`replacesTransactionId`)다. — `apply_engine._prepare`, `check_repair_operation`
24. Node ID는 한 번 쓰이면 다시 쓰지 않는다(live, trash, tombstone, 완료 이력, 저널 인덱스). — `node_trash.reserved_node_ids`, `reserved_node_keys`
25. 최종 그래프에 확정 순환이 남으면(새로 생긴 것이든 끊지 않은 기존 것이든) compile·prepare·apply 모두 거부한다. 현재 모델의 순환은 입력으로만 허용한다(`check_documents`는 순환을 보지 않는다). 그래서 그 순환을 끊는 Proposal은 처리할 수 있다. — `proposal_compiler.cycle_error`, `apply_engine.check_model`/`check_documents`
26. rollback은 원본 ChangeSet 전체 역연산과 정확히 일치해야 하고, 한 원본은 한 번만 보정한다. 복원 Node는 항상 draft다. 대상은 원본의 결과(revision 포함)와 같아야 하고, repair ChangeSet은 되돌리지 않는다. — `rollback.validate_rollback`, `rollback_operations`
27. 일반 삭제·복원은 정확한 trash 쌍(원본 해시, `deletedBy`, draft 복원)일 때만 허용한다. 참조를 자동으로 지우지 않는다. — `node_trash.validate_trash_operations`, `proposal_compiler`
28. 분할·병합은 retained ID 유지, 책임 content 전체 비중첩 커버, 참조 슬롯 전후 정확 커버를 Compiler와 Apply가 각각 검증한다. — `restructuring.validate_restructuring`

**기록과 조회**

29. 관찰·테스트 실행·Git 연결·영향 검토 기록은 스냅샷 밖 append-only다. 관찰·테스트 실행·Git 연결은 write gate 하나 안에서 근거를 한 번 읽고 바로 기록한다. 영향 검토는 prepare → record에서 근거를 다시 확인한다. 같은 기록이 이미 있으면 `already_recorded`(관찰은 `current`)다. 네 기록 모두 `recordedAt`(마이크로초 UTC), 같으면 기록 ID 순서로 읽으므로 Git 병합으로 갈라진 이력도 읽히고 다음 기록은 가장 늦은 기록 뒤에 붙는다(`record_order`). 읽을 때 해시를 다시 계산하지 않는다. 읽지 못하는 test-run 기록 하나는 `issues`로 따로 보이고 나머지는 읽힌다. 이 기록은 준비된 Apply 요청을 바꾸지 않는다. — `artifact_observation`, `test_runs`, `git_integration`, `impact_review`, `record_order`
30. 조회 명령은 모델을 쓰지 않고 고치지도 않는다. 깨진 레코드(JSON 오류, 스키마 오류, 중복 id·key)는 `validate.partition_snapshot`이 한 번에 갈라 `ModelQuery.broken`으로 보이고, 끝점이 깨지거나 없는 Edge는 `detached`로 빠져 탐색하지 않는다. 깨진 ID 조회는 `BROKEN_RECORD`이고, 없는 ID는 `NotFoundError`다. `ModelQuery`, `HistoryQuery`, `inspect_quality`, `drift_report`, `code_targets`, `implementation_check`, `check_repairs`, 렌더러와 검토 준비(`prepare_impact_review`)는 read gate만 잡는다(gate 진입 때 파생 인덱스만 갱신될 수 있다). 기록(`record_*`)은 write gate 아래에서 근거를 검사한다. — `core.query.ModelQuery`, `history.HistoryQuery`, `design_quality`, `drift`, `view_renderer`, `report.renderer`
31. 영향 후보는 confirmed·non-`related_to` Edge만 근거로 한다. suggested는 경고로만 보인다. `watchPaths`는 뿌리의 직접 Edge에서만 적용한다. — `core.query.ModelQuery.impact`, `proposal_compiler.compute_impacts`
32. 품질 보고는 구조 오류가 있으면 계산하지 않고(`not_checked`) 저장·승인·Apply에 영향을 주지 않는다. 깨진 레코드를 뺀 부분집합으로도 계산하지 않는다. 대신 `reason`과 `brokenRecordCount`로 읽을 수 없는 모델 파일 수와 `inspan repair --check`를 알린다. — `design_quality.quality_documents`, `not_checked_reason`
33. drift는 `report_only`, code-targets는 `pointer_only`, implementation-check는 `handoff_condition`이다. 어느 것도 Apply나 Git 연결을 막지 않는다. — `drift`, `code_targets`, `implementation_check`

**출력과 GUI**

34. `--out`은 새 파일만 배타적으로 만들고 `.inspan`, 잠금 파일, `.git` 안을 거부한다. 쓰기만 실패하면 결과는 stdout에 낸다. — `cli.common.write_output_bytes`, `cli.common.emit_output`
35. HTML 문서는 스크립트·외부 요청이 없고 모든 모델 문자열을 escape한다. — `view_renderer.DOCUMENT_CSP`, `html_page`, `report.renderer._html_*`
36. 화면과 보고서의 표식·글자는 렌더마다 대비 기준을 통과해야 한다. 생성된 `tokens.css`와 검사 입력의 일치도 확인한다. — `report.tokens.render_css`, `tools/build_tokens.py --check`
37. GUI는 127.0.0.1에만 바인드하고, Host·Origin·`Sec-Fetch-Site`·시작마다 새 토큰을 검사한다. — `gui.server.make_server`, `Handler._host_ok`, `Handler._api_allowed`
38. GUI의 POST 쓰기는 export 하나와 `--read-only`에서 빠지는 일곱 경로다. `POST /api/export`는 export 폴더 안에 파일을 배타 생성한다.
    검토 쓰기 셋(`/api/review/sessions`, `/api/review/defers`, `/api/review/sessions/{id}/abandon`)은 작업 폴더(`--work-dir`, 기본 `design/gui/`)에 새 기록을 만든다. 두 폴더는 관리 경로 안일 수 없다.
    승인 대기 결정 둘(`/api/pending/apply`, `/api/pending/reject`)은 준비 파일 옆에 승인·거부 기록을 배타 생성하며, 적용은 Core의 `apply_changeset`이 한다(39번).
    사후 검토 둘(`/api/deferred/accept`, `/api/deferred/rollback`)은 각각 Core의 `record_change_review`로 검토 기록을 추가하거나 `prepare_rollback`으로 만든 요청을 `design/`에 새 파일로 쓴다.
    GUI가 모델 레코드(`model`, `changes`, `transactions`, `config`)를 직접 쓰지는 않는다. compile·prepare·`HistoryQuery`가 갱신하는 `cache/transactions-index.json`은 파생 캐시라 읽기 전용 서버에서도 쓰일 수 있다.
    — `gui.server.App.routes`, `gui.export.export_document`, `gui.sessions`, `gui.approve`, `gui.deferred`, `gui.api.HistoryCache`
39. GUI가 승인하고 적용하는 것은 승인 대기 카드에서 사람이 확인 단계를 거쳐 내린 결정뿐이다(`gui.approve`, `approvedVia: "gui"`). 검토 배치는 Core의 compile과 prepare까지만 실행한다(`gui.sessions.create_session`). 영구 삭제(`apply_erasure`)·repair·복구는 실행하지 않는다. 승인 파일 자리에 이미 있는 파일은 덮어쓰지 않고, 사람의 거부 기록이 있으면 적용하지 않는다(`prepared_requests.rejection_of`, 터미널의 `apply`·`change`와 같은 규칙). GUI 모듈 가운데 `apply_changeset`이라는 이름은 `gui.approve`에만 있고, `apply_erasure`, `approve_request`, `recover_transaction`, `recover_erasure`는 어느 GUI 모듈에도 없다(테스트가 구문 트리를 본다). 복구가 필요하거나 레코드가 깨지면 명령(`inspan recover`, `inspan repair …`)만 보인다. 새 스냅샷을 자동으로 다시 읽지 않는다. — `gui.approve.blocked_by`, `apply_pending`, `gui.api.status_payload`, `repair_commands`, `static/status.mjs`, `static/broken.mjs`
40. GUI의 Core 호출은 `CORE_GATE`로 직렬화한다. 검토 쓰기 셋·승인 대기 결정 둘·사후 검토 둘은 그 바깥에서 쓰기 게이트 `WRITE_GATE`를 기다리지 않고 먼저 잡는다. 이미 잡혀 있으면 바로 423 `GUI_BUSY`이고, 쓰기가 끝나면 응답을 보내기 전에 놓는다. — `gui.server.Handler._gate`, `Handler._write`

**입력과 리소스**

41. 입력 JSON은 객체여야 하고 64단 이하여야 한다. — `cli.common.load_object`, `cli.common.json_depth`
42. 명령 앞뒤 `--project`가 서로 다른 저장소면 거부한다. 명시한 `--project`는 상위 폴더로 넘어가지 않는다. — `cli.main.select_project`, `project.find_project`
43. `ingest`/`interview`/`scan`/`bulk`/`approve`/`agent show`/`init`/`schema`는 `--project`를 거부한다. — 명령 모듈의 `run`(`cli.intake`, `cli.bulk`, `cli.apply`, `cli.setup`, `cli.query`)
44. date-time 검사기가 없으면 import 단계에서 실패한다(환경마다 스키마 결과가 달라지지 않게). — `core.resources.require_date_time_format`
45. 내장 content 스키마는 `$ref`/`$dynamicRef`를 금지해 원격 로딩을 막고, 바인딩은 정확한 (layer, type)만 허용한다. — `content_validation.ContentValidator`

---

## 8. 어디서부터 읽을까

### 읽는 순서

1. [README.ko.md](../README.ko.md)로 제품 범위와 Quick start를 보고, `tests/fixtures/todolist`에 `inspan list`, `inspan get`, `inspan impact`를 직접 돌려 본다.
2. [contracts.md](contracts.md)와 이 문서의 [2절](#2-7-레이어-모델과-데이터-계약)로 데이터 모양을 익힌다.
3. [`core/model_store.py`](../src/inspan/core/model_store.py)의 `project_access`, `read_snapshot`, `atomic_write`를 읽는다. 모든 모듈이 이것 위에 있다.
4. [`core/query.py`](../src/inspan/core/query.py)의 `ModelQuery`와 `impact`를 읽는다. 영향의 정의가 여기 있다.
5. [`cli/main.py`](../src/inspan/cli/main.py)의 `COMMANDS`로 명령이 어느 `cli/` 모듈에 있는지 보고, 그 모듈의 `run`에서 명령과 Core 함수의 대응을 본다.
6. [`core/proposal_compiler.py`](../src/inspan/core/proposal_compiler.py) `_compile_proposal` → [`core/apply_engine.py`](../src/inspan/core/apply_engine.py) `_prepare` → `_apply_changeset` → `_restore` 순으로 읽는다. [apply-engine.md](apply-engine.md)를 옆에 둔다.
7. [`core/approval.py`](../src/inspan/core/approval.py)를 읽는다(순수 함수라 짧다).
8. 필요한 주제로 넘어간다: 이력([`core/history.py`](../src/inspan/core/history.py)), 삭제·보정([`core/node_trash.py`](../src/inspan/core/node_trash.py), [`core/rollback.py`](../src/inspan/core/rollback.py), [`core/erasure.py`](../src/inspan/core/erasure.py)), 코드 연결([`core/artifact_observation.py`](../src/inspan/core/artifact_observation.py)부터), 출력·GUI([`report/design_overview.py`](../src/inspan/report/design_overview.py), [`gui/server.py`](../src/inspan/gui/server.py)).
9. [`tests/fixtures/implementation-workflow/run.py`](../tests/fixtures/implementation-workflow/run.py)를 실행해 전체 흐름이 실제로 도는 모습을 본다.

### 질문별 지도

| 질문 | 먼저 볼 곳 |
| --- | --- |
| 이 명령은 어느 함수를 부르나 | [`cli/main.py`](../src/inspan/cli/main.py) `COMMANDS` → 명령 모듈의 `run`, [cli.md](cli.md) |
| 어떤 파일을 어디에 저장하나 | 이 문서 [3절](#3-디스크-위-저장소inspan), [`core/model_store.py`](../src/inspan/core/model_store.py) |
| 왜 이 Node가 영향 후보인가 | `ModelQuery.impact`, `proposal_compiler.compute_impacts`, [contracts.md](contracts.md) "Edge의 변경 영향" |
| 왜 승인이 필요하다고 나오나 | [`core/approval.py`](../src/inspan/core/approval.py), `apply_engine.removes_design_content`, [apply-engine.md](apply-engine.md), [operation-approval.md](operation-approval.md) |
| `PRECONDITION_CONFLICT`가 났다 | `apply_engine.rebuild_request`, [5.2](#52-proposal--compile--prepare--승인--apply저널--history) |
| `RECOVERY_REQUIRED`가 났다 | `model_store.project_access`, `apply_engine.recover_transaction`, [5.3](#53-중단된-작업-복구-inspan-recover) |
| Proposal 연산과 패치 규칙 | [`core/proposal_compiler.py`](../src/inspan/core/proposal_compiler.py), [proposal-compiler.md](proposal-compiler.md), [modeling-protocol.md](modeling-protocol.md), `schemas/proposal.schema.json` |
| content 규칙은 어떻게 고르나 | [`core/content_validation.py`](../src/inspan/core/content_validation.py), [content-schemas.md](content-schemas.md), `inspan content-schemas` |
| 이력은 어떻게 검증되나 | [`core/history.py`](../src/inspan/core/history.py), [history.md](history.md) |
| 되돌리기 | [`core/rollback.py`](../src/inspan/core/rollback.py), [rollback.md](rollback.md) |
| 삭제·복원·영구 삭제 | [`core/node_trash.py`](../src/inspan/core/node_trash.py), [`core/erasure.py`](../src/inspan/core/erasure.py), [node-restructuring.md](node-restructuring.md) |
| 분할·병합 | [`core/restructuring.py`](../src/inspan/core/restructuring.py), [node-restructuring-execution.md](node-restructuring-execution.md) |
| 영향 검토 기록 | [`core/impact_review.py`](../src/inspan/core/impact_review.py), [impact-review.md](impact-review.md) |
| 코드 파일은 어떻게 연결되나 | [`core/artifact_model.py`](../src/inspan/core/artifact_model.py), [`core/artifact_observation.py`](../src/inspan/core/artifact_observation.py), [artifacts.md](artifacts.md), [code-linking.md](code-linking.md) |
| 구현이 끝났는지 | [`code/implementation_check.py`](../src/inspan/code/implementation_check.py), [implementation-workflow.md](implementation-workflow.md) |
| 변경 뒤 무엇이 남았나 | [`report/open_items.py`](../src/inspan/report/open_items.py), [open-items.md](open-items.md), `inspan open-items --fail-on any` |
| Git 연결 | [`code/git_integration.py`](../src/inspan/code/git_integration.py), [`code/git_read.py`](../src/inspan/code/git_read.py), [git-integration.md](git-integration.md) |
| host AI 지침과 설치 | [`agents/`](../agents), [`ai/agent_adapter.py`](../src/inspan/ai/agent_adapter.py), [ai-adapters.md](ai-adapters.md) |
| 입력과 인터뷰 | [`intake/intake.py`](../src/inspan/intake/intake.py), [intake.md](intake.md) |
| 대량 입력(폴더 카탈로그·구역·장부) | [`core/bulk_input.py`](../src/inspan/core/bulk_input.py), [`intake/ledger.py`](../src/inspan/intake/ledger.py), [bulk-input.md](bulk-input.md) |
| 기존 앱 Scanner(인벤토리·사실·근거 검사) | [`code/scanner.py`](../src/inspan/code/scanner.py), [scanner.md](scanner.md) |
| 문서·보고서 출력 | [`report/view_renderer.py`](../src/inspan/report/view_renderer.py), [`report/generated_docs.py`](../src/inspan/report/generated_docs.py)(생성 문서), [`report/renderer.py`](../src/inspan/report/renderer.py), [view-renderer.md](view-renderer.md), [report.md](report.md) |
| GUI 화면과 API | [`gui/server.py`](../src/inspan/gui/server.py), [`gui/api.py`](../src/inspan/gui/api.py), [`static/app.mjs`](../src/inspan/gui/static/app.mjs), [gui.md](gui.md) |
| 무엇이 어디서 검증되나 | [tests/README.md](../tests/README.md), [`.github/workflows/core.yml`](../.github/workflows/core.yml) |
| wheel에 무엇이 실리나 | [`pyproject.toml`](../pyproject.toml), [`tools/check_distribution.py`](../tools/check_distribution.py) |

## 스캔 설계의 연결 경로

`scan outline` → L0/L1 `x-skeleton` Proposal → slot을 채우는 내용 batch → `answers` → `draft_settle` → scan/cutover 게이트다.
승인 결정은 `approval` 한 곳에 있고 생성·수정의 basis/sourceRefs는 이력에 보존한다.
`open_items`가 estimates·scan·drafts·migration을 모으며 `session_start`·hook·GUI·보고서는 같은 파생 상태를 읽는다.
감사 레코드는 `.inspan/audits/`에 있고 Apply snapshot 밖이다. 자세한 저장·승인 경계는 [작업 계약](scan-workflow.md)을 따른다.
