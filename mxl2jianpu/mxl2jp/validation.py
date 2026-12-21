"""The bar-length gate every input route has to pass.

OCR, vector parsing and vision transcription fail in completely different
ways, but they share one tell: a misread rest, a dropped note or a metre
taken from the wrong system leaves a bar that does not add up.  So the
check lives here, once, and the commands that produce or engrave MusicXML
run it themselves instead of trusting whoever called them to remember a
separate script.

Arithmetic is exact.  ``<duration>`` and ``<divisions>`` are integers, so
a triplet bar either fills its metre or it does not; a float tolerance
would only give a wrong bar somewhere to hide.
"""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree as ET

from . import musicxml as mx


def bar_problems(score: ET.Element) -> list[str]:
    """One line per bar (and voice) that does not fill its time signature."""
    part = score.find('part')
    if part is None:
        return ['the file has no <part> element']
    problems: list[str] = []
    divisions = 1
    time = (4, 4)
    for measure in part.findall('measure'):
        for attrs in measure.findall('attributes'):
            d = attrs.find('divisions')
            if d is not None and d.text:
                divisions = int(d.text)
            t = attrs.find('time')
            if t is not None and t.find('beats') is not None:
                time = (int(t.findtext('beats')), int(t.findtext('beat-type')))
        target = Fraction(time[0] * 4, time[1])
        number = measure.get('number', '?')

        # walk the cursor exactly as MusicXML defines it, so <backup> and
        # <forward> cannot disguise a short voice
        cursor = Fraction(0)
        ends: dict[str, Fraction] = {}
        starts: dict[str, Fraction] = {}
        for child in measure:
            if child.tag == 'note':
                if mx.is_grace(child) or mx.is_chord(child):
                    continue
                voice = child.findtext('voice') or '1'
                starts.setdefault(voice, cursor)
                cursor += Fraction(int(child.findtext('duration') or 0),
                                   divisions)
                ends[voice] = max(ends.get(voice, Fraction(0)), cursor)
            elif child.tag == 'backup':
                cursor -= Fraction(int(child.findtext('duration') or 0),
                                   divisions)
            elif child.tag == 'forward':
                voice = child.findtext('voice') or '1'
                starts.setdefault(voice, cursor)
                cursor += Fraction(int(child.findtext('duration') or 0),
                                   divisions)
                ends[voice] = max(ends.get(voice, Fraction(0)), cursor)
        if not ends:
            problems.append(f'bar {number}: no notes or rests at all')
            continue
        for voice in sorted(ends):
            if starts.get(voice, Fraction(0)) != 0:
                problems.append(
                    f'bar {number} voice {voice}: starts at '
                    f'{starts[voice]} instead of the barline')
            if ends[voice] != target:
                problems.append(
                    f'bar {number} voice {voice}: covers {ends[voice]} of '
                    f'{target} quarter notes in {time[0]}/{time[1]} '
                    f'({"over" if ends[voice] > target else "short"} by '
                    f'{abs(ends[voice] - target)})')
    return problems


def check_file(path: str | Path) -> tuple[list[str], int]:
    """(problems, bar count) for a MusicXML file on disk."""
    score = mx.read_score(path)
    part = score.find('part')
    return bar_problems(score), len(part.findall('measure')) if part is not None else 0


def gate(score: ET.Element, what: str) -> list[str]:
    """Problems, phrased for a command that is about to refuse to continue."""
    problems = bar_problems(score)
    if not problems:
        return []
    shown = problems[:20]
    lines = [f'{what}: {len(problems)} bar(s) do not fill their time '
             f'signature, so nothing was engraved.']
    lines += [f'  {p}' for p in shown]
    if len(problems) > len(shown):
        lines.append(f'  … and {len(problems) - len(shown)} more')
    lines.append('A whole section off by the same amount usually means the '
                 'metre changed where the input did not say so. Look at '
                 'those bars on the page before changing anything.')
    return lines
