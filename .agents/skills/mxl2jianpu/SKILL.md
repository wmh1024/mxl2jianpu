---
name: mxl2jianpu
description: Turn a printed score into a jianpu (numbered notation) PDF and a jianpu+staff PDF, choosing the input route the file actually supports — a Sibelius vector PDF read by glyph coordinates (B1), a scan transcribed bar by bar by a vision model (B2), or OCR'd MusicXML reconciled against the printed page (A). Use when asked to 排版/渲染 简谱, convert a score PDF or MusicXML to 简谱, check an OMR export, or produce a red-marked comparison between two versions; the tools live in mxl2jianpu/.
---

# From printed score to 简谱, with the page as the authority

There are two modes and three routes, because a score arrives in very
different shapes:

| Route | Input | When |
|---|---|---|
| **A** OCR + reconcile | printed PDF + `.mxl` from Audiveris or similar | Audiveris is available; the scan is long, dense, or multi-voice |
| **B1** vector | a PDF Sibelius exported directly | you have the electronic original, one treble staff, one voice |
| **B2** vision transcription | a scanned PDF or images | nothing to install; a clean single line |

All three become MusicXML and share the diagnosis, the bar-length gate and
the engraving. B1 and B2 both write the same transcription JSON first, so
the hard check — every bar fills its time signature exactly — cannot be
present in one route and missing in another.

**This task requires a vision model.** B2 reads every note from images, A
reconciles OCR against them, and B1 still needs the title block, any metre
the PDF does not print, and the final page-by-page comparison. If you
cannot see images, say so and stop; the one honest exception is running
`probe` and `vector` and reporting the numbers as unchecked.

## The rule that governs everything

> Change nothing the printed page does not show. Add nothing you cannot
> point at.

Machine readings — OCR output, a vector parse, your own transcription —
are evidence to be checked, not drafts to improve on. When you cannot read
the page clearly enough to decide, the answer is "uncertain", not a
plausible guess.

The tools enforce this where they can. `--evidence TYPE=BARS=PAGE=WHAT` is
required for every override and every metre you state, and the command
refuses to run without it. A bar that does not add up stops `vector`,
`transcribe`, `convert` and `build` alike. That is deliberate. Do not
work around it by padding a bar with rests.

## First: find out what the file is

```powershell
python mxl2jianpu/run.py probe score.pdf
```

`probe` looks at what is in the file — staves drawn as lines, glyphs in a
music font, or a photograph per page — not at the filename or the producer
string. A scan of a Sibelius printout still says Sibelius in its metadata.

- `vector-sibelius` → try B1. It takes seconds to find out whether the
  score is in scope.
- `vector-other` or `vector-outlines` → ask whether the owner can export
  MusicXML from the original file. That beats every route here. If not,
  treat it as a scan.
- `scanned` → A if Audiveris is available and the score is long or dense,
  otherwise B2.
- `unknown` → render a page and look before doing anything else.

If the user already gave you an `.mxl`, that is route A. Images are B2.
Tell the user which route you chose and why before you spend their time on it.

## Route B1: read the glyph coordinates

An exported PDF is not a picture. Noteheads are font glyphs at exact
coordinates, stems and beams are drawn lines, and the staff lines say
where the pitches are, so the parser measures instead of recognising.

```powershell
python mxl2jianpu/run.py pages score.pdf -o look --dpi 200
python mxl2jianpu/run.py vector score.pdf -o work/score.musicxml `
    --json work/score.json --title 曲名 --composer 作曲 --part 乐器
python mxl2jianpu/run.py convert work/score.musicxml -o out --stem 曲名 `
    --source score.pdf --transcription work/score.json
```

`convert` writes both products by default: `曲名.jianpu.pdf`, and
`曲名.staff.pdf` with the original systems clipped whole and the jianpu
under each note. That second one only exists because you passed `--source`
and the transcription; without them the comparison staff is re-engraved
from the same numbers and checks nothing. Report the `compare_kind` the
command prints.

Look at the first page before you parse: the title, composer and instrument
come from the printed header, and the parser will not guess them from the
text layer. If the page has no title, leave it empty.

