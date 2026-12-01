# 대량 입력 CLI — 폴더에서 묶음·장부까지

`inspan bulk`는 폴더 하나를 통째로 받아 **필요한 것만 골라, 여러 번에 나눠, 빠짐없이 모델에 넣고, 얼마나 넣었는지 보이게**
하는 작업 문서를 관리한다. Core는 자르기·해시·장부·개수 세기를, host AI는 뜻 해석을 맡는다. 어떤 명령도 Node를 만들거나
승인하지 않으며 모델·이력 파일을 쓰지 않는다. 프로젝트를 읽는 명령(`ledger init`, `batch`, 장부 `status`, `drift`, GUI 카드)은
공용 읽기 게이트를 거치므로 파생 캐시(`.inspan/cache/`)는 갱신될 수 있다.

```
폴더 → ① scan·classify → ② index → ③ batch → Scanner → link → compile → prepare → approve → apply → ④ status → ⑤ drift·rebase
```

## 작업 문서

| 문서 | `kind` | 만드는 명령 | 담는 것 |
| --- | --- | --- | --- |
| 카탈로그 | `input_catalog` | `bulk scan`, `bulk classify` | 파일별 경로·크기·SHA-256·텍스트 여부·제안 분류·사람 분류, 건너뛴 항목과 이유, 적용한 규칙 |
| 구역 색인 | `section_index` | `bulk index`, `scan index` | 설계·참고 텍스트를 제목 단위로 자른 구역: 고정 ID, 본문 해시, 줄 범위, 부모, 잎 여부. `origin`(`input_catalog`·`scan_inventory`), scan 색인은 구역마다 그 안의 인벤토리 사실 ID(`factIds`) |
| 장부 | `ledger` | `bulk ledger init`, `batch`, `link`, `decide`, `rebase`, `merge` | 묶음(구역 목록·`proposalId`·revision, `link --proposal-file`이 복사한 질문·가정·계획 `plannedNodes`·`plannedUpdates`·`plannedEdges`·`plannedArtifacts`)과 Node가 되지 않는 판단(reference / excluded / deferred), 색인 해시와 위치와 무관한 내용 해시(`indexContentHash`), rebase가 남긴 옛 scan 파일·사실 ID → 경로(`previousFileIds`), merge가 흡수한 다른 갈래 머리(`mergedHashes`) |
| 묶음 지시서 | `batch_brief` | `bulk batch --brief-out`(JSON, 본문만은 `--text-out`) | host AI에 건네는 구역 본문(표식 줄 포함), 우선 참조, 묶기 전 상태, 빈 제목(`emptyHeadings`), 사본 구역의 원본(`copyOf`)과 원본 구역의 사본(`copies`), 아직 적용 전인 다른 묶음(`inflight`, `--max-chars` 안, 넘친 수 `inflightOmitted`). scan 색인이면 구역마다 `fileId`·`factIds`(`--inventory`면 사실 이름 `facts`) |

스키마는 `schemas/v0.0.1/bulk-input.schema.json`의 `$defs`다. 모든 문서는 `.inspan` 밖에 두고 `--out`은 기존 파일을 덮어쓰지
않는다(intake와 같은 관례). 장부에는 `--replace`가 없다: 덮어쓰면 다음 revision의 `previousHash`가 가리키는 파일이 사라진다.
기존 파일을 `--out`으로 주면 `OUTPUT_WRITE_FAILED` 메시지가 다음 파일 이름(`ledger-<revision>.json`)을 제안한다. `batch`·`drift`는 `--out`과 `--brief-out`·`--suggest-out`을 모두 먼저 검사해 하나라도 쓸 수
없으면 아무 파일도 만들지 않는다. 카탈로그·색인은 같은 폴더에 두 번 돌리면 바이트가 같다. 장부는 revision과 `previousHash`를 남긴다.

## ① 카탈로그와 분류

```sh
inspan bulk scan ./docs --out catalog-1.json
inspan bulk classify catalog-1.json --actor "user" --rule '**/*.jpg=exclude' --rule '**/*.md=reference' --rule 'arc/**=design' --out catalog-2.json
inspan bulk classify catalog-2.json --actor "user" --file f_<id> --as exclude --note "초안" --out catalog-3.json
inspan bulk status catalog-3.json
```

- 숨김 항목, `.inspan`, `.git`, 심볼릭 링크, 20 MiB 초과, 읽기 실패는 `skipped`에 이유와 함께 남는다. 파일 2,000개 상한.
- 폴더가 Git 저장소 안이면 Git이 무시하는 경로(`.gitignore` 등, `git ls-files --others --ignored --exclude-standard --directory`)는 읽지 않고 `skipped`에 `ignored`로 남는다. 무시된 폴더는 폴더 하나로 남는다(예: `node_modules`). Git 밖이거나 Git이 답하지 못하거나 스캔 폴더 자체가 무시된 폴더 안이면(사람이 고른 폴더라 그대로 읽는다) 이 단계는 없다. 경로는 NFC로 비교한다.
  열 수 없는 하위 폴더는 `unreadable`, 줄바꿈이 든 이름·1,024자를 넘는 경로·NFC로 같아지는 두 이름은 `unportable_path`다. 폴더
  자체를 열 수 없으면 `FOLDER_MISSING`이다. `skipped` 경로는 표시용이라 제어 문자를 `\xNN`으로 바꾸고 1,024자에서 자른다.
- 경로는 NFC로 저장·비교한다(규칙 glob, `--file`, `--rules-from`, `sections --file` 포함). 파일은 디스크 이름으로 연다.
- 제안 분류는 파일 종류만 본다: UTF-8 텍스트는 `reference`, 그 외는 `exclude`. 폴더 이름으로 `design`을 추측하지 않는다.
- 규칙은 상대 경로 glob(`**`는 폴더 경계를 넘고 `*`·`?`는 한 조각 안, `/`로 시작하거나 `.`·`..` 조각이 있으면 `INVALID_RULE`)이며 순서대로 적용해 마지막 일치가 이긴다. `--file`로 적은
  사람 결정은 규칙보다 우선하고 이후 규칙에 덮이지 않는다. `--rules-from <이전 카탈로그>`는 그 규칙과 파일별 결정을 경로로 재적용한다.
- 파일 ID는 내용 해시(`f_` + 16자리)라 파일을 옮겨도 같고, 같은 내용이 둘이면 경로 순서로 `.2`, `.3`을 붙인다.

## ② 구역 색인

```sh
inspan bulk index catalog-3.json --out index.json
inspan bulk sections index.json --file arc/00_컨셉.md --leaf
inspan bulk sections index.json --path 'arc/saas/**'          # 경로 glob(반복 가능)으로 파일 고르기
inspan bulk section index.json sec_<id> --format markdown
```

- 분류가 끝난 카탈로그만 받는다(`CATALOG_INCOMPLETE`). 설계·참고 텍스트만 읽고 바이트가 카탈로그와 다르면 `SOURCE_CHANGED`로 거부한다.
  설계·참고로 분류된 이진 파일은 읽지 않고 색인의 `unindexed`에 이유(`binary`)와 함께 남는다(`scan index`는 묶을 수 없이 큰 파일에 `too_large`도 쓴다). 구역이 200,000개를 넘으면
  `TOO_MANY_SECTIONS`, 색인 스키마 위반은 `INVALID_INDEX`다.
- `.md`·`.txt`는 코드 펜스 밖의 제목마다 구역 하나다(펜스는 같은 문자로, 여는 줄 이상 길이의, 뒤에 아무것도 없는 줄에서만 닫힌다).
  범위는 다음 제목 직전까지라 하위 제목은 별도 구역이고, 첫 제목 앞 내용은 서문
  구역이다. 그 외 텍스트는 파일 전체가 구역 하나다.
