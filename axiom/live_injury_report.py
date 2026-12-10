"""Live official NBA PDF reports, with explicit submission and identity coverage.
Separate from frozen team/prop coefficients. Never infer active from absence.
"""
import datetime as dt
import hashlib
import io
import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
import pandas as pd
import requests
from axiom.live import UTC,ET,schedule
from axiom.live_players import ROSTER,ESPN_ABBR,roster_players

INDEX='https://www.nba.com/players/injury-report'
HOST='ak-static.cms.nba.com'
URL_RE=re.compile(r'https://ak-static\.cms\.nba\.com/referee/injury/Injury-Report_(\d{4}-\d{2}-\d{2})_(\d{2})_(\d{2})(AM|PM)\.pdf',re.I)
TEAMS=dict(zip(
['Atlanta Hawks','Boston Celtics','Brooklyn Nets','Charlotte Hornets','Chicago Bulls','Cleveland Cavaliers','Dallas Mavericks','Denver Nuggets','Detroit Pistons','Golden State Warriors','Houston Rockets','Indiana Pacers','Los Angeles Clippers','Los Angeles Lakers','Memphis Grizzlies','Miami Heat','Milwaukee Bucks','Minnesota Timberwolves','New Orleans Pelicans','New York Knicks','Oklahoma City Thunder','Orlando Magic','Philadelphia 76ers','Phoenix Suns','Portland Trail Blazers','Sacramento Kings','San Antonio Spurs','Toronto Raptors','Utah Jazz','Washington Wizards'],
'ATL BOS BKN CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM MIA MIL MIN NOP NYK OKC ORL PHI PHX POR SAC SAS TOR UTA WAS'.split()))
TEAMS['LA Clippers']='LAC'
STATUS={'out','doubtful','questionable','probable','available'}
OUT=Path('tracking/alpha8')
def name_key(s):
    return ''.join(c for c in unicodedata.normalize('NFKD',str(s)).casefold() if c.isalnum() and not unicodedata.combining(c))
TEAM_KEYS={name_key(k):v for k,v in TEAMS.items()}
def player_key(s):
    # Official report uses surname, given names (including suffix before comma).
    if ',' in s:
        last,first=s.split(',',1);s=first.strip()+' '+last.strip()
    return name_key(s)
def report_time(url):
    m=URL_RE.fullmatch(url)
    if not m:raise ValueError('Unrecognized official report URL')
    day,hour,minute,ampm=m.groups()
    return dt.datetime.strptime(f'{day} {hour}:{minute} {ampm.upper()}','%Y-%m-%d %I:%M %p').replace(tzinfo=ET).astimezone(UTC)
def candidates(html,now):
    urls={m.group(0) for m in URL_RE.finditer(html.replace('\\/','/'))}
    return sorted((u for u in urls if dt.timedelta(0)<=now-report_time(u)<=dt.timedelta(hours=8)),key=report_time,reverse=True)
_SESSION=None
def _session():
    global _SESSION
    if _SESSION is None:
        _SESSION=requests.Session()
        _SESSION.headers.update({'User-Agent':'Mozilla/5.0 (compatible; AXIOM research)'})
    return _SESSION
def request(url):
    r=_session().get(url,timeout=(10,25))
    r.raise_for_status()
    if urlsplit(r.url).hostname not in {'www.nba.com','nba.com',HOST,'site.api.espn.com'}:raise ValueError('Unexpected redirect')
    return r
def parse_cells(rows):
    """Carry merged date, matchup and team cells, never carry between matchups."""
    day=matchup=team=None;out=[]
    for cells in rows:
        if len(cells)!=7:raise ValueError('Unexpected table width')
        d,t,m,tm,player,status,reason=[' '.join(str(v or '').split()) for v in cells]
        if re.fullmatch(r'\d{2}/\d{2}/\d{4}',d):
            new_day=pd.Timestamp(dt.datetime.strptime(d,'%m/%d/%Y').date()).strftime('%Y-%m-%d')
            if day!=new_day:day=new_day;matchup=team=None
        if re.fullmatch(r'[A-Z]{2,4}@[A-Z]{2,4}',m):
            if matchup!=m:matchup=m;team=None
        team_code=TEAMS.get(tm) or TEAM_KEYS.get(name_key(tm))
        if team_code:team=team_code
        elif tm and tm not in ('Team','TEAM'):team=None
        full=' '.join(cells[i] or '' for i in (4,5,6)).upper()
        compact=full.replace(' ','')
        marker='NOTYETSUBMITTED' in compact
        empty='NOINJURIESTOREPORT' in compact
        if status.lower() not in STATUS and not marker and not empty:continue
        if not (day and matchup and team and team in matchup.split('@')):raise ValueError('Unresolved report row context')
        if status.lower() in STATUS and not player:raise ValueError('Missing player name')
        out.append(dict(date=day,matchup=matchup,team=team,player=player,status=status.lower() if not(marker or empty) else ('not_submitted' if marker else 'no_injuries_reported'),reason=reason))
    if not out:raise ValueError('No recognized report rows')
    return out
