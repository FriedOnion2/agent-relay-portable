"""Search highlighting uses the same lexemes as the portable FTS index.

All offsets count Unicode code points in the original string. Only return plain
text and ranges. Presentation and escaping are the consumer's responsibility.
"""
from __future__ import annotations

import re
from itertools import islice

from .messages import text as message_text

LEXEMES = re.compile(r'[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+', re.UNICODE)
MAX_MATCHES = 500
WORD_TAIL = re.compile(r'[^\W_\u3400-\u9fff]+')


def query_words(query):
    if not isinstance(query, str):
        raise ValueError(message_text('err.invalid_search_field_type'))
    if len(query) > 256:
        raise ValueError(message_text('err.search_scope_is_too_large'))
    words = LEXEMES.findall(query.casefold())
    if len(words) > 32:
        raise ValueError(message_text('err.too_many_search_terms'))
    return list(dict.fromkeys(words))


def matcher(words):
    # Use a literal prefix in front of the boundary tests for fast scanning
    # of long logs. Chinese phrases can occur inside a longer run of Han.
    if not words:
        return None
    return re.compile('|'.join(re.escape(w) for w in sorted(words, key=len, reverse=True)))


def _word_char(char):
    return char.isalnum() and not '\u3400' <= char <= '\u9fff'


def spans(text, pattern, window=None):
    if not text or not pattern:
        return
    folded = text.casefold()
    cursor = original = expanded = 0
    stop = len(folded)
    while cursor < stop:
        match = pattern.search(folded, cursor, stop)
        if match is None:
            break
        start, end = match.span()
        if _word_char(folded[start]) and ((start and _word_char(folded[start - 1]))
                                          or (end < len(folded) and _word_char(folded[end]))):
            # Skip the containing token. A one-character query must not scan
            # every character of a long identifier one position at a time.
            tail = WORD_TAIL.match(folded, end, stop)
            cursor = tail.end() if tail else end
            continue
        cursor = end
        if window is not None:
            # Casefold can expand a code point, so leave room for the last hit.
            stop = min(stop, start + window * 3)
            window = None
        if len(folded) == len(text):
            yield start, end
            continue
        # Map expansions such as ß -> ss in one forward pass for the whole field.
        while expanded < start:
            expanded += len(text[original].casefold())
            original += 1
        begin = original - int(expanded > start)
        while expanded < end:
            expanded += len(text[original].casefold())
            original += 1
        yield begin, original


def snippet(text, pattern):
    if not pattern:
        return dict(snippet=text[:300], highlights=[])
    start = 0
    highlights = []
    for left, right in spans(text, pattern, window=300):
        if not highlights:
            start = max(0, left - min(80, max(0, 300 - (right - left))))
        if left >= start + 300:
            break
        highlights.append([left - start, min(300, right - start)])
        if right >= start + 300:
            break
    return dict(snippet=text[start:start + 300], highlights=highlights)


def _matches(payload, pattern):
    for field in ('title', 'cwd'):
        for start, end in spans(payload[field], pattern):
            yield dict(field=field, start=start, end=end)
    for ti, turn in enumerate(payload['turns']):
        for bi, block in enumerate(turn['blocks']):
            for field in ('text', 'name', 'arguments', 'output'):
                for start, end in spans(block.get(field), pattern):
                    yield dict(field=field, turn=ti, block=bi, start=start, end=end)


def locations(payload, pattern):
    hits = list(islice(_matches(payload, pattern), MAX_MATCHES + 1))
    return dict(matches=hits[:MAX_MATCHES], more_matches=len(hits) > MAX_MATCHES)