- 구역 ID는 제목의 `<a id>` 앵커가 있으면 `경로#앵커`, 없으면 `경로/제목 경로`의 uuid5(고정 namespace)다. 해시는 제목 줄을 뺀 본문만
  (줄 끝 LF, 끝 공백 제거) 대상이다. 본문 수정은 ID 유지·해시 변경, 앵커 없는 제목 수정은 새 구역이다. 앵커 없이 같은 제목 경로가
  반복되면 문서 순서로 접미사를 붙인다. 경로·앵커의 `%`와 `#`는 `%25`·`%23`으로 바꿔 키를 만든다. 스키마에 맞지 않는
  앵커(공백·따옴표·`<>` 포함, 200자 초과)는 앵커로 쓰지 않으며, 제목은 1,000자에서 자른다.
- `section`은 본문을 원본에서 다시 읽어 출력하며 원본이 바뀌었으면 거부한다(`SOURCE_CHANGED`: 안내는 색인을 만든 흐름의
  재색인 순서와 `rebase`). 색인 폴더가 없으면 `FOLDER_MISSING`, 파일만 없으면 `SOURCE_MISSING`이다(`--root`는 아래 「폴더를 옮겼을 때」).
- `sections --path <glob>`는 색인 파일 경로에 맞는 파일의 구역만 남긴다. glob 규칙은 분류 규칙과 같고, 아무 파일에도 맞지 않는 glob은
  `UNKNOWN_FILE`이다.
- `sections`는 구역마다 `counted`(장부가 세는지: 본문이 빈 상위 제목은 `false`)와, 사본 구역이면 `copyOf`(원본 구역 ID)를 낸다.
  맨 위 `counted`는 센 구역 수다. 사본 구역은 두 가지다: 앞선 색인 파일과 바이트가 같은 파일의 구역(scan 파일 ID에 `.2`·`.3`이 붙는 파일),
  그리고 다른 파일의 앞선 세는 구역과 본문 SHA-256이 같은 세는 구역(`CLAUDE.md`와 `AGENTS.md`처럼 파일은 달라도 같은 절을 붙여 넣은 경우).
  구역 단위 사본은 본문이 64바이트(`MIN_COPY_BYTES`) 이상일 때만이고 제목은 보지 않는다. 원본은 색인 순서상 앞 구역이다.
  색인에 없는 사본(예: 무시된 빌드 출력)은 세지 않는다. 둘 다 색인에 저장하지 않고 읽을 때 계산한다(`section_copies`).
- 색인의 `origin`은 만든 명령이다(`bulk index` → `input_catalog`, `scan index` → `scan_inventory`).

## ③ 묶음과 Scanner

```sh
inspan bulk ledger init index.json --project /path/to/app --out ledger-1.json
inspan bulk batch ledger-1.json --index index.json --group sec_<상위> --priority sec_<기준> --id b_01_vision \
  --brief-out batch-1.json --out ledger-2.json
inspan bulk split ledger-1.json --index index.json --path 'backend/**/workorder/**'   # 한도를 넘는 선택을 폴더 단위 묶음 후보로(읽기 전용)
inspan bulk batch ledger-1.json --index index.json --path 'backend/**/workorder/service/**' --brief-out batch-2.json --out ledger-2.json
# host AI(Scanner 역할)가 batch-1.json으로 Proposal 하나를 쓴다
inspan bulk link ledger-2.json b_01_vision --proposal-file proposal.json --out ledger-3.json
inspan compile proposal.json --project /path/to/app --out plan.json   # 이후 prepare → approve → apply는 그대로
```

- 장부가 세는 단위는 잎 구역과 자기 본문이 있는 상위 제목 구역이다. `--group`은 그 제목 아래 단위 전부, `--section`은 하나,
  `--path <glob>`(반복 가능)는 경로가 맞는 파일의 단위 전부다. 셋은 함께 쓸 수 있고 합집합이다. 코드 파일처럼 제목으로 자르지 않는
  파일은 파일 하나가 구역 하나라 `--path`로 폴더를 고른다.
- 지시서 본문은 구역마다 `<!-- section sec_… | 경로#앵커 | 제목 경로 -->` 표식 줄을 앞세운 현재 원문이다. 제목 경로가 없는 구역은
  파일 전체 구역이면 `(whole file)`, Markdown 첫 제목 앞이면 `(preamble)`이다. 기본 상한 40,000자, `--max-chars`로 최대 200,000자.
  구역 하나가 200,000자를 넘는 파일은 `scan index`가 `too_large`로 뺀다.
- 지시서 파일(`--brief-out`)은 확장자와 상관없이 JSON(`kind: batch_brief`)이다. `.md`·`.txt` 이름이면 stderr에 `BRIEF_IS_JSON`
  경고가 난다. 본문만 읽을 파일이 필요하면 `--text-out <파일>`이 지시서의 `text`(표식 줄 + 본문)를 그대로 쓰고 요약에 `textOutput`이 붙는다.
- 선택을 다시 만들 때: `--sections-file <파일>`은 구역 ID 목록(한 줄에 하나·`#` 주석, JSON 배열, 또는 `bulk split` 그룹처럼
  `sectionIds`가 있는 JSON 객체)을 `--section`에 더한다(`split`도 받는다). `--from-ledger <장부> --from-batch <묶음>`은 같은 색인의
  다른 장부에 있는 묶음의 구역과 우선 참조를 그대로 다시 묶는다(`--id` 기본값은 그 묶음 ID, 색인이 다르면 `INDEX_MISMATCH`,
  `--section`·`--group`·`--path`와 함께 쓰지 않는다).
- 상한을 넘으면 `BATCH_TOO_LARGE`이고 메시지가 `bulk split`을 안내한다. `split`은 같은 `--section`·`--group`·`--path` 선택을 받아
  지시서와 같은 방식으로 글자 수를 재고, 한도 안에 드는 폴더는 통째로, 넘는 폴더는 하위 폴더·파일로 나눠 같은 폴더의 이웃 단위를
  경로 순으로 한도까지 묶은 후보(`groups[]`: `folder`·`chars`·`fits`·`sectionIds`·`select`)를 낸다. `select`는 그 묶음만 정확히
  고르는 `bulk batch` 인수(`--path` glob, 안 되면 `--section`)다. 한도를 넘는 파일은 구역 단위로 나누고, 구역 하나가 한도를 넘으면
  `fits: false`로 따로 둔다. 이미 묶였거나 판단이 있는 구역은 빼고 개수만 `skipped`에 둔다(`--include-batched`·`--include-decided`).
  아무것도 쓰지 않으며 묶음은 하나씩, 앞 묶음을 apply한 뒤 만든다. 두 파일을 한 Proposal에 넣을지는 host AI가 정한다.
- scan 색인(`origin: scan_inventory`)의 지시서는 구역마다 `fileId`와 그 구역 안 인벤토리 사실 ID `factIds`를 실어 Scanner가
  `scan:<id>` 근거를 인벤토리를 뒤지지 않고 적게 한다. notes는 어느 색인이든 Scanner 역할(`inspan agent show scanner --brief`, 묶음 구역은
  `--toc`)을 안내한다. 대량 입력 규칙은 Scanner 지침에만 있다. `bulk batch --inventory <인벤토리>`를 주면 구역마다 `facts`(`{id, kind, label, line}`:
  `function addItem`, 제목, import spec, `field value`)가 붙어 사실 ID를 인벤토리에서 찾지 않아도 된다. 색인이 그 인벤토리로 만든
  scan 색인이 아니면 `INVENTORY_MISMATCH`다. 색인 자체는 사실 ID만 담는다.
