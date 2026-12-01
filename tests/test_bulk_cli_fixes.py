"""bulk CLI output order and stdout contracts, and the GUI bulk card's view logic."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


from inspan.cli import main as cli
from inspan.gui import api as gui_api
from inspan.gui import overview as gui_overview
from inspan.gui import server as gui_server
from inspan.gui import source as gui_source
from inspan.core.bulk_input import build_index, classify_by_rules, scan_folder
from inspan.intake import ledger as ledger_module
from inspan.gui.overview import bulk_payload
from inspan.intake.ledger import find_ledger, ledger_init, make_batch
from inspan.core.model_store import StoreError, encode_json
from inspan.core.project import init_project

STATIC = Path(__file__).resolve().parents[1] / 'src' / 'inspan' / 'gui' / 'static'


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main([*map(str, args)])
    return code, out.getvalue(), err.getvalue()


class BulkOutputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.app = self.root / 'app'
        self.app.mkdir()
        init_project(self.app)
        self.folder = self.root / 'docs'
        (self.folder / 'arc').mkdir(parents=True)
        self.doc = self.folder / 'arc' / 'a.md'
        self.doc.write_text('# 비전\n\n## 하나\n본문 하나.\n\n## 둘\n본문 둘.\n', encoding='utf-8')
        self.index = self.cut()
        self.leaves = [s for s in self.index['sections'] if s['leaf']]
        self.ledger = ledger_init(self.index, self.app)
        self.p = {name: self.root / f'{name}.json' for name in ('index', 'l1', 'l2', 'brief', 'index2')}
        self.save('index', self.index)
        self.save('l1', self.ledger)

    def cut(self):
        return build_index(classify_by_rules(scan_folder(self.folder), ['**=design'], actor='u'))

    def save(self, name, value):
        self.p[name].write_bytes(encode_json(value))

    def batch(self, *extra):
        return run('bulk', 'batch', self.p['l1'], '--index', self.p['index'], '--section', self.leaves[0]['id'],
                   '--brief-out', self.p['brief'], *extra)

    def test_batch_refuses_before_writing_when_out_exists(self):
        self.p['l2'].write_text('x', encoding='utf-8')
        code, out, err = self.batch('--out', self.p['l2'])
        self.assertEqual(code, 2)
        self.assertIn('OUTPUT_WRITE_FAILED', err)
        self.assertEqual(json.loads(out)['revision'], 2)  # the computed ledger stays reportable
        self.assertFalse(self.p['brief'].exists(), 'no orphan brief for an unsaved ledger revision')
        self.p['l2'].unlink()
        code, out, _ = self.batch('--out', self.p['l2'])
        self.assertEqual(code, 0)
        ledger = json.loads(self.p['l2'].read_text(encoding='utf-8'))
        summary = json.loads(out)  # stdout is a summary; the ledger is in the file only
        self.assertEqual((summary['revision'], summary['contentOmitted'], summary['batch']['batchId']),
                         (ledger['revision'], True, ledger['batches'][-1]['batchId']))
        self.assertEqual(json.loads(self.p['brief'].read_text(encoding='utf-8'))['kind'], 'batch_brief')

    def test_batch_refuses_before_writing_when_brief_exists_or_paths_match(self):
        self.p['brief'].write_text('x', encoding='utf-8')
        self.assertEqual(self.batch('--out', self.p['l2'])[0], 2)
        self.assertFalse(self.p['l2'].exists())
        self.p['brief'].unlink()
        code, _, err = run('bulk', 'batch', self.p['l1'], '--index', self.p['index'], '--section', self.leaves[0]['id'],
                           '--brief-out', self.p['l2'], '--out', self.p['l2'])
        self.assertEqual(code, 2)
        self.assertIn('same file', err)
        self.assertFalse(self.p['l2'].exists())

    def test_batch_refuses_a_missing_output_folder_before_writing(self):
        code, _, err = run('bulk', 'batch', self.p['l1'], '--index', self.p['index'], '--section', self.leaves[0]['id'],
                           '--brief-out', self.root / 'missing' / 'brief.json', '--out', self.p['l2'])
        self.assertEqual(code, 2)
        self.assertIn('output folder does not exist', err)
        self.assertFalse(self.p['l2'].exists())

    def test_batch_reads_a_moved_project_through_project_option(self):
        moved = self.root / 'moved'
        shutil.move(self.app, moved)
        self.assertEqual(self.batch('--out', self.p['l2'])[0], 2)
        code, _, _ = self.batch('--project', moved, '--out', self.p['l2'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(self.p['l2'].read_text(encoding='utf-8'))['revision'], 2)

    def test_rebase_without_out_prints_the_new_ledger(self):
        ledger, _ = make_batch(self.ledger, self.index, section_ids=[self.leaves[1]['id']], batch_id='b_two')
        self.save('l2', ledger)
        self.doc.write_text('# 비전\n\n## 하나\n본문 하나, 고침.\n', encoding='utf-8')
        self.save('index2', self.cut())
        code, out, err = run('bulk', 'rebase', self.p['l2'], '--index', self.p['index'], '--new-index', self.p['index2'])
        self.assertEqual(code, 0)
        rebased = json.loads(out)
        self.assertEqual((rebased['kind'], rebased['revision']), ('ledger', 3))
        self.assertEqual(rebased['batches'], ledger['batches'])
        warning = json.loads(err)['warning']
        self.assertEqual((warning['code'], warning['droppedSectionIds']), ('SECTIONS_DROPPED', [self.leaves[1]['id']]))
        # The printed ledger is a usable ledger: status reads it against the new index.
        self.p['l1'].unlink()
        self.p['l1'].write_text(out, encoding='utf-8')
        self.assertEqual(run('bulk', 'status', self.p['l1'], '--index', self.p['index2'])[0], 0)
        code, out, err = run('bulk', 'rebase', self.p['l2'], '--index', self.p['index'], '--new-index', self.p['index2'],
                             '--out', self.root / 'l3.json')
        # l1 now holds the revision printed above, made from l2: rebasing l2 again forks the chain, and says so.
        self.assertEqual(code, 0)
        self.assertEqual([json.loads(line)['warning']['code'] for line in err.splitlines()], ['LEDGER_NOT_NEWEST'])
        self.assertEqual(json.loads(out)['droppedSectionIds'], [self.leaves[1]['id']])
        self.assertEqual(json.loads((self.root / 'l3.json').read_text(encoding='utf-8'))['revision'], 3)

    def test_gui_finds_the_newest_ledger_of_its_project_and_never_guesses(self):
        """`inspan gui` without --ledger: the last ledger of the one chain of this project, beside its index."""
        found = lambda cwd=self.root: find_ledger(self.app, cwd)  # noqa: E731
        self.assertEqual(found(), {'status': 'found', 'ledger': str(self.p['l1']), 'index': str(self.p['index']), 'revision': 1})
        self.assertEqual(found(self.app), {'status': 'none'}, 'only <app>/design/, <app>/ and the given folder are read')
        two, _ = make_batch(self.ledger, self.index, section_ids=[self.leaves[0]['id']], batch_id='b_one')
        self.save('l2', two)
        (self.app / 'design').mkdir(exist_ok=True)
        (self.app / 'design' / 'copy.json').write_bytes(encode_json(two))  # a copy counts once, at its first place
        (self.root / 'other').mkdir()
        init_project(self.root / 'other')
        (self.root / 'foreign.json').write_bytes(encode_json(ledger_init(self.index, self.root / 'other')))
        self.assertEqual(found()['ledger'], str(self.app / 'design' / 'copy.json'))
        self.assertEqual(found()['revision'], 2, 'the ledger no other ledger was made from')
        fork, _ = make_batch(self.ledger, self.index, section_ids=[self.leaves[1]['id']], batch_id='b_two')
        (self.root / 'fork.json').write_bytes(encode_json(fork))
        ambiguous = found()
        self.assertEqual((ambiguous['status'], len(ambiguous['ledgers'])), ('ambiguous', 2))
        code, _, err = run_gui(self.app, self.root)
        self.assertEqual(code, 0)
        self.assertIsNone(SERVED[-1]['bulk'])
        self.assertIn('ledger: not chosen: this project has 2 newest ledgers', err)
        (self.root / 'fork.json').unlink()
        self.p['index'].rename(self.root / 'kept.index')
        self.assertEqual(found()['status'], 'no_index')
        self.p['index'].write_bytes((self.root / 'kept.index').read_bytes())
        code, _, err = run_gui(self.app, self.root)
        self.assertEqual(SERVED[-1]['bulk'], (self.app / 'design' / 'copy.json', self.p['index'], None))
        self.assertTrue(SERVED[-1]['bulk_auto'])
        self.assertIn(f"ledger: {self.app / 'design' / 'copy.json'} (auto, revision 2)", err)
        self.assertIn(f"index: {self.p['index']} (auto)", err)
        run_gui(self.app, self.root, '--no-ledger')
        self.assertEqual((SERVED[-1]['bulk'], SERVED[-1]['bulk_auto']), (None, False))
        code, _, err = run_gui(self.app, self.root, '--no-ledger', '--ledger', self.p['l2'], '--index', self.p['index'])
        self.assertNotEqual(code, 0)
        # A server started without one says to start it again; the line names the files only when it would not find them.
        ctx = gui_api.GuiContext(self.app / '.inspan')
        self.assertIn("--ledger '<ledger>' --index '<index>'", gui_source.unavailable(ctx, None)['cli'])
        (self.app / 'design' / 'index.json').write_bytes(self.p['index'].read_bytes())
        ctx = gui_api.GuiContext(self.app / '.inspan')
        self.assertEqual(gui_source.unavailable(ctx, None)['cli'], ctx.cli('gui', *ctx.gui_options()))
        ctx.ledger_left_out = True  # found but unreadable at start (gui_server.make_server): naming no files would loop
        self.assertIn("--ledger '<ledger>' --index '<index>'", gui_source.unavailable(ctx, None)['cli'])

    def test_find_ledger_skips_working_files_and_never_reads_a_folder_in_part(self):
        """Working files in design/ do not push the newest ledger out; too many other files choose nothing."""
        design = self.app / 'design'
        design.mkdir()
        two, _ = make_batch(self.ledger, self.index, section_ids=[self.leaves[0]['id']], batch_id='b_one')
        (design / 'index.json').write_bytes(self.p['index'].read_bytes())
        (design / 'ledger-1.json').write_bytes(encode_json(self.ledger))
        (design / 'ledger-2.json').write_bytes(encode_json(two))
        # More working files than are read, all named before 'ledger-…', one of each kind.
        for at in range(ledger_module.FIND_FILES + 10):
            kind = ledger_module.WORKING_NAMES[at % len(ledger_module.WORKING_NAMES)]
            (design / f'chg-{at:03d}.{kind}.json').write_text('{}', encoding='utf-8')
        (design / 'approval.json').write_text('{}', encoding='utf-8')
        found = find_ledger(self.app, self.app)
        self.assertEqual((found['status'], found['ledger'], found['revision']),
                         ('found', str(design / 'ledger-2.json'), 2))
        # Other JSON files beyond the cap: nothing is chosen (an older ledger is never taken for the newest).
        for at in range(ledger_module.FIND_FILES):
            (design / f'a-{at:03d}.json').write_text('{}', encoding='utf-8')
        self.assertEqual(find_ledger(self.app, self.app),
                         {'status': 'truncated', 'folder': str(design), 'files': ledger_module.FIND_FILES + 3})
        code, _, err = run_gui(self.app, self.app)
        self.assertEqual(code, 0)
        self.assertIsNone(SERVED[-1]['bulk'])
        self.assertIn(f'ledger: not chosen: {design} has {ledger_module.FIND_FILES + 3} JSON files', err)
        self.assertIn('--ledger <ledger> --index <index>', err)
        ctx = gui_api.GuiContext(self.app / '.inspan')
        self.assertIn("--ledger '<ledger>' --index '<index>'", gui_source.unavailable(ctx, None)['cli'])

    def test_find_ledger_names_a_missing_revision_of_a_chain(self):
        """A chain whose middle revision is gone is not called two chains, or a fork."""
        two, _ = make_batch(self.ledger, self.index, section_ids=[self.leaves[0]['id']], batch_id='b_one')
        three, _ = make_batch(two, self.index, section_ids=[self.leaves[1]['id']], batch_id='b_two')
        (self.root / 'l3.json').write_bytes(encode_json(three))  # l1 and l3 are here, l2 is not
        found = find_ledger(self.app, self.root)
        self.assertEqual((found['status'], found['missingRevisions']), ('ambiguous', [2]))
        code, _, err = run_gui(self.app, self.root)
        self.assertEqual(code, 0)
        self.assertIn('ledger: not chosen: this project has 2 newest ledgers (revision 2 of the chain is missing)', err)
        self.save('l2', two)
        self.assertEqual(find_ledger(self.app, self.root)['revision'], 3)

    def design_ledger(self):
        """<app>/design/ with index.json and ledger-1.json; (design, ledger-1, index, revision 2 of the ledger)."""
        design = self.app / 'design'
        design.mkdir()
        (design / 'index.json').write_bytes(self.p['index'].read_bytes())
        (design / 'ledger-1.json').write_bytes(encode_json(self.ledger))
        two, _ = make_batch(self.ledger, self.index, section_ids=[self.leaves[0]['id']], batch_id='b_one')
        return design, design / 'ledger-1.json', design / 'index.json', two

    def gui(self, bulk, auto, err, throttle=False):
        """A server made in <app> (the folder the CLI looked in), its looks not held back by FOLLOW_SECONDS
        unless `throttle`."""
        before = os.getcwd()
        os.chdir(self.app)
        try:
            with redirect_stderr(err):
                server = gui_server.make_server(self.app, 0, bulk=bulk, bulk_auto=auto)
        finally:
            os.chdir(before)
        self.addCleanup(server.server_close)
        if not throttle:
            follow = patch.object(gui_server, 'FOLLOW_SECONDS', 0)
            follow.start()
            self.addCleanup(follow.stop)
        return server

    def left_out(self, err):
        """A server whose found ledger-1 could not be read at start (the read of the two documents refused)."""
        design, one, index, two = self.design_ledger()
        with patch.object(gui_overview, '_bulk_documents', side_effect=ValueError('unreadable')):
            app = self.gui((one, index, None), True, err).app
        self.assertIn('ledger: left out, it cannot be read (unreadable)', err.getvalue())
        return app, design, one, index, two

    def test_gui_follows_the_newest_ledger_it_found_itself(self):
        """Without --ledger the server serves the newest ledger found, as `inspan gui` would at a restart."""
        design, one, index, two = self.design_ledger()
        err = io.StringIO()
        app = self.gui((one, index, None), True, err).app
        follow = lambda: (app.follow_ledger(), app.bulk)[1]  # noqa: E731
        with redirect_stderr(err):
            self.assertEqual(follow(), (one, index, None))
            (design / 'ledger-2.json').write_bytes(encode_json(two))
            self.assertEqual(follow(), (design / 'ledger-2.json', index, None))
            result = bulk_payload(app.ctx, app.bulk, app.bulk_cache)['result']
            self.assertEqual((result['ledgerRevision'], result['ledgerPath']), (2, str(design / 'ledger-2.json')))
            self.assertIn(f"ledger: {design / 'ledger-2.json'} (auto, revision 2)", err.getvalue())
            # Two newest ledgers: none is served, and the card's line says to give one.
            fork, _ = make_batch(self.ledger, self.index, section_ids=[self.leaves[1]['id']], batch_id='b_two')
            (design / 'fork.json').write_bytes(encode_json(fork))
            self.assertIsNone(follow())
            self.assertIn("--ledger '<ledger>' --index '<index>'", gui_source.unavailable(app.ctx, None)['cli'])
            self.assertIn('ledger: not chosen: this project has 2 newest ledgers', err.getvalue())
            (design / 'fork.json').unlink()
            self.assertEqual(follow()[0], design / 'ledger-2.json')
            # A working file is not looked at: the stamp stays, and so does what is served.
            stamp = ledger_module.places_stamp(self.app, self.app)
            (design / 'chg-001.proposal.json').write_text('{}', encoding='utf-8')
            self.assertEqual(ledger_module.places_stamp(self.app, self.app), stamp)
            with patch.object(gui_server.ledger_find, 'find_ledger', side_effect=AssertionError('looked again')):
                self.assertEqual(follow()[0], design / 'ledger-2.json')
            # A look that fails keeps the ledger served.
            (design / 'ledger-3.json').write_text('{}', encoding='utf-8')
            with patch.object(gui_server.ledger_find, 'find_ledger', side_effect=OSError('gone')):
                self.assertEqual(follow()[0], design / 'ledger-2.json')

    def test_gui_keeps_an_explicit_ledger(self):
        design, one, index, two = self.design_ledger()
        app = self.gui((one, index, None), False, io.StringIO()).app
        (design / 'ledger-2.json').write_bytes(encode_json(two))
        app.follow_ledger()
        self.assertEqual(app.bulk, (one, index, None))
        self.assertIsNone(app.follow_seen, '--ledger: the folders are not looked at')

    def test_gui_takes_a_left_out_ledger_again_only_once_it_changed(self):
        err = io.StringIO()
        app, design, one, index, two = self.left_out(err)
        with redirect_stderr(err):
            app.follow_ledger()
            self.assertIsNone(app.bulk, 'the same files, unchanged: still left out')
            self.assertTrue(app.ctx.ledger_left_out)
            (design / 'ledger-2.json').write_bytes(encode_json(two))
            app.follow_ledger()
        self.assertEqual(app.bulk, (design / 'ledger-2.json', index, None))
        self.assertFalse(app.ctx.ledger_left_out)

    def test_gui_takes_a_left_out_ledger_rewritten_in_place(self):
        err = io.StringIO()
        app, design, one, index, two = self.left_out(err)
        with redirect_stderr(err):
            app.follow_ledger()
            self.assertIsNone(app.bulk)
            one.write_bytes(encode_json(self.ledger) + b'\n')  # the same name, other bytes: pair_stats changed
            app.follow_ledger()
        self.assertEqual(app.bulk, (one, index, None))
        self.assertFalse(app.ctx.ledger_left_out)
        self.assertEqual(bulk_payload(app.ctx, app.bulk, app.bulk_cache)['result']['ledgerRevision'], 1)

    def test_gui_says_a_left_out_ledger_picked_again_is_left_out(self):
        """A newer edition is served, then removed: the look picks the pair left out at start, unchanged. No ledger is
        served, stderr says it is left out (not "ledger: … (auto, …)"), and the restart line names --ledger again."""
        err = io.StringIO()
        app, design, one, index, two = self.left_out(err)
        with redirect_stderr(err):
            (design / 'ledger-2.json').write_bytes(encode_json(two))
            app.follow_ledger()
            self.assertEqual(app.bulk[0], design / 'ledger-2.json')
            self.assertFalse(app.ctx.ledger_left_out)
            said = len(err.getvalue())
            (design / 'ledger-2.json').unlink()
            app.follow_ledger()
        self.assertIsNone(app.bulk)
        self.assertTrue(app.ctx.ledger_left_out)
        self.assertEqual(gui_source.found_ledger(app.ctx), {'status': 'left_out'})
        self.assertIn("--ledger '<ledger>' --index '<index>'", gui_source.unavailable(app.ctx, None)['cli'])
        lines = err.getvalue()[said:]
        self.assertIn('ledger: left out, it cannot be read (unreadable)', lines)
        self.assertNotIn(f'ledger: {one} (auto', lines)

    def test_gui_takes_a_ledger_that_appears_after_start(self):
        """`inspan gui` that found no ledger (bulk None, auto): a ledger written later is served from the next look."""
        design = self.app / 'design'
        design.mkdir()
        index = design / 'index.json'
        index.write_bytes(self.p['index'].read_bytes())
        err = io.StringIO()
        app = self.gui(None, True, err).app
        with redirect_stderr(err):
            app.follow_ledger()
            self.assertIsNone(app.bulk)
            (design / 'ledger-1.json').write_bytes(encode_json(self.ledger))
            app.follow_ledger()
        self.assertEqual(app.bulk, (design / 'ledger-1.json', index, None))
        self.assertIn(f"ledger: {design / 'ledger-1.json'} (auto, revision 1)", err.getvalue())
        self.assertEqual(bulk_payload(app.ctx, app.bulk, app.bulk_cache)['result']['ledgerRevision'], 1)

    def test_gui_looks_for_a_newer_ledger_at_most_every_follow_seconds(self):
        design, one, index, two = self.design_ledger()
        clock = [1000.0]
        with patch.object(gui_server.time, 'monotonic', lambda: clock[0]):
            app = self.gui((one, index, None), True, io.StringIO(), throttle=True).app
            with redirect_stderr(io.StringIO()), \
                    patch.object(gui_server.ledger_find, 'find_ledger', wraps=gui_server.ledger_find.find_ledger) as looks:
                app.follow_ledger()
                self.assertEqual(looks.call_count, 1, 'the first request looks')
                (design / 'ledger-2.json').write_bytes(encode_json(two))
                clock[0] += gui_server.FOLLOW_SECONDS - 0.5
                app.follow_ledger()
                self.assertEqual((looks.call_count, app.bulk), (1, (one, index, None)), 'within FOLLOW_SECONDS: no look')
                clock[0] += 0.5
                app.follow_ledger()
        self.assertEqual(looks.call_count, 2)
        self.assertEqual(app.bulk, (design / 'ledger-2.json', index, None))

    def test_gui_start_check_leaves_out_what_the_route_calls_unreadable_and_fails_on_other_errors(self):
        design, one, index, _ = self.design_ledger()
        good = one.read_bytes()
        one.write_text('{"kind": "ledger", "kind": "ledger"}', encoding='utf-8')  # JSON the store refuses
        err = io.StringIO()
        app = self.gui((one, index, None), True, err).app
        self.assertIsNone(app.bulk)
        self.assertTrue(app.ctx.ledger_left_out)
        self.assertIn('ledger: left out, it cannot be read (duplicate JSON key: kind)', err.getvalue())
        with self.assertRaisesRegex(StoreError, 'duplicate JSON key'):
            self.gui((one, index, None), False, io.StringIO())
        one.write_bytes(good)
        # An error of another step (the model read of the status) is not a ledger that cannot be read: the start fails.
        with patch.object(gui_overview.BulkCache, 'status', side_effect=OSError('the model folder went away')), \
                self.assertRaisesRegex(OSError, 'model folder'):
            self.gui((one, index, None), True, io.StringIO())

    def test_gui_follows_over_http_but_not_on_the_status_poll(self):
        design, one, index, two = self.design_ledger()
        server = self.gui((one, index, None), True, io.StringIO())
        app = server.app
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        port = server.server_address[1]

        def get(path):
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=30)
            self.addCleanup(connection.close)
            connection.request('GET', path, headers={'Host': f'127.0.0.1:{port}', 'X-Inspan-Token': app.token})
            response = connection.getresponse()
            return response.status, json.loads(response.read())

        with redirect_stderr(io.StringIO()):
            self.assertEqual(get('/api/bulk')[1]['result']['ledgerRevision'], 1)
            (design / 'ledger-2.json').write_bytes(encode_json(two))
            seen = app.follow_seen
            self.assertEqual(get('/api/status')[0], 200)
            self.assertIs(app.follow_seen, seen, 'the status poll does not look')
            status, answer = get('/api/bulk')
        self.assertEqual((status, answer['result']['ledgerRevision']), (200, 2))
        self.assertEqual(answer['result']['ledgerPath'], str(design / 'ledger-2.json'))


SERVED = []


def run_gui(app, cwd, *options):
    """`inspan gui --project APP --no-browser OPTIONS` run in `cwd`, with serve() recording what it was given."""
    def serve(*args, **kwargs):
        SERVED.append(kwargs)
        return {'status': 'stopped'}
    before = os.getcwd()
    os.chdir(cwd)
    try:
        with patch('inspan.gui.server.serve', serve):
            return run('gui', '--project', app, '--no-browser', *options)
    finally:
        os.chdir(before)


@unittest.skipUnless(shutil.which('node'), 'node is not installed')
class BulkCardViewTests(unittest.TestCase):
    def test_bulk_view_separates_unconfigured_failed_and_mismatched(self):
        script = f"""
