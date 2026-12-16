"""Compare every published Gold row and serving row with independent Silver reduction."""
import sys
from pathlib import Path


def inside():
    import json,os
    from collections import defaultdict
    from datetime import datetime,timezone
    import psycopg
    from psycopg.rows import dict_row
    from lake import Lake
    l=Lake(); stage=l.get('state/gold.json'); m=l.get('manifests/latest.json')
    a=l.read('silver/accounts',stage['silver']['accounts']).to_pylist()
    o=l.read('silver/orders',stage['silver']['orders']).to_pylist()
    r=l.read('silver/credit_requests',stage['silver']['credit_requests']).to_pylist()
    expected={x['id']:{'account_id':x['id'],'display_name':x['display_name'],'region':x['region'],'credit_vnd':x['credit_vnd'],'confirmed_orders':0,'confirmed_total_vnd':0,'open_requests':0} for x in a}
    for x in o:
     if x['status'] in ('confirmed','paid'):
      v=expected[x['account_id']];v['confirmed_orders']+=1;v['confirmed_total_vnd']+=x['amount_vnd']
    for x in r:
     if x['status']=='submitted':expected[x['account_id']]['open_requests']+=1
    gold={x['account_id']:x for x in l.read('gold/account_facts',m['gold_version']).to_pylist()}
    assert expected==gold,'Silver vs Gold mismatch'
    with psycopg.connect(host=os.environ['PGHOST'],dbname='capstone',user='ingest',password=os.environ['INGEST_DB_PASSWORD'],row_factory=dict_row) as c:
     serving=c.execute('select * from serving.account_features').fetchall()
    assert {x['gold_version'] for x in serving}=={m['gold_version']}
    assert {x['account_id']:{k:v for k,v in x.items() if k!='gold_version'} for x in serving}==expected
    regions={}
    for x in expected.values():
     v=regions.setdefault(x['region'],dict(region=x['region'],accounts=0,credit_vnd=0,confirmed_orders=0,confirmed_total_vnd=0,open_requests=0));v['accounts']+=1
     for k in ('credit_vnd','confirmed_orders','confirmed_total_vnd','open_requests'):v[k]+=x[k]
    assert {x['region']:x for x in l.read('gold/region_summary',m['region_version']).to_pylist()}==regions
    print(json.dumps(dict(timestamp=datetime.now(timezone.utc).isoformat(),oracle='Independent Python row reduction, no transforms.FACTS_SQL',accounts=len(a),orders=len(o),requests=len(r),regions=len(regions),manifest=m,silver_versions=stage['silver'],gold_matches_silver=True,serving_matches_gold=True,regions_match=True),indent=2))

if __name__ == '__main__':
    if '--inside' in sys.argv:
        inside()
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'infra'))
        from orchestrate import dc
        result = dc('exec', '-T', 'pipeline', 'python', '-', '--inside',
                    input=Path(__file__).read_bytes(), capture_output=True)
        dest = Path('evidence/full-data-reconciliation-20261216.json')
        dest.write_bytes(result.stdout)
        print(result.stdout.decode('utf8'))
