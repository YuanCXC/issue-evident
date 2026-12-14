"""Integrity/attribution only. No alternative ranking, cost subset or threshold search."""
from pathlib import Path
from collections import Counter
import json
import sys

def check(root):
    dataset=json.loads((root/'structure.json').read_bytes())
    table=json.loads((root/'summary.json').read_bytes())
    counters=Counter()
    counts=[]
    for i,group in enumerate(dataset):
        arms=group['arms']
        n=group['versions']
        accepted=declined=changed=0
        for j in range(n):
            rows={k:Counter(v[j]['counts']) for k,v in arms.items()}
            old,new,simple,any_hit,all_ast,chosen=[rows[x] for x in
                                               ('drift','blocks','switch','any','gated_ast','lazy')]
            if j==0:
                for active in (simple,any_hit,all_ast,chosen):
                    for k in ('file_fsync','history_file_hits','ast_calls','ast_bytes','confirmed_blocks','word_slots','tf_built','auxiliary_bytes','certified_out'):
                        assert active[k]==old[k]
                counters['cold_certificate_bytes_new']+=new['auxiliary_bytes']
                counters['cold_certificate_bytes_full']+=chosen['auxiliary_bytes']
                continue
            if j==1:
                assert not chosen['matched_files'] and not chosen['confirmed_blocks']
            assert chosen['matched_files']==chosen['accept_files']+chosen['decline_files']
            assert any_hit['accept_files']==any_hit['matched_files'] and not any_hit['decline_files']
            assert chosen['accept_files']>=chosen['boundary_fallback']
            accepted+=chosen['accept_files']
            declined+=chosen['decline_files']
            changed+=int(chosen['decline_files']>0)
            for key in ('matched_files','history_file_hits','history_file_bytes','auxiliary_bytes',
                        'prior_slots','active_sha_slots','retained_history_entries','evicted_old_files'):
                if chosen[key]!=any_hit[key]:
                    counters['any_difference_'+key]+=1
                if chosen[key]!=all_ast[key]:
                    counters['ast_difference_'+key]+=1
            for key in ('accept_files','decline_files','boundary_fallback','block_function_uses','confirmed_blocks','relocated_rows'):
                if chosen[key]!=all_ast[key]:
                    counters['ast_difference_'+key]+=1
            for key in ('accept_files','decline_files','matched_files','boundary_fallback'):
                counters[key]+=chosen[key]
            counters['steps_with_both']+=int(chosen['accept_files']>0 and chosen['decline_files']>0)
            counters['steps_without_matches']+=int(chosen['matched_files']==0)
            counters['steps_without_skip']+=int(chosen['confirmed_blocks']==0)
            counters['steps_with_decline']+=int(chosen['decline_files']>0)
            counters['steps_with_accept']+=int(chosen['accept_files']>0)
            counters['steps_with_skip']+=int(chosen['confirmed_blocks']>0)
            counters['saved_ast_bytes_vs_all_ast']+=all_ast['ast_bytes']-chosen['ast_bytes']
            counters['extra_ast_bytes_vs_any']+=chosen['ast_bytes']-any_hit['ast_bytes']
        counts.append(dict(group=i,versions=n,accept=accepted,decline=declined,steps_with_decline=changed))
    for k in ('accept_files','decline_files','matched_files','boundary_fallback'):
        assert counters[k]==table['aggregate']['warm']['lazy']['counts'].get(k,0)
    return dict(activation=counters,by_group=counts)
if __name__=='__main__':
    print(json.dumps(check(Path(sys.argv[1])),indent=2,sort_keys=True))

