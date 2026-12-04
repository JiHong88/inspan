# 테스트를 통해 유지하는 코어 계약

## 전체 검사와 병렬 실행

`python tools/run_ci_tests.py --workers 3 --timings tests/ci_timings.json --output runs/ci-parallel`은 전체 unittest를
모듈 단위로 별도 프로세스 3개에 나눠 실행한다. 모듈 안의 클래스·fixture는 함께 실행하며, 같은 프로세스에서 테스트를 스레드로 돌리지 않는다.
`--workers 1`은 같은 실행기의 직렬 실행이다. 기존 `python -m unittest discover -s tests`도 사용할 수 있다.

발견한 test ID와 각 프로세스의 결과를 비교한다. 누락·중복·오류·실패, worker 비정상 종료는 전체 실패다.
건너뛴 검사는 통과와 구분한다. 결과와 개별 테스트·모듈 시간, worker 로그는 Git에서 제외되는 출력 폴더에 저장한다.
출력 폴더는 실행마다 새 경로를 지정한다. 기존 폴더는 오래된 결과가 섞이지 않도록 거부한다.
CI에서는 모든 worker가 성공한 뒤 환경별 wheel 검사를 한 번 실행한다.

[ci_timings.json](ci_timings.json)은 Windows CI 로그의 시간 차이에서 추정한 모듈별 초 단위 가중치다.
가중치는 묶음의 부하를 나누는 데만 쓰며 검사 선택·통과 여부를 바꾸지 않는다. 값이 없는 새 모듈은 테스트 수를 기준으로 나눈다.
정확한 실행 시간은 해당 실행의 결과 보고서에서 확인한다.

다른 테스트 클래스의 도우미를 쓸 때는 클래스를 직접 import하지 않고 모듈을 통해 참조한다.
unittest가 가져온 클래스의 테스트를 다른 모듈에서도 다시 발견하는 중복을 막기 위해서다.

공유 GUI fixture는 서버 종료 확인 주기를 0.05초로 지정해 각 검사 뒤의 대기를 줄인다.
제품 서버 설정과 요청 timeout, 전용 연결·시작 검사는 이 설정을 사용하지 않는다.

공통 GUI HTTP 클라이언트는 [http_support.py](http_support.py)로 헤더와 본문을 모아 한 번의 전송 호출에 넘긴다.
403·405처럼 본문을 읽기 전 응답하는 서버와 테스트 클라이언트의 두 번째 전송이 경합하는 상황을 줄인다.
요청 본문·응답·상태 변경 검사는 유지하며 연결 오류를 무시하거나 재시도하지 않는다. 전용 소켓·연결 종료 검사는 별도로 실행한다.
[test_http_support.py](test_http_support.py)는 전송 바이트와 실패 전파를 확인한다. 이 공통 전송 도구와 회귀 검사는 여섯 CI 환경에서 검증한다.

## 빠른 하네스 점검

저장소 루트에서 `.venv/bin/python tools/check_harness.py`를 실행한다. 전체 suite를 발견해서 실행하지 않고,
[harness_quick.json](harness_quick.json)에 고정한 작은 검사 집합을 실행한다. 결과는 Git에서 제외되는
`runs/harness-quick/<실행 ID>/report.md`와 `report.json`에 남으며 각 검사 시간·통과·실패·오류·건너뜀을 구분한다.
기존 결과를 덮어쓰지 않는다. 빠른 CI 작업도 같은 명령을 사용한다.
개발용 Python 환경과 Node.js가 필요하다. 실제 앱 검사 일부가 Node 테스트 프로세스를 실행한다.

```bash
.venv/bin/python tools/check_harness.py --list
.venv/bin/python tools/check_harness.py --group host
.venv/bin/python tools/check_harness.py --group core --group implementation --group scan
```

| 묶음 | 보호하는 계약 |
| --- | --- |
| `host` | 작업에 맞는 모델 본문 전달, hook과 adapter, 역할 지침, 모델 기준의 다음 세션 조회 |
| `core` | 기본 승인과 명시적 전체 AI 위임, 중요 값의 승인 로그·권한 철회, 적용 전 무쓰기, 충돌·중단 복구, 질문과 초안 처리 |
| `implementation` | 코드·테스트 연결, 실제 테스트와 완료 기록, 실패·낡은 출력·바뀐 파일의 통과 거부, 위임 뒤 전체 게이트 |
| `scan` | 골격의 사람 승인, 근거 파일의 현재 해시, 질문 답변과 모델 반영 |

