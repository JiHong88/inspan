---
name: inspan-gui-change
description: Change the Inspan local GUI - gui/*.py routes and payloads, gui/static/*.mjs browser modules, UI strings in English and Korean, or colors in palette.json. Use for any `inspan gui` work.
---

# Change the GUI

## Layout

- `gui/server.py`: local HTTP server, Host/Origin/token checks, route table. Writes exist only for review batches and the approval card; `--read-only` removes them.
- `gui/api.py` and one module per view (`overview`, `find`, `focus`, `lens`, `reach`, `source`, `history`, `search`, `steps`, `structure`, `review`, `sessions`, `pending`, `approve`, `export`). They call Core queries; no GUI-only logic that the CLI lacks.
- `gui/static/`: `index.html`, `app.mjs` and modules; `strings.en.mjs`/`strings.ko.mjs`; `tokens.css` is generated from `gui/palette.json` by `tools/build_tokens.py`.
- Response shapes are pinned by `gui/static/tests/*-contract.json` with matching `*-standin.mjs`, compared both ways by Python `ContractTests` and node tests.

## Rules

- Same answer as the Core: a GUI read must equal the direct Core call; GUI reads write nothing under `.inspan/` except `cache/`.
- Erasure and repair stay terminal-only. Host AIs never call the GUI API.
- Both string files define the same keys; English holds no Korean.
- Colors live only in `palette.json`; never write color literals in CSS or modules.
- Responses stay within their row/byte caps (`DETAIL_ROWS`, `CARD_ROWS`, list pages).

## Verify

```bash
cd tests && ../.venv/bin/python -m unittest discover -p 'test_gui_*.py'
node --test "src/inspan/gui/static/tests/*.test.mjs"
python tools/build_tokens.py --check
```

When a shape changes on purpose, update the contract JSON and standin together and say so. Document routes and behavior in [docs/gui.md](../../../docs/gui.md) and the [GUI guides](../../../guide/en/gui.md) ([한국어](../../../guide/ko/gui.md)).
