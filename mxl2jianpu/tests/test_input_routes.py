"""Tests for the AI-native input routes, on invented music only.

No real score lives in this repository.  The vector tests build the glyph
geometry of a system by hand — staff lines, a clef, noteheads at known
coordinates — which is exactly the data ``vector.extract`` hands the parser,
so they run without a PDF and without PyMuPDF.
"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mxl2jp import aligned, jianpu, musicxml as mx, pipeline  # noqa: E402
from mxl2jp import transcription as tr  # noqa: E402
from mxl2jp import validation, vector  # noqa: E402

EXAMPLE = Path(__file__).resolve().parent.parent / 'examples' / 'transcription.json'


def example():
    return tr.load(EXAMPLE)


class Transcription(unittest.TestCase):
    def test_example_is_valid_and_engraves_in_time(self):
        data = example()
        self.assertEqual(tr.validate(data), [])
        score = tr.to_musicxml(data)
        self.assertEqual(validation.bar_problems(score), [])
        for bar in jianpu.bars_to_jianpu(score):
            self.assertAlmostEqual(pipeline.bar_total(bar.tokens), bar.target,
                                   msg=f'bar {bar.number}: {bar.tokens}')

    def test_tuplet_rest_stays_inside_the_brackets(self):
        score = tr.to_musicxml(example())
        tokens = jianpu.bars_to_jianpu(score)[0].tokens
        self.assertEqual(tokens[tokens.index('3['):tokens.index(']') + 1],
                         ['3[', 'q3', 'q0', 'q5', ']'])

    def test_printed_natural_survives_the_key_signature(self):
        score = tr.to_musicxml(example())
        self.assertIn('b3', jianpu.bars_to_jianpu(score)[1].tokens)

    def test_dotted_half_is_dashes_not_a_dot_and_dashes(self):
        score = tr.to_musicxml(example())
        self.assertEqual(jianpu.bars_to_jianpu(score)[4].tokens[:4],
                         ['\\pp', "'1", '-', '-'])

    def test_a_bar_that_does_not_add_up_is_named(self):
        data = example()
        data['bars'][1]['events'].pop()
        problems = tr.validate(data)
        self.assertTrue(any('bar 2' in p and 'short by 2' in p
                            for p in problems), problems)

    def test_unknown_fields_are_not_ignored(self):
        data = example()
        data['bars'][0]['events'][0]['articulation'] = 'accent'
        self.assertTrue(any('unknown field' in p for p in tr.validate(data)))

    def test_uncertain_readings_block_the_conversion(self):
        data = example()
        data['uncertain'] = [{'bar': 2, 'page': 1,
                              'what': 'second note could be E4'}]
        problems = tr.validate(data)
        self.assertEqual(tr.hard_problems(problems), [])
        self.assertEqual(len(tr.uncertain_problems(problems)), 1)

    def test_skipped_bars_and_unengravable_tuplets_are_refused(self):
        data = example()
        data['bars'][2]['number'] = 9
        self.assertTrue(any('consecutively' in p for p in tr.validate(data)))
        data = example()
        for event in data['bars'][0]['events']:
            if event.get('tuplet'):
                event['tuplet']['normal'] = 4
        self.assertTrue(any('cannot be engraved' in p
                            for p in tr.validate(data)))

    def test_gate_catches_a_short_voice_in_musicxml(self):
        score = tr.to_musicxml(example())
        measure = score.find('part').findall('measure')[0]
        note = measure.findall('note')[-1]
        note.find('duration').text = str(int(note.find('duration').text) - 1)
        self.assertTrue(validation.bar_problems(score))


# --------------------------------------------------------------------------
# synthetic vector geometry
# --------------------------------------------------------------------------

SP = 5.0
TOP = 100.0


def char(c, x, step, font='HelsinkiStd', width=7.5, size=20.0):
    y = TOP + step * SP / 2
    return {'c': c, 'x': x, 'y': y, 'bbox': (x, y - 20, x + width, y + 20),
            'font': font, 'size': size}


def line(x0, y0, x1, y1, width=0.6):
    return {'type': 's', 'width': width,
            'rect': (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)),
            'items': [('l', [(x0, y0), (x1, y1)])]}


def filled(x0, y0, x1, y1):
    return {'type': 'f', 'width': 0.0, 'rect': (x0, y0, x1, y1),
            'items': [('l', [(x0, y0), (x1, y0)]), ('l', [(x1, y0), (x1, y1)]),
                      ('l', [(x1, y1), (x0, y1)]), ('l', [(x0, y1), (x0, y0)])]}


def note(chars, drawings, x, step, head='œ', stem_up=True):
    """A notehead with its stem, at the coordinates Sibelius would use."""
    chars.append(char(head, x, step))
    stem_x = x + 6 if stem_up else x + 0.3
    y = TOP + step * SP / 2
    drawings.append(line(stem_x, y - 18 if stem_up else y,
                         stem_x, y if stem_up else y + 18))
    return stem_x


def synthetic_page():
    chars, drawings = [], []
    for i in range(5):
        drawings.append(line(50, TOP + i * SP, 550, TOP + i * SP, 0.6))
    for x in (300, 550):
        drawings.append(line(x, TOP, x, TOP + 4 * SP, 0.78))
    chars.append(char('&', 55, 6, width=13))          # treble clef
    chars.append(char('#', 72, 0, width=6.5))         # F sharp
    chars.append(char('#', 78.5, 3, width=6.5))       # C sharp: D major
    chars.append(char('4', 92, 2, width=7))           # 4/4
    chars.append(char('4', 92, 6, width=7))
    # bar 1: D4 quarter, beamed E4 F#4 eighths, a quarter rest, A4 quarter
    note(chars, drawings, 115, 9)
    a = note(chars, drawings, 160, 8)
    b = note(chars, drawings, 190, 7)
    drawings.append(filled(a, TOP + 8 * SP / 2 - 19, b, TOP + 8 * SP / 2 - 16.5))
    chars.append(char('Œ', 230, 4))
    stem = note(chars, drawings, 265, 5)
    chars.append(char('>', 264, 14, width=9))         # accent under the A
    for i in range(3):                                # three tremolo slashes
        chars.append({'c': 'æ', 'x': stem - 4, 'y': TOP + 8 + i * 3.5,
                      'bbox': (stem - 4, TOP, stem + 4, TOP + 30),
                      'font': 'HelsinkiSpecialStd', 'size': 20.0})
    # bar 2: a whole note
    chars.append(char('w', 400, 9, width=11))
    return {'number': 1, 'width': 595, 'height': 842, 'chars': chars,
            'texts': [], 'drawings': drawings, 'images': []}


def document(page):
    return {'path': 'synthetic.pdf', 'metadata': {'creator': 'Sibelius'},
            'pages': [page]}


class Vector(unittest.TestCase):
    def test_synthetic_system_reads_as_written(self):
        data = vector.parse(document(synthetic_page()))
        self.assertEqual(tr.validate(data), [])
        first, second = data['bars']
        self.assertEqual(first['key'], {'fifths': 2})
        self.assertEqual(first['time'], [4, 4])
        self.assertEqual(
            [(e['type'], e.get('pitches'), e['duration'])
             for e in first['events']],
            [('note', ['D4'], 'quarter'), ('note', ['E4'], 'eighth'),
             ('note', ['F#4'], 'eighth'), ('rest', None, 'quarter'),
             ('note', ['A4'], 'quarter')])
        self.assertEqual(first['events'][-1]['tremolo'], 3)
        self.assertEqual(first['events'][-1]['marks'], ['accent'])
        self.assertEqual(second['events'][0]['duration'], 'whole')

    def test_unknown_glyph_stops_the_parse(self):
        page = synthetic_page()
        page['chars'].append(char('K', 200, 4))
        with self.assertRaises(vector.Unsupported) as caught:
            vector.parse(document(page))
        self.assertIn('unknown music glyph', str(caught.exception))

    def test_other_music_fonts_are_refused_by_name(self):
        page = synthetic_page()
        for c in page['chars']:
            c['font'] = c['font'].replace('Helsinki', 'Bravura')
        with self.assertRaises(vector.Unsupported) as caught:
            vector.parse(document(page))
        self.assertIn('Bravura', str(caught.exception))

    def test_grand_staff_is_refused(self):
        page = synthetic_page()
        for i in range(5):
            page['drawings'].append(
                line(50, TOP + 60 + i * SP, 550, TOP + 60 + i * SP, 0.6))
        page['drawings'].append(line(50, TOP, 50, TOP + 80, 0.78))
        with self.assertRaises(vector.Unsupported) as caught:
            vector.parse(document(page))
        self.assertIn('grand staff', str(caught.exception))

    def test_probe_tells_vector_from_scanned(self):
        self.assertEqual(vector.probe(document(synthetic_page()))['route'], 'B1')
        scanned = {'number': 1, 'width': 595, 'height': 842, 'chars': [],
                   'texts': [], 'drawings': [], 'images': [(0, 0, 595, 842)]}
        result = vector.probe(document(scanned))
        self.assertEqual(result['kind'], 'scanned')
        self.assertEqual(result['route'], 'A or B2')

    def test_hidden_metre_must_be_stated_not_guessed(self):
        page = synthetic_page()
        page['chars'] = [c for c in page['chars'] if not c['c'].isdigit()]
        with self.assertRaises(vector.Unsupported) as caught:
            vector.parse(document(page))
        self.assertIn('--time-change', str(caught.exception))
        data = vector.parse(document(page), time_changes={1: (4, 4)})
        self.assertEqual(tr.validate(data), [])


class AlignedComparison(unittest.TestCase):
    def scanned(self):
        """The example, plus the layout a B2 agent reads off a page."""
        data = example()
        data['layout'] = {'unit': 'fractions', 'systems': [
            {'page': 1, 'box': [0.07, 0.08, 0.93, 0.20], 'bars': [
                {'number': 1, 'x0': 0.08, 'music_x0': 0.20, 'x1': 0.40},
                {'number': 2, 'x0': 0.40, 'x1': 0.65},
                {'number': 3, 'x0': 0.65, 'x1': 0.92}]},
            {'page': 1, 'box': [0.07, 0.30, 0.93, 0.42], 'bars': [
                {'number': 4, 'x0': 0.08, 'x1': 0.50},
                {'number': 5, 'x0': 0.50, 'x1': 0.92}]}]}
        return data

    def test_vector_parse_records_every_notehead(self):
        data = vector.parse(document(synthetic_page()))
        self.assertEqual(tr.validate(data), [])
        self.assertEqual(aligned.layout_kind(data), 'note-aligned')
        system = data['layout']['systems'][0]
        self.assertEqual([b['events'] for b in system['bars']],
                         [[115, 160, 190, 230, 265], [400]])
        # the clip reaches past the staff, where the dynamics live
        self.assertLess(system['box'][1], TOP - 4 * SP)
        self.assertGreater(system['box'][3], TOP + 10 * SP)

    def test_stated_metre_is_labelled_for_the_comparison(self):
        page = synthetic_page()
        page['chars'] = [c for c in page['chars'] if not c['c'].isdigit()]
        data = vector.parse(document(page), time_changes={1: (4, 4)})
        self.assertIn('未印拍号', data['bars'][0]['note'])

    def test_scanned_layout_aligns_bars_not_notes(self):
        data = self.scanned()
        self.assertEqual(tr.validate(data), [])
        self.assertEqual(aligned.layout_kind(data), 'bar-aligned')
        bar, place = data['bars'][1], data['layout']['systems'][0]['bars'][1]
        xs = aligned._positions(bar, place, (4, 4))
        self.assertEqual(len(xs), 3)
        self.assertTrue(all(place['x0'] < x < place['x1'] for x in xs))
        # quarter, quarter, half: the half starts halfway through the bar
        self.assertAlmostEqual(xs[2], (place['x0'] + place['x1']) / 2,
                               delta=0.01)

    def test_half_measured_positions_are_refused(self):
        data = self.scanned()
        data['layout']['systems'][0]['bars'][0]['events'] = [0.2, 0.25]
        problems = tr.validate(data)
        self.assertTrue(any('one increasing x per' in p for p in problems),
                        problems)

    def test_a_layout_missing_systems_makes_no_comparison(self):
        import tempfile
        data = self.scanned()
        data['layout']['systems'].pop()
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(aligned.NoLayout) as caught:
                aligned.render_aligned(data, 'nowhere.pdf',
                                       Path(td) / 'x.staff.pdf')
            self.assertIn('missing [4, 5]', str(caught.exception))
            self.assertFalse((Path(td) / 'x.staff.pdf').exists())

    def test_original_staff_pdf_is_written(self):
        try:
            import pymupdf
        except ImportError:
            self.skipTest('PyMuPDF not installed')
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            src = pymupdf.open()
            page = src.new_page(width=595, height=842)
            for top in (90, 275):       # two invented staves
                for i in range(5):
                    page.draw_line((48, top + i * 5), (553, top + i * 5))
                for x in (48, 238, 387, 547):
                    page.draw_line((x, top), (x, top + 20))
            source = Path(td) / 'scan.pdf'
            src.save(str(source)); src.close()
            out = Path(td) / 'x.staff.pdf'
            kind = aligned.render_aligned(self.scanned(), source, out)
            self.assertEqual(kind, 'bar-aligned')
            self.assertGreater(out.stat().st_size, 2000)
            with pymupdf.open(str(out)) as doc:
                text = doc[0].get_text()
            self.assertIn('不是逐音测量的', text)   # the PDF says what it is

    def test_source_and_transcription_must_describe_the_same_piece(self):
        import tempfile
        score = tr.to_musicxml(example())
        data = self.scanned(); data['bars'] = data['bars'][:3]
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                pipeline.render_version(score, Path(td), 'x',
                                        source='a.pdf', transcription=data)
            with self.assertRaises(ValueError):
                pipeline.render_version(score, Path(td), 'x', source='a.pdf')


class Cli(unittest.TestCase):
    def test_convert_refuses_a_score_whose_bars_do_not_add_up(self):
        import tempfile
        from mxl2jp import cli, repair
        data = example()
        score = tr.to_musicxml(data)
        measure = score.find('part').findall('measure')[0]
        note_el = measure.findall('note')[-1]
        note_el.find('duration').text = str(
            int(note_el.find('duration').text) // 2)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'short.musicxml'
            repair.save(score, path)
            self.assertEqual(cli.main(['check', str(path)]), 1)
            self.assertEqual(cli.main(['convert', str(path), '-o',
                                       str(Path(td) / 'out')]), 1)
            self.assertFalse((Path(td) / 'out').exists())


if __name__ == '__main__':
    unittest.main()
