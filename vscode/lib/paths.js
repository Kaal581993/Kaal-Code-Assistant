'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
const crypto = require('node:crypto');

async function workspacePath(root, relative) {
  if (typeof relative !== 'string' || !relative || relative.includes('\0') || path.isAbsolute(relative) || relative.split(/[\\/]/).includes('..')) {
    throw new Error('The proposed path must be relative to the project.');
  }
  const canonicalRoot = await fs.realpath(root);
  const target = path.resolve(canonicalRoot, relative);
  let ancestor = target;
  while (true) {
    try { ancestor = await fs.realpath(ancestor); break; }
    catch (error) { if (error.code !== 'ENOENT') throw error; ancestor = path.dirname(ancestor); }
  }
  if (ancestor !== canonicalRoot && !ancestor.startsWith(canonicalRoot + path.sep)) throw new Error('The path resolves outside the project.');
  if (!target.startsWith(canonicalRoot + path.sep)) throw new Error('The path must identify a project file.');
  return target;
}
const digest = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
async function unchanged(target, change) {
  try {
    const bytes = await fs.readFile(target);
    return change.existed && digest(bytes) === change.before_sha256;
  } catch (error) { if (error.code === 'ENOENT') return !change.existed; throw error; }
}
module.exports = { workspacePath, digest, unchanged };
