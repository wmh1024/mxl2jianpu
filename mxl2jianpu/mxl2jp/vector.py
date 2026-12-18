"""Read a vector score PDF by its glyph coordinates (route B1).

A PDF exported by notation software is not a picture of a score.  Every
notehead is a font glyph sitting at an exact coordinate, every stem and
beam is a drawn line, and the staff lines say where the pitches are.  So
this module does no recognition at all: it measures.  A notehead whose
origin lands on the third line *is* a B, with none of the uncertainty an
OCR engine or a vision model has to live with, and a whole score parses in
about a second.

The price is scope, and it is worth stating plainly.  What has been
verified is one kind of score: a single treble staff, one voice, exported
by Sibelius in its Helsinki music font (186 bars, checked note by note
against an independent parse).  Opus shares Sibelius's glyph layout and
usually works, but no Opus score has been through the same check.  These
are *not* supported, and the parser says so instead of guessing:

* piano grand staves, several parts, or several voices on one staff;
* MuseScore, Finale, Dorico and LilyPond fonts (different glyph layouts);
* bass or C clefs, clef changes, grace and cue notes, tuplets, repeats,
  16th and whole-bar rests, natural-sign key cancellations, and slurs or
  ties that run across a system break;
* tempo marks, rehearsal letters, hairpins, fingering and words, which are
  counted and reported as not carried rather than silently dropped.

Anything the parser cannot account for — an unknown music glyph, a stem
with no notehead, an accidental that matches no note — stops the parse
with the page and system named.  A bar that does not add up stops it too,
in :mod:`mxl2jp.transcription`.  The failure mode this is designed
against is not a crash; it is a clean-looking score with wrong notes in it.

All geometry is measured in staff spaces rather than points, so the same
code reads a part at any staff size.
"""
from __future__ import annotations

import statistics
from pathlib import Path

from . import transcription as tr

# Sibelius's glyph layout, inherited from Sonata: the treble clef is on the
# & key because it looks like one, and so on.  Only glyphs listed here are
# understood; anything else in a music font stops the parse.
CLEF = '&'
HEADS = {'œ': 'filled', '˙': 'half', 'w': 'whole'}
RESTS = {'‰': 'eighth', 'Œ': 'quarter', 'Ó': 'half'}
FLAGS = {'j', 'J'}                    # a single flag, stem up and stem down
ACCIDENTALS = {'#': 1, 'b': -1, 'n': 0}
ACCENT = '>'
DOT = '™'                             # in the Special font
TREMOLO = 'æ'                         # one glyph per slash, Special font
MAIN_GLYPHS = set(HEADS) | set(RESTS) | FLAGS | set(ACCIDENTALS) \
    | {CLEF, ACCENT} | set('0123456789')
SPECIAL_GLYPHS = {DOT, TREMOLO}
TEXT_GLYPHS = set('fpmqsz')           # dynamics, and q for a tempo beat

SIBELIUS_FONTS = ('Helsinki', 'Opus')
OTHER_MUSIC_FONTS = ('Bravura', 'Maestro', 'Petrucci', 'Emmentaler',
                     'Leland', 'Finale', 'MuseScore', 'Gonville', 'Petaluma',
                     'Inkpen', 'Reprise', 'Sebastian', 'Edwin', 'Leipzig')

# staff steps of a key signature in the treble clef, counted down from the
# top line (F5 is 0), in the order they are printed
SHARP_STEPS = [0, 3, -1, 2, 5, 1, 4]
FLAT_STEPS = [4, 1, 5, 2, 6, 3, 7]
BEAM_DURATIONS = {1: 'eighth', 2: '16th', 3: '32nd', 4: '64th'}


class Unsupported(Exception):
    """The PDF holds something this parser has not been verified on."""


# --------------------------------------------------------------------------
# getting the geometry out of the PDF
# --------------------------------------------------------------------------

def extract(path: str | Path) -> dict:
    """Chars, drawings, images and text spans for every page, as plain data.

    Keeping this separate from the parser means the parser can be tested on
    synthetic geometry, with no PDF and no copyrighted score in the repo.
    """
    try:
        import pymupdf
    except ImportError as exc:
        raise Unsupported(
            'reading a vector PDF needs PyMuPDF: pip install pymupdf') from exc
    path = Path(path)
    if not path.exists():
        raise Unsupported(f'{path} does not exist')
    with pymupdf.open(str(path)) as doc:
        pages = []
        for number, page in enumerate(doc, start=1):
            chars, texts = [], []
            for block in page.get_text('rawdict')['blocks']:
                for line in block.get('lines', []):
                    for span in line['spans']:
                        texts.append({'text': ''.join(c['c'] for c in span['chars']),
                                      'bbox': tuple(span['bbox']),
                                      'font': span['font'], 'size': span['size']})
                        for c in span['chars']:
                            chars.append({'c': c['c'], 'x': c['origin'][0],
                                          'y': c['origin'][1],
                                          'bbox': tuple(c['bbox']),
                                          'font': span['font'],
                                          'size': span['size']})
            drawings = []
            for d in page.get_drawings():
                items = []
                for item in d['items']:
                    kind, rest = item[0], item[1:]
                    points = []
                    for value in rest:
                        if hasattr(value, 'x'):
                            points.append((value.x, value.y))
                        elif hasattr(value, 'x0'):
                            points += [(value.x0, value.y0), (value.x1, value.y1)]
                    items.append((kind, points))
                r = d['rect']
                drawings.append({'type': d['type'], 'width': d.get('width') or 0.0,
                                 'rect': (r.x0, r.y0, r.x1, r.y1), 'items': items})
            images = [tuple(info['bbox']) for info in page.get_image_info()]
            pages.append({'number': number, 'width': page.rect.width,
                          'height': page.rect.height, 'chars': chars,
                          'texts': texts, 'drawings': drawings,
                          'images': images})
        return {'path': str(path), 'metadata': dict(doc.metadata or {}),
                'pages': pages}


