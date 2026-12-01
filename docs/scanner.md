# 기존 프로젝트 Scanner

`scan` 명령(`inspan scan inventory <앱 폴더>`)은 이미 코드·설정·문서·테스트가 있는 앱 폴더에서 **사실**을 모아 작업 문서로 남긴다. 설계 복원 자체는
호스트 AI의 Scanner 역할([agents/scanner.md](../agents/scanner.md))이 Proposal로 쓰고, 일반 흐름(compile → prepare → 승인 → apply)을
거친다. 진척은 [대량 입력](bulk-input.md)의 장부가 센다.

## 명령

```sh
inspan scan inventory ./app --out inventory.json                     # 파일 역할과 사실 수집
inspan scan inventory ./app --role 'dist/**=source' --out inventory.json   # 관례가 틀릴 때 역할 덮어쓰기(마지막 일치가 이긴다)
inspan scan inventory ./app --out inventory.json --suggest-out artifacts.proposal.json   # Artifact 등록 초안도 함께
inspan scan inventory ./app --role 'mobile/.maestro/**=test' --out inventory.json   # 숨김 폴더는 규칙이 이름을 적을 때만 포함
inspan scan inventory ./app --role '.claude/**=config' --role '.claude/**/*.md=doc' --role '.claude/**/*.local.*=ignored' --out inventory.json   # AI 하네스 폴더 열기
inspan scan status inventory.json                                    # 역할·언어·사실 종류별 개수, 읽지 못한 파일과 이유
inspan scan index inventory.json --out index.json                    # 대량 입력 호환 구역 색인
inspan scan index inventory.json --include-config --out index.json   # 설정 파일도 reference로 색인
inspan bulk ledger init index.json --project ./app --out ledger.json # 이하 bulk 명령 그대로(batch·split·link·status·where·map·drift·rebase)
inspan bulk batch ledger.json --index index.json --path 'src/cart/**' --brief-out batch-1.json --out ledger-2.json   # 폴더로 고르기
inspan validate-proposal proposal.json --project ./app --inventory inventory.json   # scan: 근거 검사
```

