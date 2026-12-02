# 설계와 코드를 함께 연결하기

설계 변경을 적용한 뒤 파일을 등록하고, 설계 연결·관찰·테스트 결과를 기록하는 절차입니다.
적용된 ChangeSet ID, 대상 Node key, 이번 작업에서 바꾼 파일을 준비합니다.
예제에서는 제목 필수 규칙을 `src/tasks.py`, `tests/test_tasks.py`와 연결합니다.

[가이드 목차](README.md) · [English](../en/code-linking.md) · [Core 설명서](core.md) · [상세 코드 연결 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/code-linking.md)

## Artifact와 binding

파일 하나를 **Artifact**로 등록합니다. 파일이 어떤 Node를 구현하거나 검증하는지는 **binding**에 적습니다.
파일 내용 전체를 설계 JSON에 복사하는 것은 아닙니다.

```mermaid
flowchart TD
    Source["Artifact: src/tasks.py"] -->|"implements: 구현"| Spec["Node: 빈 제목 저장 거부"]
    Test["Artifact: tests/test_tasks.py"] -->|"verifies: 검증"| Spec
    Source -->|파일 바이트와 설계 기준 기록| Observe["관찰 기록"]
    Test -->|AI가 실행 후 결과 기록| Run["test-run"]
```

경로는 설명용 예시입니다. binding에는 `nodeId`, `relation`, `status`를 적습니다.
`implements`·`verifies` 외에 `follows`(따름), `deviates`(예외), `consumes`(사용)도 있습니다.
`suggested`는 제안 상태, `confirmed`는 확정 상태입니다.

살아 있는 L6 Node의 마지막 confirmed `verifies` binding을 제거하려면 명시적 승인이 필요합니다.
`standard`에서는 사람이 승인하고, 유효한 AI 범위 `all`에서는 AI가 이유·근거를 기록해 승인할 수 있습니다.
테스트를 옮겼다면 같은 Proposal에 대체 binding을 포함합니다.

## 연결 누락 검사 범위

| 구분 | managed 프로젝트 | 그 밖의 프로젝트 |
| --- | --- | --- |
| 설정 | `implementation.managed`가 있음 | 해당 키가 없음 |
| 시작 | lite·greenfield·loop 프리셋 | 기본 init, init의 mode 지정 |
| 파일 범위 | 설정한 roots 안 코드 전체에서 빠진 등록·연결 확인 | 등록 파일과 변경 파일을 중심으로 확인 |
| Node 범위 | 구현 레이어 Node에 확정 코드 연결, L6에는 확정 테스트 연결도 요구 | 필요한 파일부터 연결 |
| Git이 없을 때 | 폴더를 직접 훑어 등록·연결 확인 | 변경 파일 검사는 추가 입력이 필요할 수 있음 |

`scan`은 기존 앱을 조사하는 기능입니다. managed 여부는 조사 방식이 아니라 **프로젝트 설정**으로 정합니다.
기존 프로젝트도 승인된 Config 변경으로 managed를 켤 수 있습니다.

기본 구현 레이어는 L3–L6입니다. managed의 `roots`는 파일 범위, `lifecycles`는 검사할 Node 상태를 정합니다.
빌드 산출물처럼 관리할 코드가 아니면 `implementation.ignore`를 설정합니다.
Git 없이 폴더를 훑을 때는 `.gitignore`를 읽지 않으므로 이 설정을 확인해야 합니다.

코드를 고치기 전에 대상의 `standing`을 읽습니다. `estimate`는 미해결 가정이 있는 초안입니다.
그 가정에 따른 구현·연결 누락, 규칙 위반, lag는 참고 항목(`advisory`)으로 보고하며 확정 설계와 같은 구현 의무로 세지 않습니다.

가정을 구현하거나 코드에 맞춰 설계를 고치지 말고 질문을 보고한 뒤
[질문 처리 절차](scan-workflow.md)로 답합니다. 이미 review·approved인 Node는 열린 질문이 있어도
confirmed이며 일반 검사가 그대로 적용됩니다.

## 테스트 전후의 두 번의 finish

