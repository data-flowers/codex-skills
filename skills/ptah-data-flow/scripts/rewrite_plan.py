"""Select rewrite rows and validate reusable results before any provider request."""
from dataclasses import dataclass
import hashlib
from itertools import islice
import json

import gemini_rewrite_common as common


@dataclass
class Job:
    key: str
    row: dict
    fingerprint: str
    context: str
    links: list[str]


def fingerprint(inputs):
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=False).encode()).hexdigest()


def plan_jobs(args, version, system, template):
    fields, rows = common.load_csv(args.input_csv)
    for column in (args.id_column, args.name_column):
        if column not in fields:
            raise ValueError(f'Missing required column: {column}')
    contexts = common.choose_context_columns(fields, common.parse_csv_list(args.context_columns), required=True)
    links = common.choose_context_columns(fields, common.parse_csv_list(args.link_columns))
    if args.target_column in [*contexts, *links, args.id_column, args.name_column, "Id", "Name"]:
        raise ValueError('Target column cannot also be an input; preserve prior text in a separate source column')
    if args.target_column not in fields:
        fields.append(args.target_column)
        for row in rows:
            row[args.target_column] = ''
    ids = [common.row_cache_key(row, i, args.id_column, args.name_column) for i, row in enumerate(rows)]
    if len(set(ids)) != len(ids):
        raise ValueError('Input ids must be unique')
    if set(args.id) - set(ids):
        raise ValueError('Requested ids are missing from input')
    policy = fingerprint([args.target_column, args.model, version, system, template])
    requested = set(args.id)
    selected = ((key, row) for key, row in zip(ids, rows)
                if (not requested or key in requested)
                and (args.shard_count == 1 or common.in_shard(key, args.shard_count, args.shard_index))
                and (not args.missing_only or not row[args.target_column].strip()))
    jobs = []
    for key, row in islice(selected, args.limit or None):
        context = common.build_context_from_columns(row, contexts)
        allowed_links = common.url_candidates_from_columns(row, links)
        if len(key) + len(context) + sum(len(link) for link in allowed_links) > args.max_context_chars:
            raise ValueError(f'Context exceeds --max-context-chars for id {key}; curate a shorter source excerpt or explicitly raise the cap')
        inputs = [policy, key, row[args.name_column], context, allowed_links]
        jobs.append(Job(key, row, fingerprint(inputs), context, allowed_links))
    return fields, rows, jobs


def restore_jobs(args, jobs, validate, result_field):
    pending, hits = [], []
    for job in jobs:
        cached = None if args.force else common.load_cached_result(args.cache_dir, job.key)
        if cached and cached.get('input_fingerprint') == job.fingerprint:
            try:
                stored, _ = validate(cached['raw_response'], job.row[args.name_column], job.links)
                if stored != cached[result_field]:
                    raise ValueError('Cached output differs from its validated response')
                job.row[args.target_column] = stored
                hits.append(job.key)
                continue
            except (ValueError, KeyError, TypeError):
                pass
        pending.append(job)
    return pending, hits
