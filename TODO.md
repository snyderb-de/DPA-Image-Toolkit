# DPA Image Toolkit — TODO

**Status:** v1.1.12 is the current GitHub release. Primary deploy target is the PyInstaller Windows one-file EXE built from `launch_web.py`.

v1.1.10 shipped the architecture work: one web UI, one tool registry, typed job results, and one filename grouping rule shared by every tool. It also fixed the OpenCV 5 incompatibility that had been blocking releases, and capped dependency majors so a major cannot arrive uninvited again. The released EXE has been smoke-tested on Windows.

---

## How this list is ordered

Every item carries a priority, an effort estimate and a win score. Items are grouped by priority and, within P2, ordered by win per unit of effort.

| Priority | Meaning |
|---|---|
| **P0** | Blocks the next release |
| **P1** | Defect or friction felt now |
| **P2** | Planned improvement |
| **P3** | Research / someday |

| Effort | Meaning |
|---|---|
| **E0** | Under an hour |
| **E1** | About half a day |
| **E2** | Multi-day or larger |

| Win | Staff time saved |
|---|---|
| **W3** | Removes real manual work from every job |
| **W2** | Noticeable, not felt daily |
| **W1** | Barely felt day to day |

Each open item carries an id like `P2-W3-E1-007`. The trailing number is the
identity and never changes; the `P`, `W` and `E` parts are descriptive, so an
item re-scored from P2 to P1 becomes `P1-W3-E1-007` and is still the same item.

Within P2, items are ordered by win per unit of effort — best payoff for the
least work first, so the cheap high-win items float to the top. P0 and P1 are
ordered by priority alone; P3 keeps dependency order, since the research steps
feed each other.

---

## P0 — Blocks the next release

Nothing open.

---

## P1 — Defect or friction felt now

- [ ] `P1-W3-E1-002` **W3 · E1** — **Validate on Windows 10 / Windows 11** — continue full workflow checks on the actual target environment.

---

## P2 — Planned improvement

- [ ] `P2-W3-E1-003` **W3 · E1** — **OCR: tune the messy-scan heuristic** against real production samples. Every false skip is a page someone chases by hand.
- [ ] `P2-W2-E0-038` **W2 · E0** — **Verify workplace-signed update rollout** — install the first signed EXE manually, then verify that a later EXE signed with the same certificate passes the Windows update check.
- [ ] `P2-W3-E2-007` **W3 · E2** — **Auto Crop: batch preview mode** before committing crops. Catching a bad crop up front avoids re-running the whole folder.
- [ ] `P2-W1-E1-012` **W1 · E1** — **Test at high DPI scaling** — verify the web-window layout at 125%, 150% and 200% display scaling on Windows.
- [ ] `P2-W1-E2-015` **W1 · E2** — **Multi-language OCR option** — back into the UI once the workflow and the support/install story are settled. Not asked for yet.

---

## P3 — Research / someday

### HCR Tool Investigation

Handwriting recognition for handwriting-heavy material, separate from the current printed-text OCR workflow.

Researched 2026-09-23: `docs/research/handwriting-recognition.md`. The finding is that no
HTR engine belongs inside the EXE — the best-fitting one does not run on Windows, the rest
need PyTorch or TensorFlow, and the best measured accuracy on 18th/19th-century English
including microfilm is 7.3% CER, which is a text layer the existing quality gate exists to
refuse. The items below are rewritten against that note; several of the original claims
were wrong and are corrected in place.

