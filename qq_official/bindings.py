"""Approved rollout policy and separately verified QQ OpenID bindings."""
import json
from pathlib import Path


def load_bindings(directory):
    directory = Path(directory)
    bindings = json.loads((directory/'group-bindings.json').read_text(encoding='utf8'))
    policy_path = directory/'group-allowlist.json'
    if not policy_path.exists():
        return bindings
    approved = json.loads(policy_path.read_text(encoding='utf8'))
    result = {}
    seen = set()
    for gid,row in bindings.items():
        policy = approved.get(gid,{})
        if policy.get('allowed') is not True or policy.get('state')!='active':
            continue
        openid = row.get('group_openid')
        if not isinstance(openid,str) or not openid or openid in seen:
            raise ValueError('Invalid or duplicate verified group binding')
        seen.add(openid)
        result[gid] = {**row, 'official_only': policy.get('official_only', row.get('official_only', False))}
    return result
