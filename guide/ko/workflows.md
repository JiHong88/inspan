# 작업 절차

새 앱, 기존 코드, 기획 문서에서 설계 작업을 시작하는 방법과 변경 한 건을 마무리하는 순서를 설명합니다.
설치와 첫 초기화 명령은 [시작하기](getting-started.md)에 있습니다.

[목차](README.md) · [English](../en/workflows.md)

## 시작할 자료와 초기화 설정

| 현재 상태 | 시작 순서 | 이어서 읽을 절차 |
| --- | --- | --- |
| 코드가 없는 앱 | 프리셋으로 초기화 → 요구사항 확인 → 첫 Proposal 작성 | 아래 새 앱 절차 |
| 기존 앱 코드 | 기본 초기화 → inventory·outline → skeleton 적용·승격 → index·장부 → batch 적용 | [기존 코드 등록](existing-code.md) |
| 기획 문서 폴더 | 초기화 → 문서 목록 → 입력 분류 → index·장부 → batch 적용 | 아래 기획 문서 절차 |
| 이미 설계가 등록된 앱 | 관련 설계·남은 일 조회 → Proposal → 적용 → 구현·검증 | 아래 변경 한 건 처리 |

`init`은 `.inspan/`에 설계 저장소를 만듭니다. 기존 저장소에서는 초기화하지 않고 현재 설정을 확인합니다.
기존 코드의 분석은 현재 구현을 기록하는 작업이므로, 요구사항 변경과 구분해 Proposal에 근거를 남깁니다.

### 새 앱

프리셋은 승인 정책과 구현 검사 설정의 묶음입니다.

| 프리셋 | 레이어별 승인 정책 | 추가 설정 |
| --- | --- | --- |
| `greenfield` | L0 strict, L1–L2 balanced, L3–L6 autonomous | 구현 발견 `error` |
| `lite` | L0 strict, L1–L6 balanced | 구현 발견 `warn` |
| `loop` | greenfield와 동일 | 사후 검토 최대 25개, hashed key, 쓰기 잠금 대기 15초 |

세 프리셋 모두 앱 전체를 managed 범위로 지정합니다. 관리 범위의 코드 등록·연결, 구현 레이어의 확정 코드 연결,
L6의 확정 테스트 연결이 검사 대상입니다. 기존 코드를 단계적으로 등록하려면 프리셋 없는 초기화를 사용합니다.

```bash
mkdir my-app
inspan init my-app --name "My App" --preset lite --key-scheme hashed --adapter codex
cd my-app
mkdir -p design
```

`--adapter codex`는 `AGENTS.md`에 AI 지침을 연결합니다. 사용하는 도구에 따라 `claude`나 `both`로 바꿉니다.
이 옵션을 생략하면 지침 파일은 바꾸지 않습니다. 기존 프로젝트 연결과 선택 hook은 [시작하기](getting-started.md)를 보세요.

`hashed`는 여러 세션이나 브랜치가 같은 순번 key를 만드는 문제를 줄입니다. 나중에 Config Proposal로 변경해도
기존 Node의 key는 유지됩니다. `loop`는 먼저 적용한 변경을 사람의 검토 큐에 남기며, 사람이 자기 터미널에서 선택합니다.
Strict 레이어, Config, repair, 골격 변경, 검토 큐가 꽉 찬 경우 등은 사후 검토로 미룰 수 없습니다.

요구사항을 정리할 작업 문서가 필요하면 다음 명령을 사용합니다.

```bash
inspan interview start --prompt "할 일 앱: 제목 없는 저장을 거부하고 완료 여부를 관리한다" --out design/first.interview.json
```

