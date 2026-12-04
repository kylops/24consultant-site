"""Wrap Chinese UI text in Jinja templates with _() so it can be translated."""
import re, sys
CJK = re.compile(r'[　-〿一-鿿＀-￯]')
JTAG = re.compile(r'(\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\})', re.S)
HTAG = re.compile(r'(<[^<>]*?>)', re.S)

def lit(s): return '_(' + repr(s) + ')'

def wrap_in_jinja(tag, keys):
    if tag.startswith('{#'): return tag
    def f(m):
        q, body = m.group(1), m.group(2)
        if not CJK.search(body): return m.group(0)
        keys.add(body); return lit(body)
    # quoted literals not already inside _( )
    return re.sub(r"(?<!_\()(['\"])((?:(?!\1).)*?)\1", f, tag)

def wrap_text(text, keys):
    """text outside jinja: may contain html tags"""
    out = []
    for part in HTAG.split(text):
        if not part: continue
        if part.startswith('<') and part.endswith('>'):
            # JS string literals inside event attributes
            def js(m):
                body = m.group(1)
                if not CJK.search(body): return m.group(0)
                keys.add(body); return "'{{ " + lit(body) + " }}'"
            part = re.sub(r"'([^'<>{}]*)'", js, part)
            # plain attribute values
            def attr(m):
                name, body = m.group(1), m.group(2)
                if not CJK.search(body) or '{{' in body: return m.group(0)
                keys.add(body.strip()); return f'{name}="{{{{ {lit(body.strip())} }}}}"'
            part = re.sub(r'(\b[\w-]+)="([^"]*)"', attr, part)
            out.append(part); continue
        if not CJK.search(part): out.append(part); continue
        m = re.match(r'^(\s*)(.*?)(\s*)$', part, re.S)
        lead, core, trail = m.groups()
        keys.add(core); out.append(lead + '{{ ' + lit(core) + ' }}' + trail)
    return ''.join(out)

def transform(src, keys):
    pieces = JTAG.split(src)
    out = []; in_tag = False
    for p in pieces:
        if not p: continue
        if JTAG.fullmatch(p): out.append(wrap_in_jinja(p, keys)); continue
        out.append(wrap_text_fragment(p, keys, in_tag))
        # update tag state from the last '<' / '>' in this raw piece
        lt, gt = p.rfind('<'), p.rfind('>')
        if lt > gt: in_tag = True
        elif gt > lt: in_tag = False
    return ''.join(out)

def wrap_text_fragment(text, keys, in_tag=False):
    res = []
    if in_tag:
        gt = text.find('>')
        if gt == -1: return attr_fragment(text, keys)
        res.append(attr_fragment(text[:gt + 1], keys)); text = text[gt + 1:]
    last_lt = text.rfind('<'); tail = ''
    if last_lt != -1 and text.find('>', last_lt) == -1:
        tail = text[last_lt:]; text = text[:last_lt]
    res.append(wrap_text(text, keys))
    if tail: res.append(attr_fragment(tail, keys))
    return ''.join(res)

def attr_fragment(s, keys):
    # inside a tag, possibly mid attribute value (value continues across a jinja expr)
    def js(m):
        body = m.group(1)
        if not CJK.search(body): return m.group(0)
        keys.add(body); return "'{{ " + lit(body) + " }}'"
    s = re.sub(r"'([^'<>{}]*)'", js, s)
    def run(m):
        core = m.group(0).strip()
        keys.add(core); return m.group(0).replace(core, '{{ ' + lit(core) + ' }}')
    parts = re.split(r'(\{\{.*?\}\})', s)
    return ''.join(x if x.startswith('{{') else re.sub(r'[^"=<>{}\']*' + CJK.pattern + r'[^"=<>{}\']*', run, x) for x in parts)

if __name__ == '__main__':
    import glob, json, os
    keys = set(); src_dir, out_dir = sys.argv[1], sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)
    for f in sorted(glob.glob(src_dir + '/*.html')):
        s = open(f).read(); t = transform(s, keys)
        open(os.path.join(out_dir, os.path.basename(f)), 'w').write(t)
    json.dump(sorted(keys), open(sys.argv[3], 'w'), ensure_ascii=False, indent=0)
    print(len(keys))
