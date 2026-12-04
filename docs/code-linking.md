# 구현 코드 연결

설계 Node와 구현 코드의 연결에 관한 Core 계약이다. GUI의 "구현 연결" 카드는 여기서 정한 API를 쓴다.
설계는 Node·Edge로 관리되고 구현 코드는 [Artifact](artifacts.md)로 이어진다.

## 원칙

1. **연결은 길잡이다.** 볼 곳을 좁히고, 다시 볼 것을 표시하고, 코드 위치로 가는 길을 준다. Node 내용 변경, 적용
   차단, 승인 판단, 설계 영향 전파, "구현 완료" 판정의 근거가 되지 않는다. 판단은 실제로 읽은 근거로 한다.
2. **좁히되 숨기지 않는다.** 단위로 범위를 좁혀도 같은 파일의 다른 부분이 바뀐 사실은 낮은 강도로 계속 보인다.
3. **흐름 안에서는 연결이 따라온다.** Inspan으로 만들고 고친 코드는 구현 인계를 끝내기 전에 연결 갱신과
   관찰을 갖춰야 한다. 이 조건은 구현 보고의 완료 조건이며 설계 Apply를 막지 않는다.
4. **복구는 제안까지만 자동화한다.** drift를 찾으면 suggested Proposal을 제안할 뿐 연결을 자동으로 고치지 않는다.
5. **근거는 다시 돌릴 수 있는 테스트 코드다.** 흐름 안에서 바뀐 기능 명세마다 테스트 코드를 만들거나 고쳐
   verifies 연결로 등록한다. 누구든(CI 포함) 다시 실행할 수 있는 코드가 1차 근거다. Core는 코드를 실행하지 않으며,
   세션이 실행한 결과는 그 사실을 밝힌 진술로 함께 기록한다.
6. **특정 스택을 강요하지 않는다.** 단위 확인은 언어 문법만 아는 텍스트 스캔이며, 프레임워크를 모르는 단위(`api`·`component`·`store`)와
   지원하지 않는 언어는 `not_checked`로 두고 파일 바이트 기준에 머문다. 코어는 외부 의존성을 늘리지 않는다.

파일 범위를 비교할 때 쓰는 상대 경로의 구분자는 `/`다. Git 밖의 규칙 검사(`rule_check._all_files`)는 파일 시스템 경로를 앱 기준 `/` 경로로 바꾼 뒤
제외 규칙과 `content.appliesTo`를 적용한다. 설계 지연의 `edit_vanished`도 운영체제의 절대·상대 경로 입력을 앱 기준 `/` 경로로 바꾼 뒤 범위와 Git HEAD를 조회한다.
Bash 편집 hook의 `_named`는 세션 폴더 기준 경로를 `/`로 바꾼 뒤 `src/*.py` 같은 명령의 glob과 비교한다. 저장된 Artifact와 Git 경로의 형식은 그대로 유지한다.

## 데이터 모델

### Artifact — 단위와 세밀한 연결

스키마는 `schemas/artifact.schema.json`이다.

```json
{
  "schemaVersion": "0.0.1",
  "id": "a_routes",
  "revision": 3,
  "path": "src/api/bookings.py",
  "units": [
    {"id": "u_7f3a91c2d0e14b55", "kind": "api", "name": "POST /bookings"},
    {"id": "u_0b41de55a2c93f10", "kind": "api", "name": "DELETE /bookings/{id}", "locator": "cancel_booking"}
  ],
  "bindings": [
    {"nodeId": "n_api", "relation": "implements", "status": "confirmed", "reason": "생성 엔드포인트",
     "unitId": "u_7f3a91c2d0e14b55", "nodePath": "/content/endpoints/0"},
    {"nodeId": "n_feat_create", "relation": "implements", "status": "suggested", "reason": "생성 흐름",
     "unitId": "u_7f3a91c2d0e14b55"},
    {"nodeId": "n_timezone", "relation": "implements", "status": "confirmed", "reason": "파일 전체가 시간대 규칙을 따른다"}
  ]
}
```

- `units`(선택): 파일 안의 단위. `id`는 Core가 발급하는 `u_` + hex 16자리이며 같은 Artifact 안에서만 유일하다. Proposal ID·연산 ID·`tempId`로 정하는 결정적 값(uuid5, `proposal_compiler.unit_id`)이라 같은 Proposal을 다시 컴파일해도 같다.
  이름이 바뀌어도 ID는 유지한다. `kind`는 `api | component | store | test | symbol` 중 하나, `name`은 사람이 읽는 식별자
  (API는 `METHOD /path`, 테스트는 테스트 케이스 이름, 컴포넌트·저장소·심볼은 export 이름), `locator`(선택)는 핸들러 함수명 같은 보조 단서다.
  같은 Artifact에서 `(kind, name)` 중복은 거부한다.
- `bindings[].unitId`(선택): 연결을 그 단위로 좁힌다. 없으면 파일 전체 연결이다. 같은 Artifact의 단위만 가리킨다.
- `bindings[].nodePath`(선택): Node 쪽 위치를 JSON Pointer로 좁힌다(`/title`·`/summary`·`/content/...`). **검증 시 해석하지 않는다.**
  Node를 고치면 경로가 사라질 수 있으므로, 해석되지 않는 경로는 오류가 아니라 품질 경고다(원칙 1).
- 중복 금지 키는 `(nodeId, relation, unitId, nodePath)`다. 같은 Node에 파일 전체 연결과 단위 연결이 함께 있으면
  허용하되 품질 경고를 낸다.
- 단위는 레이어·Edge·lifecycle·revision이 없는 잎이다. 단위끼리의 관계는 두지 않는다.
- 근거 수준(`declared | observed`)과 단위 상태(`unitState: found | missing | not_checked`)는 연결에 **저장하지 않는다.**
  조회 시 관찰 기록과 소스 스캔으로 계산한다.

### Proposal

- `create_artifact.artifact.units[]`에 `tempId: "tmp:..."`를 두고, 같은 연산의 `bindings[].unitId`가 그 임시 ID를
  가리킨다. Compiler가 `u_` ID를 발급하고 치환한다(Node `tmp:` 해석과 같은 방식, 범위는 그 연산 안).
- `update_artifact`는 `/units`, `/units/-`, `/units/<i>/name|locator`, `/bindings/<i>/unitId|nodePath` Patch를 허용한다.
  새 단위의 임시 ID는 같은 연산의 Patch 값 안에서만 해석한다. 단위의 `id`와 `kind`, Artifact의 `schemaVersion`은 바꿀 수 없다.
- 연결이 가리키는 단위를 지우는 Patch는 그 연결도 함께 지우거나 다른 단위로 옮겨야 한다. 끊어진 `unitId`는 거부한다.
- 단위를 다른 파일로 옮기는 것은 이전 Artifact에서 지우고 새 Artifact에 만드는 두 연산이다. 이름이 같다고 잇지 않는다.

### 승인·위험