- [x] `P3-W1-E1-016` **Decided: a separate panel, if anything is built at all.** Not for code-structure reasons — the output contract differs. Printed-text OCR produces a searchable PDF; handwriting at achievable accuracy should produce a transcript sidecar with per-line confidence, not a silent text layer.
- [ ] `P3-W1-E1-017` **W3 · E1** — **Gather a benchmark set.** Now the only item that should be worked until it is done, because every item below is unanswerable without it. 30–50 pages, many hands rather than many pages of one hand, spanning the real difficulty range, with a diplomatic ground-truth transcription of each page, kept versioned on the share so every future engine is scored on the same material. Pages that have never been published online, so no candidate model has already seen them.
- [ ] `P3-W1-E1-035` **W3 · E1** — **Run the benchmark set through the Transkribus free tier** — 50 credits a month, 50 handwritten pages, no card, no install. A one-day go/no-go on whether HTR is worth anything on this material before any engineering is considered. Production use is €99/year for 900 pages, which is less than half a day of staff transcription.
- [ ] `P3-W1-E2-020` **W1 · E2** — **Test `Kraken`** — the best-fitting engine, on the wrong operating system.
  - *What:* HTR toolkit with its own segmentation, and the owner of the **RevCity model**: 18th-century American English, trained on the Revolutionary City corpus, Apache-2.0, 16.2 MB, ~6.6% CER self-reported. The only pretrained model anywhere aimed at this exact material.
  - *Blocker:* the README says Linux or macOS, and the PyPI metadata declares `Operating System :: POSIX`. Windows is not supported or tested. Documented-unsupported is not the same as proven-broken, so the one test that could reopen this is an actual Windows install attempt.
  - *Cost if it did work:* needs `torch` — the Windows CPU wheel alone is 124 MB compressed, before weights.
- [ ] `P3-W1-E2-018` **W1 · E2** — **Test `TrOCR`** — right family, wrong century, wrong shape.
  - *Corrected:* it is trained on IAM, which is **modern** English handwriting, not historical. It is **line-level only** and brings no segmentation, so it needs a separate segmenter supplied.
  - *Size:* weights are 246 MB small / 1,333 MB base / 2,229 MB large, on top of PyTorch.
- [ ] `P3-W1-E2-019` **W1 · E2** — **Test `PaddleOCR`** — the old con was the wrong con.
  - *Corrected:* it needs no PyTorch and is `OS Independent`, so installation is not the problem. Accuracy is: PP-OCRv5's own handwritten-**English** metric is 0.5806 server / 0.4944 mobile, and its handwriting work is Chinese-first. No historical-manuscript models.
- [ ] `P3-W1-E2-021` **W1 · E2** — **Test `Calamari OCR`** — demote, or drop.
  - *Corrected:* "respected in handwritten circles" is wrong. All nine models in `calamari_models` are **printed-text** (GT4HistOCR, Fraktur, Antiqua, UW3). There is no handwriting model to start from. Also GPL-3.0, the only copyleft candidate, which is a real question for a distributed EXE; needs TensorFlow; last release 2.3.1, 2024-11-12.
- [ ] `P3-W1-E2-036` **W1 · E2** — **Assess the candidates the original list missed** — Transkribus (cloud only, but the incumbent and the likeliest answer), eScriptorium and Loghi (both viable, both server or Docker shaped), and vision-language models, which now match or beat dedicated HTR on this period. Hosted VLMs mean sending archival images to a third party, which is an institutional question before it is a technical one.
- [ ] `P3-W1-E2-022` **W1 · E2** — **Compare each HCR candidate** on:
  - plain cursive handwriting
  - mixed print + handwriting pages
  - noisy microfilm scans
  - installation complexity on Windows
  - feasibility of producing searchable PDF outputs without misleading text layers
  - **does it bring its own segmentation** — TrOCR and Calamari do not
  - **does it emit per-line confidence** — needed to extend the existing quality gate
- [ ] `P3-W1-E1-037` **W1 · E1** — **Re-check the moving parts in mid-2026 and after.** The Transkribus API page said "Launching June 2026" and on-premise is "coming soon"; neither is verified. Open-weight VLMs are improving fastest — Qwen2-VL-7B already beat GPT-4o on 18th/19th-century English. An ONNX export of a kraken line recognizer would change the EXE answer entirely.

### Dashboard polish

- [ ] `P3-W1-E0-023` **W1 · E0** — **Add screenshots to the dashboard** — seven images, one per tool panel, plus a Screenshots section in `docs/index.html`. Cosmetic, GitHub Pages only, nothing in the EXE. Needs a browser session to capture.

