# 개발과 문서 관리

Inspan 저장소를 수정할 때 참조할 소스 파일, 계약 문서, 검증 명령과 문서 사이트 설정을 정리합니다.
별도 폴더가 표시된 경우를 제외하면 명령은 Inspan 저장소 루트에서 실행합니다.

[목차](README.md) · [English](../en/development.md) · [전체 아키텍처](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md)

## 참조 문서

| 문서 | 범위 | 관리 원칙 |
| --- | --- | --- |
| 루트 README 두 언어 | 제품 소개와 초기 설정 | 기능·명령·제약을 함께 갱신 |
| `guide/en/`, `guide/ko/` | 사용 절차와 예시 | 같은 파일명·주제·예시·기능 범위 유지 |
| `docs/` | 필드·조건·오류 | 현재 구현의 계약; 새 계약은 색인에 연결 |
| `docs/architecture.md` | 모듈·파일별 책임 | §4 제품·하네스 모듈 지도, §6 관련 소스 파일 |
| `agents/`, `adapters/` | 사용자 앱에서의 AI 동작 | 역할 지침과 호스트 연결; brief 예산·행동 평가 |
| `tests/README.md` | 테스트 범위 | 테스트가 보장하는 것과 한계 설명 |

가이드와 사이트는 wheel에 포함되지 않습니다. Core·스키마·계약 문서·AI 지침은 패키지에 포함됩니다.
문서는 현재 상태를 설명하고, 로컬 작업 계획은 Git에서 제외한 `TODO.md`에 둡니다.

## 변경 대상별 소스 파일

