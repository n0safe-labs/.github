"""Shared gh helpers for delivery-ops scripts (durable: lives in bot home, not /tmp)."""
import json, subprocess, time

def gql(q, retries=5):
    last = ''
    for a in range(retries):
        p = subprocess.run(['gh', 'api', 'graphql', '--input', '-'], input=json.dumps({'query': q}),
                           capture_output=True, text=True)
        try:
            d = json.loads(p.stdout) if p.stdout.strip() else None
        except Exception:
            d = None
        if d is not None and d.get('data') and not d.get('errors'):
            return d
        last = (p.stderr or '') + ' ' + (p.stdout or '')[:200]
        if p.returncode != 0 or (d is None) or any(
                k in last.lower() for k in ('rate limit', 'secondary', 'timeout', 'timed out')):
            time.sleep(5 * (a + 1))
            continue
        return d or {'errors': [{'message': last[:200]}]}
    return d or {'errors': [{'message': last[:200]}]}

def gh(args, input=None):
    p = subprocess.run(['gh'] + args, input=input, capture_output=True, text=True)
    return p

def ghj(args, input=None, retries=3):
    for a in range(retries):
        p = gh(args, input)
        if p.returncode == 0:
            try:
                return json.loads(p.stdout) if p.stdout.strip() else {}
            except Exception:
                return {}
        time.sleep(2 * (a + 1))
    return {}

ORG = 'n0safe-labs'
