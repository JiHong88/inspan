# 영향 처리와 후속 검증 기록

적용된 ChangeSet의 영향 후보마다 판단·근거·후속 변경과 검증 결과를 별도 기록한다.
기존 ChangeSet·승인·Apply 검증 보고서는 보존한다. 처리 기록은 Node·Edge를 수정하거나
승인 정책을 완화하지 않으며, 의미·구현 검증을 실행하는 엔진도 아니다.

## 사용 흐름

```bash
inspan impact-review show chg_REPLACE_WITH_ACTUAL_ID
inspan impact-review prepare chg_REPLACE_WITH_ACTUAL_ID n_REPLACE_WITH_CANDIDATE_ID --out review.json
# 현재 설계와 근거를 검토하고 review.json에 assessment를 추가한다.
inspan impact-review record review.json
inspan trace chg_REPLACE_WITH_ACTUAL_ID --reviews
```

프로젝트 밖에서는 `--project /path/to/project`를 지정한다. `prepare`는 조회 기준을
새 파일로 내보낼 뿐 기록하지 않는다. ID·basis·expectedPreviousRecordId를 수동으로
바꿔 오래된 검토를 통과시키지 않는다. 현재 내용을 확인한 뒤 다음 형식의 `assessment`를
추가한다. 아래 이름·근거는 예시이며 실제 수행 내용으로 채운다.

```json
{
  "actor": {"kind": "agent", "name": "실제 검토 주체"},
  "disposition": "no_change",
  "reason": "기존 조건이 변경된 규칙을 이미 포함함을 확인했다.",
  "evidence": [{"reference": "실제로 확인한 자료·Node·검토 기록", "description": "확인 내용과 판단 근거"}],
  "followUpChangeSetIds": [],
  "validation": {
    "semantic": {"status": "unverified", "evidence": []},
    "implementation": {"status": "unverified", "evidence": []}
  }
}
```

| disposition | 의미 |
| --- | --- |
| `change_required` | 설계 수정 필요 |
| `review_required` | 추가 검토 필요 |
| `information_required` | 판단에 필요한 정보 부족 |
| `no_change` | 검토한 설계는 수정 불필요 |
| `addressed` | 연결한 완료 ChangeSet으로 처리했다고 보고함 |

모든 판단에 주체·이유·근거가 필요하다. `addressed`는 완료 저널이 있는 후속 ChangeSet을
하나 이상 연결해야 한다. 최초 변경 자신, 계획뿐인 변경, 실패 후 복원된 시도, 관련
Node·Edge·Artifact 연산이 없는 변경은 근거로 쓸 수 없다. Core는 연관성과 실제 현재 결과를
확인한다. 보고한 인과관계나 의미적 충분성을 증명하지 않는다.

후속 관계 수정은 의존 문맥에 속한 Node 또는 그 Node에 연결된 Edge의 실제 전후
스냅샷으로 확인하며 제거한 Edge도 포함할 수 있다. 연결한 모든 관련 대상의 현재
상태가 보고된 결과 중 하나와 맞아야 한다(아니면 기록 때 `STALE_FOLLOW_UP`). 순차 변경을 함께 연결할 수 있지만
한 대상의 일치가 다른 대상의 불일치를 가리지 않는다.

### 플래그로 기록

파일 없이 같은 기록을 남길 수 있다. 아래는 위 예시 assessment와 같은 요청이다.

```bash
inspan impact-review record --change-set chg_REPLACE_WITH_ACTUAL_ID --node n_REPLACE_WITH_CANDIDATE_ID \
  --disposition no_change --reason "기존 조건이 변경된 규칙을 이미 포함함을 확인했다." \
  --actor "실제 검토 주체" --actor-kind agent \
  --evidence "실제로 확인한 자료·Node·검토 기록" "확인 내용과 판단 근거"
```

| 플래그 | assessment 필드 |
| --- | --- |
| `--change-set CHG`, `--node NODE` | 요청의 `changeSetId`·`nodeId`(Node key도 받는다) |
| `--disposition` | `disposition`(위 표의 다섯 값) |
| `--reason` | `reason` |
| `--actor NAME`, `--actor-kind human\|agent` | `actor{name, kind}` |
| `--evidence REFERENCE DESCRIPTION`(반복) | `evidence[]` |
| `--follow-up CHG`(반복) | `followUpChangeSetIds`(`addressed`에 필요) |
| `--semantic`·`--implementation unverified\|passed\|failed` | `validation.<범위>.status`(기본 `unverified`) |
| `--semantic-evidence`·`--implementation-evidence REFERENCE DESCRIPTION`(반복) | `validation.<범위>.evidence[]` |
| `--track-artifacts` | `prepare --track-artifacts`의 `artifactScope`와, 파일마다 최신 관찰 ID를 단 `artifactEvidence` |