| 바꾸려는 것 | 시작 파일 | 함께 확인할 계약·검증 |
| --- | --- | --- |
| CLI 이름·옵션·출력 | [cli/main.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/main.py), 명령별 모듈 | [CLI 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md), `test_cli*`, 문서 명령 검사 |
| Proposal 해석 | [proposal_compiler.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/proposal_compiler.py) | [컴파일 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/proposal-compiler.md), 참조·승인·영향 테스트 |
| 승인·저널·복구 | [approval.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/approval.py), [apply_engine.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/apply_engine.py) | [승인](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md), [apply](https://github.com/hypeup-labs/inspan/blob/main/docs/apply-engine.md), 장애·복구 테스트 |
| 등록·연결·구현 확인 | [implementation_check.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/implementation_check.py) | [코드 연결](https://github.com/hypeup-labs/inspan/blob/main/docs/code-linking.md), Artifact·finish·coverage 테스트 |
| 설계 지연 | [design_lag.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/design_lag.py), [not_in_code.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/not_in_code.py) | `test_design_lag`, `test_not_in_code`, `test_lag_surfaces` |
| 생성 문서 | [generated_docs.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/generated_docs.py) | [View 계약](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md), `test_generated_docs`, `test_docs_surfaces` |
| GUI API·화면 | [gui/server.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/server.py), `gui/static/` | [GUI 가이드](gui.md), Python 응답 검사, 브라우저 계약 표본 |
| AI 지침·adapter | [agents/README.md](https://github.com/hypeup-labs/inspan/blob/main/agents/README.md), [agent_adapter.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/ai/agent_adapter.py) | 문서 예산·구역 검사와 [호스트 eval](https://github.com/hypeup-labs/inspan/blob/main/docs/evals.md) |
| 문서 사이트 | [mkdocs.yml](https://github.com/hypeup-labs/inspan/blob/main/mkdocs.yml), [테마](https://github.com/hypeup-labs/inspan/blob/main/docs_theme/main.html), [스타일](../assets/guide.css), [그림 렌더](../assets/guide.js) | 아래 빌드·링크·브라우저 확인 |

의존 방향은 대체로 CLI·GUI → report·intake·code·ai → Core입니다.
의미 판단은 host AI, 결정적 검사는 Core가 맡습니다. CLI나 GUI에 별도 승인 규칙을 만들지 않습니다.
JSON이 설계의 쓰기 원본이고 View·HTML·보고서는 파생 표현입니다.

## 버전 관리

패키지 버전은 [`src/inspan/__init__.py`](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/__init__.py)의
`__version__` 한 곳에서 관리합니다. setuptools는 배포 파일을 만들 때 이 값을 읽고, `inspan --version`도 같은 값을 보여 줍니다.

호환되는 수정은 patch, 호환되는 기능 추가는 minor, 호환성을 깨는 변경은 major를 올립니다.
배포한 패키지 버전은 재사용하지 않습니다. Git 릴리스 태그 `v<패키지 버전>`은 스키마를 포함한 해당 소스를 가리킵니다.

검사와 게시는 [배포 절차](https://github.com/hypeup-labs/inspan/blob/main/CONTRIBUTING.md#release-procedure)를 따릅니다.

스키마 파일은 `schemas/` 바로 아래에 둡니다. 저장 기록의 `schemaVersion`은 별개이며 현재 `0.0.1`입니다.
패키지를 배포한다고 자동으로 올리지 않습니다. 다른 데이터 형식을 지원하려면 기존 기록의 호환성과 변환 경로를 별도로 정해야 합니다.
과거 정의는 해당 Git 릴리스 태그에서 확인하며, 실행 시에는 패키지에 포함된 데이터 형식만 지원합니다.

## 검증 명령

저장소 루트의 `.venv/bin/python tools/check_harness.py`는 모델 조회·승인·복구·구현 완료·스캔의 작은 핵심 검사 집합을 실행합니다.
`--list`로 범위를 확인하고 `--group host`처럼 일부만 고를 수 있습니다. 결과는 Git에서 제외되는 `runs/harness-quick/`에 남습니다.

이 명령은 실제 LLM을 호출하지 않으며, 통과가 LLM의 지침 준수나 전체 Core 동작을 보장하지 않습니다.
검사 목록과 한계는 [빠른 하네스 점검](https://github.com/hypeup-labs/inspan/blob/main/tests/README.md#빠른-하네스-점검)을 참고합니다.

개발 환경은 [CONTRIBUTING](https://github.com/hypeup-labs/inspan/blob/main/CONTRIBUTING.md)을 따릅니다.
Python 테스트는 형제 테스트 모듈을 import하므로 문서의 개별 모듈 검사는 `tests/`에서 실행합니다.

```bash
cd tests
../.venv/bin/python -m unittest test_agent_docs
```

이 검사는 README·계약·AI 지침·가이드의 명령과 링크를 확인합니다.
영어·한국어 페이지의 파일 구성이 같은지, 가이드가 GitHub 소스 링크로 연결한 파일이 실제로 있는지도 확인합니다.
문장 의미의 번역 일치나 화면 레이아웃을 자동으로 증명하지는 않습니다.

소스 동작을 바꿨다면 저장소 루트에서 관련 테스트와 필요한 회귀 검사를 실행합니다.

```bash
.venv/bin/python -m unittest discover -s tests
node --test "src/inspan/gui/static/tests/*.test.mjs"
python tools/check_distribution.py
python tools/check_tracked.py
python tools/build_tokens.py --check
```

전체 Python 테스트는 시간이 걸립니다. 변경 영역의 테스트를 먼저 고르되 Core·schema 동작 변경은 전체 회귀도 확인합니다.
통과·실패·skip 수와 실행하지 않은 범위를 보고합니다. 테스트 fixture는 임시 복사본에서 바꾸고,
테스트를 통과시키기 위해 저장된 fixture를 이유 없이 바꾸지 않습니다.

## 문서 사이트

### 원본과 산출물

Markdown 가이드를 MkDocs 기본 테마와 저장소의 재정의 설정으로 빌드합니다.
탐색·검색은 `mkdocs.yml`, 본문 언어·footer·색상 모드는 `docs_theme/`에서 설정합니다.

```text
guide/
├── README.md · README.ko.md    두 언어의 가이드 색인
├── en/                        영어 색인과 가이드 10개
├── ko/                        한국어 색인과 가이드 10개
└── assets/                    공통 스타일과 Mermaid 초기화
mkdocs.yml                     탐색·검색·빌드 설정
requirements-docs.txt           런타임과 분리한 문서 의존성
docs_theme/                    본문 언어·공통 footer·색상 모드
.github/workflows/pages.yml    검증·빌드·Pages 배포
site/                          생성 결과, Git 제외
```

가이드 내부 링크는 상대 Markdown 경로로 작성합니다. 사이트 밖의 계약·소스는 GitHub `blob/main` URL로 연결해
사이트에서도 파일을 열 수 있게 합니다. 새 파일을 옮기면 대응 언어와 원래 진입 문서의 링크를 함께 고칩니다.

Mermaid는 버전을 고정한 jsDelivr 스크립트로 표시합니다. 본문·검색·스타일은 빌드 산출물에 포함됩니다.
그림 라이브러리를 읽지 못하면 Mermaid 원문이 남고, JavaScript를 끈 경우에도 본문과 문서 링크를 읽을 수 있습니다.

### 로컬 빌드와 미리보기

저장소 루트에서 문서 전용 환경을 만듭니다. 앱 실행 환경과 분리해도 됩니다.

```bash
python3 -m venv .venv-docs
.venv-docs/bin/python -m pip install -r requirements-docs.txt
.venv-docs/bin/python -m mkdocs build --strict
.venv-docs/bin/python -m mkdocs serve --dev-addr 127.0.0.1:8000
```

PowerShell에서는 `.venv-docs\Scripts\python.exe`를 사용합니다.
미리보기가 끝나면 해당 터미널에서 Ctrl-C로 종료합니다. `site/`는 직접 수정하지 않습니다.
`--strict`는 누락 페이지·깨진 내부 링크·잘못된 내부 앵커 같은 경고를 실패로 처리합니다.

### GitHub Pages 배포

1. 저장소의 **Settings → Pages → Build and deployment → Source**를 **GitHub Actions**로 설정합니다.
2. 이 설정과 가이드 파일을 `main`에 반영합니다.
3. **Documentation site** workflow의 build·deploy 결과를 확인합니다. 필요하면 main에서 수동 실행할 수 있습니다.
4. 성공한 deployment의 URL에서 영어·한국어 메뉴, 검색, 모바일 화면을 확인합니다.

배포 주소는 [Inspan 문서 사이트](https://hypeup-labs.github.io/inspan/)입니다.
설정 파일이 있다는 것과 실제 배포 성공은 다릅니다. Pages 사용 가능 여부와 저장소 설정은 GitHub 계정·플랜에 따릅니다.
다른 계정이나 저장소로 옮기면 `site_url`, `repo_url`, 가이드의 GitHub 소스 링크를 함께 수정합니다.

PR에서는 문서 테스트와 strict 빌드만 실행합니다. main push·main 수동 실행은 빌드 산출물을 업로드하고,
`github-pages` environment의 배포 job이 `pages: write`·`id-token: write`로 배포합니다.

워크플로는 `gh-pages` 브랜치를 커밋하거나 force-push하지 않습니다.
설정 근거는 [GitHub의 custom workflow 안내](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages)입니다.

### 문서 검증 항목

| 검사 | 확인할 결과 |
| --- | --- |
| 영어·한국어 문서 | 파일·주제·명령·제약이 대응함 |
| 진입 문서의 링크 | README와 계약 색인에서 새 경로로 이동 가능 |
| 자동 검사 | strict 빌드, 문서 명령·소스 링크 검사 통과 |
| 좁은 화면 | 본문이 넘치지 않고 넓은 표·그림은 스크롤 가능 |
| 브라우저 동작 | 한국어·영어 검색과 다이어그램 동작 |

새 계약 문서는 [docs/README.md](https://github.com/hypeup-labs/inspan/blob/main/docs/README.md)에 연결합니다. 배포 workflow 성공만으로 제품 런타임의 전체 테스트가
통과했다고 보고하지 않습니다. 제품 검증은 별도의 Core contracts workflow가 맡습니다.
