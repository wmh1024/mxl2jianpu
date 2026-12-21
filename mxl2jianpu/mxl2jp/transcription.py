"""The shared transcription format for the two AI-native input routes.

Route B1 (``vector``) reads glyph coordinates out of a vector PDF, and route
B2 asks a vision model to transcribe a scan bar by bar.  Both produce the
JSON described here, and both then go through the same validation and the
same conversion to MusicXML, which is where they join the OCR route.  Having
one format means the hard check — every bar must add up to its time signature
exactly — cannot be present in one route and missing in the other.

The format is deliberately small, because a vision model has to write it by
hand without inventing fields::

    {
      "format": "mxl2jianpu-transcription",
      "version": 1,
      "title": "…", "composer": "…", "part": "…",
      "bars": [
        {"number": 1, "page": 1, "key": {"fifths": 2}, "time": [4, 4],
         "events": [
           {"type": "note", "pitches": ["D4", "F#4"], "duration": "eighth"},
           {"type": "rest", "duration": "eighth"},
           {"type": "note", "pitches": ["A4"], "duration": "half",
            "dots": 1, "tremolo": 3}
         ]}
      ],
      "uncertain": [
        {"bar": 12, "page": 1, "what": "second note could be E4 or F4"}
      ]
    }

Pitches are the *sounding* pitches, spelled as printed (``F#4``, ``Bb3``).
``key`` and ``time`` appear on the first bar and again only where they
change.  Unknown fields are rejected rather than ignored: a model that
writes ``"articulation"`` instead of ``"marks"`` should hear about it, not
lose the marking silently.

An optional ``layout`` says where the music sits in the source PDF, which
is what lets the comparison PDF keep the original staff instead of
re-engraving one from the same numbers (see :mod:`mxl2jp.aligned`).  B1
fills it in exactly, in PDF points, down to every notehead.  B2 records
what an agent can honestly read off a rendered page: each system's box and
its barlines, as fractions of the page, with no per-note positions::

    "layout": {"unit": "fractions", "systems": [
      {"page": 1, "box": [0.07, 0.10, 0.93, 0.20], "bars": [
        {"number": 1, "x0": 0.08, "music_x0": 0.20, "x1": 0.35},
        {"number": 2, "x0": 0.35, "x1": 0.55}]}]}

``box`` clips the whole system, so give it room above and below the staff:
dynamics hang well below, tempo words and rehearsal letters sit above, and
a tight box crops exactly the markings the original was kept for.
``music_x0`` is where the first note could be, past the clef and key
signature; without it the first bar's figures start under the clef.

What the format cannot say, on purpose: multiple voices, grace notes, and
incomplete (pickup) bars.  The downstream engraving has no honest way to
render those yet, so the format refuses them instead of approximating.
Tuplets are supported, including rests inside a tuplet.
"""
from __future__ import annotations

import json
import math
import re
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree as ET

FORMAT = 'mxl2jianpu-transcription'
VERSION = 1

# duration name -> length in quarter notes, before dots and tuplets
DURATIONS = {
    'breve': Fraction(8), 'whole': Fraction(4), 'half': Fraction(2),
    'quarter': Fraction(1), 'eighth': Fraction(1, 2),
    '16th': Fraction(1, 4), '32nd': Fraction(1, 8), '64th': Fraction(1, 16),
}

# marks the engraving knows how to print (see marks.py)
ARTICULATIONS = {'staccato', 'staccatissimo', 'accent', 'strong-accent',
                 'tenuto', 'marcato', 'fermata', 'breath-mark',
                 'up-bow', 'down-bow'}
TECHNICAL = {'open', 'snap-pizzicato', 'stopped'}
DYNAMICS = {'p', 'pp', 'ppp', 'pppp', 'f', 'ff', 'fff', 'ffff',
            'mp', 'mf', 'sf', 'sfz', 'fp'}

TOP_KEYS = {'format', 'version', 'source', 'title', 'composer', 'part',
            'clef', 'bars', 'uncertain', 'warnings', 'layout'}
BAR_KEYS = {'number', 'page', 'key', 'time', 'rehearsal', 'tempo', 'words',
            'repeat_start', 'repeat_end', 'final', 'events', 'note'}
EVENT_KEYS = {'type', 'pitches', 'duration', 'dots', 'tuplet', 'tremolo',
              'marks', 'dynamic', 'fingering', 'slur', 'tie_start',
              'tie_stop', 'uncertain', 'note'}