### Reading the failures

The parser is deliberately narrow — one treble staff, one voice, Sibelius
Helsinki, verified note by note on 186 bars — and it stops rather than
approximate. What it says tells you what to do:

| What you see | What it means | What to do |
|---|---|---|
| A whole section off by the same amount | the metre changed where the PDF does not print it. Sibelius happily hides a time signature | look at the start of that section, then state it with `--time-change` and `--evidence` |
| One or two bars off | an engraving this parser has not been verified on | crop those bars, look, and report what is there. Do not edit the JSON to make the sum work |
| `unsupported:` and a page and system | grand staff, another notation font, grace notes, a tuplet, a repeat, an unknown glyph | relay it to the user and switch to A or B2 |
| A warning about Opus, or flats and naturals | the layout should hold, but no such score has been checked note by note | spot-check those pitches against the page and say you did |

Stating a hidden metre looks like this, and the evidence is not optional:

```powershell
python mxl2jianpu/run.py vector score.pdf -o work/score.musicxml `
    --time-change 141=4/4 `
    --evidence "time-signature=141=3=A' section starts here, four quarter beats a bar, 6/8 ended at 140; the PDF prints no 4/4"
```

Tempo marks, rehearsal letters, hairpins, fingering and words are not
carried, but the parser counts them and says where they are. Put that list
in your report. If they matter, add tempo and rehearsal marks to the
transcription JSON from the page and run `transcribe` on it — that keeps
them evidenced by your having looked, rather than inferred from geometry.

## Route B2: transcribe a scan, system by system

This route succeeds or fails on pacing. Reading a whole page at once is how
a model invents a plausible bar; cropping one system, transcribing it bar
by bar, and validating before moving on is how it doesn't.

### B2.1 Inventory first, notes later

```powershell
python mxl2jianpu/run.py pages score.pdf -o look --dpi 250
```

Look at every page and write down: how many systems, how many bars in each,
where the key and metre change, whether there are repeats, and what the
header says. Put that skeleton — bar numbers, pages, keys, metres — into
the JSON before you transcribe a single note. Miscounting a system is the
error that quietly shifts everything after it, and the skeleton is what
lets the validator catch it.

The format is small on purpose; `mxl2jianpu/examples/transcription.json`
is a complete invented example, and `mxl2jianpu/README.md` lists every
field. Pitches are the sounding pitches (`F#4`, `Bb3`), `key` and `time`
appear on the first bar and again only where they change, and unknown
fields are rejected rather than ignored.

### B2.2 One system at a time

```powershell
python mxl2jianpu/run.py crop score.pdf -p 2 --box 0.04,0.30,0.97,0.42 `
    -o look/p2-s3.png --zoom 3
```

Crop the whole system with a little air above and below, so dynamics and
ledger lines stay in frame. While the crop box is in front of you, record
it in the JSON's `layout`, with each barline's x as a fraction of the page
and `music_x0` where the first note could be, past the clef and key. That
half-minute per system is what buys a comparison PDF with the original
scan in it, barlines exact; without a layout the comparison can only be
re-engraved from your own reading, which agrees with itself perfectly and
checks nothing. Do not invent per-note positions you did not measure. A dense system is better as two overlapping
halves than as one unreadable strip. Name crops by page and system, and
never transcribe from the full-page thumbnail.

For each system, in this order:

1. **Count the barlines** and check the count against your skeleton.
2. **Read the clef and key signature again.** They repeat at every system,
   and a key change you miss here poisons every pitch after it.
3. **Transcribe bar by bar.** Accidentals hold for the rest of the bar and
   no further. Count beams rather than feeling the rhythm; look for dots
   after rests as well as notes; check whether a curve joins two notes of
   the same pitch (a tie) or a phrase (a slur); watch the barline, because
   ties cross it.
4. **Validate before you move on:**

   ```powershell
   python mxl2jianpu/run.py transcribe work/score.json --check-only
   ```

   A tie or slur still open at the very end of what you have written is
   expected mid-score. Anything else is a misreading to fix now, while the
   crop is still in front of you.

### B2.3 When a bar does not add up

Go back to the page, not to the arithmetic. Re-crop that bar larger and
look for, in order: a dot you missed, a rest hiding under a beam, a triplet
bracket, a 16th you read as an eighth, a chord you read as two events, or a
metre change at the start of the system. Padding the bar with a rest makes
the validator quiet and the score wrong, which is the one outcome this
whole workflow exists to prevent.

### B2.4 Uncertain means uncertain

If you cannot decide a pitch, write what is certain — the duration usually
is, from the beams — and mark the event:

```json
{"type": "note", "pitches": ["E4"], "duration": "eighth",
 "uncertain": true, "note": "E4 or F4; the scan is smudged here, page 2 system 3"}
