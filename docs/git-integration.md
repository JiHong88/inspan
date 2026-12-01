# Git 연동 — 실행 계약

JSON 모델·승인·복구 계약 위에서 완료된 ChangeSet과 이미 있는 로컬 커밋을 연결한다.

## 목적과 범위

완료된 설계 변경과 Git 커밋을 연결하여 변경 이유·의존 영향·코드 이력을 함께 조회한다.
브랜치는 커밋의 영구 식별자로 사용하지 않으며 연결 기록에 남기지 않는다.

Git 상태 조회, 기존 커밋과 완료 ChangeSet의 별도 연결 기록, 연결 근거 조회·재검사를 제공한다.
승인·Apply·저널과 별개로, 사용자가 커밋을 만든 뒤 연결한다. 커밋을 자동으로 만들지 않는다.

ChangeSet의 선택 필드 `gitCommits`(문자열 목록)는 History가 표시만 하며 Git에서 검증된 연결이 아니다.
연결은 아래 별도 기록에 둔다.

## Core API와 CLI

| Core API (`git_integration`) | CLI | 책임 |
| --- | --- | --- |
| `get_git_status(project)` | `inspan git status` | 저장소 루트, HEAD, 현재 브랜치 또는 detached 상태, 작업 디렉터리 상태 조회 |
| `record_git_link(project, change_set_id, commit='HEAD', *, actor)` | `inspan git record <ChangeSet> --commit <ref> --actor <name>` | 쓰기 잠금 안에서 완료 이력·커밋을 조회하고 고정된 커밋 ID와 연결 근거로 기록 하나를 원자적으로 추가 |
| `get_git_links(project, change_set_id)` | `inspan git links <ChangeSet>` | 저장된 연결과 현재 확인 가능한 근거를 구분해 조회 |
| `get_node_git_links(project, node_id)` | `inspan git links --node <Node>` | Node를 편집하거나 영향으로 기록한 완료 ChangeSet과 그 연결 요약을 역조회 |
| `summarize_git_links(links)` | `inspan trace <ChangeSet> --git` | 기존 trace JSON에 `gitLinks` 요약(record ID, commit, actor, recordedAt, current)을 덧붙임 |

`trace` 기본 출력에는 Git 정보가 없고, Git 정보는 명시적 조회 경로(`trace --git`, `git links`)로만 낸다.
`trace --git`은 완료 ChangeSet에만 적용되며 미완료 ChangeSet은 `HISTORY_UNAVAILABLE`이다.
`git links --node`의 `changeSets[].matches`는 History의 역할 목록(직접 편집·영향·승인 범위)이다.
한 ChangeSet의 `git-links/` 기록이 손상(`INVALID_GIT_LINK`)됐으면 그 항목에만
`error: {code, message}`를 붙이고 `links: []`로 두며 다른 ChangeSet의 기록은 그대로 반환한다.
`inspan render <view>`는 Node를 직접 편집한 완료 ChangeSet의 연결 커밋을 Node 상세에 표시한다
([View 문서 출력](view-renderer.md)). 어느 소비처도 연결을 구현 증명으로 바꾸지 않는다.
Git 명령이 없는 환경이나 Git을 사용하지 않는 프로젝트에서도 Git 연동 밖의 Core 기능은 동작한다.
로컬 Git 실행 파일만 사용하며 네트워크·호스팅 서비스는 요구하지 않는다.

