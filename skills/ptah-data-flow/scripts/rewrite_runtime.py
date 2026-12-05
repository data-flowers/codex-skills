"""Shared, restartable execution for the three Ptah rewrite entrypoints."""
from __future__ import annotations

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import threading
import time
from rewrite_accounting import RunLog, forecast
from rewrite_plan import fingerprint, plan_jobs, restore_jobs

import gemini_rewrite_common as common


def parse_args(*, target: str, batched: bool, argv=None):
    parser = argparse.ArgumentParser(description=f"Rewrite {target} with explicit public fields and resumable caches")
    parser.add_argument('--config', type=Path)
    parser.add_argument('--input-csv', type=Path)
    parser.add_argument('--output-csv', type=Path)
    parser.add_argument('--cache-dir', type=Path)
    parser.add_argument('--api-key')
    parser.add_argument('--model', default=common.DEFAULT_MODEL)
    parser.add_argument('--id-column', default='Id')
    parser.add_argument('--name-column', default='Name')
    parser.add_argument('--target-column', default=target)
    parser.add_argument('--context-columns', default='')
    parser.add_argument('--link-columns', default='Website' if target == 'AI Context' else '')
    parser.add_argument('--max-context-chars', type=int, default=6000)
    parser.add_argument('--system-file', type=Path)
    parser.add_argument('--prompt-file', '--batch-policy-file', dest='prompt_file', type=Path)
    parser.add_argument('--batch-size', type=int, default=8 if batched else 1)
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--shard-count', type=int, default=1)
    parser.add_argument('--shard-index', type=int, default=0)
    parser.add_argument('--limit', type=int, default=0)
    parser.add_argument('--max-attempts', type=int, default=3)
    parser.add_argument('--timeout-seconds', type=int, default=120)
    parser.add_argument('--request-delay-seconds', type=float, default=4.5)
    parser.add_argument('--flush-every', type=int, default=0)
    parser.add_argument('--flush-every-batches', type=int)
    parser.add_argument('--assemble-from-cache', action='store_true')
    parser.add_argument('--pilot-receipt', type=Path)
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--usage-report', type=Path)
    parser.add_argument('--missing-only', action='store_true')
    parser.add_argument('--id', action='append', default=[])
    parser.add_argument('--force', action='store_true')
    initial, _ = parser.parse_known_args(argv)
    if initial.config:
        config = json.loads(initial.config.read_text(encoding='utf-8'))
        allowed = {a.dest: a for a in parser._actions if a.dest not in {'help', 'config', 'api_key'}}
        if not isinstance(config, dict) or set(config) - set(allowed):
            parser.error('Config must contain known argument names using underscores; secrets belong in the environment')
        for key, value in config.items():
            action = allowed[key]
            if isinstance(action, argparse._StoreTrueAction) and not isinstance(value, bool):
                parser.error(f'{key} must be a boolean')
            if key == 'id' and (not isinstance(value, list) or not all(isinstance(v, str) for v in value)):
                parser.error('id must be an array of text ids')
            if action.type is Path and value is not None:
                value = initial.config.resolve().parent / value
            elif action.type is not None and value is not None:
                value = action.type(value)
            elif not isinstance(action, (argparse._StoreTrueAction, argparse._AppendAction)) and value is not None and not isinstance(value, str):
                parser.error(f'{key} must be text')
            parser.set_defaults(**{key: value})
    args = parser.parse_args(argv)
    for name in ('input_csv', 'output_csv', 'cache_dir'):
        if getattr(args, name) is None:
            parser.error(f'--{name.replace("_", "-")} is required')
    for name in ('workers', 'shard_count', 'max_attempts', 'timeout_seconds', 'max_context_chars'):
        if getattr(args, name) < 1:
            parser.error(f'{name} must be positive')
    if not 1 <= args.batch_size <= (12 if batched else 1):
        parser.error('batch_size must be 1 for a single-row runner or between 1 and 12 for batching')
    if args.assemble_from_cache and (args.force or args.shard_count != 1):
        parser.error("Cache assembly requires an unsharded run without --force")
    if args.flush_every < 0 or args.limit < 0 or args.request_delay_seconds < 0 or not 0 <= args.shard_index < args.shard_count:
        parser.error('Invalid limit, delay, or shard index')
    if args.flush_every_batches is not None:
        if args.flush_every_batches < 1:
            parser.error('flush_every_batches must be positive')
        args.flush_every = args.flush_every_batches * args.batch_size
    return args


class RequestPacer:
    """One request-start budget shared by all workers, including retries."""
    def __init__(self, delay):
        self.delay = delay
        self.next_start = 0.0
        self.lock = threading.Lock()

    def wait(self, stop):
        with self.lock:
            if stop.wait(max(0.0, self.next_start - time.monotonic())):
                raise common.GeminiGenerationError('Run cancelled')
            self.next_start = time.monotonic() + self.delay


