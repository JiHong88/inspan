"""View reference locations shared by proposal checks, compilation and approval.

Only sections[*].nodeIds[*] are references. Titles/descriptions remain literal,
even if their text happens to look like an ID. Shape validation is separate.
"""
from copy import deepcopy


def _section_slots(sections):
    if not isinstance(sections, list):
        return
    for section in sections:
        if not isinstance(section, dict) or not isinstance(section.get('nodeIds'), list):
            continue
        for index in range(len(section['nodeIds'])):
            yield section['nodeIds'], index


def _patch_slots(patches):
    for item in patches:
        if item['op'] == 'remove':
            continue
        tokens = item['path'].split('/')[1:]
        value = item.get('value')
        if tokens == ['sections']:
            yield from _section_slots(value)
        elif tokens and tokens[0] == 'sections':
            if len(tokens) == 2:
                yield from _section_slots([value])
            elif len(tokens) == 3 and tokens[2] == 'nodeIds':
                yield from _section_slots([{'nodeIds': value}])
            elif len(tokens) == 4 and tokens[2] == 'nodeIds':
                yield item, 'value'


def referenced_nodes(view):
    """Unique references of a schema-validated View; section order stays in the View."""
    return {values[index] for values, index in _section_slots(view['sections'])}


def proposal_view_references(operation):
    """Read only reference values, leaving final shape checks to schema/compiler."""
    slots = (_section_slots(operation['view']['sections']) if operation['action'] == 'create_view'
             else _patch_slots(operation.get('changes', [])))
    return [values[index] for values, index in slots if isinstance(values[index], str)]


def _resolve(slots, node_ids):
    for values, index in slots:
        if isinstance(values[index], str):
            values[index] = node_ids.get(values[index], values[index])


def resolve_view_references(view, node_ids):
    result = deepcopy(view)
    _resolve(_section_slots(result['sections']), node_ids)
    return result


def resolve_view_patches(patches, node_ids):
    result = deepcopy(patches)
    _resolve(_patch_slots(result), node_ids)
    return result