- 지시서는 본문에 보이지 않는 것도 밝힌다. `emptyHeadings`(`{id, path, headingPath}`)는 아래의 세는 구역이 모두 선택에 든
  본문이 빈 상위 제목이다. 고른 구역에서 계산하므로 같은 구역이면 `--section`·`--group`·`--path` 어느 쪽으로 골라도 같다.
  세지 않고 본문도 없어 지시서 본문에는 보이지 않는다.
  사본 구역은 `copyOf`(`{sectionId, fileId, path, state}`)로 원본과 그 상태를 단다. 원본을 한 번 모델링하고 사본은 둘 다
  인용하거나 `bulk decide <장부> <사본 구역> --as reference`(파일 전체 사본은 `--file <사본>`)로 정리한다. `inflight`는 아래 「병렬 묶음」의 목록을 지시서 시점으로 담고,
  이 묶음과 같은 폴더 아래에 있는 묶음부터(`sharedFolder`가 깊은 순) 늘어놓는다.
  `--priority`는 충돌 시 인용할 구역(묶음에 들지 않음)이다. 묶음에 든 구역을 `--priority`로 주면 `INVALID_BATCH`다.
  지시서의 구역 상태는 프로젝트의 ChangeSet으로 계산하므로 `reflected`도 보인다. 그래서 `batch`도 프로젝트를 읽으며,
  장부에 적힌 프로젝트가 옮겨졌으면 `--project`로 지정한다.
- 지시서의 `sections[].state`·`priorityRefs[].state`는 `batch` 시점 값이다. 각 묶음의 지시서는 앞 묶음을 apply한 뒤 만든다.
  지시서를 한꺼번에 미리 만들면 앞 묶음 구역이 `batched`로 남아 Scanner가 이미 생긴 Node를 모른 채 쓴다.
- 이미 묶인 구역은 `--allow-rebatch`, 판단이 있는 구역은 `--include-decided` 없이는 넣지 않는다. 묶음 하나에 Proposal 하나다.
  다른 묶음에 이미 연결된 proposalId로 `link`하면 `PROPOSAL_ALREADY_LINKED`로 거부한다.
- `link --proposal-file`은 Proposal의 `questions`·`assumptions`를 묶음에 복사한다(모델은 apply 뒤 둘 다 남기지 않는다). 같은
  proposalId를 `--proposal`로 다시 연결하면 복사본을 유지하고, 다른 proposalId면 지운다. 이미 연결한 묶음도 같은 파일로 다시
  `link`하면 질문이 채워진다. 질문이 장부 스키마에 맞지 않으면 `INVALID_PROPOSAL`이다.
  같은 때 Proposal이 만들 Node(`plannedNodes`: `create_node`의 `opId`·`tempId`·`layer`·`type`·`title`·`key`, 인용한 구역 ID·`scan:`
  근거 `sourceRefs`), 바꿀 Node ID(`plannedUpdates`: `update_node`·`transition_node`), 건드릴 Edge(`plannedEdges`: `link_nodes`의
  `from`·`to`·`type`, `unlink_nodes`·`update_edge`의 `edgeId`), 건드릴 Artifact(`plannedArtifacts`: `create_artifact`의 `path`,
  `update_artifact`·`delete_artifact`의 `artifactId`와 옮길 `path`)도 복사한다. 초안이 아직 검사를 통과하지 않아도 읽을 수 있는 것만
  읽고, Node 내용은 옮기지 않는다. 다른 proposalId로 다시 연결하면 질문과 함께 지운다.
- Node·Edge·Artifact 연산마다 선택 `sourceRefs`(구역 ID, 또는 `구역ID 공백 설명`; 최대 50개)를 둔다. compile이 ChangeSet 연산에
  그대로 옮기므로 `where`가 구역의 Node·Edge를 정확히 가리킨다. 없으면 묶음 Node 전체를 제목 단어로 줄 세운다.
  scan 색인에서는 Scanner의 인벤토리 근거도 같은 인용이다: `scan:f_…`는 그 파일의 구역 전부(코드 파일은 파일 전체 구역 하나),
  `scan:sf_…`는 색인 구역의 `factIds`로 그 사실이 든 구역을 가리킨다. `scan:inventory`와 모르는 ID는 아무 구역도 가리키지 않는다.
  자기 본문 없이 하위 제목만 있는 제목 구역(세지 않는 구역)이나 그 제목 줄의 사실을 인용하면 하위의 세는 구역을 가리킨다(`--group`과 같다).
  scan 파일 ID는 파일 내용의 해시라 파일을 고치면 바뀌고, 사실 ID는 줄 번호가 들어 있어 줄이 밀리면 바뀐다. `rebase`가 새 색인이
  같은 경로로 주지 않는 옛 파일·사실 ID와 경로를 장부의 `previousFileIds`에 남기므로 적용된 `scan:f_<옛 ID>`·`scan:sf_<옛 ID>`
  근거도 같은 경로 파일의 세는 구역 전부를 계속 가리킨다. 내용이 같은 사본 중 앞 사본을 고쳐 옛 ID가 다른 사본에 넘어가면
  옛 경로가 이기고 `reused_file_ids` 경고가 난다. 새 색인에 경로가 없으면(이름 변경·삭제) 그 근거는 아무 구역도 가리키지 않고, 장부에서도 그 ID를 지워 목록이 계속 커지지 않는다.
