"""The comparison PDF that keeps the original staff.

The re-engraved comparison (jianpu-ly's ``WithStaff``) proves less than it
looks like it proves: both staves come from the same numbers, so a wrong
pitch is wrong in both, in perfect agreement.  This module makes the other
kind.  Each system of the *original* PDF is clipped out whole — dynamics,
tempo words, rehearsal letters and all — and the jianpu is written directly
underneath it, with the barlines in the same places.  Disagreement between
the two lines is then visible, which is the entire point of a comparison.

How tightly the jianpu can be aligned depends on what the input route
measured, and the PDF says which kind it is on its first page:

* **note-aligned** — route B1 measured every notehead, so each figure sits
  under its own note.  Nothing is spaced by guesswork.
* **bar-aligned** — route B2 recorded where each system and barline sits
  on the page, but not every note.  Figures are spread inside their bar by
  duration.  The barlines are exact; the spacing inside a bar is arithmetic,
  and the header says so rather than pretending otherwise.
* no layout at all — this module refuses, and the caller falls back to the
  re-engraved comparison, labelled as re-engraved.

The layout lives in the transcription JSON (see :mod:`mxl2jp.transcription`):
systems with a page and a clip box, bars with their barline x positions, and
optionally the x of every event.  Coordinates are PDF points (B1) or
fractions of the page (B2, where an agent reads them off a rendered image).
"""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from . import jianpu as jp
from . import transcription as tr

PAGE_W, PAGE_H = 595.0, 842.0          # A4 portrait
MARGIN = 40.0
ROW_W = PAGE_W - 2 * MARGIN
UNDERLINES = {'eighth': 1, '16th': 2, '32nd': 3, '64th': 4}
# The jianpu here is drawn by hand, because its x positions belong to the
# original staff and no engraver will accept those as an instruction.  Its
# *look* does not have to differ, though, so the numbers below are measured
# off the jianpu-ly/LilyPond product rather than chosen: LilyPond sets the
# figures in NimbusSans-Bold (its Helvetica), the bar numbers and the key
# in a Century roman, and PyMuPDF's built-ins carry metric matches for
# both, so there is still no font file to ship.
FONT = 'china-ss'   # Songti, like LilyPond's serif CJK, not a Heiti
DIGIT = 'hebo'      # Helvetica-Bold, the figures
ROMAN = 'tiro'      # Times, standing in for LilyPond's Century roman
SIZE = 12.0         # LilyPond's figures are 10.96pt in a dense line; the
                    # original's spacing is roomier, so a touch larger
K = SIZE / 10.96    # every measured offset scales with the figures
CHORD_STEP = 9.93 * K
BAR_TOP, BAR_BOT = 12.45 * K, 7.48 * K
LINE_Y, LINE_GAP = 1.75 * K, 2.35 * K   # first underline, then each next
FIG_W = 6.09 * K                        # one bold figure


class NoLayout(Exception):
    """The transcription does not say where the music sits on the page."""


def layout_kind(data: dict) -> str | None:
    """``'note-aligned'``, ``'bar-aligned'``, or None when there is no layout.

    A partial layout counts as none for the missing part: original systems
    for half the piece and silence for the rest would be a worse comparison
    than an honestly re-engraved one, so the renderer refuses it below.
    """
    layout = data.get('layout') or {}
    systems = layout.get('systems') or []
    if not systems:
        return None
    bars = [b for s in systems for b in s.get('bars') or []]
    by_number = {b['number']: b for b in data.get('bars') or []}
    if bars and all(
            len(b.get('events') or [])
            == len(by_number.get(b.get('number'), {}).get('events') or [])
            and b.get('events')
            for b in bars):
        return 'note-aligned'
    return 'bar-aligned'


def _check_complete(data: dict) -> list[dict]:
    systems = (data.get('layout') or {}).get('systems') or []
    if not systems:
        raise NoLayout('the transcription has no "layout", so the original '
                       'systems cannot be clipped or aligned')
    want = [b['number'] for b in data['bars']]
    got = [b['number'] for s in systems for b in s.get('bars') or []]
    if got != want:
        missing = [n for n in want if n not in got]
        raise NoLayout(
            f'the layout covers {len(got)} of {len(want)} bars'
            + (f' (missing {missing[:8]})' if missing else ' (out of order)')
            + '. An original-staff comparison with systems missing would '
              'look complete and not be; record the rest of the layout, or '
              'drop --source for the re-engraved comparison.')
    return systems