def run_rewrite(*, target, result_field, version, system, template, validate, batched=False, argv=None):
    args = parse_args(target=target, batched=batched, argv=argv)
    system = common.read_optional_text(args.system_file) or system
    template = common.read_optional_text(args.prompt_file) or template
    fields, rows, jobs = plan_jobs(args, version, system, template)
    pending, hits = restore_jobs(args, jobs, validate, result_field)
    requests = (len(pending) + args.batch_size - 1) // args.batch_size
    plan = {"selected_rows": len(jobs), "cache_hits": len(hits), "pending_rows": len(pending),
            "planned_requests": requests, "maximum_attempts": requests * args.max_attempts}
    policy = fingerprint([target, args.target_column, args.id_column, args.name_column, args.model,
                          version, system, template, common.parse_csv_list(args.context_columns),
                          common.parse_csv_list(args.link_columns), args.batch_size, args.max_attempts])
    plan["model"] = args.model
    plan["forecast"] = forecast(args.pilot_receipt, policy, len(pending), args.model, datetime.now(timezone.utc))
    if args.preflight:
        print(json.dumps(plan))
        return 0
    if args.assemble_from_cache and pending:
        raise ValueError(f"{len(pending)} selected rows lack valid cache entries")
    if args.shard_count > 1:
        path = args.output_csv
        args.output_csv = path.with_name(f"{path.stem}.shard-{args.shard_index}-of-{args.shard_count}{path.suffix}")
    print(json.dumps(plan), file=sys.stderr)
    api_key = common.require_api_key(args.api_key) if pending else None
    stop = threading.Event()
    pacer = RequestPacer(args.request_delay_seconds)
    groups = (pending[i:i + args.batch_size] for i in range(0, len(pending), args.batch_size))
    mode = "assembly" if args.assemble_from_cache else "forced" if args.force else "rewrite"
    log = RunLog(args.usage_report or args.cache_dir / 'usage-summary.json', args.model, version,
                 args.target_column, policy, mode)
    for key in hits:
        log.record(type='cache', id=key)

    def generate(group):
        packets = [{'id': job.key, 'context': job.context, 'allowed_links': job.links} for job in group]
        base_prompt = template.format(entities=json.dumps(packets, ensure_ascii=False), context=group[0].context,
                                      target_column=args.target_column, allowed_links='\n'.join(group[0].links) or '- none')
        feedback = ''
        group_id = None
        for attempt in range(1, args.max_attempts + 1):
            prompt = base_prompt
            if feedback:
                prompt += '\nFix required: ' + feedback
            pacer.wait(stop)
            attempt_id = log.start_attempt(attempt)
            group_id = group_id or attempt_id
            event = dict(group_id=group_id, type='api', attempt_id=attempt_id, ids=[job.key for job in group],
                         attempt=attempt, prompt=prompt)
            try:
                payload = common.call_gemini_json(api_key=api_key, model=args.model, system_instruction=system,
                                                 prompt=prompt, timeout_seconds=args.timeout_seconds)
            except common.GeminiGenerationError as exc:
                log.record(**event, usage=exc.usage, model_version=exc.model_version, status='api-error', http_status=exc.status)
                # Authentication/quota failures require a changed configuration, not more queued calls.
                if exc.status in {400, 401, 403, 404, 429}:
                    stop.set()
                    raise
                feedback = 'Previous request failed; return the requested JSON object.'
                continue
            event.update(usage=payload.get('_usage_metadata'), model_version=payload.get('_model_version'),
                         response=payload)
            try:
                outputs = payload.get('results') if batched else [payload]
                if not isinstance(outputs, list) or not all(isinstance(item, dict) for item in outputs):
                    raise ValueError('Results must be an array of objects')
                if batched:
                    returned = [item.get('id') for item in outputs]
                    if len(returned) != len(group) or any(not isinstance(key, str) for key in returned) or set(returned) != {job.key for job in group}:
                        raise ValueError('Return every supplied text id exactly once')
                    by_id = {item['id']: item for item in outputs}
                else:
                    by_id = {group[0].key: outputs[0]}
                normalized = []
                for job in group:
                    value, raw = validate(by_id[job.key], job.row[args.name_column], job.links)
                    normalized.append((job, value, raw))
            except (ValueError, TypeError, KeyError) as exc:
                log.record(**event, status="validation-error")
                feedback = str(exc)
                continue
            log.record(**event, status="accepted")
            # Persist successes in the worker so another worker's failure cannot discard completed calls.
            for job, value, raw in normalized:
                common.save_cached_result(args.cache_dir, job.key, {'input_fingerprint': job.fingerprint,
                    'model': args.model, 'prompt_version': version, result_field: value, 'raw_response': raw})
            return normalized
        raise common.GeminiGenerationError(f'Failed after {args.max_attempts} attempts for {[j.key for j in group]}: {feedback}')

    completed = writes = bytes_written = 0
    last_snapshot = None

    def snapshot():
        nonlocal writes, bytes_written, last_snapshot
        common.write_csv(args.output_csv, fields, rows)
        writes += 1
        bytes_written += args.output_csv.stat().st_size
        last_snapshot = completed

    def accept(future):
        nonlocal completed
        for job, value, _ in future.result():
            job.row[args.target_column] = value
            completed += 1

    status = 'failed'
    active = set()
    try:
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            try:
                while True:
                    while len(active) < args.workers and (group := next(groups, None)):
                        active.add(executor.submit(generate, group))
                    if not active:
                        break
                    done, _ = wait(active, return_when=FIRST_COMPLETED)
                    for future in done:
                        active.remove(future)
                        accept(future)
                    if args.flush_every and completed // args.flush_every > (last_snapshot or 0) // args.flush_every:
                        snapshot()
                    if completed % 25 < args.batch_size or completed == len(pending):
                        print(f'Generated {completed}/{len(pending)} rows', file=sys.stderr)
            except BaseException:
                stop.set()
                for future in active:
                    future.cancel()
                raise
        if last_snapshot != completed:
            snapshot()
        status = 'complete'
    finally:
        try:
            if status == 'failed':
                # The executor has joined. Preserve successes that finished during cancellation.
                for future in active:
                    if not future.cancelled() and future.exception() is None:
                        accept(future)
                if last_snapshot != completed:
                    snapshot()
        finally:
            summary = log.finish(status=status, rows=len(jobs), accepted=completed,
                                 csv_writes=writes, csv_bytes=bytes_written)
            print(json.dumps({**summary, 'output': str(args.output_csv.resolve())}))
    return 0