import assert from 'node:assert/strict';
import {{ bulkView }} from {json.dumps((STATIC / 'overview.mjs').as_uri())};
assert.equal(bulkView(null), null);
assert.equal(bulkView({{ result: null, gui: {{ cli: 'inspan bulk status' }} }}), null);
const error = {{ code: 'STORE_ERROR', message: 'no such file' }};
assert.deepEqual(bulkView({{ error }}), {{ error }});
const progress = {{ total: 4, reflected: 1, batched: 1, pending: 1, reference: 1, excluded: 0, deferred: 0 }};
const ok = bulkView({{ result: {{ progress, projectMismatch: false, ledgerProject: '/a', project: '/a' }} }});
assert.equal(ok.done, 25);
assert.equal(ok.decided, 1);
assert.equal(ok.handled, 50);
assert.equal(ok.decidedWidth, 25);
assert.equal(ok.documents, null);  // no list in the answer: the card draws the bar and figures only
assert.equal(ok.questions, null);
// The lists' first pages are passed on as the server sent them (/api/bulk result.documents and result.questions).
const documents = {{ kind: 'documents', total: 3, rows: [] }};
const questions = {{ kind: 'questions', total: 2, rows: [] }};
const listed = bulkView({{ result: {{ progress, projectMismatch: false, documents, questions }} }});
assert.equal(listed.documents, documents);
assert.equal(listed.questions, questions);
// Without --ledger: how to start with one, in the server's words.
const unavailable = {{ state: 'no_ledger', cli: 'inspan gui --ledger <ledger> --index <index>' }};
assert.deepEqual(bulkView({{ result: null, gui: {{ unavailable }} }}), {{ unavailable }});
assert.equal(ok.mismatch, null);
// Every section handled, most of them as reference: the bar is full, not stuck at the reflected share.
const handled = {{ total: 478, reflected: 208, batched: 0, pending: 0, reference: 270, excluded: 0, deferred: 0 }};
const full = bulkView({{ result: {{ progress: handled, batchCount: 12, projectMismatch: false }} }});
assert.equal(full.done, 44);
assert.equal(full.done + full.decidedWidth, 100);
assert.equal(full.r.batchCount, 12);
const other = bulkView({{ result: {{ progress, projectMismatch: true, ledgerProject: '/a/.inspan', project: '/b/.inspan' }} }});
assert.deepEqual(other.mismatch, {{ ledger: '/a/.inspan', project: '/b/.inspan' }});
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
