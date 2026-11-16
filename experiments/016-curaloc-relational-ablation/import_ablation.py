"""Check whether resolving static import aliases changes cross-file facts."""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from contextlib import closing
from functools import cache
import gc
import gzip
from importlib.util import resolve_name
import json
from pathlib import Path
import sqlite3

from replay import EARLIER, EXPERIMENT, PATHS, RSS_LIMIT, Repository, Transport, append, issue_batch, load_gold, memguard, paired, rows, save
from ablation import TYPED
from curaloc import evidence_order, final_prompt, json_object, ranked_files
from mechanisms import body_nodes, terms
from relations import Relations, state_strength


class ImportRelations(Relations):
    def __init__(self, repo):
        super().__init__(repo)
        self.aliases = cache(self.module_aliases)
        self.shadowed = cache(self.shadowed_names)
        self.alias_matches = set()

    def module_aliases(self, path):
        matches = defaultdict(set)
        package = self.repo.module(path)
        if not path.endswith('/__init__.py'):
            package = package.rpartition('.')[0]
        module = ast.parse(self.repo.source[path], filename=path)
        for node in module.body:
            if isinstance(node, ast.Import):
                for item in node.names:
                    local = item.asname or item.name.split('.', 1)[0]
                    matches[local].add(item.name if item.asname else local)
            elif isinstance(node, ast.ImportFrom):
                parent = node.module or ''
                if node.level:
                    try:
                        parent = resolve_name('.' * node.level + parent, package)
                    except ImportError:
                        continue
                for item in node.names:
                    if parent and item.name != '*':
                        matches[item.asname or item.name].add(parent + '.' + item.name)
        rebound = {node.id for node in ast.walk(module) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        rebound.update(node.name for node in module.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))
        return {local: next(iter(full)) for local, full in matches.items() if len(full) == 1 and local not in rebound}

    def shadowed_names(self, sid):
        node = self.node(sid)
        names = {arg.arg for arg in ast.walk(node.args) if isinstance(arg, ast.arg)}
        names.update(item.id for item in body_nodes(node) if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store))
        names.update(item.asname or item.name.split('.', 1)[0]
                     for item in body_nodes(node) if isinstance(item, ast.alias))
        return names

    def resolve_call(self, sid, name):
        original = super().resolve_call(sid, name)
        if original is not None or not name:
            return original
        root, sep, tail = name.partition('.')
        aliases = self.aliases(self.symbols[sid].path)
        if root not in aliases or root in self.shadowed(sid):
            return None
        candidates = self.repo.qualified.get(aliases[root] + sep + tail, ())
        if len(candidates) == 1:
            target = next(iter(candidates))
            self.alias_matches.add((sid, target))
            return target
        return None


def compare(repo, issue, cache_row, original, requests, estimator):
    iid = original['iid']
    paths, _ = ranked_files(repo, json_object(requests[iid, 'files']['text']))
    admitted = repo.admit(paths)
    plan = json_object(requests[iid, 'plan']['text'])
    order, starts, assessments = evidence_order(repo, plan, admitted)

    def render(sids):
        return final_prompt(issue, repo, plan, sids, starts, assessments, lambda text: estimator.fits('rank', text))

    prompt, shown = render(order)
    if paired.fingerprint(prompt) != requests[iid, 'rank']['prompt_sha256']:
        raise ValueError(f'Original prompt differs for {iid}')
    all_admitted = set(paired.function_keys(repo, admitted))
    visible = set(paired.function_keys(repo, shown))
    inside = [sid for sid in paired.bm25_sids(repo, admitted, cache_row) if paired.sid_key(repo, sid) not in visible][:32]
    outside_options = [repo.lookup.get((entry['path'], entry['qname']), ()) for entry in cache_row['pool']
                       if (entry['path'], entry['qname']) not in all_admitted]
    outside = paired.bm25_sids(repo, [sids[0] for sids in outside_options if len(sids) == 1], cache_row)[:32]
    addresses = [sid for sid in [*shown, *inside, *outside] if repo.symbols[sid].kind in ('function', 'method')]
    raw = Relations(repo).graph(addresses)
    extended = ImportRelations(repo)
    enriched = extended.graph(addresses)
    query = terms(issue)

    def choose(graph, candidates, categories):
        scores = state_strength(graph, shown, candidates, categories, query)
        return sorted(candidates, key=lambda sid: -scores[sid])[:2]

    admission_control = choose(enriched, outside, ('call',))
    admission_typed = choose(enriched, outside, ('call', *TYPED))
    check_old = choose(raw, inside, ('call',))
    check_control = choose(enriched, inside, ('call',))
    check_typed = choose(enriched, inside, ('call', 'argument'))
    arms = {name: {'keys': sorted(all_admitted | set(paired.function_keys(repo, sids))), 'added_sids': sids}
            for name, sids in [('call_admit', admission_control), ('typed_admit', admission_typed)]}
    for name, sids in [('native_calls', check_old), ('import_calls', check_control), ('import_bindings', check_typed)]:
        text, actual = render([*shown, *sids])
        arms[name] = {'keys': paired.function_keys(repo, actual),
                      'added_sids': actual[len(shown):], 'input_estimate': estimator.estimate(text)}
    return {'iid': iid, 'arms': arms, 'resolved_alias_edges': len(extended.alias_matches),
            'typed_admission_signals': len(state_strength(enriched, shown, outside, TYPED, query))}


