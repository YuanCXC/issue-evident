"""Freeze one matched CuraLoc replay across thirteen relational mechanisms."""
from __future__ import annotations

import ast
from collections import Counter
from itertools import combinations

from curaloc import F, T, evidence_order, final_prompt, json_object, probability, ranked_files
from mechanisms import Allocation, body_nodes, terms
from pool import _is_test_path
from relations import Relations, between, state_strength


TYPED = ('argument', 'state', 'exception')
ALL_EDGES = ('call', *TYPED)
OWNERS = {'behavior_definer', 'invariant_enforcer', 'concrete_owner', 'base_contract'}

# Each endpoint and its matched control are fixed before looking at gold.
PAIRS = {
    '04_file_graph': ('file', 'file_bm25'), '08_behavior': ('admission', 'call_admission'),
    '09_groups': ('candidate', 'independent_candidates'), '13_explore': ('source', 'free_novelty'),
    '14_joint_checks': ('source', 'independent_checks'), '15_uncertain': ('source', 'relevance'),
    '19_binding': ('source', 'call_check'), '20_stitch': ('source', 'flat_relations'),
    '22_reroute': ('source', 'bm25'), '23_restore': ('source', 'irreversible'),
    '24_transfer': ('source', 'fixed_allocation'), '27_joint_rank': ('rank', 'role_rank'),
    '28_consistent_rank': ('rank', 'support_rank'),
}


def file_variants(repo, scope, cached):
    head = scope[:F - 2]
    options = [path for path in dict.fromkeys([*cached['s0_paths'], *scope[F - 2:]])
               if path in repo.source and path not in head and not _is_test_path(path)]
    supports = Counter()
    for seed in head[:T]:
        supports.update(set(repo.file_neighbors(seed)) & set(options))
    linked = sorted(options, key=lambda path: -supports[path])
    return {'file_bm25': [*head, *options[:2]], '04_file_graph': [*head, *linked[:2]]}, supports


def score_pairs(available, related, relevance, gains):
    pairs = [pair for pair in combinations(available[:16], 2) if related(*pair)]
    if not pairs:
        return None
    return max(pairs, key=lambda pair: (gains(*pair), sum(relevance[sid] for sid in pair)))


def source_graph_notes(graph, sids):
    pairs = [(a, b) for a, b in combinations(sids, 2) if between(graph, a, b, ALL_EDGES)]
    priority = sorted(pairs, key=lambda pair: -sum(bool(between(graph, *pair, [kind])) for kind in ALL_EDGES))
    best, used = [], set()
    for pair in priority:
        if not used.intersection(pair):
            best.append(pair)
            used.update(pair)
        if len(best) == 2:
            break
    notes = {sid: [] for pair in best for sid in pair}
    for a, b in best:
        for left, right in ((a, b), (b, a)):
            for source, target, direction in ((left, right, 'out'), (right, left, 'in')):
                edge = graph.get(source, {}).get(target, {})
                for kind, facts in edge.items():
                    if facts:
                        notes[left].append([direction, right, kind, sorted(facts)[:4]])
    return best, notes


def reorder_pairs(shown, pairs):
    ordered = list(shown)
    for first, second in pairs:
        ordered.remove(second)
        ordered.insert(ordered.index(first) + 1, second)
    return ordered


def rank_variants(base, graph, assessments, conflicts, query):
    ordered = [loc['sid'] for loc in base['locations']]
    order = {sid: i for i, sid in enumerate(ordered, 1)}
    independent = {sid: 1 / (i + 2) + 0.035 * (assessments.get(sid, {}).get('role') in OWNERS)
                   for sid, i in order.items()}
    cooperative = Counter()
    for left, right in combinations(ordered, 2):
        roles = [assessments.get(sid, {}).get('role') for sid in (left, right)]
        if not all(role in OWNERS for role in roles) or roles[0] == roles[1]:
            continue
        if between(graph, left, right, ALL_EDGES):
            cooperative[left] = max(cooperative[left], 0.06 / order[right] ** 0.5)
            cooperative[right] = max(cooperative[right], 0.06 / order[left] ** 0.5)
    supported = state_strength(graph, ordered, ordered, TYPED, query)
    support_score = {sid: 1 / (i + 2) + min(0.06, 0.02 * supported[sid]) for sid, i in order.items()}

    def order_by(scores):
        return sorted(ordered, key=lambda sid: (-scores[sid], order[sid]))

    return {'original_rank': ordered, 'role_rank': order_by(independent),
            '27_joint_rank': order_by({sid: score + cooperative[sid] for sid, score in independent.items()}),
            'support_rank': order_by(support_score),
            '28_consistent_rank': order_by({sid: score - 0.085 * (sid in conflicts) for sid, score in support_score.items()})}


