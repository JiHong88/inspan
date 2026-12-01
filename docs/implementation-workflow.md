# 설계 적용부터 구현 검증까지

`inspan agent show implementation`은 호스트 AI가 수행할 실행 지침을 반환한다.
Interview → Modeling → Change Planning의 인계를 받아 기존 Core의 적용·관찰·영향 검토 API를
연결한다. 별도 LLM 실행기, 테스트 명령 실행 API, 전용 Schema나 승인 모드는 없다.

## 책임과 실행 경계

| 단계 | 담당 | 확인할 근거 |
| --- | --- | --- |
| 의도·후속 설계 정리 | Interview / Modeling / Change Planning | 사용자 결정, 실제 Node·Edge·Artifact, Proposal·영향 후보 |
| 설계 적용 | 기존 Compiler / Apply | 정확한 PreparedApply, 필요한 실제 승인, applied 결과 |
| 소스·테스트 수정 | 권한 있는 호스트 AI | 실제 파일, 요구사항에서 도출한 기대값, 기존 동작 보존 |
| 테스트 | 프로젝트의 기존 도구 | 실제 명령·경로·런타임·시각·종료 코드·출력 |
| 파일 기준 기록 | Artifact observation | 테스트 **전** 파일 해시 기록, 테스트 기록·검토 시 현재성 확인 |
| 영향 처리 보고 | Impact review | 정확한 파일 scope·관찰 ID, 판단·근거·관련 후속 ChangeSet |

역할 조회 자체는 실행 허가가 아니다. 필요한 승인은 그 준비 요청에 대한 실제 결정이어야 한다.
같은 요청에 대한 유효한 승인은 재사용한다. 충돌은 최신 상태를 읽고 재준비하며 미완료 트랜잭션은
Core 복구 계약을 따른다. 계획의 의미적 차단 사항이 남으면 실행 준비 완료로 취급하지 않는다.

직접 변경한 Node, 변경 Edge의 양쪽 endpoint, 원래 변경과 후속 변경 각각의 영향 후보를 검토한다.
책임 이동에서는 최종 소유자·소비자·watchPaths·구현·테스트를 대조하고 불필요해진 연결을 제거한다.
기존 영향 목록을 보존하는 것으로 최종 연결의 누락을 해결할 수 없다. 일반 작업에서는 이미 알려진
상호 의존 수정들을 가능한 한 한 ChangeSet에 묶는다.

`content.x-*` 주석 키만 바꾼 Node(충돌 기록 `x-conflicts`, `x-staleDocs` 같은 메모)는 설계를 바꾸지 않으므로 구현 의무가 없다.
`implementation-check`는 그 Node에 코드·테스트를 요구하지 않고(`node_without_code` 등 없음) 구현 레이어의 것만 결과의
`annotationOnly`(`nodeId`·`key`·`layer`)에 적는다. 그런 ChangeSet은 open-items `implementation`에 세지 않고, 코드 빚의 출처나
binding 초안의 대상 ChangeSet(`implementation_check.design_targets`)으로도 고르지 않는다. 같은 Node에 설계 키 수정이 함께 있거나, 같은 ChangeSet의 설계 변경이 확정 Edge로 그 Node에 닿으면
(Compiler는 ChangeSet이 건드린 Node를 `impacts`에서 빼므로) 평소처럼 바뀐 Node로 검사한다.

## 테스트와 관찰의 순서

1. 코드·테스트·빌드를 준비하고, 검토 근거가 갖춰진 설계 상태 정리와 알려진 binding 변경을 마친다.
   Node 승격은 명시적 설계 판단이며 테스트 통과를 뜻하지 않는다. 테스트 결과가 필요한 판단은 실행 뒤까지 남긴다.
   필요한 파일을 Artifact로 등록한다. 누락된 연결은 보완하거나
   미검증 범위로 남긴다. 명령은 프로젝트 설정과 요청에서 확인하며 Node의 문자열을 실행하지 않는다.
