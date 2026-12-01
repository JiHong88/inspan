"""Ledger forks (`bulk link/batch/decide/rebase/status/inflight` warnings) and `bulk merge`.

A ledger is a chain: each revision names the one it was made from (`previousHash`), and a merged revision also names
the heads it absorbed (`mergedHashes`). Two revisions made from the same one are a fork: batches recorded on one branch
are invisible on the other (`bulk inflight` cannot see a sibling's plannedNodes, `bulk status` counts its applied
batches as pending). Nothing here guesses: the warnings name the other heads by path, and `merge_ledgers` writes one
ordinary new revision that carries the other branches' batches and decisions.
"""
from copy import deepcopy
from pathlib import Path

from ..core.bulk_input import BulkInputError
from ..core.model_store import StoreError, decode_json, document_hash
from .ledger_core import change_state, checked_ledger, next_revision, recorded_store, store_path
from .ledger_find import FIND_BYTES, FIND_FILES, LEDGER_PLACES

MAX_SIBLING_FOLDERS = 50  # subfolders of the ledger's parent folder read for sibling ledgers
MAX_MERGED = 1000


def _links(value):
    """The hashes a ledger names as made from or absorbed: previousHash and mergedHashes."""
    found = [value['previousHash']] if isinstance(value.get('previousHash'), str) else []
    return found + [item for item in value.get('mergedHashes') or () if isinstance(item, str)]


def fork_places(ledger, ledger_path=None):
    """Folders read for the other revisions of a ledger's chain: the ledger file's folder and its subfolders, its parent
    and the parent's subfolders (parallel drafters keep `work/<batch>/ledger-N.json`), then `<app>/design/` and `<app>/`
    of its project. At most MAX_SIBLING_FOLDERS subfolders of each folder (hidden ones skipped); a folder that cannot be
    listed is left out."""
    def subfolders(folder):
        try:
            return sorted(path for path in folder.iterdir() if path.is_dir() and not path.name.startswith('.'))[
                :MAX_SIBLING_FOLDERS]
        except OSError:
            return []
    folders = []
    if ledger_path is not None:
        here = Path(ledger_path).expanduser().absolute().parent
        folders += [here, *subfolders(here), here.parent, *subfolders(here.parent)]
    app = recorded_store(ledger).parent
    folders += [app / place for place in LEDGER_PLACES]
    seen, unique = set(), []
    for folder in folders:
        try:
            real = folder.resolve()
        except OSError:
            continue
        if real not in seen and folder.is_dir():
            seen.add(real)
            unique.append(folder)
    return unique


def chain_ledgers(ledger, ledger_path=None):
    """{document hash: (path or None, ledger)} of the ledgers of the same project found in `fork_places`, this one
    included. A folder with more than FIND_FILES JSON files and files above FIND_BYTES are skipped; a file is read only
    when its bytes name `"ledger"`, and kept only when it passes the ledger schema (a command's `--out` summary of a
    ledger keeps `kind`, `project` and `previousHash` but no batches)."""
    store = recorded_store(ledger)
    found = {document_hash(ledger): (Path(ledger_path).expanduser().absolute() if ledger_path else None, ledger)}
    for folder in fork_places(ledger, ledger_path):
        try:
            files = sorted(path for path in folder.iterdir() if path.suffix.casefold() == '.json')
        except OSError:
            continue
        if len(files) > FIND_FILES:
            continue
        for path in files:
            try:
                if not path.is_file() or path.stat().st_size > FIND_BYTES:
                    continue
                raw = path.read_bytes()
                if b'"ledger"' not in raw:
                    continue
                value = decode_json(raw)
            except (OSError, ValueError, StoreError):
                continue
            if not isinstance(value, dict) or value.get('kind') != 'ledger' or not isinstance(value.get('project'), str):
                continue
            try:
                if store_path(value['project']) != store_path(store):
                    continue
                checked_ledger(value)  # a `--out` summary or another file that only looks like a ledger is skipped
            except (OSError, ValueError, BulkInputError):
                continue
            found.setdefault(document_hash(value), (path, value))
    return found


