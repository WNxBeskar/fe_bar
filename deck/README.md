# Presentation pack

| File | Use |
|---|---|
| `fe_bar_deck.pdf` | **The deck to submit and present**: 12 slides, 16:9, selectable text |
| `fe_bar_deck.md` | The same deck as plain Markdown (for the submission form's text option) |
| `fe_bar_deck.html` | The source the PDF prints from; open it in a browser to present full screen |
| `speaker_notes.md` | What to say on each slide, about 15 minutes in total |
| `demo_script.md` | Live hub demo run-of-show with a warm-up checklist and fallbacks |
| `qa_prep.md` | Likely questions, short answers and the evidence to point at |
| `build_deck.py` | Builds the deck and notes from `evidence/`, so every figure traces to a committed run output |

Rebuild after re-running the evidence capture:

```bash
python3 deck/build_deck.py                 # HTML, PDF (headless Chrome), Markdown, speaker notes
python3 deck/build_deck.py --png /tmp/qa   # plus one PNG per slide for a visual check
```

The build stops if a claimed demo figure is missing from `evidence/hub/lifecycle_test.log`.