### Architecture

- [ ] `P3-W1-E1-034` **W1 · E1** — **Fold the three profile tables into one shape.** Merge compression, PDF compression and PDF/A profiles each ship the same four helpers and three route JSON shapes. Low churn; fold when one next changes. Candidate 8 in `docs/research/architecture-review-2026-09-22.html`.

---

## Recently completed

### Architecture

Batches 1 to 3 of the deepening work in `docs/research/architecture-review-2026-09-22.html`.

- [x] **`P2-W1-E1-030` Give `JobRunner` a typed job record** — `Started` already carried the folders as typed fields, and the start route flattened them into the runner's free-form data dict as strings so three other places could dig them out by key. The runner knew the key `error_folder`, which nothing in it had written, and the undo boundary was reassembled at the route from three loosely related keys. `JobRunner.start` now records one frozen `Job` and `runner.job(tool_id)` hands it back. `Started` gained `input_folder`, which every start function already had in a local, so the route no longer guesses it from two possible keys. The undo route had no test at all and now has two.

- [x] **`P2-W1-E1-032` One dependency model instead of three** — a table for the five image tools, a hand-written pair of functions for OCR, another for PDF conversion, each deriving the same facts twice so the dependency panel and the start gate could drift. One `DependencySet` now; `statuses()` and `check()` come off the same list. Two fields on `ToolSpec` become one, and the two functions each module exported become one. A dependency can be optional, which is what OCRmyPDF is, and can carry its own message, which is what a missing Tesseract or language pack needs. The Tk panel prose went with it: no production callers since the desktop UI was retired, kept alive only by its own tests.

- [x] **`P2-W1-E1-031` One outcome type at the module seam** — six return envelopes and four ways of saying "cancelled" across `modules/*/core.py`, so every worker carried a translation function whose only job was knowing which convention the module it called happened to use. One `Outcome` now, in `utils/outcome.py` so a module can say what happened without depending on the loop that consumes it. `ItemOutcome` and `GroupOutcome` merged into it. Landed as six commits, one per module family, each with the suite green. `utils/worker.py` is 834 lines, down from 1020. ADR 0004 is unaffected: the streaming write, page order, mode unification and per-page DPI are untouched.

- [x] **`P2-W2-E1-025` Put the OCR PDF worker on the shared batch loop** — `OcrPdfWorker.run` was 240 lines, most of them a second copy of `run_file_batch`. `run_file_batch` gained one optional argument, a label function, because OCR's unit of work is a document rather than a single file; everything else about the loop is the same for OCR as for the other six tools. The worker's dependency gate is gone: `POST /api/ocr_pdf/start` already refused on the same grounds with the same message, so the worker was re-checking on its own thread what the route had settled. Two test patches went with it. The progress payload had fourteen keys and the panel reads six, and this fixed what it did with one: the bar labelled **Current PDF** was fed the job percentage, so both bars showed the same number and the per-document bar was decorative.

- [x] **`P2-W2-E1-026` Finish the PDF conversion worker** — `run` was a 130-line if/elif in which reduce and PDF/A used the loop while split and extract hand-rolled it. All four are now process functions; a single-file operation is a batch of one. The "requires one PDF file" and "page selection is required" checks, and the unknown-operation case, moved to `utils/tool_registry.py`, so they refuse at Start instead of failing inside the thread. The output folder moved with them, which is what `Started.output_folder` needed: reduce, PDF/A and split are undoable now. Extract still is not, deliberately — it writes beside its source, and a source folder is never one an undo may delete within. Split, extract and the four refusals had no worker-level coverage and now do.

