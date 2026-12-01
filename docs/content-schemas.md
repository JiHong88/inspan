# Content 작성 규칙(Schema) — 선택과 실행 계약

Core는 내장 작성 규칙과 그 선택·검증·이력·복구 연결을 제공한다.
기존 모델을 자동 변경하지 않는다.

## 범위

프로젝트가 `(layer, type)`별로 Node content의 필수 필드와 자료형을 선택한다.
예를 들어 L2 requirement에는 설명과 인수 조건 목록을 요구하면서, L0 vision은 자유롭게
작성할 수 있다. 형식 검사와 설계 의미·실제 구현 검증은 구분한다.

ID와 버전으로 지정한 내장 스키마를 레이어·타입에 연결하고, 설정 변경·승인·이력·복구·검증을 Config
트랜잭션으로 처리한다. 프로젝트 고유의 JSON Schema 파일 등록은 지원하지 않는다. Config의 파일 경로나 Config에 넣은 스키마 원문으로 대신하지 않는다.

## 설정 계약

Config의 선택 항목 `validation`을 사용한다. 아래는 `update_config`의 `/validation` 값으로
넣을 설정 예다. 실제 설정 revision을 조회한 뒤 기존 compile → prepare → 필요한 승인 → apply로 변경한다.

```json
{
  "validation": {
    "unmappedContent": "warn",
    "contentSchemas": [
      {
        "layer": "L2",
        "type": "requirement",
        "schemaId": "core.acceptance-criteria",
        "version": "0.0.1"
      },
      {
        "layer": "L6",
        "type": "feature_specification",
        "schemaId": "core.acceptance-criteria",
        "version": "0.0.1"
      }
    ]
  }
}
```

