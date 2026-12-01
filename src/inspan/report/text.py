"""Words of the design-status report in each supported language (English is the default).

Every language has the same keys; a test compares them. Values with `{name}` fields are
filled with str.format by report.renderer. Model text (titles, reasons) is never translated.
`ruleMessages` gives the report language's sentence for a design-quality rule ID, filled with the
values Core's message names (`pointer`, `target`, `nodes`, `relations`, `type`, `layer`, `fields`, `n`),
which report.renderer reads from the finding's target record; a rule it does not name, or whose values
cannot be read (and every rule in English), keeps Core's English message. Other Core messages
(validation errors, broken-record causes, drift reasons) stay in English, as machine output.
"""

TEXT = {
    'en': {
        'title': 'Design status report — {project}',
        'eyebrow': 'Inspan · Report',
        'generated': 'design-status · generated {at} · snapshotHash {hash}',
        'notice': ('A read-only document derived from a snapshot at the time of reading. Only the structure was '
                   'checked; whether the content is right and whether code implements it was not. Code links and '
                   'test runs are what sessions reported; Core did not run them.'),
        'unverified': ('Only the structure was checked. Content and implementation are not verified. Links and test '
                       'runs were reported by sessions; Core did not run them (`session_reported`).'),
        'none': 'None',
        'other': 'Other',
        'item': 'Item', 'value': 'Value',
        'sections': ['Overview', 'Diagram', 'Layers', 'Relations', 'Impact reach', 'Design quality', 'Code links',
                     'Test evidence', 'Recent changes', 'Open items', 'Not verified'],
        'project': 'Project', 'approvalMode': 'Approval mode', 'counts': 'Nodes / Edges / Views / Artifacts',
        'structural': 'Structural validation', 'structuralValue': '{status} ({errors} errors, {warnings} warnings)',
        'semanticImpl': 'Content · code', 'unverifiedPair': 'not reviewed · not verified',
        'coverage': 'Code links (implementation layers)',
        'coverageValue': 'implements {impl}/{implTotal}, L6 verifies {ver}/{verTotal}',
        'error': 'Error: {message}',
        'noticeFailed': ('A read-only document derived from a snapshot at the time of reading. Structural validation '
                         'failed (see inspan validate): broken records are listed in the overview and left out of every '
                         'figure. Content and code were not verified.'),
        'brokenHeading': 'Broken records', 'detachedHeading': 'Edges not followed (endpoint broken or missing)',
        'record': 'Record', 'cause': 'Cause', 'reason': 'Reason',
        'layer': 'Layer', 'received': 'Received', 'sent': 'Sent',
        'layersNote': 'Received and sent count confirmed Edges to and from other layers.',
        'total': 'Total', 'watchPaths': 'With watchPaths', 'isolated': 'Unlinked Nodes',
        'suggestedEdges': 'Suggested (unconfirmed) Edges', 'cycles': 'Cycles (confirmed dependencies)',
        'unconfirmed': 'Unconfirmed Edges', 'cyclesHeading': 'Cycles',
        'candidates': 'Candidates', 'maxDepth': 'Max depth',
        'moreImpact': '{n} more Nodes also have candidates.',
        'impactNote': ('{n} Nodes have candidates. Basis: {basis}. Candidates are for review, '
                       'not instructions to change.'),
        'qualityNotChecked': 'Quality signals were not computed because structural validation failed (not_checked).',
        'qualityNotCheckedBroken': ('Quality signals were not computed because {n} model file(s) cannot be read '
                                    '(not_checked). Run inspan repair --check to see how to repair them.'),
        'ruleSet': 'Rule set', 'withoutSchema': 'Nodes without a content schema',
        'severity': 'Severity', 'rule': 'Rule', 'target': 'Target', 'message': 'Message',
        'files': 'Registered files', 'units': 'Units', 'unitsValue': '{units} ({files} files)',
        'implLayers': 'Implementation layers', 'withImplements': 'Nodes with implements',
        'withVerifies': 'L6 Nodes with verifies', 'unitCheck': 'Unit check (source scan)',
        'unitCheckValue': '{found} found, {missing} missing, {notChecked} not checked, {candidates} undeclared candidates',
        'unitCheckNone': 'not checked ({reason})',
        'byNode': 'Links by Node', 'byFile': 'Observation by file', 'observations': 'Observations: {counts}',
        'file': 'File', 'state': 'State', 'reasons': 'Reasons', 'drift': 'drift',
        'driftNotChecked': 'Not checked: {reason}',
        'driftSummary': 'Status {status} · Git {git} · warning {warning}, info {info}', 'path': 'Path',
        'moreRows': '{n} more not listed; inspan drift --details lists every file.',
        'quietFiles': 'Counted, not listed: current {current}, unobserved {unobserved}.',
        'driftUnobserved': ('The {n} unobserved files are counted in the observation summary above and not listed again. '
                            'Record a baseline with inspan artifact-observation record --state unobserved.'),
        'ruleMessages': {},
        'codeNote': 'A link does not prove implementation. Observation compares only file bytes with the design baseline.',
        'testsUnreadable': 'Test runs cannot be read.', 'noRun': 'No runs recorded',
        'records': 'Records', 'basis': 'Basis', 'outcome': 'Outcome', 'command': 'Command',
        'historyUnreadable': 'The change history cannot be read.', 'execution': 'Execution', 'changeTarget': 'Target',
        'recentMore': 'The latest {shown} of {total} changes.',
        'openCategories': {'questions': 'Questions', 'estimates': 'Open estimates', 'scan': 'Scan work', 'drafts': 'Drafts', 'migration': 'Migration', 'unreviewed': 'Impact candidates without a review', 'stale': 'Impact reviews that no longer hold',
                           'code': 'Registered files without a current observation',
                           'lag': 'Nodes that state identifiers the code dropped',
                           'docs': 'Generated documents that are not the rendering of their View',
                           'implementation': 'Recent ChangeSets with an incomplete implementation check',
                           'coverage': 'Managed code files and Nodes without a confirmed link',
                           'tests': 'Nodes whose latest test run did not pass',
                           'rules': 'Rule check hits (violation candidates)',
                           'unguarded': 'Rule Nodes without a check or test code',
                           'conflicts': 'Open conflicts between sources',
                           'edges': 'Suggested Edges', 'pending': 'Prepared changes nobody applied',
                           'edits': 'Model files edited outside Core',
                           'decisions': 'AI decisions not yet acknowledged'},
        'openCategory': 'Category', 'openNext': 'Next command',
        'openCategoryNotChecked': 'not checked ({reason})',
        'openNotChecked': 'Open items were not computed: {reason}',
        'notificationsHeading': 'AI notifications',
        'notificationsSummary': ('{total} unread audit records: {attention} attention, {routine} routine. '
                                 'These are not pending approvals; reading them is optional.'),
        'notificationsNotChecked': 'AI notifications were not checked: the audit history could not be read.',
        'notificationsIrreversible': 'Irreversible; no rollback is available.',
        'notificationsMore': '{n} other audit records. Full history and evidence: `inspan decisions`.',
        'notificationsDetailsMore': '{n} further important values or evidence references in the full record.',
        'openWindow': ('Implementation check: {checked} ChangeSet(s) from the newest to `{anchor}`, the newest '
                       'implementation-layer change whose check has no error but those of the changed files themselves; '
                       'changed files from {source} ({files}).'),
        'openWindowAll': ('Implementation check: every completed ChangeSet ({checked}); each implementation-layer change '
                          'has an error beyond those of the changed files themselves; changed files from {source} ({files}).'),
        # scope.source values not shown as they are
        'openSources': {'unborn': 'the working tree (no commit yet)',
                        'filesystem': 'a folder without Git (no changed file is known)'},
        'openMore': '{n} more not listed; `inspan open-items` lists every one.',
        'openNote': ('What the project still owes after its changes, as `inspan open-items` lists it; each row names the '
                     'command to run next. `inspan open-items --fail-on any` fails a CI job while any remain; a '
                     'category it could not check leaves the gate a draft instead.'),
        'diagramNone': 'None (diagram: none)',
        'captionSummary': ('Between layers (line width = confirmed relations). {n} Nodes summarized; '
                           'see the connections of each Node in the GUI Connections tab.'),
        'captionFull': '7-layer columns · {nodes} Nodes · {edges} Edges.',
        'svgFull': '7-layer column diagram, {nodes} Nodes, {edges} Edges',
        'svgSummary': 'Diagram between layers, {n} layers',
        'legendEstimate': 'estimate = dotted border + hatch',
        'legend': ('Layer = color; lifecycle = border (draft dashed · review solid · approved thick · deprecated faded); '
                   'Edge type = line (depends_on solid · implements accent · constrained_by dashed · related_to no arrow); '
                   'Edge status = suggested dotted · rejected faded.'),
        'mermaidLegend': ('Legend: `-->` depends_on, `==>` implements, `-.->` constrained_by, `---` related_to (no arrow); '
                          '`|suggested|` and `|rejected|` mark unconfirmed Edges.'),
    },
    'ko': {
        'title': '설계 점검 보고서 — {project}',
        'eyebrow': 'Inspan · 보고서',
        'generated': 'design-status · 생성 {at} · snapshotHash {hash}',
        'notice': ('이 문서는 조회 시점의 스냅샷에서 만든 읽기 전용 파생 문서입니다. 구조 검증만 통과했으며 의미·구현 검증은 '
                   '확인되지 않았습니다. 코드 연결과 테스트 실행 기록은 세션이 보고한 것이고 Core가 실행하지 않았습니다.'),
        'unverified': ('구조 검증만 통과했습니다. 의미·구현은 확인되지 않았습니다. 연결·테스트 기록은 세션 보고이며 '
                       'Core가 실행하지 않았습니다(`session_reported`).'),
        'none': '해당 없음',
        'other': '기타',
        'item': '항목', 'value': '값',
        'sections': ['개요', '전체 다이어그램', '레이어 구성', '관계 상태', '변경 파급 범위', '설계 품질', '구현 연결',
                     '테스트 근거', '최근 변경', '남은 일', '확인되지 않은 것'],
        'project': '프로젝트', 'approvalMode': '승인 모드', 'counts': 'Node / Edge / View / Artifact',
        'structural': '구조 검증', 'structuralValue': '{status} (오류 {errors}, 경고 {warnings})',
        'semanticImpl': '내용 · 구현', 'unverifiedPair': '검토 안 됨 · 확인 안 됨',
        'coverage': '구현 연결 (구현 레이어)',
        'coverageValue': 'implements {impl}/{implTotal}, L6 verifies {ver}/{verTotal}',
        'error': '오류: {message}',
        'noticeFailed': ('이 문서는 조회 시점의 스냅샷에서 만든 읽기 전용 파생 문서입니다. 구조 검증에 실패했습니다'
                         '(inspan validate 참고). 깨진 레코드는 개요에 나열하고 모든 수치에서 뺐습니다. 의미·구현은 확인하지 않았습니다.'),
        'brokenHeading': '깨진 레코드', 'detachedHeading': '따라가지 않은 Edge(끝점이 깨졌거나 없음)',
        'record': '레코드', 'cause': '원인', 'reason': '이유',
        'layer': '레이어', 'received': '받는 관계', 'sent': '보내는 관계',
        'layersNote': '받는 관계·보내는 관계는 다른 레이어와 잇는 confirmed Edge 수입니다.',
        'total': '합계', 'watchPaths': 'watchPaths 지정', 'isolated': '연결 없는 Node',
        'suggestedEdges': '미확정(suggested) Edge', 'cycles': '순환(confirmed 의존)',
        'unconfirmed': '미확정 Edge', 'cyclesHeading': '순환',
        'candidates': '후보 수', 'maxDepth': '최대 depth',
        'moreImpact': '외 {n}개 Node에도 후보가 있습니다.',
        'impactNote': '후보가 있는 Node {n}개. 계산 근거: {basis}. 후보는 검토 대상이며 수정 지시가 아닙니다.',
        'qualityNotChecked': '구조 검증 오류가 있어 품질 신호를 계산하지 않았습니다(not_checked).',
        'qualityNotCheckedBroken': ('읽을 수 없는 모델 파일 {n}개가 있어 품질 신호를 계산하지 않았습니다(not_checked). '
                                    'inspan repair --check로 고치는 방법을 확인하세요.'),
        'ruleSet': '규칙 세트', 'withoutSchema': 'content 스키마 없는 Node',
        'severity': '심각도', 'rule': '규칙', 'target': '대상', 'message': '메시지',
        'files': '등록 파일', 'units': '단위', 'unitsValue': '{units} (파일 {files}개)',
        'implLayers': '구현 레이어', 'withImplements': 'implements 있는 Node',
        'withVerifies': 'verifies 있는 L6 Node', 'unitCheck': '단위 확인 (소스 스캔)',
        'unitCheckValue': '찾음 {found}, 못 찾음 {missing}, 확인 안 함 {notChecked}, 미선언 후보 {candidates}',
        'unitCheckNone': '확인 안 함 ({reason})',
        'byNode': 'Node별 연결', 'byFile': '파일별 관찰 상태', 'observations': '관찰 상태: {counts}',
        'file': '파일', 'state': '상태', 'reasons': '이유', 'drift': 'drift',
        'driftNotChecked': '확인하지 않음: {reason}',
        'driftSummary': '상태 {status} · Git {git} · warning {warning}, info {info}', 'path': '경로',
        'moreRows': '외 {n}개는 나열하지 않았습니다. 전체 목록은 inspan drift --details로 봅니다.',
        'quietFiles': '나열하지 않고 개수만 셉니다: current {current}, unobserved {unobserved}.',
        'driftUnobserved': ('unobserved 파일 {n}개는 위 관찰 상태에서 세었으므로 다시 나열하지 않습니다. '
                            '기준선은 inspan artifact-observation record --state unobserved로 기록합니다.'),
        'ruleMessages': {
            'edge.reason_blank': '관계 이유(reason)가 공백뿐입니다.',
            'edge.watch_path_missing': "감시 경로 '{pointer}'가 대상 Node {target}에 없습니다.",
            'artifact.binding_overlap': 'Node {nodes}가 이 파일 전체와 단위·경로로 함께 연결되어 있습니다({relations}).',
            'artifact.node_path_missing': "연결된 경로 '{pointer}'가 Node {nodes}에 더 이상 없습니다.",
            'artifact.broad_file': '이 파일은 파일 전체로 Node {n}개에 연결되어 있어, 변경이 어느 설계에 닿는지 알 수 없습니다.',
            'node.suggested_only': 'suggested Edge로만 이어져 있습니다. confirmed Edge나 확정 Artifact 연결이 없습니다.',
            'node.unconnected': '활성 Node로 가는 Edge나 확정 Artifact 연결이 없습니다.',
            'node.unknown_type': "type '{type}'은 레이어 {layer}의 권장 유형 목록에 없습니다.",
            'node.broad_binding': '이 Node에 파일 전체로 묶인 파일이 한 관계에 {limit}개를 넘어({relations}), 연결이 볼 곳을 좁혀 주지 못합니다.',
            'node.open_conflict': "출처끼리 어긋난 내용 {id}('{topic}')이 아직 결정되지 않았습니다(해석 {readings}개). 사람이 정합니다.",
            'node.conflict_like_note': "주석 키 '{key}'는 출처 간 모순을 자체 형식으로 적은 것 같습니다. x-conflicts 항목으로 옮기세요.",
            'node.duplicate_title': '같거나 아직 구분되지 않은 영역의 Node {nodes}가 같은 표준 제목을 사용합니다.',
            'node.term_avoided': '설계 뼈대에서 피하도록 정한 표현 {terms}를 사용하고 있습니다.',
            'node.outside_skeleton': '이 Node는 설계 뼈대의 계획 항목에 배치되어 있지 않습니다.',
            'skeleton.unfilled': '설계 뼈대의 {slot} 항목에 활성 Node가 없습니다.',
            'skeleton.slot_overfilled': '설계 뼈대의 {slot} 항목은 Node 하나를 허용하지만 {count}개가 배치되어 있습니다.',
        },
        'codeNote': '연결은 구현을 증명하지 않습니다. 관찰은 파일 바이트와 설계 기준선만 비교합니다.',
        'testsUnreadable': '테스트 실행 기록을 읽을 수 없습니다.', 'noRun': '실행 기록 없음',
        'records': '기록 수', 'basis': '근거', 'outcome': '결과', 'command': '명령',
        'historyUnreadable': '변경 이력을 읽을 수 없습니다.', 'execution': '실행', 'changeTarget': '대상',
        'recentMore': '전체 {total}건 중 최근 {shown}건입니다.',
        'openCategories': {'questions': '질문', 'estimates': '추정 질문', 'scan': '조사 작업', 'drafts': '초안', 'migration': '코드 이관', 'unreviewed': '검토 기록이 없는 영향 후보', 'stale': '더 이상 유효하지 않은 영향 검토',
                           'code': '현재 관찰이 없는 등록 파일', 'lag': '코드에서 사라진 식별자를 아직 적고 있는 Node',
                           'docs': 'View 렌더링과 다른 생성 문서',
                           'implementation': '구현 확인이 끝나지 않은 최근 ChangeSet',
                           'coverage': '확정 연결이 없는 관리 대상 코드 파일과 Node',
                           'tests': '최근 테스트 실행이 통과하지 못한 Node',
                           'rules': '규칙 검사 hit (위반 후보)',
                           'unguarded': '검사도 테스트 코드도 없는 규칙 Node',
                           'conflicts': '출처끼리 어긋나 아직 결정되지 않은 내용',
                           'edges': '미확정(suggested) Edge', 'pending': '준비만 하고 적용하지 않은 변경',
                           'edits': 'Core 밖에서 고친 모델 파일',
                           'decisions': '아직 확인하지 않은 AI 결정'},
        'openCategory': '분류', 'openNext': '다음 명령',
        'openCategoryNotChecked': '확인 안 함 ({reason})',
        'openNotChecked': '남은 일을 계산하지 않았습니다: {reason}',
        'notificationsHeading': 'AI 알림',
        'notificationsSummary': ('읽지 않은 감사 기록 {total}건: 주의할 기록 {attention}건, 일반 기록 {routine}건. '
                                 '승인을 기다리는 작업이 아니며, 읽음 확인은 선택 사항입니다.'),
        'notificationsNotChecked': '감사 이력을 읽을 수 없어 AI 알림을 확인하지 못했습니다.',
        'notificationsIrreversible': '되돌릴 수 없는 작업입니다. 롤백할 수 없습니다.',
        'notificationsMore': '그 밖의 감사 기록 {n}건. 전체 이력과 근거: `inspan decisions`.',
        'notificationsDetailsMore': '그 밖의 중요 값이나 근거 {n}건은 전체 기록에서 봅니다.',
        'openWindow': ('구현 확인: 최신 ChangeSet부터 `{anchor}`(구현 층 Node를 바꾸었고 바뀐 파일 자체의 오류 말고는 오류가 '
                       '없는 가장 최근 것)까지 {checked}개, 바뀐 파일은 {source}에서 {files}개.'),
        'openWindowAll': ('구현 확인: 완료된 ChangeSet 전체 {checked}개(구현 층 Node를 바꾼 것마다 바뀐 파일 자체의 오류 말고도 '
                          '오류가 있음), 바뀐 파일은 {source}에서 {files}개.'),
        'openSources': {'unborn': '작업 폴더(커밋 없음)', 'filesystem': 'Git 없는 폴더(바뀐 파일을 알 수 없음)'},
        'openMore': '외 {n}개는 나열하지 않았습니다. 전체 목록은 `inspan open-items`로 봅니다.',
        'openNote': ('변경 뒤에 프로젝트가 아직 처리하지 않은 일로, `inspan open-items`와 같은 목록입니다. 각 행에 다음에 '
                     '실행할 명령이 있습니다. CI에서 `inspan open-items --fail-on any`는 남은 일이 있으면 실패하고, 확인하지 못한 '
                     '범주만 있으면 실패 대신 초안(draft)으로 보고합니다.'),
        'diagramNone': '해당 없음 (diagram: none)',
        'captionSummary': ('레이어 간 집계(선 굵기 = confirmed 관계 수). Node {n}개는 축약됨, '
                           'Node별 연결은 GUI 연결 탭에서 봅니다.'),
        'captionFull': '7-레이어 열 배치 · Node {nodes} · Edge {edges}.',
        'svgFull': '7-레이어 열 배치 다이어그램, Node {nodes}개, Edge {edges}개',
        'svgSummary': '레이어 간 집계 다이어그램, 레이어 {n}개',
        'legendEstimate': '추정 = 점선 테두리 + 사선',
        'legend': ('레이어 = 색, lifecycle = 테두리(draft 점선 · review 실선 · approved 굵은 실선 · deprecated 흐림), '
                   'Edge type = 선(depends_on 실선 · implements 강조색 · constrained_by 파선 · related_to 화살표 없음), '
                   'Edge status = suggested 점선 · rejected 흐림.'),
        'mermaidLegend': ('범례: `-->` depends_on, `==>` implements, `-.->` constrained_by, `---` related_to(화살표 없음); '
                          '`|suggested|`·`|rejected|` 라벨은 확정되지 않은 Edge입니다.'),
    },
}
LANGUAGES = tuple(TEXT)
