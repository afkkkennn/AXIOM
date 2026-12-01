"""Append pre-tip-off forecasts, never use this module to backfill live records."""
import argparse,csv,datetime as dt,json,math,os,tempfile
from pathlib import Path
FIELDS=['forecast_id','created_at_utc','tipoff_at_utc','game_id','model_version','home','away','home_probability','projected_margin','projected_total','data_as_of_utc','notes']
def timestamp(x):
    z=dt.datetime.fromisoformat(x.replace('Z','+00:00'))
    if z.tzinfo is None:raise ValueError('Timezone required')
    return z

def append(path,row,now=None):
    now=now or dt.datetime.now(dt.timezone.utc);tip=timestamp(row['tipoff_at_utc']);asof=timestamp(row['data_as_of_utc']);p=float(row['home_probability'])
    if not 0<p<1 or not asof<=now<tip:raise ValueError('Forecast must be dated before tipoff and after its data cutoff')
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        with path.open(newline='') as f:
            if any(r['forecast_id']==row['forecast_id'] for r in csv.DictReader(f)):raise ValueError('Duplicate forecast ID')
    first=not path.exists() or path.stat().st_size==0
    with path.open('a',newline='') as f:
        w=csv.DictWriter(f,fieldnames=FIELDS);w.writeheader() if first else None;w.writerow({**row,'created_at_utc':now.isoformat()})
def append_many(path, rows, now=None):
    """Atomically append an entire matched batch. Single-writer use only."""
    now=now or dt.datetime.now(dt.timezone.utc)
    rows=list(rows)
    if not rows:return
    ids=[r['forecast_id'] for r in rows]
    if len(set(ids))!=len(ids):raise ValueError('Duplicate batch ID')
    for row in rows:
        tip=timestamp(row['tipoff_at_utc']);asof=timestamp(row['data_as_of_utc'])
        p=float(row['home_probability'])
        if not 0<p<1 or not asof<=now<tip:raise ValueError('Invalid forecast cutoff or probability')
        if not all(math.isfinite(float(row[k])) for k in ['projected_margin','projected_total']):raise ValueError('Invalid projection')
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    old=path.read_bytes() if path.exists() else b''
    if old:
        with path.open(newline='') as f:
            reader=csv.DictReader(f)
            if reader.fieldnames!=FIELDS:raise ValueError('Unexpected ledger schema')
            if any(r['forecast_id'] in ids for r in reader):raise ValueError('Duplicate forecast ID')
        if not old.endswith(b'\\n'):raise ValueError('Incomplete ledger row')
    fd,temp=tempfile.mkstemp(dir=path.parent,prefix=path.name+'.')
    try:
        with os.fdopen(fd,'wb') as f:f.write(old)
        with open(temp,'a',newline='') as f:
            w=csv.DictWriter(f,fieldnames=FIELDS)
            if not old:w.writeheader()
            w.writerows([{**r,'created_at_utc':now.isoformat()} for r in rows])
            f.flush();os.fsync(f.fileno())
        os.replace(temp,path)
    finally:
        if os.path.exists(temp):os.unlink(temp)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('forecast_json');p.add_argument('--ledger',default='tracking/predictions.csv');a=p.parse_args();append(a.ledger,json.loads(Path(a.forecast_json).read_text()))
