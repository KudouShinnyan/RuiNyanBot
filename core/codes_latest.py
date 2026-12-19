#!/usr/bin/env python3
"""Latest codes for a QQ group, reading local routing+state files (data/codes_routing.json, data/codes_state.json).
Usage: codes_latest.py <group_id|all> [game]

Unknown group returns {"__unknown_group__": true} instead of dumping all
games. No source-trust filter: whoever writes the state file vets codes first.
"""
import json, os, sys, time, datetime
BASE=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),'data')
def _load(name, default):
    try:
        return json.load(open(os.path.join(BASE,name),encoding='utf-8'))
    except Exception:
        return default
routing=_load('codes_routing.json',{'groups':[]})
state=_load('codes_state.json',{'pushed':{}})
NAMES={'genshin':'原神','starrail':'崩坏：星穹铁道','wujin':'无尽冬日','hanshuang':'寒霜启示录'}
target=sys.argv[1] if len(sys.argv)>1 else 'all'
only=sys.argv[2] if len(sys.argv)>2 else None
games=None
if target!='all':
    for g in routing['groups']:
        if g.get('group_id')==target:
            games=list(g['games']); break
    if games is None:
        print(json.dumps({'__unknown_group__': True}, ensure_ascii=False)); sys.exit(0)
else:
    games=['genshin','starrail','wujin','hanshuang']
if only:
    if only not in NAMES:
        print(json.dumps({'__bad_game__': only}, ensure_ascii=False)); sys.exit(0)
    games=[only]
now=time.time(); today=datetime.date.today().isoformat()
out={}
for game in games:
    rows=[]; seen=set()
    for rec in state.get('pushed',{}).values():
        if rec.get('game')!=game: continue
        if rec.get('status') not in ('pushed','active'): continue
        code=rec.get('code_raw')
        if not code or code in seen: continue
        exp=rec.get('expiry')
        if exp and exp<today: continue
        seen_at=rec.get('last_seen_at') or rec.get('at') or 0
        if now-seen_at>7*86400: continue
        seen.add(code)
        rows.append({'code':code,'expiry':exp,'channel':rec.get('channel'),
                     'last_seen':datetime.datetime.fromtimestamp(seen_at).strftime('%m-%d %H:%M')})
    rows.sort(key=lambda r:r['last_seen'],reverse=True)
    out[NAMES[game]]=rows[:6]
print(json.dumps(out,ensure_ascii=False,indent=1))