def _lines(page: dict) -> list[dict]:
    """Every straight segment on a page, with its stroke width."""
    out = []
    for d in page['drawings']:
        if len(d['items']) != 1 or d['items'][0][0] != 'l':
            continue
        (x0, y0), (x1, y1) = d['items'][0][1][:2]
        out.append({'x0': x0, 'y0': y0, 'x1': x1, 'y1': y1,
                    'width': d['width'], 'type': d['type']})
    return out


def find_staves(page: dict) -> list[dict]:
    """Five evenly spaced long horizontal lines that start and end together."""
    horizontal = [ln for ln in _lines(page)
                  if abs(ln['y1'] - ln['y0']) < 0.05
                  and abs(ln['x1'] - ln['x0']) >= max(70.0, 0.16 * page['width'])]
    horizontal.sort(key=lambda ln: (ln['y0'], ln['x0']))
    staves, i = [], 0
    while i + 5 <= len(horizontal):
        group = horizontal[i:i + 5]
        gaps = [group[j + 1]['y0'] - group[j]['y0'] for j in range(4)]
        space = sum(gaps) / 4
        same_extent = (max(ln['x0'] for ln in group) - min(ln['x0'] for ln in group) < 3
                       and max(ln['x1'] for ln in group)
                       - min(ln['x1'] for ln in group) < 3)
        if 2.0 <= space <= 14.0 and same_extent \
                and all(abs(g - space) < 0.06 * space + 0.05 for g in gaps):
            staves.append({'page': page['number'], 'top': group[0]['y0'],
                           'bottom': group[-1]['y0'], 'space': space,
                           'x0': min(ln['x0'] for ln in group),
                           'x1': max(ln['x1'] for ln in group)})
            i += 5
        else:
            i += 1
    return staves


def probe(data: dict) -> dict:
    """What kind of PDF this is, and which route should take it.

    The answer comes from what is actually in the file — staff lines drawn
    as lines, glyphs in a music font, or one big photograph per page — not
    from the filename or the producer string, which a scan of a Sibelius
    printout would happily lie about.
    """
    pages = data['pages']
    staves = [find_staves(p) for p in pages]
    fonts: dict[str, int] = {}
    for p in pages:
        for c in p['chars']:
            if c['c'].strip():
                fonts[c['font']] = fonts.get(c['font'], 0) + 1
    music = {f: n for f, n in fonts.items()
             if any(name in f for name in SIBELIUS_FONTS + OTHER_MUSIC_FONTS)}
    sibelius = {f: n for f, n in music.items()
                if any(name in f for name in SIBELIUS_FONTS)}
    coverage = []
    for p in pages:
        area = sum(max(0.0, x1 - x0) * max(0.0, y1 - y0)
                   for x0, y0, x1, y1 in p['images'])
        coverage.append(min(1.0, area / (p['width'] * p['height']))
                        if p['width'] and p['height'] else 0.0)
    big_images = bool(coverage) and statistics.median(coverage) > 0.4
    n_staves = sum(len(s) for s in staves)
    glyphs = sum(music.values())

    if n_staves and sum(sibelius.values()) >= 10 and not big_images:
        kind, route = 'vector-sibelius', 'B1'
        advice = ('Vector PDF in a Sibelius music font. Route B1 (`vector`) '
                  'reads the glyph coordinates directly: seconds, and no '
                  'recognition to get wrong. It still refuses anything '
                  'outside a single treble staff in one voice.')
    elif n_staves and glyphs >= 10:
        kind, route = 'vector-other', 'A or B2'
        advice = ('Vector PDF, but not in a Sibelius music font, so the '
                  'glyph layout is not the one B1 has been verified on. '
                  'Use Audiveris (route A) if you have it, or transcribe '
                  'from rendered pages (route B2). If the original file '
                  'exists, asking its owner for a MusicXML export beats both.')
    elif n_staves and not big_images:
        kind, route = 'vector-outlines', 'A or B2'
        advice = ('The staff lines are drawn, but there is no music font: '
                  'the glyphs were probably converted to outlines, which '
                  'leaves B1 nothing to measure. Route A or B2.')
    elif big_images:
        kind, route = 'scanned', 'A or B2'
        advice = ('Scanned or photographed pages. Audiveris (route A) is '
                  'the stronger choice for a long or dense score; '
                  'transcribing bar by bar from images (route B2) needs '
                  'nothing installed and works well for a clean single line.')
    else:
        kind, route = 'unknown', 'look at it first'
        advice = ('No staves and no page-sized images. This may not be a '
                  'score at all; render a page with `pages` and look.')
    return {'kind': kind, 'route': route, 'advice': advice,
            'pages': len(pages), 'staves': n_staves,
            'staves_per_page': [len(s) for s in staves],
            'music_fonts': music, 'music_glyphs': glyphs,
            'image_coverage': [round(c, 3) for c in coverage],
            'creator': data['metadata'].get('creator') or '',
            'producer': data['metadata'].get('producer') or ''}


# --------------------------------------------------------------------------
# one system
# --------------------------------------------------------------------------

def _step(staff: dict, y: float) -> float:
    """Staff steps down from the top line: F5 is 0, E5 is 1, D4 is 9."""
    return (y - staff['top']) / (staff['space'] / 2)


