# 설치부터 첫 변경까지

빈 앱 폴더를 만들고, 설계 변경 하나를 적용한 뒤 구현과 테스트 결과를 기록하는 예제입니다.
Python 3.10 이상과 앱 파일을 읽고 수정할 수 있는 AI 세션이 필요합니다. Inspan은 [PyPI](https://pypi.org/project/inspan/)에서 설치합니다.
이미 코드가 있는 앱은 [기존 코드에서 시작하기](existing-code.md)를 따릅니다.

[목차](README.md) · [English](../en/getting-started.md) · [Core 이해하기](core.md)

## 설치와 앱 폴더

Inspan은 Python 환경에 설치합니다. 사용하는 앱 폴더에는 그 앱의 `.inspan/` 설계 저장소가 생깁니다.
아래 macOS/Linux 예제는 `my-app`을 만들 상위 폴더에서 시작합니다.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install inspan
inspan --version

mkdir my-app
inspan init my-app --name "My App" --preset lite --adapter codex
cd my-app
inspan validate
inspan context --summary
```

Windows PowerShell에서는 처음 두 줄을 `py -m venv .venv`와 `.venv\Scripts\Activate.ps1`로 바꿉니다.
다른 설치 방식과 패키지 관리는 [설치·업데이트·제거](#설치업데이트제거)에서 확인합니다.

`init`은 앱 언어나 프레임워크를 고르지 않고, Git 저장소도 만들지 않습니다.
이미 `.inspan/`이 있으면 덮어쓰지 않습니다. 앱 디렉터리는 먼저 준비해야 합니다.
앱 폴더 밖에서 명령을 실행할 때는 `--project PATH`로 대상 앱을 지정합니다.

## 예제에서 사용하는 설정

아래 명령은 `lite`를 사용합니다. 다른 초기 정책을 선택하려면 [사용 흐름](workflows.md)의 프리셋 비교를 확인합니다.

| 설정 | 기본값 | 작업에 주는 의미 |
| --- | --- | --- |
| 승인 모드 | L0 strict, L1–L6 balanced | 제한된 초안 추가·수정은 자동 적용할 수 있고, 승인 조건에 걸리면 멈춤 |
| 구현 발견 | `implementation.findings: warn` | 구현 검사에서 경고로 표시하더라도 남은 일에서 사라지는 것은 아님 |
| 관리 범위 | `implementation.managed.roots: ["."]` | 관리할 코드의 등록과 Node 연결을 검사 |
| Git 제외 목록 | 잠금·캐시·임시 경로 | 빠진 항목을 `.gitignore`에 추가 |

프로젝트 전체의 기존 코드를 처음부터 모두 연결할 준비가 안 됐다면 기본 init으로 시작하고
[기존 코드에서 시작하기](existing-code.md)와 [단계별 입력](https://github.com/hypeup-labs/inspan/blob/main/docs/intake.md)을 이용할 수 있습니다.
managed는 프리셋 이름이 아니라 설정의 존재로 결정합니다. 기존 프로젝트에 켤 때는 Config Proposal과 현재 정책의 승인이 필요합니다.

## 설계 문맥과 Proposal 입력

```bash
inspan adapter status codex
inspan agent show modeling --brief
inspan context --task "할 일을 저장할 때 제목을 필수로 만들기"
inspan types
inspan schema proposal --example
```

앞의 초기화 명령은 `AGENTS.md`에 Codex 지침을 연결합니다. Claude Code는 `--adapter claude`,
둘 다 사용하면 `--adapter both`를 선택합니다. `both`는 `AGENTS.md`에 공통 Inspan 지침을 두고
`CLAUDE.md`에서 가져옵니다. 기존 사용자 지침은 보존합니다.

`--adapter`를 생략하면 AI 지침을 연결하지 않습니다. 이미 초기화한 프로젝트는 `init`을 반복하지 않고
`inspan adapter install codex` 또는 `inspan adapter install claude`로 연결합니다.
Claude hook은 `inspan adapter install claude --hook`으로 따로 설치합니다. 문맥 안내와 함께 AI가 자기 변경을 승인하거나
`.inspan/`을 직접 쓰지 못하게 하는 가드도 설치됩니다. Claude Code가 그런 호출을 거부하고, 대화에서 준 승인을 AI가 기록하려 할 때는 먼저 묻습니다.
연결 후 앱 루트에서 호스트 세션을 시작하거나 지침을 다시 읽힙니다.

초기화 뒤 adapter 설치가 실패하면 명령은 오류를 알리고, 만든 저장소와 이미 연결한 adapter는 남겨 둡니다.
안내된 파일 충돌이나 쓰기 실패를 해결한 뒤 오류에 담긴 adapter 복구 명령(`install`, import 정리는 `upgrade`)을 따릅니다.
연결을 고치려고 저장소를 지우거나 `init`을 반복하지 않습니다.
다른 호스트의 연결 방법은 [AI adapter 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/ai-adapters.md)에 있습니다.
역할 문서를 읽는 것 자체가 설계 적용이나 승인을 허가하지는 않습니다.
새 작업을 시작할 때는 관련 정책 본문을 읽고, 같은 작업의 이후 상태 확인에 `--summary`를 사용합니다.

문맥 출력에서 Node의 상태도 읽습니다. `estimate`는 아직 답하지 않은 가정이 있는 초안입니다.
AI는 그 가정을 구현 규칙으로 삼지 않고 질문을 보고합니다. 해결 절차는 [질문에 답하기](scan-workflow.md)에 있습니다.

AI에게는 다음처럼 목적과 확인할 동작을 전달합니다.

> 할 일을 저장할 때 제목이 비어 있으면 거부하도록 설계를 정리해 줘.
> 현재 설계와 규칙을 먼저 읽고, 필요한 Node와 관계를 Proposal로 작성해 줘.
> 적용 후에는 화면과 API의 동작, 빈 제목 테스트까지 연결해 줘.

AI는 Node 유형의 content 모양을 확인하고 제안을 `design/title-required.proposal.json` 같은 작업 파일에 씁니다.
L2와 L6에는 인수 조건 등 필수 내용이 있으므로 빈 객체로 채우지 않습니다.
명령이 출력한 Proposal 예시는 작성 형식을 설명하며, 사용자의 요구사항을 대신 결정하지 않습니다.

## 검증과 적용

다음 명령은 AI가 실제 제안 파일을 준비한 뒤 실행합니다.

```bash
inspan validate-proposal design/title-required.proposal.json
inspan change design/title-required.proposal.json
```

| 종료 코드 | 의미 | 이어서 할 일 |
| --- | --- | --- |
| 0 | 적용 완료 | 출력된 ChangeSet ID와 다음 명령 확인 |
| 4 | 승인 대기 | 출력된 결정 경로를 따름: 사람의 터미널·GUI 또는 권한이 있는 AI의 이유·근거 기록 |
| 1 | Proposal 오류 | 오류의 필드·참조·내용을 수정 |
| 2 | compile·prepare·apply 또는 작업 파일 오류 | 구체적인 오류 코드와 재개 안내 확인 |
| 5 | 적용은 됐지만 관찰 일부 실패 | 적용을 반복하지 말고 실패한 관찰을 확인 |
| 75 | 다른 Inspan 작업이 프로젝트를 쓰는 중(`STORE_BUSY`), 적용된 것 없음 | 같은 명령을 다시 실행 |
| 64 | 사용법 오류: 모르는 옵션이나 빠진 인자 | 출력된 usage와 `hint:` 줄 확인 |

기본 person 결정 모드에서 AI는 사람의 승인을 대신 만들지 않습니다. 요청 해시가 바뀌면 다시 검토해야 합니다.
거부 기록이 있는 제안은 새 이름으로 준비합니다. `--replace`로 거부를 덮어쓰지 않습니다.

코드가 이미 설계와 맞는 경우에만 `change`의 `--observe`를 사용합니다.
아직 코드를 고쳐야 한다면 적용 뒤 구현하고 관찰합니다. 변경되지 않은 파일의 재관찰에는 근거가 필요할 수 있습니다.

## 구현과 테스트 결과

AI가 실제 앱 코드와 테스트를 고친 뒤 첫 `finish`를 실행합니다. `<chg>`는 적용 출력의 실제 ID입니다.

```bash
inspan finish <chg>
```

연결 대상을 정할 수 없으면 `needs_binding`과 다음 명령을 제공합니다.
`--bind PATH=KEY`로 실제 파일과 Node를 정하고, 다른 작업이 섞여 있으면 `--file PATH`로 범위를 제한합니다.
첫 호출이 `observed`가 된 뒤 앱의 실제 테스트를 실행하고 결과를 기록합니다.

아래는 Python unittest를 쓰는 앱의 예시입니다. 해당 명령과 경로는 앱의 테스트 도구에 맞게 바꿉니다.
`--ran`에는 바로 앞 테스트의 실제 종료 코드를 전달합니다.

```bash
python -m unittest discover -s tests > design/test.out 2>&1
inspan finish <chg> --ran $? --output design/test.out -- python -m unittest discover -s tests
inspan open-items --summary
inspan open-items --fail-on loop
```

PowerShell에서는 `$?` 대신 `$LASTEXITCODE`로 프로세스 종료 코드를 전달합니다.
테스트 중 파일을 고쳤다면 새 파일 기준으로 관찰하고 다시 테스트합니다.
생성 문서가 낡았으면 [문서 재생성](generated-docs.md), 설계 용어가 코드에서 사라졌으면 [설계 지연](code-linking.md)을 처리합니다.

생성 Proposal을 적용하면 사람이 요청을 승인했더라도 새 Node는 `draft`입니다.
`finish`는 구현 인계 조건을 검사하며 Node를 승격하지 않습니다. `drafts` 출력을 읽고 내용 검토가 끝난 Node는
[draft 정리 절차](scan-workflow.md)로 처리합니다.

## 이어서 작업하기와 오류 확인

```bash
inspan context --summary
inspan open-items --summary
inspan log
```

이 명령들은 다음 세션에서 읽을 현재 설계, 미해결 작업, 적용 이력을 보여 줍니다.
`finish`의 `done`, `scopeGate`, `projectGate`, 미실행 테스트를 함께 보고 다음 작업을 정합니다.
사람이 화면으로 살펴보려면 [GUI 가이드](gui.md)를 읽으세요.

| 문제 | 먼저 확인할 것 |
| --- | --- |
| `inspan` 명령을 찾지 못함 | 설치한 가상환경 활성화; pipx라면 `pipx ensurepath` 실행 후 새 터미널 열기 |
| 다른 앱의 설계가 보임 | 현재 디렉터리와 `--project` |
| `STORE_BUSY` | 다른 쓰기 작업 종료 후 재시도 |
| 미완료 transaction | 오류가 안내하는 recover 절차; 저널을 지우지 않음 |
| 승인 뒤 적용 거부 | 요청 해시·모델 변경·거부 기록 |
| 완료 게이트 실패 | 실패 범주의 다음 명령; 경고 숨기기로 완료 처리하지 않음 |

전체 옵션은 [CLI 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md), 승인과 복구 원리는 [Core 가이드](core.md)에 있습니다.

## 설치·업데이트·제거

Python 3.10 이상으로 PyPI에서 설치하면 `jsonschema`와 `rfc3339-validator`도 함께 설치됩니다.
앱의 의존성과 분리해 여러 프로젝트에서 쓸 환경을 만들려면 macOS/Linux에서 다음과 같이 실행합니다.

```bash
python3 -m venv ~/.venvs/inspan
source ~/.venvs/inspan/bin/activate
python -m pip install inspan
inspan --version
```

Windows PowerShell에서는 다음과 같이 실행합니다.

```powershell
py -m venv "$env:USERPROFILE\.venvs\inspan"
& "$env:USERPROFILE\.venvs\inspan\Scripts\Activate.ps1"
python -m pip install inspan
inspan --version
```

새 터미널을 열 때마다 해당 가상환경을 활성화한 뒤 `inspan`을 사용합니다.
다른 방법으로 [pipx를 설치](https://pipx.pypa.io/stable/)한 뒤 `pipx install inspan`을 사용할 수 있습니다.
pipx는 별도 환경을 만들고 PATH에서 명령을 실행할 수 있게 합니다. 명령을 찾지 못하면 `pipx ensurepath`를 실행하고 새 터미널을 엽니다.

Inspan 자체를 개발하려면 사용할 가상환경을 활성화하고 `python -m pip install -e /path/to/inspan`으로 소스를 설치합니다.
내려받은 wheel을 설치할 때는 실제 파일 경로를 지정합니다. 예를 들면 다음과 같습니다.

```bash
python -m pip install /path/to/inspan-1.0.1-py3-none-any.whl
inspan --version
inspan agent show modeling --brief
```

wheel에는 스키마·AI 지침·어댑터 규칙·계약 문서가 포함되므로 소스 저장소 밖에서도 설치한 명령을 사용할 수 있습니다.
각 앱의 설계 저장소는 별도로 `inspan init`으로 초기화합니다.

업데이트 전에 중단된 apply를 마치거나 `inspan recover`로 복구합니다.
Inspan을 설치한 환경에서 설치 방식에 맞는 명령을 실행합니다.

```bash
python -m pip install --upgrade inspan
# pipx로 설치한 경우:
pipx upgrade inspan
```

pip 명령은 Inspan의 가상환경을 활성화한 상태에서 실행합니다. 소스로 설치했다면 체크아웃을 갱신한 뒤
그 환경에서 `python -m pip install -e /path/to/inspan`을 다시 실행합니다. wheel 설치라면 새 wheel의 실제 경로를 지정해 설치합니다.

업데이트는 각 앱의 `.inspan/`에 있는 설정·모델·이력·복구 저널을 보존합니다. 업데이트 후 각 프로젝트를 확인합니다.

```bash
inspan --project /path/to/app validate
inspan --project /path/to/app repair --check
```

대기 중인 요청은 업데이트한 빌드에서 다시 준비하고 승인합니다. 다른 빌드가 만든 요청은
`PRECONDITION_CONFLICT`로 거부될 수 있습니다.

저장 레코드는 `schemaVersion: "0.0.1"`을 사용하며,
패키지 업데이트가 레코드를 이관하지는 않습니다. 같은 프로젝트에 쓰는 모든 설치본은 그 프로젝트가 사용하는
스캔 추정·골격·draft 보류·이관 감사 등의 필드를 지원해야 합니다. 패키지 버전 번호가 같다는 것만으로 호환성을 보장하지 않습니다.

[데이터 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/contracts.md#식별자-및-버전)과
[스캔 호환성](https://github.com/hypeup-labs/inspan/blob/main/docs/scan-workflow.md#6-저장호환성구현-경계)을 참고합니다.

프로그램을 제거하려면 설치 환경에서 `python -m pip uninstall inspan` 또는 `pipx uninstall inspan`을 실행합니다.
각 앱의 `.inspan/` 디렉터리와 `.inspan.lock`은 남습니다. 프로그램 제거로 설계 이력이 지워지지는 않습니다.
