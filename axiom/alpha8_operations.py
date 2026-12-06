"""Run isolated collection stages independently; preserve health reports and partial successes."""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys

OUT=Path('tracking/alpha8')
STAGES=[
 ('odds',['axiom.odds_provider'],240),
 ('teams',['axiom.live','--shadow','--record','--ledger',str(OUT/'team_predictions.csv'),'--out',str(OUT/'team_run')],900),
 ('settlement',['axiom.alpha8_settle'],480),
 ('players',['axiom.alpha8_players'],1200),
 ('markets',['axiom.market_benchmarks'],120),
]
def timestamp():
    return dt.datetime.now(dt.timezone.utc).isoformat()
def read_json(path):
    if not path.exists():return None
    try:return json.loads(path.read_text())
    except (OSError,ValueError):return None
def run():
    OUT.mkdir(parents=True,exist_ok=True)
    started=timestamp();stages=[]
    for name,args,timeout in STAGES:
        s={'stage':name,'started_at':timestamp()}
        try:
            env=dict(os.environ)
            if name!='odds':env.pop('ODDS_API_KEY',None)
            p=subprocess.run([sys.executable,'-m',*args],timeout=timeout,env=env)
            s.update(status='ok' if p.returncode==0 else 'failed',returncode=p.returncode)
        except subprocess.TimeoutExpired:s.update(status='timeout')
        s['finished_at']=timestamp();stages.append(s)
    report={'started_at':started,'finished_at':timestamp(),'code_revision':os.environ.get('AXIOM_CHECKOUT_SHA'),
            'stages':stages,'odds':read_json(OUT/'odds_collection.json'),
            'team_performance':read_json(OUT/'team_performance.json'),
            'player_run':read_json(OUT/'player_run.json'),
            'prop_performance':read_json(OUT/'prop_performance.json'),
            'rotation_performance':read_json(OUT/'rotation_performance.json'),
            'market_benchmarks':read_json(OUT/'market_benchmarks.json')}
    report['status']='completed' if all(s['status']=='ok' for s in stages) else 'partial_failure'
    (OUT/'operational_health.json').write_text(json.dumps(report,indent=2)+'\n')
    # The caller persists partial results before reporting failures.
    return 0 if report['status']=='completed' else 1
if __name__=='__main__':sys.exit(run())