def parse_pdf(raw,expected):
    import pdfplumber
    rows=[]
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        if not pdf.pages:raise ValueError('Empty report')
        header=pdf.pages[0].extract_text() or ''
        m=re.search(r'Injury Report:\s*(\d{2}/\d{2}/\d{2})\s+(\d{1,2}:\d{2})\s*(AM|PM)',header,re.I)
        if not m:raise ValueError('Missing report header timestamp')
        published=dt.datetime.strptime(' '.join(m.groups()),'%m/%d/%y %I:%M %p').replace(tzinfo=ET).astimezone(UTC)
        if published!=expected:raise ValueError('PDF header/URL timestamp mismatch')
        starts=None
        for page in pdf.pages:
            words=page.extract_words()
            # Column labels locate the actual layout; horizontal ruling identifies row bands.
            heads={}
            for w in words:
                txt=w['text']
                if page.height*.12<w['top']<page.height*.25:
                    for key in ('Matchup','Team','Player','Current','Reason'):
                        if txt==key or txt.startswith(key):heads[key]=w
            if len(heads)==5:
                y=heads['Team']['bottom']
                # First two columns occupy the left 23% of the standard report.
                starts=[0,page.width*.14,heads['Matchup']['x0']-3,heads['Team']['x0']-3,heads['Player']['x0']-3,heads['Current']['x0']-3,heads['Reason']['x0']-3,page.width]
                if any(a>=b for a,b in zip(starts,starts[1:])):raise ValueError('Invalid column layout')
            elif starts is None:
                raise ValueError('Missing PDF table headers')
            else:
                # Continuation pages omit the table header row; start below the page title.
                y=page.height*.11
            lines=sorted({round(float(e['top']),1) for e in page.edges if e.get('orientation')=='h' and e['x1']-e['x0']>=40 and e['x0']>=starts[4]-8 and y<e['top']<page.height*.94})
            bounds=[y+2]
            for line in lines:
                if line-bounds[-1]>2:bounds.append(line)
            if len(bounds)<2:raise ValueError('Missing PDF row dividers')
            for top,bottom in zip(bounds,bounds[1:]):
                cells=[]
                for left,right in zip(starts,starts[1:]):
                    ws=[w for w in words if top<=(w['top']+w['bottom'])/2<bottom and left<=w['x0']<right]
                    cells.append(' '.join(w['text'] for w in sorted(ws,key=lambda w:(round(w['top']/3),w['x0']))))
                if any(cells):rows.append(cells)
    return parse_cells(rows)
def fetch_report(now):
    html=request(INDEX).text
    errors=[]
    for url in candidates(html,now)[:4]:
        try:
            raw=request(url).content
            if not raw.startswith(b'%PDF'):raise ValueError('Not PDF')
            published=report_time(url)
            rows=parse_pdf(raw,published)
            return rows,dict(source_url=url,report_at_utc=published.isoformat(),retrieved_at_utc=dt.datetime.now(UTC).isoformat(),sha256=hashlib.sha256(raw).hexdigest())
        except (ValueError,requests.RequestException) as exc:errors.append(f'{type(exc).__name__}({exc})')
    raise ValueError('No fresh parseable official report: '+','.join(errors))
def resolve(rows,games,rosters,meta):
    records=[];coverage=[]
    for g in games:
        matchup=g['away']+'@'+g['home'];day=str(pd.Timestamp(g['date']).date())
        for team in (g['home'],g['away']):
            rs=[r for r in rows if r['date']==day and r['matchup']==matchup and r['team']==team]
            ids={}
            for pid,n in rosters.get(team,{}).items():ids.setdefault(name_key(n),[]).append(pid)
            state='not_listed' if not rs else 'not_submitted' if any(r['status']=='not_submitted' for r in rs) else 'submitted'
            if any(r['status']=='no_injuries_reported' for r in rs) and any(r['status'] in STATUS for r in rs):state='inconsistent'
            unmapped=0
            for r in rs:
                if r['status'] not in STATUS:continue
                matches=ids.get(player_key(r['player']),[])
                pid=matches[0] if len(matches)==1 else None
                unmapped+=pid is None
                records.append(dict(game_id=g['game_id'],team=team,player=r['player'],player_id=pid,status=r['status'],reason=r['reason'],tipoff_at_utc=g['tipoff'].isoformat(),**meta))
            coverage.append(dict(game_id=g['game_id'],team=team,submission=state,listed_players=sum(r['status'] in STATUS for r in rs),unmatched_players=unmapped,**meta))
    return records,coverage
def collect(games,rosters,now):
    try:
        rows,meta=fetch_report(now)
        records,coverage=resolve(rows,games,rosters,meta)
        return {'status':'captured','records':records,'coverage':coverage,'source':meta}
    except (ValueError,requests.RequestException) as e:
        return {'status':'unavailable','records':[],'coverage':[],'reason':str(e)}
def save(report):
    OUT.mkdir(parents=True,exist_ok=True)
    path=OUT/'injury_report.json'
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(report,indent=2)+'\n');tmp.replace(path)
    # Append snapshots without altering previous pregame predictions.
    if report['status']=='captured':
        from axiom.alpha8_players import append_rows
        append_rows(OUT/'injury_snapshots.csv',report['records'],['game_id','team','player','report_at_utc'])
        append_rows(OUT/'injury_coverage.csv',report['coverage'],['game_id','team','report_at_utc'])
def _fetch_roster(team):
    try:return team,roster_players(request(ROSTER.format(team=ESPN_ABBR.get(team,team).lower())).json())
    except (ValueError,requests.RequestException):return team,{}
def main():
    now=dt.datetime.now(UTC);games=schedule(now);rosters={}
    teams=sorted({g[s] for g in games for s in ('home','away')})
    if teams:
        with ThreadPoolExecutor(max_workers=min(8,len(teams))) as pool:
            rosters=dict(pool.map(_fetch_roster,teams))
    report=collect(games,rosters,now);save(report)
    print(json.dumps({'status':report['status'],'records':len(report['records']),'coverage':len(report['coverage']),'source':report.get('source'),'reason':report.get('reason')}))
if __name__=='__main__':main()