def run(run_id):
    memguard.watch(limit_mb=RSS_LIMIT)
    original, baseline, replies = paired.source_data()
    iids = json.loads((EARLIER[-1] / 'manifest.json').read_text(encoding='utf-8'))['iids'][:24]
    issues, snapshots = issue_batch(iids)
    with gzip.open(paired.CACHE, 'rt', encoding='utf-8') as stream:
        cached = {row['iid']: row for row in map(json.loads, stream) if row['iid'] in issues}
    if any(cached[iid]['snapshot_id'] != snapshots[iid] for iid in iids):
        raise ValueError('Frozen snapshots differ')
    out = PATHS.runs / EXPERIMENT / run_id
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / 'manifest.json'
    frozen = {'iids': iids, 'source': paired.SOURCE, 'new_model_calls': 0}
    if manifest.exists() and frozen != json.loads(manifest.read_text(encoding='utf-8')):
        raise ValueError('Resume cohort differs')
    if not manifest.exists():
        save(manifest, frozen)
    gold = load_gold(iids)
    estimate = Transport(out, original['context_estimate'], 0, None, full=True)
    saved = {row['iid']: row for row in rows(out / 'rows.jsonl')}
    with closing(sqlite3.connect(PATHS.db, uri=True)) as connection:
        for iid in iids:
            if iid in saved:
                continue
            issue = issues[iid]
            repo = Repository(connection, snapshots[iid], issue['repo'], issue['base_commit'])
            try:
                row = compare(repo, issue['problem_statement'], cached[iid], baseline[iid], replies, estimate)
                targets = gold[iid].key_set()
                row['targets'] = len(targets)
                for arm in row['arms'].values():
                    arm['hits'] = len(targets & set(arm.pop('keys')))
                append(out / 'rows.jsonl', row)
                saved[iid] = row
            finally:
                del repo
                gc.collect()
            memguard.check(RSS_LIMIT, iid)
            if len(saved) % 8 == 0:
                print(f'{len(saved)}/24 rss_mib={memguard.rss_mb():.0f} Pool._cache=0', flush=True)
    arms = {}
    for candidate, control in [('call_admit', 'call_admit'), ('typed_admit', 'call_admit'), ('native_calls', 'native_calls'),
                               ('import_calls', 'native_calls'), ('import_bindings', 'import_calls')]:
        arms[candidate] = {'hits': sum(row['arms'][candidate]['hits'] for row in saved.values()),
                           'complete': sum(row['arms'][candidate]['hits'] == row['targets'] for row in saved.values()),
                           'changed': sum(row['arms'][candidate]['added_sids'] != row['arms'][control]['added_sids'] for row in saved.values())}
    if set(saved) != set(iids):
        raise ValueError('Unexpected replay IDs')
    save(out / 'summary.json', {'tasks': len(saved), 'new_model_calls': 0, 'arms': arms,
                               'alias_trigger': sum(bool(row['resolved_alias_edges']) for row in saved.values()),
                               'typed_admission_trigger': sum(bool(row['typed_admission_signals']) for row in saved.values())})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    if Path(args.run_id).name != args.run_id or args.run_id in ('.', '..'):
        parser.error('Expected a run directory name')
    run(args.run_id)
