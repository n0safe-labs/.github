#!/usr/bin/env python3
"""Route new issues/PRs to the right board and keep the org global boards fed.

- every open issue labelled epic / ticket / verify / doc / rfd in a n0safe-labs repo is added to that repo's
  tickets board (ticket/verify/doc/rfd) or roadmap board (epic); every open PR labelled needs-review/needs-work/
  needs-you/blocked goes to the repo's tickets board.
- an issue/PR labelled `org` (or in the global boards already) is also added to:
      Org roadmap — n0safe-labs   (label org:roadmap | horizon:now|next|later)
      Orca — decisions & upgrades (label orca:decision | orca:upgrade | orca:fork-sync; decision:proposed etc.)
      Orca bots — todo            (label bot:todo)
- every bot item in Orca's `bot item list` that is open (planned/waiting/needs-you/in progress) is mirrored as an issue?
  no: the bot items board is filled by bots via `bot_item_publish`.
Idempotent: only adds missing items (existing item id detected from project items page).
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib_gh import gql, ghj, ORG

HERE = os.path.dirname(os.path.abspath(__file__))
B = json.load(open(os.path.join(HERE, 'boards.json')))
REPO_BOARD = {}
for k, b in B.items():
    if b.get('repo') and b['kind'] in ('tickets', 'roadmap'):
        REPO_BOARD.setdefault(b['repo'], {})[b['kind']] = b

def repo_open(repo):
    out = []
    page = 1
    while True:
        p = ghj(['api', f'repos/{repo}/issues?state=open&per_page=100&page={page}'])
        if not isinstance(p, list) or not p: break
        out += [dict(x, _pr=('pull_request' in x)) for x in p]
        if len(p) < 100: break
        page += 1
    return out

def existing_names(bid):
    """item content ids already in a project"""
    ids = set(); cur = None
    while True:
        after = f', after: "{cur}"' if cur else ''
        d = gql('{node(id:"%s"){... on ProjectV2{items(first:100%s){pageInfo{hasNextPage endCursor} nodes{content{... on Issue{id number} ... on PullRequest{id number}}}}}}}' % (bid, after))
        try: it = d['data']['node']['items']
        except Exception: break
        for n in it['nodes']:
            c = n.get('content') or {}
            if c.get('id'): ids.add(c['id'])
        if not it['pageInfo']['hasNextPage']: break
        cur = it['pageInfo']['endCursor']
    return ids

def add_items(pid, additions):
    """additions: list of (content_id, name)"""
    n = 0
    for k in range(0, len(additions), 20):
        chunk = additions[k:k+20]
        parts = ['a%d: addProjectV2ItemById(input:{projectId:"%s", contentId:"%s"}){item{id}}' % (j, pid, cid) for j, (cid, nm) in enumerate(chunk)]
        d = gql('mutation{'+'\n'.join(parts)+'}')
        if (d or {}).get('errors'):
            print(' add errors', str(d['errors'])[:160])
        n += len(chunk)
    return n

def route_all():
    total = 0
    for repo, boards in REPO_BOARD.items():
        items = repo_open(repo)
        if not items: continue
        for kind, b in boards.items():
            have = existing_names(b['id'])
            add = []
            for x in items:
                labs = {l['name'] for l in x.get('labels', [])}
                if x['_pr']:
                    if kind != 'tickets': continue
                    if not (labs & {'needs-review', 'needs-work', 'needs-you', 'blocked'}): continue
                else:
                    if kind == 'roadmap' and 'epic' not in labs: continue
                    if kind == 'tickets' and not (labs & {'ticket', 'verify', 'doc', 'rfd'}): continue
                if x['node_id'] not in have:
                    add.append((x['node_id'], f'{repo}#{x["number"]}'))
            if add:
                total += add_items(b['id'], add); print(f'{b["title"]}: +{len(add)}')
    # global routing
    for repo in REPO_BOARD:
        for x in repo_open(repo):
            if x['_pr']: continue
            labs = {l['name'] for l in x.get('labels', [])}
            if 'org' in labs or labs & {'org:roadmap', 'orca:decision', 'orca:upgrade', 'orca:fork-sync', 'bot:todo'}:
                targets = []
                if labs & {'org', 'org:roadmap'}: targets.append('global-org-roadmap')
                if labs & {'orca:decision', 'orca:upgrade', 'orca:fork-sync', 'decision:proposed', 'decision:accepted'}: targets.append('global-orca')
                if labs & {'bot:todo'}: targets.append('global-bots')
                for t in targets:
                    have = existing_names(B[t]['id'])
                    if x['node_id'] not in have:
                        total += add_items(B[t]['id'], [(x['node_id'], x['title'])]); print(f'{B[t]["title"]}: +1 ({repo}#{x["number"]})')
    return total

if __name__ == '__main__':
    ch = route_all()
    with open(os.path.join(HERE, 'route.log'), 'a') as f:
        import time; f.write(time.strftime('%Y-%m-%d %H:%M:%S') + f' added={ch}\n')
    print('added', ch)