```mermaid
flowchart TD
    Design["설계 변경 적용"] -->|ChangeSet ID 전달| Code["AI가 코드와 테스트 작성"]
    Code --> Settle["검토된 설계와 알려진 연결 정리"]
    Settle -->|첫 finish 호출| First["파일 연결과 관찰"]
    First -->|연결 대상 불명확| Bind["AI가 --bind로 파일과 Node 지정"]
    Bind -->|다시 호출| First
    First -->|observed 확인| Test["AI가 실제 테스트 실행"]
    Test -->|종료 코드와 출력 전달| Second["두 번째 finish: --ran"]
    Second -->|작업 범위 확인| Result["done 또는 남은 일 안내"]
```

1. `inspan change` 출력의 ChangeSet ID와 새 Node key를 확인합니다.
2. AI가 코드·테스트를 고치고, 검토된 설계 상태와 알려진 연결을 정리합니다. 테스트 결과가 필요한 판단은 남깁니다. 첫 `inspan finish`는 연결 초안을 제출하고 파일을 관찰합니다.
3. 후보가 여럿이면 `--bind PATH=KEY`로 연결을 지정합니다. 승인이 필요한 연결은 먼저 결정해야 합니다.
4. 첫 호출이 `observed`로 끝나면 AI가 자기 셸에서 테스트를 실행합니다.
5. 두 번째 호출에 `--ran`과 실제 출력·명령을 전달합니다. Core는 실행 결과를 기록하고 인계 조건을 확인합니다.

