'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { workspacePath, digest, unchanged } = require('../lib/paths');

test('reviewed writes reject path traversal and symlinks escaping the workspace', async t => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'kaal workspace '));
  const outside = await fs.mkdtemp(path.join(os.tmpdir(), 'kaal outside '));
  t.after(async () => { await fs.rm(root, { recursive: true, force: true }); await fs.rm(outside, { recursive: true, force: true }); });
  assert.equal(await workspacePath(root, 'new/sub/file.js'), path.join(root, 'new/sub/file.js'));
  await assert.rejects(workspacePath(root, '../outside'));
  await assert.rejects(workspacePath(root, '/tmp/outside'));
  try { await fs.symlink(outside, path.join(root, 'link'), 'dir'); }
  catch (error) { if (process.platform === 'win32') return; throw error; }
  await assert.rejects(workspacePath(root, 'link/file.js'));
});

test('review cannot overwrite concurrent edits or an unexpected new file', async t => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'kaal review '));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const file = path.join(root, 'app.js');
  assert.equal(await unchanged(file, { existed: false, before_sha256: null }), true);
  await fs.writeFile(file, 'old');
  const change = { existed: true, before_sha256: digest(Buffer.from('old')) };
  assert.equal(await unchanged(file, change), true);
  await fs.writeFile(file, 'user edit');
  assert.equal(await unchanged(file, change), false);
  assert.equal(await unchanged(file, { existed: false }), false);
});
