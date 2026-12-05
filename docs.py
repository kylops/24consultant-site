"""Read text out of a PDF or photo (contract, PI, invoice, bill of lading, arrival notice) and pull out the
fields the portal needs. Nothing here writes to the database; the caller shows the result for review first."""
import os, re, shutil, subprocess, tempfile
from datetime import date

def _run(args, timeout=60):
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout)
        return r.stdout.decode('utf-8', 'ignore') if r.returncode == 0 else ''
    except Exception:
        return ''

def has_ocr(): return bool(shutil.which('tesseract'))

def _ocr_image(path):
    if not has_ocr(): return ''
    langs = _run(['tesseract', '--list-langs'], 10)
    lg = '+'.join(l for l in ('chi_sim', 'eng') if l in langs) or 'eng'
    return _run(['tesseract', path, '-', '-l', lg, '--psm', '6'], 120)

def extract_text(path):
    """Returns (text, method). method is 'pdf', 'ocr' or '' when nothing could be read."""
    ext = path.rsplit('.', 1)[-1].lower()
    if ext == 'pdf':
        t = _run(['pdftotext', '-layout', '-l', '8', path, '-']) if shutil.which('pdftotext') else ''
        if not t.strip():
            try:
                from pypdf import PdfReader
                t = '\n'.join((p.extract_text() or '') for p in PdfReader(path).pages[:8])
            except Exception:
                t = ''
        if len(t.strip()) >= 40: return t, 'pdf'
        if has_ocr() and shutil.which('pdftoppm'):          # scanned PDF: render pages, then OCR
            with tempfile.TemporaryDirectory() as d:
                _run(['pdftoppm', '-r', '200', '-l', '4', '-png', path, os.path.join(d, 'p')], 120)
                t = '\n'.join(_ocr_image(os.path.join(d, f)) for f in sorted(os.listdir(d)))
            if t.strip(): return t, 'ocr'
        return t, 'pdf' if t.strip() else ''
    if ext in ('png', 'jpg', 'jpeg', 'webp', 'gif', 'heic'):
        t = _ocr_image(path)
        return t, ('ocr' if t.strip() else '')
    if ext in ('csv', 'txt'):
        return open(path, encoding='utf-8', errors='ignore').read(), 'pdf'
    return '', ''

# ---------- parsing ----------
NUM = r'(?<![\w.\-])(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\w.])'
MONTHS = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}

def _f(s):
    try: return float(s.replace(',', ''))
    except ValueError: return None

def dates_in(s):
    out = []
    for m in re.finditer(r'(20\d\d)\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})', s):
        out.append((m.start(), m.group(1), m.group(2), m.group(3)))
    for m in re.finditer(r'(\d{1,2})[-/ ]([A-Za-z]{3})[A-Za-z]*\.?[-/ ,]+(20\d\d)', s):
        if m.group(2).lower()[:3] in MONTHS: out.append((m.start(), m.group(3), MONTHS[m.group(2).lower()[:3]], m.group(1)))
    for m in re.finditer(r'([A-Za-z]{3})[A-Za-z]*\.? (\d{1,2}),? (20\d\d)', s):
        if m.group(1).lower()[:3] in MONTHS: out.append((m.start(), m.group(3), MONTHS[m.group(1).lower()[:3]], m.group(2)))
    res = []
    for pos, y, mo, d in sorted(out):
        try: res.append((pos, date(int(y), int(mo), int(d)).isoformat()))
        except ValueError: pass
    return res

def _labelled(text, labels, pat):
    for lb in labels:
        m = re.search(lb + r'\s*[.:：#]*\s*(?:No\.?|Number|号码?)?\s*[.:：#]*\s*' + pat, text, re.I)
        if m: return m.group(1).strip(' .:：#')
    return None

def _date_after(text, labels):
    for lb in labels:
        m = re.search(lb, text, re.I)
        if m:
            ds = dates_in(text[m.end():m.end() + 60])
            if ds: return ds[0][1]
    return None