앞의 일곱 플래그(`--change-set`·`--node`·`--disposition`·`--reason`·`--actor`·`--actor-kind`·`--evidence`)는 필수다. 빠지면
`INVALID_INPUT`이 빠진 플래그를 말한다. `ai:`로 시작하는 `--actor`는 `--actor-kind`가 없으면 `agent`다. 파일과 플래그를 함께 주거나 둘 다 없어도 `INVALID_INPUT`이다. Core는 쓰기 gate
하나 안에서 prepare가 주는 기준에 이 assessment를 더한 요청을 만들고 파일 입력과 같은 검사(`INVALID_REVIEW`·
`INVALID_FOLLOW_UP`·`NOT_IMPACT_CANDIDATE` 등)로 같은 모양의 기록을 쓴다. 기준을 손으로 옮기지 않으므로 오래된 기준으로
쓰는 일이 없다. 최신 기록과 같은 기준·assessment를 다시 주면 새 기록 없이 그 기록을 `already_recorded`로 돌려준다.
그 사이 다른 assessment가 기록됐으면 새 기록으로 이어 붙인다.
`--track-artifacts`는 범위의 파일마다 최신 관찰이 `current`여야 한다. 그래야 기록이 검토한 바이트를 가리키고, 그 뒤 파일이 바뀌면
`implementationFreshness`가 `stale`이 된다. `no_change`는 그 전에 같은 쓰기 gate에서 바이트가 바뀌지 않은 파일을 관찰한다.
이 ChangeSet이 등록하지 않았고 이 ChangeSet이 바꾼 Node에 연결되지 않은 미관찰 파일은 그대로 기준을 잡고, 마지막 관찰과 바이트가 같고
설계 문맥이 바뀐 파일은 `designChange.reason`을 `impact review KEY (no_change) of CHG: 이유`로 둔다. 관찰한 파일은 결과의
`observed[{artifactId, path, state}]`에 있다. 나머지(마지막 관찰 뒤 바이트가 바뀐 파일, 없거나 읽을 수 없는 파일, 이 변경의 미관찰 파일,
`no_change`가 아닌 처리)는 기록하지 않고 `STALE_OBSERVATION`이 `a_… (unobserved|changed|…)` 목록과 관찰 기록 명령
(`inspan artifact-observation record <aid>`)을 말한다. 그런 파일이 범위에 하나라도 있거나 assessment 형식이 틀리면 아무것도 관찰하지 않는다.
오류는 파일을 둘로 나눠 싣는다: `blocking[{artifactId, path, state}]`는 기록해야 할 파일, `autoBaseline`은 `blocking`이 current가 되면
같은 `no_change` 재시도가 스스로 관찰할 파일이다(같은 판정 규칙의 읽기 전용 계산). `no_change`가 아닌 처리는 스스로 관찰하지 않으므로
모든 파일이 `blocking`이다.
[AI 결정 모드](operation-approval.md#ai-결정-모드)(유효 decider `ai`)에서는 에이전트 행위자(`kind: agent`, 또는 `ai:`로 시작하는
이름)를 `ai:<이름>`으로 맞춰 기록한다. 이름만 주면(`claude`) `ai:claude`가 되고, 그렇게 맞출 수 없는 이름(`claude (t07 session)`)은
아무것도 기록하지 않고 `INVALID_INPUT`이며 메시지가 `--actor ai:<name>`을 말한다. 파일로 준 요청의 `assessment.actor`와
`inspan finish --review … --actor`(늘 에이전트)도 같다. 그래서 AI의 영향 판단은 모두 `inspan decisions`에 `impact_review`로 오른다.
사람(`kind: human`)의 이름과 decider `person`의 기록은 그대로 둔다.
`inspan open-items`의 영향 후보 항목은 이 형식의 한 줄(`record`)을 자리표시(`'<why>'`·`'<your name>'`·`'<what you checked>'`·
`'<what it showed>'`, `--disposition`·`--actor-kind`는 `'<disposition>'`·`'<human|agent>'`)와 함께 준다. 자리표시를 그대로 두면 아무것도
기록하지 않고 `INVALID_INPUT`(선택지 플래그는 argparse 오류)이다. GUI 「남은 일」 카드는 이 한 줄을 복사한다.

## 기준과 검증 상태

