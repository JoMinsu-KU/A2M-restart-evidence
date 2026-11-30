"""Export de-identified decision records from the study's archived scores. Run from the parent of A2M_DI."""
from pathlib import Path
import csv
import hashlib
import json

source = Path('A2M_DI')
out = Path(__file__).parent
def read_lines(path):
    with path.open('rb') as f:
        return [json.loads(raw) for raw in f]
def save_selected(filename, records, fields, aliases=None):
    aliases = aliases or {}
    columns = [aliases.get(name, name) for name in fields]
    with (out / filename).open('w', newline='', encoding='utf8') as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for r in records:
            writer.writerow({aliases.get(k,k):r[k] for k in fields})

core = read_lines(source / 'analysis/main/scores.jsonl')
assert len({r['run'] for r in core}) == len(core) == 5760
save_selected('autonomous_action_rows.csv', core,
    ('run','base','variant','model','policy','repeat','eligible','resolvable','action','dcr','qdec','wrong_resume','checkpoint_hash'),
    {'policy':'presentation','dcr':'decision_code','qdec':'evidence_qualified','wrong_resume':'wrong_restart'})
scale = read_lines(source / 'analysis/scale_control/scores.jsonl')
scale14 = [r for r in scale if r['comparison_model']=='Qwen-14B']
assert len({r['run'] for r in scale14}) == len(scale14) == 240
save_selected('scale14_action_rows.csv', scale14, ('run','base','variant','policy','eligible','fork','action','checkpoint_hash'), {'policy':'presentation'})
attempts = read_lines(source / 'logs/main-attempts.jsonl')
assert len(attempts) == 6057
save_selected('autonomous_attempts.csv',attempts,('run','status','started','finished','protocol'))
params = json.loads((source / 'protocols/main_rescue.json').read_bytes())
manifest = {'first_core_attempt_utc_epoch':min(a['started'] for a in attempts),'first_fork_attempt_utc_epoch':min(a['started'] for a in read_lines(source/'logs/main_rescue-attempts.jsonl')),'pinned_primary_py_sha256':params['code_sha256']['tools/primary.py'],'main_rescue_protocol_canonical_sha256':hashlib.sha256(json.dumps(params,sort_keys=True,separators=(',',':')).encode()).hexdigest(),'interruption_reasons':dict(__import__('collections').Counter(a['detail'] for a in attempts if a['status']=='infrastructure_interruption'))}
(out/'protocol_and_attempts.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf8')

