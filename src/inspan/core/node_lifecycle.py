"""Deterministic Node lifecycle rules, independent of approval and storage."""
from copy import deepcopy

from .model_store import document_hash


TRANSITIONS = {
    'draft': frozenset({'review', 'deprecated'}),
    'review': frozenset({'draft', 'approved', 'deprecated'}),
    'approved': frozenset({'draft', 'review', 'deprecated'}),
    'deprecated': frozenset({'draft'}),
}


class LifecycleError(ValueError):
    pass


def check_transition(current, target):
    if target not in TRANSITIONS.get(current, ()):
        raise LifecycleError(f'unsupported lifecycle transition: {current} -> {target}')


def transition_node(node, expected, target):
    """Return the next revision; the caller evaluates approval before persisting."""
    if node['lifecycle'] != expected:
        raise LifecycleError(f'expected lifecycle {expected}, found {node["lifecycle"]}')
    check_transition(expected, target)
    after = deepcopy(node)
    after['lifecycle'] = target
    after['revision'] += 1
    return after


ANNOTATION_PREFIX = 'x-'  # the same prefix as impact_paths.ANNOTATION_PREFIX


def _design(node):
    """The editable design fields of a Node, without top-level content annotation keys."""
    design = {key: node[key] for key in ('title', 'summary', 'content') if key in node}
    if isinstance(design.get('content'), dict):
        design['content'] = {key: value for key, value in design['content'].items()
                             if not key.startswith(ANNOTATION_PREFIX)}
    return design


def revise_node(before, patched):
    """Finalize a content edit without carrying review/approval to changed data.

    Only the editable design fields count. JSON hashes distinguish values such as
    True and 1; Python equality would incorrectly treat that edit as a no-op.
    Deprecated Nodes stay deprecated until an explicit transition reopens them.
    Top-level `content.x-*` keys are notes about the design, not design (impact_paths.annotation_path):
    an edit of only those keeps the lifecycle, so a code observation on an approved Node neither
    reopens it nor propagates impact. The edit itself still needs approval like any non-draft change.
    """
    after = deepcopy(patched)
    old_design, new_design = _design(before), _design(after)
    if (before['lifecycle'] in ('review', 'approved') and
            document_hash(old_design) != document_hash(new_design)):
        after['lifecycle'] = 'draft'
    after['revision'] = before['revision'] + 1
    return after