def ledger_family(ledger, ledger_path=None, *, found=None):
    """Where this ledger stands in its chain: `newer` (heads made from it, so it is not the newest revision) and
    `forked` (heads of another branch of the same chain, each with `forkRevision`, the revision both descend from, and
    the `batches` only that branch holds: no batch here has the same sections and Proposal). Ledgers of the same project that share no revision with this one (another
    `ledger init`) are `unrelated`. Each head is `{path, revision, hash}`."""
    found = chain_ledgers(ledger, ledger_path) if found is None else found
    me = document_hash(ledger)
    named = {digest for _, value in found.values() for digest in _links(value)}

    def ancestry(digest):
        seen, queue = {digest}, [digest]
        while queue:
            current = queue.pop()
            if current in found:
                for parent in _links(found[current][1]):
                    if parent not in seen:
                        seen.add(parent)
                        queue.append(parent)
        return seen

    mine = ancestry(me)
    revision_of = {digest: value['revision'] for digest, (_, value) in found.items()}
    newer, forked, unrelated = [], [], []
    for digest in sorted(found):
        if digest == me or digest in named:
            continue
        path, value = found[digest]
        head = {'path': str(path) if path else None, 'revision': value['revision'], 'hash': digest}
        theirs = ancestry(digest)
        if me in theirs:
            newer.append(head)
        elif mine & theirs:
            common = mine & theirs
            known = [revision_of[item] for item in common if item in revision_of]
            seen = {(tuple(batch['sectionIds']), batch['proposalId']) for batch in ledger['batches']}
            head['forkRevision'] = max(known) if known else None
            head['batches'] = [batch['batchId'] for batch in value['batches']
                               if (tuple(batch['sectionIds']), batch['proposalId']) not in seen][:50]
            forked.append(head)
        else:
            unrelated.append(head)
    return {'hash': me, 'newer': newer, 'forked': forked, 'unrelated': unrelated, 'ledgers': found}


def fork_warnings(ledger, ledger_path=None, *, changes=None):
    """Warnings for a ledger that is not the newest of its chain (`ledger_not_newest`) or whose chain forked
    (`ledger_forked`). With the project's ChangeSets (`changes`), a fork warning also names the batches of the other
    branch whose Proposal is applied (`appliedElsewhere`): status counts their sections as pending until the branches
    are merged. [] when the chain is straight."""
    family = ledger_family(ledger, ledger_path)
    warnings = []
    if family['newer']:
        newest = family['newer']
        warnings.append({'code': 'ledger_not_newest', 'newer': newest,
                         'message': f"{len(newest)} newer revision(s) of this ledger exist (first: {newest[0]['path']}, "
                                    f"revision {newest[0]['revision']}); writing from this one forks the chain. Use the "
                                    'newest (inspan bulk ledger latest --project <app>)'
                                    + ('; the newer heads themselves branch: merge them with inspan bulk merge'
                                       if len(newest) > 1 else '')})
    if family['forked']:
        linked = {batch['proposalId'] for batch in ledger['batches'] if batch['proposalId']}
        applied = []
        if changes is not None:
            for head in family['forked']:
                value = family['ledgers'][head['hash']][1]
                for batch in value['batches']:
                    if batch['proposalId'] and batch['proposalId'] not in linked:
                        reflected, change_id, _, _, _ = change_state(changes, batch['proposalId'])
                        if reflected:
                            applied.append({'path': head['path'], 'batchId': batch['batchId'],
                                            'proposalId': batch['proposalId'], 'changeSetId': change_id})
        heads = ' '.join(head['path'] or head['hash'][:12] for head in family['forked'])
        unseen = sum(len(head['batches']) for head in family['forked'])
        what = (f'hold {unseen} batch(es) this ledger cannot see (bulk inflight misses their plannedNodes, bulk status '
                'their reflected sections)' if unseen else 'hold no batch this ledger lacks, but stay heads')
        warning = {'code': 'ledger_forked', 'heads': family['forked'],
                   'message': f"the chain forked: {len(family['forked'])} other head(s) branch from the same revision and "
                              f'{what}. Merge them into the newest revision: inspan bulk merge <this ledger> {heads} '
                              '--out <new ledger>'}
        if applied:
            warning['appliedElsewhere'] = applied[:100]
            warning['message'] += (f'. {len(applied)} batch(es) of the other branch are applied in the project; their '
                                   'sections count as pending here until the merge')
        warnings.append(warning)
    return warnings


def _same_batch(mine, theirs):
    """True when two batches are the same work: the same sections (a batch both branches copied from their common
    revision, or one replayed on the other branch)."""
    return mine['sectionIds'] == theirs['sectionIds']


def _decision_key(decision):
    return (decision['sectionId'], decision['state'], decision['revision'], decision.get('recordedAt'), decision.get('actor'))