```

Or list it in the top-level `uncertain` array with its candidates. Either
way `transcribe` will refuse to write MusicXML until someone resolves it or
passes `--allow-uncertain` out loud. Blurry scans, handwriting and tight
chords produce these; a report with three named uncertainties is worth far
more than a clean-looking score with three invented notes.

### B2.5 The comparison is the pitch check

Duration validation proves arithmetic and nothing else. Reading E for F,
dropping a sharp, or shifting a passage an octave all leave every bar full.
So after `convert --source score.pdf --transcription work/score.json`, read
the comparison PDF itself — the original system is already in it, with your
jianpu under the barlines — and go system by system, paying attention to accidentals, octave dots, ledger
lines, and repeated passages — the place where a model most often copies
the bar it saw a minute ago instead of reading the one in front of it.

Expectations to set with the user: a clean single line usually comes out
well, a long dense part will need corrections, and handwriting is a draft
for a person to proofread. There is no accuracy percentage to quote, and
inventing one would be exactly the kind of guess this skill forbids.

## Route A: OCR, then reconcile against the page

### A1. Look at the score first

```powershell
python mxl2jianpu/run.py pages score.pdf -o look --dpi 200
```

Look at the images before running anything else. You are learning what the
music is: how many systems, where the metre changes, whether there are repeats,
what the instrument is, how the title is set. Read the cropped regions when
detail matters:

```powershell
python mxl2jianpu/run.py crop score.pdf -p 2 --box 0.05,0.42,0.55,0.52 -o look/p2-m17.png
```

`--box` is `x0,y0,x1,y1` as fractions of the page from the top-left. A `--zoom`
of 3 or more makes accidentals and dots legible.

### A2. Ask the tool what is wrong

```powershell
python mxl2jianpu/run.py diagnose score.mxl
```

This reports facts about the file: bars whose voices do not fill the metre,
`<duration>` contradicting `<type>`, `<divisions>` changing mid-piece, duplicate
measure numbers. Those are the places OCR is likely to have misread — but they
are a list of *questions*, not answers.

```powershell
python mxl2jianpu/run.py review-bars score.mxl
```

groups the suspect bars by how far off they are. A large group that is short by
exactly one beat usually means the metre was misread for that whole section,
not that many separate rests went missing. Confirm that on the page.

### A3. Reconcile, bar by bar, against the page

For each group of suspect bars:

1. Crop that part of the page and look at it.
2. Decide what the printed music actually says.
3. If the OCR is wrong, plan an override with the evidence.

Common findings and what they look like on the page:

| What the tool says | What to look for | Override |
|---|---|---|
| A run of bars short by the same amount | a time signature the OCR missed | `--time-change 89=6/8` |
| A bar whose notes form 6 equal groups | a tuplet bracket the OCR invented, or one it missed | `--drop-tuplets 136` |
| One bar overfull by a beat | a note the OCR split in two, or a dotted value misread | `--drop-tuplets`, or leave it and report it |
| Bars with more voices than the page shows | a chord the OCR heard as two voices | usually nothing — the merge handles it |

Do not batch-guess. If you cannot read a bar, say which bar and why.

### A4. Repair, with evidence attached

```powershell
python mxl2jianpu/run.py build score.mxl -o out --stem 曲名 `
    --title 乐作欢歌 --composer 吴耀 --part 中阮 `
    --time-change 89=6/8 --evidence "time-signature=89-140=2=printed 6/8 at bar 89, 4/4 resumes at 141" `
    --drop-tuplets 136 --evidence "tuplet=136=3=six plain eighths under a 6/8, no bracket"
```

