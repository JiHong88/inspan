# 완료 변경 rollback — 보정 ChangeSet 실행 계약

정책: **ChangeSet 전체를 보정하고 복원 Node는 draft로 둔다.**
새 보정은 현재 승인·참조·충돌 검사를 통과한 후 일반 Apply 트랜잭션으로 실행한다.
원래 ChangeSet·승인·검증·저널은 보존하고 새 ChangeSet의 `reverts`로 연결한다.
원래 status를 reverted로 덮어쓰지 않는다.
별도 `--permanent`로 원문이 소거된 ChangeSet은 전체 rollback할 수 없다.
휴지통의 Node 하나만 복원하려면 [선택 복원](node-restructuring.md)을 사용한다.

## API와 CLI

```python
from inspan.core.rollback import prepare_rollback
from inspan.core.apply_engine import apply_changeset

project = "/path/to/my-project/.inspan"
prepared = prepare_rollback(project, "chg_REPLACE_WITH_ACTUAL_ID", "되돌리는 실제 이유")
# 요청을 검토하고 필요한 경우 새 requestHash에 대한 실제 승인 기록을 받는다.
result = apply_changeset(project, prepared, approval)
```

approval은 해당 요청의 실제 승인 기록 또는 정책상 승인이 필요 없을 때 None이다.
준비 함수는 모델·이력·저널을 수정하지 않는다. CLI에서도 같은 API를 사용한다.

```bash
# 초기화한 프로젝트 안에서 실행하거나 각 명령에 같은 --project를 지정한다.
inspan log
inspan trace chg_REPLACE_WITH_ACTUAL_ID
inspan rollback chg_REPLACE_WITH_ACTUAL_ID --reason "되돌리는 실제 이유" --out rollback-prepared.json
# 새 준비 요청의 연산·영향·정책을 검토한 후
inspan apply rollback-prepared.json --approval rollback-approval.json
inspan validate
```

`rollback`은 **준비 명령**이다. 실제 쓰기는 `apply`가 수행하며,
`approvalRequirement.required: false`이면 `--approval`을 생략한다.
`--reason`은 필수이고 `--out`은 기존 파일·공식 모델 내부를 덮어쓰지 않는다.
새 ChangeSet의 trigger는 external/원래 변경 ID/요청 이유이고 ID는 Core가 새로 발급한다.

## 보정 연산과 상태

| 원래 실제 변경 | 보정 연산 | 결과 |
| --- | --- | --- |
| Node·Edge·View·Artifact 생성 | delete | 적용 직후 데이터와 같은 대상만 삭제 |
| Node 내용·상태 수정 | restore | 이전 설계 내용, 현재 revision + 1, lifecycle draft |
| Edge·View·Artifact·Config 수정 | restore | 이전 데이터, 현재 revision + 1 |
| Edge·View·Artifact 삭제 | restore | 같은 ID, 삭제 직전 revision + 1로 다시 생성 |
| 보정에서 삭제한 Node | restore | 같은 ID, 삭제 직전 revision + 1, lifecycle draft |
| Node 휴지통 삭제 | Node restore + trash delete | 같은 ID·증가한 revision·draft, 원래 변경의 연결 보정도 함께 검사 |
| 휴지통 선택 복원 | Node delete + trash restore | 현재 revision을 보존한 휴지통, deletedBy는 새 보정 ID |

Node의 이전 상태가 approved·review·deprecated여도 복원 결과는 draft다. 상태만 바꿨던
변경을 보정하는 경우도 같다. 과거 내용·상태는 저널에 보존한다. 현재 상태가 바뀌면 준비
결과의 `lifecycleChanges.reason: rollback_restore`로 표시한다. 부재한 Node 복원은 연산의
data에 draft가 표시된다. 삭제된 Node는 새 검증 보고서의 현재 Node 목록에 포함하지 않는다.

`restore`는 전체 보정 또는 휴지통 선택 복원에서만 허용하는 ChangeSet 연산이다.
Core가 검증된 이전 데이터에서 data를 만들고
revision과 Node 상태를 조정한다. 현재 대상이 있으면 expectedRevision·beforeHash가 필수이고,
없으면 두 필드 없이 부재와 이력 연결을 검사한다. Patch는 함께 넣을 수 없다.