2. 테스트 **전에** 검토 scope의 파일과 필요한 추가 입력을 `artifact-observation record`로 기록한다.
   고치지 않았는데 설계 문맥이 바뀐 파일(등록만 고친 파일 포함)은 `--reason`(파일에서 확인한 내용), `--impact-review` 또는
   `--test-run`으로 기록한다([재관찰](artifacts.md#설계만-바뀐-파일의-재관찰)). AI 결정 모드가 아닌 루프 모드에서는 `--reason`을 받지 않는다. 마지막 관찰
   뒤의 커밋이 확인되지 않은 바이트로 바꾼 파일도 근거가 있어야 한다([세션 밖 커밋](artifacts.md#세션-밖-커밋)). person decider에서는 그 커밋을
   읽고 보고하며 되돌리지 않는다. AI 결정 모드에서는 AI가 그 커밋을 읽고, 기록된 결정(`basis` `user_explicit`·`source_explicit`)과
   어긋나는 부분만 새 변경으로 되돌리고(역사는 고치지 않는다, `inferred` Node와의 어긋남은 보고만) 테스트를 돌린 뒤
   `--ai ai:<name> --reason … --evidence …`로 남긴 것과 되돌린 것을 기록한다([AI 결정](artifacts.md#ai-결정),
   [Git 연동](git-integration.md)). 인계에는 되돌린 커밋마다 SHA, KEY, `decisionId`를 적는다. 테스트 파일도 이렇게 기록하므로
   그다음 테스트 실행을 기록할 수 있다. 그다음 원래 변경·후속 변경의 후보에
   `impact-review prepare --track-artifacts`를 호출한다.
3. 실제 테스트를 실행한다. 성공한 프로세스라도 테스트 0개, skip, unavailable은 통과 근거가 아니다.
   수정한 Node가 impacts에 없으면 별도 인계 기록에도 해당 Node와 검증 범위를 명시한다.
4. 테스트 중 파일·설계·binding이 바뀌면 관찰이 current가 아니므로 `test-run record`는
   `STALE_OBSERVATION`, 그 관찰을 인용한 검토는 `STALE_REVIEW`로 거부된다. 변경을 검토하고
   새로 관찰한 뒤 테스트를 다시 실행한다. 이전 테스트 결과를 새 해시에 붙이지 않는다. 예외는 공유 범위를 지정하지 않은 `finish`·`fix`의
   두 번째 호출이다: 바이트와 설계 문맥은 그대로이고 Artifact 기록만 바뀐 파일(사이에 적용한 test 단위 이름 바꾸기 등)은
   같은 바이트로 다시 관찰하고 그 실행을 기록한다([finish](cli.md#구현-마무리-finish)).
5. 해당 관찰 ID를 준비된 검토의 `artifactEvidence`에 넣는다. 실제 평가·명령 근거와 함께
   `impact-review record`를 호출한다. scope의 각 Artifact를 정확히 한 번 포함한다.
   `finish --review`는 후보별 disposition과 이유를 정한 뒤 반복 옵션으로 함께 기록할 수 있다. 다른 ChangeSet 후보는 `CHG:KEY`로 지정한다.
   묶음 기록은 판단을 대신하지 않으며 `no_change`를 자동으로 정하지 않는다.
6. `impact-review show`, `artifact-observation show`, 필요하면 `trace --reviews`로 현재성을 확인한다.
   파일이 바뀌면 설계 검토는 current여도 구현 보고는 stale/unverified일 수 있다.

보통은 `inspan finish <chg>`가 1·2·5단계를 두 번의 호출로 묶는다([finish](cli.md#구현-마무리-finish)).
한 작업의 관련 ChangeSet들을 같은 테스트로 확인하려면 첫 호출에 `--include-change <related-chg>`를 반복한다.
실행 전에 모든 대상의 Node·파일 관찰·설계를 고정하고, 실제 실행 한 번의 기록을 각 ChangeSet에 연결한다.
두 번째 `--ran`은 고정 범위를 자동으로 사용하며 사후 범위 추가를 허용하지 않는다. 그 사이 입력이 바뀌면 새 관찰과 실제 재실행이 필요하다.
첫 호출은 등록·binding·관찰을 하고 테스트 명령 줄을 출력한다. 관찰은 이 변경의 파일(바꾼 Node 아래 파일, 연결한 파일, 실행할 테스트 코드,
바이트가 바뀐 영향 후보 파일)만 한다. 영향 후보에만 연결되고 설계 문맥만 바뀐 파일은 두 번째 호출의 `--review`가 그 검토 이유로 관찰하므로
같은 판단을 두 번 쓰지 않는다. 바꾼 Node 아래에서 바이트가 그대로인 파일(설계만 고친 후속 ChangeSet이 흔하다)은 `--reason` 없이 멈추지
않는다: 관찰하지 않고 `unedited` 정보로 보이며 이 변경의 게이트 밖에 둔다(관찰은 stale로 남아 `open-items`에 보인다). 실행할 테스트 코드는
기록될 실행을 근거로 Core가 관찰한다. `condition`(dead·stale) 파일은 게이트 밖이다. 바꾼 Node에 연결됐는데 관찰 기록이 없으면 첫 관찰만
baseline으로 남겨(`baselines`) 영향 검토 범위를 막지 않게 하고, 관찰이 current가 아니면 정보로 보인다.
`--bind`의 conforming 관계(`follows`·`implements`, 관계 생략 포함)는 그 파일의 같은 Node `deviates` binding을 제자리에서 바꾼다(`replacedDeviates`).
로캘 사전 같은 `asset` 파일은 `--bind PATH=REL:KEY`로 관계를 적으면 등록·연결한다. 제안 Edge는 finish를 멈추지 않고 정하는 것은 선택이다(`deferredEdges`: 변경을 마무리하는 일이 아니고 아무것도 기다리지 않으니, 이 작업에 필요할 때만 정한다).
`--confirm-edge`·`--reject-edge`(공유 범위가 없으면 첫 호출이나 `--ran` 어느 쪽에나, `--include-change`를 썼으면 첫 호출에만)로 결정하면 별도 Proposal이 된다. AI 결정 모드에서는 같은 호출에 `--ai`·`--reason`·`--evidence`를 주면
그 호출에서 기록·적용된다. 승인이 필요한데 승인이 없으면 사람을 기다리는 동안에도 관찰과 테스트를 이어 가고(`waitingOnPerson`, AI가 결정할 수 있으면
그 항목의 `decideArgv`가 AI 결정을 더한 같은 호출), 나중에 승인 파일이 생긴 요청은 다음 finish 호출이 플래그 없이도 적용한다. 확정은 영향 검토 후보를 만들지 않는다. 테스트 뒤 두 번째 호출
(`--ran $? --output … -- <명령>`)은 관찰이 current인지 확인하고 테스트 실행과 영향 검토를 기록한 뒤 이 변경 범위의 게이트(`scopeGate`)를
확인한다. 개수는 출력에 든 node:test·pytest·unittest·vitest·Jest 요약을 모두 더한 값이다(웹과 모바일을 한 명령으로 돌린 경우 포함).
실패한 테스트 이름은 러너가 보고한 그대로 `--failed-test NAME`(반복, 200개까지)으로 주면 기록의 `summary.failures`에 남는다. Core는 출력에서
이름을 뽑지 않고, 통과한 실행(`--ran 0`)에는 받지 않는다. 가장 최근 실행이 통과하지 못한 Node는 `open-items`의 `tests` 항목(owner `ai`)이 되고,
그 Node의 앞선 실행이 통과했으면 회귀(`regression: true`, `lastPassedRunId`)로 먼저 나온다. 통과한 실행을 기록하면 항목이 빠진다
([테스트 실행](open-items.md#테스트-실행tests)). 바뀐 테스트 파일에서 선언한 test 단위가 사라지면 `test_unit_missing` 오류다
([구현 확인](code-linking.md#implementation-check)). 이름이 바뀐 테스트(본문이 같거나, 같은 자리이거나, 본문이 비슷함)는 첫 호출이 관찰 전에 단위 이름 바꾸기를
연결 Proposal에 넣고 `unitRenames`(`why`, 본문이 바뀌었으면 `similarity`와 단어 단위 비교 `bodyDiff`)로 보인다. 이름 바꾸기도 단위 수정이라 그 Proposal은 승인을 받고, 본문도 바뀌었으면
결정 이유에 그것을 적는다. 후보가 여럿이면 오류가 남고 메시지가 후보를 든다([이름이 바뀐 테스트](code-linking.md#이름이-바뀐-테스트)).
프로젝트 전체 게이트(`projectGate`)와 범위 밖 항목 수(`elsewhere`)는 따로 보고한다. Core는 여전히 테스트를 실행하지 않는다.
결과마다 `blockedOn`은 `done`이 아닌 이유를 고정 순서(`implementation_check`, `scope_gate`, `ai_work`, `review_errors`, `test_run`,
`approval`)로 모두 담고(`done`이면 `[]`), `humanItems`는 사람 몫 항목 수다. 오케스트레이터는 `status`·`exitCode`와 함께 이 목록으로 다음 일을 고른다
([finish](cli.md#구현-마무리-finish)). `fix`도 같다.
연결 Proposal이 승인에서 멈추면(4) 같은 명령을 다시 실행해도 같은 초안이면 새 Proposal 파일을 쓰지 않고 그 파일을 다시 쓴다.
AI 결정 모드에서는 첫 호출부터 결정을 준다: `change --ai-decide …`가 설계 변경을, `finish --bind … --ai … --reason … --evidence …`가 연결
요청(같은 본문으로 이름이 바뀐 테스트 포함)을 그 호출에서 승인·적용하고 관찰까지 간다. 그래서 연결 승인이 걸린 요청 하나도 `change`, 첫 `finish`, 테스트 뒤
`finish --ran` 세 호출로 끝난다. 결정 없이 멈췄으면 `decideArgv`(AI 결정을 더한 같은 첫 호출) 하나로 이어 가고, 그 전에 `--ran`을 부르면
오류가 실행할 첫 호출 줄을 준다. 본문도 바뀐 테스트 이름 바꾸기와 멈춘 뒤 달라진 요청은 첫 호출의 `--ai`로 결정하지 않고 멈춘다: AI가 그 요청을 본 뒤
`decideArgv`로 결정한다. `--bind`가 있는 호출의 `--ai`는 연결만 결정하고 바깥 커밋·손대지 않은 파일은 인정하지 않는다.
연결이 없는 호출의 `--ai`도 앞선 출력이 보인 그런 파일만 인정하므로, 처음 보이는 바깥 커밋은 한 번 멈춰 보인다. 멈춘 출력의 텍스트 줄에는
테스트와 `--ran` 체인이 그대로 붙는다([finish](cli.md#구현-마무리-finish)).

설계가 이미 맞는 버그를 고친 작업은 설계 ChangeSet 없이 `inspan fix --why "<버그와 원인>"`과 테스트 뒤 `inspan fix --ran $? …`로 끝낸다
([fix](cli.md#코드만-고치기-fix)). confirmed binding이 있는 파일은 ChangeSet을 만들지 않고, 연결이 없는 파일은 `--bind`로 구현 레이어
Node에 잇는다([forNodes](artifacts.md#코드만-고친-연결-fornodes)). 고친 파일에 `deviates` binding이 있으면 `--bind PATH=follows:KEY`가 그
binding을 `follows`로 바꾼다. 검증하는 테스트 코드가 없으면 실행을 기록하지 않고 미검증으로 보고한다.

API는 [Artifact 계약](artifacts.md), [검토 계약](impact-review.md), CLI는 [명령 안내](cli.md)를 따른다.
관찰은 바이트와 관련 설계의 일치를 확인하며 테스트를 실행하거나 정확성을 인증하지 않는다.
테스트 전후 사이에 변경했다가 되돌린 파일, 미등록 의존성, 실행 환경 전체까지 보장하는 연속 감시나
다중 파일 스냅샷은 아니다. 빌드·테스트가 입력을 수정했다면 최종 입력으로 재검증한다.

## 실패·부분 완료·재개

| 상황 | 기록과 다음 작업 |
| --- | --- |
| 설계 적용 거부·충돌 | dependent 코드 작업 중지, 원인 확인·재준비 |
| 테스트 실패 | 실제 실패 근거, review_required/change_required; 승인된 범위에서 수정 후 재실행 |
| 미실행·시간 초과·검증 기준 변경 | unverified; 실행 환경/변경 확인 후 새 기준으로 재검증 |
| 후속 설계 적용 완료 | 관련 ChangeSet ID로 addressed 가능; 그 변경의 영향도 따로 검토 |
| 설계 변경 불필요 | no_change; 코드 수정·테스트 필요 여부는 별도로 판단 |
| 일부 관찰·검토만 기록됨 | 전체 완료로 표시하지 않음; 기록 결과 보존 후 상태 조회 |

관찰·검토는 각각 추가 기록되며 여러 보고서 전체가 한 트랜잭션은 아니다. 이미 기록됐다는 응답이
최신성을 증명하지는 않는다.
새 검사로 후속 보고를 추가할 때 적용 완료된 설계를 다시 Apply하지 않는다.

소스와 테스트 결과는 JSON Apply 트랜잭션 밖에 있다. 테스트 실패 시 설계가 이미 applied일 수 있다.
Core recover/rollback이 소스나 앱 데이터를 되돌린다고 보고하지 않는다. 원래 Apply의 검증 상태는
유지하며 실제 보고는 별도로 남긴다. 구현 테스트만으로 의미적 검증을 passed로 바꾸지 않는다.

변경을 끝냈다고 말하기 전에 `inspan open-items`로 프로젝트 전체에 남은 영향 검토·파일 관찰·구현 확인·코드 연결 범위(managed 프로젝트)·제안 Edge를
확인한다. 항목마다 다음 명령이 있고 `--fail-on`으로 CI 게이트가 된다([남은 일 계약](open-items.md)).
managed 프로젝트의 인계 조건은 `implementation-check`의 `complete`와 루프 게이트 `inspan open-items --fail-on loop`
(`code,implementation,coverage,tests,edits,lag,docs`) 통과 둘 다이다([연결 흐름](code-linking.md#managed-프로젝트의-연결-흐름)). `tests`는 가장 최근
테스트 실행이 실패한 Node를, `edits`는 Core 밖에서 고친 모델 파일을 잡는다: 세션이 자기 범위 Node를 직접 고치거나 그 테스트가 실패하면
`finish`가 `done`이 되지 않는다. `lag`는 Node가 적은 식별자를 코드가 버린 설계 지연이다: Node를 고치거나 `content.x-notInCode`를 쓰는
Proposal로만 풀리고, 관찰·binding·`fix --why`로는 풀리지 않는다([설계 지연](open-items.md#설계-지연lag)). `docs`는 View의 렌더링이 아닌
생성 문서다: 바꾼 Node의 생성 문서는 `inspan render --doc PATH`로 다시 쓰기 전까지 `finish`를 막는다([생성 문서](open-items.md#생성-문서docs)). CI는 여기에 `questions,conflicts,deferred,rules`를 더한 머지 게이트(`--fail-on merge`)를 돌린다
([루프 게이트와 머지 게이트](open-items.md#루프-게이트와-머지-게이트)).

## 구현과 검증 범위

[Implementation Agent](../agents/implementation.md)는 이 절차를 수행하는 공통 역할 지침이다.
저장소의 TodoList 재현 테스트는 새 임시 프로젝트에서 실제 파일 수정,
Node 테스트, 설계 대조, 실패·수정·재검증, 관찰과 6개 영향 보고를 연결한다. 기존 프로젝트에 대한
자동 실행 도구가 아니며 결정적 재현 테스트를 독립 LLM 평가로 세지 않는다.

## 초안의 전체 상태

`finish`의 작업 범위 게이트와 프로젝트의 draft 정리는 별개다. finish는 draft 상태를 안내하고, `open-items --fail-on scan|merge|cutover`가 해당 프로젝트 조건을 검사한다. estimate에서 생긴 advisory는 구현 실패로 세지 않는다. [초안 정리](scan-workflow.md)를 참고한다.
