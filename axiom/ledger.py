"""Process-safe append-only CSV ledgers for prospective forecasts."""
import csv
import datetime as dt
import os
import threading
from contextlib import contextmanager
from pathlib import Path

FIELDS=['forecast_id','created_at_utc','tipoff_at_utc','game_id','model_version','home','away','home_probability','projected_margin','projected_total','data_as_of_utc','notes']
_locks_guard=threading.Lock()
_thread_locks={}

def timestamp(value):
    z=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
    if z.tzinfo is None:raise ValueError('Timezone required')
    return z

def _thread_lock(path):
    key=os.path.normcase(str(path.resolve()))
    with _locks_guard:
        return _thread_locks.setdefault(key,threading.Lock())

@contextmanager
def _append_lock(path):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    lock_dir=path.parent/'.locks'
    lock_dir.mkdir(parents=True,exist_ok=True)
    lock_path=lock_dir/(path.name+'.lock')
    with _thread_lock(lock_path):
        with lock_path.open('a+b') as handle:
            if os.name=='nt':
                import msvcrt
                handle.seek(0,os.SEEK_END)
                if handle.tell()==0:
                    handle.write(b'\0')
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(),msvcrt.LK_LOCK,1)
                try:yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_EX)
                try:yield
                finally:fcntl.flock(handle.fileno(),fcntl.LOCK_UN)

def _read_rows(path,fields):
    if not path.exists() or path.stat().st_size==0:return []
    with path.open(newline='',encoding='utf-8') as handle:
        reader=csv.DictReader(handle)
        if reader.fieldnames!=list(fields):raise ValueError('Ledger header does not match expected fields')
        rows=list(reader)
    ids=set()
    for row in rows:
        if None in row or None in row.values() or not row.get('forecast_id'):raise ValueError('Malformed ledger row')
        if row['forecast_id'] in ids:raise ValueError('Duplicate forecast ID in ledger')
        ids.add(row['forecast_id'])
    return rows

def read_rows(path,fields=FIELDS):
    path=Path(path)
    with _append_lock(path):
        return _read_rows(path,fields)

def _validate(row,now,fields):
    if not row.get('forecast_id'):raise ValueError('Forecast ID is required')
    if set(row)-set(fields):raise ValueError('Forecast row contains unknown fields')
    if not {'created_at_utc','tipoff_at_utc','data_as_of_utc'}.issubset(fields) or not {'tipoff_at_utc','data_as_of_utc'}.issubset(row):raise ValueError('Forecast timestamps are required')
    tip=timestamp(row['tipoff_at_utc'])
    asof=timestamp(row['data_as_of_utc'])
    if row.get('created_at_utc'):timestamp(row['created_at_utc'])
    if now.tzinfo is None:raise ValueError('Timezone required')
    if not asof<=now<tip:raise ValueError('Forecast must be dated before tipoff and after its data cutoff')
    if 'home_probability' in row:
        p=float(row['home_probability'])
        if not 0<p<1:raise ValueError('Home probability must be between zero and one')

def append_many(path,rows,now=None,fields=FIELDS):
    """Validate a batch and append it under one thread/process lock."""
    path=Path(path);fields=list(fields);now=now or dt.datetime.now(dt.timezone.utc)
    batch=[dict(row) for row in rows]
    if not batch:return
    if 'forecast_id' not in fields:raise ValueError('Ledger fields must include forecast_id')
    batch_ids=set()
    for row in batch:
        _validate(row,now,fields)
        if row['forecast_id'] in batch_ids:raise ValueError('Duplicate forecast ID')
        batch_ids.add(row['forecast_id'])
    path.parent.mkdir(parents=True,exist_ok=True)
    with _append_lock(path):
        for row in batch:_validate(row,now,fields)
        existing=_read_rows(path,fields)
        existing_ids={row['forecast_id'] for row in existing}
        if existing_ids & batch_ids:raise ValueError('Duplicate forecast ID')
        first=not path.exists() or path.stat().st_size==0
        with path.open('a',newline='',encoding='utf-8') as handle:
            writer=csv.DictWriter(handle,fieldnames=fields,extrasaction='raise')
            if first:writer.writeheader()
            else:
                with path.open('rb') as current:
                    current.seek(-1,os.SEEK_END)
                    if current.read(1) not in (b'\n',b'\r'):handle.write('\n')
            for row in batch:
                created=row.get('created_at_utc') or now.isoformat()
                timestamp(created)
                writer.writerow({**row,'created_at_utc':created})
            handle.flush()
            os.fsync(handle.fileno())

def append(path,row,now=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    row={**row,'created_at_utc':now.isoformat()}
    append_many(path,[row],now=now)

if __name__=='__main__':
    import argparse,json
    p=argparse.ArgumentParser();p.add_argument('forecast_json');p.add_argument('--ledger',default='tracking/predictions.csv');a=p.parse_args()
    append(a.ledger,json.loads(Path(a.forecast_json).read_text()))