def _pitch_of_step(step: int) -> tuple[str, int]:
    index = 5 * 7 + 3 - step          # F5, counting C as 0
    return 'CDEFGAB'[index % 7], index // 7


def _centre(char: dict) -> float:
    return (char['bbox'][0] + char['bbox'][2]) / 2


class _System:
    def __init__(self, page: dict, staff: dict, lo: float, hi: float,
                 label: str, warnings: list[str]):
        self.page, self.staff, self.label = page, staff, label
        self.sp = staff['space']
        self.warnings = warnings
        self.chars = [c for c in page['chars']
                      if lo <= c['y'] < hi and c['c'].strip()]
        self.lines = [ln for ln in _lines(page)
                      if lo <= (ln['y0'] + ln['y1']) / 2 < hi]
        self.drawings = [d for d in page['drawings']
                         if lo <= (d['rect'][1] + d['rect'][3]) / 2 < hi]
        self.music: list[dict] = []
        self.special: list[dict] = []
        self.text_glyphs: list[dict] = []
        self._sort_glyphs()

    def fail(self, message: str):
        raise Unsupported(f'{self.label}: {message}')

    def _sort_glyphs(self):
        for c in self.chars:
            font = c['font']
            if any(name in font for name in OTHER_MUSIC_FONTS):
                self.fail(f'the music font is {font}, whose glyph layout '
                          f'this parser has not been verified on. Use '
                          f'route A (Audiveris) or B2 (transcribe from '
                          f'images).')
            if not any(name in font for name in SIBELIUS_FONTS):
                continue
            if 'Special' in font:
                bucket, allowed = self.special, SPECIAL_GLYPHS
            elif 'Text' in font:
                bucket, allowed = self.text_glyphs, TEXT_GLYPHS
            else:
                bucket, allowed = self.music, MAIN_GLYPHS
            if c['c'] not in allowed:
                self.fail(
                    f'unknown music glyph {c["c"]!r} (U+{ord(c["c"]):04X}) '
                    f'in {font} at x={c["x"]:.0f}. It is probably a tuplet '
                    f'number, an ornament, a 16th rest, a repeat dot or '
                    f'another clef — none of which B1 carries yet. Rather '
                    f'than drop it quietly, the parse stops here; route A '
                    f'or B2 can read this score.')
            bucket.append(c)
            if 'Opus' in font and 'Opus' not in ' '.join(self.warnings):
                self.warnings.append(
                    'The music font is Opus. It shares Sibelius\'s glyph '
                    'layout with Helsinki, but no Opus score has been '
                    'checked note by note, so spot-check the result '
                    'against the page.')
            if c['c'] in ('b', 'n') and 'flat/natural' not in ' '.join(self.warnings):
                self.warnings.append(
                    'Flat/natural glyphs follow the Sonata layout Sibelius '
                    'inherited, but the verified score had neither, so '
                    'check those pitches against the page.')

    # -- structure --------------------------------------------------------

    def barlines(self) -> list[dict]:
        """Barline groups: a double bar is one boundary, not two bars."""
        top, bottom, sp = self.staff['top'], self.staff['bottom'], self.sp
        vertical = []
        for ln in self.lines:
            if abs(ln['x1'] - ln['x0']) > 0.05:
                continue
            y0, y1 = sorted((ln['y0'], ln['y1']))
            # exact, not approximate: a long stem can span nearly the
            # whole staff, and a loose tolerance turns it into a barline
            if abs(y0 - top) < 0.06 * sp + 0.05 and abs(y1 - bottom) < 0.06 * sp + 0.05:
                vertical.append({'x': ln['x0'], 'width': ln['width']})
        vertical.sort(key=lambda v: v['x'])
        groups: list[dict] = []
        for v in vertical:
            if groups and v['x'] - groups[-1]['lines'][-1]['x'] < 1.2 * sp:
                groups[-1]['lines'].append(v)
            else:
                groups.append({'lines': [v]})
        for g in groups:
            g['x'] = g['lines'][0]['x']
            g['end'] = g['lines'][-1]['x']
            g['thick'] = any(ln['width'] > 0.3 * sp for ln in g['lines'])
        # an initial barline sits on the left edge and ends no bar
        if groups and groups[0]['x'] <= self.staff['x0'] + 1.0 * sp:
            groups = groups[1:]
        self._groups = groups
        if not groups:
            self.fail('no barlines found, so there is no way to tell where '
                      'one bar ends and the next begins')
        return groups

    def clef(self) -> dict:
        clefs = [c for c in self.music if c['c'] == CLEF]
        if not clefs:
            self.fail('no treble clef. B1 reads a single treble staff; a '
                      'bass or C clef, or a staff whose clef is only on '
                      'the first system, needs route A or B2.')
        if len(clefs) > 1:
            self.fail('more than one clef in a system, which means a clef '
                      'change B1 does not carry')
        if abs(_step(self.staff, clefs[0]['y']) - 6) > 0.6:
            self.fail('the clef is not sitting on the G line')
        return clefs[0]

    def printed_bar_number(self) -> int | None:
        for t in self.page['texts']:
            x0, y0, x1, y1 = t['bbox']
            if t['text'].strip().isdigit() \
                    and abs(x0 - self.staff['x0']) < 1.2 * self.sp \
                    and self.staff['top'] - 6 * self.sp < y1 <= self.staff['top'] + 0.5 * self.sp:
                return int(t['text'].strip())
        return None

    # -- events -----------------------------------------------------------

    def events(self) -> list[dict]:
        sp, staff = self.sp, self.staff
        heads = [c for c in self.music if c['c'] in HEADS]
        if heads:
            size = statistics.median(c['size'] for c in heads)
            odd = [c for c in heads if not 0.88 * size <= c['size'] <= 1.12 * size]
            if odd:
                self.fail(f'{len(odd)} notehead(s) are a different size '
                          f'from the rest, which means grace or cue notes. '
                          f'B1 does not carry those yet.')
        barline_xs = {round(ln['x'], 2) for g in self._groups for ln in g['lines']}
        stems = []
        for ln in self.lines:
            if abs(ln['x1'] - ln['x0']) > 0.05 or ln['width'] > 0.3 * sp:
                continue
            y0, y1 = sorted((ln['y0'], ln['y1']))
            if y1 - y0 < 1.6 * sp or round(ln['x0'], 2) in barline_xs:
                continue
            # a stem can span almost exactly the staff; only the x of a
            # real barline rules a line out
            stems.append({'x': ln['x0'], 'y0': y0, 'y1': y1})
        beams = [d['rect'] for d in self.drawings
                 if d['type'] in ('f', 'fs')
                 and all(kind == 'l' for kind, _ in d['items'])
                 and d['rect'][2] - d['rect'][0] >= 0.6 * sp
                 and d['rect'][3] - d['rect'][1] <= 2.6 * sp]

        by_stem: dict[int, list[dict]] = {}
        whole: list[dict] = []
        for head in heads:
            step = _step(staff, head['y'])
            if abs(step - round(step)) > 0.18:
                self.fail(f'a notehead at x={head["x"]:.0f} sits '
                          f'{step:.2f} staff steps down, which is not a '
                          f'line or a space. The staff geometry is not '
                          f'what this parser expects.')
            head = {**head, 'step': int(round(step))}
            # a stem meets a head at one of its two edges.  In a dense run
            # of 16ths the neighbouring stem is also nearby, so proximity
            # to an edge is the test, not merely being in the vicinity.
            def edge_distance(s):
                return min(abs(s['x'] - head['x']),
                           abs(s['x'] - (head['bbox'][2] - 0.3 * sp)))
            candidates = [i for i, s in enumerate(stems)
                          if edge_distance(s) < 0.6 * sp
                          and s['y0'] - 0.9 * sp <= head['y'] <= s['y1'] + 0.9 * sp]
            candidates.sort(key=lambda i: edge_distance(stems[i]))
            if len(candidates) > 1 and edge_distance(stems[candidates[1]]) \
                    - edge_distance(stems[candidates[0]]) > 0.3 * sp:
                candidates = candidates[:1]
            if HEADS[head['c']] == 'whole':
                whole.append(head)
                continue
            if not candidates:
                self.fail(f'a {HEADS[head["c"]]} notehead at x={head["x"]:.0f} '
                          f'has no stem, so its duration cannot be read')
            if len(candidates) > 1:
                self.fail(f'a notehead at x={head["x"]:.0f} touches '
                          f'{len(candidates)} stems, which is what two '
                          f'voices on one staff look like. B1 reads one '
                          f'voice; route A flattens voices instead.')
            by_stem.setdefault(candidates[0], []).append(head)
        unused = [s for i, s in enumerate(stems) if i not in by_stem]
        if unused:
            self.fail(f'{len(unused)} stem(s) carry no notehead '
                      f'(first at x={unused[0]["x"]:.0f}). Something in '
                      f'this system is not being read, so the parse stops '
                      f'rather than produce a score with a hole in it.')

        flags: dict[int, int] = {}
        for c in self.music:
            if c['c'] not in FLAGS:
                continue
            near = [i for i, s in enumerate(stems) if abs(s['x'] - c['x']) < 0.7 * sp]
            if len(near) != 1:
                self.fail(f'a flag at x={c["x"]:.0f} does not belong to '
                          f'exactly one stem')
            flags[near[0]] = flags.get(near[0], 0) + 1

        out: list[dict] = []
        for i, group in by_stem.items():
            stem = stems[i]
            kinds = {HEADS[h['c']] for h in group}
            if len(kinds) > 1:
                self.fail(f'one stem at x={stem["x"]:.0f} carries both '
                          f'{" and ".join(sorted(kinds))} noteheads')
            n_beams = sum(
                1 for x0, y0, x1, y1 in beams
                if x0 - 0.3 * sp <= stem['x'] <= x1 + 0.3 * sp
                and (y0 - 1.3 * sp <= stem['y0'] <= y1 + 1.3 * sp
                     or y0 - 1.3 * sp <= stem['y1'] <= y1 + 1.3 * sp))
            if kinds == {'half'}:
                duration = 'half'
                if n_beams or flags.get(i):
                    self.fail(f'a half note at x={stem["x"]:.0f} appears '
                              f'to be beamed or flagged')
            elif n_beams:
                if n_beams not in BEAM_DURATIONS:
                    self.fail(f'{n_beams} beams on the stem at '
                              f'x={stem["x"]:.0f}, which is more than a '
                              f'64th note')
                duration = BEAM_DURATIONS[n_beams]
            elif flags.get(i):
                if flags[i] > 1:
                    self.fail(f'{flags[i]} flags on one stem at '
                              f'x={stem["x"]:.0f}')
                duration = 'eighth'
            else:
                duration = 'quarter'
            out.append({'type': 'note', 'x': min(h['x'] for h in group),
                        'centre': statistics.mean(_centre(h) for h in group),
                        'steps': sorted(h['step'] for h in group),
                        'duration': duration, 'stem': stem, 'dots': 0,
                        'tremolo': 0, 'marks': [], 'accidentals': {}})
        whole.sort(key=lambda h: h['x'])
        for head in whole:
            if out and out[-1].get('whole') \
                    and abs(head['x'] - out[-1]['x']) < 0.7 * sp:
                out[-1]['steps'] = sorted(out[-1]['steps'] + [head['step']])
                continue
            out.append({'type': 'note', 'x': head['x'], 'centre': _centre(head),
                        'steps': [head['step']], 'duration': 'whole',
                        'stem': None, 'dots': 0, 'tremolo': 0, 'marks': [],
                        'accidentals': {}, 'whole': True})
        for c in self.music:
            if c['c'] in RESTS:
                out.append({'type': 'rest', 'x': c['x'], 'centre': _centre(c),
                            'steps': [], 'duration': RESTS[c['c']],
                            'stem': None, 'dots': 0, 'tremolo': 0,
                            'marks': [], 'accidentals': {}})
        out.sort(key=lambda e: e['x'])
        notes = [e for e in out if e['type'] == 'note']
        for a, b in zip(notes, notes[1:]):
            if abs(b['centre'] - a['centre']) < 0.9 * sp:
                self.fail(f'two note events sit at almost the same place '
                          f'(x={a["x"]:.0f}), which is what two voices '
                          f'look like. B1 reads one voice.')
        self._attach_marks(out)
        return out

    def _attach_marks(self, events: list[dict]):
        sp = self.sp
        dots: dict[int, list[float]] = {}
        for c in self.special:
            if c['c'] == DOT:
                before = [i for i, e in enumerate(events)
                          if 0 < c['x'] - e['x'] < 4.0 * sp]
                if not before:
                    self.fail(f'an augmentation dot at x={c["x"]:.0f} '
                              f'follows no note or rest')
                dots.setdefault(before[-1], []).append(c['x'])
            elif c['c'] == TREMOLO:
                # slashes sit on the stem, or above the head when the note
                # is a whole note and has no stem to sit on
                hosts = [e for e in events if e['type'] == 'note']
                if not hosts:
                    self.fail('a tremolo slash with no note to sit on')
                def anchor(e):
                    return e['stem']['x'] if e['stem'] else e['centre']
                best = min(hosts, key=lambda e: abs(anchor(e) - _centre(c)))
                if abs(anchor(best) - _centre(c)) > 1.8 * sp:
                    self.fail(f'a tremolo slash at x={c["x"]:.0f} is not '
                              f'near any stem')
                best['tremolo'] += 1
        for i, xs in dots.items():
            # a chord may print a dot per notehead at one x; a double dot
            # prints two x positions
            clusters: list[float] = []
            for x in sorted(xs):
                if not clusters or x - clusters[-1] > 0.6 * sp:
                    clusters.append(x)
            events[i]['dots'] = len(clusters)
        for c in self.music:
            if c['c'] != ACCENT:
                continue
            notes = [e for e in events if e['type'] == 'note']
            if not notes:
                self.fail('an accent with no note under it')
            best = min(notes, key=lambda e: abs(e['centre'] - _centre(c)))
            if abs(best['centre'] - _centre(c)) > 1.8 * sp:
                self.fail(f'an accent at x={c["x"]:.0f} is not over any note')
            if 'accent' not in best['marks']:
                best['marks'].append('accent')
        for x, dynamic in self._dynamics():
            # a dynamic starts a little left of the note it belongs to
            after = [e for e in events if e['x'] >= x - 0.4 * sp]
            if not after or after[0]['x'] - x > 8 * sp:
                self.warnings.append(
                    f'{self.label}: a {dynamic} at x={x:.0f} could not be '
                    f'tied to a note and was not carried.')
                continue
            after[0]['dynamic'] = dynamic

    def _dynamics(self) -> list[tuple[float, str]]:
        glyphs = sorted((c for c in self.text_glyphs if c['c'] != 'q'),
                        key=lambda c: (round(c['y'], 1), c['x']))
        clusters: list[list[dict]] = []
        for c in glyphs:
            if clusters and abs(c['y'] - clusters[-1][-1]['y']) < 1.0 \
                    and c['x'] - clusters[-1][-1]['bbox'][2] < 0.7 * self.sp:
                clusters[-1].append(c)
            else:
                clusters.append([c])
        out = []
        for cluster in clusters:
            text = ''.join(c['c'] for c in cluster)
            if text in tr.DYNAMICS:
                out.append((cluster[0]['x'], text))
            else:
                self.warnings.append(
                    f'{self.label}: music text {text!r} is not a dynamic '
                    f'this parser knows and was not carried.')
        return out

    # -- key and time signatures -------------------------------------------

    def key_at(self, start_x: float, max_gap: float,
               available: list[dict]) -> tuple[int | None, list[dict]]:
        """A key signature starting just right of ``start_x``, if there is one.

        Accidentals have to arrive in the printed order, on the right staff
        steps, evenly spaced.  That is what separates a key signature from
        an accidental that happens to sit at the start of a bar.
        """
        near = sorted((c for c in available if c['x'] >= start_x - 0.3 * self.sp),
                      key=lambda c: c['x'])
        if not near or near[0]['x'] - start_x > max_gap:
            return None, []
        first = near[0]
        if first['c'] == 'n':
            self.fail('a key change with natural-sign cancellations, which '
                      'B1 does not read yet. Route A or B2, or state the '
                      'key with --key-change after removing the '
                      'cancellations from the source.')
        sequence = SHARP_STEPS if first['c'] == '#' else FLAT_STEPS
        used = []
        for c, step in zip(near, sequence):
            if c['c'] != first['c'] \
                    or abs(_step(self.staff, c['y']) - step) > 0.3:
                break
            if used and not 0.6 * self.sp <= c['x'] - used[-1]['x'] <= 2.2 * self.sp:
                break
            used.append(c)
        if not used:
            return None, []
        return (len(used) if first['c'] == '#' else -len(used)), used

    def time_signatures(self) -> list[dict]:
        digits = sorted((c for c in self.music if c['c'].isdigit()),
                        key=lambda c: c['x'])
        clusters: list[list[dict]] = []
        for c in digits:
            if clusters and c['x'] - max(d['x'] for d in clusters[-1]) < 2.6 * self.sp:
                clusters[-1].append(c)
            else:
                clusters.append([c])
        out = []
        for cluster in clusters:
            top = [c for c in cluster if _step(self.staff, c['y']) < 4]
            bottom = [c for c in cluster if _step(self.staff, c['y']) >= 4]
            if not top or not bottom:
                self.fail(f'digits at x={cluster[0]["x"]:.0f} do not make '
                          f'a time signature; a multirest count or a tuplet '
                          f'number would look like this, and B1 carries '
                          f'neither')
            num = int(''.join(c['c'] for c in sorted(top, key=lambda c: c['x'])))
            den = int(''.join(c['c'] for c in sorted(bottom, key=lambda c: c['x'])))
            out.append({'x': min(c['x'] for c in cluster), 'time': (num, den)})
        return out

    def curves(self) -> list[tuple[float, float]]:
        """Slur and tie arcs, as (start x, end x), duplicates removed."""
        seen, out = set(), []
        for d in self.drawings:
            arcs = [(points[0], points[-1]) for kind, points in d['items']
                    if kind == 'c' and len(points) >= 2]
            if not arcs:
                continue
            start, end = arcs[0]
            key = (round(start[0], 1), round(end[0], 1))
            if key in seen:
                continue
            seen.add(key)
            out.append((min(start[0], end[0]), max(start[0], end[0])))
        return out

    def not_carried(self) -> list[str]:
        notes = []
        if any(c['c'] == 'q' for c in self.text_glyphs):
            notes.append('a tempo mark')
        if any(kind == 're' for d in self.drawings for kind, _ in d['items']):
            notes.append('a boxed rehearsal letter')
        slanted = [ln for ln in self.lines
                   if abs(ln['x1'] - ln['x0']) > 6 * self.sp
                   and 0.05 < abs(ln['y1'] - ln['y0']) < 2 * self.sp]
        if slanted:
            notes.append('a hairpin')
        return notes


