# TodoList — Inspan의 첫 프로젝트

개인용 로컬 웹앱이다. 할 일을 추가하고 대기·진행·보류·완료로 바꾸며 상태별 목록과 완료율을 확인한다.
할 일 데이터는 같은 브라우저의 같은 주소에 저장된다. 별도의 로그인, 서버 DB, 외부 런타임 패키지가 없다.

이 예제는 Inspan의 **설계 Proposal → 컴파일 → 승인 → Apply → 검증** 흐름을 실제 작은 프로젝트와 연결한다.
웹앱 자체는 Core를 런타임에 불러오지 않는다.

## Codex 연결

이 예제의 `AGENTS.md`에는 Codex Adapter 연결 규칙이 설치돼 있다. 최신 Inspan을
설치한 환경에서 다음 명령으로 확인한다. 저장소 루트에서 실행할 수 있다.

```bash
inspan adapter status codex --project tests/fixtures/todolist
inspan agent show interview
```

`tests/fixtures/todolist`를 작업 루트로 새 Codex 세션을 시작하면 연결 규칙이 필요한 역할의
공통 지침을 조회하도록 안내한다. `AGENTS.md`만 추가했고 기존 `.inspan`의 30개 파일은
바이트 단위로 보존했다.
자세한 설치·보존 범위는 [Adapter 문서](../../../docs/ai-adapters.md)를 참고한다.

## 실행

저장소 루트에서 실행한다. Python 3.10+만 있으면 앱을 열 수 있다.

```bash
python3 tests/fixtures/todolist/serve.py
```

브라우저에서 **http://127.0.0.1:7407** 을 연다. 서버는 이 컴퓨터의 loopback 주소에서만 실행되고
`dist/`만 제공한다. 설계 모델·승인·변경 저널은 웹에 노출하지 않는다.
종료는 터미널에서 `Ctrl+C`.

다른 포트를 사용하려면 `--port 7410`을 붙인다. **브라우저·호스트명·포트가 달라지면 별도의 목록**이다.
브라우저의 사이트 데이터를 지우면 목록도 지워진다. 백업·클라우드 동기화는 구현하지 않았다.

## 사용

- 입력창에 제목을 적고 `Enter` 또는 **추가**를 누른다. `N`은 입력창으로 이동한다.
- 제목의 앞뒤 공백을 제거하고 1~120자까지 받는다. 길이는 JavaScript 문자열의 UTF-16 단위다.
- 새 항목은 **대기**다. 오른쪽 선택 상자로 **대기 / 진행 / 보류 / 완료** 사이를 바꿀 수 있다.
- **보류**는 잠시 멈춘 일이다. 언제든 다른 상태로 바꿀 수 있으며, 완료율 계산에서는 미완료에 포함한다.
- 체크하면 **완료**, 해제하면 **대기**가 된다. 완료한 항목도 보존한다.
- 왼쪽 필터로 상태별 목록을 확인한다. 작은 화면에서는 필터가 위쪽에 표시된다.
- 저장 실패 시 성공으로 표시하지 않고 입력과 기존 목록을 보존한다.
- 저장된 JSON이 손상되거나 버전이 다르면 자동 초기화하지 않고 변경을 막는다.

다른 탭의 저장은 화면에 반영하며 매 변경 전에 최신 값을 읽는다. 단, 여러 탭의 **동시 쓰기 전체를
하나의 트랜잭션으로 보장하지는 않는다.** 이는 설계 모델 파일을 관리하는 Core 트랜잭션과 다른 경계다.

보류 추가 전의 저장 데이터는 같은 키와 버전으로 변환 없이 읽는다. 보류 값이 저장된 데이터는
보류를 지원하는 버전의 앱에서 열어야 한다. 구버전 앱은 알 수 없는 상태를 거부한다.

삭제, 제목 편집, 마감일, 로그인, 공유는 이번 범위에 포함하지 않는다.

## 설계와 구현

| 레이어 | Node | 구현 연결 |
| --- | --- | --- |
| L0 Foundation | 개인용 로컬 TodoList | 이 README의 범위 |
| L1 Domain | 할 일 상태와 전이 규칙 | `dist/todo.mjs` |
| L2 Product | 할 일 기록과 진행 상황 관리 | `dist/app.mjs`, `dist/index.html` |
| L3 Experience & Design | 할 일 목록과 상태 조작 화면 | HTML, CSS, 화면 이벤트 |
| L4 Architecture | 브라우저 Todo 데이터 저장 계약 | `dist/todo.mjs`의 저장 경계 |
| L5 Engineering | 빌드 없는 로컬 실행과 검증 | `serve.py`, 테스트 |
| L6 Feature Specification | 할 일 추가 / 상태 변경 | 도메인 모듈과 화면 이벤트 |

