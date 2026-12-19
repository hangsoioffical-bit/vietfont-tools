"""HTML emitter: @font-face + protected spans, accessibility modes, partial protection of marked blocks.

Accessibility modes (explicit publisher choice; each has a stated cost):
  none      protected spans are aria-hidden: assistive technology skips them (content is lost to AT).
  label     the real text goes into aria-label on a role="img" wrapper: screen readers work, and any
            crawler that reads ARIA attributes also gets the text (L0 protection is lost for those blocks).
  deferred  the real text is encrypted in the page (HMAC-SHA-256 keystream + HMAC tag); a user gesture
            calls the publisher's `window.shieldKeyProvider(ref)` which returns the key (e.g. from the
            server). If the publisher embeds the key in the page, this is obfuscation only.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html as _html
import json
import os
import re
from html.parser import HTMLParser

# Styles pinned on every protected span (R-006). The release check measures the protected text with these
# values (the CSS initial values, plus kerning/ligatures off for glyph modes, whose units carry them); when a
# generated page or block is embedded in a host page, inherited host CSS (bold, italic, case, tracking, word
# breaking, hyphenation, font features ...) must not restyle the protected text the check never saw. !important
# also wins over host rules that select the span (`.article span`); a host rule that is itself !important and
# more specific still wins (KNOWN-LIMITATIONS). Block-level properties (width, font-size, line-height,
# text-align, white-space, text-wrap) remain the host's layout; they act on the original text the same way.
_PINNED = ('font-weight:normal', 'font-style:normal', 'font-stretch:normal', 'font-synthesis:none',
           'font-variant:normal', 'font-feature-settings:normal', 'font-variation-settings:normal',
           'font-size-adjust:none', 'text-transform:none', 'letter-spacing:0', 'word-break:normal',
           'overflow-wrap:normal', 'line-break:auto', 'hyphens:manual', 'text-rendering:auto')
PROTECTED_CSS = ';'.join('%s!important' % d for d in _PINNED + (
    'font-kerning:none', 'font-variant-ligatures:none', 'font-optical-sizing:none'))
REMAP_CSS = ';'.join('%s!important' % d for d in _PINNED + ('font-kerning:auto',))


def font_face(family: str, data: bytes, fmt: str = 'woff2', url: str | None = None, weight='normal',
              style='normal') -> str:
    mime = {'woff2': 'font/woff2', 'woff': 'font/woff', 'sfnt': 'font/ttf'}[fmt]
    fmt_name = {'woff2': 'woff2', 'woff': 'woff', 'sfnt': 'truetype'}[fmt]
    src = url or 'data:%s;base64,%s' % (mime, base64.b64encode(data).decode('ascii'))
    return ("@font-face{font-family:'%s';src:url(%s) format('%s');font-weight:%s;font-style:%s;font-display:block}"
            % (family, src, fmt_name, weight, style))


def class_css(cls: str, family: str, mode: str) -> str:
    extra = REMAP_CSS if mode == 'remap' else PROTECTED_CSS
    return ".%s{font-family:'%s';%s}" % (cls, family, extra)


# --- deferred accessibility payload -----------------------------------------------------------------------
def _ks(key, nonce, n):
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(4, 'big'), hashlib.sha256).digest()
        i += 1
    return bytes(out[:n])


def seal(text: str, key: bytes) -> dict:
    """Encrypt-then-MAC with HMAC-SHA-256 (keystream in counter mode). Standard primitives only."""
    k_enc = hmac.new(key, b'shield-a11y-enc', hashlib.sha256).digest()
    k_mac = hmac.new(key, b'shield-a11y-mac', hashlib.sha256).digest()
    nonce = os.urandom(12)
    pt = text.encode('utf-8')
    ct = bytes(a ^ b for a, b in zip(pt, _ks(k_enc, nonce, len(pt))))
    tag = hmac.new(k_mac, nonce + ct, hashlib.sha256).digest()[:16]
    return {'n': base64.b64encode(nonce).decode(), 'c': base64.b64encode(ct).decode(), 't': base64.b64encode(tag).decode()}


def unseal(payload: dict, key: bytes) -> str:
    k_enc = hmac.new(key, b'shield-a11y-enc', hashlib.sha256).digest()
    k_mac = hmac.new(key, b'shield-a11y-mac', hashlib.sha256).digest()
    nonce, ct, tag = (base64.b64decode(payload[k]) for k in ('n', 'c', 't'))
    if not hmac.compare_digest(hmac.new(k_mac, nonce + ct, hashlib.sha256).digest()[:16], tag):
        raise ValueError('a11y payload authentication failed')
    return bytes(a ^ b for a, b in zip(ct, _ks(k_enc, nonce, len(ct)))).decode('utf-8')


DEFERRED_JS = r"""
(function(){
 function b64(s){var b=atob(s),u=new Uint8Array(b.length);for(var i=0;i<b.length;i++)u[i]=b.charCodeAt(i);return u;}
 async function hm(key,data){var k=await crypto.subtle.importKey('raw',key,{name:'HMAC',hash:'SHA-256'},false,['sign']);
   return new Uint8Array(await crypto.subtle.sign('HMAC',k,data));}
 function cat(a,b){var o=new Uint8Array(a.length+b.length);o.set(a,0);o.set(b,a.length);return o;}
 async function open(p,key){var te=new TextEncoder();var ke=await hm(key,te.encode('shield-a11y-enc'));
   var km=await hm(key,te.encode('shield-a11y-mac'));var n=b64(p.n),c=b64(p.c),t=b64(p.t);
   var tg=(await hm(km,cat(n,c))).slice(0,16);for(var i=0;i<16;i++)if(tg[i]!==t[i])throw new Error('auth');
   var out=new Uint8Array(c.length),blk=0,pos=0;while(pos<c.length){var ctr=new Uint8Array(4);
   new DataView(ctr.buffer).setUint32(0,blk++);var ks=await hm(ke,cat(n,ctr));
   for(var j=0;j<ks.length&&pos<c.length;j++,pos++)out[pos]=c[pos]^ks[j];}
   return new TextDecoder().decode(out);}
 window.shieldReveal=async function(btn){var ref=btn.getAttribute('data-shield-ref');
   var p=JSON.parse(document.getElementById('shield-a11y-'+ref).textContent);
   if(!window.shieldKeyProvider){throw new Error('no key provider');}
   var key=b64(await window.shieldKeyProvider(ref));var txt=await open(p,key);
   var out=document.getElementById('shield-a11y-out-'+ref);out.textContent=txt;out.removeAttribute('hidden');return txt;};
})();
"""
SR_ONLY = 'position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap'


def _check_a11y(a11y, a11y_key):
    from shield.errors import ShieldError
    if a11y not in ('none', 'label', 'deferred'):
        raise ShieldError('unknown accessibility mode %r' % (a11y,))
    if a11y == 'deferred' and (not isinstance(a11y_key, (bytes, bytearray)) or len(a11y_key) < 16):
        raise ShieldError('a11y="deferred" needs a11y_key (>= 16 bytes, shared with the key provider)')


_CONTROL_RE = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]')


def _attr_text(s: str) -> str:
    """Text for an attribute value: C0/C1 control characters (NUL, ESC ...) removed, then escaped."""
    return _html.escape(_CONTROL_RE.sub('', s), quote=True)


def span(codes: str, cls: str, a11y: str = 'none', real: str = '', ref: str = '', sealed: dict | None = None) -> str:
    body = _html.escape(codes, quote=False)
    if a11y == 'label':
        return '<span role="img" aria-label="%s"><span class="%s" aria-hidden="true">%s</span></span>' % (
            _attr_text(real), cls, body)
    if a11y == 'deferred':
        return ('<span class="%s" aria-hidden="true">%s</span><button type="button" style="%s" '
                'data-shield-ref="%s" onclick="shieldReveal(this)">Accessible text</button>'
                '<script type="application/json" id="shield-a11y-%s">%s</script>'
                '<span id="shield-a11y-out-%s" hidden aria-live="polite" style="%s"></span>'
                % (cls, body, SR_ONLY, ref, ref, json.dumps(sealed), ref, SR_ONLY))
    return '<span class="%s" aria-hidden="true">%s</span>' % (cls, body)


def _dir_attr(text: str) -> str:
    """ dir="rtl" on a block whose paragraph is right to left (first strong character), the same on the original page and
    on the protected page (the protected codes carry no direction of their own)."""
    from . import bidi
    return ' dir="rtl"' if bidi.has_rtl(text) and bidi.base_level(text) == 1 else ''


def page(doc, copy_texts, *, title='Protected document', size_px=18, width_px=720, line_height=1.5,
         a11y='none', lang='vi', fmt='woff2', a11y_key: bytes | None = None, block_tag='p', extra_css='',
         responsive=False) -> str:
    """A complete standalone HTML page for one copy (paragraphs as blocks).

    `responsive=True` (the page handed to readers): the column is at most `width_px` wide and follows the screen
    below that, with a viewport meta so a phone shows it at its own width instead of a zoomed-out 980 px desktop
    page. The gate renders fixed columns (720 and 320 px) and checks every line-break opportunity (0 px) with
    exact advances, so the lines a phone breaks at its own width are the original's."""
    _check_a11y(a11y, a11y_key)
    cls = 'sh' + doc.doc_id[:10]
    width = ('width:auto;max-width:%dpx' % width_px) if responsive else ('width:%dpx' % width_px)
    css = [font_face(doc.family, doc.font_bytes(fmt), fmt), class_css(cls, doc.family, doc.options.mode),
           'body{margin:0;padding:16px;background:#fff;color:#000}',
           ".doc{%s;font-size:%spx;line-height:%s;font-family:'%s'}" % (width, size_px, line_height, doc.family),
           '%s{margin:0 0 0.8em 0}' % block_tag, extra_css]
    viewport = '<meta name="viewport" content="width=device-width, initial-scale=1">' if responsive else ''
    blocks = []
    for i, (codes, real) in enumerate(zip(copy_texts, doc.texts)):
        ref = '%s-%d' % (doc.doc_id[:8], i)
        sealed = seal(real, a11y_key) if a11y == 'deferred' else None
        blocks.append('<%s%s>%s</%s>' % (block_tag, _dir_attr(real), span(codes, cls, a11y, real, ref, sealed), block_tag))
    script = '<script>%s</script>' % DEFERRED_JS if a11y == 'deferred' else ''
    return ('<!DOCTYPE html><html lang="%s"><head><meta charset="utf-8">%s<title>%s</title>'
            '<meta name="robots" content="noai, noimageai"><style>%s</style>%s</head>'
            '<body><div class="doc">%s</div></body></html>'
            % (lang, viewport, _html.escape(title), ''.join(css), script, ''.join(blocks)))


