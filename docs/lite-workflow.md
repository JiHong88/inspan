# 가벼운 작업 흐름(lite)

일반 변경을 적은 명령으로 처리하는 흐름이다. 단계 수만 줄인다. 복구 저널, Proposal·최종 모델 검증,
apply가 잠금 안에서 다시 계산하는 승인 요구는 일반 흐름과 같다. 명령의 정확한 계약은 [CLI reference](cli.md)를 따른다.

## 시작

```bash
inspan init my-project --name "My Project" --preset lite
```

| 항목 | 값 |
| --- | --- |
| 승인 | `L0: strict`, `L1`–`L6: balanced`. L0 밖에서는 [Balanced 기준](apply-engine.md#balanced의-자동-적용-기준)대로 초안 생성·내용을 잃지 않는 초안 수정·제안 관계·제안 binding은 자동 적용하고, 확정 관계·확정 binding(범위 안의 authored 연결 제외)·초안이 아닌 설계에 닿는 영향·삭제·덮어쓰기는 승인한다. Config 변경은 L0까지 평가하므로 늘 승인이다 |
| `implementation.findings` | `warn`. `implementation-check`의 발견을 모두 경고로 내어 구현 인계를 막지 않는다 |
| `implementation.managed` | `{roots: ["."]}`. 앱의 코드 파일은 모두 등록하고 Node에 confirmed로 연결한다([관리 범위](cli.md#관리-범위implementationmanaged)). 빠진 것은 경고로 보이지만 `open-items`의 `coverage`가 계속 센다 |
| `.gitignore` | `.inspan.lock`, `.inspan/cache/`, `.inspan-*.tmp`, `.inspan-init-*/`를 빠진 줄만 추가한다(없으면 만든다) |

init 출력의 `next`가 편집 hook 설치(`inspan adapter install claude --hook`), 코드 연결 순서, 인계·CI 게이트를 알린다.

기존 프로젝트는 `update_config` Proposal로 `/approval/layerModes`와 `/implementation/findings`를 바꾼다. 현재 정책으로
승인받는다([시작 프리셋](cli.md#시작-프리셋)). `.gitignore`에는 위 네 줄을 직접 추가한다(프리셋 없는 init은 빠진 줄을 출력의 `gitignore.missing`으로 알린다).
`/implementation/managed`는 처음부터 inspan으로 만든 프로젝트에만 켠다. 켜지 않으면 `change`가 `finish` 줄을 내지 않고 `coverage`가 없을 뿐 나머지는 같다.

## 변경 하나

1. Proposal을 `design/<change>.proposal.json`에 쓴다.
2. `inspan change design/<change>.proposal.json`을 실행한다. 코드가 이미 새 설계와 맞으면(코드를 먼저 고쳤거나 코드와
   상관없는 설계 수정) `--observe`를 붙인다. `--observe`는 변경이 닿은 Node(바꾼 Node, 바꾼 관계의 양 끝)에 묶인 파일의 지금
   바이트를 새 설계의 기준선으로 기록하므로 drift의 설계 변경 신호가 사라진다. 바이트가 그대로인 파일은 무엇을 확인했는지
   `--reason "<확인한 내용>"`도 준다(없으면 그 파일만 기록되지 않는다). 코드를 아직 고쳐야 하면 붙이지 않는다.

| 종료 코드 | 뜻과 다음 일 |
| --- | --- |
| 0 | 적용됨. `design/<change>.plan.json`·`.prepared.json`이 남는다(`--observe`면 닿은 Node에 묶인 파일의 관찰도 기록됐다) |
| 4 | 승인이 필요해 prepare 뒤 멈춤. 사람이 `prepared.json`을 검토하고 출력된 `apply … --approve` 한 줄을 자기 터미널에서 실행한다(이름과 `yes <앞 8자리>`를 묻는다). 두 단계(`approve … --by <name>` 뒤 `apply … --approval`)는 "Or step by step" 아래에 있고, GUI의 승인 대기 카드에서 승인할 수도 있다 |
| 1 | Proposal 오류. 아무것도 쓰지 않았다. Proposal을 고쳐 다시 실행한다 |
| 2 | compile·prepare·apply 오류나 작업 파일 거부. apply가 거부했으면 `note`가 남은 작업 파일과 다음 명령을 알린다. 같은 이름으로 다시 만들 때는 `--replace`. 단 `APPROVAL_REJECTED`(사람의 거부 기록 `NAME.approval.json`)는 `--replace`로 풀리지 않으므로 새 Proposal 이름으로 `change`한다(host AI는 기록을 옮기지 않는다, [거부 기록](cli.md#rejection-record)) |
| 5 | 적용됐지만 `--observe`가 관찰 일부를 기록하지 못함(`observations`). 남은 파일은 `artifact-observation record`로 기록한다 |

3. 영향 후보가 남으면 `inspan impact-review show <chg>`로 보고 후보마다 플래그로 기록한다.

```bash
inspan impact-review record --change-set chg_REPLACE_WITH_ACTUAL_ID --node n_REPLACE_WITH_CANDIDATE_ID \
  --disposition no_change --reason "실제 판단 이유" --actor "실제 검토 주체" --actor-kind agent \
  --evidence "확인한 자료" "확인 내용"
```

4. 코드를 썼으면 연결한다. 코드를 기대하는 L3–L6 Node를 바꾼 `change`는 적용 뒤 `Next:` 아래에 `inspan finish <chg>` 한 줄을
   출력한다([finish](cli.md#구현-마무리-finish)).
   - 코드·테스트와 검토된 설계 상태 정리, 알려진 binding 변경을 마친 뒤 `inspan finish <chg>`: 이번 ChangeSet의 코드 파일을 등록·연결(basis `authored`)하고 관찰한 뒤 테스트 줄을
     출력한다. 어느 Node의 코드인지 정할 수 없는 파일, 코드나 테스트 코드가 빠진 Node가 있으면 아무것도 쓰지 않고
     `needs_binding`(종료 코드 1)으로 멈춘다. `next`의 줄처럼 `--bind <경로>=<KEY>`를 붙여 다시 실행한다. 근처의 제안 Edge는 멈추지 않고
     `deferredEdges`로 보이며 정하는 것은 선택이다(`--confirm-edge`·`--reject-edge <EDGE> "<이유>"`). 다른 작업의
     파일이 디스크에 함께 있으면 `--file <경로>`로 이번 파일을 지목한다.
   - 관련 ChangeSet들을 한 실행으로 확인할 때는 첫 호출에 `--include-change <related-chg>`를 반복한다.
     범위는 테스트 전에 고정하고, 두 번째 호출은 그대로 이어받는다. 실행 뒤 범위·설계·파일이 바뀌면 준비와 테스트를 다시 한다.
   - 테스트를 직접 실행하고 출력된 테스트 줄(`inspan finish <chg> --ran $? --output design/test.out` 뒤에 `--`와 실행한 테스트 명령)로
     기록한다.
     영향 후보 검토는 같은 호출의 `--review <KEY> <disposition> "<이유>" --actor "<이름>"`으로 남긴다. `done`(0)이면 확인 `complete`와
     게이트 통과이고, `open`(1)이면 `left`·`next`의 줄을 따른다.
   - 단계별로 할 때는 `inspan implementation-check <chg> --suggest-out design/bind-<chg8>-<n>.proposal.json`의 초안을 검토해
     `inspan change design/bind-<chg8>-<n>.proposal.json --observe --wait 30`으로 제출한다. finish가 쓰는 것과 같은 Core 함수다
     ([이름 규칙](code-linking.md#초안-파일-이름과-제출-명령)).
   - `implementation-check`의 `ruleSeverity: error`는 원래 오류였던 항목이다(등록되지 않은 코드 파일, 낡은 관찰, 코드나 테스트 코드가
     없는 Node). 인계 전에 해결하거나 남은 문제로 넘긴다. 이미 커밋한 코드는 `--base main`으로 범위를 준다.
5. 끝내기 전에 `inspan open-items --base main`으로 남은 일(미검토 영향 후보, 관찰, `ruleSeverity: error` 항목, 코드 연결 범위,
   제안 Edge)을 확인한다([남은 일](open-items.md)). 루프 게이트 `inspan open-items --fail-on loop`가
   통과하면 등록·연결이 빠진 코드도, 고친 뒤 다시 관찰하지 않은 등록 파일도, 실패한 테스트 실행도, Core 밖 편집도, 코드가 버린 식별자를 그대로 적은 Node([설계 지연](open-items.md#설계-지연lag))도 없다(커밋한 편집의 낡은 관찰은 `code`만 알린다).

## lite에서 생략할 수 있는 단계

| 일반 흐름의 단계 | lite |
| --- | --- |
| `validate-proposal`·`compile --out`·`prepare --out` | `change`가 같은 파일을 남기며 실행한다 |
| 승인이 필요 없는 요청의 `apply` | `change`가 실행한다 |
| 코드가 이미 맞는 파일의 `artifact-observation record` | 변경이 닿은 Node의 파일은 `--observe`가 기록한다. 고칠 파일과 다른 파일은 고친 뒤 따로 기록한다 |
| 등록·연결 Proposal을 손으로 쓰기, 그 승인 | `finish`가 연결 초안을 만들어 제출한다(단계별로는 `implementation-check --suggest-out`의 초안을 검토해 `change <초안> --observe`). 범위 안의 authored 연결은 Balanced에서 승인 없이 적용된다([authored binding](operation-approval.md#authored-binding)) |
| `impact-review prepare --out` 뒤 파일 편집 | `impact-review record` 플래그, 또는 `finish --review` |
| `test-run record` | `finish`의 두 번째 호출이 기록한다. 단계별로 하면 선택이고, 없으면 `implementation-check`가 `no_test_run` 경고만 낸다 |
| `git record`(커밋 연결) | 선택. 연결이 없어도 Core 기능은 그대로다([Git 계약](git-integration.md)) |

생략할 수 없는 것: 승인이 필요한 요청의 실제 승인(유효한 AI 범위가 허용하면 `--ai` 또는 `--ai-decide`와 이유·근거로 기록한다.
사람 승인은 자기 터미널에서 `apply --approve`, 또는 `approve` 뒤 `--approval`을 붙인 `apply`,
또는 GUI의 승인 대기 카드. host AI는 `--non-interactive`나 `--approve`를 쓰지 않는다. 예외는 중요 값을 깨는 요청의 사람 줄(`personArgv`, `approve --non-interactive --by <이름> --reason <말>`)로, 사람이 대화에서 동의한 뒤에만 그 이름과 말로 실행한다), 실패 뒤 `recover`, 쓴 코드의 등록과 연결(초안 검토 포함). `implementation.findings: warn`은 발견을 숨기지 않고 심각도만 바꾼다.
