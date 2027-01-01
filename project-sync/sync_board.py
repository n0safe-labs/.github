#!/usr/bin/env python3
"""GitHub-native org board sync: routes items to boards and syncs Status from labels, in ONE Actions job.

Replaces the Orca automations `n0safe: board status sync`, `n0safe: board route issue`, `n0safe: board route PR`.
Runs in n0safe-labs/.github with `secrets.PROJECTS_TOKEN` (a token with the `project` scope) because GITHUB_TOKEN
cannot read org projects. Read-only toward issues/PRs; writes only project 3's item fields through GraphQL.

Boards: see boards.json next to this script (17 projects, Status field ids + option ids).
  tickets  : item labels -> Status (in-progress, needs-review, needs-work, needs-you, blocked, verified/closed -> Done)
  roadmap  : epics from their sub-issue children; PRs from labels; merged PR -> Done
  global   : `decision:*` / `status:*` (Orca) and `bot:*` (bots)
Routing:
  - open issue with epic -> repo roadmap board; ticket/verify/doc/rfd -> repo tickets board
  - open PR with needs-review/needs-work/needs-you/blocked -> repo tickets board
  - org:roadmap / org -> Org roadmap; orca:decision|upgrade|fork-sync|decision:* -> Orca; bot:todo -> Orca bots
Idempotent. Exit 0 always; prints a short summary.
"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib_gh import gql, ghj, ORG

HERE = os.path.dirname(os.path.abspath(__file__))
B = json.load(open(os.path.join(HERE, 'boards.json')))
REPO_BOARD = {}
for k, b in B.items():
    if b.get('repo') and b['kind'] in ('tickets', 'roadmap'):
        REPO_BOARD.setdefault(b['repo'], {})[b['kind']] = b

def items(pid):
    out, cur = [], None
    while True:
        after = f', after: "{cur}"' if cur else ''
        d = gql('{node(id:"%s"){... on ProjectV2{items(first:100%s){pageInfo{hasNextPage endCursor} nodes{id content{__typename ... on Issue{number state labels(first:20){nodes{name}} repository{nameWithOwner}} ... on PullRequest{number state labels(first:20){nodes{name}} repository{nameWithOwner}}} fieldValues(first:30){nodes{... on ProjectV2ItemFieldSingleSelectValue{name field{... on ProjectV2SingleSelectField{name}}}}}}}}}}' % (pid, after))
        try: it = d['data']['node']['items']
        except Exception: break
        for n in it['nodes']:
            c = n.get('content') or {}
            num = c.get('number')
            if num is None: continue
            labels = [l['name'] for l in (((c.get('labels') or {}).get('nodes')) or [])]
            vals = {}
            for fv in n['fieldValues']['nodes']:
                fn = (fv.get('field') or {}).get('name')
                if fn: vals[fn] = fv.get('name')
            out.append({'item': n['id'], 'type': c.get('__typename') or 'Issue', 'number': num, 'state': c.get('state'),
                        'labels': labels, 'fields': vals, 'repo': ((c.get('repository') or {}).get('nameWithOwner')),
                        'content_id': c.get('id') if 'id' in c else None})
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

def epic_status(children):
    if not children: return 'Todo'
    if all(s == 'CLOSED' for s, _ in children): return 'Done'
    if any(s != 'CLOSED' and ('in-progress' in ls or 'needs-work' in ls) for s, ls in children): return 'In Progress'
    if any(s != 'CLOSED' and 'needs-review' in ls for s, ls in children): return 'Waiting for review'
    if any(s != 'CLOSED' and 'needs-you' in ls for s, ls in children): return 'Waiting on owner'
    return 'Todo'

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

def sync_board_status(key, b):
    pid = b['id']; kind = b['kind']; opts = b.get('statusOptions') or {}
    field = b.get('statusField')
    its = items(pid)
    muts, epic_cache = [], {}
    for it in its:
        cur = (it.get('fields') or {}).get('Status') or (list(opts.keys())[0] if opts else '')
        if kind == 'tickets':
            want = std_status(it['labels'], it['state'])
        elif kind in ('roadmap', 'global-roadmap'):
            if it['type'] == 'Issue' and 'epic' in it['labels']:
                ck = (it['repo'], it['number'])
                if ck not in epic_cache: epic_cache[ck] = epic_children(it['repo'], it['number'])
                want = epic_status(epic_cache[ck])
            elif it['type'] == 'PullRequest' and it['state'] == 'MERGED':
                want = 'Done'
            else:
                want = std_status(it['labels'], it['state'])
        elif kind == 'global-orca': want = orca_status(it['labels'], it['state'])
        elif kind == 'global-bots': want = bots_status(it['labels'], it['state'])
        else: want = std_status(it['labels'], it['state'])
        if want and cur != want and want in opts:
            muts.append((it['item'], want))
    for k in range(0, len(muts), 20):
        chunk = muts[k:k+20]
        parts = ['f%d: updateProjectV2ItemFieldValue(input:{projectId:"%s", itemId:"%s", fieldId:"%s", value:{singleSelectOptionId:"%s"}}){projectV2Item{id}}' % (j, pid, iid, field, opts[w]) for j, (iid, w) in enumerate(chunk)]
        d = gql('mutation{' + '\n'.join(parts) + '}')
        if (d or {}).get('errors'): print(key, 'status errors', str(d['errors'])[:160])
    return len(muts), len(its)

def repo_open(repo):
    out, page = [], 1
    while True:
        p = ghj(['api', f'repos/{repo}/issues?state=open&per_page=100&page={page}'])
        if not isinstance(p, list) or not p: break
        out += [dict(x, _pr=('pull_request' in x)) for x in p]
        if len(p) < 100: break
        page += 1
    return out

def have_in_project(project_id, content_ids):
    """Which of these issue/PR node ids are already items of the project (batched, no full-board walk)."""
    have = set()
    for k in range(0, len(content_ids), 50):
        chunk = content_ids[k:k+50]
        ids = ','.join('"%s"' % c for c in chunk)
        d = gql('{nodes(ids:[%s]){... on Issue{id projectItems(first:20){nodes{project{id}}}} ... on PullRequest{id projectItems(first:20){nodes{project{id}}}}}}' % ids)
        for n in ((d or {}).get('data') or {}).get('nodes') or []:
            if not n: continue
            if any((pi.get('project') or {}).get('id') == project_id for pi in n['projectItems']['nodes']):
                have.add(n['id'])
    return have

def add_items(pid, additions):
    n = 0
    for k in range(0, len(additions), 20):
        chunk = additions[k:k+20]
        parts = ['a%d: addProjectV2ItemById(input:{projectId:"%s", contentId:"%s"}){item{id}}' % (j, pid, cid) for j, cid in enumerate(chunk)]
        d = gql('mutation{' + '\n'.join(parts) + '}')
        if (d or {}).get('errors'): print(' add errors', str(d['errors'])[:160])
        n += len(chunk)
    return n

def route_all():
    """adds open issues/PRs to their boards and org-labelled items to the global boards; returns added count"""
    total = 0
    for repo, boards in REPO_BOARD.items():
        its = repo_open(repo)
        if not its: continue
        for kind, b in boards.items():
            cand = []
            for x in its:
                labs = {l['name'] for l in x.get('labels', [])}
                if x['_pr']:
                    if kind != 'tickets': continue
                    if not (labs & {'needs-review', 'needs-work', 'needs-you', 'blocked'}): continue
                else:
                    if kind == 'roadmap' and 'epic' not in labs: continue
                    if kind == 'tickets' and not (labs & {'ticket', 'verify', 'doc', 'rfd'}): continue
                cand.append(x)
            if not cand: continue
            have = have_in_project(b['id'], [x['node_id'] for x in cand])
            add = [x['node_id'] for x in cand if x['node_id'] not in have]
            if add:
                total += add_items(b['id'], add); print(f'{b["title"]}: +{len(add)}')
    for repo in REPO_BOARD:
        its = [x for x in repo_open(repo) if not x['_pr']]
        if not its: continue
        targets = {'global-org-roadmap': [], 'global-orca': [], 'global-bots': []}
        for x in its:
            labs = {l['name'] for l in x.get('labels', [])}
            if labs & {'org', 'org:roadmap'}: targets['global-org-roadmap'].append(x)
            if labs & {'orca:decision', 'orca:upgrade', 'orca:fork-sync', 'decision:proposed', 'decision:accepted'}: targets['global-orca'].append(x)
            if labs & {'bot:todo'}: targets['global-bots'].append(x)
        for t, items in targets.items():
            if not items: continue
            have = have_in_project(B[t]['id'], [x['node_id'] for x in items])
            add = [x for x in items if x['node_id'] not in have]
            if add:
                total += add_items(B[t]['id'], [x['node_id'] for x in add]); print(f'{B[t]["title"]}: +{len(add)} ({", ".join(repo.split("/")[1]+"#"+str(x["number"]) for x in add)})')
    return total

def main():
    print('routing...')
    added = route_all()
    print(f'added {added}')
    changed = 0; report = []
    for key, b in B.items():
        if b['kind'] in ('global-orca', 'global-bots') and not b.get('statusOptions'): continue
        ch, n = sync_board_status(key, b)
        changed += ch; report.append(f'{key}:{ch}/{n}')
    print(f'changed {changed} :: ' + ' '.join(report))
    return 0

if __name__ == '__main__':
    sys.exit(main())