UNCERTAIN_KEYS = {'bar', 'page', 'what', 'candidates'}

PITCH = re.compile(r'^([A-G])(#{1,2}|b{1,2}|n)?(-?\d)$')
ALTER = {None: 0, 'n': 0, '#': 1, '##': 2, 'b': -1, 'bb': -2}
ACCIDENTAL_NAME = {-2: 'flat-flat', -1: 'flat', 0: 'natural',
                   1: 'sharp', 2: 'double-sharp'}


class TranscriptionError(ValueError):
    """The transcription is malformed, or a bar does not add up."""


def parse_pitch(text: str) -> tuple[str, int, int]:
    """``'F#4'`` -> ``('F', 1, 4)``; ``'Bb3'`` -> ``('B', -1, 3)``."""
    m = PITCH.match(str(text).strip())
    if not m:
        raise TranscriptionError(
            f'cannot read pitch {text!r}; want a letter, an optional '
            f'#/b/n, and an octave, like "F#4" or "Bb3"')
    step, acc, octave = m.groups()
    return step, ALTER[acc], int(octave)


def pitch_name(step: str, alter: int, octave: int) -> str:
    return step + {0: '', 1: '#', 2: '##', -1: 'b', -2: 'bb'}[alter] + str(octave)


def key_alterations(fifths: int) -> dict[str, int]:
    """Which steps a key signature alters: ``{'F': 1, 'C': 1}`` for D major."""
    sharps = ['F', 'C', 'G', 'D', 'A', 'E', 'B']
    flats = ['B', 'E', 'A', 'D', 'G', 'C', 'F']
    if fifths > 0:
        return {s: 1 for s in sharps[:fifths]}
    if fifths < 0:
        return {s: -1 for s in flats[:(-fifths)]}
    return {}


def jianpu_tuplet_normal(actual: int) -> int:
    """The ``normal`` jianpu-ly assumes for ``actual``.

    jianpu-ly spells a tuplet ``3[ … ]`` and infers what the three fit into,
    so a transcription whose ``normal`` disagrees with that inference would
    engrave at the wrong length.  The inference covers the standard cases
    (3:2, 2:3, 5:4, 6:4, 7:4, 4:6); anything else is refused up front.
    """
    i = 2
    while i < actual:
        i *= 2
    return actual * 3 // 2 if i == actual else i // 2


def event_beats(event: dict, target: Fraction | None = None) -> Fraction:
    """Sounding length of one event in quarter notes, exactly."""
    if event.get('duration') == 'bar':
        if target is None:
            raise TranscriptionError('a whole-bar rest needs its bar length')
        return target
    beats = DURATIONS[event['duration']]
    add = beats
    for _ in range(int(event.get('dots') or 0)):
        add /= 2
        beats += add
    tuplet = event.get('tuplet')
    if tuplet:
        beats = beats * int(tuplet['normal']) / int(tuplet['actual'])
    return beats


def bar_target(time: tuple[int, int]) -> Fraction:
    return Fraction(time[0] * 4, time[1])


