# Core: 모델 데이터와 변경 처리

이 문서는 모델 데이터, Proposal의 적용 과정, 승인 정책과 복구 절차를 설명합니다.
예시는 Inspan을 초기화하여 `.inspan/` 디렉터리가 있는 앱을 기준으로 합니다.
설치와 초기화는 [시작하기](getting-started.md)를 참고하세요.

[가이드 목차](README.md) · [English](../en/core.md) · [시작하기](getting-started.md) · [전체 파일 색인](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md)

## 목차

- [역할](#역할)
- [모델 데이터](#모델-데이터)
- [레이어](#레이어)
- [변경 처리](#변경-처리)
- [승인 정책](#승인-정책)
- [중단과 복구](#중단과-복구)
- [프로젝트와 패키지 경로](#프로젝트와-패키지-경로)
- [구현 진입점](#구현-진입점)
- [검증 결과](#검증-결과)

## 역할

할 일 앱을 만든다고 가정해 봅시다. “제목 없이 저장할 수 없다”는 규칙을 AI에게 말했습니다.
다른 세션에서 AI가 저장 API를 고칠 때도 이 규칙을 알아야 합니다.

Inspan은 규칙을 `.inspan/`의 JSON 파일에 저장합니다. 화면·API·테스트 명세가 이 규칙에 기대고 있다는 관계도 기록합니다.
규칙이 바뀌면 Core는 이 관계를 따라 검토할 설계 항목을 찾습니다.
사용자가 쓰는 AI는 각 항목의 영향을 판단하고 앱 코드를 수정한 뒤 테스트를 실행합니다.

| 맡는 쪽 | 하는 일 |
| --- | --- |
| 사람 | 원하는 동작과 중요한 값을 정하고, 정책이 요구하는 결정을 내림 |
| 사용하는 AI(host AI) | 요청 해석, 설계 제안, 영향 판단, 코드 수정, 실제 테스트 실행 |
| Inspan Core | 구조 검증, 승인 정책 계산, 설계 저장, 이력과 근거 기록 |

Core는 LLM을 호출하지 않습니다. CLI와 로컬 GUI는 같은 Core 기능을 사용합니다.

## 모델 데이터

| 용어 | 쉬운 뜻 | 예시 | 저장 위치 |
| --- | --- | --- | --- |
| **Node** | 설계 항목 하나와 그 내용 | “제목은 필수” 규칙 | `model/nodes/` |
| **Edge** | 두 설계 항목의 관계 | 저장 API가 제목 규칙에 기댐 | `model/edges/` |
| **View** | 기존 Node를 모아 읽는 순서 | “할 일 만들기” 설명 문서 | `model/views/` |
| **Artifact** | 설계와 연결한 앱 파일 | 저장 API 소스와 테스트 | `model/artifacts/` |

아래 파일 경로는 설명용 예시입니다.

```mermaid
flowchart TD
    API["Node: 저장 API 설계"] -->|"Edge: depends_on"| Rule["Node: 제목 필수 규칙"]
    View["View: 할 일 만들기 문서"] -->|Node ID 참조| API
    View -->|Node ID 참조| Rule
    Source["Artifact: src/tasks.py"] -->|"binding: implements"| API
    Test["Artifact: tests/test_tasks.py"] -->|"binding: verifies"| API
```

Edge는 Node끼리, binding은 파일과 Node를 잇습니다. View에는 기존 Node의 참조를 저장합니다.
Node 원본을 고치면 다음에 View를 렌더할 때 바뀐 내용을 읽습니다.
View의 `nodeIds`는 고정된 목록이므로 새 Node는 필요한 View에도 추가해야 합니다.

Node에는 영구 ID(`n_…`), 읽기용 key(`DOM-003` 같은 별칭), 내용(`content`), 판 번호(`revision`)가 있습니다.
`lifecycle`에는 `draft`, `review`, `approved`, `deprecated`를 기록합니다. 변경 실행에 대한 승인은
준비된 변경 요청에 별도로 기록하며, Node가 `approved`여도 다른 변경을 실행할 권한이 생기지는 않습니다.

보고서는 lifecycle과 열린 `x-inferred` 질문을 바탕으로 `standing`도 계산합니다.

| standing | 조건 | 읽는 방법 |
| --- | --- | --- |
| `confirmed` | lifecycle이 review 또는 approved | 검토된 설계로 읽음 |
| `draft` | 열린 추정 질문이 없는 draft Node | 검토하거나 정리할 초안 |
| `estimate` | draft Node에 열린 추정 질문이 있음 | 추정 내용을 사용하기 전에 질문 확인 |
| `deprecated` | lifecycle이 deprecated | 폐기된 설계로 읽음 |

차단 질문은 `questions`, 비차단 질문은 `estimates` 범주에 표시합니다.
`inspan answers`로 답하는 절차는 [스캔과 초안 정리](scan-workflow.md)에 있습니다.

필드와 허용 관계는 [데이터 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/contracts.md), 내용 모양은 [Content Schema](https://github.com/hypeup-labs/inspan/blob/main/docs/content-schemas.md)에 있습니다.

## 레이어

같은 앱을 서로 다른 질문으로 나눠 봅니다.

| 레이어 | 답하는 질문 | 할 일 앱의 예 |
| --- | --- | --- |
| L0 Foundation | 왜 만드는가? | 해야 할 일을 놓치지 않게 돕는다 |
| L1 Domain | 업무의 규칙은 무엇인가? | 할 일에는 제목이 있어야 한다 |
| L2 Product | 어떤 기능을 제공하는가? | 할 일을 만들고 완료할 수 있다 |
| L3 Experience & Design | 사용자는 어떻게 쓰는가? | 빈 제목이면 입력란 아래에 안내한다 |
| L4 System Design | 시스템은 어떻게 연결되는가? | 생성 API의 요청·응답을 정한다 |
| L5 Engineering | 어떤 개발 규칙을 따르는가? | 입력 검증과 테스트 작성 규칙을 정한다 |
| L6 Feature Specification | 정확히 언제 무엇이 일어나는가? | 빈 제목으로 저장하면 거부한다는 인수 조건 |

모든 레이어를 억지로 채울 필요는 없습니다. 레이어는 **분류와 승인 정책의 단위**이며 관계는 레이어를 건너갑니다.
권장 Node 유형은 [type catalog](https://github.com/hypeup-labs/inspan/blob/main/schemas/type-catalog.json)에 있습니다.
새 프로젝트는 내장 내용 스키마를 연결하므로 L2·L6에는 인수 조건 같은 필수 내용이 필요합니다.

## 변경 처리

“할 일 제목을 필수로 바꿔 줘”라는 요청을 받았다고 가정합니다.

```mermaid
sequenceDiagram
    actor Person as 사람
    participant AI as 사용하는 AI
    participant CLI as CLI
    participant Core as Core
    participant Store as 설계 저장소
    Person->>AI: 제목을 필수로 바꿔 줘
    AI->>AI: 기존 설계 확인, Proposal 작성
    AI->>CLI: inspan change 제안파일
    CLI->>Core: 검증, compile, prepare
    Core-->>CLI: 영향 후보와 승인 요구
    alt 승인이 필요함
        CLI-->>Person: 요청과 다음 명령 안내
        Person->>CLI: 검토 후 승인
    else 정책이 승인 없이 허용함
        CLI->>Core: 적용 진행
    end
    CLI->>Core: apply
    Core->>Store: 재검사, 저널 기록, JSON 적용
    Core-->>AI: ChangeSet ID와 다음 작업
    AI->>AI: 코드 수정, 테스트 실행
    AI->>CLI: 연결, 관찰, 실행 결과 기록
```

그림은 기본 결정 주체가 사람인 흐름입니다. 사후 검토와 AI 결정 모드는 다음 절에서 설명합니다.

| 단계 | 쉽게 말하면 | 만드는 것 | 설계 원본 변경 |
| --- | --- | --- | --- |
| Proposal | “이렇게 바꾸겠습니다” | AI가 쓴 제안 JSON | 없음 |
| compile | 제안을 실제 연산으로 정리 | 미적용 ChangeSet | 없음 |
| prepare | 현재 설계에 적용할 조건 계산 | 영향·위험·승인 요구·`requestHash` | 없음 |
| approve | 이 요청을 허용한다는 결정 | 요청 해시에 묶인 승인 | 없음 |
| apply | 확인한 변경을 저장 | JSON 모델, 이력, 복구 저널 | 있음 |
| 구현·확인 | 앱 코드와 테스트도 맞추기 | 파일 연결, 관찰, 테스트·영향 검토 기록 | 필요한 연결 변경은 별도 적용 |

`inspan change`가 검증·compile·prepare와 허용되는 apply를 묶습니다.
승인이 필요하면 종료 코드 4로 멈추며 출력된 명령을 따라 이어갑니다.
직접 실행해 보려면 [lite 작업 흐름](https://github.com/hypeup-labs/inspan/blob/main/docs/lite-workflow.md)을 읽으세요.

draft Node는 open-items의 `drafts` 범주에 표시하며, 승격·폐기·삭제하면 이 범주에서 빠집니다.
유효하게 보류한 draft는 `held`로 표시하고 drafts 게이트를 실패시키지 않습니다.
기본 설정에서는 커밋된 ChangeSet이 20개를 넘도록 정리하지 않은 draft가 `due`가 되어 머지 게이트를 실패시킵니다.

`finish`는 작업과 관련된 draft를 후속 작업으로 알립니다. 승격·폐기·삭제·보류 연산을 준비하려면
`settle` 입력을 `inspan answers`에 전달합니다. 상태와 절차는 [스캔과 초안 정리](scan-workflow.md)에 있습니다.

Edge의 `from`이 `to`에 기댑니다.
규칙이 바뀌면 그 규칙에 기대는 API 등으로 영향 후보를 찾습니다.
영향 전파에는 confirmed 관계를 쓰고 `related_to`는 제외합니다. `watchPaths`는 첫 연결에서 내용 경로를 좁힙니다.

기존 suggested 관계를 확정하면 출발 Node가 검토 후보가 될 수 있지만, 그 확정만으로 종속 Node까지 전파하지는 않습니다.
후보마다 고칠지, 이미 맞는지, 더 확인할지 판단하는 것이 [영향 검토](https://github.com/hypeup-labs/inspan/blob/main/docs/impact-review.md)입니다.

## 승인 정책

먼저 **승인이 필요한 변경인지** 계산하고, 그다음 **누가 어떤 방식으로 결정할지** 확인합니다.

| 기본 모드 | 뜻 |
| --- | --- |
| Strict | 명시 승인을 요구 |
| Balanced | 제한된 추가·초안 수정은 허용하고 검토 사유가 있으면 승인 요구 |
| Autonomous | 설정 범위 안에서 허용하되 명시 위험·작업별 승인 조건은 확인 |

변경에 걸리는 레이어 중 가장 엄격한 모드를 따릅니다. Artifact 연결도 관련 Node의 정책 영향을 받습니다.
Config 변경은 변경 전 저장된 정책으로 평가합니다.

| 설정 | 무엇을 바꾸는가 | 남는 제약 |
| --- | --- | --- |
| 레이어 승인 모드 | 어떤 변경이 승인을 요구하는지 | 명시 위험·작업별 승인도 함께 평가 |
| 사후 검토(loop) | 허용되는 변경을 먼저 적용하고 나중에 검토 | Strict·Config·repair 등 차단 사유가 있으면 대기 |
| AI 결정 모드·범위 | 필요한 결정을 누가 이유·근거와 함께 내리는지 | `standard`는 보호된 승인을 사람에게 남기고 `all`은 AI에 위임. 무결성 검사는 유지 |

loop 또는 AI 결정 모드를 켜는 행위는 사람이 자기 터미널에서 승인합니다.
AI 결정은 `inspan decisions`, 사후 검토는 `inspan change-review`에서 확인합니다.

중요한 값은 `content.x-important`로 표시합니다. `standard`에서 이 값의 변경, 골격 변경, 사람 소유 추정 질문 제거는 사람이 승인합니다.
유효한 `all`에서는 AI가 자기 이름·이유·근거로 승인할 수 있습니다. 사람이 `inspan config ai-decides on --scope all`로 전체 범위를 켜며,
새 범위로 그 활성화 자체를 승인하지 못합니다. 실제 사람의 확인 기록과 명시적 거절도 별도로 유지합니다.

코드가 버린 식별자를 설계는 유지한다는 기록(`content.x-notInCode`)도 Proposal이라 승인 정책을 따르고, AI가 승인했으면 `inspan decisions`에 `design kept` 줄로 보입니다.

승인은 `requestHash`라는 요청 식별 해시에 묶입니다. 준비 뒤 모델이나 요청이 바뀌면 그대로 적용할 수 없을 수 있습니다.
Core는 적용 직전에 다시 계산해 승인한 내용과 같은지 확인합니다.

정확한 예외·프리셋·판정은 [승인 정책](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md)과 [Apply Engine](https://github.com/hypeup-labs/inspan/blob/main/docs/apply-engine.md)에 있습니다.

## 중단과 복구

Core는 파일을 바꾸기 전에 복구용 **저널**에 변경 전후 정보를 씁니다.
적용과 결과 검증이 끝나야 저널을 `committed`로 표시합니다.
일반 명령은 미완료 작업을 발견하면 복구가 필요하다고 알립니다.

| 상황 | 처리 |
| --- | --- |
| 다른 작업이 저장소를 사용 중 | 잠금 대기 후 실패하면 `STORE_BUSY`; 안내에 따라 재시도 |
| 준비 뒤 모델이 바뀜 | 충돌을 확인하고 Proposal 재컴파일 또는 요청 재준비 |
| 적용 도중 중단 | `recover`로 미완료 저널 처리 |
| 완료된 변경을 되돌리고 싶음 | `rollback`으로 현재 상태에 맞는 보정 변경 준비 |
| Core 밖에서 모델 파일이 깨짐 | `repair --check`로 진단하고 유효한 결정 주체·범위의 승인 경로를 따라 복구 |
| 적용 후 파일 관찰 일부 실패 | 종료 코드 5. 적용은 유지되므로 관찰 실패부터 확인 |

복구는 **미완료 실행**, rollback은 **완료된 변경**을 다룹니다. 영구 삭제는 별도 저널을 사용합니다.

이 작업은 설계 데이터를 다루며 앱 소스·데이터베이스·외부 테스트 환경을 되돌리는 기능은 아닙니다.
[복구](https://github.com/hypeup-labs/inspan/blob/main/docs/apply-engine.md), [rollback](https://github.com/hypeup-labs/inspan/blob/main/docs/rollback.md), [repair](https://github.com/hypeup-labs/inspan/blob/main/docs/repair.md),
[삭제·복원](https://github.com/hypeup-labs/inspan/blob/main/docs/node-restructuring.md)을 참고하세요.

GUI에서 거부한 기록도 보존합니다. `NAME.prepared.json`의 결정 자리는 `NAME.approval.json`입니다.
그 자리에 거부가 있으면 같은 이름의 요청을 적용할 수 없습니다. 다시 제안하려면 새 Proposal 이름으로 준비합니다.

## 프로젝트와 패키지 경로

사용자 앱에 저장되는 주요 경로입니다. 일부 폴더는 처음 사용할 때 생성합니다.

```text
my-app/
├── src/ · tests/             앱 코드와 테스트: 실제 구성은 사용자가 정함
├── design/                  AI 제안, 준비된 요청, 승인, GUI 작업 파일
├── .inspan.lock             저장소 접근 잠금
└── .inspan/
    ├── config.json          프로젝트 설정
    ├── model/               nodes · edges · views · artifacts
    ├── changes/             적용 이력
    ├── transactions/        복구 저널
    ├── validations/         적용 시점 구조 검증
    ├── reviews/             영향 후보에 대한 판단
    ├── artifact-observations/  파일 바이트와 설계 기준의 관찰
    ├── test-runs/           외부에서 실행한 테스트의 기록
    ├── git-links/           기존 커밋과 ChangeSet의 연결
    ├── audits/              코드 이관 감사 표본과 판정
    └── cache/               파생 인덱스와 draft 나이 계산
```

`transactions/`는 캐시가 아닙니다. 설계 원본은 직접 편집하지 않고 Proposal과 Core 명령으로 바꿉니다.
`init`은 Git 저장소를 만들지 않습니다. Git이 없어도 설계 변경은 가능하며 코드 연결 검사 범위에는 차이가 있습니다.

다음 경로는 Inspan 자체를 개발할 때 사용하는 저장소 구조입니다.

| 폴더 | 맡은 일 | 주로 연결되는 곳 |
| --- | --- | --- |
| `src/inspan/cli/` | 명령을 받아 Core 호출 | 모든 기능의 진입점 |
| `src/inspan/gui/` | 사람용 로컬 화면과 HTTP API | Core, report, 브라우저 모듈 |
| `src/inspan/core/` | 모델·검증·변경·승인·복구 | JSON 스키마와 저장소 |
| `src/inspan/code/` | 설계와 소스·테스트·Git 연결 | Core, 구현 확인 |
| `src/inspan/intake/` | 입력 문서와 대량 입력 장부 | Scanner, Modeling |
| `src/inspan/ai/` | AI 지침·adapter·편집 알림 | agents, adapters |
| `src/inspan/report/` | 문서·보고서·남은 일 | Core와 코드 연결 기록 |
| `schemas/` | JSON의 허용 모양 | 검증·컴파일·적용 |
| `agents/` · `adapters/` | AI 역할과 도구별 연결 지침 | 사용자가 쓰는 AI |
| `tests/` · `tools/` | 동작 검사와 개발 도구 | 소스·문서·배포물 |

의존 방향은 대체로 CLI·GUI → report·intake·code·ai → Core입니다.
함수 안의 지연 import 등 예외는 [아키텍처 모듈 지도](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md#4-소스-모듈-구조)에 설명합니다.
Core 코드·스키마·계약 문서·AI 지침은 설치 패키지에 포함되며, `guide/`는 소스 체크아웃이나 GitHub Pages에서 읽습니다.

## 구현 진입점

아래 표는 핵심 경로입니다. 모든 파일은 [아키텍처 §6](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md#6-파일별-역할과-연결)에 있습니다.

| 하고 싶은 일 | 시작 파일·API | 이어서 볼 곳과 변경 영향 |
| --- | --- | --- |
| 명령이나 옵션 변경 | [cli/main.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/main.py) `main` | 명령별 `cli/*.py`, [CLI 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md), `test_cli*` |
| 제안을 연산으로 바꾸기 | [proposal_compiler.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/proposal_compiler.py) `compile_proposal` | `validate_proposal.py`, [컴파일 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/proposal-compiler.md); ID·참조·영향 후보 |
| 승인 조건 변경 | [approval.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/approval.py) `approval_requirement` | `apply_engine.approval_for`, [승인 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md); CLI·GUI 모두 영향 |
| 준비·적용·복구 변경 | [apply_engine.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/apply_engine.py) `prepare_apply`, `apply_changeset`, `recover_transaction` | `model_store.py`, [적용 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/apply-engine.md); 저널·해시·충돌 |
| 저장소 읽기·잠금 변경 | [model_store.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/model_store.py) `project_access` | `core/query.py`, 저장소 접근 테스트; 읽기·쓰기 전체 영향 |
| 내용 검증 변경 | [content_validation.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/content_validation.py) `ContentValidator` | `schemas/`, [내용 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/content-schemas.md); 초기 설정과 기존 모델 |
| 코드 연결 검사 변경 | [implementation_check.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/implementation_check.py) `implementation_check`, `node_coverage` | Artifact·관찰, [코드 연결 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/code-linking.md) |
| 구현 마무리 변경 | [cli/finish.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/finish.py) `run` | `cli/fix.py`, `report/scope_gate.py`, [구현 흐름](https://github.com/hypeup-labs/inspan/blob/main/docs/implementation-workflow.md) |
| 남은 일 표시 변경 | [open_items.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/open_items.py) `open_items` | GUI·CI·finish가 함께 읽음, [남은 일 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/open-items.md) |
| AI 결정 기록 변경 | [ai_decisions.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/ai_decisions.py) `effective_decider`, `decision_feed` | 승인·관찰·검토 기록과 사람의 확인 |
| AI에게 주는 지침 변경 | [agents/README.md](https://github.com/hypeup-labs/inspan/blob/main/agents/README.md), [agent_adapter.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/ai/agent_adapter.py) | 역할 brief·전체 지침·adapter, [호스트 행동 평가](https://github.com/hypeup-labs/inspan/blob/main/docs/evals.md) |
| 화면이나 문서 출력 변경 | [GUI 가이드](gui.md), [view_renderer.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/view_renderer.py) | 화면 API와 [View 출력 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md) |
| 저장소 문서를 모델에서 생성 | [generated_docs.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/generated_docs.py) `write_generated_docs` | 표지 Artifact, `render --doc`, open-items `docs`, [생성 문서](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md#생성-문서) |

소스 동작을 바꾸면 해당 계약 문서·아키텍처·가이드를 함께 맞춥니다.
패키지 버전은 [배포 절차](https://github.com/hypeup-labs/inspan/blob/main/CONTRIBUTING.md#release-procedure)를 따릅니다.
저장 데이터는 별개인 `schemaVersion: "0.0.1"`을 사용하며, 스키마 파일은 `schemas/` 바로 아래에 둡니다.

## 검증 결과

| 결과 | 확인한 것 | 따로 확인할 것 |
| --- | --- | --- |
| 구조 검증 통과 | JSON 모양과 참조·관계 규칙 | 설계가 사용자의 의도에 맞는지 |
| 파일 관찰 `current` | 관찰 기준의 파일 바이트와 설계가 같은지 | 코드가 정확히 구현했는지 |
| test-run 기록 | 세션이 보고한 테스트 결과와 근거 | 실제 실행 여부·검사 범위 |
| Git 연결 | 설계 변경과 기존 커밋의 귀속 | 동작의 정확성 |
| `finish`의 `done` | 해당 작업의 구현 인계 조건 | 별도로 보고되는 프로젝트 전체의 남은 일 |

코드 연결과 완료 판정은 [코드 연결 가이드](code-linking.md)에서 이어집니다.
GUI는 [화면 가이드](gui.md), 전체 명령과 종료 코드는 [CLI 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md)에 있습니다.

Inspan 자체의 문서·코드를 고쳤다면 [검증 안내](https://github.com/hypeup-labs/inspan/blob/main/CONTRIBUTING.md)와 [테스트 지도](https://github.com/hypeup-labs/inspan/blob/main/tests/README.md)를 따릅니다.
문서 기본 검사는 `tests/` 디렉터리에서 실행합니다.

```bash
../.venv/bin/python -m unittest test_agent_docs
```
