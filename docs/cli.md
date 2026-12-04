# CLI reference

CLI는 설치 진입점과 프로젝트 초기화를 맡고, 승인·영향 분석·트랜잭션 로직을 복제하지 않는다.
`compile_proposal`, `prepare_apply`, `apply_changeset`,
`recover_transaction`, `prepare_rollback`, `ModelQuery`, `HistoryQuery`, `validate_project`와
영향 처리 API를 호출한다.

실행 명령은 `inspan`이다. 도움말·버전·오류 메시지(`run 'inspan init'`)에도 이 이름이 쓰인다.
`inspan --help`는 명령별 한 줄 설명을, `inspan <command> --help`는 인자 설명을 보여준다.
역할 지침·lite 흐름·평가가 쓰지 않는 명령 9개(`ingest`, `interview`, `hook`, `edge`, `render`, `report`, `artifact`, `restructure-context`, `related`)는 `--help` 목록에서 빼고 끝에 이름만 적는다(`main.HIDDEN_COMMANDS`).
그대로 실행되고, 한 줄 설명은 각자의 `--help`에 있다. `guard`(병합 가드 hook과 머지 게이트 CI 워크플로)는 init과 문서가 안내하므로 목록에 나온다.
공식 진입점은 `inspan`뿐이다(`python -m inspan`도 같다).

## 실행 환경과 패키지 경계

Python 3.10 이상에서 실행한다. 설치·업데이트·제거 절차는 [시작 가이드](../guide/ko/getting-started.md)에 있다.
런타임 의존성은 `jsonschema`와 `rfc3339-validator` 두 개다. 두 번째는 스키마의 `format: date-time`을
어느 환경에서나 같은 방식으로 검사하기 위한 것으로, 없으면 import 시점에 오류를 낸다(`resources.require_date_time_format`).
`setuptools`는 격리된 빌드 환경에서만 사용한다.

코드는 `src/inspan/` 하나의 패키지이고, `schemas/`·`agents/`·`adapters/`·`docs/`는 패키지가 아닌 데이터 폴더다.
wheel은 이 폴더들을 `inspan/` 안에 데이터로 넣는다(`schemas/`의 스키마와 content registry 포함).
소스 배포본(sdist)도 제품 소스와 번들 계약을 포함한다. `MANIFEST.in`은 테스트·로컬 실험·결과를 제외하며, 테스트와 fixture는 Git 저장소에서 받는다.
원본 checkout과 편집 설치는 같은 파일을 저장소 최상위에서 읽는다. 설치 후 저장소의 위치나 현재 작업 디렉터리에 의존하지 않는다.
에이전트 지침은 저장소의 [공통 규칙](../agents/common.md), [Interview](../agents/interview.md),
[Modeling](../agents/modeling.md), [Change Planning](../agents/change-planning.md),
[Implementation](../agents/implementation.md)에 있으며,
wheel에 함께 포함된다. `inspan agent show <role>`로 필요한 지침과 실제 설치 경로를 조회한다.
`docs/`의 계약 문서와 `adapters/`의 연결 규칙도 포함한다.
Codex·Claude Code·Cursor·Gemini CLI·Copilot 연결은 `init --adapter` 또는 기존 프로젝트의 `adapter install`로 선택한다. [AI Adapter 문서](ai-adapters.md)를 참고한다.

`inspan ingest`와 `inspan interview`는 파일·대화·혼합 입력의 출처·질문·답변·인계를 관리한다.
문서별 전문 reader·질문 표시·의미 판단은 AI 도구가 담당한다. [입력 CLI 계약](intake.md)을 참고한다.
`inspan bulk scan/classify/status`는 폴더 하나를 통째로 목록화하고(경로·크기·SHA-256·텍스트 여부) 사람이
설계 / 참고 / 제외로 분류한 기록을 작업 문서로 남긴다. 폴더 이름으로 설계 여부를 추측하지 않으며 Node를 만들지 않는다.
구역·장부·원문 변경 추적까지의 계약은 [대량 입력](bulk-input.md)이 정본이다.

```sh
inspan bulk scan ./docs --out catalog.json
inspan bulk classify catalog.json --actor "user" --rule '**/*.jpg=exclude' --rule '**/*.md=reference' \
  --rule 'arc/**=design' --out catalog-2.json      # 규칙은 순서대로, 마지막 일치가 이긴다
inspan bulk classify catalog-2.json --actor "user" --file f_<id> --as exclude --note "초안" --out catalog-3.json
inspan bulk status catalog-3.json                        # 미분류 파일과 개수. readyForIndexing
inspan bulk index catalog-3.json --out index.json        # 설계·참고 텍스트를 제목 단위 구역으로 자른다(분류가 끝나야 한다)
inspan bulk sections index.json --file arc/00_컨셉.md --leaf   # 구역 목록(본문 없음). --group sec_<id>는 그 아래 전부, --path '<glob>'는 경로가 맞는 파일
inspan bulk section index.json sec_<id> --format markdown      # 구역 본문을 원본에서 다시 읽어 출력. 원본이 바뀌면 SOURCE_CHANGED

inspan bulk ledger init index.json --project /path/to/app --out ledger.json   # 색인 하나·프로젝트 하나의 반영 장부
inspan bulk ledger latest --project /path/to/app   # 사슬의 최신 장부와 그 색인(<앱>/design/과 그 아래·<앱>/·현재 폴더; 머리가 둘 이상이면 ambiguous)
inspan bulk batch ledger.json --index index.json --group sec_<상위> --priority sec_<기준> \
  --id b_01_vision --brief-out batch-1.json --out ledger-2.json           # 잎 구역을 묶어 host AI용 지시서(JSON)를 쓴다(--max-chars 1..200,000, 기본 40,000)
inspan bulk batch ledger.json --index index.json --sections-file ids.txt --brief-out batch-3.json --text-out batch-3.txt --out ledger-3.json   # ID 목록 파일, 본문만 따로
inspan bulk batch ledger.json --index index.json --from-ledger other/ledger-2.json --from-batch b_07 --brief-out batch-7.json --out ledger-3.json   # 다른 장부의 묶음 다시 묶기
inspan bulk split ledger.json --index index.json --path 'backend/**/workorder/**'   # 한도를 넘는 선택을 폴더 단위 묶음 후보로(읽기 전용, groups[].select)
inspan bulk batch ledger.json --index index.json --path 'src/cart/**' --brief-out batch-2.json --out ledger-2.json   # 경로 glob으로 파일 단위 선택
inspan bulk link ledger-2.json b_01_vision --proposal-file proposal.json --out ledger-3.json   # 묶음 ↔ Proposal
inspan bulk link ledger-3.json b_02 --unlink --out ledger-4.json   # 버린 초안의 연결 해제(ChangeSet이 있으면 거절, 버린 ID는 retiredProposalIds)
inspan bulk link ledger-3.json b_02 --withdraw --reason "b_05로 다시" --out ledger-4.json   # 묶음 취소(최종): inflight에서 빠져 withdrawn에 남고 구역을 들지 않음(reflected·판단 수 불변, 그 묶음만 든 구역은 batched→pending; 적용됐으면 거절, 실패·되돌림은 허용; 다시 link는 BATCH_WITHDRAWN이고 새 묶음으로 다시 묶음)
# bulk link의 --project: 적용 여부를 볼 프로젝트(기본은 장부에 저장된 경로). 사본·이동한 프로젝트에서 --unlink·--withdraw를 쓸 때 지정
# batch·link·decide·rebase는 더 새 revision이나 갈라진 머리가 있으면 stderr에 LEDGER_NOT_NEWEST·LEDGER_FORKED를 낸다(쓰기는 막지 않음)
inspan bulk merge work/b1/ledger-2.json work/b2/ledger-2.json --out ledger-3.json   # 갈라진 머리를 새 revision 하나로(mergedHashes; --rename-conflicts; 한쪽이 판단하고 다른 쪽이 묶은 구역은 decidedAcrossBatches)
inspan bulk inflight ledger-3.json --index index.json --path 'src/cart/**' --batch b_03   # 적용 전 묶음과 연결된 초안이 만들 Node(plannedNodes, 겹치면 contested·owner, 이미 반영된 구역을 다시 묶었으면 rework·reflectedBy, 프로젝트에 이미 있는 Node는 alreadyCreated(nodeId·만든 묶음), 버려진 묶음은 superseded, 취소된 묶음은 withdrawn, 색인에서 사라진 구역은 missingSectionIds, 버린 Proposal이 적용됐으면 retiredApplied, 같은 Node·Edge·Artifact를 바꾸면 contestedUpdates, 같은 구역을 인용한 다른 제목은 sharedSources; --batch는 내 묶음을 목록에서 빼고 mine에 자기 contested·alreadyCreated 또는 비행 밖 state; --with-ledger는 갈라진 다른 머리도 읽음(병합이 거부할 충돌은 이쪽 것을 읽고 withLedgers.conflicts에); 읽기 전용)
inspan bulk decide ledger-3.json sec_<a> sec_<b> --file ref/notes.md --index index.json --as reference --reason "관찰 메모" \
  --actor "user" --out ledger-4.json                            # 여러 구역·파일 전체를 한 revision으로
inspan bulk status ledger-4.json --index index.json              # 구역별 pending/batched/reflected/reference/excluded/deferred
inspan bulk status ledger-4.json --index index.json --summary    # 구역 목록 없이 진척·묶음·경고만
inspan bulk where ledger-4.json notes.md#access --index index.json   # 구역 → 묶음·ChangeSet·후보 Node(읽기 전용; REF --ledger L 형식도 됨; 옮긴 사본은 --root, 아니면 index_root_outside_project 경고)
inspan bulk map ledger-4.json --index index.json --file arc/00_컨셉.md --format markdown --lang ko   # 문서 → 구역 → Node·열린 질문 대응표(읽기 전용; html도)
inspan gui --project /path/to/app --ledger ledger-4.json --index index.json   # 전체 플로우 화면에 읽기 전용 "문서에서 모델로" 카드(= bulk map)
inspan bulk drift ledger-4.json --index index.json --suggest-out drift-proposal.json --fail-on warning   # 원문이 바뀐 구역과 그 묶음의 Node
inspan bulk scan ./docs --out catalog-5.json && inspan bulk classify catalog-5.json --actor "user" --rules-from catalog-2.json --out catalog-6.json
inspan bulk index catalog-6.json --out index-2.json && inspan bulk rebase ledger-4.json --index index.json --new-index index-2.json --out ledger-5.json
inspan bulk status ledger-5.json --index index-2.json --root /new/place/docs   # 옮긴 폴더에서 같은 색인 읽기(section·batch·split·drift도)
```

이미 코드가 있는 앱은 `inspan scan`이 파일 역할(소스·테스트·설정·문서·자산·생성물·무시)과 얕은 사실(매니페스트 이름·의존성, export·테스트 케이스 이름,
파일 간 import, 문서 제목, 설정 파일 종류)을 경로·줄 근거와 함께 모은다. Node를 만들거나 레이어를 짐작하지 않는다. 설계 복원은 Scanner 역할의
호스트 AI가 Proposal로 쓰고, `validate-proposal --inventory`가 `scan:<id>` 근거를 검사한다. 계약은 [Scanner](scanner.md)가 정본이다.
읽을 수 없는 파일은 `skipped`(`unreadable`)에 남고 스캔은 계속된다. `--max-files`는 `ignored`가 아닌 파일만 센다. 숨김 폴더는 `ignored`가 아닌
`--role`이 점으로 시작하는 조각으로 이름을 적을 때만 포함하고(`mobile/.maestro/**=test`), 그 안에서도 규칙이 맞는 파일만 담는다. 건너뛴
AI 하네스 폴더(`.claude`·`.codex`·`.cursor`·`.agents` 등)는 `warnings`가 여는 `--role` 규칙과 함께 이름을 댄다. 바깥 저장소가 폴더를 무시해
모든 파일이 `ignored`이거나 자기 `.git`이 있는 중첩 저장소가 있으면 `warnings`가 원인과 해결(앱 자신의 저장소에서 스캔)을 적는다. `.env`·`.env.*`(`.env.example` 등 제외)는 언제나 뺀다. 이미 Artifact가 있는 앱을 다시 스캔하면 `--suggest-out`은 새 파일만 담는다. 그 `.inspan`을 읽지 못하면(초기화가 덜 됨·잠김·복구 필요) 스캔은 실패하지 않고 stderr에 `PROJECT_UNREADABLE` 경고를 낸 뒤 모든 소스·테스트 파일을 제안한다.

```sh
inspan scan inventory ./app --role 'dist/**=source' --out inventory.json --suggest-out artifacts.proposal.json
inspan scan status inventory.json                                # 역할·언어·사실 개수, 읽지 못한 파일과 이유, 경고, 색인에서 빠지는 하네스·CI 설정(harness)
inspan scan index inventory.json --out index.json                # 대량 입력 호환 색인(구역마다 factIds) → inspan bulk ledger init/batch/link/status
inspan scan index inventory.json --include-config --out index.json   # 설정 파일(Terraform·Spring·CI 등)도 reference로
inspan validate-proposal proposal.json --project ./app --inventory inventory.json --index index.json   # --index: 지시서의 sec_ ID도 그 파일 근거로 센다
inspan validate-proposal proposal.json --project ./app --index index.json   # 문서 색인만: 인용한 구역을 그대로 옮긴 Node 글을 경고
inspan bulk batch ledger.json --index index.json --path 'src/cart/**' --inventory inventory.json --brief-out batch.json --out ledger-2.json   # 사실마다 이름(facts)
```

`drift`는 색인의 파일을 다시 잘라 비교한다. `changed`(같은 ID·다른 본문 해시), `removed`, `added`, `moved`(같은 본문·다른 ID, 앵커 없는
제목 수정), `file_missing`을 내고, 반영된 구역이면 그 묶음의 ChangeSet과 Node ID를 붙인다(warning). 색인은 해시만 두므로 이전 본문은
없다. `--suggest-out`은 바뀐 구역마다 차단 질문 하나를 든 `needs_clarification` Proposal 초안을 쓸 뿐 모델을 건드리지 않는다.
바뀐 원문을 계속 따라가려면 다시 `scan` → `classify --rules-from`(이전 카탈로그의 규칙과 파일별 결정을 경로로 재적용) → `index`로
새 색인을 만들고 `rebase`로 장부를 옮긴다. 구역 ID는 본문 수정에 안정적이라 묶음·판단은 그대로 이어지고, 사라진 ID는 결과에 보인다.
scan 색인이면 `scan inventory` → `scan index` → `rebase`다.
`rebase --out`이면 stdout은 새 revision 요약과 `droppedSectionIds`·`changedSectionIds`·`changedSections`이고, `--out`이 없으면 stdout이 새
장부 전체이며 사라진 ID는 stderr의 `SECTIONS_DROPPED` 경고로 나온다. 묶음에 든 구역의 본문이 바뀌었으면 `--out`과 상관없이 stderr에
`SECTIONS_CHANGED`(모델은 옛 원문 기준), 다른 폴더에서 만든 색인이면 `ROOT_CHANGED`를 내고 장부에 새 `root`를 적는다. `rebase --project`는
옮긴 프로젝트를 장부에 적는다. 장부 `status`는 색인 파일이 바뀌었으면 `sources_changed`, 색인 폴더가 없으면 `index_root_missing`,
`--root`로 다른 폴더를 읽으면 `index_root_changed`, scan 색인의 `root`가 프로젝트 앱 폴더와 다르면 `project_root_differs`를 경고한다
(`ledger init`은 같은 경우 장부를 쓰고 stderr에 `PROJECT_ROOT_DIFFERS`). `rebase`는 새 색인이 같은 경로로 주지 않는 옛 파일·사실 ID
(`scan:f_`·`scan:sf_`)를 `previousFileIds`에 남겨 옛 근거가 계속 풀리게 하고, 내용이 같은 사본에 옛 ID가 넘어가면 옛 경로를 지키며
stderr에 `REUSED_FILE_IDS`를 낸다. 장부와 맞지 않는 색인은 `INDEX_MISMATCH`이고 `rebase`·`--root`를 안내한다.
장부는 위치와 무관한 색인 내용 해시(`indexContentHash`)도 담아, 옮긴 폴더에서 다시 만든 같은 색인도 받아들인다. `batch`·`drift`는 `--out`과 `--brief-out`·`--suggest-out`을 모두 먼저 검사해,
하나라도 쓸 수 없으면 아무 파일도 만들지 않는다.
`inspan gui --ledger --index [--root <새 폴더>]`는 시작할 때 두 파일을 한 번 읽어 잘못된 경로·장부면 바로 실패하고, 실행 중 읽기 실패는 진척 카드에
오류로 보인다. `--ledger`가 없으면 이 프로젝트의 마지막 장부와 그 색인을 스스로 찾고, 실행 중 새 판이 생기면 그 판을 따라간다([GUI 장부 자동 찾기](gui.md), `--no-ledger`로 끈다). 카드는 GUI 프로젝트 기준으로 세며, 장부를 만든 프로젝트와 다르면 경고한다.

장부는 묶음(구역 목록과 `proposalId`, `link --proposal-file`이 복사한 Proposal의 질문·가정)과 Node가 되지 않는 판단만 저장한다.
`map`은 파일·구역·Node·질문을 한 번에 잇는다. 연산 `sourceRefs`가 인용한 Node(인용한 Artifact 연산이면 그 Artifact에 묶인 Node)는 `exact`(구역 ID, scan 색인이면 `scan:f_…`·`scan:sf_…`가 가리키는 구역), 파일에 등록된 Artifact가 묶은 Node는 `boundNodeIds`, 인용 없이 묶음이 쓴 Node는 `approx`(제목
단어가 가장 겹치는 구역을 힌트로. 인용된 Artifact로만 `exact`인 Node도 쓴 묶음의 `approx`를 유지한다), 질문의 `relatedOpIds`는 적용된 ChangeSet의 연산 ID로 Node에 잇는다. `reflected`는 저장하지 않고 매번 계산한다:
`proposalId`에서 `compile`과 같은 규칙으로 ChangeSet ID를 만들어 프로젝트에 적용돼 있고 되돌려지지 않았으면 그 묶음의 구역이
반영된 것이다. 적용 전에는 묶음이 `not_applied`로, 되돌려졌으면 `reverted`로 보인다. 그래서 장부와 모델이 어긋날 수 없다. 묶음보다 나중에 기록한 판단은 그 묶음보다 우선한다(묶음에 넣었지만
Node가 되지 않은 구역을 참고로 돌릴 때). 이미 묶인 구역은 `--allow-rebatch`, 판단이 있는 구역은 `--include-decided`
없이는 다시 묶지 않는다.

구역 ID는 제목의 `<a id>` 앵커가 있으면 `경로#앵커`, 없으면 `경로/제목 경로`의 uuid5다. 본문만 바뀌면 ID는 같고
해시만 바뀌고, 앵커 없는 제목을 고치면 새 구역이 된다. 장부가 세는 단위는 잎 구역과 자기 본문이 있는 상위 제목 구역이다.

`decide`는 구역 ID 여러 개와 반복 가능한 `--file`(색인 경로 또는 파일 ID: 그 파일의 세는 구역 전부)을 받아 revision 하나에
기록한다. 대상이 없으면 `INVALID_DECISION`, 없는 파일은 `UNKNOWN_FILE`이다. 장부 `status`는 항상 `progressByClassification`
(design / reference별 개수)을 내고, `--summary`는 `sections`만 뺀다. `where`는 구역 ID·`경로#앵커`·경로(고유한 끝부분도 됨)를
받아 그 구역(제목이면 아래 구역 포함)의 상태·묶음·ChangeSet과 Node 후보(`candidates`)를 보인다. 살아 있는 어느 ChangeSet이든
연산 `sourceRefs`가 구역을 가리킨 Node는 `match: sourceRef`로 앞에(뒤 묶음의 우선 참조 인용, 재묶음 앞 묶음 포함), 반영 ChangeSet이
인용 없이 쓴 나머지는 `match: text`로 뒤에 오며 각각 제목 단어 일치 `score` 순이고 `changeSetIds`로 출처를 밝힌다. 인용된
`create/update_artifact`는 그 Artifact가 묶인 Node를 `match: sourceRef`로 만들고, 구역 파일에 등록된 Artifact가 묶은 Node는
그 사이에 `match: binding`(`artifactIds`·`bindings`, 파일 단위 모델 사실이지 인용이 아님)으로 온다. 그런 연산이
만들거나 바꾼 Edge는 `edges`, 지워진 Node는 `missingNodeIds`(인용된 것은 `missingSourceRefNodeIds`에도), 지워진 인용 Edge는
`missingEdgeIds`에 둔다. 인용된 삭제 연산은 싣지 않는다. `text` 후보는 힌트이지 소유 증명이 아니다. 경로가 여럿에 맞으면 `AMBIGUOUS_PATH`, 없는 앵커는 `UNKNOWN_SECTION`이다.
Change Planning은 조회·컴파일·준비 명령으로 영향 검토와 실행 인계를 수행하는
지침이다. `inspan plan` 명령이나 자동 후속 수정 실행기는 없다.

## 사용자 프로젝트와 초기화

초기화 대상은 **이미 존재하는 앱 디렉터리**다. 새로운 앱이면 먼저 빈 폴더를 만든다.

```bash
mkdir my-project
inspan init my-project --name "My Project"
cd my-project
inspan validate
inspan list
```

`--adapter`와 `--preset`이 없는 `init`으로 다음 항목이 생성된다. Node·Edge·View·Artifact는 비어 있으며 AI가 설계를 만들어 주거나
앱의 프론트엔드·백엔드를 스캐폴딩하는 명령이 아니다.

```text
my-project/
├── ...기존 앱 파일...
├── .inspan.lock
└── .inspan/
    ├── config.json
    ├── model/{nodes,edges,views,artifacts}/
    ├── changes/
    ├── transactions/
    ├── validations/
    ├── inputs/
    │   ├── inbox/
    │   ├── 00-foundation/
    │   ├── 01-domain/
    │   ├── 02-product/
    │   ├── 03-design/
    │   ├── 04-architecture/
    │   ├── 05-engineering/
    │   └── 06-features/
    └── cache/
```

