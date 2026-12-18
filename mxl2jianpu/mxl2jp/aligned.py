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
# PyMuPDF's built-in CJK font: no font file to ship, and the digits in it
# are plain enough to read as jianpu figures
FONT = 'china-s'
DIGIT = 'tiro'      # Times: the CJK font sets Latin full-width, and a
                    # tremolo's slashes would march across the next bar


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
        font = FONT if cjk else DIGIT
        page.insert_text((x, y), run, fontname=font, fontsize=size, color=color)
        return x + pymupdf.get_text_length(run, fontname=font, fontsize=size)
    for ch in s:
        is_cjk = ord(ch) > 0x2E7F
        if cjk is None or is_cjk == cjk or ch == ' ':
            run, cjk = run + ch, cjk if ch == ' ' and cjk is not None else is_cjk
        else:
            x = flush(run, cjk, x); run, cjk = ch, is_cjk
    flush(run, cjk, x)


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
                         fontname=DIGIT, fontsize=8, color=(.5, .5, .5))
        return page

    page = new_page()
    title = data.get('title') or '简谱对照'
    _text(page, pymupdf, (MARGIN, 58), title, 20)
    sub = ' · '.join(x for x in (data.get('part'), data.get('composer'),
                                 '原谱五线谱与简谱对照') if x)
    _text(page, pymupdf, (MARGIN, 78), sub, 10.5, (.3, .3, .3))
    note = ('简谱在每行原谱下方，逐音对齐原谱音符的位置；/// 为轮指，'
            '双音上下叠写。' if kind == 'note-aligned' else
            '简谱在每行原谱下方，小节线与原谱对齐；小节内的间距按时值'
            '排布，不是逐音测量的。/// 为轮指，双音上下叠写。')
    _text(page, pymupdf, (MARGIN, 94), note, 8.5, (.35, .35, .35))
    y = 112.0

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
        row_h = clip_h + 66
        if y + row_h > PAGE_H - 28 and y > 120:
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

        jy = y + clip_h + 38            # baseline of the main figures
        drawn = []                      # (event, x) across the system, for arcs
        for place in system['bars']:
            bar = by_number[place['number']]
            labels = []
            if 'key' in bar and bar['key']['fifths'] != fifths:
                fifths = bar['key']['fifths']
                labels.append(jp.key_line(fifths))
            elif fifths is None:
                fifths = 0
            if 'time' in bar:
                time = tuple(bar['time'])
                labels.append(f'{time[0]}/{time[1]}')
            bx0, bx1 = X(place['x0']), X(place['x1'])
            page.draw_line((bx0, jy - 20), (bx0, jy + 18), width=.7)
            page.draw_line((bx1, jy - 20), (bx1, jy + 18), width=.7)
            if bar.get('final'):
                page.draw_line((bx1 + 3, jy - 20), (bx1 + 3, jy + 18), width=2)
            page.insert_text((bx0 + 2, jy - 24), str(place['number']),
                             fontname=DIGIT, fontsize=6.5, color=(.55, .55, .55))
            if labels:
                page.insert_text((bx0 + 16, jy - 24), '  '.join(labels),
                                 fontname=DIGIT, fontsize=9.5)
            if bar.get('note'):
                _text(page, pymupdf, (bx0 + 16 + 6 * len('  '.join(labels)), jy - 24), f'（{bar["note"]}）', 7.5, (.35, .35, .35))

            target = tr.bar_target(time)
            xs = [X(x) for x in _positions(bar, place, time)]
            events = bar['events']
            beats = [tr.event_beats(e, target) for e in events]
            onsets, cursor = [], Fraction(0)
            for b in beats:
                onsets.append(cursor)
                cursor += b
            lines = [UNDERLINES.get(e['duration'], 0) for e in events]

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
                    page.draw_line((xs[i], jy + 5 + (lev - 1) * 4),
                                   (xs[j] + 8, jy + 5 + (lev - 1) * 4),
                                   width=1)
                    i = j + 1

            tuplet_open = None
            for i, (event, x) in enumerate(zip(events, xs)):
                span = (xs[i + 1] if i + 1 < len(xs) else bx1) - x
                b = beats[i]
                dashes = int(b) - 1 if b >= 2 and b == int(b) else 0
                for d in range(dashes):
                    dx = x + span * (d + 1) / int(b)
                    page.draw_line((dx, jy - 4), (dx + 9, jy - 4), width=1.1)
                if event.get('dots') and not dashes:
                    for d in range(event['dots']):
                        page.draw_circle((x + 11 + d * 5, jy - 3), 1.2,
                                         fill=(0, 0, 0))
                if event['type'] == 'rest':
                    page.insert_text((x, jy), '0', fontname=DIGIT, fontsize=14)
                else:
                    pitches = sorted(
                        (tr.parse_pitch(p) for p in event['pitches']),
                        key=lambda p: (p[2], 'CDEFGAB'.index(p[0])),
                        reverse=True)
                    n = len(pitches)
                    for k, (step, alter, octave) in enumerate(pitches):
                        degree, acc, level = jp.to_jianpu(step, octave,
                                                          alter, fifths)
                        dy = jy - (n - 1 - k) * 13
                        if acc:
                            page.insert_text((x - 7, dy - 3), acc,
                                             fontname=DIGIT, fontsize=9)
                        page.insert_text((x, dy), str(degree), fontname=DIGIT,
                                         fontsize=14 if n == 1 else 12)
                        for t in range(level):
                            page.draw_circle((x + 4, dy - 13 - t * 4), 1.1,
                                             fill=(0, 0, 0))
                        for t in range(-level):
                            base = dy + (11 + lines[i] * 4
                                         if k == n - 1 else 4)
                            page.draw_circle((x + 4, base + t * 4), 1.1,
                                             fill=(0, 0, 0))
                    top = jy - (n - 1) * 13
                    if event.get('tremolo'):
                        page.insert_text(
                            (x - 1, top - 16),
                            '/' * min(int(event['tremolo']), 3),
                            fontname=DIGIT, fontsize=8)
                    if 'accent' in (event.get('marks') or []):
                        page.insert_text((x + 1, top - 16), '>',
                                         fontname=DIGIT, fontsize=9)
                tuplet = event.get('tuplet')
                if tuplet and tuplet.get('position') == 'start':
                    tuplet_open = (x, tuplet['actual'])
                elif tuplet and tuplet.get('position') == 'stop' and tuplet_open:
                    mid = (tuplet_open[0] + x) / 2
                    page.insert_text((mid, jy - 26), str(tuplet_open[1]),
                                     fontname=DIGIT, fontsize=8)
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
                shape.draw_bezier((x0 + 4, jy + 16), (x0 + 14, jy + 25),
                                  (x1 - 6, jy + 25), (x1 + 4, jy + 16))
                shape.finish(width=.8)
                shape.commit()
        y += row_h

    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    doc.close()
    src.close()
    return kind
