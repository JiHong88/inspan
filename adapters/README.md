# AI adapters

도구별 연결 규칙만 둔다. 역할 판단·구조화 규칙은 [agents/](../agents/README.md),
모델 변경·승인·복구 로직은 Python Core가 소유한다.

- [공통 진입 지침](common.md): Codex·Claude Code·Cursor·Gemini CLI·GitHub Copilot이 공유하는 짧은 진입 규칙.
  원본의 `inspan:template:start`·`end` 표시는 버전을 담지 않는다. 설치 구현이 같은 본문에 도구별 marker/진입 형식과 패키지 버전을 적용한다.
  새 프로젝트는 `inspan init <앱 폴더> --adapter codex|claude|cursor|gemini|copilot|both`에서 사용할 도구를 선택한다.
  `both`는 AGENTS의 공통 블록을 CLAUDE에서 가져온다. 기존 프로젝트는 `inspan adapter install codex|claude|cursor|gemini|copilot` 중 해당 이름 하나를 선택한다.
- 블록은 역할 brief(`inspan agent show <role> --brief`)를 먼저 읽고 구역은 막혔을 때만 읽게 하는 라우터다. 매 턴 규칙은 brief에 두고
  블록에는 진입 규칙과 brief를 읽기 전에도 지킬 규칙(덜 정해진 요청, `x-important`, 코드 위임)만 둔다. 설치된 블록의 시작 줄에는 패키지 버전(`inspan.__version__`)이 있고,
  `inspan adapter upgrade|remove`는 본문이 이 버전과 같거나 Core가 인식하는 이전 빌드의 블록만 바꾸거나 지운다.
- 설치·조회·보존·검증 범위: [AI Adapter 문서](../docs/ai-adapters.md).

공통 지침을 도구별로 복제하거나 자체 LLM API를 필수로 하지 않는다.
