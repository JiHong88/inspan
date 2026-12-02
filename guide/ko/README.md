# 사용 안내

Inspan의 설치, 설계 변경, 코드 연결, 검토 절차를 다룹니다. 명령은 대상 앱의 루트에서 실행하며,
다른 폴더에서 실행할 때는 `--project`로 앱을 지정합니다.

[English](../en/README.md) · [전체 문서 목록](../README.ko.md)

## 문서 선택

| 하려는 작업 | 문서 | 확인할 내용 |
| --- | --- | --- |
| 처음 설치하고 설계 저장소 만들기 | [시작하기](getting-started.md) | 설치, 초기화, AI 연결, 첫 Proposal 적용 |
| 새 앱·기존 코드·기획 문서 중 시작 경로 선택 | [작업 절차](workflows.md) | 시작 조건, 작업 순서, 단계별 결과 |
| 기존 앱 코드에서 설계 항목 만들기 | [기존 코드 등록](existing-code.md) | inventory, skeleton, index, 장부와 batch |
| 등록한 설계의 질문과 초안 처리 | [스캔 결과 검토와 초안 정리](scan-workflow.md) | 답변 입력 파일, 초안 처리, scan·cutover 게이트 |
| 설계를 코드·테스트 파일에 연결 | [코드 연결과 완료 확인](code-linking.md) | binding, 관찰, 테스트 기록, finish |
| 모델로부터 문서 생성 | [생성 문서](generated-docs.md) | View·Artifact 등록, 렌더링, 손편집 처리 |
| 화면에서 설계와 승인 요청 검토 | [GUI](gui.md) | 화면 이동, 승인·관계·사후 검토 |
| 여러 AI에게 구현 작업 분배 | [작업 위임](delegation.md) | 전달할 설계와 파일 범위, 결과 수집, worktree |
| 저장 구조와 승인 원리 확인 | [Core와 데이터 구조](core.md) | Node·Edge·View·Artifact, 승인, 이력, 복구 |
| Inspan 자체 수정 | [개발 안내](development.md) | 소스 위치, 테스트, 문서 사이트 빌드 |

기존 코드 등록은 파일 조사부터 batch 적용까지를 설명합니다. 그 결과의 질문·초안을 처리하는 단계는
스캔 결과 검토 문서에서 이어집니다. 이미 진행한 단계는 반복하지 않아도 됩니다.

## 기본 용어

| 용어 | 저장하거나 처리하는 것 | 예 |
| --- | --- | --- |
| Node | 설계 항목의 내용 | 제목이 비어 있으면 저장을 거부한다는 규칙 |
| Edge | Node 사이의 관계 | 생성 API가 제목 규칙에 의존함 |
| View | 문서에 포함할 Node와 읽는 순서 | 할 일 생성 기능의 설명 |
| Artifact | 설계와 연결한 앱 파일 | API 소스, 입력 폼, 테스트 파일 |
| Proposal | 적용 전에 검토할 변경 요청 | 제목 규칙 추가와 관련 Node 연결 |
| ChangeSet | 검증·적용·이력을 관리하는 변경 단위 | 적용 결과의 `chg_…` 식별자 |

사용자가 요구사항과 결정을 전달하고, host AI가 이를 해석해 Proposal과 코드를 작성합니다.
Core는 JSON 구조, 참조, 승인 조건과 기록을 검사합니다. 앱의 테스트는 사용자나 host AI가 실행한 뒤 결과를 기록합니다.

예제의 `<chg>`, `<KEY>`, 파일 경로는 실제 출력과 앱 구성에 맞게 바꿉니다.
정확한 명령·필드·오류는 [계약 색인](https://github.com/hypeup-labs/inspan/blob/main/docs/README.md),
구현 파일은 [아키텍처](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md)에서 찾을 수 있습니다.
