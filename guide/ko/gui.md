# 로컬 GUI 사용하기

로컬 GUI에서 Node와 관계를 살펴보고, 승인 대기 요청을 검토하거나 문서를 내보낼 수 있습니다.
초기화된 `.inspan/`이 있는 앱 폴더와 브라우저가 필요합니다.
Node 내용 변경은 Proposal로 준비하며, GUI에서는 아래에 설명한 승인·검토 작업을 처리합니다.

[가이드 목차](README.md) · [English](../en/gui.md) · [Core 설명서](core.md) · [상세 GUI 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/gui.md)

## 서버 시작과 종료

앱의 설계 저장소가 있는 디렉터리에서 실행합니다.

```bash
inspan gui
```

기본으로 `127.0.0.1`의 빈 포트에 서버를 띄우고 브라우저를 엽니다. 실행한 터미널에서 Ctrl-C로 종료합니다.
둘러보기만 하려면 다음처럼 실행합니다. 문서 저장은 이 모드에서도 가능합니다.

```bash
inspan gui --read-only
```

GUI는 사람용입니다. host AI는 공통 역할 지침에 따라 CLI를 사용하며 GUI 페이지·변경 API·`design/gui/`를 조작하지 않습니다.

## 화면별 작업

예를 들어 제목 필수 규칙을 바꾼 뒤에는 연결 탭에서 해당 Node를 선택해 그 규칙에 의존하는 API와 화면을 찾습니다.
전체 플로우에는 프로젝트의 승인 대기와 남은 구현 작업이 나옵니다.

| 탭 | 할 일 | 보여 주는 것 |
| --- | --- | --- |
| 연결 | Node를 찾고 주변 관계 확인 | Home, 찾기, Node 주변 관계, 도달·규칙·출처 렌즈 |
| 전체 플로우 | 진행 상태와 남은 작업 확인 | 작업 단계, 승인 대기, 남은 일, 입력 장부 진행 |
| 구조 | 흐름·레이어·유형별로 설계 탐색 | 업무 흐름, 층별 Node, 유형별 구조 |
| 업무 단계 | 업무 동작의 순서 확인 | workflow·업무 규칙·보관 정책의 단계와 재생 |
| 문서·보고서 | 문서 미리보기와 내보내기 | View 문서, 설계 점검·출처 대응 보고서와 저장 |
| 검토 | 제안 관계의 근거 검토와 결정 준비 | suggested Edge의 근거와 결정 트레이 |

승인 대기 카드는 연결 탭 Home과 전체 플로우에서 볼 수 있습니다.

남은 일의 합계는 처리할 작업을 셉니다. 읽지 않은 AI 활동은 주의해서 볼 기록과 일반 기록의 수로 나눠 별도 알림으로 표시합니다.
알림을 읽거나 접는 동작은 변경 승인이나 사람의 확인 기록을 대신하지 않습니다.

