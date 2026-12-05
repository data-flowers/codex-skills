import fs from 'node:fs/promises';
import path from 'node:path';
import {randomUUID} from 'node:crypto';

const CURRENT = '.ptah-accepted';
const GENERATIONS = '.ptah-generations';

async function linkTarget(file) {
  try { return await fs.readlink(file); }
  catch (error) {
    if (error.code === 'ENOENT' || error.code === 'EINVAL') return null;
    throw error;
  }
}

async function replaceLink(file, target) {
  const temp = file + '.' + randomUUID() + '.tmp';
  await fs.symlink(target, temp);
  try { await fs.rename(temp, file); }
  finally { await fs.rm(temp, {force: true}); }
}

export async function acceptedDirectory(directory) {
  const target = await linkTarget(path.join(directory, CURRENT));
  return target ? path.join(directory, target) : directory;
}

export async function promoteSnapshot(directory, files) {
  const root = path.join(directory, GENERATIONS);
  await fs.mkdir(root, {recursive: true});
  const generation = await fs.mkdtemp(path.join(root, 'run-'));
  const current = path.join(directory, CURRENT);
  const names = Object.keys(files);
  for (const [name, value] of Object.entries(files)) {
    await fs.writeFile(path.join(generation, name), JSON.stringify(value, null, 2));
  }
  if (!await linkTarget(current)) {
    // Bootstrap the old flat layout before redirecting any of its public names.
    const previous = await fs.mkdtemp(path.join(root, 'legacy-'));
    for (const name of names) {
      const file = path.join(directory, name);
      try { await fs.copyFile(file, path.join(previous, name)); }
      catch (error) { if (error.code !== 'ENOENT') throw error; }
    }
    try { await fs.symlink(path.relative(directory, previous), current); }
    catch (error) { if (error.code !== 'EEXIST') throw error; }
  }
  for (const name of names) {
    const file = path.join(directory, name);
    const target = path.join(CURRENT, name);
    if (await linkTarget(file) !== target) await replaceLink(file, target);
  }
  await replaceLink(current, path.relative(directory, generation));
}
