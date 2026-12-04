<img alt="Inspan" src="https://raw.githubusercontent.com/hypeup-labs/inspan/main/assets/brand/wordmark.svg" width="320">

# Inspan

**앱이 바뀌어도 설계와 코드가 함께 이어지도록.**

[English](https://github.com/hypeup-labs/inspan/blob/main/README.md) · 한국어

[저장소](https://github.com/hypeup-labs/inspan) · [이슈](https://github.com/hypeup-labs/inspan/issues)

Inspan은 AI가 프로젝트의 설계 의도를 유지하며 개발하도록 돕는 공통 설계 코어입니다.
설계를 7개 레이어의 JSON 모델로 관리하고, 항목 사이의 의존성을 추적하며, 변경을 검토·승인·적용·검증하는 과정을 연결합니다.
프로젝트의 언어·프레임워크·AI 코딩 도구는 사용자가 선택합니다.

[PyPI](https://pypi.org/project/inspan/)에서 pip 또는 pipx로 설치합니다.
설치한 패키지 버전은 `inspan --version`으로 확인합니다. 저장 데이터의 스키마 버전은 패키지 릴리스와 별개인 `0.0.1`입니다. [MIT 라이선스](https://github.com/hypeup-labs/inspan/blob/main/LICENSE)를 적용합니다.

## 작은 예로 이해하기

할 일 앱에서 “제목은 반드시 입력해야 한다”는 규칙을 생각해 보세요. 화면, API, 테스트가 모두 영향을 받습니다.
Inspan에는 규칙을 한 번 저장하고 어떤 설계가 그 규칙에 기대는지 연결합니다.
규칙을 바꾸면 검토할 항목을 찾습니다. AI가 실제 영향을 판단하고 코드를 고친 뒤 테스트 결과를 기록합니다.

```mermaid
flowchart LR
    Person["사람이 바꿀 내용을 설명"] -->|요청| AI["사용하는 AI가 설계 변경 제안"]
    AI -->|Proposal JSON 제출| Core["Inspan이 구조와 승인 정책 확인"]
    Core -->|정책이 허용하면 적용| Store[".inspan/: 설계와 이력"]
    Store -->|설계와 영향 후보 전달| Work["AI가 코드 수정과 테스트 실행"]
    Work -->|근거 기록| Check["Inspan이 남은 일 확인"]
```

영향 후보는 **살펴볼 항목**이라는 뜻입니다. 반드시 수정해야 한다는 뜻은 아닙니다.
Inspan 자체는 LLM을 호출하거나 앱 코드를 고치거나 앱 테스트를 실행하지 않습니다.

| 용어 | 쉬운 뜻 | 할 일 앱의 예 |
| --- | --- | --- |
| **Node** | 내용을 가진 설계 항목 하나 | “할 일에는 제목이 필요하다” |
| **Edge** | 설계 항목 사이의 관계 | API 설계가 제목 규칙에 기댄다 |
| **View** | 기존 Node를 모아 읽는 순서 | 할 일 만들기 기능의 설명 문서 |
| **Artifact** | Node에 연결해 등록한 파일 | API 소스 또는 테스트 파일 |

**가이드:** [한국어](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/README.md) · [English](https://github.com/hypeup-labs/inspan/blob/main/guide/en/README.md) · [문서 사이트](https://hypeup-labs.github.io/inspan/).

[시작하기](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/getting-started.md) → [사용 흐름](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/workflows.md) → [Core](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/core.md) → [코드 연결](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/code-linking.md) 순서로 읽으세요.
이미 코드가 있는 앱은 [기존 코드에서 시작하기](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/existing-code.md)를 따라가세요.

[문서 목차](https://github.com/hypeup-labs/inspan/blob/main/docs/README.md)에는 상세 계약이 있습니다.

## 큰 프로젝트와 장기 프로젝트에서

규모가 큰 프로젝트에서는 요구사항·모듈·코드·테스트 사이의 연결을 기록해,
하나의 규칙을 바꿀 때 함께 검토할 항목을 찾는 데 유용합니다.

장기 프로젝트에서는 설계 의도와 변경 이력, 판단 근거, 테스트 결과를 프로젝트에 남깁니다.
다음 AI 세션이나 다른 담당자도 그 맥락을 확인하고 작업을 이어갈 수 있습니다.

코드를 바꿀 때 관련 설계 항목과 연결, 검토 기록도 함께 갱신합니다.

## 7개 레이어는 설계의 분류입니다

| 레이어 | 이름 | 책임 |
| --- | --- | --- |
| L0 | Foundation | 철학, 컨셉, 목표, 핵심 원칙 |
| L1 | Domain | 업무 흐름, 역할, 개념, 업무 규칙 |
| L2 | Product | 제품 범위, 기능 요구사항, 제품별 책임 |
| L3 | Experience & Design | 사용자 흐름, UX/UI, 디자인 원칙 |
| L4 | System Design | 시스템 구성, 데이터 모델, API, 통합 |
| L5 | Engineering | 기술 선택, 개발 환경, 코딩·테스트 규칙 |
| L6 | Feature Specification | 기능 상세 로직, 예외, 인수 조건 |

레이어는 분류 체계입니다. 필요한 레이어 사이에 직접 의존성을 연결할 수 있으며, 불필요한 항목을 억지로 만들지 않습니다.
실제 코드와 테스트는 **Implementation Artifact**로 연결합니다. [데이터 모델과 연결 규칙](https://github.com/hypeup-labs/inspan/blob/main/docs/contracts.md)을 참고하세요.

## 빠른 시작

Python **3.10 이상**이 필요합니다. 아래 macOS/Linux 예제는 PyPI에서 Inspan을 설치합니다.
`my-project`를 만들 상위 폴더에서 실행합니다.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install inspan
inspan --version

mkdir my-project
inspan init my-project --name "My Project" --adapter codex
inspan validate --project my-project
inspan list --project my-project
```

명령은 `inspan`입니다. Windows 명령, pipx, 소스·wheel 설치는 [시작 가이드](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/getting-started.md#설치업데이트제거)에 있습니다.
CI에서 macOS·Linux·Windows와 Python 3.10·3.14 조합의 실행을 검증합니다.

위 예제는 초기화와 함께 `AGENTS.md`에 Codex 지침을 연결합니다. Claude Code는 `--adapter claude`,
두 도구를 함께 쓰면 `--adapter both`를 선택합니다. 기존 지침은 보존하며, `both`는 `AGENTS.md`의 공통 Inspan 블록을
`CLAUDE.md`에서 가져와 중복을 피합니다.
`--adapter`를 생략하면 AI 지침 파일은 바꾸지 않습니다. Claude hook은 별도로
`inspan adapter install claude --hook --project my-project`를 실행해야 설치됩니다.

`init`은 기존 앱 폴더에 빈 설계 저장소를 만듭니다. 앱 소스 구조를 강제하지 않으며, 기존 `.inspan`이 있으면 덮어쓰지 않습니다.
`config.json`은 타입 카탈로그의 모든 타입에 내장 content 스키마를 연결합니다. L2·L6 타입은 인수 조건이 필요하고,
L1 업무 규칙·계산·권한·정책은 정해진 구조를 씁니다. [Content 스키마](https://github.com/hypeup-labs/inspan/blob/main/docs/content-schemas.md#새-프로젝트의-연결)를 참고하세요.

```text
my-project/
├── ... 앱 소스와 테스트 ...
├── AGENTS.md
├── .inspan.lock
└── .inspan/
    ├── config.json
    ├── model/{nodes,edges,views,artifacts}/
    ├── inputs/
    ├── changes/
    ├── transactions/
    ├── validations/
    └── cache/
```

**Core 코드·스키마·에이전트 지침은 설치한 Python 패키지에 있습니다.**
사용자의 `.inspan`에는 프로젝트의 설정·설계·입력·이력이 들어갑니다. 파일 관찰·영향 검토·Git 연결 저장소는 처음 사용할 때 생성됩니다.
`transactions/`의 복구 저널은 보존 대상이며 캐시처럼 지우지 않습니다.

## AI와 작업하기

```bash
inspan agent show modeling --brief    # host AI가 매 턴 읽는 요약(공통 + 역할 brief, 8~10 KB)
inspan agent show modeling --toc      # 막혔을 때만 읽을 구역 목록: --section <id>
inspan agent show implementation --brief   # 역할: interview, modeling, change-planning, implementation, scanner
# --brief 없는 `agent show <역할>`은 역할 전체와 공통 규칙(86~124 KB)을 출력합니다. 적재용이 아니라 참고용입니다.

# init에서 연결한 지침을 확인합니다.
inspan adapter status codex --project my-project
inspan adapter upgrade codex --project my-project   # 고치지 않은 블록을 이 버전으로 교체
inspan adapter remove codex --project my-project    # 블록만 제거, 사용자 내용 보존
```

이미 초기화한 프로젝트에 AI를 연결하려면 `init`을 반복하지 않고
`inspan adapter install codex --project my-project`를 실행합니다. 연결 후 앱 루트에서 AI 세션을 시작하거나 지침을 다시 읽힙니다.

`agent show`는 공통 규칙과 역할 지침을 반환합니다. `--brief`는 연결 블록이 가리키는 기본 적재량입니다. 실제 자료 읽기·질문·의미 판단은 현재 사용 중인 AI 도구가 수행합니다.

Interview는 대화·기존 파일·혼합 입력에서 의도를 확인하고, **Modeling이 구조화와 Proposal 작성을 담당합니다.**
다른 AI 도구에도 같은 지침을 제공할 수 있습니다. [역할 안내](https://github.com/hypeup-labs/inspan/blob/main/agents/README.md) · [Adapter 연결](https://github.com/hypeup-labs/inspan/blob/main/docs/ai-adapters.md)

```text
사용자 대화·파일 → Interview → Modeling → Proposal JSON
                                            ↓
                                  compile → ChangeSet
                                            ↓
                       Change Planning → prepare → 필요한 승인
                                            ↓
                                apply → 구조 검증·이력
                                            ↓
                        Implementation → 코드 수정·검사·영향 보고
```

`compile`과 `prepare`는 설계 모델을 수정하지 않습니다. 실제 JSON 변경은 `apply`가 수행합니다.
앱 소스 수정과 테스트 실행은 호스트 AI의 구현 작업 흐름에 속하며 Core의 JSON 트랜잭션과 범위가 다릅니다.
[실제 적용 명령과 승인 형식](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md#제안부터-적용까지)을 확인하세요.

기본 승인 모드는 **Balanced**입니다. 초안의 수정·추가 중 내용을 잃지 않고 영향·위험 검토가 필요 없는 작업은 자동 적용하고 중요한 변경은 승인받습니다.
Strict는 명시 승인을 요구하고 Autonomous는 설정된 범위 안에서 자동 적용합니다.
세 모드 모두 영향받는 레이어, 위험 작업, 작업별 추가 승인 정책을 평가합니다. [정확한 승인 기준](https://github.com/hypeup-labs/inspan/blob/main/docs/apply-engine.md#승인-평가)

처음 시작한다면 `--preset lite`로 대부분 Balanced 정책에서 코드 연결을 관리할 수 있습니다.
`greenfield`는 구현 레이어의 더 많은 변경을 자동 허용합니다. `loop`는 허용되는 변경을 먼저 적용하고 검토 큐에 남깁니다.

loop와 AI 결정 모드를 켜려면 사람이 자기 터미널에서 승인해야 합니다.
AI 결정 모드는 이유·근거를 기록합니다. `standard`는 보호된 결정을 사람에게 남기고,
`all`을 명시적으로 켜면 그 승인도 AI에 위임합니다. 모드를 고르기 전에 정확한 조건을 확인하세요.

<details>
<summary>프리셋·사후 검토·AI 결정 모드 자세히 보기</summary>

`init --mode`는 모든 레이어에 한 모드를 정합니다.
새 앱이면 `init --preset greenfield`로 L0 Strict, L1–L2 Balanced, L3–L6 Autonomous에서 시작할 수 있습니다.

L3–L6에만 닿는 변경은 Autonomous를 따르므로 Balanced 검토 사유가 적용되지 않습니다.
확정 Edge 생성, lifecycle 전이, review·approved Node 수정, 검토로 남는 영향 후보, Edge 수정, View·Artifact 변경이 모두 승인 없이 적용됩니다.
이 범위에서는 명시 위험(Edge endpoint·유형 변경을 포함한 파괴적 변경 등)과 repair만 승인이 필요합니다.

두 프리셋(`greenfield`, `lite`)은 managed 프로젝트(`implementation.managed`)로 시작합니다. 코드 파일을 모두 등록해 Node에 연결하며, `init`과 `change`가 다음 명령을 출력합니다. 두 프리셋 모두 `.gitignore`에 Inspan 실행 파일 줄을 추가합니다.

이후 Config 변경은 모두 명시 승인이 필요합니다(L0이 Strict이고 승인 완화는 파괴적 변경).
같은 정책을 기본 프로젝트에 나중에 넣으면 승인을 한 번 받아야 하므로, init에서 프리셋을 고르면 그 승인이 필요 없습니다.

무인 AI 루프에는 `init --preset loop`(greenfield + 사후 검토 `approval.deferReview`)를 씁니다. 승인을 기다릴 변경을 바로 적용하고
검토 큐에 남기며, 사람이 나중에 수락하거나 되돌립니다(`inspan change-review`, GUI 승인 대기 카드). Strict 레이어, Config, 분할·병합,
repair, 가득 찬 큐, 파괴적 변경과 규칙 변경(`destructive: block`)은 여전히 승인을 기다립니다. Node key는 해시로 발급하고, 바쁜
저장소는 15초 동안 다시 시도하며(`ai.writeWait`), Git worktree 안이면 머지 게이트 CI 워크플로(`inspan guard ci`)를 씁니다.
사람이 자기 터미널에서 실행합니다(터미널이 아니면 거부).

`inspan config loop-mode on|off`는 사람이 자기 터미널에서 승인해 켜고 끕니다.
[사후 검토](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md#사후-검토-loop-모드)

`inspan config ai-decides on`은 사람이 자기 터미널에서 AI 결정을 켜는 명령입니다. 기본 범위 `standard`에서는 중요 값·Config·repair·영구 소거 등
보호된 결정을 사람에게 남깁니다. 이 승인도 위임하려면 사람이 `inspan config ai-decides on --scope all`을 명시적으로 실행합니다.

각 AI 승인은 `ai:<이름>`·이유·근거·범위를 기록하며 `inspan decisions`에서 확인합니다.
남은 일은 처리할 작업과 읽지 않은 AI 활동을 구분합니다. 일반 알림은 요약하며 전체 감사 기록은 그대로 남습니다. 전체 범위도 무결성 검사와 명시적 거절을 유지하고,
AI가 사람이 확인한 것처럼 기록하도록 허용하지 않습니다.
[AI 결정 모드](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md#ai-결정-모드)

중요로 표시한 값(`content.x-important`)은 두 범위 모두 명시적 승인이 필요합니다. 바꾸지 않고 유지한 값은 그 사실이 기록되고 해소할 때까지
보입니다(`inspan important --unresolved`, open-items `important`). [중요 값](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md#중요-값과-유지-기록-important)
[시작 프리셋](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md#시작-프리셋)

</details>

## 첫 변경 적용해 보기

프로젝트 루트에서 아래 명령으로 Modeling이 작성한 ready Proposal을 compile → prepare → approve → apply합니다.
차단 질문이 미해결인 Proposal은 compile이 거부합니다.

```bash
inspan compile proposal.json --out plan.json
inspan prepare plan.json --out prepared.json
inspan approve prepared.json --by "승인자 이름" --out approval.json
inspan apply prepared.json --approval approval.json
inspan log --limit 1
```

`compile`과 `prepare`는 JSON 모델을 수정하지 않습니다. 두 출력 파일 외에는 `.inspan` 옆에 런타임 잠금 파일
`.inspan.lock`만 만들며, 이 파일은 명령이 끝나도 남습니다(`.gitignore`에 추가하세요).

`prepared.json`에서 영향 Node·후보와 승인 필요 여부(`approvalRequirement`)를 확인합니다.

`approve`는 `prepared.json`을 읽은 뒤 요청의
`requestHash`에 묶인 승인 기록을 씁니다. 자동 단계가 아니라 사용자의 결정입니다. 자기 터미널에서
`inspan apply prepared.json --approve`를 쓰면 이름과 `yes <hash8>`를 물은 뒤 `prepared.json` 옆에 `approval.json`을 쓰고 바로 적용합니다.

`apply`가 복구 저널과 함께
JSON을 변경하고 `log`가 완료된 ChangeSet을 보여줍니다. `inspan quality`로 아직 `suggested`인 관계를 확인할 수 있습니다.

단계를 줄이려면 `inspan init --preset lite`(L0 strict, 나머지 레이어 balanced, implementation-check 발견은 경고,
`.gitignore`에 실행 파일 줄 추가)로 시작하고 변경마다 명령 하나를 실행합니다.

```bash
inspan change design/task-list.proposal.json
```

`change`는 validate-proposal → compile → prepare를 실행해 `design/task-list.plan.json`·`.prepared.json`을 남기고, 승인이
필요 없으면 적용합니다. 승인이 필요하면 종료 코드 4로 멈추고 실행할 `approve`·`apply` 명령을 그대로 출력합니다.

코드가 이미 새 설계와 맞으면 `--observe`를 붙여 적용 직후 관련 파일의 관찰을 기록합니다.
[가벼운 작업 흐름](https://github.com/hypeup-labs/inspan/blob/main/docs/lite-workflow.md)을 참고하세요.

## 무엇을 확인할 수 있나요?

```bash
inspan context
inspan context --task "작업관리자를 팀 단위로 배정"
inspan open-items --summary
inspan gui
```

설계 문맥, 남은 일, 사람용 로컬 화면을 확인합니다. `--task`는 작업 글이 다루는 Node를 Core가 골라 내용과 함께 보여 줍니다.
AI가 그 작업에서 저장소 문서보다 먼저 따르는 설계입니다.
GUI에서는 제안 관계의 검토 배치를 준비하고, 승인 대기 요청을 결정하고, 사후 검토를 처리합니다.
Node 내용은 편집하지 않습니다. `--read-only`는 결정·배치 쓰기를 끄며 문서 저장은 가능합니다.

<details>
<summary>기능 범위·한계·Git 명령 자세히 보기</summary>

| 영역 | 구현된 기능 |
| --- | --- |
| 설계 관리 | Node·Edge·View·Artifact, Config, 조회·검색·참조·영향 분석 |
| 안전한 변경 | Proposal 컴파일, 승인 정책, revision/hash 충돌 검사, 저널·중단 복구, 선택적 사후 검토(loop 모드: 먼저 적용하고 나중에 검토) |
| 깨진 레코드 | Core 밖에서 깨진 파일: `inspan repair --check`가 원인과 방법을 보이고 `inspan repair --all`이 저널 버전으로 프로젝트 정책에 따라 승인한 한 ChangeSet에서 복원 |
| 변경 추적 | 이력·Diff·rollback, 휴지통·선택 복원·범위가 명시된 완전 삭제, 분할·병합의 참조 재배분, 티켓 연결(`externalRefs`, `inspan log --ref JIRA-123`)과 검색 색인·RAG 저장소용 JSON Lines 피드(`inspan export --since <cursor>`, 삭제·소거 tombstone 포함) |
| 검증 | 스키마·그래프 검사, 내장 Content Schema 선택, 설계 품질 경고, 출처 사이의 모순 기록(`x-conflicts`)은 결정을 기록할 때까지 열림 |
| 구현 연결 | Artifact 파일 관찰, 영향 처리·검증 보고의 최신성 추적, 줄 단위 규칙 검사(`content.checks`, `inspan rules --check`), 코드만 고치기(`inspan fix`) |
| 남은 일 | `inspan open-items`: 변경 뒤 프로젝트에 남은 일(장부의 열린 질문, 영향 검토, 파일 관찰, 설계 지연(코드가 버린 Node의 식별자. Proposal만 풀 수 있음), View 렌더링이 아닌 생성 문서, 구현 확인, managed 프로젝트의 코드 연결 범위, 규칙 검사 hit, 열린 충돌, 제안 Edge, 사후 검토, 준비만 하고 적용하지 않은 변경)과 각각의 다음 명령·판단 주체, 많은 범주는 접어서, 수·게이트 상태·몇 줄만 보는 `--summary`, 게이트 `--fail-on`: `loop`(`finish`가 보는 것), `merge`(CI), 루프가 새로 만든 항목만 실패시키는 `--baseline` |
| Git 연결 | 로컬 상태 조회, 기존 커밋 연결, 별도 불변 기록과 이력 근거 재검사; 두 브랜치가 같은 Node key를 발급했을 때를 잡는 선택 병합 가드(`inspan guard install`: Git post-merge hook과 병합 커밋에만 동작하는 post-commit hook)와 CI 검사(`inspan guard ci`: `inspan validate --fail-on error`와 managed 프로젝트의 머지 게이트 `inspan open-items --fail-on merge --no-ledger`. `init --preset loop`가 파일로 쓴다), 승인한 rekey로 복구 |
| AI 작업 흐름 | 공통 규칙과 5개 역할, Codex·Claude Code·Cursor·Gemini CLI·Copilot Adapter, 프로젝트 지침 조회 |

[입력 CLI](https://github.com/hypeup-labs/inspan/blob/main/docs/intake.md)로 파일·선택 답변·미해결 질문을 Modeling에 전달할 수 있습니다.

`inspan render <View ID> --format html --out design.html`로 현재 설계를 출력합니다.
기본 형식은 Markdown이며 [출력 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md)을 따릅니다. 저장소 문서를 View의 생성 문서로 등록하면(Artifact 표지, 승인 대상)
`inspan render --doc PATH`가 그 파일을 다시 쓰고, 낡거나 손으로 고친 생성 문서는 open-items `docs`가 잡습니다.

기존 앱은 `inspan scan`이 인벤토리를 만들고 Scanner 역할이 설계를 복원합니다([계약](https://github.com/hypeup-labs/inspan/blob/main/docs/scanner.md)).

Graph GUI(`inspan gui`: 연결·전체 플로우·구조·업무 단계·문서(View 문서와 설계 점검 보고서)·제안 연결 검토 큐·승인 대기 요청 카드)를 구현했습니다.

기본으로 검토 탭에서 고른 결정을 배치로 준비하고(서버는 compile과 prepare까지만 실행합니다) 보류를 `design/gui/`에 기록합니다. 이 쓰기 없이 띄우려면 `inspan gui --read-only`를 씁니다.

배치 카드가 승인과 적용을 한 번에 하는 터미널 줄 하나를 보여 주며(따로 하는 두 줄은 「단계별로 실행」 안에 있습니다), 배치의 승인과 적용은 터미널에서 합니다.

`design/`에 기다리는 요청(예: 호스트 AI의 `inspan change`)은 승인 대기 카드의 「검토」 패널에서 사람이 승인하고 적용하거나 거부할 수 있습니다(`approvedVia: gui`).

영구 삭제와 repair는 터미널에서 합니다. GUI는 Node를 편집하지 않습니다.

구조 검증 성공은 의미적 정확성이나 앱 테스트 통과를 뜻하지 않습니다. 새 AI 세션의 실제 행동은 [호스트 행동 평가](https://github.com/hypeup-labs/inspan/blob/main/docs/evals.md)로 측정합니다.

결과와 대화 기록은 로컬 출력 폴더에 보관하며, 호스트 행동에 대한 주장은 해당 실행의 근거로 뒷받침해야 합니다. reference 재생이나 단위 테스트 결과로 대신하지 않습니다.

프로젝트가 이미 Git 작업 트리 안에 있고 Git이 설치되어 있다면 적용이 완료된 ChangeSet과 기존 로컬 커밋을 연결할 수 있습니다.
`init`은 Git 저장소를 만들지 않으며, 작업 트리 밖에서는 `git status`가 `status: not_available`과 `NOT_GIT_WORKTREE`를 종료 코드 0으로 반환합니다.

```bash
inspan git status
inspan git record chg_YOUR_CHANGE_ID --commit HEAD --actor "기록 주체"
inspan git links chg_YOUR_CHANGE_ID
inspan git links --node n_YOUR_NODE_ID
inspan trace chg_YOUR_CHANGE_ID --git
```

예시 ID는 `apply`와 `list`가 반환한 실제 ID로 바꿉니다. 프로젝트가 사용 중이면 전역 `--wait SECONDS` 옵션으로 기다릴 수 있습니다
(저장소를 읽기만 하는 명령은 기본 10초). 완료 이력·승인을 보존하며, Git 커밋 생성이나
구현 검증 승인을 대신하지 않습니다. [Git 연결 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/git-integration.md)을 참고하세요.

</details>

## 문서와 기여

[한국어](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/README.md) 또는 [English](https://github.com/hypeup-labs/inspan/blob/main/guide/en/README.md) 전체 안내를 읽거나, 필요한 주제로 바로 이동하세요.

| 가이드 | 다루는 내용 |
| --- | --- |
| [시작하기](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/getting-started.md) | 설치, AI 연결, 첫 변경 |
| [사용 흐름 고르기](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/workflows.md) | 시작 경로, 새 앱 프리셋, 승인, draft 검토 |
| [기존 코드에서 시작하기](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/existing-code.md) | 초기 스캔, batch, 설계 등록, 주의점 |
| [스캔 설계 검토하기](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/scan-workflow.md) | 골격, 추정 질문, 답 작성, draft 정리와 코드 이관 |
| [Core와 구조](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/core.md) | 모델, 승인, 적용, 복구 |
| [코드 연결과 완료](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/code-linking.md) | 파일 연결, 관찰, 관련 변경을 명시한 한 번의 실제 테스트, 완료 게이트 |
| [생성 문서](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/generated-docs.md) | 모델에서 문서를 만들고 최신 상태로 유지하기 |
| [로컬 GUI](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/gui.md) | 설계 탐색과 결정 검토 |
| [작업 위임](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/delegation.md) | 여러 AI의 작업 조율과 결과 확인 |
| [개발과 문서 배포](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/development.md) | 구현 파일, 테스트, 문서 사이트 관리 |

- [GitHub Pages 문서 사이트](https://hypeup-labs.github.io/inspan/): 같은 가이드를 검색·목차·그림·언어 메뉴로 탐색
- [문서 사이트 관리](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/development.md#문서-사이트): 로컬 빌드, 검사, GitHub Actions 배포

- [설치와 업데이트](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/getting-started.md#설치업데이트제거): 설치, 업데이트, 업데이트가 보존하는 것
- [문서 목차](https://github.com/hypeup-labs/inspan/blob/main/docs/README.md): CLI, 데이터·실행 계약, 에이전트
- [기여 안내](https://github.com/hypeup-labs/inspan/blob/main/CONTRIBUTING.md): 개발 환경, 소스 구조, 테스트와 변경 기준
- [릴리스](https://github.com/hypeup-labs/inspan/releases): 릴리스 노트, 최신 릴리스부터

상세 계약 문서는 주로 한국어이며 공통 에이전트 지침은 영어로 작성되어 있습니다.