`scan` 명령은 프로젝트를 고르지 않는다(`--project` 없음). 작업 문서는 `.inspan` 밖에 둔다. 출력 파일은 새 파일이어야 한다.
`scan inventory`·`scan index`는 기존 `--out`(·`--suggest-out`)을 스캔 전에 `OUTPUT_WRITE_FAILED`로 거부하고, `--out`을 주면 stdout에는
전체 대신 `counts`·`git` 등 요약과 `contentOmitted`·`omittedKeys`·`contentBytes`·`outputPath`만 낸다. 비어 있지 않은 `warnings`(예: 아무 파일에도
맞지 않은 `--role` 규칙)도 남긴다([출력 규칙](cli.md#출력종료-코드)).

## inventory

`scan_inventory`(`schemas/v0.0.1/scan-inventory.schema.json`). 같은 폴더를 두 번 스캔하면 바이트가 같다(시각·난수 없음).

- `files[]`: `id`(`f_` + SHA-256 앞 16자리, 같은 바이트면 `ignored`·`generated`가 아닌 파일이 먼저, 그다음 경로 순으로 `.2`…; Git이 무시하는
  빌드 사본이 원본 소스의 기본 ID를 가져가지 않는다. 옛 ID로 적힌 근거는 `bulk rebase`의 `previousFileIds`가 경로로 잇는다), `path`, `size`, `sha256`, `role`, `roleBy`, `configKind`, `language`, `scan`.
- `role`: `source | test | config | doc | asset | generated | ignored`. 정하는 순서는 관례(`convention`) → Git(`git`: Git이 무시하는 파일은 `ignored`) → `--role` 규칙(`rule`)이다.
  관례는 이름뿐이다: `dist`·`build`·`out`·`target`·`coverage`·`.next`·`.nuxt`·`htmlcov` 아래와 lock 파일·`*.min.js`·`*.min.css`·`*.map`·`*.pyc`·`*.gen.*`·`*.generated.*`는 `generated`,
  알려진 설정 파일 이름(아래 표)은 `config`, `test(s)`·`__tests__`·`spec(s)`·`e2e`·`cypress` 아래 코드와 `test_*.py`·`*_test.py`·`conftest.py`·`*.test.*`·`*.spec.*`·`*_spec.rb`는 `test`,
  `.md`·`.markdown`·`.rst`·`.txt`·`.adoc`와 `doc(s)`·`documentation` 아래 `.html`은 `doc`, 아는 확장자의 코드는 `source`, 나머지는 `asset`이다.
  빌드 없이 `dist/`를 소스로 쓰는 앱처럼 관례가 틀리면 `--role`로 바로잡는다. `--role X=config`는 이름으로 종류를 알 수 없으면 `configKind: null`이다.
  스캔한 폴더에 모델이 있으면 [생성 문서](view-renderer.md#생성-문서) 경로마다 `<path>=generated` 규칙을 사용자 `--role` 앞에 둔다(`cli.intake.generated_role_rules`.
  숨김 폴더, glob 문자가 든 경로, 없는 파일은 빼고, 사용자 규칙이 이긴다). 그래서 대량 입력이 생성 문서를 다시 입력으로 받지 않는다.
- `rules[]`: 입력한 규칙과 `matched`(규칙이 맞은 인벤토리 파일 수). `/`로 시작하거나 `.`·`..` 조각 또는 빈 조각(끝의 `/`, `//`)이 있는 패턴은 스캔 전에 `INVALID_RULE`이다. 폴더는 `frontend/**`로 적는다.
- `warnings[]`: 사람이 바로 볼 문장들. 순서대로
  - Git이 앱을 가리는 경우: 하위 폴더에 자기 `.git`이 있는 중첩 저장소(바깥 저장소는 그 안을 보지 않아 파일이 모두 `ignored`가 된다)는
    폴더와 파일 수, 그 폴더를 따로 스캔하는 명령을 적는다. 모든 파일이 Git 때문에 `ignored`이면(스캔한 폴더가 그것을 무시하는 바깥
    저장소 안에 있거나 파일이 모두 중첩 저장소에 있음) 원인(저장소 위치와 그 안의 폴더 경로)과 해결(앱 자신의 저장소에서 스캔, 무시
    규칙 제거, `--role` 규칙)을 적는다.
  - 아무 파일에도 맞지 않은 규칙. 규칙이 맞는 건너뛴 경로나, 규칙이 `**`가 아닌 조각으로 이름을 적고 그 아래로 이어지는 건너뛴 폴더가 있으면
    그 경로와 이유를 함께 적는다. 건너뛴 경로만 가리키는 `ignored` 규칙은 경고하지 않는다(이미 빠져 있다).
  - 건너뛴 AI 하네스 숨김 폴더(`.claude`·`.codex`·`.cursor`·`.agents`·`.gemini`·`.windsurf`·`.continue`·`.roo`·`.kiro`·`.junie`·`.clinerules`·`.aider`,
    `scanner.HARNESS_FOLDERS`)마다 여는 규칙 `--role '<폴더>/**=config' --role '<폴더>/**/*.md=doc' --role '<폴더>/**/*.local.*=ignored'`와
    `scan index --include-config`. 그 이름이 폴더가 아닌 파일이면(Cline의 단일 `.clinerules` 파일) 규칙은 `--role '<파일>=config'` 하나다.
    셋을 넘으면 개수 한 줄로 줄이고 목록은 `scan status`의 `harness`에 있다.
- `scan`: 사실을 읽은 결과. `scanned`, `unsupported_language`(Python·JS·TS·Java 외), `too_large`(4 MiB 초과 소스), `binary`, `not_scanned`(제목을 자르지 않는 문서), `unreadable_manifest`, 또는 읽지 않는 역할이면 `null`.
- `skipped[]`: 숨김 항목(`.github`와 알려진 설정 dotfile 제외. `drift`·`implementation-check`·편집 hook도 `scanner.hidden_path`로 숨김을 가른다. `--role` 규칙은 저장되지 않으므로 그쪽에서는 등록 Artifact가 있는 숨김 폴더를 열린 폴더로 본다. 그 폴더의 `.env`·모르는 dotfile은 계속 숨김), 링크, 일반 파일이 아닌 것, 읽을 수 없는 것(`unreadable`: 권한 없음·사라짐), 20 MiB 초과, 이식 불가 경로, 그리고 통째로 건너뛴 제3자 폴더(`node_modules`·`vendor`·`venv`·`__pycache__` 등, `third_party`).
  읽을 수 없는 파일이 있어도 스캔은 실패하지 않는다.
- migration 폴더(`scanner.MIGRATION_FOLDERS`: `migration`·`migrations`·`migrate`·`flyway`·`liquibase`·`alembic/versions`, `in_migration_folder`)는
  스캔에서 빼지 않는다. 설계 지연의 live 코드 corpus만 이 폴더를 뺀다([설계 지연](open-items.md#설계-지연lag)).
- 숨김 항목 포함: `ignored`가 아닌 `--role` 규칙이 점으로 시작하는 조각으로 숨김 폴더·파일의 이름을 적으면(`mobile/.maestro/**=test`, `frontend/.env.example=config`) 그 항목을 포함한다.
  폴더는 점 조각이 폴더 이름에 맞고 규칙이 그 아래로 이어질 때만 열리며, 숨김 폴더 안에서는 규칙이 맞는 파일만 목록에 남고 나머지는 `hidden`으로 건너뛴다.
  `**`·`*`만으로는 열리지 않는다(`**/.*`는 dotfile만 가리키고 폴더를 열지 않는다). `ignored` 규칙은 숨김 항목을 열지 않는다.
  `.inspan`·`.git`과 비밀 파일 `.env`·`.env.*`는 규칙과 상관없이 언제나 제외된다(`.env.example`·`.env.sample`·`.env.template`은 예외).
- `git`: `used`가 참이면 `git ls-files --cached --others --exclude-standard`로 무시 여부를 봤다. Git 저장소가 아니면 `reason`에 코드가 남는다.
- `counts.languages`: `ignored`가 아닌 파일만 언어별로 센다(`ignored`는 `counts.roles.ignored`).
- 상한: `--max-files`(기본 5,000, 최대 20,000)는 인벤토리에 `ignored`가 아닌 역할로 남을 파일 수다. 20 MiB 초과로 건너뛸 파일은 세지 않고,
  `ignored` 파일(Git 무시 또는 `--role GLOB=ignored`)은 목록에 남지만 세지 않는다. 오류 메시지의 숫자도 같은 기준이다.
  `ignored`를 포함한 전체 파일은 20,000개를 넘을 수 없다(넘으면 `TOO_MANY_FILES`, 범위 밖 `--max-files`는 `INVALID_INVENTORY`). 파일당 20 MiB.

### 설정 파일 이름

| `configKind` | 이름 |
| --- | --- |
| `package_manager` | `package.json`, `pyproject.toml`, `setup.py`·`setup.cfg`, `requirements*.txt`, `Pipfile`, `Cargo.toml`, `go.mod`, `pom.xml`, `build.gradle(.kts)`, `libs.versions.toml`, `Gemfile`, `composer.json` |
| `build` | `Makefile`, `vite`·`webpack`·`rollup`·`esbuild`·`babel`·`tsup`·`postcss`·`tailwind`·`next`·`nuxt`·`svelte`·`astro`·`metro`·`remix`·`rspack` `.config.*`, `settings.gradle(.kts)`와 그 밖의 `*.gradle(.kts)`, `gradle.properties`, `gradle-wrapper.properties`, `gradlew(.bat)`, `mvnw(.cmd)`, `maven-wrapper.properties`, `eas.json` |
| `test` | `jest`·`vitest`·`playwright`·`karma`·`cypress` `.config.*`, `tox.ini`, `pytest.ini` |
| `lint` | `eslint.config.*`, `.eslintrc*`, `.prettierrc*`, `.babelrc*`, `.stylelintrc*`, `commitlint`·`prettier`·`stylelint`·`lint-staged` `.config.*`, `.commitlintrc*`, `.lintstagedrc*`, `.pre-commit-config.yaml`, `.flake8`, `.pylintrc`, `ruff.toml` |
| `types` | `tsconfig*.json`, `jsconfig.json` |
| `ci` | `.github/workflows/*.yml`, `.gitlab-ci.yml`, `Jenkinsfile` |
| `container` | `Dockerfile*`, `*.dockerfile`, `(docker-)compose*.yml` |
| `editor` | `.editorconfig` |
| `infra` | Terraform `*.tf`, `*.tfvars`(`.json`), `.terraform.lock.hcl` |
| `app` | 앱이 시작할 때 읽는 설정: `application*`·`bootstrap*` `.yml`·`.yaml`·`.properties`(Spring), `logback*`·`log4j*`, `app.json`·`app.config.*`(Expo) |

목록에 없는 설정은 `--role 'deploy/*.yaml=config'`처럼 지정한다.

### 사실(`facts[]`)

사실마다 `id`(`sf_` + 결정적 16자리), `kind`, `path`, `line`(없으면 `null`)이 있다.

| kind | 출처 | 필드 |
| --- | --- | --- |
| `manifest` | `package.json`, `pyproject.toml`, `requirements*.txt`, Gradle `build.gradle(.kts)`·`settings.gradle(.kts)`(`manifest: gradle`) | `manifest`, `field`(`name`·`version`·`runtime`·`dependency`·`devDependency`·`script`·`plugin`), `value`. 스크립트는 이름만, 명령 값은 적지 않는다. Gradle은 줄 단위로 읽어 `line`이 있다: `plugins {}`의 `id`(와 `version`), `dependencies {}`의 좌표(`test*` 구성은 `devDependency`), `rootProject.name`, 최상위 `version`, Java 버전(`runtime: java 21`). 식은 계산하지 않고 `project(...)`·버전 카탈로그 별칭은 적지 않는다. Maven `pom.xml`은 `config` 사실과 파일 ID로 인용한다 |
| `unit` | Python·JS·TS·Java `source`·`test` 파일(내장 소스 스캔) | `unitKind`(`symbol`: export된 이름, `test`: 테스트 케이스), `name`, `form`. 선택 필드: `default`(JS·TS 기본 export), `describe`(테스트를 감싼 `describe` 제목들), `displayName`(JUnit `@DisplayName`), `package`(Java) |
| `import` | 같은 파일들 | `spec`, `target`(인벤토리 안 파일로 풀리면 그 경로, 패키지이거나 파일을 찾지 못하면 `null`). 파일·대상 쌍마다 하나 |
| `heading` | `.md` 문서 | `level`, `title` |
| `config` | `config` 역할 파일 | `configKind`(`package_manager`·`build`·`test`·`lint`·`types`·`ci`·`container`·`editor`·`infra`·`app`, 모르면 `null`) |

함수 본문·호출 관계·값은 읽지 않는다. 사실은 "무엇이 있다"까지다.

<a id="unit-facts"></a>
`unit`이 읽는 이름(정규식 텍스트 스캔, 파서 아님):

- Python: 최상위 `def`·`class`·대입, `def test_*`.
- JS·TS: `export` 선언·목록, `export type { … }`, CommonJS export, 재-export(`export { A } from`, `export * as ns from`; `form: reexport`),
  `export default <식별자>`(그 정의의 `form`에 `default: true`). `export * from`은 이름 없이 `import` 사실로만 남는다. 익명 기본 export는 이름이 없다.
- JS·TS 테스트: `test("…")`·`it("…")`. 괄호로 감싼 `describe("…")`(`test.describe` 포함) 제목을 ` > `로 이어 `name`을 만든다(예:
  `useDebounce > 초기값 반환`). 400자를 넘으면 바깥 제목부터 뺀다. 문자열·템플릿·주석 안의 `describe(`는 호출이 아니다. 정규식
  리터럴(`/\(/`) 때문에 괄호 짝이 안 맞으면 콜백의 중괄호까지로 본다. 중괄호도 안 맞으면(편집 중 잘린 파일) 파일 끝까지다. 템플릿 리터럴 제목은 보간하지 않은 원문 그대로다. 반복문으로 만든
  테스트 여러 개는 `page loads: ${p.name}` 하나로 접힌다. `test.each`·`describe.each`의 제목은 읽지 않는다.
- Java: `package`, 중괄호 밖 최상위 타입 이름(`class`·`interface`·`enum`·`record`·`@interface`→`annotation`), `@Test`·`@ParameterizedTest`·
  `@RepeatedTest`·`@TestFactory`·`@TestTemplate`가 붙은 메서드 이름(`test`). 중첩 타입·멤버·메서드 본문은 `unit` 사실이 아니다.

<a id="member-units"></a>
선언 단위 확인(drift·code-targets·implementation-check·편집 hook)은 멤버도 읽는다. 인벤토리 사실과 미선언 후보에는 넣지 않는다.

- Java: 최상위·중첩 타입 본문에 바로 선언된 메서드(제네릭·`? super` 경계·애너테이션·`throws` 포함)·생성자·필드(`int x = 1, y = 2;`의
  선언자 모두)·enum 상수·record 구성요소(`@NotNull(groups = {…})` 같은 애너테이션 포함)·중첩 타입.
  메서드 본문 안의 호출·지역 클래스·익명 클래스, 주석·문자열 속 이름은 멤버가 아니다. 중첩은 8단계까지 읽는다.
- JS·TS: 최상위 `class`의 멤버(메서드·필드·접근자·`constructor`)와 최상위 `const`·`let`·`var`에 대입한 객체 리터럴의 키
  (`export const workOrderApi = { list: …, get(id) {…} }` → `workOrderApi.list`). 중첩 객체의 키, 함수 안 객체, 생성자 매개변수 속성은 아니다.
  데코레이터·수식어는 멤버와 같은 줄 또는 앞 줄에 두면 된다. `=`·`=>`·`,`·`.` 같은 연산자로 끝난 줄의 다음 줄(`logger =⏎ createLogger()`)은
  앞 멤버의 이어짐이라 멤버가 아니다. 모든 읽기는 파일 크기에 선형이다.
- Python: 최상위 `class` 본문에 바로 선언된 메서드(`async def` 포함)·클래스 속성(`x = …`, `x: T = …`, `x: T`)·중첩 클래스.
  docstring·문자열·주석 속 `def`, 메서드 본문, 괄호 안이나 `\` 다음 줄(여러 줄 호출 인자), 중첩 클래스의 본문은 아니다.
- 이름은 `Owner.member`다. 중첩 타입은 `Outer.Inner.member`나 `Inner.member`, Java는 앞에 `package.`를 붙여도 된다. 최상위 소유자에 바로
  선언된 메서드·생성자·필드·키는 이름만(`generateTrackingExcel`) 적어도 찾는다. 단 Python 멤버는 늘 `Owner.member`다(최상위
  함수 `save`를 지우면 `Repo.save`가 있어도 `save`는 찾지 못한다). 중첩 타입 자체는 `Outer.Inner`처럼 소유자를 붙인다.
  `test` 단위는 멤버로 찾지 않는다.
- 비공개 이름도 확인한다(후보는 아니다): JS·TS의 export하지 않은 최상위 `function`·`class`·`const`·`let`·`var`(줄 맨 앞), Python `_name`,
  Java `private` 멤버.

<a id="text-units"></a>
코드가 아닌 파일의 `symbol` 단위(`text_scan`). 새 단위 종류 없이 `symbol`의 이름 규칙이다. 선언 단위 확인에만 쓰고
인벤토리 사실(`unit`)·미선언 후보·`related` import에는 넣지 않는다. 주석·문자열을 지운 뒤 읽고, 모든 읽기는 파일 크기에 선형이다.
이 파일들의 `test` 단위는 테스트를 읽지 않으므로 `not_checked`다(`missing` 아님).

| 파일 | 이름 | 예 |
|---|---|---|
| SQL(`.sql`) | `CREATE [OR REPLACE] [UNIQUE…] TABLE·VIEW·INDEX·FUNCTION·PROCEDURE·TRIGGER·SEQUENCE·TYPE·SCHEMA·DATABASE [IF NOT EXISTS]`의 객체 이름. 따옴표(`` ` `` `"` `[]`)를 떼고 대소문자 무시. `schema.name`과 `name` 모두. `locator`가 문장 머리(``CREATE TABLE `inventory` ``)면 그 객체 이름. MySQL `DELIMITER` 줄이 있으면 `$$`를 따옴표로 읽지 않고, mysqldump 버전 주석 `/*!50001 … */` 안은 코드로 읽는다. `a$b$c`·`END$$`처럼 이름에 붙은 `$`는 달러 따옴표가 아니다 | `inventory`, `shop.inventory` |
| CSS(`.css` `.scss` `.less`) | 사용자 정의 속성 선언·`@property`, 선택자의 클래스·id, SCSS `%placeholder`·`$var`·`@mixin`·`@function`, Less `@var`, `@keyframes` 이름. SCSS·Less만 `//` 주석. `#{…}` 보간으로 잘린 이름과 BEM `&__elem`은 아니다 | `--color-primary`, `.btn-primary`, `#app`, `$primary` |
| 설정(`.json` `.jsonc` `.json5` `.yaml` `.yml` `.toml` `.properties`, `.env.example`·`.env.sample`·`.env.template`·`.env.dist`) | 점으로 이은 키 경로와 그 앞부분. 배열(YAML 시퀀스, TOML `[[table]]`) 안과 32단계보다 깊은 키는 읽지 않는다. `.properties`·`.env`의 평평한 키는 점에서 나눠 앞부분도 찾는다 | `build.production.channel`, `spring.datasource.url` |
| 셸(`.sh` `.bash` `.zsh` `.ksh`) | 함수 이름(`f() {`, `function f`), export 변수(`export A=… B`, `declare -x`). heredoc 본문·문자열(`$'…'` 포함)·주석은 아니다. `$NAME`·`f()`로 적어도 찾는다 | `cleanup`, `AWS_PROFILE` |

값은 결과에 넣지 않는다. 실제 `.env`·`.env.local` 같은 파일은 지원하지 않는 확장자로 남아 읽지 않는다. 한계: 파서가 아니다. YAML 흐름
컬렉션(`{a: 1}`)과 여러 줄 평문 값, 셸 산술 `$((a << b))` 뒤의 텍스트(heredoc으로 읽힘), SQL 테이블 열은 읽지 않거나 잘못 읽을 수 있다.

<a id="import-resolution"></a>
`import`의 `target` 해석:

- JS·TS: 상대 경로(`./`·`../`)와, 가장 가까운 상위 `tsconfig.json`·`jsconfig.json`의 `compilerOptions.paths`·`baseUrl`. 그 설정의 상대 경로
  `extends` 사슬과 `references`가 가리키는 설정(예: Vite의 `tsconfig.app.json`)도 읽는다. 패키지 `extends`(`@tsconfig/…`)와
  번들러 설정(`vite.config`의 `alias` 등)은 읽지 않는다. 확장자·`index.*`·`.js`→`.ts` 탐색은 상대 경로와 같다. 설정 파일은
  인벤토리 목록과 별개로 디스크에서 읽는다(`.json`만, 앱 루트 안, 1 MB 이하). 그래서 걷기에서 빠지는 `.config/`·`node_modules/`
  아래 설정을 `extends`해도 `code-targets`의 `related`와 같은 결과가 나온다.
- Python: 상대 import와 루트·`src/`·같은 폴더의 1차 모듈.
- Java: `a.b.C`를 `<소스 루트>/a/b/C.java`로 푼다. 소스 루트는 가져오는 파일의 `src/main/java`·`src/test/java`(서로 형제)와, `package` 선언이
  폴더와 맞는 Java 파일에서 얻은 루트다. 정적 import는 클래스 파일로, 패키지 와일드카드(`a.b.*`)는 파일 하나가 아니라 `null`이다.

## index와 장부

`scan index`는 `source`·`test`·`doc` 파일과 패키지 매니페스트를 대량 입력의 `section_index`로 낸다. Markdown은 제목 단위, 그 밖의 텍스트는
파일 하나가 구역 하나다. 이들은 `design` 분류다. `--include-config`를 주면 나머지 `config` 파일(규칙으로 `config`가 된 파일 포함)도 `reference`로 넣는다.
묶음 지시서의 본문은 파일 원문이므로 `application-prod.yml`처럼 비밀이 든 설정은 먼저 `--role GLOB=ignored`로 뺀다.
묶을 수 없는 파일은 `unindexed`에 이유와 함께 남는다: 이진 파일(`binary`), 4 MiB 초과 소스(`scan: too_large`)와 한 구역이 묶음 상한(200,000자)을 넘는 파일(`too_large`).
색인은 `origin: scan_inventory`이고, 구역마다 그 안에 있는
인벤토리 사실 ID를 `factIds`로 담는다(줄 범위에 든 사실, 줄이 없는 사실은 파일의 첫 구역; 값은 옮기지 않는다). 인벤토리 폴더가 없으면
`FOLDER_MISSING`, 파일이 없으면 `SOURCE_MISSING`이다. 색인할 파일이 장부 상한 2,000개를 넘으면 `TOO_MANY_FILES`다(`--role GLOB=ignored`로 폴더를 빼고 다시 스캔한다).

그 뒤 `bulk ledger init` → `bulk batch` → `bulk link` → `bulk status`가 그대로 동작한다. 코드 파일은 파일 하나가 구역 하나라 묶음은
`bulk batch --path '<폴더>/**'`로 고르고, 한도(기본 40,000자)를 넘으면 `bulk split`이 폴더 단위 후보를 낸다. 묶음 지시서의 본문은 파일
원문이고 표식 줄은 `(whole file)`이며, 구역마다 `fileId`·`factIds`와 Scanner 역할 안내(`inspan agent show scanner --brief`)가 붙는다.
`bulk batch --inventory inventory.json`이면 사실마다 `facts`(`{id, kind, label, line}`, 예: `function addItem`)가 붙어
`inventory.json`을 뒤지지 않고 인용할 사실을 고른다. 바이트가 같은 사본 파일(파일 ID `.2`)은 `bulk sections`·장부 `status`의
`duplicateFiles`·지시서 `copyOf`로 원본을 밝힌다.
`scan status`는 `notScannedSummary`(이유·역할·언어별 개수)와 `warnings`를 함께 낸다. `harness`는 색인에서 빠지는 하네스·CI 설정이다:
건너뛴 하네스 숨김 폴더·파일(`{path, reason: hidden, include}`: 다시 스캔할 때 줄 `--role` 규칙, 파일이면 `'<파일>=config'` 하나.
`root`를 읽을 수 없으면 폴더로 본다)와 `config`(`ci`) 파일(`.github/workflows`,
`{path, reason: config_not_indexed, files, include}`: `scan index --include-config`). 인벤토리가 아닌 문서(예: 색인)를 주면 `expected a scan_inventory (inspan scan inventory --out), got …` 한 줄로 거부하고,
스키마 오류는 앞의 5개만 보인다.

Proposal 연산의 `scan:f_…`·`scan:sf_…` 근거는 `bulk where`·`bulk map`과 GUI 출처 탭에서 그 구역의 정확한 출처로 센다(파일 ID는 그 파일의
구역, 사실 ID는 `factIds`로 그 사실이 든 구역). 자기 본문 없이 하위 제목만 있는 제목 구역은 세는 구역이 아니므로, 그 구역이나 그 제목
줄의 사실을 인용하면 하위의 세는 구역을 가리킨다(`--group`과 같다). 파일 ID는 파일 내용의 해시라 파일을 고치면 바뀌지만, `bulk rebase`가
새 색인이 같은 경로로 주지 않는 옛 파일·사실 ID(`scan:f_`·`scan:sf_`)와 경로를 장부의 `previousFileIds`에 남겨 이미 적용된 근거도 같은
경로의 파일을 가리킨다(사실 ID는 그 파일의 세는 구역 전체, 파일 이름을 바꾸면 끊긴다). 내용이 같은 사본에 옛 ID가 넘어가도 옛 경로를
지키고 stderr `REUSED_FILE_IDS`로 알린다.

원문이 바뀌면 장부 `status`가 `sources_changed`로 알리고 `batch`·`section`은 `SOURCE_CHANGED`로 거부한다. `bulk drift`로 바뀐 구역과
Node를 보고, `scan inventory` → `scan index`로 새 색인을 만들어 `bulk rebase`한다. `rebase`는 내용이 바뀐 묶음 구역을 `changedSections`와
stderr `SECTIONS_CHANGED`로 알린다. 앱 폴더를 옮겼으면 `--root <새 폴더>`로 같은 색인을 읽거나, 새 폴더에서 다시 스캔해
`bulk rebase --project <새 앱>`으로 장부를 옮긴다([폴더를 옮겼을 때](bulk-input.md#폴더를-옮겼을-때)). scan 색인의 `root`가
`--project` 앱 폴더와 다르면 `bulk ledger init`은 장부를 쓰되 stderr에 `PROJECT_ROOT_DIFFERS`를 내고, 장부 `status`도
`project_root_differs` 경고를 단다(설계 문서용 bulk 색인은 어느 폴더든 되므로 검사하지 않는다).

## Proposal의 근거 검사

`validate-proposal --inventory`는 일반 검사에 더해 다음을 본다.

- `sourceRefs`의 `scan:<id>`(뒤에 공백과 설명을 붙일 수 있다)는 인벤토리의 파일 또는 사실 ID여야 한다. 아니면 오류.
- `basis: source_explicit`인 Node·Edge 연산은 `scan:` 근거가 하나 이상 있어야 한다. 아니면 오류.
  scan 색인 지시서의 구역 ID(`sec_…`)도 그 파일의 근거로 센다(`scan:f_<파일>`과 같다). 코드 파일은 파일 하나가 구역 하나라
  구역 ID를 경로에서 계산해 늘 받아들이고, Markdown 구역은 `--index <scan 색인>`을 함께 줘야 한다. 그 인벤토리로 만든 scan 색인이 아니면
  `INDEX_MISMATCH`다. `--inventory` 없는 `--index`는 근거로 세지 않고 원문 복사 경고에만 쓴다([대량 입력](bulk-input.md)). 어느 파일에도 닿지 않는 구역 ID는 근거로 세지도, 오류로 막지도 않는다.
- `basis: source_explicit`인 `create_artifact`는 `artifact.path`가 인벤토리의 파일이어야 한다. Artifact 연산도 `sourceRefs`를
  가질 수 있고(선택, 위 `scan:` 검사 적용) 인용하면 `bulk where`/`map`에서 그 Artifact에 묶인 Node가 그 구역의 exact가 된다.
- `basis: inferred`인 연산이 근거를 하나도 대지 않았는데 Proposal에 `assumptions`가 없으면 경고.
- 인벤토리의 `root`가 `--project` 앱 폴더와 다르면 경고(위 두 검사는 그 앱의 인벤토리일 때만 뜻이 있다). 옮긴 프로젝트는 절대 경로가
  달라도 인벤토리가 맞을 수 있어 오류로 막지 않는다. 다른 앱이면 그 앱에서 다시 스캔한다.

Scanner가 쓴 Proposal의 Edge `origin`도 다른 Proposal처럼 basis에서 나온다(`source_explicit` → `import`, `inferred` → `ai`).
스키마에 예약된 `origin: scanner`는 쓰지 않는다. 사실 근거는 `sourceRefs`의 `scan:` 인용이 이미 말한다.

`--suggest-out`의 초안은 `source`·`test` 파일마다 binding 없는 `create_artifact`를 `source_explicit`로 둔다.
근거는 `scan:inventory` 하나이고 인벤토리 폴더의 절대 경로는 넣지 않는다.
어느 Node를 구현·검증하는지는 파일을 읽은 Scanner 역할이 적는다. 스캔한 폴더에 `.inspan`이 있으면 이미 등록된 Artifact 경로(NFC·대소문자 무시)는 뺀다.
`proposalId`(`prop_scan_<16자리>`)는 인벤토리(절대 경로 `root` 제외)와 등록 경로에서 정해진다. 같은 파일이면 어느 체크아웃에서든 같은 초안이고, 코드가 늘어난 뒤 다시 스캔한 초안은 이전 초안과 ID가 겹치지 않는다.
새로 등록할 파일이 없으면 `NOTHING_TO_SUGGEST`(종료 코드 2)이고 `--out` 인벤토리는 쓰인다.
한 경로의 등록은 적용 전 Proposal 하나에만 둔다: 등록 초안을 먼저 따로 적용하고 묶음 Proposal은 `update_artifact`로 binding을 단다
(`inspan artifacts --path`가 artifactId와 revision을 준다), 또는 그 파일을 묶는 묶음 Proposal로 `op_scan_NNN`을 옮기고 초안에서 지운다.
한쪽이 이미 적용됐는데 다른 쪽이 같은 경로를 `create_artifact`하면 compile·`validate-proposal`이
`duplicate artifact path: … (also registered as a_…); to bind this file, update_artifact a_… (expectedRevision N) instead of registering it again`로 거부한다.

## 범위 밖

API 라우트·컴포넌트 추출, 함수 본문 분석, Python·JS·TS·Java 외 언어의 `unit` 사실(선언 단위 확인은 [SQL·CSS·설정·셸](#text-units)도 읽는다), 코드 실행, 두 번째 스캔의 차이 보고(모델이 생긴 뒤의 변화는 `inspan drift`).

## 골격을 먼저 합의하고 채우기

`scan outline INVENTORY --depth N --max-chars N --out FILE`은 경로·사실의 제한된 개요를 만든다. host AI는 L0/L1 `x-skeleton`의 영역·용어·plan을 먼저 제안하고, 내용 batch는 `skeleton:<slot>`과 `scan:` 파일 근거로 그 자리를 채운다. `scan_refs`는 오래되거나 근거 없는 명시적 출처를 진단한다. 추정은 `x-inferred` 질문으로 남기며 [답·draft 정리·scan 게이트](scan-workflow.md)로 작업을 닫는다.
