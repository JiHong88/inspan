# 기존 코드를 읽고 설계에 연결하기

이미 코드가 있는 앱의 설계 모델을 만드는 절차입니다. 파일 목록, 검토한 L0/L1 골격,
구역별 장부, 소스 묶음(batch)마다의 Proposal을 만듭니다.
앱 폴더, 설치된 `inspan` 명령, 소스와 테스트를 읽을 수 있는 AI 세션이 필요합니다.

[목차](README.md) · [English](../en/existing-code.md) · [사용 흐름](workflows.md) · [코드 연결](code-linking.md)

## 조사 과정에서 만드는 파일

Scanner는 파일 목록과 얕은 사실을 모읍니다. 예를 들어 “`saveTask`라는 함수가 있다”는 사실을 찾을 수 있어도,
“제목은 필수다”라는 앱 규칙까지 확정하지는 않습니다. host AI가 실제 구현과 테스트를 읽고 설계 항목을 제안합니다.

| 작업 파일 | 쉬운 뜻 | 다음 단계에서 쓰는 방법 |
| --- | --- | --- |
| inventory | 어떤 파일이 있고 무엇을 읽었는지 적은 목록 | 누락·무시 규칙·사실 확인 |
| outline JSON | 폴더·진입점·공유 식별자·생략 개수 | L0/L1 골격 Proposal 작성 |
| index | 원문을 찾아갈 수 있는 구역 색인 | 읽을 구역을 batch로 선택 |
| ledger(장부) | 어떤 구역을 누가 제안했고 무엇이 반영됐는지 잇는 작업 기록 | 최신 장부에서 다음 batch 시작 |
| batch brief | AI가 한 번에 읽을 작은 원문 묶음 | 모든 파일을 읽고 근거를 인용 |
| Proposal | 모델에 반영할 Node·관계·파일 연결 제안 | 검증과 승인 정책을 거쳐 적용 |

스캔이나 장부 생성만으로 설계 Node가 생기지 않습니다. Scanner 역할은 파일을 조사하고 Proposal을 준비합니다.
승인하거나 적용하고 앱 코드를 수정하는 권한을 그 역할에서 얻지는 않습니다.

## 파일 목록, 골격, 첫 batch

아래 예시는 기존 앱 `my-app`에 `.inspan/`이 없는 상태에서 시작합니다. `src/**`는 실제로 읽을 작은 폴더로 바꾸세요.
도구 설치는 [시작하기](getting-started.md)를 따릅니다. 명령을 모두 한 번에 실행하지 말고 각 단계의 **확인할 것**을 읽습니다.