Every override needs a matching `--evidence`. The command writes `changes.json`
next to the output recording each edit with page and observation.

The metadata (`--title`, `--composer`, `--part`) also comes from the page — read
the header block, do not invent it. If the page has no title, leave it empty
rather than naming the file after the score.

### A5. Verify, and believe the numbers

```powershell
python mxl2jianpu/run.py build ...          # prints the bar check when it finishes
python scripts\check_bars.py out\曲名.musicxml
python scripts\verify_pitches.py score.mxl out\曲名.musicxml
```

Two independent things must hold:

- **every bar fills its metre** (`bars off: 0`);
- **every bar kept the same pitches** (`every bar has the same pitches`).

They fail differently, and both matter. A score can have perfect bar lengths
and still lose a note when voices were merged — the staff drops it, the 简谱
shows nothing wrong, and only the pitch check notices.

`scripts/smoke_test.py` proves the render chain works without needing a score
file (`SMOKE PASS`); run it after changing tool code or when the environment
is in doubt.

### A6. Look at the result, next to the original

Open `out/曲名.staff.pdf` and the source PDF and compare them page by page.
Check:

- every metre change is in the right place;
- the octave dots point the same way as the printed register;
- chords and double stops survived;
- the title block reads as printed.

This step is not optional and not ceremonial: an octave-wide error in a
transposed passage is invisible in text and obvious in two pages side by side.

### A7. If a previous version exists, mark what changed

```powershell
python mxl2jianpu/run.py review out_v2 out_v1 -o diff --label 已修正
```

Changed bars get red notes, thick red bar lines and a boxed caption. Use
`notes_only` comparison when the question is "did I change any notes", and the
full comparison when the question is "which bars did this revision touch".

## What the tool will not do, and why

- **It will not guess a metre.** A file that misreads 6/8 as 4/4 is internally
  consistent; no inspection of the file reveals it. Only the page does.
- **It will not fill in a title.** Missing metadata means missing on the page.
- **It will not silently merge voices.** A note of an inner voice becomes a
  chord tone so the pitch survives; dropping it would corrupt the staff.
- **It refuses unevidenced overrides.** That refusal is the safety property of
  this whole workflow, not an inconvenience to route around.
- **It will not engrave a bar that does not add up**, whichever route produced
  it, and it will not read a vector score outside the scope it was verified
  on. An `unsupported:` message is information, not an obstacle.
- **It has no voices, grace notes or pickup bars in the transcription
  format**, because the engraving cannot render them honestly yet. Route A
  flattens voices into chord tones; the rest needs a person to decide.

## Octaves: the one rule that is easy to get backwards

jianpu-ly realises `1=X` as `\transpose c X` from a bare `c` (C3). An unmarked
figure therefore sounds X3 when X is G, A or B, but X4 when X is C, D, E or F.
`jianpu.to_jianpu` applies this, which is why the same pitch is `6` in a G-major
passage and `6,` in a D-major one. Getting it wrong shifts a whole passage by an
octave while every note keeps its name — visible only by comparing pages.

## When the conversion fails

jianpu-ly reports `note crosses barline` and names a bar that looks right on its
own. The real fault is an earlier bar that is short or long:

```powershell
python scripts\find_bad_bar.py out\曲名.jianpu.txt
```

It bisects the input and reports the first prefix that fails.

## Before you report done

State these, from the actual output:

- which route you took, and what `probe` said;
- bars off: must be 0, with the bar count;
- pitch differences: must be 0 (route A), or that you compared the engraved
  staff against the original page by page (B1 and B2);
- how many overrides or stated changes, and that each has an evidence line
  in `changes.json`;
- what was not carried — tempo marks, rehearsal letters, hairpins — and
  where they are;
- anything you could not resolve, named bar by bar.

If you could not look at the pages, say that instead. A score you did not check
against the print is not finished, however good the PDF looks.