def _positions(bar: dict, place: dict, time: tuple[int, int]) -> list[float]:
    """The x of every event in one bar, in the layout's own coordinates."""
    events = bar['events']
    measured = place.get('events') or []
    if len(measured) == len(events):
        return [float(x) for x in measured]
    # bar-aligned: spread by duration inside the music area of the bar.
    # The last event keeps its own width, so figures do not pile onto the
    # closing barline.
    target = tr.bar_target(time)
    x0 = float(place.get('music_x0', place['x0']))
    x1 = float(place['x1'])
    pad = (x1 - x0) * 0.04
    x0, x1 = x0 + pad, x1 - pad
    out, onset = [], Fraction(0)
    for event in events:
        out.append(x0 + (x1 - x0) * float(onset / target))
        onset += tr.event_beats(event, target)
    return out


def _beat_unit(time: tuple[int, int]) -> Fraction:
    """One beat in quarter notes; compound metres beat in dotted notes."""
    num, den = time
    unit = Fraction(4, den)
    return unit * 3 if den >= 8 and num % 3 == 0 and num > 3 else unit


def _text(page, pymupdf, pos, s, size, color=(0, 0, 0)):
    """Chinese in the CJK font, Latin and digits in Times, on one baseline."""
    x, y = pos
    run, cjk = '', None
    def flush(run, cjk, x):
        if not run:
            return x
        font = FONT if cjk else ROMAN
        page.insert_text((x, y), run, fontname=font, fontsize=size, color=color)
        return x + pymupdf.get_text_length(run, fontname=font, fontsize=size)
    for ch in s:
        is_cjk = ord(ch) > 0x2E7F
        if cjk is None or is_cjk == cjk or ch == ' ':
            run, cjk = run + ch, cjk if ch == ' ' and cjk is not None else is_cjk
        else:
            x = flush(run, cjk, x); run, cjk = ch, is_cjk
    flush(run, cjk, x)


def _width(pymupdf, s, size):
    return sum(pymupdf.get_text_length(
        ch, fontname=FONT if ord(ch) > 0x2E7F else ROMAN, fontsize=size)
        for ch in s)


