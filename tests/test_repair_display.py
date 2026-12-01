"""How reads point at a repair: the quality reason and the GUI's repair commands.

Decision 3: quality stays not_checked while a record is broken; its reason names the count and
`inspan repair --check`. The GUI shows copyable `inspan repair` commands derived from the same
`--check` report (model_repair.record_command, combined_commands) and runs none of them; a valid
model carries no repair keys at all and reading never writes the store.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import html
import io
import json
import os
import shlex
import shutil
import subprocess
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError

from test_repair_engine import BASELINE_PATH, DOM_PATH, RepairEngineCase
from inspan.cli import main as cli
from inspan.gui import api as gui_api
from inspan.report.design_overview import collect
from inspan.report.design_quality import inspect_quality
from inspan.gui.overview import OverviewCache, overview_payload
from inspan.core.model_repair import check_repairs, needs_repair, prepared_file, record_key
from inspan.core.validate import naming_repairs
from inspan.core.model_store import RecoveryRequiredError, decode_json, project_access, read_snapshot
from inspan.report.renderer import render_report
from inspan.report.text import TEXT as REPORT_TEXT
from inspan.core.resources import schema_directory



def run(store, *args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(['--project', str(store), *map(str, args)])
    return code, out.getvalue()


class DisplayCase(RepairEngineCase):
    def ctx(self):
        return gui_api.GuiContext(self.project)

    def command(self, *args):
        return self.ctx().cli(*args)

    def out(self, path=None):
        """`--out` of the suggested restore of `path`, or of `--all` (validate.repair_files): the file `inspan approve` reads."""
        records = check_repairs(self.project)['records']
        return ('--out', prepared_file([record_key(r) for r in records if (r['path'] == path if path else needs_repair(r))]))

    def line(self, *args):
        """The GUI's line of a restore or discard command: prepared, approved and applied in one (gui_api.repair_line)."""
        ctx = self.ctx()
        return gui_api.repair_line(ctx, ctx.cache.current(), list(args))

    def repair_gui(self):
        return gui_api.project_payload(self.ctx())['gui'].get('repair')

    def detail(self, path):
        return gui_api.broken_payload(self.ctx(), path)['gui']

    def all_bytes(self):
        return {p.relative_to(self.project).as_posix(): p.read_bytes()
                for p in self.project.rglob('*') if p.is_file()}


