"""Standard library only. The default path reads reduced public records; no API calls, downloads or package installs."""
import json,hashlib,sys,pathlib,subprocess,os
R=pathlib.Path(__file__).resolve().parent
M=R/'SHA256SUMS'
if not __debug__:raise SystemExit('Do not run with -O')
def verify():
 if M.is_file():
  for l in M.read_text(encoding='utf8').splitlines():
   h,n=l.split('  ',1);p=R/n
   if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=h:raise ValueError('Hash mismatch: '+n)
verify()
for script in ['audit_core.py','control_text.py','control_bound.py','audit_runs.py','audit_terminal.py','audit_extra.py']:
 r=subprocess.run([sys.executable,'-X','utf8','-B',script],cwd=R,stdout=subprocess.PIPE)
 r.check_returncode();print('verified:',script)
def read(name):return json.loads((R/name).read_bytes())
c=read('candidate_recomputed.json')
print('Candidates: baseline, A, B, text with abstention:',read('baseline.json')['candidate']['hits'],c['A']['all']['scores']['full']['hits'],c['B']['all']['scores']['full']['hits'],read('control_results.json')['candidate_metrics']['text_abstain']['hits'])
z=read('terminal_recomputed.json')
for group in ('all','transfer','minus_prior_22835'):
 print(group,{a:z[group]['scores'][a]['hits'] for a in ['original','full','no_context','broad_top10','broad_no_context','solo_context']},z[group]['posthoc_opportunities'])
for n,b in [('workflow','minus_veto'),('w2','minus_link')]:
 d=read(n+'_recomputed.json')['all']['scores']
 print(n,'full vs ablation',d['full']['hits'],d[b]['hits'])
print('OK: no new experimental inference requests.')