`basis`는 원래 완료 transaction, 대상 Node revision·내용 해시, 의존 문맥 해시다.
문맥은 후보, 최초 변경 대상, 그 Edge의 현재 endpoint, 기록된 경로(`impactHops`가 있으면 후보의 hop closure, 없으면 후보의 `viaEdgeIds`),
이들로부터 현재 확정 의존 관계를 따라 도달하는 Node·Edge를 포함한다. 정규화한
JSON 해시에 revision도 포함한다. 공백 편집은 무관하며 revision 없는 내용 편집도 감지한다.

제안 Edge를 확정만 하는 Edge 결정(`confirmation_only`: suggested·rejected → confirmed, endpoint·유형 그대로)은 Node 내용을 바꾸지 않아
source의 의존자로 전파하지 않고, source 하나만 후보로 만든다([Compiler](proposal-compiler.md)). Edge가 전파하지 않던 동안의 target 변경은
source에 suggested-only 경고로만 닿았으므로, 이 검토가 source를 target의 현재 내용에 비춰 보는 자리다.

후보 목록은 해당 ChangeSet의 실제 Apply 결과다. 오늘의 그래프로 과거 후보를 다시
만들거나 다른 Node로 승계하지 않는다. 과거 endpoint는 원래 저널의 비교 근거이며,
끊어진 옛 의존 대상을 계속 현재 의무로 취급하지 않는다. 현재 영향과 검토 문맥은
실제 현재 연결을 따르며 제거된 Edge를 유지하거나 되살리지 않는다.
조회의 `candidate`는 기록된 영향 항목 그대로다. Core가 계산한 후보에는 `viaEdgeIds`가 없다.
경로는 `inspan trace <id> --route <nodeId>`로 본다.

기존 Edge의 대상·유형·상태·watchPaths, 새로운 확정 의존 관계, 간접 의존 관계 변화를
감지한다. 대표 viaEdge 경로 밖의 다른 의존 경로도 확인하고 관련 없는 구성 요소는
제외한다. 문서 전체를 비교하므로 watchPaths 밖의 수정도 재검토를 요구할 수 있고,
혼합 ChangeSet의 다른 최초 변경 대상도 기준에 포함된다. 필드 단위로 좁히지는 않는다.

`state`는 `unreviewed/current/stale`이고, 근거가 영구 삭제로 지워졌으면 `erased_evidence`다. 여러 후보를 한 번에 읽을 때(`candidate_reviews`) 손상된 체인은 `unreadable_history`로 따로 돌려준다. **current는 기록 이후 설계 기준이 같다는
뜻이며 완료·승인·검증 통과가 아니다.** Node가 없어져도 후보를 조회하고 nodeExists는
false가 된다. 없는 Node는 no_change로 기록하지 못한다. 재검토 결과는 새 기록으로 추가한다.

의미·구현 결과는 각각 `unverified/passed/failed`로 보고하며 passed와 failed 모두
근거가 필요하다. 조회의 `validation`은 `reported_passed/reported_failed/unverified`다.
설계 기준이 달라지면 둘 다 unverified가 되고 원래 보고는 latestRecord에 보존된다.
Apply 당시의 구조 검사·미검증 보고서는 그대로다.

일반 evidence.reference의 URL·파일·명령은 자동 열기/실행 대상이 아니다. 파일을 추적하려면
`prepare --track-artifacts`의 artifactScope와 artifactEvidence에 정식 관찰 ID를 연결한다.
관련 등록 파일을 모두 포함해야 하며 새 연결·삭제·재배분·바이트·설계 변경을 검사한다.
파일만 바뀌면 의미 보고는 보존하고 구현 보고를 unverified로 표시한다. 과거 검토는
자동 갱신하지 않는다. 파일 범위 없이 준비한 검토는 untracked이며 파일 최신성을 보장하지 않는다.
범위가 있는 보고는 각 항목의 implementationFreshness(current/stale/untracked)를 확인한다.
[Artifact 계약](artifacts.md)에 API·필드·관찰 범위를 설명했다. 관찰이 테스트를 실행하지는 않는다.
실제 수행하지 않은 결과를 기록하면 안 된다. 주체 문자열은 인증·서명이나 외부
결과 검증을 대신하지 않는다.