- `batch`·`link`·`decide`에 `--out`을 주면 새 장부는 파일에만 쓰고 stdout에는 요약(장부의 스칼라 값·`contentOmitted`·`outputPath` 등과
  `batch`의 `batchId`·`proposalId`·`chars`·`sectionCount`, batch의 `briefOutput`, decide의 `decided` 수)만 낸다. 장부는 묶음마다 커지기
  때문이다. `--out`이 없으면 stdout이 새 장부 전체다([출력 규칙](cli.md#출력종료-코드)).
- 큰 묶음은 suggested Edge로만 닿는 Node가 많다. compile은 이를 `compileInfo.suggestedOnly`(`[{nodeId, viaEdgeIds}]`)에 담고
  `warnings`에는 `<N> Nodes are reachable only through suggested Edges; …` 한 줄만 둔다.
- 지시서 본문은 원문이지 Node 글이 아니다. 새 Node마다 1–2문장 `summary`를 쓰고 구역 내용은 content 필드로 다시 쓴다.
  `validate-proposal --index <색인>`은 `--inventory` 없이도 받으며, Node의 title·summary·content 문자열(폭 80 이상, 한글은 2로 셈, `examples`·`parameters`·
  `appliesTo`·`x-*` 제외)이 인용한 구역에 80% 이상 그대로 들어 있으면 경고한다(`op_x: /content/description repeats 92% of sec_… verbatim; …`).
  색인에 없거나 읽을 수 없는 구역은 비교하지 않았다고 한 줄로 알린다. 오류로 막지 않는다.
- host AI 쪽 규칙(한 묶음에 Proposal 하나, compile 전에 `link`, 연산 `sourceRefs`, 문서 의존 순서, 충돌은 질문으로, 배경 구역은
  `decide`로, 원문은 요약·가공)은 [Scanner 지침](../agents/scanner.md#4-one-proposal-per-batch)의 `batch-brief`·`batch-proposal`·`batch-conflicts`·`parallel-batches`
  구역에 있다(`inspan agent show scanner --section batch-proposal`).
- Proposal의 `questions`는 개수 제한이 없다. 묶음에서는 구역 간 모순마다 질문 하나(두 구역 ID 포함)를 기록하고, 사용자에게는
  같은 문서·같은 우선 참조로 묶어 차단 질문부터 보여 준다(`bulk link --proposal-file`이 모두 복사하고 `bulk map`이 문서별로 보인다).

### 병렬 묶음

기본은 앞 묶음을 apply한 뒤 다음 지시서를 만드는 것이다. 여러 host AI가 묶음을 동시에 맡으면 서로의 미적용 작업을 봐야
같은 Node를 두 번 만들지 않는다.

```sh
inspan bulk link ledger-7.json b_12 --proposal-file b_12.proposal.json --out ledger-8.json   # 초안을 바로 등록, 고칠 때마다 다시
inspan bulk inflight ledger-8.json --index index.json --path 'web/src/features/orders/**'      # 읽기 전용
```

- `bulk inflight`는 아직 비행 중인 묶음을 낸다. 판단은 묶음마다 한다: 자기 Proposal이 연결 전(`unlinked`)이거나 ChangeSet이
  프로젝트에 아직 없고(`not_applied`), 묶은 뒤 판단(reference·excluded·deferred)이 붙지 않은 구역이 하나 이상 남은 묶음이다.
  실패·되돌림·적용된 묶음은 빠진다. 묶음마다 `folder`, 남은 구역의 파일(앞 50개, `fileCount`), 초안이 연결됐는지(`draftLinked`)와
  `plannedNodes`·`plannedUpdates`(초안에 있으면 `plannedEdges`·`plannedArtifacts`도)를 싣는다. `--path`는 그 glob 아래 파일이 있는
  묶음만 남긴다. 장부와 프로젝트만 읽고 아무것도 쓰지 않는다. `--out`을 주면 stdout은 요약(스칼라, `contested`·`contestedUpdates`·
  `sharedSources` 수, `mine`의 스칼라, 비어 있지 않은 `warnings`)이다.
  `--index`는 장부가 가리키는 색인이어야 한다(다르면 `status`·`batch`처럼 `INDEX_MISMATCH`로 거절).
- **색인에서 사라진 구역도 남은 구역이다.** `bulk rebase`가 구역 ID를 떨어뜨리거나 이름이 바뀌어도 묶음은 숨지 않는다.
  `sections`에 세고 `missingSectionIds`로 이름을 낸다(파일은 알 수 없어 `files`에 없고, `--path`로 걸러지지 않는다).
  연결 전 묶음의 남은 구역이 모두 색인에서 사라졌으면 보여 줄 계획·파일이 없으므로 `batches` 대신 `orphaned`에 이름만 남긴다.
- **재작업 묶음도 보인다.** 구역 상태가 `reflected`여도(다른 묶음이 이미 적용) 그 구역을 다시 묶은
  `--allow-rebatch` 묶음은 목록에 남아, 재작업 묶음끼리 서로의 계획·`contested`를 본다. 다른 묶음의 적용은 묶음을
  숨기지 않고 `rework: true`, `reworkSections`(이미 반영된 구역 수), `reflectedBy`(반영한 묶음·ChangeSet·구역 수)로 표시한다.
  그 Node는 이미 있을 수 있으니 새로 만들지 말고 고친다.
- **이미 있는 Node는 누가 만들었든 짚는다.** `alreadyCreated`는 자기 구역을 반영한 ChangeSet만 보지 않는다. owner가 적용된 뒤
  기다리던 묶음도 고칠 Node를 받도록 비행 중인 모든
  묶음의 `plannedNodes`를 **프로젝트 현재 모델의 Node**와 같은 층·제목(대소문자·공백 무시)으로 맞춘다. 현재 제목과 만들 때 제목을
  모두 보므로 이름이 바뀐 Node와 장부 밖에서 만든 Node도 잡힌다. 항목은 `{tempId, title, nodeId, key?, changeSetId?, batchId?,
  deprecated?}`다: `changeSetId`는 그 Node를 만든(복원한) live ChangeSet(장부 묶음의 것을 우선), `batchId`는 그 ChangeSet의 묶음,
  장부 밖이면 `batchId`가 없다. `deprecated: true`면 고치기 전에 draft로 전이한다. `contested`의 `owner: null`·`nodeId`도 같은
  판단이다. 비용: `bulk inflight`가 이미 읽는 스냅숏 한 번에서 Node 파일과 ChangeSet 연산을 한 번씩 훑는다.
- **버려진 묶음 규칙.** 연결 전 묶음의 남은 구역이 **모두 그보다 나중에 만든 묶음의 적용으로** 반영됐으면 다시 한
  것으로 보고 `batches`에서 빼되 `superseded`(`redoneBy`)에 이름을 남긴다. 이유: 초안이 없어 보여 줄 계획이 없고, 다른 묶음이 이미
  그 일을 끝냈다. 버려진 묶음이 매 지시서에 계속 쌓이는 것만 막는다. 일부만 반영됐거나 먼저 적용된 묶음 위에 다시 묶은 경우도 그대로 보인다.
  초안이 연결된 묶음은 실제 작업일 수 있으므로 빼지 않는다. 같은 조건이면 `superseded: true`, `redoneBy`로 표시하고 `contested`의
  owner가 되지 못하게 한다(적용되지 않을 수 있는 묶음을 다른 묶음이 기다리지 않도록). 초안만 버리고 묶음은 살릴 때는
  `inspan bulk link <장부> <묶음> --unlink`로 연결을 푼다(나중 묶음이 다 다시 했으면 `superseded`로 옮겨지고, 아니면 `unlinked`로 남는다).
- **묶음 취소(`--withdraw`).** 재작업을 그만둘 때 쓴다: `--unlink`는 먼저 적용된 묶음 위의 재작업을
  `unlinked`·`rework`로 영원히 남기고, `decide --as excluded`는 다른 묶음이 반영한 구역을 덮어 진척을 깎는다.
  `inspan bulk link <장부> <묶음> --withdraw --reason <이유>`(`--reason`은 선택)은 새 revision에서 묶음에 `withdrawn: true`·`withdrawnAt`·`withdrawReason`을
  적고 연결과 복사한 초안을 지운다. 취소된 묶음은 비행 목록에서 빠져 `withdrawn`(지시서 `inflightWithdrawn`)에 이름만 남고,
  `contested` owner가 되지 않으며, **어떤 구역도 들지 않는다**: 다른 묶음이 반영한 구역은 reflected 그대로, 그 묶음만 든 구역은
  pending(또는 그 판단)으로 돌아가고 판단은 하나도 기록되지 않는다. `batch --allow-rebatch`·`section_in_several_batches`·
  `decision_after_batch`도 그 묶음을 세지 않는다. `status` 묶음 항목은 `state: withdrawn`이다. ChangeSet이 이미 있으면(`BATCH_APPLIED`)
  거절한다(적용된 것은 `inspan rollback`). 이미 취소된 묶음은 `BATCH_WITHDRAWN`. 초안이 아직 없는 연결 전 재작업 묶음은
  **취소로 추정하지 않는다**: 취소·적용·판단 전까지 보인다.
- **취소는 최종이다.** 취소된 묶음에 `link`하면 `BATCH_WITHDRAWN`으로 거절하고, 되돌리려면 그 구역으로 **새 묶음**(`bulk batch --section ...`)을 만들어 초안을 거기에 연결한다.
  새 묶음은 이미 묶임·이미 판단 검사를 그대로 거친다. 진척: reflected와 판단 수는 그대로이고, 그 묶음만 든 구역은 batched에서
  pending으로 돌아간다(진척 전체가 불변은 아니다).
- **버린 Proposal도 기억한다.** 묶음이 내려놓은 proposalId(`--unlink`, `--withdraw`, 다른 ID로 다시 `link`)는
  `retiredProposalIds`에 남는다. 다른 에이전트가 쥐고 있던 그 초안이 나중에 적용되면 `status`가 `retired_proposal_applied`
  경고(묶음·proposalId·changeSetId)를 내고 묶음 항목에 `retiredApplied`를 붙인다. `bulk inflight`는 해당 묶음(취소된 묶음은
  `withdrawn` 항목)에 `retiredApplied`를, 그 Node의 `alreadyCreated`에 그 묶음의 `batchId`를 낸다. 해소: 그 Proposal을 그 구역의
  묶음에 다시 연결한다(연결 해제한 묶음은 그대로 `link --proposal <id>`, 취소된 묶음은 새 묶음을 만들어 연결). 실패·되돌린
  ChangeSet의 묶음도 취소할 수 있다(적용된 것만 `BATCH_APPLIED`): `batch_not_live`가 영원히 남지 않게 한다.
- **내 묶음도 보인다(`mine`).** `--batch B`로 자기 묶음을 목록에서 빼도 owner가 적용된 뒤 자기 `alreadyCreated`를
  볼 수 있게, `--batch`가 있으면 최상위 `mine`이 붙는다: 비행 중이면 목록 항목과 같은 모양에 `inFlight: true`(자기
  `contested`·`alreadyCreated`, `--path`와 무관), 아니면 `{batchId, inFlight: false, state}`(reflected·reverted·status_*·decided·
  superseded·orphaned·withdrawn).
- 지시서도 같은 목록을 쓴다: `inflight` 옆에 `inflightSuperseded`·`inflightOrphaned`·`inflightWithdrawn`을 싣고 각 표시의 뜻을 `notes`에 적는다.
- 초안 등록은 `link --proposal-file`이다. 초안이 `create_node`를 갖추면 compile 전에 바로 연결하고
  고칠 때마다 다시 연결한다. 장부는 그때마다 revision과 `previousHash`를 하나씩 남긴다. 장부 쓰기는 한 번에 하나, 늘 최신 revision에서
  한다(동시에 두 `--out`을 같은 장부에서 만들면 갈래가 생긴다). 병렬 작업에서는 조정자 하나가 `batch`·`link`를 순서대로 쓰고 작성자는
  초안만 넘기거나, 작성자가 공유 폴더의 최신 장부에서 한 번에 하나씩 `link`한다. 최신 장부는 `bulk ledger latest --project <앱>`이 찾는다
  (`<앱>/design/`과 그 아래 폴더·`<앱>/`·실행 폴더, `find_ledger`). 갈래로 나뉜 작업 영역의 질문은
  `inspan open-items --ledger <폴더>`(또는 `--ledger`를 여러 번)가 한 목록으로 합친다([남은 일](open-items.md#장부-질문questions)).
- **갈래 감지.** `batch`·`link`·`decide`·`rebase`는 입력 장부의 사슬을 찾아(장부 파일의 폴더와 그 하위 폴더, 부모 폴더와 그 하위
  폴더(각 50개까지), `<앱>/design/`, `<앱>/`의 같은 프로젝트 장부. 장부 스키마를 통과한 파일만 읽어 `--out` 요약을 저장한 파일은
  건너뛴다) 더 새 revision이 있으면 stderr에 `LEDGER_NOT_NEWEST`, 같은 revision에서
  갈라진 다른 머리가 있으면 `LEDGER_FORKED`를 낸다. 쓰기는 막지 않는다. 장부 `status`·`inflight`는 같은 내용을 `warnings`의
  `ledger_not_newest`·`ledger_forked`(`heads[]`: `path`·`revision`·`hash`·`forkRevision`·이 장부에 없는 `batches`)로 내고, `status`는
  다른 갈래의 적용된 묶음을 `appliedElsewhere`로 짚는다(이 장부에서는 병합 전까지 pending으로 센다).
- **병합.** `inspan bulk merge <이어 갈 장부> <다른 머리>... --out <새 장부>`가 새 revision 하나를 쓴다. 묶음은 `batchId`로 맞춘다: 없는 묶음은
  그대로(revision 유지) 더하고, 같은 ID·같은 구역은 같은 묶음으로 보고 이쪽이 연결 전이면 다른 갈래의 연결·취소를 가져온다(`updated`).
  같은 구역·같은 Proposal을 다른 ID로 이미 가진 묶음은 건너뛴다(`duplicates`). 같은 ID에 다른 구역이면 `BATCH_CONFLICT`
  (`--rename-conflicts`면 다른 쪽에 다음 빈 `b_<n>`을 주고 `renamed`에 적는다), 두 갈래가 다르게 연결·취소했거나 한쪽이 연결을 푼
  Proposal(`retiredProposalIds`)을 다른 쪽이 아직 연결하고 있으면 `BATCH_CONFLICT`(어느 쪽이 나중인지 장부만으로는 알 수 없다),
  이미 다른 묶음에 연결된 Proposal이면 `PROPOSAL_ALREADY_LINKED`다. 다른 갈래의 판단은 순서대로 더한다. 두 갈래가 갈래 뒤에 같은
  구역을 판단했으면 각자의 마지막 판단이 같아야 하고, 다르면 `DECISION_CONFLICT`다. 한쪽이 갈래 뒤에 판단한 구역을 다른 쪽이
  갈래 뒤에 묶었으면 합치되 `decidedAcrossBatches`(`{sectionId, state, batchId}`)에 적고 stderr에 `DECIDED_ACROSS_BATCHES`를 낸다. 새 장부는 `previousHash`로 이쪽을, `mergedHashes`로 흡수한 머리를 가리켜
  어느 쪽도 머리로 남지 않는다(`find_ledger`·갈래 감지 모두). 두 갈래가 같은 구역을 묶었으면 그대로 두고 `status`가
  `section_in_several_batches`로 알린다. 다른 프로젝트나 다른 색인의 장부는 거부한다.
- 병합 전에 형제 계획을 보려면 `bulk inflight <장부> --with-ledger <다른 머리>`(반복 가능)가 병합과 같은 규칙으로 읽기만 한다
  (`withLedgers`; 겹치는 묶음 ID는 바꿔 읽는다(`renamed`)). 병합이 거부할 묶음·판단(`BATCH_CONFLICT`·`PROPOSAL_ALREADY_LINKED`·
  `DECISION_CONFLICT`)은 이 장부 쪽을 읽고 `withLedgers.conflicts`(`{code, batchId 또는 sectionId, message}`)에 적으며,
  `decidedAcrossBatches`도 함께 낸다. 다른 프로젝트·다른 색인의 장부는 여기서도 거부한다.
- 따로 compile하는 Proposal은 기본 `keyScheme: sequential`에서 같은 새 key(`ARC-016`)를 받는다. 병렬로 compile할 때는 미리
  `update_config /keyScheme hashed`를 적용하거나, 순서대로 apply하고 다음 Proposal을 직전 apply 뒤에 다시 compile한다([CLI](cli.md)).
- 순서: 지시서의 `inflight`를 읽는다 → 초안을 쓰고 바로 `link` → compile 직전에 `bulk inflight --batch <내 묶음>`을 다시 본다 → 다른 묶음이 같은 Node를
  계획하면 그 묶음이 apply한 뒤 그 Node를 `update_node`로 고치거나, 그쪽 Node로 가는 Edge를 빼고 `questions`에 남긴다.
- **동률 규칙.** 두 묶음이 같은 Node(같은 층·제목, 대소문자·공백 무시)를 계획할 때 서로 기다려 아무도 만들지 않는 일을 막는다.
  `inflight[].contested`가 그 Node와 계획한 묶음들(`batchIds`)과 `owner`를 낸다. 장부에 먼저 만들어진 묶음(`superseded` 표시 제외)이
  owner이고 owner만 만든다. 나머지는 owner의 apply를 기다려 고치거나 뺀다. 그 Node가 프로젝트에 이미 있으면
  `owner: null`과 `nodeId`를 내고 아무도 만들지 않고 모두 그 Node를 고친다(`alreadyCreated`와 같은 판단). owner가 적용돼 비행 목록에서
  빠지면 남은 묶음 하나에는 `contested`가 사라지지만 `alreadyCreated`가 그 Node를 짚는다.
  `contested`·`alreadyCreated`는 제목이 정확히 같을 때만 잡는다. 없다고 중복이 없다는 뜻이 아니다.
- **제자리 변경도 겹침을 본다.** `contestedUpdates`(`{kind: node|edge|artifact, id|link|path, batchIds, owner}`)는 여러 비행 중 초안이
  같은 Node를 고치거나, 같은 Edge(또는 기존 Node 사이의 같은 새 연결 `link`)나 같은 Artifact·경로를 건드리는 경우다. owner 규칙은
  `contested`와 같고, 나머지는 owner apply 뒤 최신 revision으로 compile하거나 그 변경을 뺀다.
- **같은 근거를 인용한 다른 제목.** `sharedSources`(`{tempId, title, sourceRefs, others: [{batchId, tempId, title, layer}]}`)는 내 계획
  Node가 다른 묶음의 계획 Node와 같은 구역 ID·`scan:` 근거나 본문이 같은 사본 구역(64바이트 이상)을 인용하고 층이 같을 때 낸다(`contested`
  쌍은 뺀다). 결정적 신호일 뿐이며 같은 개념인지는 host AI가 판단한다.
  `--batch B`는 자기 묶음을 목록에서 빼되 그 계획은 `contested` 계산에 넣고, 자기 묶음의 표시는 `mine`에 낸다.
  이유: 장부 순서는 모든 에이전트가 같은 값을 보고, 시간이나 선착순 연결처럼 경합하지 않는다.
- 지시서의 `inflight`는 `--max-chars` 안에서 가까운 묶음부터 담고 나머지 수를 `inflightOmitted`로 알린다(전체는 `bulk inflight`).
  사본은 양쪽에 표시한다: 사본 쪽 `copyOf`, 원본 쪽 `copies`(상대 구역의 상태 포함). 본문이 64바이트 미만인 파일(빈
  `__init__.py`, 한 줄 re-export)과 구역은 사본으로 보지 않는다.
- 다른 Proposal의 `tempId`는 참조할 수 없다(Proposal마다 compile·승인·apply가 따로다). 목록은 예약이 아니라 그 시점의 사진이다.

## ④ 장부와 진척

```sh
inspan bulk decide ledger-3.json sec_<a> sec_<b> --file ref/notes.md --index index.json --as reference --reason "관찰 메모" \
  --actor "user" --out ledger-4.json
inspan bulk status ledger-4.json --index index.json --summary
inspan bulk where ledger-4.json notes.md#access --index index.json   # status·map처럼 장부가 첫 인자(REF --ledger L도 됨)
inspan bulk map ledger-4.json --index index.json --file arc/00_컨셉.md --format markdown --lang ko   # 문서 → 구역 → Node · 질문 (html도)
inspan gui --project /path/to/app --ledger ledger-4.json --index index.json   # 전체 플로우 화면에 읽기 전용 "문서에서 모델로" 카드(= bulk map)
inspan gui --project /path/to/app   # 장부·색인을 <앱>/design/(그 아래 포함)·<앱>/·실행한 폴더에 두면 마지막 장부와 그 색인을 스스로 찾는다(새 판도 다시 띄우지 않고 읽는다)
```

- 장부는 `--out`마다 새 파일이 생기는 사슬이다(각 장부가 앞 장부의 해시 `previousHash`를, 병합한 장부는 흡수한 머리의 해시
  `mergedHashes`를 담는다). `inspan gui`, `inspan open-items`와 `bulk ledger latest`는 사슬의 마지막 장부를 고르므로 장부와 색인을 `<앱>/design/`(그 아래 3단계 폴더까지)에
  모아 두면 경로를 줄 필요가 없다. 머리가 둘 이상이면 고르지 않고 `ambiguous`다([GUI](gui.md)). 그 밖의 폴더(작업 폴더 아래 등)의 장부는 찾지 않으므로
  `--ledger`/`--index`로 준다(`open-items --ledger`는 폴더도 받고 색인을 장부 근처에서 찾는다).

- 장부는 Node ID를 저장하지 않는다. `reflected`는 매번 계산한다: 묶음의 `proposalId`에서 `compile`과 같은 규칙으로 ChangeSet ID를
  만들어(`chg_` + uuid5) 프로젝트에 `applied`/`verified`로 있고 되돌려지지 않았으면 그 묶음의 구역 전부가 반영된 것이다. 적용 전은
  `not_applied`, rollback 뒤는 `reverted`(구역은 `batched`)다. 그 rollback을 다시 되돌리면 반영으로 돌아온다.
- 구역 상태 우선순위: 묶음보다 나중 revision의 판단 > reflected > batched > 그 이전 판단 > pending.
- 경고: 한 구역이 둘 이상의 묶음에 든 경우, 한 Proposal이 여러 묶음에 연결된 경우(`proposal_in_several_batches`), 실패·충돌 등
  적용되지 않은 상태의 ChangeSet이나 되돌려진 묶음(`batch_not_live`; 아직 compile/apply 전인 `not_applied`는 경고하지 않는다),
  묶음 뒤에 내린 판단(`decision_after_batch`), 묶음에 덮인 이전 판단(`decision_overridden`), 반영 Node의 소거,
  적용된 묶음인데 장부에 복사된 질문에 차단 질문이 남은 경우(`stale_questions`: 답을 반영한 Proposal을 `link --proposal-file`로 다시 연결한다),
  사슬의 더 새 revision(`ledger_not_newest`)과 갈라진 머리(`ledger_forked`, 위 「병렬 묶음」).
- `decision_after_batch`는 그 구역을 든 묶음이 아직 적용 전(`unlinked`·`not_applied`)일 때만 경고다: 그 Proposal이
  아직 구역을 모델링할 수 있으니 빼라는 뜻이다. 묶음이 적용된 뒤에 내린 판단은 Scanner 지침이 말하는 정상 흐름(배경 구역을
  `decide`로 돌림)이라 경고하지 않고 `decidedAfterBatch`(구역 ID 목록)에만 남긴다(판단은 지울 수 없으므로 늘 경고하면
  해소할 방법이 없다). 실패·되돌린 묶음은 `batch_not_live`가 알린다.
- 적용되지 않을 묶음의 `decision_after_batch`도 사라질 길이 있다: 그 묶음을 `--withdraw`하면(구역을 들지 않음),
  또는 연결 전 묶음의 구역이 **모두** 그 뒤에 판단됐으면(초안이 없고 비행 중도 아니다) 경고 대신 `decidedAfterBatch`에 남긴다.
  초안이 연결된 묶음은 그 초안이 적용될 수 있으므로 계속 경고하고 메시지에 `--withdraw`를 적는다.
- `status`는 `duplicateFiles`(`[{fileId, path, copyOf: {fileId, path}}]`: 앞선 색인 파일과 바이트가 같은 파일)를
  늘 낸다. 경고가 아니다. 원본을 한 번 모델링하고 사본은 `decide --file`로 정리하면 된다. 묶음 항목에는 초안이 연결됐으면
  `plannedNodes`(수)가 붙는다.
- 반영은 "그 묶음의 Proposal이 적용됐다"는 뜻이며 문장마다 Node가 생겼다는 뜻이 아니다.
- `decide`는 구역 ID 여러 개와 반복 가능한 `--file`(색인 경로 또는 파일 ID → 그 파일의 세는 구역 전부)을 받아 revision 하나에
  기록한다. 참고 파일 전체를 `reference`로 돌릴 때 쓴다. 대상이 없으면 `INVALID_DECISION`, 없는 파일은 `UNKNOWN_FILE`이다.
- 장부 `status`는 `progressByClassification`(design / reference별 total과 상태별 개수)을 늘 낸다. `--summary`는 `sections`만 뺀다.
- 장부 `status`는 색인 파일을 해시해 원문이 바뀌었으면 `sources_changed`(바뀐·없는 파일 수와 앞 20개 경로, `drift`와 재색인 안내;
  `drift`와 같은 안전한 읽기라 링크·FIFO 등 일반 파일이 아니거나 20 MiB를 넘는 파일은 없는 파일로 센다),
  색인 폴더가 없으면 `index_root_missing`, 장부와 다른 폴더에서 같은 색인을 읽으면(`--root`, 옮긴 프로젝트) `index_root_changed`
  경고를 낸다. 어느 구역이 바뀌었는지는 `drift`가 말한다.
- `where`는 구역 ID·`경로#앵커`·경로를 받는다. 경로는 `/` 경계의 고유한 끝부분이면 되고 NFC로 비교한다. 제목은 아래 구역까지
  포함한다. 구역마다 상태·묶음·ChangeSet과 Node 후보(`candidates`)를 낸다. 살아 있는(적용·되돌리지 않은) 어느 ChangeSet이든
  연산의 `sourceRefs`가 구역을 인용하면(구역 ID 또는 `구역ID 공백 설명`, scan 색인이면 그 구역의 `scan:f_…`·`scan:sf_…`) 그 Node는 `match: sourceRef`로 앞에 온다. 뒤 묶음이 우선 참조로
  인용한 경우와 재묶음 전 묶음의 인용도 포함한다. 반영 ChangeSet이 인용 없이 쓴 나머지는 `match: text`로 뒤에 오며, 각각 제목 단어
  일치 `score` 순이고 `changeSetIds`가 어느 ChangeSet에서 왔는지 밝힌다. 그런 연산이 만들거나 바꾼 Edge는
  `edges`(`{id, from, to, type, changeSetIds}`)에 나온다. 이미 지워진 Node는 `missingNodeIds`(인용된 것은
  `missingSourceRefNodeIds`에도), 지워진 인용 Edge는 `missingEdgeIds`에 나온다. 인용된 삭제 연산의 대상은 싣지 않는다. `text` 후보는 힌트이지 소유 증명이 아니다. 여러 파일에 맞으면 `AMBIGUOUS_PATH`, 없는 앵커는 `UNKNOWN_SECTION`이다. 읽기 전용이다.
  Artifact도 따른다. 구역을 인용한 `create_artifact`/`update_artifact`는 그 Artifact에 **지금** 묶인 Node를 `match: sourceRef`로
  만든다(정확한 대상은 Artifact가 아니라 묶인 Node다. 인용은 구역을 파일에, binding은 파일을 Node에 잇는다). 구역 파일의 앱 경로에
  등록된 Artifact의 binding이 가리키는 Node는 인용이 없어도 `match: binding`으로 sourceRef 다음, text 앞에 온다(파일 단위 모델 사실이지
  인용이 아니다). 이런 후보는 `artifactIds`와 `bindings`(`{artifactId, relation, status, unitId?, nodePath?}`)를 싣고, 구역의
  `artifacts`(`{id, path, match: sourceRef|path, changeSetIds}`)와 지워진 인용 Artifact `missingArtifactIds`도 나온다. 앱 폴더 밖 문서 색인은 Artifact가 없다.
- `map`은 `where`를 전체에 한 번에 돌린 대응표다. 파일마다 분류·구역 상태별 수·묶음·Node(`exactNodeIds`, `approxNodeIds`)·질문 수,
  구역마다 상태·묶음·`exactNodeIds`, Node마다 `exact`(인용한 구역과 ChangeSet)·`approx`(인용 없이 쓴 묶음과 제목 단어가 가장 많이
  겹치는 구역 `bestSectionId`, 힌트일 뿐), 묶음마다 `createdNodeIds`·가정, 질문마다 `relatedNodeIds`(ChangeSet 연산 ID로 해석)·
  `sectionIds`(질문 본문에 적힌 구역 ID)·`fileIds`를 낸다. 인용 없는 Node는 힌트 구역이 있으면 그 구역의 파일에, 없으면 묶음이 닿은 파일 전부에 `approx`로 붙는다.
  파일마다 `split`(`headings`·`whole`)도 내며, 문서 형식의 표는 파일 전체 구역을 `(whole file)`로 적는다.
  인용한 Artifact 연산은 묶인 Node를 `exact`로 만들고 그 항목에 `artifactIds`를 단다. 출처는 옮기지 않는다: Node 연산이 인용하지
  않은 Node는 그 Node를 쓴 묶음의 `approx`를 유지하고 Node의 `batchIds`·`fileIds`에 둘 다 나온다. 파일·구역의 `boundNodeIds`는 그 파일에 등록된
  Artifact가 묶은 Node다(`where`의 `binding`, exact·approx와 별개).
- `status`와 `map`의 묶음은 `nodeIds`(ChangeSet이 쓴 Node) 옆에 `linkedNodeIds`를 낸다. 쓰지 않고 닿은 Node, 곧 새로 만든 Edge의
  양 끝과 Artifact 연산이 묶은 Node(만든 Artifact의 binding, 수정이 더하거나 바꾼 binding)다.
  `--file`은 파일 ID·경로·`/` 경계의 고유한 끝부분으로 한 파일만 남긴다. `--format markdown|html`(`--lang en|ko`)은 파일별 표와 열린 질문
  목록이며 GUI의 `source-map` 보고서와 같은 본문이다(`source_report.render_source_map`). `--lang ko`는 마지막 주석 절의
  알려진 문장도 한국어로 바꾼다(`source_report.NOTES`). 표에 없는 주석은 원문 그대로 둔다. `--out`을 주면 어느 형식이든 본문은 파일에만 쓰고
  stdout에는 `render --out`처럼 JSON 요약(`counts`·해시·`contentOmitted`·`omittedKeys`·`contentBytes`·`outputPath`, 문서 형식이면 `format`·`lang`)을
  낸다. `bulk scan`·`bulk index --out`도 같은 요약이며, `bulk status --out`은 구역 목록만 파일에 두고 stdout에 `--summary` 보기를 낸다.
  `bulk inflight`·`split`·`where --out`도 요약이다(`split`은 `groupCount`·`skipped`, `inflight`는 위 「병렬 묶음」).
  기존 `--out`은 계산 전에 `OUTPUT_WRITE_FAILED`로 거부한다([출력 규칙](cli.md#출력종료-코드)).
  `questions`는 `link --proposal-file`이 복사한 것이라 그 전에 연결한 묶음은 0이다. 답은 새 Proposal로 들어가며 여기에 기록하지 않는다.
  질문마다 `state`(`ledger_sources.question_state`: 묶음이 적용 전이면 `open`, 적용됐고 차단 질문이면 `stale`, 차단하지 않은 질문이면 `carried`,
  취소된 묶음이면 `withdrawn`)를 낸다. `inspan open-items`의 `questions` 범주와 GUI의 「내가 할 일」이 같은 질문(취소된 것 제외)을 센다
  ([남은 일](open-items.md#장부-질문questions)). 질문을 목록에서 빼려면 질문을 뺀 Proposal 파일로 묶음을 다시 `link --proposal-file`한다.
  [AI 결정 모드](operation-approval.md#ai-결정-모드)에서는 AI가 답한다: 답을 반영하고 그 질문을 뺀 Proposal에 `aiDecisions`의
  `{kind: question, questionId, batchId?, decidedBy: ai:<이름>, decision, reason, evidence}`를 적고 같은 방식으로 다시 연결한다.
- GUI 카드는 `map`과 같은 값을 문서별로 그리며 GUI 프로젝트 기준으로 센다. 연결 탭의 목록은 문서별로 묶을 수 있고 Node 상세의
  출처 탭이 `where`와 같은 정확·추정 출처를 보인다. `--ledger`·`--index`는 시작할 때 검사해 잘못되면 `inspan gui`가 바로 실패하고, 장부의
  프로젝트와 다르면 카드에 경고, 이후 읽기 실패는 카드에 오류로 보인다.

## ⑤ 원문 변경 추적

```sh
inspan bulk drift ledger-4.json --index index.json --suggest-out drift-proposal.json --fail-on warning
inspan bulk scan ./docs --out catalog-5.json
inspan bulk classify catalog-5.json --actor "user" --rules-from catalog-3.json --out catalog-6.json
inspan bulk index catalog-6.json --out index-2.json
inspan bulk rebase ledger-4.json --index index.json --new-index index-2.json --out ledger-5.json
```

- `drift`는 읽기 전용이다. `changed`(같은 ID·다른 해시), `removed`, `added`, `moved`(같은 본문·다른 ID), `file_missing`,
  `file_changed`(구역 본문은 같고 파일 바이트만 바뀜: 줄끝·BOM·끝 공백, warning — `batch`·`section`이 `SOURCE_CHANGED`로
  거부하므로 재색인 필요)를 낸다. 반영된 구역이면 묶음의 ChangeSet과 Node ID를 붙여 warning으로 올린다. 색인은 해시만 두므로
  변경 전 본문은 없다.
- `--suggest-out`은 반영된 구역 중 바뀌었거나 사라진 구역마다 차단 질문 하나를 든 `needs_clarification` Proposal 초안을 쓸
  뿐이다(묶였지만 반영 전인 구역은 경고만 낸다). 초안의 proposalId는 `prop_bulk_drift_<16 hex>`로 장부·색인·현재 파일 해시에서
  만들어 변경 주기마다 새로 나온다. 모델은 건드리지 않는다.
- 새 원문을 따라가려면 재스캔 → `classify --rules-from` → 재색인 → `rebase`다. scan 색인이면 `scan inventory` → `scan index` →
  `rebase`다. 구역 ID는 본문 수정에 안정적이라 묶음·판단은 그대로 이어지고, 사라진 ID는 `droppedSectionIds`로 보인다. 장부에는
  `previousIndexHash`와, 새 색인이 같은 경로로 주지 않는 옛 scan 파일·사실 ID → 경로(`previousFileIds`, 근거 해석용)가 남는다.
- `rebase`는 새 원문을 받아들인다. 그래서 묶음에 든 구역 중 두 색인의 해시가 다른 것을 `changedSectionIds`와 `changedSections`
  (`{id, path, state, batchIds, changeSetId, nodeIds}`, 상태는 rebase 전 장부 기준)로 알리고, 묶였거나 반영된 구역이 있으면 stderr에
  `SECTIONS_CHANGED` 경고를 낸다(`--out`이 있어도). 모델은 옛 원문 기준이므로 그 구역을 다시 읽어 갱신 Proposal을 쓴다. 이전 장부와
  색인은 그대로 남아 `drift`를 다시 돌릴 수 있다. 상태를 계산하려고 장부의 프로젝트를 읽으며, 읽을 수 없으면 상태는 `unknown`이다.
- `rebase`에 `--out`이 없으면 stdout은 새 장부 전체이고 사라진 구역 ID는 stderr의 `SECTIONS_DROPPED` 경고로 나온다. `--out`이면
  stdout은 revision 요약, `droppedSectionIds`, `changedSectionIds`, `changedSections`, `warnings`다.
- 장부와 맞지 않는 색인은 `INDEX_MISMATCH`다. 메시지는 장부가 가리키는 색인을 주거나, 재색인했으면 `rebase`로 장부를 옮기거나,
  옮긴 폴더의 같은 색인이면 `--root`를 쓰라고 안내한다.

### 폴더를 옮겼을 때

카탈로그·인벤토리·색인·장부는 원문 폴더의 절대 경로(`root`)와 프로젝트 경로(`project`)를 담는다. 프로젝트를 옮기거나 다른 체크아웃에서
같은 장부를 쓸 때는 둘 중 하나다.

- **색인을 그대로 쓴다.** `section`·`batch`·`split`·`drift`·장부 `status`에 `--root <새 폴더>`를 주면 색인의 원문을 그 폴더에서 읽는다.
  장부는 색인을 위치와 무관한 내용 해시(`indexContentHash`: `root`·`catalogHash`·`catalogRevision`을 뺀 색인)로도 맞춰 보므로 받아들이고,
  `status`는 `index_root_changed`로 알린다. 프로젝트 경로는 `--project`로 준다.
- **새 폴더에서 다시 만든다.** `bulk scan`…`index` 또는 `scan inventory` → `scan index`로 새 색인을 만들고 `rebase --project <새 앱>`으로
  장부를 옮긴다. 다른 폴더에서 만든 색인은 `ROOT_CHANGED` 경고(stderr)와 함께 받아들이고 장부에 새 `root`와 프로젝트를 적는다.
  내용이 같으면 이후 명령은 새 색인과 정확히 맞는다.

다른 폴더에서 다시 만든 색인은 `rebase`로 옮긴다.

scan 색인(`origin: scan_inventory`)의 `root`가 `--project` 앱 폴더와 다르면 `ledger init`은 장부를 쓰되 stderr에
`PROJECT_ROOT_DIFFERS` 경고를 내고, 장부 `status`도 `project_root_differs`로 알린다. 다른 앱의 색인을 넘긴 실수를 잡기 위한 경고이며,
설계 문서를 읽는 bulk 색인은 어느 폴더든 될 수 있어 검사하지 않는다.

## 범위 밖

PDF·이미지·HTML 본문 추출, 구역 → Node 자동 제안, 장부 편집 GUI, 묶음 자동 생성, 두 프로젝트가 같은 문서를 공유하는 동기화.
`bulk status | head`처럼 출력을 끊으면 모든 명령이 stderr 없이 141로 끝난다.

API: `bulk_input.scan_folder`, `classify_by_rules`, `classify_files`, `replay_classification`, `catalog_status`, `build_index`,
`list_sections`, `path_sections`, `section_text`, `with_root`, `index_content_hash`, `attach_scan_facts`, `counted_section`,
`duplicate_files`, `section_copies`, `whole_file_section_id`; `ledger.ledger_init`, `make_batch`,
`split_batches`, `link_batch`, `proposal_questions`, `proposal_plan`, `proposal_targets`, `inflight_batches`, `fork_warnings`,
`ledger_family`, `chain_ledgers`, `merge_ledgers`, `find_ledger`, `decide`, `decide_many`, `file_units`, `ledger_status`, `index_match`,
`project_root_warning`, `bulk_where`,
`citation_targets`, `source_map`, `source_map_markdown`, `bulk_drift`, `rebase_ledger`; `ledger_sources.question_state`, `open_questions`,
`questions_from_map`, `merge_questions`, `ledger_questions`; `ledger_find.resolve_ledger`, `find_index`, `ledgers_in`, `read_resolved`, `found_lines`.

## 질문 답과 골격을 연결한 batch

AI 장부 판단은 `bulk decide --ai NAME --reason TEXT --evidence REF DESC`로 실제 AI 이름·근거를 기록한다.
`reference`·`deferred`는 일반 AI 결정 범위에서 가능하고, `excluded`는 유효한 `approval.aiScope: all`이 필요하다.
`standard`의 제외는 사람에게 남는다. 전체 범위도 원문·색인·revision 검사를 생략하거나 사람의 판단으로 표시하지 않는다.

scan 장부는 골격 hash·slot과 명시적 `noSkeleton` 선택을 기록한다. brief에는 선택 batch의 골격 발췌와 sourceRefs가 포함된다. 적용 batch의 carried 질문은 `answers`로 같은 batch Node에 답하거나 옮길 수 있고, 아직 적용하지 않은 질문·stale 사본은 Proposal을 다시 연결한다. AI 판단 이력은 장부를 합치고 다시 연결할 때도 보존한다. [스캔 작업 흐름](scan-workflow.md)에 순서와 게이트를 정한다.