- [x] **`P2-W1-E0-027` Delete the unused half of `utils/file_handler.py`** — nine functions, three callers. The web UI grew its own folder and file pickers when it stopped going through the shared helpers, so `pick_folder`, `pick_files`, `create_output_folder`, `file_exists`, `folder_exists`, `get_file_size` and `format_file_size` had no callers at all. The surviving three are used by `utils/tool_registry.py`. `utils/log_utils.py` went with them: its only callers were the two error branches that logged a failed `mkdir` and returned `None`. `create_error_folder` now lets the `OSError` out and the registry turns it into a `ToolError`, so a job that cannot record its failures refuses to start instead of failing later on a `TypeError`. The surviving pickers gained the one thing the deleted copies did better, expanding a `~` in a remembered folder. ADR 0001's consequence bullet is corrected.

- [x] **`P2-W1-E0-028` Move the two-stage cancel onto `OperationWorker`** — three workers overrode `cancel()` with the same body and four inherited one that took no argument, so `JobRunner.cancel` tried `cancel(force=True)`, caught the `TypeError` and retried. The base now owns `cancel(force=False)` and `force_cancel_requested`, and the runner calls it once. The same change drops `error_folder` from four worker constructors: every one stored it, none read it. Failures are still written from the folder the registry records on `Started`.

- [x] **`P2-W1-E0-029` Make the auto-crop failure test exercise the path it names** — the test patched `crop_image` to return a 2-tuple where `_crop_one` unpacks three. The `ValueError` was contained by `run_file_batch` and counted as a failure, so the assertion passed without the `CROP_FAILED` branch ever running. It now patches the real shape and asserts the error message that reaches the result.

- [x] **`P2-W1-E0-033` Correct ADR 0004 on per-page DPI** — the ADR recorded that `dpi_per_file=True` wrote the first page's value throughout. Commit `9cd7c08` changed that. The original text stays in the past tense with a dated supersession beneath it.

### Tools

- [x] **`P2-W2-E2-011` TIFF Split: page extraction and reordering** — pulling three pages out of a forty-page roll, or putting two back in the right order, meant leaving the toolkit. The Split panel now offers **Extract / reorder pages** alongside the existing split, taking a page spec that keeps the order it was typed in: `2-4` extracts a range, `3,1,2` reorders, `4-2` counts down, and a page may repeat. Extraction and reordering are the same operation once order is preserved, which is why this is one control and not two. It does not reuse the PDF page parser — that one sorts and de-duplicates, so it cannot express an order. Pages stream out one at a time like the merge, the spec is validated once against the first file so a typo is one message rather than one per file, and the source is never modified.

- [x] **`P2-W1-E1-014` TIFF Merge: compression options** — Deflate, LZW, PackBits, JPEG and none, chosen per job. Deflate stays the default because it is the smallest lossless option; LZW and PackBits are offered for readers that cannot open deflate TIFFs, not to save space, and the labels say so. JPEG is labelled as altering the image. Needs `imagecodecs`, a 13 MB wheel, which is also hinted in the PyInstaller spec because tifffile resolves codecs lazily and the analysis cannot see them.

- [x] **`P2-W1-E1-013` TIFF Merge: per-page DPI preservation** — `dpi_per_file=True` never did this. Each page's DPI was read, collected, and then discarded: every page was written with the first page's value. It now means what it says, and `False` still writes one DPI for the whole document. Only possible once merge streamed, because `tifffile` takes a resolution per page.

- [x] **`P2-W2-E1-010` Configurable white threshold** — `crop_image` always took a `white_threshold`, but nothing ever passed one, so faint paper counted as content on every page or none. A **Background sensitivity** slider now carries it from the panel to the page. It is a ceiling: `_get_effective_white_threshold` adapts per page and returns `max(200, min(requested, adaptive))`, so the range is 200–253 and the label says so rather than implying an absolute.

- [x] **`P2-W3-E2-009` Undo support** — a finished job can remove what it wrote. The item said "move output back, restore originals", but no tool has ever moved a source, so there is nothing to restore: undo deletes the run's output and nothing else. It only considers paths the job recorded, refuses anything outside that job's output folder, refuses the source folder outright, and reports whatever it declined. Every tool now records what it wrote, which it previously only did for OCR and PDF conversion.

