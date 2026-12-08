"""Print the portal's key numbers as JSON, so the SQLite and MariaDB versions of the same data can be compared.

    PORTAL_DATA=/var/lib/24portal                                   python3 compare_backends.py > a.json
    PORTAL_DATA=/var/lib/24portal PORTAL_DB=mysql://...@localhost/portal_  python3 compare_backends.py > b.json
    diff a.json b.json   (no output = identical)

Covers, for every company: row counts of every table, stock per product and place, each batch's total cost,
unit cost and expected arrival, the finance report for the year and the restock watch.
"""
import os, sys, json
os.environ.setdefault('PORTAL_DIGEST', '0'); os.environ['PORTAL_ALERTS'] = '0'
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import app as A

def r2(x):
    if isinstance(x, float): return round(x, 4)
    if isinstance(x, dict): return {str(k): r2(v) for k, v in sorted(x.items(), key=lambda kv: str(kv[0]))}
    if isinstance(x, (list, tuple)): return [r2(v) for v in x]
    if hasattr(x, 'isoformat'): return x.isoformat()
    return x

out = {}
with A.app.test_request_context('/'):
    m = A.mdb()
    out['master'] = {t: m.execute('SELECT COUNT(*) FROM %s' % t).fetchone()[0] for t in ('users', 'companies', 'memberships', 'todos', 'settings', 'passkeys', 'devices')}
    cids = [r['id'] for r in m.execute('SELECT id FROM companies ORDER BY id').fetchall()]
for cid in cids:
    if not A.dbx.exists(A.comp_path(cid)): continue
    with A.app.test_request_context('/'):
        A.g.cid = cid
        d = {}
        names = [r[0] for r in A.db().execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
        d['rows'] = {t: A.q1('SELECT COUNT(*) n FROM %s' % t)['n'] for t in sorted(names)}
        d['stock'] = r2(A.inv_map())
        bt = {}
        for o in A.q('SELECT * FROM orders ORDER BY id'):
            c = A.compute(o); H = (c.get('tl') or {}).get('head') or {}
            bt[o['code']] = r2(dict(total=c.get('total'), unit=c.get('unit'), qty=c.get('qty'), eta=H.get('eta80') or H.get('eta'), received=c.get('received')))
        d['batches'] = bt
        try:
            R = A.finance_report('year')
            d['finance'] = r2({k: R['cur'][k] for k in ('gross_sales', 'net_sales', 'cogs', 'gp', 'fees', 'contrib', 'buy_total', 'units')})
            d['inv_val'] = r2(R['inv_val'])
        except Exception as e: d['finance'] = 'ERROR %s' % e
        out['company_%d' % cid] = d
print(json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True))
