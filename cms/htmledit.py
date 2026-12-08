"""Find the editable text in a built HTML page and change it in place, keeping every other byte of the file as it was.

An editable block is the outermost text element (heading, paragraph, list item, link, button...) whose content is only text
and inline formatting. Each block has a key: its element path from <body> (e.g. "main1/section0/div0/h2#0"), which is the
same in every language version of a page, because all languages are built from one template."""
import html, re
from html.parser import HTMLParser

VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}
TEXT_TAGS = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'li', 'a', 'button', 'span', 'dt', 'dd', 'th', 'td', 'figcaption',
             'label', 'small', 'strong', 'em', 'b', 'blockquote', 'summary', 'option', 'legend', 'caption', 'title', 'q', 'cite'}
INLINE = {'b', 'strong', 'em', 'i', 'br', 'a', 'span', 'small', 'sup', 'sub', 'code', 'abbr', 'wbr', 'mark', 'u', 's', 'time'}
SKIP = {'script', 'style', 'svg', 'noscript', 'template', 'select', 'textarea'}
SHARED = {'header', 'footer', 'nav'}           # the same on every page
ALLOWED_ATTR = {'a': {'href', 'target', 'rel', 'class'}, 'span': {'class'}, 'time': {'datetime'}, 'abbr': {'title'}}


class Node:
    __slots__ = ('tag', 'attrs', 'parent', 'kids', 'i0', 'i1', 'o0', 'o1', 'path', 'shared')
    def __init__(s, tag, attrs, parent):
        s.tag, s.attrs, s.parent, s.kids = tag, dict(attrs), parent, []
        s.i0 = s.i1 = s.o0 = s.o1 = None; s.path = ''; s.shared = False


class _P(HTMLParser):
    def __init__(s, src):
        super().__init__(convert_charrefs=False)
        s.src = src; s.root = Node('#root', [], None); s.cur = s.root
        # line starts, to turn (line, col) into offsets
        s.ls = [0] + [m.end() for m in re.finditer('\n', src)]
    def off(s):
        l, c = s.getpos(); return s.ls[l - 1] + c
    def handle_starttag(s, tag, attrs):
        o = s.off(); raw = s.get_starttag_text() or ''
        n = Node(tag, attrs, s.cur); n.o0 = o; n.i0 = o + len(raw)
        n.shared = s.cur.shared or tag in SHARED
        idx = sum(1 for k in s.cur.kids if k.tag == tag)
        n.path = (s.cur.path + '/' if s.cur.path else '') + '%s%d' % (tag, idx)
        s.cur.kids.append(n)
        if tag in VOID or raw.endswith('/>'):
            n.i1 = n.i0; n.o1 = n.i0
        else:
            s.cur = n
    def handle_startendtag(s, tag, attrs):
        s.handle_starttag(tag, attrs)
    def handle_endtag(s, tag):
        o = s.off(); n = s.cur
        while n is not s.root and n.tag != tag: n = n.parent          # tolerate unclosed tags
        if n is s.root: return
        m = s.cur
        while m is not n:                                               # close anything left open inside
            if m.i1 is None: m.i1 = o; m.o1 = o
            m = m.parent
        n.i1 = o; end = s.src.find('>', o); n.o1 = (end + 1) if end >= 0 else o
        s.cur = n.parent


def parse(src):
    p = _P(src); p.feed(src); p.close()
    return p.root


def _inline_only(n):
    for k in n.kids:
        if k.tag not in INLINE or not _inline_only(k): return False
    return True


def blocks(src):
    """editable blocks of a page, in reading order: dicts with key, tag, html (inner), text, rich, shared, i0, i1"""
    root = parse(src); out = []
    body = next((n for n in _walk(root) if n.tag == 'body'), root)
    def visit(n, base):
        for k in n.kids:
            if k.tag in SKIP: continue
            if (len(k.kids) == 1 and k.kids[0].tag in TEXT_TAGS and k.kids[0].i1 is not None and k.i1 is not None
                    and not (src[k.i0:k.kids[0].o0] + src[k.kids[0].o1:k.i1]).strip()):
                visit(k, base); continue          # <li><a>Text</a></li>: edit the link text, keep the link
            if k.tag in TEXT_TAGS and k.i1 is not None and _inline_only(k):
                inner = src[k.i0:k.i1]
                txt = re.sub(r'<[^>]+>', '', inner)
                if txt.strip() and 'data-cms-skip' not in k.attrs:
                    key = k.path[len(base) + 1:] if k.path.startswith(base) else k.path
                    out.append(dict(key=key, tag=k.tag, html=inner, text=html.unescape(re.sub(r'\s+', ' ', txt)).strip(),
                                    rich=bool(k.kids), shared=k.shared, i0=k.i0, i1=k.i1, cls=k.attrs.get('class') or ''))
                continue
            visit(k, base)
    visit(body, body.path)
    # page title and description: in <head>, edited as plain text
    m = re.search(r'<title>(.*?)</title>', src, re.S)
    if m: out.insert(0, dict(key='@title', tag='title', html=m.group(1), text=html.unescape(m.group(1)), rich=False, shared=False, i0=m.start(1), i1=m.end(1), cls=''))
    m = re.search(r'<meta\s+name="description"\s+content="([^"]*)"', src)
    if m: out.insert(1 if out and out[0]['key'] == '@title' else 0, dict(key='@description', tag='meta', html=m.group(1), text=html.unescape(m.group(1)), rich=False, shared=False, i0=m.start(1), i1=m.end(1), cls=''))
    return out


def _walk(n):
    for k in n.kids:
        yield k; yield from _walk(k)


def find(src, key):
    return next((b for b in blocks(src) if b['key'] == key), None)


class _San(HTMLParser):
    """keep text and a few inline tags; everything else is escaped or dropped"""
    def __init__(s):
        super().__init__(convert_charrefs=True); s.out = []; s.open = []
    def handle_starttag(s, tag, attrs):
        if tag not in INLINE: return
        keep = ALLOWED_ATTR.get(tag, set()); a = ''
        for k, v in attrs:
            if k in keep and v is not None:
                if k == 'href' and not re.match(r'^(https?:|mailto:|tel:|/|#)', v.strip(), re.I): continue
                a += ' %s="%s"' % (k, html.escape(v, quote=True))
        if tag in VOID: s.out.append('<%s%s>' % (tag, a))
        else: s.out.append('<%s%s>' % (tag, a)); s.open.append(tag)
    def handle_endtag(s, tag):
        if tag in s.open:
            while s.open:
                t = s.open.pop(); s.out.append('</%s>' % t)
                if t == tag: break
    def handle_data(s, d): s.out.append(html.escape(d, quote=False))


def sanitize(fragment):
    p = _San(); p.feed(fragment); p.close()
    while p.open: p.out.append('</%s>' % p.open.pop())
    return ''.join(p.out)


def to_html(value, rich, attr=False):
    """what the person typed -> the bytes that go into the page"""
    value = value.replace('\r\n', '\n').strip()
    if attr: return html.escape(value, quote=True)
    return sanitize(value) if rich else html.escape(value, quote=False)


def replace(src, key, new_inner, expect=None):
    """put new_inner into block `key`; if expect is given, only when the block still holds it. -> (new_src, status)"""
    b = find(src, key)
    if not b: return src, 'missing'
    if b['html'] == new_inner: return src, 'same'
    if expect is not None and b['html'] != expect: return src, 'changed'
    return src[:b['i0']] + new_inner + src[b['i1']:], 'ok'
