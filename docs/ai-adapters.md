# AI Adapter — 공통 역할과 도구별 연결

공통 역할 지침은 설치 패키지에 두고, 사용자 프로젝트에는 짧은 진입 규칙만 연결한다.
Core·Schema·승인·복구 정책은 기존 계약을 사용한다. 별도의 LLM API나 런타임 의존성을 추가하지 않는다.

## 설치와 사용

Inspan을 [설치](../guide/ko/getting-started.md)한 뒤, 모델이 없는 앱은 초기화와 연결을 함께 할 수 있다.

```bash
inspan init /path/to/my-project --adapter codex
```

`--adapter`는 `codex`, `claude`, `cursor`, `gemini`, `copilot`, `both` 중 하나다. 생략하면 지침 파일은 바꾸지 않는다.
`both`는 Codex를 먼저 설치하고 Claude를 연결한다. 공통 Inspan 블록은 `AGENTS.md`에 두고 `CLAUDE.md`에서 `@AGENTS.md`로 가져오므로 중복 적재하지 않는다.
이미 두 경로가 같은 파일을 가리키는 지원되는 심볼릭 링크 배치라면 그 파일의 공통 블록을 공유한다.
다만 `CLAUDE.md → AGENTS.md` 공유 파일에 기존 Claude 관리 블록이 있으면 `both`는 Codex 블록을 쓰기 전에 `INIT_ADAPTER_FAILED`로 거부한다. 초기화한 저장소는 남고 `initialized.adapters`는 빈 목록이며 지침 파일과 hook은 그대로다. 공유 블록을 단일 Codex 블록으로 정리한 뒤 오류의 복구 명령을 따른다.
기존 Claude 블록이 알려진 현재 본문이고 import 형태만 맞지 않으면 `both`가 `upgrade_adapter`로 정리한다.
사용자가 고친 알 수 없는 블록은 덮어쓰지 않는다. 기존 사용자 지침·파일 보존과 충돌 처리는 개별 adapter 설치와 같다. `init --adapter`는 Claude hook을 설치하지 않는다.

이미 초기화한 앱에 연결하거나 연결 상태를 관리할 때는 다음 명령을 사용한다. `init`은 기존 모델을 덮어쓰지 않는다.

```bash
inspan adapter install codex --project /path/to/my-project
inspan adapter status codex --project /path/to/my-project
inspan adapter upgrade codex --project /path/to/my-project   # 현재 본문 또는 인식하는 이전 빌드의 블록 교체
inspan adapter remove codex --project /path/to/my-project    # 관리 블록만 제거, 사용자 내용 보존
# claude / cursor / gemini / copilot도 같은 install/status/upgrade/remove 명령을 사용한다.
```

초기화와 연결은 하나의 트랜잭션이 아니다. 성공하면 init 결과의 `adapters`에 개별 연결 결과를 순서대로 담고, `next`에 선택한 호스트의 시작·재로드 안내를 넣는다.
초기화 뒤 연결 실패는 `INIT_ADAPTER_FAILED`(종료 코드 2)이며, `initialized`에 만든 저장소의 결과와 완료된 `adapters`,
`failedAdapter`에 실패한 도구, `cause`에 원래 오류를 담는다. 저장소·이미 설치한 블록은 보존한다.
원인을 해결한 뒤 `nextArgv`/`next`가 안내하는 남은 `adapter install` 또는 `adapter upgrade` 명령을 실행한다. `init`을 다시 실행하거나 저장소를 지워 복구하지 않는다.

그다음 **해당 앱 루트에서 호스트 세션을 시작하거나 지침을 다시 로드**하고 일반 언어로 요청한다.
예: “이 기획 파일을 읽고 설계를 정리해 줘. 모호한 부분만 질문해 줘.”