코어의 `.py` 파일과 스키마는 Python 설치 패키지에 있으며 사용자 `.inspan`에 복사하지 않는다.
휴지통을 처음 쓰면 `trash/nodes/`, 완전 삭제를 실행하면 `erasures/nodes/`와
`erasures/events/`가 생긴다. Node 원문 보관과 소거 감사 기록은 [삭제 계약](node-restructuring.md)을 따른다.
`config.json`의 모델 스키마는 `0.0.1`, 초기 revision은 `1`이다. 기본 승인 모드는 `balanced`이며,
`--mode strict` 또는 `--mode autonomous`를 명시할 수 있다. 레이어별 시작 정책은 `--preset`으로 고른다([시작 프리셋](#시작-프리셋)).
새 초기화에만 적용되며 기존 프로젝트 설정은 바꾸지 않는다. Balanced는 초안 생성·내용을 잃지 않는 초안 수정·제안 관계 추가 중
남은 영향 검토가 없는 작업을 자동 적용한다. 초안이 아닌 설계에 영향, 확정 관계 생성,
삭제·내용 손실, 후속 영향 검토가 있으면 승인한다. 세 모드 모두 위험 작업
(`destructive_change`, `external_deploy`, `schema_migration`)의 별도 명시 승인 요구를 유지한다.
`ai.adapter: auto`는 설정 값일 뿐이며 AI를 실행하거나 자동 선택하는 기능을 의미하지 않는다.
`--key-scheme sequential|hashed`는 config `keyScheme`(새 Node key 발급 방식)을 쓴다. 주지 않으면 필드가 없고 `sequential`이다
([병합 가드](#병합-가드와-key-발급-방식)).
`--adapter codex|claude|cursor|gemini|copilot|both`는 초기화 뒤 선택한 AI의 관리 블록을 연결한다.
생략하면 지침 파일을 쓰지 않는다. `codex`는 `AGENTS.md`, `claude`는 `CLAUDE.md`를 사용한다.
`both`는 Codex를 먼저 설치하고 Claude를 연결해, `AGENTS.md`의 공통 블록을 `CLAUDE.md`에서 `@AGENTS.md`로 가져온다.
두 경로가 같은 파일을 가리키는 지원되는 심볼릭 링크 배치는 공통 블록을 그대로 공유한다.
`CLAUDE.md → AGENTS.md` 공유 파일에 기존 Claude 관리 블록이 있으면 `both`는 중복을 피하려고 Codex 쓰기 전에 `INIT_ADAPTER_FAILED`로 거부한다. 저장소는 보존하고 `initialized.adapters: []`이며 지침 파일·hook은 바꾸지 않는다. 공유 블록을 단일 Codex 블록으로 정리한 뒤 오류의 복구 명령으로 연결한다.
다른 도구의 위치와 기존 지침 보존·충돌 규칙은 [AI Adapter 계약](ai-adapters.md#설치와-사용)을 따른다.
기존 Claude 블록이 알려진 현재 본문이고 import 형태만 맞지 않으면 `both`가 `upgrade_adapter`로 import 형태를 맞춘다.
사용자가 고친 알 수 없는 블록은 덮어쓰지 않는다. 성공 결과의 `adapters` 목록에는 선택한 순서대로 각 연결 결과가 들어간다.
`next`는 선택한 호스트를 앱 루트에서 시작하거나 다시 로드하라는 안내를 담고, managed 프로젝트의 연결·게이트 안내도 유지한다.

```bash
inspan init my-project --name "My Project" --adapter codex
# 사용하는 도구에 맞춰 위 명령의 선택값을 바꾼다.
inspan init my-project --name "My Project" --adapter claude
inspan init my-project --name "My Project" --adapter both
```

위 세 명령은 서로 다른 선택 예시이며 같은 프로젝트에서 순서대로 실행하지 않는다.
기존 `.inspan`이 있는 앱에는 `init`을 반복하지 않고 `inspan adapter install <이름>`으로 연결한다.
초기화 성공 뒤 연결이 실패하면 `INIT_ADAPTER_FAILED`(2)로 끝난다. 오류의 `initialized`는 초기화 결과와 완료된 `adapters`,
`failedAdapter`는 실패한 도구, `cause`는 원래 오류를 담는다. `nextArgv`와 `next`는 실패한 단계부터 남은 연결 명령(`adapter install`, import 정리가 실패했으면 `adapter upgrade`)이다.
이 단계들은 하나의 트랜잭션이 아니다. 만든 저장소·프리셋 부수 파일·이미 연결한 블록을 되돌리지 않으며,
파일 충돌이나 쓰기 실패를 해결한 뒤 안내된 adapter 복구 명령을 사용한다. 실패한 파일의 상태도 `adapter status`로 확인한다.

init은 hook을 설치하지 않는다.
`--adapter` 없이 managed 프로젝트로 시작하는 init(`--preset greenfield|lite`)은 출력에 `next`(문장 목록)도 넣는다: 편집 hook까지 설치하는
`inspan adapter install claude --hook --project <앱>` 권장, 설계 변경마다 도는 [연결 흐름](code-linking.md#managed-프로젝트의-연결-흐름),
인계 전의 루프 게이트 `inspan open-items --fail-on code,implementation,coverage,tests,edits,lag,docs`(`--fail-on loop`)와 CI의 머지 게이트
`inspan open-items --fail-on merge --no-ledger`([루프 게이트와 머지 게이트](open-items.md#루프-게이트와-머지-게이트). `inspan guard ci`는 앱이 Git 작업 트리 안에 있을 때만 안내한다.
`code`가 드는 이유와 실행 시점은 [연결 흐름](code-linking.md#managed-프로젝트의-연결-흐름)),
첫 확인 전에 `.gitignore`에 자기 항목(`node_modules`, 빌드 산출물, 가상 환경)을 넣으라는 안내(init은 실행 파일 줄만 넣고, 첫 커밋 전에는 Git이 무시하지 않는 파일 전부가 바뀐 파일이다). 이 `next`는 안내이며 hook을 설치하지 않는다. `--adapter`가 없는 다른 init에는 `next`가 없다.


`validation.contentSchemas`에는 [타입 카탈로그](../schemas/type-catalog.json)의 모든 (layer, type)을 내장 content 규칙에
연결해 쓴다(L1 `domain_rule`은 `core.state-machine`, `business_rule`·`calculation`은 `core.business-rule`, `permission`은
`core.permission-matrix`, `policy`는 `core.policy`, L2·L6 타입은 `core.acceptance-criteria`, 나머지는 `core.description`).
모드·프리셋과 상관없이 같고, 기존 프로젝트의 연결은 바꾸지 않는다([새 프로젝트의 연결](content-schemas.md#새-프로젝트의-연결)).

Git을 초기화하지 않는다. 사용자가 설계·이력·검증·복구 저널을 보관하고, 실행 파일은 Git 추적에서 제외한다.
표준 제외 항목은 `.inspan.lock`(Windows에서는 Core가 잠근 파일을 Git이 읽지 못할 수 있다), `.inspan/cache/`,
`.inspan-*.tmp`(`atomic_write` 임시 파일), `.inspan-init-*/`(강제 종료된 init staging) 네 줄이다. `.inspan/cache/`는 브랜치마다 내용이 달라 커밋하면
병합마다 충돌한다([브랜치와 병합](git-integration.md#브랜치와-병합)).
프리셋 init(`--preset greenfield|lite`)은 앱의 `.gitignore`에 이 줄을 추가하고, 프리셋 없는 init은 파일을 쓰지 않고 출력 `gitignore`에 빠진 줄을 알린다.
잠금 파일을 삭제하거나 미완료 트랜잭션 저널을 지워서는 안 된다.

init 출력의 `gitignore`는 `{path, status, entries, …}`다. `entries`는 위 네 줄이다.

| `status` | 뜻 |
| --- | --- |
| `hint` | 프리셋 없는 init. 파일을 쓰지 않았고 `missing`(빠진 줄)과 추가 안내 `message`를 준다 |
| `present` | 프리셋 없는 init이고 빠진 줄이 없다(`missing: []`) |
| `created` | 프리셋. `.gitignore`가 없어 새로 만들었다(`added`) |
| `updated` | 프리셋. 기존 파일 끝에 빠진 줄만 `added`로 추가했다 |
| `unchanged` | 프리셋. 빠진 줄이 없어 쓰지 않았다(`added: []`) |
| `skipped` | 프리셋. `.gitignore`가 링크·폴더 등 일반 파일이 아니라 건드리지 않았다(`message`) |
| `failed` | 프리셋. 읽기·쓰기 실패(`message`). 모델은 이미 게시됐으므로 init은 성공(종료 코드 0)으로 끝난다 |

줄 비교는 각 줄의 끝 공백·CR을 무시한 정확한 일치다(`/.inspan.lock`처럼 다르게 쓴 줄은 같은 줄로 보지 않는다). 파일
첫머리의 UTF-8 BOM은 Git처럼 무시한다. `!.inspan.lock`처럼 항목을 다시 포함하는 줄이 있으면 사용자의 선택으로 보고 그 항목은
추가하지 않으며(`missing`에도 넣지 않는다) `message`가 알린다.
추가는 파일을 바꿔 쓰지 않고 끝에 덧붙인다. 마지막 줄바꿈이 없으면 먼저 넣고, 파일이 CRLF를 쓰면 CRLF로 쓰며,
`# inspan runtime files` 주석 줄이 없으면 그 줄을 먼저 넣는다. 다시 실행해도 같은 줄을 두 번 쓰지 않는다.
`.gitignore`는 모델 게시 뒤에 다룬다. 기존 `.inspan`이 있는 등 init이 거부되면 쓰지 않는다.

### 시작 프리셋

`--preset greenfield|lite|loop`는 새 앱의 시작 승인 정책을 채우고 [managed 프로젝트](#관리-범위implementationmanaged)로 시작한다.
`--mode`와 함께 쓰면 인수 오류(종료 코드 2)로 거부한다. `--preset`이 없으면 `layerModes`는 빈 객체이고 `implementation`과
출력의 `preset`·`next` 필드가 없다.

```bash
inspan init my-project --name "My Project" --preset greenfield
inspan init my-project --name "My Project" --preset lite
inspan init my-project --name "My Project" --preset loop
```

loop는 greenfield 값에 `approval.deferReview: {maxOpen: 25}`를 더한 무인 AI 루프용 프리셋이다
([사후 검토](operation-approval.md#사후-검토-loop-모드)). 나머지 값은 greenfield와 같다. 사람이 고르는 설정이라 터미널이 아니면
(AI 호스트의 셸, 파이프) `NON_INTERACTIVE_APPROVAL`(2)로 거부하고 아무것도 만들지 않는다. 오류 문구는 사람이 자기 터미널에서 실행할 `inspan init` 줄을 보인다.
loop init은 앱이 Git 작업 트리 안에 있으면 `inspan guard ci`의 워크플로(머지 게이트 단계 포함)를 작업 트리 루트의
`.github/workflows/inspan-validate.yml`에 쓴다. 그 파일이 이미 있으면 덮어쓰지 않는다(`O_EXCL`). 출력의 `ci`는
`{status: written|exists|no_git, path}`이다(`no_git`은 `path: null`과 Git 오류 코드 `reason`). `written`이면 `next` 끝에 설치 줄을 고치고 커밋하라는 줄이 붙는다.
이 쓰기는 CLI(`cli/setup.write_ci_workflow`)가 한다. 다른 프리셋과 프리셋 없는 init은 워크플로를 쓰지 않는다.

| 설정 | greenfield 값 | lite 값 |
| --- | --- | --- |
| `approval.defaultMode` | `balanced` | `balanced` |
| `approval.layerModes` | `L0: strict`, `L1`·`L2: balanced`, `L3`–`L6: autonomous` | `L0: strict`, `L1`–`L6: balanced` |
| `approval.requiresExplicitApprovalFor` | init 기본값 그대로(`destructive_change`, `external_deploy`, `schema_migration`) | 같음 |
| `implementation.findings` | 넣지 않음(`error`) | `warn` |
| `implementation.managed` | `{roots: ["."]}`(앱 전체. `lifecycles`는 기본값) | 같음 |
| `.gitignore` | 표준 제외 항목 추가 | 같음 |

작업별 추가 승인 목록(`requiresExplicitApprovalForOperations`)은 넣지 않는다. 프리셋 이름은 config에 저장하지 않고
init 출력의 `preset` 필드에만 나온다. 이후에는 일반 `layerModes`·`implementation` 값이다.

lite는 [가벼운 작업 흐름](lite-workflow.md)용이다. L0 밖의 초안 생성·초안 수정·제안 관계는 승인 없이 적용되고,
확정 관계·초안이 아닌 설계에 닿는 영향·삭제는 Balanced 기준으로, L0은 Strict로 승인한다.
`implementation.findings: warn`이면 `implementation-check`의 발견이 모두 경고라 검사가 `incomplete`로 끝나지 않는다
([`implementation-check`](code-linking.md#implementation-check)). 아래 설명은 greenfield 기준이다.

이 정책에서 변경이 닿는 Node(관계 양 끝, View·Artifact가 가리키는 Node, 영향 후보 포함)가 모두 L3–L6에 있으면
Autonomous를 따르며 **Balanced 검토 사유는 하나도 적용되지 않는다**. 확정 Edge 생성과 lifecycle 전이뿐 아니라
review·approved Node 수정(`non_draft_node`), 검토로 남는 영향 후보(`impact_review`), 기존 Edge 수정, 제안 Edge나
`related_to` Edge 삭제, View·Artifact 변경(삭제와 확정 연결 포함)도 승인 없이 적용된다. 예를 들어 approved L4 Node의
값을 고쳐 그에 의존하는 approved L6 Node가 영향 후보(`review`)로 남아도 승인이 붙지 않는다. 이 범위에서 승인이
필요한 것은 **명시 위험**(내용 손실, Node 삭제, `related_to`가 아닌 확정 Edge의 삭제·확정 해제, Edge endpoint·유형
변경 등 [`destructive_change`](apply-engine.md#승인-평가)와 `external_deploy`·`schema_migration`)과 repair뿐이며,
repair는 모드와 상관없이 항상 승인이다. L1·L2가 닿으면 Balanced 기준을 따른다. 초안 추가는 자동이지만 예를 들어
새 L6 Node에서 L1 Node로 가는 확정 Edge는 `confirmed_relationship`으로 승인한다. L0이 닿으면 제안(suggested)
Edge라도 Strict다. 닿는 Node가 없는 변경(예: 바인딩이 없는 Artifact의 수정·삭제)은 기본 모드 Balanced를 따른다.

**이 프리셋으로 만든 프로젝트에서 나중에 Config를 바꾸는 변경은 모두 명시 승인이 필요하다.** Config 변경은
L0–L6 전체로 평가하므로 L0의 Strict가 적용되고, 레이어 모드를 낮추는 것은 `destructive_change`다. 기본 init 뒤에
같은 `layerModes`를 넣어도 승인을 한 번 받아야 한다. 처음부터 이 정책을 쓸 계획이라면 init에서 프리셋을 골라
그 승인 한 번을 건너뛸 수 있다.

### 관리 범위(`implementation.managed`)

`implementation.managed`는 "처음부터 inspan으로 관리하는 프로젝트"라는 표시다. `update_config` Proposal로 켜고 끈다.

| 키 | 값 | 기본값 |
| --- | --- | --- |
| `managed.roots`(필수) | 관리 범위인 앱 기준 폴더 glob 목록(`implementation.ignore`와 같은 fnmatch). `"."`는 앱 전체 | 없음 |
| `managed.lifecycles` | 코드가 있어야 하는 Node의 lifecycle(`draft`·`review`·`approved` 중). `deprecated`는 늘 제외. `coverage`의 Node 범위만 좁히고, ChangeSet의 `implementation-check`는 그 ChangeSet이 바꾼 Node를 lifecycle과 상관없이 확인한다 | 셋 모두 |

키가 있으면 `roots` 안의 코드 파일은 모두 등록되고 binding이 있어야 하며, Node의 코드(`implements`·`follows`)·테스트 연결은 confirmed만 센다
(`open-items`의 [`coverage`](open-items.md#코드-연결-범위coverage) 범주와 `implementation-check`). 키가 없으면 파일 단위로만 본다.
두 프리셋이 `roots: ["."]`로 켠다. 프리셋 없이 만든 프로젝트와 이미 만든 greenfield·lite 프로젝트는 자동으로 바뀌지 않는다:
`update_config` Proposal로 켠 뒤 `inspan open-items --fail-on coverage`가 내는 미등록 파일을 `next`의 초안 명령으로 한꺼번에 등록하고,
등록된 파일은 `update_artifact` Proposal로 Node에 잇는다.
scan으로 붙인 기존 프로젝트는 켜지 않는다(`roots`를 좁혀도 Node 쪽 판정은 프로젝트 전체를 본다).

### 초기화 실패와 동시 실행

Core와 같은 인접 OS 잠금을 획득하고, 별도 임시 디렉터리에서 빈 모델을 생성·검증한 뒤
전체 디렉터리를 게시한다. 파일·빈 디렉터리·심볼릭 링크를 포함하여 기존 `.inspan`은
거부한다. 재초기화/강제 덮어쓰기 옵션은 제공하지 않는다.

게시 전 일반 오류는 임시 작업만 정리한다. 프로세스 강제 종료 시 `.inspan-init-*`
임시 폴더가 남을 수 있지만 공식 모델은 아직 생성되지 않으며 `init`을 다시 실행할 수 있다.
이전 임시 폴더는 자동 삭제하지 않는다. 게시 후 디렉터리 fsync 오류가 발생하면 오류가
반환돼도 완성된 모델이 존재할 수 있다. 이 경우 `validate --project …`로 상태를 확인한다.

이 보장은 같은 잠금을 사용하는 Core 작업 및 로컬 파일시스템 기준이다. 외부 프로그램이
초기화 대상 경로를 동시에 쓰는 경쟁이나 실제 전원 장애의 모든 경우를 보장하지 않는다.
Windows의 디렉터리 fsync 제약을 포함한 적용·복구 범위는 [Apply 문서](apply-engine.md)를 따른다.

## 프로젝트 선택

`--project`는 앱 루트 또는 `.inspan`을 받는다. 명령 앞/뒤 모두 사용할 수 있다.
명시한 경로가 틀려도 다른 상위 프로젝트로 대체하지 않는다. 경로가 없으면 `INVALID_INPUT`, 폴더에 `.inspan`이 없으면
`STORE_ERROR`이고, 두 문구 모두 `--project`에 줄 폴더와 `inspan init` 줄을 안내한다. `config.json`이 없는 `.inspan`도 `STORE_ERROR`이며,
그 `.inspan`이 비어 있으면(파일 없음) `inspan init <앱 폴더>`로 초기화할 수 있다고 안내한다. 앞/뒤에 모두 지정했는데
같은 `.inspan`을 가리키지 않으면 `INVALID_INPUT`(`--project specified twice`)으로 거부한다.
비교는 경로를 정규화(`resolve`)한 뒤 하므로 `app`과 `app/x/..`, 심볼릭 링크 경유 경로는 같은
프로젝트다. 나중 값이 조용히 이기지 않는다.

옵션을 생략하면 현재 디렉터리부터 상위로 올라가 가장 가까운 `.inspan`을 찾는다.
가까운 모델이 손상됐거나 미완성이라고 해서 더 먼 프로젝트를 선택하지 않는다.
`init`은 상위 탐색을 하지 않으며 위치 인자를 사용한다. 대상 디렉터리가 없고 그 상위 폴더가 있으면 `mkdir`처럼 그 폴더 하나만 만들고
결과에 `createdDirectory: true`를 넣는다(init이 그 뒤 실패하면 빈 채로 남은 그 폴더를 지운다). 상위 폴더도 없으면 `INVALID_INPUT`이다.
init은 앱을 만들지 않는다. 파일이 하나도 없는 `.inspan`(빈 하위 폴더만 있는 경우 포함)은
지우고 초기화한다. 파일이 있는 `.inspan`은 덮어쓰지 않고 `STORE_ERROR`로 거부한다.

상위 탐색으로 찾은 `.inspan`이 현재 폴더의 Git worktree 밖에 있으면(앱 안에 만든 worktree에 `.inspan`이 없어 부모 앱의 것을
찾은 경우. 설계가 그 브랜치에 커밋되지 않았을 때다) 쓰기 명령은 stderr에 한 줄을 내고 계속 실행한다:
`{"warning": {"code": "PROJECT_OUTSIDE_WORKTREE", "message": …}}`. 그 명령은 찾은 모델과 그 앱 폴더의 파일을 다루고
worktree의 파일은 보지 못한다. 쓰기 명령은 저장소에 쓰는 명령(`apply`·`change`·`recover`·`finish`·`fix`·`* record`·`gui`·`adapter`), `approve`,
출력 파일 옵션(`--out`·`--suggest-out`·`--draft-out` 등)을 준 명령이다. `--project`를 주었거나, 앱 폴더에서 실행했거나, Git이
없거나, worktree가 자기 `.inspan`을 가지면 경고가 없다. 읽기 명령과 stdout JSON은 그대로다([worktree](git-integration.md#worktree에서-일할-때)).

| 전역 옵션 | 의미 |
| --- | --- |
| `--wait SECONDS` | 다른 Core 작업이 gate를 쥐고 있으면 이 시간까지 재시도한 뒤 `STORE_BUSY`로 끝낸다. 기본값은 저장소를 읽기만 하는 명령(`get`·`edges`·`validate-proposal`·`compile`·`prepare` 등)이 10초라 병렬 apply 중에도 바로 실패하지 않고, 저장소에 쓰는 `apply`·`change`·`recover`·`finish`·`fix`·`init`·`* record`·`change-review accept`·`config loop-mode on|off`와 `gui`·`adapter`는 0(즉시 실패)이다. 모든 명령에 적용하며 `--project`처럼 명령 앞/뒤 모두 사용할 수 있다 |

## 조회와 검증

### AI 지침 조회와 연결

```bash
# 모델 없이도 공통 규칙 + 해당 역할의 전체 지침을 JSON으로 조회한다.
inspan agent show interview
inspan agent show modeling
inspan agent show change-planning
inspan agent show implementation
inspan agent show scanner
# JSON 래핑 없이 공통 규칙 + 역할 Markdown 원문을 그대로 출력한다.
inspan agent show modeling --format markdown
# 기본 적재량: agents/common.brief.md + agents/<role>.brief.md(매 턴 규칙과 구역 색인). 없으면 AGENT_BRIEF_MISSING.
inspan agent show modeling --brief
# 같은 세션에서 역할을 바꿀 때: 이미 읽은 공통 brief를 빼고 역할 brief만. --brief 없이 쓰거나 common이면 INVALID_INPUT.
inspan agent show implementation --brief --no-common
# 공통 규칙과 역할의 구역 id·제목·파일·바이트 수 목록.
inspan agent show modeling --toc
# 막혔을 때 필요한 구역만 출력한다(쉼표로 여럿, 반복 가능). 없는 id는 AGENT_SECTION_UNKNOWN.
inspan agent show modeling --section edges,repair

# 이번 작업의 프로젝트 지침으로 지정한 View에서 현재 Node 본문을 읽는다.
inspan agent context v_REPLACE_WITH_SELECTED_ID --project /path/to/my-project --max-chars 5000

# 초기화된 앱의 AGENTS.md에 짧은 Codex 연결 규칙을 추가한다.
inspan adapter install codex --project /path/to/my-project
inspan adapter status codex --project /path/to/my-project
# 본문이 이 버전과 같은 블록만 이 버전의 블록으로 바꾼다. 고친 블록은 diff를 출력하고 2로 끝난다.
inspan adapter upgrade codex --project /path/to/my-project
# 관리 블록(claude는 install이 더한 hook 그룹도)만 지운다. 사용자 내용은 남고 다시 실행해도 같다.
inspan adapter remove codex --project /path/to/my-project

# Claude Code hook(선택): CLAUDE.md 블록과 함께 .claude/settings.json에 PostToolUse·SessionStart·UserPromptSubmit·PreToolUse hook과
# permissions.deny 규칙(.inspan의 model/·changes/·transactions/·config.json과 *.approval.json의 Edit)을 합친다.
inspan adapter install claude --hook --project /path/to/my-project
inspan adapter status claude --hook --project /path/to/my-project
# hook이 실행하는 명령. stdin의 hook JSON을 읽고 편집된 파일 하나, Bash면 그 명령이 바꾼 파일을 5개까지 확인한다.
# 설치된 항목은 `inspan hook claude-post-edit 2>/dev/null || true`다(inspan이나 `hook` 명령이 없으면 조용히 넘어감).
inspan hook claude-post-edit
# 세션 시작 안내(모델이 하네스, `context --task`)와 프롬프트가 다루는 Node(같은 선택, 작은 예산). 둘 다 stdin의 hook JSON(`cwd`, `prompt`)을 읽는다.
inspan hook claude-session-start
inspan hook claude-prompt
# PreToolUse 가드. host AI가 기록할 수 없는 승인과 .inspan/ 쓰기를 실행 전에 거부하거나 사람의 권한 확인으로 넘긴다.
inspan hook claude-pre-tool
```

`agent show common`은 공통 규칙만 반환한다. `agent show`는 설치 리소스를 읽는 명령이므로
`--project`를 받지 않고 어떤 파일도 쓰지 않는다. 역할 선택이 AI를 실행하거나 모델을 수정하지 않는다.
옵션 없는 기본 출력은 JSON이다. `--format markdown`은 `instructions[].content`를 빈 줄로 이어
UTF-8 텍스트로 출력한다. `--brief`·`--toc`·`--section`은 서로 배타적이며(둘 이상이면 사용법 오류 64) 기본 형식이 markdown이다.

- `--brief`: host AI가 매 턴 읽는 기본 적재량이다. `common.brief.md`(common은 이것만) 뒤에 `<role>.brief.md`를 잇고,
  끝에 `--toc`·`--section`·전체 지침 명령을 붙인다. 역할마다 10 KiB 이내다. JSON은 `brief: true`·`fullInstructions`·`tableOfContents`를 더한다.
  어느 brief 파일이든 없으면 `AGENT_BRIEF_MISSING`(메시지에 전체 지침 명령)이다.
- `--toc`: `{role, sections: [{id, title, source, bytes}], sectionCommand, briefCommand}`. 공통 규칙 구역 다음에 역할 구역이 파일 순서로 온다.
  markdown은 같은 내용의 표다.
- `--section <id>[,<id>...]`: 요청 순서대로(중복 제거) 구역 원문만 출력한다. JSON은 `{role, sections: [{id, title, source, path, bytes, content}]}`.
  그 역할이 읽을 수 없는 id(다른 역할 구역 포함)가 하나라도 있으면 아무것도 출력하지 않고 `AGENT_SECTION_UNKNOWN`
  (`unknownIds`, `validIds`)으로 끝난다. 없는 id를 단어로 다루는 구역이 있으면 많이 다루는 순으로 3개까지 `mentionedIn{id: [구역]}`과
  메시지(`rollback is covered in: …`)에 적는다. 빈 목록은 `INVALID_INPUT`이다.

구역 id는 `agents/<name>.md`의 `<!-- section: <id> -->` 줄이 정한다. 제목을 고쳐도 id는 그대로이며 모든 파일에서 유일하다.
`adapter install`은 기존 규칙을 보존하고 같은 연결은 다시 기록하지 않는다.
블록 시작 줄은 쓴 버전을 담는다(`<!-- inspan:codex:start <package-version> -->`). `status`는 블록이 있으면 `block: {version, hash, known}`을 더한다.
`hash`는 두 표시 줄 사이 줄들(LF, claude의 `@AGENTS.md` 가져오기 제외)의 sha256이고, `known`은 버전 표시가 있고 본문 해시가 이 버전의
번들 블록이거나 인식하는 이전 빌드 본문(`EARLIER_BODY_HASHES`)이라는 뜻이다(표시된 버전 번호는 따지지 않는다). 이전 빌드 본문은
`status`가 `conflict`이고 `reason`이 `adapter upgrade`를 든다.
`adapter upgrade`는 `known` 블록만 이 버전의 블록으로 바꾸고 결과에 `previous: {version, hash}`와 `changed`를 더한다. 이미 현재 블록이면 쓰지 않는다.
claude 블록은 `AGENTS.md`에 Inspan 블록이 있으면 `@AGENTS.md` 한 줄뿐이고(`block.form`), 이 버전 본문에서 import 줄만 다르면 `status`는
`installed`(종료 코드 0)에 `block.importOutdated: true`와 고치는 `upgrade` 경고다. `conflict`면 `reason`과 install 오류가 까닭을 말한다([AI 연결](ai-adapters.md)).
본문이 이 버전 본문과 다르거나 버전 표시가 없으면 설치된 블록에서 이 버전 블록으로 가는 unified diff를 stdout에 쓰고 `ADAPTER_BLOCK_MODIFIED`
(`path`, `version`, `hash`)와 종료 코드 2로 끝나며 아무것도 쓰지 않는다. diff를 보고 블록을 직접 고치거나, 블록을 지운 뒤 `adapter install`을 다시 실행한다. 블록이 없으면 `ADAPTER_NOT_INSTALLED`, 표시 줄이 중복·짝 없음·역순이면
`ADAPTER_BLOCK_MALFORMED`다. `adapter remove`는 같은 확인을 거친 뒤 블록과 install이 더한 구분 줄만 지우고, 그 결과 빈 파일
(Cursor 규칙 파일은 항상)은 지운다. claude는 `.claude/settings.json`에서 관리 hook 그룹을 지우고(사용자가 그 그룹에 더한 handler는 남김)
비게 된 관리 이벤트 목록·`hooks`와 빈 settings 파일도 지운다. hook 항목을 고쳤으면 `ADAPTER_HOOK_CONFLICT`로 어느 파일도 쓰지 않는다.
settings를 다시 쓸 수 없으면(잘못된 JSON·중복 키·`NaN`·링크·객체가 아닌 `hooks` 등) 원문에 관리 hook 이름(`claude-post-edit` 등)이 있을 때만 같은 오류이고, 없으면 settings는 두고
(`hook`: `conflict`·`reason`·`changed: false`와 경고) 블록만 지운다.
폴더는 남기며, 지울 것이 없으면 `changed: false`로 0이다. `upgrade`·`remove`는 `--hook`을 받지 않는다.
`status`는 `installed`일 때 0, `missing`/`conflict`/`shadowed`일 때 JSON과 종료 코드 2를 반환한다.
수정된 연결 블록·비어 있지 않은 `AGENTS.override.md`는 자동 덮어쓰기하지 않는다. 지침 파일이 링크면(예: `CLAUDE.md -> AGENTS.md`) 대상 파일에 쓰고, `CLAUDE.md`가 Codex 블록이 있는 `AGENTS.md`를 가리키면 claude는 이미 설치된 것으로 본다.
상태 확인은 현재 AI 세션이 지침을 읽었는지 판정하는 기능이 아니다.
`--hook`은 `claude`에만 있다. `install --hook`은 합친 settings를 먼저 만들고 충돌을 확인한 뒤 두 파일을 설치하고 결과에 `hook`을 더한다.
`status claude`는 항상 `hook`(missing/partial/installed/conflict, 이벤트별 항목 `hooks[]`, 관리 권한 규칙 `permissions.deny`)을 보이고, `--hook`을 주면 둘 다 `installed`일 때만 0이다.
`partial`은 관리 이벤트 일부만 있거나(편집 hook만 있거나 `PreToolUse`가 없는 이전 설치), 관리 그룹이 이전 빌드의 matcher를 가졌거나(`outdated`: 그 이벤트 목록, Bash가 없는
`PostToolUse` matcher), hook은 모두 있고 관리 권한 규칙이 빠진 설치다. `install --hook`이 빠진 그룹과 규칙을 더하고 이전 matcher를 바꾼다. 이전 빌드 설치는 `CLAUDE.md` 블록도 이전 빌드 것이어서
`install --hook`이 그 블록에서 멈추고 아무것도 쓰지 않는다: `reason`과 오류가 적는 대로 `adapter upgrade claude` 다음 `install claude --hook`을 실행한다.
`hook claude-post-edit`·`claude-session-start`·`claude-prompt`·`claude-pre-tool`은 파일을 쓰지 않으며 어떤 경우에도 종료 코드 0이다. 알릴 것이 없으면 아무것도 출력하지 않는다.
`claude-pre-tool`만 Claude Code에 `permissionDecision`(`deny`·`ask`)을 돌려준다([승인·저장소 가드](ai-adapters.md#승인저장소-가드)).
자세한 규칙은 [AI Adapter 문서](ai-adapters.md#claude-code-hook)를 본다.

`agent context`는 선택한 View와 Node의 원문·revision/hash·상태를 읽으며 공통 역할 지침을
복제하지 않는다. View 순서·중복 참조를 보존하고 본문은 한 번씩만 싣는다. deprecated 본문은
제외하며, 길이 제한으로 빠진 본문은 `omittedContentIds`로 알린다. 필요한 본문은 `get`이나
더 큰 예산으로 조회한다. `--max-chars`는 들여쓰기 전 JSON 문자 수다. 필수 참조/버전조차
들어가지 않거나 View·참조·모델 구조에 오류가 있으면 코드 2로 거부한다. 성공은 조회의 완료다.
명시된 프로젝트 또는 상위 폴더 탐색을 사용하며 `agent show`의 프로젝트 없는 동작은 유지한다.
[프로젝트별 지침의 범위와 API](project-modeling-guidance.md)를 따른다.

### 모델 조회

```bash
inspan config
inspan config --summary
inspan config --effective
inspan content-schemas
inspan content-schemas --node n_REPLACE_WITH_ACTUAL_ID
inspan content-schemas --type business_rule   # 새 Node 하나의 type(--layer로 좁힘)에 연결된 규칙만
inspan content-schemas --builtin --type permission   # 프로젝트 없이 내장 규칙과 새 프로젝트의 기본 연결
inspan quality
inspan quality --node n_REPLACE_WITH_ACTUAL_ID
inspan list --layer L1                    # Node마다 id·key·layer·type·lifecycle·revision·title·summary(기본)
inspan list --details --limit 20 --offset 0   # 전체 문서(content 포함)
inspan list --lifecycle approved --type domain_rule
inspan get n_REPLACE_WITH_ACTUAL_ID
inspan get RULE-001 SCR-002 --path /content/parameters   # 고칠 값만: --brief 필드와 values{포인터: 값}
inspan get RULE-001 --path /content/parameters --as-update   # update_node 연산 뼈대(nodeId·expectedRevision·지금 값)
inspan edge e_REPLACE_WITH_ACTUAL_ID
inspan types --layer L1
inspan types --content        # 새 Node 작성에 필요한 것을 한 번에: 연결된 content 규칙마다 한 줄 모양, Edge type, x-conflicts 항목, type별 한 줄
inspan types --content business_rule   # 그 type의 줄과 규칙 모양만
inspan schema proposal
inspan schema proposal --def createNode   # 연산 하나의 모양과 그 연산이 참조하는 $defs만
inspan schema proposal --example          # 스키마에 맞는 Proposal 예시(create_node·link_nodes·update_node; 기존 Node ID는 바꿔 쓴다; notes: 바뀌는 필드만, 짧은 reason)
inspan search "상태 전이" --limit 10
inspan search "상태 전이" --summary       # 후보 고르기: 본문 없이 score·matched
inspan edges n_REPLACE_WITH_ACTUAL_ID --direction incoming --status confirmed   # --node와 같다
inspan views --node n_REPLACE_WITH_ACTUAL_ID
inspan view v_REPLACE_WITH_ACTUAL_ID
inspan artifacts --node n_REPLACE_WITH_ACTUAL_ID
inspan artifacts --path src/app.js
inspan artifacts --path ./src/ --unbound
inspan artifacts --path src/app.js --details   # binding 근거·condition 사유까지 전체 문서
inspan artifacts --path 'src/**/*.py'
inspan artifact a_REPLACE_WITH_ACTUAL_ID
inspan code-targets n_REPLACE_WITH_ACTUAL_ID --changed-path /content/endpoints/0
inspan code-targets FEAT-012 --path 'backend/**'
inspan rules --path frontend/src/features/brands/pages/BrandListPage.tsx
inspan rules ENG-032   # 규칙 하나의 범위 안 등록 파일과 판단 비율; 인자 없이는 범위를 둔 규칙 전체
inspan rules --check   # 규칙의 content.checks를 범위 안 등록 파일에 돌린 위반 후보
inspan rules --check --changed --base main   # 바뀐 파일만, 기준 이후 새로 생긴 hit 표시
inspan rules --check ENG-016 --suggest-out design/rule-checks.proposal.json   # hit를 suggested deviates 초안으로
inspan drift --since main --fail-on warning --suggest-out drift.proposal.json
inspan drift --details   # unobserved 파일과 파일별 단위 결과·초안 전체를 나열
inspan test-run record run.json
inspan test-run show --node n_REPLACE_WITH_ACTUAL_ID
inspan implementation-check chg_REPLACE_WITH_ACTUAL_ID --base main
inspan implementation-check chg_REPLACE_WITH_ACTUAL_ID --format json   # 받기만 한다: 출력은 늘 JSON
inspan implementation-check chg_REPLACE_WITH_ACTUAL_ID --suggest-out design/bind-REPLACE-1.proposal.json   # 등록·연결 Proposal 초안(basis authored). 파일 이름은 change·open-items가 출력한 것
inspan implementation-check chg_REPLACE_WITH_ACTUAL_ID --suggest-out design/bind-REPLACE-1-a.proposal.json --file src/a.py --file tests/test_a.py   # 이 ChangeSet을 위해 쓴 파일만 담은 초안
inspan change design/bind-REPLACE-1.proposal.json --observe --wait 30   # 검토한 초안 제출과 관찰. 다른 세션이 저장소를 쥐고 있으면 30초까지 기다린다
inspan open-items   # 변경 뒤 남은 일(장부 질문·영향 검토·파일 관찰·구현 확인·코드 연결 범위·충돌 기록·제안 Edge)과 다음 명령
inspan open-items --fail-on any --base main --format json
inspan open-items --owner ai --fail-on any --format json   # AI 몫만. 반복 작업의 종료 조건(digest가 그대로면 진척 없음)
inspan open-items --owner ai --fail-on any --baseline design/open-items-start.json --format json   # 시작 때의 빚은 빼고 새 항목만
inspan open-items --fail-on merge --no-ledger   # CI의 머지 게이트
inspan open-items --category code --details   # 접힌 범주 전부
inspan open-items --summary   # 범주별 수, 게이트 상태, 앞 항목 5개만
inspan references n_REPLACE_WITH_ACTUAL_ID
inspan restructure-context n_REPLACE_WITH_A_ID n_REPLACE_WITH_B_ID --out baseline.json
inspan related n_REPLACE_WITH_ACTUAL_ID --depth 1
inspan context   # 세션 시작 묶음: 승인 상태, 범위를 둔 규칙, type 이름, Node 색인과 제안 Edge, open-items 요약, 적용 안 된 prepared 요청, 상세를 읽는 명령
inspan context --path src/app.js --node FEAT-012   # 티켓의 파일·Node 범위를 더한다
inspan context --task "작업관리자를 팀 단위로 배정한다"   # Core가 티켓에 맞는 Node를 골라 content와 함께 싣는다
inspan context --task-file ticket.md --summary   # 티켓 파일에서 읽는다(- 는 stdin)
inspan context --summary   # 같은 묶음의 짧은 텍스트: 승인 상태, 규칙, Node 색인, 수와 게이트 줄만
inspan context n_REPLACE_WITH_ACTUAL_ID --max-chars 3000
inspan context n_REPLACE_WITH_ACTUAL_ID --details   # 글자 예산 없이 이웃 Node의 content 전부
inspan impact n_REPLACE_WITH_ACTUAL_ID --changed-path /content/states
inspan impact n_REPLACE_WITH_ACTUAL_ID --include-suggested
inspan validate
inspan validate --fail-on warning
```

Node ID는 `list`, View ID는 `views` 출력에서 가져온다. Node ID를 받는 조회(`get`·`context`·`related`·`impact`·`references`·
`code-targets`·`quality --node`·`content-schemas --node`·`edges`/`views`/`artifacts --node`·`log --node`·`test-run show --node`)는
Node key(`FEAT-001`, `keyScheme: hashed`면 `FEAT-3F9A`)도 받는다. key는 살아 있는 Node 사이에서 유일하므로 그 Node의 ID로 바꿔 읽는다.
그 key를 가진 live Node가 없으면 옛 key(`keyAliases`, [rekey](repair.md#중복-key-새-key-발급rekey))로 가진 Node 하나를 읽는다. 여럿이면 바꾸지 않고
"unknown node" 뒤에 그 Node들을 적는다. key를 가진 Node를 읽었는데 그 key가 다른 live Node의 옛 key이기도 하면(rekey 뒤 남긴 Node의 key)
stdout은 그대로 두고 stderr에 경고 한 줄 `{"warning": {"code": "KEY_ALIAS_SHARED", "key", "nodeId", "formerKeyOf", "message"}}`를
출력한다. rekey 전에 그 key로 쓴 참조는 다른 Node를 뜻했을 수 있으니 새 key나 ID로 다시 확인한다. `search`는 검색어가 key와 같은
Node를 제목 일치처럼 앞에 두고, 옛 key와 같으면 그 바로 뒤에 둔다. `get`·`search`·`list`가 보인 Node 중 열린 [충돌 기록](content-schemas.md#충돌-기록-x-conflicts)이 가리키는 Node(기준 Node이거나 `nodeIds`에 있음)가 있으면
stdout은 그대로 두고 stderr에 `{"notice": {"code": "OPEN_CONFLICTS", "nodes": [{nodeId, key, conflicts: [{id, topic, path, anchor, inContent}]}], "message"}}`
한 줄을 낸다(`inContent`는 지금 content가 담은 해석, 120자까지). 그 경로는 결정되지 않았으니 사람에게 묻는다.
`message`는 요청이 그 값을 정리하라고 할 때 `inContent`·모델의 선택·날짜가 근거가 되지 않는다는 것도 적는다.
`context`와 `agent context`는 같은 목록을 `conflicts`에 담고 본문보다 먼저 자리를 준다. 목록째로 `--max-chars`에 들지 않으면 명령을 실패시키지 않고
단계별로 줄이고 그 단계를 `conflictsCut`에 적는다: `inContent` 글을 빼고(`inContent`), 주제도 빼고(`topic`), Node마다 앞의 3개(`id`·`path`·`anchor`)만
두고 나머지 수를 `omittedConflicts`에(`entries`), 끝으로 수만(`count`: `conflicts: []`와 `omittedConflicts`). 전체 목록은 `inspan get`·`open-items --category conflicts`로 읽는다. `code-targets NODE`는 그런 Node면 `openConflicts`
(수)와 `conflicts`를, `rules`의 규칙·Node 행은 `openConflicts`(0보다 클 때)를 낸다.
NODE 없는 `context`는 세션이 티켓을 시작할 때 한 번 읽는 묶음이다(`report/session_start`, 읽기 전용). 한 번의 저장소 읽기로
`config --summary`의 승인 상태(`approval{defaultMode, layerModes, decider, effective, deferReview}`, 루프 모드는 `deferReview`),
`implementation.managed`, 모델 크기(층별 Node 수, Edge 수, 등록 파일 수), 범위(`content.appliesTo`)를 둔 deprecated 아닌 규칙 Node의 key·title,
Node type 이름(층별 카탈로그와 카탈로그 밖에서 쓰거나 연결한 type)과 Edge type 이름, Node 색인(`nodeIndex`: Node마다 한 줄로
`node`(key, 없으면 ID)·`layer`·`type`·`title`(60자)·`lifecycle`·`important`(`x-important` 항목의 `path`)·`importantValues`(같은 순서로 그 `value`의 압축 JSON, 40자). 텍스트는 가장 흔한 lifecycle(`usualLifecycle`)과 다른 것만 적고, 중요 값은 `important PATH=VALUE`로 적으며, 그런 Node가 색인에 있으면 요청이 그 값과 맞서면 값을 지키고 나머지를 한 뒤 Proposal 전에 기록하는 줄 `inspan important keep KEY --path PATH --asked '<request>' --reason '<why>'`(`details.importantKeep`)을 붙인다)와
제안 Edge(`suggestedEdges`: `id`·`type`·`from`·`to`(key)·`reason`(70자) 한 줄씩), 같은 보고의 `open-items --summary`, 아무도 적용하지 않은
prepared 요청 5개(`path`·`state`·`aiDecidable`·`summary`·`next`, 있으면 `importantChanges`·`staleReason`·`personArgv`·`applyArgv`, 나머지는 `pendingMore`),
바꾸지 않고 유지해 사람의 결정을 기다리는 중요 값(`importantKept{unresolved, values, recent, details}`: open-items `important`에서 최신 3개의
`key`·`path`·`choice`·`keptBy`·`keptAt`·`keep`, 텍스트는 있을 때만 `Important values kept, waiting for the person's decision: N` 블록)과 상세를 읽는 명령(`details`)을 낸다.
effective decider가 `ai`이면 첫 호출에 결정을 주는 두 줄(`aiFirstCall{change, finish}`: `change <proposal> --ai-decide ai:<name> --reason …
--evidence …`, `finish <chg> --bind <PATH=KEY> --ai ai:<name> …`, 텍스트 `AI decision mode: give your decision on the first call: …`와
그 `--reason`이 예상한 영향(약해지는 규칙, strict 층)을 적고 `--bind`가 있는 finish의 `--ai`는 연결만 결정한다는 말)을,
사람이 확인하지 않은 AI 결정이 있으면 보고에 옮길 한 줄(`decisionsReport`, 텍스트 `Report (one line, as is): …`)을 더한다.
설계 지연은 같은 보고의 open-items `lag` 범주에서 옮긴다(다시 계산하지 않는다): `designLag{status[, reason], nodes, top, details}`(`top`은 앞 5개 Node의
`{key, terms}`), 지연이 있으면 텍스트와 `--summary`에 `Design lag: N Node(s) state identifiers the code dropped: KEY (TERM, …), … (+k): inspan open-items --category lag` 한 줄(Node마다 용어 5개까지, 나머지는 `… (+k)`).
생성 문서가 있으면 `generatedDocs{documents, paths, open, openCount, details}`(경로와 open-items `docs` 항목은 앞 5개)와 텍스트·`--summary`의
`Generated docs (renderings of the model: read freely; change the Nodes by Proposal, never these files, then inspan render --doc PATH): … (N)` 한 줄을 더한다.
current가 아닌 문서가 있으면 `; not current: PATH (state), …: inspan open-items --category docs`가 붙는다.
색인과 제안 Edge는 텍스트 기준 바이트 예산(`INDEX_BYTES` 1700, `EDGE_BYTES` 700)에 맞춘다. 작은·중간 모델은 전부 들어가고, 큰 모델은
`--path`·`--node` 범위의 Node를 먼저, 그다음 층마다 차례로 하나씩 key 순으로 넣고 남은 수를 층별로(`nodesMore`, 텍스트 `… N more (L1 n, …): inspan list --layer LAYER`),
제안 Edge는 ID 순으로 들어가는 만큼 넣고 남은 수(`suggestedEdgesMore`, `inspan edges --status suggested`)를 적는다. 세션은 이 색인에서 고른 Node를
key로 한 번에 읽고(`get KEY KEY2 …`, Proposal이 가리키는 필드(key·id·revision·layer·type·title·lifecycle)만이면 `--brief`, 고칠 값만이면
`--path /content/FIELD`; `context KEY`) 모델 전체의 `list`/`edges --details`를 읽지 않는다.
텍스트의 Node 색인 머리줄이 그 명령을 적고, `details.values`가 값 읽기 명령(`get KEY --path /content/FIELD`)이다.
텍스트의 마지막 `Details when needed:` 줄은 Proposal 형식(`inspan schema proposal --example`, `details.proposalFormat`)과 새 Node의 필드
(`inspan types --content TYPE`, `details.typeShapes`)를 먼저 적고, 역할 구역·`context KEY`·파일 규칙·파일·범위 명령, 끝으로 `content-schemas --node KEY`를 적는다.
기본 출력은 짧은 텍스트이고 `--format json`은 같은 내용의 JSON(`kind: session_start`)이다. `activity`·`notifications`는 같은 보고서의 작업·AI 활동 집계다. `--summary`는 텍스트를 더 줄인다: 규칙 줄은 규칙이 있을 때만 두고 type 이름 줄을 빼며, 제안 Edge와 유지한 중요 값은 수 한 줄로, open-items 요약은 작업 수·게이트와 AI 활동 알림, 확인하지 못한 상태로 줄이고, 마지막 줄은 `Details: inspan context (without --summary); …`이다(같은 세션의 후속 상태 확인용, `--format json`과 함께 주면 `INVALID_INPUT`). `--path FILE`(여러 번)은 파일마다 등록 여부,
연결된 Node(key·relation·status)와 그 파일을 다스리는 규칙과 판단(`rules --path`와 같은 답)을, `--node KEY`(여러 번)는 Node마다
key·title·layer·type·lifecycle·revision과 연결된 content 규칙(`contentSchema`)의 한 줄 모양(`types --content`와 같은 줄)을 `scope`에 더한다.
등록되지 않은 경로도 받고, 잘못된 경로는 `INVALID_FILE_PATH`, 없는 Node는 `INVALID_INPUT`이다.
`--task TEXT`·`--task-file PATH`(`-`는 stdin, UTF-8)는 티켓 글을 받아 Core가 고른 모델을 `scope.task`에 더한다(`ModelQuery.task_subgraph`).
고르는 법: 글을 단어로 나누고 한국어 단어는 조사·어미를 뗀 줄기를 더한다(`팀으로` → `팀`, 앞 200개). 단어 무게는 그 단어가 든 살아 있는 Node 수(df)로
log(1 + N/df)이고, 절반 넘는 Node에 있거나 아무 데도 없으면 0이다. Node 점수는 제목에 든 단어마다 무게×3, summary·content에 든 단어마다
무게×(본문이 평균보다 길수록 작아지는 배율)이고, 글에 적힌 Node key는 20을 더한다. deprecated는 빼고 상위 8개가 시드다. 시드와 confirmed Edge로
이어진 이웃(related_to 제외)을 연결된 시드가 많은 것, 높은 시드에 붙은 것 순으로 8개까지 더한다(`neighboursMore`는 남은 수).
content는 시드(점수 순), 이웃 순으로 content JSON 합이 6,000자 안일 때 싣고, 못 실은 Node는 `omitted`에 key로 적는다(`get KEY`).
`scope.task`는 `terms`(앞 30개), `seeds`(node·score·matched 앞 6개), `nodes`(node·layer·type·title·revision·lifecycle·basis `seed`|`neighbour`, 이웃은 `via`),
고른 Node 사이의 confirmed Edge(`from`·`type`·`to`, key), 열린 충돌 수(`conflicts`), `content`(key → content), `omitted`다. 글이 적은 앱 안의 기존
파일(경로 모양 토큰, 앞 5개)은 `--path`처럼 `scope.paths`에 더한다. 텍스트는 `Task model (Core chose these Nodes …)` 아래 Node마다 한 줄에 content를
압축 JSON으로 싣고, Edge·충돌·못 실은 Node를 한 줄씩 적는다. 머리줄 바로 뒤에 `If this request changes what one of these Nodes states,
write that change as a Proposal along with the code.`(`WRITE_DESIGN`)를 둔다. `scope.task`의 `lag`(`{key: [terms]}`, 고른 Node의 open-items `lag` 항목)와
`boundCodeChanged`(key 목록: `implements`·`consumes`·`follows`·`deviates` 파일의 최신 관찰에 `file_changed`가 있는 Node, `design_lag.bound_code_changed`. 게이트에는
들지 않는 신호다)가 Node 줄에 ` [lag: TERM, … not in code]`와 ` [bound code changed since last check]`로 붙는다. 맞는 Node가 없으면 그렇다고 한 줄만 적는다. 빈 글, `--task`와 `--task-file`을 함께 주면 `INVALID_INPUT`이다.
`--path`·`--node`·`--task`·`--task-file`·`--format`을 NODE와 함께,
`--depth`·`--max-chars`·`--details`를 NODE 없이 주면 `INVALID_INPUT`이다. NODE를 주면 그 Node의 이웃을 읽는다(JSON). `--details`는 글자 예산을 없애
이웃 Node의 content를 모두 싣는다(`--max-chars`와 함께 주면 `INVALID_INPUT`). `--max-chars`를 주지 않았는데 이웃 Node·Edge·충돌 같은 필수 관계
정보만으로 기본 예산(5,000자)을 넘으면(이웃이 많은 Node) 실패하지 않고 예산을 그 크기로 올려 content 없이 내며 `maxCharsRaised`에 올린 예산을 적는다.
content는 가까운 Node부터 싣는다: NODE 자신, 그다음 한 hop씩(같은 hop 안은 ID 순).
직접 준 `--max-chars`가 작으면 그대로 `INVALID_INPUT`이다.
`edge`는 Edge 하나를 읽는다. `get`은 Node ID·key 말고 Edge(`e_`)·View(`v_`)·Artifact(`a_`) ID도 받아 `edge`·`view`·`artifact`와 같은 문서를 낸다.
ID·key를 여러 개 주면 한 번에 읽어 준 순서의 목록(JSON 배열)을 내고, 하나면 문서 하나다. 하나라도 없으면 그 ID를 말하는 오류로 끝난다.
`--brief`는 문서마다 Proposal이 기록을 가리키는 데 쓰는 필드(`key`·`id`·`revision`·`layer`·`type`·`title`·`lifecycle` 중 있는 것)만 낸다.
`--path POINTER`(여러 번)는 문서마다 그 `--brief` 필드에 `values{POINTER: 값}`을 더해, 패치할 값만 읽는다(기록 루트에서 시작하는 JSON Pointer,
예: `/content/parameters`, `/summary`). 풀리지 않는 포인터는 `missing[POINTER]`에 적고, `/`로 시작하지 않으면 `INVALID_INPUT`이다.
하나면 객체, 여럿이면 목록인 모양은 같다. 예: `inspan get DOM-003 ARC-001 --path /content/formula`.
`--as-update`(`--path`와 함께, `--brief`와는 함께 쓰지 않음)는 Node마다 Proposal의 `update_node` 연산을 낸다:
`{opId: op_update_<KEY>, action, reason, basis, nodeId, expectedRevision, changes}`. `changes`는 포인터마다 지금 값의 `replace`(없는 포인터는 값 `null`의 `add`)다.
`reason`과 `basis`는 자리표시(`<…>`)라 채우기 전에는 검증을 통과하지 않는다(`basis`는 enum이, `reason`은 자리표시 검사가 거부한다). 키 수와 상관없이 늘 목록이다. 포인터는 `/content/<field>`·`/title`·`/summary`만
받고(그 밖은 `INVALID_INPUT`), Node가 아닌 ID도 `INVALID_INPUT`이다. 쓰지 않는 읽기다.
`get`의 출력은 공백 없는 압축 JSON이다: 문서 하나면 한 줄, 여럿이면 `[`·`]` 사이에 문서마다 한 줄. 같은 JSON이라 파서에는 차이가 없다.
`--details`는 받기만 한다(`get`은 늘 전체 문서). 없는 ID가 `e_`·`v_`·`a_`·`chg_`로 시작하면 "unknown node" 뒤에 맞는 명령(`edges --node`·`views`·
`artifacts --path`·`trace`)을 적는다. `edge`에 Node ID를 주면 `inspan get`을, `view`·`render`에 Node ID를 주면
`inspan views --node`를, `artifact`에 파일 경로를 주면 그 경로의 Artifact ID나 `inspan artifacts --path`를 안내한다(코드는 그대로 `INVALID_INPUT`).
휴지통에 있는 Node의 ID나 key로 조회하면 "unknown node" 뒤에 휴지통 ID와 `inspan trash`·`inspan restore` 명령을 덧붙인다.
`types`는 레이어별 카탈로그 type과 한 줄 설명(`description`, 카탈로그 밖이면 null), 이 프로젝트의 content 규칙(`contentSchema`, 없으면 null)·별칭·사용 Node 수를 보이고,
모델에 쓰였지만 카탈로그에 없는 type은 `typesNotInCatalog`에 둔다. 카탈로그는 권장 목록이다.
`types --content [TYPE…]`(`--layer`·`--builtin`과 함께 쓸 수 있다)는 `kind: type_content`로 새 Node를 쓰는 데 필요한 것을 한 번에 낸다. `contentShapes`는 이 프로젝트가 연결한 content 규칙마다 한 줄 모양이다(`{description: str, states: [str](1..), …, x-*}`: 필수 필드는 그대로, 생략 가능하면 `?`, enum은 `a|b`, 배열 개수는 `(min..max)`, `x-*`는 x-로 시작하는 키만 더 받는 닫힌 객체, `...`는 다른 키도 받는 열린 객체). 한 줄에 담지 못한 규칙(pattern·minLength·uniqueItems, 읽지 못한 if/then, 순환 `$ref` 등)과 JSON Schema 밖 검사는 같은 줄 끝 `[not shown: …; also checked: …; full rule: inspan content-schemas --type T]`에 적고 조용히 빼지 않는다. 이 줄은 보기이고 검증 계약은 `content-schemas`의 JSON Schema다([content 규칙](content-schemas.md#한-줄-모양-types---content)). `edgeTypes`는 Edge type별 의미(`from=A to=B`는 "A가 B를 필요로 한다", [타입 카탈로그](../schemas/type-catalog.json)의 `edgeTypes`), `conflictEntry`는 `x-conflicts` 항목 모양, `layers`는 레이어별 `type (규칙[; N nodes]): 설명` 문자열이다. `contentExamples`는 첫 Proposal이 자주 틀리는 필드의 유효한 예시다(`{규칙: {필드: [항목]}}`, 지금은 `core.business-rule@0.0.1`의 `parameters`:
단위가 있는 integer, date, 목록 값(`type: enum`, `string[]` type은 없다), 값이 아직 없는 null(type 없음)). 보기이며 테스트가 각 예시를 그 규칙으로 검증한다.
`content-schemas --type T`와 연결된 `--node`도 그 규칙의 예시를 `examples`로 싣는다.
TYPE을 주면(여럿이면 한 번에) 그 type들의 줄과 그 규칙 모양만 남기고(없는 층은 뺀다, `edgeTypes`·`conflictEntry`·`notes`는 한 번), 어느 층에도 없는 type이 하나라도 있으면 `INVALID_INPUT`이다. 기본 `types` 출력 모양은 그대로다.
`schema proposal|node|edge|view`는 설치된 JSON 스키마를 그대로 출력하며 `--project`를 받지 않는다. `--def <이름>`은 `$defs` 항목 하나와
그 항목이 `#/$defs/…`로 참조하는 항목만 `{"$schema", "$ref": "#/$defs/<이름>", "$defs"}`로 출력한다. Proposal의 최상위 필드 이름(`questions` 등)은 그 필드 스키마를 내고 `$comment`가 필수 여부를 말한다(필드 자신의 `$defs`도 최상위로 옮겨 `$ref`가 풀린다). 없는 이름은 있는 이름 목록과 함께 `INVALID_INPUT`이고, Edge를 만드는 연산을 찾는 이름(`create_edge` 등)에는 `linkNodes`(`link_nodes`) 안내가 붙는다. `--example`은 `schema proposal`에만 있고 `--def`와 함께 쓸 수 없다. Proposal 스키마 하나가 일반 연산, `replace_*` 등 복구 연산, `follows`·`deviates`·`consumes` binding과 Artifact `condition`을 모두 담는다. `list`는 `--layer`, `--type`,
`--lifecycle`(draft|review|approved|deprecated) 필터를 함께 쓸 수 있다. `validate`는 현재 모델(Node·Edge·View·Artifact·휴지통·소거 표시·`config.json`)을
검사한다. ChangeSet 파일(`changes/`)은 이력이므로 `log`·`trace`·`diff` 같은 이력 명령이 읽을 때 검사한다(`INVALID_HISTORY`).
`validate --fail-on error|warning`은 CI용 종료 코드 기준이다. `error`(기본)는 오류가 있을 때만, `warning`은 경고만 있어도 1이다. 출력은 같다. `artifacts`는 `--node`,
`--path`(등록된 상대 경로 또는 폴더), `--bound`/`--unbound`(binding이 있는/없는 파일)로 좁힌다. `--path`의 앞 `./`·끝 `/`는
떼고 앱 안의 절대 경로는 상대 경로로 바꾼다. 폴더를 주면 그 아래 등록 파일을 모두 보인다(폴더 이름 단위, `.`은 전체).
정규화 뒤에도 `..`이 있거나 앱 밖이면 `implementation-check --changed-file`처럼 `INVALID_FILE_PATH`로 거부한다.
`*`·`?`가 있으면 `bulk`·`artifact-observation --path`와 같은 상대 glob(`src/**`, `**/*.py`, `src/*.py`)으로 전체 경로에 맞춘다.
glob이 `/`로 시작하거나 `.`·`..` 조각이 있으면 `INVALID_FILE_PATH`이며 메시지가 받는 형식을 말한다. `code-targets --path`도 같은
규칙으로 대상 파일을 좁히고 `summary`·`related`는 남은 파일로 센다. 좁힐 때는 `path`와 걸러진 대상 수 `filteredOut`을 내며,
대상이 모두 걸러지면 `status`는 `no_links`가 아니라 `filtered_out`이다. `edges NODE`는 `edges --node NODE`와 같다(`get`·`code-targets`처럼
위치 인자를 받는다. 둘이 다른 Node면 `INVALID_INPUT`). 각 Edge는 양 끝의 key(`fromKey`·`toKey`)도 낸다. `artifact`와 `artifacts --details`의
binding은 `nodeId` 옆에 그 Node의 key(`nodeKey`)를 낸다(조회 출력에만 있고 저장된 binding에는 없다. `artifacts` 기본 출력은 key가 있으면 `nodeKey`만). `rules`의 각 규칙 행도 `key`를 낸다.
`rules`는 읽기 전용이다. 규칙 Node의 `content.appliesTo` glob(`*`·`?`·`**`·`{a,b}`; `[a-z]`·앞 `!`·`@(a|b)`·`.tsx?`는 쓸 때 거부)으로 범위를 계산한다. `deprecated` 규칙은 범위로 세지 않는다. `--path FILE`은
그 파일(등록 여부 무관)에 맞는 규칙(`scope.matched`, 도출)과 그 파일의 `follows`/`deviates` binding(`judgement`, 판단)을 따로 보인다.
`rules RULE`은 범위 안 등록 파일과 `coverage`(`judged`·`follows`·`deviates`·`mixed`·`linked`·`unjudged`·`boundOutsideScope`)를,
인자가 없으면 범위를 둔 규칙 전체를 보인다. 범위 안인데 binding이 없으면 `unjudged`이며 준수가 아니다. 저장된 값 중 glob이 아닌 것(산문)은
오류가 아니라 `scopeIssues`로 보이고 아무 파일에도 맞추지 않는다(`appliesTo`를 정의한 content 스키마가 연결된 Node는 그 스키마가 목록 모양을
오류로 검사한다, [규칙형 스키마](content-schemas.md#규칙형-스키마)). `RULE`과 `--path`를 함께 주면 `INVALID_INPUT`이다.
`content.checks`가 있는 규칙 행에는 `checks`(쓸 수 있는 check 수)와 `checkIssues`가 붙는다(없는 규칙 행은 그대로).
`rules --check`는 그 check를 파일에 돌린다([규칙 검사](code-linking.md#규칙-검사contentchecks)): 기본은 범위 안 등록 파일, `RULE`은 그 규칙만,
`--path FILE`은 그 파일만(등록 무관, `RULE`과 함께 쓸 수 있다), `--changed [--base REV]`는 기준(기본 HEAD) 이후 바뀐 파일과 작업 트리(등록 무관)이며
hit마다 `introduced`를 붙인다, `--all-files`는 범위 안 모든 앱 파일(Git 목록, Git 밖이면 폴더를 훑음, 숨김·서드파티·생성 폴더 제외, 최대 5000개).
출력은 `{kind: rule_check, scope: {rules, checks, files, registeredOnly, base, baseline, cache, truncated}, rules, items, cleared,
checkIssues, summary: {files, filesWithHits, hits, unknown, known, contradicts, introduced}, authority: pointer_only, note}`이고 `items`는
규칙·check·파일마다 `rule_hit`(hit 20개까지, `--details`면 200개까지와 known 항목 `known`)이다. `--suggest-out NEW_FILE`은 알려지지 않은
hit가 있는 등록 파일마다 suggested `deviates` binding(`nodePath: /content/checks/<i>`) 초안을 새 파일에 쓰고 stdout에는 `suggestion:
{operations, output}`만 싣는다(있는 파일은 덮어쓰지 않는다). 읽기 전용이며(파생 캐시 `.inspan/cache/rule-checks.json` 제외) 항상 종료 0이다.
`--changed`·`--base`·`--all-files`·`--suggest-out`·`--details`는 `--check` 없이 쓰면 `INVALID_INPUT`, `--path`와 `--changed`·`--all-files`를 함께 쓰거나
`--base`만 주면 `INVALID_INPUT`, `--changed`를 Git 밖에서 쓰면 `NOT_GIT_WORKTREE`다.
`[]`는 그 경로에 등록 파일이 없다는 뜻이다. `views`는 `--node` 없이 전체 목록도
반환한다. View 조회는 제목·섹션·Node 참조를 보여주며 문서를 렌더링하지 않는다.
`test-run record`는 실행 보고를 검사해 바로 기록한다. 새 기록이면 `recorded`, 같은 보고를 같은 관찰로 기록한 기존 기록이면
`already_recorded`를 반환한다. 보고의 `summary`에는 선택 필드 `failures`(실패한 테스트 이름 1–200개, 각 500자까지, 세션이 보고한 그대로)를
둘 수 있고 기록의 `request.summary`에 그대로 남는다. 종료 코드 0인 보고가 `failures`나 `failed`를 가지면 `INVALID_TEST_RUN`이다. 나열한 테스트 파일의 관찰이 current가 아니면 `STALE_OBSERVATION`이며, 파일을 다시 관찰하고
테스트를 다시 실행한 뒤 기록한다. `test-run show`는 읽지 못하는 기록 파일을 `issues`(`path`, `code`, `message`)에 따로 두고
나머지 기록을 반환한다.

`drift`의 stdout은 짧게 둔다. 관찰이 없는 등록 파일(`unobserved`)은 `folded.unobserved`의 개수와 기준선 기록 방법 하나로
접고(`artifact-observation record --state unobserved`), `units.files`는 선언 단위를 못 찾았거나 읽지 못한 파일만 남기며, 등록 초안은 개수(`suggestion`)만 싣는다. 초안
본문은 `--suggest-out` 파일로만 쓴다. 기존 파일·없는 부모·보호 경로인 `--suggest-out`은 계산 전에 `OUTPUT_WRITE_FAILED`로 거부하고
(managed 프로젝트에서는 `<앱>/design`이 없으면 만든다. 안내가 초안을 거기에 두기 때문이다),
그 뒤의 기록 실패도 초안 없이 접은 보기를 낸다. `--details`는 접은 것을 모두 나열하고, `--suggest-out`이 없으면 초안도 싣는다.
미등록 파일은 scanner 숨김 규칙(`.env`·`.env.*` 포함, 등록 Artifact가 있는 숨김 폴더는 연다)으로 빼고, 코드 파일(`source`·`test`, 또는 등록 Artifact와 확장자가
같은 파일)이 아니면 info라 `--fail-on warning`에 걸리지 않는다. `implementation-check`는 등록되지 않은 scanner 숨김 경로와
AI 지침 파일(`AGENTS.md`·`CLAUDE.md` 등)을 바뀐 파일에서 빼고,
managed 프로젝트(`implementation.managed`)에서는 confirmed 연결만 코드·테스트로 세며(suggested만 있으면 같은 오류에 `suggestedOnly: true`.
Node의 코드는 `implements`·`follows` 연결뿐이다)
바뀐 파일뿐 아니라 `managed.roots`의 미등록 코드 파일과 binding이 없는 등록 코드 파일(`unbound_file`)도 디스크에서 찾아(항목에 `managed: true`) Git이나 `--changed-file` 없이도 돈다(`scope.source: filesystem`).
서드파티 폴더(`node_modules`·`vendor`·`venv` 등)의 미등록 파일은 managed 프로젝트에서는 바뀐 파일에서도 뺀다(`scope.ignoredFiles`).
`drift`도 managed 프로젝트에서는 `managed.roots`를 재귀로 보고 Git이 없으면 폴더를 직접 훑는다(`scope.unregistered.source`).
`implementation-check --suggest-out FILE`은 미등록 코드 파일의 `create_artifact`와 등록 파일의 suggested 승격
`update_artifact`를 담은 초안(basis `authored`, `forChangeSet`)을 새 파일에 쓴다. 이 ChangeSet이 바꾼 Node 가운데 그 관계(테스트 파일은
`verifies`, 그 밖은 `implements`)의 후보가 하나일 때만 confirmed binding을 채우고, 아니면 비워 두고 stdout의
`suggestedProposal.candidates`에 후보(Node의 `title`·`summary` 포함)를 남긴다. 이미 등록된 파일(binding이 없는 파일, 다른 Node에만 연결된 바뀐 파일)에는 binding을
더하지 않고 후보로만 남긴다: 그 Node를 위해 고친 파일이면 `update_artifact`로 직접 잇는다. 서드파티 폴더의 미등록 파일은 초안에 넣지 않는다.
managed 프로젝트에서 이 ChangeSet 밖에 코드가 빚진 Node가 있거나 더 최신 ChangeSet이 구현 대상 레이어 Node를 바꿨으면 후보가 하나여도 binding을 채우지 않고 `suggestedProposal.warning`으로 알린다(디스크의 파일이 다른 작업의 것일 수 있다).
`--file PATH`(반복 가능, `--suggest-out`과 함께. 앱 폴더 기준이고 거기 없으면 현재 폴더 기준)는 이 ChangeSet을 위해 쓴 파일을 지목한다: 초안이 그 파일만 담고, 후보가 하나면 채운다.
지목한 파일이 없거나 앱 밖이거나 확인이 빼는 파일이거나 코드가 아니거나 빈 파일·링크면 오류다(`INVALID_INPUT`·`INVALID_FILE_PATH`).
stdout에는 초안 대신 개수·`output`·`next`(검토 뒤 `inspan change FILE --observe --wait 30`과
같은 확인)만 싣고, 넣을 것이 없으면 파일을 쓰지 않고 `note`로 까닭과 다음 행동(코드를 먼저 쓰기, `--base`·`--changed-file`)을 알린다.
이미 있는 파일은 거부하며 오류가 고칠 방법(다른 이름. 자기가 쓴 지난 초안일 때만 삭제)을 말한다(`drift --suggest-out`도 같다). 여러 세션이 함께 일하면 세션마다 초안 이름을 따로 준다(앱 기준 경로가 `proposalId`에 들어간다).
`<앱>/design`이 없으면 만든다. 종료 코드는 확인의 것 그대로다([연결 초안](code-linking.md#연결-초안--suggest-out)).
prepare만 되고 승인을 기다리는 ChangeSet이면 `CHANGESET_PENDING_APPROVAL`, 승인이 필요 없는데 적용만 안 됐으면 `CHANGESET_NOT_APPLIED`다([finish](#구현-마무리-finish)).
그 밖에 managed 프로젝트에서 `implementation-check`의 `UNKNOWN_CHANGESET` 메시지는 원인을 덧붙인다: 다른 체크아웃·worktree에서 적용한
설계 변경은 커밋하고 병합해야 여기 있다(`inspan log`). 출력된 명령의 `<chg>`를 바꾸지 않았으면 바꾸라고 한다.
관찰이 낡은 파일이 있으면 기록 명령을 `next`로 보인다. 바이트는 그대로인데 설계 문맥이 바뀐 파일은 따로
`artifact-observation record <ID…> --reason '<what you inspected>'`(루프 모드면 `--impact-review '<IR>'`)로 보이며, 자리표시를
확인한 내용으로 바꾸거나 `--impact-review <ir_id>`·`--test-run <tr_id>`로 바꿔 실행한다. 구현 대상 레이어 밖 Node(L1 규칙·L2 요구 등)를 바꾼 ChangeSet이면
구현 대상 레이어 영향 후보 전부에 연결된 파일 중 바뀌지 않았고 그 후보의 현재 `no_change`·`addressed` 영향 검토도 없는 파일을
`unaddressed_impact` 오류로 내고(`impactScope`에 후보·원인 Node·Edge 경로·파일 상태), 항목의 `next`에 그 후보의
`impact-review prepare <chg> <후보> --out review-<후보>-<기준>.json`과 `record` 명령을 둔다(`<기준>`은 검토 기준 해시 12자리라
검토가 낡은 다음 회차에도 그대로 실행된다). 두 명령 사이에 실제 assessment를 더한다
([전이 범위](code-linking.md#설계-레이어-변경의-전이-범위)). `content.x-*` 주석 키만 고친 Node는 같은 ChangeSet의 설계 변경이 닿지 않으면 코드를 요구하지 않고, 구현 대상 레이어의 것은
`annotationOnly`(`nodeId`·`key`·`layer`, 있을 때만)에 적는다([구현 흐름](implementation-workflow.md#책임과-실행-경계)). `drift`·`implementation-check`·관찰 묶음이 출력하는 다음 명령은
`--project`로 실행했으면 같은 `--project`를 붙여, 같은 폴더에서 그대로 실행된다.

`open-items`는 프로젝트 전체에서 변경 뒤에 남은 일을 범주별로 모은다: 대량 입력 장부에 남은 질문(`questions`. 장부는 `--ledger`/`--index`로 주거나
`<app>/design/`과 그 아래·`<app>/`·현재 폴더에서 찾는다. `--ledger`는 여러 번 주거나 폴더(그 폴더와 바로 아래 폴더의 마지막 판들)를 주면
질문을 한 목록으로 합치고, 같은 질문은 한 행이다. 색인은 장부 폴더·옆 폴더·장부를 찾는 폴더들에서 해시로 찾는다. 없거나 `--no-ledger`면 `off`), 영향 후보 중 처리 기록이 없는 것(`unreviewed`)과
기록이 현재 문맥과 맞지 않는 것(`stale`), 마지막 관찰이 current가 아닌 등록 파일(`code`), Node가 적은 식별자 중 anchor 커밋의 코드에는 있었고 live 코드에는 없는 것(`lag`. Node마다
하나, 판단 항목이라 담당은 층의 승인 모드. Node를 고치거나 `content.x-notInCode`를 쓰는 Proposal로만 풀린다. Git이나 등록 폴더가 없으면 `off`.
[설계 지연](open-items.md#설계-지연lag)), View의 렌더링이 아닌 [생성 문서](open-items.md#생성-문서docs)(`docs`: 낡음·손편집·잘못된 표지 등. 표지 Artifact가 없으면 `off`),
최근 완료 ChangeSet의 구현 확인이
`incomplete`인 까닭(`implementation`: 등록되지 않았거나 관찰이 낡은 바뀐 파일은 파일마다 하나, 그 밖의 오류가 있는 ChangeSet은
ChangeSet마다 하나), managed 프로젝트의 등록되지 않은 코드 파일과 confirmed 코드·테스트 연결이 없는 Node(`coverage`. ChangeSet 창이나
Git과 상관없이 지금 상태를 본다. `implementation.managed`가 없으면 `off`이고 수는 0), 알려진 예외가 아닌 규칙 검사 hit(`rules`. 담당은 `ai`,
`content.checks`가 하나도 없으면 `off`, managed 게이트에는 들지 않는다), 열린 충돌 기록(`conflicts`. 출처로 장부 질문 `q_<id>`를 적은 기록은 그 질문을 품고 다시 연결 명령을 싣는다), suggested Edge(`edges`), 승인 없이 적용돼 사후 검토를 기다리는 ChangeSet(`deferred`. 기본 담당은 `human`, AI 결정 모드에서는 `ai`,
`approval.deferReview`가 없고 열린 항목도 없으면 `off`), 준비만 하고 아무도 적용하지 않은 요청(`pending`. `change` 종료 4가 남긴 prepared 파일 등.
승인을 기다리면 `human`, 승인이 이미 있거나 승인이 필요 없으면 `ai`. 없으면 `off`). 항목마다 다음에 실행할 명령(`next`)이 있고, 파일을 쓰는 명령은 앞 회차가 쓴 파일 이름을
다시 쓰지 않는다. 읽기 전용이다. 항목의 `owner`(`human`·`ai`)는 판단 항목이면 그 Node 층의 승인 모드를 따른다(`strict`는 `human`,
`balanced`는 `ai`와 `askWhenUnclear: true`, `autonomous`는 `ai`. [누가 하는가](open-items.md#누가-하는가owner)).
`--format text|json`(기본 text)으로 출력을 고른다. `--base`·`--changed-file`은 `implementation-check`와 같은 바뀐 파일 범위이고 함께 주면
`INVALID_INPUT`이다. 둘 다 없고 Git 작업 트리가 아니면 `implementation`만 `not_checked`다(managed 프로젝트는 Git 없이도 확인한다).
첫 커밋 전(HEAD 없음)에는 `open-items`와 `implementation-check` 모두 `--base` 없이 Git이 무시하지 않는 staged·untracked 파일 전부를 바뀐
파일로 본다(`scope.source: unborn`, `base: null`). 이때 `--base`를 주면 `INVALID_COMMIT`이다. 최근은 구현 층 Node를 바꾸었고 확인에 바뀐
파일 자체의 오류 말고는 오류가 없는 가장 최근 완료 ChangeSet보다 뒤의 것이며, `--since <chg>`는 그 committed ChangeSet 뒤에 적용된 모든
완료 ChangeSet으로 바꾼다.
`--fail-on <범주>[,…]`(범주 이름, `any`, 게이트 별칭 `loop`·`merge`·`scan`·`cutover`, 여러 번 가능)는 고른 범주에 항목이 있으면
종료 코드 1(`gate.status: failed`)로 끝내고 JSON에 `gate`를 더한다. 확인하지 않은 범주만 있으면 실패가 아니라 `draft`(종료 코드 0)다.
`loop`는 `finish`·`fix`의 루프 게이트(`code,implementation,coverage,tests,edits,lag,docs`), `merge`는 CI의 머지 게이트(`loop`에
`questions,conflicts,deferred,rules,drafts`)다. `--baseline FILE`(`--fail-on`과 함께)은 이전 `--format json` 출력의 `itemKeys`를 기준으로 삼아,
기준에 없는 항목만 실패시키고 `gate.baseline{digest, known, new}`를 더한다. 읽을 수 없거나 `itemKeys`가 없는 파일은 `BASELINE_UNREADABLE`(2)이다.
`--owner human|ai`는 그 owner의 항목만 출력하고, `--fail-on`과 함께면 게이트도 그 항목만 센다. `--category <범주>[,…]`는 출력할 범주를 고른다.
`questions`·`code`·`lag`·`docs`·`unguarded`·`edges`가 10개를 넘으면 5개만 남기고 `folded`(수, 분포, 전부 보는 명령)로 접는다. `--details`는 접지 않는다. 수·`owners`·`digest`·`itemKeys`·게이트는
접기와 필터 전 전체의 값이다. JSON의 `digest`는 남은 항목의 정체를 해시한 16자라, 같으면 그 사이 진척이 없다. 항목마다 `itemKey`(상태가 바뀌어도 그대로인 16자)가 있다.
`open-items`의 기본 텍스트 머리줄은 통지를 제외한 `activity`를 사용한다. 읽지 않은 AI 활동은 `notifications`로 요약하고 주의 기록을 보인다.
원본 JSON 수·항목·게이트·확인 기록은 유지한다. `--category decisions`나 `--details`로 전체 알림 행을 읽는다.
읽지 않은 통지는 `loop`·`merge`를 막지 않지만, `decisions`를 고르는 `--fail-on decisions`, `any`, `cutover`에는 포함된다.
`--summary`는 짧은 요약만 낸다: 원본 범주 수·`owners`와 작업·알림 집계, `loop`·`merge`·`scan`과 마이그레이션 중의 `cutover` 게이트 상태(`gates`), 범주마다 첫 항목부터 고른
5개 항목의 한 줄과 전부 보는 명령. `itemKeys`는 없어 `--baseline` 파일로는 전체 JSON을 쓴다. `--details`와 함께 주면 `INVALID_INPUT`이다([요약](open-items.md#요약--summary)).
`--index`만 주거나 `--no-ledger`와 `--ledger`를 함께 주면 `INVALID_INPUT`이다. 범주의 규칙, JSON 모양과 순서, 오류 코드는 [남은 일 계약](open-items.md)을 따른다.

`list`·`edges`·`views`·`artifacts`의 기본 출력은 레코드마다 정체·상태·한 줄 요약만 담은 배열이다: `list`는 `id`·`key`·`layer`·`type`·`lifecycle`·`revision`·`title`·`summary`,
`edges`는 `id`·`type`·`status`·`fromKey`·`toKey`·`revision`·`reason`(key가 없는 끝만 `from`/`to` ID), `views`는 `sections`를 뺀 문서, `artifacts`는 `id`·`path`·`revision`·`description`·`condition{state}`·
`bindings`(binding마다 `nodeKey`·`relation`·`status`와 있으면 `unitId`·`nodePath`. key가 없는 Node만 `nodeId`)와 단위가 있으면 `unitCount`다. 남긴 필드 이름은 전체 문서와 같다.
`artifacts --path`가 3개(`UNIT_FILES`) 이하의 파일에 맞으면 기본 출력도 파일마다 `units`를 `"<unit ID> <kind> <name>"` 문자열 배열로 더한다(이름 바꾸기·binding에 쓰는 unit을 `--details` 없이 읽는다).
`--details`는 전체 문서(`content`, Edge의 `origin`·`watchPaths`, `sections`, `units`, binding의 `nodeId`·`reason`)를 낸다. `--summary`는 기본 출력과 같고 `--details`와 함께 쓸 수 없다.
`search`의 기본 출력은 전체 Node 배열이다. 아래 옵션이나 깨진 레코드가 있으면 `{items, …}` 객체가 되므로, 결과가 객체이면 `items`를 읽는다.
`--limit`(1..100, 기본 20) 또는 `--offset`(0 이상)을 주면 `log`와 같은
`{items, total, offset, limit, hasMore}` 봉투로 바뀐다. 옵션이 없으면 봉투를 쓰지 않는다.
본문은 `get`·`context`로 읽는다. `search --limit`도 1..100 밖이면 `INVALID_INPUT`이고
빈 검색어도 거부한다. `search --summary`는 각 결과를 `id`·`key`·`layer`·`type`·`title`·`summary`·`lifecycle`·`revision`과
`score`, `matched`(검색어가 나온 필드: `title`·`summary`·`content`·`key`·`keyAliases`)로 줄인다. 점수는 검색어마다 제목에 있으면 5, summary나
content에 있으면 1, Node key와 같으면 5, 옛 key(`keyAliases`)와 같으면 4를 더한 값이고 결과는 점수 내림차순이다. 기본 출력(전체 Node 배열)은 그대로다. 빈 결과 `[]`는 잘못된 인수가 아니라 실제로 없다는 뜻이다.
`config`는 현재 프로젝트 설정과 revision을 조회한다. 직접 설정을 쓰는 명령은 아니다. `--effective`는 같은 출력에
`effective`를 더해 설정을 생략한 곳에 실제 적용되는 값을 보인다: `validation`(기본 연결을 포함한 content 규칙 연결
`contentSchemas`와 `unmappedContent`), `implementation`(`layers` 기본 L3–L6, `findings` 기본 `error`, `ignore` 기본 `design/**`와 AI 지침 파일 `AGENTS.md`·`CLAUDE.md`·`CLAUDE.local.md`·`GEMINI.md`(하위 폴더 포함)·`.github/copilot-instructions.md`. `managed`가 설정돼 있으면 `roots`와 `lifecycles` 기본값 `draft`·`review`·`approved`도), `keyScheme`(기본 `sequential`). 계산된 값이며 설정 파일에 쓰지 않는다.
`--summary`는 세션이 시작할 설정을 줄여 낸다: `project`, `revision`, `approval{defaultMode, layerModes, decider, effective,
scope, effectiveScope, deferReview}`, `implementation{managed}`. `decider`는 config.json의 `approval.decider`(없으면 `person`), `effective`는 Core가 세는
decider(Core가 적용한 변경이 켠 때만 `ai`)이고, 없는 `deferReview`·`managed`는 `null`이다. `--effective`·`loop-mode`·`ai-decides`와 함께 쓰면
`INVALID_INPUT`이다. 기본 출력(전체 설정)은 그대로다.
`content-schemas`는 내장 규칙의 원문·버전·해시와 유효 연결을 반환한다. `--node`를 주면
그 Node의 revision·적용 규칙·content 검사 결과와 오류/경고를 함께 반환한다. 결과의 첫 키 `node.binding`이 연결 여부
(`bound`), 스키마(`schemaId@version`), 출처(`default`/`config`)와 연결 방법을 한 문장(`message`)으로 말한다. `catalog`는 연결할 수
있는 규칙 목록일 뿐이다. 연결된 Node에는 `catalog`·`policy` 대신 그 규칙(`schema`)만 낸다. `--type TYPE`(`--layer`로 좁힘)은 Node 없이 그 type의
연결(`bindings`)·`unmappedContent`·규칙(`schemas`)만 내고 연결이 없으면 `note`로 말한다(`--node`와 함께 쓸 수 없다). `--node`·`--type` 결과에는 예약 주석 키 `x-conflicts`·`x-important`의 항목 스키마와 예(`reservedAnnotations`)가 붙는다.
`content-schemas --builtin`과 `types --builtin`은 프로젝트를 찾지 않고 번들 카탈로그와 `init`이 쓰는 기본 연결로 답하며 결과에
`source: "builtin"`을 붙인다. `--project`·`--node`와 함께 쓰면 `INVALID_INPUT`이다. 프로젝트를 못 찾은 두 명령의 오류 문구는
`--builtin`을 안내한다. 읽기 전용이며
미등록을 통과로 간주하지 않는다. 조회 명령의 성공은 content 합격을 뜻하지 않으므로 결과의
`node.contentValidation.status`와 `errors`를 확인한다. 전체 검증은 `validate`를 사용한다.
[설정 예제와 Core API](content-schemas.md)를 따른다.
`quality`는 기존 구조 검증 후 미연결 Node·suggested Edge만 있는 Node(info)·카탈로그 밖 type·
공백인 Edge 근거·지원 타입의 인수 조건 누락·없는 watchPaths를 읽기 전용으로 보고하고,
`summary`에 confirmed/suggested Edge 수를 넣는다. `--node`는 전체 연결을 읽은 뒤 출력 대상만 제한한다.
`status: reported`와 종료 코드 0은 경고를 포함한 보고 성공이며 품질 합격이 아니다.
구조 오류가 있으면 `not_checked`와 코드 1을 반환하고 품질 판정을 생략한다. 이때 `brokenRecordCount`(읽을 수 없는 모델 파일 수)와
`reason`(그 수와 `inspan repair --check`, 깨진 파일이 없으면 `inspan validate`)을 더한다. 부분 모델로 계산하지 않는다. ID 형식 오류는
먼저 거부하며, 없는 Node는 구조가 유효할 때 코드 2로 거부한다. 모델·승인·이력을 수정하거나
앱 파일을 읽지 않는다. [기준·출력 계약·해석의 한계](design-quality.md)를 따른다.
`impact`는 변경 **후보**를 반환하며 수정하지 않는다. 후보는 confirmed Edge로만 정한다. `--changed-path`는 `/`로 시작하는
JSON Pointer여야 한다(`code-targets`와 같음). 아니면 `INVALID_INPUT`이다. `edges --direction`은 `--node`의 어느 쪽을 볼지
고르는 옵션이라 `--node` 없이 주면 무시하지 않고 `INVALID_INPUT`으로 거부한다.
`--include-suggested`는 suggested Edge로만 닿는 Node를 `basis: suggested`로 뒤에 덧붙인다. 이 항목은 후보가 아니고
전파 근거도 아니며, 확정 후보 목록은 달라지지 않는다. Edge를 확정하기 전에 어디까지 닿을지 볼 때 쓴다.
[영향 후보와 suggested Edge](proposal-compiler.md)를 따른다.
`references`는 모든 Edge endpoint·View 등장 위치·Artifact binding과 소유 문서의
revision/hash를 반환한다. suggested·rejected·related_to도 포함하며 일반 Node 삭제를
실행하지 않는다. [조회·삭제·복원 계약](node-restructuring.md)을 참고한다.
`restructure-context`는 분할·병합의 source 버전과 공유 문서의 모든 참조를 조회한다.
반환한 기준에 책임·참조별 결정을 작성한 `restructuring` Proposal을 기존 compile/prepare/apply로
실행한다. 명령이 이동 결정을 대신하지 않는다. [입력 계약과 API 예](node-restructuring-execution.md)를 따른다.
`validate-proposal proposal.json`은 compile 전에 Proposal의 형식·참조·revision과 Compiler와 같은
content 규칙을 검사해 `{status, scope: proposal, errors, warnings, checks}`를 반환하며 쓰지 않는다. `checks`는 본 것의 수(연산,
summary, binding의 관계·상태, `condition`, binding 모순을 본 Artifact, 이름을 찾아본 단위 `unitNames`)라 `warnings: []`가 무엇을 본 결과인지 알 수 있다.
[사전 검사 계약](proposal-compiler.md#사전-검사-계약)을 따른다. 연산 `reason`이나 Proposal `summary`가 출력된 자리표시 하나(`<…>`, 예:
`get --as-update`의 `<one short sentence citing the request>`) 그대로면 `op_x: reason is the printed placeholder …` 오류다(ChangeSet과 이력에 자리표시가 남지 않게).
`--project`가 있으면 `update_*` 연산의 Patch를 현재 대상에 compile처럼 적용해 보고, Artifact 결과를 스키마와 자기 단위로 검사한다.
그래서 없는 키의 `replace`/`remove`, 선언되지 않았거나 자유 텍스트인 `unitId`도 compile 전에 opId와 함께 오류다
(`op_x: replace missing key: /description; use op add …`). 이미 등록된 파일의 `create_artifact`와 Edge·View·Artifact가 아직
가리키는 Node의 `delete_node`도 그 연산 이름으로 오류다. Proposal이 쓰거나 바꾼 `content.appliesTo`의 오류는 문제마다 Node와 경로를 함께 말한다
(`op_x: tmp:x:content:/content/appliesTo/1 (rule scope): 'src/[a-z]/**': …`, [규칙형 스키마](content-schemas.md#규칙형-스키마)).
compile은 같은 검사를 거치므로 같은 메시지를 낸다.
연산이 새로 쓰는 `nodePath` binding이 Proposal 적용 뒤의 Node에서 풀리지 않거나 목록 항목을 위치(`/content/terms/3`)로 가리키면
경고를 낸다. Proposal이 선언하는 `test`·`symbol` 단위와 새 binding이 가리키는 단위의 이름이 그 파일 텍스트에 없거나(`compile`도 같다),
쓰는 Artifact에 binding 모순(규칙이 아닌 Node에 `follows`·`deviates`, 한 부분의 `implements`+`deviates`, dead 파일의 confirmed 연결)이 새로
생기거나, explicit basis의 `update_edge`가 suggested Edge의 유형·끝을 바꾸고 `/status`를 두면 경고한다([연결 관계](code-linking.md#연결-관계-확장과-규칙-범위)).
`create_node`의 `summary`가 없거나 300자를 넘거나 title·`content.description`을 되풀이해도 경고하고(compile도 같다),
`--index <구역 색인>`(`--inventory` 없이도)을 주면 인용한 구역을 80% 이상 그대로 옮긴 Node 글을 경고한다
([사전 검사 계약](proposal-compiler.md#사전-검사-계약)). 풀리지 않는 경로는 그대로 기록되고 apply 뒤 `quality`가 보고하며, 위치 경로는 목록 순서가 바뀌면 다른 항목을 가리킨다.
스키마 오류는 위치와 규칙을 말로 낸다: 패턴은 `(?![\s\S])` 없이 필요한 형식(`needs op_ followed by 1-64 letters, digits, _ or -`)을,
긴 목록은 항목을 되풀이하지 않고 `the list of 100 items is too long: at most 50 allowed`처럼 한도를, 긴 값은 80자로 잘라 보인다.
`validate-proposal`과 `compile`의 content 규칙 없음(`content schema unavailable`) 경고는 Proposal이 만들거나 수정·복원하는
Node만 하나씩 내고, 나머지는 `N unchanged Nodes have no content schema …` 한 줄로 센다. `update_config`가 있으면 모두 낸다.
오류 검사는 그대로 최종 모델의 모든 Node가 대상이다.
`inspan validate` 출력도 Node마다 반복되는 content 규칙 없음 경고가 둘 이상이면 `N Nodes have no content schema …` 한 줄로
접고 (layer/type별 수와 `update_config`·`content-schemas`·`config --effective` 안내), Node 목록은 `unmappedContent`
(`[{layer, type, nodeIds}]`)에 둔다. suggested Edge마다 나는 `suggested edge is not auto-propagation ground` 줄은 경고에서 빼
`info`의 한 줄(`N suggested Edges are not auto-propagation ground; confirm or reject them: inspan open-items --category edges …`)과
`suggestedEdges`(ID 목록)로 옮긴다. 그래서 `--fail-on warning`은 suggested Edge로 실패하지 않는다. 그 게이트는 `open-items --fail-on edges`다.
CLI 표시만 바꾸며 `validate_project` API, prepare·apply의 경고와 기록된 검증 보고서의 경고는 그대로다.
`validate` 성공도 구조 검증이며 의미·구현 검증 완료를 뜻하지 않는다. 미완료 트랜잭션이나
사용 중인 잠금이 있으면 Core 규칙대로 조회를 차단한다. `transactions/` 안에서 `tx_` 이름이 아닌
항목(`.DS_Store`, `README.md` 등)은 저널이 아니므로 읽지 않고 접근도 막지 않는다.
`tx_` 이름의 파일·심볼릭 링크는 `RECOVERY_REQUIRED`다. 기존 Node의 title이 200자, summary가
2000자를 넘거나 Node 문서가 `validation.maxNodeBytes`를 넘으면 각각 구조 오류·경고로 보고한다.

#### 깨진 레코드가 있을 때

조회는 깨진 레코드만 빼고 계속한다. 깨진 레코드는 JSON 오류, 스키마 오류, 중복 id, 중복 Node `key`인 Node·Edge·View·Artifact·휴지통 항목이다
(중복은 관련 레코드 모두). 끝점이 깨지거나 없는 Edge는 `detached`로 빠지고 탐색하지 않는다. 고치지는 않는다.

- `list`·`search`·`edges`·`views`·`artifacts`·`types`·`references`·`trash`·`content-schemas`(`--node`·`--type`·`--layer` 없이)는 결과에
  `brokenRecords`(`{entity, id, path, cause, error}`)와 `detachedEdges`(`{id, path, reason, nodeIds}`)를 더한다. 배열 결과는
  `{"items": [...], "brokenRecords": [...]}`가 된다. 깨진 레코드가 없으면 두 필드를 더하지 않는다.
- `impact`·`related`·`context`는 따라가지 못한 것이 있으면 `incomplete: {brokenNodeIds, detachedEdgeIds, brokenEdgeIds}`를
  더한다. `impact`는 이때 `{"items": [...], "incomplete": {...}}`다.
- `get`·`edge`·`view`·`artifact`에 깨진 ID를 주면 `BROKEN_RECORD`(종료 코드 2)다. 오류에 `entity`, `id`, `path`, `cause`,
  `errors`(`{pointer, message}`)가 있다. id를 읽을 수 없는 레코드는 파일 이름이 ID다. 끊긴 Edge는 `edge`로 그대로 읽힌다.
- `config.json`을 JSON으로 읽을 수 없으면 모든 조회가 실패한다(`INVALID_INPUT`). 스키마 오류인 config는 조회를 막지 않고 `validate`·`repair --check`가 보고한다.
- 쓰기 명령은 오류가 있는 모델을 계속 거부한다. `INVALID_MODEL`·`COMPILE_ERROR` 메시지가 깨진 레코드의 경로와 첫 오류를
  먼저 적고 `inspan validate`를 안내한다. compile은 Proposal보다 모델을 먼저 검사한다.
- `validate-proposal`은 깨진 레코드마다 `… document is invalid: … (path); run inspan repair --check` 오류를 내고 종료 코드 1이다.
  `replace_*` Proposal은 예외다. 그 대상만 넘기고 compile과 같은 검사를 한다([Proposal로 다시 쓰기](#proposal로-다시-쓰기)).

<a id="repair"></a>
#### 복구 점검

```bash
inspan repair --check
```

깨진 Node·Edge·View 파일과 Artifact·휴지통 항목·`config.json`마다 복구 방법을 보인다. 없는 파일은 대상이 아니다. 읽기 전용이며 모델을 바꾸지 않는다([복구](repair.md)).
Apply는 repair 연산의 대상을 이 판정과 같게 본다([apply-engine.md](apply-engine.md#깨진-레코드-복구repair)).

- `records[]`: `entity`, `id`/`idSource`, `path`, `cause`(`invalid_json`·`schema`·`duplicate_id`·`duplicate_key`·`duplicate_path`),
  `errors`(처음 3개)와 `errorCount`, `state`, `headTransactionId`(마지막 커밋 쓰기), `routes`, `hint`, `commands`.
- `state`: `journaled`(바이트가 마지막 쓰기와 같다. 원인은 중복 key이거나 저널 버전 자체가 현재 스키마에 맞지 않음),
  `edited`(Core 밖에서 고쳤다. 형식만 바꾼 편집 포함), `unrecorded`(그 경로의 저널 쓰기가 없다), `ambiguous`(마지막 쓰기가 보지
  못한 다른 쓰기가 있다. 분기, `candidateTransactionIds`). 마지막 쓰기는 저널 순서(manifest `createdAt`, 같으면 transaction id)로 정한다.
- `routes.journal`: 저널 버전 복원(경로 1). 마지막 쓰기가 하나로 정해지고, 파일을 남긴 쓰기이고, 현재 바이트와 다르고,
  소거되지 않았고, 그 id를 다른 파일이 갖지 않을 때만 `available: true`다. 불가하면 `reason`을 적는다.
- `routes.proposal`: Proposal로 다시 쓰기(경로 2). 소거된 Node, 남기는 중복 id 파일, 파일 이름이 유효한 id가 아닌 파일(`the file name is not a valid id`)은 불가다.
- `routes.discard`: `cause: duplicate_id`와 `duplicate_path`에 있다. 중복 id는 저널 쓰기가 남기지 않은 사본(`unrecorded`, 또는
  마지막 쓰기가 삭제)이면 `{available: true, keptPaths}`다. 자기 경로(파일명 = id)의 `journaled`·`unrecorded` 파일은 남기는
  쪽이라 세 경로 모두 "not broken: the duplicate id comes from …"다.
- Artifact·휴지통 항목(`invalid_json`·`schema`만)은 경로 1만 있다. `routes.proposal`은 늘 불가("journal restore only")다.
  미기록이면 경로가 없어 `hint`가 직접 고치라고 적는다.
- `cause: duplicate_path`(같은 파일을 등록한 Artifact 여럿. 각 레코드는 유효하다)는 경로 1·2가 모두 불가이고 병합만 있다.
  먼저 만든 Artifact가 `routes.merge: {available: true, path, paths}`(`paths`: 합쳐서 버릴 Artifact 파일)이고 나머지는
  `routes.discard: {available: true, keptPaths}`다. 레코드마다 `pathClash: {path, keptPath, discardedPaths, keptTransactionId}`가
  붙고 `commands`는 보유자 모두 같은 병합 명령 한 줄이다([병합](repair.md#중복-artifact-path-병합merge)).
- 깨진 `config.json`(JSON·스키마·content policy 거부)은 `entity: config`, `id: project`, `idSource: fixed`다. 두 경로가 있다.
  `init`만 쓴 config는 저널 쓰기가 없어(`unrecorded`) 경로 2만 있다. 승인은 init 기본 프리셋 config를 변경 전 정책으로 판정한다([config 복구](apply-engine.md#config-복구)).
- 다른 이름의 읽을 수 있는 파일로 옮긴 레코드는 `validate`처럼 깨진 것으로 보지 않는다.
- 중복 key의 보유자 중 일부만 그 key로 편집되었으면(key를 손으로 바꾼 `edited`, `ambiguous`) 손대지 않은 쪽은 두 경로 모두 불가
  ("not broken: the duplicate key comes from …")다. 편집된 쪽을 고치면 겹침이 풀린다.
- `routes.rekey`: `cause: duplicate_key`에만 있다. Core가 저널에 쓴 같은 key를 파일 둘 이상이 가지면(`journaled`, 또는 마지막 저널
  쓰기의 key가 같은 `edited`; 병합한 두 브랜치가 같은 다음 key를 받은 경우) 먼저 만든 파일이 편집 여부와 상관없이 key를 유지하고(세 경로 모두
  "not broken: it keeps key … as the first-created holder"), 나머지는 `{available: true, key, keptPaths}`다. 그 파일의 경로 1은 불가(저널 key를
  되살린다)이고 `routes.proposal`(재작성)은 rekey처럼 새 key를 받는다. `edited`면 `droppedEdits`가 rekey가 버릴 편집이다.
  순서와 한계는 [rekey](repair.md#중복-key-새-key-발급rekey)에 있다.
- `commands`는 셸에 그대로 붙일 수 있게 인용한다. `log --target`은 파일 이름(Core가 쓴 id)이다. 문서의 id는 외부 편집으로 바뀌었을 수 있다.
  경로 1이나 rekey가 가능하면 `inspan repair <path> --out design/repair-<hash>.prepared.json`, 경로 2나 rekey가 가능하면
  `inspan repair --draft-out repair.proposal.json <path>`, discard가 가능하면 `inspan repair --discard <path> --out design/repair-<hash>.prepared.json`도 담는다.
  `<hash>`는 대상의 경로·상태·마지막 저널 쓰기로 만든 12자다(`validate.repair_files`). 복구가 대상을 다시 쓰므로 다음 복구는 다른 이름을
  받고, 앞선 복구가 남긴 파일과 부딪치지 않는다. 경로는 늘 `<앱>/design/`이고, 출력한 위치에서 그대로 실행되게 적는다: 작업 폴더가 앱
  폴더이거나 그 안·위이면 작업 폴더 기준 상대 경로(앱 하위 폴더에서는 `../design/…`), 아니면 절대 경로다(`validate.printed_design_path`).
  `design/`이 없으면 `repair --out`이 만든다(`compile`·`prepare --out`도 같다).
- `droppedEdits`: 경로 1 복원(또는 `edited` 파일의 rekey)이 버릴 외부 편집(JSON Pointer). 오류 필드와 revision은 뺀다. 있으면 `hint`도 적는다.
  살리려면 경로 2를 쓴다.
- 최상위 `commands`: `outOfScope`가 비었을 때, 고쳐야 할 레코드가 모두 경로 1로 복원되거나 rekey되면 `inspan repair --all --out design/repair-<hash>.prepared.json`,
  모두 경로 2(Artifact·휴지통 항목은 경로 1, 저널 key 충돌은 rekey)가 가능하면 `inspan repair --draft-out repair.proposal.json --all`. 둘 다 아니면 `[]`. 중복 id 사본은 `--discard <path>`로
  이름을 덧붙인다. 남기는 파일이 없는 중복 id가 있으면 `[]`다(어느 파일을 남길지는 사용자가 정한다).
  같은 파일을 등록한 Artifact 여럿(`cause: duplicate_path`, `pathClash`)은 먼저 만든 것이 `--all`로 병합되고 나머지가 `--discard`로 붙는다
  ([병합](repair.md#중복-artifact-path-병합merge)).
- `outOfScope[]`: 복구 범위 밖의 중복 id인 Artifact·휴지통 항목. `entity`, `id`, `path`, `cause`, `error`(첫 오류).
  `detachedEdges`도 함께 보인다.
- 판정은 저널 인덱스(`cache/transactions-index.json`)와 현재 바이트만 쓴다. `droppedEdits`를 위해 경로 1로 복원할 수 있는 읽히는
  파일의 마지막 쓰기 manifest만 decode한다. 요약할 수 없는 커밋 저널은 `journal.unindexedTransactionIds`와 `journal.warning`에 적고
  판정에서 뺀다. 인덱스 캐시를 고쳐 이 보고를 속일 수는 있지만 쓰기는 아니다(복원·Apply는 manifest에서 인덱스를 다시 만든다).
- 너무 깊이 중첩되었거나 짝 없는 서로게이트(`\ud800`)가 든 파일은 Core가 다시 쓸 수 없으므로 `invalid_json`이다.
- 종료 코드: 깨진 것이 없으면 0(`status: ok`, 빈 `records`), 있으면 1(`status: broken`). `validate`의 구조 검증 실패와 같다.

#### 저널 버전으로 복원

```bash
inspan repair model/nodes/n_REPLACE_WITH_ACTUAL_ID.json [e_… n_KEY …] [--reason TEXT] [--out prepared.json]
inspan repair --all [--reason TEXT] [--out prepared.json]
```

경로 1. 대상마다 마지막 커밋 쓰기의 after를 revision만 올려(lifecycle 유지) 되돌리는 repair ChangeSet 하나를 prepare한다.
`routes.rekey`가 가능한 대상은 같은 ChangeSet에서 새 key를 받는다(`source: rekey`, 옛 key는 `keyAliases`로, [rekey](repair.md#중복-key-새-key-발급rekey)).
쓰지 않는다. 결과는 일반 prepared 요청이고 `approve` → `apply`로 이어진다. repair 승인은 터미널의 사람만 한다(`--non-interactive` 거부).

- 대상: `--check`가 보인 경로(대소문자 구분), 레코드 id나 파일 이름, 깨진 Node의 key. Artifact·휴지통 항목도 같다(승인 type
  `artifact.repair`·`trash.repair`). `config.json`(`config`, `project`)은 승인 type `config.repair`다.
  같은 파일을 가리키는 이름은 하나로 합친다. 여러 보유 파일의 key는 그중 고쳐야 할 파일이 하나뿐이면 그 파일이다.
- 깨진 레코드는 모두 한 ChangeSet에서 고친다. 이름 준 대상이 다른 깨진 레코드를 남기면 Apply가 `INVALID_MODEL`로
  남은 목록과 `--check`가 내는 것과 같은 묶음 명령(`inspan repair --all --out design/repair-<hash>.prepared.json`)을 안내한다. `--all`은 고쳐야 할 레코드를 모두 고른다. 중복 key의 손대지 않은 상대는 고르지 않는다.
- 거부는 `INVALID_INPUT`(종료 코드 2)이고, 문제 있는 대상을 한 번에 모두 `targets[]`(`target`, `entity`, `path`, `state`, `problem`,
  `reason`)로 적는다. `problem`: `unknown`, `out_of_scope`, `not_broken`(깨지지 않음. 대상에서 뺀다), `ambiguous_target`(경로를 준다),
  `no_journal_route`(`unrecorded`·`ambiguous` 등. 가능하면 Proposal 재작성이나 `--discard` 안내), `journal_invalid`(저널이 인덱스와 다르거나
  현재 스키마에 맞지 않음), `erased`, `trashed`(`inspan restore <trash_id>` 안내), `no_discard_route`, `duplicate_target`.
- `--all`은 경로 1이 없는 레코드나 범위 밖 레코드가 하나라도 있으면 그 목록과 함께 거부한다. 그때는
  `inspan repair --draft-out FILE --all`로 모든 레코드를 한 Proposal에 담는다.
- 고칠 것이 없으면(대상이 모두 깨지지 않았고 깨진 레코드도 없음) `{"kind": "repair_restore", "status": "ok", "message": "nothing to repair"}`,
  종료 코드 0이며 `--out`을 쓰지 않는다. 같은 명령을 다시 실행해도 안전하다.
- 깨진 문서가 읽히고 오류 필드 밖에서도 저널과 다르면 그 외부 편집은 사라진다. `repairs[].droppedEdits`(JSON Pointer)와 `warnings`에
  적는다. 살리려면 `--draft-out`으로 Proposal을 만들어 고친다.
- `--reason`의 기본값은 복원·rekey할 경로를 적는다. 트리거는 `{entity: external, targetId: journal_restore}`다.
- rekey의 prepared `repairs[]`는 `rekey: {from, to, keptPaths}`를 더하고 `inspan approve`는 `REKEY from -> to` 줄을 보인다.
- 적용: `inspan repair --all --out prepared.json` → 터미널에서 `inspan apply prepared.json --approve`(승인과 적용 한 번에), 또는
  `inspan approve prepared.json --by <이름> --out approval.json` → `inspan apply prepared.json --approval approval.json`. 끝나면 `inspan validate`와 `inspan repair --check`가 0이다.

#### 중복 id 사본 제거

```bash
inspan repair --discard 'model/nodes/copy of n_….json' [--discard PATH …] [TARGET … | --all] [--out prepared.json]
inspan repair --draft-out repair.proposal.json --discard PATH [TARGET … | --all]
```

같은 id를 가진 파일 중 `--check`의 `routes.discard`가 가능한 사본을 지우는 repair(`source: discard`)를 같은 ChangeSet에
더한다([apply-engine.md](apply-engine.md#중복-id-사본-제거discard)). 반복할 수 있고 대상·`--all`과 함께 쓴다. `--all`만으로는 지우지 않는다.
- 남는 파일과 내용이 다르면 prepared `repairs[].changes`(사본 → 남는 레코드)와 경고, `destructive_change`다. `inspan approve`가 `vs kept`로 보인다.
- 모든 보유 파일을 지우면 `INVALID_OPERATION`이다. 저널에 기록된 보유 파일(마지막 쓰기가 남긴 파일)은 지우지 않고 경로 1·2로 고친다.
- `--draft-out`과 함께면 Proposal의 `discard_node|edge|view`(`path`, `baseFileHash`, `basis: user_explicit`)를 쓴다. 내용이 다르면
  비차단 질문이 생긴다. `replace_*`와 한 Proposal에 담을 수 있다(파일마다 연산 하나).

#### Artifact·휴지통 항목

`inspan repair PATH`·`--all`이 저널 값으로 되돌린다([apply-engine.md](apply-engine.md#artifact휴지통-항목-복원)). 다시 쓰기는 없다.
경로 2가 필요한 레코드와 함께면 `--draft-out`이 `restore_journal_artifact|trash`(`path`, `baseFileHash`, `basis: source_explicit`)를
넣는다. compile하면 journal repair다. 버려지는 외부 편집은 비차단 질문에 적는다.

같은 파일을 등록한 Artifact 여럿(`duplicate artifact path`)은 병합한다: `--check`가 낸
`inspan repair --all --discard <나머지 Artifact 파일> … --out design/repair-<hash>.prepared.json`을 실행하고 사람이 터미널에서
`inspan apply design/repair-<hash>.prepared.json --approve`로 적용한다. 여기의 `--discard`는 중복 id 사본이 아니라 나중에 만든
Artifact를 가리키고, 그 binding·unit은 남는 Artifact가 받는다. `--draft-out`은 거부한다([병합](repair.md#중복-artifact-path-병합merge)).

#### Proposal로 다시 쓰기

```bash
inspan repair --draft-out repair.proposal.json --all [--reason TEXT]
inspan repair --draft-out repair.proposal.json model/nodes/n_REPLACE_WITH_ACTUAL_ID.json [e_… …]
inspan repair --draft-out repair.proposal.json --from tx_REPLACE_WITH_ACTUAL_ID model/nodes/n_REPLACE_WITH_ACTUAL_ID.json
inspan validate-proposal repair.proposal.json
inspan compile repair.proposal.json --out plan.json
inspan schema proposal
```

경로 2. `replace_node`·`replace_edge`·`replace_view`를 담은 Proposal을 compile하면 repair ChangeSet 하나가 된다.
이후 `prepare` → 사람의 `approve` → `apply`는 경로 1과 같다.

- 연산: `path`(깨진 파일, 파일 이름이 id), `baseFileHash`(`--check`의 현재 바이트 해시, 파일이 없으면 `null`), 관리 필드를 뺀
  `node`·`edge`·`view`. `id`·`revision`·`schemaVersion`·Node `key`·`lifecycle`·Edge `origin`·시각은 넣으면 거부한다.
- Core가 관리 필드를 채운다. 저널 값이 있으면 그 값(key·origin·시각), 없으면 깨진 파일에서 유효한 값, 그것도 없으면 새 레코드처럼.
  Node `layer`·`type`은 저널 값과 같아야 한다. lifecycle은 update 규칙(검토·승인된 Node의 내용이 바뀌면 draft, 저널 값이 없으면 draft).
- `ambiguous` 레코드(마지막 쓰기가 하나가 아님)의 저널 값은 후보 쓰기 하나다. 연산의 `basisTransactionId`가
  고른 후보, 없으면 모든 후보가 같은 관리 필드 값. 후보끼리 다르면 `candidates … disagree on <field>`로 거부한다. lifecycle은 draft다.
  prepared `repairs[]`는 `basisTransactionId`(관리 필드가 맞는 첫 후보)와 그에 대한 `journalChanges`를 보인다.
- 저널 값을 그대로 쓰면 그 연산은 `source: journal`(경로 1)로 compile된다. 그래서 두 경로를 한 Proposal·한 ChangeSet에 담는다.
- `rekey_node`(`path`, `baseFileHash`, `basis`, `reason`): `routes.rekey`가 가능한 파일에 새 key를 준다. key는 compile이 발급하고
  (`replace_node`의 새 key 다음, 경로 순) 결과는 `source: rekey` repair다. `--draft-out`은 그 대상에 `rekey_node`(`basis: source_explicit`)와
  비차단 질문을 쓰고 `targets[]`에 `rekey: {from, keptPaths}`를 더한다. `edited` 대상이면 `targets[].droppedEdits`와 질문이 버려질 편집을 적는다.
  그 편집을 지키려면 그 연산을 `replace_node`로 바꾼다. `routes.rekey`가 열린 파일의 `replace_node`도 새 key를 받는다(옛 key는 `keyAliases` 끝).
- repair Proposal은 repair 연산(`replace_*`·`discard_*`·`restore_journal_*`·`rekey_node`)만 담는다. 파일마다 연산 하나,
  restructuring·structuralSuggestions 불가. 일반 연산과 섞으면 거부한다.
- 시작 검사는 Apply와 같다. 대상 밖 깨진 레코드나 오류가 있으면 `project model is invalid: …`로 거부하고 `--draft-out FILE --all`을
  안내한다. 결과 모델은 전체 검사(`repaired model is invalid: …`)를 통과해야 한다.
- `compileInfo.repairs[]`: 연산마다 `opId`, `path`, `source`, `state`, `cause`, `errors`, `byteHash`, `size`, `revision`, `changes`(깨진
  파일 → 결과), `journalChanges`(저널 값 → 결과). JSON이 깨진 파일은 `excerpt`(디코더가 멈춘 곳 주변 240자)와 `excerptTruncated`.
  excerpt는 ChangeSet·저널에 들어가지 않는다.
- `--draft-out FILE`: 대상(`--all` 또는 이름)마다 연산 하나를 쓴 Proposal 초안을 만든다. 모델은 바꾸지 않는다. 경로 1이 가능한
  대상은 저널 값(`basis: source_explicit`)으로 채우고, 버려지는 외부 편집을 비차단 질문으로 적는다. 나머지는 깨진 파일의
  유효한 필드만 채우고(`basis: inferred`) 못 채운 필드를 질문에 적는다. 필수 필드가 빠지거나 파일을 읽을 수 없으면 차단 질문이고
  status는 `needs_clarification`이다. 빠진 값은 추측하지 않고 사람에게 받는다. `ambiguous` 대상의 질문은 후보마다 `--from` 명령과
  `inspan diff`를 주고, 후보의 관리 필드가 다르면 차단이다.
- `--from TX`: `--draft-out`과 대상 하나에만. 그 `ambiguous` 레코드를 후보 TX의 값으로 채우고 `basisTransactionId`를
  적는다(`basis: source_explicit`). 다른 후보는 비차단 질문에 적는다. 어느 후보를 쓸지는 사용자가 정한다.
- stdout: `{kind: repair_draft, status, proposalId, proposalPath, targets[{opId, path, entity, state, cause, transactionId,
  filledFrom: journal|file|empty, omittedFields, droppedEdits, excerpt, basisTransactionId}], next}`. `--out`·`--check`와 함께 쓰면 `INVALID_INPUT`이다.
  discard 대상은 `discard: true`, `recordId`, `keptPaths`를 더한다. 대상 거부는 경로 1과 같은 `targets[]` 형식이고 `problem`에 `no_route`가
  있다. 고칠 것이 없으면 파일을 쓰지 않는다.

### 변경 이력 조회

```bash
inspan log --limit 20 --offset 0
inspan log --node n_REPLACE_WITH_ACTUAL_ID
inspan log FEAT-001 --summary   # --node와 같다
inspan log --entity edge --target e_REPLACE_WITH_ACTUAL_ID
inspan log --entity config --target project
inspan log --summary
inspan log --ref JIRA-123
inspan trace chg_REPLACE_WITH_ACTUAL_ID
inspan trace chg_REPLACE_WITH_ACTUAL_ID --summary
inspan diff chg_REPLACE_WITH_ACTUAL_ID --entity node --target n_REPLACE_WITH_ACTUAL_ID
inspan diff chg_REPLACE_WITH_ACTUAL_ID --summary
```

`log`는 ChangeSet별 기록·실행 시도를 최신순으로 반환한다. entity는 node/edge/view/artifact/trash/config,
limit은 1–100, offset은 0 이상이다. `--node`와 `--entity/--target`은 함께 쓰지 않는다. 위치 인자 NODE는 `--node`와 같고, 둘이 다른 Node를 가리키면 `INVALID_INPUT`이다.
`matches`로 직접 연산·영향 후보·승인 대상·과거 참조·시도에 포함된 계획을 구분한다.
현재 삭제된 Edge·View도 조회하며 현재 그래프를 근거로 과거 연관성을 추측하지 않는다.
`--node`나 `--target`의 ID가 기록된 어느 변경에도 없고 현재 모델(휴지통·깨진 레코드 포함)에도 없으면 빈 결과 대신
`INVALID_INPUT`(`unknown <entity> <id>: not in the current model or in any recorded change`)이다. `diff --entity/--target`도 같다.
현재 모델에 있지만 기록된 변경이 없는 ID는 빈 결과다. `test-run show --change-set`의 없는 ChangeSet은 `trace`처럼 `UNKNOWN_CHANGESET`이다.
`log --ref REF`는 `externalRefs`(Proposal의 티켓·링크를 compile이 복사한 값)에 REF가 그대로 든 ChangeSet만 남기고 다른 필터와 함께 쓴다.
모든 항목에 `externalRefs`(없으면 `[]`)가 있다([티켓 연결](proposal-compiler.md#티켓-연결-externalrefs)).
중요 값을 바꾸지 않고 유지한 기록([important](#중요-값과-유지-기록-important))이 있으면 `log`는 `importantKept`(`--node`면 그 Node의 것,
`--entity`가 node가 아니면 없음)를 최신순으로 더한다. 항목은 `nodeId`·`key`·`path`·`value`·`why`와 `id`·`keptBy`·`keptByKind`·`keptAt`·
`terminal`(사람의 기록)·`asked`·`requestedChange`·`requestedValue`·`reason`·`refs`·`state`·`resolution`이다. 기록을 읽지 못하면
`importantKeptError`(오류 객체)를 싣고 ChangeSet 목록은 그대로다.

대량 등록 ChangeSet 하나가 수백 KB가 되므로 세 명령 모두 `--summary`가 있다. `log --summary`는 항목마다 `operations`·`impactNodeIds`
대신 `operationCount`·`operationCounts`(`entity.action` → 수)·`impactCount`를 둔다. `trace --summary`는 ChangeSet과 시도별 요청 사본의
`operations`를 같은 수로 바꾸고 원인·승인·검증·영향 근거는 그대로 둔다. `diff --summary`는 파일마다 ID·action·revision과
`changeCount`·`changedPaths`(바뀐 JSON Pointer)만 남기고 값·경로·해시를 빼며 `fileCount`·`fileCounts`를 더한다.
특정 파일의 값은 `diff --entity/--target`으로 읽는다.

`trace`는 기록된 원인·승인·영향·시도별 오류·검증 범위와 명시된 변경 연결을 보여준다. `trace`·`diff`에 ChangeSet ID 대신 Node ID나 key를 주면
`UNKNOWN_CHANGESET` 메시지가 그 Node의 ChangeSet을 나열하는 `inspan log --node KEY --summary`를 적는다.
`trace --route <nodeId>`는 영향 후보 하나의 기록된 전체 경로(hop과 Edge ID)를 `route`로 더한다. 후보가 아니면 `NOT_IMPACT_CANDIDATE`.
`diff`는 완료 저널의 실제 전후 데이터를 비교한다. 저널 없는 기록은 `available: false`와
이유를 반환하며 조회 자체는 성공(종료 코드 0)이다. 이력 조회는 모델·승인·복구 상태를
바꾸지 않고 미완료 트랜잭션이 있으면 차단된다. [History API와 근거의 한계](history.md)를 참고한다.

### 검색 색인용 내보내기: export

```bash
inspan export
inspan export --out design-feed.jsonl
inspan export --since tx_REPLACE_WITH_CURSOR --entity node,edge
```

`export`는 현재 Node·Edge·View를 JSON Lines로 낸다(검색 색인·RAG 저장소용, 읽기 전용, `READ_WAIT`). 줄마다 upsert, 삭제 tombstone,
erase 중 하나이고 마지막 줄이 `{"kind": "cursor", "cursor", "count"}`다. 다음 호출에 `--since <cursor>`를 주면 그 뒤에 완료 transaction이
쓴 레코드만 현재 상태로 나오고, 커서 뒤의 영구 소거는 내용 없는 erase 줄로 나온다. 없는 커서는 `UNKNOWN_CURSOR`(2)다.
`--entity`는 쉼표로 고른 종류만 낸다. `--out FILE`은 새 파일에 전부 쓰고 stdout에는 커서 줄(`outputPath` 포함) 하나만 낸다.
출력 형식은 JSON Lines 하나뿐이라 `--format`이 없고 `exitCode` 줄도 없다. 줄 형식은 [export](history.md#export--검색-색인rag용-json-lines)에 있다.
GUI의 문서 저장(`POST /api/export`, `gui/export.py`)과는 별개다.

### 기존 Git 커밋 연결

Git 실행 파일이 설치되어 있고 프로젝트가 이미 Git 작업 트리 안에 있을 때 사용한다.
`init`은 Git 저장소를 만들지 않으므로, Git 밖의 프로젝트에서는 `git status`가
`{"status": "not_available", "error": {"code": "NOT_GIT_WORKTREE"}}`를 종료 코드 0으로 반환한다.
`apply`가 끝난 실제 ChangeSet ID를 지정한다.

```bash
inspan git status
inspan git record chg_REPLACE_WITH_ACTUAL_ID --commit HEAD --actor "기록 주체"
inspan git links chg_REPLACE_WITH_ACTUAL_ID
inspan git links --node n_REPLACE_WITH_ACTUAL_ID
inspan trace chg_REPLACE_WITH_ACTUAL_ID --git
```

`record`는 쓰기 잠금 안에서 ref를 전체 커밋 ID로 고정하고 완료 transaction과 묶어 `git-links/`에 연결을 추가한다.
`actor`는 호출자가 제공한 이름이며 모델 승인이나 인증이 아니다.
`recorded`는 새 기록, `already_recorded`는 같은 연결의 기존 기록을 반환한다.

`links --node <Node ID>`는 그 Node를 편집하거나 영향으로 기록한 완료 ChangeSet과 연결 요약을 역조회하며,
한 ChangeSet의 `git-links/` 기록이 손상돼도 그 항목에만 `error`를 붙이고 나머지는 반환한다.
`trace --git`은 trace JSON에 `gitLinks` 요약을 덧붙인다(미완료 ChangeSet은 `HISTORY_UNAVAILABLE`).
`git status`의 `repositoryRootIsAncestor`·`lockTracked`와 `GIT_UNSAFE_REPOSITORY`는
[Git 계약](git-integration.md)에 있다.
`links`의 `record`는 당시 근거, `current`는 지금 확인한 결과다. `history.status`의 `matched`는
커밋 tree의 ChangeSet 이력 파일 blob ID가 완료 저널 바이트와 일치한다는 뜻이다.
앱·전체 모델 검증은 수행하지 않고 `implementation: not_checked`를 유지한다.
Git 미설치·객체 누락은 `not_available`로 구분하며 자동 fetch하지 않는다. `--git` 없는 `trace`·`log`는 Git을 읽지 않는다.

Core는 커밋·staging·push를 실행하지 않는다. 사용자가 기존 커밋을 선택하여 연결한다.
[API·저장 형식·삭제 후 조회·실패 처리](git-integration.md)를 참고한다.

### 병합 가드와 key 발급 방식

```bash
inspan guard install --project /path/to/my-project
inspan guard ci --project /path/to/my-project > .github/workflows/inspan-validate.yml
inspan hook git-post-merge --project .
inspan validate --fail-on error
inspan init my-project --key-scheme hashed
```

두 브랜치가 같은 레이어에 Node를 하나씩 만들면 둘 다 같은 다음 key를 받고, 병합 뒤 모든 Core 쓰기가 중복 key로 실패한다
([브랜치와 병합](git-integration.md#브랜치와-병합)). 고치는 방법은 [rekey](repair.md#중복-key-새-key-발급rekey)다. 아래는 모두 선택 기능이다.

- `guard install`: Git hook 둘을 만든다(`git rev-parse --git-path hooks` 아래, `core.hooksPath` 포함). `post-merge`는
  `inspan hook git-post-merge --project <저장소 루트 기준 앱 경로> || true`만 실행한다. `post-commit`은 새 커밋이 병합 커밋일 때만
  (`git rev-parse -q --verify HEAD^2`) 같은 명령을 실행한다. Git은 충돌로 멈춘 병합에 post-merge를 실행하지 않고, 충돌을 풀고
  `git commit`(`git merge --continue`)으로 끝낼 때 post-commit만 실행하기 때문이다. `inspan`이 PATH에 없으면 안내만 한다.
  rebase·cherry-pick은 어느 hook도 검사하지 않으므로 그 뒤에는 `inspan validate`를 실행한다.
  hook 파일은 없을 때만 실행 권한(0755)으로 만든다(`O_EXCL`). 같은 내용이거나 그 hook의 명령 줄을 이미 담은 파일은 `installed`
  (`changed: false`)다. 다른 파일·링크·디렉터리가 있으면 바꾸지 않고(없는 쪽은 만든다) `status: conflict`, 더할 줄을 적은 `instructions`,
  종료 코드 2다. `core.hooksPath`가 저장소(작업 트리나 Git 디렉터리) 밖을 가리키면 여러 저장소가 함께 쓰는 위치이므로
  아무것도 쓰지 않고 `conflict`이며, `instructions`가 그 위치와 hook마다 더할 줄을 적는다.
  `.inspan/cache/`가 추적되거나 저장소 `.gitignore`가 제외하지 않으면 `warnings`가 알린다(병합마다 그 파일이 충돌한다).
  Git 작업 트리 밖이면 `NOT_GIT_WORKTREE`(2).
  출력: `{kind: merge_guard, status, changed, hooks: [{event, path, command, status, changed}], ci: {path, command}, warnings, next,
  instructions?}`.
- `guard ci`: GitHub Actions 워크플로(`inspan validate --project <앱 경로> --fail-on error`)를 텍스트로 출력한다. 쓰지 않는다.
  managed 프로젝트(config `implementation.managed`)면 그 뒤에 머지 게이트 `inspan open-items --project <앱 경로> --fail-on merge --no-ledger`
  단계를 더한다(등록·연결되지 않은 코드, 고친 뒤 다시 관찰하지 않은 등록 파일, 실패한 테스트 실행, Core 밖 편집, 열린 충돌·사후 검토, 규칙 hit가 있는
  push·PR을 실패시킨다. 커밋한 편집의 낡은 관찰은 `code`만 알린다. `--no-ledger`라 체크아웃의 장부 파일에 따라 달라지지 않는다). 이때 체크아웃은
  `fetch-depth: 0`으로 전체 이력을 받는다: 설계 지연(`lag`)이 ChangeSet마다 직전 커밋을 읽기 때문이다. 키가 없으면 validate 단계뿐이다.
  `inspan init --preset loop`는 이 워크플로를 파일로 쓴다([시작 프리셋](#시작-프리셋)).
  앱 경로를 저장소 기준으로 계산하므로 Git 작업 트리 밖이면 `NOT_GIT_WORKTREE`(2)다.
  생성 워크플로의 설치 단계는 팀이 쓰는 wheel·checkout 경로에 맞춘다.
- `hook git-post-merge [--project P]`: 읽기 전용이며 늘 종료 코드 0이다. 구조 검증이 통과하면 아무것도 출력하지 않는다. 오류가 있으면
  처음 오류들을, 중복 key면 key마다 보유 파일과 할 일(`gets a new key`, 먼저 만들어 유지하는 `keeps it: created first`, 다른 보유 파일을
  고치면 유지되는 `keeps it: another holder is repaired`, 그 밖에는 상태)을, 중복 Artifact path면 파일마다 Artifact와 할 일
  (`keeps the file: created first`, `discarded: its bindings and units move`)을, 그리고 `inspan repair --check`의 묶음 명령
  (`inspan repair --all --out design/repair-<hash>.prepared.json`)과 승인·적용 한 줄(`inspan apply design/repair-<hash>.prepared.json --approve --approval design/repair-<hash>.approval.json`)을 stdout에 출력한다.
  `design/…`은 훅이 도는 저장소 루트 기준이다(앱이 하위 폴더면 `<앱 경로>/design/…`, [repair 명령의 경로](#repair)).
- `validate --fail-on`: [모델 조회](#모델-조회)를 본다.
- config `keyScheme`: `sequential`(기본, `DOM-001`의 다음 번호) 또는 `hashed`(레이어 접두어 + Node ID SHA-256의 앞 4자리 대문자 hex,
  `DOM-3F9A`. 쓰인 key면 한 자리씩 늘린다). 브랜치마다, 따로 compile한 Proposal마다 Node ID가 다르므로 hashed key는 거의 겹치지 않는다
  (병렬 묶음의 Proposal을 동시에 compile할 때도 이것을 쓴다). 바꾸면 그 뒤 새로 만드는 Node만
  따른다(`update_config` `/keyScheme`, 같은 Proposal의 `create_node`는 바뀐 값을 따른다). 기존 key는 그대로다. sequential 번호는 숫자로만 된
  key(숫자뿐인 hashed key 포함)의 최댓값 + 1이다.

### Node 삭제·휴지통 복원·완전 삭제

```bash
inspan delete n_REPLACE_WITH_ACTUAL_ID --out delete-prepared.json
inspan apply delete-prepared.json --approval delete-approval.json
inspan trash
inspan trash t_REPLACE_WITH_ACTUAL_ID
inspan restore t_REPLACE_WITH_ACTUAL_ID --out restore-prepared.json
inspan apply restore-prepared.json --approval restore-approval.json

inspan delete n_REPLACE_WITH_ACTUAL_ID --permanent --out erase-prepared.json
inspan apply erase-prepared.json --approval erase-approval.json
inspan erasure
inspan erasure --node n_REPLACE_WITH_ACTUAL_ID
inspan erasure er_REPLACE_WITH_ACTUAL_ID
inspan recover er_REPLACE_WITH_ACTUAL_ID
```

`delete`·`restore`는 준비 명령이다. 실제 승인 필요 여부는 준비 결과를 따르고, 필요 없을 때만
`--approval`을 생략한다. 참조가 남아 있으면 자동 삭제하지 않는다. `delete`는 compile이 참조 때문에 거부하면
`REFERENCES_REMAIN`(완전 삭제와 같은 코드)으로 바꿔 거부하고(현재 모델이 깨졌으면 그 거부가 먼저다), 메시지에 참조 수·앞 5개(`edge e_… /to`, `view v_… /sections/0/nodeIds/0`,
`artifact a_… /bindings/0/nodeId`)·`inspan references <id>`·정리 연산(`unlink_nodes`·`update_view`·`update_artifact`)을 적는다. 일반 삭제는 Proposal에서
참조 재배분을 함께 계획할 수 있으며(`delete_node`와 같은 Proposal), 완전 삭제는 참조 정리를 먼저 적용한 뒤 준비한다.
복원은 같은 ID·증가한 revision·draft로 수행하며 옛 연결을 자동 재생성하지 않는다.

`--permanent`는 Core 소유 과거 원문·Patch·복구 사본까지 제거하는 별도 불가역 요청이다.
repair 저널의 그 Node 항목도 지운다. 다른 Node의 repair before에 그 Node의 id·key가 남아 있으면 `UNSUPPORTED_OPERATION`이다.
현재 모델 또는 휴지통의 Node ID를 사용한다. 원본 입력·외부 내보내기·소스·Git·백업은
제거하지 않는다. `erasure`는 미완료 상태에서도 조회할 수 있으며 본문 없이 처리 경로·상태를
보여준다. `recover er_…`는 남은 삭제를 완료한다. 일반 `recover tx_…`의 이전 상태 복구와
구분한다. [정확한 범위와 이력·충돌 규칙](node-restructuring.md)을 먼저 확인한다.

### 영향 처리와 후속 검증 기록

```bash
inspan impact-review show chg_REPLACE_WITH_ACTUAL_ID
inspan impact-review prepare chg_REPLACE_WITH_ACTUAL_ID n_REPLACE_WITH_CANDIDATE_ID --out review.json
# 조회한 기준에 실제 assessment를 추가한다.
inspan impact-review record review.json
# 또는 파일 없이 플래그로 같은 기록을 남긴다.
inspan impact-review record --change-set chg_REPLACE_WITH_ACTUAL_ID --node n_REPLACE_WITH_CANDIDATE_ID --disposition no_change --reason "실제 판단 이유" --actor "실제 검토 주체" --actor-kind agent --evidence "확인한 자료" "확인 내용"
inspan trace chg_REPLACE_WITH_ACTUAL_ID --reviews
```

prepare/show는 읽기 전용이다. record는 별도 JSON 이력 하나를 추가하고 같은 요청을
재시도하면 already_recorded를 반환한다. 플래그 형식(`--change-set`·`--node`·`--disposition`·`--reason`·`--actor`·
`--actor-kind human|agent`·`--evidence REFERENCE DESCRIPTION` 필수, `--follow-up`·`--semantic`·`--implementation`·
`--semantic-evidence`·`--implementation-evidence`·`--track-artifacts` 선택)은 쓰기 gate 하나에서 prepare 기준에 assessment를
더해 파일 형식과 같은 검사로 같은 기록을 쓴다. 파일과 플래그를 함께 주거나, 둘 다 없거나, 필수 플래그가 빠지면
`INVALID_INPUT`이다. `open-items`가 내는 자리표시(`'<why>'`·`'<your name>'`·`'<what you checked>'` 등)를 그대로 둔 값도 `INVALID_INPUT`으로 거부한다. 최신 기록과 같은 기준·assessment면 `already_recorded`로 그 기록을 돌려준다([플래그로 기록](impact-review.md#플래그로-기록)).
`ai:`로 시작하는 `--actor`는 `--actor-kind`가 없으면 `agent`다. AI 결정 모드에서는 에이전트 행위자(파일의 `assessment.actor`, `finish --review`의
`--actor`도)를 `ai:<이름>`으로 맞추고(`claude` → `ai:claude`), 맞출 수 없는 이름은 `--actor ai:<name>`을 말하는 `INVALID_INPUT`이다.
`--track-artifacts`의 `no_change`는 범위에서 바이트가 바뀌지 않은 파일(이 ChangeSet이 등록하거나 바꾼 Node에 연결되지 않은 미관찰 파일, 마지막
관찰과 바이트가 같고 설계 문맥·등록만 바뀐 파일)을 같은 쓰기 gate에서 먼저 관찰하고 결과의 `observed[{artifactId, path, state}]`에 적는다.
바이트가 바뀐 파일과 이 변경의 미관찰 파일은 `STALE_OBSERVATION`이고, 그때는 아무것도 관찰하지 않는다([파일 범위](impact-review.md#플래그로-기록)).
그 오류는 `blocking[{artifactId, path, state}]`(기록해야 할 파일)과 `autoBaseline`(`no_change` 재시도가 스스로 관찰할 파일, 다른 처리 판단이면 빈 목록)을 함께 싣는다. 처리 판단은 승인이나 자동 수정이 아니며
의미·구현 결과는 근거 있는 보고로 구분한다. 설계 기준이 바뀌면 stale로 표시하고 다시
검토해야 한다. trace의 기존 보고서는 그대로 유지한다. 입력 형식·후속 ChangeSet 연결과
외부 코드 최신성의 한계는 [영향 처리 계약](impact-review.md)을 따른다.

### Artifact 관찰과 파일 버전

```bash
inspan artifact-observation record a_REPLACE_WITH_ACTUAL_ID
inspan artifact-observation show a_REPLACE_WITH_ACTUAL_ID
inspan artifact-observation record --state unobserved   # 묶음(여러 ID, --path glob, --state)
inspan artifact-observation record a_REPLACE_WITH_ACTUAL_ID --impact-review ir_REPLACE_WITH_ACTUAL_ID   # 설계만 바뀐 파일
inspan artifact-observation record a_REPLACE_WITH_ACTUAL_ID --reason "규칙 문구만 바뀌었고 이 파일은 한도 값을 읽지 않는다"
inspan impact-review prepare chg_REPLACE_WITH_ACTUAL_ID n_REPLACE_WITH_CANDIDATE_ID --track-artifacts --out review.json
```

Artifact 등록은 create_artifact/update_artifact/delete_artifact Proposal로 승인·Apply를
사용한다. 관찰 record는 파일을 해시해 별도 이력 한 파일을 바로 추가하고, 이미 current인 파일은 그대로 둔다.
reviews/와 artifact-observations/는 첫 기록 때 생성한다.
검토에는 준비된 artifactScope의 각 파일에 해당하는 관찰 ID를 artifactEvidence로 연결하고
실제 assessment를 추가한다. 빈 범위·파일 추적 없는 보고는 untracked이며 해시 판독은 테스트 실행이 아니다.
[정확한 필드·API·상태](artifacts.md)를 참고한다. 등록되지 않은 Artifact·읽을 수 없는 파일은 종료 코드 2,
show의 missing/changed 같은 정상 조회 상태는 종료 코드 0이다. `record`에 ID를 둘 이상 주거나 `--path`·`--state`를 주면
묶음으로 기록하고 `artifact_observation_batch_receipt`를 낸다. 필터로 고른 등록 중 관찰 이력을 읽을 수 없는 것은 `skipped`(`unreadable_history`)에 남는다. 기록하지 못한 파일이 있으면 그 파일만 빼고
나머지를 기록하며 종료 코드 1이다([묶음 계약](artifacts.md)).
마지막 관찰 뒤 바이트는 같고 설계 문맥이 바뀐 파일(`staleReasons`에 `design_context_changed`가 있고 `file_changed`가 없음.
등록 수정이 함께 있어도 같다)의 `record`는 `--impact-review <ir_id>`(저장된 검토 기록), `--test-run <tr_id>`(그 파일의 최신
관찰 뒤에 기록된 통과 실행) 또는 `--reason <text>`(4,000자까지, 자리표시 `<what you inspected>` 그대로는 거부) 중 하나를 받아 기록의
`designChange`에 둔다. 셋은 함께 쓸 수 없다(사용법 오류). 없으면
`DESIGN_CHANGE_UNACKNOWLEDGED`(종료 코드 2, 묶음이면 그 파일만 오류), 저장되지 않은 검토 ID는 `UNKNOWN_IMPACT_REVIEW`(묶음 전체 거부),
근거가 되지 않는 실행은 `TEST_RUN_NOT_EVIDENCE`(2)다. 바이트가 바뀐 파일, 첫 관찰,
이미 current인 파일에는 필요 없다([재관찰 계약](artifacts.md#설계만-바뀐-파일의-재관찰)).
마지막 관찰 뒤의 커밋이 확인되지 않은 바이트로 바꾼 파일은 바이트가 바뀌었어도 근거가 필요하다(`COMMITTED_OUTSIDE`(2),
[세션 밖 커밋](artifacts.md#세션-밖-커밋)). AI 결정 모드가 아닌 루프 모드(config `approval.deferReview`, 또는 Core가 세지 않는
`decider: ai`)에서 `--reason`은 `LOOP_REASON_REFUSED`(2)다. 이 규칙은 `apply|change --observe`, `finish`, `fix`에도 같다.
`record`가 기록한 파일에 binding된 Node에 [설계 지연](open-items.md#설계-지연lag)이 있으면 결과에 `designLag{status, nodes[{key, terms}], note}`가 붙는다
(`note`: `this observation does not clear lag on KEY, …: revise the Node by Proposal, or add content.x-notInCode [{term, why}] by Proposal`).
관찰과 그 근거(`--reason`·`--ai`·`--impact-review`·`--test-run`)는 지연을 지우지 않는다. 확인이 실패하면 이 키는 없고, 3초(`LAG_BUDGET_MS`, Git 읽기와 파일 읽기 모두)를 넘기면 그때까지 찾은 Node만 싣는다(`status: partial`).

AI 결정 모드(Core가 decider를 `ai`로 셈)에서는 `--ai <name> --reason <비교한 것> --evidence <참조> <보인 것>`(`--evidence`는
되풀이 가능)이 네 번째 근거인 AI 결정이다(`designChange.aiDecision`, [AI 결정](artifacts.md#ai-결정)). `record`, `finish`와 `fix`의
첫 호출이 받는다. 바깥 커밋과 설계만 바뀐 파일을 모두 인정한다. 실행 자신의 테스트 파일과 테스트가 검증하지 않는 파일도 포함된다.
`inspan decisions`에 kind `observation`으로 오른다. 예외: `--bind`가 있는 `finish` 첫 호출에서는 연결의 결정일 뿐 어떤 파일도 인정하지 않는다
([finish](#구현-마무리-finish)).

- `--ai`에 `--reason`이나 `--evidence`가 빠지면 `INVALID_INPUT`이고 `nextArgv`에 고친 명령이 실린다. `--ai` 없이 `--evidence`를 줘도
  `INVALID_INPUT`이다. 오류의 `nextArgv`는 늘 argv 줄의 목록이다(여기서는 줄 하나, `[["inspan", …]]`. 복구 오류와 같은 모양).
- AI 결정 모드에서 `--ai` 없는 `--reason`은 `INVALID_INPUT`이다. 메시지와 `nextArgv`의 줄은 같은 명령에 `--ai ai:<name>`과
  `--evidence <commit> <what it showed>`를 더한 줄이다.
- `apply|change --observe`는 AI 결정 모드에서도 `--test-run`만 받는다. `change`에서 `--reason`은 `--ai-decide`의 이유이고,
  `--ai-decide` 없이 주면 `INVALID_INPUT`이다. `apply --observe --reason`은 `INVALID_INPUT`이고, 메시지는 바깥 커밋이나 설계만 바뀐
  파일을 `artifact-observation record AID --ai ai:<name> --reason … --evidence …`로 기록하라고 말한다(`apply`에는 `--ai-decide`가 없다).
- person decider와 손으로 고친 decider에서 `--ai`는 `AI_DECIDES_OFF`(2)이고 아무것도 쓰지 않는다.

### 구현 마무리: finish

```bash
# 1) 코드·테스트를 쓴 뒤: 등록·binding·관찰, 다음 줄 출력
inspan finish chg_REPLACE_WITH_ACTUAL_ID [--bind src/a.mjs=ARC-001,follows:DOM-002] [--confirm-edge e_ID "이유"] [--reason "확인한 내용"]
# 2) 실제 테스트를 돌리고 같은 줄에서 기록·영향 검토·게이트
node --test tests/ > design/test.out 2>&1; inspan finish chg_REPLACE_WITH_ACTUAL_ID --ran $? --output design/test.out \
  --review NODE_KEY no_change "이유" --actor "실제 검토 주체" -- node --test tests/
```

`finish`는 managed 프로젝트의 구현 뒤 단계(연결 초안·제출, 관찰, 테스트 기록, 영향 검토, 게이트)를 두 번의 호출로 묶는다.
각 단계는 따로 실행할 때와 같은 Core 함수이고 승인·검사는 그대로다. Core는 테스트를 실행하지 않는다.
`finish`·`fix`의 `--` 뒤에는 실행한 테스트 명령과 그 옵션을 적는다. `--ran`·`--output` 등 Inspan 옵션은 `--` 앞에 둔다.
`finish`의 Inspan 옵션은 ChangeSet ID 앞뒤에 둘 수 있으며, Python 3.10 이상에서 같은 형식으로 해석한다.
검토가 끝난 설계의 상태 정리와 알려진 binding 변경을 첫 호출 전에 마친다. 설계 승격은 명시적 판단이며 아직 실행하지 않은 테스트의 통과를 뜻하지 않는다.

같은 구현 작업의 여러 ChangeSet을 실제 테스트 한 번으로 확인하려면 첫 호출에 `--include-change RELATED_CHG`를 반복한다.
주 ChangeSet과 명시한 ChangeSet들의 Node·테스트·파일 관찰 및 설계 해시를 실행 전에 고정한다. 살아 있는 변경 Node에는 confirmed `verifies` 연결이 필요하다.

```bash
inspan finish chg_REPLACE_WITH_ACTUAL_ID --include-change chg_REPLACE_WITH_RELATED_ID
# 첫 호출이 성공한 뒤 실제 테스트를 실행하고, 출력된 두 번째 호출로 기록한다.
node --test tests/ > design/test.out 2>&1; inspan finish chg_REPLACE_WITH_ACTUAL_ID --ran $? --output design/test.out -- node --test tests/
```

첫 호출의 `coveredChangeSets`와 두 번째 호출의 `testRun.coveredChangeSets`가 범위를 보인다. 두 번째 호출은 토큰의 범위를 자동으로 사용한다.
하나의 불변 test-run이 각 ChangeSet의 조회에 나타나며 정확히 같은 재시도는 같은 ID를 재사용한다.
실행 뒤 `--include-change`, 범위를 바꾸는 `--node`·`--test-file`, Edge 판단으로 검증 대상을 넓힐 수 없다. 관찰·파일·설계·binding·lifecycle이 달라지면
이전 출력으로 기록하지 못하며 준비와 실제 테스트를 다시 한다. 실패·0개 실행은 `failed`·`no_tests`로 남고, skip이 있으면 `INVALID_TEST_RUN`으로 기록을 거부한다. 단일 ChangeSet 흐름과 기존 기록은 그대로 읽는다.

- 첫 호출: 변경 범위 파일을 등록·연결한다(`--bind PATH=[REL:]KEY[,…]`, 관계 기본값은 테스트 코드 `verifies`, 그 밖 `implements`).
  이 ChangeSet이 건드리지 않은 Node라도 구현 레이어(`implementation.layers`)의 살아 있는 Node면 코드만 고친 연결로 묶는다
  (그 연산에 `forNodes`, 출력 `fixBindings[{path, key}]`, [artifacts](artifacts.md#코드만-고친-연결-fornodes)). 그 밖의 살아 있는 Node(테스트가
  확인하는 업무 규칙 등)는 이 호출의 AI 결정(`--ai`·`--reason`·`--evidence`, AI 결정 모드)이 있을 때만 묶는다: `forNodes`에 넣지만 범위를 주지
  않아(compile 경고 `fix_node_reviewed`) Balanced가 검토하고, 그 AI 결정이 승인해 같은 호출에서 적용한다(`fixBindings` 항목에 `reviewedNode: true`,
  텍스트 `binding: PATH -> KEY (a Node this ChangeSet did not change, …)`. 관찰·테스트 실행 범위는 넓히지 않는다). 결정이 없으면 아무것도 쓰지 않는
  `INVALID_INPUT`이고 `nextArgv[0]`은 그 Node만 뺀 같은 호출, AI 결정 모드면 `nextArgv[1]`은 AI 결정 단어를 더한 같은 호출이다.
  이 작업의 커밋이 바꾸지 않은 미등록 코드 파일(다른 세션이 쓰고 커밋한 테스트)도 `--bind`가 이름을 대면 `--file`처럼 초안에 넣어 등록한다
  (초안을 이름 댄 파일만으로 바꾸지 않는다. 거부 조건은 `--file`과 같고 메시지는 `--bind`를 든다).
  등록 파일에 conforming 관계(`follows`, `implements`, 관계를 생략한 기본값 `implements`)로 묶는 Node의 `deviates` binding이 있으면
  `fix`와 같이 더하지 않고 그 자리(같은 unit·nodePath)를 바꾼다. 한 인덱스는 한 번만 바꾼다. 출력 `replacedDeviates[{path, key, reviewed}]`,
  `fixBindings` 항목에는 `replaces: "deviates"`·`reviewed`가 붙고 텍스트는 `replaces deviates`를 보인다. 이 ChangeSet의 Node는 authored 범위라
  승인이 필요 없다. 범위 밖 Node(`forNodes`)는 [`fix`](#코드만-고치기-fix)와 같은 증거 규칙이다. 관찰과 바이트가 다르면 승인 없이 적용하고,
  관찰한 적 없는 파일은 `reviewed: true`(`fix_binding_reviewed`)이며 Balanced가 기존 binding 변경으로 검토한다(승인 4, loop 모드면 사후 검토).
  확장자로 코드가 아닌 `asset` 파일(로캘 사전, 이미지 등)은 `--bind PATH=REL:KEY`로 관계를 적어 이름을 대면 등록·연결한다(단위 스캔 없음,
  관계 없으면 `INVALID_INPUT`). 초안 범위를 이름 댄 파일로 좁히지 않는다. 미등록 generated·config·doc·숨김·third-party 파일과 제외 대상은 그대로
  거부한다(이미 등록된 파일은 역할과 상관없이 binding만 더한다). 그 확장자를 가진 파일이 등록되면 같은 확장자의 asset은 모두 코드로 본다([코드 판정](code-linking.md#구현-확인)).
  선언한 test 단위가 사라졌지만 그 테스트가 이름이 바뀐 경우(implementation-check 항목의 `renamedTo`: 본문이 같음 `same_body`, 같은 자리
  `same_position`, 본문이 비슷함 `similar_body`. [이름이 바뀐 테스트](code-linking.md#이름이-바뀐-테스트))는 같은 연결 Proposal에서
  그 단위 이름을 새 이름으로 바꾼다(`replace /units/<i>/name`, 그 파일의 연결 연산이 없으면 `basis: inferred` 연산 하나). 관찰보다 먼저 적용하므로
  두 번째 호출에 `test_unit_missing`도 `STALE_OBSERVATION`도 남지 않는다. 이름 바꾸기도 단위 변경이라 그 Proposal의 승인 경로를 탄다(Balanced는
  검토, Strict 레이어 binding은 승인. AI 결정 모드면 `decideArgv`. [Artifact 정책 범위](operation-approval.md#artifact-정책-범위)). 출력
  `unitRenames[{path, unitId, from, to, why, similarity?, bodyDiff?}]`(`similarity`·`bodyDiff`는 본문이 바뀐 경우만. `bodyDiff`는 바뀐 곳마다 한 줄인
  단어 단위 비교: 앞뒤 4단어, `[-지운 것-]`·`{+더한 것+}`, 바뀐 곳 최대 8줄·한 줄 240자, 나머지는 `… N more changes` 한 줄.
  [이름이 바뀐 테스트](code-linking.md#이름이-바뀐-테스트)), 텍스트
  `unit renamed: PATH: OLD -> NEW (same test body)` 또는 `(same position, body changed, similarity 0.96)`처럼 이유를 적고, 본문이 바뀌었으면 그 아래
  `  body: …` 줄로 `bodyDiff`를 보인다. `bodyDiff`가 잘렸거나(`… N more changes`, `…`로 끝난 줄) 비었으면 `  body: partial: compare the whole
  test (git diff PATH)` 줄이 붙고 노트와 멈춤 노트도 전체 테스트를 비교하라고 한다. 잘리지 않았으면 멈춘 출력만 보고 비교해 `decideArgv`를
  실행할 수 있다. 본문도 바뀐 이름 바꾸기가
  있으면 Proposal `summary`와 연산 `reason`이 그렇다고 적고, 승인에서 멈추면 노트가 그 테스트를 들며 `decideArgv`의 이유 자리가
  `<why; a renamed test body changed too: say how and why it is still the same test>`다. 후보가 여럿이면 바꾸지 않고 `test_unit_missing` 오류가
  남으며, 메시지가 후보 이름을 든다(`renameCandidates`).
  관찰 범위는 이 ChangeSet이 바꾼 Node와 `--bind`로 묶은 Node에 연결된 파일, 이 ChangeSet이 등록·변경한 파일, 실행할 테스트 코드, 그리고
  영향 후보에 연결된 파일 중 바이트가 바뀌었거나 관찰이 없는 파일이다. 영향 후보에만 연결되고 설계 문맥만 바뀐 파일은 관찰하지 않고
  `contextOnly{KEY: [경로]}`로 보여 준다(두 번째 호출의 `--review`가 관찰한다). `--reason`(또는 `--test-run <tr_id>`)은 마지막 관찰 뒤의
  커밋이 확인되지 않은 내용으로 바꾼 파일([세션 밖 커밋](artifacts.md#세션-밖-커밋))에만 필요하다. 없으면 아무것도 쓰지 않고
  `needs_reason`(1)과 그 파일의 `committed_outside` 항목을 낸다. AI 결정 모드가 아닌 루프 모드에서는 `--reason`을 `LOOP_REASON_REFUSED`(2)로 거부하고,
  `next`는 파일마다 `artifact-observation record <ID> --impact-review <IR>`와 `finish <chg> --test-run <TR>`이다. AI 결정 모드에서는
  `next`가 한 줄이다: 같은 첫 호출에 `--ai 'ai:<name>' --reason '<what you compared>' --evidence '<commit>' '<what it showed>'`를 더한 줄.
  설계만 바뀐 파일이 남아도 같다. 자리표시를 채워 실행하면 그 파일들에 AI 결정을 기록하고 `observed`로 간다.
  AI 결정(`--ai`)은 앞선 출력이 보인 파일만 인정한다: 멈춤(`committed_outside`, 설계만 바뀐 파일)이나 `unedited` 정보로 보인 파일과 그때 보인
  바깥 커밋을 `design/shown-finish-<chg8>.json`(`fix`는 `design/shown-fix-<id>.json`)에 적어 두고, 다음 호출의 `--ai`는 그 파일만 그 결정으로
  기록한다. 아직 보이지 않은 파일(또는 새 바깥 커밋)은 결정 없이 기록을 시도해 멈추고(`needs_reason`), 노트 `no stop showed these files yet …`와
  같은 AI 줄을 낸다. 그래서 `change`의 Next에 있는 첫 호출의 `--ai`가 연결이 없을 때도 보지 않은 바깥 커밋·손대지 않은 파일을 인정하지 않는다. 이 ChangeSet이 바꾼 Node 아래에서 바이트가 마지막
  관찰 그대로인 파일은 멈추지 않는다: `--reason`이 없으면 관찰하지 않고 `unedited[{kind: unedited_under_changed_design, artifactId, path,
  keys, line}]` 정보로 보여 준다(관찰은 stale로 남아 프로젝트 `open-items`에 보이고, 이 변경의 게이트에는 들지 않는다). 그중 실행할 테스트
  코드는 기록될 실행이 새 설계에 대한 확인이라는 Core 이유로 관찰한다. `--reason`을 주면 그 파일들에도 그 이유로 관찰을 기록한다.
  이 ChangeSet이 바꾼 Node(또는 `--bind` fix Node)에 연결됐지만 관찰한 적이 없는 `condition`(dead·stale) 파일은 첫 관찰을 baseline으로
  기록한다(이유 없음). 출력 `baselines[{artifactId, path, condition, line}]`, 텍스트 `baseline: … baseline only (stale: still a known gap …)`.
  토큰에는 넣지 않으며 게이트 밖이고 알려진 공백으로 남는다. 영향 검토의 파일 범위가 이 파일 때문에 막히지 않는다.
  토큰 `design/finish-<chg8>.json`에 관찰과 시각을 둔다.
  AI 결정 모드에서 `--bind`가 있거나 연결 Proposal이 생기는 첫 호출의 `--ai ai:<name> --reason … --evidence …`는 연결의 결정이다. 승인이 필요하고
  AI가 결정할 수 있으면 그 호출에서 승인·적용하고(`change --ai-decide`와 같다) 관찰과 토큰까지 간다(`bind.aiDecision{decisionId}`). 승인이
  필요 없거나 모든 `--bind`가 이미 있어 연결 Proposal이 없으면 결정을 기록하지 않는다. AI가 읽을 수 있었던 요청만 결정한다: 앞선 호출이 멈춘 요청과
  초안이 같거나 멈춘 적이 없는 첫 초안이어야 한다. 앞선 멈춤의 요청이 결정되지 않은 채 남았는데 초안이 달라졌으면(멈춘 뒤 코드가 바뀜) 노트 `no decision was
  recorded: this bind request differs from the one an earlier call stopped on …`, 멈춘 적 없는 초안에 본문도 바뀐 이름 바꾸기가 있으면 노트 `no
  decision was recorded: a renamed test body changed too …`와 함께 결정하지 않고 종료 4로 멈춘다(`decideArgv`는 같은 호출, 아래). 결정할 때
  본문도 바뀐 이름 바꾸기가 있으면 Core가 결정 근거 끝에 `RENAME_EVIDENCE`("inspan finish: renamed test units whose body
  changed") 항목 하나(파일·이전·새 이름·유사도)를 더한다(근거가 20개 미만일 때). 이 결정은 파일 관찰을 인정하지 않는다: `unedited` 파일은 정보로
  남고, 세션 밖 커밋이 바꾼 파일은 `needs_reason`으로 멈추며 노트 `the --ai of a call with --bind decides the bind only …`와 `--bind` 없는 같은
  첫 호출에 AI 결정을 더한 `next`를 낸다(그때는 모든 연결이 있다). 그 줄의 `--ai`가 그 파일들을 인정한다.
- 제안 Edge: 끝점이 이 ChangeSet의 Node인 제안 Edge(이 ChangeSet이 만든 것은 `createdHere: true`) 중 open-items가 AI 몫으로 두는 것(strict가 아닌 층,
  AI 결정 모드에서는 strict 층도)은 멈추지 않고 `deferredEdges{edges[{edgeId, label, createdHere, askWhenUnclear, line}], optional: true, line}`에 보인다
  (`inspan open-items --category edges`, GUI Review 탭). 결정은 선택이다: 변경을 마무리하는 일이 아니고 아무것도 기다리지 않으니 이 작업에 필요할 때만 정한다.
  텍스트는 `suggested Edges near this change: N (M created by this ChangeSet), optional, nothing waits on them: inspan open-items --category edges …`
  한 줄과, 이 ChangeSet이 만든 Edge와 `askWhenUnclear` Edge만 라벨 한 줄씩이다(이 ChangeSet이 만든 Edge가 있으면 정하는 방법을 그 줄 끝에 적고,
  `askWhenUnclear`는 `ask the person when unclear`를 붙인다).
  JSON의 `deferredEdges`는 모든 Edge를 싣는다.
  정하려면 `--confirm-edge|--reject-edge EDGE 이유`를 더한다. 공유 범위가 없으면 첫 호출이나 `--ran`에, `--include-change`를 썼으면 첫 호출에만 받는다. 사람 결정 모드의 strict 층 Edge는 목록에 없고 `--confirm-edge`도 거부한다.
  결정은 별도 Proposal(`design/finish-<chg8>-edges-<n>`, proposalId는 연산의 해시를 단다)로 `--observe`와 함께 제출된다.
  AI 결정 모드에서는 같은 호출에 `--ai ai:<name> --reason … --evidence …`를 주면 그 AI 결정이 요청을 승인해 그 호출에서 적용한다(`change --ai-decide`와 같다.
  첫 호출에서는 바이트가 그대로인 `unedited` 파일을 그 결정으로 관찰하지 않고 정보로 남긴다). 승인이 필요한데 승인이 없으면 prepare만 한 채
  `waitingOnPerson[{changeSetId, stage, next}]`에 사람의 apply 줄(`--observe` 포함)을 두고 계속한다. AI가 결정할 수 있는 요청이면 그 항목의 `decideArgv`가
  같은 finish 호출에 AI 결정 단어를 더한 줄이다(한 번에 기록·적용. 텍스트 `AI decision (AI decision mode, optional): …`). 대기 중인 Edge 결정은
  `blockedOn`에 들지 않는다. 앞선 멈춤 뒤 승인 파일이 그 prepared 요청을 승인한 이 변경의 Edge 요청(AI 결정이든 사람의 승인이든)은 다음 finish 호출이
  플래그 없이도 적용한다(`edges`, 노트 `… (edges) applied`). `--ran`에서 적용하면 Edge 근처 파일이 새 설계로 다시 관찰되므로, 토큰의 관찰 중 같은 바이트로
  다시 기록된 것은 그 관찰로 옮기고(토큰 시각은 그대로) 그다음 실행을 기록한다. 토큰의 파일이 바뀌었으면 아무것도 정하지 않는다(실행은 `STALE_OBSERVATION`).
  `--ran`에서 `--ai`·`--reason`·`--evidence`는 Edge 플래그와 함께일 때만 받는다. 이미 그 상태인 Edge를 다시 주면, 그 상태를 정한 Edge 결정 ChangeSet의 파일을 Core가 결정 이유로 관찰한다
  ([재관찰 계약](artifacts.md#설계만-바뀐-파일의-재관찰)). 제안 Edge의 확정은 Node 내용을 바꾸지 않아 그 source만 영향 후보로 만든다([Compiler](proposal-compiler.md)의 `confirmation_only`). 그 검토는 `finish`가 출력하는 `--review <Edge ChangeSet>:<KEY>` 줄로 기록한다.
- 두 번째 호출(`--ran EXIT_CODE`, `--output FILE` 또는 `--passed/--failed/--skipped`, `-- <명령>`): 공유 범위가 없을 때만 두 호출 사이에 등록만 바뀐
  토큰 관찰을 옮긴다(`artifact_observation.carry_observations`). 바이트와 설계 문맥은 그대로이고 Artifact 기록만 바뀐 파일(예: 사이에 적용한
  test 단위 이름 바꾸기, 오래된 이유 `artifact_changed`뿐)은 같은 바이트로 다시 관찰하고, 같은 바이트의 current 관찰이 뒤에 기록된 파일은 그 관찰로
  옮긴다. 토큰을 다시 쓰고 노트 `observed again with the same bytes: …`를 단다. 그 밖에 관찰이 current가 아니면
  `STALE_OBSERVATION`(두 호출을 다시). `inspan fix --ran`도 같다. 개수는 `--output`에 든 node:test·pytest·unittest·vitest·Jest 요약(ANSI 색은 무시)을 모두 더해 읽는다.
  한 명령이 웹 vitest와 모바일 node:test를 함께 돌리면 두 요약의 합이다. 요약이 없거나 하나라도 합계가 맞지 않으면 추측하지 않고 플래그를
  요구한다(`INVALID_TEST_RUN`). `--failed-test NAME`(반복, 200개까지, 각 500자까지)은 러너가 보고한 실패 테스트 이름을 기록의
  `summary.failures`에 넣는다. 출력에서 뽑지 않으며 `--ran 0`과 함께 주면 `INVALID_TEST_RUN`이다. 이 ChangeSet이 바꾼 Node와
  `--bind`로 묶은 Node를 confirmed `verifies`로 잇는 테스트 코드가 없으면(`--node`·`--test-file` 없이) 실행을 기록하지 않고
  `testRun{status: not_recorded, why, exitCode}`와 `unverified: …` 노트를 남긴다. 기록하면 `testRun.status`는 `recorded`다.
  `--review [CHG:]KEY DISPOSITION 이유`는 그 후보에 연결된 파일을 `impact review KEY (DISPOSITION): 이유`로 먼저 관찰하고 테스트 실행을
  근거로 영향 검토를 기록한다(실행이 없으면 근거는 `session_reported_command`, 구현 검증은 `unverified`. `addressed`는 `impact-review record --follow-up`).
  검토가 `STALE_OBSERVATION`이면 `reviews[].error`에 `blocking`·`autoBaseline`이 실리고, 텍스트는 `blocking` 파일만
  `record: inspan artifact-observation record <id>` 줄로 준다(`autoBaseline`은 `no_change` 재시도가 스스로 관찰한다).
  `--review` 줄은 이 finish의 ChangeSet(이 ChangeSet, `--include-change`로 포함한 ChangeSet, bind·Edge ChangeSet)의 후보만 낸다.
  토큰이 없으면(첫 호출이 아직 관찰하지 않음, 예: 연결 Proposal이 종료 4로 멈춘 뒤 바로 `--ran`) `INVALID_INPUT`이고, 메시지와 `nextArgv`가
  실행할 첫 호출 한 줄을 준다: 아직 적용되지 않은 가장 최근 연결 Proposal이 있으면 그 binding을 `--bind PATH=REL:KEY[,…]`로, AI 결정 모드에서
  그 요청에 승인 파일이 없으면 AI 결정 단어를 붙인다. 그 첫 호출 뒤 테스트를 다시 돌리고 `--ran`을 실행한다(토큰 전 출력은 받지 않는다).
- 게이트: `scopeGate`는 `open-items`에서 이 변경 범위의 항목(이 finish의 ChangeSet, 관찰·연결한 파일, 바꾼 Node, 영향 후보 파일)만 본다.
  `lag` 항목은 바꾼 Node, 범위 파일에 binding된 Node, `lastSeenPaths`가 범위 파일과 겹치는 것이 범위이고, 줄은
  `revise KEY by Proposal, or add content.x-notInCode [{term, why}] by Proposal`이다([작업 범위](open-items.md#작업-범위로-나누기finishfix)).
  `docs` 항목은 View Node를 바꿨거나 그 문서가 범위 파일·Artifact인 것이 범위다: 바꾼 Node의 생성 문서를 `render --doc`으로 다시 쓸 때까지 `done`이 아니다.
  프로젝트 전체 판정은 `projectGate`(루프 게이트 `open-items --fail-on loop`와 같음), 범위 밖 개수는 `elsewhere{category: n}`에
  따로 두고 `done`을 막지 않는다. 텍스트의 `elsewhere:` 줄은 제안 Edge(`edges`)를 빼고 센다(JSON은 그대로). 사람이 확인하지 않은 AI 결정이 있으면 open-items `decisions` 범주의 `reportLine`을 `decisionsReport`로 싣고
  텍스트는 `Report (one line, as is): …`다(`context`와 같은 줄. 확인(`decisions ack`)은 사람만 한다). `done`이면 `inspan rules --check --changed`와 같은
  검사를 한 번 돌려 `ruleCheck{status, line, files?, hits?, candidates?, introduced?}`로 한 줄 요약한다(`status`: 규칙에 검사가 없으면 `no_checks`,
  후보 없음 `clean`, 후보 있음 `candidates`, Git 밖 등으로 못 하면 `not_checked`). 후보는 보고할 것이고 `done`을 바꾸지 않는다. `fix`도 같다.
  제안 Edge와 장부 질문은 범위에 들지 않는다. 토큰이 관찰하지 않은 파일 중 바뀐 설계 아래 바이트가
  그대로인 파일과 `condition`(dead·stale)이 있는 파일(첫 호출은 관찰 기록이 없을 때 baseline만 남김)도 범위 밖이고, 관찰이 current가 아니면
  `unedited` 정보(`conditioned`는 `kind: conditioned`)로 보인다. `check.thirdParty`가 있으면 텍스트에 `info: n third-party path(s) changed
  (node_modules): not checked` 한 줄이 붙는다.
- 첫 호출 `status`: `observed`(0, `next`에 테스트 줄), `needs_binding`(1, 연결할 Node를 모르거나 코드·테스트 코드가 빠진 Node가 남음. `left`에 전부,
  `next`에 플래그를 모은 한 줄. 코드가 빠진 Node마다 `--bind <file>=KEY` 자리표시를 붙인다: L5 Node는 `<file>=follows:KEY`, 테스트 코드가 빠진 명세는
  `<test file>=KEY`. 노트가 Node마다 층·type과 그 자리표시를 적는다. 같은 파일을 이름 댄 `--bind` 여럿은 한 값으로 합쳐지므로(같은 선택은 한 번)
  자리표시에 이미 `--bind`에 있는 파일을 넣어도 그대로 실행된다. AI 결정 모드면 그 줄 끝에 이 호출의 `--ai`·`--reason`·`--evidence`(없으면
  자리표시 `--ai ai:<name> --reason <why> --evidence …`)를 붙여, 승인이 필요한 연결을 그 호출에서 결정한다. 아무것도 쓰지 않음),
  `needs_reason`·`observe_failed`(1). 첫 호출은 `observed`일 때만 0이므로 `inspan finish <chg> --bind … && { <테스트> > design/test.out 2>&1;
  inspan finish <chg> --ran $? --output design/test.out -- <테스트>; }` 한 줄이 멈춤(1·4)에서 테스트를 돌리지 않는다. 첫 호출이 멈추면(0이 아님)
  텍스트의 `decideArgv`(같은 호출)와 첫 호출을 다시 하는 `next` 줄(`inspan finish <chg> …`, `--ran`·`--review` 없음)에도 같은 체인을 붙인다.
  JSON의 `decideArgv`·`next`·`nextArgv`는 체인 없는 그 호출이다. 영향 후보 검토는 첫 호출이나 `--ran`이 후보를 보인 뒤 체인 밖에서
  `inspan finish <chg> --review [chg:]KEY …` 단독 호출로 기록한다.
  두 번째 호출: `done`(0, 확인 `complete`·`scopeGate` 통과·범위 안 AI 항목 없음·테스트 통과, 또는 기록 없음이고 종료 코드 0) 또는 `open`(1, `left`·`next`에 할 일).
  연결 Proposal이 승인에서 멈추면 4이고, `notes`는 그때까지 한 일(적용된 bind ChangeSet, 기록한 관찰 수, 토큰 미작성)을 말한다.
  그 요청을 [AI 결정 모드](#ai-결정-모드-config-ai-decides-decisions)에서 AI가 결정할 수 있으면(`change` 결과의 `aiDecidable`)
  `finish` 결과의 `decideArgv`는 같은 첫 호출에 `--ai ai:<name> --reason <why> --evidence <what you checked> <what it showed>`를 더한 줄이고
  `decideSameCall: true`가 붙는다. 그 한 호출이 결정을 기록하고 요청을 적용한 뒤 관찰까지 간다. 멈춘 뒤 코드가 바뀌어 초안이 달라졌으면 결정하지 않고
  새 요청으로 다시 멈춘다(위). 노트는 "an AI decision may approve it (AI
  decision mode)"로 시작하고, 텍스트는 `decide (AI decision mode) with this call (it records the decision, applies the request and goes on):`
  아래에 그 줄, 그 뒤에 사람의 `next`를 보인다. `fix`의 `decideArgv`는 `inspan approve <prepared> --ai ai:<name> --reason <why> --evidence …
  --out <이름>.approval.json`, `applyArgv`는 `inspan apply <prepared> --approval <이름>.approval.json`이고, AI는 `decideArgv`를 실행한 뒤
  같은 명령을 다시 실행한다. `finish`도 그 승인 파일이 있으면 다음 첫 호출이 적용한다. decider `person`에서는 "a person must approve this
  change first" 노트와 `next`뿐이다.
- 다시 실행할 때의 연결·Edge Proposal: 초안의 `operations`가 같고 ChangeSet이 커밋되지 않은 가장 최근 `design/<stem>-N.proposal.json`
  (finish `finish-<chg8>-bind`·`-edges`, fix `fix-<id>-bind`)을 다시 쓴다. 그 `<stem>-N.approval.json`이 같은 이름의 prepared 요청의
  `requestHash`를 승인했으면(AI 결정 `approvedVia: ai_decision`, 또는 사람의 승인) `inspan apply <prepared> --approval <파일>`과 같은
  Core 호출로 적용하고 이어 간다. 승인 파일이 없으면 `change --replace`로 그 파일을 다시 준비한다(다시 종료 4). 초안이 다르면
  `N+1`이다. 승인 파일이 다른 `requestHash`를 담았거나(낡은 결정, 거부 기록) 승인한 요청이 지금 모델에서 다시 만들어지지 않으면
  (`PRECONDITION_CONFLICT`) 그 파일은 덮어쓰지 않고 `N+1`로 다시 준비한다.
- `approval.deferReview`로 승인 없이 적용된 연결·Edge 변경은 `deferred[{changeSetId, stage, reasons}]`와 `notes` 한 줄로 알리고, 텍스트 출력은
  `review deferred: …` 줄이다. 호스트 AI는 이 ID와 이유를 handoff에 적는다([사후 검토](operation-approval.md#사후-검토-loop-모드)).
- 모든 결과에 `nextArgv`가 `next`와 같은 순서로 붙는다: 줄마다 `{argv, placeholders?, before?}`. `placeholders`는 바꿔 넣을 `<…>` 단어,
  `before`는 테스트 줄의 셸 부분(`<your test command> > design/test.out 2>&1`)이고 `argv`에서 `$?`는 `<exit code>`다.
- 모든 결과에 `blockedOn`과 `humanItems`가 붙는다(`fix`도 같다). `blockedOn`은 `done`이 아닌 이유를 모두, 이 순서로 담는다:
  `implementation_check`(`check.status`가 `complete`가 아님, `finish`만), `scope_gate`(`scopeGate` 실패), `ai_work`(`left`에 `owner: ai` 항목,
  첫 호출의 `needs_binding`·`needs_reason`·`observe_failed`), `review_errors`(`--review` 오류), `test_run`(실행이 통과로 기록되지 않음. 첫 호출은
  테스트 전이므로 늘 있다), `ai_decision`(AI 결정 모드에서 AI가 결정할 수 있는 연결 Proposal이 기다림(4, 결과에 `decideArgv`).
  `change`의 `blockedOn`과 같은 이름), `approval`(연결 Proposal이 사람의 승인을 기다림, 4). `waitingOnPerson`의 Edge 결정은 선택이라 들지 않는다.
  `done`이면 `[]`이다. `humanItems`는 `left`의 `owner: human` 항목
  수이며 `done`을 막지 않는다. `done`·`status` 판정은 이 목록과 무관하게 위와 같다.
- 컴파일·prepare만 되고 적용되지 않은 ChangeSet(`<앱>/design/`이나 바로 아래 폴더에 그 ChangeSet의 `prepared_apply` 파일이 있음)을 주면
  `finish`와 `implementation-check`는 `UNKNOWN_CHANGESET` 대신 `CHANGESET_PENDING_APPROVAL`(2)로 거부한다. 오류에 `prepared`(그 파일),
  `owner: "human"`, `next`(사람이 자기 터미널에서 실행할 `inspan apply PREPARED --approve --approval FILE` 한 줄), `then`(적용 뒤 다시 실행할 명령)이 실린다.
  그 요청의 `approvalRequirement.aiDecision.decidable`이 참(AI 결정 모드)이면 `owner: "ai"`이고 `decideArgv`(`inspan approve PREPARED --ai ai:<name>
  --reason <why> --evidence … --out FILE`)와 `applyArgv`(`inspan apply PREPARED --approval FILE`)도 실리며, 메시지는 AI가 그 둘과 `then`을
  차례로 실행하라고 말한다. `next`는 증거가 결정하지 못할 때 사람에게 넘길 줄로 남는다. 요청이 중요 값을 깨면
  (`importantChanges`, AI는 결정하지 않는다) `owner: "human"`에 `personArgv`(대화에서 동의한 사람의 이름과 말을 기록하는 `approve --non-interactive` 줄)와
  `applyArgv`가 실리고, 메시지는 사람에게 대화로 묻고 동의한 뒤에만 그 줄, `applyArgv`, `then`을 실행하라고 말한다.
  그 요청의 `approvalRequirement.required`가 `false`(승인이 필요 없거나 사후 검토로 미뤄짐)면 대신 `CHANGESET_NOT_APPLIED`(2)이고,
  `owner: "ai"`, `next`는 AI가 바로 실행할 `inspan apply PREPARED` 한 줄이다.

### 코드만 고치기: fix

```bash
# 1) 설계가 이미 맞는 버그를 고친 뒤: 고친 파일 연결·관찰, 다음 줄 출력
inspan fix --why "버그와 원인" [--file src/a.mjs] [--bind tests/a.test.mjs=ARC-012] [--reason "확인한 내용"]
# 2) 테스트를 돌리고 기록·게이트
node --test tests/ > design/test.out 2>&1; inspan fix --ran $? --output design/test.out --token design/fix-1a2b3c4d.json -- node --test tests/
```

`fix`는 설계 ChangeSet 없이 코드만 고친 작업을 `finish`와 같은 두 번의 호출로 마무리한다.

- 첫 호출: 대상은 `--file`(없으면 Git이 보는 변경 파일 중 코드·등록 파일; Git 밖이면 `--file` 필수)과 `--bind` 경로다. confirmed binding이 있는
  등록 파일은 그 Node들이 fix 범위가 되고 ChangeSet을 만들지 않는다. 미등록이거나 confirmed binding이 없는 파일은 `--bind PATH=[REL:]KEY`가
  필요하다(없으면 `needs_binding`(1), 아무것도 쓰지 않음). `--bind` 대상은 구현 레이어의 살아 있는 Node이고, `basis: authored`·`forNodes`인
  Artifact 연산 하나의 Proposal(`design/fix-<id8>-bind-<n>.proposal.json`, `summary`는 `--why` 앞에 "inspan fix: "를 붙인 문장)로 `--observe`와 함께 제출된다.
  등록됐고 관찰과 바이트가 같은 파일은 `FIX_FILE_UNWRITTEN`(2)이다. `--bind PATH=follows:KEY`(또는 `implements:KEY`)는 그 파일에
  KEY의 `deviates` binding이 있으면 새 binding을 더하지 않고 그 자리(같은 unit·nodePath)를 바꾼다(`fixBindings`의 그 항목에
  `replaces: "deviates"`, binding `reason`에 옛 deviates 이유를 남김). 고친 파일이라 `forNodes` 범위 안이므로 Balanced는 다른 authored binding처럼
  승인 없이 적용한다([승인 규칙](operation-approval.md)). 대상 파일 중 HEAD 이후 이름이 바뀐 테스트의 test 단위는
  `finish`와 같이 같은 Proposal에서 이름을 바꾼다(`unitRenames`, 이유와 노트도 같다. 단위 변경이라 그 Proposal은 승인을 받는다). 그 뒤 대상 파일과 fix Node의 테스트 코드를 관찰하고
  토큰 `design/fix-<id8>.json`(`id8`은 대상 경로의 해시)을 쓴다. `committed_outside`, `--reason`, AI 결정 모드의 `--ai`·`--evidence`와 한 줄 `next`,
  바뀐 설계 아래 바이트가 그대로인 파일의 `unedited` 정보(토큰의 `unedited`. 두 번째 호출 때도 바이트가 그대로인 파일만 게이트 밖)는 `finish`와 같다.
- 두 번째 호출(`--ran`, `--output` 또는 개수 플래그, `--token`(그 폴더에 하나뿐이면 생략), `-- <명령>`): 관찰이 current인지 보고 실행을
  `changeSetId` 없이 기록한다(`nodeIds`는 fix Node 중 confirmed `verifies` 테스트 코드가 있는 것, `note`는 `--why` 앞에 "inspan fix: "를 붙인 문장). 테스트 코드가
  없으면 `testRun.status: not_recorded`와 `unverified: …` 노트다. 게이트는 고친 파일과 bind ChangeSet의 `open-items` 항목만 본다(`scopeGate`;
  `projectGate`·`elsewhere`는 따로). 고친 파일에 binding된 Node의 설계 지연(`lag`)도 범위다. `--why`는 지연을 지우지 않으므로, 그 때문에 범위 게이트가
  실패하면 `notes`에 `design lag on its Nodes: … --why does not clear that; revise each Node by Proposal, or add content.x-notInCode [{term, why}] …`(`fix.LAG_NOTE`)가 붙는다.
  고친 파일에 손편집한 생성 문서가 있어 `docs`로 실패하면 `fix.DOCS_NOTE`(편집 내용을 Proposal로 Node에 옮긴 뒤 `render --doc`)가 붙는다.
- `status`: 첫 호출은 `observed`(0)·`needs_binding`·`needs_reason`·`observe_failed`(1)·연결 승인 대기(4), 두 번째 호출은 `done`(0)·`open`(1).
  결과는 `kind: fix_result`이고 `nextArgv`·`blockedOn`·`humanItems`는 `finish`와 같다(`implementation_check`는 없다).

## 제안부터 적용까지

Modeling Agent가 기존 Proposal Schema에 맞춘 JSON을 생성한 뒤 실행한다.
아래 명령은 사용자가 검토한 실제 프로젝트의 Proposal을 전제로 한다.

```bash
inspan compile proposal.json --out plan.json
inspan prepare plan.json --out prepared.json
# prepared.json의 변경 내용·영향·정책·requestHash를 실제 승인자가 검토한다.
inspan approve prepared.json --by "실제 승인자" --out approval.json
inspan apply prepared.json --approval approval.json
inspan validate
```

`compile` 출력은 `{changeSet, compileInfo}`이고, `prepare`는 이 전체 출력
또는 ChangeSet 객체를 받는다. suggested Edge로만 닿는 Node는 `compileInfo.suggestedOnly`(`[{nodeId, viaEdgeIds}]`)에 모두
담고 `compileInfo.warnings`에는 개수 한 줄만 둔다. Proposal 연산의 선택 `sourceRefs`는 ChangeSet 연산에 그대로 옮겨진다. 두 명령은 JSON 모델을 수정하지 않는다.
`--out`은 **부모가 이미 있는 새 파일**만 허용하고, 기존 파일·심볼릭 링크·공식 모델 내부·
잠금 파일을 덮어쓰지 않는다. 기록 실패 시 해당 출력 파일은 불완전할 수 있으므로 사용하지 말고
다른 새 파일명으로 다시 생성한다. 공식 모델은 바뀌지 않는다.
compile·prepare는 기존 파일·없는 부모·보호 경로인 `--out`을 계산 **전에** `OUTPUT_WRITE_FAILED`로 거부하고 stdout에는
아무것도 내지 않는다(스크립트가 stdout의 새 계획을 디스크의 옛 계획으로 착각하지 않게). 기존 파일이면 메시지가 `--replace`를 안내한다.
`--replace`는 `--out`의 기존 **일반 파일**을 같은 폴더의 임시 파일로 쓴 뒤 원자적으로 바꾼다(충돌 후 같은 파일명으로 다시
만들 때). 심볼릭 링크·폴더·공식 모델 내부·`.git`은 계속 거부하고 `--out` 없는 `--replace`는 `INVALID_INPUT`이다. 기본은 거부다.
prepared 요청의 `impactAnalysis`(후보별 원인, 전파하지 않은 변경)와 `approvalRequirement.requiredBy`(승인을 요구한 규칙)는
[Apply 승인 평가](apply-engine.md#balanced의-자동-적용-기준)를 따른다. `compileInfo.impactAnalysis`도 같은 구조다.
셸의 `>` 리다이렉션에는 CLI의 출력 경로 보호가 적용되지 않으므로 `--out`을 권장한다.

실제 승인 기록은 다음 계약을 따른다.

```json
{
  "status": "approved",
  "requestHash": "검토한 prepared.json의 requestHash",
  "approvedBy": "실제 승인자",
  "approvedAt": "2026-10-21T12:00:00Z"
}
```

이 템플릿은 실제 승인 자체가 아니다. CLI는 사람의 명시적 결정 없이 승인을 만들지 않으며
`--yes` 같은 생략 옵션도 없다. 아래 `approve`도 사람이 직접 입력해야 하고, `--non-interactive`
역시 사람이 명시적으로 타이핑하는 옵션이지 AI 호스트가 대신 쓰는 옵션이 아니다. 예외는 중요 값(`x-important`)을 깨는
요청의 사람 줄이다: AI 호스트가 대화에서 묻고 사람이 동의한 뒤에만 그 이름과 말(`--by`, `--reason`)로 기록한다.

`inspan approve <prepared.json> --by <이름> --out approval.json`은 사람의 결정을 이 형식으로 기록한다.
터미널(stdin·stderr가 TTY)에서는 requestHash 앞 8자리, 쉬운 요약, 세부 줄(`Details:` 아래 작업·정책·영향 후보 수)을
보여주고 `yes <앞 8자리>`를 그대로 입력해야 한다. 쉬운 요약은 승인하는 사람이 읽는 부분이다.

- Proposal의 이유(요약), 작업 종류별 수.
- 작업마다 한 줄(30줄까지, 나머지는 「외 N개」): Node는 키와 제목(새 Node는 제안된 키·제목·층·요약), 제목·요약은 앞 → 뒤, 바뀌는
  content 항목. 관계는 `PRD-002 "마감일 표시" → PRD-001 "할 일 기록" — 기댐 (depends_on)` 같은 문장.
- 승인이 필요한 이유(엄격 모드 층, Balanced 사유, 위험 표시, 설정의 작업 목록, 수리), 영향 후보 Node 수.

Node 이름은 지금 모델에서 읽는다(`approve`는 요청의 `projectRoot`, `apply --approve`는 `--project`). 모델을 못 읽으면 ID를 보인다.
모델 글자의 제어 문자는 공백으로 보인다. 언어는 `INSPAN_LANG`, `LC_ALL`, `LC_MESSAGES`, `LANG` 중 처음 설정된 값이 `ko`로
시작하면 한국어, 아니면 영어다(예: `INSPAN_LANG=ko inspan approve …`). 다른 입력은 `APPROVAL_NOT_CONFIRMED`로
아무것도 기록하지 않는다. 터미널이 아니면(AI 호스트의 셸 도구, 파이프) `NON_INTERACTIVE_APPROVAL`로
거부하며, 명시적인 `--non-interactive`를 줄 때만 기록한다. 이 오류 문구는 사람이 자기 터미널에서 실행할 `inspan approve` 줄과
`inspan gui` 승인만 안내하고 `--non-interactive`는 권하지 않는다(중요 값을 깨는 요청이면 대화에서 묻고 동의를 기록하는 사람 줄을
보인다). repair 요청(깨진 레코드 복구)은 `--non-interactive`를 주거나
터미널이 아니면 `NON_INTERACTIVE_APPROVAL`로 거부한다. 프롬프트는 repair마다 경로·상태·원인·바이트 해시·크기·바뀌는 필드 수와,
깨진 파일·저널 값 대비 바뀌는 필드(`vs file`, `vs journal`. lifecycle·status 같은 짧은 값은 전→후), 버려지는 외부 편집을 보인다.
Apply도 repair 요청에는 `approvedVia: interactive_tty` 승인만 받는다. 사고 방지 장치이지 증명은 아니다. 기록에는 `approvedVia`가
`interactive_tty` 또는 `non_interactive`(GUI 승인 대기 패널이면 `gui`)로 남고 apply가 ChangeSet·이력에 그대로 보존하므로
`trace`에서 사람이 터미널에서 직접 승인했는지 구분할 수 있다. `approvedVia`가 없는 승인 파일도
유효하다. 이 명령은 prepared 파일만 읽으며 `--project`를 받지 않고 모델을 바꾸지 않는다.
입력은 `kind`가 `prepared_apply` 또는 `prepared_erasure`인 준비 요청이어야 하며, requestHash만 든
임의 JSON이나 plan 파일은 `INVALID_INPUT`으로 거부한다. 내용이 자기 requestHash와 맞지 않는 파일(prepare 뒤에 고치거나 잘라 낸
요청)도 `INVALID_INPUT`이다. 승인하는 사람은 Apply가 실행할 바로 그 요청을 본다.
형식이 사람의 승인을 증명하지는 않으므로 AI 호스트는 `--non-interactive`를 스스로 쓰지 않는다(중요 값의 사람 줄은 사람이
대화에서 동의한 뒤에만). `--by`와 함께 준 `--reason`은 사람의 말로 기록에 남고, `--by`에 `ai:` 이름은 `INVALID_INPUT`이다.
Balanced 또는 Autonomous의 `approvalRequirement.required`가 `false`이면 `--approval`을
생략해 `inspan apply prepared.json`으로 실행한다.

### apply --approve

`inspan apply <prepared.json> --approve [--approval FILE] [--project P]`는 사람이 자기 터미널에서 승인과 적용을 한 번에 한다.
`--approval`의 기본값은 prepared 파일 옆 `approval.json`이다. 무엇보다 먼저, 준비 파일 옆 결정 자리에 사람의 거부 기록이 있으면
`APPROVAL_REJECTED`로 멈춘다([거부 기록](#rejection-record)). 그다음 순서는 다음과 같다.

1. stdin·stderr가 TTY가 아니거나 `--non-interactive`가 있으면 `NON_INTERACTIVE_APPROVAL`(2)로 거부한다. `--approve`는 사람이
   자기 터미널에서 쓰는 옵션이고, AI 호스트는 쓰지 않는다.
2. 승인이 필요 없으면 바로 적용한다.
3. 승인 파일이 이미 있고 사람이 터미널에서 남긴(`approvedVia: interactive_tty`) 이 requestHash의 `approved` 기록이면
   재사용한다(적용이 실패한 뒤 다시 실행). 이름은 묻지 않지만 요청 요약과 `yes <앞 8자리>`는 다시 묻는다.
   다른 요청의 기록이거나 `rejected`(결정 자리가 아닌 `--approval` 파일의 것)이거나 `interactive_tty`가 아닌 기록(`--non-interactive`, GUI의 `gui` 등)이면 `APPROVAL_CONFLICT`,
   승인 기록 형식이 아니면 `INVALID_INPUT`이며 파일을 덮어쓰지 않고 적용하지 않는다. 그런 기록은 `apply --approval`로 적용하거나,
   옮기거나 `--approval`로 새 파일을 지정해 여기서 다시 승인한다.
4. 없으면 승인자 이름을 묻는다. `git config user.name`이 있으면 `[이름]`으로 보이고 Enter로 받는다. 기본값 없이 빈 입력이 세 번이거나
   입력이 끝나면 `APPROVAL_NOT_CONFIRMED`다. 이어 `approve`와 같은 요청 요약을 보이고 `yes <앞 8자리>`를 요구한다.
5. 승인 기록(`approvedVia: interactive_tty`)을 새 파일로만 쓴 뒤 적용한다. repair 요청도 이 경로로 승인된다.

<a id="rejection-record"></a>
**거부 기록.** 준비 파일 옆 결정 자리(`NAME.prepared.json`이면 `NAME.approval.json`, 그 밖에는 `approval.json`)에 사람의 거부 기록
(`status: rejected`, 보통 GUI의 「거부」)이 있으면 그 준비 파일은 적용하지 않는다. `apply`(`--approve`·`--approval` 유무와 상관없이),
`change`는 `APPROVAL_REJECTED`(종료 코드 2)로 멈추고 아무것도 바꾸지 않는다. 단 승인이 필요한 요청이면 `change`는 거부 검사 전에
종료 코드 4(승인 대기)로 멈추고 `notes`로 거부 기록을 알린다. 출력된 `apply` 줄을 실행하면 그때 `APPROVAL_REJECTED`로 막힌다. GUI는 그 요청을 승인 대기 카드에서 빼고(`rejected`), 적용 요청에는
409 `NOT_PENDING`(`reason: rejected`)으로 답한다. 승인이 필요 없는 요청이어도 같다. `NAME.approval.json`은 그 이름만의 자리라 기록의 requestHash가
달라도(같은 이름으로 다시 준비한 요청) 막는다. 여러 준비 파일이 함께 쓰는 `approval.json`(`prepared.json`, `rollback-prepared.json` 등)에서는
그 requestHash를 거부한 기록만 그 요청을 막는다. Inspan은 그 기록을 옮기거나 지우지 않는다. 사람이 옮기거나, 새 Proposal 이름으로 다시 준비한다.

stdout은 `apply`와 같은 ApplyResult이고, 재사용·기록한 승인 파일은 stderr에 한 줄로 알린다. Balanced에서는 `balancedReviewReasons`로
검토 사유도 확인한다.
작업별 승인 목록을 사용하면 `operationReview.detected`와 `matched`에서 실제 작업과
추가 승인 사유를 확인한다. `effectiveMode: autonomous`라도 최종 `required`가 true이면
승인이 필요하며 여러 조건에 해당해도 준비 요청 하나에 승인 한 번만 받는다.
계획·모델·설정이 달라지면 이전 승인은 재사용할 수 없다.

Node 상태 전환도 같은 명령 흐름을 사용한다. `transition_node` Proposal에 조회한 ID,
revision, 현재·대상 lifecycle을 넣고 compile/prepare한다. 별도 `approve-node` 명령은 없다.
준비 결과의 `lifecycleChanges`에서 전후 상태·revision·사유를 확인한다. 내용 수정으로
review/approved가 draft로 돌아가더라도 원래 상태를 기준으로 Balanced 승인을 검사한다.
[상태 전환 예시와 규칙](apply-engine.md#node-설계-상태-전환)을 참고한다.

기존 관계는 `update_edge` Proposal에 조회한 Edge ID·revision과 Patch를 넣어 같은 경로로
수정한다. [Edge 수정 예시](apply-engine.md#edge-관계-수정)의 status/watchPaths 변경도
`compile → prepare → apply`로 실행한다. 이전·새 endpoint와 영향 후보를 함께 검토하며
Balanced의 `relationship_update` 사유를 확인한다. 별도 Edge 수정 CLI 명령은 없다.

View는 `create_view`·`update_view`·`delete_view` Proposal을 같은 compile/prepare/apply로
실행한다. Node와 View를 함께 만들 때는 `compileInfo.temporaryIds`에서 각 영구 ID를 확인한다.
View 편집은 의존 전파를 만들지 않지만 전후 참조의 정책을 검사하고 Balanced는 `view_change`로
승인을 요구한다. [입력 형식과 참조·복구 규칙](apply-engine.md#view-생성수정삭제)을 참고한다.

Config는 `inspan config`로 실제 revision을 조회한 뒤 `update_config` Proposal을 같은 경로로
실행한다. [Config 입력과 승인 계약](apply-engine.md#config-변경)에 예시가 있다.
설정과 함께 묶인 변경 전부를 기존 승인 정책으로 승인하고 새 승인 정책은 다음 ChangeSet부터 적용한다.
Content 규칙은 최종 설정으로 같은 요청의 전체 최종 모델을 검사한다.
Balanced의 `config_change`, 빈 레이어를 포함한 기존 전체 정책, 보호 제거의 위험 분류를 확인한다.
`config set`이나 승인 우회용 단축 명령은 없다. `ai.adapter` 수정은 Adapter 설치를 실행하지 않는다.
`approval.requiresExplicitApprovalForOperations`의 선택 목록도 같은 Config Proposal로
변경한다. [상태 전환·관계 확정 설정 예제와 지원 작업](operation-approval.md)을 참고한다.
생략/빈 목록이면 작업별 추가 승인이 없다. 목록을 줄이는 요청에 묶인 모델 변경도 변경 전 목록을 따른다.

미완료 작업은 오류에 나온 transactionId로 복구한다.

```bash
inspan recover tx_REPLACE_WITH_ACTUAL_ID
inspan recover
```

이미 완료된 작업의 `recover`는 적용된 상태를 반환하며 취소하지 않는다. ID 없는 `recover`(`apply_engine.recover_pending`)는 멈춘
트랜잭션이나 완전 삭제가 하나면 그것을 ID를 준 것처럼 복구하고, 없으면 `{kind: recover_result, status: nothing_to_recover,
transactionIds: [], erasureIds: []}`(종료 코드 0), 여럿이면 `RECOVERY_CONFLICT`로 각 ID와 `nextArgv`(완전 삭제 먼저)를 낸다.
멈춘 완전 삭제가 없는데 트랜잭션 저널을 읽지 못하면 다른 명령처럼 `RECOVERY_REQUIRED`(종료 코드 2)다.

### 한 번에 적용: change

```bash
inspan change design/task-list.proposal.json
inspan change design/task-list.proposal.json --observe --format json   # 코드가 이미 새 설계와 맞을 때
inspan apply prepared.json --observe
```

`change PROPOSAL`은 validate-proposal → compile → prepare를 이어서 실행하고, `approvalRequirement.required`가 `false`이면
`--approval` 없는 `apply`처럼 바로 적용한다. 각 단계는 따로 실행할 때와 같은 Core 함수이며 apply는 잠금 안에서 승인 요구를
다시 계산한다(`APPROVAL_REQUIRED`). 승인 기록을 만들지 않고 승인을 건너뛰는 옵션도 없다. `--wait` 기본값은 `apply`처럼 0이다.

`change_result`의 `nodes`는 compile한 ChangeSet의 Node 연산마다 `{opId, tempId?, nodeId, key, title, action}`이다(`action`: create·update·transition·delete·restore, content는 넣지 않는다). key는 compile이 매긴 값이라 `finish --bind PATH=KEY`에 바로 쓴다. create와 restore는 연산 data에서, 나머지는 저장소의 현재 Node에서 key와 제목을 읽고 update가 `/title`을 바꾸면 새 제목을 보인다. 텍스트 출력은 compile 줄 아래 `  nodes: tmp:store -> ARC-002 Task storage (created)` 줄을 20줄까지 내고 나머지는 개수로 접는다. 적용 전에 멈추면(exit 4, apply 거부) `(to create)`처럼 적는다. 승인을 기다리는 사이 다른 ChangeSet이 같은 key를 쓰면 그 요청의 apply는 `KEY_CONFLICT`로 거부된다.

| 상황 | `status` | 종료 코드 |
| --- | --- | --- |
| 적용됨 | `applied` | 0 |
| 같은 Proposal(같은 `proposalId`·`proposalHash`)이 이미 적용됨. 아무 파일도 쓰지 않는다 | `already_applied` | 0 |
| Proposal 오류(validate-proposal과 같은 검사). compile하지 않고 아무 파일도 쓰지 않는다 | `invalid_proposal` | 1 |
| `approval.deferReview`로 승인 없이 적용됨(사후 검토) | `applied`, `deferredReview` | 0 |
| 승인이 필요해 prepare 뒤 멈춤 | `approval_required` | 4 |
| apply가 저널 전에 거부(`PRECONDITION_CONFLICT`·`APPROVAL_REQUIRED`·`APPROVAL_REJECTED`·`STORE_BUSY` 등). 적용하지 않았고 작업 파일은 남는다 | `apply_refused`(stdout), stderr 오류 | 2(`STORE_BUSY`처럼 `retryable`이면 75) |
| apply가 커밋하지 못함(`rolled_back` 등, `apply`에 ApplyResult) | ApplyResult의 `status` | 2 |
| compile·prepare 오류(`COMPILE_ERROR`·`STALE_REVISION` 등), 작업 파일 거부·기록 실패(`OUTPUT_WRITE_FAILED`) | stderr 오류 | 2 |
| `--observe`의 관찰이 일부·전부 기록되지 않음(적용은 끝남) | `applied` | 5 |

적용된 `change_result`의 `next`는 managed 프로젝트(config `implementation.managed`)에서 구현 대상 레이어(`implementation.layers`,
기본 L3–L6) Node 중 코드를 기대하는 Node(연결 여부와 상관없이)를 만들거나 고쳤으면 코드를 쓴 뒤 실행할 `inspan finish <chg>` 한 줄이다
([finish](#구현-마무리-finish)). [AI 결정 모드](#ai-결정-모드-config-ai-decides-decisions)에서는 그 줄에 연결 결정 자리표시
`--bind '<PATH=KEY>' --ai 'ai:<name>' --reason '<why>' --evidence '<what you checked>' '<what it showed>'`가 붙는다(`context`의 `aiFirstCall.finish`와 같다).
텍스트 출력은 `Next:` 줄(다른 작업의 파일이 디스크에 함께 있으면 `--file PATH`, `--ran` 호출이 루프 게이트를 보고한다는 말) 아래에, 그 줄 뒤에
테스트와 `--ran` 호출을 이은 한 줄을 적는다: `<finish 줄> && { <your test command> > design/test.out 2>&1; inspan finish <chg> --ran $? --output
design/test.out -- <your test command>; }`. 첫 호출이 멈추면(1·4) 테스트는 돌지 않는다. JSON `next`는 finish 줄 하나 그대로다.
그 밖의 적용에서는 빈 목록이다([연결 흐름](code-linking.md#managed-프로젝트의-연결-흐름)). 승인이 필요해 멈춘 경우의 `next`·`nextSteps`는
아래 승인 명령이고, 그 요청을 `inspan apply`로 적용하면 ApplyResult에 같은 finish 줄이 `next`로 붙는다. 연결할 것이 없거나 managed가 아니면 `next` 키가 없다.

종료 코드 0과 5는 적용했고, 1·4와 stdout에 ApplyResult가 없는 2는 모델을 바꾸지 않았다. ApplyResult가 있는 2는 그
`status`를 따른다(`recovery_required`면 `inspan recover`). 스크립트는 종료 코드와 `--format json`의 `status`로 분기한다.
apply가 거부하면 그때까지의 `change_result`를 stdout에, 오류를 stderr에 내고 `notes`가 남은 작업 파일과 다음 명령(원인을
고친 뒤 `inspan apply NAME.prepared.json`, 또는 `change` 다시 실행)을 알린다. `NAME.approval.json`이
사람의 거부 기록이면 승인이 필요 없는 요청도 `APPROVAL_REJECTED`로 멈추고(`status: apply_refused`), `notes`는 그 기록을 옮기지 말고
새 Proposal 이름으로 준비하라고 알린다([거부 기록](#rejection-record)).
같은 Proposal 파일로 `change`를 다시 실행하면(적용 뒤 재시도) 검사·출력 파일 확인보다 먼저 `changes/<chg>.json` 기록을 본다
([proposalHash](proposal-compiler.md#재시도와-proposalhash)). 같은 내용이 적용됐으면 `{kind: change_result, status: already_applied,
proposalId, changeSetId, transactionId, appliedAt, reverted}`를 종료 0으로 내고 아무것도 쓰지 않는다(`reverted`는 그 뒤 롤백됐는지).
텍스트는 `already applied: …` 한 줄이다. 같은 `proposalId`에 내용이 다르면 `PROPOSAL_ID_REUSED`(2), `proposalHash`가 없는 옛 기록은
예전 `COMPILE_ERROR`(2)다.
다시 실행할 때 같은 Proposal의 작업 파일(`change`나 `compile --out`·`prepare --out`이 쓴 것)은 옆에 승인 파일이 없고, 승인이 필요 없는
요청이며, 그 ChangeSet이 커밋되지 않았으면(롤백된 시도 포함) 다시 쓰고 `notes`에 알린다. 그 밖의 기존 파일은 `OUTPUT_WRITE_FAILED`다.

작업 파일은 [에이전트 작업 폴더](../agents/common.md#9-keep-working-files-in-the-project) 규칙대로 남긴다. `NAME.proposal.json`(또는 `NAME.json`)이면
`NAME.plan.json`(`compile --out`과 같은 `{changeSet, compileInfo}`)과 `NAME.prepared.json`(`prepare --out`과 같은 요청)을
바이트까지 같게 쓰고, 승인 파일 이름은 `NAME.approval.json`이다. Proposal이 앱의 `design/` 아래(하위 폴더 포함)에 있으면
그 옆에, 아니면 `<app>/design/`에 쓰며 그 폴더가 없으면 만든다. 두 파일은 계산 전에 `--out`처럼 검사해 기존 파일·보호 경로면
`OUTPUT_WRITE_FAILED`(stdout 없음, 메시지가 `--replace` 안내)로 거부하고, `--replace`는 기존 일반 파일을 원자적으로 바꾼다.
쓰기는 prepare 뒤 apply 전이다. 기록이 실패하면 적용하지 않고 결과를 stdout에, `OUTPUT_WRITE_FAILED`를 stderr에 낸다.

승인이 필요하면 `next`에 승인과 적용을 한 번에 하는 한 줄을 담고 멈춘다. 승인자가 `NAME.prepared.json`을 검토한 뒤
자기 터미널에서 그대로 실행한다([`apply --approve`](#apply---approve)가 이름과 `yes <앞 8자리>`를 묻는다).

```text
inspan apply design/task-list.prepared.json --approve --approval design/task-list.approval.json
```

`nextSteps`에는 승인과 적용을 나눈 두 단계(`approve … --by <name>`, `apply … --approval …`)를 담는다. AI 호스트가 사람이 만든 승인 파일로
apply할 때 쓴다. 텍스트 출력도 두 줄을 "Or step by step" 아래에 보인다.
경로는 현재 폴더 아래면 상대, 아니면 절대 경로다. `--project`·`--observe`·`--reason`을 줬으면 apply 줄에 그대로 붙인다.
`NAME.approval.json`이 이미 있으면 `notes`가 알린다(`--approve`는 사람이 터미널에서 남긴 이 요청의 승인일 때만 확인을 다시 받고 재사용하며, `approve --out`은 거부한다. 거부 기록이면 이 이름의 요청은 적용되지 않는다).

출력은 기본이 단계마다 한 줄인 텍스트(`validate-proposal: …`, `compile: …`, `prepare: …`, `apply: …`, `observe: …`, 멈춘 이유와
다음 명령, `note: …`)다. `--format json`은 `kind: change_result` 객체를 낸다: `status`, `proposal`, `proposalId`, `validation`
(validate-proposal 결과), `changeSetId`, `operationCount`, `compileWarnings`, `files{plan, prepared}`(쓴 파일), `requestHash`,
`approvalRequirement`, `impactCount`, `apply`(ApplyResult, 적용하지 않았으면 null), `next`, `nextSteps`, `notes`, `--observe`이면 언제나
`observations`.

Config에 `approval.deferReview`가 있고 `approvalRequirement.deferral.status`가 `deferred`이면 승인 없이 적용하고(종료 0)
`deferredReview: {status: deferred, reasons, open, maxOpen}`과 사람에게 보고하라는 `notes` 한 줄을 더한다. 텍스트 출력은
`prepare: … approval deferred`와 `apply: … (review deferred: …; N/M open)`이다. `deferral.status`가 `blocked`이면 위처럼 4로 멈추고
`notes`가 `blockedBy`를 적는다([사후 검토](operation-approval.md#사후-검토-loop-모드)).

`apply`·`change`의 `--observe`는 적용이 `applied`로 끝난 뒤 그 ChangeSet이 닿은 살아 있는 Node에 묶인 등록 파일과
ChangeSet이 등록·수정한 Artifact 파일의 관찰을 `artifact-observation record` 묶음처럼 기록한다. 닿은 Node는 Node 연산의
대상과, 만들거나 고치거나 지운 Edge의 양 끝이다. Edge는 커밋 저널의 이전·이후 버전을 보므로 지운 Edge와 endpoint를 바꾼 Edge의
옛 endpoint도 들어간다. 관계가 바뀌면 endpoint 파일의 설계 기준이 바뀌기 때문이다. View·Artifact 연산이 가리키는 Node(그
Artifact 자신은 넣는다)와 영향 후보의 파일은 넣지 않는다.

**관찰은 지금 파일 바이트가 새 설계의 기준선이라는 기록이다.** 기록한 파일은 `current`가 되어 drift의 설계 변경 신호
(`design_context_changed`)가 사라진다. 그래서 `--observe`는 코드가 이미 새 설계와 맞을 때(코드를 먼저 고쳤거나 코드와 상관없는
설계 수정) 쓴다. 코드를 아직 고쳐야 하면 붙이지 말고, 고친 뒤 관찰한다(`finish`, 또는 `implementation-check`의 `next`가 명령을 준다).
설계 기준만 바뀌고 바이트는 그대로인 파일은 `artifact-observation record`처럼 근거가 있어야 한다. `--reason TEXT`(무엇을
확인했는지) 또는 `--test-run TR`(이 파일들의 최신 관찰 뒤에 기록된 통과 실행)을 함께 주면 이번에 쓰는 관찰마다
`designChange`로 남는다(루프 모드에서 `--reason`은 `LOOP_REASON_REFUSED`). 바깥 커밋이 바꾼 파일은 `COMMITTED_OUTSIDE` 항목이 된다. 없으면 그 파일만 `error` 항목
(`DESIGN_CHANGE_UNACKNOWLEDGED`)이 되고 나머지는 기록된다(종료 코드 5). 예외는 이 ChangeSet의 authored 연산(`authoredFor`)이 binding을
바꾼 파일이다: 직전 관찰 뒤로 설계 문맥에서 달라진 것이 그 binding뿐이면 `--reason` 없이 기록하고 그 사실을 `designChange.reason`에 남긴다. `--reason`은 `--observe` 없이 쓰면 `INVALID_INPUT`이고,
빈 값·자리표시자는 적용 전에 `INVALID_OBSERVATION`으로 거부한다. 승인 대기로 멈춘 `change`의 apply 줄에도 그대로 붙인다.

이미 `current`인 파일은 그대로 두고(`current`), 없거나 읽을 수 없는 파일과 관찰 이력을 읽을 수 없는 파일은 `skipped`다.
`skipped` 파일은 current 관찰이 없으므로 `error`처럼 `complete`가 아니다(`partial`·`failed`, 종료 코드 5). ChangeSet이 지운 Artifact는 대상이 아니다.
결과는 apply 출력(또는 `change_result`)의 `observations`: `{kind: change_set_observations, changeSetId,
status: none|complete|partial|failed|not_run, nodeIds, items[{artifactId, path, status, state, recordId?, reason?, error?}],
counts{recorded, current, skipped, error}, validationAuthority: bytes_only}`다. 적용하지 않았으면(Proposal 오류, 승인 대기,
apply 거부·미커밋) `not_run`이다. `failed`는 관찰 단계 자체가 실패했거나, `error`·`skipped` 항목이 있는데 하나도 기록하지 못한
경우다. `not_run`과 단계 실패는 같은 키에 빈 `nodeIds`·`items`와 0인 `counts`를 두고 `reason`(`not_run`, `changeSetId`는 null)
또는 `error`(단계 실패)를 더한다. 항목이 모두 `error`인 `failed`는 `items`·`counts`를 채우고 `error`를 두지 않는다. 관찰 실패는 적용을 되돌리거나 가리지 않으며
종료 코드 5(`partial`·`failed`)로 알린다. `change`는 `notes`에도 적용됐다고 남기고, `skipped`가 있으면 그 수와 상태를 보는 명령(`inspan artifact-observation show <id>`)을 적는다. 관찰은 테스트 실행이 아니다.
`prepared_erasure`에는 ChangeSet이 없어 `apply --observe`는 적용 전에 `INVALID_INPUT`으로 거부한다.

### 완료 변경 되돌리기

```bash
inspan rollback chg_REPLACE_WITH_ACTUAL_ID --reason "되돌리는 이유" --out rollback-prepared.json
# 현재 정책이 요구하는 실제 승인 기록을 받은 후
inspan apply rollback-prepared.json --approval rollback-approval.json
```

`rollback`은 준비만 수행한다. 전체 보정 ChangeSet의 reverts로 원래 이력을 연결하고,
실제 쓰기는 기존 apply를 사용한다. 승인이 불필요한 요청만 --approval을 생략한다.
현재 대상·참조·ID 이력이 달라졌으면 전체를 거부하고 부분 보정이나 자동 병합을 하지 않는다.
revision은 증가하고 복원 Node는 draft로 둔다. [API·승인·복구](rollback.md)를 참고한다.

### 사후 검토: change-review

```bash
inspan change-review list --format text
inspan change-review list --all
inspan change-review show chg_0123456789abcdef0123456789abcdef
inspan change-review accept chg_0123456789abcdef0123456789abcdef --by "이름" --reason "관계 확인"
```

`approval.deferReview`로 승인 없이 적용된 ChangeSet의 검토 큐다([사후 검토](operation-approval.md#사후-검토-loop-모드)).
`list`(기본 JSON, `kind: deferred_review_queue`)는 열린 항목을 오래된 순서로 `enabled`·`maxOpen`·`destructive`·`open`과 함께 내고,
항목마다 `changeSetId`·`appliedAt`·`summary`·`requiredBy`·`counts`·`impactCount`·`review{state}`·`rollback{state, blockedBy?}`·`next`
(수락 줄, rollback 준비와 적용 줄)를 둔다. `--all`은 수락·되돌림 항목도 넣는다. `show`는 한 항목이며, 사후 검토가 아닌 ChangeSet은
`NOT_DEFERRED`, 없는 ID는 `UNKNOWN_CHANGESET`이다.

`accept`는 사람의 수락 기록을 `.inspan/change-reviews/<chg>/`에 추가한다(`kind: change_review_result`). 승인이 아니다.
터미널에서 `yes N`(N은 ChangeSet 수)을 묻고 다르면 `REVIEW_NOT_CONFIRMED`다. 터미널이 아니면 `NON_INTERACTIVE_REVIEW`로 거부하며,
사람이 직접 돌리는 무인 실행만 `--non-interactive`(`reviewedVia: non_interactive`)를 쓴다. 이미 수락했으면 `ALREADY_REVIEWED`,
rollback으로 되돌렸으면 `ALREADY_REVERTED`다. 호스트 AI는 실행하지 않는다. `--wait` 기본값은 0이다.

### loop 모드 켜고 끄기: config loop-mode

```bash
inspan config loop-mode status
inspan config loop-mode on --max-open 10 --destructive block
inspan config loop-mode off
```

`status`는 `{kind: loop_mode, loopMode: on|off, deferReview, open, maxOpen}`을 읽는다. `on`·`off`는 `/approval/deferReview`를 바꾸는
`update_config` 한 건을 `design/loop-mode[-N].prepared.json`으로 준비하고, 터미널에서 승인자 이름과 `yes <hash8>`을 받아
`.approval.json`을 쓴 뒤 적용한다(`kind: loop_mode_result`). 이미 같은 값이면 `status: unchanged`다. `on`은 준 옵션만 바꾸고 새로
켤 때는 `maxOpen: 25`에서 시작한다. 터미널이 아니면 `NON_INTERACTIVE_APPROVAL`이고 `--non-interactive`는 없다.
`--max-open`·`--destructive`는 `on`에만 쓴다(`INVALID_INPUT`). `on`·`off`의 `--wait` 기본값은 0이다.

### AI 결정 모드: config ai-decides, decisions

```bash
inspan config ai-decides status
inspan config ai-decides on            # 사람이 자기 터미널에서만
inspan config ai-decides on --scope all # 보호된 승인까지 명시적으로 위임
inspan change design/x.proposal.json --ai-decide ai:loop --reason "근거 요약" --evidence tests/x.py "통과" --format json
inspan approve prepared.json --ai ai:loop --reason "근거 요약" --evidence docs/spec.md "요구와 일치"
inspan change-review accept chg_0123456789abcdef0123456789abcdef --ai ai:loop --reason "검토" --evidence trace "관계 확인"
inspan decisions --since chg_0123456789abcdef0123456789abcdef#approval --format text
inspan decisions ack --through chg_0123456789abcdef0123456789abcdef#approval --by "이름"
```

[AI 결정 모드](operation-approval.md#ai-결정-모드)다. `config ai-decides on|off`는 `/approval/decider`와 명시한 `/approval/aiScope`를 바꾸는 `update_config` 한 건을
loop-mode와 같은 방식(`design/ai-decides[-N].prepared.json`, 이름과 `yes <hash8>`, 터미널 전용)으로 적용한다(`kind: ai_decides_result`).
`status`는 `{kind: ai_decides, decider, effective, scope, effectiveScope, decidable, notDecidable, …}`다.
`scope`는 저장된 범위(`standard`|`all`, 없으면 `standard`), `effectiveScope`는 Core가 신뢰하는 실제 범위다.
`effective`는 Core가 인정하는 decider이며, config.json을 Core 밖에서 고쳐 모드나 범위를 넓힐 수 없다.
`--scope`를 생략하면 저장된 범위를 유지하고, 필드가 없으면 `standard`다. `all` 활성화는 변경 전 정책으로 판단하므로
사람 또는 `standard`에서 사람의 터미널 승인이 필요하다. 활성화한 뒤 AI 승인도 `ai:<이름>`·이유·근거를 반드시 남긴다.
`config`의 설정 이름은 `loop-mode`·`ai-decides`이고 상태는 `on`·`off`·`status`다(그 밖은 argparse 오류, 종료 64).
중요 값·Config·repair·소거·사람 소유 질문·골격·마지막 verifies 등은 `standard`에서 사람 몫, `all`에서 AI 승인 대상이다.
무결성 검사와 명시적 거절은 어느 범위에서도 유지한다. config에 남은 `approval.important`는
`validate`가 `IMPORTANT_SETTING_IGNORED`로 알린다([운영 승인](operation-approval.md#중요-값-important_change)).
`--scope`는 `config ai-decides on`에만 사용할 수 있다. `off`는 저장된 `aiScope`도 제거한다.

- `--ai NAME`·`--ai-decide NAME`은 `ai:<이름>`이나 이름만(글자·숫자·`.`·`_`·`-`, 64자까지) 받는다. 이름만 주면 `ai:<이름>`으로
  맞춘다(`claude` → `ai:claude`). 그 밖(`Claude (AI decision mode)` 같은 문구)은 `INVALID_INPUT`이다. `--reason`과
  `--evidence REFERENCE DESCRIPTION`(1..20번)이 필요하고, 빠지면 `INVALID_INPUT` 메시지에 그 이름을 넣은 전체 명령 틀이 실린다.
  `--reason`이나 `--evidence`의 값이 출력된 자리표시 하나(`<why>`, `<what it showed>`처럼 값 전체가 `<…>`) 그대로여도 `INVALID_INPUT`이고
  아무것도 기록하지 않는다.
  사람의 플래그(`approve --by`, `change-review accept --by`, `decisions ack --by`)는 맞추지 않으며 `ai:` 이름을 거부한다.
- `approve --ai`는 `approvalRequirement.aiDecision.decidable`인 요청만 `approvedVia: ai_decision` 기록을 낸다. 모드가 꺼져 있으면
  `AI_DECIDES_OFF`, 결정할 수 없는 요청이면 `AI_NOT_DECIDABLE`이다. `approve --by`도 `humanTerminal` 요청(승인 정책을 약하게 바꾸는 변경:
  decider `ai`, deferReview 켜기·넓히기, 모드 낮추기·명시 목록 줄이기)은 터미널에서만 받는다(`NON_INTERACTIVE_APPROVAL`).
  중요 값을 깨는 요청(`importantChanges`)은 사람이 대화에서 동의한 것을 터미널 없이 기록할 수 있다:
  `approve <prepared> --non-interactive --out <approval> --by <이름> --reason "<그 사람의 말>"`(`approvedVia: non_interactive`와 `reason`).
  `--reason` 없는 `--non-interactive`는 `INVALID_INPUT`, `--non-interactive` 없는 TTY 밖 실행은 `NON_INTERACTIVE_APPROVAL`(메시지에 그 줄)이다.
  `standard`에서 apply는 사람의 승인(`interactive_tty`·`gui`·`reason`이 든 `non_interactive`)만 받는다(AI 결정은 `AI_NOT_DECIDABLE`, 그 밖은
  `APPROVAL_REQUIRED`, [운영 승인](operation-approval.md#중요-값-important_change)). `approve --by`의 `--reason`은 사람의 말로 승인 기록에
  남는다(1..1000자). `--by`에 `ai:` 이름은 `INVALID_INPUT`이다.
- `all`의 준비 요청은 `approvalRequirement.aiDecision.scope: all`, AI 승인 파일·ChangeSet 승인은 `scope: all`을 기록한다.
  결정 피드 항목도 `scope: all`을 보여 준다. 소거 AI 승인은 `kind: erasure`, `irreversible: true`, `overrideArgv: []`로 표시하며
  삭제한 Node 원문을 되살려 로그에 넣지 않는다. `decisions ack`는 여전히 사람의 실제 확인이고 AI가 대신 실행하지 않는다.
- `change --ai-decide`는 승인이 필요한 요청을 그 AI 결정으로 승인해 `NAME.approval.json`에 쓰고 적용한다. 결과에 `approval`과
  `aiDecision{decisionId}`이 붙는다. 승인 대기로 멈춘 결과(종료 코드 4)에는 늘 `blockedOn`(`human_approval`, AI가 결정할 수 있으면
  `ai_decision`)이 붙고, decider `ai`에서는 `aiDecidable`·`notDecidable`과 `nextArgv`(결정할 수 있으면 `--replace --ai-decide ai:<name>
  --reason <why> --evidence …`를 붙인 `change`, 처음 실행에 `--observe`·`--test-run`이 있었으면 그것도. 아니면 사람의 `apply --approve`)가
  더해진다. 결정할 수 있으면 `decideLine`(`nextArgv`를 셸 한 줄로 이은 것)도 붙고, 텍스트 출력은 `Stopped before apply (exit 4): AI
  decision mode: an AI may decide this request (<rules>). Decide it from the evidence, then run:` 아래에 그 줄을, 이어서 `If the evidence
  does not settle it, hand the person:` 아래에 사람의 `next` 한 줄을 보인다. `notDecidable`이 있으면 사람의 줄들 뒤에 `AI decision
  mode: not decidable by an AI (<notDecidable>): the person decides it`가 붙는다. decider `person`의 텍스트는 사람의 줄들뿐이다.
  AI 결정 모드에서는 첫 `change`에 `--ai-decide`를 준다: compile·prepare·AI 승인·적용을 한 번에 한다.
  `--ai-decide` 없이 AI가 결정할 수 있는 요청에서 멈추면 노트 `AI decision mode: give --ai-decide ai:<name> --reason --evidence on the first
  inspan change; …`가 붙는다. 승인이 필요 없는 요청에 `--ai-decide`를 주면 결정을 기록하지 않고 노트 `no approval was needed: --ai-decide
  recorded no decision`을 단다. 결정할 수 없는 요청은 종료 4로 멈추고, 중요 값이면 유지 기록을 남긴다(아래).
- `standard`에서 요청이 중요 값(Node의 `content.x-important`)을 깨면 decider와 상관없이 멈춘 결과에 `importantChanges`(`approvalRequirement.importantChanges`의
  사본, `[{nodeId, key, path, why, value, change, newValue?}]`)가 붙는다. AI는 결정할 수 없어(`changed`·`removed` 모두) `blockedOn`은
  `standard`에서 `human_approval`이고(decider `ai`에서는 `notDecidable`에 `important_change`), `personArgv`(대화에서 받은 사람의
  동의를 기록하는 줄, `inspan approve <prepared> --non-interactive --out <approval> --by <name> --reason <their words>`)가 붙고 `nextSteps`는
  그 줄과 `apply --approval` 줄이다. 텍스트 출력은 `Stopped before apply (exit 4). This changes a value marked important (<KEY> <path>:
  <old> -> <new> (<change>; "<why>")): only the person decides it: ask them in the conversation (…), and only after they agree record their
  approval with their name and their own words, then apply it; never record it on your own; write no code that assumes it until then. On
  their yes, with their name and their words:` 아래에 그 두 줄, 이어서 `Or the person approves it in their own terminal (or in inspan gui):`
  아래에 `apply --approve` 한 줄을 보인다(AI 줄은 없다). 자리표시 `<name>`·`<their words>`는 따옴표 없이 끝에 있어 고치지 않고 붙여 넣으면
  셸 문법 오류다. 준비 파일은 `design/`에 남아 GUI 승인 대기 카드와 open-items `pending`(`personArgv`)으로 사람에게 알려진다.
  그 ChangeSet을 요구하는 명령의 `CHANGESET_PENDING_APPROVAL`(owner `human`)도 `personArgv`와 `applyArgv`를 싣는다. `--ai-decide`는 아무것도
  승인하지 않고 노트에 `AI_NOT_DECIDABLE: important_change`를 남긴다([운영 승인](operation-approval.md#중요-값-important_change)).
  이렇게 멈추면 Core가 값을 유지했다는 기록을 남기고(`important_kept.record_stop`, 아래 [important](#중요-값과-유지-기록-important)) 결과에
  `importantKept`(기록 ID 목록)와 `importantKeepArgv`(항목마다 사람의 keep 줄)를 싣는다. 쓰지 못하면 `importantKeptError`(오류 객체)이고
  나머지는 같다. 텍스트는 그 뒤에 `Recorded as kept, waiting for the person (<ids>): …`와 사람이 유지를 말했을 때의 `inspan important keep KEY
  --path PATH [--value JSON] --by <name> --reason <their words>` 줄을 보인다.
- `change-review accept --ai`는 `reviewedVia: ai_decision` 수락이다. 사람 이름(`--by`)에 `ai:` 이름을 쓰면 `INVALID_INPUT`이다.
- `artifact-observation record`와 `finish`·`fix` 첫 호출의 `--ai`는 관찰의 AI 결정(`designChange.aiDecision`)이다. 단 `--bind`가 있는
  `finish` 첫 호출에서는 연결의 결정일 뿐이다([finish](#구현-마무리-finish)). 모드가 꺼져 있으면 `AI_DECIDES_OFF`다([Artifact 관찰](#artifact-관찰과-파일-버전)).
- `decisions`(읽기 전용, 기본 JSON)는 `{kind: decision_feed, decider, effective, importantKept, since, count, items, unacknowledged, notifications, reportLine, acknowledged}`다.
  `reportLine`은 읽지 않은 AI 활동이 있으면 보고에 그대로 옮길 한 줄이다: `AI activity: N unread notifications (A attention, R routine); audit trail: inspan decisions. A person's read receipt is optional and does not block work.` 없으면 `null`이다.
  `notifications`는 읽지 않은 기록의 전체·주의·일반 수와 종류·상태별 분포다. 통지의 수를 사람의 할 일 수로 해석하지 않는다. 텍스트는 머리줄 뒤에 `Report (one line): …`로
  보인다. open-items `decisions` 범주와 `context` 묶음(`decisionsReport`)도 같은 줄을 싣는다. config `ai.decisionsReport: false`(사람이
`update_config`로 정한다)면 이 줄은 어디에도 나오지 않는다(`null`, `decisionsReport` 없음). 보고를 아무도 읽지 않는 무인 루프용이고, 결정 목록과
`unacknowledged`, open-items `decisions` 항목, 사람만 하는 확인은 그대로다. 승인은 바뀌지 않는다.
  `importantKept{unresolved, values}`는 세션이나 AI가 바꾸지 않고 유지해 사람의 결정을 기다리는 중요 값이다(값마다 한 행,
  [important](#중요-값과-유지-기록-important)의 `waiting`과 같은 모양). decider와 상관없이 늘 있고 `decisions ack`로 줄지 않는다. 텍스트는 있으면
  맨 앞에 `Important values kept, waiting for the person's decision: N` 블록(선택, `asked`, `keep:` 줄, `change, on their yes:` 줄)을 둔다.
  항목은 `decisionId`(`<chg>#approval`, `<chg>#d<i>`, `crv_…`, `ir_…`, `ao_…`), `kind`(`observation`은 관찰의 AI 결정), `decidedBy`, `decidedAt`, `decision`, `reason`, `evidence`,
  `state`(`standing`·`reverted`·`superseded`), `overrideArgv`다. `subject`는 대상 ID를 담는다. 바깥 커밋을 인정한 `observation` 항목은
  `outsideCommits`와, 그 파일이 묶인 Node 중 중요 값(`x-important`)이 있는 것의 `importantNodeIds`를 담는다. decider `ai`에서 바깥 커밋을 인정한
  영향 검토는 행위자 이름·종류와 상관없이 `impact_review` 항목으로 오르고 `subject.outsideCommits`가 붙는다. `kind: approval` 항목에는 `approvedVia`(`ai_decision`, 또는 decider `ai`에서의
  `non_interactive`)와 `approvedAt`이 붙고, 중요 값을 바꾼 승인(사람이 대화에서 동의해 터미널 없이 기록한 것)이면 `important: true`와 `importantChanges`가 붙는다
  (텍스트는 `[approval, standing, important]`와 `IMPORTANT_CHANGE:` 줄). 그 ChangeSet이 `content.x-notInCode` 항목을 더했으면(Node에 이미 있던 항목은 빼고) `designKept[{nodeId, key, term, why}]`가
  붙는다(텍스트는 항목마다 `design kept <KEY>: <term> — <why>`, [코드에 없는 용어](content-schemas.md#코드에-없는-용어-x-notincode)). 승인 없이 적용된 ChangeSet은 피드에 없다. 순서와 `decidedAt`은 Core가 커밋·기록한 시각이다. `--since`는 decisionId나 RFC 3339 시각이고 없는 ID는 `UNKNOWN_DECISION`이다.
- `decisions ack`는 사람의 확인을 `.inspan/decision-acks/dack_*.json`에 추가한다(`kind: decision_ack_result`). 터미널에서 `yes N`을 묻고,
  터미널이 아니면 `NON_INTERACTIVE_REVIEW`, 사람의 무인 실행만 `--non-interactive`다(decider가 `ai`이면 `--non-interactive`도 `INVALID_ACK`).
  `ai:` 이름은 `INVALID_ACK`다. 호스트 AI는
  `config ai-decides`와 `decisions ack`를 실행하지 않는다.

### 중요 값과 유지 기록: important

```bash
inspan important --format text
inspan important --node FEAT-001 --format json
inspan important --unresolved
inspan important keep FEAT-001 --path /content/description --asked "요청 원문" --reason "t04에서 사람이 유지하기로 한 값"
inspan important keep FEAT-001 --path /content/description --ai ai:claude --asked "요청 원문" --reason "유지 이유" --ref T-10 --requested '"5000"'
inspan important keep FEAT-001 --path /content/description --by "이름" --reason "그 사람의 말"
inspan important keep FEAT-001 --path /content/regions --value '"US"' --by "이름" --reason "그 사람의 말"
inspan important keep FEAT-001 --path /content/description --ai claude --asked "요청 원문" --reason "유지 이유" --format json
```

`important`(읽기 전용, 기본 JSON)는 중요로 표시된 값(`content.x-important`)을 모두 보인다(`kind: important_values`). `items`는 live Node의
항목마다 `nodeId`·`key`·`title`·`layer`·`path`·`value`·`holds`(그 경로에 값이 아직 있는지)·`why`·`sourceRefs`·`marked`(표시한 가장
최근 ChangeSet의 `changeSetId`·`at`·`by`, 커밋 저널에 없으면 `null`)·`events`·`unresolvedKept`이고 층·key·경로 순이다. `events`는 시간순으로
`marked`(그 항목을 쓴 ChangeSet), `changed`·`removed`(항목을 깬 ChangeSet과 승인자: Apply Engine의 `broken_important` 판단), `kept`(세션이나
AI가 유지한 기록), `kept_by_person`(사람이 유지를 말한 기록. `terminal: false`면 텍스트에 `recorded without a terminal`)이다. 한 경로에
항목이 여럿이면(배열 원소마다 하나) 그 항목의 값에 맞는 이벤트만 싣는다. `unmarked`는 더 이상 표시되지 않은 값과 그 이벤트, `waiting`은 사람의
결정을 기다리는 값(Node·경로·값마다 한 행: `choice`, `keepArgv`, 가장 최근 기록의 준비 파일이 아직 같은 ChangeSet으로 그 항목의 같은
변경을 물으면 `personArgv`·`applyArgv`, 아니면 `changeHow`), `unresolved`는 그 기록 수다.
`--node KEY`는 그 Node만(더 이상 표시되지 않은 값 포함), `--unresolved`는 결정을 기다리는 값만 남긴다. 범위는 중요 값이 있는 live Node와
기록이 있는 Node이고 그 Node를 쓴 커밋 저널만 읽는다.

`important keep KEY --path PATH`는 그 값을 바꾸지 않고 유지했다는 기록 하나를 `.inspan/important-kept/ik_<32hex>.json`에 더한다.
기본 출력은 텍스트로, `important keep: <status> <id>: <KEY> <path> kept by <누가> (<state>)` 한 줄과 미해결이면 사람의 keep 줄이다.
`--format json`(keep 앞이나 뒤)은 기록 전체(`kind: important_kept_result`, `status` `recorded`·`already_recorded`, `record`)를 낸다. 모델은 바꾸지 않는다. PATH가 live Node의 `x-important`
항목이 아니면 `NOT_IMPORTANT`(메시지에 표시된 경로)다. 한 경로에 항목이 여럿이면(배열 원소마다 하나) `--value JSON`(JSON이 아니면 문자열)으로
고르고, 없으면 `INVALID_INPUT`(메시지에 값들)이다. 이때 `keepArgv`와 `change`의 keep 줄에도 `--value`가 붙는다. 누가 유지했는지는 `--ai NAME`(`ai:<name>`, 이름만 주면 맞춘다), `--by NAME`(사람,
`ai:` 이름과 `session`은 `INVALID_INPUT`), 둘 다 없으면 `session`이다. AI·세션은 `--asked`(요청 원문)와 `--reason`이 필요하고, 사람은
`--reason`(그 사람의 말)만 필요하다. `--requested JSON`은 요청한 값(JSON이 아니면 문자열), `--ref`는 티켓(반복, 공백 없이 200자, 20개까지)이다.
같은 내용은 같은 기록이다. 사람의 기록 ID에는 그것이 해소하는 미해결 기록이 들어가므로, 새로 멈춘 기록 뒤 같은 사람의 같은 말은 새
기록이다. 사람의 기록은 `terminal`(TTY에서 입력했는지)을 남기고 `resolution`·이벤트·`log`에 싣는다. `--wait` 기본값은 0이다. 호스트 AI는 요청이 중요 값과 충돌해 Proposal을 쓰기 전에 유지하기로 했을 때 이것을
실행하고, `--by`는 사람이 대화에서 유지를 말했을 때 그 이름과 말로만 쓴다.

기록 형식은 [important-kept 스키마](../schemas/important-kept.schema.json)이고 상태는 읽을 때 정한다: 사람의 기록은 그 자체로
`resolved`, AI·세션 기록은 (Node, 경로, 값)이 같은 항목에 대해 그 뒤 커밋된 ChangeSet의 승인된 요청이 그 항목을 바꾸거나 지웠으면(`changed`·`removed`, 승인자 포함) 또는 그 뒤
사람의 기록이 있으면(`kept_by_person`) 먼저 일어난 쪽으로 `resolved`, 그 항목이 live Node에 더 이상 없으면 `unmarked`, 아니면 `unresolved`다.
`unresolved`는 `decisions`의 `importantKept`, open-items `important`, `context`, `log`에 보인다. Node를 완전 삭제하면 그 기록도 지운다.
`change`가 멈출 때의 기록은 항목과 `requestHash`마다 하나다. 같은 ChangeSet을 같은 파일에 다시 준비해 그 항목을 같게 바꾸면 미해결 기록을
다시 쓰고, 다른 요청(다른 ChangeSet·파일·변경)은 새 기록이라 사람의 줄은 가장 최근 요청을 가리킨다. 기록 하나를 읽지 못하면(`INVALID_IMPORTANT_KEPT`) `log`는 `importantKeptError`를, `decisions`는
`importantKept.error`(`unresolved: null`)를 싣고 나머지 결과는 그대로 낸다.

## 출력·종료 코드

정상 명령 결과는 stdout의 JSON이다. `--out`을 사용해도 같은 JSON을 stdout에 출력하며, `--out` 파일은 stdout과
바이트까지 같은 텍스트다(키는 결과의 순서, 들여쓰기 2).
예외는 다음과 같다.
- `export`: 항상 JSON Lines(줄마다 압축 JSON 객체 하나)다. `--out`이면 파일에만 전부 쓰고 stdout에는 커서 줄 하나를 낸다.
- `render --out`·`report --out`: 문서 본문은 파일에만 쓰고 stdout에는 `content`를 뺀 메타데이터에
  `contentOmitted: true`, `contentBytes`, `outputPath`를 더해 출력한다.
- 큰 데이터 문서(`scan inventory`·`scan index`·`bulk scan`·`bulk index`·`bulk map`·`bulk status`·`bulk inflight`·`bulk split`·`bulk where`,
  `bulk map --format markdown|html` 포함):
  `--out`을 주면 파일에만 전체를 쓰고 stdout에는 요약을 낸다. 요약은 배열과 `counts`·`git` 밖의 객체를 뺀 결과에
  `contentOmitted: true`, `omittedKeys`, `contentBytes`, `outputPath`를 더한 JSON이다(`bulk map` 문서 형식이면 `format`·`lang`도).
  비어 있지 않은 `warnings`(맞는 파일이 없는 `--role` 규칙 등)는 요약에 남긴다. `bulk inflight`는 `contested`·`contestedUpdates`·
  `sharedSources` 수와 `mine`의 스칼라를, `bulk split`은 `groupCount`와 `skipped`를 더한다.
  `bulk status --out`은 구역 목록(`sections`)과 분류 대기 파일 목록(`unclassified`)만 빼고 진척·묶음·경고는 stdout에 남긴다(`--summary`와 같은 보기).
  기존 파일·없는 부모·보호 경로인 `--out`은 계산 전에 `OUTPUT_WRITE_FAILED`(종료 코드 2)로 거부하고 stdout에는 아무것도 내지 않는다.
  `restructure-context --out`과 `bulk section --format markdown --out`은 일반 규칙대로 stdout에도 같은 결과를 낸다.
  둘 다 고른 Node·구역 하나의 범위라 크기가 프로젝트·문서 전체에 비례하지 않고, host AI가 stdout으로 바로 읽는 검토 입력이다.
- 새 장부 revision을 쓰는 `bulk batch`·`bulk link`·`bulk decide`·`bulk merge`의 `--out`: 장부는 파일에만 쓰고 stdout에는 큰 데이터 문서와 같은
  요약(장부의 스칼라 값·`contentOmitted`·`omittedKeys`·`contentBytes`·`outputPath`)을 낸다. `batch`·`link`는 그 묶음의
  `batch`(`batchId`·`proposalId`·`chars`·`revision`·`sectionCount`)를, `batch`는 `briefOutput`(`--text-out`이면 `textOutput`)을, `decide`는 이번에 더한 판단 수 `decided`를,
  `merge`는 `merged`(`added`·`updated`·`renamed`·`duplicates`·`decisions`·`mergedHashes`)를
  더한다. 기록이 실패하면 계산된 장부 전체를 stdout에 낸다. `--out`이 없으면 stdout은 새 장부 전체다. 장부에는 `--replace`가 없다(사슬의
  `previousHash`가 가리키는 파일을 지키기 위해서다): 기존 파일이면 `OUTPUT_WRITE_FAILED` 메시지가 다음 이름 `ledger-<revision>.json`을 제안한다.
그 밖의 명령에서 Core 작업은 성공했지만 `--out` 기록만 실패하면(기존 파일·없는 부모·보호 경로) 계산된 결과를
stdout에 그대로 출력하고 stderr에 `OUTPUT_WRITE_FAILED`를 내며 종료 코드는 2다. 큰 데이터 문서도 사전 검사 뒤의 기록 실패(권한·디스크)는
같은 규칙으로 전체 결과를 stdout에 낸다. `bulk section --format markdown`은 같은 markdown을,
`drift --suggest-out`은 초안 없이 접은 보기를, `implementation-check --suggest-out`은 초안 없는 확인 결과를 낸다.
stdout/stderr의 JSON은 리다이렉트 환경과 로컬 문자 인코딩에 관계없이 UTF-8 바이트로 출력한다.
파이프로 읽는 프로그램도 UTF-8로 해석해야 한다. 임베딩의 텍스트 전용 스트림은 Unicode 문자열을 받는다.
실행 전 오류는 stderr의 `{"error": {"code", "message", "action", "retryable", …}, "exitCode": N}` 형식이다(`N`은 프로세스 종료 코드).
적용 중 실패는 Core의 ApplyResult JSON을 stdout에 반환할 수 있으므로 종료 코드와 결과를 함께 본다.

**드라이버 출력.** 오케스트레이터나 루프가 결과로 분기하도록 다음을 붙인다. 오류 객체(stderr, GUI 오류 본문도 같다)의
`action`은 다음 한 걸음, `retryable`은 같은 호출을 그대로 다시 해도 되는지다. `action`은 고정 어휘다.

| `action` | 코드 | `retryable` |
| --- | --- | --- |
| `retry` | `STORE_BUSY`, `GENERATED_DOC_CHANGED`, `AUDIT_SAMPLE_MOVED` | true |
| `recover` | `RECOVERY_REQUIRED`, `RECOVERY_CONFLICT` | false |
| `recompile` | `STALE_REVISION`, `KEY_CONFLICT` | false |
| `prepare_again` | `PRECONDITION_CONFLICT`, `APPROVAL_CONFLICT` | false |
| `ask_person` | `NON_INTERACTIVE_APPROVAL`, `APPROVAL_REQUIRED`, `AI_DECIDES_OFF`, `AI_NOT_DECIDABLE` | false |
| `fix_input` | `INVALID_INPUT`, `COMPILE_ERROR`, `GENERATED_DOC`, `GENERATED_DOC_EDITED`, `GENERATED_DOC_INVALID`, `PROPOSAL_ID_REUSED`, `AI_DECISION_MISMATCH`, `AI_DECISION_UNRECORDED`, `UNKNOWN_DECISION`, `UNKNOWN_CURSOR`, 그 밖의 `INVALID_*` | false |
| `none` | `ALREADY_APPLIED` | false |
| `inspect` | `STORE_ERROR`, `INTERNAL_ERROR`, 그 밖의 모든 코드 | false |

`RECOVERY_REQUIRED`·`RECOVERY_CONFLICT`는 멈춘 저널을 `txIds`·`erasureIds`로 밝히고 `nextArgv`에 `["inspan", "recover", <id>]`를 하나씩 담는다.
완전 삭제(`er_`)가 먼저다(다른 복구보다 먼저 이어야 한다). `recover`는 `tx_`·`er_` ID를 모두 받는다. `apply`·`recover`·`change`의
ApplyResult가 `status: recovery_required`이면 `txIds: [transactionId]`가 붙는다.

`exitCode`(프로세스 종료 코드)는 드라이버 결과의 stdout JSON 마지막 키로 붙는다: `change`, `apply`, `recover`, `finish`, `fix`, `open-items`,
`validate`, `implementation-check`, `decisions`, `answers`, `audit`, `artifact-observation record`, `config loop-mode`, `config ai-decides`,
`config migration`. `apply`·`recover`의 stdout은
`apply-result.schema.json` 객체에 `next`·`observations`(해당할 때)·`exitCode`를 더한 것이다. 저장했다 다시 읽는 문서 출력(`get`, `context`,
`compile`, `prepare`, `approve`, `rollback`, `delete`, `restore`, export 등)에는 붙지 않는다(`approve`는 prepare 출력의 해시를 본다).
`OUTPUT_WRITE_FAILED`·apply 거부로 stdout에 결과가 함께 나오면 그 결과의 `exitCode`는 2다. 텍스트 출력에는 없다. 종료 코드 집합은 아래 표 그대로다.
도움말·버전·argparse의 사용법 오류는 일반 텍스트다(사용법 오류는 종료 코드 64). 사용법 오류는 그 명령의 usage(모르는 인자도 최상위가 아니라 그 인자를 받은 하위 명령의 usage)와
`<prog>: error: …` 뒤에 `hint:` 한 줄을 붙인다: 값 없는 `--project`는 앱 폴더를 주거나(`--project .`) 빼면 작업 폴더에서 찾는다는 것,
없는 명령은 가까운 명령 이름과 `inspan --help`, 그 밖은 `<prog> --help`.
`--이름`으로 시작하고 공백이 든 단어는 파싱 전에 `INVALID_INPUT`(종료 2)이다. 단, 공백 앞 첫 부분이 옵션 이름이거나 뒤 부분 중 하나가
`--`로 시작할 때만이다. 첫 부분에 `=`가 있는 단어(`--reason=Keep the rows`), 옵션이 받는 값 자리의 단어(값 하나를 받는 옵션 뒤,
`--evidence REF DESC`·`--confirm-edge E 이유`처럼 값 여럿을 받는 옵션의 값들), 맨 `--` 뒤의 단어는 보지 않는다. 옵션 여럿이 인자
하나로 넘어온 것(zsh는 `$VAR`를 단어로 나누지 않는다)이라 메시지는 단어마다 따로 넘기라고(배열 `"${B[@]}"`) 말한다.
stdout을 읽는 쪽이 먼저 닫히면(`inspan bulk status … | head`) stderr 출력 없이 141로 끝난다. 명령 도중 프로젝트 파일의
Broken pipe는 그대로 `STORE_ERROR`다.

| 코드 | 의미 |
| --- | --- |
| 0 | 성공; 복구 명령에서 안전하게 rolled_back 된 경우도 성공 |
| 1 | validate의 구조 검증 실패(`--fail-on warning`이면 경고도), `repair --check`가 깨진 레코드를 찾음, validate-proposal의 Proposal 오류, quality가 구조 오류로 not_checked, `render`(stdout)의 `validation.structural: failed`, implementation-check가 `incomplete`, `drift --fail-on warning`·`bulk drift --fail-on warning`에서 경고가 있음, `open-items --fail-on`으로 고른 범주에 항목이 있음(확인하지 않은 범주는 `draft`, 0), `artifact-observation record` 묶음에 기록하지 못한 파일이 있음, `render --doc|--docs`가 문서 하나라도 거부함(`status: partial|refused`), `change`의 Proposal 오류, `finish`·`fix`가 끝나지 않음(`needs_binding`·`needs_reason`·`observe_failed`·`open` 등) |
| 2 | 입력·승인·충돌·저장소 오류, apply 실패/rolled_back, `change`의 apply 거부(`apply_refused`), 복구 충돌, `OUTPUT_WRITE_FAILED`, 승인 미확인 |
| 3 | `INTERNAL_ERROR`: 예상하지 못한 내부 오류(입력·저장소 오류가 아닌 `KeyError`·`TypeError` 포함). stderr JSON에 `type`(예외 이름)이 붙고 `INSPAN_DEBUG=1`일 때만 traceback을 추가로 출력한다 |
| 4 | `change`가 승인이 필요해 prepare 뒤 멈춤(`status: approval_required`, `next`에 `apply --approve` 한 줄, `nextSteps`에 approve·apply 두 줄). `finish`·`fix`가 제출한 연결 변경이 승인을 기다릴 때도 같다(AI 결정 모드에서 AI가 결정할 수 있으면 결과에 `decideArgv`, `blockedOn`에 `ai_decision`). `finish`의 Edge 결정은 멈추지 않고 `waitingOnPerson`에 남는다(AI가 결정할 수 있으면 그 항목에 같은 finish 호출에 AI 결정을 더한 `decideArgv`) |
| 5 | `apply`·`change --observe`가 적용은 했지만 관찰 일부·전부를 기록하지 못함(`observations.status`가 `partial`·`failed`) |
| 64 | argparse 사용법 오류(모르는 명령·옵션, 빠진 인자, 허용되지 않는 값, 함께 쓸 수 없는 옵션). 오류 봉투 없이 usage와 `hint:` 줄만 일반 텍스트로 낸다 |
| 75 | 같은 명령을 그대로 다시 실행하면 되는 오류(`retryable: true`: `STORE_BUSY`, `GENERATED_DOC_CHANGED`, `AUDIT_SAMPLE_MOVED`). 적용된 것은 없다. `change`의 `apply_refused`도 원인이 이 코드면 75다(써 둔 `.plan.json`이 다시 실행을 막으면 `--replace`) |
| 130 | `INTERRUPTED`: Ctrl-C로 중단 |
| 141 | stdout이 먼저 닫힘(파이프). 오류 봉투 없음 |

stderr의 `code`는 호출자가 문자열 대신 분기할 기준이다. 자주 쓰는 값은
`INVALID_INPUT`(잘못된 JSON·64단을 넘는 중첩·없는 ID·범위 밖 인수·없는 입력 파일 `input file not found: <path>`), `STORE_ERROR`(저장소 오류),
`COMPILE_ERROR`, `STALE_REVISION`, `ALREADY_APPLIED`(같은 Proposal이 이미 적용됨, `changeSetId`), `PROPOSAL_ID_REUSED`(같은 `proposalId`에 다른 내용), `APPROVAL_REQUIRED`, `CHANGESET_PENDING_APPROVAL`, `CHANGESET_NOT_APPLIED`, `OUTPUT_WRITE_FAILED`, `NON_INTERACTIVE_APPROVAL`,
`APPROVAL_NOT_CONFIRMED`, `APPROVAL_CONFLICT`, `APPROVAL_REJECTED`, `AGENT_BRIEF_MISSING`, `AGENT_SECTION_UNKNOWN`, `ADAPTER_NOT_INSTALLED`, `ADAPTER_BLOCK_MALFORMED`, `ADAPTER_BLOCK_MODIFIED`, `ADAPTER_HOOK_CONFLICT`, `BROKEN_RECORD`, `INVALID_MODEL`, `INTERNAL_ERROR`다. `STALE_REVISION`은 Proposal을 쓴 뒤 모델이 바뀌어 `expectedRevision`만 어긋난 compile 거부다. `staleRevisions: [{opId, targetId, currentRevision, changedBy}]`의 대상을 다시 읽고 연산을 새 revision으로 고쳐 쓰면 된다. CLI는 현재
revision(`currentRevision`)과 그 revision을 쓴 커밋된 변경(`changedBy: {changeSetId, transactionId}`, `inspan trace`로 확인)을 더한다.
Core 밖 편집이나 init이 쓴 바이트면 `changedBy`가 없다. prepare/apply의 `PRECONDITION_CONFLICT (revision or beforeHash changed)` 메시지도
기대·현재 revision과 마지막 변경을 말한다. 다른 오류가 함께 있으면 `COMPILE_ERROR`다. `inspan validate-proposal`도 같은 목록을 `staleRevisions`로 보고한다. basis `authored`인 Artifact 연산의 compile 거부는 `AUTHORED_FILE_MISSING`, `AUTHORED_BINDING_OUT_OF_SCOPE`, `UNKNOWN_CHANGESET`이다([검사](proposal-compiler.md#artifact-연산의-basis)). 없는 ID 메시지는
`unknown node n_x`처럼 따옴표 없이 출력한다. 깨진 모델 레코드는 조회를 막지 않는다([깨진 레코드가 있을 때](#깨진-레코드가-있을-때)).
`inspan validate`가 모든 오류를 보고한다.

ApplyResult와 오류 코드의 계약은 [Apply Engine 문서](apply-engine.md)를 따른다.

## 개발 검증

```bash
python -m unittest discover -s tests -v
python tools/check_distribution.py
node --test tests/fixtures/todolist/tests/todo.test.mjs
python -m unittest discover -s tests/fixtures/todolist/tests -p 'test_*.py' -v
```

설치한 wheel에 동일한 CLI 사용자 흐름 테스트를 수행할 수 있다. 테스트는 임시 앱 디렉터리와
가상의 승인만 사용하며 기존 TodoList 모델을 바꾸지 않는다.

```bash
INSPAN_TEST_CLI=/path/to/isolated-venv/bin/inspan \
  python -m unittest discover -s tests -p test_cli.py -v
INSPAN_TEST_CLI=/path/to/isolated-venv/bin/inspan \
  python -m unittest discover -s tests -p test_agent_adapter.py -v
```

`INSPAN_TEST_CLI`에 `/path/to/isolated-venv/bin/inspan`을 넣으면 동일한 테스트를
설치한 `inspan` 진입점으로 실행한다.

호스트 AI의 실제 행동은 [호스트 행동 평가](evals.md) 하네스로 잰다. 단위 테스트에 포함되지 않고, 사람이 실행할 때만
호스트(`claude -p`, `codex exec`)를 임시 폴더에서 돌린다. CLI가 없으면 `HOST_NOT_FOUND`로 멈춘다.

```bash
python3 tests/evals/run.py --list
python3 tests/evals/run.py --check-tasks
python3 tests/evals/run.py --host claude|codex|reference (--task ID ... | --all) --out DIR \
  [--host-command PATH] [--host-args ARGS] [--model NAME] [--timeout SECONDS] [--inspan PATH] [--keep-workdir]
python3 tests/evals/run.py --rescore DIR
python3 tests/evals/run.py --compare BEFORE AFTER [--out FILE] [--format markdown|json]
```

CI 실행 환경은 [CI 워크플로](../.github/workflows/core.yml), 기능별 검증 기준은
[테스트 계약](../tests/README.md)에 모은다. 개발 환경과 변경 기준은
[기여 안내](../CONTRIBUTING.md)를 참고한다.

## View 문서 출력

현재 View 문서는 `inspan render <View ID> --format markdown|html [--lang en|ko] [--compact] --out <새 파일>`로 출력한다.
`--compact`는 목차·앵커·배지 줄·Node ID 없는 간결 Markdown이다(`--format html`과 함께 쓰면 `INVALID_INPUT`).
stdout은 JSON, 파일은 UTF-8 문서 본문이며 JSON 모델은 변경하지 않는다. `--out`을 주면 stdout의
JSON은 본문을 반복하지 않고 `contentOmitted: true`와 `contentBytes`를 보고한다. `--out` 없이 실행하면
`content`를 포함한다. 모델에 오류가 있으면 깨지거나 없는 Node를 자리표시로 둔 문서를 stdout에 내고
(`brokenReferences`, `validation.structural: failed`, 종료 코드 1) `--out`은 `INVALID_MODEL`로 거부한다.
[Renderer 계약](view-renderer.md)을 참고한다.

[생성 문서](view-renderer.md#생성-문서)(표지가 있는 등록 파일)는 View ID 대신 경로로 쓴다. `render`가 파일과 `.inspan`을 쓰는 경우는 이것뿐이다.

```bash
inspan render --doc docs/flow.md                      # 한 문서(반복 가능): 렌더해 교체하고 관찰을 남긴다
inspan render --docs                                  # current가 아닌 생성 문서 전부
inspan render --doc docs/flow.md --reason '<why the hand edit may go>'            # edited, person decider
inspan render --doc docs/flow.md --ai ai:<name> --reason '<why>' --evidence '<commit or file>' '<what it showed>'   # edited, AI 결정 모드
```

- 형식·언어·frontmatter는 표지가 정하므로 View ID·`--out`·`--format`·`--lang`·`--compact`와 함께 쓰면 `INVALID_INPUT`이다.
  `--reason`·`--ai`·`--evidence`는 `--doc`·`--docs`와만 쓴다.
- 손으로 고친 문서(`edited`)는 acknowledgement 없이 `GENERATED_DOC_EDITED`(그 문서만 거부, `nextArgv`에 낱말을 붙인 줄)다. loop 모드의
  person `--reason`은 `LOOP_REASON_REFUSED`(2), AI 결정 모드에서 `--ai` 없는 `--reason`은 `INVALID_INPUT`(2, `nextArgv`)이다.
- 생성 문서가 아닌 경로·구조 오류 모델은 호출 전체를 거부한다(`GENERATED_DOC_INVALID`·`INVALID_MODEL`, 2). `invalid`·`orphan` 문서는 그 문서만
  `GENERATED_DOC_INVALID`, 판정 뒤나 쓴 뒤 기록 전에 바뀐 파일은 `GENERATED_DOC_CHANGED`(관찰을 남기지 않음, 다시 실행)다.
- stdout은 `kind: generated_docs_write`(`status: written|current|partial|refused`, 문서마다 `results`)다. 종료 코드는 0(모두 썼거나 current), 1(`partial`·`refused`), 2(입력 오류)다.

## 설계 점검 보고서

`inspan report design-status --format markdown|html [--out <새 파일>] [--top-impact N] [--recent N]
[--diagram auto|full|summary|none] [--no-drift] [--lang en|ko]`(기본 영어)는 설계 상태(구조 검증·관계·파급 범위·품질·구현 연결·테스트 근거·
최근 변경·남은 일)를 한 문서로 낸다. 남은 일 절은 `inspan open-items`와 같은 목록이다. `--out` 규칙은 `render`와 같다.
[보고서 계약](report.md)을 참고한다.

## 로컬 GUI

`inspan gui [--project P] [--port N] [--no-browser] [--export-dir DIR] [--read-only] [--work-dir DIR] [--ledger L --index I [--root DIR] | --no-ledger]`는
`127.0.0.1`에 로컬 GUI를 띄운다. 기본으로 검토 탭에서 고른 결정(제안 Edge의 확정·거절·다시 열기)을 배치로 준비하고 보류를 기록할 수 있다.
`design/`에서 승인을 기다리는 준비 요청은 승인 대기 카드의 검토 패널에서 사람이 승인·적용·거부할 수 있다([GUI](gui.md)).
`--read-only`를 주면 이 쓰기를 모두 끄고 띄운다. 검토 탭은 배치와 보류를 읽기만 하고, 승인 대기 패널은 복사할 줄만 보인다.
검토 배치에 대해 GUI가 하는 일은 compile과 prepare까지이고, 배치의 승인(`inspan approve`)과 적용(`inspan apply`)은 터미널에서 한다. 검토 탭의 [배치 준비]가 배치를 만들면
배치 카드가 터미널에서 실행할 한 줄 `inspan apply <세션 폴더>/prepared.json --approve --project <앱 폴더>`를 복사할 수 있게 보인다
([apply --approve](#apply---approve). 승인이 필요 없는 배치는 `--approve` 없는 적용 줄이다). 닫힌 「단계별로 실행」에는 같은 일의 두 줄
`inspan approve <세션 폴더>/prepared.json --out <세션 폴더>/approval.json --by <name>`,
`inspan apply <세션 폴더>/prepared.json --approval <세션 폴더>/approval.json --project <앱 폴더>`가 있다.
승인 줄의 `<name>`은 사람이 자기 이름으로 바꾼다. 줄의 맨 끝에 있어서, 바꾸지 않고 붙여 넣으면
셸이 문법 오류로 거부하고 아무것도 실행하지 않는다. 적용한 뒤 화면의 「모델이 바뀌었습니다」를 누르면 그 배치가 적용됨으로 보인다.
초안이 브라우저에 주소(포트)마다 따로 남으므로 검토 탭에서 결정을 모을 때는 `--port`를 고정해 둔다.
`--work-dir`는 검토 세션과 보류 기록을 두는 폴더다(기본 `<앱 폴더>/design/gui/`). `--read-only`여도 받아 그 기록을 읽는다.
`--export-dir`처럼 `.inspan`, 잠금 파일, `.git` 안은 거부하고, 폴더가 아닌 것이 있는 경로(또는 가장 가까운 있는 상위 경로가 폴더가 아닌 경로)도
시작할 때 거부한다(종료 코드 2, `INVALID_INPUT`).
`--root`는 옮긴 원본 폴더에서 색인을 읽는다(bulk `--root`와 같다).
기본 포트는 0(빈 포트)이고 stderr에 URL 줄, project·export folder 줄, review 모드와 work folder 줄을 출력한다. 포트가 쓰이고 있으면 `GUI_PORT_IN_USE`(종료 코드 2).
Ctrl+C로 멈추면 `{"status": "stopped", …}`를 출력한다. [GUI 문서](gui.md)를 참고한다.

## 없는 명령과 기능

`graph`, `link/unlink` 전용 단축 명령은 없다.
새 세션의 독립 AI 행동 평가는 [호스트 행동 평가](evals.md) 하네스로 사람이 실행하며, 결과·대화 기록은 지정한 로컬 출력 폴더에 보관한다.
Adapter 설치 성공과 실제 호스트의 지침 수행은 구분한다.
Compiler의 link/unlink/update_edge Proposal은 기존 `compile → prepare → apply`로 실행한다.
지침과 결정적 재현 테스트의 성공을 실제 AI 행동 검증으로 표시하지 않는다.

## 스캔 설계와 답·정리·감사

`scan outline`, `answers`, `config migration`, `audit start|record`는 [스캔 설계 작업 흐름](scan-workflow.md)의 진입점이다. `answers`는 질문의 `items` 입력 또는 draft의 `settle` 입력을 받아 Proposal을 만들며, `--out`은 `.inspan/` 밖의 새 파일이다. 질문에는 `--max-answers`, 정리에는 `--max-ops`·`--drop-stale`를 쓴다. `open-items --fail-on scan|cutover`는 각 단계의 완료 조건을 검사한다.
