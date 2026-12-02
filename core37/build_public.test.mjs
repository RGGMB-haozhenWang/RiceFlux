import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {writeCore37Preview} from './build_public.mjs';

test('public preview is reproducible and refuses a folder containing unregistered files', t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'core37-public-'));
  t.after(() => fs.rmSync(root, {recursive: true, force: true}));
  writeCore37Preview(root);
  writeCore37Preview(root);
  const preview = path.join(root, 'core37');
  assert.equal(fs.existsSync(path.join(preview, 'local-data')), false);
  assert.ok(fs.statSync(path.join(preview, 'vcf-pack-reader.mjs')).isFile());
  fs.writeFileSync(path.join(preview, 'examples', 'old-note.txt'), 'fixture');
  assert.throws(() => writeCore37Preview(root), /Unexpected public component entry/);
  assert.equal(fs.readFileSync(path.join(preview, 'examples', 'old-note.txt'), 'utf8'), 'fixture');
});