- [x] **`P2-W3-E2-008` TIFF Merge: memory-safe streaming** — pages were all decoded and held before writing, so peak memory grew with the page count: 1,283 MB for 60 pages, and 200-page batches had to be split by hand. Pages now stream to disk one at a time via `tifffile`; peak is flat at ~97 MB, and a 200-page merge completes in 8 seconds at 98 MB. Output is pixel-identical. See `docs/adr/0004-tifffile-for-streaming-merge.md`.

- [x] **`P2-W3-E1-005` Faster folder selection** — every job started with a trip through the native picker. Each folder tool now keeps its last five folders as one-click chips, and takes a pasted path. Drag-and-drop was investigated and rejected: pywebview 6.2.1 exposes no file-drop event, and a browser drop yields no filesystem path, so it cannot give the backend what it needs without uploading every file. Gating staff to folder selection was preferred anyway.

- [x] **`P2-W3-E1-004` OCR: manual override for quality-flagged pages** — a finished job now records which documents the gate withheld OCR text from, and an **OCR Flagged Pages** button re-runs just those with the gate off. Previously the only way through was re-running the whole folder, which gave up the gate for every page that deserved it.

### Decisions

- [x] **`P2-W2-E1-024` Researched SmartScreen-clean code signing** — `docs/research/smartscreen-code-signing.md`, against primary sources. Signing and reputation are separate mechanisms; EV no longer grants immediate reputation; reputation needs "hundreds of clean installs from a wide audience", which a handful of staff never reach. SmartScreen also does not apply to network shares, so the warnings may not be SmartScreen at all — diagnose that first, it is free.

### Release

- [x] **`P0-W3-E1-001` Smoke-tested the released Windows EXE** — v1.1.10 launches from a clean profile, all seven tools open, straightening works, the PDF Conversion icon renders, and no `_internal/` folder is needed beside the executable.

### Architecture (branch `refactor/deepen-architecture`, PR #3)

- [x] **Refreshed the project dashboard** — Active TODOs was 24 cards of duplicated detail; it is now four band counts plus the next four items, with the counts read from this file so the two cannot drift. The Roadmap was 135 lines of web-UI-rewrite phases, every one of them shipped, which Recently Completed already records. Open Decisions kept only the one question still open; the other four were TODO items restated.

- [x] **Shrank the OCR interface** — `modules/ocr_pdf` exported 17 names for the 5 production used. `OcrOptions` collapses eight settings into one value, so `ocr_document_to_pdf` takes 6 parameters instead of 13. `ocr_folder_to_pdf` had no callers at all and `ocr_folder_to_pdfs` only tests, so both are gone — the shipped loop is `OcrPdfWorker`'s, and it now has its own coverage.

- [x] **Dropped the Straighten beta label** — the badge and its amber sidebar highlight are gone from the app, the built-in manual and the token set.
- [x] **Fixed the PDF Conversion icon** — it was `U+1F5CE`, the only astral-plane glyph among the eight sidebar icons, and IBM Plex Sans has no coverage, so it rendered as a tofu rectangle everywhere. Now `U+25A4`, and a test keeps every nav icon inside the BMP.

- [x] **TIFF merge scheduler behind a testable seam** — `utils/batch.py` gains `run_group_batch`, the group-level counterpart to `run_file_batch`: bounded concurrency, submit-as-you-complete, and a cancel that stops queueing without abandoning running groups. `TiffMergeWorker` was the last worker owning its own loop and the last with no direct coverage.
- [x] **Merge core creates its own output folder** — four of five module cores did; `tiff_combine` relied on its caller and failed with a confusing "No such file or directory" when one did not.
- [x] **Staged-update handle** — `utils/update_checker.StagedUpdate` carries staged path, target and hash together, so `web/app.py` no longer reassembles the triple and `apply()` takes one argument.
- [x] **Dropped the inert customtkinter exclude** — `packaging/dpa-toolkit.spec` named a package nothing depends on.