Artifact 변경 규칙을 그대로 쓴다. Strict는 승인, Balanced는 `artifact_change` 검토(`suggested` 연결만 더하는
추가 작업은 자동, [기준](apply-engine.md#balanced의-자동-적용-기준)), Autonomous는 정책 안에서 적용.
호스트 AI가 직접 쓴 파일을 basis `authored`로 연결하면, 그 작업이 바꾼 Node에 대한 confirmed binding도 Balanced에서
자동이다([authored binding](operation-approval.md#authored-binding)).
단위·연결 추가·수정·삭제는 설계 내용이 아니므로 `destructive_change`가 아니다. 변경 전후 연결 Node의 승인 정책을
함께 평가한다. test 단위의 이름 바꾸기도 단위 수정이다([이름이 바뀐 테스트](#이름이-바뀐-테스트)).

### 연결 관계 확장과 규칙 범위

규칙 연결이 실제 의미와 다른 `implements`로 붙거나 위반 때문에 연결이 버려지지 않도록, 관계와 규칙 범위를 아래처럼 둔다.

- **관계 5종.** `implements`·`verifies`에 `follows`(규칙·관례 Node를 지킨다), `deviates`(알고 어긴다.
  필수 `reason`에 무엇을 왜 어기는지 쓴다), `consumes`(구현하지 않는 계약을 쓴다. L4 API 계약의 프런트 클라이언트)를 더한다.
  위반을 연결로 남겨야 "이 파일을 다스리는 규칙" 질의가 어긴 규칙을 빠뜨리지 않는다. 한 파일 부분(같은 `unitId`·`nodePath`)이
  한 Node를 동시에 `follows`·`deviates`할 수는 없다(검증 오류). 어기는 단위만 따로 묶는다. 재구성(split/merge)은 이 세 관계의
  binding도 다른 binding처럼 옮긴다.
- **죽은 코드·낡은 테스트는 관계가 아니라 파일 상태다.** 죽은 코드는 가리킬 Node가 없고, 낡은 테스트는 여전히 그 명세를
  가리킨다. 그래서 Artifact에 선택 필드 `condition: {state: dead|stale, reason}`을 둔다. `suggested`(확신 없음)와 섞지 않는다.
  condition에는 suggested 단계가 없으므로 Balanced는 condition 설정·변경·삭제를 새 파일에서도
  `artifact_change`로 검토한다([기준](apply-engine.md#balanced의-자동-적용-기준)). 세 관계의 binding은 다른 binding처럼 status로만 판정한다.
- **모자란 구현은 관계가 아니라 binding의 `gap`이다.** `deviates`는 규칙·관례 Node에만 쓴다. 규칙이 아닌 Node를 일부만 만들었으면
  `implements` + `gap: {kind: partial, detail: 빠진 것}`이고, 만든 부분만 `nodePath`로 좁힐 수 있다(예: 분할은 됐지만 parent link가
  없는 흐름은 `nodePath: /content/steps/split`에 `implements`, `detail`에 빠진 단계). 계약과 어긋나게 쓰는 호출 쪽은 `consumes` +
  `gap: {kind: mismatch}`, 코드는 있으나 동작하지 않으면 `implements` + `gap: {kind: broken}`이다. `evidence`는 읽고 판단했는지(`read`)
  실행해 봤는지(`executed`)다. `gap`은 `implements`·`consumes`에만 둔다(스키마 오류). `broken` binding은 `condition`처럼 코드로 세지
  않는다(`implementation_check.binding_counts`). `partial`·`mismatch`는 코드로 센다. `implementation-check`는 gap이 있는 바뀐 Node에
  `implementation_gap` 경고와 Node 결과의 `gaps`를 내고, `code-targets`는 대상마다 `gap`과 `summary.gaps`를 낸다. Balanced는 gap을
  단 confirmed binding을 더하거나 기존 binding의 gap을 바꾸는 연산을 `artifact_change`로 검토한다.
- **binding 모순은 경고다.** `validate-proposal`·`compile`·`change`는 Proposal이 쓰는 Artifact에서 새로 생긴 모순을 경고로 낸다:
  규칙이 아닌 Node(`artifact_model.is_rule_node`: 규칙 계열 타입이나 `content.appliesTo`가 없음)를 가리키는 `follows`·`deviates`,
  한 파일 부분이 한 Node를 `implements`하면서 `deviates`, `condition: dead` 파일의 confirmed `implements`·`verifies`. explicit basis로
  suggested Edge의 `/type`·`/from`·`/to`를 바꾸면서 `/status`를 두면 그 Edge가 suggested로 남는다고 경고한다. 승인 판단은 바뀌지 않는다.
  `validate-proposal` 결과의 `checks`는 연산 수(action별), 검사한 summary 수, 쓰는 binding의 관계·상태별 수, `condition` 수,
  binding 모순을 본 Artifact 수(`semanticsChecked`, 프로젝트 없이 검사하지 않았으면 `null`)를 보인다.
- **소비처.** `code-targets` 대상에 `condition`, `summary`에 세 관계·`conditioned` 개수(있을 때만).
  `implementation-check`는 `consumes`만 있는 Node를 `node_without_code`(`consumedBy` 첨부)로, `condition`이 있는 테스트를
  테스트 코드로 세지 않는다(`spec_without_test_code`). 세 관계는 Node 결과에 `followedBy`·`deviatedBy`·`consumedBy`로 있을 때만 붙는다.
  `condition`이 있는 파일은 어디서도 코드·테스트로 세지 않는다: `implementation-check`의 `implementedBy`·
  `node_without_code`, `test-run record`(stale 테스트만 나열하면 `INVALID_TEST_RUN`, 메시지에 상태), 설계 현황·보고서·GUI의
  `implements`·`verifies`·coverage. `specsWithPassingRun`은 살아 있는 테스트 코드가 있는 명세만 센다. 이유: 같은 Node를 한 곳은
  미검증, 다른 곳은 통과로 보이면 표시가 판단과 어긋난다. 이 판정은 `implementation_check.node_coverage` 한 곳에 있고
  `implementation-check`, 설계 현황, GUI 표시가 함께 쓴다.
  GUI는 관계 이름을 그대로 표시하고 색만 더한다.
- **규칙 범위는 Node 필드가 아니라 content 관례 `content.appliesTo`다.** 경로 glob 목록(`*`·`?`·`**`·`{a,b}`, 앞 `/`·`.`·`..`·공백 없음).
  이유: Node 스키마를 바꾸지 않고, 실제 프로젝트가 이미 이 이름을 쓰며, 범위 변경이 content 변경이라 `nodePath`·영향
  경로가 그대로 동작한다. Proposal이 이 값을 새로 쓰거나 바꿀 때만 compile·`validate-proposal`이 검사하고, 이미 저장된 값(산문
  포함)은 오류로 만들지 않고 `scopeIssues`로 읽는다.
- **범위는 도출, binding은 판단.** `inspan rules --path F`는 범위가 맞는 규칙(`scope.matched`)과 그 파일의 binding(`judgement`:
  `follows|deviates|mixed|linked|unjudged`)을 따로 보인다. `inspan rules RULE`은 범위 안 등록 파일과 `coverage`를 보인다.
  범위 안인데 판단이 없으면 `unjudged`이지 준수가 아니다. 범위에서 자동으로 binding을 만들지 않는다(연결은 길잡이, 원칙 1).
  범위는 등록 파일만 센다. `deprecated` 규칙은 범위로 도출하지 않는다(`--path`·`RULE`·목록 모두. 묶인 파일은 `boundOutsideScope`로만 보인다).
- **다른 문법은 쓸 때 거부한다.** `glob_regex`가 글자로 읽어 아무것도 맞추지 못하는 형식, 곧 문자 클래스(`[a-z]`·`[!x]`·`[^x]`),
  앞 `!` 부정, extglob(`@(a|b)` 등), `|`, 정규식식 선택 `.tsx?`(→ `.{ts,tsx}`)를 compile·`validate-proposal`이 거부하고, 저장된 값은
  `scopeIssues`로 읽는다. `[` `]` `(` `)` 자체는 경로 글자로 둔다(Next.js `app/[id]/**`·`app/(auth)/**`). 이유: 오류 없이 빈 범위가 되면
  규칙이 아무 파일도 다스리지 않는데도 알 수 없다.

### 규칙 검사(`content.checks`)

규칙 Node는 기계가 판정할 수 있는 항목(하드코딩 문자열, 색, 금지 API)을 줄 단위 패턴으로 적는다(`core.rule_checks`, 엔진은
`code.rule_check`). `appliesTo`와 같은 content 관례이고, `core.policy`·`core.business-rule`·`core.permission-matrix` 스키마에는 선택 필드로
정의돼 있다([content-schemas](content-schemas.md)).

```json
"checks": [{"id": "hangul-literal", "pattern": "[가-힣]", "ignore": ["comments"],
            "unless": "console\\.(log|warn|error)\\(", "exclude": ["frontend/src/locales/**", "**/__tests__/**"],
            "message": "한글 하드코딩: i18n 키를 쓴다", "severity": "error"}]
```

- **의미.** 범위 안 파일의 한 줄이 `pattern`에 맞고 `unless`에 맞지 않으면 위반 후보(hit)다. 판정이 아니다. hit가 없다고 준수도 아니다.
  매칭은 줄 단위다. `flags`는 `i`만, `ignore: ["comments"]`는 주석을 지우고(문자열은 둔다. JS/TS·Java·Python·CSS/SCSS/Less·SQL·shell)
  모르는 언어는 그대로 보고 `commentsIgnored: false`를 붙인다. check의 `appliesTo`는 규칙의 범위를 대신하고 `exclude`는 뺀다.
  `severity`는 `warning`(기본)·`error`이고, `error`는 implementation-check에서 그 변경이 새로 만든 hit에만 오류가 된다.
- **쓸 때 검사.** compile·`validate-proposal`이 `/content/checks/<i>/…` 경로로 오류를 낸다: 1..50개, 알려진 키만, `id` 형식과 중복,
  정규식 컴파일, 한 줄·500자 이하, 중첩된 무한 반복(`(a+)+`) 거부, glob 문법, 범위 없음(규칙과 check 모두 `appliesTo`가 없음).
  스키마가 `checks`를 정의하면 모양은 스키마가 보고하고 여기서는 정규식·glob·id 중복·범위만 본다. 저장된 잘못된 check는 오류가 아니라
  `checkIssues`로 읽고 그 check만 건너뛴다. `deprecated` 규칙의 check는 돌리지 않는다.
- **파일 읽기.** Core의 안전한 읽기(최대 4MB)로 읽는다. NUL 바이트가 있으면 binary로 건너뛰고, 4000자를 넘는 줄은
  `skippedLongLines`로 센다. 파일당 check마다 hit 200개까지 두고 나머지는 `moreHits`로 센다.
- **알려진 예외.** 파일에서 규칙으로 가는 confirmed `deviates` binding이 있으면 그 hit는 `known`이다. `nodePath`가 `/content/checks/<i>`면
  그 check에만, 아니면(경로 없음, unit 범위) 규칙의 모든 check에 적용한다. unit 줄 범위는 해석하지 않는다. known hit는 항목이 아니라
  개수로 접힌다. suggested `deviates`는 항목으로 남기고 `deviation: suggested`(info)를 붙인다. confirmed `follows`인데 hit가 있으면
  `contradicts: follows`(warning)다. `/content/checks/<i>` confirmed `deviates`인데 그 check의 hit가 0이면 `cleared`(info: binding 제거 검토)다.
  binding은 자동으로 만들거나 지우지 않는다.
- **새로 생긴 hit.** 기준 커밋이 있으면 `git ls-tree`·`git cat-file`로 기준본을 같은 check로 스캔하고 (check, 정규화한 줄 텍스트)
  멀티셋을 비교한다. 기준보다 많은 hit만 `introduced: true`다. 줄 이동은 새 hit가 아니다. 기준 커밋이 없으면(명시 목록, 첫 커밋 전,
  Git 밖) `baseline: none`, `introduced: null`이다.
- **캐시.** `.inspan/cache/rule-checks.json`에 파일별 size·mtime·sha256과 check 해시(check의 정규 JSON + 엔진 형식)별 결과, 기준 blob ID별
  결과(최근 2000개)를 둔다. stat이 같으면 읽지 않고, 내용이 같으면 다시 스캔하지 않으며, check 하나를 고치면 그 check만 다시 본다.
  `cache/`가 있을 때만 쓰고 실패는 무시한다(read gate 아래라 복구·소거 대기 중에는 쓰지 않는다). 출력 `scope.cache`는 `{reused, scanned}`다.
- **표면.** `inspan rules --check`(아래 표), drift `ruleChecks` 절, implementation-check `rule_violation`, open-items `rules`,
  편집 훅([ai-adapters](ai-adapters.md)), `finish`·`fix` `done`의 `ruleCheck` 한 줄([finish](cli.md#구현-마무리-finish)). check가 없는 프로젝트에는 어느 표면에도 규칙 검사 항목이 없다.

## 조회와 명령

| 명령 / API | 동작 | 쓰기 |
| --- | --- | --- |
| `inspan artifacts --node <id> --details`, `inspan artifact <id>` | 단위와 세밀한 연결을 함께 출력(`--details` 없는 `artifacts`는 연결의 Node·관계·상태와 단위 수만) | 없음 |
| `inspan code-targets <node> [--changed-path P]... [--path GLOB]` | 이 Node를 구현·검증하는 파일과 단위, 각 연결의 근거 수준. `--changed-path`면 그 경로에 겹치는 `nodePath` 연결을 앞에, 경로 없는 연결을 뒤에 둔다. `--path`는 그 파일·폴더·glob만 남긴다 | 없음 |
| `inspan drift [--since <commit>] [--root …] [--suggest-out F] [--fail-on warning] [--details]` | 아래 drift 보고 | `--suggest-out` 새 파일만 |
| `inspan implementation-check <chg> [--base <commit>] [--suggest-out F [--file PATH]…]` | 아래 흐름 안 대조, 연결 초안(`--file`: 이 ChangeSet을 위해 쓴 파일만) | `--suggest-out` 새 파일만 |
| `inspan test-run record <run.json>`, `inspan test-run show` | 아래 테스트 근거 | `test-runs/`에만 |
| `ModelQuery.get_code_targets(node_id, changed_paths=None)` | `code-targets`와 같은 결과 | 없음 |
| `inspan rules [RULE] [--path F]` | 규칙 범위(`content.appliesTo`)와 `follows`/`deviates` 판단, 위 규칙 범위 절. check가 있는 규칙 행에는 `checks`(쓸 수 있는 수)와 `checkIssues` | 없음 |
| `inspan rules --check [RULE] [--path F \| --changed [--base REV] \| --all-files] [--suggest-out F] [--details]` | 위 규칙 검사. 기본은 범위 안 등록 파일, `--path`는 그 파일 하나(등록 무관), `--changed`는 기준(기본 HEAD) 이후 바뀐 파일과 작업 트리(등록 무관, `introduced` 계산), `--all-files`는 범위 안 모든 앱 파일(Git 목록, 최대 5000개, 넘으면 `truncated`). `--suggest-out`은 알려지지 않은 hit가 있는 등록 파일마다 suggested `deviates`(`nodePath: /content/checks/<i>`) 초안. 출력 `kind: rule_check`, 항상 종료 0 | `--suggest-out` 새 파일만, `cache/` |

`code-targets`는 설계 영향(`impact`)과 분리한다. 영향은 Edge만 정하고, `code-targets`는 그 결과 Node마다 볼 코드
위치를 붙이는 보조 조회다. 연결이 없다는 결과를 "구현 안 됨"으로 표시하지 않고 "연결 없음"으로 표시한다.

## drift 보고

읽기 전용이다. 출력은 JSON이며 항목마다 `severity: info | warning`을 둔다.

- **바뀐 등록 파일**: Artifact마다 최신 관찰과 현재 바이트·연결·설계 문맥을 비교한다(`artifact_observation.observation_status`).
  `changed`, `missing`, `unreadable`을 나열한다. `unobserved`(info)는 기본 출력에서 `folded.unobserved`의 개수와
  기준선 기록 방법(`inspan artifact-observation record --state unobserved`) 하나로 접고, `--details`일 때만 파일마다
  나열한다. scan으로 대량 등록한 직후 수백 개의 같은 info가 신호를 덮지 않게 하려는 것이다.
- **사라진 단위**: 내장 소스 스캔이 `test`·`symbol` 단위의 이름을 파일 텍스트에서 찾지 못하면 `missing_unit` 경고.
  `implementation-check`에서는 바뀐 테스트 코드 파일(confirmed `verifies` binding)의 단위면 `test_unit_missing` 오류다
  (이름이 바뀐 테스트는 `renamedTo`, 후보가 여럿이면 `renameCandidates`, [이름이 바뀐 테스트](#이름이-바뀐-테스트)).
  적용 전에는 `validate-proposal`·`change`·`compile`이 Proposal이 선언하거나 새 binding이 가리키는 단위를 같은 스캔으로 보고 경고한다.
  `api`·`component`·`store` 단위와 스캔하지 않는 확장자는 `not_checked`다(아래 "단위 확인" 참고).
- **미선언 단위 후보**: 스캔한 등록 파일의 export 이름·테스트 케이스 중 단위로 선언되지 않은 것을 `units.files[].candidates`에
  둔다. 항목(`items`)이 아니므로 상태·요약에 영향을 주지 않는다.
- **미등록 파일**: 등록 Artifact가 있는 폴더(기본) 또는 반복 가능한 `--root`로 지정한 폴더에서 Git이 추적하는 파일과
  추적되지 않았지만 무시되지도 않는 파일(`git ls-files --cached --others --exclude-standard`, 사용자 전역 `core.excludesFile` 포함) 중 등록이 없는 것. Git 저장소가 아니면 이 항목을 건너뛰고
  `scope.unregistered: {status: not_checked, reason}`으로 적는다(`--root`를 줘도 같다. 검사했으면 `checked`). 미등록 파일이 없다는 뜻이 아니다.
  scanner가 숨김으로 건너뛰는 경로(점 폴더, 알려진 설정이 아닌 점 파일, 언제나 `.env`·`.env.*`)는 같은 규칙
  (`scanner.hidden_path`)으로 빼고 `scope.hiddenSkipped`에 개수만 둔다. Git이 비밀값 파일을 추적해도 경로를 나열하거나
  등록 초안에 넣지 않는다. 등록 Artifact가 있는 숨김 폴더(scan 때 `--role` 규칙으로 연 `mobile/.maestro/flows` 등)는
  열린 폴더로 보고 그 안의 다른 파일을 나열한다. `.env`·모르는 dotfile은 거기서도 숨김이다. 코드 파일은 warning이고 초안에 들어간다(`draft: true`): scanner 관례 역할이 `source`·`test`인
  파일과, scanner가 모르는 확장자(`asset`)라도 이미 등록된 Artifact와 확장자가 같은 파일(예: `.dart`를 등록한 앱의 새
  `.dart`)이다. 그 밖(config·doc·generated·다른 asset)은 `role`을 붙인 info다. scan `--suggest-out`이 소스·테스트만 등록하므로 등록 직후 남는 설정·문서 파일 때문에
  `--fail-on warning`이 늘 실패하지 않게 한다.
- **managed 프로젝트의 미등록 파일**: config `implementation.managed`가 있으면 등록 폴더가 아니라 `managed.roots`(`--root`를 주면 그 폴더)를
  재귀로 본다. Git이 있으면 Git 파일 목록에서, 없으면 폴더를 직접 훑어서 찾으므로 Git 없이도 `checked`다
  (`scope.unregistered: {status, reason, managed: true, source: git | filesystem}`, `scope.roots`는 본 roots). `implementation.ignore`와
  서드파티 폴더는 빼고, 디스크에 없는 파일도 뺀다. 그래서 코드 항목(warning, `draft: true`)은 `open-items`의 `coverage`가 내는
  `unmanaged_file`과 같은 파일이다. 폴더를 직접 훑으면 `.gitignore`를 모르고, 숨김·생성 폴더에는 들어가지 않는다.
  초안의 `proposalId`는 연산에서 나와(`prop_drift_<해시>`) 등록 회차마다 새 Proposal이다. 키가 없으면 위 그대로다(`prop_drift_registration`).
- **규칙 검사**: 규칙에 `content.checks`가 있으면 범위 안 등록 파일을 캐시로 검사한다. 알려지지 않은 hit는 규칙·check·파일마다
  `rule_hit` 항목(warning, suggested 예외는 info, `contradicts: follows`도 warning), `cleared`는 `rule_cleared` info, known hit는
  `ruleChecks.summary.known` 개수다. check가 없는 프로젝트에는 `ruleChecks` 절도 항목도 없다.
- **설계 변경 없이 바뀐 구현**: `--since`가 있으면 그 커밋 이후 바뀐 등록 파일 중, 같은 기간에 Git 연결된
  ChangeSet의 연결 범위에 들지 않는 파일.
- **제안**: 미등록 코드 파일(`create_artifact`)과 미선언 단위 후보(`update_artifact`로 `/units` 추가) 초안을
  별도 파일로 내보낼 수 있다(`--suggest-out`). 사라진 단위는 연결을 옮겨야 하므로 초안에 넣지 않는다. 모델은 바꾸지 않는다.
  CLI stdout은 초안 대신 개수(`suggestion`: operations·createArtifact·unitCandidates·output)만 싣는다. 초안 본문은
  `--suggest-out` 파일로만 나오고, 파일 없이 `--details`를 주면 stdout에도 싣는다. API `drift_report`는 늘 `suggestedProposal`을
  반환한다.
- **단위 파일별 결과**: `units.files`는 기본으로 선언 단위를 못 찾았거나 읽지 못한 파일만 나열하고 나머지 수를
  `units.filesOmitted`에 둔다. `--details`(API `details=True`)면 모든 등록 파일의 결과와 후보를 싣는다. `summary`는 접은
  항목까지 모두 센다.

종료 코드는 기본 0이다. `--fail-on warning`이면 경고가 있을 때 1을 낸다(CI 차단을 원하는 프로젝트용).
Git 조회는 `git_read`의 읽기 전용 명령(`diff --name-only` 포함)만 쓴다.

## 흐름 안의 엄격한 연결

### 인계

- **Change Planning**: 인계 문서에 "구현될 파일·단위"를 적는다. 새 Node를 만드는 변경이면 구현 위치를 포함한다.
  이 목록은 계획이며 모델 기록이 아니다.
- **Implementation**: 코드를 고치는 같은 흐름에서 새 파일 등록, 단위 추가, 연결 수정을 Proposal로 낸다.
  managed 프로젝트에서는 같은 턴에 쓴 코드 파일을 모두 등록·연결한다([연결 흐름](#managed-프로젝트의-연결-흐름)).

### managed 프로젝트의 연결 흐름

처음부터 inspan으로 만드는 프로젝트(config `implementation.managed`. `init --preset greenfield|lite`가 `roots: ["."]`로 켠다)는
코드를 빠짐없이 등록하고 confirmed로 연결한다. scan으로 붙인 프로젝트는 키가 없고 파일 단위 연결 그대로다.
출력만 따라가면 되도록 각 단계가 다음 명령을 낸다.

| 단계 | 명령 | 다음을 알리는 곳 |
| --- | --- | --- |
| 시작 | `inspan init <앱> --preset greenfield` 또는 `--preset lite` | 출력 `next`: hook 설치, 아래 순서, 게이트 |
| 편집 hook(선택, Claude Code만) | `inspan adapter install claude --hook` | 코드 파일을 쓰면 미등록 파일·binding 없는 파일을 바로 알리고 다음 명령(`inspan finish <chg>`, 고를 ChangeSet이 없으면 초안 명령)을 적는다([hook](ai-adapters.md#claude-code-hook)) |
| 설계 변경 | `inspan change design/NAME.proposal.json` | 바꾼 구현 대상 레이어 Node가 코드를 기대하면(이미 연결돼 있어도) 출력 `next`(텍스트는 `Next:`)의 `inspan finish <chg>`. 승인이 필요해 `inspan apply <prepared>`로 적용하면 그 출력의 `next`에 같은 명령 |
| 코드 작성 | (호스트 AI) | |
| 연결·관찰 | `inspan finish <chg> [--bind PATH=KEY] [--confirm-edge E "이유"]` | 등록·binding·관찰을 하고 테스트 명령 줄을 출력한다. 제안 Edge는 `deferredEdges`로만 보이고 멈추지 않는다([finish](cli.md#구현-마무리-finish)) |
| 테스트·검토 기록 | `<테스트> > design/test.out 2>&1; inspan finish <chg> --ran $? --output design/test.out [--review …] -- <테스트>` | `done`(0)이면 확인 `complete`와 이 변경 범위의 게이트(`scopeGate`) 통과. 아니면 `left`의 줄. 프로젝트 전체는 `projectGate`·`elsewhere` |
| 코드만 고친 버그 | `inspan fix --why "버그와 원인" [--file PATH] [--bind PATH=KEY]`, 테스트 뒤 `inspan fix --ran $? --output design/test.out --token …`(뒤에 `--`와 테스트 명령) | 설계 ChangeSet 없이 고친 파일을 잇고 관찰·기록한다([fix](cli.md#코드만-고치기-fix), [forNodes](artifacts.md#코드만-고친-연결-fornodes)) |
| 단계별(필요할 때) | `implementation-check <chg> --suggest-out …` → `change … --observe` → `artifact-observation record` → `test-run record` → `impact-review record` | finish가 쓰는 같은 Core 함수 |
| 게이트(프로젝트 전체) | `inspan open-items --fail-on loop`(`code,implementation,coverage,tests,edits,lag,docs`) | 항목마다 `next`. 통과가 인계 조건 |
| CI | `inspan guard ci`의 워크플로(`init --preset loop`가 파일로 쓴다) | 머지 게이트 `--fail-on merge --no-ledger`(루프 게이트에 `questions,conflicts,deferred,rules`, `--project <앱 경로>`) |

- Git이 없어도, 첫 커밋 전이어도 같은 순서로 돈다(`scope.source: filesystem | unborn`).
- 게이트에 `code`가 드는 이유: 등록 파일을 고친 뒤 커밋했거나 Git이 없으면 바뀐 파일로 잡히지 않아 `implementation`의
  `stale_observation`이 없고, 낡은 관찰은 `code`만 알린다. 지운 등록 파일(`missing`)과 설계가 바뀐 Node에 연결된
  파일(`design_context_changed`)도 `code` 항목이다. 고친 파일은 항목의 `next`(`inspan artifact-observation record …`)로 다시 관찰하면 풀린다.
- `missing`은 다시 관찰해서 풀 수 없다(`next`는 이력을 보이는 `show`). 옮기거나 이름을 바꾼 파일은 Proposal `update_artifact`로
  `/path`를 새 경로로 바꿔 `inspan change … --observe`로 내고, 없앤 파일은 `delete_artifact`로 등록을 지운다
  ([연산](artifacts.md#proposal--승인--apply)). Balanced 레이어 Node에 연결된 파일이면 이 변경은 사람 승인을 받는다(`artifact_change`).
  옛 경로에 파일을 다시 만들지 않는다.
- 게이트에 `lag`가 드는 이유: 코드가 Node의 식별자(상태 이름, 컬럼, 상수)를 버렸는데 Node가 그대로면 관찰과 binding은 current여도 설계가 낡았다.
  Node를 고치는 Proposal이나, 설계가 그대로면 용어마다 `content.x-notInCode` `{term, why}`를 쓰는 Proposal로 푼다([설계 지연](open-items.md#설계-지연lag),
  [x-notInCode](content-schemas.md#코드에-없는-용어-x-notincode)). 테스트·migration·주석에만 남은 이름은 살아 있는 것으로 세지 않는다.
- 게이트에 `docs`가 드는 이유: 생성 문서는 모델의 렌더링이라, 모델을 바꾸고 다시 쓰지 않았거나 손으로 고친 파일은 설계와 다르다.
  `inspan render --doc PATH`로 다시 쓰고, 손편집은 먼저 Node Proposal로 옮긴다([생성 문서](open-items.md#생성-문서docs)).
  생성 문서는 등록 파일이어도 `code`와 `implementation-check`의 바뀐 파일에 들지 않는다.
- 게이트는 한 체크아웃의 그 순간 상태만 본다. 위임한 에이전트가 모두 끝나고 그 작업을 병합한 뒤 메인 체크아웃에서 실행한다.
- `code`는 파일 바이트를 관찰 기록과 비교한다. CI 체크아웃이 줄 끝을 바꾸면(`core.autocrlf`) 관찰과 달라지므로 `.gitattributes`로 고정한다.
- `managed.lifecycles`는 `coverage`가 보는 Node만 좁힌다. ChangeSet의 `implementation-check`는 lifecycle과 상관없이 그 ChangeSet이
  바꾼 Node를 계속 확인한다.
- 초안은 가리킬 Node가 하나이고, 이 ChangeSet 밖에 코드가 빚진 Node가 없고, 더 최신 ChangeSet이 구현 대상 레이어 Node를 바꾸지 않았을
  때만 binding을 채운다(`--file`로 파일을 지목하면 뒤 두 조건은 보지 않는다). 나머지는 호스트 AI가 검토해 채운다. 검토 없이 제출하지 않는다.
- `change`·`apply`의 `next`(finish)는 `--file`이 없다. 다른 작업의 파일이 디스크에 함께 있으면 `--file <경로>`를 붙여 실행한다.
- 여러 세션이 한 앱에서 일하면 [병렬 규칙](#여러-세션이-같은-앱에서-일할-때)을, 코드를 서브에이전트에 맡기면
  [위임 규칙](#서브에이전트에-위임할-때)을 따른다.
- Git worktree는 `.inspan` 사본을 따로 갖는다. 설계 ChangeSet이 그 사본에 있을 때만 그 안에서 연결하고, 없으면 코드만 쓰고 병합 뒤
  메인 체크아웃에서 연결한다([worktree](git-integration.md#worktree에서-일할-때)).
- 두 worktree가 같은 파일을 각각 등록했으면 병합 뒤 `duplicate artifact path`다. `inspan repair --check`가 보인 명령으로 Artifact를
  합치고 그 파일을 다시 관찰한다([병합](repair.md#중복-artifact-path-병합merge)). 같은 등록 파일을 각각 관찰한 이력은 그대로 읽히고,
  병합된 바이트가 최신 관찰과 다르면 `changed`로 남아 다시 관찰한다.
- hook이 없는 호스트(Codex, Cursor, Gemini CLI, Copilot)에서는 작업 중에 알려 주는 장치가 없다. 인계 게이트와 CI가 유일한 장치다.
- lite(`implementation.findings: warn`)는 확인이 `complete`로 끝나지만 `coverage`는 계속 세므로 게이트는 같다.
- 이미 만든 greenfield·lite 프로젝트는 자동으로 바뀌지 않는다. `update_config`로 켠 뒤 `coverage` 항목의 `next`로 한꺼번에 등록한다.

#### 초안 파일 이름과 제출 명령

초안을 쓰라는 안내(`open-items` `coverage`의 `next`, 편집 hook 메모의 초안 명령)는 모두 같은 파일과 같은 제출 명령을 낸다.
이름은 한 곳(`implementation_check.binding_draft_path`)에서 정한다. `change`·`apply`의 `next`와 ChangeSet을 고른 편집 hook 메모는
`inspan finish <chg>`이고, finish는 초안을 `design/finish-<chg8>-bind-<n>.proposal.json`(`n`은 비어 있는 첫 번호)에 써서 바로 제출한다.
finish의 Edge 결정은 `design/finish-<chg8>-edges-<n>.proposal.json`, `inspan fix`의 연결은 `design/fix-<id8>-bind-<n>.proposal.json`(`id8`은
고친 파일 경로의 해시)이고 토큰은 각각 `design/finish-<chg8>.json`, `design/fix-<id8>.json`이다.

| | 값 |
| --- | --- |
| 연결 초안(ChangeSet이 있을 때) | `<앱>/design/bind-<chg8>-<n>.proposal.json`. `chg8`은 ChangeSet ID에서 `chg_` 뒤 8자, `n`은 커밋된 ChangeSet 수 |
| 등록 전용 drift 초안(구현 대상 레이어 Node를 바꾼 완료 ChangeSet이 없을 때) | `<앱>/design/register-<n>.proposal.json` |
| ChangeSet을 비워 둔 명령(`'<chg>'`, 아래 병렬 규칙)의 연결 초안 | `<앱>/design/bind-<파일 이름>-<n>.proposal.json`. 확장자를 뺀 코드 파일 이름(영문·숫자·`_`·`-` 밖의 글자는 `-`) |
| 제출 | `inspan change <초안> --observe --wait 30`. `--wait`는 다른 세션이 저장소를 쥐고 있을 때 `STORE_BUSY`로 바로 끝내지 않고 그 시간(초)까지 기다린다 |

- 초안을 제출하면 ChangeSet이 하나 늘어 `n`이 바뀐다. 다음 회차는 새 이름이라 지난 초안·`*.plan.json`·`*.prepared.json`과 겹치지 않는다.
  쓰기만 하고 제출하지 않은 초안이 있으면 같은 이름이 다시 나오고 `--suggest-out`이 거부한다. 자기가 쓴 지난 초안이면 지우고 다시 만들고,
  아니면 다른 이름을 준다(`--suggest-out`은 `<앱>/design` 아래 새 이름이면 무엇이든 받는다).
- `design/`은 `implementation.ignore` 기본값(`design/**`)이라 초안 자체는 미등록 파일로 잡히지 않는다. 폴더가 없으면
  `implementation-check --suggest-out`(managed 프로젝트는 `drift --suggest-out`도)이 `<앱>/design`만 만든다.
- 경로는 앱 폴더 기준(`design/…`)으로 출력한다. `--project P`로 실행했으면 `P/design/…`이다. `change`·`apply`는 현재 폴더 기준으로 보여 준다.
  앱의 하위 폴더에서 실행한 `open-items`와 세션 폴더가 앱의 하위 폴더인 hook 메모는 절대 경로를 낸다(`design/…`이 다른 폴더가 되므로).
  세션 폴더가 앱 밖(모노레포 루트)이면 hook 메모의 명령에 `--project <앱>`이 붙는다.
- managed 프로젝트의 `inspan drift` 힌트(`suggestion.next`)도 같은 `register-<n>` 파일을 가리킨다. managed가 아니면 `drift.proposal.json` 그대로다.
- 어느 Node를 위해 쓴 것도 아닌 코드 파일은 초안에서 빼고 `implementation.ignore`에 넣는다(`update_config` Proposal).
- `--observe`를 빼면 방금 등록한 바뀐 파일이 `stale_observation`으로 남는다.
- drift 초안은 basis `inferred`라 binding을 확정하지 못한다. confirmed binding을 넣어도 `suggested`로 저장되고 compile 경고
  `inferred_binding_downgraded`가 난다. Node에 잇는 것은 basis `authored`(`forChangeSet`) 연산이고, `implementation-check --suggest-out`이 그 초안을 쓴다.

#### 여러 세션이 같은 앱에서 일할 때

초안은 디스크만 본다. 누가 어느 ChangeSet을 위해 쓴 파일인지 모른다. 그래서 세션(서브에이전트)이 여럿이면 아래를 지킨다.

- **자기 파일을 지목한다**: `--suggest-out <초안> --file <경로> [--file …]`. 초안에는 지목한 파일만 들어간다.
- **초안 이름을 따로 쓴다**: 출력이 안내하는 `bind-<chg8>-<n>`은 세션마다 같다. `design/bind-<chg8>-<n>-<세션 이름>.proposal.json`처럼
  자기 이름을 붙인다. 이름이 다르면 `proposalId`도 달라서 같은 상태에서 만든 두 초안이 제출에서 부딪히지 않는다.
- **남의 초안은 지우지도 제출하지도 않는다**: `--suggest-out`이 "이미 있다"고 거부한 파일은 다른 세션이 검토 중인 초안일 수 있다.
- **제출은 `--wait`와 함께**: 출력된 `inspan change <초안> --observe --wait 30` 그대로 실행한다. 그래도 `STORE_BUSY`(종료 코드 75)가 나면
  적용된 것이 없다. 같은 명령을 다시 실행한다(`change`가 써 둔 `.plan.json`이 막으면 `--replace`). lock 파일은 지우지 않는다.
- **편집 hook은 서브에이전트에게 명령을 주지 않는다**: hook 입력에 `agent_id`가 있으면 메모가 "명령을 실행하지 말고 쓴 경로와 그
  Node key·ChangeSet을 위임한 에이전트에게 보고하라"로 바뀐다([hook](ai-adapters.md#claude-code-hook)). 연결은 보고를 받은 쪽이 `--file`로 한다.
- **파일의 ChangeSet을 알 수 없으면** 편집 hook 메모와 `open-items`의 미등록 파일 `next`는 ChangeSet을 고르지 않는다. 구현 대상 레이어
  Node를 바꾼 최신 완료 ChangeSet이 아닌 완료 ChangeSet이 코드를 빚지고 있을 때다(하나여도, 최신 ChangeSet에 빚이 없어도). 빚진
  ChangeSet 목록과 최신 ChangeSet을 보이고 `inspan implementation-check '<chg>' --suggest-out design/bind-<파일 이름>-<n>.proposal.json
  --file <경로>` 꼴을 낸다. `<chg>` 한 곳만 그 파일을 쓴 ChangeSet으로 바꾸면 실행된다(그대로면 `UNKNOWN_CHANGESET`).

#### 서브에이전트에 위임할 때

초안·확인·게이트는 디스크와 모델만 본다. 누가 쓴 파일인지 모른다. 그래서 연결은 위임한 에이전트(오케스트레이터) 한 곳이 한다.
호스트 AI가 읽는 원문은 `inspan agent show implementation --section delegation`이고, 관리 블록(`adapters/common.md`)이 요약을 싣는다.

| 누가 | 하는 일 |
| --- | --- |
| 오케스트레이터(위임할 때) | 서브에이전트마다 대상 Node key와 ChangeSet ID를 과제에 적는다 |
| 서브에이전트 | 코드만 쓴다. Core 쓰기 명령(`--suggest-out` 초안, `inspan change <초안>`, `inspan finish <chg>`)은 실행하지 않는다. 쓰거나 고친 경로를 보고하고, 어느 Node를 위해 쓴 것도 아닌 파일은 따로 적는다 |
| 오케스트레이터(보고받은 뒤) | ChangeSet마다 초안 하나: `inspan implementation-check <chg> --suggest-out <초안> --file <보고된 경로>`(경로마다 `--file`). 파일을 읽고 초안을 검토한 뒤 `inspan change <초안> --observe --wait 30`. 서브에이전트가 고친 등록 파일은 초안이 `candidates`에만 실으므로 `update_artifact`(basis `authored`, `forChangeSet`)로 잇는다 |

- **예외**: 오케스트레이터가 연결 단계를 명시적으로 맡긴 서브에이전트만 연결한다. 자기 파일만 `--file`로 지목하고 초안 이름을 따로 쓴다
  ([병렬 규칙](#여러-세션이-같은-앱에서-일할-때)). 편집 hook 메모는 서브에이전트에게 늘 "명령을 실행하지 말라"고 하므로, 맡길 때 과제에
  이 지시가 그 메모를 대신한다고 적는다.
- **`authored`**: 서브에이전트가 그 Node를 위해 썼다고 보고했고 오케스트레이터가 읽은 파일에만 쓴다. 아무도 보고하지 않은 파일은
  `authored`가 아니다(`inferred`로는 등록만 된다).
- **서브에이전트의 "확인 통과"는 게이트가 아니다**: lite(`implementation.findings: warn`)는 아무것도 연결하지 않아도 확인이 `complete`다.
  그 밖의 프로젝트에서는 형제의 파일이 미등록인 동안 서브에이전트 혼자 `complete`에 닿지 못한다. 확인과 게이트는 모든 서브에이전트가
  끝나고 그 작업을 병합한 뒤 메인 체크아웃에서 오케스트레이터가 실행한다.
- **worktree·브랜치**: 설계 ChangeSet이 그 체크아웃에 있을 때만(`inspan log`) 그 안에서 연결한다. 설계 변경이 이 체크아웃에 없으면
  코드만 쓰고 병합 뒤 메인 체크아웃에서 연결한다. 공용 파일(`conftest.py`, helper)의 등록·관찰은 한 곳에서만 한다
  ([worktree](git-integration.md#worktree에서-일할-때)).
- **프롬프트·에이전트 정의·eval 파일**(`.md`, `.yaml`, `.jsonl`, `.claude/` 같은 숨김 폴더의 파일)은 `coverage`가 세는 코드가 아니고
  `--file`도 거부한다(`INVALID_INPUT`). 역할이 `asset`인 파일(`.yaml`·`.jsonl`·로캘 `.json`·이미지)은 `finish --bind PATH=REL:KEY`로 관계를
  적어 이름을 대면 등록·연결한다([finish](cli.md#구현-마무리-finish)). `doc`(`.md`)·숨김 폴더의 파일은 Node가 그 파일을 명시할 때 손으로
  등록·연결한다(`create_artifact`, basis `authored`, `forChangeSet`, confirmed binding). `.yaml`·`.jsonl`(역할 `asset`)을 하나 등록하면 `managed.roots`의 같은 확장자 파일이 모두 코드로
  세어진다(`.md`는 `doc`이라 등록해도 세지 않는다). 나머지는 연결하거나 `implementation.ignore`에 넣는다. 숨김 폴더의 파일을 등록하면
  그 폴더의 다른 파일도 숨김으로 보지 않는다.

### `implementation-check`

ChangeSet 하나와 기준 커밋을 받아 결정적으로 대조한다. 바뀐 파일은 `--base` 커밋과 작업 트리의 Git 차이로 얻는다.
Git 저장소가 아니면 `--changed-file`로 목록을 직접 받는다. 첫 커밋 전(HEAD 없음)에 `--base` 없이 부르면 staged·untracked
파일 가운데 Git이 무시하지 않는 것 전부가 바뀐 파일이다(`scope.source: unborn`, `base: null`). `--base`를 주면 그 커밋이
있어야 한다(`INVALID_COMMIT`).

| 검사 | 결과 |
| --- | --- |
| 바뀐 코드 파일이 등록되지 않았고 ChangeSet이 구현 대상 레이어 Node를 바꿈(`unregistered_change`). 코드 판정은 drift와 같다(`drift.code_role`): `source`·`test`, 또는 등록 Artifact와 확장자가 같은 `asset` | 오류 |
| 그 밖의 바뀐 미등록 파일: `doc`·`config`·`generated`, 등록 Artifact에 없는 확장자의 `asset`(locale JSON·SVG 등), 또는 구현 대상 레이어 Node를 바꾸지 않은 설계·등록 전용 ChangeSet(`unregistered_other_change`). 서드파티 폴더(`node_modules` 등, 그 폴더 자체인 심볼릭 링크 경로 포함)의 경로는 항목 대신 `thirdParty{count, folders, line}` 한 줄로 센다(`n third-party paths changed (node_modules): not checked`) | 경고 |
| ChangeSet이 바꾼 Node 중 구현 대상 레이어(L3–L6 기본)에 파일·단위 연결이 하나도 없음 | 오류 |
| 바뀐 등록 파일의 최신 관찰 상태가 `current`가 아님(`changed`·`unobserved`·`missing`·`unreadable` 모두, `stale_observation`) | 오류(관찰 다시 기록 필요) |
| 바뀐 파일의 선언 단위를 소스 스캔이 텍스트에서 찾지 못함(`missing_unit`) | 경고 |
| 그 파일이 테스트 코드임: `condition`이 없고 confirmed `verifies` binding이 있음. 선언한 테스트가 사라졌다(`test_unit_missing`, 이 파일에서는 `missing_unit` 대신). 이름이 바뀐 테스트면(본문이 같거나, 같은 자리이거나, 본문이 비슷함) 항목에 `renamedTo{name, line, why}`가 붙고 `finish`·`fix` 첫 호출이 단위 이름을 바꾼다. 후보가 여럿이면 `renameCandidates`([이름이 바뀐 테스트](#이름이-바뀐-테스트)) | 오류 |
| 바뀐 Node의 binding에 `gap`이 있음(`implementation_gap`, Node 결과의 `gaps`) | 경고 |
| 바뀐 파일이 ChangeSet의 바뀐 Node·영향 후보에 연결되지 않음 | 경고("범위 밖 구현 변경") |
| 바뀐 L6 Node에 verifies 연결된 테스트 코드가 없음 | 오류 |
| 그 테스트 코드 파일이 이번 변경에서 만들어지거나 바뀌지 않음 | 경고("기존 테스트가 새 동작을 다루는지 확인") |
| 바뀐 L6 Node에 이번 ChangeSet의 테스트 실행 기록이 없음 | 경고 |
| 최신 실행 기록이 통과가 아님(`failing_test_run`) / 그 뒤 테스트 코드가 바뀜(`stale_test_run`) | 경고. 실패한 실행은 `open-items`의 [`tests`](open-items.md#테스트-실행tests) 항목으로 드러난다 |
| 구현 대상 레이어 밖 Node(L1 규칙·L2 요구 등)를 바꾼 ChangeSet의 구현 대상 레이어 영향 후보에 연결된 파일이 이번 범위에서 바뀌지 않았고, 그 후보의 현재 `no_change`·`addressed` 영향 검토도 없음(`unaddressed_impact`, 아래 전이 범위) | 오류(파일을 고치거나 영향 검토 기록) |
| 바뀐 등록 파일에 이번 변경이 새로 만든 규칙 검사 hit가 있음(`rule_violation`, check마다 한 항목. 기준 커밋과 비교한 `introduced` hit만, 기준 커밋이 없으면 모든 hit. known 예외여도 새 hit는 `knownDeviation: true`로 낸다. 기존 hit는 내지 않는다) | check의 `severity`(기본 경고, `error`면 오류) |

바뀐 파일에서 빼는 것: 관리 폴더(`.inspan`, `.git`), 등록되지 않은 scanner 숨김 경로(`.agents/`, `.codex/`, `.claude/`,
`.env` 등, `scanner.hidden_path`. 숨김 폴더의 등록 Artifact는 검사하고, 그 폴더의 다른 파일도 drift처럼 숨김으로 보지 않는다), `implementation.ignore` 패턴(기본 `design/**`와 AI 지침 파일 `AGENTS.md`·`CLAUDE.md`·
`CLAUDE.local.md`·`GEMINI.md`(하위 폴더 포함)·`.github/copilot-instructions.md`. 기본 목록의 AI 지침 파일도 등록 Artifact면
검사한다). 빠진 파일은 `scope.ignoredFiles`에
남는다. `stale_observation` 중 `changed`·`unobserved`가 있으면 출력의 `next`가 그 파일들의 `artifact-observation record …`
명령을 알려 준다(설계 문맥만 바뀐 파일은 `--reason`을 받는 따로 된 명령, 아래 관찰 명령).

**managed 프로젝트**(config `implementation.managed`, 처음부터 inspan으로 관리)에서는 아래가 달라진다. 키가 없으면 위 그대로다.

- 코드·테스트 연결은 confirmed만 센다. suggested 연결만 있는 Node는 같은 오류(`node_without_code`, `spec_without_test_code`)에
  `suggestedOnly: true`가 붙는다. Node의 코드는 `implements`·`follows` 연결뿐이다: 테스트(`verifies`)나 `deviates`만 있는 Node는
  `node_without_code`다. 키가 없으면 연결의 status를 보지 않고 `consumes`가 아닌 연결은 모두 코드로 센다.
- `managed.roots`의 등록 코드 파일에 binding이 하나도 없으면 `unbound_file` 오류다(`managed: true`, `artifactId`. `condition`이 붙은
  파일은 제외). 구현 대상 레이어 Node를 바꾼 ChangeSet의 확인마다 나오고 `scope.managed.unbound`에 수가 실린다. 초안은 이런
  파일을 잇지 않으므로(아래) `update_artifact` Proposal로 잇는다.
- 미등록 판정을 바뀐 파일에 더해 `managed.roots`의 코드 파일 전체에도 한다(`implementation_check.managed_files`: Git 파일 목록,
  Git이 없으면 폴더를 직접 훑음). 이렇게 찾은 항목에는 `managed: true`가 붙고, 판정은 바뀐 파일과 같다(구현 대상 레이어 Node를 바꾼
  ChangeSet이면 `unregistered_change` 오류, 아니면 경고). 그래서 Git도 `--changed-file`도 없이 돈다: 바뀐 파일은 알 수 없어
  비고(`scope.source: filesystem`), `scope.managed`에 `roots`·`lifecycles`·파일 목록의 출처·파일 수·미등록 수가 실린다. `--base`는 여전히 Git이 필요하다.
- 서드파티 폴더(`node_modules`·`vendor`·`venv`·`__pycache__` 등, `scanner.THIRD_PARTY_FOLDERS`)의 미등록 파일과 그 폴더 자체인 경로(Git이
  한 경로로 내놓는 심볼릭 링크 `frontend/node_modules` 등)는 바뀐 파일에서도 뺀다 (`scope.ignoredFiles`). `.gitignore`가 없으면 Git이 이런 파일을 바뀐 파일로 내놓기 때문이다. 위 파일 목록, `coverage`, drift, 편집
  hook과 같은 판정이다. 그 폴더의 등록 Artifact는 그대로 검사한다.
- 빈 코드 파일(0바이트 또는 공백뿐. 빈 `__init__.py`), 심볼릭 링크, 디스크에 없는 파일은 연결할 것이 없어 미등록·`unbound_file` 판정에서
  뺀다(`implementation_check.linkable_file`. 바뀐 미등록 파일이면 `scope.ignoredFiles`). 확인, 초안, `coverage`, drift, 편집 hook이 같은 판정을 쓴다.
- Git이 없으면(`filesystem`) 바뀐 파일을 모르므로, 이 ChangeSet에 `authored`로 등록·연결한 테스트 파일은 이번 변경이 쓴 테스트로 보고
  "기존 테스트 확인" 경고(`test_code_unchanged`)를 내지 않는다.

프로젝트 전체의 같은 판정(어느 ChangeSet과도 상관없는 현재 상태)은 `open-items`의 [`coverage`](open-items.md#코드-연결-범위coverage) 범주가 한다.
GUI의 Node 표시(구현·테스트 빠짐)와 설계 현황 보고서의 코드 연결도 managed 프로젝트에서는 confirmed만 센다.

#### 연결 초안(`--suggest-out`)

`inspan implementation-check <chg> --suggest-out FILE`은 확인이 찾은 미등록 코드 파일을 등록·연결하는 Proposal 초안을 새 파일에 쓴다
(`implementation_check.binding_draft`). 모델은 바꾸지 않고, 확인의 판정과 종료 코드도 그대로다. 초안은 결정적이다(같은 상태·같은 파일
이름이면 같은 초안. `proposalId`는 `prop_bind_<해시>`이고 해시에 연산과 출력 파일의 앱 기준 경로가 들어간다).
**초안은 자기가 등록하는 파일만 잇는다.** 이미 등록된 파일은 이 ChangeSet을 위해 쓴 것인지 알 수 없어서 binding을 더하지 않고
후보로만 보여 준다. 그래서 코드 없이 초안만 제출해서는 Node의 빚(`node_without_code`)이 풀리지 않는다.

- 연산은 모두 basis `authored`, `forChangeSet: <chg>`다([authored binding](operation-approval.md#authored-binding)).
- 파일의 관계는 역할이 정한다: 테스트 파일(`drift.code_role`의 `test`)은 `verifies`, 그 밖의 코드는 `implements`.
- 후보 Node는 이 ChangeSet이 바꾼 구현 대상 레이어 Node다(`implements`는 전부, `verifies`는 L6만. deprecated와 Compiler가
  받지 않는 Node는 뺀다. revert된 ChangeSet이면 후보가 없다). 새로 등록하는 파일은 **후보가 정확히 하나일 때만** 파일 단위 confirmed
  binding을 채운다. 0개나 여럿이면 binding을 비우고 stdout의 `suggestedProposal.candidates`에 `{path, relation, nodes, operation}`으로
  남긴다. 등록된 파일은 후보 수와 상관없이 `{path, relation, nodes, artifactId}`로만 남긴다. `nodes`의 항목은
  `{nodeId, key, layer, title, summary}`다(`summary`가 없는 Node는 null). 경로를 Node에 맞출 때 쓴다.
- **managed 프로젝트에서 `--file` 없이** 만든 초안은 조건이 둘 더 있다. 하나라도 어긋나면 디스크의 미등록 파일이 다른 작업의 코드일 수
  있으므로 후보가 하나여도 채우지 않는다.
  - 이 ChangeSet 밖에 코드가 빚진 Node(`coverage`와 같은 판정: `node_without_code`·`spec_without_test_code`)가 없다.
  - 이 ChangeSet이 구현 대상 레이어 Node를 바꾼 최신 완료 ChangeSet이다. 더 최신 ChangeSet이 있으면 그 작업에 빚이 없어도 나중에
    더 쓴 파일이 이 ChangeSet의 Node 빚을 풀어 버릴 수 있다.

  어긋나면 파일은 그대로 등록 연산에 넣되 `bindings: []`로 두고 `candidates`에 남기며, `suggestedProposal.warning`(문자열)이 빚진 다른
  ChangeSet과 Node(최대 5개, 나머지는 수), 더 최신 ChangeSet을 적고 `--file`을 쓰라고 말한다. managed가 아니면 두 조건이 없다.
- **`--file PATH`**(반복 가능, `--suggest-out`과 함께): 이 ChangeSet을 위해 쓴 파일을 지목한다. 초안의 등록·승격·`candidates`가 지목한 파일로
  좁혀지고, 호출자가 파일을 책임지므로 후보가 하나면 다른 빚과 상관없이 채운다. 경로는 앱 폴더 기준(`--changed-file`과 같다)이고, 거기에
  파일이 없으면 현재 폴더 기준으로 읽는다. 앱 안의 절대 경로도 받는다. 지목한 파일이 없거나, 확인이 빼는 파일
  (`implementation.ignore`·숨김 경로·서드파티 폴더·`managed.roots` 밖·Git이 무시하는 파일)이거나, 코드가 아니거나, 연결할 것이 없으면
  (심볼릭 링크·일반 파일이 아닌 것, managed 프로젝트는 빈 파일도) 오류다(`INVALID_INPUT`. 앱 밖이거나 경로 형식이 틀리면 `INVALID_FILE_PATH`). 초안은 쓰지 않는다. 지목한 등록 파일은 다른 Node에만
  연결돼 있어도 `candidates`에 나온다(잇지는 않는다).

| 대상 | 초안 |
| --- | --- |
| 확인이 본 미등록 코드 파일(바뀐 파일, managed면 `managed.roots`의 파일)로 디스크에 있고 서드파티 폴더 밖인 것 | `create_artifact`. 소스 스캔의 단위 후보를 선언만 하고(단위 binding 없음) 위 규칙의 binding을 둔다 |
| `finish --bind`가 이름 댄 미등록 `asset` 파일(`assets`, `_named_assets`. 위 `--file`과 같은 제외 규칙, 다른 역할은 `INVALID_INPUT`) | `create_artifact`, 단위·binding 없음(finish가 채운다). 초안 범위는 그대로이고 `suggestedProposal.assets`에 경로를 싣는다. 등록 뒤에는 그 확장자 때문에 같은 확장자의 asset이 모두 코드가 된다: drift·확인·편집 hook이 미등록이면 다루고, managed 프로젝트에서는 `managed.roots`의 미등록 파일이 게이트 오류(`unregistered_change`)가 된다 |
| `finish --bind`가 이름 댄 미등록 코드 파일 중 작업 커밋이 바꾸지 않은 것(다른 세션이 쓰고 커밋한 테스트. `--file`과 같은 검사(`_named_files`, 오류는 `--bind`를 적는다)) | `create_artifact`, basis `source_explicit`, `forChangeSet` 없음(이 작업이 썼다는 근거가 없어 발견한 파일로 등록). finish가 채운 binding은 일반 confirmed binding이라 Balanced가 검토한다(사람 승인 exit 4, AI 결정 모드에서는 같은 호출의 AI 결정). 초안을 `files`로 바꾸지 않고 `suggestedProposal.registeredUnchanged`와 finish 출력 `registeredUnchanged`에 경로를 싣는다 |
| 이 ChangeSet의 Node를 가리키는 suggested `implements`·`follows`·`verifies` binding(바뀐 파일, managed면 `managed.roots`의 모든 파일) | `update_artifact`로 confirmed 승격(binding을 더하지는 않는다). `reason`에 파일 경로를 적는다 |
| binding이 하나도 없는 등록 코드 파일(바뀐 파일, managed면 `managed.roots`의 모든 파일. 확인의 `unbound_file`) | 연산 없음. `candidates`에만 남긴다 |
| 다른 Node에만 연결된 바뀐 등록 코드 파일(확인의 `out_of_scope_change`. 기존 파일을 고쳐 만든 기능) | 연산 없음. 후보 Node가 있으면 `candidates`에만 남긴다 |

다른 Node에 연결된 파일은 바뀐 파일일 때만 후보로 나온다. 코드를 이미 커밋했거나 Git이 없으면(`filesystem`) `--base <커밋>`이나
`--changed-file`로 바뀐 파일을 알려 줘야 후보에 나온다. 후보로 나온 등록 파일은 이 ChangeSet의 Node를 위해 고친 것일 때만
`update_artifact`(basis `authored`, `forChangeSet`, confirmed binding 추가) 연산을 초안에 더하거나 따로 Proposal을 내서 잇는다.
바뀐 파일이라도 다른 ChangeSet의 작업일 수 있어 Core가 대신 정하지 않는다. `condition`이 있는 파일과
비코드 파일은 초안에도 후보에도 넣지 않는다. 서드파티 폴더의 미등록 파일은 managed가 아니어도 초안에 넣지 않는다(설치한 코드는 Node를
구현하려고 쓴 파일이 아니다). managed가 아닌 프로젝트의 확인은 그런 바뀐 파일을 계속 `unregistered_change`로 내므로
`.gitignore`나 `implementation.ignore`에 넣어 없앤다.

stdout의 `suggestedProposal`은 초안을 썼으면 `{operations, createArtifact, updateArtifact, bindings, candidates, output, next}`다
(키 순서도 같다. 위 경고가 있으면 `candidates` 뒤에 `warning`이 온다). 초안 본문은 파일에만 쓴다. `output`은 준 `FILE`, `next`는 검토 뒤
실행할 두 명령(`inspan change FILE --observe --wait 30`, 같은 옵션의 `implementation-check`)이다. 초안에 넣을 것이 없으면 파일을 쓰지 않고 모양이
`{operations: 0, createArtifact: 0, updateArtifact: 0, bindings: 0, candidates, note, output: null}`이다(`next` 키 없음). 문자열 `note`가
까닭과 다음 행동을 말한다: 코드가 없는 Node의 코드를 먼저 쓰거나, 이미 커밋했거나 Git이 없으면 `--base`·`--changed-file`로 파일을
알려 주거나, `candidates`의 등록 파일을 `update_artifact`로 잇는다(`--file`로 지목한 파일이 모두 등록돼 있으면 코드를 먼저 쓰라는
말은 하지 않는다). 이미 있는 파일은 확인 전에 거부한다
(`OUTPUT_WRITE_FAILED`, `output already exists: …`. 확인과 쓰기 사이에 다른 세션이 같은 이름을 만들어도 같은 문구다. `drift --suggest-out`도
같은 문구와 힌트다). 다른 이름을 주고, 자기가 쓴 지난 초안일 때만 지운다. API는
`implementation_check(..., suggest=True, files=None, draft_name=None)`이고 `suggestedProposal.proposal`에 초안(없으면 null)을 싣는다
(`files`는 `--file`, `draft_name`은 `proposalId`에 섞는 출력 파일의 앱 기준 경로).

binding이 없는 `authored` `create_artifact`는 compile 경고 `authored_without_binding`이 난다("Node를 위해 썼다"면서 어느 Node에도 잇지
않은 등록). 오류는 아니고 `inspan change <초안>`이 `warning:` 줄로 보인다. 초안을 검토 없이 제출했다는 신호다: 그렇게 등록된 파일은 어떤
초안도 다시 잇지 않으므로 `update_artifact`로 이어야 한다.

제출 명령의 `--observe`는 authored 연산이 binding을 바꾼 파일을 `--reason` 없이 관찰한다. 직전 관찰 뒤로 그 파일의 설계 문맥에서
달라진 것이 이 ChangeSet이 쓴 binding뿐일 때다(기록의 `designChange.reason`에 그 사실을 남긴다). 그 밖의 설계 변경이 섞였으면
`--reason`이 필요하다(종료 코드 5).

authored는 자기 신고다. Core가 보장하는 것은 범위와 파일 존재뿐이므로, 호스트 AI는 초안을 검토해 이번 작업의 파일이 아닌
연산을 빼고 비어 있는 binding을 채우고, `candidates`의 등록 파일 가운데 이번 작업으로 고친 것을 이은 뒤 제출한다.

#### 설계 레이어 변경의 전이 범위

ChangeSet이 바꾼 Node(생성·수정·상태 전환·삭제. 삭제한 Node의 레이어는 휴지통에서 읽는다) 중 구현 대상 레이어 밖
Node(`designNodes`)가 있으면, 기록된 영향 후보(`impacts`) 가운데 지금 구현 대상 레이어에 있는 Node가 모두 이 ChangeSet의
구현 범위다(`impactScope`). L1 규칙의 30,000 → 40,000 변경에 L5 검사 코드가 그대로면 `incomplete`인 이유다. 같은
ChangeSet이 구현 대상 레이어 Node도 바꿨으면 그 Node를 거쳐서만 후보가 된 Node도 범위에 든다. 구현 대상 레이어 Node만
바꾼 ChangeSet은 자기 Node의 연결·테스트 코드·관찰만 요구한다(`not_applicable`).

- **후보**: 같은 ChangeSet이 직접 바꾼 Node(위 직접 검사가 맡는다)와 `decision: none` 후보(검토 대상이 아님)는 뺀다.
- **경로**: 후보에서 너비 우선(ID 순)으로 기록된 경로(`impactHops`가 있으면 후보의 hop closure, 없으면 항목의 `viaEdgeIds`.
  endpoint는 현재 Edge로 푼다)와 이 ChangeSet이 만들거나 바꾸거나 지운 Edge(완료 저널의 before·after 판)를 따라간다.
  가장 가까운 구현 대상 레이어 밖 바뀐 Node가 `cause {nodeId, key, layer}`이고, 없으면 가장 가까운 다른 바뀐 Node(구현
  대상 레이어)다. 그까지의 hop이 `edgePath [{nodeId, edgeId, toNodeId}]`(후보 쪽부터)다. 새 L1 규칙을 만들고 기존 L5 Node를
  거기에 잇는 ChangeSet이면 그 연결 Edge가 마지막 hop이고 새 규칙이 `cause`다. 바뀐 Node에 닿지 않고 바뀐 관계에만 닿으면
  (연결을 끊음 등) 경로는 그 Edge에서 끝나고 `cause`는 null이다. 둘 다 없으면 `cause: null`, `edgePath: []`다.
- **파일**: 후보에 binding이 있는 등록 파일(관계·`suggested`/`confirmed` 무관, `relations`에 관계). `condition`이 있는
  파일은 알려진 공백이라 `conditioned`로만 보인다.
- **완료**: 파일이 바뀐 파일(`scope.changedFiles`)이면 `changed`, 아니면 후보의 최신 영향 검토가 설계 기준이 현재(`current`)인
  `no_change`·`addressed`이고 `--track-artifacts` 보고의 `implementationFreshness`가 `stale`이 아니면 `reviewed`
  (`impact_review.accepted_review`), 둘 다 아니면 `missing`이며 `unaddressed_impact` 오류다. 파일 하나가 여러 후보에 묶이면
  후보마다 따진다. 바뀐 파일도 다른 바뀐 등록 파일처럼 현재 관찰이 필요하다(`stale_observation`). 검토 뒤 규칙이나 후보의
  의존 문맥이 다시 바뀌면 검토가 `stale`이 되어 다시 `missing`이다. 검토 이력이나 파일 추적 보고의 관찰 기록을 읽지 못하면
  그 후보만 `unreadable_history`(`error`에 코드)로 두고 완료로 세지 않는다. 다른 후보와 검사 자체는 그대로다.
- **출력**: `impactScope {status: checked | not_applicable, designNodes, candidates, counts}`. 후보마다
  `{nodeId, key, layer, cause, edgePath, review, files[{artifactId, path, relations, state}]}`(`conditioned`는 있을 때만),
  `review`는 `{state, disposition, recordId, implementationFreshness, accepted}`(`staleReasons`·`error`는 있을 때만.
  `error`가 있으면 `disposition`·`recordId`·`implementationFreshness`는 null)다.
  `counts`의 `files`·`changed`·`reviewed`·`missing`은 후보·파일 쌍을 센다. 구현 대상 레이어 밖 Node를 바꾸지 않았으면
  `not_applicable`이고 목록이 비며 위 직접 검사만 한다.
- **고치는 길**: `unaddressed_impact` 항목은 파일·후보·`cause`·`edgePath`·`review`와 `next`(`inspan impact-review prepare <chg>
  <후보> --out review-<후보>-<기준>.json`, 그 파일에 실제 assessment를 더한 뒤 `inspan impact-review record review-<후보>-<기준>.json`)를
  싣는다. `<기준>`은 검토 기준(설계 basis와 검토 체인의 마지막 기록)의 해시 앞 12자리라, 검토가 `stale`이 된 다음 회차의 명령은
  새 파일에 준비한다. 같은 이름의 파일이 이미 있으면 같은 기준으로 준비한 파일이므로 그 파일에 assessment를 더해 기록한다.
  다른 길은 파일을 고치는 것이다. 고치지 않은 파일의 관찰은 `design_context_changed`로 낡으므로 그 검토 ID로 다시 관찰한다
  ([설계만 바뀐 파일의 재관찰](artifacts.md#설계만-바뀐-파일의-재관찰)).
- **관찰 명령**: 출력의 `next`는 근거 없이 기록할 수 있는 낡은 파일(`unobserved`, 바이트가 바뀐 `changed`)의
  `artifact-observation record <ID…>`와, 바이트는 그대로인데 설계 문맥이 바뀐 파일(`design_context_changed`가 있고
  `file_changed`가 없음)의 `artifact-observation record <ID…> --reason '<what you inspected>'`를 따로 싣는다. 자리표시는 파일에서 확인한 내용으로 바꾸거나
  `--reason` 대신 그 변경을 본 검토의 `--impact-review <ir_id>`를 준다. 자리표시 그대로면 기록을 거부한다(`INVALID_OBSERVATION`).

출력의 `status`는 `complete | incomplete`다. Implementation 지침은 `incomplete`인 채로 구현 인계를 끝내지 못한다.
이 결과는 구현 인계의 완료 조건일 뿐이며, Core는 이 결과로 설계 Apply나 Git 연결 기록을 막지 않는다. 구현 대상 레이어 범위는 Config에 둘 수 있다
(`implementation.layers`, 기본 `["L3","L4","L5","L6"]`).

`implementation.findings`(`error | warn`, 기본 `error`)는 심각도 스위치다. `error`는 위 표의 심각도를 그대로 쓴다.
`warn`(`init --preset lite`가 넣는다)은 오류 항목을 모두 `severity: warning`으로 내고 원래 심각도를 `ruleSeverity: error`로
남긴다. 항목·순서·`next`는 같고 `summary.errors`는 0이라 `status`는 항상 `complete`(종료 코드 0)다. 인계 조건은
같아서 `ruleSeverity: error` 항목은 해결하거나 남은 문제로 넘긴다
([Implementation 역할](../agents/implementation.md#6-hand-off-the-result)). 적용한 값은 `scope.findings`에 나온다. 바꾸려면 `update_config`로 `/implementation/findings`를 고친다.

## 테스트 근거

`.inspan/test-runs/<run ID>.json`에 append-only 기록을 둔다. `inspan test-run record <run.json>` 한 번으로 검사하고 기록한다.
일반 실행 보고에는 `artifactIds`를 적고, Core가 각 테스트 파일의 최신 관찰 ID를 채운다. 관찰이 current가 아닌 파일이 있으면
`STALE_OBSERVATION`으로 거부한다. `outcome`은 Core가 종료 코드와 요약에서 계산해 기록에 둔다. 같은 보고를 같은 관찰로
다시 기록하면 `already_recorded`로 원래 기록을 돌려준다. 아래는 예시이며 정확한 형식은 `schemas/test-run.schema.json`이다.

```json
{
  "schemaVersion": "0.0.1", "id": "tr_…", "recordedAt": "…",
  "request": {
    "schemaVersion": "0.0.1", "kind": "test_run_request",
    "changeSetId": "chg_…", "nodeIds": ["n_feat_create"], "artifactIds": ["a_tests"],
    "command": {"argv": ["pytest", "tests/test_bookings.py"], "cwd": "."},
    "startedAt": "…", "finishedAt": "…", "exitCode": 0,
    "summary": {"passed": 12, "failed": 0, "skipped": 1},
    "observations": [{"artifactId": "a_tests", "observationId": "ao_…"}],
    "attestation": "session_reported"
  },
  "requestHash": "…", "outcome": "passed"
}
```

- 1차 근거는 verifies로 등록된 테스트 코드 자체다. 테스트 파일은 `kind: test` 단위로 케이스를 나눠 명세의 경로에
  연결할 수 있다. 테스트 코드는 저장소에 커밋되어 CI가 다시 실행한다.
- Core는 명령을 실행하지 않는다. 실행 기록은 "세션이 이 명령을 실행해 이 결과를 보고했다"는 진술이며 `attestation`에
  그 사실을 남긴다.
- 관찰은 실행 전에 기록한다(Implementation 지침 4절). 실행 중 파일이 바뀌면 관찰이 current가 아니어서 기록을 거부한다.
- 바깥 커밋이 테스트 파일을 바꾸면 그 관찰이 current가 아니어서 실행을 기록할 수 없다(`STALE_OBSERVATION`). 실행은 자기 테스트
  파일과 자기가 검증하지 않는 Node의 파일을 인정하지 못한다(`TEST_RUN_NOT_EVIDENCE`). 영향 검토는 ChangeSet의 후보에만 있다.
  AI 결정 모드에서는 AI 결정(`artifact-observation record`·`finish`·`fix`의 `--ai --reason --evidence`, [AI 결정](artifacts.md#ai-결정))이
  어떤 파일이든 인정한다. 그 뒤 테스트 파일이 current라 `test-run record`와 `finish --ran`이 기록된다.
- 실행 0건, 실패, 건너뜀은 그대로 기록하며 통과로 바꾸지 않는다.
- `summary.failures`(선택, 1–200개, 각 500자까지)는 실패한 테스트 이름이다. 세션이 보고한 그대로 두며 Core는 출력에서 뽑지 않는다
  (`finish --failed-test`). 종료 코드 0인 실행에는 받지 않는다(`INVALID_TEST_RUN`).
- Node마다 가장 최근 실행(`finishedAt`·`recordedAt`·ID 순, `test_runs.node_test_states`)이 통과하지 못하면 `open-items`의
  [`tests`](open-items.md#테스트-실행tests) 항목이고, 앞선 실행이 통과했으면 회귀다.
- 기록은 `recordedAt`(마이크로초 UTC), 같으면 기록 ID 순서로 읽는다. 읽지 못하는 기록 파일 하나는 목록의 `issues`와 설계
  현황의 경고로만 보이고 나머지 기록은 그대로 읽힌다.
- 소거 대상 Node를 가리키는 기록은 Node 소거 범위에 포함한다.

### 여러 ChangeSet을 확인한 실행

`finish <chg> --include-change <related-chg>`는 실제 실행 전에 다음 `coverage`를 고정한다. 요청과 저장된 `request`의 선택 필드이며
없으면 단일 ChangeSet 기록으로 읽는다. `schemaVersion`은 `0.0.1`이다.

| 필드 | 의미 |
| --- | --- |
| `changeSetIds` | 주 ChangeSet과 첫 호출에서 명시한 관련 ChangeSet ID |
| `nodeIds` | 함께 확인할 Node의 합집합 |
| `artifactIds` | 그 Node들을 확인하는 테스트 Artifact의 합집합 |
| `observations` | 소스·테스트를 포함한 범위 Artifact를 실행 전에 관찰한 ID |
| `designHash` | 현재 모델과 명시한 ChangeSet 기록의 정규화된 내용 해시 |

살아 있는 변경 Node마다 confirmed `verifies` 연결이 필요하다. 범위 일부를 빠뜨리거나 실행 뒤 Node·테스트를 추가한 보고는 거부한다.
모델 해시는 lifecycle·binding과 범위 밖 모델의 변경도 보수적으로 감지한다. 실행 이력과 이름 대지 않은 ChangeSet 기록은 해시에서 제외한다. 바이트·설계·관찰이 바뀌면 `STALE_OBSERVATION`이며
첫 호출부터 다시 준비한 뒤 실제 테스트를 다시 실행한다. 출력 재사용이나 사후 범위 확장으로 해결할 수 없다.
실행은 한 개의 append-only 기록이다. `test-run show --change-set`과 구현 확인은 `coverage.changeSetIds`의 각 변경에서 같은 기록을 읽는다.
동일한 요청의 재시도는 같은 ID를 반환한다. 실패·0개 실행은 각각 `failed`·`no_tests`로 기록한다.
skip이 하나라도 있으면 `INVALID_TEST_RUN`으로 기록을 거부한다. 어느 경우도 여러 변경의 완료 근거가 되지 않는다.

## 단위 확인(내장 소스 스캔)

`test`·`symbol` 단위는 기본 기능으로 확인한다. 외부 도구를 들이지 않고, AST 없이 결정적인 텍스트 스캔(`source_scan`)만 쓴다.

- 범위: Python(`.py` `.pyi`), JavaScript/TypeScript(`.js .mjs .cjs .jsx .ts .mts .cts .tsx`), Java(`.java`). 상위 수준
  `def`/`class`/대입, `export` 선언·목록·재-export·CommonJS export, `def test_*`, `describe` 제목을 붙인 `test("…")`/`it("…")`,
  Java `package`·최상위 타입 이름·`@Test` 메서드 이름, import 지정자. 4 MB까지 읽는다. 읽는 이름의 자세한 목록은
  [Scanner 사실](scanner.md#unit-facts)에 있다.
- 판정: `symbol` 단위는 이름 또는 `locator`가 정의 이름(Java는 `package.Name`도)이나 선언된 멤버(`Class.method`, 최상위
  소유자의 맨 메서드 이름, 중첩 타입 멤버, JS·TS 클래스 멤버와 최상위 객체 리터럴 키. [세부](scanner.md#member-units))와
  같으면 `found`, `test` 단위는 테스트의
  전체 이름(`describe > … > 제목`), 자기 제목, JUnit `@DisplayName` 중 하나와 같으면 `found`, 아니면 `missing`.
  `api`·`component`·`store`와 지원하지 않는 확장자는 `not_checked`.
- **코드가 아닌 파일의 `symbol` 단위.** SQL 테이블, 설정 키·CSS 토큰·셸 함수도 `symbol` 단위로 확인한다.
  새 단위 종류 없이 `symbol`에 파일 확장자별 이름 규칙을 둔다. 별도 모듈 `text_scan`이 읽는다. SQL은 `CREATE TABLE|VIEW|INDEX|FUNCTION|PROCEDURE|TRIGGER|…`의 객체 이름(따옴표 제거,
  대소문자 무시, ``CREATE TABLE `inventory` `` 같은 locator도 같은 이름), CSS·SCSS·Less는 `--token`·`.class`·`#id`·`$var`,
  설정(JSON·YAML·TOML·`.properties`·`.env.example`)은 점으로 이은 키 경로(`build.production.channel`, 배열 안은 읽지 않음),
  셸은 함수 이름과 export 변수. 값은 읽지 않고, 실제 `.env`는 열지 않는다. 이 이름들은 **후보와 인벤토리 사실이 아니다**: 설정 파일·
  스타일시트는 이름이 너무 많아 목록이 도움이 되지 않으므로, 연결에 필요한 것만 호스트 AI가 선언한다. Python 클래스 멤버(메서드·클래스
  속성·중첩 클래스)도 확인 대상이다. 비공개 이름(JS·TS 비export 최상위 정의, Python `_name`, Java `private` 멤버)은
  확인 대상이며 후보는 아니다. [세부](scanner.md#text-units).
- 후보: export된 함수·클래스·상수·enum·export 이름, Java 최상위 타입, 테스트 케이스. 재-export와 타입 export, 테스트 묶음 클래스는
  후보가 아니다. 테스트 후보 이름은 `describe` 경로를 포함하고 자기 제목은 `title`로 따로 둔다. 자기 제목으로 이미 선언된 테스트는
  후보가 아니다.
- 쓰는 곳: `drift`(모든 등록 파일, `units` 요약과 파일별 결과·후보), `implementation-check`(바뀐 등록 파일만),
  `code-targets`(단위 연결마다 `unitState`, 대상 파일을 import하는 `related` 파일), 설계 점검 보고서 7절과 GUI.
- 한계: 파서가 아니다. 조건 블록 안의 이름도 센다. 템플릿 리터럴 테스트 제목은 보간하지 않은 원문 그대로라 반복문이
  만든 테스트 여러 개가 `${…}`가 든 이름 하나로 접히고, `test.each`·`describe.each` 제목은 못 본다. `describe` 범위는 괄호 짝으로
  정하고, 짝이 깨지면 콜백 중괄호로 대신한다([세부](scanner.md#unit-facts)). 메서드 본문은 읽지 않는다(본문 속 호출·지역
  클래스는 멤버가 아니다). 멤버는 후보로 내지 않는다. `related`는 [인벤토리 import와 같은 규칙](scanner.md#import-resolution)으로 푼다: JS 상대 경로와
  tsconfig/jsconfig `paths`·`baseUrl`(상대 `extends`·`references` 포함, 번들러 alias 제외, 설정은 양쪽 모두 디스크에서 1 MB까지), Python 1차 소스 모듈(루트·`src/`·
  같은 폴더), Java 패키지 경로(소스 루트 기준).
  제외 목록(예: `dist/`)은 두지 않는다. 미등록 파일 범위는 `.gitignore`와 scanner의 숨김
  규칙만 따르고, 역할(scanner 관례)은 심각도만 정한다.
- 호스트 편집 hook(선택 설치, Claude Code만): `inspan adapter install claude --hook`. 편집된 파일 하나(Bash면 그 명령이 바꾼 파일 5개까지)의
  `missing_unit`·새 미선언 후보·등록 폴더의 미등록 코드 파일(숨김 경로·비코드 파일은 drift처럼 제외)과 연결 Node를 알린다. 읽기 전용, 편집을 막지 않음
  ([Claude Code 편집 hook](ai-adapters.md#claude-code-hook)).
- 하지 않는 것: 라우트·컴포넌트 추출(`api`·`component`), 저장하는 단위 본문 지문과 `file_changed_outside_unit`.
  코드 파일 안까지 깊게 연결하면 리팩터링마다 연결이 꼬인다. `api`·`component`·`store` 단위는 계속 `not_checked`다.
  테스트 본문 텍스트는 아래 이름 바뀜 판정에서 두 텍스트를 비교할 때만 계산하고 기록하지 않는다.

### 이름이 바뀐 테스트

바뀐 테스트 파일에서 선언한 `test` 단위가 사라지면, `implementation-check`는 Git 기준 커밋(`--base`, 없으면 HEAD)의 그 파일 텍스트와
지금 텍스트를 비교한다(`implementation_check._base_reader`, `unit_scan.renamed_test_units`). 기준 커밋에 그 경로가 없으면 index가 기록한 이름 바꾸기
(`git mv`, `git diff --cached -M`)의 옛 경로를 읽는다.

- 테스트 본문 텍스트(`source_scan.case_texts`): 이름 뒤의 텍스트(JS·TS는 `test("…", …)` 호출의 나머지, Python은 `def` 시그니처와 들여쓴 블록,
  Java는 매개변수와 메서드 본문)에서 주석을 빼고 공백을 하나로 줄인 것. 이름과 `describe` 제목은 들어가지 않는다. `case_bodies`는 그 sha256이다.
- 본문 유사도(`unit_scan.body_similarity`): 두 본문을 토큰(단어, 공백이 아닌 나머지 글자 하나씩)으로 나눈 difflib 비율
  `2 × 일치 토큰 / (두 토큰 수의 합)`, 0~1. 어느 쪽이든 4000토큰(`SIMILARITY_TOKENS`)을 넘으면 0이다. 어느 쪽이든 400토큰(`RATIO_TOKENS`)을 넘거나,
  토큰 개수만 본 상한(`quick_ratio`)이 0.5 미만이거나, 한 번의 판정이 비율을 400번(`RATIO_LIMIT`) 계산한 뒤에는 토큰 개수만 본 값을 쓴다
  (긴 반복 본문에서 difflib 비율은 거의 세제곱으로 느려진다).
- 새 테스트: 지금 텍스트의 테스트 중 어느 단위도 이름으로 가리키지 않고, 그 이름이 옛 텍스트에 없는 것. 단위가 잃지 않은 다른 사라진 테스트와
  본문이 같고 그 본문이 양쪽에 하나뿐인 새 테스트는 그 테스트의 이름 바뀜이라 다른 단위의 짝이 되지 않는다.
- 본문이 바뀐 짝은 두 제목(마지막 ` > `·`.` 뒤)이 옛 제목의 절반 미만에만 있는 단어를 함께 가질 때만 이름 바뀜이다(`_name_words`).
  단어는 세 글자 이상의 ASCII 단어·숫자(`test`·`should` 같은 말 제외)와 두 글자 이상의 다른 문자(한글·가나·한자·악센트 글자) 묶음이다.
  ASCII 단어는 한쪽이 다른 쪽으로 시작하면 같은 단어이고(`add`, `adds`), 다른 문자의 단어는 앞 두 글자(`STEM`)가 같으면 같은 단어다
  (`정규화한다`, `정규화해`: 어미가 문법을 싣는다). 그런 단어가 드문지는 같은 앞 두 글자를 가진 단어가 있는 옛 제목 수로 센다(`_same_word`).
  테스트 본문은 같은 파일에서 상용구를 나누므로, 지운 테스트 자리에 들어온 무관한 테스트도 유사도는 높을 수 있다.
- 옛 텍스트에서 그 단위 이름을 가진 테스트가 하나일 때만 짝을 찾는다. 규칙은 이 순서로 본다(`renamedTo.why`).

| `why` | 짝이 되는 테스트 |
| --- | --- |
| `same_body` | 본문 텍스트가 옛 테스트와 같고, 그 본문이 옛 텍스트와 지금 텍스트에 각각 하나뿐인, 어느 단위도 가리키지 않는 테스트 하나 |
| `same_position` | 기준(anchor)은 이름이 두 텍스트에 각각 한 번씩 있고 순서가 유지된 테스트다. 같은 두 기준 사이에서 옛 텍스트에서 사라진 테스트와 새 테스트를 순서대로 맞춘다(`_align`: 위 제목 단어 규칙을 통과하고 유사도 0.5(`POSITION_FLOOR`) 이상인 쌍만, 유사도 합이 가장 큰 순서 보존 짝짓기, 동점이면 앞의 쌍). 그래서 한 파일에서 여러 테스트의 이름과 본문이 함께 바뀌어도 본문이 더 비슷한 남의 짝 대신 제목이 이어지는 짝을 고른다. 제목 단어 규칙을 통과하는 짝 안 된 그 구간의 새 테스트가 같거나 더 비슷하면, 또는 그런 파일의 짝 안 된 새 테스트가 같거나 더 비슷하면서 0.8 이상이면 그 짝을 버린다(복사본: 어느 쪽이 그 테스트인지 모른다) |
| `similar_body` | 위 규칙이 쓰지 않은 새 테스트 중 유사도 0.8(`SIMILAR_BODY`) 이상인 것이 파일에 하나뿐이고, 다른 사라진 테스트가 그 새 테스트와 더 비슷하지 않음 |

- 본문이 바뀐 짝(`same_position`·`similar_body`)에는 `similarity`(소수 둘째 자리)와 `bodyDiff`가 붙는다. `bodyDiff`(`unit_scan.body_diff`)는
  두 본문(주석을 빼고 공백을 한 칸으로 줄인 텍스트)을 단어 단위로 비교해 바뀐 곳마다 한 줄(앞뒤 4단어, `[-지운 것-]`, `{+더한 것+}`)을 최대 8줄, 줄마다
  240자까지 싣고 나머지는 `… N more changes`로 센다. 그래서 `describe` 제목을 바꾼 경우는 `same_body`,
  메서드 목록 같은 기대값이 늘면서 이름이 바뀐 테스트는 대개 `same_position`이다.
- 짝을 찾으면 `test_unit_missing`(또는 `missing_unit`) 항목과 단위 결과에 `renamedTo{name, line, why, similarity?, bodyDiff?}`가 붙고, 항목 `message`가
  새 이름과 이유를 말한다. 읽기 전용 검사라 오류는 그대로다.
- 그대로 오류인 것: 후보가 여럿(같은 본문 둘, 비슷한 복사본, 비슷한 새 테스트 둘 이상), 위치가 같아도 유사도가 0.5 미만, 본문이 바뀌었는데 제목이 드문 단어를
  나누지 않음, 옛 텍스트에 그 이름이 없거나 여럿, 두 단위가 한 테스트를 가리킴, Git 밖이거나 기준 커밋에 파일이 없음. 가능한 새 테스트(그 구간의 짝 없는
  새 테스트, 제목 때문에 버린 같은 자리의 짝, 유사도 0.8 이상)가 있으면
  항목에 `renameCandidates[{name, line}]`가 붙고 `message`가 그 이름을 든다. 없으면 규칙의 기본 문장이다.
- `inspan finish`와 `inspan fix`의 첫 호출은 `renamedTo`가 붙은 단위의 이름을 연결 Proposal에서 바꾸고(`replace /units/<i>/name`, 단위 ID와
  binding은 그대로) 관찰보다 먼저 적용한다. 출력은 `unitRenames[{path, unitId, from, to, why, similarity?, bodyDiff?}]`다([finish](cli.md#구현-마무리-finish)).
  연산 `reason`과 텍스트 줄은 이유를 적고(예: `same position, body changed, similarity 0.96`), 본문이 바뀌었으면 텍스트가 그 아래 `  body: …` 줄로
  `bodyDiff`를 보인다. `bodyDiff`가 잘리지 않았으면 승인에서 멈춘 출력만으로 옛 테스트와 새 테스트를 비교할 수 있다. 잘렸거나(`… N more changes`,
  `…`로 끝난 줄) 비었으면 `  body: partial: compare the whole test (git diff PATH)` 줄이 붙고, 멈춤 노트(`WITHHELD_RENAMED_PARTIAL`)와 승인 노트도
  전체 테스트(`git diff PATH`)를 비교하라고 한다. 그래서 같은 변경의 두 번째 호출에
  `test_unit_missing`이나 `STALE_OBSERVATION`이 남지 않는다.
- 승인: 이름 바꾸기는 다른 단위 수정과 같다. Core는 JSON만으로 파일이 테스트 이름을 바꿨는지 알 수 없으므로, 연결 Node를
  모두 승인 대상에 넣고 Balanced는 `artifact_change`로 검토한다(Strict 레이어 binding이면 승인, AI 결정 모드면 `decideArgv`).
  그래야 `verifies` 단위를 승인 없이 다른 테스트로 돌릴 수 없다([Artifact 정책 범위](operation-approval.md#artifact-정책-범위)).
  본문도 바뀐 이름 바꾸기가 있으면 Proposal `summary`가 그렇다고 적고, `decideArgv`의 이유 자리는
  `<why; a renamed test body changed too: say how and why it is still the same test>`이며, 노트가 바뀐 테스트를 든다. 결정 기록이 "이름만"이라고
  잘못 남지 않게 하려는 것이다. 같은 본문의 이름 바꾸기는 `finish` 첫 호출의 `--ai`가 결정할 수 있고, 본문도 바뀐 것은 그 멈춤을 본 뒤의
  `decideArgv`(같은 `finish` 호출)로만 결정한다. AI가 결정하면 Core가 근거에 `RENAME_EVIDENCE` 한 쌍(바뀐 테스트 목록)을 더한다
  ([finish](cli.md#구현-마무리-finish)).

## 소거·rollback·복구

- Node 영구 삭제는 그 Node를 가리키는 Artifact 연결을 정리해야 한다. 단위는 남고 연결만 사라진다.
- 테스트 실행 기록은 소거 대상 Node를 참조하면 함께 지운다(`test-runs/`는 소거 목록 계산에 든다).
- Artifact 변경은 기존 저널·rollback 경로를 그대로 쓴다. `test-runs/`는 관찰처럼 저널 밖 append-only 기록이다.

## 연결 강도

연결 강도는 하나로 고정하지 않고 코드에 맞춰 오르내린다. 깊이는 언제나 파일과 단위 이름까지다(단위 본문 지문 같은
파일 안의 깊은 추적은 하지 않는다).

| 강도 | 연결 | 쓰는 곳 |
| --- | --- | --- |
| 규칙 범위 | 파일마다 묶지 않고 규칙 Node(L5 코딩 규칙, L3 설계 원칙 등)의 `content.appliesTo` glob으로 범위를 적는다. 연결은 판정(`deviates`, 확인한 `follows`)만 | 여러 파일이 함께 따르는 규칙과 관례 |
| 파일 | 파일 전체 연결(기본) | 파일 하나가 설계 하나를 맡는 서비스·엔티티·화면 |
| 단위 이름 | 파일과 단위 이름(`api`의 `METHOD /path`, `symbol`), 필요하면 `nodePath` | API 계약, 여러 Node의 일부를 함께 짓는 파일 |

강도를 바꾸는 것은 품질 점검의 두 신호가 제안할 뿐 강제하지 않는다. 영역별 기본 강도를 Config에 적는 설정은 없다.

- 올림: `artifact.broad_file`(info). 한 파일이 단위 없이 활성 Node 5개를 넘게 confirmed로 묶이면 단위로 묶으라고 제안한다.
- 내림: `node.broad_binding`(info). 한 Node에 한 관계로 파일 전체 50개(목록 한 쪽)를 넘게 묶였고 그 Node에
  `content.appliesTo`가 없으면, 규칙의 범위로 적거나 파일을 더 좁은 Node에 묶으라고 제안한다. confirmed와 suggested를 함께 센다.
  AI가 처음 단 suggested 연결에서도 일찍 보이게 하기 위해서다.
- 검사와 인계 조건은 그대로다. 연결은 길잡이이고(원칙 1) 이 신호들은 적용이나 인계를 막지 않는다.
- AI 지침(`agents/common.md`의 `artifact-bindings` 구역, `agents/scanner.md`의 `code-artifacts` 구역)이 강도를 고르는 법과 두 신호를 말한다.

## 추정 설계와 이관 중의 진단

standing이 estimate인 Node의 구현 누락·규칙 hit는 advisory로 구분한다. 확정 설계를 따를 때와 같은 구현 의무로 세지 않는다. migration이 켜져 있을 때 레거시 출처만 가진 lag는 slot 이관 전까지 migration 범주에 모으고, 새 구현의 누락은 일반 lag로 검사한다. [스캔·이관 계약](scan-workflow.md)을 따른다.