def reference_page(family: str, font_bytes: bytes, texts, *, size_px=18, width_px=720, line_height=1.5, lang='vi',
                   fmt='sfnt', block_tag='p', extra_css='') -> str:
    """The unprotected page with the same layout CSS (the fidelity gate's reference)."""
    css = [font_face(family, font_bytes, fmt), 'body{margin:0;padding:16px;background:#fff;color:#000}',
           ".doc{width:%dpx;font-size:%spx;line-height:%s;font-family:'%s'}" % (width_px, size_px, line_height, family),
           '%s{margin:0 0 0.8em 0}' % block_tag, extra_css]
    blocks = ''.join('<%s%s>%s</%s>' % (block_tag, _dir_attr(t), _html.escape(t, quote=False), block_tag) for t in texts)
    return ('<!DOCTYPE html><html lang="%s"><head><meta charset="utf-8"><style>%s</style></head>'
            '<body><div class="doc">%s</div></body></html>' % (lang, ''.join(css), blocks))


# --- partial protection of an existing HTML document ----------------------------------------------------
_VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}


class _Collector(HTMLParser):
    """Tokenise HTML; mark text nodes that sit inside an element carrying `data-shield`."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tokens = []          # (kind, payload, protected)
        self.stack = []

    def _protected(self):
        return any(p for _t, p in self.stack)

    def handle_starttag(self, tag, attrs):
        prot = any(k == 'data-shield' for k, _v in attrs)
        raw = self.get_starttag_text()
        self.tokens.append(('raw', raw, False))
        if tag not in _VOID:
            self.stack.append((tag, prot or self._protected()))

    def handle_startendtag(self, tag, attrs):
        self.tokens.append(('raw', self.get_starttag_text(), False))

    def handle_endtag(self, tag):
        self.tokens.append(('raw', '</%s>' % tag, False))
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.cdata_elem is not None:
            # raw-text element (script/style): the parser hands the source text over unchanged and no
            # character reference is decoded, so it must be re-emitted verbatim (escaping it breaks the code)
            self.tokens.append(('raw', data, False))
            return
        in_code = any(t in ('script', 'style', 'textarea') for t, _p in self.stack)
        self.tokens.append(('text', data, self._protected() and not in_code and bool(data.strip())))

    def handle_comment(self, data):
        self.tokens.append(('raw', '<!--%s-->' % data, False))

    def unknown_decl(self, data):
        # <![CDATA[...]]> sections (inline SVG/MathML); the default handler would drop them. The parser
        # passes the text between '<![' and the closing ']]>'.
        self.tokens.append(('raw', '<![%s]]>' % data, False))

    def handle_decl(self, decl):
        self.tokens.append(('raw', '<!%s>' % decl, False))

    def handle_pi(self, data):
        self.tokens.append(('raw', '<?%s>' % data, False))


def collect_protected_text(document_html: str):
    """Return (tokens, texts): tokens of the document and the texts of the protected text nodes, in order."""
    c = _Collector()
    c.feed(document_html)
    c.close()
    texts = [payload for kind, payload, prot in c.tokens if kind == 'text' and prot]
    return c.tokens, texts


def rewrite(tokens, protected_codes, doc, *, a11y='none', a11y_key=None, experimental=None) -> str:
    """Re-emit tokens, replacing protected text nodes by spans (codes in order) and adding the @font-face.
    EXPERIMENTAL (R-006): the publisher's CSS is not under Shield's control; needs experimental=True,
    ProtectOptions(experimental=True) for `doc` or SHIELD_EXPERIMENTAL=1. Production: `page()`."""
    from shield import buildmode
    buildmode.check_partial_protection(getattr(doc, 'options', None), experimental)
    _check_a11y(a11y, a11y_key)
    cls = 'sh' + doc.doc_id[:10]
    it = iter(zip(protected_codes, doc.texts))
    out = []
    k = 0
    for kind, payload, prot in tokens:
        if kind == 'text' and prot:
            codes, real = next(it)
            ref = '%s-%d' % (doc.doc_id[:8], k)
            k += 1
            sealed = seal(real, a11y_key) if a11y == 'deferred' else None
            lead = ' ' if payload[:1].isspace() else ''
            trail = ' ' if payload[-1:].isspace() else ''
            out.append(lead + span(codes, cls, a11y, real, ref, sealed) + trail)
        elif kind == 'text':
            out.append(_html.escape(payload, quote=False))
        else:
            out.append(payload)
    style = '<style>%s%s</style>' % (font_face(doc.family, doc.font_bytes('woff2')), class_css(cls, doc.family, doc.options.mode))
    if a11y == 'deferred':
        style += '<script>%s</script>' % DEFERRED_JS
    html_out = ''.join(out)
    m = re.search(r'</head\s*>', html_out, re.I)
    if m:
        return html_out[:m.start()] + style + html_out[m.start():]
    return style + html_out
