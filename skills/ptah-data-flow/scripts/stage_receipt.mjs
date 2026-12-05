import { randomUUID } from 'node:crypto';
import { mkdir, rename, writeFile } from 'node:fs/promises';
import path from 'node:path';

export function usageStage(stage, provider, operation) {
  return {stage, provider, operation, attempts: 0, retries: 0, cache_hits: 0, accepted_rows: null};
}

export async function saveReceipt(directory, stages, status) {
  const run_id = randomUUID();
  const receipt = {receipt_version: 1, run_id, status, finished_at: new Date().toISOString(), stages: stages.map(stage => ({
    ...stage, priced_attempts: 0, estimated_usd: stage.attempts === 0 ? '0' : null,
    unpriced: stage.attempts ? {provider_plan_unknown: stage.attempts} : {},
  }))};
  const runDir = path.join(directory, run_id);
  await mkdir(runDir, {recursive: true});
  const file = path.join(runDir, 'receipt.json');
  const pending = path.join(runDir, 'receipt.tmp');
  await writeFile(pending, JSON.stringify(receipt, null, 2) + '\n', {flag: 'wx'});
  await rename(pending, file);
  return file;
}
