"""Stable message evidence lookup with code-point quote positioning."""
import re


def _hits(body, quote):
    """Every occurrence of a quote; a masked quote stands for the original span it hides."""
    if not quote:
        return []
    try:
        from redact import MARK
    except ImportError:
        MARK = ''
    if MARK and MARK in quote:
        pattern = re.compile('.+?'.join(re.escape(part) for part in quote.split(MARK)), re.S)
        return [(match.start(), match.end()) for match in pattern.finditer(body)]
    found, start = [], 0
    while (at := body.find(quote, start)) >= 0:
        found.append((at, at + len(quote)))
        start = at + 1
    return found


def read_evidence(db, sid, reference, offset=None, quote=None):
    if offset is not None and (type(offset) is not int or offset < 0):
        raise ValueError('原文偏移无效')
    if quote is not None and not isinstance(quote, str):
        raise ValueError('原文引文无效')
    source = db.execute('SELECT path,framework,title FROM catalog_v5 WHERE sid=? ORDER BY path LIMIT 1',
                        (sid,)).fetchone()
    if not source:
        return dict(missing=True, reason='session_removed', title='')
    rows = db.execute("""SELECT m.id,m.path,m.body,m.role,m.occurred,s.framework,s.title
        FROM messages m JOIN catalog_v5 s ON s.path=m.path
        WHERE s.sid=? AND m.ref=? AND m.role!='metadata' ORDER BY m.id""",
                      (sid, reference)).fetchall()
    if not rows:
        return dict(missing=True, reason='message_changed', title=source['title'] or '')
    requested = offset
    row = next((item for item in rows if quote and requested is not None and
                any(start == requested for start, _ in _hits(item['body'], quote))), rows[0])
    text = row['body']
    if quote is None:
        position = dict(state='whole', offset=0, length=len(text))
    else:
        exact = next((span for span in _hits(text, quote)
                      if requested is not None and span[0] == requested), None)
        hits = [(candidate, span) for candidate in rows for span in _hits(candidate['body'], quote)]
        if exact:
            position = dict(state='exact', offset=exact[0], length=exact[1] - exact[0])
        elif len(hits) == 1:
            row, moved = hits[0]
            text = row['body']
            position = dict(state='moved', offset=moved[0], length=moved[1] - moved[0])
        else:
            position = dict(state='changed', offset=requested or 0, length=len(quote or ''))

    def neighbor(before):
        op, order = ('<', 'DESC') if before else ('>', 'ASC')
        item = db.execute(f"""SELECT role,body FROM messages WHERE path=? AND role!='metadata'
            AND id{op}? ORDER BY id {order} LIMIT 1""", (row['path'], row['id'])).fetchone()
        return dict(role=item['role'], text=item['body'][:450]) if item else None

    return dict(session=sid, text=text, role=row['role'], time=row['occurred'],
                framework=row['framework'], title=row['title'],
                previous=neighbor(True), following=neighbor(False), position=position)
