# 설계 점검 보고서 (`design-status`)

`inspan report design-status`는 지금 설계의 **상태**를 한 문서로 낸다. [View 문서](view-renderer.md)가 설계 내용이라면
이 보고서는 구조 검증·관계·파급 범위·품질 신호·구현 연결·테스트 근거·최근 변경·남은 일이다. GUI의 문서·보고서 화면도
같은 Core 함수(`report.renderer.render_report`)를 부르므로 같은 옵션이면 같은 문서가 나온다(생성 시각만 다르다).

```bash
inspan report design-status --project /path/to/app                       # stdout JSON (content 포함), 영어
inspan report design-status --project /path/to/app --lang ko             # 한국어 보고서
inspan report design-status --project /path/to/app --format html --out status.html
inspan report design-status --project /path/to/app --top-impact 5 --recent 10 --diagram summary --no-drift
```

문구는 `report/text.py`의 언어별 표에서 온다. 기본은 영어(`--lang en`)이고 `--lang ko`는 한국어다. 숫자·섹션 순서는 언어와
무관하며 언어는 `sourceHash`에 들어간다(같은 모델이라도 언어가 다르면 다른 문서다). 모델 텍스트는 번역하지 않는다.
6절 품질 메시지는 규칙 ID별 문장(`TEXT[lang]['ruleMessages']`)으로 바꾼다. Core 영어 메시지에 든 값(감시·연결 경로, 대상
Node, 관계, type·레이어)은 finding의 `targetId`·`path`로 같은 스냅샷의 대상 레코드에서 읽어 채운다. 표에
없는 규칙, 값을 읽지 못한 finding, 영어 보고서는 Core 메시지를 그대로 쓴다. 그 밖의 Core 기계용 문자열(구조 검증 오류, 깨진 레코드 원인, drift를 못 읽은 이유, `warnings`)은
[출력 언어 정책](contracts.md)에 따라 영어 원문으로 둔다.

`--out`은 `inspan render`와 같은 규칙이다. 새 파일만 만들고(기존 파일·링크·`.inspan`·잠금 파일·`.git` 거부),
본문은 파일에만 쓰며 stdout에는 `content`를 뺀 메타데이터와 `contentOmitted: true`, `contentBytes`, `outputPath`를 낸다.

## 결과

```python
render_report(project, kind='design-status', format='markdown',
              options={'topImpact': 10, 'recentChanges': 20, 'drift': True, 'diagram': 'auto', 'lang': 'en'})
-> {'kind': 'design_report', 'report': 'design-status', 'format', 'generatedAt', 'snapshotHash', 'sourceHash',
    'options',        # 실제로 쓴 값. diagram은 auto가 고른 full/summary/none
    'validation': {'structural': 'passed'|'failed', 'semantic': 'unverified', 'implementation': 'unverified'},
    'warnings',       # 읽을 수 없는 기록, drift를 못 읽은 이유 등. 보고서는 그래도 낸다
    'content'}
```

- 한 번의 `project_access(mode='read')` 안에서 스냅샷을 읽고 모든 섹션을 계산한다. 안쪽 Core 조회(drift, 관찰,
  테스트 실행, 영향 검토, 이력)는 같은 읽기 잠금을 다시 쓰므로 그동안 쓰기가 끼어들지 않는다. 쓰기 중이면 `STORE_BUSY`,
  미완료 저널이 있으면 `RECOVERY_REQUIRED`로 출력하지 않는다.
- `sourceHash`는 생성 시각을 뺀 보고서 데이터 전체(스냅샷 해시, 옵션, 관찰·drift·테스트 실행·남은 일·이력 수치)의 해시다.
  꺼진 남은 일 범주(managed가 아닌 프로젝트의 `coverage`, `content.checks`가 없는 프로젝트의 `rules` 등 `status: off`)는 문서에도 해시에도 넣지 않는다.
  View 문서와 달리 **모델의 어떤 변경에도** 바뀌고, 관찰 상태나 기록이 바뀌어도 바뀐다. GUI는 이 값으로 저장한 파일이
  모델보다 뒤처졌는지 표시한다.
- 구조 검증 오류가 있어도 보고서는 낸다. 오류는 1절에 나오고 6절(품질)은 `not_checked`가 된다.

## 섹션

빈 섹션도 제목과 "해당 없음"을 남겨 0과 누락을 구분한다. Markdown과 HTML은 같은 블록에서 만들어 섹션·순서·숫자가 같다.

