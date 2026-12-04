# Poster review checklist

Target: `poster_a2.pptx`, one page, A2 portrait, 420 x 594 mm.
Content brief: task M3-14 in `docs/m3_completion_backlog_vi.md` on `feat/m3-group-pipeline`.
Generator: `poster/build_poster.py`. Render check: `poster/verify_render.py`.

Rebuild, always in this order:

```bash
python poster/build_poster.py                       # 1. writes poster_a2.pptx
soffice --headless --convert-to pdf \
    --outdir poster poster/poster_a2.pptx           # 2. re-export the PDF
pdftoppm -r 110 -png -singlefile \
    poster/poster_a2.pdf poster/poster_preview      # 3. re-rasterise
python poster/verify_render.py                      # 4. verify
```

`verify_render.py` now refuses to run when `poster_a2.pdf` or `poster_preview.png`
predates `poster_a2.pptx`. That guard exists because a rebuild after the last
render is exactly how the earlier gate table came to describe a superseded file.

Dependencies: `python-pptx 1.0.2`, `matplotlib 3.10.6`, `Pillow 10.4.0`.
`soffice` may not be on PATH; any LibreOffice install works, including a portable one.

---

## A. Decisions already made

- **Vietnamese diacritics are on.** The poster is in the official language, so letters keep their accents. `check_characters` rejects non-ASCII characters except those whose Unicode category is `L`, so punctuation and symbols stay portable while letters pass.
- **LaTeX only where it earns its place.** Numbers are plain text. Simple inline quantities are written plainly. The one display formula stays as LaTeX in `FORMULA_LATEX` and is rendered to `formula_mrr.png`, then embedded as a picture. It is placed 26 mm tall, which prints at 24.6 pt and clears the 24 pt body floor. The point size falls out of the render ratio and is checked explicitly, because a picture is invisible to a font gate.
- **Backticks are markup, not typography.** Code spans are set in Consolas with the backticks stripped. No literal backtick survives in the file.
- **All data-dependent figures are TODO.** A collector supplies the data, so no measured value is printed. Spec constants stay, because they are requirements rather than measurements.

## B. Human-judgement items

Open `poster_a2.pdf` at full size, or the pptx, and check in this order.

- [ ] **Formula sharpness and size.** 2127 x 666 px placed at 57.5 x 26 mm, so the source is far above print resolution. Confirm it reads at body weight next to 24 pt text, and that the gap to the paragraph below is comfortable.
- [ ] **Overlap.** Zero overlaps reported by the generator; confirm nothing touches visually.
- [ ] **Code spans.** Consolas must render as monospace, not as a fallback face. Check `scripts/m3_feature_report.py` in panel 3 and the three filenames in the footer.
- [ ] **Wrapping.** No word broken mid-token. Recheck after the TODOs are filled.
- [ ] **Type sizes at print size.** 52 / 28 / 24 / 18 pt, plus 26 pt subtitle and 20 pt scope. Judge at 100 percent on an A2-sized view.
- [ ] **Contrast.** Body 15.8:1, navy headings 14.2:1, footer 11.5:1, TODO red 8.4:1.
- [ ] **Balance.** Bottom headroom is uneven: panel 4 has 79 mm, panel 2 has 66 mm, panel 6 has 43 mm. Panel 4 is the thinnest. Empty space is acceptable only if the pending model note lands there.
- [ ] **Fonts.** Calibri is present on this machine and the PDF embeds its subsets, so no substitution occurred. Confirm the printing machine accepts the PDF as-is.
- [ ] **Diacritics.** Confirm every Vietnamese glyph renders when the PDF is opened on the printing machine.

## C. Content still missing

Placeholders render as dark red bold `TODO -` plus italic remainder. **8 markers, 10 items.**

- [ ] Panel 3: feature analysis figure. Source: `scripts/m3_feature_report.py`.
- [ ] Panel 4: model name, parameters, and the reason for choosing it.
- [ ] Panel 5: MRR@5 on valid and on test, **with a baseline to compare against**.
- [ ] Panel 5: the denominator convention for entries with no match.
- [ ] Panel 6: two concrete error examples.
- [ ] Panel 6: audit result and the upper bound on the **error rate**.
- [ ] Panel 6: method sources. The brief requires citations for the features, model family and metric.
- [ ] Footer: public code repository link and Hugging Face dataset link.
- [ ] Header: scope sentence, once the data scope is known.

