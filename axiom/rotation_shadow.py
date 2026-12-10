"""Experimental rotation and injury scenarios; never infer a healthy roster."""
import numpy as np
import pandas as pd
from axiom.rotation import redistribute, scenario_margin

STATUS_PROB={'out':0.,'doubtful':.05,'questionable':.55,'probable':.93,'available':.98}

def rotation_inputs(history, roster, team, date):
    """Past games only; roster is a verified point-in-time ID collection."""
    p=history[(history.Date<pd.Timestamp(date)) & (history.Team==team)].copy()
    days=sorted(p.Date.unique())[-10:]
    if len(days)<5:raise ValueError('Insufficient team games')
    p=p[p.Date.isin(days)]
    p['pid']=p['Player ID'].astype(str).str.replace(r'\.0$','',regex=True)
    minutes={}; caps={}; impact={}; appearance={}
    for pid in map(str,roster):
        q=p[p.pid==pid].sort_values('Date')
        if len(q)<2:continue
        vals=q.groupby('Date').Min.sum().reindex(days,fill_value=0).to_numpy(float)
        if not np.isfinite(vals).all() or (vals<0).any():raise ValueError('Bad historical minutes')
        active=vals>0
        if not active.any():continue
        w=.9**np.arange(len(vals)-1,-1,-1)
        conditional=float(np.dot(vals[active],w[active])/w[active].sum())
        prob=float((np.dot(active,w)+1)/(w.sum()+2))
        minutes[pid]=conditional*prob
        appearance[pid]=prob
        caps[pid]=min(48.,max(conditional+8.,float(np.max(vals))+3.))
        # Shrunk production proxy; not a causal plus/minus coefficient.
        impact[pid]=float((q.Pts.sum()+.7*q.AST.sum()+.25*q.REB.sum()+80)/(q.Min.sum()+160)-.5)*48
    if not minutes or sum(caps.values())<240:raise ValueError('Incomplete eligible rotation')
    total=sum(minutes.values())
    baseline={k:min(caps[k],240*v/total) for k,v in minutes.items()}
    # Normalize under caps using water filling.
    baseline=_allocate(baseline,caps)
    return baseline,caps,impact,appearance

def _allocate(target,caps):
    names=list(target)
    z=np.array([target[k] for k in names],float)
    c=np.array([caps[k] for k in names],float)
    if not np.isfinite(z).all() or (z<0).any() or c.sum()<240-1e-8:raise ValueError('Insufficient eligible capacity')
    z=np.minimum(z,c)
    if z.sum()>240:z*=240/z.sum()
    for _ in range(len(names)+2):
        need=240-z.sum()
        if need<1e-8:break
        room=c-z; w=np.where(room>1e-8,np.maximum(z,1.),0.)
        if w.sum()==0:raise ValueError('No replacement capacity')
        z+=np.minimum(room,need*w/w.sum())
    if not np.isclose(z.sum(),240):raise ValueError('Rotation not normalized')
    return dict(zip(names,map(float,z)))

def simulate_rotation(baseline,caps,impact,statuses,appearance,n=1000,seed=81):
    """Draw availability scenarios. Unknown statuses use historical participation,
    never an assumed confirmed active status. Infeasible scenarios are counted."""
    if not set(statuses)<=set(baseline):raise ValueError('Unmatched status identity')
    if any(str(v).lower() not in STATUS_PROB for v in statuses.values()):raise ValueError('Unknown injury status')
    rng=np.random.default_rng(seed);names=list(baseline);rows=[];effects=[];failed=0
    probs={k:STATUS_PROB[str(statuses[k]).lower()] if k in statuses else appearance[k] for k in names}
    for _ in range(n):
        absent={k for k in names if rng.random()>=probs[k]}
        try:z=redistribute(baseline,absent,caps=caps)
        except ValueError:failed+=1;continue
        rows.append([z[k] for k in names]);effects.append(scenario_margin(baseline,z,impact))
    if not rows or failed/n>.20:raise ValueError('Rotation scenarios have inadequate coverage')
    a=np.array(rows)
    return {'players':{k:{'expected_minutes':float(a[:,i].mean()),'appearance_probability_model':probs[k],
                          'scenario_appearance_rate':float((a[:,i]>0).mean()),
                          'conditional_minutes':float(a[a[:,i]>0,i].mean()) if (a[:,i]>0).any() else None,
                          'minutes_p10':float(np.quantile(a[:,i],.1)),'minutes_p90':float(np.quantile(a[:,i],.9)),
                          'status':statuses.get(k,'UNVERIFIED')} for i,k in enumerate(names)},
            'margin_proxy_mean':float(np.mean(effects)),'scenario_count':len(rows),'infeasible_count':failed,
            'warning':'Experimental production proxy; availability assumptions not prospectively validated'}
