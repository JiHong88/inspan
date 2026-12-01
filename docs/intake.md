# 파일 입력과 인터뷰 CLI

`ingest`와 `interview`는 **Modeling에 전달할 작업 자료**를 준비한다. 자연어 해석,
의미별 구조화, 실제 질문 표시는 호스트 AI가 담당한다. 이 두 명령은 LLM 호출·문서 OCR·폴더 스캔을 하지 않는다(기존 앱 스캔은 [`inspan scan`](scanner.md)).
프로젝트를 고르지 않으므로(`--project`를 주면 거부) 초기화 전에도 사용하며, Node/Edge 생성이나 승인을 수행하지 않는다.

## 파일·대화·혼합 입력

```sh
inspan ingest requirements.md diagram.png --out inputs.json
inspan interview start --input inputs.json --out brief-1.json
# 대화만: --prompt "개인용 할 일 웹앱"
# 혼합: --input inputs.json --prompt "1차에는 개인용만"
```

지정한 일반 파일만 읽는다. 원본은 보존하고 디렉터리는 스캔하지 않는다. 한 번에 1–20개,
파일당 20 MiB까지 받는다. UTF-8 텍스트는 총 12,000자까지 포함한다(`--max-chars`, 최대 200,000자).
파일별 절대 경로·바이트 수·SHA-256·포함 범위를 남긴다. 심볼릭 링크와 일반 파일이 아닌 경로는 거부한다.
텍스트 확장자(`.txt`·`.md`·`.json`·`.csv`·`.tsv`·`.html`·`.xml`·`.yaml`·`.yml`·`.rst`)의 UTF-8 텍스트만 포함하고,
PDF·이미지·다른 인코딩은 `external_reader`로 남긴다. 기록 뒤 바뀐 파일은 `interview read`가 `SOURCE_CHANGED`로 거부하고 `handoff`가 `changed`로 표시한다.
경로와 내용을 외부 서비스에 전송하지 않는다. 작업 파일에도 원본 내용이 포함되므로 공유 범위를 확인한다.

부분 텍스트나 외부 문서는 호스트 도구로 실제로 읽은 뒤 범위와 근거를 기록한다.

```sh
inspan interview read brief-1.json src_<id> --coverage full --anchor "페이지 1–3" \
  --actor "host-reader" --out brief-2.json
```

덜 읽었다면 `--coverage partial --limitations "표 2 미확인"`을 사용한다.
이는 기록 주체가 보고한 읽기 범위이며 OCR·의미 정확성을 Core가 인증하는 것은 아니다.

## 질문과 선택

호스트가 질문 하나를 다음 형태로 작성한다. `options`는 단일/복수 선택에 2–3개,
`mode: "text"`에는 빈 배열이다. 각 선택의 실제 의미와 조건을 `consequence`에 적는다.

```json
{
  "prompt": "완료 항목을 어떻게 정리할까요?",
  "why": "보존과 복원 범위를 결정합니다.",
  "mode": "single",
  "options": [
    {"id": "filter", "label": "완료 필터", "consequence": "상태를 유지하며 모아 봅니다."},
    {"id": "archive", "label": "보관함", "consequence": "기본 목록에서 숨기고 조회·복원합니다."}
  ],
  "blocking": true
}
```

```sh
inspan interview ask brief-2.json --question question.json --out brief-3.json
inspan interview answer brief-3.json q_<id> --choice archive --text "복원해도 완료 상태 유지" \
  --actor "user" --out brief-4.json
inspan interview handoff brief-4.json --out handoff.json
```

미응답 질문은 동시에 최대 2개다. `--choice`는 표시 번호가 아닌 안정적인 선택 ID이며,
복수 선택에서는 반복할 수 있다. 자유 답변은 `--text`, 보류는 `--defer`를 쓴다.
수정 답변도 같은 질문에 추가하여 이력을 보존한다. 최신 자유 답변의 정정·조건을 호스트가
함께 읽어야 한다. 기본값·침묵을 답변으로 저장하지 않는다. `actor`는 서명이나 승인 권한이 아니다.

## Modeling과 Core 연결

`handoff`는 원본 해시와 포함 텍스트를 다시 확인한다. 변경·접근 불가·본문 불일치,
읽기 누락, 필수 질문 미응답/보류가 있으면 `readyForModeling: false`와 해당 ID를 반환한다.
이 결과 자체는 정상적인 인계이므로 종료 코드는 0이다. 잘못된 명령·자료는 오류 코드 2다.
변경된 자료는 다시 `ingest`하고 기존 답변과의 차이를 호스트가 조정한다. 자동 재해석하지 않는다.

준비 상태는 전체 설계 완성이나 승인 여부가 아니다. Modeling은 원본·답변·현재 Node/Edge를
확인하고 기존 Proposal 계약에 맞춰 제안한다. 원문은 붙여 넣지 않고 가공한다: Node마다 1–2문장 `summary`(먼저 보이는 개요)와
스키마 필드로 다시 쓴 `content`(세부)를 두고, 원본은 `sourceRefs`로 인용한다. 처음 파일로 모델링하면 계획한 Node를
원본 위치별 `제목 — 요약`으로 보여 주고, 해석이 결과를 바꿀 때만 그 Node·구역을 짚어 질문 하나를 비차단으로 묻는다.
답할 사람이 없으면 계속 진행하고 요약 목록을 인계에 남긴다. 미해결 사항은 실제 영향받는 operation에 연결한다.
이후 `compile → prepare → 필요한 승인 → apply`가 그대로 필요하다. 답변은 승인으로 대체되지 않는다.

작업 문서 계약은 `schemas/v0.0.1/intake.schema.json`이다.
각 revision은 이전 문서의 `previousHash`를 남기지만 인증된 변경 이력이나 병합 프로토콜은 아니다.
`--out`은 기존 파일을 덮어쓰지 않는다. 새 이름으로 저장하며 `.inspan` 밖에 둔다.
작업 자료는 자동 소거 대상이 아니므로 원본·인계 파일의 보관/삭제는 사용자가 관리한다.

## 폴더 단위 입력과의 관계

`ingest`는 지정한 파일 1–20개를 작업 자료로 담는다. 폴더를 통째로 받아 분류·구역 색인·묶음·장부로 관리하는 것은
[`inspan bulk`](bulk-input.md)다. 두 흐름의 산출물은 모두 `.inspan` 밖의 작업 문서이고(`--out` 덮어쓰기 없음)
서로를 대체하지 않는다. ingest·interview 자료는 Modeling이, 묶음 지시서는 Scanner 역할(`inspan agent show scanner --brief`)이 읽는다. 묶음 지시서는 interview brief처럼 host AI가 읽는 근거이며 Proposal 계약은 그대로다.

API: `ingest_sources`, `start_interview`, `add_question`, `answer_question`,
`record_source_reading`, `interview_handoff` (`inspan.intake.intake`). 문서 작업은 입력 객체를 변경하지 않는다.