실행용 `.inspan.lock`은 `.gitignore` 또는 로컬 `.git/info/exclude`로 Git 추적에서
제외한다. Windows의 필수 바이트 잠금 중 Git이 해당 파일을 읽으려 하면 권한 오류나
dirty 상태가 발생할 수 있다. 이미 추적 중이면 Core 작업을 끝낸 뒤 파일은 유지하면서
추적을 해제한다. Core는 잠금을 삭제하거나 Git index를 수정하지 않는다. ignore 설정은 프리셋 init(`--preset greenfield|lite`)만
앱의 `.gitignore`에 표준 제외 줄을 덧붙이고(빠진 줄만), 다른 명령은 바꾸지 않는다([초기화](cli.md#사용자-프로젝트와-초기화)).
`git status`의 `lockTracked`는 `ls-files`로 확인한 index 추적 여부다.

## 기존 Core와의 연결

- `HistoryQuery.committed_snapshot()`은 완료된 ChangeSet과 transaction ID를 저널과 대조한 뒤
  반환한다. 이를 연결의 기준으로 삼고, Git 연결 코드가 별도의 완료 판정을 만들지 않는다.
- `project_access()`는 재진입 가능한 잠금과 미완료 Apply·영구 삭제의 접근 차단을 제공한다.
  Git 상태 조회·연결 기록·조회도 이 경계를 따른다. 기록은 한 번의 잠금 안에서 근거를 한 번 읽고 원자적으로 게시한다.
  Artifact의 Node 문맥은 복제하지 않는다.
- Config의 `project`에는 이름만 있으며 영구 프로젝트 ID가 없다. 프로젝트 이름을 식별자로
  쓰거나 Config를 마이그레이션하지 않는다. 완료 transaction ID와 Git 루트
  기준 프로젝트 경로를 함께 검사하고, 이를 전역 저장소 식별자로 과장하지 않는다.
- 영구 삭제는 ChangeSet과 저널을 검증된 소거본으로 바꾼다. 소거 뒤 기록하는 연결은 이력 근거를 `history_erased`로 남긴다.
  이미 기록한 연결은 최소 식별자를 보존하되,
  소거된 이력의 Git 본문을 자동 읽어 되살리거나 현재 설계와 일치한다고 표시하지 않는다.
- CLI는 위 API만 호출하며 기본 `trace`·`log` 결과, 승인 상태, 모델 revision을 바꾸지 않는다.
  원래 ChangeSet·승인·검증·저널·Git index·HEAD·앱 파일은 바이트 그대로 보존된다.

## 저장과 연결 의미

- `.inspan/git-links/<ChangeSet ID>/gl_<uuid>.json`에 별도 추가 기록을 저장한다.
- 완료 ChangeSet ID, 검증한 transaction ID, 고정된 전체 commit ID와 object format, Git 루트 기준 프로젝트 경로,
  기록 주체·시각, 요청 해시를 보관한다.
  [Git link Schema](../schemas/v0.0.1/git-link.schema.json)의 `request`·`record` 계약을 따른다.
- Node 본문, 코드, 커밋 메시지, 원격 인증 정보는 복제하지 않는다. 절대 로컬 경로를 영구 저장소 식별자로 사용하지 않는다.
- 하나의 ChangeSet에 여러 커밋을 연결하거나 하나의 커밋을 여러 ChangeSet과 연결할 수 있다. 같은 연결 재시도는 중복 기록을 만들지 않는다.
- `HEAD`나 브랜치 이름은 기록 시 전체 commit ID로 해석해 저장한다.
- 연결 파일은 대상 커밋 이후에 생성될 수 있다. 연결 파일 자신이 대상 커밋에 포함되어야 한다는 순환 조건을 만들지 않는다.
- ChangeSet의 `gitCommits` 문자열 목록은 그대로 보존하되 이 API가 검증한 기록과 구분한다. 그 목록을 검증된 연결로 자동 승격하지 않는다.

### 요청·결과와 충돌

- `basis`는 완료 transaction ID다.
- `repository`는 Git 루트 기준 저장소 경로 `projectPath`와 `objectFormat`이다.
  저장된 연결의 조회는 상대 경로와 transaction 근거를 사용한다.
- `commitOid`는 전체 SHA-1 또는 SHA-256 ID다. `actor`는 호출자가 제공한 이름이며 인증·승인 증명이 아니다.
- `history`는 완료 저널에 저장된 **ChangeSet 이력 파일 한 개**의 비교 결과다. 현재 Node나 앱 파일 전체를 검사하지 않는다.
- `expectedPreviousRecordId`는 기록할 때의 최신 기록을 가리킨다. 기록은 `recordedAt`(마이크로초 UTC), 같으면 기록 ID 순서로 읽는다.
  두 브랜치가 같은 기록 뒤에 각각 연결을 더한 뒤 병합해도 이 순서로 읽히고, 다음 기록은 가장 늦은 기록 뒤에 붙는다.
- `record`는 원본 요청과 그 해시, 기록 ID·시각을 저장한다.
- `record_git_link`는 `recorded` 또는 `already_recorded`와 원래 `record`를 반환한다.
  같은 transaction·commit·format·projectPath 조합은 기존 기록을 돌려준다.
  새 주체나 최신 근거로 원래 기록을 덮어쓰지 않는다. 최신성은 `git links`의 `current`에서 확인한다.
- 존재하지 않거나 모호한 ref, 커밋이 아닌 객체는 `INVALID_COMMIT`, 스키마에 맞지 않는 기록과 빈 `actor`는 `INVALID_GIT_LINK`다.
  기존 `HISTORY_*`, `STORE_BUSY`, `RECOVERY_REQUIRED` 경계도 유지한다.

`git status`는 `available` 또는 `not_available`을 반환하며 Git 오류로 예외를 던지지 않는다.
`not_available`의 `error.code`는 다음과 같다.

| code | 의미 | 조치 |
| --- | --- | --- |
| `GIT_UNAVAILABLE` | Git 실행 파일이 없음 | Git 설치 |
| `NOT_GIT_WORKTREE` | 프로젝트 디렉터리와 상위 디렉터리에 접근 가능한 저장소가 없음 | Git 없이 사용하거나 `git init` |
| `GIT_UNSAFE_REPOSITORY` | 저장소 소유자가 현재 사용자와 다름 | `git config --global --add safe.directory <저장소>` 또는 소유권 수정 |
| `GIT_TIMEOUT` | Git 명령 하나가 30초를 넘김 | 대형 작업 디렉터리 정리 후 재시도 |
| `INVALID_COMMIT` | HEAD를 하나의 커밋으로 해석할 수 없음(예: `refs/heads/HEAD`처럼 HEAD와 모호한 ref) | 모호한 ref 제거 |
| `GIT_UNSUPPORTED` | sha1/sha256 외 object format | 지원 범위 밖 |
| `GIT_READ_FAILED` | 허용된 읽기 명령의 실패 또는 해석 불가 출력 | 저장소 상태 확인 |

`available` 결과의 `repositoryRootIsAncestor`는 Git 루트가 프로젝트의 **부모 디렉터리보다 위**에 있을 때
true다(`projectPath`가 `.inspan`처럼 루트 바로 아래면 false). `lockTracked`는 `<프로젝트>.lock`이
index에 있는지이며, 프로젝트 디렉터리 자체가 저장소 루트(`projectPath` = `.`)이면 잠금 파일이 작업 트리
밖이므로 조회 없이 false다.
저장소 탐색은 Git 기본 규칙으로 프로젝트 디렉터리와 상위 디렉터리를 같은 파일시스템 안에서 올라가며
상한을 두지 않으므로, 홈 디렉터리 dotfiles 저장소처럼 의도하지 않은 상위 저장소는 이 값으로 확인한다.
비 UTF-8 브랜치 이름 바이트는 파일명과 같은 `\udcXX` escape로 보존하고 status는 `available`이다.
작업 디렉터리 조회는 `git status --porcelain`이고 사용자의 Git 설정(전역 `core.excludesFile`, 저장소의 clean/process 필터 등)을
그대로 따르므로 사용자의 `git status`와 같은 목록이다. 서브모듈 안은 보지 않는다(`submodules: not_inspected`).
POSIX의 UTF-8로 해석되지 않는 파일명 바이트는 JSON의 `\udcXX` escape로 보존한다.
표시용 문자열을 손실 변환하지 않으며 Python 호출자는 `os.fsencode()`로 원래 바이트를 복원할 수 있다.
HEAD는 branch/detached/unborn을 구분하고, 전체 작업 디렉터리의 변경 경로를 제공한다.
submodule 내부는 검사하지 않았다고 표시한다. `git links`는 원래 `record`와 현재 `basis`·`commit`·`history`
결과를 구분한다. Git이 없어도 기록 조회는 가능하며 `implementation`은 항상 `not_checked`다.

## 무엇을 검증하는가

기록하려면 Core가 완료 저널과 ChangeSet의 일치를 확인하고, 선택한 로컬 Git 저장소에서
대상 객체가 실제 커밋인지 확인해야 한다. 기록한 근거는 덮어쓰거나 자동 재해석하지 않는다.

**연결의 존재, 커밋에 포함된 설계 데이터의 일치, 구현의 정확성은 별도 결과다.**
연결은 주체가 명시적으로 요청한 연관성이다. 커밋이 존재한다는 이유만으로
해당 설계를 구현했다고 판단하거나 의미·앱 검증을 통과로 바꾸지 않는다.
비교는 저널의 원본 바이트로 계산한 Git blob ID와 `ls-tree`의 해당 경로 blob ID를 대조한다.
Git의 과거 파일 본문·필터·textconv는 실행하거나 읽지 않는다. 검사한 경로와 두 ID를 함께 제공한다.
`matched`는 tree가 기대 바이트의 객체 ID를 참조한다는 뜻이고, blob 본문이 로컬에 모두 있다는 보장은 아니다.
두 ID가 다르면 `mismatch`, 경로·tree가 없거나 일반 파일이 아니면 `not_available`이다.
검사하지 않은 파일·외부 코드까지 검증한 것으로 표시하지 않는다.

설계 지연([open-items `lag`](open-items.md#설계-지연lag), `design_lag`)도 같은 읽기 전용 명령만 쓴다: `rev-list --timestamp HEAD` 한 번으로
committed ChangeSet마다 `committedAt` 직전 커밋(anchor)을 찾고, 첫 anchor의 tree에 `git grep -l -w -F`, 그 뒤 anchor는 `git diff --raw`로
바뀐 파일만 찾아 grep하고, 용어를 가진 blob만 `cat-file --batch`로 한 번씩 읽는다. working tree는 `git grep --untracked`가 찾은 파일만 읽는다.
Git이 없거나 worktree가 아니면 신호가 없다(`off`). ChangeSet 직전 커밋이 없는 얕은 clone은 확인하지 않은 것으로 남는다(`GIT_SHALLOW`).

브랜치 이름은 변경·삭제될 수 있고 커밋은 여러 브랜치에 속할 수 있으므로 기록에 브랜치를 남기지 않는다.
커밋이 로컬에 없으면 `not_available`로 표시하고 자동 fetch하지 않는다.

## 승인·복구·소거 경계

- Git 읽기는 모델 변경 승인과 독립이다. 연결 기록은 모델 내용·revision·기존 승인 상태를 변경하지 않는다.
- 기존 `project_access` 잠금과 미완료 Apply·소거 접근 차단을 재사용한다.
- 연결 한 파일은 임시 기록·동기화 뒤 원자 게시한다. 같은 연결을 다시 기록하면 `already_recorded`로 기록 여부를 확인한다.
- 기존 Core 잠금은 외부 Git 프로세스를 잠그지 않는다. 커밋 객체는 고정하고 관찰 범위를 명시한다.
  Git 전체와 Core가 하나의 원자적 트랜잭션이라고 주장하지 않는다.
- rollback은 기존 보정 ChangeSet을 사용한다. Git reset/revert/checkout을 자동 수행하지 않는다.
- Node 완전 삭제 이후에도 Git 연결 기록이 제거한 본문이나 Node별 근거를 보존하는 우회 사본이 되어서는 안 된다.
  남길 최소 연결 식별자와 제거할 근거를 기존 소거 계약에 맞춰 검사하고, Git에서 지운 본문을 자동 복원하지 않는다.
- Git 저장소 자체와 외부 백업은 완전 삭제 범위 밖이다.

Git 명령은 고정된 읽기 명령과 argv로 실행한다. 외부 `GIT_*` 환경 변수는 지운다. 설정 파일 위치를 정하는
`GIT_CONFIG_GLOBAL`·`GIT_CONFIG_SYSTEM`·`GIT_CONFIG_NOSYSTEM`만 남기므로 Git은 사용자의 system·global·저장소 설정을
사용자의 `git` 명령과 같게 읽는다(`core.excludesFile`, `safe.directory`, `core.hooksPath` 포함).
optional index 갱신·fsmonitor·자동 maintenance·replace refs·lazy fetch와 모든 전송 프로토콜은 끈다.
각 명령은 30초 제한을 두며 실패 시 민감한 설정이 섞일 수 있는 Git stderr를 그대로 노출하지 않는다.
Git이 다른 소유자의 저장소를 거부하면 `GIT_UNSAFE_REPOSITORY`다.

한 API 호출은 같은 Git 질의를 한 번만 실행한다. 저장소 배치(루트·git dir·common dir·object format·
프로젝트 경로)는 호출당 한 번 읽고, HEAD·브랜치는 `inspan git status`만 읽는다. Schema Validator는 프로세스당 한 번 만든다.
관련 Git 동작은 [Git 환경 변수](https://git-scm.com/docs/git#_environment_variables)와
[ref 검증](https://git-scm.com/docs/git-rev-parse#Documentation/git-rev-parse.txt---verify)을 따른다.

한 파일 게시에는 기존 `atomic_write`의 fsync·rename을 사용한다. 게시 전 중단은 연결을 만들지 않고,
게시 후 중단은 같은 연결의 재기록(`already_recorded`)으로 확인한다. 남은 `.inspan-*.tmp`는 연결로 읽지 않는다.
이 디렉터리는 Core 소거 범위에 포함되어 임시 파일도 기존 소거 규칙을 따른다.
전원 장애와 directory fsync 지원의 한계는 [Apply의 보장 범위](apply-engine.md#보장-범위와-한계)와 같다.

## 브랜치와 병합

`.inspan`의 설계·이력·저널은 앱과 함께 커밋한다. 지원하는 작업 방식은 둘이다.

1. **쓰기를 main에서 차례로 한다.** compile·prepare·apply는 한 브랜치(main)에서만 한다. 다른 브랜치는 조회와 Proposal 작성만 하고,
   그 Proposal을 main에서 compile한다. 그러면 key·revision·저널 순서가 한 줄로 남는다.
2. **병합 뒤 rekey한다.** 브랜치마다 Node를 만들었으면 병합 뒤 `inspan validate`가 `duplicate node key: DOM-002`를 보고할 수 있다.
   두 브랜치가 같은 레이어의 같은 다음 key를 받았기 때문이다. 앱 폴더에서 merge guard나 `inspan repair --check`가 보인
   `inspan repair --all --out design/repair-<hash>.prepared.json` → `inspan apply design/repair-<hash>.prepared.json --approve`
   (승인과 적용 한 번에, `design/…`은 명령을 출력한 위치 기준 경로다)로 나중에 만든 Node에 새 key를 주고(옛 key는 `keyAliases`로 계속 읽힌다, [rekey](repair.md#중복-key-새-key-발급rekey)),
   그 결과를 커밋한다.
   브랜치마다 같은 새 파일을 등록했으면 `duplicate artifact path: <path>`가 된다. 같은 두 단계(`repair --check`가 보인
   `inspan repair --all --discard <나중 Artifact 파일> --out …` → `inspan apply … --approve`)로 먼저 만든 Artifact에 나머지의
   binding·unit을 합치고([병합](repair.md#중복-artifact-path-병합merge)), 그 파일을 다시 관찰한다(`inspan artifact-observation record <id>`).

병합이나 다른 사람의 커밋이 관찰한 파일을 확인되지 않은 바이트로 바꾸면 그 파일의 관찰은 근거와 함께만 기록된다(`COMMITTED_OUTSIDE`,
[세션 밖 커밋](artifacts.md#세션-밖-커밋)). 최신 관찰이 확인한 바이트를 그대로 담은 커밋(세션 작업을 끝난 뒤 커밋하는 하네스·사람)은 바깥 커밋으로 세지 않는다. 받는 근거는 decider에 따라 다르고, `COMMITTED_OUTSIDE` 메시지와 `finish`·`fix`의 `next`도 그 근거를 말한다.

| decider | 받는 근거 | `next` |
| --- | --- | --- |
| person, 루프 모드 아님 | 영향 검토, 커밋 뒤 통과 테스트 실행, `--reason` | 같은 명령 + `--reason '<what you inspected>'` |
| person, 루프 모드(`deferReview` 또는 Core가 세지 않는 `decider: ai`) | 영향 검토, 커밋 뒤 통과 테스트 실행(`--reason`은 `LOOP_REASON_REFUSED`) | 파일별 `--impact-review <IR>`과 `--test-run <TR>` |
| ai(Core가 셈) | 위의 검토·실행과 AI 결정(`--ai ai:<name> --reason … --evidence …`, [AI 결정](artifacts.md#ai-결정)). `--ai` 없는 `--reason`은 `INVALID_INPUT` | 같은 명령 + `--ai` 한 줄. 실행 자신의 테스트 파일도 인정한다 |

커밋이 설계와 어긋날 때 할 일도 decider가 정한다. person decider와 루프 모드의 노트(`OUTSIDE_NOTE`, `OUTSIDE_NOTE_LOOP`)는
되돌리지 말고 사람에게 보고하라고 한다. AI 결정 모드에서는 되돌리고 알린다. `COMMITTED_OUTSIDE` 메시지와 `finish`·`fix`의
노트(`OUTSIDE_NOTE_AI`)가 이 순서를 말한다.

1. 커밋(`git show`)을 그 Node(`inspan get <KEY>`)와 비교한다.
2. 기록된 결정(Node의 `basis`가 `user_explicit`·`source_explicit`, 또는 Node의 `x-important`가 표시한 값)과 어긋나는 부분만 되돌린다. 그 hunk와 커밋이 지운 테스트를
   되살리고 나머지는 둔다. 역사는 고치지 않는다(reset, rebase, amend, force-push 없음). 되돌림은 세션이 평소처럼 커밋하는 새 변경이다.
   `inferred` Node와의 어긋남은 되돌리지 않고 보고한다. 설계가 커밋에 맞춰 바뀌었으면 되돌릴 것이 없다.
3. 테스트를 돌리고 `--ai` 한 줄로 파일마다 AI 결정을 기록한다. 이유에는 남긴 것과 되돌린 것을 적는다.
4. 사람에게 알린다. `inspan decisions`가 그 결정을 kind `observation`으로 보이고, 인계에는 "restored outside commits"로
   커밋 SHA, KEY, `decisionId`를 적는다. 새 기록 종류는 없다.

`.inspan/model`의 JSON을
손으로 고친 커밋은 `inspan validate`의 `edited_outside_core` 경고와 `open-items`의 `edits`로 보인다([손 편집](repair.md#유효한-파일의-손-편집)).

- `.inspan/cache/`(파생 인덱스)는 `.gitignore`에 둔다. 브랜치마다 내용이 달라 커밋하면 병합 충돌이 난다. Core가 다시 만든다.
- 병합 가드(선택): `inspan guard install`은 병합을 마친 직후 검사하고 복구 명령(중복 key의 rekey, 중복 Artifact path의 병합)을 출력하는 hook 둘을 만든다. post-merge는 스스로 커밋하는
  병합 뒤에 실행된다. Git은 충돌로 멈춘 병합(앱 코드 충돌 포함)에는 post-merge를 실행하지 않으므로, 충돌을 풀고 병합을 끝내는 커밋 뒤에는
  병합 커밋일 때만 검사하는 post-commit이 실행된다. rebase·cherry-pick은 검사하지 않는다. 그 뒤에는 `inspan validate`를 직접 실행하고,
  어떤 경우든 CI(`inspan guard ci`가 출력하는 `inspan validate --fail-on error` GitHub Actions 워크플로. managed 프로젝트면
  머지 게이트 `inspan open-items --fail-on merge --no-ledger` 단계와 전체 이력 체크아웃(`fetch-depth: 0`)도 들어간다)가 마지막 방어선이다. 머지 게이트는 루프 게이트
  (`finish`·`fix`의 `code,implementation,coverage,tests,edits,lag,docs`)에 사람의 결정을 기다리는 범주(`questions`, `conflicts`, `deferred`)와
  규칙 hit(`rules`)를 더한다([루프 게이트와 머지 게이트](open-items.md#루프-게이트와-머지-게이트)).
  `inspan init --preset loop`는 앱이 Git 작업 트리 안이면 이 워크플로를 작업 트리 루트의 `.github/workflows/inspan-validate.yml`에
  쓴다(파일이 있으면 덮어쓰지 않는다).
  hook은 `guard install`만 만들고 init·`adapter install`은 만들지 않는다([cli.md](cli.md#병합-가드와-key-발급-방식)). 기존 hook은 바꾸지 않는다.
- hook 위치는 `git rev-parse --git-path hooks`다(`core.hooksPath` 포함). 그 위치가 저장소(작업 트리나 Git 디렉터리) 밖이면
  여러 저장소가 함께 쓰는 디렉터리이므로 쓰지 않고, 그 위치와 더할 줄을 알린다(`status: conflict`).
  기본 위치(`.git/hooks`)의 hook은 그 checkout에만 있고 커밋되지 않는다. `core.hooksPath`가 작업 트리 안의 폴더(예: `.githooks`)면
  hook 파일이 그 폴더에 생겨 커밋해 팀과 나눌 수 있다. `guard install`이 쓰는 파일은 이 hook 둘뿐이다.
- config `keyScheme: hashed`는 새 Node key를 Node ID 해시로 발급해 브랜치 사이 key 겹침을 거의 없앤다. 기존 key는 바뀌지 않는다.

### worktree에서 일할 때

Git worktree(`git worktree add`, Claude Code의 worktree 격리 에이전트)는 `.inspan`의 **체크아웃된 사본**을 갖는다.
그 브랜치에 커밋되지 않은 설계 변경은 사본에 없다. Core는 worktree를 막지 않고 아래를 알린다.

| 상황 | 알림 |
| --- | --- |
| 설계 ChangeSet이 worktree에 있다(커밋하고 갈라졌거나 병합했다) | 그 안에서 연결해도 된다. 병합 뒤 메인에서 게이트를 돌린다. 미등록 코드가 있으면 `open-items` `coverage`의 `worktree.note`와 편집 hook 메모가 조건을 적는다: 과제의 ChangeSet이 이 사본에 있을 때만(`inspan log`) 여기서 연결한다 |
| 설계 ChangeSet이 worktree에 없다(메인에서 적용만 하고 커밋하지 않았다) | `implementation-check <chg>`와 `forChangeSet`의 `UNKNOWN_CHANGESET` 메시지가 원인을 적는다. 미등록 코드가 있는데 구현 층 ChangeSet이 하나도 없으면 `open-items` `coverage`의 `worktree.note`와 편집 hook 메모도 원인을 적는다. 사본에 다른 작업의 ChangeSet이 있으면 출력된 명령은 그 ChangeSet을 고르므로 따르지 않는다(같은 `note`가 조건을 적는다). 코드만 쓰고 병합 뒤 메인에서 연결한다 |
| 새 worktree(`.inspan.lock` 없음) | 편집 hook은 managed 프로젝트의 코드 파일에 고정된 한 줄만 낸다. 첫 `inspan` 명령이 lock을 만든다 |
| `.inspan`이 커밋되지 않았고 worktree가 앱 안에 있다(`.claude/worktrees/<이름>`) | worktree에 `.inspan`이 없어 상위 폴더의 것을 찾는다. 쓰기 명령은 stderr에 `{"warning": {"code": "PROJECT_OUTSIDE_WORKTREE", …}}` 한 줄을 내고 계속한다([CLI](cli.md#프로젝트-선택)). 그 모델은 worktree의 파일을 보지 못한다 |

- 편집 hook은 linked worktree나 세션의 것이 아닌 worktree의 파일에 사본임을 알리는 줄을 더한다([hook](ai-adapters.md#claude-code-hook)).
- 같은 파일의 등록·관찰은 한 worktree에서만 하는 것이 가장 단순하다. 그러지 못했을 때:
  - 두 worktree가 같은 경로를 등록했으면 병합 뒤 `duplicate artifact path`로 `validate`·확인·게이트·쓰기 명령이 멈춘다
    (`get`·`log`·`artifacts` 같은 읽기와 `repair`는 동작한다). merge guard와
    `inspan repair --check`가 Artifact를 합치는 명령을 보인다([병합](repair.md#중복-artifact-path-병합merge)).
  - 두 worktree가 같은 등록 파일을 각각 관찰했으면 병합 뒤 이력은 `recordedAt` 순서로 읽힌다. 최신 기록의 바이트가 병합된 파일과
    다르면 `changed`(`open-items`의 `code`)이고, 출력된 `inspan artifact-observation record <id>`로 다시 관찰하면 그 기록이 최신이 된다.

**다루지 않는 것: append-only 기록 체인의 분기.** 두 브랜치가 같은 Node·Edge·View·config를 각각 고치면 저널에는 같은 before에서 갈라진
쓰기 둘이 남고, 병합 결과는 `ambiguous`나 `edited`다. Core는 이 분기를 합치거나 순서를 정하지 않는다(경로 2로 사람이 고른다).
ChangeSet 이력·rollback·소거의 분기도 마찬가지다. Git 연결·관찰·test-run·영향 검토 기록은 `recordedAt` 순서로 읽으므로
병합 뒤에도 읽히고 다음 기록을 쓸 수 있다. rekey는 Core가 발급한 key의 겹침만, Artifact 병합은 같은 path의 등록만 푼다. 파일 충돌은 Git에서 먼저 푼다.
