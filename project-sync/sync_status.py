#!/usr/bin/env python3
"""Sync every org board's Status from GitHub labels/state — works for all n0safe-labs repos.

Reads boards.json (written by setup_org_boards.py):
  tickets / roadmap / global-roadmap boards (project 1 schema):
      Todo | In Progress | Waiting for review | Needs changes | Waiting on owner | Blocked | Done
      -> tickets: from the item's state labels (in-progress, needs-review, needs-work, needs-you, blocked, verified/closed)
      -> roadmap: epics (label epic) from their sub-issue children's labels; PRs from their labels/state; plain issues from labels
  global-orca board: Proposed | Accepted | In progress | Shipped | Rejected | Parked
      -> from labels decision:proposed|accepted|rejected, status:in-progress|shipped, upgrade, fork-sync...
  global-bots board: Planned | In progress | Waiting | Needs you | Blocked | Done
      -> from labels bot:planned|in-progress|waiting|needs-you|blocked|done
Idempotent: writes only changed values; prints changed=N. Exit 0 always.
"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib_gh import gql, ghj

HERE = os.path.dirname(os.path.abspath(__file__))
BOARDS = json.load(open(os.path.join(HERE, 'boards.json')))

STD = ['Todo', 'In Progress', 'Waiting for review', 'Needs changes', 'Waiting on owner', 'Blocked', 'Done']
ORCA_ST = ['Proposed', 'Accepted', 'In progress', 'Shipped', 'Rejected', 'Parked']
BOTS_ST = ['Planned', 'In progress', 'Waiting', 'Needs you', 'Blocked', 'Done']

def items(pid):
    out, cur = [], None
    while True:
        after = f', after: "{cur}"' if cur else ''
        d = gql('{node(id:"%s"){... on ProjectV2{items(first:100%s){pageInfo{hasNextPage endCursor} nodes{id content{__typename ... on Issue{number state labels(first:20){nodes{name}} repository{nameWithOwner}} ... on PullRequest{number state labels(first:20){nodes{name}} repository{nameWithOwner}}} fieldValues(first:30){nodes{... on ProjectV2ItemFieldSingleSelectValue{name field{... on ProjectV2SingleSelectField{name}}}}}}}}}}' % (pid, after))
        try:
            it = d['data']['node']['items']
        except Exception:
            break
        for n in it['nodes']:
            c = n.get('content') or {}
            num = c.get('number')
            if num is None: continue
            labels = [l['name'] for l in (((c.get('labels') or {}).get('nodes')) or [])]
            state = c.get('state')
            typ = c.get('__typename') or 'Issue'
            vals = {}
            for fv in n['fieldValues']['nodes']:
                fn = (fv.get('field') or {}).get('name')
                if fn: vals[fn] = fv.get('name')
            out.append({'item': n['id'], 'type': typ, 'number': num, 'state': state, 'labels': labels, 'fields': vals,
                        'repo': ((c.get('repository') or {}).get('nameWithOwner'))})
        if not it['pageInfo']['hasNextPage']: break
        cur = it['pageInfo']['endCursor']
    return out

def std_status(labels, state):
    if state == 'CLOSED': return 'Done'
    if 'verified' in labels: return 'Done'
    if 'blocked' in labels: return 'Blocked'
    if 'needs-you' in labels: return 'Waiting on owner'
    if 'needs-work' in labels: return 'Needs changes'
    if 'needs-review' in labels: return 'Waiting for review'
    if 'in-progress' in labels: return 'In Progress'
    return 'Todo'

def epic_status(children):
    if not children: return None
    if all(s == 'CLOSED' for s, _ in children): return 'Done'
    if any(s != 'CLOSED' and ('in-progress' in ls or 'needs-work' in ls) for s, ls in children): return 'In Progress'
    if any(s != 'CLOSED' and 'needs-review' in ls for s, ls in children): return 'Waiting for review'
    if any(s != 'CLOSED' and 'needs-you' in ls for s, ls in children): return 'Waiting on owner'
    return 'Todo'

def epic_children(repo, number):
    got, cur = [], None
    rname = repo.split('/')[1]
    while True:
        after = f', after: "{cur}"' if cur else ''
        d = gql('{repository(owner:"n0safe-labs",name:"%s"){issue(number:%d){subIssues(first:100%s){pageInfo{hasNextPage endCursor} nodes{state labels(first:20){nodes{name}}}}}}}' % (rname, number, after))
        try: si = d['data']['repository']['issue']['subIssues']
        except Exception: break
        got += [(n['state'], [l['name'] for l in n['labels']['nodes']]) for n in si['nodes']]
        if not si['pageInfo']['hasNextPage']: break
        cur = si['pageInfo']['endCursor']
    return got

def orca_status(labels, state):
    if 'decision:proposed' in labels: return 'Proposed'
    if 'decision:accepted' in labels: return 'Accepted'
    if 'decision:rejected' in labels: return 'Rejected'
    if 'decision:parked' in labels: return 'Parked'
    if 'status:shipped' in labels: return 'Shipped'
    if 'status:in-progress' in labels: return 'In progress'
    if state == 'CLOSED': return 'Shipped'
    return 'Proposed'

def bots_status(labels, state):
    if state == 'CLOSED': return 'Done'
    for l, s in (('bot:needs-you','Needs you'), ('bot:blocked','Blocked'), ('bot:waiting','Waiting'), ('bot:in-progress','In progress'), ('bot:done','Done'), ('bot:planned','Planned')):
        if l in labels: return s
    if 'needs-you' in labels: return 'Needs you'
    if 'in-progress' in labels: return 'In progress'
    return 'Planned'

def sync_board(key, b):
    pid = b['id']; kind = b['kind']; opts = b.get('statusOptions') or {}
    field = b.get('statusField') or next(iter(opts), None)
    its = items(pid)
    muts = []
    epic_cache = {}
    for it in its:
        cur = (it.get('fields') or {}).get('Status') or (list(opts.keys())[0] if opts else '')
        if kind in ('tickets',):
            want = std_status(it['labels'], it['state'])
        elif kind in ('roadmap', 'global-roadmap'):
            if it['type'] == 'Issue' and 'epic' in it['labels']:
                ck = (it['repo'], it['number'])
                if ck not in epic_cache: epic_cache[ck] = epic_children(it['repo'], it['number'])
                want = epic_status(epic_cache[ck]) or 'Todo'
            elif it['type'] == 'PullRequest' and it['state'] == 'MERGED':
                want = 'Done'
            else:
                want = std_status(it['labels'], it['state'])
        elif kind == 'global-orca':
            want = orca_status(it['labels'], it['state'])
        elif kind == 'global-bots':
            want = bots_status(it['labels'], it['state'])
        else:
            want = std_status(it['labels'], it['state'])
        if want and cur != want and want in opts:
            muts.append((it['item'], want))
    muts.sort(key=lambda m: m[1])
    for k in range(0, len(muts), 20):
        chunk = muts[k:k+20]
        # mutations on the project share projectId; group by field id
        parts = []
        for j, (iid, w) in enumerate(chunk):
            parts.append('f%d: updateProjectV2ItemFieldValue(input:{projectId:"%s", itemId:"%s", fieldId:"%s", value:{singleSelectOptionId:"%s"}}){projectV2Item{id}}' % (j, pid, iid, field, opts[w]))
        d = gql('mutation{'+'\n'.join(parts)+'}')
        if (d or {}).get('errors'): print(key, 'errors', str(d['errors'])[:160])
    return len(muts), len(its)

def main():
    total_changed = 0; report = []
    for key, b in BOARDS.items():
        if b['kind'] in ('global-orca', 'global-bots') and not b.get('statusOptions'): continue
        ch, n = sync_board(key, b)
        total_changed += ch
        report.append(f'{key}: {ch}/{n}')
    with open(os.path.join(HERE, 'sync_status.log'), 'a') as f:
        f.write(time.strftime('%Y-%m-%d %H:%M:%S') + ' changed=%d ' % total_changed + ' '.join(report) + '\n')
    print('changed=%d' % total_changed)
    print(' '.join(report))
    return 0

if __name__ == '__main__':
    sys.exit(main())
