"""Check that every generated bar's tokens add up to its time signature.

This mirrors jianpu-ly's own bar arithmetic closely enough to find the first bar
that will make its bar check fail, which is the useful place to start debugging.
Tokens that carry no duration (marks, slurs, dynamics, bar lines) are skipped.
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mxl2jp import musicxml as mx, jianpu as jp, pipeline  # noqa: E402

def bar_total(tokens) -> float:
    """The pipeline's own arithmetic, so tuplets and marks count the same
    way here as they do when the score is engraved."""
    return pipeline.bar_total(tokens)


def main(path: str) -> None:
    score = mx.read_score(path)
    bars = jp.bars_to_jianpu(score)
    cum = 0.0
    off = 0
    for bar in bars:
        tot = bar_total(bar.tokens)
        cum += tot
        if abs(tot - bar.target) > 1e-6:
            off += 1
            print(f'm{bar.number:<4} total={tot:6.2f} target={bar.target:4.1f} '
                  f'cum={cum:8.2f} <-- OFF')
            print('       ' + ' '.join(bar.tokens))
    print(f'bars off: {off} of {len(bars)}')
    return 1 if off else 0


if __name__ == '__main__':
    if len(sys.argv) < 2:
        raise SystemExit('usage: check_bars.py <score.musicxml>')
    sys.exit(main(sys.argv[1]))