- 선택 순서: 정확한 `(layer, type)` 설정 → 기존 기본 연결 → 미등록 처리.
- `validation` 생략과 빈 연결 목록은 현재 기본 연결을 유지한다. L1/domain_rule을 자동으로
  해제하거나 새 스키마를 모든 프로젝트에 강제하지 않는다. `inspan init`이 새 프로젝트에 쓰는 연결은
  [새 프로젝트의 연결](#새-프로젝트의-연결)을 따른다.
- `unmappedContent`는 기본 `warn`: 공통 Node 형식·그래프를 검사하고 content는 미검증으로
  표시한다. 선택한 `error`는 실제 존재하는 미등록 타입을 거부하며 없는 레이어 생성을 요구하지 않는다.
- 지정한 schemaId/version이 없거나 동일 `(layer, type)` 설정이 중복되면 오류다. 오타를
  미등록 경고로 낮추거나 다른 스키마로 대체하지 않는다.
- Node의 id/layer/type/Edge 방향·참조 무결성 등 공통 계약은 설정으로 해제할 수 없다.
- 와일드카드·레이어 상속·Node별 예외는 없다. 정확한 연결만 사용해 정책 우선순위를 단순하게 유지한다.

내장 카탈로그:

| 스키마 ID | 검사 내용 | 추가 필드 |
| --- | --- | --- |
| `core.state-machine` 0.0.1 | domain_rule 형식과 전이의 상태 참조 유효성 | 최상위 `x-*` 주석 키만 허용(값 형식 자유). 그 밖의 키는 거부 |
| `core.description` 0.0.1 | content 객체의 비어 있지 않은 description | 허용 |
| `core.acceptance-criteria` 0.0.1 | description과 비어 있지 않은 문자열 배열 acceptanceCriteria | 허용 |
| `core.business-rule` 0.0.1 | 상태 없는 업무 규칙·계산: description, parameters·conditions·formula·examples·exceptions·appliesTo·checks 형식과 매개변수 이름 중복 | 최상위 `x-*` 주석 키만 허용 |
| `core.permission-matrix` 0.0.1 | 역할·동작·자원 목록과 부여(grants)·appliesTo·checks 형식, 부여가 선언된 값만 가리키는지 | 최상위 `x-*` 주석 키만 허용 |
| `core.policy` 0.0.1 | description, statements·exceptions·appliesTo·checks 형식과 문장 ID 중복 | 최상위 `x-*` 주석 키만 허용 |

기본 연결은 `L1/domain_rule` → `core.state-machine@0.0.1` 하나다. 필드 형식은 [규칙형 스키마](#규칙형-스키마)를 본다.

**주석 키.** `core.state-machine`·`core.business-rule`·`core.permission-matrix`·`core.policy`는 정해진 키 밖에서 최상위 `x-*` 키만 받는다.
`/content/x-` 로 시작하는 최상위 키는 설계가 아닌 메모이고, 이 키만 바꾼 편집은 영향을 전파하지 않는다
([주석 키](proposal-compiler.md#json-patch-지원-범위)). 코드 관찰도 여기에 둔다. 상태 이름은 소문자 식별자로 쓰고 코드의 enum 철자는
`x-codeValues`(예: `{"in_progress": "IN_PROGRESS"}`)에, 대부분 원문에 있지만 전이 하나만 해석인 경우 그 해석은 Proposal `assumptions`와
구조화 `x-inferred` 질문의 `guess`·`question`에 둔다(전이마다 `basis` 필드는 없다).

예약 주석 키 `x-conflicts`는 [충돌 기록](#충돌-기록-x-conflicts), `x-important`는 [중요 값](#중요-값-x-important),
`x-notInCode`는 [코드에 없는 용어](#코드에-없는-용어-x-notincode)다.

현재 내장 스키마·추가 검사·검증기의 버전은 `0.0.1`이며 패키지 버전과 독립이다. 계약 근거에는 스키마 ID/version,
정의 해시(`schemaHash`), 추가 검사 ID/version(`checks`), 검증기 버전(`validatorVersion`)을 함께 기록한다.
같은 스키마 버전이라도 정의 해시가 달라지면 관련 준비 요청은 다시 준비해야 하고 영향 검토는 stale이 된다.
추가 검사나 검증기 버전이 바뀌어도 같은 기준으로 계약을 비교한다. 검사 코드 자체의 소스 해시는 기록하지 않으므로,
기록된 계약 값이 그대로인 구현 변경은 이 비교만으로 구별하지 못한다.
JSON Schema 밖의 추가 검사(`state-transition-references`, `unique-parameter-names`, `grant-references`, `unique-statement-ids`)는
`(layer, type)`에 하드코딩하지 않고 해당 내장 스키마의 검사 ID/version에 연결한다. 다른 레이어에도 같은 구조를 재사용할 수 있다.
추가 검사는 JSON Schema를 통과한 content에만 돈다.
선택적으로 기존 기본 연결을 교체하면 검증 계약 변경으로 승인·기록한다.

기존 jsonschema 의존성을 재사용한다. 번들 스키마 자체의 유효성은 테스트(`test_content_validation`)가 `check_schema`로 검사하고, 데이터 검사는
Draft 2020-12 validator를 사용하며 임의 검증 언어를 만들지 않는다.
[공식 validator 계약](https://python-jsonschema.readthedocs.io/en/stable/validate/)을 따른다.
새 스키마의 필수 필드는 `required`로 지정하고 확장 필드는 허용한다.
[JSON Schema 객체 규칙](https://json-schema.org/understanding-json-schema/reference/object)을 따른다.

## 규칙형 스키마

상태가 없는 업무 규칙을 위한 내장 스키마다. 상태와 전이는 `core.state-machine`(domain_rule)이 맡는다.
모든 문자열 필드는 공백만인 값을 거부하고, 목록 원소 객체는 아래 필드 밖의 키를 거부한다.
`appliesTo`는 `inspan rules`가 읽는 [규칙 범위](cli.md#모델-조회)와 같은 모양이다: 1–100개, 중복 없는, 공백 없는 상대 경로 glob 목록.
glob 문법은 Proposal이 그 값을 쓸 때 validate-proposal과 compile이 모든 Node에 같은 규칙으로 검사하고 `/content/appliesTo/<i>`
경로와 `(rule scope)`로 오류를 낸다. 이 스키마들이 연결된 Node의 목록 모양(개수·중복·공백) 오류는 스키마 오류로만 나온다.
`checks`는 [규칙 검사](code-linking.md#규칙-검사contentchecks)다: 1–50개의 `{id, pattern, message, flags?, unless?, ignore?, appliesTo?,
exclude?, severity?}`(밖의 키 거부, `pattern`·`unless`는 한 줄 500자 이하, `message`는 300자 이하, `flags`는 `i`, `ignore`는 `["comments"]`,
`severity`는 `warning`·`error`). 정규식 컴파일, 중첩된 무한 반복 거부, `id` 중복, glob 문법, 범위(규칙이나 check의 `appliesTo`)는 스키마가
말할 수 없어 compile·validate-proposal이 `/content/checks/<i>/…` 경로와 `(rule check)`로 검사한다. 스키마가 없는 Node(`coding_rule` 등)도
같은 관례로 `checks`를 쓰고 그때는 모양까지 같은 검사가 한다.

**`core.business-rule`** (business_rule·calculation)

| 필드 | 형식 |
| --- | --- |
| `description` | 필수 문자열 |
| `parameters` | `{name, value, unit?, type?, description?}` 목록. `name`은 영문자로 시작하는 `A-Za-z0-9_` 이름이며 Node 안에서 유일하다(`unique-parameter-names`). `value`는 필수인 JSON 값 |
| `conditions` | 규칙이 적용되는 조건 문장 목록 |
| `formula` | 계산식 문자열. Core는 평가하지 않는다 |
| `examples` | `{given, expect, note?}` 목록. `given`은 입력 이름 → 값 객체, `expect`는 결과(JSON 값) |
| `exceptions` | 예외 문장 목록 |
| `appliesTo` | 규칙 범위 |
| `checks` | 규칙 검사(선택) |

`parameters[].type`은 `number`·`integer`·`string`·`boolean`·`money`·`percent`·`duration`·`date`·`enum` 중 하나다.
값 형식이 정해진 것만 `value`를 검사한다: `number`·`percent`는 숫자(`percent`는 퍼센트 값, 10은 10%), `integer`는 정수,
`boolean`·`string`은 그 자료형, `date`는 `YYYY-MM-DD` 날짜 문자열. `money`·`duration`·`enum`은 표현이 프로젝트마다 달라
(금액과 `unit` 통화, 기간과 `unit` 또는 ISO 8601 문자열, 선택지 중 하나) `value`를 검사하지 않는다. `type`이 없어도 검사하지 않는다.
`enum`의 `value`는 선택지 목록이 아니라 적용 중인 값 하나이고, 고를 수 있는 값들은 `description`에 적는다.
`examples[].given`의 키는 매개변수 이름과 대조하지 않는다. 예시 입력(주문 금액 등)은 매개변수가 아니며 둘을 가르는 표기가 없다.

**`core.permission-matrix`** (permission)

| 필드 | 형식 |
| --- | --- |
| `description` | 선택 문자열 |
| `roles`·`actions`·`resources` | 필수. 비어 있지 않고 중복 없는 이름 목록 |
| `grants` | 필수 `{role, action, resource, effect, condition?}` 목록(같은 부여 중복 불가). `effect`는 `allow` 또는 `deny` |
| `appliesTo` | 규칙 범위 |
| `checks` | 규칙 검사(선택) |

부여의 role·action·resource는 선언한 목록의 값과 정확히 같아야 한다(`grant-references`). 와일드카드·역할 상속은 없다.
부여가 없는 조합의 의미(기본 거부 등)와 allow·deny가 겹칠 때의 우선순위는 `description`에 적는다. Core는 판정하지 않는다.

**`core.policy`** (policy)

| 필드 | 형식 |
| --- | --- |
| `description` | 필수 문자열 |
| `statements` | `{id?, text, rationale?}` 목록. `id`는 영문자·숫자로 시작하는 `A-Za-z0-9_.-` 토큰이며 있으면 Node 안에서 유일하다(`unique-statement-ids`) |
| `exceptions` | 예외 문장 목록 |
| `appliesTo` | 규칙 범위 |
| `checks` | 규칙 검사(선택) |

오류는 다른 스키마처럼 Node(또는 Proposal의 opId와 임시 ID), content 경로, 스키마와 규칙을 함께 낸다.
추가 검사 오류(`op_tax`)는 그 Node가 스키마를 통과한 뒤에만 나온다. glob 문법 오류는 스키마 오류와 함께 나온다(`op_fee`).

```text
op_fee: tmp:fee:content:/content/appliesTo/0 (rule scope): 'src/[a-z]/**': a character class such as [a-z] is not supported; [ ] are literal path characters
op_fee: tmp:fee:content:/content/parameters/1/value (core.business-rule@0.0.1, type): '10%' is not of type 'number'
op_tax: tmp:tax:content:/content/parameters/2/name (core.business-rule@0.0.1): parameter name 'rate' repeats /content/parameters/0/name
n_REPLACE_WITH_ACTUAL_ID:content:/content/grants/1/role (core.permission-matrix@0.0.1): grant references undeclared role 'editor'
```

## 충돌 기록 (`x-conflicts`)

출처(문서·코드·사람)끼리 Node 내용에 대해 서로 다르게 말하고 아무도 결정하지 않았을 때, 기준(anchor) Node가 모순 하나당 항목 하나를
`content.x-conflicts`에 둔다. `x-` 키이므로 닫힌 내장 스키마도 받고, 이 키만 바꾼 편집은 영향을 전파하지 않으며(`annotation_only`),
원문 대조(verbatim)도 이 키를 건너뛴다. 연결된 스키마가 없는 Node에도 같은 규칙이 적용된다.

```json
"x-conflicts": [{"id": "cf_available_stock", "status": "open", "topic": "available stock formula",
  "path": "/content/formula",
  "readings": [{"text": "on hand - reserved + inbound", "sources": ["art:src/stock/StockService.java"], "inContent": true},
               {"text": "on hand - reserved", "sources": ["sec_0123456789abcdef", "docs/stock.md"]}],
  "nodeIds": ["n_other_node"]}]
```

| 필드 | 규칙 |
| --- | --- |
| `id` | `cf_` + 1–64자 `[A-Za-z0-9_-]`, Node 안에서 유일 |
| `status` | `open` 또는 `resolved` |
| `topic` | 1–200자, 공백만 불가 |
| `path` | 선택. `/content/` 아래 경로(`/content/x-*` 불가). `open`이면 그 Node에서 해석돼야 한다 |
| `readings` | 2–10개 `{text 1–2000자, sources 1–20개(각 1–500자), inContent?}`. `inContent`는 지금 content가 담은 해석이며 최대 하나. 출처 `q_<id>`(또는 `ledger:q_<id>`)는 같은 결정을 묻는 대량 입력 장부 질문이다: open-items가 둘을 한 항목으로 보인다([남은 일](open-items.md#충돌-기록conflicts)) |
| `nodeIds` | 선택. 같은 모순에 걸린 다른 살아 있는 Node의 `n_` ID(자기 자신 불가, 1–20개, 중복 불가) |
| `resolution` | `{text, sources, reading?, decidedBy?}`. `resolved`면 필수, `open`이면 금지. `decidedBy`(≤200자)는 결정한 이름이며 `ai:<이름>`이면 같은 Proposal의 `aiDecisions` 항목이 필요하다. AI 결정 모드에서는 Proposal이 해결하는 모든 항목에 `ai:` `decidedBy`와 `aiDecisions` 항목이 필요하다([AI 결정 모드](operation-approval.md#ai-결정-모드)). `reading`은 고른 `readings` 인덱스. `text`·`sources`가 open-items `resolve` 틀의 자리 표시(`<the decision>` 등) 그대로면 오류 |

Node당 최대 50개다. 검사 시점:

- **쓰기**: Proposal이 이 키를 새로 쓰거나 바꿀 때만 compile과 validate-proposal이 오류를 낸다
  (`n_a:content:/content/x-conflicts/0/readings (conflict record): …`). 그대로 둔 저장값은 다른 편집을 막지 않는다.
- **저장값**: `inspan validate`는 모양 오류, 사라진 `nodeIds`, 해석되지 않는 `open` 경로를 경고로만 보인다.
  읽기 쪽은 깨진 항목을 버리지 않고 `malformed`로 표시한다.
- **경고**: `CONFLICT_LIKE_KEY`(충돌 메모처럼 보이는 다른 `x-*` 키, 예: `x-otherReading`), `OPEN_CONFLICT_REMOVED`
  (열린 항목을 `resolved`로 닫지 않고 지운 update: 항목 하나, 키 전체, ID 바꾸기), `DISPUTED_PATH_EDITED`
  (열린 항목이 다투는 경로를 바꾸면서 그 항목은 그대로 두거나 지운 update). 승인을 막지 않는다.
- **위험 분류**: `x-*` 키만 바꾼 편집(깨진 항목을 기록으로 다시 쓰기, `x-staleDocs` 같은 메모 삭제 포함)은
  `destructive_change`가 아니다. 열린 항목을 해결하지 않고 숨기는 편집(항목·키 삭제, ID 변경, `open`인 채 `path`를 바꾸거나
  기존 해석을 지우거나 고침)만 `destructive_change`다([Apply 엔진](apply-engine.md)). 사람의 결정이 사라지지 않게 하려는 것이다.
- **구현 의무**: `x-*` 키만 바꾼 ChangeSet은 코드를 요구하지 않는다. [implementation-check](implementation-workflow.md)는
  그 Node를 `annotationOnly`에만 적고, open-items `implementation`은 세지 않는다. 같은 ChangeSet의 설계 변경이 그 Node에
  닿으면 바뀐 Node로 검사한다.

`open` 항목은 사람이 결정한다. `inContent` 해석을 결정된 것으로 읽거나 코드·문서를 한쪽에 맞추지 않는다.
요청 자체가 그 값을 통일해 달라고 하면 host AI는 근거가 가장 강한 해석을 content에 쓰고 `inContent`를 옮기되 항목은 `open`으로 둔다
(`inContent`만 옮긴 편집은 `DISPUTED_PATH_EDITED`도 `destructive_change`도 아니다). 근거는 각 해석이 인용한 출처와 직접 확인한
코드·문서로 센다. `inContent`, 스캐너·모델의 선택, 그 선택을 적은 메모, 날짜만으로는 근거가 아니고, 만든 것을 보고하는 변경·상태 기록은
그 코드와 한 번만 센다. 항목 없이 `x-note` 같은 자유 메모만 있어도 같다. 선택은 사람에게 확인 질문으로 남는다
([agents/common.md](../agents/common.md) `conflicts-open`). 출처는 자유 글이다. 무엇이 없다는 해석은 찾아본 곳을
`repository tree: <path> absent`(예: `repository tree: .husky/ absent`) 꼴로 적는다.
결정은 `resolution`(결정 내용과 결정한 곳)을 채우고 `status: resolved`로 바꾸는 Proposal로 기록한다. decider가 `ai`이면 AI가 이유·근거와 함께 결정한다. 열린 항목은
[미결 항목](open-items.md) `conflicts`, `inspan get`/`search`/`list`의 stderr 알림, [품질 규칙](design-quality.md) `node.open_conflict`,
GUI의 disputed 표시로 드러난다. `inspan content-schemas --node ID`와 `--type`은 `reservedAnnotations.x-conflicts`에 항목 스키마와 예를 담는다.

## 중요 값 (`x-important`)

사람(또는 출처가 제 말로)이 "앞으로도 이 결정을 유지한다", "중요하다", "이 앱의 원칙이다"라고 한 설계 값은 그 값을 가진 Node의 예약 주석 키
`content.x-important`에 남긴다. 항목 하나가 값 하나다([important.py](../src/inspan/core/important.py)). 이번 변경의 제약("기존 데이터는 그대로
열린다", "저장 형식은 그대로 version 1이고 필드만 더한다", "기존 필드는 그대로 둔다")은 중요 값이 아니다: 그 변경의 테스트가 지키고, 표시하면
뒤의 모든 형식·기본값·공식 변경이 사람을 기다린다.

```json
{"path": "/content/parameters/0/value", "value": 15, "why": "회원 할인 15%는 이 가게의 원칙이다",
 "sourceRefs": ["docs/pricing.md"]}
```

- `path`: Node 루트에서 설계 값까지의 JSON Pointer. `/summary`, `/content/<키>`(content 안의 키, 예 `/content/storageVersion`),
  `/content/<키>/<하위 키>`, 배열 원소는 `/content/<키>/<번호>`(예 `/content/parameters/0/value`)이고 `x-*` 키는 안 된다.
- `value`: 정한 값, 그 경로에 있는 값 그대로. 배열을 가리키면 그 안에 남아야 할 원소 하나다.
- 결정을 담은 가장 좁은 값을 표시한다. "저장 형식은 version 1 그대로"면 `1`을 담은 버전 필드나 파라미터이지, 나중에 필드가 더해질
  설명 전체가 아니다. 그 값에 제 필드가 없으면 같은 작업에서 하나 더한다(content 키, 또는 파라미터가 있는 유형이면 파라미터).
- `why`: 중요한 이유나 그렇게 말한 말(1–500자). `sourceRefs`(선택)는 Proposal의 `sourceRefs`와 같은 모양이다.
- Node당 1–20개. Modeling은 사람이나 출처가 명시한 말에서만, 그 값을 쓰는 같은 작업에서 쓴다(basis `user_explicit`·`source_explicit`).
  Core는 값의 의미로 중요성을 추론하지 않는다.

검사: content 검증(`ContentValidator.validate`)이 이 키를 가진 모든 Node에 `check_important`를 부른다. 모양이 틀리면(배열이 아님,
항목 수, 스키마, `/summary`·`/content/<설계 키>`가 아닌 경로, 잘못된 `~` 이스케이프) `INVALID_IMPORTANT` 오류다. Proposal이 항목을
새로 쓰거나 고치면 그 경로가 풀리고 값이 그 자리에 있어야 한다(compile·validate-proposal, compile 오류 코드 `INVALID_IMPORTANT`).
저장값은 모양만 본다. 메시지는 받는 경로 모양(`important.PATH_FORMS`: 배열 원소와 content 안 키의 예)을 싣고, 경로가 풀리지 않는지, 배열 전체를
값으로 줬는지(원소 하나이거나 원소 경로), 그 자리 값이 다른지, `x-*` 키를 가리켰는지(그 값에 제 필드를 더하라)를 구분한다.

변경 판정(`broken_important`, Apply가 다시 만든 before/after로 판정): 다음이면 항목이 깨진다.

- 값이 더는 성립하지 않음: 경로가 사라짐, 스칼라가 다름, 배열에 원소가 없음(순서 변경과 원소 추가는 괜찮다)
- 항목을 지우거나 고침
- Node를 삭제·휴지통·deprecated·merge·split·완전 삭제함

변경 전에도 성립하지 않던 값은 깨진 것으로 세지 않는다. 그래서 값을 되살리는 rollback은 걸리지 않는다. 깨진 항목마다 종류를 정한다
(`change_kind`).

- `changed`: 변경 뒤에도 Node가 살아 있고(deprecated·merge·split 아님) 이 변경이 더하거나 고친 같은 `path`의 항목이 새 값에서 성립한다.
  값과 항목을 함께 고친 경우다. 배열 경로면 그 항목은 같은 원소(문구만 고침)이거나 전에 배열에 없던 원소(바꿔 넣은 원소)를 가리켜야 한다.
  후계 항목 하나는 깨진 항목 하나에만 쓴다.
- `removed`: 그 밖. 항목이나 경로 표시가 사라졌거나, 항목을 두고 값만 바꿨거나, Node가 사라졌다. 원소와 그 항목을 지우고 원래 있던
  형제 항목만 남거나, 항목을 남아 있는 다른 원소로 옮긴 것도 `removed`다.

깨진 항목이 있으면 위험 `important_change`가 되고 모든 모드에서 승인이 필요하다. `standard`에서는 사람만 승인하고, 유효한 `all`에서는 이유·근거를 기록한 AI 승인도 받는다
([운영 승인](operation-approval.md#중요-값-important_change)). 바꾸지 않고 유지한 값의 기록과 값별 이력은 `inspan important`다
([important](cli.md#중요-값과-유지-기록-important)).
validate-proposal·compile은 미리 `IMPORTANT_CHANGE` 경고(키·경로·이전 값 -> 새 값·종류·`why`)를 낸다([Proposal Compiler](proposal-compiler.md)).
`x-*` 키라 이 키만 바꾼 편집은 영향을 전파하지 않는다. `inspan content-schemas --node ID`·`--type`은 `reservedAnnotations.x-important`에
항목 스키마와 예를 담는다.

기록 힌트 `IMPORTANT_UNMARKED`(권고 경고, validate-proposal·compile): basis가 `user_explicit`·`source_explicit`인 `create_node`·`update_node`의
`reason`이 값을 중요하다거나 원칙이라고 하거나 앞으로도 유지하라고 하는데 이 Proposal이 그 Node에 `x-important` 항목을 쓰지 않고 Node에도 없으면 낸다.
단어 목록은 작게 고정한다: 영어 낱말 `important`·`principle`·`principles`(`KEEP_WORDS`), 또는 한 문장 안의 유지 동사(`keep`·`keeps`·`kept`·`stay`·`stays`,
`KEEP_VERBS`)와 지속 낱말(`always`·`from now on`·`going forward`·`for good`·`permanently`, `KEEP_LASTING`)(대소문자 무시), 한국어
`중요`·`원칙`·`앞으로도`(`KEEP_WORDS_KO`, 부분 문자열. `중요도`·`중요하지 않`은 세지 않는다), 또는 한 문장 안의 `유지`(`KEEP_VERBS_KO`)와
`항상`·`계속`·`반드시`·`언제나`(`KEEP_LASTING_KO`)다. 문장은 `.`·`;`·`!`·`?` 뒤에 공백이나 끝이 올 때, 또는 줄 끝에서 끝난다(`v1.0`·`0.5`는 문장을
나누지 않는다). `유지`·`그대로`·`keep`만 있는 이유("기존 데이터는 그대로
열린다", "기존 필드 유지")는 이번 변경이 깨지 말아야 할 제약이라 힌트를 내지 않는다. 그런 제약은 표시하지 않는다. Core는 단어만 보고 뜻은 판단하지 않는다.

넓은 표시 힌트 `IMPORTANT_BROAD`(권고 경고, validate-proposal·compile, `important.broad_warnings`): `create_node`가 쓰거나 `update_node`가 더하거나
고친 `x-important` 항목이 자유 글 전체를 표시하면 낸다. 경로가 `/summary`이거나, 마지막 키(배열 번호 제외)가 `description`·`summary`·`notes`·`text`
이거나, 값이 120자(`BROAD_CHARS`)를 넘는 문자열인 경우다. 그런 표시는 그 글의 어떤 편집도 `important_change`로 만든다:
`op_x: IMPORTANT_BROAD: <Node> x-important <path> marks <a whole description|the whole summary|a text of N characters>, so any later edit
of it is an important_change: mark the specific value the person said to keep; put it in its own field or parameter if it has none (…)`.

## 코드에 없는 용어 (`x-notInCode`)

설계 지연([open-items `lag`](open-items.md#설계-지연lag))은 Node가 적은 식별자를 코드가 버렸을 때 뜬다. 설계가 바뀌었으면 Node를 고친다.
설계는 그대로이고 코드만 그 이름을 쓰지 않게 됐으면 용어마다 항목 하나를 `content.x-notInCode`에 쓴다([not_in_code.py](../src/inspan/core/not_in_code.py)).

```json
"x-notInCode": [{"term": "manager_id", "why": "one manager is still assigned per work order; the column moved to work_order_assignee.manager_ref"}]
```

| 필드 | 규칙 |
| --- | --- |
| `term` | 식별자 하나(`[A-Za-z_][A-Za-z0-9_]*`, 200자까지). 그 Node의 어휘(title·summary·content의 식별자 모양 단어, `x-*` 키 제외, `x-codeValues` 값 포함)에 있어야 한다 |
| `why` | 1–500자. 설계에서 무엇이 여전히 맞는지, 코드가 왜 그 이름을 쓰지 않는지. 자리표시와 빈말(`ok`, `kept`, `as designed`, `still valid` 등 `EMPTY_WHYS`)은 거부한다 |

Node당 최대 50개, 같은 `term`은 한 번이다. 검사 시점:

- **쓰기**: Proposal이 항목을 더하거나 고칠 때만 compile과 validate-proposal이 오류를 낸다
  (`op_x: n_a:content:/content/x-notInCode/0/term (not in code): …`). 그 Node가 적지 않은 용어(미리 등록하는 미래 용어)와,
  같은 Proposal의 다른 항목(다른 Node 포함)과 같은 `why`는 거부한다. 그대로 둔 저장값은 다시 검사하지 않는다.
- **저장값**: 읽기 쪽(`read_acks`)은 깨진 항목을 버리지 않고 `malformed`로 남기며, 그 항목은 아무 용어도 인정하지 않는다.
  open-items `lag` 범주의 `malformed`에 보인다.
- `x-*` 키라 이 키만 바꾼 편집은 영향을 전파하지 않는다(`annotation_only`). 승인·revision·이력은 다른 Proposal과 같다.
  AI 결정 모드에서 AI가 승인한 적용 기록은 `inspan decisions`에 `designKept`로 오른다([cli](cli.md#ai-결정-모드-config-ai-decides-decisions)).

관찰 기록, binding, `fix --why`는 지연을 지우지 않는다. `inspan content-schemas --node ID`·`--type`은 `reservedAnnotations.x-notInCode`에
항목 스키마와 예를 담는다.

## 새 프로젝트의 연결

`inspan init`은 모드·프리셋과 상관없이 `config.json`의 `validation.contentSchemas`에
[타입 카탈로그](../schemas/v0.0.1/type-catalog.json)의 모든 (layer, type)을 내장 규칙에 연결해 쓴다.
`unmappedContent`는 쓰지 않으므로 기본 `warn`이다.

| 카탈로그 타입 | 스키마 |
| --- | --- |
| L1 `domain_rule` | `core.state-machine@0.0.1` |
| L1 `business_rule`·`calculation` | `core.business-rule@0.0.1` |
| L1 `permission` | `core.permission-matrix@0.0.1` |
| L1 `policy` | `core.policy@0.0.1` |
| L2·L6의 모든 타입 | `core.acceptance-criteria@0.0.1` |
| 그 밖의 모든 타입 | `core.description@0.0.1` |

카탈로그 밖 type은 연결이 없어 미등록 처리를 따른다. 레지스트리의 기본 연결은 그대로라 `validation`이 없는 기존 프로젝트의
검사는 바뀌지 않는다.

**기존 프로젝트에 적용.** 자동 변경은 없다. 같은 연결은 `update_config` Proposal로 넣는다. `inspan config`로 revision과
현재 `validation`을 읽는다. `validation`이 없으면 `/validation`을 `add`하고, `validation`은 있지만 `contentSchemas`가 없으면
`/validation/contentSchemas`를 목록으로 `add`한다. 목록이 있으면 필요한 원소만 `/validation/contentSchemas/-`에
`add`(같은 (layer, type)이 있으면 그 원소 `replace`)한다. `inspan content-schemas --node <ID>`의 `node.binding.message`가 그 Node의
(layer, type)에 맞는 패치를 준다. 새 프로젝트의 전체 목록은 빈 임시 폴더에 `inspan init`을 실행한 출력의 `config.validation`에 있다.

```json
{
  "opId": "op_bind_rule_schemas", "action": "update_config", "expectedRevision": 3,
  "basis": "user_explicit", "reason": "Bind the rule-shaped content schemas new projects use",
  "changes": [
    {"op": "add", "path": "/validation", "value": {"contentSchemas": [
      {"layer": "L1", "type": "business_rule", "schemaId": "core.business-rule", "version": "0.0.1"},
      {"layer": "L1", "type": "calculation", "schemaId": "core.business-rule", "version": "0.0.1"},
      {"layer": "L1", "type": "permission", "schemaId": "core.permission-matrix", "version": "0.0.1"},
      {"layer": "L1", "type": "policy", "schemaId": "core.policy", "version": "0.0.1"}
    ]}}
  ]
}
```

연결 추가는 `schema_migration`이 아니지만 최종 모델의 모든 Node가 새 규칙을 통과해야 compile된다. 부적합한 Node는 같은
Proposal의 `update_node`로 고친다([적용 시점](#승인과-데이터-검증의-적용-시점)). 기존 연결의 교체·제거는 `schema_migration`이다.

## 승인과 데이터 검증의 적용 시점

실행 원칙: **이전 Config로 실행 승인을 판단하고, 확정될 새 Config로 최종 데이터를 검증한다.**
“새 승인 정책은 다음 요청부터” 원칙도 그대로 적용한다. Content 검증 설정은 같은 트랜잭션의
최종 모델에 적용해야 설정만 바뀌어 저장소가 즉시 무효가 되는 일을 막을 수 있다.

```text
현재 Config + 현재 모델 ── 기존 유효성 확인
          │
Proposal: Config 수정 + 필요한 Node/Edge/View/Artifact 수정
          │
최종 Config + 최종 live 모델 재구성
          ├─ 공통 형식/참조/그래프 검사
          └─ 동일한 Content 검증기로 전체 live Node 검사
                     ├─ 실패 → 경로·Node·스키마와 이유 반환, 쓰기 없음
                     └─ 통과/허용된 미등록 경고
                             │
            이전 Config로 승인 + schema_migration 위험 평가
                             │
                 prepare → 필요 승인 → apply 재검사
                             │
             Config/모델/검증/이력 공동 확정 또는 공동 복구
```

- 설정만 강화해 기존 Node가 불합격하면 적용을 거부한다. 새 필드가 필요한 Node를 같은
  Proposal에서 고쳐 최종 상태를 통과시킬 수 있다. 연산 순서에 따라 결과가 달라지면 안 된다.
- 기존 binding 제거·변경, `error`에서 `warn`으로의 완화, 검사기 버전 변경에는 기존 위험 분류
  `schema_migration`을 사용한다. binding 추가와 `warn`에서 `error`로의 강화는 최종 Node 전체가 통과해야
  하므로 마이그레이션이 아니다. 승인 보호 완화의 `destructive_change`와 `config.update` 작업별 승인은 유지한다.
  승인 필요 여부는 이전 사용자의 위험·모드 정책을 따른다. 데이터를 자동 변환하는 기능은 아니다.
- Node를 수정하지 않은 스키마 설정 변경은 Node revision/lifecycle과 Edge를 바꾸지 않는다.
  실제 content 수정이 있으면 기존 revision·draft 복귀·watchPaths 영향 분석을 그대로 적용한다.
- 필드 이동 때문에 watchPaths·책임 배정을 바꿔야 하면 명시적인 관련 연산으로 처리한다.
  스키마에 맞았다는 이유로 연결의 의미까지 자동 수정하거나 검증 완료로 기록하지 않는다.
- 공통 검증기는 새 Config를 사용해 **전체 live 모델**을 검사한다. 일부 Node만 검사하지 않아
  설정만 변경된 기존 Node의 누락을 막는다.

## 복구·복원·이력의 연결

1. **준비 충돌:** Config/Node 해시와 함께 적용한 스키마 ID/version·정의 해시·추가 검사
   버전을 준비 결과에 연결한다. 준비 뒤 Config나 실제 검사 정의가 바뀌면 재준비한다.
2. **실패 복구:** 기존 저널의 전후 Config와 모델을 함께 복원한다. 별도 Schema 쓰기나
   새로운 커밋 지점을 추가하지 않는다. 부분 실패·외부 파일 수정 처리도 기존 규칙을 따른다.
3. **선택 복원:** 휴지통의 옛 content를 현재 적용할 스키마로 검사한다. 부적합하면 복원을
   거부하고 자동으로 옛 스키마를 되살리지 않는다. 휴지통·완료 이력 자체에는 현재 규칙을 소급 강제하지 않는다.
4. **전체 rollback:** Config를 포함한 보정이면 복원될 Config+모델의 최종 상태를 검사한다.
   Node만 되돌리는 경우 현재 Config를 따른다. 충돌이면 무변경으로 반환하며 기존의 전체 보정
   범위를 임의로 넓히거나 원본 역연산을 수정하지 않는다.
5. **검증 기록:** Node revision뿐 아니라 어떤 content 스키마로 검사했는지 기록한다.
   스키마가 없는 Node는 content `unverified`, 적용된 형식 검사는 `passed`로 구분한다.
   semantic/implementation은 계속 `unverified`다. 과거 기록은 당시 근거로 보존한다.
6. **영향 검토:** 기존 검토 결과의 현재성 판단에 관련 Node의 유효한 검증 계약을 연결한다.
   Node 바이트가 같아도 해당 스키마가 바뀌면 재검토로 표시한다. 무관한 타입의 스키마 변경이나
   프로젝트 이름 변경으로 관련 없는 검토를 무효화하지 않는다.
7. **분할·병합·소거:** 분할/병합의 결과 Node와 새 설정을 함께 검사하고 기존 참조 배정 검증을
   유지한다. 검증 근거가 든 이력도 Node 소거·연속 소거 후 정상 조회된다.

## 구현 경계

Content 검증은 공통 모듈(`src/inspan/core/content_validation.py`) 하나가 맡고, 저장·승인·실행은 기존 경로를 쓴다.
Compiler/Apply/복원/검토가 같은 변경을 동일하게 판단하도록 모두 이 모듈을 호출한다.

`validate_documents(snapshot)`은 `(errors, warnings)`를 반환하고, Node 하나는 `content_validation.ContentValidator(config).validate(node)`로
검사한다. 번들 규칙은 프로세스마다 한 번 읽는다. 상세 결과는 공통 검증 모듈에서 계산해 조회 API와 실행 기록이 사용한다.
오류에는 Node ID, content JSON Pointer, schemaId/version, 실패 규칙을 포함한다.

## 성능과 한계

번들 규칙과 스키마별 validator는 프로세스마다 한 번 만들어 공유한다(패키지 데이터라 실행 중 바뀌지 않는다). Node마다 파일을
다시 읽지 않는다. 선택은 `(layer, type)` 인덱스로 처리하며 전체 live Node 검사는 유지한다.
프로젝트 데이터를 담는 전역 캐시·SQLite·별도 서비스는 없다.

- 사용자 정의 Schema 파일·외부 URL 참조·동적 Python 검증 플러그인은 지원하지 않는다.
- 내장 스키마는 위 카탈로그뿐이다. 연결되지 않은 타입은 미등록 처리를 따른다.
- 계산식 평가, 예시 실행, 권한 판정은 하지 않는다. 형식과 참조만 검사한다.
- 품질 점수·의미 검증·빈 Node/연결 경고는 [설계 품질 점검](design-quality.md)이 맡는다.
- content 자동 마이그레이션·field/watchPaths 추정 수정은 없다. 승인한 명시적 Proposal로 처리한다.

## 조회 API

```bash
inspan content-schemas --project /path/to/project
inspan content-schemas --project /path/to/project --node n_REPLACE_WITH_ACTUAL_ID
inspan content-schemas --project /path/to/project --type requirement --layer L2
inspan content-schemas --builtin --type requirement
```

`ModelQuery(project).get_content_schemas(node_id=None)`는 같은 JSON을 반환한다.
`catalog`에는 schemaId/version/schemaHash/checks/validatorVersion과 JSON Schema 원문이,
`policy`에는 기본값을 포함한 최종 bindings와 unmappedContent가 들어 있다. `inspan config --effective`도 설정 옆에 같은 최종 연결
(`effective.validation`, 규칙 원문 없이 layer/type/schemaId/version)을 보인다. `inspan validate`는 규칙 없는 Node 경고를 한 줄로 접고
`unmappedContent`에 (layer, type)별 Node를 나열한다. 기본 연결을 자동으로 늘리지는 않는다.
`--type`·`--layer`(`get_content_schemas(node_type=…, layer=…)`)는 그 타입의 연결과 거기서 쓰는 스키마만(`bindings`·`unmappedContent`·`schemas`)
돌려준다. 새 Node가 담아야 할 내용을 볼 때 쓴다. `--node`와 함께 쓸 수 없다.
`--node`와 `--type`·`--layer` 결과에는 예약 주석 키의 항목 스키마와 예(`reservedAnnotations.x-conflicts`, `reservedAnnotations.x-important`, `reservedAnnotations.x-notInCode`)가 붙는다.
`--builtin`은 프로젝트 없이 번들 카탈로그와 새 프로젝트의 기본 연결(`new_project_bindings`)로 같은 모양을 돌려주고 `source: "builtin"`을 붙인다.
Node를 지정하면 `node`에 nodeId/revision/binding/contentValidation/errors/warnings가 추가된다.
`node`는 결과의 첫 키이고 `node.binding`이 이 Node의 `(layer, type)`에 연결된 스키마를 밝힌다.
`bound`, `schemaId`/`version`, `source`(`default` 또는 `config`), `annotations`(x-* 허용 여부), `message`를 둔다.
`message`는 config 모양에 맞춰 compile되는 패치를 그대로 준다: `validation`이 없으면 `/validation` 추가,
목록이 없으면 `/validation/contentSchemas` 추가, 같은 (layer, type)이 이미 있으면 그 원소 `replace`, 아니면 `/-` 끝 추가.
연결이 없으면 content가 검사되지 않는다는 사실과 `update_config`로 연결하는 방법을 말한다. 연결이 있으면 결과는
`catalog`·`policy` 대신 연결된 스키마 하나(`schema`)를 담는다. 연결이 없을 때 함께 나오는 `catalog`는 연결할 수 *있는*
규칙 목록이지 적용 중인 규칙이 아니다.
내용 부적합도 조회할 수 있으므로 조회 성공과 검사 통과를 구분한다.

```python
from inspan.core.query import ModelQuery

query = ModelQuery('/path/to/project/.inspan')
rules = query.get_content_schemas()
node_result = query.get_content_schemas('n_REPLACE_WITH_ACTUAL_ID')['node']
# node_result['contentValidation']['status']: passed / failed / unverified
# 오류에는 Node ID, /content 경로, schemaId@version, 실패 규칙이 포함된다.
```

### 한 줄 모양 (`types --content`)

`inspan types --content`(`get_types(content=True)`)는 연결된 규칙마다 JSON Schema를 한 줄로 줄인 모양을 `contentShapes`에 낸다.
`core/content_shape.py`의 `content_shape(schema)`가 만드는 순수 함수 결과라 같은 스키마는 늘 같은 줄이다. 이 줄은 **보기이고 계약이
아니다.** 검증은 위 JSON Schema와 추가 검사(`checks`)로만 한다. 한 줄에 담지 못한 키워드(pattern·minLength·maxLength·uniqueItems·
minimum, 읽지 못한 if/then, 순환 `$ref`, 자기 모양 옆의 oneOf·anyOf 등)는 같은 줄의 `not shown:`에, 추가 검사는 `also checked:`에 적고 전체 규칙 명령
(`full rule: inspan content-schemas --type T`)을 붙인다. `core.business-rule`의 parameters처럼 `type` 값이 `value`의 JSON 타입을 정하는
if/then은 `value: any (type=integer: int; …)` 힌트로 보인다. `x-*`는 x-로 시작하는 키만 더 받는 닫힌 객체, `...`는 다른 키도 받는 열린
객체다. `contentExamples`(`core/query.py`의 `CONTENT_EXAMPLES`)는 첫 Proposal이 자주 틀리는 필드의 유효한 예시다: `core.business-rule`의
`parameters`에서 단위가 있는 integer, date, 목록 값(`type: enum`. `string[]` 같은 type은 없다), 아직 값이 없는 `null`(type 없음: type이
string·number·integer·percent·boolean·date이면 `value`가 그 JSON 타입이어야 한다). `content-schemas --type T`·연결된 `--node`도 그 규칙의
예시를 `examples`로 싣는다. 예시는 보기이고 테스트가 각 예시를 그 스키마와 추가 검사로 검증한다.

- `ContentValidator(config).validate(node)`는 `(content_result, errors, warnings)`를 반환한다.
  Compiler/Apply/validate/조회가 같은 선택·검사 구현을 사용한다. 스키마 적합성은 의미·구현 적합성이 아니다.
- `validate_proposal`/`inspan validate-proposal`도 프로젝트가 주어지면 Config 변경을 반영한 최종 정책으로
  최종 모델의 모든 Node를 같은 검사로 미리 확인한다. 사전 검사 통과는 content 규칙에 관해 compile 통과를 뜻한다.
- PreparedApply와 PreparedErasure는 `contentValidation.policyHash`와 선택한 스키마 근거를
  요청 해시에 포함한다. ID/version이 같아도 정의 해시·추가 검사 버전·검증기 버전이 바뀌면 기존 요청을 거부한다.
- validation 보고의 `nodes[].contentValidation`은 Node revision에 묶인 passed/unverified와
  계약을 보관한다. 성공한 Apply는 부적합 content를 저장하지 않는다. 전체 의미·구현은 계속 unverified다.
- ImpactReview의 Node 문맥은 해당 Node의 유효 계약만 추가로 묶는다. 관련 규칙 변경은 stale,
  무관한 타입 연결·프로젝트 이름 변경은 기존 검토의 최신성을 해치지 않는다. 별도 Config를 원래
  검토 대상으로 포함한 기록은 기존 Config 비교도 유지한다.
- 과거 기록을 새 검증 결과로 덮어쓰지 않는다.

## 추정·골격·보류 예약 주석

`reservedAnnotations`는 `x-inferred`, `x-skeleton`, `x-slot`, `x-draftHold`의 스키마와 예시를 제공한다. `x-inferred`는 guess·question·blocking을 가진 구조화 질문 배열이다. `x-draftHold`의 changeSetId·heldSince는 host 입력이 아니라 Core 스탬프다. [필드와 쓰기 제한](scan-workflow.md)을 참고한다.
