"""Safe rich-note snapshots for Learning; plain text remains the AI source."""
from __future__ import annotations

import base64
import binascii
import os
import json
from urllib.parse import parse_qs, urlparse

import bleach
from bleach.css_sanitizer import CSSSanitizer
from bs4 import BeautifulSoup

_MAX_HTML = 1_000_000
_MAX_IMAGE_TOTAL = 8 * 1024 * 1024
_IMAGE_MIMES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
_TAGS = {"p", "div", "br", "span", "b", "strong", "i", "em", "u", "s", "strike", "del", "sub", "sup", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "pre", "code", "font", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "a", "img", "hr"}
_STYLES = ["color", "background-color", "font-size", "font-weight", "font-style", "font-family", "text-decoration", "text-align", "vertical-align", "white-space", "border", "border-color", "border-width", "border-style", "border-collapse", "padding", "padding-top", "padding-right", "padding-bottom", "padding-left", "margin", "margin-top", "margin-right", "margin-bottom", "margin-left", "width", "height", "max-width", "border-radius", "letter-spacing", "line-height", "list-style-type", "text-indent", "direction"]


def clean_note_html(html: str, user_id: int, note_id: int, db) -> str:
    """Sanitize markup and snapshot owned inline images, never arbitrary paths/URLs."""
    if not isinstance(html, str) or len(html.encode('utf-8')) > _MAX_HTML:
        raise ValueError('rich_note_too_large')
    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup.find_all(['script', 'style', 'iframe', 'object', 'embed', 'svg', 'math', 'form']):
        tag.decompose()
    # Copy every attachment (including those only in the note's attachment panel).
    # Store bytes in the same database row as the snapshot, so deletion of the note
    # or its files cannot orphan a Learning source. Fail atomically on missing files.
    snapshots = []
    by_id = {}
    total = 0
    root_base = db.get_data_root() if hasattr(db, 'get_data_root') else os.path.dirname(os.path.abspath(db.DB_PATH))
    root = os.path.realpath(os.path.join(root_base, 'craftlife_attachments', str(user_id)))
    for attachment in db.get_note_attachments(user_id, note_id):
        path = os.path.realpath(attachment.get('storage_path') or '')
        if os.path.commonpath([root, path]) != root or not os.path.isfile(path):
            raise ValueError('rich_note_attachment_unavailable')
        with open(path, 'rb') as file:
            raw = file.read(_MAX_IMAGE_TOTAL + 1)
        total += len(raw)
        if total > _MAX_IMAGE_TOTAL:
            raise ValueError('rich_note_attachment_too_large')
        entry = {'name': os.path.basename(attachment.get('file_name') or 'attachment'),
                 'mime': str(attachment.get('mime') or 'application/octet-stream').lower().split(';')[0],
                 'data': base64.b64encode(raw).decode('ascii')}
        snapshots.append(entry)
        by_id[int(attachment['id'])] = entry
    for image in soup.find_all('img'):
        src = str(image.get('src') or '')
        parsed = urlparse(src)
        if src.startswith('data:'):
            header, separator, encoded = src.partition(',')
            mime = header[5:].removesuffix(';base64').lower()
            if not separator or not header.endswith(';base64') or mime not in _IMAGE_MIMES:
                raise ValueError('rich_note_image_unsupported')
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error):
                raise ValueError('rich_note_image_unsupported') from None
            total += len(raw)
            if total > _MAX_IMAGE_TOTAL:
                raise ValueError('rich_note_attachment_too_large')
            image['src'] = 'data:' + mime + ';base64,' + base64.b64encode(raw).decode('ascii')
            continue
        if parsed.path != '/api/notes/attachment/file':
            raise ValueError('rich_note_image_unsupported')
        ids = parse_qs(parsed.query).get('id', [])
        if len(ids) != 1 or not ids[0].isdigit():
            raise ValueError('rich_note_image_unsupported')
        entry = by_id.get(int(ids[0]))
        if not entry:
            raise ValueError('rich_note_image_unavailable')
        if entry['mime'] not in _IMAGE_MIMES:
            raise ValueError('rich_note_image_unsupported')
        image['src'] = 'data:' + entry['mime'] + ';base64,' + entry['data']
    for link in soup.find_all('a'):
        parsed_link = urlparse(str(link.get('href') or ''))
        if parsed_link.scheme in ('http', 'https', 'mailto'):
            link['target'] = '_blank'
            link['rel'] = 'noopener noreferrer'
    def attributes(tag, name, value):
        if name == 'style':
            return True
        if tag == 'font' and name == 'size':
            return value in ('1', '2', '3', '4', '5', '6', '7')
        if tag == 'font' and name in ('color', 'face'):
            return len(value) <= 100 and all(c.isalnum() or c in '# ,.-' for c in value)
        if name in ('colspan', 'rowspan') and tag in ('td', 'th'):
            return value.isdigit() and 0 < int(value) <= 100
        if tag == 'img' and name == 'src':
            return value.startswith(tuple('data:' + mime + ';base64,' for mime in _IMAGE_MIMES))
        if tag == 'img' and name in ('alt', 'width', 'height'):
            return True
        if tag == 'a' and name == 'target':
            return value == '_blank'
        if tag == 'a' and name == 'rel':
            return value == 'noopener noreferrer'
        if tag == 'a' and name in ('href', 'title'):
            # Original attachment links are replaced by independent download buttons.
            url = urlparse(value)
            return url.scheme in ('http', 'https', 'mailto')
        return False
    cleaned = bleach.clean(str(soup), tags=_TAGS, attributes=attributes,
                           protocols=['http', 'https', 'mailto', 'data'], strip=True,
                           css_sanitizer=CSSSanitizer(allowed_css_properties=_STYLES))
    return cleaned, json.dumps(snapshots, ensure_ascii=True)
