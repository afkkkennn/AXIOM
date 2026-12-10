"""Index official NBA injury report links; select only report times before tipoff."""
import argparse,datetime as dt,hashlib,json,re
from zoneinfo import ZoneInfo
from urllib.parse import urljoin,urlparse
from html.parser import HTMLParser
from pathlib import Path
import requests
ET=ZoneInfo('America/New_York')
PAT=re.compile(r'Injury-Report_(\d{4}-\d{2}-\d{2})_(\d{1,2})_(\d{2})(AM|PM)\.pdf$',re.I)
INDEX_ROOT='https://official.nba.com/'
def season_start_year(now=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    return now.year if now.month>=7 else now.year-1
def candidate_index_urls(now=None):
    current=season_start_year(now)
    slugs=[f'nba-injury-report-{year}-{str(year+1)[-2:]}-season/' for year in (current,current-1)]
    return [urljoin(INDEX_ROOT,slug) for slug in slugs]+['https://www.nba.com/players/injury-report']
class Links(HTMLParser):
    def __init__(self):super().__init__();self.urls=[]
    def handle_starttag(self,tag,attrs):
        if tag=='a':
            url=dict(attrs).get('href')
            if url:self.urls.append(url)
def index_html(html,base_url=None):
    parser=Links();parser.feed(html);rows={}
    base_url=base_url or candidate_index_urls()[0]
    for u in parser.urls:
        try:
            resolved=urljoin(base_url,u)
            q=urlparse(resolved)
            if q.scheme!='https' or q.hostname!='ak-static.cms.nba.com' or q.port not in (None,443) or q.username or q.password:continue
        except ValueError:continue
        m=PAT.fullmatch(q.path.rsplit('/',1)[-1])
        if not m:continue
        day,h,minute,ap=m.groups()
        try:t=dt.datetime.strptime(f'{day} {h}:{minute}{ap.upper()}','%Y-%m-%d %I:%M%p').replace(tzinfo=ET)
        except ValueError:continue
        utc=t.astimezone(dt.timezone.utc).isoformat()
        rows[resolved]=dict(url=resolved,report_time_utc=utc)
    return sorted(rows.values(),key=lambda r:r['report_time_utc'])
def select(rows,tipoff,max_age_hours=36):
    tip=dt.datetime.fromisoformat(tipoff.replace('Z','+00:00'))
    if tip.tzinfo is None:raise ValueError('Timezone required')
    if max_age_hours<=0:raise ValueError('Maximum report age must be positive')
    eligible=[]
    for r in rows:
        report=dt.datetime.fromisoformat(r['report_time_utc'].replace('Z','+00:00'))
        if report.tzinfo is None:raise ValueError('Report time must contain timezone')
        if dt.timedelta(0)<tip-report<=dt.timedelta(hours=max_age_hours):eligible.append(r)
    return max(eligible,key=lambda r:dt.datetime.fromisoformat(r['report_time_utc'].replace('Z','+00:00'))) if eligible else None
def main():
    p=argparse.ArgumentParser();p.add_argument('--tipoff');p.add_argument('--out',default='reports/live/injury_index.json');args=p.parse_args()
    rows=[];attempts=[];urls=candidate_index_urls()
    for url in urls:
        try:
            r=requests.get(url,timeout=(15,60));r.raise_for_status();rows=index_html(r.text,url)
            attempts.append({'url':url,'status':r.status_code,'links':len(rows)})
            if rows:break
        except requests.RequestException as e:attempts.append({'url':url,'error':str(e)})
    if not rows:print('Official index inaccessible or empty; do not infer availability')
    doc={'index_url':urls[0],'retrieved_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'reports':rows,'attempts':attempts,'status':'indexed' if rows else 'blocked_or_empty','note':'Report times parsed from official filenames; game-specific status and report completeness still require inspection. Archive link presence is not proof of historical retrieval time.'}
    if args.tipoff:doc['selected']=select(rows,args.tipoff)
    out=Path(args.out);out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(doc,indent=2));print(f'Indexed {len(rows)} official report links')
if __name__=='__main__':main()