**Core가 테스트를 실행하는 것은 아닙니다.** 실제 종료 코드와 출력이 필요합니다.
정확한 호출 예시는 [구현 작업 흐름](https://github.com/hypeup-labs/inspan/blob/main/docs/implementation-workflow.md)에 있습니다.

`--ran`·`--output` 같은 Inspan 옵션은 `--` 앞에, 실제 테스트 명령과 그 옵션은 `--` 뒤에 적습니다.
`finish`의 Inspan 옵션은 지원하는 모든 Python 버전에서 ChangeSet ID 앞뒤에 둘 수 있습니다.

설계는 맞고 코드만 고칠 때는 같은 문서의 `inspan fix` 흐름을 사용합니다.
`inspan fix --why "<버그와 원인>"`으로 첫 단계를 실행하고, 출력된 두 번째 `fix` 호출로 테스트 결과를 기록합니다.

### 관련 변경들은 한 번의 실행으로 확인합니다

한 작업에 ChangeSet이 여럿이면 첫 호출에서 함께 지정합니다.

```bash
inspan finish <chg> --include-change <related-chg>
```

관련 변경마다 `--include-change`를 반복합니다. 살아 있는 변경 Node에는 confirmed 테스트 연결이 필요합니다.
첫 호출이 전체 설계와 파일 입력을 고정합니다. 실제 테스트를 한 번 실행한 뒤 출력된 `--ran` 호출을 쓰면 하나의 실행 기록이
명시한 변경들에 연결됩니다. 영향 후보를 평가한 뒤에는 `--review CHG:KEY`를 반복해 한 호출에 기록할 수 있습니다.
후보마다 disposition과 이유는 각각 필요합니다.

Node 상태 전환은 설계 판단이며 테스트 통과 증거가 아닙니다. 검토 근거가 갖춰진 판단은 범위를 고정하기 전에 마칩니다.
이후 설계·binding·파일·범위가 바뀌면 준비와 실제 테스트를 다시 합니다. 이전 출력으로 새 입력의 결과를 증명할 수 없습니다.
실패·0개·skip 실행은 이 흐름을 완료시키지 않습니다.

### 여러 작업이 섞이면 파일 범위를 지정합니다

`change`·`apply`가 출력하는 `finish` 줄에는 `--file` 필터가 자동으로 들어가지 않습니다.
같은 체크아웃에 다른 작업의 편집이 있으면 이번 작업 파일만 지정합니다.

```bash
inspan finish <chg> --file src/tasks.py --file tests/test_tasks.py
```

관계까지 명시하려면 `--bind PATH=REL:KEY`를 씁니다. 테스트에는 `verifies`, 규칙을 따르는 파일에는 `follows`처럼 실제 관계를 정합니다.
설계가 명세한 설정·asset 파일도 명시적 연결로 등록할 수 있습니다. Markdown이나 숨김 파일은 별도 등록 판단이 필요할 수 있습니다.
실제 명령·테스트 기록 예시는 [시작하기](getting-started.md)에 있습니다.

### 관찰의 의미를 읽습니다

파일 관찰은 “이 바이트를 이 설계 기준에서 확인했다”는 기록입니다.
코드가 그대로인데 설계만 바뀌었거나 외부 커밋이 파일을 바꾼 경우에는 추가 근거를 요구할 수 있습니다.
출력된 다음 명령과 필요한 근거를 확인합니다.
테스트 중 코드나 설계가 바뀌었다면 이전 결과를 새 관찰에 그대로 붙일 수 없습니다.

## 완료 상태와 남은 작업

`finish`는 **이 작업의 범위**와 **프로젝트 전체**를 따로 보고합니다.
`done`은 이 작업의 구현 인계 조건을 충족했다는 뜻이며, 다른 작업이나 사람에게 남은 결정이 있을 수 있습니다.
테스트가 기록되지 않았다면 `testRun.status: not_recorded`를 함께 보고 미검증 범위를 알립니다.

| 결과 | 읽는 방법 |
| --- | --- |
| `scopeGate` | 이 작업에 속한 남은 일을 확인 |
| `projectGate` | 같은 검사 범주로 프로젝트 전체의 남은 일을 확인 |
| `blockedOn` | 작업이 멈춘 이유와 다음에 처리할 것 |
| `humanItems` | 이 작업에서 사람에게 남아 있는 항목 수 |
| `open-items` → `activity` | AI 활동 알림을 제외한 프로젝트의 처리할 일 |
| `open-items` → `notifications` | 주의 기록과 일반 기록으로 나눈 읽지 않은 감사 알림 |
| `open-items --fail-on loop` | 프로젝트 단위의 코드·구현·연결·테스트·외부 편집·설계 지연·생성 문서 범주 검사 |
| `open-items --fail-on merge` | 위 범주에 질문·충돌·사후 검토·규칙·기한을 넘긴 draft를 더한 머지 검사 |

```bash
inspan open-items --summary
inspan open-items --fail-on loop
inspan open-items --fail-on merge
```

루프 범주는 `code,implementation,coverage,tests,edits,lag,docs`이며 머지 게이트는 `questions,conflicts,deferred,rules,drafts`를 더합니다.

drafts는 기한 초과나 유효하지 않은 정리 상태만 실패로 셉니다. 새 초안과 유효한 보류도 목록에는 나오지만 실패시키지는 않습니다.
`finish`는 draft 작업을 안내하면서도 Node를 승격하거나 이 작업의 구현 게이트를 실패시키지 않을 수 있습니다.
이 작업은 [draft 정리 절차](scan-workflow.md)로 처리합니다.

테스트 실행 기록이 없으면 테스트를 확인하지 않은 상태일 수 있으며 통과했다는 뜻은 아닙니다.
확인하지 못한 범주가 있으면 게이트는 `draft`일 수 있습니다. **종료 코드 0만으로 모든 범주를 검사했다고 판단하지 않습니다.**

lite에서 implementation-check 발견이 경고여도 open-items에는 남은 일로 잡힐 수 있습니다.
자세한 범주와 담당은 [Open items 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/open-items.md)에 있습니다.

## 연결 근거와 승인

- **`authored`**: AI가 이 변경의 Node를 위해 직접 쓰거나 고친 파일이라는 주장입니다.
- **`inferred`**: 기존 파일을 읽고 추정한 연결입니다. 확정하려는 binding은 suggested로 낮춰집니다.
- **승인 정책**: 이 연결 변경을 추가 검토 없이 적용할 수 있는지 따로 계산합니다.

Core는 authored 파일의 존재와 연결 범위를 검사합니다. 누가 실제로 썼는지나 내용이 의미적으로 맞는지는 증명하지 않습니다.
같은 Proposal 또는 `forChangeSet`이 가리키는 유효한 ChangeSet의 Node 범위가 근거가 됩니다.

Balanced에서는 범위 안 draft Node에 확정 연결을 더하는 등 제한된 authored 작업을 승인 없이 허용합니다.
기존 연결·단위 변경, 내용 상태, 위험, 작업별 승인 조건에 따라 다시 승인이 필요할 수 있습니다.

Artifact의 경로·단위 변경과 binding만 바꾸는 변경은 정책이 보는 Node 범위도 다릅니다.
[컴파일 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/proposal-compiler.md)과 [승인 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md)을 기준으로 판단하세요.

연결 초안은 후보가 명확할 때만 자동으로 채웁니다. 빈 binding이나 `candidates`가 남으면 AI가 실제 파일을 읽고 정합니다.
여러 작업의 파일이 섞여 있으면 `implementation-check --file`로 자신의 파일만 좁힙니다.

## 발견 항목과 다음 작업

| 표시 | 뜻 | 다음 작업 |
| --- | --- | --- |
| `unmanaged_file` | 범위 안 코드 파일이 미등록 | 파일을 읽고 대상 Node를 정한 뒤 연결 Proposal이나 `finish --bind`로 등록 |
| `unbound_file` | 등록했지만 Node 연결이 없음 | Artifact를 읽고 근거가 있는 binding 추가 |
| `node_without_code` | Node에 필요한 확정 코드 연결이 없음 | 구현 파일을 찾아 `implements`·`follows` 제안; 필요한 동작 자체가 없으면 구현 |
| `spec_without_test_code` | L6 Node에 확정 테스트 연결이 없음 | 테스트를 찾거나 작성해 `verifies`를 연결한 뒤 실행·기록 |
| `missing` | 등록한 파일을 찾지 못함 | 이동이면 Artifact 경로 수정, 삭제면 등록 삭제 |
| 낡은 관찰·검토 | 설계나 파일이 기록 기준에서 바뀜 | 파일과 설계의 변경을 비교한 뒤 근거와 함께 새 관찰이나 영향 검토 기록 |

Node의 coverage가 채워져도 연결된 파일이 삭제됐을 수 있습니다. 파일의 `missing`은 별도 `code` 범주가 확인합니다.
Git이 없으면 managed 검사는 파일 목록을 볼 수 있지만 Git 변경 이력을 대신 만들지는 않습니다.

Claude Code의 편집 hook은 누락을 알리는 읽기 전용 보조 장치입니다. 직접 등록·적용하지 않습니다.
Bash로 바꾼 파일(`sed -i`, 복사, 생성기)도 알립니다. 읽기 전용 명령은 건너뛰고, Git status에서 방금(15초 안) 바뀐 Inspan 앱 안 파일만 봅니다.
지운 파일은 명령이 그 파일이나 폴더를 직접 들 때만 알립니다. 앞서 지운 파일을 뒤의 다른 명령 탓으로 돌리지 않기 위해서입니다.
다른 호스트에서도 명령과 게이트로 확인할 수 있습니다.

### 설계 지연

코드가 Node에 적힌 식별자(상태 이름, 컬럼, 상수)를 버렸는데 Node가 그대로면,
파일 관찰과 binding이 모두 current여도 open-items `lag`에 남고 루프 게이트가 실패합니다. 편집 hook도 그 편집 직후
`This edit removed X from live code; KEY still states it` 줄로 알립니다. 설계의 의미가 바뀌었는지 먼저 판단합니다. 설계 측에서 처리하는 Proposal은 다음과 같습니다.

| 상황 | Proposal |
| --- | --- |
| 설계가 바뀌었다 | Node를 고친다(`update_node`) |
| 설계는 그대로이고 코드 이름만 바뀌었다 | 용어마다 `content.x-notInCode` `{term, why}`를 더한다. why는 무엇이 여전히 맞는지와 코드가 그 이름을 쓰지 않는 이유 |

코드를 잘못 고쳐 사라진 이름이라면 올바른 live 코드로 복원해 지연을 해소하고 동작을 검증할 수도 있습니다.

이름을 바꿨다면 `now`에 현재 이름도 적습니다. 예를 들어
`{"term":"TITLE_REQUIRED","why":"공통 제목 검사로 검증을 옮김","now":"require_title"}`입니다.
이후 `require_title`도 live 코드에서 사라지면 `now_missing`으로 보고합니다.

테스트·문서·migration·주석은 live 구현으로 세지 않으며, 살펴본 코드에 한 번도 없었던 이름은 이 제거 검사에 잡히지 않습니다.
Artifact를 지워도 과거에 등록한 폴더의 검사 범위는 사라지지 않습니다. Git·worktree·등록 폴더가 없으면 `off`,
얕은 이력이나 읽기 실패는 `not_checked`로 게이트를 `draft`로 만들 수 있으므로 CI에서 필요한 Git 이력을 확보합니다.

이관 모드에서는 레거시 루트에서만 발견된 용어를 해당 Node가 migrated가 될 때까지 `migration`에 모읍니다.
이관이 끝난 Node의 사라진 용어와 대체 이름 누락은 다시 일반 `lag`로 검사합니다.
이관 작업은 [cutover 절차](scan-workflow.md)에서 확인합니다.

`fix --why`, 관찰 기록의 `--reason`·`--ai`, 테스트 실행은 지연을 지우지 않습니다. 기준과 예외는
[설계 지연](https://github.com/hypeup-labs/inspan/blob/main/docs/open-items.md#설계-지연lag)과 [x-notInCode](https://github.com/hypeup-labs/inspan/blob/main/docs/content-schemas.md#코드에-없는-용어-x-notincode)에 있습니다.

### 생성 문서

표지(`inspan:generated view=…`)를 단 Artifact의 파일은 View 렌더링이고
`inspan render --doc PATH`만 씁니다. 모델이 바뀌었는데 다시 쓰지 않았거나(`stale`) 손으로 고쳤으면(`edited`) open-items `docs`에 남고
루프·머지 게이트가 실패합니다.

손편집은 그 결정을 Node Proposal로 옮긴 뒤 다시 씁니다. 편집 hook은 손편집 직후 한 줄로 알리고, Core가 쓴 바이트에는 알리지 않습니다.

상태별 처리와 재생성은 [생성 문서 가이드](generated-docs.md), 정확한 기준은 [View 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md#생성-문서)에 있습니다.

## 참고 파일

| 책임 | 파일·주요 API | 연결되는 곳 |
| --- | --- | --- |
| 파일·binding 규칙 | [core/artifact_model.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/artifact_model.py) | [Artifact 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/artifacts.md), Compiler |
| authored 범위 검사 | [core/proposal_compiler.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/proposal_compiler.py) `check_authored` | Apply의 재검사·승인 정책 |
| 관찰과 최신성 | [core/artifact_observation.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/artifact_observation.py) | drift, 영향 검토, 테스트 기록 |
| 구현·coverage 확인 | [code/implementation_check.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/implementation_check.py) `implementation_check`, `node_coverage` | 연결 초안과 open-items |
| 마무리 명령 | [cli/finish.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/finish.py), [cli/fix.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/fix.py) `run` | 관찰, 테스트, 영향 검토, 작업 범위 검사 |
| 테스트 기록 | [code/test_runs.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/test_runs.py) | 세션이 보고한 명령·출력·관찰 기준 |
| 남은 일과 범위 | [report/open_items.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/open_items.py), [report/scope_gate.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/scope_gate.py) | CLI·GUI·CI |
| 편집 알림 | [ai/claude_hook.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/ai/claude_hook.py) | host AI와 위임 결과 안내, 설계 지연 줄 |
| 생성 문서 | [report/generated_docs.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/generated_docs.py) `doc_state`, `write_generated_docs` | `render --doc`, open-items `docs`, finish 범위 게이트, hook |
| 설계 지연 | [code/design_lag.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/design_lag.py) `vanished`, `edit_vanished`, [core/not_in_code.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/not_in_code.py) | open-items `lag`, finish·fix 범위 게이트, hook, GUI 배지 |

여러 AI에게 나누어 맡긴 작업의 보고 항목과 통합 절차는 [작업 위임](delegation.md)에 있습니다.

세부 옵션·오류·예외는 [코드 연결](https://github.com/hypeup-labs/inspan/blob/main/docs/code-linking.md), [구현 작업 흐름](https://github.com/hypeup-labs/inspan/blob/main/docs/implementation-workflow.md),
[Git 연결](https://github.com/hypeup-labs/inspan/blob/main/docs/git-integration.md)에 있습니다.
