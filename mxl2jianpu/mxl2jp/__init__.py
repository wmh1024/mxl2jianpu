"""mxl2jianpu — turn a printed score into a numbered-notation PDF.

Three ways in, one way out: an OCR export checked against the page (A), a
vector PDF read by its glyph coordinates (B1), or a scan transcribed bar by
bar by a vision model (B2).  All three become MusicXML, all three have to
pass the same bar-length gate, and all three share the engraving.

Run ``mxl2jianpu --help`` (or ``python -m mxl2jp.cli --help``) for the commands.
"""
from . import (musicxml, diagnose, repair, jianpu, compare, render, pipeline,
               transcription, validation, vector)

__version__ = '1.1.0'

__all__ = ['musicxml', 'diagnose', 'repair', 'jianpu',
           'compare', 'render', 'pipeline',
           'transcription', 'validation', 'vector']