1. **앱에 빈 설계 저장소를 만듭니다.**

        inspan init ./my-app --name "My App" --adapter codex
        cd my-app
        mkdir -p design/scan

    **확인할 것:** 앱 폴더를 정확히 골랐는지 확인합니다. 이미 `.inspan/`이 있으면 초기화를 건너뛰고 기존 모델을 읽습니다.
    `init`은 Git 저장소를 만들지 않습니다. `--adapter codex`는 `AGENTS.md`에 지침을 연결하며, 도구에 따라 `claude`나 `both`로 바꿉니다.
    저장소가 이미 있으면 앱 루트에서 `inspan adapter install codex`로 연결합니다.
    연결 후 그 폴더에서 AI 세션을 시작하거나 지침을 다시 읽힙니다.

    프리셋은 managed를 켭니다. 기존 앱에 켜면 관리 범위의 코드 전체에 등록·연결을,
    구현 레이어 Node에 확정 코드 연결을, L6에는 확정 테스트 연결도 요구하여 누락이 남은 일로 잡힙니다.
    기본 init으로 필요한 부분부터 등록하고, 나중에 범위를 관리하려면 Config Proposal과 현재 정책의 승인을 거칩니다.
    자세한 범위는 [코드 연결](code-linking.md), [lite 흐름](https://github.com/hypeup-labs/inspan/blob/main/docs/lite-workflow.md),
    [CLI 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md)을 보세요.

2. **앱 루트에서 파일 목록을 만듭니다.**

        inspan scan inventory . --role 'design/scan/**=ignored' --out design/scan/inventory.json

    **확인할 것:** 출력의 Git 정보와 `warnings`를 먼저 읽습니다. 중첩 저장소나 바깥 저장소의 무시 규칙이 앱을 가리고 있으면 해결한 뒤 다시 스캔합니다.
    비밀이 든 운영 설정도 이 단계에서 `--role 'config/application-prod.yml=ignored'`처럼 제외합니다.
    예제의 `design/scan/**` 규칙은 작업 산출물이 다음 스캔의 입력에 섞이지 않게 합니다. 첫 스캔에 파일이 없으면 이 규칙은 아무 파일과도 일치하지 않을 수 있습니다.

3. **읽지 못한 파일과 이유를 확인합니다.**

        inspan scan status design/scan/inventory.json

    **확인할 것:** 역할별 개수, `notScannedSummary`, `warnings`, `harness`를 읽습니다.
    성공 종료는 모든 파일을 읽었다는 뜻이 아닙니다. 제외·지원하지 않는 언어·크기·읽기 실패를 구분하고 필요한 규칙을 정합니다.

4. **스캔 장부를 만들기 전에 골격을 작성하고 적용합니다.**

        inspan scan outline design/scan/inventory.json --out design/scan/outline.json
        inspan agent show scanner --section survey

    **확인할 것:** outline의 폴더·진입점·사실·생략 개수를 읽습니다. 이 출력은 JSON이며 자동으로 만든 설계가 아닙니다.
    트리가 크면 `--root`로 범위를 좁히고 새 출력 이름으로 다시 조사합니다.

    AI에게 원문을 읽고 `design/scan/skeleton.proposal.json`을 작성하게 합니다. L0 루트 하나에는 inventory hash,
    영역 ID, 공통 용어를 적고 L1 영역 Node에는 모듈 glob과 뒤에 채울 slot 계획을 적습니다.
    모든 소스 폴더는 모듈 glob에 포함되거나 이유를 적은 `unmapped` 항목에 들어가야 합니다.
    `sl_task_validation` 같은 slot은 채울 책임을 정한 계획이며 빈 Node를 만드는 것이 아닙니다.

        inspan validate-proposal design/scan/skeleton.proposal.json --inventory design/scan/inventory.json
        inspan change design/scan/skeleton.proposal.json --inventory design/scan/inventory.json

    `standard`에서는 사람이 자기 터미널에서 골격을 검토하고 `change`가 출력한 명령으로 승인합니다.
    유효한 `all`에서는 AI가 자기 이름·이유·근거로 승인할 수 있습니다. 적용을 마친 뒤에만 이어갑니다.

5. **검토한 L0/L1 초안을 별도 Proposal로 승격합니다.**

        inspan open-items --category drafts --details --format json --no-ledger

    골격 Node만 고릅니다. 각 행의 `answerTemplate`을 `design/scan/skeleton-settle.json`의 `settle` 배열에 넣고,
    `action`을 `promote`로 정한 뒤 검토 이유를 채웁니다. 바깥 객체는 `{"settle": [...], "to": "review"}`이며
    Node ID와 revision은 보고서의 실제 값을 사용합니다.
    선택한 Node가 `estimate`라면 [질문 처리 절차](scan-workflow.md)로 열린 질문부터 답합니다.

        inspan answers design/scan/skeleton-settle.json --out design/scan/skeleton-promote-1.proposal.json
        inspan change design/scan/skeleton-promote-1.proposal.json

    **확인할 것:** 상태 전환은 일반 승인 정책을 따릅니다. L0와 L1은 승인 조건이 달라 별도 파트로 나뉠 수 있습니다.
    한 파트를 적용하면 그 `part.nodeIds`를 정리 입력에서 뺍니다. 남은 Node를 다시 읽고 현재 revision으로
    새 입력 파일과 `--out`을 준비합니다. `remaining`이 0보다 크면 반복합니다.
    이미 적용한 항목의 이전 revision을 다시 사용하면 `SETTLE_STALE`이 나옵니다.
    선택한 Node가 `review`인지 확인한 뒤 batch를 만듭니다.
    AI 결정 모드에서는 `answers`에 `--ai NAME`을 붙이고 반환된 `next` 명령을 사용합니다.

6. **확인한 파일을 구역 색인으로 만듭니다.**

        inspan scan index design/scan/inventory.json --out design/scan/index.json

    **확인할 것:** `source`·`test`·`doc`와 패키지 매니페스트가 대상입니다. 필요한 다른 설정은 비밀을 제외한 뒤 `--include-config`로 넣습니다.
    `unindexed`의 파일과 이유도 확인합니다. 색인의 `design` 분류가 곧 검토된 설계라는 뜻은 아닙니다.

7. **이 앱과 색인을 잇는 장부를 만듭니다.**

        inspan bulk ledger init design/scan/index.json --project . --out design/scan/ledger-1.json

    **확인할 것:** 앱 루트와 색인의 원문 루트가 맞아야 합니다. `PROJECT_ROOT_DIFFERS`가 나오면 대상 경로부터 확인합니다.
    인벤토리·색인·장부는 `.inspan/` 밖의 작업 파일입니다. 출력 파일은 새 이름을 쓰고 이전 기록을 보관합니다.
    `SKELETON_REQUIRED`는 적용된 골격이 없다는 뜻입니다. 4단계로 돌아갑니다. 골격 Proposal 파일만 작성한 상태로는 부족합니다.
    사람이 작은 앱에서 골격을 생략하기로 했다면 `bulk ledger init --no-skeleton`으로 그 선택을 기록합니다.
    이미 골격이 있는 프로젝트에서는 사용할 수 없습니다.

8. **작은 batch를 읽고 제안을 장부에 연결합니다.**

        inspan agent show scanner --brief
        inspan bulk batch design/scan/ledger-1.json --index design/scan/index.json --path 'src/**' --id b_src --inventory design/scan/inventory.json --brief-out design/scan/src.batch.json --out design/scan/ledger-2.json

    **확인할 것:** AI가 `src.batch.json`의 모든 구역과 파일을 읽었는지 확인합니다. 묶음에 담긴 `fileId`·`factIds`로 근거를 찾습니다.
    폴더 전체가 너무 크면 더 작은 `--path`를 선택합니다. AI는 기존 Node를 검색한 뒤 한 batch에 Proposal 하나를 작성합니다.
    source·test 파일의 Artifact와 확인 가능한 binding도 함께 제안합니다.
    brief의 골격 계획과 `filled` 항목도 읽습니다. 새 Node는 `skeleton:sl_…`를 인용하고, 계획 밖 내용은
    `skeleton:outside`와 이유를 적습니다. 하나만 허용하는 slot에는 기존 Node를 재사용합니다.
    미해결 가정은 해당 Node의 열린 `content.x-inferred` 항목으로 남깁니다.

    AI가 `design/scan/src.proposal.json`을 저장한 뒤 장부 작성자가 연결합니다.

        inspan bulk link design/scan/ledger-2.json b_src --proposal-file design/scan/src.proposal.json --out design/scan/ledger-3.json

    연결은 질문·가정·계획을 장부에 반영하는 작업이며 모델 적용이 아닙니다. 답변을 받아 제안이 바뀌면 같은 `proposalId`로 다시 연결합니다.
    이후 명령은 항상 최신 장부를 사용하고 `--out`에는 새 파일명을 줍니다.

9. **근거를 검증하고 batch Proposal을 적용합니다.**

        inspan validate-proposal design/scan/src.proposal.json --project . --inventory design/scan/inventory.json --index design/scan/index.json

    **확인할 것:** 참조·내용 오류와 경고를 해결하고, 열린 질문과 추론을 확인합니다. 검증 통과가 의미의 정확성을 보장하지는 않습니다.
    Scanner는 Proposal·batch ID·연결한 장부·검증 결과·질문을 인계합니다. 권한이 있는 적용 담당자가 일반 변경 흐름을 실행합니다.

        inspan change design/scan/src.proposal.json --project . --inventory design/scan/inventory.json --index design/scan/index.json

    승인 대기(종료 코드 4)라면 출력된 절차를 따릅니다. 특히 기존 파일의 확정 binding을 더하는 제안도 정책에 따라 승인이 필요합니다.
    역할 문서를 읽었다는 이유로 AI가 사람의 결정을 대신 만들지 않습니다.

10. **등록한 파일의 첫 기준선을 기록합니다.**

        inspan artifact-observation record --state unobserved --project .

    **확인할 것:** 등록 적용 뒤, 관찰 기록이 없는 Artifact에 현재 파일과 설계의 기준을 남깁니다. 출력의 성공·실패와 대상 파일을 확인합니다.
    이 기록은 앱 실행·테스트 통과의 증거가 아닙니다. 전체 초기 등록에서는 다른 batch의 미관찰 Artifact도 대상이 될 수 있습니다.

11. **진척, 질문, draft를 확인합니다.**

        inspan bulk status design/scan/ledger-3.json --index design/scan/index.json --project .
        inspan open-items --category scan,questions,estimates,drafts --details --ledger design/scan/ledger-3.json --index design/scan/index.json

    **확인할 것:** 장부의 반영 상태, 열린 질문·가정, 생성한 draft를 읽습니다. 다음 batch는 최신 장부에서 이어갑니다.
    답변·정리 입력의 형식, 근거, 파트 반복 방법은 [질문과 draft 정리](scan-workflow.md)를 따릅니다.
    선택한 범위를 처리한 뒤 최신 장부로 검사합니다.

        inspan open-items --fail-on scan --ledger design/scan/ledger-3.json --index design/scan/index.json

    이 게이트는 미완료 조사 작업, 차단 질문, 충돌, 기한을 넘긴 draft를 검사합니다. 종료 코드와 함께 상태와
    `not_checked` 범주도 읽습니다. 코드 수정과 테스트는 [코드 연결과 완료](code-linking.md),
    코드 이관 완료 판정은 [스캔 작업 흐름](scan-workflow.md)의 별도 cutover 절차를 따릅니다.

## 누락되거나 맞지 않는 조사 결과

| 주의점 | 왜 확인하나요? | 어떻게 처리하나요? |
| --- | --- | --- |
| 앱 자신의 Git 루트 | 중첩 저장소나 바깥 저장소의 무시 규칙 때문에 파일이 모두 `ignored`가 될 수 있음 | Git 경고부터 읽고 해당 앱 저장소에서 스캔. 별도 저장소라면 그 앱의 모델·장부도 구분 |
| 읽지 못한 파일 | 성공한 스캔에도 제외·읽기 실패·크기 제한이 있음. 함수·타입 등의 `unit` 사실과 `import` 사실은 Python·JS·TS·Java 대상 | `scan status`에서 이유 확인. 다른 언어도 파일 목록·원문에 포함될 수 있으며, 매니페스트·Markdown 제목·설정 사실은 별도로 존재 |
| 숨김 하네스와 CI 설정 | `.claude` 같은 숨김 폴더는 기본 제외. `.github`는 조사하지만 일반 CI config는 기본 색인에서 제외 | `harness`에 나온 `--role` 규칙으로 필요한 숨김 파일을 열고, 검토한 설정은 `scan index --include-config`로 색인 |
| 비밀 설정 | batch 본문은 원문이므로 비밀이 AI 입력이나 Proposal로 넘어갈 수 있음 | inventory 단계의 `--role '<glob>=ignored'`로 제외. `.env`·`.env.*`는 항상 제외되지만 `.env.example`·`.env.sample`·`.env.template`은 예외이므로 내용 확인 |
| 파일 수와 batch 크기 | inventory 기본 상한은 ignored를 제외한 5,000개, 색인·장부는 2,000개 파일. batch 기본 예산은 40,000자 | 앱 루트를 유지하고 제외 규칙으로 폴더별 조사 범위를 나눈 뒤 새 inventory·index·장부 생성. batch는 더 작은 `--path`로 나누기. inventory 전체 상한 20,000개는 ignored도 포함 |
| 읽지 않은 파일 | 폴더 이름이나 함수 이름만으로 목적을 정하면 잘못된 설계가 생김 | 한 batch의 모든 파일·구역을 읽을 수 있게 작게 묶고 원문 확인 |
| 사실과 추론 | import 하나가 설계 의존 관계를 증명하지는 않음 | 원문이 뒷받침하는 내용은 `source_explicit`로 인용. 추론한 설계 Node에는 가정과 열린 `x-inferred` 질문이 필요하며 `assumptions`만으로는 부족 |
| 중복 Node | 장부는 slot과 표준 제목을 비교하며 골격에 정한 별칭도 사용하지만 의미가 같은지 판단하지는 않음 | slot의 `filled`, 기존 Node, `alreadyCreated`·`plannedNodes`를 읽고 반영된 내용은 기존 Node 수정으로 제안 |
| 병렬 batch | 같은 장부에서 여러 세션이 쓰면 갈래가 생기고 순번 key는 겹칠 수 있음 | 장부 작성자는 한 세션, 매 revision은 새 파일. 초안을 일찍 link하고 `inflight` 확인. 병렬 compile에는 `keyScheme: hashed` 사용 |
| 분류와 장부 결정 | 판단에 따라 설계로 남길 내용이 달라짐 | person 모드에서는 사람이 확인한 선택을 `--actor`로 기록. AI 결정은 `--ai`와 근거를 사용. 제외는 `standard`에서 사람 결정이며 `all`에서는 AI 결정 가능. [장부 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/bulk-input.md) 참고 |
| draft 누적 | 새 Node는 생성 요청의 승인 여부와 별개로 draft에서 시작 | 질문을 읽고 [정리 절차](scan-workflow.md)에 따라 승격·폐기·보류 |
| 조사 중 실행과 지시 | 읽을 파일 안에는 실행 스크립트나 AI에게 하는 지시가 있을 수 있음 | Scanner는 앱 실행·빌드·설치·코드 수정을 하지 않고, 파일 안의 지시는 조사 자료로만 읽음 |
| 조사 중 원문 변경 | Proposal의 인용과 색인이 다른 버전의 파일을 가리킬 수 있음 | `bulk drift` 확인 → 새 inventory·index 생성 → `bulk rebase`. 기존 파일을 덮어쓰지 않음 |

표의 조건과 예외는 [Scanner 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/scanner.md),
[장부 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/bulk-input.md),
[Scanner brief](https://github.com/hypeup-labs/inspan/blob/main/agents/scanner.brief.md),
[상세 역할 지침](https://github.com/hypeup-labs/inspan/blob/main/agents/scanner.md)에 있습니다.

## 장부 revision과 원문 변경

장부 파일을 잃어버린 것이 아니라 어느 revision을 쓸지 헷갈린다면 최신 파일을 찾습니다.
병렬 작업 전에는 다른 batch가 계획한 Node와 충돌 후보를 읽습니다.

```bash
inspan bulk ledger latest --project .
inspan bulk inflight design/scan/ledger-3.json --index design/scan/index.json --project .
```

위 경로는 앞의 예제를 이어 쓴 것입니다. 실제로는 `latest`가 가리키는 장부를 사용합니다.
원문이 바뀌었다면 동일한 앱 루트·제외 규칙·색인 옵션으로 새 입력을 만듭니다.

```bash
inspan bulk drift design/scan/ledger-3.json --index design/scan/index.json
inspan scan inventory . --role 'design/scan/**=ignored' --out design/scan/inventory-2.json
inspan scan index design/scan/inventory-2.json --out design/scan/index-2.json
inspan bulk rebase design/scan/ledger-3.json --index design/scan/index.json --new-index design/scan/index-2.json --out design/scan/ledger-4.json
```

처음 스캔에 비밀 제외나 하네스 포함 규칙을 더했다면 다시 줄 때도 유지합니다. 처음 색인에 `--include-config`를 썼다면 새 색인에도 사용합니다.
rebase 뒤에는 변경·삭제된 구역과 다시 검토할 batch를 읽고, 영향을 받은 Proposal을 수정·검증·연결합니다.
rebase가 모델을 자동으로 고치거나 다시 승인하지는 않습니다.

## batch 내용 검토

첫 batch는 사람이 원문·Proposal·질문을 함께 읽습니다. 조사 범위를 넓히기 전에 다음 항목을 확인합니다.

- 각 Node의 내용과 관계를 인용한 원문이 뒷받침하는지, 추론한 내용은 추론으로 기록했는지
- 제안한 책임이 계획한 slot에 속하고 기존 Node와 중복되지 않는지
- 코드·테스트 binding이 설명한 동작을 실제로 구현하거나 검증하는 파일을 가리키는지
- 미해결 가정이 열린 질문으로 남아 있는지. 바꾸고 싶은 동작은 기존 코드가 하는 일과 별도로 기록했는지