def render_aligned(data: dict, source: str | Path, out: Path) -> str:
    """Write the original-staff comparison PDF.  Returns the alignment kind."""
    try:
        import pymupdf
    except ImportError as exc:
        raise NoLayout('the original-staff comparison needs PyMuPDF: '
                       'pip install pymupdf') from exc
    systems = _check_complete(data)
    kind = layout_kind(data) or 'bar-aligned'
    fractions = (data.get('layout') or {}).get('unit') == 'fractions'
    by_number = {b['number']: b for b in data['bars']}
    src = pymupdf.open(str(source))
    doc = pymupdf.open()

    def new_page():
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_text((PAGE_W / 2 - 8, PAGE_H - 18), str(len(doc)),
                         fontname=ROMAN, fontsize=8, color=(.5, .5, .5))
        return page

    page = new_page()
    title = data.get('title') or '简谱对照'
    # centred, serif and modest, the way LilyPond titles the other product
    _text(page, pymupdf, ((PAGE_W - _width(pymupdf, title, 17.4)) / 2, 52),
          title, 17.4)
    sub = '  '.join(x for x in (data.get('part'), data.get('composer')) if x)
    if sub:
        _text(page, pymupdf, ((PAGE_W - _width(pymupdf, sub, 12.3)) / 2, 72),
              sub, 12.3)
    _text(page, pymupdf, (MARGIN, 92), '原谱五线谱与简谱对照', 9, (.3, .3, .3))
    note = ('简谱在每行原谱下方，逐音对齐原谱音符的位置；/// 为轮指，'
            '双音上下叠写。' if kind == 'note-aligned' else
            '简谱在每行原谱下方，小节线与原谱对齐；小节内的间距按时值'
            '排布，不是逐音测量的。/// 为轮指，双音上下叠写。')
    _text(page, pymupdf, (MARGIN, 106), note, 8.5, (.35, .35, .35))
    y = 122.0

    fifths, time = None, (4, 4)
    for system in systems:
        src_page = src[system['page'] - 1]
        w, h = src_page.rect.width, src_page.rect.height

        def px(x, w=w):     # layout coordinate -> source PDF points
            return x * w if fractions else x

        def py(v, h=h):
            return v * h if fractions else v

        box = system['box']
        clip = pymupdf.Rect(px(box[0]), py(box[1]), px(box[2]), py(box[3]))
        clip &= src_page.rect
        scale = ROW_W / clip.width
        clip_h = clip.height * scale
        row_h = clip_h + 62
        if y + row_h > PAGE_H - 28 and y > 130:
            page = new_page()
            y = 40.0
        page.show_pdf_page(pymupdf.Rect(MARGIN, y, MARGIN + ROW_W, y + clip_h),
                           src, system['page'] - 1, clip=clip)
        for x0, y0, x1, y1 in system.get('masks') or []:
            r = pymupdf.Rect(px(x0), py(y0), px(x1), py(y1)) & clip
            if not r.is_empty:
                page.draw_rect(pymupdf.Rect(
                    MARGIN + (r.x0 - clip.x0) * scale - 1,
                    y + (r.y0 - clip.y0) * scale - 1,
                    MARGIN + (r.x1 - clip.x0) * scale + 1,
                    y + (r.y1 - clip.y0) * scale + 1),
                    color=None, fill=(1, 1, 1), width=0)

        def X(x, clip=clip, scale=scale):
            return MARGIN + (px(x) - clip.x0) * scale

        jy = y + clip_h + 40            # baseline of the main figures
        drawn = []                      # (event, x) across the system, for arcs
        for place in system['bars']:
            bar = by_number[place['number']]
            key_label = time_label = None
            if 'key' in bar and bar['key']['fifths'] != fifths:
                fifths = bar['key']['fifths']
                key_label = jp.key_line(fifths)
            elif fifths is None:
                fifths = 0
            if 'time' in bar:
                time = tuple(bar['time'])
                time_label = time
            bx0, bx1 = X(place['x0']), X(place['x1'])
            # LilyPond's barline spans the figures, not the whole row;
            # chords and accents are allowed to stand above it
            for bx in (bx0, bx1):
                page.draw_line((bx, jy - BAR_TOP), (bx, jy + BAR_BOT),
                               width=.95 * K)
            if bar.get('final'):
                page.draw_line((bx1 + 3.5 * K, jy - BAR_TOP),
                               (bx1 + 3.5 * K, jy + BAR_BOT), width=2.2 * K)
            page.insert_text((bx0 + 1.5, jy - BAR_TOP - 3),
                             str(place['number']), fontname=ROMAN,
                             fontsize=8.7, color=(.35, .35, .35))

            target = tr.bar_target(time)
            xs = [X(x) for x in _positions(bar, place, time)]
            events = bar['events']
            beats = [tr.event_beats(e, target) for e in events]
            onsets, cursor = [], Fraction(0)
            for b in beats:
                onsets.append(cursor)
                cursor += b
            lines = [UNDERLINES.get(e['duration'], 0) for e in events]

            # The key and the time signature go in the line, the way
            # LilyPond sets them, whenever the original left room before
            # the first note (it usually did: clef and key signature sat
            # there).  A mid-system change can be too tight, and then the
            # label goes above the row instead of on top of a figure —
            # the one place the spacing really is the original's to decide.
            want = ((pymupdf.get_text_length(key_label, fontname=ROMAN,
                                             fontsize=13.8) + 4)
                    if key_label else 0) + (11 if time_label else 0)
            if want:
                inline = xs and xs[0] - bx0 > want + 7
                lx = bx0 + 4 if inline else bx0 + 2
                ly = jy if inline else jy - BAR_TOP - 13
                if key_label:
                    page.insert_text((lx, ly), key_label, fontname=ROMAN,
                                     fontsize=13.8 if inline else 11)
                    lx += pymupdf.get_text_length(
                        key_label, fontname=ROMAN,
                        fontsize=13.8 if inline else 11) + 4
                if time_label:
                    if inline:      # stacked, no slash, as engraved
                        for v, dy in ((time_label[0], -1.5 * K),
                                      (time_label[1], 8 * K)):
                            t = str(v)
                            page.insert_text(
                                (lx + (7 - pymupdf.get_text_length(
                                    t, fontname='tibo', fontsize=10.5)) / 2,
                                 jy + dy), t, fontname='tibo', fontsize=10.5)
                    else:
                        page.insert_text((lx, ly),
                                         f'{time_label[0]}/{time_label[1]}',
                                         fontname=ROMAN, fontsize=11)
            if bar.get('note'):
                _text(page, pymupdf, (bx0 + 16, jy - BAR_TOP - 3),
                      f'（{bar["note"]}）', 7.5, (.35, .35, .35))

            # underlines join inside a beat, the way beams do; joining a
            # whole bar would claim a grouping the music does not have
            unit = _beat_unit(time)
            for lev in (1, 2, 3, 4):
                i = 0
                while i < len(events):
                    if lines[i] < lev:
                        i += 1
                        continue
                    j = i
                    while (j + 1 < len(events) and lines[j + 1] >= lev
                           and onsets[j + 1] // unit == onsets[i] // unit):
                        j += 1
                    uy = jy + LINE_Y + (lev - 1) * LINE_GAP
                    page.draw_line((xs[i], uy), (xs[j] + FIG_W, uy),
                                   width=.5 * K)
                    i = j + 1

            tuplet_open = None
            for i, (event, x) in enumerate(zip(events, xs)):
                span = (xs[i + 1] if i + 1 < len(xs) else bx1) - x
                b = beats[i]
                dashes = int(b) - 1 if b >= 2 and b == int(b) else 0
                for d in range(dashes):
                    dx = x + span * (d + 1) / int(b)
                    page.draw_line((dx, jy - 3 * K), (dx + 5.5 * K, jy - 3 * K), width=1.1 * K)
                if event.get('dots') and not dashes:
                    for d in range(event['dots']):
                        page.draw_circle((x + FIG_W + 2.5 * K + d * 4 * K,
                                          jy - 2 * K), .95 * K,
                                         fill=(0, 0, 0))
                if event['type'] == 'rest':
                    page.insert_text((x, jy), '0', fontname=DIGIT, fontsize=SIZE)
                else:
                    pitches = sorted(
                        (tr.parse_pitch(p) for p in event['pitches']),
                        key=lambda p: (p[2], 'CDEFGAB'.index(p[0])),
                        reverse=True)
                    n = len(pitches)
                    for k, (step, alter, octave) in enumerate(pitches):
                        degree, acc, level = jp.to_jianpu(step, octave,
                                                          alter, fifths)
                        dy = jy - (n - 1 - k) * CHORD_STEP
                        if acc:
                            page.insert_text((x - 6 * K, dy - 2 * K), acc,
                                             fontname=DIGIT, fontsize=8 * K)
                        # chords keep the full size, as LilyPond sets them
                        page.insert_text((x, dy), str(degree), fontname=DIGIT,
                                         fontsize=SIZE)
                        # octave dots hug the figure (or the lowest
                        # underline), they do not float a row away
                        for t in range(level):
                            page.draw_circle(
                                (x + FIG_W / 2, dy - 11.2 * K - t * 3.4 * K),
                                1.0 * K, fill=(0, 0, 0))
                        for t in range(-level):
                            base = (jy + LINE_Y + (lines[i] - 1) * LINE_GAP
                                    + 3.6 * K if k == n - 1 and lines[i]
                                    else dy + 4.6 * K)
                            page.draw_circle((x + FIG_W / 2, base + t * 3.4 * K),
                                             1.0 * K, fill=(0, 0, 0))
                    top = jy - (n - 1) * CHORD_STEP
                    if event.get('tremolo'):
                        # three short slashes at the figure's shoulder,
                        # the shape LilyPond draws, not /// overhead
                        for t in range(min(int(event['tremolo']), 3)):
                            sx = x + FIG_W - .5 * K + t * 2.2 * K
                            page.draw_line((sx, jy - 1.8 * K),
                                           (sx + 2.6 * K, jy - 6.8 * K),
                                           width=.55 * K)
                    if 'accent' in (event.get('marks') or []):
                        page.insert_text((x + .8 * K, top - 10.5 * K), '>',
                                         fontname=ROMAN, fontsize=7.5 * K)
                tuplet = event.get('tuplet')
                if tuplet and tuplet.get('position') == 'start':
                    tuplet_open = (x, tuplet['actual'])
                elif tuplet and tuplet.get('position') == 'stop' and tuplet_open:
                    mid = (tuplet_open[0] + x) / 2
                    page.insert_text((mid, jy - BAR_TOP - 3),
                                     str(tuplet_open[1]),
                                     fontname=ROMAN, fontsize=8.7)
                    tuplet_open = None
                drawn.append((event, x))

        # ties and slurs, inside the system they were drawn in.  A curve
        # that leaves the system is not faked across the page break.
        open_slur = None
        for i, (event, x) in enumerate(drawn):
            arcs = []
            if event.get('tie_start') and i + 1 < len(drawn):
                arcs.append((x, drawn[i + 1][1]))
            if event.get('slur') == 'start':
                open_slur = x
            elif event.get('slur') == 'stop' and open_slur is not None:
                arcs.append((open_slur, x))
                open_slur = None
            for x0, x1 in arcs:
                shape = page.new_shape()
                depth = min(7.0, 3.5 + abs(x1 - x0) / 22)
                shape.draw_bezier((x0 + FIG_W / 2, jy + 11 * K),
                                  (x0 + (x1 - x0) * .25, jy + (11 + depth) * K),
                                  (x0 + (x1 - x0) * .75, jy + (11 + depth) * K),
                                  (x1 + FIG_W / 2, jy + 11 * K))
                shape.finish(width=.7 * K)
                shape.commit()
        y += row_h

    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    doc.close()
    src.close()
    return kind