class QualityReasonTests(DisplayCase):
    schema = decode_json((schema_directory() / 'quality-report.schema.json').read_bytes())

    def test_a_broken_store_names_the_count_and_the_check_command(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.truncate(BASELINE_PATH)
        report = inspect_quality(self.project)
        Draft202012Validator(self.schema).validate(report)
        self.assertEqual((report['status'], report['brokenRecordCount']), ('not_checked', 2))
        self.assertEqual(report['reason'], 'structural validation failed with 2 unreadable model file(s); run inspan repair '
                                           '--check')
        code, out = run(self.project, 'quality')
        self.assertEqual((code, json.loads(out)['reason']), (1, report['reason']))
        with project_access(self.project, mode='read') as root:
            data = collect(root, read_snapshot(root))
        self.assertEqual((data['quality']['brokenRecordCount'], data['quality']['reason']), (2, report['reason']))
        for lang in ('en', 'ko'):
            content = render_report(self.project, 'design-status', 'html', {'lang': lang})['content']
            self.assertIn(html.escape(REPORT_TEXT[lang]['qualityNotCheckedBroken'].format(n=2)), content)
            self.assertIn('inspan repair --check', REPORT_TEXT[lang]['qualityNotCheckedBroken'])

    def test_a_healthy_report_has_neither_field_and_the_schema_rejects_them(self):
        report = inspect_quality(self.project)
        self.assertEqual(report['status'], 'reported')
        self.assertFalse({'reason', 'brokenRecordCount'} & report.keys())
        for extra in ({'reason': 'x'}, {'brokenRecordCount': 0}):
            with self.assertRaises(ValidationError):
                Draft202012Validator(self.schema).validate({**report, **extra})
        with project_access(self.project, mode='read') as root:
            self.assertFalse({'reason', 'brokenRecordCount'} & collect(root, read_snapshot(root))['quality'].keys())
        content = render_report(self.project, 'design-status', 'markdown', {'lang': 'en'})['content']
        self.assertNotIn('repair --check', content)

    def test_a_missing_record_without_a_broken_file_points_at_validate(self):
        self.rewrite('model/edges/' + self.edge + '.json', lambda d: d.update(to='n_gone_000'))  # no broken file
        report = inspect_quality(self.project)
        self.assertEqual((report['status'], report['brokenRecordCount']), ('not_checked', 0))
        self.assertIn('run inspan validate', report['reason'])

    def test_the_gui_quality_payload_carries_the_check_command(self):
        self.assertNotIn('repairCheck', gui_api.quality_payload(self.ctx())['gui'])
        self.truncate(DOM_PATH)
        payload = gui_api.quality_payload(self.ctx())
        self.assertEqual(payload['result']['brokenRecordCount'], 1)
        self.assertEqual(payload['gui']['repairCheck'], self.command('repair', '--check'))


class GuiRepairCommandTests(DisplayCase):
    def test_an_edited_journaled_node_shows_its_restore(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        repair = self.repair_gui()
        self.assertEqual(repair['byPath'][DOM_PATH],
                         {'name': 'repair', 'command': self.line('repair', DOM_PATH, *self.out(DOM_PATH))})
        self.assertEqual((repair['check'], repair['all'], repair['targets']),
                         (self.command('repair', '--check'), self.line('repair', '--all', *self.out()), 1))
        self.assertEqual(repair['states'], {DOM_PATH: 'edited'})
        # The same command --check prints, with --project added (--check names the file under this app's design/).
        [record] = check_repairs(self.project)['records']
        with naming_repairs(self.project):
            printed = self.out(DOM_PATH)[1]
        self.assertIn(f'inspan repair {DOM_PATH} --out {shlex.quote(printed)}', record['commands'])
        detail = self.detail(DOM_PATH)
        self.assertEqual(list(detail['cli']), ['repair', 'check', 'validate', 'history'])  # one record: no `all`
        self.assertEqual(detail['repair'], {'state': 'edited', 'reason': None, 'targets': 1})

    @unittest.skipUnless(shutil.which('sh') and os.name != 'nt', 'needs a POSIX shell')
    def test_a_restore_is_one_line_that_prepares_once_then_approves_and_applies_at_the_terminal(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        ctx = self.ctx()
        folder = ctx.work_dir / gui_api.REPAIR_FOLDER
        line = self.repair_gui()['byPath'][DOM_PATH]['command']
        self.assertEqual(line, self.repair_gui()['byPath'][DOM_PATH]['command'], 'the same broken state, the same line')
        mkdir, prepare, apply_ = line.split(' && ')
        guard, repair = prepare.split(' || ')
        self.assertEqual(shlex.split(mkdir), ['mkdir', '-p', str(folder)])
        parser = cli.parser()
        made = parser.parse_args(shlex.split(repair)[1:])
        applied = parser.parse_args(shlex.split(apply_)[1:])
        prepared = made.out
        self.assertEqual(shlex.split(guard), ['test', '-e', str(prepared)])
        self.assertEqual((prepared.parent, made.targets, made.subproject), (folder, [DOM_PATH], ctx.app))
        self.assertRegex(prepared.name, r'^repair-[0-9a-f]{12}\.prepared\.json$')
        self.assertEqual((applied.prepared, applied.approve, applied.approval, applied.subproject),
                         (prepared, True, folder / prepared.name.replace('.prepared.', '.approval.'), ctx.app))
        # A stand-in `inspan` shows what the shell runs: the first run prepares and applies, a rerun only applies
        # (apply --approve then reuses that request's approval), and a refused prepare runs no apply.
        bin_ = self.project.parent / 'bin'
        bin_.mkdir()
        fake = bin_ / 'inspan'
        fake.write_text('#!/bin/sh\necho "$1" >> "$INSPAN_RAN"\n[ "$1" = repair ] || exit 0\n'
                        '[ -z "$INSPAN_FAIL" ] || exit 2\n'
                        'while [ $# -gt 0 ]; do [ "$1" = --out ] && : > "$2"; shift; done\nexit 0\n', encoding='utf-8')
        fake.chmod(0o755)
        ran = self.project.parent / 'ran'
        environment = {**os.environ, 'PATH': f'{bin_}{os.pathsep}{os.environ["PATH"]}', 'INSPAN_RAN': str(ran)}
        run_line = lambda text, **extra: subprocess.run(['sh', '-c', text], env={**environment, **extra},  # noqa: E731
                                                        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        failed = run_line(line, INSPAN_FAIL='1')
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(ran.read_text(encoding='utf-8').split(), ['repair'], 'a refused prepare stops the line')
        ran.unlink()
        for expected in (['repair', 'apply'], ['apply']):
            done = run_line(line)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(ran.read_text(encoding='utf-8').split(), expected)
            ran.unlink()
        self.assertTrue(prepared.is_file())
        self.assertFalse(self.repair_gui()['byPath'][DOM_PATH]['command'].startswith('mkdir'), 'the folder is there now')

    def test_an_unrecorded_node_shows_the_draft_command(self):
        self.rewrite(BASELINE_PATH, lambda d: d.pop('title'))
        repair = self.repair_gui()
        self.assertEqual(repair['byPath'][BASELINE_PATH],
                         {'name': 'rewrite', 'command': self.command('repair', '--draft-out', 'repair.proposal.json',
                                                                     BASELINE_PATH)})
        self.assertEqual(repair['all'], self.command('repair', '--draft-out', 'repair.proposal.json', '--all'))
        self.assertEqual(list(self.detail(BASELINE_PATH)['cli'])[0], 'rewrite')

    def test_a_duplicate_id_copy_gets_its_discard_command(self):
        copy = 'model/nodes/n_dom_002_copy.json'
        shutil.copy(self.project / DOM_PATH, self.project / copy)
        repair = self.repair_gui()
        discard = self.line('repair', '--discard', copy, *self.out(copy))
        self.assertEqual(repair['byPath'][copy], {'name': 'discard', 'command': discard})
        self.assertEqual(repair['all'], discard)  # the kept file needs nothing, so this one command covers all
        self.assertEqual(repair['targets'], 1)
        self.assertEqual(list(self.detail(copy)['cli'])[0], 'discard')
        kept = self.detail(DOM_PATH)
        self.assertEqual(list(kept['cli']), ['check', 'validate', 'history'])
        self.assertIn('the duplicate id comes from', kept['repair']['reason'])

    def test_two_broken_records_get_the_combined_command(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.truncate(BASELINE_PATH)
        repair = self.repair_gui()
        draft_all = self.command('repair', '--draft-out', 'repair.proposal.json', '--all')
        self.assertEqual((repair['all'], repair['targets']), (draft_all, 2))  # not every record has route 1
        detail = self.detail(DOM_PATH)
        self.assertEqual(list(detail['cli']), ['repair', 'all', 'check', 'validate', 'history'])
        self.assertEqual(detail['cli']['all'], draft_all)
        overview = overview_payload(self.ctx(), OverviewCache())['gui']
        self.assertEqual((overview['cli']['repairCheck'], overview['cli']['repairAll']),
                         (self.command('repair', '--check'), draft_all))
        self.assertEqual(set(overview['repair']['byPath']), {DOM_PATH, BASELINE_PATH})

    def test_a_healthy_store_has_no_repair_keys(self):
        ctx = self.ctx()
        self.assertNotIn('repair', gui_api.project_payload(ctx)['gui'])
        overview = overview_payload(ctx, OverviewCache())['gui']
        self.assertNotIn('repair', overview)
        self.assertFalse({'repairCheck', 'repairAll'} & overview['cli'].keys())
        self.assertIsNone(ctx.cache.repairs)

    def test_an_unreadable_index_leaves_only_the_check_command(self):
        self.truncate(DOM_PATH)
        with patch('inspan.gui.api.transaction_index', side_effect=RecoveryRequiredError('busy journal')):
            repair = self.repair_gui()
        self.assertEqual(repair, {'check': self.command('repair', '--check'), 'all': None, 'targets': None,
                                  'byPath': {}, 'states': {}})

    def test_reading_writes_nothing_and_the_cache_reads_the_report_once(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        run(self.project, 'repair', '--check')  # settle the derived index first
        before = self.all_bytes()
        ctx = self.ctx()
        with patch('inspan.gui.api.repair_records', wraps=gui_api.repair_records) as reads:
            gui_api.project_payload(ctx)
            overview_payload(ctx, OverviewCache())
            gui_api.broken_payload(ctx, DOM_PATH)
            gui_api.quality_payload(ctx)
        self.assertEqual(reads.call_count, 1)
        self.assertEqual(self.all_bytes(), before)
