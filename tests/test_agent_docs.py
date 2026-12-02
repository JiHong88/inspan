"""Agent instructions and user docs must only name CLI commands that the installed parser actually has.

Across every shipped Markdown file (READMEs, CONTRIBUTING.md, docs/, adapters/, agents/) and the repository's
AGENTS.md, CLAUDE.md, repository skills and bilingual guides, every `inspan …` command, inline or fenced, names real subcommands and only options
its parser (or the program) accepts, and every relative link resolves to an existing file. The default load (common
brief + role brief) stays within its byte budget, section anchors are well formed and unique, and
every `--section` command names a real id.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import argparse
from pathlib import Path
import re
import unittest
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
from inspan.cli import main as cli
from inspan.ai.agent_adapter import ROLES, SECTION_ANCHOR, instruction_sections

AGENTS = ROOT / 'agents'
# What a host AI loads every turn: `inspan agent show <role> --brief` (common brief + role brief).
DEFAULT_LOAD_BUDGET = 10 * 1024
# Documents outside agents/ and adapters/ that quote `inspan agent show <role> --section <id>`.
SECTION_QUOTING_DOCS = (ROOT / 'README.md', ROOT / 'README.ko.md', *sorted((ROOT / 'docs').glob('*.md')))
FENCE = re.compile(r'```[a-zA-Z]*\n(.*?)```', re.S)
# Every Markdown file a user, a host AI or an AI working on this repository reads: links must resolve and every
# `inspan …` command must parse. CLAUDE.md and .claude/skills/ are the repository's own entry point and skills.
CHECKED_DOCS = (*sorted(ROOT.glob('README*.md')), ROOT / 'CONTRIBUTING.md', ROOT / 'CLAUDE.md', ROOT / 'AGENTS.md',
                *sorted((ROOT / 'docs').glob('*.md')), *sorted((ROOT / 'adapters').glob('*.md')),
                *sorted(AGENTS.glob('*.md')), *sorted((ROOT / '.claude' / 'skills').glob('*/SKILL.md')),
                *sorted((ROOT / '.agents' / 'skills').glob('*/SKILL.md')), *sorted((ROOT / 'guide').rglob('*.md')))
# Any fenced block (``` or ~~~, with or without an info string), and CommonMark code spans of any backtick length.
ANY_FENCE = re.compile(r'^(`{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$', re.S | re.M)
CODE_SPAN = re.compile(r'(?<!`)(`+)(?!`)((?:(?!\n\s*\n).)+?)(?<!`)\1(?!`)', re.S)
LINK = re.compile(r'!?\[[^\]\n]*\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)')
# Commands the docs name only to say they do not exist ("there is no `inspan plan` command").
ABSENT_COMMANDS = {'inspan plan'}
# What a span holds after the command: a shell chain, a pipe or a comment.
COMMAND_END = re.compile(r'\s*(?:&&|\|\||;)|\s\|\s|\s#')
PLACEHOLDER = re.compile(r'^(?:<.*|\[.*|\{.*|.*…|.*\.\.\.)$')


def subcommand_choices(parser):
    """{subcommand: nested choices or None} from one argparse parser."""
    choices = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                nested = subcommand_choices(sub)
                choices[name] = nested or None
    return choices


def fenced_cli_lines(path):
    text = path.read_text(encoding='utf-8')
    for block in FENCE.findall(text):
        for line in block.splitlines():
            line = line.strip()
            if line.startswith('inspan '):
                yield line


def documented_commands(path):
    """Every `inspan …` command of one Markdown file: fenced lines, then inline code spans (whitespace folded)."""
    text = path.read_text(encoding='utf-8')
    yield from fenced_cli_lines(path)
    for _, span in CODE_SPAN.findall(ANY_FENCE.sub('', text)):
        span = ' '.join(span.split())
        if span.startswith('inspan '):
            yield span


def subparsers(parser):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    return {}


def options(parser):
    return {option: action for action in parser._actions for option in action.option_strings}


def command_problems(command, root=None):
    """What does not parse in one documented command: unknown subcommands and unknown options.

    The command is cut at `&&`, `;`, ` | ` and a comment. `a/b` or `a|b` names alternative subcommands. A placeholder
    (`<id>`, `…`, `...`) where a subcommand belongs stops the walk, and the options after it are not judged. Each
    option must belong to the deepest parser reached or to the program; an option's value is skipped.
    `--` ends option checking: finish/fix record the external test command after that separator.
    """
    root = root or cli.parser()
    program = options(root)
    words = COMMAND_END.split(command, 1)[0].split()[1:]
    parsers, problems, descending, known = [root], [], True, True
    i = 0
    while i < len(words):
        word = words[i].strip('[]')
        i += 1
        if word == '--':
            break
        if word.startswith('-') and len(word) > 1 and not word.startswith('-' * 3):
            flag = word.split('=', 1)[0]
            accepted = dict(program)
            for parser in parsers:
                accepted.update(options(parser))
            if known and flag not in accepted:
                problems.append(f'unknown option {flag}')
            action = accepted.get(flag)
            if action is not None and action.nargs != 0 and '=' not in word and i < len(words) \
                    and not words[i].startswith('-'):
                i += 1  # the option's value
            continue
        if not descending:
            continue
        choices = [subparsers(parser) for parser in parsers]
        if not any(choices):
            descending = False
            continue
        if PLACEHOLDER.match(word):
            descending, known = False, False
            continue
        reached = []
        for name in re.split(r'[/|]', word):
            found = [c[name] for c in choices if name in c]
            if not found:
                problems.append(f'unknown subcommand {name}')
            reached += found
        if reached:
            parsers = reached
        else:
            descending, known = False, False
    return problems


def missing_values(command, root=None):
    """The options of one documented command that take a value but are written without one (the last word, or
    followed by another option): a host AI copies `--project` bare and gets an argparse error."""
    root = root or cli.parser()
    program = options(root)
    words = [word.strip('[]') for word in COMMAND_END.split(command, 1)[0].split()[1:]]
    parsers, missing = [root], []
    for i, word in enumerate(words):
        if not word.startswith('-'):
            found = [choices[word] for choices in map(subparsers, parsers) if word in choices]
            parsers = found or parsers
            continue
        accepted = dict(program)
        for parser in parsers:
            accepted.update(options(parser))
        action = accepted.get(word.split('=', 1)[0])
        if action is None or action.nargs in (0, '?', '*') or '=' in word:
            continue
        if i + 1 == len(words) or words[i + 1].startswith('-'):
            missing.append(word)
    return missing


def markdown_links(path):
    """Relative link targets of one Markdown file, outside fenced blocks and code spans."""
    text = CODE_SPAN.sub('code', ANY_FENCE.sub('', path.read_text(encoding='utf-8')))
    for target in LINK.findall(text):
        if not re.match(r'[a-zA-Z][a-zA-Z0-9+.-]*:', target) and not target.startswith('#'):
            yield target


class DocumentCommandTests(unittest.TestCase):
    """Inline and fenced `inspan …` commands in every shipped Markdown file name real subcommands and options."""

    def test_every_documented_command_names_real_subcommands_and_options(self):
        root = cli.parser()
        counted = {}
        for path in CHECKED_DOCS:
            for command in documented_commands(path):
                if command in ABSENT_COMMANDS:
                    continue
                with self.subTest(file=str(path.relative_to(ROOT)), command=command):
                    self.assertEqual(command_problems(command, root), [])
                counted[path] = counted.get(path, 0) + 1
        self.assertGreater(sum(counted.values()), 800, 'command extraction found too few commands')
        # The every-turn load has no fences: its inline commands are what a host AI types.
        for path in (*AGENTS.glob('*.brief.md'), ROOT / 'adapters' / 'common.md', ROOT / 'docs' / 'lite-workflow.md'):
            with self.subTest(covered=path.name):
                self.assertIn(path, CHECKED_DOCS)
                self.assertGreater(counted.get(path, 0), 3, f'{path.name}: no inline commands found')

    def test_guard_is_listed_in_help(self):
        """`inspan guard` (the merge guard hooks and the CI workflow with the merge gate) is a listed command: init and
        the docs name it, so `inspan --help` lists it with its one-line help and docs/cli.md does not call it hidden."""
        self.assertNotIn('guard', cli.HIDDEN_COMMANDS)
        listed = [action.dest for action in cli.parser()._subparsers._group_actions[0]._choices_actions]
        self.assertIn('guard', listed)
        hidden_line = next(line for line in (ROOT / 'docs' / 'cli.md').read_text(encoding='utf-8').splitlines()
                           if 'main.HIDDEN_COMMANDS' in line or '`--help` 목록에서 빼고' in line)
        self.assertNotIn('`guard`', hidden_line)

    def test_agent_commands_give_every_option_its_value(self):
        # Loop-12 round 3: the modeling brief wrote `inspan validate-proposal … --project` and sessions copied it
        # bare, an argparse error each time (5 a run). What a host AI reads names every option's value.
        root = cli.parser()
        self.assertEqual(missing_values('inspan validate-proposal x.json --project', root), ['--project'])
        self.assertEqual(missing_values('inspan validate-proposal x.json --project . --inventory i.json', root), [])
        self.assertEqual(missing_values('inspan types --content', root), [])  # an optional value
        for path in (*sorted(AGENTS.glob('*.md')), *sorted((ROOT / 'adapters').glob('*.md'))):
            for command in documented_commands(path):
                with self.subTest(file=path.name, command=command):
                    self.assertEqual(missing_values(command, root), [])

    def test_commands_named_as_absent_really_are_absent(self):
        commands = subcommand_choices(cli.parser())
        for command in ABSENT_COMMANDS:
            self.assertNotIn(command.split()[1], commands, f'{command} exists now: drop it from ABSENT_COMMANDS')

    def test_command_problems_detects_drift_and_tolerates_notation(self):
        root = cli.parser()
        self.assertEqual(command_problems('inspan list --lifecycle approved', root), [])
        self.assertEqual(command_problems('inspan --project /path/to/app repair --check', root), [])
        self.assertEqual(command_problems('inspan --version', root), [])
        self.assertEqual(command_problems('inspan agent show <role> --section <id>', root), [])
        self.assertEqual(command_problems('inspan adapter upgrade|remove', root), [])
        self.assertEqual(command_problems('inspan trace/diff <ChangeSet ID>', root), [])
        self.assertEqual(command_problems('inspan … --out', root), [])
        self.assertEqual(command_problems('inspan validate && inspan nonsense --bogus', root), [])
        self.assertEqual(command_problems('inspan validate # --bogus is a comment', root), [])
        self.assertEqual(command_problems('inspan list --wait=5 --project app', root), [])
        self.assertEqual(command_problems('inspan list --lifecycl approved', root), ['unknown option --lifecycl'])
        self.assertEqual(command_problems('inspan validate --check', root), ['unknown option --check'])
        self.assertEqual(command_problems('inspan agent shw common', root), ['unknown subcommand shw'])
        self.assertEqual(command_problems('inspan trace/difff X', root), ['unknown subcommand difff'])
        # An option of another subcommand does not pass: only the deepest parser's and the program's count.
        self.assertEqual(command_problems('inspan git status --commit abc', root), ['unknown option --commit'])

    def test_inline_commands_are_extracted_and_fences_are_skipped(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'x.md'
            path.write_text('Run `inspan list\n--summary` then ``inspan get `KEY` ``.\n\n```sh\ninspan validate\n```\n'
                            '~~~\n`inspan nope`\n~~~\n', encoding='utf-8')
            self.assertEqual(list(documented_commands(path)),
                             ['inspan validate', 'inspan list --summary', 'inspan get `KEY`'])

    def test_external_test_command_options_are_not_inspan_options(self):
        root = cli.parser()
        words = ['finish', 'chg_example', '--ran', '0', '--output', 'design/test.out',
                 '--', 'python', '-m', 'unittest', 'discover', '-s', 'tests']
        root.parse_args(words)  # This example is accepted by the actual installed CLI parser.
        self.assertEqual(command_problems('inspan ' + ' '.join(words), root), [])
        self.assertEqual(command_problems('inspan finish chg_example --rn 0 -- python -m unittest', root),
                         ['unknown option --rn'])


class DocumentLinkTests(unittest.TestCase):
    def test_both_guide_languages_cover_the_same_pages(self):
        guide = ROOT / 'guide'
        pages = {lang: {p.relative_to(guide / lang) for p in (guide / lang).rglob('*.md')}
                 for lang in ('en', 'ko')}
        self.assertIn(Path('README.md'), pages['en'])
        self.assertEqual(pages['en'], pages['ko'], 'add the counterpart guide when adding a page')
        for lang, names in pages.items():
            for name in names:
                self.assertIn(guide / lang / name, CHECKED_DOCS)

    def test_guide_github_source_links_resolve_in_the_checkout(self):
        # Pages cannot resolve a relative link outside docs_dir. Those source links use GitHub URLs,
        # but must still point to a real file in this checkout rather than escape the local link check.
        prefix = 'https://github.com/hypeup-labs/inspan/blob/main/'
        checked = 0
        for path in (ROOT / 'guide').rglob('*.md'):
            text = CODE_SPAN.sub('code', ANY_FENCE.sub('', path.read_text(encoding='utf-8')))
            for target in LINK.findall(text):
                if target.startswith(prefix):
                    relative = unquote(target[len(prefix):].split('#', 1)[0])
                    with self.subTest(file=str(path.relative_to(ROOT)), target=target):
                        self.assertTrue((ROOT / relative).is_file(), f'missing source: {relative}')
                    checked += 1
        self.assertGreater(checked, 0, 'no guide source links were checked')

    def test_every_relative_link_in_the_docs_resolves_to_an_existing_file(self):
        checked = 0
        for path in CHECKED_DOCS:
            for target in markdown_links(path):
                with self.subTest(file=str(path.relative_to(ROOT)), target=target):
                    self.assertTrue((path.parent / target.split('#', 1)[0]).exists(),
                                    f'{path.relative_to(ROOT)} links to missing {target}')
                checked += 1
        self.assertGreater(checked, 500, 'link extraction found too few links')

    def test_link_extraction_skips_code_external_links_and_anchors(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'x.md'
            path.write_text('[a](a.md#top) ![i](img/i.png "t") [w](https://x.test) [s](#here) `[c](c.md)`\n'
                            '```\n[f](f.md)\n```\n[가](`code`,\n`more`) [b](<b.md>)\n', encoding='utf-8')
            self.assertEqual(list(markdown_links(path)), ['a.md#top', 'img/i.png', 'b.md'])


def flat(path):
    return ' '.join(path.read_text(encoding='utf-8').split())


def default_load(role):
    """The exact text `inspan agent show <role> --brief` prints."""
    args = cli.parser().parse_args(['agent', 'show', role, '--brief'])
    text, status = cli.run(args)
    assert status == 0
    return text


class AgentBriefTests(unittest.TestCase):
    def test_default_load_of_every_role_stays_within_the_budget(self):
        # The brief-first goal: a host loads at most ~10 KB per role by default, common rules included.
        common = (AGENTS / 'common.brief.md').read_text(encoding='utf-8')
        for role in ROLES:
            with self.subTest(role=role):
                text = default_load(role)
                self.assertLessEqual(len(text.encode('utf-8')), DEFAULT_LOAD_BUDGET)
                self.assertTrue(text.startswith(common.rstrip('\n')), 'the common brief comes first')
                if role != 'common':
                    self.assertIn((AGENTS / f'{role}.brief.md').read_text(encoding='utf-8').rstrip('\n'), text)
                self.assertIn(f'`inspan agent show {role} --toc`', text)
                self.assertIn(f'`inspan agent show {role}`', text)

    def test_a_session_starts_from_the_start_bundle(self):
        # Loop-12: a run repeated config (12), types (9-12), rules (25-27) and content-schemas (10-14) calls. One
        # `inspan context` (the session-start bundle, about 3 KB) answers them; the briefs say to start there and not
        # to re-run what it answered. The full `inspan config` (about 5 KB) is never the start.
        common = (AGENTS / 'common.brief.md').read_text(encoding='utf-8')
        self.assertIn('Start each ticket with one `inspan context --task "<ticket in a line>"`', common)
        self.assertIn('re-run `config`, `types`, `rules`, `content-schemas` or `open-items`', flat(AGENTS / 'common.brief.md'))
        for role in ('modeling', 'interview', 'scanner'):
            with self.subTest(role=role):
                brief = (AGENTS / f'{role}.brief.md').read_text(encoding='utf-8')
                self.assertIn('`inspan context`', brief)
                self.assertNotRegex(brief, r'`inspan config( --project …)?`')
        self.assertIn('`inspan context --task "<ticket in a line>" --path', (AGENTS / 'implementation.brief.md').read_text(encoding='utf-8'))
        # Loop-14: builders read repo docs 277 times against 41 Inspan reads and a planner's decision stayed in a
        # doc. Every delivery path ranks the model over repo docs and has the deciding session write the change.
        for path in (AGENTS / 'common.brief.md', ROOT / 'adapters' / 'common.md'):
            with self.subTest(harness=path.name):
                text = flat(path)
                self.assertIn('is stale or an open conflict', text)
                self.assertIn('a doc or note alone leaves the model stale', text)
        self.assertIn('Writing or fixing tests', flat(ROOT / 'adapters' / 'common.md'))
        self.assertIn('A plan or decision with no Proposal yet', flat(AGENTS / 'change-planning.brief.md'))
        # Round 3: sessions still dumped `list --details` and `edges --details` (up to 900 lines) after the bundle,
        # which held only counts. The bundle now indexes the Nodes and suggested Edges; the briefs say to read one
        # Node by key and never to dump the whole model.
        # Round 4: get calls rose to 38-56 per run, a quarter of them `inspan get A; inspan get B` that one
        # several-key get answers; the brief says to read them in one call.
        self.assertIn('Read Nodes by key, all in one `get KEY…` or `context KEY`; never whole-model '
                      '`list`/`edges --details`', flat(AGENTS / 'common.brief.md'))
        # Round 4: two sessions ran a bare `inspan recover` from step 1; it now names the error it answers.
        self.assertIn('`RECOVERY_REQUIRED`: `inspan recover` first', flat(AGENTS / 'implementation.brief.md'))
        for path in AGENTS.glob('*.brief.md'):
            with self.subTest(brief=path.name):
                self.assertNotRegex(flat(path), r'`inspan (list|edges) --details`')
        [loop] = [item['content'] for item in instruction_sections('common') if item['id'] == 'ai-loop']
        self.assertIn('Start from `inspan context`', loop)
        self.assertIn('`inspan finish` twice', loop)

    def test_no_common_prints_only_the_role_brief(self):
        # A host switching roles in one session already read the common brief; the next role loads only its part.
        common = (AGENTS / 'common.brief.md').read_text(encoding='utf-8').rstrip('\n')
        for role in ROLES:
            if role == 'common':
                continue
            with self.subTest(role=role):
                args = cli.parser().parse_args(['agent', 'show', role, '--brief', '--no-common'])
                text, status = cli.run(args)
                self.assertEqual(status, 0)
                self.assertNotIn(common, text)
                self.assertTrue(text.startswith((AGENTS / f'{role}.brief.md').read_text(encoding='utf-8').rstrip('\n')))
                self.assertIn(f'`inspan agent show {role} --toc`', text)
                self.assertEqual(text, default_load(role).replace(common + '\n\n', '', 1))
        for argv in (['agent', 'show', 'modeling', '--no-common'], ['agent', 'show', 'common', '--brief', '--no-common'],
                     ['agent', 'show', 'modeling', '--toc', '--no-common']):
            with self.subTest(argv=argv), self.assertRaises(ValueError):
                cli.run(cli.parser().parse_args(argv))

    def test_a_question_that_cannot_be_asked_now_still_ends_the_reply(self):
        # An unattended Codex run once reported "no request" for an under-specified one: every delivery path says
        # the request stands and the reply ends with the questions.
        for path in (AGENTS / 'common.md', AGENTS / 'common.brief.md', ROOT / 'adapters' / 'common.md'):
            with self.subTest(path=path.name):
                text = flat(path)
                self.assertIn('An under-specified request is still the request', text)
                self.assertIn('end your reply with the concrete questions and the assumptions you would make', text)
                self.assertIn('never a report that there is no request', text)
        self.assertNotIn('when useful', flat(ROOT / 'adapters' / 'common.md'), 'asking is not optional')

    def test_an_important_value_changes_only_on_the_persons_yes(self):
        # Loop-12 t10: a rule that let "a request to change the decision itself" or an AI decision change an
        # x-important value reversed the person's kept decision. Every delivery path keeps one rule.
        for path in (AGENTS / 'common.md', AGENTS / 'common.brief.md', ROOT / 'adapters' / 'common.md'):
            with self.subTest(path=path.name):
                text = flat(path)
                self.assertIn("changes only on the person's yes", text)
                self.assertIn('is not that yes', text)
        for path in (*AGENTS.glob('*.md'), *(ROOT / 'adapters').glob('*.md')):
            with self.subTest(path=path.name):
                text = flat(path)
                self.assertNotIn('config important', text)
                self.assertNotIn('approval.important', text)



def role_sections(role):
    return [s for name in (['common'] if role == 'common' else ['common', role]) for s in instruction_sections(name)]


class SectionTests(unittest.TestCase):
    """Section ids are explicit `<!-- section: id -->` anchors: stable, unique, and they cover every file."""

    def full_files(self):
        return sorted(p for p in AGENTS.glob('*.md') if not p.name.endswith('.brief.md') and p.name != 'README.md')

    def test_anchors_cover_each_file_and_ids_are_unique(self):
        seen = {}
        for path in self.full_files():
            text = path.read_text(encoding='utf-8')
            with self.subTest(file=path.name):
                anchors = list(SECTION_ANCHOR.finditer(text))
                self.assertGreater(len(anchors), 3)
                # Only the file title comes before the first section; every byte after it is in a section.
                self.assertRegex(text[:anchors[0].start()], r'\A# [^\n]+\n\n\Z')
                sections = instruction_sections(path.stem)
                rebuilt = text[:anchors[0].start()] + ''.join(
                    text[a.start():(anchors[i + 1].start() if i + 1 < len(anchors) else len(text))]
                    for i, a in enumerate(anchors))
                self.assertEqual(rebuilt, text)
                for section in sections:
                    lines = section['content'].split('\n')
                    self.assertRegex(lines[1], r'^#{2,4} \S', f"{section['id']}: the anchor precedes a heading")
                    self.assertNotIn(section['id'], seen, f"{section['id']} also in {seen.get(section['id'])}")
                    seen[section['id']] = path.name
                    self.assertEqual(section['bytes'], len(section['content'].encode('utf-8')))
                # No malformed anchor slips past the parser.
                self.assertEqual(text.count('<!-- section:'), len(anchors))

    def test_every_section_command_in_instructions_and_docs_names_existing_ids(self):
        checked = 0
        quoting = sorted(AGENTS.glob('*.md')) + sorted((ROOT / 'adapters').glob('*.md')) + list(SECTION_QUOTING_DOCS)
        self.assertIn(ROOT / 'docs' / 'cli.md', quoting)
        for path in quoting:
            for role, ids in re.findall(r'inspan agent show ([a-z-]+) --section ([a-z0-9,-]+)', path.read_text(encoding='utf-8')):
                with self.subTest(file=path.name, role=role, ids=ids):
                    self.assertIn(role, ROLES)
                    self.assertLessEqual(set(ids.split(',')), {s['id'] for s in role_sections(role)})
                checked += 1
        self.assertGreater(checked, 5)
        # The docs quote ids as well (docs/cli.md, docs/ai-adapters.md, docs/bulk-input.md).
        self.assertTrue(any(re.search(r'inspan agent show [a-z-]+ --section [a-z]', path.read_text(encoding='utf-8'))
                            for path in SECTION_QUOTING_DOCS))

if __name__ == '__main__':
    unittest.main()