# --------------------------------------------------------------------------
# the whole score
# --------------------------------------------------------------------------

def parse(data: dict, time_changes: dict[int, tuple[int, int]] | None = None,
          key_changes: dict[int, int] | None = None,
          title: str = '', composer: str = '', part: str = '') -> dict:
    """A vector PDF as a transcription, ready for the shared validation.

    ``time_changes`` and ``key_changes`` are for what the page does not
    print.  Sibelius will happily hide a time signature, and then a whole
    section is off by the same amount with nothing in the file to say why.
    The parser will not invent the missing metre; whoever looked at the
    page states it, with evidence, and the bar check confirms it.
    """
    time_changes = time_changes or {}
    key_changes = key_changes or {}
    warnings: list[str] = []
    raw_bars: list[dict] = []
    curve_links: list[tuple[dict, dict]] = []
    pending_time: tuple[int, int] | None = None
    pending_key: int | None = None
    not_carried: list[str] = []
    layout_systems: list[dict] = []
    next_number: int | None = None

    for page in data['pages']:
        staves = find_staves(page)
        if not staves:
            if any(c['c'].strip() for c in page['chars']):
                warnings.append(f'page {page["number"]} has no staff and '
                                f'was skipped; check it is a cover or a '
                                f'title page rather than music.')
            continue
        for a, b in zip(staves, staves[1:]):
            if b['top'] < a['bottom']:
                raise Unsupported(f'page {page["number"]}: staves overlap, '
                                  f'so this is not one part read top to bottom')
        for ln in _lines(page):
            if abs(ln['x1'] - ln['x0']) > 0.05:
                continue
            y0, y1 = sorted((ln['y0'], ln['y1']))
            touched = [s for s in staves if y0 <= s['top'] + 2 and y1 >= s['bottom'] - 2]
            if len(touched) > 1:
                raise Unsupported(
                    f'page {page["number"]}: a barline joins '
                    f'{len(touched)} staves, which is a piano grand staff '
                    f'or a multi-part system. B1 reads one treble staff; '
                    f'use route A or B2 for this score.')

        for si, staff in enumerate(staves):
            # not the midpoint: dynamics and hairpins hang well below a
            # staff, while the next system's tempo mark sits close above
            # its own top line
            def boundary(above, below):
                return above['bottom'] + 0.58 * (below['top'] - above['bottom'])
            lo = boundary(staves[si - 1], staff) if si else -1e9
            hi = boundary(staff, staves[si + 1]) if si + 1 < len(staves) else 1e9
            label = f'page {page["number"]} system {si + 1}'
            system = _System(page, staff, lo, hi, label, warnings)
            groups = system.barlines()
            clef = system.clef()
            events = system.events()
            not_carried += [f'{label}: {n}' for n in system.not_carried()]

            printed = system.printed_bar_number()
            if next_number is None:
                next_number = printed or 1
            elif printed is not None and printed != next_number:
                system.fail(f'the printed bar number is {printed}, but '
                            f'counting barlines gives {next_number}. A '
                            f'repeat, a multirest or a missed system would '
                            f'do that, and none of them can be read by '
                            f'counting harder.')

            accidentals = [c for c in system.music if c['c'] in ACCIDENTALS]
            bars: list[dict] = []
            for gi, group in enumerate(groups):
                start = groups[gi - 1]['end'] if gi else staff['x0']
                bars.append({'number': next_number + gi, 'page': page['number'],
                             'x0': start, 'x1': group['x'], 'group': group,
                             'events': [e for e in events
                                        if start < e['x'] < group['x']
                                        or (gi == 0 and e['x'] < group['x'])],
                             'key': None, 'time': None, 'label': label})
            stray = [e for e in events if e['x'] >= groups[-1]['x']]
            if stray:
                system.fail(f'{len(stray)} event(s) sit after the last '
                            f'barline, so a bar is missing its boundary')
            for gi, group in enumerate(groups):
                if group['thick'] and not (gi == len(groups) - 1):
                    system.fail('a thick barline in mid-system, which is a '
                                'repeat. B1 does not carry repeats yet; '
                                'route A or B2 can.')

            # key: the system always states it, even when it is C major
            fifths, used = system.key_at(clef['bbox'][2], 1.4 * system.sp,
                                         accidentals)
            accidentals = [c for c in accidentals if c not in used]
            bars[0]['key'] = fifths if fifths is not None else 0
            if pending_key is not None and pending_key != bars[0]['key']:
                warnings.append(f'{label}: the cautionary key signature at '
                                f'the end of the last system said '
                                f'{pending_key} fifths, this system says '
                                f'{bars[0]["key"]}; the system itself won.')
            pending_key = None

            for gi, group in enumerate(groups[:-1]):
                if len(group['lines']) < 2:
                    continue            # a key change gets a double bar
                following = bars[gi + 1]
                fifths, used = system.key_at(group['end'], 1.6 * system.sp,
                                             [c for c in accidentals
                                              if c['x'] < following['x1']])
                if fifths is None:
                    continue
                first = following['events'][0]['x'] if following['events'] else following['x1']
                if first - used[-1]['bbox'][2] < 1.1 * system.sp:
                    continue            # an accidental hugging its note
                following['key'] = fifths
                accidentals = [c for c in accidentals if c not in used]

            if pending_time is not None:
                bars[0]['time'] = pending_time
                pending_time = None
            for sig in system.time_signatures():
                if sig['x'] >= groups[-1]['x']:
                    pending_time = sig['time']      # cautionary, next system
                    continue
                bar = next((b for b in bars if sig['x'] < b['x1']), None)
                if bar is None:
                    system.fail('a time signature outside every bar')
                if any(e['x'] < sig['x'] for e in bar['events']):
                    system.fail(f'a time signature partway through bar '
                                f'{bar["number"]}, which usually means a '
                                f'barline was missed')
                bar['time'] = sig['time']

            # cautionary key after the last barline
            tail = [c for c in accidentals if c['x'] >= groups[-1]['x']]
            if tail:
                fifths, used = system.key_at(groups[-1]['end'], 1.6 * system.sp,
                                             tail)
                pending_key = fifths
                accidentals = [c for c in accidentals if c not in used]
                if [c for c in accidentals if c['x'] >= groups[-1]['x']]:
                    system.fail('accidentals after the last barline that do '
                                'not make a key signature')

            for c in accidentals:
                step = _step(staff, c['y'])
                if abs(step - round(step)) > 0.3:
                    system.fail(f'an accidental at x={c["x"]:.0f} is not on '
                                f'a line or a space')
                step = int(round(step))
                candidates = [e for e in events
                              if e['type'] == 'note' and step in e['steps']
                              and -0.5 * system.sp < e['x'] - c['x'] < 5 * system.sp]
                if not candidates:
                    system.fail(f'the accidental {c["c"]!r} at x={c["x"]:.0f} '
                                f'matches no notehead to its right')
                best = min(candidates, key=lambda e: e['x'] - c['x'])
                if step in best['accidentals']:
                    system.fail(f'two accidentals for one notehead at '
                                f'x={best["x"]:.0f}')
                best['accidentals'][step] = ACCIDENTALS[c['c']]

            notes = [e for e in events if e['type'] == 'note']
            for start_x, end_x in system.curves():
                ends = []
                for x in (start_x, end_x):
                    if not notes:
                        system.fail('a slur or tie in a system with no notes')
                    best = min(notes, key=lambda e: abs(e['centre'] - x))
                    if abs(best['centre'] - x) > 2.4 * system.sp:
                        system.fail('a slur or tie runs off the end of the '
                                    'system. B1 does not join curves across '
                                    'a system break yet.')
                    ends.append(best)
                if ends[0] is ends[1]:
                    system.fail('a curve that starts and ends on one note')
                curve_links.append((ends[0], ends[1]))

            if groups[-1]['thick']:
                bars[-1]['thick_end'] = True
            # Where this system sits, for the original-staff comparison.
            # The clip reaches well above and below the staff, because
            # dynamics hang below and tempo and rehearsal marks sit above;
            # a tight clip crops exactly what the original was kept for.
            # Neighbouring systems' words reach into that band too, so the
            # layout also lists them as masks for the renderer to blank:
            # dynamics belong to the staff above them, everything else
            # (bar numbers, tempo, rehearsal letters, page furniture) to
            # the staff below, if any.
            sp = system.sp
            box = [max(0.0, staff['x0'] - 2 * sp),
                   max(0.0, staff['top'] - 6 * sp),
                   min(page['width'], staff['x1'] + 2 * sp),
                   min(page['height'], staff['bottom'] + 7 * sp)]
            masks = []
            tops = [t['top'] for t in staves]
            def owner(text, y0):
                if text in ('p', 'pp', 'ppp', 'f', 'ff', 'fff', 'mp',
                            'mf', 'sf', 'sfz', 'fp'):
                    above = [i for i, t in enumerate(tops) if t < y0]
                    return above[-1] if above else None
                below = [i for i, t in enumerate(tops) if t > y0]
                return below[0] if below else None
            words = [(t['text'].strip(), t['bbox']) for t in page['texts']
                     if t['text'].strip()
                     and ('Text' in t['font']
                          or not any(n in t['font']
                                     for n in SIBELIUS_FONTS))]
            words += [('', d['rect']) for d in page['drawings']
                      if any(k == 're' for k, _ in d['items'])]
            for text, (x0, y0, x1, y1) in words:
                if owner(text, y0) == si and box[1] <= y0 and y1 <= box[3]:
                    continue    # a word the clip would slice in half (a
                                # date, a page header) is masked instead
                if x1 > box[0] and x0 < box[2] and y1 > box[1] and y0 < box[3]:
                    masks.append([round(v, 2) for v in
                                  (x0 - 3, y0 - 3, x1 + 3, y1 + 3)])
            layout_systems.append({
                'page': page['number'],
                'box': [round(v, 2) for v in box],
                **({'masks': masks} if masks else {}),
                'bars': [{'number': b['number'],
                          'x0': round(b['x0'], 2), 'x1': round(b['x1'], 2),
                          'events': [round(e['x'], 2) for e in b['events']]}
                         for b in bars]})
            raw_bars += bars
            next_number += len(bars)

    if not raw_bars:
        raise Unsupported('no staves found anywhere in this PDF')
    if raw_bars[-1].get('thick_end'):
        raw_bars[-1]['final'] = True
    for bar in raw_bars[:-1]:
        if bar.get('thick_end'):
            raise Unsupported(f'{bar["label"]}: a thick barline ends bar '
                              f'{bar["number"]} in mid-score, which is a '
                              f'repeat. B1 does not carry repeats yet.')
    if not_carried:
        warnings.append('Not carried into the transcription (add them by '
                        'hand if they matter): ' + '; '.join(not_carried) + '.')

    # resolve key and time, applying what the reader of the page stated
    bars_out = []
    fifths, time = None, None
    ordered_events: list[dict] = []
    for bar in raw_bars:
        change = {}
        new_key = key_changes.get(bar['number'], bar['key'])
        if new_key is not None and new_key != fifths:
            fifths = new_key
            change['key'] = {'fifths': fifths}
        elif fifths is None:
            fifths = new_key or 0
            change['key'] = {'fifths': fifths}
        new_time = time_changes.get(bar['number'], bar['time'])
        if new_time is not None and tuple(new_time) != time:
            time = tuple(new_time)
            change['time'] = list(time)
        if time is None:
            raise Unsupported(
                'the first system prints no time signature, and the parser '
                'will not guess one from the bar lengths. Look at the page '
                'and state it with --time-change '
                f'{bar["number"]}=4/4 --evidence "time-signature='
                f'{bar["number"]}=1=what the page shows".')
        sounding: dict[tuple[str, int], int] = {}
        events_out = []
        for e in bar['events']:
            event = {'type': e['type'], 'duration': e['duration']}
            if e['type'] == 'note':
                pitches = []
                for step in e['steps']:
                    letter, octave = _pitch_of_step(step)
                    if step in e['accidentals']:
                        sounding[(letter, octave)] = e['accidentals'][step]
                    alter = sounding.get(
                        (letter, octave),
                        tr.key_alterations(fifths).get(letter, 0))
                    pitches.append(tr.pitch_name(letter, alter, octave))
                event['pitches'] = pitches
            if e['dots']:
                event['dots'] = e['dots']
            if e['tremolo']:
                event['tremolo'] = e['tremolo']
            if e['marks']:
                event['marks'] = e['marks']
            if e.get('dynamic'):
                event['dynamic'] = e['dynamic']
            e['out'] = event
            ordered_events.append(e)
            events_out.append(event)
        out = {'number': bar['number'], 'page': bar['page'], **change,
               'events': events_out}
        if bar.get('final'):
            out['final'] = True
        if bar['number'] in time_changes:
            # the comparison prints this beside the metre: the original
            # staff above it shows no time signature, and the reader
            # deserves to know the number came from a stated reading
            out['note'] = '原稿未印拍号，按谱面核对'
        bars_out.append(out)

    position = {id(e): i for i, e in enumerate(ordered_events)}
    for start, end in curve_links:
        common = [p for p in start['out'].get('pitches', [])
                  if p in end['out'].get('pitches', [])]
        adjacent = position[id(end)] == position[id(start)] + 1
        if adjacent and common:
            start['out']['tie_start'] = common
            end['out']['tie_stop'] = common
        else:
            start['out']['slur'] = 'start'
            end['out']['slur'] = 'stop'

    result = {'format': tr.FORMAT, 'version': tr.VERSION,
              'source': {'kind': 'vector',
                         'file': Path(data['path']).name,
                         'creator': data['metadata'].get('creator') or ''},
              'clef': {'sign': 'G', 'line': 2}, 'bars': bars_out,
              'layout': {'unit': 'points', 'systems': layout_systems}}
    for field, value in (('title', title), ('composer', composer),
                         ('part', part)):
        if value:
            result[field] = value
    if warnings:
        result['warnings'] = warnings
    return result