사용자의 명시적 승인 후 Apply Engine으로 Node 8개와 Edge 13개를 실제 적용했다.

- `.inspan/inputs/00-foundation/brief.md` — 보존한 입력 자료. 공식 모델 원본이 아니다.
- `design/bootstrap.proposal.json` — Modeling Agent의 구조화된 제안.
- `.inspan/model/` — Apply Engine이 생성한 공식 설계 원본.
- `.inspan/changes/`, `transactions/`, `validations/` — 적용 이력, 변경 저널, 구조 검증 결과.
- `implementation-map.json` — Node ID와 소스/테스트 경로의 연결만 저장하는 예제용 보조 파일.

**초기 모델 적용 완료:** ChangeSet `chg_43f5f310f8c85e6e888aca23ea36c794`는 `applied`,
트랜잭션 `tx_bbc44680f1d9431db0c65d20f53bb4d2`는 `committed`다.
실제 상태는 `.inspan/changes/`의 ChangeSet과 트랜잭션 완료 기록으로 판단한다.
초기 생성 시 Node는 revision 1, lifecycle `draft`였다. 실행 승인과 Node 생명주기는 별개다.
적용 후 실제 모델의 구조 검증과 `check_design.py`의 앱 코드 계약 검사를 통과했다.
아래 테스트는 별도의 임시 프로젝트에서 가상의 테스트 승인을 사용하며 실제 프로젝트의 승인을 대신하지 않는다.

새 변경은 현재 위치에서 `prepare_apply()`로 준비하고 실제 사람이 검토한 승인 기록을 전달한다.
절차는 [Core Apply Engine 문서](../../../docs/apply-engine.md)를 따른다.

## 검증

저장소 루트에서 실행한다. 앱 테스트는 Node.js 20+의 내장 테스트 러너를 사용한다.
설계 검증은 저장소의 Python 환경과 `requirements.txt`가 필요하다.

```bash
# 앱 도메인·저장·오류 처리
node --test tests/fixtures/todolist/tests/todo.test.mjs

# 임시 프로젝트의 초기 생성 → 보류 변경 적용 + 코드 계약·영향 검사
.venv/bin/python -m unittest discover -s tests/fixtures/todolist/tests -p 'test_*.py' -v

# 실제 프로젝트에 적용된 JSON과 코드 비교
.venv/bin/python tests/fixtures/todolist/check_design.py

# Core·CLI·Adapter 회귀 검사
.venv/bin/python -m unittest discover -s tests -q
```

`check_design.py`는 실제 JS 모듈을 읽어 상태, 전이, 기본값, 제목 길이, 저장 키·버전·필드,
체크 동작, UI 라벨·필터를 공식 Node와 비교한다. 비교 결과를 위해 원본 모델을 수정하지 않는다.

이는 **TodoList에 한정된 구현 계약 검사**다. Core에 범용 코드 분석·수정 기능이 생긴 것은 아니며
Core의 의미·구현 검증 상태를 `verified`로 바꾸지 않는다. L1/domain_rule 외 콘텐츠 타입의
전용 Schema는 현재 Core에 없으므로 해당 경고도 그대로 표시한다.

저장 실패·손상 데이터 보존·기존 v1 데이터 호환성은 주입한 저장소를 사용하는 자동 테스트로 검증한다.

## 완료한 변경 실습 — 보류 상태

보류 상태를 추가하는 ChangeSet `chg_96d619ec09255582b4f911088121f6d4`를 적용했다.
트랜잭션 `tx_87f7da0b4a7847bf84ed3d0481af9d1a`의 상태는 `committed`다.

| 검토 대상 | 판단 |
| --- | --- |
| L1 상태 규칙 | 보류와 전이를 추가 |
| 영향 후보: 제품·화면·저장·상태 변경 명세 | 새 상태를 반영 |
| 영향 후보: 할 일 추가 명세 | 기본 상태와 제목 검증이 그대로이므로 유지 |
| Foundation | “보류는 후속 범위”라는 기존 제외 선언을 제거하고 현재 범위에 반영 |
| 개발 규칙·기존 Edge | 유지 |

수정한 Node 6개는 revision 2다. 할 일 추가 명세와 개발 규칙은 revision 1이며,
두 Node·Edge 13개·초기 ChangeSet 파일 총 16개가 바이트 단위로 보존되었음을 확인했다.

`design/hold.proposal.json`에 이 변경의 제안이 있다.

Edge가 연결됐다고 Core가 앱 코드를 자동 수정하지는 않는다. 영향 후보 탐색과 AI의 수정 작업,
구현 검증을 이 작은 프로젝트에서 구분하여 확인했다. 코어의 승인·복구 정책이나 JSON Schema는 바꾸지 않았다.