| # | 섹션 | 출처 |
| --- | --- | --- |
| 1 | 개요 | 설정, snapshotHash, Node/Edge/View/Artifact 수, 구조 검증, 구현 레이어의 implements·L6 verifies 수 |
| 2 | 전체 다이어그램 | `graph_layout.layout()` 좌표. HTML은 inline SVG, Markdown은 Mermaid |
| 3 | 레이어 구성 | 레이어별 Node 수·lifecycle 분포·다른 레이어와 잇는 confirmed 관계 수, 레이어별 Node 목록(문서 안 링크 대상) |
| 4 | 관계 상태 | type×status 표, watchPaths 지정 비율, 연결 없는 Node, suggested Edge, confirmed 의존 순환 |
| 5 | 변경 파급 범위 | 모든 Node의 `impact` 후보 수 상위 N(후보 수·최대 depth), 초과분은 "외 M개" |
| 6 | 설계 품질 | `quality` findings(심각도·규칙·대상·메시지), content 스키마 없는 Node 수 |
| 7 | 구현 연결 | 등록 파일·단위 수, Node별 implements/verifies 파일(`condition` 파일 제외. managed 프로젝트는 confirmed 연결만), 파일별 관찰 상태, drift 항목, 단위 확인 결과(찾음·못 찾음·확인 안 함·미선언 후보 수). 파일 표는 `current`·`unobserved`를 개수로만 세고 나머지 상태만 나열한다. drift 표는 `unobserved`를 다시 나열하지 않는다. 두 표 모두 50행까지, 초과분은 "외 M개"(전체는 `inspan drift --details`) |
| 8 | 테스트 근거 | L6 Node별 최신 실행(결과·freshness·finishedAt·명령), 기록이 없으면 "실행 기록 없음" |
| 9 | 최근 변경 | `log`의 최근 N건(createdAt·status·실행 상태·대상·reason·approvedBy·ChangeSet) |
| 10 | 남은 일 | [`inspan open-items`](open-items.md)와 같은 집계: 처리할 일 합계와 목록은 `decisions`를 빼고, AI 활동 알림은 전체·주의·일반 수와 주의 기록 앞 5개를 별도 표시한다. 중요한 변경의 전후 값·이유·근거는 제한된 미리보기이며 전체 기록은 `inspan decisions`로 읽는다. 기록을 읽지 못하면 확인 안 함으로 남긴다. 작업 분류마다 수(확인하지 않은 분류는 그 까닭), 항목마다 ChangeSet·대상·상태·다음 명령. 50행까지, 초과분은 "외 M개"(전체는 `inspan open-items`). 명령에는 `--project`가 없다. `--no-drift`면 구현 확인 분류와 managed 프로젝트의 코드 연결 범위(`coverage`) 분류는 확인 안 함(`DISABLED`)이고 Git을 읽지 않는다. managed가 아닌 프로젝트의 `coverage`와 규칙 검사가 없는 프로젝트의 `rules`(꺼짐)는 싣지 않는다. `rules` 행의 상태는 `KEY CHECK_ID: L<줄>`(앞 5줄)이다 |
| 11 | 확인되지 않은 것 | 구조 검증만 통과, 의미·구현 미확인, 연결·테스트 기록은 세션 보고(`session_reported`) |

6절의 `node.open_conflict`·`node.conflict_like_note`와 10절의 `conflicts` 분류는 [충돌 기록](content-schemas.md#충돌-기록-x-conflicts)을 보인다.
집계(`design_overview.collect`)는 열린 충돌 기록이 있을 때만 `checks.openConflicts`(항목 수)와 `conflicts.nodes`(가리키는 Node)를 싣는다.

## 다이어그램

- `--diagram auto`(기본)는 Node가 40개 이하이고 한 열이 60개를 넘지 않으면 전체 그림, 아니면 **레이어 간 집계 그림**을
  그린다. 집계 그림은 레이어 상자를 한 줄에 놓고 confirmed 관계를 직각 연결선으로 잇는다. 왼쪽 레이어에 기대는 관계는
  줄 위, 반대 방향은 줄 아래로 지나고, 선 굵기와 라벨이 관계 수다. `full`·`summary`·`none`으로 강제할 수 있다.
- 연결선은 모두 수평·수직 구간과 둥근 모서리로만 그린다(곡선·사선 없음). 전체 그림의 Edge는 출발 Node 옆면에서 수평으로
  나와 도착 열 바로 앞 틈에서 수직으로 꺾여 들어가며, 같은 틈을 지나는 Edge는 8px 간격의 서로 다른 차선을 쓴다.
- HTML SVG는 Node마다 `<a href="#node-…">`로 3절의 해당 행에 연결하고 `<title>`에 전체 제목을 둔다. 색은 class와
  문서 `<style>`의 토큰(`var(--layer-k)`)으로만 지정하며 SVG에 색 리터럴이 없다. 라이트·다크·인쇄(라이트 고정)를 같은 규칙으로 따른다.
- Mermaid는 `graph LR`에 레이어별 `subgraph`, Edge type별 화살표(`-->` depends_on, `==>` implements, `--o` verifies,
  `-.->` constrained_by, `---` related_to)를 쓰고 confirmed가 아니면 `|suggested|`처럼 라벨을 단다. 좌표는 없고 열 순서만 같다.
  집계 그림은 레이어 상자 사이를 confirmed 관계 수를 라벨로 단 `-->`로 잇는다.
  라벨의 `#`·`"`·`<`·`>`·백틱은 Mermaid 엔티티로 바꾼다.

## escape와 외부 요청

HTML은 모든 모델 문자열을 escape하고 스크립트·외부 파일·폰트를 쓰지 않는다(meta CSP `default-src 'none'; style-src
'unsafe-inline'; base-uri 'none'; form-action 'none'`). Markdown은 View 렌더러와 같은 escape로 표·헤더·링크 문법 탈출을 막는다. 코드·ID는 백틱 안에 둔다.

## 성능

1,000 Node 합성 그래프에서 보고서 생성은 0.4–0.75초, HTML은 약 450–480 KB(집계 그림),
전체 그림을 강제하면 약 860 KB다. 큰 프로젝트는 기본값(auto)을 쓴다.

## 추정 설계 표시

estimate Node는 lifecycle과 별도로 추정 배지로 구분한다. 설계 상태 그래프에는 점선·사선 표식과 해당 범례를 둔다.
추정이 없는 View의 렌더링에는 이 표식을 추가하지 않는다. `open-items`의 모델 질문·estimates·scan·drafts·migration도
공통 범주와 상태를 사용한다. 의미와 작업 절차는 [스캔 설계 계약](scan-workflow.md)을 따른다.