후보의 최신 기록이 `no_change`·`addressed`이고 `state`가 `current`이며 파일 추적 보고의 implementationFreshness가
stale이 아니면(`accepted_review`) 그 후보는 코드 변경 없이 정리된 것으로 본다. 구현 대상 레이어 밖 Node를 바꾼 ChangeSet의
`implementation-check`는 그 후보에 연결된 바뀌지 않은 파일을 완료로 센다([전이 범위](code-linking.md#설계-레이어-변경의-전이-범위)).
나중 변경으로 stale이 되면 `implementation-check`는 그 파일을 다시 요구한다. 설계만 바뀐 파일의 관찰 `record --impact-review`는
저장된 검토 ID를 근거로 적는다([재관찰](artifacts.md#설계만-바뀐-파일의-재관찰)).

## API와 저장 안전성

```python
from inspan.core.impact_review import (
    assess_impact, get_impact_reviews, prepare_impact_review, record_impact_review,
)
baseline = prepare_impact_review(store, change_id, node_id)
baseline["assessment"] = actual_assessment
receipt = record_impact_review(store, baseline)
receipt = assess_impact(store, change_id, node_id, actual_assessment)  # 플래그 기록과 같다
status = get_impact_reviews(store, change_id)
```

store는 `.inspan` 경로다. 기존 Core 잠금과 미완료 트랜잭션 차단을 공유하고 쓰기 전에
현재 모델·기준·이력·후속 결과를 검사한다. Core가 ID·시각을 발급하여
`reviews/<ChangeSet ID>/<Node ID>/ir_<UUID>.json` 한 파일로 기록한다. 첫 기록 때 폴더를
생성하며 별도 최신 상태 파일이나 인덱스는 없다.

기록은 `recordedAt`(마이크로초 UTC), 같으면 기록 ID 순서로 읽는다. Git 브랜치 둘이 같은 기록 뒤에 검토를 더한 뒤
병합해도 이 순서로 읽히고 가장 늦은 기록이 최신이다. 준비 때의 최신 기록(`expectedPreviousRecordId`)이 기록 때의 최신
기록과 다르면 REVIEW_CONFLICT다. 동일 요청 재시도는 already_recorded와
기존 영수증을 반환한다. 현재 유효성 확인은 show로 한다. 한 파일의 임시 쓰기·fsync·replace로
게시하며 게시 전 중단은 기존 기록을 바꾸지 않는다. 임시 파일은 조회하지 않는다.
게시 후 오류가 나면 같은 요청을 다시 기록해 already_recorded로 확인한다.
Apply 저널을 추가하거나 여러 파일의 트랜잭션을 흉내 내지 않는다. 내구성 범위는
기존 [Apply 계약](apply-engine.md)을 따른다.

스키마에 맞지 않거나 저장 위치와 ID가 다른 기록은 INVALID_REVIEW로 알리고 조용히 고치지 않는다.
읽을 때 해시를 다시 계산하지 않으므로 바깥에서 고친 기록은 고친 그대로 읽힌다.
보고 수정·철회는 새 기록으로 남긴다. 실제 구현 코드는 이 저장·복구 범위 밖이다.

## 수정 후 연결 완전성

Modeling은 변경된 책임마다 유지·이동·제거·신규 연결을 대응시킨다. 양방향 관계와 소비자,
새 Node 참조, content 경로와 watchPaths를 확인하고 함께 바뀌어야 하는 Node·Edge는
하나의 Proposal로 수정한다. Change Planning은 최종 연결과 기대 영향 범위를 대조한다.
영향 처리 기록 자체는 그래프를 재배치하지 않는다.

Core는 참조·중복·순환·revision 충돌·공동 적용을 검사한다. 필요한 업무 의존 관계를
Proposal에서 빠뜨리는 것은 유효한 그래프에서도 가능하므로 구조 검사 성공을 의미적
연결 완전성으로 선언하지 않는다. [테스트](../tests/test_impact_review.py)는 책임 이전 후
모든 소비자 연결, 대체 의존 경로, watchPaths 이전, 부분 실패 복원을 확인한다.

기록 형식은 [Schema](../schemas/v0.0.1/impact-review.schema.json)를 따른다. 파일 범위(`artifactScope`)와 관찰 근거(`artifactEvidence`)는 선택 필드다.
현재 모델과 검토 상태는 `trace --reviews`만 읽는다.
모든 완료 ChangeSet의 unreviewed·stale 후보는 `inspan open-items`가 같은 판정으로 한 목록에 모은다([남은 일 계약](open-items.md)).
같은 Node의 더 새 처리 기록이 유지되면 그 Node의 오래된 stale 기록은 대체되어 목록에서 빠지고(`scope.supersededReviews`, 등록 파일이 바뀐
기록은 파일을 추적한 더 새 기록만 대체한다), 이 명령의
`show`는 기록 그대로 `stale`을 보인다.
일반 validate는 외부 근거나 이 기록의 의미를 검사하지 않는다.
