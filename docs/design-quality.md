# 설계 품질 점검

설계 품질 경고를 읽기 전용 Core API와 CLI로 제공한다.
Config/Node/Edge/ChangeSet 스키마와 승인·Apply·복구 정책에는 영향을 주지 않는다.

## 범위와 선택 근거

`check_snapshot`(`validate_documents`)은 스키마·참조 등 기존 검증을, ContentValidator는 선택된 작성 규칙을
이미 검사한다. 이를 먼저 재사용하고 정상적으로 읽을 수 있는 모델에서 품질 신호를 계산한다.
보고는 검토 후보이며, 근거의 설득력·업무상 연결 완전성·실제 코드 정확성을 판정하지 않는다.

경고를 Apply 차단 조건이나 점수로 만들면 기존 승인 강도·복구 계약에 영향을 주므로 그렇게
하지 않는다. 자동 수정·경고 무시 기록·사용자 정의 규칙·Config 설정도 없다.
읽기 전용 분석 모듈 하나와 기존 CLI 진입점이며 별도 저장소·의존성은 없다.
Node `summary` 유무·길이와 원문 복사는 품질 규칙이 아니라 Proposal 사전 검사 경고다
([사전 검사 계약](proposal-compiler.md#사전-검사-계약)). 요약 없는 기존 Node는 여기서 보고하지 않는다.

## 경고 기준

| ruleId | severity | 확인하는 사실 | 해석의 한계 |
| --- | --- | --- | --- |
| `node.unconnected` | warning | 활성 Node 사이의 Edge(confirmed/suggested)와 해당 Node의 confirmed Artifact binding이 모두 없음 | related_to도 연결로 센다. View 배치·rejected 관계·suggested binding은 연결로 세지 않는다. 독립 Node가 잘못됐다는 뜻은 아니다. |
| `node.suggested_only` | info | 활성 Node 사이의 suggested Edge만 있고 confirmed Edge·confirmed Artifact binding이 없음 | Modeling 지침대로 추론 관계를 suggested로 둔 정상 Proposal의 결과다. 확정 대기 신호이며 경고가 아니다. `update_edge`로 confirmed 전환 후 사라진다. |
| `node.unknown_type` | warning | Node `type`이 [권장 타입 카탈로그](../schemas/v0.0.1/type-catalog.json)의 해당 레이어 목록에 없음 | 카탈로그는 권장 어휘다. Core·Compiler·Apply는 카탈로그 밖 type을 거부하지 않으며 기존 데이터도 그대로 유효하다. 같은 책임을 다른 표기로 만드는 분기를 검토하라는 신호다. |
| `edge.reason_blank` | warning | 활성 Node 사이의 confirmed/suggested Edge reason이 공백뿐임 | 짧은 근거를 무조건 나쁘다고 판단하지 않는다. Artifact 근거 공백은 기존 스키마 오류이므로 중복 경고하지 않는다. |
| `edge.watch_path_missing` | warning | 활성 Node 사이의 confirmed/suggested Edge watchPaths 항목이 `to` Node에서 해석되지 않음 | 저장 방향 A→B에서 B를 확인한다. 미래 필드를 의도했을 수 있으므로 오류로 승격하지 않는다. |
| `artifact.binding_overlap` | warning | 같은 Artifact에서 한 Node가 같은 relation으로 파일 전체 binding과 unit·`nodePath` binding을 함께 가짐 | 좁은 binding이 맞으면 넓은 쪽을 지우라는 신호다. 어느 쪽이 정확한지는 판단하지 않는다. |
| `artifact.node_path_missing` | warning | binding의 `nodePath`가 해당 Node에서 해석되지 않음 | Node 수정 후 경로가 옮겨졌을 수 있다. Node 자체가 모델에 없으면 이 규칙으로 보고하지 않는다. |
| `artifact.broad_file` | info | 한 파일이 unit 없이 활성 Node 5개 초과에 confirmed binding으로 묶임 | 변경이 어느 설계에 닿는지 보이지 않는다는 신호다. 파일이 실제로 여러 책임을 지는 경우도 있다. |
| `node.broad_binding` | info | 활성 Node 하나에 한 relation으로 파일 전체(unit·`nodePath` 없이) 묶인 파일이 50개를 넘고(confirmed와 suggested를 함께 센다), 그 Node에 `content.appliesTo`가 없음 | 연결이 볼 곳을 좁혀 주지 못한다는 신호다. 여러 파일이 함께 따르는 규칙이면 L5 규칙의 `appliesTo`로 범위를 적고 판정(`follows`·`deviates`)만 연결으로 남기고, 아니면 파일을 더 좁은 Node에 묶으라는 제안이다. 연결을 지우라는 뜻은 아니다. 범위를 적은 Node의 연결은 그 범위의 판정이라 세지 않는다. |
| `node.open_conflict` | warning | 활성 Node의 `content.x-conflicts`에 `open` 항목이 있음(항목마다 하나, path는 `/content/x-conflicts/<i>`, nodeIds는 기준 Node와 `nodeIds` 중 살아 있는 Node) | 어느 해석이 맞는지는 판단하지 않는다. 사람이 정하고 그 결정으로 항목을 닫으라는 신호다. [충돌 기록](content-schemas.md#충돌-기록-x-conflicts) |
| `node.conflict_like_note` | info | `x-conflicts`가 아닌 `x-*` 키 이름이 충돌 메모처럼 보임(`x-conflict…`, `x-contradict…`, `x-disput…`, `x-otherReading…`, `x-alternativeReading…`, `x-supersed…`, `x-staleDoc…`) | 이름만 본다. 그런 키는 open-items와 읽기 명령이 보지 못하므로 `x-conflicts` 항목으로 옮기라는 제안이다. |

보고의 `summary`에 활성 Node 사이의 confirmed/suggested Edge 수와 severity별 finding 수를 넣어
Edge 확정 작업의 우선순위 신호로 쓴다.
`node.broad_binding`(내림)과 `artifact.broad_file`(올림)은 연결 강도를 상황에 맞게 오르내리게 하는 두 신호다
([코드 연결 계획](code-linking.md)의 「연결 강도」). 카탈로그 파일은 레이어별 권장 type 배열이며 Schema 검증에 쓰지 않는다.

활성 Node는 live 모델의 draft/review/approved Node다. deprecated·휴지통·소거된 Node는
품질 검사 대상에서 제외한다. deprecated Node만 연결된 경우 활성 연결로 세지 않는다.
Artifact는 등록 정보만 읽고 앱 파일은 열거나 실행하지 않는다.

인수 조건은 품질 규칙이 아니다. 선택한 Content Schema(L2·L6 기본 `core.acceptance-criteria`)가 요구하는 인수 조건이
없으면 구조 오류이고, 품질 보고는 그 오류를 그대로 반환한다(`not_checked`).

## API와 출력

```bash
inspan quality --project /path/to/project
inspan quality --project /path/to/project --node n_REPLACE_WITH_ACTUAL_ID
```

Core 진입점은 `inspect_quality(project, node_id=None)`, 메모리 스냅샷 진입점은
`quality_documents(snapshot, node_id=None)`다. CLI가 규칙을 중복 구현하지 않는다.
Node 필터는 전체 그래프를 검사한 후 출력 대상만 한정한다. 다른 Node와의 연결을 잘라서
잘못된 고립 경고를 만들지 않는다. ID 형식 오류는 먼저 거부한다. 모델의 구조 오류가 있으면
품질 검사를 중단하고 구조 오류를 우선 반환한다. 유효한 모델에서 필터의 Node가 없으면 입력 오류로 거부한다.

보고에는 `kind: quality_report`, `ruleSetVersion`, 검사 입력 `basisHash`, 대상/제외 Node ID,
기존 validation errors/warnings, findings, `summary`가 들어간다. 각 finding은 ruleId,
severity(warning 또는 info), entity/targetId/revision, JSON Pointer, 관련 nodeIds, 메시지, 검토 제안을 담는다.
`summary`는 `confirmedEdgeCount`·`suggestedEdgeCount`(활성 Node 사이, rejected 제외, Node 필터와 무관한 전체 값)와
`findingCounts.warning/info`(출력된 finding 기준)다.
같은 스냅샷과 규칙은 정렬된 동일 결과를 반환하며 시간·임의 ID를 넣지 않는다.

`status: reported`는 검사를 실행했다는 뜻이며 품질 합격을 뜻하지 않는다. 구조 오류가 있으면
`not_checked`, findings는 빈 목록이고 오류를 반환한다. `brokenRecordCount`(읽을 수 없는 모델 파일 수)와 `reason`도 담는다.
`reason`은 깨진 파일이 있으면 `inspan repair --check`, 없으면 `inspan validate`를 안내한다. 유효한 부분집합으로 계산하지 않는다([복구](repair.md)). 의미·구현 검증은 항상 unverified다.
CLI 종료 코드는 보고 성공(경고 포함) 0, 구조 오류로 미검사 1, 잘못된 입력/잠금/복구 필요 2다.
기존 validate가 순환 관계 등을 warnings로 분류한 결과도 그대로 보존한다. 이 보고는 실행할
ChangeSet의 사전 조건과 더 엄격한 Apply 검사를 대신하지 않는다.

보고를 저장하거나 승인 요청·검토 이력에 끼워 넣지 않는다. 따라서 품질 조회 전후 동일한
prepare 요청·승인·저널·검토 최신성을 유지한다. 모델 변경 후에는 조회를 다시 실행한다.
`basisHash`는 읽은 Core 스냅샷을 식별하며 앱 파일·검증 실행·승인을 증명하지 않는다.

## 테스트와 실행 순서

```text
project_access → read_snapshot       잠금/미완료 트랜잭션 차단, 쓰기 없음
                 ↓
check_snapshot                      기존 구조 오류 → not_checked / 코드 1
                 ↓
ModelQuery.from_snapshot            전체 연결 인덱스 → Node 필터는 출력에만 적용
                 ↓
품질 규칙 16종                      상태/타입/카탈로그/배열/JSON Pointer 경계
                 ↓
정렬된 보고                         API/CLI/출력 Schema 일치, warning은 코드 0
```

- 단위: 빈 모델, 각 규칙 양성/음성, 레이어·타입 경계, 숫자/false/빈 문자열/공백 목록,
  confirmed/suggested/rejected·related_to·deprecated, View/Artifact 차이,
  JSON Pointer root/이스케이프/배열/0과 01/없는 경로, `to` 방향.
- 연결: 조회 전후 전체 파일·prepare 요청 보존, 경고 있어도 기존 정책의 Apply 가능,
  연결/필드 수정 후 재조회·rollback 후 복귀, 복원/소거 후 live 범위, 미완료 저널·잠금 차단.
- CLI: 전체/Node 필터, 경고 코드 0·기존 구조 오류 코드 1·없는 Node 코드 2,
  TodoList 시나리오 인식, source와 설치 wheel에서 동일 출력 계약.
- 회귀: 기존 전체 테스트와 설치 CLI/Adapter, fixture는 읽기 또는 임시 복사본만 사용.

규칙은 Node·Edge·binding과 content 크기에 대해 선형으로 순회하고 출력 정렬을 추가한다.
전체 모델을 반복해서 각 Node마다 탐색하거나 전역 캐시를 도입하지 않는다.
Linux·macOS·Windows 검증은 [CI](../.github/workflows/core.yml)가 한다.

## 스캔 골격의 품질

골격의 중복 제목·채움 초과·용어 사용 등은 결정적인 구조·어휘 진단이다. 이관 설정은 지정 품질 규칙별 개수에 cutover 한도를 적용한다. 이 진단만으로 의미가 맞거나 코드 이관이 완성됐다고 판정하지 않는다. [골격과 감사](scan-workflow.md)를 함께 본다.

골격이 있을 때 다음 규칙을 함께 계산한다.

| ruleId | 의미 |
| --- | --- |
| `node.duplicate_title` | 같은 레이어·같거나 알 수 없는 영역의 정규화 제목 중복 |
| `node.term_avoided` | 골격이 피하도록 지정한 용어가 title·summary에 있음 |
| `node.outside_skeleton` | L2–L6 Node가 plan slot에 속하지 않음(info) |
| `skeleton.unfilled` | plan slot을 채우는 live Node가 없음(info) |
| `skeleton.slot_overfilled` | 하나만 허용하는 slot을 여러 live Node가 채움 |
