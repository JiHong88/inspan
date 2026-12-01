import assert from 'node:assert/strict';
import test from 'node:test';

import { heading } from '../source.mjs';
import { S } from '../i18n.mjs';

test('a section without a heading path is labelled whole file for code and preamble for Markdown', () => {
  assert.equal(heading({ headingPath: ['Guide', 'Step'] }), 'Guide / Step');
  assert.equal(heading({ headingPath: [], wholeFile: true }), S.src.wholeFile);
  assert.equal(heading({ headingPath: [], wholeFile: false }), S.src.preamble);
  assert.equal(heading({ headingPath: [] }), S.src.preamble); // an older server sends no flag
  assert.equal(S.src.wholeFile, '(whole file)');
});