def _unlinked_against(unlinked, linked):
    """True when `unlinked` (no Proposal, not withdrawn) dropped the Proposal `linked` holds: it is in its
    retiredProposalIds. One branch unlinked what the other still links (or linked again); the copies alone cannot say
    which came last."""
    return (not unlinked['proposalId'] and not unlinked.get('withdrawn') and bool(linked['proposalId'])
            and linked['proposalId'] in (unlinked.get('retiredProposalIds') or ()))


def _latest_states(decisions):
    latest = {}
    for decision in decisions:
        latest[decision['sectionId']] = decision['state']
    return latest


def merge_ledgers(ledger, others, *, rename_conflicts=False, lenient=False):
    """One new revision of `ledger` that also holds what the other heads (`others`) recorded: the result and a report
    `{added, updated, renamed, duplicates, decisions, decidedAcrossBatches, conflicts, mergedHashes}`.

    The other ledgers must belong to the same project and section index (INDEX_MISMATCH otherwise). Batches are matched
    by batchId: a batch missing here is added as it is (its revision kept, so decisions keep their order on each
    branch); a batch with the same ID and sections is the same batch, and a link, relink or withdrawal made on the
    other branch is taken when this one left it unlinked and never held that Proposal. A batch whose sections and
    Proposal this ledger already holds under another ID is skipped (`duplicates`). Two different batches with one
    batchId refuse (BATCH_CONFLICT) unless `rename_conflicts` gives the other one the next free `b_<n>` ID (`renamed`).
    A batch both branches linked or withdrew differently, or that one branch unlinked from the Proposal the other still
    links (the Proposal is in its retiredProposalIds), refuses (BATCH_CONFLICT); a batch whose Proposal is linked to
    another batch here refuses (PROPOSAL_ALREADY_LINKED).
    Decisions the other branch recorded are added in its order. When both branches decided a section after the fork,
    their latest states must agree (DECISION_CONFLICT otherwise), so the merged latest decision is the one both hold.
    A section one branch decided after the fork while the other branch batched it after the fork is listed in
    `decidedAcrossBatches` ({sectionId, state, batchId}): neither branch saw the other's step.
    `lenient` (bulk inflight --with-ledger, which writes nothing) records each refusal in `conflicts`
    ({code, batchId or sectionId, message}) and keeps this branch's copy instead; INVALID_LEDGER and INDEX_MISMATCH
    still refuse. The result's revision is one above every merged head, `previousHash` names this ledger and
    `mergedHashes` the others, so neither stays a head. Sections that both branches batched stay as they are: status
    warns (`section_in_several_batches`)."""
    checked_ledger(ledger)
    if not others:
        raise BulkInputError('INVALID_LEDGER', 'name at least one other ledger head to merge')
    result = next_revision(ledger)
    mine_hash = document_hash(ledger)
    merged = list(ledger.get('mergedHashes') or ())
    report = {'added': [], 'updated': [], 'renamed': {}, 'duplicates': [], 'decisions': 0, 'decidedAcrossBatches': [],
              'conflicts': []}

    def refuse(code, message, **where):
        if not lenient:
            raise BulkInputError(code, message)
        report['conflicts'].append({'code': code, **where, 'message': message})

    for other in others:
        checked_ledger(other)
        other_hash = document_hash(other)
        if other_hash == mine_hash or other_hash in merged:
            continue
        if store_path(other['project']) != store_path(ledger['project']):
            raise BulkInputError('INVALID_LEDGER', 'the other ledger belongs to another project: ' + other['project'])
        if other['indexHash'] != ledger['indexHash'] and other['indexContentHash'] != ledger['indexContentHash']:
            raise BulkInputError('INDEX_MISMATCH', 'the other ledger was made for another section index; bulk rebase '
                                                   'both onto the same index first')
        batches = {batch['batchId']: batch for batch in result['batches']}
        linked = {batch['proposalId']: batch['batchId'] for batch in result['batches'] if batch['proposalId']}
        theirs_keys = {(batch['batchId'], tuple(batch['sectionIds'])) for batch in other['batches']}
        mine_only = [batch for batch in result['batches'] if not batch.get('withdrawn')
                     and (batch['batchId'], tuple(batch['sectionIds'])) not in theirs_keys]  # batched here after the fork
        theirs_only = []  # batches the other branch made after the fork, as added here
        mine_decisions = {_decision_key(item) for item in result['decisions']}
        theirs_decisions = {_decision_key(item) for item in other['decisions']}
        for batch in other['batches']:
            here = batches.get(batch['batchId'])
            if here is not None and here == batch:
                continue
            if here is not None and _same_batch(here, batch):
                if (here['proposalId'] or here.get('withdrawn')) and (batch['proposalId'] or batch.get('withdrawn')):
                    if here['proposalId'] == batch['proposalId'] and bool(here.get('withdrawn')) == bool(batch.get('withdrawn')):
                        continue  # the same link on both branches; this branch's copy of the draft stays
                    refuse('BATCH_CONFLICT', f"{batch['batchId']} is linked or withdrawn differently on the two branches; "
                                             'unlink or withdraw it on one of them, then merge', batchId=batch['batchId'])
                    continue
                if _unlinked_against(here, batch) or _unlinked_against(batch, here):
                    proposal_id = batch['proposalId'] or here['proposalId']
                    refuse('BATCH_CONFLICT', f"{batch['batchId']} is unlinked from {proposal_id} on one branch and linked "
                                             'to it on the other; link or unlink it on one branch so both agree, then merge',
                           batchId=batch['batchId'])
                    continue
                if not batch['proposalId'] and not batch.get('withdrawn'):
                    continue  # linked here only
                if batch['proposalId'] and batch['proposalId'] in linked:
                    refuse('PROPOSAL_ALREADY_LINKED', f"{batch['proposalId']} is linked to {linked[batch['proposalId']]} here",
                           batchId=batch['batchId'])
                    continue
                taken = deepcopy(batch)
                result['batches'][result['batches'].index(here)] = taken
                batches[batch['batchId']] = taken
                if batch['proposalId']:
                    linked[batch['proposalId']] = batch['batchId']
                report['updated'].append(batch['batchId'])
                continue
            holder = batches.get(linked.get(batch['proposalId'])) if batch['proposalId'] else None
            if holder is not None and _same_batch(holder, batch):
                report['duplicates'].append({'batchId': batch['batchId'], 'sameAs': holder['batchId']})
                continue  # the same sections and Proposal under another batch ID: recorded here already
            if here is not None and not rename_conflicts:
                raise BulkInputError('BATCH_CONFLICT', f"both branches have a different batch {batch['batchId']}; pass "
                                                       '--rename-conflicts to give the other one a new batch ID')
            if batch['proposalId'] and batch['proposalId'] in linked:
                refuse('PROPOSAL_ALREADY_LINKED', f"{batch['proposalId']} of {batch['batchId']} is linked to "
                                                  f"{linked[batch['proposalId']]} here", batchId=batch['batchId'])
                continue
            added = deepcopy(batch)
            if here is not None:
                number = len(result['batches']) + 1
                while f'b_{number:02d}' in batches:
                    number += 1
                added['batchId'] = f'b_{number:02d}'
                report['renamed'][f"{other_hash[:12]}:{batch['batchId']}"] = added['batchId']
            result['batches'].append(added)
            batches[added['batchId']] = added
            if added['proposalId']:
                linked[added['proposalId']] = added['batchId']
            report['added'].append(added['batchId'])
            if not added.get('withdrawn'):
                theirs_only.append(added)
        mine_after = _latest_states(item for item in result['decisions'] if _decision_key(item) not in theirs_decisions)
        theirs_new = [item for item in other['decisions'] if _decision_key(item) not in mine_decisions]
        theirs_after = _latest_states(theirs_new)
        disagree = set()
        for section_id, state in theirs_after.items():
            if section_id in mine_after and mine_after[section_id] != state:
                disagree.add(section_id)
                refuse('DECISION_CONFLICT', f"{section_id} is decided {state} on the other branch and "
                                            f"{mine_after[section_id]} here; decide it again on one branch so both agree, "
                                            'then merge', sectionId=section_id)
        for decision in theirs_new:
            if decision['sectionId'] in disagree:
                continue  # lenient: this branch's latest decision stays the latest
            result['decisions'].append(deepcopy(decision))
            report['decisions'] += 1
        for decided, batched in ((theirs_after, mine_only), (mine_after, theirs_only)):
            for batch in batched:
                for section_id in batch['sectionIds']:
                    if section_id in decided and section_id not in disagree:
                        report['decidedAcrossBatches'].append({'sectionId': section_id, 'state': decided[section_id],
                                                               'batchId': batch['batchId']})
        for digest in [other_hash, *(other.get('mergedHashes') or ())]:
            if digest not in merged and digest != mine_hash:
                merged.append(digest)
        result['revision'] = max(result['revision'], other['revision'] + 1)
    if merged:
        result['mergedHashes'] = merged[-MAX_MERGED:]
    checked_ledger(result)
    return result, {**report, 'mergedHashes': list(result.get('mergedHashes', ()))}
