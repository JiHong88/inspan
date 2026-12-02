# 모델에서 문서를 생성하고 유지하기

View에서 Markdown 또는 HTML 파일을 만들고, 모델이 바뀐 뒤에도 최신 내용인지 검사하는 절차입니다.
초기화된 앱, 문서에 넣을 Node, 출력 경로가 필요합니다. 해당 Node를 포함한 View를 선택하거나 만듭니다.
예제에서는 `docs/task-flow.md`를 등록하고 생성한 뒤 `docs` 범주에서 상태를 확인합니다.

[목차](README.md) · [English](../en/generated-docs.md) · [코드 연결](code-linking.md)

## 출력 종류

| 종류 | 목적 | 쓰기와 최신성 |
| --- | --- | --- |
| 일반 View 렌더 | 현재 설계를 읽거나 사본으로 공유 | `render <VIEW_ID>`로 읽고 `--out`으로 새 파일에 저장 |
| GUI 내보내기 | 문서·보고서 사본 보관 | 기본 `design/docs/`에 저장; 모델 변경 뒤 필요하면 다시 출력 |
| 등록된 생성 문서 | 저장소의 특정 파일을 모델의 출력으로 관리 | 표지 Artifact와 `render --doc PATH`; open-items `docs`가 최신성 검사 |
| 이 저장소의 가이드 | Inspan 도구 사용법과 구조 설명 | 사람이 Markdown을 관리하고 MkDocs가 GitHub Pages로 빌드 |

여기서 설명하는 “생성 문서”는 사용자의 앱에 등록한 모델 출력입니다.
내용은 Node에서 읽고, 포함할 항목과 순서는 View가 정합니다.

```mermaid
flowchart TD
    Proposal["설계 변경 Proposal"] -->|정책에 따라 적용| Node["Node: 결정의 원본"]
    Node -->|ID로 참조| View["View: 문서에 넣을 항목과 순서"]
    View -->|표지 Artifact가 연결| File["저장소의 문서 경로"]
    View -->|render --doc| Render["결정적 렌더링"]
    Render -->|파일 교체와 관찰 기록| File
    File -->|모델·기준선·현재 바이트 대조| Gate["open-items docs"]
```

View의 `nodeIds`는 고정된 목록입니다. 새 Node를 만들었다면 필요한 View에도 넣어야 문서에 나타납니다.

## View와 파일 등록

앱 폴더에서 View 목록과 출력할 문서를 확인합니다. `<view>`는 `views` 결과에 있는 실제 ID로 바꿉니다.

```bash
inspan views
inspan view <view>
inspan render <view> --compact --lang ko
```

View가 없거나 필요한 Node가 빠져 있으면 등록 Proposal에 View 생성·수정도 포함합니다.

AI는 Proposal로 View와 Artifact를 만들거나 수정합니다. `.inspan/model/`을 직접 편집하지 않습니다.
생성 문서 Artifact의 `description` 전체는 다음 표지 형식입니다.

```text
inspan:generated view=<실제 View ID> lang=ko
```

`lang`은 `en` 또는 `ko`이며 생략하면 `en`입니다. 이 표지는 별도 스키마 필드가 아니라 문자열 관례입니다.
Artifact는 `bindings: []`를 사용하고 `units`와 `condition`은 두지 않습니다.
파일 확장자가 `.md`이면 간결 Markdown, `.html`이면 전체 HTML을 만듭니다.
표지의 추가·변경·제거는 `artifact_change`로 검토하므로 첫 쓰기의 권한도 해당 변경에서 정합니다.

다음은 그 Proposal의 Artifact 연산에 들어갈 필드입니다. View ID는 실제 모델 값을 사용합니다.

```json
{
  "path": "docs/task-flow.md",
  "description": "inspan:generated view=v_REPLACE_WITH_ACTUAL_ID lang=ko",
  "bindings": []
}
```