일반 create의 revision 1·Node draft 규칙과 일반 update의 필드 제한은 유지한다.
휴지통 쌍 없는 일반 Node 삭제, Config 생성·삭제, 수동 전체 문서 restore, 부분 rollback은 지원하지 않는다.
Proposal의 `delete_node`·`restore_node`는 별도 휴지통 흐름이다. Modeling이 임의 복원 데이터를 만들지 않는다.
복원→보정→재복원에서도 휴지통의 현재 삭제 ID로 이력을 연결하고 revision을 증가시킨다.

## 충돌과 연결 검사

1. 완료 저널의 전후 스냅샷을 확인한다. 미적용 계획·복원된 실패 시도·저널 없는
   applied 기록으로는 보정하지 않는다. History의 누락·충돌 규칙을 그대로 사용한다.
2. 현재 대상은 원래 적용 직후의 JSON 전체와 revision이 같아야 한다. 다른 필드만
   바뀌어도 자동 병합하지 않는다. JSON 공백 차이는 이 비교에 영향을 주지 않는다.
   준비 이후의 변경은 Apply의 재구성 비교가 잡는다.
3. 원본 저널 하나만 읽는다. 대상을 바꾼 뒤의 쓰기와 외부 수정은 2의 비교가 `ROLLBACK_CONFLICT`로 막는다.
   이미 보정했는지는 완료 ChangeSet의 `reverts`로 본다(`ALREADY_REVERTED`).
4. 부재한 대상은 `model/<종류>s/<ID>.json`에 복원하고 다른 항목이 경로를 점유하면 거부한다.
   현재 대상이 있으면 ID로 찾은 실제 파일을 사용한다. 과거 파일명과 같다고 가정하지 않는다.
5. 전체 예정 모델의 스키마·Node key·참조·중복 관계·확정 순환을 다시 검증한다. 새 Edge나
   View나 Artifact가 삭제 대상 Node를 참조하면 보정 전체를 거부한다. 새 참조를 자동 삭제하지 않는다.

준비는 역연산을 한 번 만들고 prepare 검사가 그것을 그대로 쓴다(`prepare_apply(..., inverse=)`).
적용 직전에도 저널에서 전체 보정 연산을 다시 만들고 입력과 대조한다. 일부 연산 제거·추가,
복원 내용·revision 변경, 임의 영향 목록을 거부한다. source 저널도
이 재구성 과정에서 검사한다. 새로운 ID나 승인된 플래그만으로 검사를 우회할 수 없다.

관련 없는 변경은 준비 전에 존재할 수 있고 그대로 보존된다. 준비 후 다른 변경으로 요청이 달라지면
`PRECONDITION_CONFLICT`이고 다시 준비해야 한다. 같은 원본의 완료 보정은 `ALREADY_REVERTED`로 거부한다.
실패 후 복원된 시도는 재시도할 수 있다. 보정 자체를 다시 보정하려면 그 새 ChangeSet ID를
지정한다. 이 경우도 동일한 검사를 거치며 revision은 증가하고 복원 Node는 draft다.

## 승인과 영향

rollback 자체를 일괄 `destructive_change`로 보지 않는다. 보정 연산이 내는 실제 효과를 일반 변경과 같은 기준으로
평가한다. 값 되돌리기는 손실이 아니고, 원래 변경이 만든 Node를 지우거나 확정 Edge를 끊는 보정은 파괴적이다.
Strict는 명시 승인을 요구하고 Balanced는 restore 연산에 `balancedReviewReasons: rollback`을 남겨 검토한다.
Autonomous는 현재 레이어·별도 위험 승인 정책을 따른다. 원래 변경의 승인은 재사용하지 않는다.

현재 Config로 승인한다. 더 느슨한 모드를 복원해도 보정의 승인 요구는 낮아지지 않는다.
복원된 설정은 다음 ChangeSet부터 적용한다. 삭제 Node의 직전 레이어·상태와 Edge·View
양쪽 버전의 endpoint·참조도 승인 범위에 포함한다. draft 복귀로 현재 승인을 우회하지 않는다.

