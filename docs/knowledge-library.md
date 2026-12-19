# Shared Knowledge Library

[中文](knowledge-library.zh-CN.md) | [Documentation index](README.md) | [Project center](project-center.md)

The knowledge library stores reusable research lessons and reference documents across projects. Learning is implemented through preserved provenance, human review and retrieval in subsequent research. Published knowledge is discoverable globally; pending drafts are excluded from automatic retrieval.

## Items, Revisions and Assets

Items have stable identities. Editing creates a new revision; review confirms the exact revision and source fingerprint. Publishing, rejection, withdrawal and source navigation are supported. Lessons describe applicable strategies, algorithms, universes, dates, costs and limitations. Negative results and insufficient evidence are useful outcomes. Conflicting lessons retain their separate sources instead of overwriting one another.

External papers are references, not platform verification evidence. Immutable originals retain SHA256; extraction freezes selected image pages, ordered text chunks and character coverage. Supported formats reuse existing text, Markdown, code, CSV/XLSX, PDF and image handling, including 25 MiB per file, 300 PDF pages, one million spreadsheet cells and parser resource limits. Web URLs and descriptions can be saved in manual knowledge drafts; the platform does not fetch those pages.

Private research attachments do not become globally shared automatically. Publishing to the library is an explicit sharing action using independent asset storage and authorization. Original research-scope and browser-owner restrictions remain. Knowledge management does not edit or delete raw market data or reports.

## Automatic Extraction

Uploaded documents queue extraction automatically. The library configures its own model, reasoning effort, cumulative automatic token budget, per-job turn cap and per-turn timeout. Missing configuration pauses work; unavailable models are not replaced automatically. Knowledge jobs share the existing global Codex admission gate, with one model turn executing at a time.

Parseable text is extracted in original order in blocks of at most 12,000 characters, followed by bounded hierarchical summary merging. Jobs retain coverage, block results and progress; resuming preserves completed steps and cumulative usage. Scanned PDFs require selected pages, with at most eight images/pages per turn and no automatic OCR. Mixed PDFs default to extractable text only; users can explicitly select image pages before extraction. Frozen coverage notes state which images or scanned pages were not visually read. Selected images accompany the first extraction step, rather than being injected again during merging. Failures, retries and merges consume the applicable turn and token budgets. Unknown usage blocks subsequent automatic calls. An active turn may finish over budget; this is an admission limit rather than an exact token cutoff.

New research approval explicitly includes concluding lesson extraction. Saving a formal conclusion creates a separate extraction job while the research remains completed. It consumes the source topic's automatic-analysis budget; extraction failure does not rewrite the formal conclusion. Existing approved plans do not silently gain additional model calls.

Historical research is first listed by the program, covering formal conclusions, completed results and explicit failure evidence. Users select batches and configure model/budget to produce pending lessons without rerunning research or changing past approvals. Identical source fingerprints are not extracted again. Results require review before publication; model tools cannot approve knowledge or start backtests, engineering or trading.

Historical candidates distinguish `unprocessed`, `queued`, `extracted`, `stale` and `protected`. A changed fingerprint for the same source can be extracted in a new batch. Protected candidates expose only a safe placeholder and an unavailable reason, without the original title, body or fingerprint. Queued and extracted exact sources are not queued twice, including completed extractions that found no reusable lesson.

## Retrieval and Research References

New research automatically discovers up to five short cards of relevant valid knowledge using Chinese/English keywords, tags, strategy categories and market labels; bodies are read on demand. Matches rank by relevance, then update time and ID. General methods can match across categories; unrelated recent items do not fill empty results. Browsing the library or project pages does not invoke models. Used knowledge records exact item, revision, source fingerprints and actual character-reading ranges and is frozen again on plan approval.

New revisions affect subsequent research only. Changed sources mark content stale; stale or withdrawn knowledge is excluded from model retrieval and reads. Deleted or sealed sources also hide dependent content in library details. Historical references preserve identity and an unavailable reason; library copies cannot bypass seals. Moving a topic or archiving its project does not reattribute or automatically withdraw published knowledge. Additional unrelated research does not invalidate every existing lesson.

## Entry Points and Operations

The global library provides items, revisions, assets, extraction jobs, historical candidates and budget configuration. Project knowledge tabs show project sources and link to the global library. HTTP APIs start with `/api/knowledge`. Models use `search_knowledge` and `read_knowledge` for permitted content and restricted extraction tasks to submit pending drafts.

See [project center](project-center.md#apis-and-schema-deployment) for schema deployment. Daily local deployment requires preflight, backup, recovery verification and explicit authorization. Knowledge approval does not approve research, change a strategy's current version or enable Paper deployments.

`KNOWLEDGE_FILES_DIR` overrides the default `data/knowledge` original-file directory. Back up that directory together with the database revisions. Pause normally controls future calls; pausing an uncertain dispatch requests the existing worker's explicit-stop recovery. Unknown token usage is retained after stopping and does not become zero.

A saved extraction can remain completed while its remote call is uncertain. Jobs expose `needs_call_reconciliation=true` for this case; the explicit reconciliation action stops the uncertain call without discarding the completed results or their usage.

Protected origins also replace extraction-job titles and coverage notes with safe placeholders and hide source/result links. Execution state, token usage and reconciliation controls remain available; viewing the job does not alter its stored results.
