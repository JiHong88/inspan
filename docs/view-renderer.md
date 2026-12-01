# View 문서 출력

`inspan render`는 기존 View의 section 순서와 Node 참조를 따라 현재 설계를 Markdown 또는
독립 HTML 문서로 출력한다. 원본은 계속 JSON이다. 출력 문서를 편집해도 모델로 역반영하지 않는다.
저장소에 두는 문서는 [생성 문서](#생성-문서)로 등록해 `inspan render --doc PATH`가 다시 쓴다.

```sh
inspan views --project /path/to/app
inspan render v_design --project /path/to/app --out design.md
inspan render v_design --project /path/to/app --format html --out design.html
inspan render v_design --project /path/to/app --lang ko --out design.ko.md
inspan render v_design --project /path/to/app --lang ko --compact --out design.ko.md
```

`v_design`은 조회한 실제 View ID로 바꾼다. `--format`은 `markdown`(기본) 또는 `html`이다.
`--lang`은 `en`(기본) 또는 `ko`로, 고정 문구(안내문·`Source`·`Node` 등)만 바꾼다. 모델 텍스트와 layer·type·lifecycle 값은 번역하지 않는다.
`--compact`는 [간결 Markdown](#간결-markdown)이다. `--format html`과 함께 쓰면 `INVALID_INPUT`이다.
`--out` 없이 실행하면 stdout은 다른 CLI 명령처럼 JSON이며 `content`와 출처 메타데이터를 담는다.
`--out`은 JSON wrapper가 아닌 UTF-8 문서 본문을 새 파일에 저장하고, stdout에는 `content`를 뺀
메타데이터에 `contentOmitted: true`, `contentBytes`, `outputPath`를 더해 출력한다(본문은 한 번만 쓴다).
기존 파일·링크·`.inspan`·잠금 파일·`.git`에는 출력하지 않는다. 대소문자 별칭과 canonical 폴더로 향하는 경로도 거부한다.

## 출력과 현재성

- View의 title·description·section 순서를 보존한다. 각 Node의 title·summary·key·layer·type·revision·lifecycle과 content를 표시한다.
- content는 GUI 상세(`gui/static/content.mjs`)와 같은 규칙으로 읽기 좋게 풀어 쓴다. 첫 `description`은 도입 문장,
  짧은 값은 키-값 목록, 문장 배열은 목록(`steps` 등은 번호), 식별자 배열은 칩, 같은 모양의 객체 배열은 표,
  객체는 중첩 묶음이다. 순서도 GUI와 같다(짧은 값 → 문장 → 목록 → 표 → 중첩). `states`·`transitions`는 시작 상태별 전이로 묶는다.
  모든 키는 라벨 옆에 그대로 보이고 값도 빠짐없이 나온다. 번역 라벨이 없는 키는 en 문서에서 읽기 쉬운 이름으로 풀고(`caseWorkFirstStep` →
  "Case work first step") 원래 키를 옆에 작게 둔다(GUI와 같은 `humanize`). 대소문자만 바뀌는 키(`area`, `URL`)는 키만 둔다.
  `humanize`는 영어를 만들므로 ko 문서는 번역 라벨이 없는 키를 키만 둔다. 깊이 4를 넘는 부분만 작은 JSON 블록으로 둔다.
  HTML은 Node마다 원본 JSON을 접힌 `<details>`로 함께 둔다. Markdown은 읽는 형태만 낸다.
- 문서 머리에 목차(section → Node 제목, `#section-N`·`#node-<id>` 링크)를 둔다. Node 메타데이터(key·layer 이름·type·lifecycle·revision)는
  한 줄(HTML은 배지)로, Node ID는 Node 끝에, View ID·`sourceHash`는 문서 끝에 작게 둔다.
- 같은 View 안에서 공유된 Node는 처음에 본문을 표시하고 이후 section에서는 내부 링크로 참조한다.
- `sourceHash`는 해당 View와 참조 Node 문서의 해시다. Node가 변경되면 같은 View를 다시 출력해도 결과와 해시가 갱신된다.
- `format`과 `lang`은 `sourceHash`에 넣지 않는다. 해시는 모델 입력만 가리키므로 한 View의 en·ko 파일은 같은 해시를 가진다([보고서](report.md)는 `lang`을 넣는다).
- 관련 없는 Node의 변경은 문서 본문과 `sourceHash`를 바꾸지 않는다. 이 해시는 전체 프로젝트·승인·구현 검증의 증거가 아니다.
- Node를 직접 편집한 완료 ChangeSet에 [Git 연결](git-integration.md)이 기록되어 있으면 Node 상세에
  연결 커밋(commit ID·actor·기록 시각·ChangeSet ID)을 표시한다. 저장된 기록만 읽으며 Git을 실행하거나
  현재 상태(`current`)를 검사하지 않는다. 연결은 구현 증명이 아니라는 문구를 함께 출력한다.
  표시된 연결은 문서의 일부이므로 `sourceHash`에 포함되어 새 연결 기록은 해시를 바꾼다.
  `git-links/`가 없는 프로젝트는 이력을 읽지 않는다. 읽을 수 없는 이력·기록은 `warnings`에 남기고 문서는 출력한다.
- HTML은 section의 제목에서 `1.`·`2-1.`·`1.2`로 시작하는 부분을 번호로 구분한다. `3 months`처럼 구분자가 없는 숫자는 제목의 일부다.
  Node의 키·값과 중첩 묶음의 계층을 구분해 표시한다. 단어는 쪼개지 않고, 넓은 표는 옆으로 스크롤한다.
- HTML 스타일은 [설계 점검 보고서](report.md)와 공유하는 `view_renderer.DOCUMENT_STYLE`과 View 전용 `VIEW_STYLE`이다.
  색은 `gui/palette.json`에서 만든 토큰(`report.tokens.render_css('document')`)만 쓴다. OS 다크 모드를 따르고 인쇄는 라이트로 고정한다.
- HTML은 외부 파일·스크립트·폰트를 요청하지 않는다. 제목·설명·content의 키와 값을 모두 escape한다.
  Markdown도 헤더/링크 문법과 코드 fence 탈출을 막으며 원본의 HTML을 실행 문서로 취급하지 않는다.

읽는 동안 Core 잠금과 복구 gate를 사용하고 한 snapshot을 검증한 후 렌더링한다. 미완료 Apply는 출력하지 않는다.
View 레코드가 깨졌으면 `BROKEN_RECORD`다. 모델에 다른 오류(잘못된 JSON/Schema/그래프, 끊어진 Node 참조)가 있으면 문서는 만들되
깨지거나 없는 Node를 자리표시로 두고 `brokenReferences`(`{nodeId, state: broken|missing, path?, cause?}`), `validation.structural: failed`,
`validation.errors`를 담는다. 안내문도 실패 문구로 바뀌고 CLI는 종료 코드 1이다. 자리표시는 `sourceHash`에 들어간다.
이런 문서는 파일로 남기지 않는다: `--out`과 GUI 저장은 `INVALID_MODEL`로 거부한다.
`structural: passed`는 **구조 검증 통과**만 의미한다. 문서와 JSON 결과에 의미·구현 검증은 미확인으로 표시한다.
`--out` 문서는 조회 시점의 snapshot이며 원본이 바뀌어도 그대로다. 생성 문서는 상태가 `stale`이 되고 `render --doc`이 다시 쓴다.

`--out`은 배타적으로 새 파일을 만들고 동기화한다. 쓰기 실패 시 불완전한 파생 파일이 남을 수 있어
오류 후 재생성 전에 확인해야 한다. 모델은 수정하지 않는다. 파일시스템의 비협조적 동시 경로 교체까지
보장하는 문서 저장 트랜잭션은 아니다. 출력은 Core의 Node 소거 범위 밖에 있으므로 별도 보관/삭제가 필요하다.

## 간결 Markdown

`--compact`(API `compact=True`)는 같은 내용을 더 짧게 낸다. 저장소에 두고 AI가 자주 읽는 문서용이다.

- 목차, HTML 앵커, Node 배지 줄(layer·type·lifecycle·revision), Node ID 줄이 없다. section 사이 `---`도 없다.
- Node 제목은 key와 함께 쓴다(`### DOM-015 작업 상태`). summary는 제목 아래 문단이다. 같은 View에서 다시 나온 Node는
  `DOM-015 작업 상태 — 공유 Node.` 한 줄이다. 깨지거나 없는 Node는 ID와 자리표시 제목을 쓴다.
- 모델 텍스트는 Markdown 구조를 바꾸는 것만 escape한다: 첫 글자의 블록 표지(`#` `>` `-` `+` `*` `=` `_` `|` `~`,
  `1.`·`1)`, `[x]:`·`[a\]b]:`), 태그·주석으로 읽히는 `<`(`&lt;`), 이미지 문법 `![`, 표 칸의 `|`, 제목 끝의 ` #`. 텍스트 안에서
  닫히지 않는 backtick 묶음은 묶음째 escape하고(같은 줄의 뒤 code span과 짝이 되지 않게, 줄 첫머리의 fence 포함) 끝의 `\`는
  두 개로 쓴다. 텍스트 안에서 닫히는 code span은 그대로다. 공백은 한 줄로 접는다.
- 안내문과 content 규칙(라벨, 순서, 표, 상태 전이, 연결 커밋)은 일반 문서와 같다.
- 문서 끝 한 줄에 View ID, revision, `sourceHash`를 둔다. `sourceHash`는 일반 문서와 같고 결과의 `options`에 `compact: true`가 붙는다.
- 같은 snapshot이면 바이트가 같다. HTML 형식은 없다.

## 생성 문서

생성 문서는 View 하나의 렌더링을 바이트 그대로 담는 저장소 파일이다(`docs/flow.md`, `.claude/rules/*.md` 등).
손으로 쓰는 문서와 달리 결정은 Node에 있고 파일은 그 투영이다. 손으로 고쳐도 설계가 되지 않는다.

**표지.** `bindings: []`인 Artifact의 `description` 전체가 `inspan:generated view=<View ID>[ lang=en|ko]`이면 생성 문서다
(`artifact_model.generated_marker`, `lang` 기본 `en`). 스키마 필드가 아니라 문자열 관례다([Artifact](artifacts.md#생성-문서-표지)).
형식은 확장자로 정한다(`.md` Markdown, `.html` HTML). 다음은 `invalid`다: 접두어만 맞는 형식, binding·`units`·`condition`,
다른 확장자, `.claude/rules/` 아래의 `.html`, 경로 안의 `-->`. 표지를 주고 바꾸고 지우는 Proposal은 `artifact_change`로 검토한다
([운영 승인](operation-approval.md#artifact-정책-범위)). compile은 형식 오류와 최종 모델에 없는 View를 `GENERATED_DOC_INVALID`로 거부한다.

**생성 렌더**(`render_snapshot(..., generated={artifactId, path, paths})`). 일반 render와 다음이 다르다.

- Markdown은 [간결 Markdown](#간결-markdown)이다. HTML은 전체 문서다.
- 첫 줄은 `<!-- inspan:generated view=… artifact=… : rendering of the Inspan model, do not edit; change the Nodes by Proposal,
  then run inspan render --doc PATH -->`다(`GENERATED_NOTICE`, HTML은 `<head>` 안). 앞부분만 읽은 세션도 생성 문서임을 안다.
- `.claude/rules/` 아래 문서는 그 앞에 `---\npaths:\n  - "glob"\n---` frontmatter를 둔다. glob은 View Node들의 `content.appliesTo`를
  View 순서로 합치고 중복을 뺀 것이다(`rule_paths`). 저장된 값은 `inspan rules`처럼 읽는다(`rule_scope.scope_of`: 문자열 하나는 패턴
  하나, 산문·잘못된 glob은 뺀다). 쓸 수 있는 glob이 없으면 `invalid`다.
- 연결 커밋을 넣지 않고 `sourceHash`에서도 뺀다. Git 연결 기록만으로 문서가 낡지 않는다. 결과 `options.generated`는 Artifact ID다.

**상태**(`generated_docs.doc_state`). 이 순서로 판정한다.

| 상태 | 뜻 |
| --- | --- |
| `invalid` | 표지 오류, `.claude/rules` 문서의 빈 `appliesTo`, 구조 오류 모델, 안전하게 읽을 수 없는 파일이나 관찰 이력 |
| `orphan` | 표지의 View가 없다 |
| `missing` | 파일이 없다 |
| `current` / `unrecorded` | 파일이 렌더링과 같다. 최신 관찰이 그 바이트면 `current`, 아니면 `unrecorded` |
| `stale` | 파일이 Core가 예전에 쓴 렌더링(기준선 관찰의 SHA-256)이다. 모델 변경, 병합, 옛 checkout으로 생긴다 |
| `unwritten` | 기준선 관찰이 없다. 표지를 준 원본이 그대로다 |

기준선은 지금 Artifact로 남긴 관찰이다(`basis.artifactHash`가 지금 Artifact의 hash, `generated_docs.baseline`). 표지 전에 등록 파일로 남긴
관찰은 손글 바이트라 세지 않는다. 표지·경로를 바꾸는 변경도 검토되므로, 그 뒤의 첫 쓰기는 `unwritten`이고 acknowledgement가 없어도 된다.
| `edited` | 그 밖: Core가 쓴 적 없는 바이트, 곧 손편집 |

**쓰기**(`inspan render --doc PATH`(반복), `--docs`: `current`가 아닌 생성 문서 전부, `write_generated_docs`).
쓰기 gate 하나 안에서 판정하고, 쓰기 직전에 파일 SHA를 다시 읽어 바뀌었으면 `GENERATED_DOC_CHANGED`로 거부한다.
없는 폴더를 만들고 링크·일반 파일이 아닌 대상은 거부한 뒤 같은 폴더의 임시 파일을 fsync하고 `os.replace`로 바꿔 넣는다.
운영체제가 지원하는 권한 비트를 유지하며 새 파일은 umask를 따른다. 임시 파일의 권한은 `os.fchmod`로 설정하고,
이 함수가 없는 환경에서는 임시 파일 경로에 `os.chmod`를 쓴다. 권한 설정이나 교체가 실패하면 임시 파일을 닫고 정리하며 원래 문서는 보존한다.

이어서 관찰을 남긴다(`artifact_observation.observe_generated`). 관찰은 렌더 바이트만 남긴다: 쓴 뒤 기록 전에 파일이 바뀌었으면
(`unrecorded` 기록 포함) `GENERATED_DOC_CHANGED`로 거부하고 아무것도 기록하지 않아, 그 편집은 다음 판정에서 `edited`가 된다. 이 관찰이 다음 판정의 기준선이고, 생성 문서의 관찰은 이 경로만 쓴다
([관찰 제외](artifacts.md#생성-문서-표지)). `unrecorded`는 기록만, `current`는 그대로 둔다.

- `edited`는 acknowledgement가 있어야 덮어쓴다: person decider면 `--reason`(loop 모드는 `LOOP_REASON_REFUSED`, 사람이 처리),
  AI 결정 모드면 `--ai ai:<name> --reason … --evidence …`(`inspan decisions` 피드에 보인다). 관찰의 `designChange`로 남는다.
  없으면 `GENERATED_DOC_EDITED`(종료 1)이고 파일은 그대로다. 손편집이 결정한 내용은 먼저 Node Proposal로 옮긴다.
- `invalid`·`orphan`은 `GENERATED_DOC_INVALID`다. 구조 오류 모델은 `INVALID_MODEL`, 생성 문서가 아닌 경로는 `GENERATED_DOC_INVALID`로 호출 전체를 거부한다.
- 결과: `{kind: generated_docs_write, status: written|current|partial|refused, results: [{path, artifactId, viewId, stateBefore,
  action: written|recorded|none|refused, observationId, bytes, error?, acknowledged?}]}`.

재생성(`missing`·`stale`·`unwritten`·`unrecorded`)은 승인이 없다. 승인된 모델의 결정적 투영이고 첫 덮어쓰기 권한은 표지 ChangeSet이 준다.
apply는 `.inspan`만 쓰고 생성 문서 쓰기는 journal·복구 밖이다.

**드러나는 곳.** `current`가 아닌 문서는 open-items [`docs`](open-items.md#생성-문서docs) 범주이고 루프·머지 게이트가 고른다.
편집 hook과 세션 시작 줄은 [Claude Code hook](ai-adapters.md#claude-code-hook)에 있다. `scan inventory`는 표지 경로를 `generated` 역할로 둔다
([Scanner](scanner.md)). 생성 문서는 `implementation-check`의 바뀐 코드와 open-items `code`에 들지 않는다.

## API와 검증

`inspan.report.view_renderer.render_view(project, view_id, format='markdown', lang='en', compact=False)`은
read gate 안에서 `render_snapshot(root, snapshot, checked, view_id, format, lang, *, compact, generated)`을 부르고
`kind: rendered_view`, `format`, `viewId`, `viewRevision`, `sourceHash`, `nodes`(ID/revision), 자리표시가 있을 때의 `brokenReferences`,
`validation`(`structural`·`semantic`·`implementation`·`warnings`, 실패 시 `errors`), `options`(`{'lang': lang}`, 간결이면 `compact: true`), `content`를 반환한다. 고정 문구는 `view_renderer.TEXT[lang]`에 있고
두 언어의 키가 같아야 한다(`test_view_renderer.py`가 검사). 프로젝트 경로는 기존 Core처럼 `.inspan` 경로를 사용한다.
CLI는 프로젝트 탐색 규칙으로 앱 경로도 해석한다.
생성 문서 API는 `inspan.report.generated_docs`의 `generated_artifacts(query)`, `doc_state(root, snapshot, checked, query, artifact)`,
`write_generated_docs(project, paths, *, every, reason, ai_decision)`, `baseline(artifact, records)`, `written_by_core(root, artifact)`(렌더 없이 기준선
관찰과 SHA만 비교: `written`·`unwritten`·`edited`·None), `hand_edited(root, artifact)`(`written_by_core`가 `edited`), `edit_words(config, ai)`다.

실제 파일시스템 테스트로 공유 Node 변경→두 View 출력 갱신, 관련 없는 데이터 보존,
반복 출력, 입력 escape, 실패·잠금·중단/복구, wheel 설치 후 CLI를 확인한다.
HTML/Markdown은 파생 표현이며 GUI 편집, AI 의미 평가, 양방향 동기화는 이 기능의 범위가 아니다.
View는 정적 `nodeIds`라 View에 넣지 않은 새 Node는 생성 문서에도 나오지 않는다.

## 추정 설계 표시

estimate Node는 lifecycle과 별도로 추정 배지로 구분한다. 설계 상태 그래프에는 점선·사선 표식과 해당 범례를 둔다.
추정이 없는 View의 렌더링에는 이 표식을 추가하지 않는다. `open-items`의 모델 질문·estimates·scan·drafts·migration도
공통 범주와 상태를 사용한다. 의미와 작업 절차는 [스캔 설계 계약](scan-workflow.md)을 따른다.