컴파일은 잘못된 표지나 최종 모델에 존재하지 않는 View를 `GENERATED_DOC_INVALID`로 거부합니다.
세부 제약은 [Artifact 표지](https://github.com/hypeup-labs/inspan/blob/main/docs/artifacts.md#생성-문서-표지)와 [View 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md#생성-문서)에 있습니다.

AI가 전체 Proposal을 `design/generated-docs.proposal.json`에 작성한 뒤 검증하고 적용합니다.

```bash
inspan validate-proposal design/generated-docs.proposal.json
inspan change design/generated-docs.proposal.json
```

`change`가 승인을 기다리면 출력된 명령을 따릅니다. 등록이 적용된 뒤 다음 단계로 진행합니다.

## 문서 생성

아래 경로는 실제로 생성 문서 Artifact에 등록하고 적용한 경로로 바꿉니다.

```bash
inspan render --doc docs/task-flow.md
inspan open-items --category docs
```

여러 파일은 `--doc`을 반복하거나, 최신 상태가 아닌 생성 문서 전체에 `--docs`를 사용합니다.

```bash
inspan render --doc docs/task-flow.md --doc docs/api.md
inspan render --docs
```

`--doc`·`--docs`에서는 View ID, `--out`, `--format`, `--lang`, `--compact`를 함께 주지 않습니다.
언어와 형식은 등록된 Artifact의 표지와 경로가 정합니다.

Core는 쓰기 직전 파일 SHA를 다시 확인하고, 임시 파일을 만든 뒤 교체하고 관찰을 남깁니다.
도중에 다른 편집이 생기면 `GENERATED_DOC_CHANGED`로 거부할 수 있습니다.

파일 쓰기는 모델 Apply 저널 밖이므로, 모델 적용 완료와 문서 쓰기 완료는 별도 결과입니다.

여러 파일 중 일부가 실패하면 `partial`·`refused`와 파일별 `results`를 확인합니다.
종료 코드 0은 선택한 문서를 모두 썼거나 이미 최신이었다는 뜻이고, 1은 하나 이상 거부됐다는 뜻입니다.

쓴 뒤에는 `docs` 보고서에서 해당 경로에 미해결 문서 작업이 없는지 확인합니다.

## 문서 상태와 처리

| 상태 | 뜻 | 다음 행동 |
| --- | --- | --- |
| `current` | 현재 렌더링과 파일·최신 관찰이 일치 | 그대로 읽음 |
| `missing` | 등록한 파일이 없음 | `render --doc`으로 생성 |
| `stale` | Core가 썼던 내용이지만 현재 모델과 다름 | `render --doc`으로 재생성 |
| `unwritten` | 현재 Artifact 기준의 생성 관찰이 없음 | 표지 변경의 권한으로 첫 렌더링 |
| `unrecorded` | 파일은 현재 렌더링과 같고 관찰만 없음 | `render --doc`이 관찰만 기록 |
| `edited` | 생성 기준선이 있는데 Core가 쓰지 않은 바이트 | 손편집을 읽고 의도를 Node에 반영한 뒤 정책에 맞게 재생성 |
| `orphan` | 표지의 View가 없음 | View나 Artifact를 고치는 Proposal |
| `invalid` | 표지·모델·경로·관찰 등 검증 실패 | 오류의 구체적 원인 수정; 무조건 덮어쓰지 않음 |

기준선은 현재 Artifact 해시에서 Core가 남긴 생성 관찰입니다.
일반 파일이던 때의 관찰은 생성 기준선으로 세지 않습니다. 표지나 경로 변경도 검토되므로 그 뒤 첫 쓰기는 별도로 판단합니다.
`artifact-observation record`로 생성 문서 기준선을 대신 만들 수 없습니다.

## 손으로 편집한 문서

예를 들어 사람이 문서의 “제목 필수”를 “제목 선택”으로 고쳤다면, 단순히 문서를 다시 쓰기 전에 의도를 확인해야 합니다.
`open-items`가 제공하는 diff 줄로 내용을 읽습니다.

```bash
git diff -- docs/task-flow.md
```

의도된 변경이면 해당 Node의 Proposal을 준비하고 승인 정책에 따라 적용합니다.
그다음 파일을 다시 쓸 때 손편집을 대체해도 된다는 acknowledgement가 필요합니다.

| 결정 방식 | 필요한 처리 |
| --- | --- |
| person decider, loop 아님 | 실제 판단 이유를 `--reason`에 전달 |
| AI 결정 모드 | 허용되는 AI가 `--ai`, `--reason`, `--evidence`로 결정 |
| AI 결정 모드가 아닌 loop | `--reason`으로 우회하지 못함; 사람이 복원하거나 편집 의도를 Node로 옮겨 처리 |

`open-items`가 현재 정책에 맞는 다음 명령을 제공합니다. 근거 없이 placeholder를 그대로 복사하지 않습니다.
acknowledgement가 없으면 `GENERATED_DOC_EDITED`로 거부하고 파일을 보존합니다.
AI 결정은 `inspan decisions`에서 확인할 수 있습니다.

## 규칙 파일과 완료 게이트

`.claude/rules/*.md`도 생성할 수 있습니다. View Node들의 `content.appliesTo`에서 경로 패턴을 모아
`paths` frontmatter를 작성합니다. 유효한 패턴이 없으면 `invalid`이며 이 경로 아래 `.html`은 허용하지 않습니다.
생성 파일에는 Node를 Proposal로 바꾼 뒤 렌더하라는 안내가 들어갑니다.

최신 상태가 아닌 생성 문서는 open-items의 `docs` 범주에 남고 루프·머지 게이트가 확인합니다.
`finish`는 바꾼 Node를 포함하는 View의 문서 또는 작업 범위에 든 문서가 해결돼야 완료할 수 있습니다.
생성 문서는 일반 코드 drift·implementation 변경 파일 검사에서 제외하고 전용 기준선으로 확인합니다.

## 구현·검증 파일

| 책임 | 파일 | 검증 |
| --- | --- | --- |
| 표지 해석과 Artifact 제약 | [artifact_model.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/artifact_model.py) | 생성 표지·컴파일 거부 테스트 |
| View 출력 | [view_renderer.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/view_renderer.py) | `test_view_renderer.py` |
| 상태 판정·쓰기·관찰 | [generated_docs.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/generated_docs.py) | `test_generated_docs.py` |
| CLI 인자와 결과 | [cli/render.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/render.py) | 생성 문서 CLI 테스트 |
| 남은 일·작업 범위 | [open_items.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/open_items.py), [scope_gate.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/scope_gate.py) | `test_docs_surfaces.py` |
| 편집 알림·세션 시작 | [ai/claude_hook.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/ai/claude_hook.py), [session_start.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/session_start.py) | 생성 문서 surface 테스트 |

[View 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md)과 [Open items 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/open-items.md#생성-문서docs)이 정확한 상태·오류·정책을 정의합니다.