현재·예정 그래프의 영향 후보를 다시 계산한다. Node 전체 복원은 보수적으로 전체 항목을
검토하며 삭제되는 연결의 소비자도 남긴다. Edge 복원은 Node 내용·상태를 자동 변경하지
않고 View 복원 자체는 의존 전파를 만들지 않는다. 구조 통과와 의미·구현 미검증을 구분한다.

## 실패·복구

모델·새 ChangeSet·검증 보고서를 Apply 저널 트랜잭션 하나로 함께 실행한다. 완료 마커 전
실패·중단은 **보정 직전 상태**로 복구한다. 외부 편집은 [Apply](apply-engine.md#실패-및-복구)의 복구 충돌 규칙을 따른다.
완료된 보정에 `recover`를 호출해도 다시 되돌리지 않는다.

완전 삭제의 `er_…` 기록은 보정 대상이 아니다. 해당 Node의 data·Patch·스냅샷이 소거된
ChangeSet은 `PERMANENTLY_ERASED`로 전체 보정을 거부한다. 같은 변경에 있던 다른 Node의
Diff는 남지만 일부만 복원하지 않는다. 소거 대상이 없는 독립 ChangeSet의 보정은 유지한다.
소거 도중의 `recover er_…`는 남은 삭제를 완료한다([완전 삭제 계약](node-restructuring.md)).

### 완전 삭제와 export

`inspan export`([export](history.md#export--검색-색인rag용-json-lines))는 현재 상태만 내므로 소거된 Node의 내용은 어느 줄에도 없다.
소거 뒤 전체 export에는 그 Node의 upsert가 없다. 소거보다 앞선 커서로 `--since` export를 하면 소거 tombstone 레코드에서 읽은
`{kind: "node", op: "erase", id, erasureId}` 한 줄이 나온다. 소거는 저널의 그 Node 항목을 해시 없는 `erased`로 바꾸므로, 그 Node를
썼던 transaction도 그 경로를 upsert나 delete로 다시 내지 않는다. `er_…`는 transaction과 같은 저널 순서에 들어가 커서가 될 수 있다.

`repair` 연산이 있는 ChangeSet은 `UNSUPPORTED_OPERATION`으로 보정을 거부한다. 깨진 레코드를 되살리는 일이기
때문이다. 바꾼 바이트는 `trace`·`diff`로 본다([복구](repair.md)).

repair 이전 ChangeSet은 대상이 그 결과와 달라(revision이 올랐다) `ROLLBACK_CONFLICT`다. repair 이후 ChangeSet은 보정할 수 있다.
Core 밖 편집 위에 쓴 쓰기의 보정은 그 쓰기의 before(외부 편집 바이트)를 복원한다.

주요 오류는 `UNKNOWN_CHANGESET`, `HISTORY_UNAVAILABLE`, `ROLLBACK_CONFLICT`,
`ALREADY_REVERTED`, `INVALID_ROLLBACK`, `PERMANENTLY_ERASED`, `UNSUPPORTED_OPERATION`이다. 스키마·참조·승인·잠금 오류와
적용 중 실패의 ApplyResult·종료 코드는 [Apply](apply-engine.md)·[CLI](cli.md) 계약을 따른다.
사전 거절은 모델을 바꾸지 않는다.

보정 ChangeSet은 선택 필드 `reverts`와 restore action을, PreparedApply는 보정 사유 값
(`rollback`·`rollback_restore`)을 쓴다. 외부 의존성은 없다.

지원 범위는 로컬 JSON 설계 모델이다. 앱 코드·Git·DB·배포는 되돌리지 않는다. Artifact의 파일 경로·binding만 복원하며
기존 관찰은 보존한다. 복원된 revision에 대해 재관찰·재검토해야 한다. [Artifact 계약](artifacts.md).
후속 설계의 의미적 정합성은 별도 검토한다. [테스트 계약](../tests/README.md)과
[파일시스템 테스트](../tests/test_rollback.py)에 성공·거부·연결·정책·중단 복구 사례를 고정했다.
