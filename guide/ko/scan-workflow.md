# 스캔 결과 검토와 초안 정리

코드 조사로 등록한 설계에서 질문에 답하고, 초안을 처리하고, scan 완료 여부를 확인하는 절차입니다.
레거시 코드 이관을 진행하는 경우에는 마지막 절의 cutover 검사를 추가합니다.

[목차](README.md) · [English](../en/scan-workflow.md) · [기존 코드 등록](existing-code.md)

## 시작 조건과 작업 파일

[기존 코드 등록](existing-code.md)의 skeleton·batch 적용을 마친 앱에서 시작합니다.
아래 명령은 앱 루트에서 실행하며, 경로는 예시입니다. 장부는 가장 최근에 출력된 파일로 바꿉니다.

| 파일·상태 | 용도 |
| --- | --- |
| `.inspan/` | 적용된 Node·연결·변경 기록 |
| `design/scan/inventory.json` | 코드 파일과 확인된 사실 목록 |
| `design/scan/index.json` | inventory로 만든 section index |
| 최신 scan 장부 | batch별 반영 여부와 남은 질문 |
| 적용된 L0/L1 skeleton | 도메인과 이후 Node가 채울 slot 정의. 별도 Proposal로 `review` 승격까지 확인 |

`design/scan/outline.json`은 `scan outline`이 만든 JSON 개요입니다.
이 파일을 만드는 것만으로 skeleton이나 내용 Node가 등록되지는 않습니다.
코드 스캔을 사용하지 않는 프로젝트도 아래 질문·초안 절차를 사용할 수 있습니다.
그 경우 scan 장부와 inventory/index 옵션을 제외합니다.

## 단계 1: 질문 조회

```bash
inspan open-items --category questions,estimates,conflicts --ledger design/scan/ledger-3.json --index design/scan/index.json --details --format json
```

| 범주 | 확인할 내용 |
| --- | --- |
| `questions` | 진행을 막는 질문과 장부에 남은 질문 |
| `estimates` | 추정에 붙은 비차단 질문 |
| `conflicts` | 서로 다른 출처의 내용이 충돌하는 항목 |

`standing: estimate`는 열린 구조화 추정 질문이 있는 draft입니다. 예를 들어 코드에서 30일 조건을 찾았어도
그것이 의도한 정책인지 확인하지 못했다면 추정과 질문을 함께 남깁니다. 코드를 확인한 사실만으로 업무 정책을 확정하지 않습니다.
`owner: human` 질문은 `standard`에서 사람이 답합니다. 유효한 `all`에서는 AI가 근거를 기록해 답할 수 있습니다.

각 행의 질문, 근거, `answerTemplate`, `answerVia`를 읽습니다. `answerVia: relink`라면 답변 파일 대신
해당 batch Proposal을 고쳐 다시 장부에 연결합니다. 다음 절은 `answers`로 처리할 수 있는 항목을 대상으로 합니다.

## 단계 2: 답변 파일 작성과 적용

행의 `answerTemplate`을 복사해 `items` 배열에 넣습니다. 아래는 현재 구현의 일수 계산을 확인한 답변 예시입니다.
`itemKey`와 `scan:sf_…`는 실제 출력의 값으로 바꿔 `design/answers.json`에 저장합니다.

```json
{
  "items": [
    {
      "itemKey": "0123456789abcdef",
      "text": "현재 구현은 경과한 달력 일수를 사용한다.",
      "reason": "환불 기한 계산 함수에서 날짜 차이를 사용하는 것을 확인했다.",
      "evidence": [
        {
          "reference": "scan:sf_0123456789abcdef",
          "description": "날짜 차이를 30일과 비교하는 함수"
        }
      ]
    }
  ]
}
```

추정 질문의 근거는 검증 가능한 scan 사실, `경로@커밋`, 사람이 답한 interview brief 등을 사용합니다.
AI 결정에는 AI가 작성한 interview 답변이나 임의의 설명을 근거로 쓸 수 없습니다.
답변과 함께 설계 본문을 바꿔야 한다면 template의 `changes`에 해당 수정을 명시합니다.
답변을 기록했다고 본문이 자동으로 다시 작성되지는 않습니다.

```bash
inspan answers design/answers.json --ledger design/scan/ledger-3.json --index design/scan/index.json --inventory design/scan/inventory.json --out design/answers-1.proposal.json
inspan change design/answers-1.proposal.json --inventory design/scan/inventory.json --index design/scan/index.json
```