출력 파일은 AI가 읽을 인터뷰 지시서입니다. 사용자가 답할 질문과 첫 설계는 host AI가 작성합니다.
AI에게 요구사항, 예외, 확인 방법을 전달하고 `design/first.proposal.json`에 Proposal을 작성하게 한 뒤 [변경 한 건 처리](#변경-한-건-처리)로 진행합니다.
AI 연결 명령과 요청 예시는 [시작하기](getting-started.md)에 있습니다.

### 기획 문서 폴더

대상 앱에 `.inspan/`이 있어야 합니다. 다음 예제는 `requirements/` 안의 모든 파일을 설계 입력으로 사용한다고
사람이 확인한 경우입니다. 참고 자료와 제외할 파일이 섞여 있으면 `--rule`을 해당 경로별로 나눕니다.

```bash
mkdir -p design
inspan bulk scan requirements --out design/catalog.json
inspan bulk classify design/catalog.json --rule '**=design' --actor reviewer --out design/catalog-classified.json
inspan bulk index design/catalog-classified.json --out design/document-index.json
inspan bulk ledger init design/document-index.json --project . --out design/document-ledger.json
```

분류는 `design`, `reference`, `exclude` 중 하나입니다. `reviewer`는 실제 분류한 사람으로 바꿉니다.
문서 index는 코드 scan index와 달라 skeleton을 요구하지 않습니다. AI 결정 모드에서의 분류 조건은
[대량 입력 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/bulk-input.md)을 참고합니다.

장부에서 작은 묶음의 원문을 추출합니다. `--path`는 index 안의 경로이며, 분량이 크면 더 좁게 지정합니다.

```bash
inspan bulk batch design/document-ledger.json --index design/document-index.json --path '**' --id b_first --brief-out design/document-batch.json --out design/document-ledger-2.json
```

AI가 brief의 원문과 section ID를 읽고 질문·근거·반영할 내용을 `design/document.proposal.json`에 작성합니다.
파일이 준비되면 장부에 연결하고 검증·적용합니다. 문서 입력에는 코드용 `--inventory`를 붙이지 않습니다.

```bash
inspan bulk link design/document-ledger-2.json b_first --proposal-file design/document.proposal.json --out design/document-ledger-3.json
inspan validate-proposal design/document.proposal.json --index design/document-index.json
inspan change design/document.proposal.json --index design/document-index.json
inspan bulk status design/document-ledger-3.json --index design/document-index.json --project .
```

연결은 Proposal을 장부에 기록하는 단계이고, 적용은 `change`가 처리합니다. 승인 대기라면 출력된 절차를 따릅니다.
다음 batch는 최신 장부에서 시작하고 `--out`에는 새 파일명을 사용합니다.

## 변경 한 건 처리

| 단계 | 하는 일 | 남기는 결과 |
| --- | --- | --- |
| 문맥 확인 | 관련 Node와 남은 일 읽기 | 바꿀 책임과 파일 범위 |
| 제안 작성 | host AI가 요구·근거·연산을 작성 | `design/first.proposal.json` |
| 검증·적용 | Core가 참조와 승인 조건 검사 | 적용된 ChangeSet 또는 승인 대기 요청 |
| 구현 | AI나 개발자가 코드·테스트 수정 | 실제 앱 파일 |
| 관찰·테스트 기록 | `finish`, 테스트 실행, 결과 기록 | 관찰·테스트 기록과 남은 일 |

먼저 요청과 관련된 설계를 읽습니다.

```bash
inspan context --task "할 일의 제목을 필수로 만들기"
inspan open-items --summary
```

AI가 Proposal 파일을 작성한 뒤 검증하고 적용합니다. 코드 scan 근거를 사용하는 Proposal에는
[기존 코드 절차](existing-code.md)의 `--inventory`·`--index`를 함께 전달합니다.

```bash
inspan validate-proposal design/first.proposal.json
inspan change design/first.proposal.json
```

`change`의 종료 코드가 4이면 출력된 요청을 검토하고 승인 경로를 따릅니다. 적용 결과의 ChangeSet ID를 다음 단계에서 사용합니다.
승인 모드별 조건은 [승인 설정 확인](#승인-설정-확인), 다른 오류와 재개 방법은 [시작하기](getting-started.md)에 있습니다.

코드·테스트를 수정하고 검토된 설계 상태와 알려진 연결을 정리한 뒤 `finish <chg>`로 최종 관찰을 준비합니다.

관련 ChangeSet은 첫 호출에 `--include-change <related-chg>`를 반복해 지정합니다. 관찰이 끝나면 실제 테스트를 실행하고,
다시 `finish`에 종료 코드·출력·실행 명령을 전달합니다. 전체 명령 예시와 `needs_binding` 처리는
[코드 연결과 완료 확인](code-linking.md)에 있습니다. Core가 앱 테스트를 실행하지는 않습니다.

## 질문·초안 처리와 완료 확인

설계를 등록한 뒤 열린 질문과 초안을 조회합니다.

```bash
inspan open-items --category questions,estimates,conflicts,drafts --details --format json
```

질문은 근거와 함께 답하고, 초안은 내용 검토 후 승격·폐기·삭제·보류 중 하나를 선택합니다.
입력 파일 작성과 `answers` 실행 방법은 [스캔 결과 검토와 초안 정리](scan-workflow.md)에 있습니다.
일반 프로젝트의 초안에도 같은 절차를 사용합니다.

| 검사 | 사용할 때 | 검사 범위 |
| --- | --- | --- |
| `loop` | 구현 작업 마무리 | 코드 연결·구현·coverage·테스트·외부 편집·lag·생성 문서 |
| `merge` | 프로젝트 병합 전 | loop 범주와 질문·충돌·사후 검토·규칙·기한 지난 초안 |
| `scan` | 코드 조사와 설계 등록 완료 | 질문·충돌·scan 누락·기한 지난 초안 |
| `cutover` | migration 설정을 켠 코드 이관 | scan 관련 상태, 추정 한도, 중요 값, AI 결정 확인, coverage·품질·감사 |

```bash
inspan open-items --fail-on loop
inspan open-items --fail-on merge
```

`scan`·`cutover`에는 scan 장부를 전달합니다. 완료 판정은 출력의 `gate.status: passed`로 확인합니다.
`draft`는 검사하지 못한 범주가 있다는 뜻이며 완료로 취급하지 않습니다.
`finish`의 작업 범위 통과와 프로젝트 전체 통과도 구분합니다.

Node는 `draft`로 생성됩니다. 검토 후 `review`, 이후 `approved`로 전환하며, 새 초안과 유효한 보류는 drafts 게이트를
막지 않습니다. 유예가 지난 초안과 만료·무효·소진된 보류는 merge·scan 검사를 막습니다.
`review`·`approved`의 설계 내용이 바뀌면 다시 `draft`가 될 수 있습니다.

## 승인 설정 확인

승인 모드는 어떤 요청이 승인을 요구하는지 정합니다. 요청이 여러 레이어에 걸리면 가장 엄격한 정책을 적용합니다.

| 모드 | 적용 조건 |
| --- | --- |
| `strict` | 명시적 승인 필요 |
| `balanced` | 관련 Node가 모두 draft인 제한된 추가 변경 등은 자동 적용. 기존 값 변경·확정 관계·상태 전환·위험 요청 등은 검토 |
| `autonomous` | 별도 명시 승인 조건과 사람 전용 조건에 걸리지 않는 변경은 자동 적용 |

결정 주체는 기본적으로 사람입니다. 허용된 결정을 AI에게 맡기려면 사람이 자기 터미널에서 설정을 검토합니다.

```bash
inspan config ai-decides status
inspan config ai-decides on
inspan config ai-decides on --scope all
inspan decisions
```

필요한 범위를 하나 선택합니다. `on`은 저장된 범위를 유지하며 없으면 `standard`입니다. `on --scope all`은 보호된 승인까지 명시적으로 위임합니다.
`standard`에서는 Config, repair, 골격, 중요 값, 영구 소거, 사람 소유 질문, 마지막 테스트 연결 제거 등을 사람이 결정합니다.
`all`에서는 AI가 자기 이름·이유·근거·범위를 기록해 승인하고 계속 진행합니다. 사람이 승인했다고 기록하지 않습니다.

`status`의 `effective`와 `effectiveScope`로 실제 적용값을 확인합니다. config.json 직접 편집으로 모드나 범위를 넓힐 수 없습니다.
처음 활성화할 때는 변경 전 정책으로 판단하므로 사람의 터미널 승인이 필요합니다. 이후에도 무결성·증거 검사는 유지하고 명시적 거절은 차단합니다.

`decisions ack`는 두 범위 모두 사람이 실제로 확인한 사실을 기록합니다.

읽지 않은 AI 활동은 `notifications`로 요약하고, 처리할 작업 수는 `activity`로 확인합니다. 읽지 않은 알림은 `loop`·`merge` 게이트를 막지 않습니다. 명시적 `--fail-on any`나 `cutover` 검사는 읽지 않은 결정을 포함하므로 확인이 필요할 수 있습니다.
`inspan open-items --category decisions` 또는 `--details`로 전체 알림을 읽을 수 있으며, 기록은 자동 확인·삭제하지 않습니다.

상세 조건은 [승인 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md),
프리셋 값은 [초기화 구현](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/project.py)을 참고합니다.