def _unknown(obj: dict, allowed: set[str], where: str, problems: list[str]):
    for key in sorted(set(obj) - allowed):
        problems.append(f'{where}: unknown field {key!r} '
                        f'(allowed: {", ".join(sorted(allowed))})')


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_layout(data: dict, problems: list[str]) -> None:
    """Layout, when present, must be usable rather than decorative."""
    layout = data.get('layout')
    if layout is None:
        return
    if not isinstance(layout, dict) or set(layout) - {'unit', 'systems'} \
            or layout.get('unit') not in ('points', 'fractions') \
            or not isinstance(layout.get('systems'), list) \
            or not layout['systems']:
        problems.append('"layout" must look like {"unit": "points"|'
                        '"fractions", "systems": [...]}')
        return
    bars = {b.get('number'): b for b in data.get('bars') or []
            if isinstance(b, dict)}
    seen = []
    def number(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    for si, system in enumerate(layout['systems'], 1):
        where = f'layout system {si}'
        if not isinstance(system, dict) or set(system) - {'page', 'box', 'bars', 'masks'} \
                or not (_is_int(system.get('page')) and system['page'] >= 1) \
                or not (isinstance(system.get('box'), list)
                        and len(system['box']) == 4
                        and all(number(v) for v in system['box'])
                        and system['box'][0] < system['box'][2]
                        and system['box'][1] < system['box'][3]) \
                or not isinstance(system.get('bars'), list) or not system['bars']:
            problems.append(f'{where}: want {{"page": 1, "box": [x0, y0, x1, y1], '
                            f'"bars": [...]}} with a box that has area')
            continue
        for place in system['bars']:
            if not isinstance(place, dict) \
                    or set(place) - {'number', 'x0', 'x1', 'music_x0', 'events'} \
                    or place.get('number') not in bars \
                    or not (number(place.get('x0')) and number(place.get('x1'))
                            and place['x0'] < place['x1']):
                problems.append(f'{where}: each bar wants a "number" that exists '
                                f'and barline positions "x0" < "x1"')
                continue
            seen.append(place['number'])
            events = place.get('events')
            if events is not None and (
                    not isinstance(events, list)
                    or len(events) != len(bars[place['number']].get('events') or [])
                    or not all(number(x) for x in events)
                    or list(events) != sorted(events)):
                problems.append(
                    f'{where} bar {place["number"]}: "events" must hold one '
                    f'increasing x per transcribed event, or be left out '
                    f'entirely for bar-level alignment. Half-measured '
                    f'positions would align the wrong figures to the '
                    f'wrong notes.')
    if len(seen) != len(set(seen)):
        problems.append('the layout places a bar more than once')


def validate(data: dict) -> list[str]:
    """Every problem with a transcription, in reading order.

    An empty list means the transcription may become MusicXML.  Duration
    arithmetic is exact (``Fraction``), so a triplet bar either adds up or
    it does not — there is no tolerance for a model to hide a misread rest
    inside.  Uncertain readings count as problems too: they have to be
    resolved by a person, or accepted explicitly with ``--allow-uncertain``.
    """
    problems: list[str] = []
    if not isinstance(data, dict):
        return ['the transcription must be a JSON object']
    _unknown(data, TOP_KEYS, 'top level', problems)
    if data.get('format') != FORMAT:
        problems.append(f'"format" must be {FORMAT!r}, got {data.get("format")!r}')
    if data.get('version') != VERSION:
        problems.append(f'"version" must be {VERSION}, got {data.get("version")!r}')
    for field in ('title', 'composer', 'part'):
        if field in data and not isinstance(data[field], str):
            problems.append(f'{field!r} must be a string')
    clef = data.get('clef') or {'sign': 'G', 'line': 2}
    if not isinstance(clef, dict) or clef.get('sign') not in ('G', 'F', 'C') \
            or not _is_int(clef.get('line', 2)):
        problems.append('"clef" must look like {"sign": "G", "line": 2}')

    bars = data.get('bars')
    if not isinstance(bars, list) or not bars:
        problems.append('"bars" must be a non-empty list')
        return problems

    fifths: int | None = None
    time: tuple[int, int] | None = None
    number: int | None = None
    slur_open: int | None = None
    ties_open: dict[str, int] = {}

    for index, bar in enumerate(bars):
        where = f'bar {bar.get("number", index + 1) if isinstance(bar, dict) else index + 1}'
        if not isinstance(bar, dict):
            problems.append(f'{where}: must be an object')
            continue
        _unknown(bar, BAR_KEYS, where, problems)

        if 'number' in bar and not _is_int(bar['number']):
            problems.append(f'{where}: "number" must be an integer')
            bar = {**bar, 'number': (number or 0) + 1}
        expected = bar.get('number', (number or 0) + 1) if number is None \
            else number + 1
        if bar.get('number', expected) != expected:
            problems.append(
                f'{where}: bars must run consecutively; expected '
                f'{expected} here, got {bar.get("number")}. A skipped or '
                f'repeated bar usually means a system was miscounted.')
        number = bar.get('number', expected)
        where = f'bar {number}'

        if 'page' in bar and not (_is_int(bar['page']) and bar['page'] >= 1):
            problems.append(f'{where}: "page" must be a positive integer')
        if 'key' in bar:
            key = bar['key']
            if not isinstance(key, dict) or set(key) - {'fifths', 'mode'} \
                    or not _is_int(key.get('fifths')) \
                    or not -7 <= key['fifths'] <= 7:
                problems.append(f'{where}: "key" must look like '
                                f'{{"fifths": 2}} with fifths in -7..7')
            else:
                fifths = key['fifths']
        if 'time' in bar:
            t = bar['time']
            if not (isinstance(t, list) and len(t) == 2
                    and all(_is_int(x) and x > 0 for x in t)
                    and t[1] in (1, 2, 4, 8, 16, 32)):
                problems.append(f'{where}: "time" must look like [6, 8]')
            else:
                time = (t[0], t[1])
        if index == 0 and (fifths is None or time is None):
            problems.append(f'{where}: the first bar must state "key" and '
                            f'"time" explicitly, even for C major and 4/4')
            fifths = 0 if fifths is None else fifths
            time = time or (4, 4)

        tempo = bar.get('tempo')
        if tempo is not None and not (
                isinstance(tempo, dict)
                and tempo.get('beat', 'quarter') in DURATIONS
                and isinstance(tempo.get('per_minute'), (int, float))):
            problems.append(f'{where}: "tempo" must look like '
                            f'{{"beat": "quarter", "per_minute": 120}}')
        if 'words' in bar and not (isinstance(bar['words'], list)
                                   and all(isinstance(w, str)
                                           for w in bar['words'])):
            problems.append(f'{where}: "words" must be a list of strings')

        events = bar.get('events')
        if not isinstance(events, list) or not events:
            problems.append(f'{where}: "events" must be a non-empty list; '
                            f'a silent bar is one rest with duration "bar"')
            continue

        target = bar_target(time)
        total = Fraction(0)
        countable = True
        tuplet_state: tuple[int, int] | None = None
        tuplet_count = 0

        for ei, event in enumerate(events, start=1):
            at = f'{where} event {ei}'
            if not isinstance(event, dict):
                problems.append(f'{at}: must be an object')
                countable = False
                continue
            _unknown(event, EVENT_KEYS, at, problems)
            kind = event.get('type')
            if kind not in ('note', 'rest'):
                problems.append(f'{at}: "type" must be "note" or "rest", '
                                f'got {kind!r}')
                countable = False
                continue
            duration = event.get('duration')
            if duration == 'bar':
                if kind != 'rest' or len(events) != 1:
                    problems.append(f'{at}: duration "bar" is a whole-bar '
                                    f'rest and must be the only event')
                    countable = False
                if event.get('dots') or event.get('tuplet'):
                    problems.append(f'{at}: a whole-bar rest takes no dots '
                                    f'or tuplet')
            elif duration not in DURATIONS:
                problems.append(f'{at}: "duration" must be one of '
                                f'{", ".join(DURATIONS)} or "bar", '
                                f'got {duration!r}')
                countable = False
                continue
            dots = event.get('dots', 0)
            if not _is_int(dots) or not 0 <= dots <= 2:
                problems.append(f'{at}: "dots" must be 0, 1 or 2')
                countable = False

            pitches: list[str] = []
            if kind == 'note':
                raw = event.get('pitches')
                if not isinstance(raw, list) or not raw:
                    problems.append(f'{at}: a note needs "pitches", like '
                                    f'["D4"] or ["D4", "F#4"] for a chord')
                else:
                    for p in raw:
                        try:
                            pitches.append(pitch_name(*parse_pitch(p)))
                        except TranscriptionError as exc:
                            problems.append(f'{at}: {exc}')
                    if len(set(pitches)) != len(pitches):
                        problems.append(f'{at}: a chord repeats a pitch: {raw}')
            elif event.get('pitches'):
                problems.append(f'{at}: a rest has no pitches')

            tuplet = event.get('tuplet')
            if tuplet is not None:
                if not isinstance(tuplet, dict) \
                        or set(tuplet) - {'actual', 'normal', 'position'} \
                        or not _is_int(tuplet.get('actual')) \
                        or not _is_int(tuplet.get('normal')) \
                        or tuplet.get('position') not in ('start', 'middle', 'stop'):
                    problems.append(
                        f'{at}: "tuplet" must look like {{"actual": 3, '
                        f'"normal": 2, "position": "start"}}')
                    countable = False
                    tuplet = None
                else:
                    actual, normal = tuplet['actual'], tuplet['normal']
                    if normal != jianpu_tuplet_normal(actual):
                        problems.append(
                            f'{at}: a {actual}:{normal} tuplet cannot be '
                            f'engraved; jianpu-ly spells tuplets by the '
                            f'actual number alone and reads {actual} as '
                            f'{actual}:{jianpu_tuplet_normal(actual)}')
                    pos = tuplet['position']
                    if pos == 'start':
                        if tuplet_state is not None:
                            problems.append(f'{at}: a tuplet starts inside '
                                            f'another tuplet')
                        tuplet_state, tuplet_count = (actual, normal), 1
                    elif tuplet_state is None:
                        problems.append(f'{at}: tuplet "{pos}" with no '
                                        f'preceding "start"')
                    elif (actual, normal) != tuplet_state:
                        problems.append(f'{at}: tuplet changes from '
                                        f'{tuplet_state} to {(actual, normal)} '
                                        f'mid-group')
                    else:
                        tuplet_count += 1
                        if pos == 'stop':
                            if tuplet_count < 2:
                                problems.append(f'{at}: a tuplet of one event')
                            tuplet_state = None
            elif tuplet_state is not None:
                problems.append(f'{at}: an event without "tuplet" sits '
                                f'inside an open tuplet group')
                tuplet_state = None

            tremolo = event.get('tremolo')
            if tremolo is not None and not (_is_int(tremolo)
                                            and 1 <= tremolo <= 8):
                problems.append(f'{at}: "tremolo" is a slash count, 1..8')
            if tremolo and kind == 'rest':
                problems.append(f'{at}: a rest cannot carry a tremolo')
            marks = event.get('marks') or []
            if not isinstance(marks, list) \
                    or not set(marks) <= (ARTICULATIONS | TECHNICAL):
                problems.append(f'{at}: "marks" may only contain '
                                f'{", ".join(sorted(ARTICULATIONS | TECHNICAL))}')
            if event.get('dynamic') is not None \
                    and event['dynamic'] not in DYNAMICS:
                problems.append(f'{at}: unknown dynamic '
                                f'{event["dynamic"]!r}')
            slur = event.get('slur')
            if slur is not None:
                if slur not in ('start', 'stop'):
                    problems.append(f'{at}: "slur" must be "start" or "stop"')
                elif slur == 'start':
                    if slur_open is not None:
                        problems.append(f'{at}: a slur starts while the slur '
                                        f'from bar {slur_open} is still open; '
                                        f'nested slurs are not supported')
                    slur_open = number
                elif slur_open is None:
                    problems.append(f'{at}: a slur stops that never started')
                else:
                    slur_open = None

            for field in ('tie_start', 'tie_stop'):
                value = event.get(field)
                if value in (None, False):
                    continue
                named = pitches if value is True else value
                if not isinstance(named, list) \
                        or not all(isinstance(p, str) for p in named):
                    problems.append(f'{at}: {field!r} must be true or a '
                                    f'list of the tied pitches')
                    continue
                for p in named:
                    try:
                        p = pitch_name(*parse_pitch(p))
                    except TranscriptionError as exc:
                        problems.append(f'{at}: {exc}')
                        continue
                    if p not in pitches:
                        problems.append(f'{at}: {field} names {p}, which '
                                        f'this event does not sound')
                    elif field == 'tie_start':
                        if p in ties_open:
                            problems.append(f'{at}: {p} is tied again before '
                                            f'its tie from bar '
                                            f'{ties_open[p]} landed')
                        ties_open[p] = number
                    elif p not in ties_open:
                        problems.append(f'{at}: a tie lands on {p} with no '
                                        f'tie started on that pitch')
                    else:
                        del ties_open[p]

            if event.get('uncertain'):
                problems.append(
                    f'{at}: marked uncertain'
                    + (f' — {event["note"]}' if event.get('note') else '')
                    + '; resolve it against the page, or pass '
                      '--allow-uncertain and say so in the report')
            if countable:
                try:
                    total += event_beats(event, target)
                except (KeyError, TranscriptionError, ZeroDivisionError):
                    countable = False

        if tuplet_state is not None:
            problems.append(f'{where}: a tuplet group is never closed')
        if countable and total != target:
            problems.append(
                f'{where}: events add up to {total} quarter notes, but '
                f'{time[0]}/{time[1]} wants {target} '
                f'({"over" if total > target else "short"} by '
                f'{abs(total - target)}). Recount this bar on the page; '
                f'do not pad it to fit.')

    if slur_open is not None:
        problems.append(f'the slur started in bar {slur_open} never stops')
    for p, bar_no in ties_open.items():
        problems.append(f'the tie on {p} from bar {bar_no} never lands')

    for item in data.get('uncertain') or []:
        if not isinstance(item, dict):
            problems.append('"uncertain" entries must be objects')
            continue
        _unknown(item, UNCERTAIN_KEYS, 'uncertain entry', problems)
        problems.append(
            f'uncertain, bar {item.get("bar", "?")}'
            + (f' page {item["page"]}' if item.get('page') else '')
            + f': {item.get("what", "(no description)")}'
            + '; resolve it against the page, or pass --allow-uncertain')
    _validate_layout(data, problems)
    return problems


def uncertain_problems(problems: list[str]) -> list[str]:
    return [p for p in problems if 'uncertain' in p]


def hard_problems(problems: list[str]) -> list[str]:
    return [p for p in problems if 'uncertain' not in p]


def _sub(parent, tag, text=None, **attrs):
    el = ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})
    if text is not None:
        el.text = str(text)
    return el