def compare_case(repo, issue, cache, base, requests, estimate, paired, alternate_feedback=False):
    iid = base['iid']
    paths, _ = ranked_files(repo, json_object(requests[iid, 'files']['text']))
    scope = paths[:F]
    admitted = repo.admit(paths)
    admitted_set = set(admitted)
    plan = json_object(requests[iid, 'plan']['text'])
    order, starts, assessments = evidence_order(repo, plan, admitted)

    def render(sids, notes=None):
        return final_prompt(issue, repo, plan, sids, starts, notes or assessments, lambda text: estimate.fits('rank', text))

    original, shown = render(order)
    if paired.fingerprint(original) != requests[iid, 'rank']['prompt_sha256']:
        raise ValueError(f'Historical prompt changed for {iid}')
    if [list(key) for key in paired.function_keys(repo, admitted)] != base['admitted_functions']:
        raise ValueError(f'Historical admission changed for {iid}')
    visible_keys = set(paired.function_keys(repo, shown))
    available = [sid for sid in paired.bm25_sids(repo, admitted, cache) if paired.sid_key(repo, sid) not in visible_keys][:32]
    admitted_keys = set(paired.function_keys(repo, admitted))
    outside = paired.bm25_sids(repo, [sid for path in scope[T:] for sid in repo.by_file[path]
                                     if sid not in admitted_set and paired.sid_key(repo, sid) not in admitted_keys], cache)[:24]
    sources = Relations(repo)
    sids = list(dict.fromkeys(sid for sid in [*shown, *available, *outside]
                             if repo.symbols[sid].kind in ('function', 'method')))
    graph = sources.graph(sids)
    query = terms(issue)
    docs = {sid: sources.source_terms(sid) for sid in [*shown, *available]}
    relevance = {sid: len(query & docs[sid]) for sid in available}
    initial_terms = set().union(*(docs[sid] for sid in shown))
    linked = lambda a, b: between(graph, a, b, ALL_EDGES)

    def weighted_order(counts, choice):
        return sorted(choice, key=lambda sid: -counts[sid])[:2]

    calls = state_strength(graph, shown, outside, ('call',))
    typed = state_strength(graph, shown, outside, TYPED, query)
    admission = {'call_admission': [*admitted, *weighted_order(calls, outside)],
                 '08_behavior': [*admitted, *weighted_order(typed + calls, outside)]}

    shortlist = available[:16]
    independent_candidates = sorted(shortlist, key=lambda sid: -relevance[sid])[:2]
    pair = score_pairs(shortlist, linked, relevance, lambda a, b: relevance[a] + relevance[b])
    candidates = {'independent_candidates': independent_candidates, '09_groups': list(pair or independent_candidates)}

    allocation = Allocation(sources, issue, plan, [*shown, *available])
    covered = allocation.covered(shown)

    def gains(sid):
        return sum(max(0, value - old) for value, old in zip(allocation.needs[sid], covered))

    independent = sorted(available, key=lambda sid: -gains(sid))[:2]
    pair = score_pairs(available, linked, relevance,
                       lambda a, b: sum(max(0, max(x, y) - v) for x, y, v in zip(allocation.needs[a], allocation.needs[b], covered)))
    scores = {sid: assessments.get(sid, {}).get('score') for sid in available}
    relevance_order = sorted(available, key=lambda sid: (-relevance[sid], -(scores[sid] or 0)))[:2]
    uncertain = sorted(available, key=lambda sid: (-relevance[sid] * (1 + (0.25 - (scores[sid] - 0.5) ** 2)
                                                                    if scores[sid] is not None else 1.0),
                                                    -(scores[sid] or 0)))[:2]

    check_calls = state_strength(graph, shown, available, ('call',), query)
    bindings = state_strength(graph, shown, available, ('argument',), query)
    conflicts = sources.conflicts(starts, assessments)
    if alternate_feedback:
        for sid, (action, _) in starts.items():
            sym = repo.symbols[sid]
            if (action == 'follow_calls' and sym.kind in ('function', 'method') and sym.end in sources.window(sid)
                    and not any(isinstance(node, ast.Call) for node in body_nodes(sources.node(sid)))):
                conflicts.setdefault(sid, []).append('no_direct_call_in_complete_function')
    reroute = state_strength(graph, conflicts, available, ALL_EDGES, query)

    def explore(adaptive):
        selected, tracked, seen_files = [], set(initial_terms), {repo.symbols[sid].path for sid in shown}
        while len(selected) < min(2, len(available)):
            offered = [sid for sid in available if sid not in selected]
            novelty = lambda sid: len((docs[sid] & query) - tracked)
            chosen = max(offered, key=novelty)
            if adaptive:
                new = [sid for sid in offered if repo.symbols[sid].path not in seen_files]
                old = [sid for sid in offered if repo.symbols[sid].path in seen_files]
                coverage = len(tracked & query) / max(1, len(query))
                if coverage < 0.5 and new and max(map(novelty, new)) >= 0.8 * max(map(novelty, offered)):
                    chosen = max(new, key=novelty)
                elif coverage >= 0.5 and old and max(map(novelty, old)) >= 0.8 * max(map(novelty, offered)):
                    chosen = max(old, key=novelty)
            selected.append(chosen)
            tracked.update(docs[chosen])
            seen_files.add(repo.symbols[chosen].path)
        return selected

    overlap_floor = 0.20 if alternate_feedback else 0.35
    deferred = {sid for sid in available if not ((docs[sid] & query) - initial_terms)
                and any(len(docs[sid] & docs[other]) / max(1, len(docs[sid] | docs[other])) >= overlap_floor for other in shown)}
    irreversible = [sid for sid in available if sid not in deferred][:2]
    irreversible = list(dict.fromkeys([*irreversible, *available]))[:2]
    restored = list(irreversible)
    if len(irreversible) == 2:
        first, second = irreversible
        supported = state_strength(graph, [first], deferred - {first}, ALL_EDGES if alternate_feedback else TYPED, query)
        alternative = next((sid for sid in available[:available.index(second)] if supported[sid]), None)
        if alternative is not None:
            restored[1] = alternative

    fixed = moving = available[:2]
    transferred = False
    if len(available) >= 2 and len(covered) >= 2:
        first_need = min(range(len(covered)), key=lambda i: covered[i])
        fixed = sorted(available, key=lambda sid: -allocation.needs[sid][first_need])[:2]
        first = fixed[0]
        updated = [max(old, value) for old, value in zip(covered, allocation.needs[first])]
        second_need = min(range(len(updated)), key=lambda i: updated[i])
        transferred = second_need != first_need and updated[first_need] - covered[first_need] >= 0.20
        moving = [first, max((sid for sid in available if sid != first), key=lambda sid: allocation.needs[sid][second_need])] if transferred else fixed

    selections = {'bm25': available[:2], 'free_novelty': explore(False), '13_explore': explore(True), 'independent_checks': independent,
                  '14_joint_checks': list(pair or independent), 'relevance': relevance_order, '15_uncertain': uncertain,
                  'call_check': weighted_order(check_calls, available), '19_binding': weighted_order(bindings + check_calls, available),
                  '22_reroute': weighted_order(reroute, available), 'irreversible': irreversible, '23_restore': restored,
                  'fixed_allocation': fixed, '24_transfer': moving}
    prompts = {'original': (original, shown), **{name: render([*shown, *selected]) for name, selected in selections.items()}}

    bm25_prompt, bm25_shown = prompts['bm25']
    pairs, notes = source_graph_notes(graph, bm25_shown)
    annotations = {sid: {**assessments.get(sid, {}), 'source_relations': facts} for sid, facts in notes.items() if facts}
    augmented = {**assessments, **annotations}
    flat = render(bm25_shown, augmented)
    stitched = render(reorder_pairs(bm25_shown, pairs), augmented)
    if set(flat[1]) != set(bm25_shown) or set(stitched[1]) != set(bm25_shown):
        flat = stitched = (bm25_prompt, bm25_shown)
    prompts.update(flat_relations=flat, **{'20_stitch': stitched})

    files, file_support = file_variants(repo, scope, cache)
    ranks = rank_variants(base, graph, assessments, conflicts, query)
    return files, admission, candidates, prompts, ranks, {
        'file_support': bool(file_support), 'typed_outside': len(typed), 'deferred': len(deferred),
        'conflicts': conflicts, 'reroute_targets': len(reroute), 'transfer': transferred, 'linked_pairs': len(pairs),
        'usable_bindings': len(bindings), 'assessed_available': sum(probability(v) is not None for v in scores.values()),
    }