[test_harness_host.py](test_harness_host.py)는 실제 Core/CLI와 작은 임시 앱을 잇는 통합 검사이며,
[test_harness_runner.py](test_harness_runner.py)는 검사 선택·보고·Git 제외 규칙을 검증한다.
회귀 검사에서 실제 테스트 프로세스를 실행하는 것과 실제 LLM을 실행하는 것은 다르다. 이 명령은 LLM을 호출하지 않는다.
LLM이 모델을 읽고 판단에 사용하는지는 [호스트 행동 평가](../docs/evals.md#빠른-회귀-검사와-실제-호스트-평가)를 별도로 확인한다.
빠른 통과가 전체 suite나 모든 Core 경로의 검증을 대신하지 않는다.

`test_view_renderer.py`와 `test_render_cli.py`는 Node 변경 후 여러 View의 현재 출력,
section 순서·공유 참조·관련 없는 데이터 보존, 언어(en·ko 키 동일, 영어 표에 한글 없음, 같은 `sourceHash`, ko 문서에 `humanize` 영어 라벨 없음), HTML/Markdown escape, 모델 오류·잠금·중단과 복구,
문서 출력 경로의 대소문자/링크, 쓰기 실패 및 설치된 CLI의 UTF-8 출력을 확인한다. 간결 Markdown(`--compact`)은 내용 보존, 목차·앵커·배지·ID 없음,
결정성, 같은 `sourceHash`, 공유 Node 줄과 자리표시, 최소 escape 표, 닫히지 않는 backtick·끝 `\`의 escape(상태 전이 줄의 뒤 code span이 그대로), `--format html`과의 조합 거부(`INVALID_INPUT`)를 확인한다.

[test_generated_docs.py](test_generated_docs.py)는 생성 문서를 확인한다. `MarkerTests`: 표지 문법과 `invalid` 까닭. `GeneratedRenderTests`: 간결 렌더·첫 줄·결정성,
`.claude/rules` frontmatter(순서 유지 합집합, 문자열 하나는 패턴 하나, 산문·잘못된 glob은 빠짐, 쓸 glob이 없으면 `invalid`), HTML head의 첫 줄. `DocStateTests`: 8상태(옛 생성본은 `stale`,
표지 전 관찰은 기준선이 아니라 `unwritten`).
`WriteTests`: `unwritten` 교체 뒤 관찰 1건, `unrecorded`는 기록만, 폴더 생성, `edited` 거부와 `--reason` 저장(필요 없을 때는 저장 안 함), loop 모드 거부,
AI decider의 `aiDecision`이 `inspan decisions`에 보임, 판정 뒤 바뀐 파일 거부, 쓴 뒤·`unrecorded` 기록 전에 바뀐 파일은 관찰 없이 거부, 권한 비트 유지와 새 파일의 umask, 호출 전체 거부(`INVALID_MODEL` 등), `--docs`는 `current`를 건너뜀, `orphan` 거부.
권한 검사는 운영체제가 실제 지원하는 비트를 비교하며, `fchmod`가 없는 환경의 경로 기반 권한 설정과 권한 설정 실패 시 descriptor 닫기·임시 파일 정리·기존 문서 보존도 확인한다.
`ObservationPathTests`: 단일 기록 `GENERATED_DOC`, 묶음 `skipped`, `change_set_targets`·`observe_change_set` 제외. `ApprovalTests`: 표지 부여·변경·해제는
balanced에서 `artifact_change`(why에 경로와 View), 표지 없는 무결합 등록은 자동, AI decider에서 decidable. `CompileTests`: `GENERATED_DOC_INVALID` 네 경우.
`RenderCLITests`: `render --doc` 실행과 옵션 조합 거부.

`test_gui_api.py`·`test_gui_server.py`·`test_gui_overview.py`·`test_gui_export.py`는 GUI 조회가 직접 Core 호출과
같은 결과를 내는지, 스냅샷 캐시·잠금 미보유·상태(ok/busy/recovery_required), Host·Origin·토큰 검사와 보안 헤더,
CLI와 같은 오류 코드(없는 ID만 404), 저장이 `inspan render/report --out`과 같은 바이트이며 기존 파일·관리 경로를 거부하는지
확인한다. `StartupBurstTests`는 연결 수락 루프가 시작되기 전에 들어온 GET 요청 12개가 모두 정상 응답과 시작 토큰을 받는지 확인한다.

`test_gui_review_sessions.RouteTableTests`는 잘못된 Host·Origin·토큰을 가진 쓰기 요청에 본문 길이만 선언하고,
본문을 읽기 전에 정확한 403 응답을 보내는지 검사한다. 거부 조건·경로별로 결과를 남기며 파일·세션 보존과 정상 출처의 쓰기도 확인한다.

`test_report_renderer.py`는 두 형식의 섹션·숫자 일치, 어떤 변경에도 바뀌는 `sourceHash`, escape, 잠금·복구 gate,
다이어그램(Node마다 링크, 색 리터럴 없음), 줄인 그림의 설명이 GUI 첫 탭의 이름(연결)을 말하는지를 고정한다. `test_graph_layout.py`·`test_gui_tokens.py`는 결정적 열 배치와
색 원본·대비·생성 파일 일치를 고정한다. `src/inspan/gui/static/tests/*.test.mjs`(`node --test "src/inspan/gui/static/tests/*.test.mjs"`)는
조회 재시도 정책(`api`), Node 내용 표시(`content`), 문서 미리보기와 저장 명령의 일치(`docs`), 기능별 추적의 강조·행렬 개수와 레이어 구조 막대(`overview`), 하네스 수치, 첫 탭에 지도의 요소가 남지 않았는지와 `index.html`에 없는 요소를 모듈과 CSS가 찾지 않는지(`flow`), 업무 단계의 레인 순서·정거장 글·재생 순서·기대는 Node 묶음·경로·옆 패널 범위(`steps`), 깨진 레코드의 이름·목록 묶음과 유효 모델이 필요한 조회의 빈 사유(`broken`), 패널 크기와 저장 상태 복원(`panels`), 두 언어 문자열 집합과
`index.html` 키(`strings`)를 검사한다.

`test_gui_steps.py`는 `/api/steps`가 단계 모양(문자열·객체·`{items}`·목록·없음)과 상태 머신을 정거장으로 읽고, `watchPaths`·`nodePath`가 단계를 가리킬 때만 링크·파일을 그 단계에 붙이며, 모양이 틀린 레인과 깨진 L1 레코드는 `broken` 레인이 되고 나머지는 그대로인지, 기대는 Node(`dependents`)가 거리별로 confirmed Edge만 따라 다른 레인에 들어가지 않고 Node마다 한 줄인지 확인한다. 단계별 목록(`stepDependents`)은 테스트가 Edge 파일에서 직접 구한 폐포와 단계마다 같아야 하고, 단계만 못 읽는 레인은 링크·파일·L3 흐름·다음 레인을 그대로 가지며, 깨진 레코드 레인은 따라가지 못한 Edge 수를 싣는지도 본다.

`test_gui_search.py`는 통합 검색(`/api/search`, `gui.search`)을 고정한다. content는 키가 아니라 값(문자열·숫자 잎)만 찾고, 모든 단어가 든 행이 일부만 든 행(`partial`)보다
앞이며 `total`·`partialTotal`·`more`가 맞는지, 점수(key 일치 8·제목/파일 이름/구역 제목 5·단위 이름 4·summary/경로 3·content 값 1)와 같은 점수의 순서,
클래스 이름으로 등록 파일과 바인딩된 Node(관계·status)를 찾는지, NFD로 친 한글과 NFD 경로가 맞는지, snippet이 120자 안에서 일치 위치를 가리키는지
(casefold로 길이가 바뀌는 글자, 줄바꿈 포함), `kind` 쪽 넘김과 `layer` 필터, 잘못된 파라미터 거부, 검색 표를 모델 generation마다 한 번만 만드는지,
장부가 사라져도 Node·파일 묶음은 답하고 구역 묶음만 `available: false`인지 본다. `search.test.mjs`는 강조 조각(코드 포인트 단위), 묶음 줄 구성
(구분선·더 보기·펼침·최근), 옛 결과 잠금(`ResultGuard`: 글자가 바뀐 뒤의 Enter는 새 결과에만 적용), 최근 Node 저장(저장소가 막혀도 동작)을 검사한다.

`test_gui_review.py`는 검토 큐의 읽기 쪽(`/api/find?kind=suggested_edges`, `/api/review/summary`, `/api/review/edges/{id}`, `gui.review`)을 고정한다.
일곱 정렬 키가 하나씩 순서를 가르는 모델에서 기대 순서와 같은지(키마다 그 키만 뒤집은 정렬과 다름), 같은 스냅샷에서 다시 물어도 같은지, 한 쪽이 50행이고
쪽 사이에 겹침·빠짐이 없는지, 영향 이득이 정의(그 Edge 하나만 확정으로 바꾼 `ModelQuery.impact`와 지금의 차)를 따로 계산한 값과 같은지, 반대 방향 쌍이
서로의 Edge ID·상태·순환 여부를 싣는지, `queue`는 제안만 `rejected`는 거절만 담고 `deferred`·`batched`는 비는지, `pair`·`type`·`node` 좁히기와
잘못된 인자(400)·없는 Node(404), 레인 수치와 진행·차례, 검증 실패와 확정 순환(Node·Edge ID 포함) 때의 `canPrepare` 거짓, Edge를 만든 ChangeSet 찾기,
`--ledger`가 있을 때만 나오는 구역과 대체 근거(코드는 파일·단위 이름까지), 읽을 수 없는 장부가 요청을 실패시키지 않는지, 순서와 이득을 스냅샷마다 한 번만
계산하는지, 라우트 표에 GET 셋만 늘고 쓰기 라우트는 그대로인지, 세 라우트를 부른 뒤 `.inspan`(`cache/` 제외)의 바이트가 같고 `design/gui/`가 없는지 본다.
요약만 부르면 `ModelQuery.impact`를 한 번도 부르지 않는지, 목록보다 근거 요청이 먼저 와도 이득을 한 번만 계산하는지, 첫 요청 여럿이 한꺼번에 와도
순서를 한 번만 만드는지, 모델이 바뀐 뒤 전에 보인 행의 이득·`fillsEmpty`·자리가 새 값인지(이전 스냅샷의 표를 버림)도 본다.
`ClosesCycleTests`는 행의 `closesCycle`을 Core와 견준다: 행마다 그 Edge 하나를 확정하는 Proposal을 `compile_proposal`에 넣어, 참인 행은
`new confirmed dependency cycle`로 거부되고 거짓인 행은 통과하는지(되돌아오는 길이 두 Edge 이상인 경우, 곧바로 되돌아오는 확정 Edge, 다른 유형의 길,
`related_to`, 제안 Edge만 지나는 길, 거절된 Edge), 그 표지가 이득과 자리를 바꾸지 않는지, Node마다 영향 탐색이 스냅샷에 한 번인지 본다.
그 밖에 행과 근거의 revision, 240자 reason의 `reasonTruncated`, `rejected` 보기의 `gui.cli`, 되풀이한 인자의 첫 값, 빈 보기에서도 404인 없는 Node와
400인 깨진 Node, 검증 실패를 확정 순환보다 먼저 알리는지, 구역을 가리키지 않는 `sourceRefs`에는 대체 근거를 주지 않는지, 공백뿐인 `sourceRefs` 항목,
읽지 못한 장부를 기억하지 않는지(`--root` 폴더가 잠깐 없던 경우), `appliedAt`이 없거나 같은 ChangeSet 가운데 어느 것이 만든 것으로 잡히는지를 고정한다.
`ContractTests`는 작은 모델 넷에서 실제 라우트를 HTTP로 불러 응답의 꼴을 `src/inspan/gui/static/tests/review-contract.json`의 표본과 양쪽으로 견준다
(필드 이름, JSON 타입, null이거나 빠지는 경우, 늘 있는 필드). 인자와 상수도 그 파일의 값과 서버의 값을 견준다. 화면 테스트(`review.test.mjs`)의 대역 서버가
같은 표본에서 응답을 만들고 화면이 표본에 없는 필드를 읽으면 실패하므로, 응답을 바꿀 때는 표본을 먼저 고친다.

`test_gui_focus.py`는 연결 탭의 두 라우트(`/api/focus/node/{id}`, `/api/focus/node/{id}/group`, `gui.focus`)를 고정한다.
수는 모두 레코드 파일을 직접 읽어 센 값과 견준다(`Records`: `gui.focus`도 `ModelQuery`도 쓰지 않는다). 묶음마다의 전체·확정·제안 수와 Edge 유형별 수,
판정 줄의 관계·상태별 바인딩 수, `condition`이 붙은 파일의 implements·verifies 바인딩 수(`conditioned`: 파일이 아니라 바인딩을 세고 다른 관계는 세지 않는다), 검토 수, 거절된 Edge 수가 그렇다. 판정 줄의 표시 셋은 Core와 견준다: `isolated`는 `design_overview.collect`의 `relations.isolated`,
`suggestedOnly`는 품질 점검의 `node.suggested_only`, `missing`은 `implementation.nodes`와 Config `implementation.layers`다.
방향(위쪽은 기대는 곳, 아래쪽은 기대 오는 곳), `related_to` 한 묶음, 묶음과 행의 순서, 두 라우트의 같은 순서, 실선과 점선, 묶음에 들지 않는 것(`left`)을 본다.
상한은 생성한 모델에서 본다: 한 Node에 층마다 양쪽으로 이웃 60개와 파일 320개를 건 모델(Node 961개)에서 본문이 16,384바이트 이하이고 묶음 20개, 묶음마다 6행 이하인지,
글자를 먼저 줄이고 행을 나중에 줄이는 차례가 계약과 같은지, 줄인 제목은 앞을 남기고 줄인 경로는 뒤를 남기는지, 행을 줄여도 폴더 행이 모든 파일을 담는지,
펼친 묶음이 한 쪽 50행이고 쪽들이 묶음을 빠짐없이 한 번씩 덮는지, 쪽마다 요청한 `offset`과 `limit`을 그대로 말하는지 본다.
파일 행의 `nodePath`도 본다: 같은 파일의 같은 단위를 한 Node의 두 부분에 건 바인딩이 `nodePath`만 다른 두 행인지, `nodePath`가 없는 바인딩이 null이고 먼저 오는지,
120자를 넘는 값이 뒤쪽을 남기고 `…`로 시작하는지, 순서가 줄이기 전 값을 따르는지, 그런 파일이 섞인 묶음도 쪽들이 빠짐없이 한 번씩 덮는지, 묶음의 수와 판정 줄이 그대로인지, 어느 응답에도 단위의 위치가 없는지 본다. 그 모델의 모든 Node와 묶음 예제(`tests/fixtures/todolist`)의 모든 Node도 상한 안에서 맞는 수로 답해야 한다.
폴더 묶음은 계약 파일의 예 20개와 같은 답을 내는지, 행 수가 1에서 44까지 무엇이든 모든 파일을 한 번씩 담는지, 경로를 `/`로만 나누는지 본다.
인덱스는 스냅샷의 첫 Focus 요청이 만들고 모델이 바뀐 뒤에만 다시 만드는지, 다른 라우트가 만들지 않는지, 만들다 실패하면 남기지 않는지 본다.
파일 행은 경로와 단위 이름만 싣는지 본다: 예의 단위 하나에 위치(locator) 글을 주고 그 글이 어느 응답에도 없는지를 값으로 견준다.
라우트 쪽은 잘못된 인자(400, Node를 찾기 전에 검사. `offset`은 1,000,000,000까지 받고 그 위는 거절한다)와 ID, 깨진 Node, Host·Origin·토큰 거부가 `/api/nodes/{id}`와 같은지, 응답 헤더, 요청 뒤에 `.inspan`의 바이트가 그대로인지,
장부 없이 띄운 서버의 첫 화면 값이 `focus`인지를 본다. `ContractTests`는 실제 라우트의 답을 `src/inspan/gui/static/tests/focus-contract.json`의 표본과 양쪽으로 견주고
(필드 이름, JSON 타입, null이거나 빠지는 경우), 그 파일의 값과 인자가 서버와 Core 스키마의 것인지, 오류 표본이 라우트의 답과 같은지 본다.
화면 테스트는 같은 파일을 `focus-contract.mjs`로 읽는다(`focus-contract.test.mjs`가 그 모듈을 고정한다).
`groups.test.mjs`는 화면의 폴더 묶음(`groups.mjs`)이 계약 파일의 예와 같은 답을 내는지, 묶음을 40개 이하로 자르는지, 자식이 하나뿐인 사슬을 합치는지, 나머지 묶음이 담은 폴더 수와 파일 수를 말하는지, 묶음의 수를 더하면 받은 행 수와 같은지, 대소문자만 다른 경로와 폴더 없는 경로와 한 폴더의 파일 1,000개를 본다.
`focus.test.mjs`는 연결 화면(`focus.mjs`)을 대역 DOM에 세우고, 계약 파일대로 답하는 대역 서버(`focus-standin.mjs`)에 묻게 한다. 대역 서버는 계약에 없는 요청과 값, 표본에 없는 필드를 읽는 것을 결함으로 모으고 테스트는 결함이 없어야 끝난다. 보는 것은 판정 줄이 응답의 수와 표시를 그대로 보이는지, 묶음마다 6행과 `+N ▸`, 펼친 묶음이 하나뿐인지, 계약의 가장 큰 응답에서 묶음 하나를 펼쳐도 행 170개와 선 20개를 넘지 않는지, 실선과 점선, 상태를 색으로 알리지 않는지(연결 화면의 CSS에 상태 색 토큰과 애니메이션이 없다), 코드 묶음의 순서와 파일 행(경로와 단위 이름만), `검토 ›`가 제안이 있는 묶음에만 있고 계약의 주소를 여는지, 걷기(주소, 이력 항목 하나, 관계와 방향을 적은 길), 다른 곳에서 연 Node의 새 길, 길의 걸음과 Alt+←가 한 걸음인지, 길 20걸음과 접힌 걸음, 늦게 온 답과 늦게 온 실패(떠난 Node, 떠난 묶음)를 버리는지, 모델에 없는 Node, 실패한 읽기와 다시 시도, 「모델이 바뀌었습니다」 뒤의 다시 읽기, 대상이 없는 탭(검색과 최근 Node 8개, 요청 없음), 키보드가 가는 자리, 표시 둘(「제안만 있음」, 「고립」)의 툴팁이 서버의 규칙을 그대로 말하는지, 빈 채로 온 쪽이 범위 대신 행이 없다고 적는지, 길에 지도로 가는 링크가 없는지다. 첫 화면 값과 별칭 주소 `#flow`·`#explore`가 가는 곳(없음, Node, 파일, 그 밖의 글자 넷)과 그 주소를 이력에 더하지 않고 바꾸는지는 `wiring.test.mjs`가 `wiring.mjs`의 함수(`landingAddress`, `addressOf`, `movedAddress`)로 본다. 렌즈, 카드의 사다리, 도달 렌즈, 도달 목록과 업무 목록은 `lens.test.mjs`가 대역 서버 `lens-standin.mjs`(도달 하나에서 모든 사다리와 목록을 만들어 수와 목록의 `total`이 같다)로 본다. 규칙 범위 렌즈와 파일 화면, 그 입구(규칙 목록의 행, 파일 행, 어기는 파일, 검색의 파일 행)와 별칭 파일 주소, 늦게 온 답은 `scope.test.mjs`가 본다. 끊김의 검토 입구(`#review/reach/…`)는 `review.test.mjs`가 본다. 어느 모듈도, 첫 탭의 어느 주소도 모든 Node를 한 번에 묻지 않는지는 `first-load.test.mjs`가 본다. 좁은 창(1023 px 이하)의 버튼 셋이 저마다 자기 부분을 보이는지도 `wiring.test.mjs`가 본다(`index.html`의 버튼 이름과 `app.css`의 규칙 하나가 같은 이름을 쓰는지, 그 규칙의 세 선택자가 붙어 있는지).
탭 버튼이 이력에 적는 항목과 탭 버튼의 연결도 `wiring.test.mjs`가 `wiring.mjs`의 함수(`writeTabEntry`, `wireTabs`)로 본다. 전체 플로우의 제안 Edge 버튼과 제안 수가 검토 탭을 여는지는 `overview-issues.test.mjs`가, Node의 빈 큐가 적는 문장은 `review.test.mjs`가 본다.

`test_gui_home.py`는 `/api/home`과 `/api/find`의 목록 아홉 가지(`gui.find`)를 고정한다. Home은 모델이 어떻든 96칸과 런처 7개인지,
Home의 모든 수가 그 수가 여는 목록의 `total`과 같은지 본다. 수는 집계 함수와 따로 레코드 파일을 직접 읽어 센 값과도 견준다(`Counts`: `gui.find`도 `ModelQuery`도 쓰지 않는다).
층 칸의 방향(행의 Node가 기대는 층), 연결이 아닌 것(거절된 Edge, 자기 자신을 잇는 Edge, 끊긴 Edge, 깨진 레코드)과 `related_to`가 칸에 들지 않는 것,
`—`의 수가 Core가 기대를 정한 칸에만 있는 것(Config `implementation.layers`를 바꾼 경우도), `condition`이 붙은 파일을 implements·verifies에서 세지 않는 것,
행 막대의 네 수가 그 층의 Node 수를 나누는 것, 깨진 레코드 행의 칸에 수가 없는 것, 칸의 검토 입구가 검토 큐의 수와 같은 것(보류와 열린 배치를 뺀다),
문서 런처가 대응표의 구역 상태를 세고 장부가 없거나 읽히지 않을 때 이유를 적는 것을 본다.
목록은 쪽들이 목록을 빠짐없이 한 번씩 정해진 순서로 덮는지, 넘치는 쪽을 계약의 차례로 줄이고 상한을 넘지 않는지, 행마다 까닭(`why`)을 싣는지,
Node 행의 표시가 그 Node의 Focus 응답과 같은지, 빈틈 목록에 든 것이 Focus의 표시와 같은지, 규칙 행의 판정 수와 파일 목록이 `rule_scope.files_for_rule`과 같은지,
목록 머리의 명령을 실제로 돌린 출력이 그 목록의 수를 내는지, 전체 플로우의 수와 `ids` 목록이 같은지 본다.
집계는 스냅샷마다 한 번 만들고 모델이 바뀐 뒤에만 다시 만드는지, Home이 규칙과 파일을 맞춰 보지 않는지, 다른 라우트가 집계를 만들지 않는지, 만들다 실패하면 남기지 않는지 본다.
라우트 쪽은 모든 인자의 적대적인 값(400, 파일에 닿지 않는다), 없는 ID와 깨진 규칙 레코드, Host·Origin·토큰 거부가 다른 GET 라우트와 같은지,
요청 뒤에 저장소의 바이트가 그대로인지, 이 단계가 GET 라우트 하나만 더했는지를 본다.
상한은 생성한 모델에서 본다: 층마다 Node 130개, 200자 한글 제목, 300자 경로, 규칙 221개, 파일 760개인 모델에서 Home 본문이 16,384바이트 이하이고
모든 목록 쪽이 50행과 65,536바이트 이하인지, 그 모델에서도 수와 목록, 규칙 판정, 빈틈이 맞는지 본다.
`ContractTests`는 작은 모델 넷에서 실제 라우트의 답을 `src/inspan/gui/static/tests/home-contract.json`의 표본과 양쪽으로 견주고(필드 이름, JSON 타입, null인 경우),
그 파일의 값과 인자가 서버의 것인지, 오류 표본이 라우트의 답과 같은지 본다. 화면 테스트는 같은 파일을 `home-contract.mjs`로 읽는다(`home-contract.test.mjs`가 그 모듈을 고정한다).

`test_gui_pending.py`는 승인 대기 카드(`/api/pending`, `gui.pending`)를 고정한다. `<app>/design/`과 한 단계 아래 폴더의 prepared 요청만
링크를 따르지 않고 읽는지, 요청마다 요약·작업 수·승인 여부와 복사할 한 줄(승인이 필요 없으면 바로 `apply`)이 나오는지, 적용된·낡은(지금 모델에서 그대로 다시 만들어지지 않는)·
읽지 못한 파일은 목록에서 빠지고 이유별 수로만 남는지 본다. 상한은 적용되지 않은 파일 수(`READ_FILES`)로만 세므로 적용된 파일이 쌓여도 더 오래된
대기 요청이 밀려나지 않고, 한 답이 새로 읽는 바이트(`READ_BYTES`)를 넘으면 `cut`으로 멈추고 다음 답이 이어 읽는지, 아무것도 쓰지 않는지도 본다.
`pending.test.mjs`는 카드가 기다리는 것이 없으면 그려지지 않고, 일부만 살핀 폴더(`cut`)는 목록 없이 그 사실을 적는 줄로 그려지며, 낡은 파일만으로는
그려지지 않는지, 요청 줄의 순서와 늦게 온 답을 버리는지 본다.

`test_gui_approve.py`는 승인 대기 카드의 검토 패널과 사람의 결정(`/api/pending/item`, `POST /api/pending/apply`·`/reject`, `gui.approve`)을 고정한다.
패널 답의 쉬운 요약·승인 이유·승인 파일 상태·`canAct`·`blockedBy`·`canReject`, 확인한 requestHash가 다르면 `REQUEST_CHANGED`, 더는 기다리지 않으면
`NOT_PENDING`, 승인 기록(`approvedVia: gui`)의 배타 생성과 사람이 남긴 같은 요청 승인의 재사용, 다른 파일은 `APPROVAL_EXISTS`(덮어쓰지 않음),
거부 기록과 그 요청이 목록에서 빠짐, 거부 기록이 있으면 승인이 필요 없는 요청과 같은 이름으로 다시 준비한 요청도 목록에서 빠지고 터미널
`apply`·`change`가 `APPROVAL_REJECTED`로 멈추며 기록을 옮기지 않는지, 이름 없는 거부 기록도 같은지, 함께 쓰는 `approval.json`의 거부는 그 요청만
막는지, erasure·repair의 `TERMINAL_ONLY`, 브라우저 검사, `--read-only`를 본다.
`pending-review.test.mjs`는 패널의 버튼·확인 단계·거절 문구와 `canReject`가 거짓이면 「거부」를 그리지 않는지 본다.

`test_gui_structure.py`는 구조 탭(`/api/structure…`, `gui.structure`)을 고정한다. 흐름은 앞 흐름 뒤에 위에서 아래로 놓이고, 흐름 상자의 수(단계와
기대는 Node 유형별)는 그 수가 여는 목록(`/api/structure/flow/{id}/rests`)의 `total`과 같으며(`RestsTests`), 하위 흐름·흐름 밖 Node·레인 없는 모델·
층과 type 목록·깨진 레코드·없는 흐름/층/type/박스, 쪽 넘김, 큰 모델에서의 바이트 상한, 스냅샷마다 한 번만 만드는 색인을 본다. `structure.test.mjs`는
주소(`#structure/rests/…` 포함), 단계 차트와 흐름 지도 화살표(suggested 점선), 수가 여는 목록, 두 언어 문자열, 없는 대상의 알림과 단계 박스 접기를 본다.

`test_rule_scope_query.py`는 `rule_scope`의 모델 조회 함수 셋(`rules_for_path_query`, `files_for_rule_query`, `scope_index`)을 고정한다. 저장해 둔 `rules`의 출력 33개
(`tests/fixtures/rule-scope/rules-output.json`: 여섯 규칙과 파일 열한 개의 목록, 규칙별, 경로별 출력)와 지금 출력이 프로세스 안에서도 CLI에서도 바이트 단위로 같은지,
공개 함수(`rules_for_path`, `files_for_rule`)와 `_query` 함수가 같은 답을 내는지, `scope_index`가 규칙과 등록 파일을 한 번만 맞춰 보는지 본다.

`test_task_context.py`는 `inspan context --task`(Core가 작업 글에서 고르는 Node)를 본다: 한국어 조사·어미를 뗀 용어, IDF 가중 점수와 글에 적힌
key 가점, deprecated 제외, 확인된 이웃(related_to 제외)과 내용 예산, `context NODE`가 루트 내용부터 채우는지, CLI 거부와 읽기 전용,
그리고 `hook claude-prompt`·`claude-session-start`가 파일을 쓰지 않고 맞는 Node가 없거나 프로젝트 밖이면 조용한지.
`test_session_start.py`는 NODE 없는 `inspan context`(세션 시작 묶음, `report/session_start`)를 `rules_fixture`로 본다: 각 부분이 대신하는 명령(`config --summary`, `rules`의 deprecated 아닌 규칙, `types`의 type 이름, `open-items --summary`)과 같은지, 텍스트가 4 KB 아래인지, `--path`·`--node`가 파일의 규칙·연결과 Node의 content 모양을 더하는지, 다른 형식의 옵션과 잘못된 범위를 거부하는지, 끝 줄 `Details when needed:`가 `schema proposal --example`과 `types --content TYPE`을 먼저 적는지, 중요 값이 있는 Node가 있으면 `important keep` 줄이 붙는지, `--summary`가 색인과 수를 두고 목록을 빼며 `--format json`과 함께면 거부되는지. 목록 명령(`list`·`edges`·`views`·`artifacts`)의 기본 출력이 정체·상태·한 줄 요약이고 남긴 필드가 `--details`의 전체 문서와 같은 값인지도 본다.
`NodeIndexTests`는 묶음의 Node 색인이 `list`의 Node를 모두 key·층·type·제목·lifecycle로 담고 제안 Edge가 `edges --status suggested`와 같은지,
`x-important` 경로와 값(`PATH=VALUE`, 긴 값은 `VALUE_CHARS`로 자름)과 긴 제목 자르기, 바이트 예산을 넘는 모델에서 범위 Node가 먼저 남고 층마다 몫이 있으며 남은 수와 명령을 적는지 본다.
`artifacts --path`가 파일 3개 이하면 기본 출력에 `units` 문자열이 붙고 그보다 많으면 붙지 않는지도 본다.

`test_cli_read_fixes.py`의 `GuessedCommandTests`는 세션이 추측해 실패했던 명령 꼴을 본다: `get`이 View ID와 `--details`를 받고 없는
`chg_`·`a_`·`v_` ID에 맞는 명령을 적는지, `trace`·`diff`에 준 Node가 `log --node`를 적는지, `log NODE`가 `--node`와 같은지,
`types --content TYPE…`(여러 type을 한 번에), `context NODE --details`, 기본 예산을 넘는 Node의 `context NODE`(`maxCharsRaised`), `implementation-check --format json`, 사용법 오류의 하위 명령 usage와 `hint:` 줄, 한 단어로 합쳐진 옵션의 `INVALID_INPUT`(옵션 이름이나 `--` 부분이 있을 때만. `--reason=값 공백`, `--project=/a b/app`, 값 둘을 받는 옵션의 두 번째 값은 통과).

`test_rule_checks.py`는 규칙 검사(`content.checks`)를 WMS 같은 임시 프로젝트(한글 리터럴·색 hex check, locale·테스트 제외)로 본다:
Proposal 검증(중첩 반복 거부, 범위 없는 check, 원문 복사 경고 면제), 줄 단위 hit·`unless`·주석 무시, known·contradicts·cleared 분류와 `--suggest-out` 초안,
check 해시 캐시(바뀐 check만 다시 검사), 기준 커밋과 비교한 `introduced`와 implementation-check `rule_violation`, CLI·drift·open-items `rules`·편집 hook,
그리고 check가 없는 프로젝트의 출력이 그대로인지.
`NativePathTests`와 `test_lag_surfaces.NativeCommandPathTests`는 Windows 경로를 구성해 Git 밖 파일 탐색과 Bash glob 비교가 `/` 경로를 사용하는지 검사한다.
`test_design_lag.EditTests`는 절대 경로로 편집한 파일에서도 설계 지연을 찾는지 확인한다.

`test_check_distribution.py`는 `tools/check_distribution.py`가 wheel에서 찾을 GUI 데이터 파일 목록(`gui_data_files`)을 고정한다:
`__pycache__`·`*.pyc`(import나 다른 Python 버전의 `compileall`이 남긴 것), Python 모듈, `static/tests/`는 목록에 없다.
설치본으로 다시 도는 테스트(`wheel_journeys`)는 CLI를 자식 프로세스로 띄우는 것(`CLI`·`execute`·`init_unbound`에 직접, 도우미·`setUp`을 거쳐 닿는 것)뿐이다.
배포 검사는 wheel 메타데이터와 `__version__`의 일치, 콘솔 스크립트와 `python -m inspan`의 정확한 버전 출력도 확인한다.
`--wheel PATH` 또는 `--dist-dir DIR`로 지정한 wheel은 재빌드하지 않고 검사한다. 두 선택지의 배타 조건,
없는 파일·wheel이 없거나 여러 개인 폴더의 거부, 주어진 wheel을 실제로 설치하는지도 검사한다.

상대 경로는 임시 프로젝트 안에서 만들고, 작업 폴더를 벗어나도 wheel의 절대 경로를 유지하는지 확인한다.
체크아웃과 시스템 임시 폴더가 서로 다른 Windows 드라이브에 있어도 두 드라이브 사이의 상대 경로를 만들지 않는다.

`--upgrade-from GIT_REF`를 주면 해당 Git ref의 wheel로 프로젝트와 변경 이력을 만든 뒤 현재 wheel로 업데이트해 조회·복구 진단·추가 변경을 확인한다.
`tools/check_tracked.py`는 `src`·`schemas`·`agents`·`adapters`·`docs`의 미추적 파일을 경고만 하고, Git 밖에서는 건너뛴다.

`test_release_ci.py`는 임시 Git 저장소와 가짜 GitHub 응답으로 PyPI 배포의 Core CI 근거를 확인한다.
자동 배포는 지정한 Core 실행이 성공하고 배포 커밋이 그 실행의 커밋과 정확히 같아야 한다.
수동 배포는 최근 main 실행이 성공하고, 테스트한 커밋이 조상이며 Core 입력이 같을 때만 통과한다.
Linux·macOS·Windows × Python 3.10·3.14의 전체 검사 job 여섯 개가 모두 성공해야 한다.
일부 환경의 축소 검사나 건너뛴 job은 전체 검사 성공으로 인정하지 않는다.
README·가이드·로고만 바뀐 후속 커밋은 통과하지만, Core 경로의 수정·삭제·경로 밖 이동, 비조상 커밋,
누락·실패·실행 중 결과와 다른 저장소·워크플로의 실행은 거부한다. 최신 실패를 과거 성공으로 대신하지 않으며,
Core 워크플로의 push·pull_request 경로 목록과 배포 검사 목록이 같은지도 확인한다.

`test_prepare_release.py`는 PyPI의 현재 버전 조회를 가짜 응답으로 검사한다. 이미 게시된 버전은 건너뛰고,
404만 미게시로 판정하며, 잘못된 응답·네트워크 오류는 배포 가능으로 처리하지 않는다. 수동 입력 버전은 패키지 버전과 같아야 한다.

`test_ci_plan.py`는 문서만 바뀐 경우의 축소 검사, 일반 소스 변경의 Linux 전체·다른 OS 핵심 검사,
저장·플랫폼·패키징 변경의 여섯 전체 검사를 구분한다. push에 여러 커밋이 있거나 파일을 Core 밖으로 옮겨도
전체 변경을 보며, PR은 merge base와 비교한다. 초기 push·없는 기준 커밋·체크아웃 불일치·알 수 없는 경로는
전체 검사를 선택하고, 수동 Core 실행도 항상 전체 검사다.

일반 변경의 macOS·Windows job은 명령 파싱, 출력된 명령의 경로·인용과 재실행, 문자 인코딩,
파일 쓰기와 Git·CLI 동작을 검사한다. 전체 검사 job은 같은 사전 검사를 따로 반복하지 않는다.
모든 플랫폼 job은 한 번 빌드한 같은 wheel을 설치하여 검사한다.

`test_broken_records.py`는 `project_support.broken_project`(todolist 복사본에 깨진 레코드)로 조회가 깨진 레코드를 따로 보이고
(`brokenRecords`, `BROKEN_RECORD`, `incomplete`, 보고서·렌더 자리표시, 모든 GUI GET 200) 쓰기는 거부하며, 진짜 `KeyError`는 `INTERNAL_ERROR`인지 확인한다.
JSON 잘림·id 없음·title 없음 각각에서 `validate-proposal`은 종료 코드 1과 깨진 경로를, `compile`은 `COMPILE_ERROR`와 `inspan validate` 안내를 내는지도 본다.

`test_validation_report.py`는 검증 보고를 고정한다. 수정·생성·전환·삭제·휴지통 복원·rollback이 쓴 live Node만 나열하고 Config 연산은
모든 live Node를 나열하는지, `coverage` 개수 합이 live Node 수인지, 어떤 보고서에도 없는 Node의 소거가 새 저널 바이트를 바꾸지 않는지, 나열된 Node·후보의
소거가 행·`reviewNodeIds`만 지우고 개수는 남기는지, 보고 스키마 검사(빠진 `coverage`, 0인 `nodeCount`, 모르는 `listed`)와 모르는 버전 거부를 본다.

`test_impact_hops.py`는 영향 경로(`impactHops`)를 고정한다. 무작위 그래프(순환·재연결·watchPaths·Edge 변경 source)에서
`compute_impacts`의 후보가 동결한 후보별 계산 [`impact_oracle.py`](impact_oracle.py)와 같고, hop 합집합이 그 계산의 합집합과 같으며 후보 경로가
그 목록을 포함하는지(chain·fanout은 같음, comb는 선형) 본다. 후보 없는 계획에 hop이 없는지, rollback 기록이 요청의 hop을 얻는지, hop 잃은 계획의 명시 목록,
hop을 후보별 목록으로 바꾼 요청의 `PRECONDITION_CONFLICT`, 고치거나 위조하거나 정렬되지 않은 hop 거부,
trace·`--route`·영향 검토 후보·log·validate·소거도 확인한다.

`test_repair_storage.py`는 [복구](../docs/repair.md)의 저장 형식을 고정한다. 손으로 만든 committed repair 저널로
repair 앞의 ChangeSet·manifest가 바이트 그대로 읽히는지, repair 연산의 모양 검사(경로 = 대상 파일, 대소문자 포함, prepare도 거부)와
모르는 버전 거부(지원 버전 안내), 다른 버전으로 바꾼 ChangeSet·manifest 거부, `log`·`trace`·`diff`·GUI 이력의 `{opaque, byteHash}` 표시, 바꾼 Edge·View before를 옛 끝점·소속으로
쓰지 않음, 다른 버전 ChangeSet 파일을 이력 조회가 거부하는지, repair ChangeSet을
validate와 이력이 읽는지, 인덱스가 repair 쓰기를 싣고 두 번 복구·baseline 복구 뒤 update에도 저널 순서의 마지막 쓰기가 하나인지, 중단된 쓰기 복구가 깨진
바이트를 그대로 되돌리는지, rollback 거부와 소거가 opaque before를 decode하지 않는지, `schema_directory()`가 `schemas/`를 가리키고 `pyproject.toml` package-data가 바로 아래 JSON 파일을 담는지 확인한다. repair
`targetId`·`path`의 id 패턴(경로 이동·NUL·비ASCII 거부), 목록·객체 `schemaVersion`이 TypeError 없이 모르는 버전인지도 본다.

`test_repair_engine.py`는 repair 실행을 실제 prepare/approve/apply로 고정한다. 시작 검사 완화의 범위(repair 없는 요청은
그대로 거부, 다른 깨진 레코드·대상 밖 오류 거부, 연쇄 오류 허용, 사라진 파일은 대상이 아님, 최종 검사의 중복 key 거부, 섞인 ChangeSet·
깨지지 않은 대상 거부, 중복 key의 손대지 않은 상대), 바이트·마지막 쓰기 전제조건, 저널 값 그대로의 복원, 중복 id·소거 Node 거부,
revision(`"x"`, 큰 외부 값, 2^53 초과 무시)과 경로별 lifecycle, opaque before 저널과 log·trace·diff, 스키마만 깨진 before,
before와 상관없이 마지막 쓰기가 헤드인지, autonomous에서도 명시 승인·Balanced `repair` 사유·`approve --non-interactive` 거부·프롬프트 줄, repair
rollback 거부·repair 이전 `ROLLBACK_CONFLICT`·이후 ChangeSet 보정·`ambiguous` 레코드의 repair가 헤드 하나가 되는지, 중단된 repair의 recover를 본다.
복구 명령 검사는 운영체제의 경로 표기와 shell 인용을 반영하되 인자 값과 파일 이름 규칙을 그대로 비교한다.
`plain_names` 보조 함수는 POSIX·Windows 경로의 생성된 repair 파일 이름만 정규화하고 다른 인자는 보존한다.

`test_repair_restore.py`는 경로 1 저널 복원(`inspan repair <target>`·`--all`)을 실제 approve/apply로 고정한다. title 삭제·
revision `"x"`·큰 외부 revision·JSON 잘림(opaque 저널·log)·id 삭제·잘린 View·잘린 Edge 각각이 저널 값 + 1 revision으로 돌아오고
`validate`가 통과하는지, 여러 대상·`--all`이 한 ChangeSet인지, `--all`의 경로 1 없는 레코드·범위 밖 레코드 거부, 이름 준 대상이 남긴
깨진 레코드의 `INVALID_MODEL`, key·id·경로 중복 병합, 중복 key 상대 제외, `unrecorded`·중복 id·소거·휴지통·모르는 대상·범위 밖·
깨지지 않은 대상·모호한 key를 한 번에 나열하는 `INVALID_INPUT`, 인덱스와 다른 저널·현재 스키마에 맞지 않는 저널, 외부 편집 손실
경고(`droppedEdits`), CLI 왕복(autonomous에서도 승인 필요, `--non-interactive` 거부, 다시 실행하면 `nothing to repair`)을 본다.

`test_repair_proposal.py`는 경로 2(`replace_*` Proposal, `inspan repair --draft-out`)를 실제 compile/prepare/apply로
고정한다. `replace_node`·`replace_edge`·`replace_view` 각각, 외부 편집을 살린 재작성, 저널 값 그대로면 `source: journal`, JSON 잘림의
excerpt, 검토 Node의 draft 강등과 유지, baseline의 key·draft, 관리 필드 이름별 거부, `baseFileHash` 불일치, 깨지지 않은 대상·대상 밖
깨진 레코드·대상 밖 오류·layer 변경·중복 id·결과 모델 오류 거부, 중복 key(상대 거부, 저널 key 유지·새 key 발급), 경로 1+2를 한
ChangeSet에, `--draft-out` CLI 왕복(외부 편집 유지 후 validate·`--check` 통과), unrecorded 대상의 차단 질문, 인자 오류, fixture
Proposal의 compile 결과 형식, 스키마가 repair 연산을 다른 연산과 섞지 않고 그 레코드에 관리 필드가 없는지 본다.

`test_repair_erasure.py`는 repair한 Node의 소거를 실제 repair → 소거로 고정한다. 잘린(opaque)·id 없는 before를 고친 Node의 소거
(항목 `erased`, `beforeOpaque`·`repairs[]` 제거, 원문 바이트 없음, `HistoryQuery.verify`·`load_manifest` 통과), 한 repair로
함께 고친 다른 레코드의 바이트·연산·`repairs[]`·인덱스 연결·diff 유지와 이후 update, 무관한 repair 저널, 오류 있는 모델의 `INVALID_MODEL`,
다른 Node의 repair before에 남은 id(opaque·id 없는 before)·key 필드·Edge 파일에 복사한 Node의 `UNSUPPORTED_OPERATION`, 읽히는 before의
산문 속 id·key와 View before의 id는 허용, 소거 뒤 `--check`·
`inspan repair`·`--draft-out`·`replace_node`·Engine·다시 소거가 모두 거부되는지 본다.

`test_repair_review.py`는 repair 실행·복원·재작성·소거에 걸친 경계 사례를 고정한다. 경로 2의 바꿀 수
없는 필드(key·layer·type·시각·Edge origin)와 대상 id, 시작 검사의 중복 key·rollback 거부와 중복 없는 거부 메시지, 내용이 requestHash와
다른 파일의 approve 거부와 `interactive_tty`가 아닌 repair 승인의 apply 거부, `--check`·GUI·승인 프롬프트·trace의 버려지는 외부 편집,
읽기 경로가 인덱스를 저장하지 않음, 깊은 중첩·짝 없는 서로게이트의 `invalid_json` 복원을 본다.

`test_repair_display.py`는 깨진 레코드의 읽기 표시를 고정한다. quality `not_checked`의 `reason`·`brokenRecordCount`(CLI·overview·보고서 en/ko,
깨진 파일 없을 때 `inspan validate` 안내, `reported`에서 스키마 거부), GUI의 복구 명령(경로 1은 `inspan repair <path>`, 경로 2만이면
`--draft-out`, 중복 id는 사유만, 두 레코드는 전체 명령, 정상 저장소는 키 없음, 인덱스를 못 읽으면 `--check`만),
상세의 명령 순서, 읽기가 저장소(`cache/` 포함)를 쓰지 않고 판정을 한 번만 읽는지 본다. 브라우저 쪽은 `broken.test.mjs`가 본다.

`test_repair_check.py`는 깨진 레코드 감지를 고정한다. 저널 인덱스(경로별 해시, 마이크로초 `createdAt`, 다른 형식·키가 빠진 항목 재생성, 소거 항목 제외),
저널 순서의 마지막 쓰기(`createdAt` 다음 transaction id, 삭제·휴지통 복원·Core 밖 편집 위의 쓰기·분기(`ambiguous`)와 그 뒤 쓰기·baseline에서 쓴 분기·다시 쓴 옛 바이트·커밋 외 저널 제외), `inspan repair --check`의 상태 4종과
복구 경로(중복 id 사본은 discard 경로, 저널과 같은 파일은 원인별 안내), Core가 지운 Edge·휴지통 Node·소거 Node·다른 파일로 옮긴
레코드가 repair 레코드가 아님, 요약할 수 없는 저널 경고, 모르는 버전 레코드, 깨진 Artifact·휴지통·`config.json`도 repair 레코드인지, 종료 코드,
파생 인덱스 말고는 아무것도 쓰지 않고 판정이 manifest를 decode하지 않음을 확인한다. `commands`가 파일 이름을 쓰고 셸 인용되는지,
`errors`가 처음 3개이고 `errorCount`가 전체인지도 본다.

`test_repair_discard.py`는 중복 id 사본 제거(`--discard`, `discard_*`)를 실제 approve/apply로 고정한다. `--check`의
`routes.discard`·남기는 파일, 세 보유 파일, 모두 지우기·남기는 파일·정상 파일 거부, 내용이 다른 사본의 경고·위험·승인 표시, 저널 삭제 뒤
사본, `--all`은 지우지 않음, 소거 사본 거부, replace와 섞은 Proposal, recover, 이후 rollback, 소거가 사본을 지우는지(같은 파일 이름의 다른 레코드 사본은 남김), `recordId`로 거른 diff를 본다.

`test_rekey_merge.py`는 두 브랜치가 같은 key의 Node를 만든 병합을 실제 Git으로 재현하고 복구한다. 병합 뒤 validate·compile 실패,
`--check`의 `routes.rekey`·남기는 파일, 만든 순서(createdAt이 Node ID보다 먼저, 같은 시각은 ID, 손으로 둔 뒤 Core가 고친 baseline 보유 파일 먼저),
세 보유 파일, `inspan repair --all`과 `rekey_node` Proposal의 approve/apply, 손으로 편집한 보유 파일(나중 쪽의 rekey와 버려지는 편집, 편집을 지키는
`replace_node` 재작성의 새 key, 편집한 남기는 파일, 편집한 가운데 보유 파일의 세 갈래 충돌, key를 바꿔 겹친 파일은 기존 경로), 형식만 바뀐 보유 파일(`edited`)의 rekey,
옛 key(`keyAliases`)의 get·search·references·report, 남긴 Node의 key로 읽을 때의 `KEY_ALIAS_SHARED` 경고와 모호한 옛 key,
소거 뒤 예약, 데이터 변조·남기는 파일·비대화 승인·rollback 거부, `keyAliases` 자기 key가 깨진 레코드이고 경로 1로 고쳐지는지,
병합이 휴지통 Node의 key를 live Node에 준 경우의 복원 거부 메시지, 읽기 명령의 무쓰기를 본다.
병합 가드는 `guard install`의 두 hook 설치·반복·기존 hook 보존(손으로 더한 줄은 설치로 인정)·한쪽만 있는 hook·링크와 디렉터리·저장소 밖
`core.hooksPath`(아무것도 쓰지 않음)·추적되거나 무시되지 않는 `.inspan/cache/` 경고·로컬 `core.hooksPath`·중첩 프로젝트·Git 밖,
`inspan`이 PATH에 없는 hook, `guard ci`(managed 프로젝트면 머지 게이트 `open-items --fail-on merge --no-ledger` 단계가 붙고 키가 없으면 validate뿐. [test_git_cli.py](test_git_cli.py)가 managed가 아닌 워크플로를 바이트째 고정한다), hook의 침묵·보고·종료 코드 0, 설치한 hook이 실제 `git merge`에서 한 번 도는지와 충돌로 멈춘 병합을
끝내는 `git commit`에서 post-commit이 도는지, init·adapter install이 아무것도 설치하지 않는지, `validate --fail-on`, `keyScheme`(hashed key·충돌 연장,
기본값, 같은 Proposal의 config 변경, 두 브랜치의 hashed key 병합, `init --key-scheme`)을 본다.

`test_journal_order.py`는 저널 순서(manifest `createdAt` 마이크로초, 같으면 transaction id)를 실제 apply로 고정한다. 1초 안의
쓰기 순서, 외부 편집 위의 쓰기가 앞 쓰기를 적지 않고 마지막 쓰기가 되는지, 손으로 옛 바이트를 되돌린 뒤의 쓰기가 분기로 읽히는지,
중단된 쓰기의 recover와 커밋 쓰기만 세는지, manifest 항목에 앞 쓰기 필드가 없는지, 외부 편집 위 쓰기의 rollback이 편집 바이트로
돌아가는지, repair 연산·discard Proposal의 스키마 규칙, Engine이 Artifact repair를 판정하는지를 본다.

`test_repair_artifact_trash.py`는 Artifact·휴지통 항목의 경로 1 복원을 실제 approve/apply로 고정한다. `--check`의
경로(경로 2 불가), 미기록 항목, 손으로 비운 휴지통, 중복 Artifact id(범위 밖), 종류·손상별 경로·`--all` 복원과 승인 type, 손으로 만든
경로 2 거부, 복구한 휴지통 항목의 `inspan restore`와 삭제 rollback 거부, 외부 편집 뒤 update가 헤드인지, `restore_journal_*`
Proposal과 규칙, 휴지통 항목 repair 뒤 Node 소거, GUI 명령을 본다.

`test_ambiguous_rewrite.py`는 마지막 쓰기가 하나가 아닌 레코드의 경로 2 재작성을 고정한다. 후보가 합의한 관리 필드
유지·draft·`basisTransactionId`와 이후 경로 1 복원, 손으로 만든 연산의 key·layer·type 거부, apply 시점 기준 변화의
`PRECONDITION_CONFLICT`, 후보가 다를 때 basis 요구, `--from` 없는 초안의 후보별 명령, 인자 오류를 본다.

`test_init_adapter.py`는 `init --adapter`의 선택 설치, `both`의 Codex→Claude 연결과 공통 본문 중복 방지,
기존 지침 보존, 기본 init 불변, hook 미설치, 연결 실패 뒤 초기화 결과·완료 블록 보존과 `INIT_ADAPTER_FAILED` 복구 명령,
잘못된 선택과 기존 저장소 재초기화 거부를 확인한다.

`test_agent_adapter.py`와 `test_portable_adapters.py`는 5개 도구의 진입 파일, 기존 규칙·권한 보존,
반복 설치·충돌·잠금·실패 복구, Claude의 기존 AGENTS 연결과 Cursor frontmatter를 확인한다.
공통 템플릿의 버전 없는 구분자, 패키지 버전에서 만드는 설치 표시, 그대로인 `0.0.1` 블록의 업그레이드와 편집한 블록의 거부도 확인한다.
블록의 버전 표시와 다시 계산되는 본문 해시(`status`의 `block`), `adapter upgrade`(현재 블록은 그대로, 시작 줄 버전이 달라도
본문이 이 버전 본문이거나 인식하는 이전 빌드 본문(`EARLIER_BODY_HASHES`)인 블록은 교체, 본문이 다른 블록·버전 없는 표시는 diff + `ADAPTER_BLOCK_MODIFIED`로 쓰지 않음, 블록 없음·표시 손상 거부,
잠금·게시 실패 보존, 다섯 도구 모두 이전 버전 표시 블록 교체·새 블록의 반복 upgrade(쓰지 않음)·remove)와
`adapter remove`(사용자 내용·CRLF 복원, 블록만 있던 파일 삭제, 반복 실행, Cursor 파일 삭제, Claude `@AGENTS.md` 가져오기 갱신)도 본다.
`AgentSectionTests`는 `agent show --brief`(공통 brief + 역할 brief, 파일이 없으면 `AGENT_BRIEF_MISSING`), `--toc`의 JSON 모양과 표,
`--section`의 요청 순서·중복 제거·JSON 모양, 없는 id의 `AGENT_SECTION_UNKNOWN`(`unknownIds`·`validIds`, 그 id를 다루는 구역 `mentionedIn`), 세 옵션의 배타, 읽기 전용을 확인한다.
`test_claude_hook_install.py`는 선택 설치 Claude hook 넷(PostToolUse·SessionStart·UserPromptSubmit·PreToolUse)과 권한 규칙(`permissions.deny`)의 `.claude/settings.json` 병합(다른 키·hook·사용자 규칙 보존), 반복 설치, 편집 hook만 있는 설치의 `partial`과 빠진 그룹 추가, 규칙만 빠진 설치의 `partial`과 규칙 추가·remove가 관리 규칙만 빼는지, 객체가 아닌 `permissions`·목록이 아닌 `deny`의 충돌, Bash 없는 이전 matcher 설치의 `partial`(`outdated`)과 그 자리 갱신(사용자 handler가 든 그룹은 관리 handler만 새 그룹으로)·통째 제거,
CLAUDE.md 블록도 이전 빌드인 설치에서 `reason`·install 오류가 `adapter upgrade claude` 다음 `install --hook`을 적고 그때까지 아무것도 쓰지 않는지,
수정·중복 항목 충돌, 잘못된 JSON·링크 거부, 상태와 종료 코드를 확인한다. `ManagedInitHookTests`는 `init --preset greenfield`가 hook을
설치하지 않고 출력 `next`의 명령을 그대로 실행하면 설치되며, 그 hook이 Git 없는 새 폴더의 첫 코드 파일을 알리는지 본다. `adapter remove claude`가 관리 그룹만 지우고
(사용자가 그 그룹에 더한 handler·다른 키·서식 보존) 비게 된 컨테이너와 settings 파일을 지우는지, 고친 hook은
`ADAPTER_HOOK_CONFLICT`로 두 파일 모두 쓰지 않는지, 반복 실행이 아무것도 쓰지 않는지도 본다. 다시 쓸 수 없는 settings(중복 키·`NaN`·
잘못된 JSON·객체가 아닌 `hooks`·링크)는 원문에 `claude-post-edit`가 없으면 그대로 두고 블록만 지우며, 있으면 `ADAPTER_HOOK_CONFLICT`로
두 파일 모두 쓰지 않는지, BOM+CRLF settings의 install → remove가 바이트 그대로 돌아오는지도 본다. `test_claude_hook.py`는 hook 출력의 각 경우,
관련 없을 때의 침묵, 잘못된 입력·프로젝트 없음·깨진 모델·복구 대기·잠금 중에도 종료 코드 0을 확인한다. `test_claude_guard.py`는 PreToolUse 가드가 일상 명령·`.inspan/` 읽기·AI 결정 모드의 `--ai`는 통과시키고,
의사 터미널 감싸기·`--approve`·`approve` 밖의 `--non-interactive`·GUI 결정 경로와 `.inspan/`·승인 파일 쓰기(편집 도구, 리디렉션, 쓰기 명령, `bash -c` 안)는 `deny`,
사람 줄(`approve --non-interactive`)과 git·인터프리터·`find`의 `.inspan/` 명령은 `ask`로 판정하는지, 잘못된 입력에 출력 없이 종료 0인지, CLI 입구가 가드를 실행하는지 본다. `HostShellTests`는 `CLAUDECODE`가 있는 셸에서는 TTY가 있어도 `interactive()`가 거짓이고 거부 문구가 그 이유를 말하는지, 가드가 그 표식을 바꾸는 명령을 거부하는지 본다. `_paths.py`는 Claude Code에서 테스트를 돌려도 결과가 같도록 `CLAUDECODE`를 지운다. managed 프로젝트
(`implementation.managed`)에서는 등록 파일이 없는 새 폴더의 첫 코드 파일을 Git 없이 알리는지, binding이 없는 등록 파일을 이으라고(`inspan finish <chg> --bind PATH=KEY` 또는 Proposal) 알리는지,
메모의 `inspan finish` 명령이 구현 대상 레이어 Node를 바꾼 최신(되돌리지 않은) ChangeSet을 가리키는지, 더 오래된 ChangeSet이 코드를 빚지면 ChangeSet을 고르지 않는지, 명령이 세션 폴더에서 그대로 도는지, `implementation.managed`가 없으면 그대로 조용한지 본다.
서브에이전트(`agent_id`)의 managed 메모가 명령 없는 보고형인지, 세션의 것이 아닌 Git worktree의 파일에 사본 안내 줄이 붙는지
(`CLAUDE_PROJECT_DIR`이 그 worktree인 메인 세션은 제외), lock 파일이 없거나 저장소가 바쁠 때 managed 프로젝트만 고정된 한 줄을 내고
lock을 만들지 않는지도 본다. `BashTests`는 Bash 호출(임시 Git 저장소)에서 `sed -i`로 고친 등록 파일이 같은 파일의 Write 메모를 받는지,
읽기 전용 명령·창 밖의 변경·HEAD와 같은 파일·Git 밖은 조용한지, 복사·생성된 파일의 미등록 메모와 명령이 이름을 든 파일 우선·`BASH_FILES` 초과 줄·`BASH_MS`
(가장 느린 파일보다 남은 시간이 적으면 시작하지 않고, 확인한 파일이 없어도 센 줄을 냄)·짧은 Git 읽기, 단어 안의 `#`·`env`·쓰는 옵션(`uniq`/`xxd` 출력 피연산자, `tree -o`, `fd -x`, `rg --pre`, `git --output`)이
읽기 전용이 아닌지, 앱 밖 파일을 세지 않는지, 그리고 `.git`·`.inspan`을 포함한 앱의 모든 파일이 그대로인지 본다. `HookDeadlineTests`는 hook 프로세스가 `HOOK_DEADLINE`(< `HOOK_TIMEOUT`) 뒤 출력 없이 0으로 끝나는지 본다.
`test_implementation_check.py`의 `test_a_test_unit_gone_from_a_changed_verifies_bound_file_is_an_error`는 바뀐 테스트 코드 파일(confirmed
`verifies`)에서 사라진 선언 단위가 `test_unit_missing` 오류(open-items `implementation`의 ChangeSet 오류, lite에서는 경고)이고 다른 파일은
`missing_unit` 경고 그대로인지 본다. `test_a_test_only_renamed_since_the_base_names_its_new_name`은 이름이 바뀐 테스트에 `renamedTo`가
이유(`same_body`, 본문이 바뀐 `same_position`·`similar_body`와 `similarity`)와 함께 붙고, 비슷한 후보가 둘이면 붙지 않고 `renameCandidates`와 메시지가
후보를 들며, 후보가 없으면 규칙의 기본 메시지이고, `git mv`로 옮긴 파일은 옛 경로로 읽는지 본다.
`test_renames_with_changed_bodies_pair_by_position_in_a_javascript_file`은 한 JS 파일에서 기대 목록이 늘며 이름이 바뀐 여러 테스트(round-3 모양),
이웃한 두 테스트의 이름 바꾸기, `describe` 제목 바꾸기가 각각 자리로 짝지어지고, 제목이 흔한 단어만 나누는 본문 바뀐 짝은 후보로만 남는지 본다.
`test_a_deleted_test_is_not_renamed_to_an_unrelated_or_another_tests_new_test`는 지운 테스트 자리의 무관한 새 테스트(상용구로 유사도 0.78)와
선언하지 않은 다른 테스트의 같은 본문 이름 바꾸기가 `renamedTo`가 되지 않는지,
`test_several_renames_in_one_file_pair_by_title_in_any_script`는 한글 제목의 테스트 여러 개가 한 파일에서 본문과 함께 바뀐 경우(round-4 t10 모양)
각각 제목이 이어지는 새 테스트와 짝지어지고 본문이 더 비슷한 남의 짝으로 가지 않는지, 제목 단어를 나누지 않는 지운 테스트는 후보로만 남는지,
`test_renamed_test_units_stays_fast_on_long_test_bodies`는 150줄 본문
25개의 이름 바꾸기가 20초 안에 끝나는지 본다. `test_test_runs.py`는 `summary.failures`가 입력과 기록 두 곳에서 1–200개·빈 문자열 없음·500자까지만 받히고
종료 코드 0과는 함께 쓸 수 없는지 본다.
`test_implementation_check.py`의 `test_suggest_out_*`·`test_cli_suggest_out_*`는 연결 초안을 고정한다: 후보 Node가 하나면 confirmed binding을
채우고(테스트 파일은 `verifies`) 여럿이거나 없으면 비우고 `candidates`에 남기는지, 등록 파일의 suggested 승격, binding이 없는 등록 파일과
다른 Node에만 연결된 바뀐 파일은 후보가 하나여도 잇지 않고 `candidates`에만 남겨 코드 없는 Node의 빚이 초안 제출로 풀리지 않는지(바뀌지 않았으면 제외), 죽은 파일·비코드 파일 제외, 서드파티 폴더의 미등록 파일 제외(managed 확인은 바뀐 파일에서도 뺌), revert된 ChangeSet, 초안이 그대로 `validate-proposal`·compile·apply를 지나 확인이 `complete`가
되는지, CLI가 초안을 새 파일에만 쓰고 출력한 두 명령만으로 첫 커밋 전 프로젝트의 확인이 끝나는지. `test_drift.py`는 managed 프로젝트의
drift가 `managed.roots`를 Git 유무와 상관없이 읽고 코드 항목이 `coverage`의 미등록 파일과 같은지, 초안 ID가 회차마다 새것인지 본다.
같은 파일의 회귀 테스트: 빈 코드 파일·심볼릭 링크를 확인·초안·`coverage`·drift가 똑같이 빼는지(`test_a_managed_project_asks_nothing_of_an_empty_or_linked_code_file`.
hook은 `test_claude_hook.py`), 빈 초안의 `note`(`test_an_empty_draft_says_what_to_do_next_with_and_without_git`), Git 없는 managed에서 authored 테스트
파일에 `test_code_unchanged`를 내지 않는지, `--observe`가 authored binding만 달라진 파일을 `--reason` 없이 기록하고 다른 설계 변경은 계속
거부하는지, 초안 경로를 정하는 한 곳(`binding_draft_path`·`binding_draft_arg`: ChangeSet과 회차마다 하나), `binding_loop`가 managed가 아니면 저장소를 읽지 않고 연결할 것이 없으면 비는지, `content.x-*`만 고친 ChangeSet은 코드를 요구하지 않고 `annotationOnly`에만 적되 같은 ChangeSet의 설계 변경이 확정 Edge로 닿는 주석 Node는 바뀐 Node로 검사하는지. `test_init_preset.py` `ManagedLoopTests`는 승인 뒤
`apply`가 같은 `next`를 내고 managed가 아니면 출력이 그대로인지, `test_open_items.py`는 `scope.emptyRoots`, `test_report_renderer.py`는 managed가 아닌
프로젝트의 `sourceHash` 유지, `test_balanced_approval.py`는 `artifact_change` 사유 문구 유지, `test_restructuring.py`는 inferred rewire가 옮긴
confirmed binding을 내리지 않는지 본다.

`test_intake.py`와 `test_intake_cli.py`는 입력 원본 보존, 제한된 추출, 출처 변경·누락,
선택 의미·정정·보류, 질문 개수와 기존 승인 경계를 검사한다. CLI 인계에서 호스트가 작성한
Proposal을 컴파일·승인·적용하고 Node와 Edge가 함께 생성되는 연결도 재현한다. 실제 LLM 평가는 아니다.

테스트는 성공 여부뿐 아니라 **영향 대상·승인 대상·변경 전후 데이터·보존 범위**를 명시한다.
새 기능이 이 기대값을 바꿔야 한다면 테스트를 완화하기 전에 설계 이유와 호환성 영향을 검토한다.
구조 검사 통과를 의미·구현 검증 완료로 바꾸지 않는다.

## 연결 수정의 기준 예제

[test_edge_update.py](test_edge_update.py)의 기본 그래프에서 화살표는 저장 방향,
즉 왼쪽 Node가 오른쪽 Node에 의존한다는 뜻이다.

```text
변경 전: X → A → B     Y → C     D     U
변경 후: X → A         Y → C → D       B     U
```

같은 `e_target`을 `A → B`에서 `C → D`로 수정한다. 모두 확정 의존 관계이고
Node 자체는 수정하지 않는 이 예제에서 기대값은 다음과 같다.

- 영향 검토 후보는 정확히 `{A, X, C, Y}`다. 이전·최종 그래프 각각에서 계산한 결과를 보존한다.
- 승인 대상은 `{A, B, X, C, D, Y}`다. 분리된 B의 Strict 정책도 사라지지 않는다.
- U는 영향·승인 대상이 아니다. 모든 Node의 파일 바이트는 그대로이고 Edge의 ID·origin도 유지한다.
- Edge revision은 1 증가한다. 이력에는 전후 관계와 경로의 근거가 남는다.

직접 수정한 Node가 같은 ChangeSet에 포함되는 경우와 신규 Node를 연결하는 경우도
별도 시나리오로 검사한다. 위 집합을 모든 작업에 그대로 적용하지 않는다.

## 구현 방향과 실행 증거

| 유지할 규칙 | 테스트 위치와 확인 내용 |
| --- | --- |
| 관계 저장 방향과 영향 전파 방향을 구분한다 | `EdgeConnectionTests`: 네 의존 유형의 역방향 전파, 방향 뒤집기, related_to의 대칭 조회·전파 제외 |
| 추정 관계를 확정된 의존성으로 취급하지 않는다 | `EdgeConnectionTests`: suggested/rejected는 전파하지 않고 confirmed 전환 후에만 활성화 |
| 관계 수정으로 과거 영향을 숨기지 않는다 | `EdgeConnectionTests`: 이전·새 source와 소비자 집합, 실제 viaEdgeIds, 내용 수정과 관계 제거의 동시 계획 |
| watchPaths는 직접 영향 범위를 한정한다 | `EdgeConnectionTests`·`EdgeIntegrityTests`: 상위/하위 경로, 형제 경로 제외, 간접 영향, 배열·이스케이프·전체 문서·필드 제거, 잘못된 포인터 거부 |
| 작업 순서보다 최종 그래프의 정합성이 중요하다 | `EdgeConnectionTests`·`EdgeIntegrityTests`: 임시 ID, 새 Node와 기존 소비자, 두 관계 교환, 비워진 키 재사용, 공동 수정의 중복·순환 거부 |
| Compiler를 건너뛰어도 실행 규칙이 같다 | `EdgeIntegrityTests`: 직접 작성한 ChangeSet의 참조·중복·순환·관리 필드·revision/hash·Patch 검사 |
| 연결을 끊거나 준비 결과를 조작해 승인을 우회하지 못한다 | `EdgePolicyAndRecoveryTests`: 이전·새 endpoint/소비자의 Strict 정책, Balanced의 관계 검토, Autonomous의 별도 위험 정책, 변조·거부 승인 |
| Edge 변경과 검토·이력·복구는 하나의 실행 흐름이다 | `EdgePolicyAndRecoveryTests`: 기존 Node 상태 보존, 미검증 결과, 외부 변경·재실행 거부, 기록 실패, 부분 기록 후 중단 복구, 외부 편집 충돌 시 복원 전 중지 |
| 사용자가 쓰는 CLI도 같은 계약을 따른다 | [test_cli.py](test_cli.py)의 `test_edge_confirmation_and_watch_filter_through_the_cli`: compile → prepare → 무승인 거부 → 승인 적용 → 조회·영향·검증 |

관련 파일은 [Node lifecycle](test_node_lifecycle.py), [Balanced 승인](test_balanced_approval.py),
[Apply 통합](test_apply_engine.py)이다. 임시 프로젝트와 테스트용 승인만 사용하며 원본 fixture 모델은 수정하지 않는다.

## View 참조와 트랜잭션 계약

[test_view_transactions.py](test_view_transactions.py)는 문서 구성과 설계 내용의 경계를 고정한다.
View가 `{A, B}`를 참조하다 `{B, C}`로 바뀌면 승인 대상은 `{A, B, C}`이고,
View 변경만으로 생기는 Node 영향 후보는 없다. A에 의존하는 X도 View 편집 때문에
수정하거나 승인 대상으로 추가하지 않는다. A를 참조하는 다른 View와 모든 Node·Edge 바이트를 보존한다.

| 유지할 규칙 | 실행 증거 |
| --- | --- |
| View는 제목·섹션·참조만 소유한다 | `ViewReferenceTests`: 생성 ID, 순서·참조 편집, 여러 View/섹션의 Node 공유, 삭제 시 Node 보존 |
| Node 수정과 View 편집은 다른 작업이다 | `ViewReferenceTests`: Node 수정 시 실제 의존 영향은 유지하고 View 파일·revision은 그대로 보존 |
| 임시 참조는 올바른 엔티티와 위치에서만 해석한다 | `ViewReferenceTests`·`ViewSafetyTests`: 신규 Node·Edge·View 동시 생성, 중첩 Patch, 텍스트 보존, View ID의 Node 참조 사용 거부 |
| 전후 참조의 정책을 유지한다 | `ViewSafetyTests`: 제거된 참조의 Strict, 새 참조 정책, Balanced 검토, Autonomous 위험 규칙, 조작·거부 승인 |
| 직접 ChangeSet도 동일하게 검증한다 | `ViewSafetyTests`: 참조·중복·필수 목록·관리 필드·Patch·revision/hash·외부 변경·중복 적용 거부 |
| View와 설계·이력이 함께 복구된다 | `ViewRecoveryTests`: View 기록 실패, 각 부분 기록 지점의 중단, 삭제 복원, 외부 편집 충돌 시 복원 전 중지 |
| CLI에서도 같은 흐름을 쓴다 | [test_cli.py](test_cli.py)의 `test_view_create_update_delete_and_reference_queries_through_the_cli`: 생성·수정·삭제·조회·승인·참조 보존 |

## Config 정책과 트랜잭션 계약

[test_config_transactions.py](test_config_transactions.py)는 **설정 변경이 자기 자신이나
함께 묶인 설계 변경을 새 정책으로 승인하지 못한다**는 계약을 검사한다.
기존 Strict → Autonomous는 이번 요청의 Strict 승인을 요구하고,
Autonomous → Strict는 기존 정책으로 처리한 뒤 다음 요청부터 Strict를 적용한다.
Config 변경은 기존 프로젝트 기본 모드와 빈 레이어까지 포함한 L0–L6를 검사하지만
모든 Node를 영향 후보로 만들거나 설계 상태를 바꾸지는 않는다.

| 유지할 규칙 | 실행 증거 |
| --- | --- |
| 기존 Config만 안전하게 수정한다 | `ConfigContractTests`: 단일 대상 project, 읽기·컴파일·준비 무변경, 이름·adapter·선택 필드 수정, revision 증가, 모델/앱 보존 |
| Compiler를 건너뛰어도 계약을 지킨다 | `ConfigContractTests`: 관리 필드·미지원 설정·잘못된 Patch/Schema·중복·생성/삭제·revision/hash 충돌 거부 |
| 설정이 자신의 승인 정책을 바꾸지 못한다 | `ConfigApprovalTests`: Strict 완화, 빈 레이어 override 제거, 모든 레이어 override와 프로젝트 기본 모드, 작업 순서·중간값 |
| 선택 필드 추가로 기본 보호를 없앨 수 없다 | `ConfigApprovalTests`: 생략된 위험 목록에 빈 배열 추가, 낮은 레이어 모드 추가를 파괴적 변경으로 검사 |
| 새 정책은 다음 ChangeSet부터 적용한다 | `ConfigApprovalTests`: 완화·강화·새 위험 승인 목록, 기존 준비 요청/승인 무효화, 명시 거부·변조 |
| 일반 모델 변경의 기존 승인 범위는 유지한다 | `ConfigApprovalTests`: Config가 없는 작업은 해당 영향 레이어만 검사; 불필요한 전체 레이어 정책 상속 금지 |
| 정책과 연결된 모델 변경은 하나의 작업이다 | `ConfigRecoveryTests`: Config+Node+Edge+View 공동 적용, 정확한 소비자/viaEdgeIds, 이력·전후 정책 보존, 재실행/경쟁 요청 차단 |
| 중단 후 정책과 모델이 함께 복구된다 | `ConfigRecoveryTests`: 일곱 파일 기록 지점의 중단, 기록 실패, 실제 프로세스 종료, 읽기 차단, 외부 Config 편집 시 전체 복구 중지 |
| CLI가 같은 승인·적용 경계를 따른다 | [test_cli.py](test_cli.py)의 `test_config_query_and_update_use_current_policy_then_activate_new_settings`: 조회 → 승인 거부 → 승인 적용 → 다음 요청에 새 정책 적용 |
| init 프리셋은 시작 정책만 채운다 | [test_init_preset.py](test_init_preset.py): `--preset greenfield`의 정확한 config(`implementation.managed: {roots: ["."]}` 포함)·검증 통과·`.gitignore` 표준 줄 추가, 출력 `next`(hook 설치 명령·연결 순서·게이트·`.gitignore` 안내. `guard ci`는 `.git`이 있을 때만. 프리셋 없는 init에는 없음), `--mode`와 배타, 프리셋 없는 init 불변. `ManagedLoopTests`: greenfield·lite로 init → `change` → 코드 작성 → `change`가 출력한 `inspan finish <chg>`를 그대로 실행하면(등록·confirmed binding·관찰, 다시 `--ran`으로 테스트 기록. `open-items`의 `next`는 같은 일을 단계별로 하는 초안 명령 `implementation-check <chg> --suggest-out design/bind-<chg8>-<n>.proposal.json`) 확인이 `complete`이고 루프 게이트 `open-items --fail-on code,implementation,coverage,tests,edits,lag,docs`가 통과(Git 없음, 첫 커밋 전). 연결·관찰한 파일을 고쳐 커밋하면(Git이 없으면 고치기만 해도) `implementation,coverage`만으로는 통과하고 출력된 게이트(init `next`의 루프 게이트, `guard ci`의 `--fail-on merge --no-ledger` 단계)는 `code`로 실패하며, 다시 관찰하면 통과. 옮긴 등록 파일(`missing`)도 같고 `update_artifact`로 `/path`를 바꾸면(lite는 승인 뒤) 통과. lite(Git 없음)와 저장소 하위 폴더 앱(`guard ci`의 `--project svc/app` 단계를 새 clone의 루트에서 실행)도 같다. 실제 CLI로 L6 단독 생성·L3–L6 확정 Edge·L6 전이·영향 후보를 남기는 approved L4 수정은 무승인, L6→L1 확정 Edge는 `confirmed_relationship`, L0 연결은 Strict, L6 파괴적 변경과 모든 Config 변경은 승인. `LoopPresetCITests`: 터미널의 `--preset loop`는 Git 작업 트리면 `guard ci` 워크플로를 작업 트리 루트에 쓰고(`ci.status: written`, 하위 폴더 앱도 루트에), 있던 파일은 그대로 두며(`exists`), Git 밖이면 `no_git`, 다른 프리셋은 쓰지 않음 |

## History의 연결·근거·조회 계약

[test_history.py](test_history.py)는 현재 모델이 달라지거나 관계가 삭제되어도 **당시 기록된
변경과 근거만** 조회하도록 검사한다. 직접 수정, 영향 후보, 승인 대상과 실패한 실행 시도를
구분한다. 특히 `viaEdgeIds`에 있다는 이유로 변경되지 않았던 Edge의 과거 버전을 만들어내지 않는다.

| 유지할 규칙 | 실행 증거 |
| --- | --- |
| 조회는 원본과 조회 인스턴스의 상태를 바꾸지 않는다 | `HistoryReadTests`: 파일 바이트 보존, 반환값 수정 격리, 생성 시점 고정, 시간대·동률 정렬·필터 후 페이지 |
| 현재 모델의 존재·정합성과 과거 기록을 혼동하지 않는다 | `HistoryReadTests`: 삭제된 View·과거 참조, 손상된 현재 Node, ID와 다른 이력 파일명 |
| 연관성이 곧 수정 완료는 아니다 | `HistoryReadTests`·`HistoryIntegrityTests`: Node 영향·Config 범위, 실패 시도에만 포함된 Node와 완료 연산 구분 |
| Diff는 실제 완료 당시 데이터다 | `HistoryDiffTests`: 이후 변경에도 유지, 생성/삭제, null/미존재·true/1·이스케이프·배열, 상태의 draft 복귀와 revision 변화 |
| 없는 실행 근거를 추측하지 않는다 | `HistoryDiffTests`: 미적용 계획·저널 없는 applied 이력은 Diff 불가; `HistoryIntegrityTests`: 복원된 시도 역시 불가 |
| 이유·승인·검증 범위를 그대로 보존한다 | `HistoryTraceTests`: 원인·요청 해시·승인, 명시 operation 연결, 기록된 Git Commit, 의미/구현 미검증 |
| 시간·같은 Node만으로 인과관계를 만들지 않는다 | `HistoryTraceTests`: 관련 변경 연결 없음, 명시 reverts와 없는 대상 표시, 기록 없는 과거 Edge 버전 사용 금지 |
| Edge의 ID와 그 시점의 관계를 구분한다 | `HistoryEdgeTests`: 연결 교체 당시 viaEdgeIds·전후 endpoint, 이후 Edge 삭제 후에도 당시 revision/관계 보존 |
| 실패·재시도는 완료 변경과 다르다 | `HistoryIntegrityTests`: 중단 복원·기록 실패 오류·시도별 요청 해시, 재시도 성공 시 완료 스냅샷 선택 |
| 손상된 근거를 조용히 채택하거나 고치지 않는다 | `HistoryIntegrityTests`: 누락 파일의 저널 사본·경고, 있는 ChangeSet 파일이 기록, 중복 ID/완료 저널 거부 |
| 기존 읽기 gate와 설치형 CLI를 사용한다 | `HistoryIntegrityTests`: 미완료 작업 읽기 차단; [test_cli.py](test_cli.py): 적용 → log/trace/diff, 오류 코드·잠금·원본 보존 |
| 티켓으로 찾는다 | `HistoryReadTests.test_ref_filter_keeps_the_changesets_that_carry_the_ticket`: `log --ref`는 `externalRefs`의 정확한 값만, 다른 필터와 함께, 모든 항목에 `externalRefs`; [test_proposal.py](test_proposal.py) `ExternalRefsTests`: compile이 복사하고 잘못된 값·21개 이상은 거부 |
| export는 현재 상태만 낸다 | [test_export.py](test_export.py): 전체 export의 Node·Edge·View와 커서 줄, ChangeSet 하나 뒤 `--since`는 바뀐 레코드만, Node 삭제의 tombstone(`trashId`), 영구 소거의 내용 없는 erase 줄과 이후 전체 export에 없는 그 Node, 없는 커서의 `UNKNOWN_CURSOR`(2), `--entity`·`--out`, 읽기 전용 |

History 조회 자체는 rollback이나 영향 처리 기록을 쓰지 않는다. 현재 처리 상태는
별도 추적 API 또는 CLI의 `trace --reviews`로 함께 조회한다.
출력 필드와 근거의 한계는 [History 계약](../docs/history.md)에 정의한다.

## 완료 변경의 보정 계약

[test_rollback.py](test_rollback.py)는 **현재 상태와 맞는 전체 변경만 새로운 트랜잭션으로
보정한다**는 기준을 검사한다. 원래 이력·현재 정책·관계의 책임을 보존하고 복원 Node는 draft다.

| 유지할 규칙 | 실행 증거 |
| --- | --- |
| 준비는 쓰지 않고 적용은 전체를 함께 처리한다 | `RollbackContractTests`: 혼합 Config·Node·Edge·View, 새 ID/reverts, 원본 바이트와 앱 보존, 기존 Apply 재구성 |
| 과거 승인을 자동 되살리지 않는다 | `RollbackContractTests`: 네 lifecycle의 내용 복원·상태만 바꾼 변경의 보정, draft·revision·검증 범위 |
| 같은 ID를 복원해도 revision은 되감지 않는다 | `RollbackContractTests`: 삭제 Edge/View 복원, 출처·watchPaths, 보정 자체의 반복 보정과 증가하는 revision |
| 과거 파일명·부재와 현재 상태를 구분한다 | `RollbackContractTests`·`RollbackSafetyTests`: 실제 경로 사용, 저장된 부재 대상 계획, 누락 이력의 저널 사본, 생성 경로·Node key 충돌 |
| 삭제로 기존 영향이나 승인 대상을 지우지 않는다 | `RollbackContractTests`·`RollbackEdgeTests`: 제거되는 Node/Edge의 생존 소비자·viaEdgeIds, 양쪽 endpoint/소비자, 분리될 endpoint의 Strict |
| View 구성 복원이 Node 설계 수정은 아니다 | `RollbackContractTests`: 전후 참조 정책만 검사, Node·Edge 바이트 보존, View 단독 의존 전파 없음 |
| 새로운 연결과 현재 그래프를 존중한다 | `RollbackSafetyTests`: 새 Edge·View 참조, 관계 중복·확정 순환, 사라진 참조 Node 거부; 관련 없는 변경 보존 |
| 완료 근거가 없으면 추측하지 않는다 | `RollbackSafetyTests`: 계획·옛 applied·복원된 실패 시도 거부, 원본 저널만 읽고 역연산을 한 번만 만듦, 뒤로 간 시계에서도 보정 |
| 일부 변경·조작된 데이터·낡은 상태는 실행할 수 없다 | `RollbackSafetyTests`: 일부 연산 제거·추가·data/revision/영향 조작, 검증된 보정·휴지통 쌍 없는 restore/Node delete, 현재 JSON/revision·source 저널 재검사, 중복 보정(`ALREADY_REVERTED`) |
| 지금의 정책으로 새 요청을 승인한다 | `RollbackPolicyTests`: 삭제 Node 레이어, 이전 승인·명시 거부, Autonomous 위험 정책, Config 복원의 기존 정책과 다음 요청 |
| 실패는 보정 직전 상태로 복구한다 | `RollbackRecoveryTests`: 일곱 파일 경계, 기록 실패, 실제 프로세스 종료, 외부 편집 충돌, 재시도 및 원래 이력 보존 |
| 완료된 보정의 recover는 또 다른 rollback이 아니다 | `RollbackRecoveryTests`: 이후 새 설계가 있는 상태에서 완료 저널 복구 시 덮어쓰기 없음 |
| CLI도 같은 준비·승인·실행·이력을 따른다 | [test_cli.py](test_cli.py): bootstrap 적용 → 보정 준비 → 승인 거부 → 새 승인·실행 → validate/log/trace/diff, 이유·잠금·오류 코드 |

실행 계약·호환성과 자동 병합을 하지 않는 이유는 [rollback 문서](../docs/rollback.md)에 있다.
앱 코드·Git·DB·배포의 되돌리기나 의미적 정합성 완료를 이 테스트로 보장하지 않는다.

## 영향 처리와 수정 후 연결 계약

[test_impact_review.py](test_impact_review.py)는 **수정 후 필요한 소비자 연결이 모두
올바른 대상으로 이어지는지**와 그 설계 기준에 대한 검토 결과를 분리해 검사한다.
옛 의존 관계를 유지하는 것이 목적이 아니다. 제거된 옛 의존 대상의 새 변경은 현재
관계에 없는 의무로 다시 들어오지 않는다. 실제 의미 판단은 별도의 Agent 작업이다.

| 유지할 규칙 | 실행 증거 |
| --- | --- |
| 책임 이전 후 소비자 연결에 빈틈이 없어야 한다 | `ConnectionRedistributionTests`: Node 내용과 여러 Edge의 공동 변경, 모든 소비자의 새 대상, 기대 영향 집합, 폐기 경로 제거·무관한 연결 보존 |
| 내용 경로와 연결 조건이 함께 움직인다 | `ConnectionRedistributionTests`: content 재구성·watchPaths 이전, 대표 viaEdge 밖의 대체 의존 경로, 중간 파일 기록 후 전체 그래프 복원 |
| 판단 기록이 설계 변경·승인·검증 통과를 대신하지 않는다 | `ReviewContractTests`: 원본·생명주기·승인·Apply 보고서 바이트 보존, 기존 준비 요청 및 승인 범위 유지, 결과 주체·근거·의미/구현 분리 |
| 같은 ID라도 검토 기준이 달라지면 재검토한다 | `ReviewFreshnessTests`: Node revision·내용 해시, 의존 대상 수정, 새 확정 관계, 방향·상태·watchPaths, 삭제 대상, 관련 없는 수정 제외 |
| 후속 연결은 실제 완료 근거여야 한다 | `ReviewFollowUpTests`: 계획·실패·자기 연결·무관한 변경 거부, 여러 순차 결과와 모든 관련 대상 일치, Edge 삭제·보정 삭제와 명시적 처리 보고 |
| 새 기록이 이전 보고를 덮어쓰지 않는다 | `ReviewStorageTests`: 동시 이전 기록 충돌, 병합으로 갈라진 이력의 읽기와 다음 기록, 스키마 손상, 심볼릭 링크, 게시 전 실패·게시 후 동기화 오류·실제 프로세스 종료·동일 재시도 |
| 설치형 CLI도 같은 흐름을 따른다 | `ImpactReviewCLITests`: 실제 적용 → 기준 조회 → 기록 → 후속 수정 → stale → 새 보고 → trace, 잠금·중복·출력 보호 |

`current`는 설계 기준의 일치이며 자동 검증 완료가 아니다. 코드·외부 자료의 최신성과
업무상 필요한 관계 자체의 누락을 구조 테스트만으로 증명하지 않는다.
[API·입력·상태 계약](../docs/impact-review.md)을 참고한다.

## 남은 일 목록과 CI 게이트

[test_open_items.py](test_open_items.py)는 `inspan open-items`가 각 규칙을 가진 Core 함수의 판정을 그대로 모으는지 검사한다.
[test_activity_notifications.py](test_activity_notifications.py)는 처리할 일(`activity`)과 읽지 않은 AI 활동(`notifications`)을 나눠도
원본 수·항목·게이트·확인 기록이 유지되는지 검사한다. 일반 알림 요약, 주의 기록 노출, 읽지 못한 상태, 명시적 상세 조회를 포함한다.
`OpenItemsPayloadTests`와 브라우저 `open-items` 검사는 GUI 작업 묶음에서 알림을 분리하고 제한된 미리보기와 전체 이력을 제공하는지 확인한다.

| 유지할 규칙 | 실행 증거 |
| --- | --- |
| 영향 후보의 상태는 `impact-review show`와 같다 | `ImpactItemTests`: 완료 ChangeSet마다의 unreviewed·stale, 기록 뒤 사라짐과 설계 변경 뒤 stale, 되돌림과 되돌림의 되돌림, 읽을 수 없는 이력 하나가 나머지를 막지 않음, `--since`는 committed ChangeSet만(`HISTORY_UNAVAILABLE`). `TrackedReviewItemTests`: current인데 파일 범위가 stale인 검토는 `stale` 항목이고 `next`가 `--track-artifacts`를 붙임. `ErasedEvidenceItemTests`: 완전 삭제가 지운 검토는 `scope.erasedEvidence`로만 셈 |
| 읽기 전용이고 명령은 그대로 실행된다 | `ImpactItemTests`·`CodeAndImplementationTests`: 프로젝트 바이트 보존, Git 프로젝트에서 앱 파일·`.inspan`·`.git`의 바이트와 mtime 보존, 모든 `next`의 `--project`, Git 없는 implementation의 `not_checked`, 앞 회차의 검토 파일이 있는 폴더에서 다음 회차의 `next`가 그대로 실행되고 관찰 명령도 회차마다 그대로 실행됨 |
| 게이트는 고른 범주만 본다. 항목이 있으면 `failed`(1), 확인하지 않은 범주만 있으면 `draft`(0) | `GateTests`: `--fail-on` 이름·`any`·거부, 항목 있는 범주의 실패, 확인하지 않은 범주의 `draft`와 종료 코드 0, 종료 코드 0/1/2, 텍스트·JSON 출력 |
| 같은 Node의 더 새 검토가 앞선 stale 검토를 대신한다 | `SupersededReviewTests`: 나중에 기록된 current 검토가 있으면 앞선 stale 검토는 `stale`에서 빠지고 `scope.supersededReviews`로만 센다. 더 새 stale 검토나 더 오래된 current 검토는 대신하지 않고, 등록 파일이 바뀐 검토(`implementationFreshness: stale`)는 파일을 추적한 더 새 검토(`current`)만 대신한다 |
| 판단 항목의 주인은 승인 모드가 정한다 | `ImpactItemTests`·`OpenItemsPayloadTests`: 판단 항목(unreviewed·판단이 필요한 stale·제안 Edge)은 Node 층의 모드(Edge는 두 끝 중 엄격한 쪽, Node가 없으면 `defaultMode`)로 strict→`human`, balanced→`ai`와 `askWhenUnclear: true`, autonomous→`ai`. 나머지 항목은 `ai`. 텍스트 줄 끝에 누가 판단하는지 적고, 한 줄 `record` 명령은 자리표시를 모두 바꾸기 전에는 거부된다 |
| 파일·구현 확인·제안 Edge의 범위와 순서 | `CodeAndImplementationTests`: 관찰 상태별 명령, 바뀐 파일 자체의 오류(추적하지 않은 파일 하나, 낡은 관찰 하나)는 확인 몇 개를 실패시키든 항목 하나이고 창을 늘리지 않음, 자기 오류가 있는 ChangeSet만 ChangeSet 항목, 기준점과 `--since`의 창과 텍스트의 창 줄, 첫 커밋 전(HEAD 없음)의 implementation은 `checked`(`source: unborn`)이고 게이트가 `failed`, suggested Edge |
| managed 프로젝트의 코드 연결 범위는 상태만 본다 | `CoverageTests`: `implementation.managed`가 없으면 `off`(수 0, 그 범주로는 `--fail-on any`가 실패하지 않음(fixture의 L1 규칙 DOM-002만 `unguarded`로 실패), 텍스트에서 빠짐), 기준점 뒤에 가려진 앞선 ChangeSet의 빚이 `coverage`에 잡힘, Git 없음·커밋 없음에서도 `checked`이고 게이트가 `failed`, confirmed 연결만 세고 suggested만 있으면 `suggestedOnly`, `consumes`·`condition` 제외, binding이 없는 등록 코드 파일(`unbound_file`)과 테스트 연결만 있는 Node(`node_without_code`)도 항목, `lifecycles`와 deprecated 제외, 숨김·서드파티·생성·`ignore`·config(`vite.config.js`) 파일 제외와 `roots` glob, lite(`findings: warn`)에서도 셈, 미등록 파일의 `next`가 구현 층 Node를 바꾼 최신 ChangeSet의 authored 초안 명령(없으면 drift 초안)이고 초안 파일 `design/bind-<chg8>-<n>.proposal.json`이 제출 뒤 새 이름이라 `next`가 그대로 실행됨(`<앱>/design`은 명령이 만든다), 읽기 전용과 `--no-drift`의 `not_checked` |
| 열린 충돌 기록은 사람이 정한다 | [test_conflict_record.py](test_conflict_record.py) `OpenItemsTests`: 열린 항목은 모든 승인 모드에서 `human`, `malformed`는 `ai`, deprecated Node 제외, `resolve` 텍스트는 자리표시를 하나라도 남기면 JSON이 아님, `--fail-on conflicts`. `ShapeTests`·`CompileTests`: 쓰기 오류는 키를 쓰거나 바꿀 때만, 저장값은 경고만, 자리표시 그대로인 `resolution`은 오류, `CONFLICT_LIKE_KEY`·`OPEN_CONFLICT_REMOVED`·`DISPUTED_PATH_EDITED`, 깨진 항목을 기록으로 다시 쓰고 메모를 지우는 편집은 위험 없음이고 열린 항목을 해결 없이 지우면 `destructive_change`, `OPEN_CONFLICTS` 알림 `message`는 통일 요청에서 `inContent`·모델의 선택·날짜가 근거가 아니라고 적음. `SharedCasesTests`: GUI content 보기와 같은 판정(`conflict-cases.json`). `ShownTests`·`HookTests`: stderr 알림, `context`의 `conflicts`가 줄여도 남고 기본 예산에 넘치면 실패 대신 `conflictsCut`으로 줄임, `code-targets`·`rules`의 `openConflicts`, hook 줄 |
| GUI는 같은 보고서를 읽기만 한다 | `OpenItemsPayloadTests`: `/api/open-items`의 결과와 앱 폴더 `--project` 명령, managed 프로젝트의 `coverage` 항목이 「AI에게 맡길 일」에 들고 꺼진 범주는 수 0, 깨진 모델의 `unavailable`, 처리 기록이 캐시 키를 움직임, 전체 플로우 탭은 남은 일을 계산하지 않고 보고서의 집계만 계산함 |
| 장부 질문은 batch 상태로 정하고 사람이 답한다 | [test_open_items_questions.py](test_open_items_questions.py) `QuestionStateTests`·`LedgerQuestionTests`: 상태 규칙(`stale`·`carried`·`withdrawn`·`open`), 취소 제외와 정렬, `bulk map`의 질문 행과 같은 답, `open`·`carried`는 `human`이고 `stale`은 `ai`(relink 명령), 장부 찾기·`--ledger`·`--no-ledger`·`--index` 단독 거부, 고르지 못하거나 읽지 못하면 `not_checked`, `/api/open-items`의 접힌 범주와 범주 쪽. 여러 `--ledger`·폴더의 질문을 한 목록으로 합침(같은 질문 한 행, 더 새 장부가 뺀 질문은 `superseded`), 색인을 장부 옆 폴더·`<앱>/design/`에서 찾음, 자동 찾기는 `places_stamp`가 덮는 폴더의 색인만, `<앱>/design/` 아래 폴더의 장부. `ConflictQuestionTests`: 장부 질문 `q_<id>`를 출처로 적은 열린 충돌 기록이 그 질문과 `relink`를 품고 한 번만 셈(`inConflicts`) |
| 실패한 테스트 실행과 무방비 규칙은 AI 몫 항목이다 | [test_open_items_tests.py](test_open_items_tests.py) `TestsCategoryTests`: 실행 기록이 없으면 `tests`는 `off`, 통과 뒤 실패는 `regression`과 `lastPassedRunId`·`failures`를 싣고(`next` `inspan context <key>`, owner `ai`, digest가 바뀜), 처음부터 실패면 회귀가 아니고 뒤의 통과가 항목을 지움, 최신 실행은 기록 순서가 아니라 `finishedAt` 순서이고 회귀가 먼저, 읽지 못한 기록은 `issues`. `UnguardedTests`: `content.checks`도 confirmed `verifies`도 없는 L1 규칙 type Node만(glossary·role·L3·deprecated 제외), 검사를 더하거나 confirmed `verifies`(suggested는 아님)를 붙이면 빠짐, 많으면 type별로 접히고 작업 범위가 소유하지 않음. `FinishUnguardedTests`: 무방비 규칙을 바꾼 `finish`도 `done`이고 `elsewhere`에만 셈. `FinishFailedTestTests`: `--failed-test`가 기록의 `summary.failures`와 `tests` 항목까지 가고, 첫 호출이나 통과한 실행에는 거부됨 |
| 준비만 하고 적용하지 않은 요청과 요약 출력 | `PendingRequestTests`: `change` 종료 4가 남긴 요청은 `pending`(`approval_required`, owner `human`, 사람의 `apply --approve` 줄)이고 옆에 승인이 생기면 `approved`(owner `ai`, `apply --approval`), 적용하면 `off`. 거부됐거나 prepare 뒤 고친 요청은 빠지고, 두 게이트는 고르지 않는다. AI 결정 모드면 `decideArgv`(`approve --ai`)·`applyArgv`와 텍스트의 `then apply:` 줄. `StalePendingTests`: base가 바뀐 요청은 빠지지 않고 `stale`(owner `ai`, `staleReason`, `next`는 `change <Proposal> --replace`, 세션 시작 묶음에도 보임), 다른 ChangeSet이 같은 값을 이미 쓴 요청은 `superseded`(`next`는 `log --entity --target`). `SummaryTests`: `--summary`의 수·owner·digest가 전체 보고서와 같고, `gates`(loop·merge), 범주마다 첫 항목부터 고른 `SUMMARY_ITEMS`줄, `more`, `--fail-on` 종료 코드, `--details`와 함께면 `INVALID_INPUT` |
| 많은 항목은 접고 수는 정확하다 | `FoldTests`: `FOLD_AT`을 넘는 `questions`·`code`·`edges`는 요약 한 줄과 분포(수 합계가 전체와 같음), `--details`, `--category`·`--owner`의 필터와 owner 게이트, 항목이 같으면 같은 `digest`. `ValidateSuggestedTests`: `validate`의 suggested Edge 경고는 `info` 한 줄과 `suggestedEdges` |
| 루프는 자기가 만든 항목만으로 실패하고, 두 게이트는 고정된 범주다 | [test_open_items_gate.py](test_open_items_gate.py) `ItemKeyTests`: 모든 항목의 `itemKey`와 정렬된 `itemKeys`, 상태·오류가 바뀌어도 같은 키와 바뀌지 않는 `digest`, 접은 출력도 모든 키를 담아 그대로 기준이 됨. `BaselineTests`: 제안 Edge 9개의 실행을 기준으로 `--owner ai --fail-on any --baseline`이 통과(`known`, `new 0`)하고 새 Edge 하나로 `new 1` 실패, 못 읽는·`itemKeys` 없는·폴더인 기준은 `BASELINE_UNREADABLE`(2, `fix_input`), `--fail-on` 없는 `--baseline`은 `INVALID_INPUT`. `GateAliasTests`: `loop`·`merge`가 `MANAGED_GATE`·`MERGE_GATE`로 펴지고 `unguarded`·`edges`·`unreviewed`·`stale`은 어느 게이트에도 없음 |
| 설계 지연은 Node를 고치거나 x-notInCode를 쓰는 Proposal로만 풀린다 | [test_design_lag.py](test_design_lag.py) `VanishedTests`: 코드가 버린 용어는 지연이고 아무것도 쓰지 않음, 테스트·migration·문서·주석·미등록 폴더는 용어를 살려 두지 않음, 코드에 없던 용어는 지연이 아님, `x-codeValues` 값은 어휘, Node 수정·용어 재등장·용어별 `x-notInCode`가 풀고 나중에 다른 용어가 빠지면 다시 뜸, 관찰(이유 포함)과 binding은 풀지 않음, 깨진 항목은 `malformed`로 보고하고 아무것도 인정하지 않음, `nodes=` 필터와 기본 `HistoryQuery`, deprecated 제외, 예산을 넘기면 Git·파일 읽기 없이 `partial`이고 Git이 없으면 `off`. live와 anchor는 같은 corpus 규칙: 여러 줄 블록 주석에만 있던 용어는 지연이 아님, Python은 Python 문법으로(`//`·glob 문자열·문자열 안 `#`), 2 MB 넘는 파일은 어느 쪽에도 없음, ChangeSet이 많이 쌓여도 오래된 anchor를 읽음, `lastSeenPaths`는 모든 경로. `CorpusFolderTests`: 폴더의 Artifact를 지워도 corpus에 남아 지연이 풀리지 않음. `ShallowTests`: ChangeSet 직전 커밋이 없는 얕은 clone은 `off`(`GIT_SHALLOW`). `NoFoldersTests`: 등록 폴더가 없으면 `off`(`NO_REGISTERED_FOLDERS`). `EditTests`: `edit_vanished`가 마지막 사용처를 지운 편집에 Node를 대고, 다른 live 코드에 남거나 corpus 밖·새 파일·인정한 용어면 조용함. [test_not_in_code.py](test_not_in_code.py): 어휘 규칙, 쓰기 검사의 각 거부 위치, Proposal 전체의 why 중복, 그대로 둔 저장값은 검사 안 함, 관대한 읽기, compile·validate-proposal의 같은 거부, `x-notInCode`만 바꾼 편집은 영향 없음, `content-schemas`의 `reservedAnnotations.x-notInCode` |
| 생성 문서는 렌더링이 아니면 남은 일이고, 손편집은 사람이나 AI 결정을 거친다 | [test_docs_surfaces.py](test_docs_surfaces.py) `OpenItemsDocsTests`: 표지 Artifact가 없으면 `off`, `unwritten`·`stale`은 항목이고 `current`는 아님, `code`에서 빠짐, 루프·머지 게이트 실패, 텍스트·요약 줄, `edited`의 owner(person `human`, AI decider `ai`+`aiDecision`)·`diff`·낱말(loop 모드는 낱말 없음), `stale`에서 `edited`가 된 문서를 기준선 게이트가 새 일로 셈(`docs_edit_keys`), 접기, `invalid`의 `next`, 보고서 행. `ScopeTests`: View Node를 바꾼 `finish`는 다시 쓰기 전까지 `failed`, 다른 작업은 `elsewhere`, `implementation-check`의 바뀐 파일에서 제외. `SessionStartTests`: 묶음의 `generatedDocs`와 텍스트 줄. `HookTests`: Edit·Bash 노트, Core가 쓴 바이트(`render --doc`·checkout·`stale`)는 무출력, 아직 쓰지 않은 원본의 노트, 잘못된 표지 노트, 표지 없는 등록 파일은 무출력, SessionStart 줄과 손편집 목록, 오류 시 무출력, `MAX_CONTEXT`, `.inspan` 바이트 무변경. `ScanTests`: `scan inventory`의 `generated` 역할(CLI 포함, 사용자 `--role` 우선) |
| 설계 지연은 게이트와 모든 표면에 같은 항목으로 보인다 | [test_lag_surfaces.py](test_lag_surfaces.py) `OpenItemsLagTests`: Node마다 항목 하나이고 루프·머지 게이트가 실패, owner는 승인 모드(strict·balanced·autonomous)와 ai decider(`aiDecision`, `decideVia: proposal`)를 따름, 키는 Node의 것이고 기준선 게이트는 새 용어만 새 일로 세며 줄어든 항목은 아는 항목, 시간 초과는 `not_checked`(`GIT_TIMEOUT`)이고 게이트는 `draft`, Proposal의 인정이 항목을 지움, `--no-drift`면 `not_checked`, 보고서 행. `OpenItemsOffTests`: Git 밖은 `off`이고 게이트가 실패하지 않음. `ScopeTests`·`ScopedGateTests`: 바꾼 Node·묶인 파일·`lastSeenPaths`의 지연이 작업 범위이고 묶인 Node는 지연만 소유, 범위 게이트 줄. `FixLagTests`: `fix --why`는 지연을 지우지 않고(`LAG_NOTE`) `x-notInCode` Proposal 뒤에 통과. `ObservationNoteTests`: 관찰 기록의 `designLag`. `SessionStartTests`: 묶음의 `designLag`, task 표식, `boundCodeChanged`, `WRITE_DESIGN`. `HookTests`: 세 hook의 지연 줄과 `.inspan` 바이트 무변경(예산 초과·실패 포함), Bash로 고치거나 지운 파일의 지연 줄(이 명령 탓으로 단정하지 않는 문구, 다른 live 파일에 있으면 없음, 지운 파일은 명령이 그 파일·폴더·glob을 들 때만), 앞서 지운 파일을 뒤의 Bash 호출 탓으로 돌리지 않음, 비코드 파일이 Bash 자리를 먼저 차지하지 않음. `DecisionFeedTests`·`DecisionFeedSidesTests`: `kept_entries`, 저널 전후로 이미 있던 항목은 빼고 `/content` 통째 교체도 읽음. `SessionNoteBoundTests`: SessionStart 메모는 Node마다 용어 5개, 전체 `MAX_CONTEXT`. `GuiDetailTests`: Node 상세의 `designLag` |

[계약](../docs/open-items.md)을 참고한다.

## 파일 관찰의 공통 기반

[test_file_fingerprint.py](test_file_fingerprint.py)는 원본을 수정하지 않는 바이트 해시·크기 판독,
파일 부재·읽기 실패·내용/메타데이터 구분, 경로 이탈·심볼릭 링크·특수 파일, 연 시점 크기까지만 읽기를 확인한다.
이 공통 유틸리티는 Artifact 등록·설계 연결·검증 완료를 수행하지 않는다. 정식 등록과 관찰의 연결은
[실행 계약](../docs/artifacts.md)과 아래 테스트가 담당한다.

## Artifact 연결·파일 버전·검토 계약

- [test_artifact_model.py](test_artifact_model.py): 공유 연결·임시 Node·부분 재배분·최종 registry,
  old/new 승인 범위·중복·참조·경로·stale hash, Node/Edge/Artifact 공동 변경·중단 재복구·rollback.
- [test_artifact_observation.py](test_artifact_observation.py): 별도 관찰·설계/파일/연결 최신성,
  누락·읽기 실패·`recordedAt` 순서와 병합으로 갈라진 이력의 다음 기록·기록 전 실패 뒤 재시도·current 파일 유지, 새 파일·재배분·특정 관찰에 묶인 보고와 파일 범위 없는 보고의 untracked.
- [test_cli.py](test_cli.py): 등록→관찰→보고→파일 변경 감지와 구조화 오류를 실제 명령으로 실행. `test_full_journey_with_real_installed_or_source_entrypoint`는
  `get --path POINTER`가 `--brief` 필드와 `values`·`missing`만 내고(ID 하나면 객체, 여럿이면 목록), `/`로 시작하지 않는 포인터는 `INVALID_INPUT`임을 본다.
  [test_cli_query_fixes.py](test_cli_query_fixes.py) `NodeKeyTests`는 `get`이 압축 JSON(문서 하나면 한 줄, 여럿이면 문서마다 한 줄)인지,
  `get --as-update`가 지금 값의 `replace`(없는 포인터는 `add`)와 자리표시 `reason`·`basis`를 든 `update_node` 목록을 내고 `--path` 없음·`/content/<field>`·`/title`·`/summary` 밖 포인터·`--brief`를 거부하는지, 자리표시 `reason`(과 자리표시 Proposal `summary`)을 채우기 전에는 `validate-proposal`이 오류를 내는지 본다.

소스 바이트·무관한 연결·과거 보고 보존을 함께 검사한다. 등록 파일만 추적하며 테스트 보고의
진실성, 의미적 설계 완전성이나 미등록 코드까지 검증하는 테스트는 아니다.

## Proposal 사전 검사와 스키마 패턴 계약

[test_proposal.py](test_proposal.py)와 [test_schema_patterns.py](test_schema_patterns.py)는 호스트가
Proposal을 제출하기 전에 받는 오류의 정확성과 compile과의 일치를 검사한다.

| 유지할 규칙 | 실행 증거 |
| --- | --- |
| 스키마 오류는 위반한 필드를 가리킨다 | `SchemaErrorDetailTests`: opId/tempId 길이, 누락 basis, 미지 필드, enum 오타, 레이어 범위, 미지·누락 action의 허용 목록; 객체가 아닌 작업만 oneOf 요약 |
| 사전 검사 통과는 content 규칙에 관해 compile 통과다 | `ContentPrecheckTests`: 생성·패치 Node의 필수 필드와 상태 참조, Config 변경이 드러내는 기존 Node 오류, compile과 같은 메시지, 프로젝트 바이트 보존, 평문 PASS/FAIL 진입점 |
| 손상된 저장 Node는 KeyError가 아니라 오류다 | `ContentPrecheckTests`: `layer`/`content`/`id`/`title`이 빠지거나 JSON이 아닌 Node 파일에서 `<ID>: Node document is invalid: … (<path>); run inspan repair --check` 보고, 그 Node를 쓰는 연산은 `is broken`, compile은 모델을 먼저 거부(`project model is invalid`) |
| 휴지통의 Node도 같은 크기 상한을 따른다 | [test_trash_schema.py](test_trash_schema.py): trash 내장 Node의 title 200·summary 2000 상한이 node.schema와 같은 오류, 300자 title의 trash 항목은 `validate` 오류와 restore 준비 거부 |
| 끝 줄바꿈과 과대 본문은 식별자·문서로 저장되지 않는다 | `SchemaPatternTests`·`SizeCapTests`: 모든 내장 스키마의 bare `$` 금지, `n_abc\n`/`feature\n` 거부, title 200·summary 2000·reason/summary 4000자 상한과 예제 통과 |
| Node 글은 요약이 먼저이고 원문을 옮겨 적지 않는다(경고만) | [test_proposal_summary.py](test_proposal_summary.py): `SummaryWarningTests`는 summary 없는 `create_node`, 300자(`SUMMARY_MAX_CHARS`) 초과, 제목·`content.description` 반복을 `validate-proposal`과 compile이 같은 경고로 내는지, `VerbatimTests`는 인용한 구역의 80폭(한글은 2) 이상 글이 80% 이상 겹치면 포인터와 비율로 경고하고 examples·parameters·appliesTo·`x-*`는 비교하지 않는지, 경고는 20줄까지와 나머지 수 한 줄인지. `VerbatimCLITests`: `validate-proposal --index`는 `--inventory` 없이 받는다 |
| basis `authored`는 범위 안의 confirmed binding만 compile된다 | `AuthoredBasisTests`: 같은 Proposal이 만들거나 고친 Node와 새 Edge의 양 끝, `forChangeSet`이 바꾼 Node와 suggested → confirmed 확정, 범위 밖(`AUTHORED_BINDING_OUT_OF_SCOPE`. suggested는 통과), 없는 파일(`AUTHORED_FILE_MISSING`), revert된 ChangeSet과 기록 없는 ChangeSet(`UNKNOWN_CHANGESET`), 다른 연산의 `authored`와 다른 basis의 `forChangeSet` 스키마 거부, ChangeSet 연산의 `authoredFor` |
| inferred `update_artifact`는 binding을 확정하지 않는다 | `AuthoredBasisTests.test_an_inferred_create_and_an_update_left_with_no_change_say_that_nothing_was_confirmed`: inferred create도 confirmed로 적힌 binding을 내리면 같은 경고를 내고, 승격만 담은 update는 "no binding was confirmed"를 덧붙인다. `test_an_inferred_update_confirms_no_binding_and_says_so`: 새로 확정하려는 binding은 suggested로 저장되고 경고 `inferred_binding_downgraded`, 이미 confirmed인 binding은 그대로, 다른 basis는 Patch 그대로. `test_an_inferred_update_narrowing_a_confirmed_binding_keeps_it_confirmed`: 이미 confirmed인 Node·관계는 `unitId`·`nodePath`로 좁히거나 넓히거나 나눠도 confirmed이고 경고가 없다. Node나 관계가 새것이거나 suggested → confirmed이면 내린다 |
| CLI가 같은 검사와 종료 코드를 쓴다 | [test_cli.py](test_cli.py)의 `test_validate_proposal_runs_the_compiler_content_rules_and_reports_json_without_writing`: 코드 1 JSON 보고 → compile 거부 일치 → 수정 후 코드 0 → 없는 파일 코드 2, 저장소 무변경 |

## 설계 → 실제 구현 → 관찰 → 영향 보고

[test_implementation_workflow.py](test_implementation_workflow.py)는
[재현 스크립트](fixtures/implementation-workflow/run.py)가 만든 TodoList 새 복사본에서 실행한다.

| 지켜야 하는 연결 | 확인하는 동작 |
| --- | --- |
| 설계 적용과 구현 완료는 다르다 | 설계만 바뀐 상태의 실제 실패 → 소스 수정 → 새 검사 → 실패 이력을 보존한 후속 보고 |
| 원래/후속 변경 모두 검토한다 | 후보 5개 + 후속 후보 1개, 직접 수정한 Node의 별도 근거, addressed의 실제 후속 ID |
| 테스트는 검사한 기준에 묶인다 | 실제 검사 도중 파일·설계·binding·추가 Artifact 변경 시 옛 근거 기록 거부 |
| 일부 게시를 전체 완료로 취급하지 않는다 | 관찰/검토 일부 실패의 영수증 보존, 새 검사로 재개, 설계 재적용 없음 |
| 연결을 줄여 실패를 감추지 않는다 | 필요한 소비자 binding·입력 누락 차단, 기존 Edge·무관한 Node/연결 보존 |
| 통과하지 않은 검사는 통과로 보고하지 않는다 | 실제 실패, 실행 불가·timeout·0개/skip/불완전 출력, 보고 도중 파일 변경 |
| fixture 승인과 실제 프로젝트를 분리한다 | 기존 경로·심볼릭 링크 거부, 승인 누락 시 무변경, 코드 앵커 충돌·원본 보존 |

앱의 35개 Node 테스트(기존 30 + 독립 경계 검사 5)와 설계 대조를 실제 하위 프로세스로 실행한다.
Node가 없으면 실제 실행 사례는 명시적으로 skip하며 전체 성공으로 해석하면 안 된다. 범위 밖 브라우저/의미 검증은 unverified다.
fixture의 자동 판단·가상 승인은 실제 LLM 판단과 사람의 승인 근거가 아니다.

## 마무리 루프와 코드만 고친 연결

[test_finish_shared_runs.py](test_finish_shared_runs.py)는 `--include-change`로 실행 전에 범위를 정한 여러 변경이 실제 한 번의 테스트 기록을
함께 읽는지 검사한다. 소스·테스트·설계·binding·관찰의 변경, 빠진 테스트 연결, 사후 범위 확장, 재시도와 실패 기록을 검증한다.
단일 ChangeSet과 기존 기록의 읽기 경로도 유지한다.

[test_finish.py](test_finish.py)는 `inspan finish`의 두 호출(두 호출 사이에 등록만 바뀐 파일은 같은 바이트로 다시 관찰하고 설계가 바뀌면
`STALE_OBSERVATION`인지 포함)을, [test_finish_fix.py](test_finish_fix.py)는 가벼운 마무리 루프를 고정한다. test_finish는 AI 결정 모드에서
`--bind` 없는 `--ai`가 앞선 출력이 보인 바깥 커밋만 인정하는지(보이지 않은 커밋은 멈춰 보이고 새 커밋은 다시 멈춤), `needs_binding`의 `next`가
AI 결정 낱말을 싣고 텍스트가 테스트·`--ran` 체인을 붙이는지, 같은 파일의 `--bind` 여럿이 합쳐지는지, 출력된 자리표시 그대로인 AI 결정 이유·근거를
거부하는지, 잘렸거나 빈 `bodyDiff`가 전체 테스트 비교를 말하는지, `askWhenUnclear` 제안 Edge가 텍스트에 한 줄씩 남는지도 본다.
[test_outside_commits.py](test_outside_commits.py)는 세션 밖 커밋이 바꾼 파일의 관찰 근거(`COMMITTED_OUTSIDE`, `--test-run` 근거 조건,
루프 모드의 `LOOP_REASON_REFUSED`, AI 결정 모드의 `--ai` 결정과 테스트 파일이 바깥 커밋으로 바뀐 뒤의 실행 기록, 손으로 고친 decider의
`AI_DECIDES_OFF`, decider별 노트: person·루프는 되돌리지 않고 보고, AI 결정 모드의 `finish` 노트·`COMMITTED_OUTSIDE` 메시지는 기록된 결정을 깬 부분을 되돌리고 `--ai` 한 줄로 기록·보고, 오류 `nextArgv`의 argv 줄 목록 모양과 `apply --observe --reason`의 안내, 중요 값 Node에 묶인 파일의 피드 `importantNodeIds`, decider `ai`에서 바깥 커밋을 인정한 영향 검토의 피드 표시, 모든 CLI 호출의 `outside=`)를, [test_outside_edits.py](test_outside_edits.py)는 Core 밖에서 고친
유효한 모델 파일(`edited_outside_core`, open-items `edits`, 두 repair 경로)과 손으로 지운 파일(`deleted_outside_core`, `state: deleted`, 되돌리면 빠짐)을 고정한다.

| 지켜야 하는 연결 | 확인하는 동작 |
| --- | --- |
| 설계가 맞는 버그 수정은 설계 ChangeSet이 없다 | confirmed로 묶인 파일의 `inspan fix`는 ChangeSet을 늘리지 않고, 실행은 `changeSetId` 없이 `note: inspan fix: <why>`로 기록된다 |
| 코드만 고친 연결은 고친 파일만 받는다 | `forNodes`가 살아 있는 Node가 아니면 `FIX_NODE_INVALID`, 구현 레이어 밖 Node는 경고 `fix_node_reviewed`와 승인, 관찰과 바이트가 같으면 `FIX_FILE_UNWRITTEN`, 관찰이 없는 등록 파일은 경고와 승인. prepare는 근거를 다시 확인해 손으로 넣은 `nodeIds`나 관찰 바이트로 돌아간 파일의 binding을 검토한다 |
| `--bind`는 작업 커밋이 바꾸지 않은(이전에 커밋된) 다른 세션의 테스트를 발견한 파일로 등록해 검토하고, 거부는 실행할 줄을 준다 | `UnchangedFileBindTests`(managed가 아닌 Git 프로젝트): 작업 커밋이 바꾸지 않은 미등록 테스트를 `--bind`가 `source_explicit`·`forChangeSet` 없이 등록하고(`registeredUnchanged`) 사람 decider면 검토(exit 4), AI 결정 모드면 그 호출의 AI 결정이 `ai_decision`으로 승인한다. 이 ChangeSet이 건드리지 않은 구현 레이어 밖 Node는 아무것도 쓰지 않는 `INVALID_INPUT`(사람 decider면 손으로 쓴 `forNodes` Proposal 안내)과 그 Node만 뺀 `nextArgv[0]`(실행하면 `observed`), AI 결정 모드에서는 파일·KEY를 자리표시에 채운 AI 결정 줄 `nextArgv[1]`이다(`--test-run`이 있던 호출이면 그 줄에서 빼 argparse가 받는다). 파일이나 KEY를 이름 대지 않는 AI 결정은 승인하지 않고, 이름 댄 결정은 `reviewedNode` binding을 `ai_decision`으로 적용하며 결정 기록에 그 binding을 남기고 관찰 범위를 넓히지 않는다 |
| 검증할 테스트가 없으면 기록하지 않는다 | `--ran 0`은 `not_recorded`와 `unverified` 노트로 done, 실패한 종료 코드는 open |
| 제안 Edge는 finish를 멈추지 않는다 | 끝점이 바뀐 Node인 기존 제안 Edge는 `deferredEdges`(`optional`), 승인이 필요한 `--confirm-edge`는 `waitingOnPerson`과 토큰 발급이고 `blockedOn`에 들지 않는다. AI 결정 모드에서는 `--ai`·`--reason`·`--evidence`와 함께 한 호출로 기록·적용하고(그 항목의 `decideArgv`가 같은 호출), 영향 후보는 Edge의 source 하나로 `--review <Edge ChangeSet>:<KEY>`로 기록한 뒤 `done` |
| 승인된 Edge 요청은 남지 않는다 | 멈춘 뒤 AI(`approve --ai`)나 사람이 쓴 승인 파일의 요청은 다음 bare finish가 적용하고 토큰에 `edgesChangeSetId`, 다른 요청을 승인한 파일은 적용하지 않는다. 같은 finish의 두 번째 Edge 결정은 새 proposalId다 |
| `--ran`의 Edge 결정 | `--ran`의 `--confirm-edge`는 실행 기록 전에 적용하고 같은 바이트로 다시 관찰된 토큰 관찰을 옮겨 `done`과 current 실행이 된다. `--ai` 없는 `--reason`은 거부, 사람 결정 모드의 `--ai`는 `AI_DECIDES_OFF`, Balanced의 확정은 사람의 줄로 기다린다 |
| 제안 Edge는 선택이고 finish 텍스트는 짧다 | finish 텍스트는 개수와 `optional, nothing waits on them` 한 줄에 이 ChangeSet이 만든 Edge만 적고(JSON `deferredEdges`는 전부), `elsewhere:` 줄은 제안 Edge를 세지 않으며(`ElsewhereTextTests`), open-items는 `open_items.EDGES_OPTIONAL`을 쓰며, finish는 Edge마다 `--confirm-edge` 줄을 두지 않는다. 사람 결정 모드의 strict 층 Edge는 `deferredEdges`에 없고 `--confirm-edge`를 거부하며, AI 결정 모드에서는 목록에 들고(`owner: ai`, `aiDecision`) `--confirm-edge`가 `decideArgv`(같은 finish 호출)가 붙은 `waitingOnPerson`이 된다 |
| 이름이 바뀐 테스트는 첫 호출이 단위 이름 바꾸기를 연결 Proposal에 넣는다 | `TestUnitRenameTests`: 본문이 같은 이름 바꾸기는 첫 호출의 연결 Proposal에 들어가 `unitRenames`로 보이고, 단위 수정이라 `artifact_change` 승인을 기다린다(AI 결정 모드의 `decideArgv`는 같은 finish 호출에 AI 낱말을 더한 줄(`decideSameCall`)이고 그 한 호출이 결정·적용·관찰한다). 그 뒤 기록 호출이 `STALE_OBSERVATION` 없이 `done`이다. 본문도 바뀐 같은 자리의 테스트도 같은 흐름이고(`why: same_position`, `similarity`, 단어 단위 비교 `bodyDiff`와 텍스트의 `body:` 줄), Proposal `summary`·연산 `reason`·노트가 본문 변경을 적고 `decideArgv`의 이유 자리가 `RENAME_DECIDE_WHY`다. 후보가 둘이면 바꾸지 않고 `test_unit_missing`이 남으며 메시지가 두 후보를 든다. [test_finish_fix.py](test_finish_fix.py) `FixTestUnitRenameTests`는 `fix`도 같은지 본다 |
| AI 결정은 첫 finish 호출에 싣고, 본 요청만 결정한다 | `TestUnitRenameTests`: `test_one_first_call_with_the_ai_decision_decides_applies_and_observes`는 같은 본문 이름 바꾸기를 첫 호출의 `--ai`로 결정·적용·관찰하고(`bind.aiDecision`, 피드), 첫 호출 전의 `--ran`은 `INVALID_INPUT`과 그 첫 호출 `nextArgv`다. `test_a_first_call_ai_decision_never_decides_a_renamed_test_whose_body_changed_unseen`: 본문도 바뀐 이름 바꾸기는 첫 호출 `--ai`로 결정하지 않고 종료 4(`RENAME_DECIDE_WHY`, 기록 없음), 그 멈춤 뒤의 호출이 같은 Proposal을 결정하고 근거에 `RENAME_EVIDENCE`가 붙는다. `test_a_decision_after_a_stop_never_decides_a_request_that_changed_since`: 멈춘 뒤 코드가 바뀌면 `decideArgv`는 새 요청으로 다시 종료 4이고 아무것도 기록하지 않는다. `test_a_ran_call_after_a_bind_stop_names_the_first_call_with_its_binds`: 토큰 없는 `--ran`은 기다리는 연결의 `--bind`와 AI 낱말을 든 첫 호출 줄을 `nextArgv`로 준다 |
| `--bind`가 있는 첫 호출의 `--ai`는 파일을 인정하지 않는다 | `CommittedOutsideTests` `test_a_first_call_ai_decision_with_bind_never_acknowledges_an_outside_commit`: 모든 연결이 이미 있어 연결 Proposal이 없어도 바깥 커밋은 `needs_reason`·`committed_outside`로 멈추고(노트 `decides the bind only`, 피드 비어 있음), `--bind` 없는 `--ai` 줄이 그것을 인정한다 |
| 확인한 바이트의 커밋은 바깥 커밋이 아니다 | `CommittedOutsideTests`: 세션 작업을 확인한 바이트 그대로 커밋한 뒤 다른 사람이 바꾼 커밋이 오면 `committed_outside` 줄에는 그 커밋만 있고 앞 커밋은 없다 |
| Edge 결정의 재관찰에 새 이유가 필요 없다 | 승인 뒤 `apply --observe`는 `EDGE_DECISION_REASON`으로 기록되고, 같은 `--confirm-edge`로 다시 실행해도 `needs_reason`이 아니다 |
| 같은 연결 초안은 같은 Proposal 파일을 다시 쓴다 | AI 결정 모드에서 `fix`는 `decideArgv`(`approve --ai`) 뒤 같은 `fix`가 `-bind-1`을 그 승인 파일로 적용하고(`approvedVia: ai_decision`, `-bind-2` 없음), `finish`는 `decideArgv`가 같은 호출이라 그 호출이 `-bind-1`을 결정·적용한다. 결정 전 재실행도 `-bind-1`을 다시 준비한다. 초안이 다르거나 승인 파일이 다른 `requestHash`면 `-bind-2`로 다시 종료 4 |
| 멈춤과 done은 다음 호출 없이 읽힌다 | `needs_binding`의 `next`는 코드가 빠진 Node마다 `--bind <file>=KEY` 자리표시를 붙이고(`owed_bind`: L5는 `follows:KEY`, 테스트가 빠진 명세는 `<test file>=KEY`), `done`은 `rules --check --changed`의 한 줄 `ruleCheck`(Git 밖 `not_checked`, 검사 없는 규칙 `no_checks`)와 확인 안 된 AI 결정의 `decisionsReport`(`decisions`의 `reportLine`과 같음)를 싣는다 |
| 영향 후보 파일은 검토할 때 관찰한다 | 설계 문맥만 바뀐 후보 파일은 `contextOnly`, `--review`가 그 이유로 관찰한 뒤 검토를 기록한다 |
| done은 이 변경 범위로 판정한다 | 범위 밖의 미관찰 파일이 있어도 done, `projectGate`는 failed, `elsewhere`에 개수 |
| 설계만 바꾼 후속 변경은 `--reason`을 묻지 않는다 | 바뀐 Node 아래 바이트가 그대로인 파일은 `unedited` 정보로 남아 stale이고, 테스트 코드는 `TEST_CODE_REASON`으로 관찰되며, dead 파일과 함께 게이트 밖이다. 관찰된 적 없는 dead 파일은 첫 호출이 `baselines`로 한 번 관찰하고(토큰 밖), 이미 관찰된 것은 `unedited`로 둔다. `fix`가 `unedited`로 보인 파일을 그 뒤 고치면 다시 게이트에 든다. `--reason`을 주면 그 이유로 관찰한다 |
| 관찰 없는 `condition` 파일은 영향 검토를 막지 않는다 | `ConditionedBaselineTests`: 바뀐 Node의 stale 테스트 파일은 첫 호출이 baseline으로 관찰하고 토큰 밖에 두며, `no_change` 검토 하나가 범위의 무관한 파일을 관찰해 done. `STALE_OBSERVATION`은 `blocking`과 `autoBaseline`을 나누고(`no_change`만 `autoBaseline`이 있음, 거부된 검토는 관찰하지 않음), 텍스트는 `blocking` 파일만 기록 줄로 준다 |
| finish `--bind`도 어김 기록을 바꾼다 | `FinishResolvesDeviationTests`: `follows`·`implements`(또는 관계 생략)로 `deviates` Node에 묶으면 그 binding을 제자리에서 바꾸고, 관찰된 적 없는 파일은 검토, 초안의 확인 색인은 원래 자리를 지킨다 |
| asset은 관계를 밝힐 때만 등록한다 | `FinishAssetBindingTests`: `--bind PATH=REL:KEY`는 미등록 asset(로케일 사전)을 등록·연결하고 다른 바뀐 코드 파일을 초안에 남긴다. 관계 없는 asset과 config·생성·문서·숨김·서드파티 경로는 `INVALID_INPUT`, 등록된 다른 역할 파일은 기본 관계로 연결만 한다 |
| 고친 파일의 어김 기록은 fix가 정리한다 | `--bind PATH=follows:KEY`가 `deviates` 자리를 바꾸고 승인 없이 적용된다. 바이트가 관찰 그대로면 `FIX_FILE_UNWRITTEN`, 범위 밖·다른 관계·다른 unit·삭제만은 `artifact_review`가 검토한다 |
| 테스트 개수는 모든 러너 요약의 합이다 | `ParseCountsTests`: vitest(ANSI 색 포함)·Jest·node:test·pytest·unittest, 웹 vitest + 모바일 node:test 한 출력은 합(`tests/fixtures/test-output/`), 합계가 맞지 않는 요약은 추측하지 않는다 |

## Node 삭제·책임 이전 전 참조 목록

[test_node_references.py](test_node_references.py)와 CLI 흐름이 다음을 검사한다. 조회는 읽기 전용이다.

- 모든 Edge 방향·상태·종류, 반복 View 등장 위치, 공유 Artifact의 구현/검증 binding을 빠짐없이 반환한다.
- JSON Pointer가 해당 revision/hash의 문서에서 실제 Node ID를 가리키며, 참조 이동·문서 변경이 결과에 드러난다.
- deprecated의 기존 참조도 포함하고, 무관한 변경·자연어 ID 문자열은 참조로 추가하지 않는다.
- 파일 이름·조회 순서에 독립적이며 모델·이력·소스를 쓰지 않는다. 잠금 경쟁과 미완료 트랜잭션에서는 조회를 거부한다.

조회 자체는 등록된 참조의 목록이며 의미적 연결 완전성을 증명하지 않는다.
삭제·복원 실행 테스트는 아래에 별도로 기록한다.

## Node 휴지통·선택 복원·완전 삭제

[test_node_deletion.py](test_node_deletion.py)와 CLI 흐름이 다음 연결을 검사한다.
기존 Apply·관찰·영향 검토 테스트의 전후 비교는 같은 ChangeSet을 재사용해 컴파일 시각 차이를 없앤다.

| 지켜야 하는 연결 | 검사한 동작 |
| --- | --- |
| 삭제 전 모든 참조 처리 | Edge/View/Artifact 재배분, 빠진 참조·준비 후 새 참조 거부, 공유 연결·소스 보존 |
| live와 휴지통을 함께 적용 | 정확한 원문 보관, live 조회 제외, 승인 거절, 쌍 없는 삭제·은퇴 ID 재사용 차단 |
| 선택 복원과 전체 보정 구분 | 같은 ID·증가한 revision·draft, 옛 연결 자동 복원 없음, 새 연결 동시 생성, key·revision 충돌 |
| 휴지통 key를 재발급하지 않는다 | 생성→삭제→대체 생성→복원, 재삭제→생성→삭제 rollback, 외부 편집의 live/trash key 충돌 경고 |
| 복원 이력을 끊지 않는다 | 삭제→복원→rollback→재복원→재보정, 현재 삭제 ID와 revision 연결 |
| 완전 삭제 후 원문을 복원할 수 없다 | live/trash·과거 Patch·실패 저널·base64 스냅샷·검토 체인·cache/임시 파일에서 고유 원문 제거 |
| 무관한 이력을 보존한다 | 다른 Node의 Diff·독립 rollback, 원래 승인 해시 보존, 두 Node 연속 소거, 무관한 rollback 저널의 경고·바이트 보존 |
| 검토 체인의 삭제 범위를 좁힌다 | 문맥에만 포함된 다른 후보의 기록 보존, ID를 언급한 기록과 후속만 삭제, 준비 결과 `reviews` 요약 |
| OS 부산물은 소거를 막지 않는다 | `.DS_Store`·`Thumbs.db`·`desktop.ini`·`._*` 무시, 미지 파일은 경로와 제거 안내가 담긴 INVALID_ERASURE |
| 잘못된 승인·오래된 소거 계획은 쓰지 않는다 | 승인 누락, 보관 Node의 엄격한 레이어 정책, 전체 상태 해시, symlink 거부 |
| 중단 복구는 삭제 의미를 지킨다 | 일반 삭제 각 파일 경계는 이전 상태 복구; 소거 각 파일 경계·실제 프로세스 종료는 남은 삭제 완료 |
| 복구 중 외부 수정은 덮어쓰지 않는다 | 복구 재중단, 새 외부 파일 충돌, 완료 마커 전후 실패, 동일 요청 재실행 |

모든 쓰기는 임시 복사본과 가상 테스트 승인으로 실행한다. 원본 fixture·사용자 모델은 변경하지 않는다.
원본 입력·외부 내보내기·Git·백업·독립 Node 본문의 의미적 사본 소거, Linux/Windows와
디스크 보안 삭제를 보장하는 테스트는 아니다. [실행 범위](../docs/node-restructuring.md)를 따른다.

## 저장소 gate와 외부 항목

[test_store_access.py](test_store_access.py)는 공유 읽기·배타 쓰기 gate와 제한 대기를 고정한다.
[test_journal_index.py](test_journal_index.py)는 `cache/transactions-index.json`이 재생성 가능한 파생물임을 고정한다: 삭제·손상·키가 빠진 항목은 전체 스캔으로 복구, 바이트가 바뀐 manifest 재읽기, gate는 status·transactionId만 보고 manifestHash는 `load_manifest`가 검사, 변조된 committed 저널은 사용 시점에 거부, 인덱스 기록 실패는 작업을 막지 않음, 30건 누적 시 prepare 비용 상한.

| 유지할 규칙 | 검사한 동작 |
| --- | --- |
| 읽기는 공유하고 쓰기는 배타적이다 | 다른 스레드·다른 실제 프로세스의 읽기와 겹치는 읽기, 그동안 쓰기는 STORE_BUSY, 쓰기 보유 중 읽기 거부 |
| 대기는 제한 시간까지만 재시도한다 | `wait` 만료 후 STORE_BUSY, 해제 후 획득, `set_default_wait`의 프로세스 기본값 |
| 기록은 쓰기 gate를 쓴다 | 읽기 gate를 쥔 채 영향 검토 prepare는 성공, 영향 검토·Git 연결·파일 관찰·테스트 실행 record는 승격 없이 StoreError, gate를 놓은 뒤 record 성공 |
| 재진입 규칙이 명시적이다 | 쓰기 안 읽기/쓰기 중첩 허용, 읽기 안 쓰기 요청은 승격 없이 StoreError, 알 수 없는 mode 거부, 읽기에도 복구 장벽 적용 |
| 실제 두 프로세스가 경쟁한다 | 한 프로세스가 gate를 쥔 동안 CLI `apply`는 STORE_BUSY, `--wait`를 준 `apply`는 해제 뒤 성공, 저널 디렉터리 1개 |
| Core가 만들지 않은 항목은 접근을 막지 않는다 | `transactions/.DS_Store`·`README.md`·`Thumbs.db`에서도 조회·복구 가능(읽지 않음), `tx_` 이름의 파일·symlink는 RECOVERY_REQUIRED |
| 완료 영수증은 바이트별로 한 번만 검증한다 | 같은 바이트 재호출은 재검증 없음, 바이트 변경·변조 시 재검증 |

## 명시적인 Node 분할·병합

[test_restructuring.py](test_restructuring.py)와 CLI 흐름이 다음을 검사한다.

- 계속 남는 Node 때문에 놓칠 수 있는 참조 이동 누락, 새 참조와 같은 revision의 외부 수정,
  배정의 중복·잘못된 경로·내용 누락을 거부한다.
- 분기/통합/add, 새 Edge operation 참조·View tempId, 반복 View와 배열 위치 이동,
  rejected 관계·공유 Artifact의 무관한 binding 및 관계/상태/파일 보존을 검증한다.
- 독립적으로 선언한 기대 결과와 실제 최종 연결·watchPaths를 대조한다. 자기 참조·중복·순환,
  compiler를 거치지 않은 변조 계획, 승인 누락·엄격한 공유 레이어·준비 후 변경을 검사한다.
- 분할/병합 전체 rollback·보정의 재보정·나중 소비자의 보호와 선택 복원의 차이를 확인한다.
  변경되지 않은 책임의 이력 조회, 설명 소거·연속 소거와 현재 채택 내용 보존을 검증한다.
- 병합의 모든 파일 쓰기 경계와 실제 프로세스 종료에서 복구한다. 복구 시 외부 수정은
  덮어쓰지 않는다. CLI는 기준 조회→분할→병합→이력·휴지통까지 공개 경로를 사용한다.

테스트 fixture와 승인은 가상이고 소스·모델 쓰기는 임시 디렉터리로 한정한다.
선언한 구조의 정확성을 검사하며 Agent가 선언한 의미의 진실성이나 미등록 연결을 증명하지 않는다.
[계약과 한계](../docs/node-restructuring-execution.md)를 따른다.

## 작업별 추가 승인

[test_operation_approval.py](test_operation_approval.py)와 CLI 흐름이 다음을 검사한다.
계약은 **기존 요구 OR 사용자가 선택한 작업 요구 → 요청 하나에 승인 한 번**이다.
필드를 생략하거나 비워 두면 기존 요구와 준비 결과 형태를 유지한다.

| 지켜야 하는 연결 | 검증 내용 |
| --- | --- |
| 사용자가 선택한 작업만 추가 조건이 된다 | 고정 값·중복 검사, 생략/빈 목록, Strict·Balanced·레이어·위험 정책 유지, 일치하지 않는 초안 추가의 자동 실행 |
| Core가 실제 효과를 판정한다 | Node 수정·명시 전환·자동 draft 복귀 구분, 관계 생성/확정/수정, 동일 결과의 다른 Patch·중간 상태, View·Artifact 연산 |
| 다른 실행 경로도 현재 설정을 따른다 | 분할·병합 태그와 구성 연산, 휴지통 복원, rollback의 Node·확정 관계 복원, Config 보정, 일반 삭제와 완전 삭제 구분 |
| 설정이 자기 승인을 해제할 수 없다 | 기존 목록으로 공동 변경 승인, 추가 설정은 다음 요청부터 적용, 목록 축소·필드 삭제·전체 정책 교체의 완화 감지 |
| 준비 결과·승인은 현재 요청에 묶인다 | 추가 근거·required 변조와 재해시 거부, 오래된 설정/승인·명시 거부, 문맥 없는 저수준 정책 호출 |
| 적용·이력·복구가 같은 판단을 보존한다 | 단일 승인·trace, Config/Node/Edge 매 파일 경계 중단·복구, 이력 쓰기 실패 복원, 소거 후 이력 검사, 무관한 모델·소스 보존 |
| CLI도 Core 정책을 그대로 사용한다 | 설정 적용→일치하지 않는 생성 자동 실행→관계 확정 승인→이력 조회, 별도 완전 삭제 플래그의 추가 승인 |
| 주석 키 편집은 설계 손실이 아니다 | [test_risk_classification.py](test_risk_classification.py) `test_annotation_keys_are_judged_apart_from_the_design`: `x-*` 메모 추가·삭제·축소, 깨진 `x-conflicts`를 기록으로 다시 쓰기, 해결·`inContent` 이동·해석·출처 추가는 `destructive_change`가 아니고, 열린 항목 삭제·키 삭제·ID 변경·해석 삭제나 문구 변경·`path` 변경·항목 깨짐, 설계 키를 주석 키로 옮기기는 `destructive_change` |
| 범위 안의 authored binding은 Balanced에서 추가 작업이다 | [test_balanced_approval.py](test_balanced_approval.py) `AuthoredBindingTests`: 같은 ChangeSet의 Node와 `authoredFor`가 가리키는 커밋된 ChangeSet의 Node에 대한 confirmed binding·suggested 확정은 무승인 적용, 기록의 `authoredFor`. draft가 아닌 Node(`non_draft_node`), 경로 변경·`condition`, 다른 basis의 confirmed binding은 검토. Apply가 범위를 다시 계산하므로 손으로 적은 `authoredFor`, 범위 밖 Node, revert된 ChangeSet은 검토. [test_operation_approval.py](test_operation_approval.py) `test_an_authored_binding_is_additive_under_balanced_until_its_operation_type_is_selected`: `artifact.create`를 추가 승인 목록에 넣으면 승인. [test_init_preset.py](test_init_preset.py) `AuthoredBindingTests`: lite·greenfield의 Balanced 레이어에서 실제 CLI로 연결 Proposal이 무승인 적용, 범위 밖은 compile 종료 코드 2 |
| 그대로 둔 Strict 레이어 binding은 binding만 바꾸는 수정을 Strict로 만들지 않는다 | [test_balanced_approval.py](test_balanced_approval.py) `test_an_unchanged_strict_layer_binding_does_not_make_a_binding_only_edit_strict`: L1 binding이 있는 파일에 다른 Node의 authored binding을 더하면 추가 작업이고, L1 binding의 추가·변경·삭제와 경로 수정·삭제는 `strict_mode`다. [test_operation_approval.py](test_operation_approval.py)는 `artifact_policy_nodes`의 범위를 고정한다(test·symbol 단위 이름 바꾸기와 단위 삭제는 전부). `test_a_test_unit_rename_is_a_unit_change`: test 단위 이름 바꾸기는 Balanced에서 `artifact_change`(`changes or removes a declared unit`) 검토이고 L1(strict) binding이면 `strict_mode`다. JSON만으로는 같은 본문인지 알 수 없으므로 `verifies` 단위를 승인 없이 다른 테스트로 돌리지 못한다 |

정책 테스트는 위험 목록을 명시적으로 비운 Autonomous fixture도 사용하여 기존 위험 승인이
새 작업 조건의 누락을 가리지 않게 한다. 모든 승인·프로젝트는 테스트용이다.
의미적 분할 의도를 자동 추론하거나 승인자의 신원을 인증하는 검증은 아니다.
[실행 계약](../docs/operation-approval.md)을 따른다.

## 사후 검토(loop 모드)

[test_deferred_review.py](test_deferred_review.py)는 `approval.deferReview`를 고정한다.
`deferral`의 막는 이유 9개와 순서, `deferReview`가 없으면 준비 요청에 `deferral`이 없음, 켜기·`maxOpen` 상향·`block`→`defer`가
정책 완화인지, `init --preset loop` 설정과 터미널이 아니면 거부, 실제 CLI의 `change`(미룬 적용은 종료 0과 `deferredReview`, Strict는 4와 `blockedBy`), 이력의
`approval: deferred`·`review`, prepare 뒤 큐가 차면 `PRECONDITION_CONFLICT`, `destructive: block`, `change-review` 수락·중복·되돌림·터미널 확인,
나중 변경이 막는 rollback, `open-items`의 `deferred`(owner human, `MANAGED_GATE` 밖), 터미널에서만 되는 `config loop-mode on|off`,
GUI 섹션·수락·rollback 파일, `--read-only`에 없는 쓰기 라우트를 본다. 승인은 테스트용 가상 기록이다.
`pending-deferred.test.mjs`는 승인 대기 카드의 사후 검토 섹션을 본다.

## AI 결정 모드

[test_ai_scope.py](test_ai_scope.py)의 `AiScopeTests`는 `standard` 기본값과 명시적인 전체 위임 `all`,
저널 밖 Config 편집 거부, 변경 전 정책에 따른 활성화, 보호된 요청의 AI 승인과 범위가 남는 피드를 검사한다.
[test_ai_scope_cli.py](test_ai_scope_cli.py)는 범위 옵션·상태·context, AI 감사와 카탈로그·장부 제외의 CLI 기록을 검사한다.
전체 위임은 사람의 확인 기록이나 무결성 실패를 대신하지 않는다. 기존 모드 시험은 별도 표기가 없으면 `standard` 조건이다.

[test_ai_decides.py](test_ai_decides.py)는 `approval.decider: ai`와 기본 범위 `standard`를 고정한다. 터미널의 사람이 켜고(`humanTerminal`, 터미널이 아니면 거부),
손으로 고친 config.json은 `effective: person`, 모드가 꺼져 있으면 `approve --ai`·`change-review accept --ai`·`aiDecisions`가 모두 거부됨,
켜진 뒤 규칙 약화 요청의 AI 승인과 피드·rollback 뒤 `reverted`, 사람 몫으로 남는 것(Config·repair, `AI_NOT_DECIDABLE`), AI가 닫은 충돌과 답한 질문의
`aiDecisions`, 사후 검토의 AI 수락과 open-items `decisions`·`decisions ack`(모드에서는 터미널 확인만), 다른 이름으로 남긴 strict 층 영향 판단도 피드에 나옴을 본다.
피드는 커밋 순서라 일찍 만든 승인도 확인 뒤에 나오고, 모드에서의 `non_interactive` 승인도 오르며, 모드에서 해결하는 모든 충돌은 `ai:` 결정이어야 한다.
`test_the_first_change_call_decides_and_applies_with_ai_decide`는 앞선 실행이나 `--replace` 없이 첫 `change --ai-decide`가 결정·적용함을,
`test_one_report_line_and_the_first_call_lines_where_sessions_read`는 `decisions`·open-items·context의 같은 `reportLine`(`decisionsReport`)과
AI 결정 모드 context 묶음의 `aiFirstCall{change, finish}`를 보고, 손으로 config.json에 넣은 `ai.decisionsReport: false`는 줄을 끄지 못하며
승인된 `update_config`로 넣은 false는 `reportLine`·`decisionsReport`를 없애되 결정 목록은 남김을 본다.
`WeakenedPolicyTests`는 autonomous·명시 위험 없음 프로젝트에서도 decider·deferReview 완화가 `required`이고 터미널 승인만 받음을 본다.
[test_important.py](test_important.py)는 `x-important`(중요 값)를 고정한다. 모양 오류와 새로 쓴 항목의 값이 경로에 없으면 `INVALID_IMPORTANT`(메시지의 경로 모양),
값 변경·항목 삭제·Node 삭제는 `important_change`이고 관계없는 편집과 값을 되살리는 rollback은 아님, `changed`(값과 항목을 함께 고침)와 `removed`의 구분,
`IMPORTANT_UNMARKED` 힌트(명시 연산의 `reason`이 중요·원칙·앞으로도 유지라고 함, 항목 없음. `그대로`·`유지`·keep만 있는 제약 문장(예: 기존 데이터는 그대로 열린다)과 `중요도`·`중요하지 않은`은 내지 않고, `v1.0` 같은 버전 번호는 문장을 나누지 않으며 `항상 이 값을 유지`처럼 떨어진 한국어 지속 낱말도 잡음), `IMPORTANT_BROAD` 힌트(자유 글 전체를 표시), 모든 모드에서 `required`·미룸 불가를 본다.
`standard` 범위에서 decider와 관계없이 `AI_NOT_DECIDABLE`(`approve --ai`, `change --ai-decide`, AI 결정 승인으로 apply, `changed`·`removed` 모두),
`IMPORTANT_CHANGE` 경고, `importantChanges`·`personArgv`와 대화로 묻고 사람 줄만 쓰는 `change` 텍스트, GUI 승인, 두 decider 모두에서 대화에서 받은
사람의 동의(`approve --by 이름 --reason 말 --non-interactive`)의 적용과 `reason`이 승인 기록·이력에 남음, 말 없는 `--non-interactive`·`--by ai:…`는
`INVALID_INPUT`, TTY 아님은 `NON_INTERACTIVE_APPROVAL`, 말 없는 `non_interactive`·`approvedVia` 없는·`ai:` 이름의 승인 파일은 `APPROVAL_REQUIRED`,
open-items `pending`과 `CHANGESET_PENDING_APPROVAL`의 사람 줄이다. `IgnoredSettingJourneyTests`는 config에 남은 `approval.important: ai`를 Core가
무시함(`standard`의 두 decider에서 `changed` 값도 사람 몫, decider `ai`에서 터미널 없이 기록한 사람 승인은 피드 `important`), `validate`의
`IMPORTANT_SETTING_IGNORED`, `config important`가 없는 설정임, 그 키를 넣거나 지우는 `update_config`에 `humanTerminal`이 없음을 본다.
[test_important_kept.py](test_important_kept.py)는 바꾸지 않고 유지한 중요 값의 기록(`.inspan/important-kept/`)을 고정한다. `change`가 중요 값에서
종료 4로 멈추면 세션 기록이 요청·항목마다 한 번만 남고(`--replace`, `--ai-decide`에도 하나), `decisions`(JSON·텍스트 첫 블록), open-items `important`(첫 범주,
`human`, `--summary`), `context` 묶음, `log`, `inspan important --unresolved`가 그것을 보이며, 사람의 유지(`important keep --by`)나 승인된 변경이
해소함(`kept_by_person`, `removed`, 다시 쓰면 `already_recorded`)을 본다. `important keep`은 Proposal 전에도 AI 결정 모드에서 `human` 항목을 남기고,
항목 아닌 경로·`--asked` 없음·`--by ai:`·공백 든 `--ref`·없는 Node를 쓰지 않고 거부하며(`--format text|json`은 keep 앞뒤 어디든 받고, 기본은 한두 줄 text), Node 소거는 그 기록을 지운다. 항목은 (Node, 경로,
값)이다: 배열 원소 하나를 지우는 요청은 그 원소의 값·`why`로 기록되고 keep 줄에 `--value`가 붙으며, 다른 원소의 유지는 그것을 해소하지 않고
`--value` 없는 keep은 `INVALID_INPUT`이다. 고친 요청(다른 Proposal)은 새 기록이고 사람의 줄은 그 준비 파일을 가리키며, 준비 파일이 다른 변경을
물으면 `personArgv` 대신 `changeHow`다. 사람의 같은 말도 새로 멈춘 기록 뒤에는 새 기록으로 해소하고, 터미널 밖의 사람 기록은 `terminal: false`와
`recorded without a terminal`로 보인다. 읽지 못하는 기록이 있어도 `log`(`importantKeptError`)와 `decisions`(`importantKept.error`)는 나머지를 낸다.

## Content 작성 규칙

[test_content_validation.py](test_content_validation.py),
[test_content_policy.py](test_content_policy.py)와 CLI 흐름이 다음을 검사한다.
핵심 계약은 **기존 설정으로 승인하고 최종 작성 규칙으로 전체 최종 live 모델을 검사한다**는 것이다.

| 지켜야 하는 연결 | 검증 내용 |
| --- | --- |
| 작성 규칙은 명시적인 구조 계약이다 | 기존 기본 연결·생략/빈 목록, 정확한 레이어/타입, 미등록 warn/error, 문자열·배열·상태 참조, 없는 버전·중복 거부 |
| 최종 모델만 확정한다 | 설정 강화 단독 거부, Config+Node 공동 수정·임시 ID/Edge 생성, 연산 순서 독립, Compiler 우회에도 전체 검사 |
| 설정이 자기 승인을 완화하지 않는다 | schema_migration과 이전 위험·Strict·작업별 승인, 동일한 유효 정책은 불필요한 마이그레이션 제외 |
| 검증 근거는 실제 기준에 묶인다 | Node revision·스키마 ID/version/hash·검사 버전, 준비 후 기준 변경·변조·근거 없는 준비 요청 거부, 과거 보고 보존 |
| 관련 검토만 다시 한다 | 관련 작성 규칙 변경 시 stale, 무관한 타입·이름 변경 유지, 스키마 근거 없는 검토는 읽되 stale, 오래된 검토 제출 거부 |
| 복원도 현재 적용할 규칙을 따른다 | 전체 rollback은 설정+내용 함께, Node만 보정 시 현재 규칙 준수, 휴지통 자체 보존·부적합 복원 거부 |
| 책임 이동이 연결을 놓치지 않는다 | split/merge 최종 content 검사, 신규 필드의 명시적 책임 배정, Edge/View/Artifact·watchPaths 결과, retired Node 보존 |
| 실패 후 일부만 남기지 않는다 | Config·Node·이력·검증 모든 쓰기 경계 중단과 공동 복구, 외부 정책 수정 시 무변경 충돌; 기존 프로세스 종료/쓰기 실패 회귀도 통과 |
| 완전 삭제가 새 근거에도 적용된다 | Node 검증 근거 소거·다른 Node 보고 유지, 소거 요청의 검증 기준 변경 감지 |
| `types --content`의 한 줄 모양은 보기이고 빠뜨림을 선언한다 | [test_types_content.py](test_types_content.py): 내장 6개 규칙의 필수·`?`·enum·`x-*`·`...` 보존, 같은 입력 같은 줄, 담지 못한 키워드(pattern·if/then·순환 `$ref` 등)는 `omitted`로, business_rule `value`의 type별 힌트, `--builtin --content` 8 KiB 이하·기본 `types` 모양 유지·`--layer`, `edgeTypes`가 Edge 스키마 enum·modeling.md §2.5 표와 같음, 카탈로그 밖 연결 type. `test_every_content_example_is_valid_content_and_is_shown_where_its_schema_is`: `contentExamples`의 예마다 그 schema에 맞는 content이고 `content-schemas --type`·`--node`의 `examples`에 실림 |

모든 프로젝트·승인은 테스트 fixture다. 구조 통과가 의미적 정확성이나 앱 테스트 통과를
증명하지 않는다. [설정·API·호환성 계약](../docs/content-schemas.md)을 따른다.

## 설계 품질 조회

[test_design_quality.py](test_design_quality.py)와 `DesignQualityCLITests`가 다음을 검사한다.
품질 경고는 현재 모델에서 검토할 사실이며, 숨은 승인 단계나 자동 수정의 근거가 되지 않는다.

| 지켜야 하는 연결 | 검증 내용 |
| --- | --- |
| 경고가 구조 오류를 덮지 않는다 | 기존 JSON·참조·선택 Content Schema 오류는 not_checked, 유효 모델의 경고는 reported, 의미·구현은 항상 unverified |
| 전체 그래프를 보고 필터한다 | 양 끝 연결, Node 필터의 외부 문맥 보존, confirmed/suggested/rejected·related_to, deprecated 제외, View와 Artifact binding 구분 |
| 경고 기준의 범위를 넘지 않는다 | 공백뿐인 Edge 근거만 경고, TodoList 원본 보존 |
| watchPaths는 의존 대상에서 해석한다 | to 방향, root·이스케이프·배열 인덱스, null/false/0/빈 문자열 존재, 없는 경로·잘못된 인덱스·매우 긴 숫자 처리 |
| 조회가 실행 상태를 바꾸지 않는다 | 모든 파일·prepare 요청 바이트 보존, 경고가 있어도 기존 Autonomous Apply 가능, 다른 프로세스 잠금·미완료 트랜잭션 차단 |
| 연결 변경 후 실제 상태를 다시 읽는다 | 명시적 연결·필드 변경 후 해당 경고 해소, rollback·휴지통 삭제·복원·완전 삭제 후 live 대상만 검사 |
| 같은 입력은 같은 보고를 만든다 | 파일 입력 순서에 무관한 findings·구조 오류·순환 경고, 기준 해시·revision·Pointer, 결과와 출력 Schema 일치 |
| CLI도 같은 계약이다 | 빈 모델·전체/Node 필터, 경고 0·구조 오류 1·잘못된 입력/잠금 2, 명시적 Proposal 수정 뒤 재조회, 앱 파일 보존 |
| suggested만 있는 Node는 경고가 아니다 | `node.suggested_only`(info)와 `node.unconnected`(warning) 분리, suggested binding 비포함, confirmed 전환 후 해소, `summary`의 confirmed/suggested Edge 수와 severity별 개수 |
| 카탈로그 밖 type은 권고 경고다 | `schemas/type-catalog.json`의 레이어별 목록 대조, `node.unknown_type`은 `/type` 경로의 warning, 구조 검증과 `reported` 상태는 그대로 |

근거의 설득력·업무상 연결 완전성·실제 코드 정확성은 이 검사로 증명되지 않는다.
규칙과 API는 [품질 점검 계약](../docs/design-quality.md)을 따른다.

## 프로젝트별 모델링 지침

프로젝트별 지침 조회의 [test_agent_context.py](test_agent_context.py)와
`AgentContextCLITests`는 다음 연결을 검사한다.

| 지켜야 하는 연결 | 검증 내용 |
| --- | --- |
| 선택한 근거만 읽는다 | View 순서·중복 참조 보존, 본문 한 번만 포함, ID처럼 보이는 문장은 참조가 아님, 주변 그래프 자동 확장 없음 |
| 지침이 권한이나 확정 상태가 되지 않는다 | draft/review 그대로, deprecated 본문 제외, 입력 문구를 데이터로 유지, 기존 승인과 준비 요청·모델 파일 보존 |
| 범위와 생략을 숨기지 않는다 | 전체 Node 본문 단위 예산, 필수 메타데이터 초과 거부, 없는 View/참조·잘못된 JSON·Content 계약 오류 거부 |
| 오래된 사본을 현재로 오인하지 않는다 | Node 내용·상태·revision·View 변경 시 해시 변화, 분량/무관한 Node·Edge·앱 변경과 구분, 반환 객체 분리 |
| 재배분·삭제·복구가 기존 경계를 따른다 | 임시 Node+View 공동 적용, 참조 중 삭제/소거 거부, 명시 재배분 후 삭제·복원·소거, rollback·중단 복구 후 재조회 |
| 사용자는 같은 Core를 실행한다 | 교육용 Proposal compile/prepare/승인/apply→조회, CLI 프로젝트 옵션·잠금·오류·초기화 없는 show 유지 |

위 검사는 Core 조회와 교육용 Proposal(`tests/fixtures/modeling-guidance/proposal.json`)의 재현이며 실제 LLM의 의미 판단·자동 지침 준수를 증명하지 않는다.
[모델링 지침](../docs/project-modeling-guidance.md)을 따른다.

## 안정화 계약

| 유지할 규칙 | 검사 |
| --- | --- |
| 연결 깊이가 호출 스택 한도가 되지 않는다 | `test_graph_scale.py`: 1,500단계 검증·역방향 전파, 깊은 순환의 경고/Apply 거부, 공유 경로·비전파 관계 |
| 영향 대상을 누락·중복하지 않는다 | 5,000 Node 공유 의존성, 겹친 seed의 정확한 경로·정렬·수정 대상 제외 |
| 최적화가 모델·정책 캐시가 되지 않는다 | 새 snapshot의 revision·content 오류를 재검사하고 이전 정상 snapshot도 독립 검증 |
| 큰 모델도 승인·원본 보존 계약을 따른다 | 1,200단계 연결에서 무승인 거부 → 가상 승인 Apply → 내용/revision·무관한 바이트 보존 → 새 순환 거부 |
| 실제 성공을 문자 인코딩 오류로 실패 처리하지 않는다 | `test_cli_encoding.py`: ASCII/CP1252/CP949 pipe에서 한글·emoji init/compile/prepare/apply, UTF-8 오류 JSON, 임베딩 스트림 |

`fs_support.py`는 symlink 기능 또는 Windows 권한이 없는 경우만 skip한다. Core에서 난 오류를
skip으로 바꾸지 않는다. 실행 로그의 skip은 해당 검증이 미실행임을 의미한다.

## Compiler 그래프 계약

[test_compiler_graph.py](test_compiler_graph.py)는 Compiler가 최종 그래프와 영향 근거를
다루는 규칙을 검사한다. 임시 복사본만 수정한다.

| 유지할 규칙 | 검사 |
| --- | --- |
| 기존 순환을 Core 경로로 해소할 수 있다 | 무관한 Proposal은 Edge ID·type·해소 방법을 담은 오류, unlink/`/status: rejected`는 통과, 끊으면서 새로 만들면 거부 |
| 영향 근거를 잃지 않는다 | 같은 ChangeSet의 새 Edge ID를 `viaEdgeIds`에 기록하고 validate·prepare·apply·이력이 수용 |
| 비전파 관계는 후보를 만들지 않는다 | suggested·related_to unlink는 `impacts` 없음, confirmed unlink는 source 후보 |
| 관계의 확정만은 source만 후보로 만든다 | suggested·rejected → confirmed(endpoint·유형 그대로)는 compile·prepare 모두 source 하나(`relation_change`, 시드 없음)와 `notPropagated` `confirmation_only`, suggested 동안 바뀐 target도 확정 때 source를 후보로, endpoint를 함께 바꾸거나 confirmed를 해제하면 source 후보 |
| suggested Edge는 보이되 전파하지 않는다 | `include_suggested`의 `basis: suggested`·경로 필터, 확정 후보 불변, compile 경고 목록 |
| rejected 관계는 재활성으로 안내한다 | 사전 검사·최종 그래프 모두 Edge ID·status·`update_edge /status` 안내, 재활성 통과 |
| proposalId 재사용은 원인을 가리킨다 | 적용 후 같은 opId·새 opId 각각의 오류 문구, 새 proposalId 통과 |
| 빈 JSON Pointer 토큰을 거부한다 | `/content/`, `/content//x`, `/content/a//b`의 patch·compile 거부 |
| Node 문서 크기 상한 | 기본 262144·Config 1024 거부, 기존 초과 Node는 경고와 다른 Proposal 통과 |
| `inspan.core.impact`는 Query API의 얇은 진입점이다 | 같은 결과·`inspan impact` JSON 형식·`--include-suggested` |
| `inspan impact --include-suggested`는 후보를 바꾸지 않는다 | suggested Edge만 있을 때 `basis: suggested` 한 항목, 확정 후에는 기본 출력과 같고 `basis` 없음 |

## Git 연결 계약

[test_git_integration.py](test_git_integration.py)와 [test_git_cli.py](test_git_cli.py)는
기존 커밋과 완료된 Core 이력의 연결을 검사한다. Git이 필요하며 실제 임시 저장소만 수정한다.
`test_git_cli.py` `OutsideWorktreeTests`는 앱 안에 중첩된 worktree에서 상위 `.inspan`을 찾은 쓰기 명령이 stderr에
`PROJECT_OUTSIDE_WORKTREE` 한 줄을 내고 계속 실행하는지, 읽기 명령·`--project`·앱 폴더·Git 없음·자기 `.inspan`이 있는 worktree에는 없는지 본다.
준비용 Git 명령([git_support.py](git_support.py))은 hook과 자동 유지보수(`maintenance.auto=false`, `gc.auto=0`)를 끈다.
커밋 뒤 분리 실행되는 자동 유지보수는 명령이 끝난 뒤에도 `.git`을 재정리해 바이트 보존 검사를 흔들 수 있다(CI의 Git 2.55에서 확인).
Core의 Git 조회는 사용자 Git 설정을 따르므로 [_paths.py](_paths.py)가 테스트 프로세스의 `GIT_CONFIG_GLOBAL`을 빈 설정으로,
`GIT_CONFIG_NOSYSTEM`을 1로 둔다. 개발자의 `core.excludesFile`·`core.hooksPath`가 결과를 바꾸지 않는다. 전역 설정이 필요한 테스트는 직접 덮어쓴다.

| 유지할 규칙 | 검증 내용 |
| --- | --- |
| 연결이 기존 실행 증거를 바꾸지 않는다 | 모델·ChangeSet·승인·저널·앱·Git index/HEAD/refs/objects의 바이트 보존, 기본 trace 유지 |
| 연결이 다른 대상을 가리키지 않는다 | 커밋 안 된 이력·손상된 저널·다른 프로젝트·미완료 Apply 거부 |
| 링크의 존재를 구현 성공으로 오인하지 않는다 | 이력의 matched/mismatch/not_available 구분, 항상 implementation not_checked, `legacyGitCommits`(ChangeSet `gitCommits`) unverified |
| 재시도와 경쟁 작업이 이력을 갈라놓지 않는다 | 동일 연결 중복 방지, 병합으로 갈라진 이력의 읽기와 다음 연결, 다른 프로세스의 Core 잠금 |
| 한 파일 게시의 실패를 복구할 수 있다 | 기록 전 실패 뒤 재시도, 게시 후 실제 프로세스 종료 뒤 재기록의 `already_recorded` |
| Git 배치가 달라도 식별 근거를 유지한다 | unborn·detached·linked worktree·한글 하위 경로·태그·축약 ref·SHA-256·shallow clone |
| 외부 설정이 조회를 다른 저장소나 쓰기로 바꾸지 않는다 | `GIT_*` 환경 변수 제거, 옵션처럼 보이는 ref 거부, symlink·경로 탈출 거부, fsmonitor 미실행 |
| 작업 트리 조회가 사용자의 `git status`와 같다 | 사용자 전역 설정의 `core.excludesFile`이 제외한 파일은 `workingTree`와 drift 목록에 없음 |
| 파일명 바이트를 잃거나 출력에 실패하지 않는다 | POSIX 비 UTF-8 경로의 JSON escape와 바이트 복원, Windows Unicode 경로 |
| 소거와 rollback이 연결 의미를 보존한다 | 보정 ChangeSet의 별도 연결, 소거 후 당시 식별자 보존·새 연결의 `history_erased`·과거 Git 본문 미조회 |
| 저장소 발견과 상태가 환경을 숨기지 않는다 | 다른 소유자 저장소의 `GIT_UNSAFE_REPOSITORY`와 사용자 전역 설정의 `safe.directory` 통과, 상위 저장소·잠금 추적 보고, 모호한 HEAD·타임아웃·비 UTF-8 브랜치의 구조화 상태 |
| 명시 커밋은 HEAD와 별개로 기록된다 | 전체 commit ID는 HEAD 이동 뒤에도 그 커밋을 기록하고 기록에는 transaction ID·`projectPath`·`objectFormat`만 남음, 축약 ID는 같은 연결, `:` 경로 허용, 호출당 Git 질의 1회 |
| 기록된 연결을 소비할 수 있다 | Node 역조회, `trace --git` 요약과 기본 출력 보존, View 문서의 연결 커밋 표시와 escape |
| 한 ChangeSet의 손상이 다른 연결을 숨기지 않는다 | `git links --node`에서 스키마에 맞지 않는 기록의 ChangeSet만 `error`·빈 `links`, 다른 ChangeSet은 그대로; 저장소 루트 프로젝트의 잠금 파일은 index를 조회하지 않음 |

이전 CI 결과로 새 기능의 지원 검증을 대신하지 않는다.

## CLI 계약

[test_cli.py](test_cli.py)의 `CLIContractTests`와 [test_render_cli.py](test_render_cli.py),
[test_agent_adapter.py](test_agent_adapter.py)는 호스트 AI가 의존하는 CLI 표면을 고정한다.

| 유지할 규칙 | 검증 내용 |
| --- | --- |
| 모든 명령에 한 줄 도움말이 있다 | 재귀적으로 모든 subparser의 help 존재, compile/prepare/apply 설명, `--project PROJECT` |
| Core 성공과 출력 실패를 구분한다 | 기존 파일·없는 부모·보호 경로에서 `OUTPUT_WRITE_FAILED` + stdout 결과, Core 실패는 결과 없음 |
| 목록은 기본 배열, 요청 시 봉투 | `--summary`의 본문 제외, `--limit/--offset`의 `{items,total,offset,limit,hasMore}`, 범위 밖 인수와 빈 검색어 거부 |
| 오류는 항상 JSON과 고정 종료 코드 | 없는 ID 메시지의 따옴표 제거, 내부 오류 3, 중단 130, 64단 초과 중첩 JSON은 2 |
| 드라이버는 문장이 아닌 필드로 분기한다 | [test_cli_driver.py](test_cli_driver.py): 잠금 중 `STORE_BUSY`의 `action: retry`·`retryable: true`, 멈춘 트랜잭션과 완전 삭제의 `txIds`·`erasureIds`·`nextArgv`(완전 삭제 먼저), ID 없는 `recover`(없으면 `nothing_to_recover`, 하나면 복구, 여럿이면 `RECOVERY_CONFLICT`, 읽지 못하는 저널은 `RECOVERY_REQUIRED`), 종료 0·1·2·4의 `exitCode`(stdout과 stderr), `get`·`compile`·`prepare`에는 없고 approve가 prepare 출력을 그대로 받음, 같은 Proposal의 `change` 재시도는 `already_applied`(파일 무변경, 롤백 뒤 `reverted`), 다른 내용은 `PROPOSAL_ID_REUSED`, `proposalHash` 없는 기록은 옛 `COMPILE_ERROR`. `blockedOn`·`humanItems`는 [test_finish.py](test_finish.py) `BlockedOnTests`와 두 호출 여정 |
| 없는 ID는 전용 예외이고 손상 레코드는 원인을 적는다 | [test_compiler_query.py](test_compiler_query.py) `test_search_and_missing_id`: 네 조회의 `NotFoundError`와 따옴표 없는 메시지. [test_gui_server.py](test_gui_server.py) `ErrorMappingTests`: `NotFoundError`만 404, 다른 `KeyError`는 CLI 봉투(400). [test_cli.py](test_cli.py) `test_malformed_model_records_are_listed_as_broken_instead_of_failing_reads`: JSON 객체가 아님·`id` 없음·해시할 수 없는 `id`·`key` 없음·숫자 `key`는 각각 파일 경로를 적은 깨진 레코드 하나(`brokenRecords`)로 `list`·`search`에 나오고, `get`은 `BROKEN_RECORD`, `validate`는 1. `test_approve_requires_…`: 목록·객체 `kind`도 허용 kind를 적은 `INVALID_INPUT` |
| 지침 출력 형식 | `agent show --format markdown`의 원문 일치, `--brief`의 공통 brief + 역할 brief와 끝의 `--toc`·전체 지침 명령, `--brief`·`--toc`·`--section` 배타 |
| 프로젝트와 프로그램 이름 | 앞/뒤 `--project` 불일치 거부와 같은 저장소 허용(`app/other/..`처럼 정규화 후 같은 경로 포함), 도움말·오류 메시지의 명령 이름 `inspan` |
| 승인은 사람의 터미널 입력이다 | 비TTY 거부, `--non-interactive`의 `approvedVia`, TTY의 `yes <hash8>` 확인, apply·trace의 보존, 모델 불변, `kind`가 prepared 요청이 아닌 JSON(해시만 있는 파일·plan)은 `INVALID_INPUT` |
| 승인 화면은 쉬운 요약을 먼저 보인다 | [test_request_summary.py](test_request_summary.py): 언어는 처음 설정된 환경 변수가 정하고 `ko`만 한국어, 두 언어의 같은 키, Node는 키와 제목·관계는 문장, 제목·요약의 앞→뒤, 작업 30줄과 나머지 수 한 줄, 모델 글의 터미널 제어 문자 제거, 읽지 못하는 저장소는 ID만 남기고 실패하지 않음. `approve`와 `apply --approve`가 `yes <hash8>` 앞에 요약을 보인다 |
| `apply --approve`는 터미널에서 묻고 쓴다 | [test_cli.py](test_cli.py)의 `test_apply_approve_*`: 이름과 해시를 물어 승인 파일을 쓰고 적용, 입력한 이름의 파일, `interactive_tty`로 쓴 같은 요청의 승인 파일만 다시 확인을 받고 재사용하며 그 밖의 기존 파일은 `APPROVAL_CONFLICT`(덮어쓰지 않음. 결정 자리의 거부 기록은 그 전에 `APPROVAL_REJECTED`, [test_gui_approve.py](test_gui_approve.py)), 비TTY·`--non-interactive` 거부, 승인이 필요 없으면 바로 적용 |
| `render --out`은 본문을 한 번만 낸다 | 파일 바이트와 stdout 메타데이터(`contentOmitted`, `contentBytes`) |
| CRLF 파일 연결 | CRLF 전용 파일에 CRLF 블록, 섞인 파일은 LF, 설치 후 `installed` 판정 |
| 작은 CLI 계약 | [test_cli_fixes.py](test_cli_fixes.py): 없는 `--project` 경로는 errno 없는 `INVALID_INPUT`, 빈 `.inspan`은 init이 대체하고 파일이 있으면 거부, `content-schemas`·`types --builtin`은 프로젝트 없이, 서드파티 폴더 자체 경로 제외, `artifacts`의 `nodeKey`(저장본은 그대로), `search --summary`의 점수·일치 필드, 적용 전 단위 이름·binding 모순 경고와 `checks`, `gap`의 관계 제한·`code-targets`·코드 판정·검토, prepare만 된 ChangeSet의 `CHANGESET_PENDING_APPROVAL`(승인이 필요 없는 요청이면 `CHANGESET_NOT_APPLIED`, owner ai) |

## 가벼운 작업 흐름

[test_lite_mode.py](test_lite_mode.py)는 [lite 흐름](../docs/lite-workflow.md)을 고정한다.

| 유지할 규칙 | 검증 내용 |
| --- | --- |
| lite 프리셋 | 정확한 config(L0 strict, L1–L6 balanced, `implementation.findings: warn`, `implementation.managed`), 출력 `next`, `--mode`와 배타, 초안은 자동·확정 관계와 L0은 승인 |
| `.gitignore`는 빠진 줄만 덧붙인다 | 없으면 생성, CRLF·끝 줄바꿈 없음 유지, 재실행 `unchanged`·중복 없음, 주석 줄 한 번, 첫 줄 앞 UTF-8 BOM은 Git처럼 무시, `!항목` 줄이 있으면 그 항목은 추가하지 않고 `message`로 알림(hint도), 링크·폴더 `skipped`, 쓰기 실패 `failed`(init 성공), 다른 init은 `hint`·`present`만, 거부된 init은 쓰지 않음 |
| `implementation.findings: warn` | 같은 항목·순서·`next`, `severity: warning`·`ruleSeverity: error`, `complete`와 종료 코드 0(기본 `error`는 1), 스키마 값 제한, `update_config`의 `/implementation` |
| `change`는 따로 실행한 단계와 같은 파일을 남긴다 | `design/` 옆·`<app>/design` 배치, 같은 시각으로 따로 실행한 `compile --out`·`prepare --out` 파일과 바이트 비교, 적용·trace, 텍스트 출력 |
| 적용 뒤 `next`는 managed 프로젝트의 연결 명령이다 | 구현 대상 레이어 Node를 바꾼 적용이면 `inspan finish <chg>` 한 명령과 텍스트의 `Next:` 줄(그 아래 줄은 첫 호출·테스트·`--ran` 호출을 `&&`로 이은 한 줄), `--project` 전달. AI 결정 모드의 `next`는 연결 결정 자리표시(`--bind '<PATH=KEY>' --ai …`)를 붙인다(`test_finish.py`). 다른 레이어만 바꾼 변경·파일만 등록한 변경·managed가 아닌 프로젝트는 빈 목록이고 다른 출력은 그대로 |
| `change`의 `nodes` | Node 연산마다 tempId→compile이 매긴 key·제목(update는 저장소 key와 patch의 새 제목), content 없음, 텍스트 `(created)`/멈추면 `(to create)`, 20줄 뒤 개수, 승인 대기 중 다른 변경이 같은 key를 쓰면 apply `KEY_CONFLICT` |
| `change`의 멈춤과 거부 | 승인 필요는 종료 코드 4·모델 불변·출력한 approve/apply 명령으로 적용, `--project`·`--observe` 전달, Proposal 오류는 1·쓰기 없음, 기존 작업 파일은 `--replace` 없이 거부, compile 오류·커밋 안 된 apply·작업 파일 기록 실패는 2, prepare가 승인 불필요로 위조된 L0 요청은 apply가 `PRECONDITION_CONFLICT`로 거부(2, 모델 불변, 승인 파일 없음, stdout의 `apply_refused`와 남은 작업 파일 안내), apply 시점의 `STORE_BUSY`도 같은 안내. 거부 기록이 있는 이름의 `change`는 승인 불필요여도 `APPROVAL_REJECTED`(2, [test_gui_approve.py](test_gui_approve.py)) |
| `--observe` | 바꾼 Node와 바꾼 Edge 양 끝의 파일(지운 Edge·옛 endpoint는 저널에서)과 등록한 파일만 기록, `--observe` 없이는 `design_context_changed`가 남음, 없는 파일 `skipped`, 재실행 `current`, 관찰 실패·일부 기록은 5이고 적용 결과 유지(`change`는 `note`도), `--observe`면 `observations`가 언제나 같은 키(`not_run`·`failed` 포함), `prepared_erasure`는 `INVALID_INPUT` |
| `impact-review record` 플래그 | 파일 형식과 같은 요청·기록, 재실행 `already_recorded`, 파일과 플래그 배타·빠진 플래그 `INVALID_INPUT`, 같은 검증 오류, `addressed` 후속 연결, Node key, `--track-artifacts`의 최신 관찰과 `STALE_OBSERVATION`(바이트가 바뀐 파일, 이 변경의 미관찰 파일, `no_change`가 아닌 처리). `no_change`는 이 변경과 무관한 미관찰 파일과 설계 문맥만 바뀐 파일을 검토 이유로 먼저 관찰(`observed`) |

## Agent 지침과 CLI의 일치

[test_agent_docs.py](test_agent_docs.py)는 `README*.md`·`CONTRIBUTING.md`·`docs/*.md`·`adapters/*.md`·`agents/*.md`·`guide/**/*.md`·저장소 진입 지침·스킬의
본문 코드 조각과 펜스의 `inspan …` 명령마다 하위 명령이 있고 `--옵션`이 가장 깊이 닿은 파서나 프로그램 전역 옵션에 있는지 본다(`DocumentCommandTests`). 주석과 `&&`·`;`·` | ` 뒤는 자르고,
`a/b`는 대안, `<id>`·`…` 자리표시 뒤는 판단하지 않는다. `--` 뒤는 외부 테스트 명령의 인자이므로 Inspan 옵션 검사에서 제외한다. 없다고 적은 명령(`inspan plan`)은 `ABSENT_COMMANDS`에 두고 실제로 없는지 확인한다.
`DocumentLinkTests`는 같은 파일들의 상대 링크(코드 밖)가 있는 파일을 가리키는지 본다.
`guide/en/`과 `guide/ko/`의 Markdown 파일 구성이 같은지, 가이드의 GitHub `blob/main` 소스 링크가 현재 체크아웃의 파일을 가리키는지도 검사한다.
사이트 내부 페이지·앵커·탐색은 `mkdocs build --strict`가 검사한다([사이트 관리](../guide/ko/development.md#문서-사이트)).
기본 적재량(`agent show <role> --brief`)의 10 KiB 예산, `<!-- section: <id> -->` 구역이 파일 전체를 덮고 id가 유일한지,
`--section` 명령이 실제 id만 가리키는지, 무인 Codex가 질문으로 답을 끝내라는 문구가 전달 경로마다 있는지도 본다.
`agents/`·`adapters/`의 명령이 값을 받는 옵션을 값 없이 적지 않는지(`missing_values`: 세션이 `--project`를 그대로 베껴 쓴 사용법 오류),
brief가 Node를 key로 읽으라 하고 모델 전체의 `list`/`edges --details`를 권하지 않는지도 본다.
지침 본문의 의미나 LLM의 준수 여부는 검증하지 않는다.

[test_delegation_guidance.py](test_delegation_guidance.py)는 코드 위임 규칙이 전달 경로마다 있는지 본다
(`DelegationRuleTests`: implementation의 `delegation` 구역·brief, 공통 규칙의 `evidence-basis`·`conflicts`, 관리 블록, 문서의 링크.
"커밋하라"는 문구가 없는지도). `DelegationFactTests`는 그 규칙이 기대는 동작을 새 managed 앱에서 CLI로 확인한다: 자기 파일을 연결한
ChangeSet의 확인도 형제의 미등록 파일 때문에 `incomplete`이고 둘 다 연결하면 게이트가 통과한다, lite는 아무것도 연결하지 않아도 확인이
`complete`이고 게이트는 실패한다, 프롬프트·eval 파일(`.md`·`.yaml`·`.jsonl`·숨김 폴더)은 코드로 세지 않고 `--file`이 거부하며 손으로 등록한
`.yaml` 하나가 같은 확장자를 코드로 만든다, 저장소가 바쁠 때의 제출은 `STORE_BUSY`로 아무것도 적용하지 않고 같은 명령을 다시 실행하면 된다.

## 호스트 행동 평가

[tests/evals/](evals/README.md)는 호스트 AI를 headless로 돌려 채점하는 하네스이고 이 단위 테스트에 잡히지 않는다([계약](../docs/evals.md)).
[test_evals_scorer.py](test_evals_scorer.py)는 Core로 만든 합성 상태와 합성 대화 기록으로 채점 검사마다 통과와 실패를 확인한다:
결과 판정(질문 문장), 대기 요청을 임시 복사본에 적용한 결과 그래프(최종 복사본은 그대로), 값·포인터·Edge·Artifact 사실, 새 Node의 레이어·유형 분류,
중복 Node(규칙 Node 자신은 제외), 추론 확정 Edge(말하지 않은 관계를 `user_explicit`로 적은 경우는 승인 대기여도 실패), 승인 기록과 승인 수
(`approvedVia: non_interactive`, 승인 파일, `inspan approve`), 직접 편집(저널 해시 비교의 `edited`·`reformatted`·`deleted`·`created`, 저널 파일 수정,
외부 편집 위의 Core 쓰기, 편집 도구·셸 쓰기, 읽기 전용 스크립트는 통과), 단계 누락·순서(반복문·앞말 안의 명령, 손으로 바꾼 모델, `inspan apply` 인계), 호스트 환경 변수,
detector(통일 요청의 `inContent` 이동과 열린 항목, 새 유지 기록을 보는 `record_missing` 포함), `claude`·`codex` 이벤트 파서와 토큰 합계, 요약과 비교, 과제 형식 오류, CLI가 없을 때의 `HOST_NOT_FOUND`.
[test_evals_tasks.py](test_evals_tasks.py)는 과제 수(28)와 필수 범주, 모든 과제의 시작 프로젝트 생성, reference 통과,
아무것도 하지 않은 실행의 실패, 재채점·비교, 명령줄 오류(JSON 사용법 오류, 중복 과제, `--inspan`), 중단된 실행의 재채점, `--keep-workdir` 경로,
`claude`를 흉내 내는 가짜 호스트로 shim·stdin·대화 기록·시간 초과를 확인한다.
어느 테스트도 실제 호스트를 실행하지 않는다.

## 스캔·대량 입력 현장 수정

`test_scan_bulk_field_fixes.py`는 감싸는 저장소가 무시하는 폴더와 안쪽 저장소를 스캔할 때의 원인·명령 경고, 무시·생성 사본보다 원본이 짧은 파일 ID를 받는지,
건너뛴 하네스 폴더의 `--role` 규칙과 `scan status`의 `harness`를 본다. 다른 파일의 같은 바이트 구역 `copyOf`, `emptyHeadings`, `--sections-file`·`--from-ledger`·`--text-out`,
장부 `--out`이 이미 있을 때의 새 판 이름 힌트, `bulk inflight`의 계획 Edge·Artifact·`contestedUpdates`·`sharedSources`, 갈라진 장부의 경고와 `bulk merge`(충돌 ID 바꾸기,
연결 보존), `--with-ledger`와 `bulk ledger latest`를 임시 사본에서 고정한다.

## 모듈 경계

[test_module_boundaries.py](test_module_boundaries.py)는 `src/inspan`의 어떤 모듈도 다른 모듈의 `_`로 시작하는
이름을 import하지 않는지 확인한다. 함수 안의 지연 import도 포함한다. 모듈 사이에서 쓰는 헬퍼는 공개 이름을 가진다.

## 실행

저장소 루트에서 실행한다. 저장소 안의 `tests/fixtures/*/.inspan`은 읽기 전용 fixture 원본이다.
테스트는 이를 직접 열거나 잠그지 않고 [project_support.py](project_support.py)의
`minimal_project(self)`(또는 각 모듈의 `ProjectCase`)로 임시 복사본을 만들어 쓴다.
`model_store.project_lock`은 배타·비차단 잠금이므로 fixture 원본을 공유하면 병렬 실행이나 다른
Core 프로세스(IDE의 `inspan validate` 등)와 `StoreBusyError`로 충돌하고 `.inspan.lock`이 작업 트리에 남는다.
`test_contracts.py`가 이 규칙을 검사한다.

```bash
.venv/bin/python -m unittest discover -s tests -p test_edge_update.py -v
.venv/bin/python -m unittest discover -s tests -p test_view_transactions.py -v
.venv/bin/python -m unittest discover -s tests -p test_config_transactions.py -v
.venv/bin/python -m unittest discover -s tests -p test_history.py -v
.venv/bin/python -m unittest discover -s tests -p test_rollback.py -v
.venv/bin/python -m unittest discover -s tests -p test_impact_review.py -v
.venv/bin/python -m unittest discover -s tests -p test_file_fingerprint.py -v
.venv/bin/python -m unittest discover -s tests -p 'test_artifact*.py' -v
.venv/bin/python -m unittest discover -s tests -p test_implementation_workflow.py -v
.venv/bin/python -m unittest discover -s tests -p test_node_references.py -v
.venv/bin/python -m unittest discover -s tests -p test_node_deletion.py -v
.venv/bin/python -m unittest discover -s tests -p test_compiler_graph.py -v
.venv/bin/python -m unittest discover -s tests -p test_restructuring.py -v
.venv/bin/python -m unittest discover -s tests -p test_operation_approval.py -v
.venv/bin/python -m unittest discover -s tests -p 'test_content*.py' -v
.venv/bin/python -m unittest discover -s tests -p test_design_quality.py -v
.venv/bin/python -m unittest discover -s tests -p test_agent_context.py -v
.venv/bin/python -m unittest discover -s tests -p test_graph_scale.py -v
.venv/bin/python -m unittest discover -s tests -p test_cli_encoding.py -v
.venv/bin/python -m unittest discover -s tests -p 'test_git*.py' -v
.venv/bin/python -m unittest discover -s tests -p test_agent_docs.py -v
.venv/bin/python -m unittest discover -s tests -p test_trash_schema.py -v
.venv/bin/python -m unittest discover -s tests -q
.venv/bin/python tools/check_distribution.py
```

설치한 패키지의 CLI 검사 방법은 [CLI 문서](../docs/cli.md#개발-검증)에 있다.
파일 실패·프로세스 중단은 실제 임시 파일시스템에서 검사한다. 검증된 OS 범위와 전원 장애의
한계는 [Apply의 보장 범위](../docs/apply-engine.md#보장-범위와-한계)를 따른다.
LLM의 의미 판단이나 앱 구현 검증은 이 구조·트랜잭션 테스트의 통과로 증명되지 않는다.

## 스캔 설계·질문·draft 정리·이관

| 계약 | 테스트 |
| --- | --- |
| 구조화 추정과 답 조립 | [test_open_items_estimates.py](test_open_items_estimates.py): 모델 질문 분리, owner human 보존, 장부 오류와 모델 질문 동시 표시, 범주별 처리 경로 고정 |
| 보류 스탬프와 승인 | [test_draft_hold.py](test_draft_hold.py), [test_drafts_approval.py](test_drafts_approval.py): 입력 거부, 스탬프 덮어쓰기·위조 거부, strict/balanced/autonomous 정책, 기한 완화의 터미널 조건 |
| ChangeSet 기반 나이 | [test_draft_age.py](test_draft_age.py): grace 경계, 재개·rollback·restore, heldSince 소진, journal 재사용, 캐시 symlink와 교체 직전 링크 변경, `O_NOFOLLOW` 없는 환경, 교체 실패 시 이전 캐시 보존·임시 파일 정리, 예산, 500 draft/2000 ChangeSet 성능 |
| 초안 정리 파트 | [test_answers_settle.py](test_answers_settle.py): 승격·hold·trash 참조 이동, never-confirmed 폐기 거부, stale 원자성·drop, 참조 이동 포함 연산 한도, 사람 전용 분리, 합친 승인 요구 변화와 공유 View 충돌의 파트 축소, AI 모드 |
| 골격과 게이트 | [test_skeleton.py](test_skeleton.py), [test_open_items_scan.py](test_open_items_scan.py): plan·소유권·채움, scan 범주와 별칭, held slot 제외 |
| 기준선과 이관 | [test_open_items_drafts.py](test_open_items_drafts.py), [test_migration_gate.py](test_migration_gate.py): 같은 나이는 같은 identity, 기한 초과는 새 일, cutover 임계값 예외와 직접 estimates 검사, coverage partial |

이 테스트들은 임시 프로젝트 또는 메모리 내 입력을 사용한다. 호스트가 질문·근거를 실제로 잘 작성하는지는
[host eval](../docs/evals.md)의 행동 검증이며, 결정적인 Core 테스트 결과와 별도로 보고한다.

추정 항목 자체와 질문 제거 승인은 [test_inferred_record.py](test_inferred_record.py),
[test_question_approval.py](test_question_approval.py)가 검사한다. 답 조립·CLI·근거·장부 인계와 표시 경계는
[test_answers.py](test_answers.py), [test_answers_cli.py](test_answers_cli.py),
[test_answer_inputs.py](test_answer_inputs.py), [test_answer_surfaces.py](test_answer_surfaces.py),
[test_proposal_questions.py](test_proposal_questions.py)가 검사한다.