def to_musicxml(data: dict) -> ET.Element:
    """A validated transcription as a MusicXML score.

    Accidentals are derived from the sounding pitches: a pitch that differs
    from what the key signature and the earlier notes of the bar already say
    gets a printed accidental, exactly as an engraver would decide it.
    Courtesy accidentals are the one thing this cannot reproduce.
    """
    problems = hard_problems(validate(data))
    if problems:
        raise TranscriptionError('\n'.join(problems))

    bars = data['bars']
    # one division grid that every duration lands on exactly
    divisions = 1
    time = tuple(bars[0]['time'])
    for bar in bars:
        time = tuple(bar.get('time', time))
        for event in bar['events']:
            beats = event_beats(event, bar_target(time))
            divisions = math.lcm(divisions, beats.denominator)

    score = ET.Element('score-partwise', {'version': '4.0'})
    if data.get('title'):
        _sub(_sub(score, 'work'), 'work-title', data['title'])
    if data.get('composer'):
        ident = _sub(score, 'identification')
        _sub(ident, 'creator', data['composer'], type='composer')
    part_list = _sub(score, 'part-list')
    _sub(_sub(part_list, 'score-part', id='P1'), 'part-name',
         data.get('part') or 'Part')
    part = _sub(score, 'part', id='P1')
    clef = data.get('clef') or {'sign': 'G', 'line': 2}

    fifths = None
    time = None
    number = None
    for index, bar in enumerate(bars):
        number = bar.get('number', (number or 0) + 1)
        measure = _sub(part, 'measure', number=number)
        if index == 0 or 'key' in bar or 'time' in bar:
            attrs = _sub(measure, 'attributes')
            if index == 0:
                _sub(attrs, 'divisions', divisions)
            if 'key' in bar:
                fifths = bar['key']['fifths']
                key = _sub(attrs, 'key')
                _sub(key, 'fifths', fifths)
                _sub(key, 'mode', bar['key'].get('mode', 'major'))
            if 'time' in bar:
                time = tuple(bar['time'])
                t = _sub(attrs, 'time')
                _sub(t, 'beats', time[0])
                _sub(t, 'beat-type', time[1])
            if index == 0:
                c = _sub(attrs, 'clef')
                _sub(c, 'sign', clef['sign'])
                _sub(c, 'line', clef.get('line', 2))
        if bar.get('repeat_start'):
            bl = _sub(measure, 'barline', location='left')
            _sub(bl, 'bar-style', 'heavy-light')
            _sub(bl, 'repeat', direction='forward')

        if bar.get('rehearsal'):
            d = _sub(measure, 'direction', placement='above')
            _sub(_sub(d, 'direction-type'), 'rehearsal', bar['rehearsal'])
        if bar.get('tempo'):
            d = _sub(measure, 'direction', placement='above')
            met = _sub(_sub(d, 'direction-type'), 'metronome')
            _sub(met, 'beat-unit', bar['tempo'].get('beat', 'quarter'))
            _sub(met, 'per-minute', bar['tempo']['per_minute'])
        for words in bar.get('words') or []:
            d = _sub(measure, 'direction', placement='above')
            _sub(_sub(d, 'direction-type'), 'words', words)

        sounding = {(s, o): a for s, a in key_alterations(fifths).items()
                    for o in range(-1, 11)}
        target = bar_target(time)
        for event in bar['events']:
            if event.get('dynamic'):
                d = _sub(measure, 'direction', placement='below')
                _sub(_sub(_sub(d, 'direction-type'), 'dynamics'),
                     event['dynamic'])
            beats = event_beats(event, target)
            pitches = event.get('pitches') or [None]
            for ci, raw in enumerate(pitches):
                note = _sub(measure, 'note')
                if ci:
                    _sub(note, 'chord')
                step = alter = octave = name = None
                if raw is None:
                    rest = _sub(note, 'rest')
                    if event['duration'] == 'bar':
                        rest.set('measure', 'yes')
                else:
                    step, alter, octave = parse_pitch(raw)
                    name = pitch_name(step, alter, octave)
                    pitch = _sub(note, 'pitch')
                    _sub(pitch, 'step', step)
                    # always, including 0: a missing <alter> reads as
                    # "whatever the key signature says" downstream, which
                    # would turn a printed F natural back into F sharp
                    _sub(pitch, 'alter', alter)
                    _sub(pitch, 'octave', octave)
                _sub(note, 'duration', int(beats * divisions))
                for field, kind in (('tie_stop', 'stop'), ('tie_start', 'start')):
                    value = event.get(field)
                    named = pitches if value is True else (value or [])
                    if name and name in [pitch_name(*parse_pitch(p))
                                         for p in named if p]:
                        _sub(note, 'tie', type=kind)
                _sub(note, 'voice', 1)
                if event['duration'] != 'bar':
                    _sub(note, 'type', event['duration'])
                    for _ in range(int(event.get('dots') or 0)):
                        _sub(note, 'dot')
                if raw is not None:
                    in_force = sounding.get((step, octave), 0)
                    if alter != in_force:
                        _sub(note, 'accidental', ACCIDENTAL_NAME[alter])
                    sounding[(step, octave)] = alter
                tuplet = event.get('tuplet')
                if tuplet:
                    tm = _sub(note, 'time-modification')
                    _sub(tm, 'actual-notes', tuplet['actual'])
                    _sub(tm, 'normal-notes', tuplet['normal'])

                notations = None

                def get_notations():
                    nonlocal notations
                    if notations is None:
                        notations = _sub(note, 'notations')
                    return notations

                if ci == 0:
                    if tuplet and tuplet['position'] in ('start', 'stop'):
                        _sub(get_notations(), 'tuplet',
                             type=tuplet['position'], number=1)
                    if event.get('slur'):
                        _sub(get_notations(), 'slur', type=event['slur'],
                             number=1)
                    if event.get('tremolo'):
                        orn = _sub(get_notations(), 'ornaments')
                        _sub(orn, 'tremolo', event['tremolo'], type='single')
                    articulations = [m for m in event.get('marks') or []
                                     if m in ARTICULATIONS]
                    if articulations:
                        art = _sub(get_notations(), 'articulations')
                        for m in articulations:
                            _sub(art, m)
                    technical = [m for m in event.get('marks') or []
                                 if m in TECHNICAL]
                    if technical or event.get('fingering'):
                        tech = _sub(get_notations(), 'technical')
                        for m in technical:
                            _sub(tech, m)
                        if event.get('fingering'):
                            _sub(tech, 'fingering', event['fingering'])
                for field, kind in (('tie_stop', 'stop'), ('tie_start', 'start')):
                    value = event.get(field)
                    named = pitches if value is True else (value or [])
                    if name and name in [pitch_name(*parse_pitch(p))
                                         for p in named if p]:
                        _sub(get_notations(), 'tied', type=kind)

        if bar.get('repeat_end') or bar.get('final'):
            bl = _sub(measure, 'barline', location='right')
            _sub(bl, 'bar-style', 'light-heavy')
            if bar.get('repeat_end'):
                _sub(bl, 'repeat', direction='backward')
    return score


def load(path: str | Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except json.JSONDecodeError as exc:
        raise TranscriptionError(f'{path} is not valid JSON: {exc}') from exc


def save(data: dict, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n',
                    encoding='utf-8')
    return path


def summary(data: dict) -> dict:
    bars = data.get('bars') or []
    events = [e for b in bars for e in b.get('events') or []]
    return {
        'bars': len(bars),
        'events': len(events),
        'noteheads': sum(len(e.get('pitches') or []) for e in events),
        'rests': sum(e.get('type') == 'rest' for e in events),
        'tremolos': sum(bool(e.get('tremolo')) for e in events),
        'uncertain': len(data.get('uncertain') or [])
        + sum(bool(e.get('uncertain')) for e in events),
    }