- [x] **One grouping rule, app-wide** — `modules/grouping.py`. TIFF merge and OCR each inferred document grouping separately and had drifted: OCR demanded exactly four digits, so the `filename_seq` form the workflow produces was never grouped; merge *validated* against a two-underscore pattern and rejected that form outright. Sequences are now any width and order numerically.
- [x] **Fixed the split round trip** — `tiff_split` writes `{stem}_{page:03d}.tif`. OCR grouped none of it (three digits, not four), and merge rejected any page whose source stem had no underscore — so a split TIFF could not be merged back or OCR'd as one document.

- [x] **Run the test suite on pull requests** — `ci.yml` runs the suite on every PR and on master, on windows-2025 to match the release environment. It found two Windows-only test defects on its first run.
- [x] **Allow an EXE build without a tag** — `release.yml` accepts `workflow_dispatch`, so a branch can be built and smoke-tested before merge. Dispatch builds attach the EXE as an artifact and cannot publish a release.

- [x] **Give `crop_image` a status** — auto-crop classified skip-vs-fail by substring-matching the error text (`"too small"`, `"blank"`, `"white"`). The core now returns `CROP_SUCCESS`/`CROP_SKIPPED`/`CROP_FAILED`.
- [x] **Run PDF reduce and PDF/A on the shared batch loop** — both carried a copy of the same enumerate-and-loop block inside a 220-line if/elif, with no coverage at all.
- [x] **Fix `PdfConversionWorker.get_results`** — it returned a raw `JobResult`, which is not JSON serialisable, so `/api/pdf_conversion/state` and the SSE done event would have failed at runtime. Guarded now by a contract test across all seven workers.
- [x] **Cover `OcrPdfWorker`'s loop** — the longest loop in the codebase, previously untested. Skips cleanly where Tesseract is absent.

- [x] **Fix deskewing against OpenCV 5** — `HoughLinesP` changed from `(N, 1, 4)` to `(N, 4)`, so `x1, y1, x2, y2 = line[0]` unpacked a scalar. Blocked the next tagged build.
- [x] **Cap dependency majors** — every requirement was lower-bound only. Three had already crossed a major unnoticed: Pillow to 12, pypdf to 6, pypdfium2 to 5.
- [x] **Retire the legacy CustomTkinter desktop UI** — `gui/` was 6,069 lines, untested, excluded from the EXE by `packaging/dpa-toolkit.spec`, and took most of the churn. Tkinter itself stays for the native file pickers.
- [x] **Record ADR 0001** — `docs/adr/0001-single-web-ui-adapter.md`.
- [x] **One tool registry and job runner** — `utils/tool_registry.py` and `utils/job_runner.py`; fourteen per-tool routes became two; `web/app.py` 817 → 445 lines.
- [x] **Add a dependency gate to the web UI** — `check_tool_dependencies` appeared zero times in `web/app.py`; jobs started without OpenCV failed per-file instead of refusing up front.
- [x] **Unify tool ids** — `merge_tiffs`/`tiff_merge` were reconciled by an alias map; one vocabulary now.
- [x] **Guard an unprepared start** — `Path("")` is `Path(".")`, so starting without preparing ran the job against the working directory.
- [x] **Type job results** — `utils/job_result.py`; seven workers built four different dict shapes and composed summaries the browser then re-derived differently.
- [x] **Share the per-file batch loop** — `utils/batch.py`; four copies collapsed into one.
- [x] **Write an error report from the web UI** — only the Tk UI ever did, so the error folder could hold nothing explaining what failed.

### Earlier

- [x] Publish v1.1.3 – v1.1.9 one-file Windows EXE releases via GitHub Actions
- [x] Make the PyInstaller EXE the primary deploy target
- [x] Strengthen automated test coverage — suite now at 124 tests
- [x] Add a standalone Straighten Images job writing to `straightened/`
- [x] Optional straightening before crop
- [x] TIFF Merge: keep `Finished` non-clickable until a new job is loaded; warn when `merged/` already exists
- [x] TIFF Split: keep `Finished` non-clickable until a new job is loaded
- [x] Keep dashboard and docs aligned with shipped behavior
