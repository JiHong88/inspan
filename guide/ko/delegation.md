# 여러 AI에게 코드를 맡겼을 때 연결하기

적용된 설계 변경 하나의 구현을 여러 AI에게 나누어 맡길 때 사용하는 절차입니다.
위임 전에 ChangeSet ID, 대상 Node key, 각 AI가 수정할 소스·테스트 경로를 정합니다.
작업자는 파일과 테스트 결과를 보고하고, 위임자는 그 파일을 읽은 뒤 설계 연결을 기록합니다.

[가이드 목차](README.md) · [English](../en/delegation.md) · [코드 연결의 기본](code-linking.md) · [상세 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/code-linking.md)

## 작업자에게 전달할 정보

할 일 앱의 제목 규칙을 바꾸면서 한 AI에게 API를, 다른 AI에게 테스트를 맡긴다고 가정합니다.
둘 다 **대상 Node key와 ChangeSet ID**를 알아야 합니다.

| 전달 방향 | 전달할 정보 |
| --- | --- |
| 위임자 → 서브에이전트 | 작업 목적, 대상 Node key, ChangeSet ID, 담당 파일 범위 |
| 서브에이전트 → 위임자 | 실제로 쓴 파일 경로, 연결할 Node, 실행한 검사와 결과 |
| 공통 파일이 생겼을 때 | 어느 Node용인지 또는 어느 Node용도 아닌지, 등록 책임자 |

서브에이전트는 설계를 읽고 코드를 씁니다. 설계 읽기에는 `get`, `context`, `rules --path`를 사용합니다.

미해결 질문도 함께 전달합니다. 대상이 `estimate`라면 그 가정을 구현 규칙으로 삼지 않고 질문을 보고합니다.
답변과 draft 정리는 위임자가 [스캔 작업 흐름](scan-workflow.md)에 따라 처리하며, 구현 작업자가 독자적으로 결정하지 않습니다.

연결 초안 제출과 `change`·마무리 쓰기는 위임자가 맡습니다. 서브에이전트가 자체적으로 `--suggest-out` 초안을 제출하거나
`change`·`finish`로 다른 작업의 상태를 기록하지 않습니다.

작업자는 자신이 수정한 경로와 실행한 결과로 다음 항목을 채워 보고합니다.

```text
ChangeSet과 Node key:
실제로 쓴 파일:
파일 -> Node / relation:
실행한 검사, 명령, 종료 코드, 출력 위치:
실행하지 않은 검사와 남은 문제:
위임자 검토가 필요한 공용 파일:
```

## 결과 취합과 파일 등록

```mermaid
sequenceDiagram
    participant Lead as 위임한 AI
    participant Dev as 구현 AI
    participant Test as 테스트 AI
    participant Core as Inspan Core
    Lead->>Dev: Node key, ChangeSet, 담당 소스 전달
    Lead->>Test: Node key, ChangeSet, 담당 테스트 전달
    Dev-->>Lead: 쓴 소스 경로와 연결 대상 보고
    Test-->>Lead: 쓴 테스트 경로와 실행 결과 보고
    Lead->>Lead: 보고된 파일을 읽고 작업 범위 확인
    Lead->>Core: 지정 파일만 연결 초안 준비
    Core-->>Lead: 초안과 후보, 승인 조건
    Lead->>Core: 검토한 초안 제출
    Lead->>Lead: 병합한 상태에서 실제 검사
    Lead->>Core: 관찰·테스트 기록, 프로젝트 게이트 확인
```

초안은 해당 작업이 보고한 파일로 좁힙니다. 아래 ID와 경로는 실제 출력·보고 값으로 바꿉니다.

```bash
inspan implementation-check <chg> --suggest-out design/bind-task.proposal.json --file src/tasks.py --file tests/test_tasks.py
inspan change design/bind-task.proposal.json --observe --wait 30
```

`authored`는 **서브에이전트가 보고했고 위임자가 읽은 파일**에 사용합니다.
보고받지 않은 파일을 발견했다면 `inferred`로 등록합니다.
이미 등록된 파일에 새 연결이 필요한 경우 초안의 `candidates`를 확인하고 `update_artifact` Proposal이나 `finish --bind`로 연결합니다.
도구가 만든 후보도 파일을 읽고 대상이 맞는지 검토한 뒤 제출합니다.