블록은 Inspan 모델을 프로젝트의 하네스로 둔다: 대화 속 사람의 지시 → 모델 → 저장소 문서·메모·검색 결과(참고) 순이며,
모델과 다른 문서는 낡았거나 열린 충돌이지 기준이 아니다. 계획·결정·코드·테스트·검토 등 모든 작업은
`inspan context --task "<작업 한 줄>"`로 Core가 고른 관련 Node부터 읽는다([CLI](cli.md)).
연결 규칙은 입력 확인 → Interview, 구조화 → Modeling, 계획·결정과 영향 검토 → Change Planning,
테스트 작성 → 작업 Node가 말하는 대로 시험(틀려 보이는 Node는 질문이나 Proposal, 테스트를 약하게 하지 않음),
폴더 단위 복원 → Scanner로 안내하고, 역할마다 `inspan agent show <role> --brief`(매 턴 읽는 요약)를 먼저 읽게 한다.
막혔을 때만 `--section <id>`로 그 구역만 읽는다(구역 목록 `--toc`는 각 brief의 CLI 꼬리말이 알린다). 같은 AI 세션에서 필요한 역할로 전환한다.
공통 규칙과 Planning 인계는 승인된 실행 시 `implementation` 역할을 읽도록 연결하고, 블록도 `implementation` 역할을 직접 안내한다.
블록은 라우터다. 매 턴 규칙(질문, 기록된 결정과의 충돌, 승인 정책과 `inspan change` 종료 4, `design/` 작업 파일, 보고)은 brief가 싣고, 블록은 진입 규칙과
brief를 읽기 전에도 지킬 규칙만 적는다: 하네스 우선순위, 맨 앞의 파일 목록 명령(`git ls-files ':!.inspan' ':!design'`, 맨 `git ls-files`는 쓰지 않음. `design/`은 Inspan 작업 파일 폴더)과 `inspan context --task`,
역할별 brief 명령(앱 변경 요청은 파일 목록, `inspan context --task`, 두 brief를 셸 호출 하나로 읽는다), 기록된 값을 바꾸는 결정은 결정한 세션이 모델에 쓴다는 규칙(Proposal, 적용 전에 멈추면 `design/` 초안), 막혔을 때의 `--section`, 역할은 위임 허락이 아니라는 것, CLI가 없을 때의 보고, 덜 정해진 요청도 요청이라는 규칙, `x-important` 값은 `standard`에서 사람의 yes가 필요하고 유효한 `all`에서는 AI가 자신의 이름·이유·근거로 승인한다는 규칙,
설계는 Proposal(`inspan change`)로만 쓰고 승인을 꾸미거나 정책을 낮추지 않는다는 규칙, 코드 위임 규칙이다. 앱 변경 세션은
`modeling --brief`와 `implementation --brief --no-common`으로 공통 brief를 한 번만 읽는다. 관련 정책 본문은 각 새 세션에서 조회하며,
`--summary`는 같은 작업의 이후 상태 확인에 쓴다. 설계가 바뀌면 관련 본문을 다시 읽는다.
블록은 코드 위임 규칙도 적는다(지침 파일을 받는 서브에이전트가 읽도록): 서브에이전트는 코드만 쓰고 Core 쓰기 명령(초안, `inspan change`)을
실행하지 않으며 쓴 경로와 그 Node key·ChangeSet을 보고한다. 연결과 게이트는 위임한 에이전트가 한다
([위임 규칙](code-linking.md#서브에이전트에-위임할-때), `inspan agent show implementation --section delegation`).
ChangeSet을 소유한 메인 체크아웃의 세션은 넘기기 전에 테스트 파일을 연결한다(`inspan finish <chg> --bind <test file>=KEY`, 바뀌지 않은 파일도 등록된다).
서브에이전트와 다른 worktree는 경로와 KEY를 보고하고, 메인 세션이 병합 뒤 연결한다.
번들 `adapters/common.md`는 `<!-- inspan:template:start -->`와 `<!-- inspan:template:end -->` 사이의 공통 본문을 담는다.
설치 블록은 도구별 시작·끝 표시를 사용하며 시작 줄의 버전은 `inspan.__version__`에서 가져온다.
시작 줄에 버전 표시가 없거나 본문이 이 버전 본문과 다른 블록(고친 블록, 위임 규칙이 없는 블록, 다른 빌드가 쓴 본문 등)은 `adapter status`가 `conflict`다.
`adapter upgrade`는 본문이 이 버전 본문이거나 Core가 인식하는 이전 빌드가 쓴 본문(`EARLIER_BODY_HASHES`)인 블록만 교체하므로 그 밖의 블록에는 diff만 출력하고 쓰지 않는다. diff를 보고 직접 고치거나,
블록을 표시 줄까지 지우고 `inspan adapter install <이름>`을 다시 실행한다. `@AGENTS.md`만 둔 Claude 블록은 `installed`로 남고,
`AGENTS.md`의 블록을 다시 설치하면 새 규칙을 읽는다.
이 흐름은 프롬프트 지침이며, 자동 실행·역할 준수·의미적 정확성을 보장하는 코드가 아니다.

Codex는 시작 시 프로젝트 지침을 읽고 `AGENTS.override.md`를 `AGENTS.md`보다 우선한다.
Git 루트를 찾지 못하면 현재 디렉터리만 탐색하므로 앱 루트에서 시작한다.
기본 지침 크기 제한과 상위/하위 지침도 로딩에 영향을 준다.
[공식 OpenAI AGENTS.md 문서](https://learn.chatgpt.com/docs/agent-configuration/agents-md).

| 이름 | 설치 위치 | 도구별 확인 사항 |
| --- | --- | --- |
| `codex` | `AGENTS.md` | 블록은 `adapters/common.md` 그대로, nonempty `AGENTS.override.md`는 설치 차단 |
| `claude` | `CLAUDE.md` | 기존 nonempty `AGENTS.md`가 있으면 `@AGENTS.md`도 연결. `AGENTS.md`에 Inspan 블록이 있으면 블록은 `@AGENTS.md` 한 줄뿐 |
| `cursor` | `.cursor/rules/inspan.mdc` | 전용 파일, `alwaysApply: true` frontmatter 사용 |
| `gemini` | `GEMINI.md` | 기본 context 파일명 기준; 사용자 설정 변경은 수행하지 않음 |
| `copilot` | `.github/copilot-instructions.md` | 해당 지침을 지원하는 Copilot 기능·클라이언트에서 사용 |

설치 위치는 [Claude Code](https://code.claude.com/docs/en/memory),
[Cursor](https://cursor.com/docs/rules), [Gemini CLI](https://geminicli.com/docs/cli/gemini-md/),
[GitHub Copilot](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/add-custom-instructions/add-repository-instructions)의
공식 지침 형식을 따른다. Claude의 기본 로딩에서 새 `CLAUDE.md`가 기존 `AGENTS.md`를 가릴 수 있으므로
기존 파일을 import한다. `AGENTS.md`에 이미 Inspan(codex) 블록이 있으면 Claude 블록은 `@AGENTS.md` 한 줄만 두어 규칙을 한 번만 읽힌다.
블록 형태(`block.form`)는 `body`(import 없음), `import+body`, `import`(import만)다. 나중에 `AGENTS.md`가 생기거나 사라지거나
Inspan 블록이 들어와 이 버전의 본문은 같고 import 줄만 다르면 `status`는 `installed`(종료 코드 0)이고 `block.importOutdated: true`와
까닭·`inspan adapter upgrade claude`를 담은 경고를 낸다. `upgrade`가 지금 맞는 형태로 바꾼다. import만 있는 블록인데 `AGENTS.md`에
Inspan 블록이 없어지면 규칙이 읽히지 않으므로 `conflict`다.
모든 도구의 전역/중첩 지침 우선순위와 실행 중인 설정을 자동 판별하지 않는다.

## 파일과 책임

```text
Python 설치 패키지/inspan/
├── agents/       공통 규칙·다섯 역할 지침
├── adapters/     공통 진입 본문과 Codex 호환 형식
├── schemas/      기존 JSON 계약
└── docs/         Core 계약·사용 문서

사용자 앱/
├── AGENTS.md     기존 내용 + 연결 블록
├── .inspan/ 기존 설정·설계·자료·이력
└── ...앱 소스...
```

설치는 `.inspan/config.json`의 `ai.adapter`, 모델, 기존 소스, 사용자 전역 Codex 설정을
변경하지 않는다. `ai.adapter: auto`는 도구 자동 선택 기능이 아니다.
모든 호스트가 공유하는 연결 규칙 원본은 [adapters/common.md](../adapters/common.md)다.

```bash
inspan agent show modeling --brief            # 기본 적재량: 공통 brief + 역할 brief
inspan agent show implementation --brief --no-common   # 같은 세션의 역할 전환: 역할 brief만
inspan agent show modeling --toc              # 구역 id·제목·바이트 수
inspan agent show modeling --section edges    # 그 구역만
inspan agent show common
inspan agent show interview
inspan agent show modeling
inspan agent show change-planning
inspan agent show implementation
inspan agent show scanner
```

`agent show`는 프로젝트 없이도 동작한다. 출력은 `role`, `instructions`(경로·전체 내용),
`resources`(agents/schemas/docs의 절대 경로), `notes`를 가진 JSON이다.
공통 규칙을 먼저 반환하고 선택한 역할을 이어서 반환한다. 출력이 잘리면 반환된 경로를 읽는다.
`--format markdown`은 같은 내용을 JSON 이스케이프 없이 Markdown 원문으로 출력한다.
`--brief`는 host AI의 기본 적재량이다. `agents/common.brief.md`(매 턴 지킬 공통 규칙과 공통 구역 색인)
뒤에 `agents/<role>.brief.md`(역할 절차·금지·인계와 역할 구역 색인)를 잇는다(기본 markdown, `--format json` 가능).
역할마다 합쳐 10 KiB 이내이며 `tests/test_agent_docs.py`가 이 예산을 검사한다.
`--brief --no-common`은 공통 brief를 빼고 역할 brief만 출력한다(JSON에는 `commonOmitted: true`). 한 세션에서 역할을 바꿀 때 공통 규칙을 다시 읽지 않게 한다.
stdout만 받는 에이전트는 상대 링크를 따라갈 수 없으므로 markdown 출력 끝에 구분선과 `--toc`·`--section`·전체 지침 명령을,
JSON에는 `brief: true`·`fullInstructions`·`tableOfContents`를 더한다. 어느 파일이든 없으면 `AGENT_BRIEF_MISSING`과
종료 코드 2를 반환하고, 메시지에 전체 지침을 보는 명령을 적는다.

`--toc`는 공통 규칙과 역할 파일의 구역 `id`·`title`·`source`·`bytes`를 파일 순서로, `--section <id>[,<id>...]`는
요청한 구역 원문만 출력한다. 구역은 `<!-- section: <id> -->` 줄에서 다음 같은 줄까지이며, id는 제목과 무관하게 고정되고
모든 지침 파일에서 유일하다. 그 역할이 읽을 수 없는 id는 `AGENT_SECTION_UNKNOWN`(`unknownIds`·`validIds`, 그 id를 단어로 다루는 구역이 있으면 `mentionedIn`)이다.
대량 입력·병렬 묶음 규칙은 Scanner 구역(`batch-brief`·`batch-proposal`·`parallel-batches` 등)에만 있다.
Core가 기계적으로 거부하는 규칙(Proposal 스키마 모양, patch 경로, 승인 게이트)은 지침에 반복하지 않고
"Core의 오류 `code`와 `message`가 기준"이라는 한 줄로 대신한다.
상세 지침 전체를 AGENTS.md에 넣지 않으므로 필요한 역할만 가져올 수 있다.
패키지 업데이트 후 조회한 지침은 업데이트된 버전이므로 역할 전환 시 다시 확인한다.

프로젝트별 모델링 기준은 기존 Node/View로 연결한다. 지정한 View의 현재 본문은
`inspan agent context <VIEW_ID> --project /path/to/project`로 읽는다. 공통 규칙이 이 조회를
안내하므로 관리 블록은 그대로 사용한다. [선택·본문 생략·현재성 계약](project-modeling-guidance.md)을 따른다.
선택한 Node를 가리키는 열린 [충돌 기록](content-schemas.md#충돌-기록-x-conflicts)이 있으면 결과의 `conflicts`에 담고, `--max-chars`로 본문을 줄여도 빼지 않는다.
목록째로 들지 않으면 `context`처럼 글·항목을 줄이고 `conflictsCut`에 그 단계를 적는다([CLI](cli.md)).

Core API로는 `show_agent(role, brief=False, toc=False, sections=None, no_common=False)`, `instruction_sections(name)`,
`install_adapter(project, adapter='codex', hook=False)`, `adapter_status(project, adapter='codex')`,
`upgrade_adapter(project, adapter='codex')`, `remove_adapter(project, adapter='codex')`,
`hook_status(project)`, `install_init_adapters(initialized, adapter=None)`를 `inspan.ai.agent_adapter`에서 가져온다. 설치/상태의 project는 앱 또는 모델 경로이며
생략하면 기존 프로젝트 탐색 규칙을 따른다. 개별 설치 API의 `adapter`를 생략하면 Codex다.
`install_init_adapters`는 초기화 결과를 받아 선택한 설치를 순서대로 실행하는 연결 API다.
CLI는 `init_project`와 선택한 loop CI 기록을 마친 뒤 호출하며, Core의 프로젝트 모듈은 AI 모듈을 import하지 않는다.

## 보존과 실패 처리

- 기존 `AGENTS.md` 바이트와 권한 비트를 보존하고 끝에 관리 블록을 추가한다.
  동일 블록이 있으면 `changed: false`; 사용자 영역은 수정하지 않는다.
- 기존 파일의 줄끝이 모두 CRLF이면 블록도 CRLF로 변환해 붙여 줄끝이 섞이지 않게 한다.
  LF 파일이나 섞인 파일에는 번들 그대로의 LF 블록을 붙인다. `status`는 줄끝을 정규화한 뒤
  비교하므로 CRLF로 설치된 블록도 `installed`다. 블록 본문이 다르면 `conflict`다.
- Claude/Gemini/Copilot도 기존 지침에 블록만 추가한다. Cursor는 frontmatter가 필요한 전용 파일이라
  이미 다른 내용이 있으면 합치지 않고 `conflict`로 보존한다. 필요한 부모 폴더만 생성한다.
- 도구별 블록은 `adapters/common.md`의 같은 진입 본문을 사용한다. 모든 도구는 공통 본문에 도구별 marker/형식을 붙이고,
  시작 표시에는 설치된 패키지 버전을 적는다. 공통 역할이나 Core 로직은 복제하지 않는다.
- 블록 시작 줄은 쓴 버전을 담는다(`<!-- inspan:<adapter>:start <package-version> -->`). 본문 해시(두 표시 줄 사이 줄들의 sha256,
  LF, claude의 `@AGENTS.md` 가져오기 제외)는 파일에서 다시 계산할 수 있고, `status`가 `block: {version, hash, known}`으로 보인다
  (claude는 `form`도. import만 있는 블록은 본문이 없어 `hash: null`이다).
  `known`은 시작 줄에 버전이 있고 본문이 이 버전의 본문이거나 이전 빌드가 쓴 본문이라는 뜻이다(시작 줄 버전은 달라도 된다).
  이전 빌드 본문은 `status`가 `conflict`이고 `reason`이 `adapter upgrade`를 든다.
- 블록이 수정·중복·손상됐거나 다른 버전이면 `install`은 `conflict`로 멈춘다. 강제 덮어쓰기는 없다. 멈춘 까닭(고친 블록, 다른 버전이
  쓴 블록, 손상된 표시 줄, 규칙 없는 import)은 `status`의 `reason`과 install 오류 메시지가 같은 문장으로 말한다. 본문이 다른 블록의 문장은
  diff를 볼 `inspan adapter upgrade <이름>`과, 블록을 표시 줄까지 지운 뒤 `inspan adapter install <이름>`을 함께 든다.
  `upgrade`는 알려진 블록, 곧 시작 줄에 버전이 있고 본문이 지금 번들 본문이거나 이전 빌드 본문인 블록만 이 버전의 블록으로 바꾼다(블록의 줄끝 유지, 나머지 바이트 보존).
  본문이 다른 블록은 설치된 블록 → 이 버전 블록의 unified diff를 stdout에 쓰고 `ADAPTER_BLOCK_MODIFIED`로 2를 반환하며 쓰지 않는다.
  사용자가 diff를 보고 블록을 직접 고치거나, 블록을 지운 뒤 `install`을 다시 실행한다. 블록이 없으면 `ADAPTER_NOT_INSTALLED`, 표시 줄이 어긋나면 `ADAPTER_BLOCK_MALFORMED`다.
- `remove`도 같은 확인 뒤 블록과 install이 붙인 구분 줄만 지운다. 블록만 있던 파일과 Cursor 규칙 파일은 지우고 폴더는 남긴다.
  claude는 install이 더한 hook 그룹도 지운다(그 그룹에 사용자가 더한 handler는 남김). 비게 된 `PostToolUse`·`hooks`·settings 파일도 지운다.
  hook 항목이 바뀌었으면 `ADAPTER_HOOK_CONFLICT`로 두 파일 모두 쓰지 않는다. settings를 다시 쓸 수 없을 때(잘못된 JSON·중복 키·`NaN`·링크·객체가 아닌 `hooks` 등)는
  파일 원문에 `claude-post-edit`가 있을 때만 같은 오류이고, 없으면 settings를 그대로 두고(`hook.changed: false`, 경고) 블록은 지운다.
  다시 실행하면 `changed: false`다.
- `codex` 대상일 때만 비어 있지 않은 루트 `AGENTS.override.md`를 `shadowed`로 본다(Codex만 이 파일을 읽는다).
  Claude·Gemini·Cursor·Copilot 설치는 이 파일을 확인하지 않는다. `shadowed`이면 설치 전에 사용자 지침과
  연결 방법을 직접 조정해야 한다. 자동으로 override/전역 설정을 수정하지 않는다.
- 디렉터리·특수 파일·UTF-8이 아닌 파일은 거부한다. 지침 파일이 심볼릭 링크면 링크가 가리키는 파일에 쓰고 링크는 그대로 둔다
  (`CLAUDE.md -> AGENTS.md` 포함). 부모 폴더가 링크이거나 settings 파일이 링크면 거부한다. 추가 후 파일이 기본
  32 KiB를 넘으면 수동 연결이 필요하다. 이는 로컬 보수적 검사이며 실제 전체 지침 예산은 모른다.
- Core와 같은 잠금 아래 단일 파일을 임시 기록·fsync한 뒤 교체한다.
  일반 기록/게시 실패는 기존 파일을 보존한다. 게시 후 디렉터리 동기화 실패는 이미 설치된
  상태일 수 있으므로 `adapter status`로 확인한다. 중단된 임시 `.inspan-<adapter>-*.tmp`는 자동 로딩되지 않는다.

Core 잠금을 따르는 로컬 작업 사이의 보장이다. 잠금을 따르지 않는 외부 편집기와의 경쟁, 네트워크
파일시스템, 전원 장애 전체, ACL/확장 속성까지의 보존을 보장하지 않는다. 편집 중인 AGENTS.md와
동시 설치하지 않는다. 변경 이력용 ChangeSet은 만들지 않는다. 이는 설계 모델 변경이 아니다.

`adapter status`는 설치 블록의 상태만 검사한다. `installed`는 새 AI 세션의 지침 로딩이나
역할 수행 성공을 의미하지 않는다. 글로벌/하위 override, 사용자 Codex 설정, 실제 실행 환경은
검사하지 않으므로 새 세션에서 읽은 지침과 수행 범위를 확인한다.

## Claude Code hook

선택 설치다. hook 넷과 권한 규칙 둘을 함께 설치한다. 넷 다 모델이나 파일을 쓰지 않는다. 문맥 hook 셋은 편집·프롬프트를 막지 않고,
`PreToolUse` 가드만 도구 호출을 거부하거나 사람에게 넘긴다(아래 [승인·저장소 가드](#승인저장소-가드)).

| 이벤트 | 명령 | 에이전트에게 주는 것 |
| --- | --- | --- |
| `PostToolUse`(편집·Bash) | `inspan hook claude-post-edit` | 편집한 파일 하나, 또는 Bash 명령이 바꾼 파일마다 Inspan 메모(아래) |
| `SessionStart` | `inspan hook claude-session-start` | 모델이 하네스라는 안내와 `inspan context --task` 명령(세션 시작·재개·`/clear`·압축 뒤). 설계 지연이 있으면 `Design lag: …` 한 줄, 생성 문서가 있으면 `Generated docs …` 한 줄(아래) |
| `UserPromptSubmit` | `inspan hook claude-prompt` | 프롬프트 글에서 Core가 고른 Node와 내용(`inspan context --task`와 같은 선택, 시작 Node 5개·이웃 4개·내용 2,500자)과 Node 줄의 지연 표식. 맞는 Node가 없으면 출력 없음 |
| `PreToolUse`(Bash·편집) | `inspan hook claude-pre-tool` | host AI가 기록할 수 없는 승인과 `.inspan/` 쓰기를 실행 전에 거부(`deny`)하거나 사람의 권한 확인(`ask`)으로 넘김. 해당 없으면 출력 없음 |

**설계 지연 줄**([open-items `lag`](open-items.md#설계-지연lag)). 셋 다 읽기 잠금 안에서 이력을 저널 색인과 ChangeSet 기록으로만 읽고(`design_lag.JournalTimes`: corpus 폴더와
anchor) 잠금을 놓은 뒤 Git을 읽으며, 캐시를 쓰지 않는다. 예산(`POST_LAG_MS` 1,500, `SESSION_LAG_MS` 600, `PROMPT_LAG_MS` 800 ms)은 Git 읽기와 파일 읽기 모두를 묶고, 넘기거나 실패하면 그 줄만 빠진다.

| hook | 줄 |
| --- | --- |
| `PostToolUse` | `design_lag.edit_vanished`: HEAD의 그 파일에는 있었고 이 편집 뒤 live 코드 어디에도 없으며 어떤 Node가 적은 식별자. `- This edit removed TERM from live code; KEY, … still state it: revise them by Proposal or record content.x-notInCode [{term, why}] by Proposal.`(용어 5개, 용어마다 Node 5개까지). 머리줄 바로 뒤에 두고, 단위를 선언한 파일처럼 다른 메모가 없을 때도 낸다. `Edit`·`MultiEdit`은 바꾼 원래 글(`old_string`)에 있던 용어만 알려 같은 파일의 다음 편집이 되풀이하지 않는다. Bash는 편집 글이 없어 HEAD와 비교한 전부를 알리고(지운 파일 포함), 이 명령이 지웠다고 단정하지 않는다: `- TERM is no longer in live code: PATH had it at HEAD (removed by this command or an earlier change); KEY, … still state it: …` |
| `SessionStart` | 전체 모델의 `vanished`가 예산 안에 `checked`로 끝날 때만 `Design lag: N Node(s) state identifiers the code dropped: KEY (TERM, …), …: inspan open-items --category lag`(Node 5개, Node마다 용어 5개까지). 메모 전체는 `MAX_CONTEXT`(4,000자)로 자른다 |
| `UserPromptSubmit` | 고른 Node의 `vanished`(예산을 넘기면 그때까지 찾은 것)와 묶인 코드가 바뀐 Node를 `context --task`와 같은 표식(` [lag: TERM not in code]`, ` [bound code changed since last check]`)과 `WRITE_DESIGN` 줄로 싣는다([context](cli.md#모델-조회)) |

**생성 문서 줄**([생성 문서](view-renderer.md#생성-문서)). 표지와 관찰 기록만 읽고 렌더하지 않는다. 오류가 나면 그 줄만 빠진다.

| hook | 줄 |
| --- | --- |
| `PostToolUse`(Edit·Bash 공통) | 편집한 파일의 Artifact에 표지가 있으면 다른 검사 없이 한 줄만 낸다. 파일이 Core가 쓴 바이트(`generated_docs.written_by_core`가 `written`: `render --doc`, checkout 복원)면 메모가 없다. 손편집(`edited`)이면 `Inspan note on PATH: generated from View v_… (a rendering of the model). A hand edit here is not design: change the Nodes by Proposal, then inspan render --doc PATH. Until then open-items lists it under docs (edited).`, 아직 쓴 적 없는 원본(`unwritten`)이면 `render --doc`이 이 바이트를 바꾸니 편집의 결정을 먼저 Node로 옮기라는 줄이다. 판정할 수 없으면 마지막 문장 없이 첫 줄. 잘못된 표지면 malformed 문구와 `inspan open-items --category docs`. 지운 생성 문서에는 메모가 없다(open-items의 `missing`) |
| `SessionStart` | `Generated docs (read freely; change the Nodes, never these files): PATH, … (N)`(5개까지, 나머지는 수). 파일 SHA가 기준선 관찰에 없는 문서(`generated_docs.hand_edited`: 기준선 관찰이 있을 때만)가 있으면 `; edited by hand: PATH, …: inspan open-items --category docs`. `MAX_CONTEXT` 안에서 자른다 |

세션 폴더(hook 입력의 `cwd`)가 Inspan 프로젝트 밖이거나 실행 잠금 파일이 아직 없으면(새 clone) 두 문맥 hook은 조용하다. `--adapter` 없이 managed 프로젝트로 시작하는 init(`--preset greenfield|lite`)은 출력 `next`에서 이 설치를 권한다. `--adapter`를 선택하면 그 안내를 선택한 호스트의 시작·재로드 안내로 바꾸며 hook은 설치하지 않는다.
다른 호스트(Codex, Cursor, Gemini CLI, Copilot)에는 hook이 없다. 그 호스트에서 쓴 코드의 등록·연결은 인계 게이트
(`inspan implementation-check`, `inspan open-items --fail-on loop`)와 CI(`--fail-on merge`)만 잡는다. 그 게이트는 Implementation 역할(`inspan agent show implementation --section implementation-handoff`)이 적는다.

```bash
inspan adapter install claude --hook --project /path/to/my-project
inspan adapter status claude --hook --project /path/to/my-project
```

설치 내용: 앱 루트의 `.claude/settings.json`에서 이벤트마다 아래 그룹 하나를 `hooks`에 추가하고(`SessionStart`·`UserPromptSubmit`은 matcher 없음),
`permissions.deny` 끝에 빠진 규칙(`PERMISSION_DENY`)을 더한다.

```json
{"hooks": {
   "PostToolUse": [{"matcher": "Edit|Write|MultiEdit|NotebookEdit|Bash",
                    "hooks": [{"type": "command", "command": "inspan hook claude-post-edit 2>/dev/null || true", "timeout": 10}]}],
   "SessionStart": [{"hooks": [{"type": "command", "command": "inspan hook claude-session-start 2>/dev/null || true", "timeout": 10}]}],
   "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "inspan hook claude-prompt 2>/dev/null || true", "timeout": 10}]}],
   "PreToolUse": [{"matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit",
                   "hooks": [{"type": "command", "command": "inspan hook claude-pre-tool 2>/dev/null || true", "timeout": 10}]}]},
 "permissions": {"deny": ["Edit(**/.inspan/model/**)", "Edit(**/.inspan/changes/**)", "Edit(**/.inspan/transactions/**)",
                         "Edit(**/.inspan/config.json)", "Edit(**/*.approval.json)"]}}
```

편집 hook만 있는 설치나 `PreToolUse` 그룹이 없는 설치, hook은 모두 있고 권한 규칙이 빠진 설치(`reason`: `the Inspan permission rules lack …`)는
모두 `partial`이다. 편집 hook만 있는 설치는 `status`가 `partial`(빠진 이벤트와 `inspan adapter install claude --hook`을 `reason`에 적음)이고, 다시 설치하면
기존 그룹은 두고 빠진 그룹만 더한다. 이전 빌드가 쓴 matcher(`Edit|Write|MultiEdit|NotebookEdit`, `EARLIER_HOOK_MATCHERS`)의 관리 그룹도
수정이 아니라 `partial`이다(`outdated: ["PostToolUse"]`, `reason`에 두 matcher). 다시 설치하면 그 자리에서 matcher만 바꾸고, 그 그룹에 사용자
handler가 있으면 관리 handler만 빼서 새 그룹으로 더한다(사용자 handler에 Bash가 붙지 않게). `remove`는 이전 matcher 그룹도 통째로 지운다.
이전 빌드의 설치는 `CLAUDE.md` 블록도 이전 빌드 본문이라 `install --hook`이 그 블록에서 멈추고 아무 파일도 쓰지 않는다. 그때 `partial`의 `reason`과
install 오류가 순서를 적는다: `inspan adapter upgrade claude`(블록 교체, settings는 그대로) 다음 `inspan adapter install claude --hook`.

- **`settings.json`을 쓰는 이유**: hook은 프로젝트 정책이다. 저장소와 함께 팀원에게 전달돼야 하므로 공유 파일에 둔다.
  `settings.local.json`은 사용자별·gitignore 대상이라 다른 사람에게 가지 않는다. 개인만 쓰려면 직접 옮긴다.
- **`inspan`이 PATH에 있어야 한다.** 공유 파일이라 절대 경로를 쓰지 않는다. `2>/dev/null || true`는 `inspan`이 없거나
  `hook` 명령이 없을 때 편집마다 오류(종료 2면 Claude에게 전달)가 나는 것을 막는다. 그때 hook은 조용히 아무것도 하지 않는다.
- **세션 시작 위치**: Claude Code는 세션을 시작한 폴더의 `.claude/settings.json`을 읽는다. 앱 루트에서 시작한다.
  상위 폴더에서 시작한 세션은 이 hook을 읽지 않는다. 새 hook은 `/hooks`에서 검토를 요구할 수 있다.
- **보존**: 다른 키·다른 hook·키 순서·값은 그대로다. 들여쓰기(감지)·CRLF·BOM을 따른다. 다만 JSON을 다시 쓰므로
  손으로 맞춘 서식(한 줄 배열 등)은 정리될 수 있고, 그때 결과에 경고를 넣는다. 지침 설치와 같은 잠금·임시 기록·교체를 쓴다.
- **충돌**: 관리 항목(명령에 `inspan hook claude-post-edit`·`claude-session-start`·`claude-prompt`·`claude-pre-tool`)이 수정·중복됐거나 다른 이벤트에 있거나, 파일이 JSON 객체가
  아니거나 `hooks`·관리 이벤트 목록·`permissions`(객체)·`permissions.deny`(목록) 형식이 다르거나, 중복 키·링크·UTF-8 아님·`NaN`/`Infinity`·범위 밖 숫자·짝 없는 surrogate처럼
  유효한 JSON으로 다시 쓸 수 없는 값이면 `conflict`로 멈추고 아무 파일도 쓰지 않는다. 합친 결과는 `CLAUDE.md`보다 먼저 만든다.
  같은 항목이 있으면 `changed: false`. 제거는 `inspan adapter remove claude`가 블록과 함께 관리 hook 그룹과 관리 권한 규칙을 지운다.
  사용자 규칙은 남고, 규칙을 빼서 `permissions`가 빈 `deny` 하나만 남으면 `permissions`째 지운다.
- `--hook` 없이는 `.claude/settings.json`을 쓰지 않는다. `status claude`는 `hook` 상태를 항상 보이고, 종료 코드는 `--hook`을 줄 때만 반영한다.
  `disableAllHooks: true`이면 경고한다.

### 승인·저장소 가드

`inspan hook claude-pre-tool`(`ai/claude_guard`)은 지침의 두 규칙, 곧 host AI는 자기 변경을 승인하지 않고 `.inspan/`을 직접 쓰지 않는다는
규칙을 Claude Code가 실행 전에 강제하게 한다. stdin의 hook JSON만 읽고 표준 라이브러리만 쓰며(도구 호출마다 실행), 판정이 있으면
`hookSpecificOutput.permissionDecision`(`deny`·`ask`)과 `Inspan: `로 시작하는 이유를 쓰고, 없으면 아무것도 쓰지 않는다. 항상 종료 0이다.

| 판정 | 대상 |
| --- | --- |
| `deny` | `.inspan/` 아래 파일(`.inspan/inputs/` 제외)이나 `*.approval.json`의 Edit·Write·MultiEdit·NotebookEdit(경로의 `..`를 풀어 본다). `.inspan/`이나 승인 파일을 쓰는 셸 명령(그쪽으로 가는 출력 리디렉션, `rm`·`mv`·`cp`·`tee`·`touch` 같은 쓰기 명령, `sed -i`, `cd .inspan` 뒤의 쓰기, `.insp*` 같은 glob; `sudo`·`env`·`timeout` 같은 감싸기와 `bash -c`·`eval` 안도 본다). `inspan … --approve`(사람의 터미널 전용). `inspan`을 감싼 의사 터미널(`script`·`unbuffer`·`expect`·`pty.spawn`·`pexpect`: 터미널 검사와 `approvedVia`를 속임). `approve`가 아닌 `inspan` 명령의 `--non-interactive`와 argparse가 받는 그 약어(`--non-i`; `decisions ack`, `change-review` 등). GUI 결정 경로(`/api/pending/`·`/api/deferred/`, 퍼센트 인코딩을 풀어 본다)나 `X-Inspan-Token`을 담은 명령. 따옴표로 쪼갠 이름(`ins""pan`)도 셸이 읽는 대로 합쳐 본다 |
| `ask` | `inspan approve … --non-interactive`(약어 포함): 중요 표시 값 변경의 사람 줄([questions](../agents/common.md))이라 사람이 Claude Code의 권한 확인에서 직접 허락한다. `.inspan/` 경로를 받은 `git checkout|restore|rm|mv|clean|apply|am|stash|reset`, `.inspan/`을 적은 인터프리터 명령(`python`·`node` 등), `inspan`이 든 `find -delete|-exec`, Inspan Python API를 import하는 명령, 따옴표가 맞지 않아 읽을 수 없는 명령 |
| 없음 | 그 밖의 전부. `.inspan/` 읽기(`cat`·`ls`·`grep`·`git diff|log`), `.inspan/inputs/`에 원본 자료 넣기, 앱 자신의 API 호출, `inspan change`·`finish`·`context` 같은 일상 명령, AI 결정 모드의 `--ai`·`--ai-decide`(사람이 켠 모드이고 꺼져 있으면 Core가 거부) |

가드는 판정이 틀리면 막는 쪽이 아니라 묻는 쪽(`ask`)으로 기운다. 명령 오류·시간 초과·`inspan` 없음이면 아무것도 하지 않는다(fail open).
그때도 `permissions.deny`의 Edit 규칙은 Claude Code가 직접 지키므로 모델·이력·저널·정책(`model/`·`changes/`·`transactions/`·`config.json`)과
승인 파일의 편집 도구 쓰기는 막힌다. 규칙이 `.inspan/` 전체가 아닌 이유는 deny 규칙은 사람도 풀 수 없고, `.inspan/inputs/`는 사람이 원본 자료를
두는 폴더라서다(나머지 `.inspan/`은 가드가 막는다).
Core도 같은 쪽을 지킨다: Claude Code가 셸에 두는 `CLAUDECODE`가 있으면 터미널 승인을 받지 않으므로(`cli.apply.host_shell`), 명령 글을 숨긴
의사 터미널 감싸기도 `interactive_tty` 승인을 만들지 못한다. 가드는 `CLAUDECODE`를 바꾸는 `inspan` 명령을 거부한다.
콘솔 스크립트 입구(`cli.entry`)가 이 hook을 명령 모듈 import 전에 답하므로 호출당 약 50 ms다.
이 가드는 host AI의 실수와 지침 우회를 막는 장치이지 승인자 인증이 아니다. 명령 글을 읽고 판정하므로 변수로 옵션을 넘기거나(`F=--non-interactive; … $F`)
인코딩한 명령을 셸에 넘기는 식의 의도적 은폐는 통과한다. 사람이 자기 터미널에서 실행한 명령은 보지 않는다.

hook 동작(`inspan hook claude-post-edit`):

- stdin의 hook JSON에서 `tool_input.file_path`(NotebookEdit는 `notebook_path`)를 읽고, 그 파일에서 가장 가까운 `.inspan`을 찾는다.
- Bash(`tool_input.command`, 파일 목록 없음): 상태를 남기지 않고 바뀐 파일을 찾는다(`bash_changed`).
  - 명령의 모든 부분(`;`·`&&`·`||`·`|`·`&`·줄바꿈으로 나눔)이 모양만으로 읽기 전용이면 Git도 읽지 않고 조용하다(`read_only_command`): `ls`·`cat`·`grep`·`find`(`-delete`·`-exec` 없이)·`sed`(`-i` 없이)·
    `git status|diff|log|show|…`(`--output` 없이)·`pytest`·`python -m pytest|unittest`·`npm test` 등. 파일로 가는 리디렉션(`/dev/null`·`>&2` 제외), `$(…)`·백틱, 읽지 못하는 따옴표는 쓰기로 본다.
    쓰거나 다른 명령을 실행하는 옵션(`sort -o`, `tree -o`, `fd -x|-X|--exec`, `rg --pre`)과 두 번째 피연산자(`uniq a b`, `xxd a b`: 그 파일에 씀)도 쓰기다.
    `env`는 `time`처럼 떼고 그 뒤 명령을 본다(모르는 옵션, 예: `-S`는 쓰기). `#`는 bash처럼 단어 첫 글자일 때만 주석이다(`issue#12`는 단어).
  - 그 밖에는 `cwd`의 저장소에서 Git status(HEAD 대비, untracked 포함, `.git`·`.inspan` 제외, 항목 `BASH_ENTRIES` 2,000개까지, `rev-parse`와 status 각 2초)가 든 파일 가운데
    Inspan 앱 안에 있고 mtime·ctime이 지금부터 `BASH_WINDOW` 15초 안인 것을 고른다. 지운 파일은 지운 시각을 모르므로 명령 글이 그 파일·그것을 담은 폴더·맞는 glob을
    들고(`rm src/app.py`, `rm -rf src`, `rm src/*.py`) 가장 가까운 남은 폴더가 창 안에 바뀌었을 때만 고른다: 앞서 지운 파일을 뒤의 다른 명령 탓으로 돌리지 않는다.
    명령 글이 이름을 든 파일이 먼저, 다음은 코드 파일(`drift.code_role`), 다음은 최근 순.
  - 파일마다(`BASH_FILES` 5개까지) 그 파일을 편집 글 없이 고친 편집과 같은 메모를 낸다(Write 형태: 미선언 후보 전부, 설계 지연은 HEAD 대비 전부).
    지운 파일은 설계 지연 줄만 낸다. 다음 파일은 `BASH_MS` 4초 중 남은 시간이 지금까지 가장 느린 파일이 쓴 시간 이상일 때만 시작한다.
    확인하지 못한 파일은 `- N more files this command changed were not checked: …` 한 줄로 센다. 확인한 파일에 메모가 없어도 이 줄은 낸다(머리줄 `Inspan note on this Bash command:`).
  - 상태를 남기지 않으므로 창 안에서 다른 도구가 바꾼 파일도 다시 알린다. Git이 없으면 Bash 호출에는 메모가 없다.
- 등록 파일: 선언 `test`·`symbol` 단위가 본문에 없으면(`missing_unit`) 알린다. 이미 단위를 선언한 파일이면 이번 편집이 새로 쓴
  미선언 export·테스트 이름을 후보로 알린다(최대 5개). 단위가 없는 파일 수준 등록은 후보를 알리지 않는다.
- 단위가 없는 등록 파일에 binding이 있으면(`scan inventory --suggest-out`·bulk 배치로 만든 등록은 모두 파일 수준이다)
  편집마다 `file-level binding` 메모로 연결된 Node(키·ID·층·관계)를 알린다. 단위 검사 대상이 없어도 연결된 설계가 있다는
  사실은 남긴다. binding도 단위도 없는 등록 파일은 조용하다. 단위를 선언한 파일은 위 단위 메모만 낸다.
- 등록 파일의 binding Node를 열린 [충돌 기록](content-schemas.md#충돌-기록-x-conflicts)이 가리키면 항목마다
  `- KEY: open conflict cf_… 'topic' (/content/…); the person decides, do not settle it in code (inspan get KEY)` 줄을 더한다(최대 5줄과 나머지 수).
- [규칙 검사](code-linking.md#규칙-검사contentchecks): 편집한 파일(등록 여부와 무관)을 다스리는 `content.checks`가 있으면 이 편집이 HEAD 이후 들인 hit를
  `- KEY CHECK_ID L<줄>: <발췌> (<message>)` 줄로 알린다(최대 5줄과 나머지 수). Git이 없거나 HEAD에 없는 파일은 모든 hit다. 머리 줄은 고치거나, 의도한 예외면
  `deviates` binding(`nodePath: /content/checks/<i>`)을 제안하라고 적는다. hit는 위반 후보일 뿐이다. 캐시(`.inspan/cache/rule-checks.json`)는 읽기만 한다.
- 미등록 파일: 등록 Artifact가 있는 폴더에 있고 Git이 보는 코드 파일(관례 역할 `source`·`test`, 또는 등록 Artifact와 확장자가
  같은 `asset`)이면 알린다. drift처럼 숨김 경로(`.env`·`.env.*`·모르는 dotfile)와 `doc`·`config` 같은 비코드 파일은 알리지 않는다.
  `implementation.ignore`(기본 `design/**`와 `AGENTS.md`·`CLAUDE.md` 같은 AI 지침 파일)는 제외한다. Git이 없으면 drift처럼 알리지 않는다.
- managed 프로젝트(config `implementation.managed`): 편집한 파일 하나가 `managed.roots` 안의 코드인지만 본다
  (`implementation_check.managed_code`. `implementation.ignore`·숨김 경로·서드파티 폴더·비코드 파일·심볼릭 링크·빈 파일 제외). 그래서 등록 파일이 없는
  새 폴더의 첫 파일도, Git이 없어도 알린다(Git 저장소 안에서는 Git이 무시하는 파일은 알리지 않는다). 알리는 대상은 둘이다.
  - 미등록 코드 파일
  - 등록됐지만 binding이 하나도 없는 코드 파일(`condition`이 있는 파일 제외)
  `<chg>`는 `open-items` `coverage`와 같이 고른다: 구현 대상 레이어 Node를 바꾼 최신 완료 ChangeSet. 미등록 파일의 메모는
  그 ChangeSet이 있으면 `inspan finish <chg>`(어느 Node를 위해 쓴 파일인지 물으면 `--bind PATH=KEY`)를 싣는다: 코드와 테스트를 쓴 뒤
  등록·binding·관찰을 하고 테스트 단계를 출력한다. 그런 ChangeSet이 아직 없으면 `inspan drift --suggest-out design/register-<n>.proposal.json`과
  제출 명령 `inspan change <초안> --observe --wait 30`을 안내하고, 그 초안은 basis `inferred`라 등록만 한다고 알린다.
  **최신이 아닌 완료 ChangeSet이 코드를 빚지고 있으면(하나여도) 고르지 않는다.** 파일이 빚진 작업의 코드인지 최신 작업에 더 쓴 파일인지
  알 수 없어서다. 메모는 빚진 목록(최대 5개와 나머지 수, 각각 빚진 Node의 key·제목)과 최신 ChangeSet을 적고
  `inspan implementation-check '<chg>' --suggest-out design/bind-<파일>-<n>.proposal.json --file <편집한_파일>` 꼴과 제출 명령을 낸다.
  `<chg>` 한 곳만 그 파일을 쓴 ChangeSet으로 바꾸면 실행된다. 초안 이름과 제출 명령은 `change`·`open-items`가 내는 것과 같다
  ([이름 규칙](code-linking.md#초안-파일-이름과-제출-명령), [병렬 규칙](code-linking.md#여러-세션이-같은-앱에서-일할-때)).
  binding이 없는 등록 파일은 초안이 잇지 않는다. ChangeSet을 골랐으면 `inspan finish <chg> --bind <경로>=<KEY>`, 고르지 않았으면
  Proposal(`update_artifact`로 confirmed binding 추가. basis `authored`와 `forChangeSet: <chg>`, `<chg>` 대신 빚진 목록)로,
  완료 ChangeSet이 없으면 설계 변경이 Node를 지목한 뒤 Proposal로 이으라고 알린다.
  두 메모 모두 어느 Node를 위해 쓴 것도 아닌 파일은 `implementation.ignore`에 넣으라고(`update_config` Proposal) 덧붙인다.
  명령은 세션 폴더(hook 입력의 `cwd`)에서 그대로 돌도록 적는다: 앱의 하위 폴더면 초안이 절대 경로이고, 앱 밖(모노레포 루트)이면
  명령마다 `--project <앱>`이 붙는다.
  `implementation.managed`가 없으면 위의 일반 동작이다.
- 서브에이전트의 편집(hook 입력에 `agent_id`가 있다): managed 메모가 **보고형**으로 바뀐다. 초안·제출 명령을 싣지 않는다.
  내용은 "inspan 명령을 실행하지 말고, 끝날 때 위임한 에이전트에게 쓴 경로와 그 파일을 쓴 Node key 또는 ChangeSet을 보고하라"다.
  고를 후보로 코드를 빚진 완료 ChangeSet과 그 Node를 보인다(최대 5개와 나머지 수. 완료 ChangeSet이 없는 빚진 Node 포함).
  서브에이전트의 초안은 다른 에이전트의 파일까지 담고, 서브에이전트는 ChangeSet을 모르기 때문이다. `agent_type`은 평범한
  이름일 때만 메모에 적는다. `agent_type`만 있고 `agent_id`가 없으면(`--agent` 세션) 메인 세션이다.
  단위 메모·연결된 파일 메모·managed가 아닌 프로젝트의 메모는 서브에이전트에게도 같다.
- 세션의 것이 아닌 Git worktree의 파일: managed 메모 둘째 줄에 "이 worktree는 `.inspan` 사본을 따로 갖는다. 그 브랜치에
  커밋되지 않은 설계 변경은 사본에 없다. 과제가 지목한 ChangeSet이 여기 있을 때만(`inspan log`) 메모의 명령을 쓰고, 아니면
  코드만 쓰고 병합 뒤 메인 체크아웃에서 연결한다"를 넣는다. 서브에이전트에게는 "보고에 이 worktree를 적어라"다.
  사본에 구현 층 Node를 바꾼 ChangeSet이 하나도 없고 파일이 미등록이면 원인(설계 변경이 여기 커밋·병합되지 않았다)도 적는다.

  | 조건 | 줄 |
  | --- | --- |
  | linked worktree(`git worktree add`: Git 폴더가 공용 폴더와 다르다)이고 `.inspan/config.json`을 Git이 추적한다 | 넣는다 |
  | 세션 폴더(`CLAUDE_PROJECT_DIR`)가 같은 저장소의 다른 worktree다(메인 체크아웃의 파일을 worktree 세션이 고친 경우 포함) | 넣는다 |
  | `agent_id`가 없고 `CLAUDE_PROJECT_DIR`이 그 worktree 안이다(worktree가 세션의 작업 폴더) | linked worktree면 `open-items`의 `worktree.note`와 같은 한 줄을 넣는다. 파일이 미등록이고 사본에 구현 층 ChangeSet이 없으면 원인 문장, 그 밖에는 "과제가 지목한 ChangeSet이 이 사본에 있을 때만(`inspan log`) 여기서 연결하고, 아니면 코드만 쓰고 병합 뒤 메인 체크아웃에서 연결한다"다(메모가 고른 ChangeSet은 이 사본의 것이라 과제의 것이 아닐 수 있다) |
  | 메인 체크아웃이고 `CLAUDE_PROJECT_DIR`이 없거나 같은 곳이다, Git이 없다, `.inspan`을 그 worktree에서 만들었다(추적 안 함) | 넣지 않는다 |

- 모델을 읽지 못할 때의 한 줄: 실행용 `.inspan.lock`이 아직 없거나(새 clone, 새 worktree) 다른 명령이 저장소를 잡고 있으면(0.5초 대기)
  모델을 읽지 않는다. managed 프로젝트이고 편집한 파일이 `managed.roots`의 코드이면(`config.json`과 그 파일만 본다.
  `implementation_check.managed_code_unread`) 고정된 한 줄을 낸다: "managed 프로젝트다. 이 파일은 확인하지 못했다.
  편집 뒤 `inspan open-items`를 실행하라"(서브에이전트에게는 "명령을 실행하지 말고 경로와 Node를 보고하라"). 등록·연결 여부는
  말하지 않는다. managed가 아닌 프로젝트는 조용하다.
- 알릴 것이 있으면 연결된 Node(키·ID·층·관계)와 "구현 변경은 연결을 갱신하는 Proposal로 낸다"를 덧붙여
  `hookSpecificOutput.additionalContext`로 출력한다. 관찰(stale)은 편집마다 바뀌므로 알리지 않는다.
- 알릴 것이 없거나, 편집 도구·Bash가 아니거나, 프로젝트 밖이거나, 모델이 깨졌거나, 복구가 필요하거나, 입력이 이상하면 아무것도
  출력하지 않는다. 잠금이 바쁘거나 `.inspan.lock`이 아직 없을 때는 위 한 줄(managed)이거나 침묵이다.
  hook 프로세스는 시작 뒤 `HOOK_DEADLINE` 8초가 지나면 출력 없이 종료 코드 0으로 끝난다(설치한 `timeout` 10초 전에. 느린 저장소는 메모만 잃는다).
  hook은 lock 파일도 만들지 않는다. Git 확인은 읽기 잠금 밖에서 해서 다른 쓰기 명령을 막지 않는다. 종료 코드는 항상 0이고 stderr도 쓰지 않는다(`INSPAN_DEBUG`일 때만 traceback).
- 한계: 파일 하나(Bash는 바뀐 파일 5개까지)만 보는 텍스트 스캔이다. 전체 drift를 돌리지 않는다. Bash가 바꾼 파일은 시각 창으로 추정한다:
  `BASH_WINDOW`보다 오래 돈 명령이 앞부분에 쓴 파일은 놓치고, Git이 무시하는 파일과 저장소 밖 파일은 보지 않는다.
  메모는 편집한 에이전트에게만 간다: 서브에이전트가 받은 메모는 위임한 에이전트에게 전달되지 않으므로 보고형 메모가 보고를 요구한다.
  앱 안에 중첩된 worktree(`.claude/worktrees/<이름>`)에 `.inspan`이 없으면(설계 미커밋) 그 파일은 부모 앱의 숨김 경로라 메모가 없다
  ([worktree](git-integration.md#worktree에서-일할-때)).
  서브에이전트·worktree 입력(`agent_id`, `CLAUDE_PROJECT_DIR`)은 문서의 필드대로 읽으며 실제 세션에서 검증하지 않았다.
  `MultiEdit`·`NotebookEdit` 입력 형식은 공식 문서에 없어 관대하게 읽는다. 후보 필터를 못 하면 전체 후보를 보인다.

## 연결 범위

| 기능 | 담당·상태 |
| --- | --- |
| 지침 배포·조회·프로젝트 연결 | CLI 및 5개 Adapter 구현 |
| 편집·Bash 직후 파일 메모 | Claude Code PostToolUse hook(선택 설치, 읽기 전용) |
| 파일 읽기·선택 질문·역할 전환 | 호스트 AI 도구의 기능과 지침 수행에 따름 |
| Proposal 검증·컴파일·준비·승인 정책·적용 | 기존 Core; Adapter가 복제하지 않음 |
| 코드 수정·실제 검사·관찰·후속 보고 | [Implementation 역할](../agents/implementation.md); 호스트 도구 + 기존 Core API |
| 같은 대화에서 파일·실제 선택 답변·역할 인계 | 저장소 재현 테스트: 준비 후 Autonomous 적용·이력·구조 검증 확인 |
| 신규 세션의 지침 로딩·독립 행동 평가 | [호스트 행동 평가](evals.md) 하네스(`tests/evals/run.py`, `claude`·`codex` headless). 사람이 실행하며 결과·대화 기록은 지정한 로컬 출력 폴더에 보관 |
| 도구별 세션 내 파일 reader·선택 UI·명령 실행 | 해당 호스트 기능 필요; 없으면 한계를 설명하고 가능한 인계까지만 수행 |
| 자동 LLM 실행·서브에이전트 생성 | 제공하지 않음 |

`tests/test_init_adapter.py`·`tests/test_agent_adapter.py`·`tests/test_portable_adapters.py`·`tests/test_claude_hook_install.py`·`tests/test_claude_hook.py`는 실제 임시 파일시스템에서 설치·반복 설치·보존·충돌·기록 실패와
지침 조회를 검사한다. `INSPAN_TEST_CLI`를 설치한 `inspan`으로 지정하면
CLI 관련 케이스를 wheel 설치 환경에서도 실행한다. 이 결과를 실제 LLM 행동 평가로 세지 않는다.