### One contradiction to settle before data lands

Panel 5 used to assert that entries without a match stay in the denominator and contribute zero. Three sources disagree:

| Source | Position |
|---|---|
| `src/m3/evaluate.py` on `feat/m3-group-pipeline` | excludes non-`MATCHED` labels, counts them under `excluded` |
| `docs/m3.md:135` | same as the code |
| `docs/m3_execution_plan_vi.md:95` | denominator stays the full 17 entries |

The poster no longer takes a side; the line is now a TODO. The brief tells the
presenter to be ready to explain exactly this, so settle it in the docs first and
then set the poster to match.

Related: `Q` was doing two jobs. The per-paper labelling floor of 20 entries no
longer uses the symbol, so `|Q|` in the formula is unambiguous again.

Brief coverage, panel by panel:

| Brief item | Panel | State |
|---|---|---|
| Problem | 1 | complete |
| Data and labels | 2 | complete, quotas only |
| Features with analysis | 3 | needs the analysis figure |
| Model | 4 | needs the chosen model |
| MRR against baseline | 5 | formula in place, figures and baseline pending |
| Error examples and limits | 6 | needs examples, audit result, sources |
| Scope labels on every figure | header | pending, marked TODO |

## D. When the collector's data arrives

- [ ] Fill the eight markers and delete them.
- [ ] Rebuild, then re-render, then verify, in that order.
- [ ] Overflow is the likely regression: filled text is longer than a marker. Watch panel 3, whose body has 56 mm of headroom, and panel 6 with 43 mm.
- [ ] Panel 3's figure will not fit as-is. Its body box holds roughly 92 mm of text already, and a feature figure plus caption needs more. Rebalance the panel rather than appending the figure.
- [ ] Confirm every figure carries the same scope in the poster, the README, and the report.
- [ ] Confirm the poster shows no figure the artifacts do not contain.
- [ ] If test MRR still equals the baseline, state that plainly rather than omitting it.

## E. Submission mechanics

- [ ] Slide size exactly 420 x 594 mm (15,120,000 x 21,384,000 EMU), one slide.
- [ ] PDF is one page at 1190.55 x 1683.78 pt, every panel inside the 15 mm margin, no crop.
- [ ] Open the poster PDF on the printing machine before ordering.
- [ ] **Blocked: no link exists yet.** `git status` shows `?? poster/`, so the directory is untracked and nothing is committed. Commit it before the link can be real.
- [ ] Open each submitted link and confirm it resolves. The code repo is public and works; the Hugging Face dataset is an empty shell holding only `.gitattributes`, so that link is not ready.

---

## Automated gates, on the current artefacts

From `python poster/build_poster.py` and `python poster/verify_render.py`:

| Gate | Result |
|---|---|
| Artefact freshness | PDF and PNG newer than the PPTX, enforced |
| Page geometry | 420 x 594 mm, A2 portrait |
| Shapes | 32, including the formula picture |
| Overlapping shapes | none |
| Font floors | 18 pt subtext, 24 pt body and headings, both enforced |
| Formula printed size | 24.6 pt against the 24 pt floor |
| Text overflow, estimated | none in any panel |
| Formula picture fit | 57.5 x 26.0 mm, inside the panel |
| Column and row gutters | 0 dark pixels |
| Panel text present | yes, all six, measured past the accent bar |
| Text inside panel boxes | yes: left column reaches 196.1 against a 200.0 limit, right column 399.2 against 401.0 |
| Body contrast | 15.8:1 |
| Non-ASCII punctuation | none; accented letters pass |

## Defects found and fixed, worth not repeating

- Panels carried an inherited theme drop shadow that rendered as a grey hairline along the bottom edge. Stripping the theme style reference removed it.
- The overflow estimator charged a paragraph gap after the final paragraph.
- A literal `$...$` formula would have printed as source text.
- The formula was placed 18 mm tall, which printed around 17 pt, under the subtext floor. `MIN_BODY_PT` was defined and never used.
- Literal backticks printed as stray punctuation.
- `verify_render.py` hardcoded the panel geometry instead of importing it, and started the text region at the accent bar, which made the right column report panel bounds as text extents and made the empty-panel gate vacuous.
- The PDF and PNG were once older than the PPTX, so the reported gates described a different file. The freshness check exists to stop that recurring.