def parse(text, products=(), partners=()):
    """products: rows with id, sku, name, variant, asin. partners: rows with id, name, type."""
    t = text.replace('　', ' ')
    out = dict(lines=[], found=[])
    ref = r'([A-Z0-9][A-Z0-9\-_/]{3,30})'
    out['contract_no'] = _labelled(t, [r'合同编号', r'合同号', r'Contract', r'S/?C', r'P\.?I\.?', r'Proforma Invoice', r'Invoice', r'P\.?O\.?', r'订单号', r'订单编号'], ref)
    out['bl_no'] = _labelled(t, [r'B/?L', r'Bill of Lading', r'提单号?', r'HBL', r'MBL'], ref)
    m = re.search(r'\b([A-Z]{4}\d{7})\b', t)                  # ISO 6346 container number
    out['container_no'] = m.group(1) if m else None
    out['vessel'] = _labelled(t, [r'Vessel(?:/Voy(?:age)?)?', r'船名(?:航次)?'], r'([A-Z][A-Z0-9 .\-/]{3,40})')
    out['etd'] = _date_after(t, [r'\bETD\b', r'开船日', r'Sailing Date', r'On Board Date', r'Shipped on Board', r'装船日期'])
    out['eta'] = _date_after(t, [r'\bETA\b', r'到港日', r'预计到港', r'Arrival Date'])
    out['delivery'] = _date_after(t, [r'Delivery (?:Date|Time)', r'交货期', r'交货日期', r'交期', r'Lead ?time', r'出货日期', r'Ship(?:ment)? Date'])
    ds = dates_in(t)
    out['date'] = ds[0][1] if ds else None
    up = t.upper()
    if re.search(r'USD|US\$|U\.S\. DOLLAR', up): out['currency'] = 'USD'
    elif re.search(r'RMB|CNY|人民币|¥|￥', t, re.I): out['currency'] = 'CNY'
    elif re.search(r'CAD|C\$', up): out['currency'] = 'CAD'
    elif re.search(r'EUR|€', up): out['currency'] = 'EUR'
    else: out['currency'] = None
    out['supplier_id'] = out['forwarder_id'] = None
    for p in partners:
        nm = (p['name'] or '').replace('TESTING · ', '').strip()
        if len(nm) >= 3 and nm.lower() in t.lower():
            k = 'forwarder_id' if p['type'] == 'forwarder' else 'supplier_id' if p['type'] == 'supplier' else None
            if k and not out[k]: out[k] = p['id']
    # product lines: a line whose numbers include qty x unit price = amount
    for raw in t.splitlines():
        line = raw.strip()
        if len(line) < 5 or re.search(r'total|合计|总计|小计|subtotal|amount in words|大写', line, re.I): continue
        nums = [(m.group(0), _f(m.group(0))) for m in re.finditer(NUM, line)]
        nums = [(s, v) for s, v in nums if v is not None and v > 0]
        best = None
        for i in range(len(nums)):
            for j in range(i + 1, len(nums)):
                for k in range(j + 1, len(nums)):
                    a, b, c = nums[i][1], nums[j][1], nums[k][1]
                    if c >= 1 and abs(a * b - c) <= max(0.011 * c, 0.05):
                        qa, qb = a == int(a), b == int(b)
                        qty, price = (a, b) if (qa and (not qb or a >= b)) else (b, a) if qb else (None, None)
                        if qty and qty >= 1: best = (int(qty), price, c); break
                if best: break
            if best: break
        if not best: continue
        pid = None; low = line.lower()
        for p in products:
            keys = [p['sku']] + ([p['asin']] if p['asin'] else [])
            if any(k and len(k) >= 3 and k.lower() in low for k in keys): pid = p['id']; break
        if not pid:      # fall back to name + variant words
            for p in products:
                nm = (p['name'] or '').replace('Demo ', '').strip()
                if len(nm) >= 2 and nm.lower() in low and (not p['variant'] or any(w.lower() in low for w in re.split(r'[\s·×x"”″]+', p['variant']) if len(w) >= 2)):
                    pid = p['id']; break
        desc = re.sub(NUM, ' ', line); desc = re.sub(r'^\s*\d{1,3}[.)]?\s', '', desc); desc = re.sub(r'\s{2,}', ' ', re.sub(r'[|$¥￥]', ' ', desc)).strip(' -:·')
        out['lines'].append(dict(product_id=pid, desc=desc[:90], qty=best[0], price=round(best[1], 4), amount=round(best[2], 2)))
    for k, lab in (('contract_no', '合同号'), ('bl_no', '提单号'), ('container_no', '柜号'), ('vessel', '船名'), ('etd', 'ETD'), ('eta', 'ETA'),
                   ('delivery', '交货期'), ('currency', '币种')):
        if out.get(k): out['found'].append((lab, out[k]))
    if out['lines']: out['found'].append(('产品行', str(len(out['lines']))))
    return out