Node를 고르면 상세 패널에서 내용을 확인합니다. 많은 목록은 “더 보기”로 나머지를 읽습니다.
코드가 그 Node에 적힌 식별자를 버렸으면 머리에 「설계 뒤처짐」(Design lag) 배지와 사라진 용어가 보입니다([설계 지연](https://github.com/hypeup-labs/inspan/blob/main/docs/open-items.md#설계-지연lag)).

추정(`estimate`) 배지는 아직 답하지 않은 가정이 있는 초안을 나타냅니다. 구현 요구사항으로 사용하기 전에
연결된 질문을 읽습니다. 남은 일의 다음 범주에서 관련 작업을 확인할 수 있습니다.

| 범주 | 보여 주는 작업 | 후속 처리 |
| --- | --- | --- |
| `estimates` | 추정에 붙은 질문 | 근거를 읽고 답변 준비 |
| `scan` | 빈 slot, 누락된 폴더, 끝나지 않은 장부 작업 | 해당 batch 처리 또는 골격 수정 |
| `drafts` | 초안의 나이, 검토 기한, 보류 상태 | 내용을 검토하고 승격·보류·제거 결정 준비 |
| `migration` | 이관 기준값, 레거시 lag, 감사 상태 | 이관 기준 확인과 필요한 감사 수행 |

작업에 필요한 입력 파일과 CLI 명령은 [스캔 작업 흐름](scan-workflow.md)에 있습니다.

## 승인과 검토 결과

| 결정 대상 | 화면에서 하는 일 | 설계 모델이 바뀌는 때 |
| --- | --- | --- |
| 적용 전의 승인 대기 요청 | 검토 후 승인하고 적용, 또는 거부 | 승인·적용에 성공할 때 |
| suggested Edge 검토 배치 | 확정·거부 등의 선택을 모아 적용 요청 준비 | 사람이 터미널에서 배치를 승인·적용할 때 |
| 이미 적용한 사후 검토 변경 | 유지할 변경 수락, 또는 rollback 준비 | 수락은 모델 그대로; rollback 요청을 따로 승인·적용할 때 |

```mermaid
flowchart TD
    Person["사람이 요청·근거를 읽음"] -->|적용 전 변경 선택| Pending["승인 대기 카드"]
    Pending -->|승인하고 적용| Apply["Core: 재검사 후 저널 적용"]
    Pending -->|거부| Reject["거부 기록 보존, 모델 유지"]
    Person -->|제안 Edge 선택| Review["검토 탭: 배치 준비"]
    Review -->|준비 파일과 명령 제공| Terminal["사람의 터미널"]
    Terminal -->|승인·적용| Apply
    Person -->|적용된 변경 선택| Deferred["사후 검토"]
    Deferred -->|수락| Keep["검토 기록 저장, 모델 유지"]
    Deferred -->|되돌리기 요청 준비| Pending
```

### 승인 대기 요청

`design/`에서 준비된 요청을 찾습니다. 검토 패널에는 바뀔 내용, 승인 이유, 영향과 경고가 나옵니다.
승인 기록은 요청의 `requestHash`에 묶이고 Core가 적용 직전에 다시 확인합니다.
패널을 연 뒤 요청이나 모델이 바뀌면 다시 검토해야 합니다.

중요 값(`content.x-important`)을 깨는 변경도 여기서 사람이 결정할 수 있습니다.
골격 변경이나 승인 정책 완화의 사람 승인은 터미널에서 처리합니다. 유효한 AI 범위가 `all`이면 호스트는
사람의 GUI를 대신 조작하지 않고 CLI의 AI 결정 경로를 사용합니다.
repair·영구 삭제·복구도 각각의 CLI 절차를 사용합니다.
거부 기록은 지우거나 덮어쓰지 않습니다. 다시 제안할 때는 새 Proposal 이름을 사용합니다.

### 제안 관계 검토 배치

“저장 API가 이 규칙에 의존한다”는 관계가 아직 suggested라면 근거를 읽고 결정 트레이에 담습니다.
배치 준비는 Proposal → compile → prepare까지만 실행합니다.
카드가 보여 주는 터미널 명령으로 승인·적용해야 실제 Edge가 바뀝니다.

### 사후 검토

loop 모드에서 먼저 적용한 변경을 검토합니다. 수락은 검토 기록만 남깁니다.
되돌리기는 `design/rollback-….prepared.json`을 준비하고 승인 대기 카드로 넘깁니다.
뒤의 변경이 같은 레코드를 고쳤다면 rollback 준비가 막힐 수 있습니다.

## 승인·적용 처리

```mermaid
sequenceDiagram
    actor Person as 사람
    participant Browser as 브라우저
    participant Server as gui/server.py
    participant Decision as gui/approve.py
    participant Core as Core
    Person->>Browser: 검토 후 승인하고 적용
    Browser->>Server: 토큰과 requestHash를 담은 POST
    Server->>Server: 요청 출처·토큰 확인, 쓰기 gate 획득
    Server->>Decision: apply_pending
    Decision->>Decision: 요청·결정 기록 확인
    Decision->>Core: apply_changeset
    Core->>Core: 현재 모델 재검사, 저널 기록, 적용
    Core-->>Browser: 결과
    Browser-->>Person: 화면 다시 읽기
```

브라우저는 설계 파일을 직접 쓰지 않습니다. GUI와 CLI는 같은 승인·적용 함수를 사용합니다.
브라우저 탭이 보일 때 상태를 주기적으로 확인하고, 모델 변경이 감지되면 새로고침을 안내합니다.

개발자가 알아야 할 서버 경계는 다음과 같습니다.

- loopback 주소만 사용하고 Host·Origin·Sec-Fetch-Site와 실행마다 만든 토큰을 검사합니다.
- `CORE_GATE`가 서버 안의 Core 호출을 순서대로 처리합니다. 결정·검토 쓰기는 `WRITE_GATE`도 먼저 잡습니다.
- 검토 배치 3개, 승인 대기 2개, 사후 검토 2개로 조건부 쓰기 POST 라우트는 7개입니다.
- `--read-only`는 이 7개를 라우트에서 뺍니다. 문서 저장 `POST /api/export`는 남습니다.
- 같은 사용자 권한의 로컬 프로세스를 막는 보안 경계는 아닙니다.

정확한 요청·응답과 오류 코드는 [GUI 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/gui.md)에 있습니다.

## 작업 파일과 출력

| 위치 | 내용 | 역할 |
| --- | --- | --- |
| `design/NAME.approval.json` | 승인 대기 요청의 승인·거부 기록 | 결정 기록 |
| `design/gui/<session>/` | 검토 배치의 proposal·plan·prepared·session | 작업 파일 |
| `design/gui/defers/` | 제안 관계의 보류·보류 해제 | 작업 파일 |
| `design/rollback-….prepared.json` | 사후 검토에서 준비한 되돌리기 요청 | 적용 전 요청 |
| `design/docs/` | 저장한 문서·보고서와 `.exports.json` 색인 | 출력 사본 |
| `.inspan/model/` | 실제 Node·Edge·View·Artifact | 설계 원본 |

`--work-dir`와 `--export-dir`로 작업·저장 폴더를 바꿀 수 있습니다.
저장한 문서는 사본이므로 모델이 바뀐 뒤 최신 내용이 필요하면 다시 출력합니다.
등록된 생성 문서는 별도 기준선과 `docs` 게이트를 사용하므로 편집 전에 [생성 문서 가이드](generated-docs.md)를 확인합니다.

## 화면별 구현 파일

아래 파일은 `src/inspan/` 아래에 있습니다. 표의 링크로 실제 구현을 열 수 있습니다.

| 화면·동작 | 서버 파일·API | 브라우저 파일·연결 | 변경할 때 볼 것 |
| --- | --- | --- | --- |
| 실행·보안·라우트 | [gui/server.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/server.py) `App.routes`, `serve` | [api.mjs](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/static/api.mjs) | 토큰, read-only, busy 오류 |
| 모델 읽기·캐시 | [gui/api.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/api.py) `GuiContext` | [app.mjs](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/static/app.mjs), `wiring.mjs` | 응답 구조와 화면 새로고침 |
| 연결·검색·상세 | [gui/focus.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/focus.py), `find.py`, `lens.py`, `reach.py`, `search.py` | `focus*.mjs`, `find.mjs`, `detail.mjs` | 목록 자르기, 선택과 탐색 |
| 승인 대기 | [gui/pending.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/pending.py), [gui/approve.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/approve.py) `item_payload`, `apply_pending`, `reject_pending` | [pending-review.mjs](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/static/pending-review.mjs), `pending.mjs` | 요청 해시, 결정 자리, Core 승인 |
| 사후 검토 | [gui/deferred.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/deferred.py) `accept_deferred`, `rollback_deferred` | `pending.mjs` | 수락 기록, rollback 준비와 적용 구분 |
| 관계 검토 배치 | [gui/review.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/review.py), [gui/sessions.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/sessions.py) | `review*.mjs` | compile·prepare까지만 실행하는 경계 |
| 전체 플로우·남은 일 | [gui/overview.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/overview.py) | `overview.mjs`, `open-items.mjs`, `harness.mjs` | Core 집계와 담당 주체 |
| 구조·업무 단계 | [gui/structure.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/structure.py), [gui/steps.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/steps.py) | `structure.mjs`, `steps.mjs` | 그래프 배치와 단계 선택 |
| 문서 저장 | [gui/export.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/export.py) | `docs.mjs` | View·보고서 렌더, 저장본의 현재성 |
| 문구·색·공통 UI | [strings.ko.mjs](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/static/strings.ko.mjs), `strings.en.mjs`, [palette.json](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/palette.json) | `i18n.mjs`, `tokens.css`, `app.css` | 한·영 키 일치, 생성 색 토큰, 대비 |

전체 브라우저 모듈 목록은 [아키텍처 파일 색인](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md#62-gui-패키지와-정적-파일)에 있습니다.

## GUI 변경 검증

- 서버·응답·승인은 `tests/test_gui_*.py`에서 관련 모듈을 고릅니다.
- 브라우저 동작은 `src/inspan/gui/static/tests/*.test.mjs`로 확인합니다.
- 색을 바꾸면 `palette.json`에서 생성한 토큰도 검사합니다. `tokens.css`는 직접 고치지 않습니다.
- API를 바꾸면 Python 테스트와 브라우저 계약 표본을 함께 확인합니다.

```bash
node --test "src/inspan/gui/static/tests/*.test.mjs"
.venv/bin/python tools/build_tokens.py --check
```

검사 범위와 실행 방법은 [테스트 안내](https://github.com/hypeup-labs/inspan/blob/main/tests/README.md), 화면별 계약은 [GUI 문서](https://github.com/hypeup-labs/inspan/blob/main/docs/gui.md)를 따릅니다.