첫 명령은 Proposal을 만들고 검사합니다. 두 번째 명령이 승인 조건을 확인하고 설계에 적용합니다.
`change`가 종료 코드 4로 멈추면 출력된 승인 경로를 따릅니다. 답변 해결도 일반 승인 정책을 거칩니다.

사람이 AI 결정 모드를 켜 둔 프로젝트에서 AI가 답하는 경우에는 첫 명령에 `--ai ai:scanner`를 추가합니다.
반환된 `next`의 `--ai-decide`, `--reason`, `--evidence`를 실제 판단과 근거로 채워 실행합니다.
`--ai`만으로 권한이 넓어지지는 않습니다. 사람 소유 질문에 AI가 답하려면 유효한 `all` 범위가 필요합니다.

| 출력 | 해석과 다음 작업 |
| --- | --- |
| `status: written` | `output`의 Proposal을 읽고 `next` 명령으로 적용 |
| `remaining`에 항목이 있음 | 현재 부분을 적용한 뒤 같은 답변 입력과 새 `--out` 파일로 다음 부분 작성 |
| `status: nothing` | 처리할 항목이 없어 파일을 쓰지 않음. 최신 질문 목록 확인 |
| `ANSWER_PLACEHOLDER`, `EVIDENCE_*` 오류 | 남은 예시 값, 없는 근거, 변경된 원문 등을 수정 |

scan 근거를 검증할 때는 실제 파일의 최신성도 확인합니다. 파일이 바뀌었다면 다시 조사한 inventory/index를 사용하고
답변의 근거도 재검토합니다. 오래된 근거에 맞추려고 모델이나 파일을 되돌리지 않습니다.

## 단계 3: 초안 조회와 처리 파일 작성

```bash
inspan open-items --category drafts --details --format json
```

Node 내용, `revision`, draft 상태, 열린 질문을 읽고 처리 방법을 고릅니다.
예를 들어 검토를 마친 초안 하나를 `review`로 올리는 파일은 다음과 같습니다.
실제 Node ID와 현재 revision으로 바꿔 `design/settle.json`에 저장합니다.

```json
{
  "to": "review",
  "settle": [
    {
      "nodeId": "n_example_policy",
      "revision": 3,
      "action": "promote",
      "reason": "책임 범위와 코드 근거를 검토했고 열린 질문이 없다."
    }
  ]
}
```

| action | 사용할 때 | 조건 |
| --- | --- | --- |
| `promote` | 설계 검토를 마침 | 열린 추정 질문을 먼저 해결. draft는 review로 전환 |
| `deprecate` | 과거에 확정했던 설계를 폐기 | 한 번도 확정하지 않은 초안에는 사용할 수 없음 |
| `trash` | 사용하지 않을 초안을 삭제 | 참조를 제거하거나 `into`로 옮길 대상을 지정 |
| `hold` | 조건이 정해질 때까지 보류 | `hold`에 이유와 필요한 종료 조건을 기록 |

`items`와 `settle`은 한 파일에 섞지 않습니다. Node 병합은 책임과 참조를 재배치하는 별도 Proposal로 작성합니다.

```bash
inspan answers design/settle.json --out design/settle-1.proposal.json
inspan change design/settle-1.proposal.json
```

정리 결과의 `part`는 이번 Proposal의 대상과 연산 수입니다. `remaining`은 후속 처리가 필요한 수,
`separate`는 승인 조건 때문에 분리한 항목, `refused`는 처리할 수 없는 항목입니다.
`refused`가 있으면 종료 코드 1로 멈추고 Proposal 파일을 쓰지 않습니다. 해당 판단을 수정하거나 제외한 뒤 다시 실행합니다.

AI 결정 모드에서는 정리 명령에도 `--ai ai:scanner`를 전달하고, 반환된 `next`의 승인 근거를 채워 실행합니다.
적용한 행을 입력에서 제거하고 남은 Node·revision을 다시 확인한 뒤 다음 부분을 만듭니다.
`--max-ops`는 Node 수가 아니라 참조 이동까지 포함한 연산 수입니다.
revision이 바뀐 판단은 기본적으로 거부하며, `--drop-stale`는 해당 항목을 제외할 때만 사용합니다.

### 초안 나이와 보류

