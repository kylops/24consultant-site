"""Product shipping profiles: the packed size and weight of each SKU when it ships on its own (FBM / self-ship).
The shipping sheet and label purchase read these; a SKU without a complete profile is flagged, never filled with a guess."""
import csv, io
from datetime import datetime

DUNITS, WUNITS = ('in', 'cm'), ('lb', 'kg', 'oz')


def complete(p):
    return all(p[k] not in (None, 0) for k in ('pkg_l', 'pkg_w', 'pkg_h', 'pkg_wt'))


def register(A):
    app, q, q1, ex, num = A.app, A.q, A.q1, A.ex, A.num
    from flask import request, redirect, render_template, flash, Response

    @app.route('/shipping-profiles', methods=['GET', 'POST'])
    def shipping_profiles():
        if request.method == 'POST':
            f = request.form
            if f.get('act') == 'row':
                pid = A.inum(f.get('pid'))
                vals = [num(f.get(k)) for k in ('pkg_l', 'pkg_w', 'pkg_h', 'pkg_wt')]
                du = f.get('pkg_dunit') if f.get('pkg_dunit') in DUNITS else 'in'
                wu = f.get('pkg_wunit') if f.get('pkg_wunit') in WUNITS else 'lb'
                ex('UPDATE products SET pkg_l=?, pkg_w=?, pkg_h=?, pkg_wt=?, pkg_dunit=?, pkg_wunit=?, updated_at=? WHERE id=?', *vals, du, wu, datetime.now().isoformat(timespec='seconds'), pid)
                return redirect('/shipping-profiles?%s#p%d' % (request.query_string.decode(), pid))
            if f.get('act') == 'import':
                file = request.files.get('csv')
                if not file or not file.filename: flash(A._('请选择 CSV 文件。')); return redirect('/shipping-profiles')
                txt = file.read().decode('utf-8-sig', 'replace')
                n, bad = 0, []
                for row in csv.DictReader(io.StringIO(txt)):
                    r = {(k or '').strip().lower(): (v or '').strip() for k, v in row.items()}
                    sku = r.get('sku')
                    p = q1('SELECT id FROM products WHERE sku=?', sku) if sku else None
                    if not p: bad.append(sku or '?'); continue
                    du = r.get('dim_unit') if r.get('dim_unit') in DUNITS else 'in'
                    wu = r.get('weight_unit') if r.get('weight_unit') in WUNITS else 'lb'
                    ex('UPDATE products SET pkg_l=?, pkg_w=?, pkg_h=?, pkg_wt=?, pkg_dunit=?, pkg_wunit=? WHERE id=?',
                       num(r.get('length')), num(r.get('width')), num(r.get('height')), num(r.get('weight')), du, wu, p['id']); n += 1
                flash(A._('已导入 %d 个 SKU。') % n + ((' ' + A._('找不到这些 SKU：') + ', '.join(bad[:20])) if bad else ''))
                return redirect('/shipping-profiles')
        a = request.args
        rows = q("SELECT * FROM products WHERE COALESCE(status,'active')<>'archived' ORDER BY brand, sku")
        if a.get('q'):
            k = a['q'].lower(); rows = [p for p in rows if k in (p['sku'] or '').lower() or k in (p['name'] or '').lower()]
        miss = [p for p in rows if not complete(p)]
        if a.get('show') == 'missing': rows = miss
        brands = sorted({p['brand'] or '' for p in rows})
        return render_template('shipping_profiles.html', rows=rows, nmiss=len(miss), a=a, complete=complete, DUNITS=DUNITS, WUNITS=WUNITS, brands=brands)

    @app.route('/shipping-profiles.csv')
    def shipping_profiles_csv():
        out = io.StringIO(); w = csv.writer(out)
        w.writerow(['sku', 'name', 'length', 'width', 'height', 'dim_unit', 'weight', 'weight_unit'])
        for p in q('SELECT * FROM products ORDER BY brand, sku'):
            w.writerow([p['sku'], ' '.join(x for x in (p['name'], p['variant']) if x), p['pkg_l'] or '', p['pkg_w'] or '', p['pkg_h'] or '',
                        p['pkg_dunit'] or 'in', p['pkg_wt'] or '', p['pkg_wunit'] or 'lb'])
        return Response('﻿' + out.getvalue(), mimetype='text/csv', headers={'Content-Disposition': 'attachment; filename=shipping-profiles.csv'})

    app.jinja_env.globals['ship_profile_ok'] = complete
    A.INV_ENDPOINTS |= {'shipping_profiles', 'shipping_profiles_csv'}
    A.RO_PAGES |= {'shipping_profiles'}