병합한 파일을 테스트하기 전에 `change`의 상태와 관찰 결과를 확인합니다.
[코드 연결](code-linking.md)의 두 번의 `finish` 호출에는 원래 설계 ChangeSet ID를 사용하고,
`--file`로 이번 작업에서 보고받은 경로를 지정합니다. 작업자별 테스트 결과와 별도로 위임자가 합쳐진 파일을 검사해야 합니다.

## worktree와 공용 파일

worktree는 같은 저장소의 별도 작업 사본입니다. 파일뿐 아니라 대상 설계 ChangeSet도 그 사본에 있어야 그 안에서 연결할 수 있습니다.
`inspan log`로 확인하고, 없다면 코드를 병합한 뒤 메인 체크아웃에서 연결합니다.

- 공용 파일의 등록·관찰은 한 곳에서 맡습니다.
- 초안 이름은 작업마다 구분합니다. 다른 작업의 초안을 제출하거나 지우지 않습니다.
- 잠금으로 `STORE_BUSY`가 나오면 기다린 뒤 같은 명령을 다시 실행합니다.
- 종료 코드 5는 적용 뒤 관찰 일부가 실패했다는 뜻입니다. 이미 적용된 모델과 관찰 실패를 구분합니다.

모든 위임 작업을 모으고 병합한 뒤 메인 체크아웃에서 프로젝트 전체 게이트를 확인합니다.

```bash
inspan open-items --fail-on loop
```

각 작업의 `finish`가 `done`이어도 이 전체 확인은 필요합니다. 다른 작업에 속한 항목이 남을 수 있습니다.
여러 Node를 합친 뒤 [생성 문서](generated-docs.md)를 다시 쓰거나 [설계 지연](code-linking.md)을 처리해야 할 수도 있습니다.

## 통합 중 생기는 문제

| 상황 | Core의 도움 | AI가 해야 할 일 |
| --- | --- | --- |
| 다른 작업의 파일이 섞임 | `--file`로 초안 범위를 제한 | 보고받은 경로만 지정 |
| 연결 후보가 여럿임 | 후보와 경고 표시 | 파일을 읽고 맞는 Node 선택 |
| 같은 경로를 두 브랜치가 등록 | `repair --check`로 병합 복구 안내 | 사람 승인과 충돌 검토 |
| 파일을 지우거나 옮김 | `missing`으로 알림 | Artifact 경로 변경 또는 등록 삭제 |
| Claude Code 서브에이전트 편집 | hook이 연결 명령 대신 보고를 안내 | 위임자가 결과를 모아 연결 |
| 프롬프트·eval·정의 파일 | 코드 coverage 범위에 들지 않을 수 있음 | 설계가 명세하면 별도 Artifact 등록 |

hook과 coverage가 연결의 의미적 정확성을 증명하지는 않습니다.
실제 호스트의 위임·hook 전달 방식은 도구별로 확인해야 합니다. Core 테스트 통과를 모든 AI 도구의 실제 세션 검증으로 보지 않습니다.

## 참고 파일

| 볼 내용 | 위치 |
| --- | --- |
| 위임 역할과 보고 규칙 | [agents/implementation.md](https://github.com/hypeup-labs/inspan/blob/main/agents/implementation.md)의 delegation 구역 |
| 공통 근거·충돌 규칙 | [agents/common.md](https://github.com/hypeup-labs/inspan/blob/main/agents/common.md) |
| 작업 도구에 연결되는 공통 지침 | [adapters/common.md](https://github.com/hypeup-labs/inspan/blob/main/adapters/common.md) |
| 파일 범위·연결 초안 | [code/implementation_check.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/implementation_check.py) |
| 서브에이전트·worktree 알림 | [ai/claude_hook.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/ai/claude_hook.py) |
| 병합과 worktree 계약 | [Git 통합](https://github.com/hypeup-labs/inspan/blob/main/docs/git-integration.md) |
| 검사 범위와 한계 | [Open items](https://github.com/hypeup-labs/inspan/blob/main/docs/open-items.md), [테스트 안내](https://github.com/hypeup-labs/inspan/blob/main/tests/README.md) |