나이는 경과 시간이 아니라 커밋된 ChangeSet 수로 계산합니다. 기본 유예는 20개,
보류 한도는 처음 보류한 시점부터 100개입니다. 설정과 이력을 함께 읽어 다음 상태를 판단합니다.

| 상태 | 처리 |
| --- | --- |
| `fresh`, `estimate` | 유예 중. 추정은 검증된 규칙으로 취급하지 않음 |
| `due`, `estimate_due` | 유예가 지남. 질문 해결 또는 초안 처리 필요 |
| `held` | 보류 조건을 기다리는 중 |
| `hold_expired` | 보류 기한이 지났거나 종료 조건이 충족됨. 다시 검토 |
| `hold_invalid` | 보류 조건이 잘못됨. 조건 수정 또는 다른 처리 선택 |
| `hold_exhausted` | 전체 보류 한도에 도달함. 이유 변경만으로 기간을 다시 시작할 수 없음 |

## 단계 4: scan 완료 확인

질문과 초안을 처리한 뒤 최신 장부로 검사합니다.

```bash
inspan open-items --fail-on scan --ledger design/scan/ledger-3.json --index design/scan/index.json --details --format json
```

`scan` 게이트는 질문·충돌·scan 누락·기한 지난 초안을 함께 검사합니다.
비어 있는 slot, 미연결 batch, 분기한 장부 등이 남으면 해당 행의 안내대로 처리합니다.
`--category scan`은 scan 범주만 조회하므로 전체 완료 검사와 다릅니다.

출력의 `gate.status`가 `passed`이고 `failed`, `notChecked`가 비었는지 확인합니다.
`draft`는 미검사 항목이 있다는 뜻입니다. 종료 코드가 0이어도 `draft`를 완료로 보고하지 않습니다.
이 검사는 코드 구현이나 앱 테스트의 통과를 대신하지 않습니다. 구현 완료는 [코드 연결과 완료 확인](code-linking.md)의 절차를 따릅니다.

## 단계 5: 코드 이관 시 cutover 확인

이 절은 레거시 코드에서 새 구현으로 이관할 때만 사용합니다. 사람이 자기 터미널에서 실제 레거시 경로를 지정합니다.

```bash
inspan config migration on --legacy-root legacy/
inspan open-items --fail-on cutover --ledger design/scan/ledger-3.json --index design/scan/index.json --details --format json
```

출력에서 추정 비율, 파일 coverage, slot 채움, 품질 진단과 감사 상태를 확인합니다.
기본값은 전체 추정 10% 이하, L0–L2 추정 0%, 파일 coverage 98% 이상, slot 채움 100% 등이며,
전체 임계값은 [상세 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/scan-workflow.md)에 있습니다.

사람이 표본을 뽑고 각 Node의 내용과 근거를 읽은 뒤 판정합니다. `reviewer`는 실제 검토자,
`EX-001`은 출력된 표본의 key 또는 ID로 바꿉니다.

```bash
inspan audit start --seed migration-review --by reviewer --inventory design/scan/inventory.json
inspan audit record EX-001 --verdict pass --by reviewer
```

유효한 AI 범위가 `all`이면 AI가 같은 표본과 근거를 읽고 자기 판단으로 기록합니다.

```bash
inspan audit start --seed migration-review --ai scanner --reason "이관 표본 검토" --evidence design/scan/inventory.json "원문 인벤토리" --inventory design/scan/inventory.json
inspan audit record EX-001 --verdict pass --ai scanner --reason "설계가 읽은 원문과 일치" --evidence src/example.py "명시한 동작 확인"
```

예시 근거는 실제 읽은 자료로 바꿉니다. 기록은 AI 검토자와 `all` 범위를 표시하며 사람이 감사했다고 적지 않습니다.
`standard`에서는 이 작업을 사람이 수행합니다.

표본의 설계 내용이 바뀌거나 사라지면 과거 판정이 유효하지 않습니다.
감사 표본 수를 늘려 기존 표본이 작아진 경우에도 새 표본을 뽑습니다.
모든 표본 판정과 남은 항목 처리가 끝나면 cutover 명령을 다시 실행해 `gate.status: passed`를 확인합니다.

cutover에는 scan 장부가 필요하며 `--owner`, `--baseline`, `--no-ledger`를 함께 사용할 수 없습니다.
파일 coverage를 생략한 요약 출력만으로 완료를 판정하지 않습니다.
