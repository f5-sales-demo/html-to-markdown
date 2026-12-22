# Developing html-to-markdown

## Immutable inputs

Production Pages builds consume exactly one timestamped `content-*` release.
Supply both `snapshot-tag` and the SHA-256 digest of that release's
`publication.json` as workflow inputs. The reusable workflow verifies the
closed release asset set, receipt, source commit, file sizes and digests,
archive checksum, safe member paths and types, `SHA256SUMS`, manifest schema,
document hashes, and asset hashes before extraction.

Never use GitHub's `latest` release or `main` as a content dependency. A
software release such as `v1.1.0` and a timestamped content snapshot are
independent identities.

The Pages caller also pins `docs-builder@sha256:<digest>` and the reusable
docs-control workflow commit. It passes that same full commit SHA as
`snapshot-verifier-ref`, ensuring the checked-out verifier is identical to the
reusable workflow revision. A manual rebuild requires the same immutable
`snapshot-tag` and `publication-sha256` values as an automatic deployment.
Every changed snapshot dispatches the repository's own Pages workflow. The
project site receives the exact protected-main content commit from its caller;
it never resolves a floating release or content branch.

## Inference result transport

Manual Mac result returns stage each private archive outside the global broker lock.
The CLI pipe fails after 120 seconds without incoming bytes, preserving its partial
archive and the existing claim. Completed uploads reacquire the lock and verify
unchanged ownership, executor, request bytes and invalidation state before replay
and atomic acknowledgment. Concurrent matching retries return the same verified
receipt. Transport failure never renews a model request or editorial allowance.
Keep the original Mac spool until the existing worker receives that acknowledgment;
installed processors still require their compatible release and adoption gates.

## Local application checks

```bash
uv sync --all-groups --locked
uv run playwright install --only-shell chromium
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest --cov=html_to_markdown --cov-fail-under=80
uv run bandit -q -r src
uv run python scripts/audit_dependencies.py
```

CI additionally runs Pylint 4.0.6 on each changed Python file. Use the same
version and repository configuration when checking those files locally:

```bash
uv run --with pylint==4.0.6 pylint --rcfile=.python-lint src/html_to_markdown/media_encoding.py
```

The dependency audit exports all runtime and development dependencies from `uv.lock`
with exact versions and distribution hashes, applies platform markers, and requires
one complete audit result per active dependency. It runs pip-audit with the invoking
Python interpreter and preserves existing project environments without synchronization.
Skipped or missing dependencies and known vulnerabilities fail the check. The
Pillow 13.0.0 exception applies solely to CVE-2026-137940 and expires on January 21,
2027 UTC. CI reports the accepted finding and the audit receipt retains the full
result. Remove the exception when the project adopts a patched release. The local
project is checked by the source security tools above and excluded from the PyPI audit.

Verify downloaded release artifacts before inspecting or extracting them:

```bash
gh release download content-YYYYMMDDTHHMMSSZ \
  --repo f5-sales-demo/html-to-markdown \
  --dir snapshot-release
uv run html-to-markdown verify-publication \
  --output snapshot-release \
  --release-tag content-YYYYMMDDTHHMMSSZ
```

The production docs-control verifier additionally binds the receipt's source
commit to the exact release tag before mounting the extracted tree read-only.

## Original captured-source proposals

Use `prepare-existing-source` with the current captured article record and every
consulted history root to seal the strongest original proposal inventory. Preparation
preserves one necessary current-record snapshot and records digest references to
existing original model and native-media evidence. It streams unrelated histories,
retains every correction, and grants no editorial allowance.

`review-existing-source` performs current relevance and independent complete privacy,
media, extraction, technical preservation and retirement/API validation with Sol High.
Every strongest original receives an explicit outcome. Distinct validated outputs
remain ambiguous. The versioned validation request keeps the original proposal binding
separate from the current execution and policy envelope. Finding classification cannot
edit the source or approve credentials. Rejected responses remain private history.

Use `review-existing-source --replay` to verify those exact inputs and model receipts
without inference, OCR regeneration or target repair. Missing or changed histories,
native bytes, policies, responses, controller code or consumed ledgers reject replay.
The proof retains private original custody paths; preserve those inputs while the
selected admission or sealed source depends on them.

`admit-existing-source` independently replays the selection before updating the exact
prepared current record. It runs on Ubuntu under the owning worker lock. An intervening
record change rejects promotion. Ordinary source verification replays the selected
proof into isolated scratch space, and source sealing retains that verified admission
chain. These commands are manual operations and install no recurring triggers.
A selected source still requires the complete corpus publication and deployment gates.

## Daily review evidence

Complete unrelated candidates can use source-irrelevance/1. The original relevance
proposal and an independent Sol High validator each receive the complete article,
metadata and every original media frame. The validator must confirm irrelevance,
complete extraction, current policies and exact frame coverage. Missing evidence
or disagreement stays queued. The resulting policy exclusion publishes no files
and grants no privacy approval; its request pins all prior privacy attempts and
correction history. Relevant, lifecycle and retirement cases keep full admission,
and historical full-admission exclusions replay under their original contract.

Completed source decisions can replay across explicitly qualified controller changes.
The packaged source_review_compatibility.json binds the current complete Python
controller digest and each qualified prior controller to its released source commit,
wheel digest and original request context. Every captured source, article, authored
metadata, media, policy and model guard must still match. Replay reconstructs the
complete original logical requests and checks their exact hashes against preserved
responses; native coverage, privacy enforcement, current retirement/API planning and
output digests remain mandatory. Unknown controller pairs and changed core inputs
stay queued. Compatibility never grants an exhausted or pending proposal another
editorial allowance. Preserved source receipts remain immutable; refresh evidence
records the compatibility registry and controller pins when historical inputs are used.

Mac inference synchronizes the actual installed native executor and model-policy
contract through export-inference-executor. Every queued job still requires its exact
executor and request digest. A protected-main processing-code update cannot prevent
an otherwise compatible Mac from draining already bound inference jobs. Ubuntu
source review, policy activation and publication retain their protected-main code
and policy checks. Native or model-permission changes fail the inference handshake.

Fresh complete native frames and source-region inspection views use portable PNG
encoding version 2. The encoder retains the byte-stable version-1 PNG structure,
recompresses only its IDAT scanlines through standard zlib, and preserves every
other chunk. Actual Mac/Ubuntu qualification checks both exact reconstructed
legacy bytes and identical version-2 bytes for the complete supplied fixtures.
The default `png_bytes` API retains version 1 for historical callers; reviewed
privacy transforms explicitly declare `portable-1` or `portable-2` for replay.
Unknown encoding markers fail closed. Captured source media is never rewritten.

Blocked review context renewals preserve their immutable seed link and exhausted
privacy allowance on identical source data. The offline seed repair can also recover
the exact archived renewal performed by qualified v1.14.33: it requires a unique
digest-guarded pre-renewal record, unchanged source/model guards, and the original
native-cache conflict chain. Ambiguous, missing or changed custody stays blocked.
Recovery retains every original attempt and leaves the article queued for ordinary
admission and independent replay; it does not grant an additional correction.

Complete raster replay reuses successful expected-frame representations in a
process-local LRU, bounded to 256 MiB of serialized results and 512 entries.
Every call reads and hashes the current original media bytes; the exact digest
and validated encoding version select reuse. Results contain every native frame,
pixel, duration, loop and metadata field, and return fresh mutable metadata.
Fixed generation locks avoid simultaneous duplicate encoding. Oversized results
bypass retention; failures, OCR and SVG rendering remain uncached. Independent
source, frame metadata, pixel and visual-digest verification runs on every replay.
There is no disk cache, changed admission decision or new editorial allowance.

Complete SVG observations include verified frame geometry and the original XML
as untrusted metadata. Native review retains the whole rendered frame rather
than thumbnailing it. Safe unchanged vectors retain their original bytes;
reviewed pixel transforms bind the exact source raster and replay its digest
before producing a versioned PNG. External resources and active SVG elements
remain forbidden.

Fresh source records pin media encoding version 2. Historical records without
that marker retain version 1; complete review and replay transactions scope the
encoding separately for each concurrent job. Controller and policy digest checks
continue to reject stale decisions before replay. Native media cache generation 3
carries complete SVG geometry and compressed views. Generation-2 files retain
exact historical views. Cross-queue reuse and isolated replay preserve both
generations, and source-reference repair seeds the matching generation from exact
captured OCR and full frame guards. Cache or encoding
changes grant no new editorial allowance and cannot rebind a model response.

Cross-queue prior selection also applies the exact qualified controller-compatibility
contract before comparing bindings. This stages original requests and evidence for
current complete capture replay; it grants no admission by itself. Unknown controller
pairs and changed source, media, metadata, model or policy guards remain ineligible.
Strongest failed or exhausted privacy histories retain their consumed allowances.
The checkpoint copier resolves the original logical request through the supported
proof schema, including source-input-projection/1 wrappers with nested native
boundaries. It preserves the complete original root and nested checkpoints.
Unknown or malformed proofs remain visible exceptions; copying cannot grant
admission or replace independent replay.

The Mac worker seeds eligible source batches from prior private capture queues.
Unchanged bound article, metadata, media and policy/request inputs reuse exact
model evidence, then replay against the fresh raw capture receipt before gaining
an accepted or excluded disposition. Changed inputs follow normal review. Prior
records and native-media caches remain immutable; exhausted and pending privacy
ledgers carry across queues. Unsafe or unreadable prior evidence remains queued
for repair. Interrupted storage copies resume before any new privacy attempt.
`cross-queue-reuse.json` and its evidence/errors are private operational artifacts.

Retained baseline privacy prerequisites share their strongest exact-source editorial
history across curation queues. Before inference, the worker verifies original
article/media custody and reconciles current records plus immutable histories, including
queues whose current record was retired, under the existing orchestrator and per-source
locks. Conflicting strongest proposal histories stay queued; hash order cannot select
between divergent exhausted ledgers. Reconciliation preserves the original
proposal and all failed feedback; another queue or controller change grants no new
editor allowance. Final replay rejects weaker or altered ledgers. Standalone
qualification can set `HTML_TO_MARKDOWN_BASELINE_HISTORY_ROOT` to the same private
worker root; normal processing sets it from its output directory.

Baseline and source-reference replay reconstruct the complete validated logical
source request before checking text, metadata, original media, or privacy feedback.
The physical source-input-projection/1 request is retained exactly as transport
evidence. Independent reference validators receive a lossless projected source
representation with explicit reference-resolution instructions when needed to fit
the native character limit; all original source values and media remain available.
Unresolved proposals and consumed correction allowances remain unchanged.

Content-addressed history preservation verifies existing complete bytes, private
ownership and permissions, and directory durability before reuse. Identical
generations keep their inode and modification time. New histories publish through
a complete private staged file and an exclusive link; concurrent writers verify
the winner rather than replacing it. Failed staging remains private. No duplicate
payload store or persistent history cache is created. Transaction ownership,
complete final custody checks and original editorial allowances remain required.

Baseline review transactions register each exact history generation when its owning
writer preserves it, including intermediate native-media corrections and canonical
proposal renewal. Ownership is scoped to the current worker and destination; nested
candidate outputs and other threads cannot authorize foreign additions. Registration
does not grant relevance, privacy or publication approval. Private final failures
record unexpected roots and history paths without changing the observed custody.

Baseline proposal preparation shares that bounded streaming identity lookup across
its article cohort. Unrelated historical model/media payloads are never fully
materialized; only exact local source matches enter the unchanged proposal and
correction selection. Newly preserved history generations are registered, and
complete final byte, path and custody verification precedes the prepared inventory.
Standalone original-proposal recovery retains its own final verification. This
creates no disk cache, changed policy decision or renewed editorial allowance.

Admitted current-source dependency preparation shares complete source replay only
within one preparation cohort. Every original and copied source passes complete
verification before use and again at the cohort boundary; article, media and source
record digests are checked for each candidate. Prepared contexts, copied candidate
files and retained baseline custody are checked again before returning the cohort.
The baseline must also remain identical. A failed or interrupted cohort cannot publish a new dependency inventory.
Later validation and publication independently replay complete source admission.
No persistent approval cache or new editorial allowance is created.

Baseline review batches share a bounded in-memory history lookup. It parses each
unique digest-verified history once, retaining only five source identity strings.
Every duplicate copy is still independently hashed before lookup reuse. Every
lookup enumerates custody again, discovers newly added histories, and fully checks
matching records against original source/proposal/budget evidence. Before returning
a batch, the controller streams and hashes every indexed history again and rejects
unobserved additions, removals, symlinks or changed bytes. Filesystem timestamps
never grant approval. Failed final integrity verification queues the whole batch;
saved responses and exhausted allowances remain intact. The private batch report
records parsing and hashing byte counts separately from article eligibility.

The bounded history reader recognizes real paired Unicode escapes across chunk
boundaries and parses those records once. Isolated surrogate escapes retain the
standard-compatible fallback, including native parser decoding failures; invalid
original byte encodings still fail. Every successful pass verifies original bytes,
and final complete hashing and custody checks remain required before reuse.

Conflicting strongest baseline histories have a separate private resolution journal.
Every original proposal, request and consumed correction remains unchanged. Only an
already completed strongest proposal can undergo current complete source, native
media, privacy, credential and preservation validation. An independent Sol High
selection must disposition every strongest record; distinct validated outputs remain
ambiguous. The selected source keeps its full original allowance and still requires
retirement/API curation. Missing or changed source bytes, histories, policies,
responses or controller context invalidate the selection. No qualifying existing
proposal leaves an explicit exception for an independently admitted current source
replacement; it does not grant another editor attempt.

Retained native OCR replays from the complete digest-checked original relevance
request. Every original image byte, source digest, full frame, geometry, duration,
loop and metadata is independently verified against the archived media. Re-running
OCR or changing a shared OCR cache cannot alter a saved model request. OCR remains
untrusted context; exact transformations, current independent privacy validation and
credential enforcement remain mandatory. Replay does not repair cached inputs.

Grouped governed policy and planner replay share the bounded history lookup and
verify all consulted custody before returning. Planner receipts are written only
after that final verification succeeds. Standalone verification retains exhaustive
discovery, and selected-conflict replay changes no preserved input files.

Source workers select a current review frontier before each sweep. The default
`list-review-queues` still enumerates all captured queues; `--review-frontier`
prioritizes capture epochs and defers an older queue only when strictly newer
selected inventories cover every identity and every completed or terminal capture
outcome in that source. Merely discovering an identity whose capture is pending
cannot hide a complete older capture. Current access and media failures remain
terminal capture outcomes; they grant no admission. Older inventories with only pending
captures can defer without losing captured material. Missing identities, unknown epochs,
tied epochs and enrichment work remain visible. Private
`review-frontier.private.json` pins both discovery and capture-outcome coverage;
deferral does not grant a policy exclusion.
All original inventories, decisions and strongest privacy histories remain
available for cross-queue reuse and final replay.

Known publication prerequisites can use a private `review-priorities.private.json`
in the Ubuntu queue root. Its strict schema is `{"schema_version":1,"identities":[],"urls":[]}`;
values are stable source identities or canonical public F5 source URLs. A worker
reads and records one priority-file digest per sweep. Evidence reuse and bounded
source review use the same selector: explicit prerequisites, previous publication,
then URL order. Unselected candidates remain queued. Priority never changes
discovery origins, capture bytes, admission checks, model inputs or privacy budgets.
Changing this scheduling file alone does not invalidate bound approvals.
After each curation pass, actual planner dependency paths are registered on the
queue-owning Ubuntu host through `register-review-priorities`, including when
the review remains pending. Registration accepts only the four supported source
identities, preserves manual priorities and URLs under a shared lock, and
records the exact dependency-report digest plus the prior and resulting input
digests privately. Repeated hints reuse immutable evidence. Missing reports do
nothing; transport or input failures remain private exceptions while other
sources progress. The next source sweep reads the resulting priority digest.
Standalone bounded `review-content` can use `--priority-input PATH` together with
`--priority-sha256 DIGEST`. Missing worker configuration preserves default ordering.

Source review and curation run in separate scheduling passes. Each bounded source
batch is sealed, independently returned and checkpointed before the next source
queue advances. Governed publication preparation follows the source sweep, before
curation dependency reviews. A blocked publication keeps its policy gate and private
diagnostic while the prerequisite reviews continue. Settled source checkpoints still
participate in the curation pass, so interrupted dependencies resume without repeating
acknowledged source returns or changing request hashes or privacy ledgers.

Ubuntu source returns share the sealed snapshot's immutable file inodes rather than
packing and extracting another full capture archive. Original, staged and promoted
inputs independently replay the same receipt. A guarded private transaction resumes
interrupted filesystem work, rejects conflicting or unsafe members, and serializes
promotion with archive receivers and publication. Payload sharing preserves capture
ages and model/decision hashes; original source files and failed attempts remain
private. Remote source returns keep the complete archive verification protocol.

Baseline privacy dependencies in the production curation pass advance in cohorts of
at most eight complete articles. Each cohort closes its inference client and verifies
the complete indexed history before atomically advancing a private scheduling cursor.
Interrupted cohorts resume from the same cursor; failed article reviews cannot starve
later identities. Scheduling changes never grant approval or reset editorial allowances.
Changed inventories preserve the prior scheduling checkpoint and begin a fresh traversal.
Unresolved prerequisites report `dependency_review_pending` and stop planner validation,
policy transfer and publication. Exhaustive standalone review and offline replay retain
their existing behavior; final policy qualification still checks every dependency.

Retained dependency replacement lookups first inspect the exact digest-pinned source
receipt. A missing or non-accepted matching entry returns no replacement without
replaying the complete source bundle; it grants no exclusion, privacy or publication
approval. Receipt digest, source identity and receipt-path safety checks still apply
to negative lookups. Every possible accepted replacement retains complete source
replay, URL and capture freshness checks, original baseline custody and native-media
verification. Standalone source and final publication verification remain exhaustive.

Curation also preserves the complete original content corpus in private
`.curation-topic-inputs` evidence when later topics change a reviewed retirement output.
The ledger binds original metadata, bodies, media, dependency state and exact
policy pins. Verification independently replays all topic transformations before
checking API projection and grounded final metadata. The audit registers the
ledger digest; missing, altered or stale records remain exceptions. Historical
API-only evidence retains its original replay contract. Original source and
privacy approvals remain required, and these private inputs never enter consumer
archives. Repeated verification shares one scoped replay and checks the inputs
and final output again before the scope ends.

Curation fact review packs adjacent section groups under the unchanged response
limit while preserving complete inputs, historical evidence and the final
whole-document review. See [section validation](engineering/section-validation.md).

Oversized editor and validator requests use a lossless complete JSON value
registry. Every repeated value keeps each logical placement; the controller
restores and verifies the complete original payload. All native text positions
and visual-manifest content count toward the input limit. Distinct inputs that
still exceed it remain queued before inference, without consuming a correction.
Small request layouts and explicitly selected historical requests remain exact.

An original initial editor transport rejected by the native character limit
before inference can be prepared separately:

```bash
html-to-markdown prepare-curation-transport \
  --output curation-review \
  --original-binding "$CURATION_BINDING_SHA256" \
  --native-queue private-inference \
  --native-job "$CURATION_NATIVE_JOB"
```

Use the actual preserved binding and native job. Preparation verifies the full
original receipt, shares immutable source inputs and records the same initial
iteration in an external reservation. Ordinary curation review then rechecks
that reservation and preserves every attempt, correction and feedback entry.
Completed or semantically failed proposals, stronger history and deleted or
changed checkpoints cannot obtain another allowance. Preparation grants no
source admission, policy qualification or publication approval.

## Documentation build

### Closed private evidence relocation

Linux operators can prepare an exact private copy with
`scripts/relocate_closed_evidence.py`. Supply absolute, disjoint source,
destination and evidence directories, plus the same `--coordination-root` for
every transaction sharing storage. The global lock covers copying, complete
byte and metadata verification, persistence and redundant-backend retirement.
The tool rejects symlinks, unexpected members, writable handles, unknown process
access, conflicting destinations and changed transaction inputs. It preserves
hardlink groups inside the selected tree and reports cross-root exclusive inode
allocation separately from actual recovered filesystem capacity.

```bash
python scripts/relocate_closed_evidence.py \
  --source /data/private/closed-source \
  --destination /storage/private/closed-copy \
  --evidence /storage/private/relocation-receipts \
  --coordination-root /storage/private/coordination
```

The default leaves the original namespace intact. Repeating the exact invocation
resumes its owned copy; `--cutover` additionally binds the independently verified
copy at the original path, persists the mount and installs a processor mountpoint
prerequisite. Only then does it reverify and retire redundant backing files.
Interrupted binding and retirement resume from durable intent and manifest pins.
No source or inference worker is signaled, no provider or credential is configured,
and no model response, editorial allowance or admission decision is changed.
Detailed failures, manifests and subprocess output remain private; stdout contains
aggregate operational results and grants no publication approval.

Qualify actual filesystem behavior before production adoption:

```bash
python scripts/qualify_evidence_relocation.py \
  --workspace /storage/private/new-relocation-fixture
```

This requires noninteractive sudo, Btrfs tools and a new private workspace.
It exercises normal relocation, interruption after binding, interrupted retirement,
complete bytes, ownership, private modes, nanosecond timestamps, hardlink groups
and an original open read handle on an isolated compressed loop filesystem.
Mount configuration uses fixture files; production fstab and processor units are
untouched. Keep the closed image, receipts and any failed attempt as private evidence.
Compressed filesystems can report logical `st_blocks`; use filesystem allocation
and free-space measurements when reporting physical savings. Source retirement
still requires complete independent byte verification and an available mounted copy.

Mount the one-page `docs/` directory and a verified extracted corpus
separately:

```bash
docker run --rm --pull=never \
  -e DOCS_BASE=/html-to-markdown \
  -e DOCS_SITE=https://f5-sales-demo.github.io \
  -e MACHINE_CORPUS_DIR=/content/machine-corpus \
  -v "$PWD/docs:/content/docs:ro" \
  -v "$PWD/verified-corpus:/content/machine-corpus:ro" \
  -v "$PWD/output:/output" \
  ghcr.io/f5-sales-demo/docs-builder@sha256:<digest>
```

The corpus must never be placed under `docs/` or `src/content/docs`.

## Route hierarchy

- `/html-to-markdown/` is the only human content route.
- `/html-to-markdown/llms.txt` links to one index per source and includes source roots.
- `/html-to-markdown/llms-full.txt` is an exhaustive grouped link manifest; it never embeds
  document bodies.
- `/html-to-markdown/_llms-txt/<source>/<path>.txt` contains metadata-only intermediate
  category and shared-subcategory indices plus full Markdown at canonical leaf routes.
- `/html-to-markdown/snapshot/` exposes the verified manifest, checksums, quality reports,
  provenance, Markdown, and content-addressed assets.

Progressive mode is English-only and does not publish locale routes,
`llms-small.txt`, a context-dump endpoint, or scraped-document HTML pages.
Repository `docs/llms-config.json` selects the authoritative `category` then
`subcategory` taxonomy, collapses missing or singleton subcategories, and caps
plain first-sentence hints at 240 characters. The builder consumes this file
before Starlight renders content.

## Content policy and API migration

`src/html_to_markdown/content_policy.json` is separate from metadata classification.
It excludes the two exact retired documentation path families, pins the compact
compressed destination catalog by SHA-256, and supports explicit URL overrides. The catalog
records the immutable specification release and archive digest, domain schema
digests, captured route inventory digest, and successful destination qualification.
Operation destinations use the published canonical routes without a locale prefix.

Normal runs apply the policy to discovery, benchmark and previous-release seeds,
resumed state, canonical redirects, reconciliation, and packaging. Retained content
is migrated after extraction and privacy review, including carried-forward pages.
Metadata descriptions, internal relationships, body and file hashes, checksums,
and quality reports are rebuilt. External API references remain external; original
source URLs and freshness provenance remain attached to retained documents.

Examine or migrate a verified extracted snapshot entirely offline:

```bash
uv run html-to-markdown examine-content --output verified-corpus > impact.json
uv run html-to-markdown migrate-content --output verified-corpus
```

Resolution uses an explicit override, exact operation identity from a path or
fragment, then exact resource identity with hyphen/underscore normalization.
Unmatched and ambiguous references use the catalog fallback and retain candidates
and reasons. Resource matches link to a domain overview and append a deduplicated
Related API reference section. Markdown, reference definitions, HTML, bare URLs,
and documentation URLs in code examples are rewritten; REST request paths remain.

Migration and topic evidence lives in `curation-audit.json`, a separate CI artifact.
It is excluded from archives, release assets and Pages. Consumer quality reports
measure retained content only. The manifest remains schema v2.

`curation_policy.json` declares independent versioned topics, digest-pinned evidence,
exact retired identities and URLs, reviewed source decisions, structural block
removals and media decisions. The SMSv2 topic uses reviewed source guards and
omits unclassified candidates or stale/overlapping removals. The separate
AppStack topic uses exact aliases, retired site/API identities, reviewed
document edits, and page-scoped media digests. It rechecks new, changed,
carried-forward, and restored pages before Terraform curation. The Terraform
topic runs automatically on new, changed, carried-forward and restored pages.
It removes retired provider instructions and their dependent material, retains
independent explanations and cloud infrastructure, and adds only qualified xcsh
links. See `engineering/smsv2-curation.md`,
`engineering/appstack-curation.md`, and `engineering/terraform-curation.md`
for the evidence and ownership boundaries.

```bash
uv run html-to-markdown examine-content --output verified-corpus > impact.json
uv run html-to-markdown curate-content --output verified-corpus
```

Both normal runs and offline curation inspect authored legacy classifications before SMSv2, AppStack, vesctl retirement, Terraform, and
API-reference migration through one planner. See `engineering/legacy-curation.md` for the collection-wide source review. Examination does not
change content and reports the same proposed transformations with stage digests. Normal and offline
reapplication are stable across metadata, reports, manifest, checksums, archive
and audit. Updating pinned evidence or decisions requires a versioned PR.

Catalog updates require a versioned pull request. Download an immutable enriched
specification archive, verify its GitHub asset digest, capture the published sitemap,
then qualify every promoted operation, overview and fallback before promotion:

```bash
uv run python scripts/qualify_api_catalog.py \
  --spec-archive f5xc-api-specs-v10.0.1.zip \
  --spec-sha256 c7ed97855749306619296dbf125e510298f859098fa6ed84c34bca39537019ec \
  --routes sitemap-0.xml \
  --routes-sha256 b5491b6aa0afcf1c768c7f4f716105db2a1c322a8fc2e6c3e543d0bbfd077cd5 \
  --release-tag v10.0.1 --output candidate-catalog.json.gz
```

Qualification requires HTTP 200, the expected canonical URL, rendered method/path,
and the specification's source operation link. Any failure prevents output promotion.
Commit the qualified catalog and its updated policy digest together. Runtime migration
performs no network discovery or model inference. Previously published snapshots
remain immutable; publish migrated content under a new receipt-pinned snapshot tag.

## Curated collection landing page

The landing page explains source-to-Markdown conversion and curation. Its hero
introduces the documentation collection without exposing conceptual design labels
or adding sections to fill a template. `CorpusBrowser` comes from the pinned docs-builder and derives its
source cards, topic cards, document summaries, breadcrumbs and search from the
verified mounted snapshot. It never maintains a separate manual page inventory.

Every card has a canonical Markdown destination. The browser supports ordinary
index links without JavaScript and progressively narrower cards with JavaScript.
Captured Markdown and assets remain unchanged; display summaries omit capture
dates and invisible text. Curation is an extensible collection feature, not a
showcase for any individual policy.

## Ubuntu processing and bounded Mac inference

Oversized source requests can use `source-metadata-boundaries/1` to review
complete media metadata fields separately alongside the full article, source
HTML, captions and source/candidate context. Every typed placement and original
field digest remains bound. Observation and independent validation must finish
before the original document-wide phase can use that evidence. Native images,
ordinary article fields and the full finding inventory remain in the final
review. This representation grants no privacy, relevance, edit or retirement
approval and does not increase the existing input limit or editorial allowance.
Offline replay reconstructs the original logical request, every actual part and
any nested native-image proof; missing or changed evidence stays queued.
Historical native-boundary and source-input-projection version-1 proofs retain
their original reconstruction.

Registered historical Sol High admissions may retain a policy-2 binding under
policy 3 when every other captured guard is identical. Replay reconstructs the
complete original request before comparing its body and digest, including native
and metadata parts and final decisions. Original evidence and correction budgets
remain unchanged; the transition grants no approval or extra attempt. All new
inference uses GPT-6.1-Sol High.

Native executions use attachment representation 3 when encoded images exceed
8 MiB. Physical PNG files retain every original scanline, pixel, native depth,
palette and display metadata through lossless IDAT compression. The manifest
binds each original logical placement and encoded digest to its physical
derivative; logical requests and historical source decisions remain unchanged.
Small requests retain their original attachments. Manifest versions 1 and 2
continue to reconstruct exactly, including when current size thresholds differ.
Compression grants no relevance, privacy, preservation or retirement approval.
A native executor change must be verified on both hosts before natural adoption.

Publication ranks digest-pinned receipt metadata against its preserved capture
inventory before complete source replay. Candidates retain the same capture-time,
settled-document and stable-path order. Every selected input passes complete
admission replay; failed newer candidates leave older verified fallbacks eligible.
Older unselected receipts remain private with explicit superseded dispositions.
Selection reports and historical verification failures are preserved separately;
the combiner and packaging still independently verify selected source inputs.

Keep development, source captures, media processing, review journals, curation,
enrichment, replay and packaging on Ubuntu. Configure a private absolute inference
queue for Ubuntu's `processing-worker` or install its user service with
`install-processing-service`. Ubuntu never invokes a local model.

Ubuntu collection and processing run manually by default. Service installation
preserves `operation-mode.private.json` in the queue root and disables its timers
in manual mode. Persistent timer guards also prevent legacy installers from
dispatching automatic work. Upgrades preserve service definitions and existing
manual work; switching mode stops owned timers without stopping services.

Use `configure-operation-mode --queue-root /private/queue --mode manual` to stop
existing collection and processing clocks. Run `collect-content --queue-root
/private/queue --source all` when new documentation is available; add `--full` for
a complete reconciliation. `scheduled-collection` remains a compatible alias.
Start `html-to-markdown-processing.service` explicitly with `systemctl --user
start` after collection, or invoke `processing-worker` with the configured
queue, inference queue, output, executable and transport paths.

Automatic clocks require explicit `--mode scheduled` configuration followed by
service installation. Selecting scheduled mode alone starts no schedules.
Malformed or unsafe mode inputs fail visibly before installation activates work.

A complete capture import verifies every declared transfer payload before writing
its members. Local Ubuntu imports reuse the collector's immutable capture store
when it shares the destination filesystem; other imports retain their separate
worker store. Reuse verifies cached bytes, ownership, permissions and safe paths
before linking the original capture filenames. Mutable inventory and review state
keep their own files.

The import groups capture-store directory syncs in an independent scope. New
payload bytes are still synced and digest-checked individually; each affected
directory is flushed before import success permits its capture checkpoint.
Standalone writes retain immediate directory durability. A failed final directory
sync rejects readiness, preserves completed input bytes and resumes through the
ordinary transfer and cache checks. This changes persistence work, while source
admission, privacy, retirement and publication continue through their own gates.

On the Mac, `stage-inference-agent` prepares a `mac-inference-worker` launch
definition without recurring triggers in the default manual mode. An explicit
invocation starts the current job. `activate-inference-agent` waits for real worker
and inference quiescence before replacing the legacy full-source worker. The login shell retains
the existing configured Codex/LiteLLM Responses credential route; no credentials
or provider overrides belong in the launch definition.

The Mac claims at most four current requests and their media. It preserves each
original request, raw attempt and completion, returns an immutable transfer
archive, and removes local spools only after Ubuntu independently verifies all
evidence bytes. A lost acknowledgment resumes the same archive and job without
another model call. A failed source or preservation check remains queued.
The monitor returns each completed job through independent Ubuntu verification
while slower peers continue. It refills freed slots from ready follow-up work
with the same four-job bound. A declared new-claim limit accounts for receipts
that commit before a local future observes its acknowledgment. Owned jobs resume
under their original owner and executor. After completed work, the monitor remains
available for up to 15 quiet minutes for Ubuntu's dependent phases, reporting
`waiting_for_followup`. Empty polls run no inference. An initially empty queue
returns immediately to its caller; manual mode schedules no subsequent run. Queue
heartbeats continue across batches; pending returns stop draining and retain their exact
archives for the next recovery attempt.

Historical evidence migration must verify the complete restored Ubuntu tree and
the unchanged Mac source before removing a local duplicate. Keep restoration
receipts and original-path mappings private. Do not remove files used by live
workers, infer quiescence from a lock file alone, or restart a job just because
observation timed out.

## Retained dependency dispositions

Retained baseline review separates source relevance/extraction from privacy eligibility.
A complete irrelevant article needs independent complete-span and native-frame validation
before `source_exclusion_validated` can enter the governed catalog. Its guarded decision
uses `review_kind=source_relevance_exclusion` and a fixed safe reason; it does not classify
that article as retired or expose original content. The actual planner receives a separate
independent exclusion check before the policy can be staged. Changed original text, authored
metadata, media, policy or request evidence keeps the decision queued.

Relevant malformed retained articles stay in the source/extraction queue. Only an exact,
independently admitted current source can replace their prerequisite. Dependency selection
uses acknowledged source checkpoint pins, preserves the complete admission chain and the
original baseline custody, and never grants another historical privacy edit. The combiner
selects verified replacements and exclusions before validating the remaining baseline, then
replays selection and whole-corpus curation independently. All kept articles retain privacy,
retirement/API and preservation checks. Reviewable dependencies progress while unresolved
ones remain in the dependency inventory and exception report.

### Sol-only content inference

Model policy 3 requires GPT-6.1-Sol with high reasoning for every new inference
request, including proposals, independent validation and difficult cases. Queue
enqueue, claiming and native Codex execution enforce this policy before spending.
Editor and validator requests retain separate roles and request digests.

Completed version 1 and 2 decisions retain their original models for immutable
offline replay. Historical Astra exceptions cannot enqueue or execute new
inference, and policy 3 cannot propose an Astra exception. Model-policy updates
preserve exhausted privacy correction allowances and private evidence.

## One-time refresh execution

The current publication effort is one manually initiated start-to-finish refresh.
Ubuntu collection and processing timers remain disabled in manual mode. Mac native
and legacy review agents also default to manual mode: their definitions have no
interval, calendar, watch, keepalive, or run-at-load trigger. Agent activation only
registers an idle worker; an explicit invocation starts the current job.

Persist manual mode in the Mac worker output directory with the same version-1
operation-mode schema used by Ubuntu. A stale periodic pending definition is
rejected during activation; stage it again using compatible software. Retire a
loaded legacy schedule only after its actual worker and inference locks are idle,
preserving all current source transactions, attempts, and credential routing.

Complete the current job with resumable one-shot workers. At completion, retire
job-owned registrations and controllers. Keep CI, required review, immutable
release, and receipt-bound deployment workflows available.

Qualified manual controllers retry only their exact digest-pinned read probes.
The canonical transport recognizes complete SSH connection-break diagnostics,
including exit 255 with the paired "Can't assign requested address" and
"client_loop: send disconnect: Broken pipe" messages. Each burst has at most three
attempts and preserves both partial streams privately. The wrapper visibly waits
after exhaustion and resumes observation with the same controller and custody.
Mixed authorization or guard diagnostics and malformed JSON still fail. Service
and worker mutations retain one dispatch even when a connection breaks.

### Repeated source validation provenance

Oversized source-validation requests may use source-provenance-projection/1 to
supply each repeated replacement-evidence array in full once. Digest-guarded
references retain every finding-specific placement; sharing evidence does not
share a finding disposition. Replay reconstructs the entire original logical
request and separately verifies the actual native request and response.

This representation composes with existing source-field, metadata and native
media proofs. Bounded requests and historical projection versions keep their
original behavior. It changes no proposal, correction allowance, credential
enforcement or source publication decision. Requests that still exceed native
capacity remain private, preserved exceptions.

### Immutable inference checkpoint storage

After validating a returned result, Ubuntu shares storage between the submitted
request and its returned journal checkpoint when their original bytes, private
permissions, ownership, filesystem and extended metadata match. Both paths,
the uploaded archive, raw attempts and receipt remain available. Different JSON
serialization retains separate files even when the parsed request is equivalent.

Sharing runs inside the existing result-intake lock. Atomic replacement and
directory synchronization preserve interruption recovery; temporary links stay
outside the sealed payload so replay sees its original file coverage. Updates
replace individual paths atomically, and result reads still verify every byte.
This adds no recurring cleanup job and does not change source admission.

## Interrupted native-cache seeds

Cross-queue seeding preserves every historical media cache under its immutable
record digest, while promoting only the cache generation used by that original
record. A conflict in a required generation still blocks reuse.

`repair-review-seed` is an explicit offline operation for a preserved failed seed
whose original has no completed or pending phases. Supply the source worker, capture,
review and inference roots, the original record path, and exact current/original
record SHA-256 pins. Both existing orchestrator locks must be idle and inference
must be drained. The repair verifies immutable seed custody and matching histories,
retains the strongest original privacy feedback, and preserves every record/cache
before its atomic checkpoint. Missing or ambiguous evidence stays blocked.
Timestamp-only historical wrappers require an independently proven blocked
record with every other field identical; the proof retains both exact record
digests. Original attempt and feedback fields remain preserved, and exhaustion
cannot be reduced by repair.
The result remains queued for normal admission and independent replay; repair
grants no approval or editing allowance and installs no recurring trigger.

## Large curation media inputs

Curation editor, independent section validation and actual-planner requests preserve complete
article, policy and media inputs. Requests that exceed native image capacity use deterministic
image-boundary reviews. Each original, privacy-transformed and retirement-transformed frame stays
in one compared family, including repeated document placements and every actual final asset.
Each bounded part receives complete text and pixels for isolated analysis and independent
validation; scoped phase checks must pass before the actual final document response.
The final review checks complete cross-part facts, privacy, retirement and technical coherence.
Partial native evidence, missing frames or changed source relationships grant no admission.

Original requests, responses, failed parts and editor ledgers remain private and replayable.
An unfinished native part resumes its exact checkpoints; pre-inference capacity failures spend
no editor correction. Initial editor proposals and at most two corrected proposals retain
their original budget. Every new inference remains Sol High through the existing native route
with four global jobs and no tools. Publication still requires independent source and planner
acceptance; image descriptions and hashes alone establish neither privacy nor preservation.

### Complete bounded source text

Oversized native source text uses a lossless ordered shape, text and page registry.
Every character, JSON type and original occurrence reconstructs independently. Inputs
that still exceed the native limit receive complete bounded text and structure scopes,
separate observation and validation requests, and independent document-wide coherence
checks before the original phase decision. The final decision keeps the original
schema, source binding, native media and policy requirements.

Scope reports remain untrusted evidence. Missing or changed scopes, incomplete
observations, refused responses and unresolved relationships reject admission.
Replay rebuilds every actual request and verifies its original response; it never
rebinds failed evidence. Retrying a transport preserves the failed final response
and reuses only verified completed scopes. This protocol grants no editorial
allowance and does not enable a recurring trigger.


### Exact source text limitations

Complete native source proofs retain exact text locations for source-authored
metadata clipping and body inconsistencies. A location binds an allowed original
JSON pointer, the SHA-256 of its complete UTF-8 string, character offsets and the
exact supplied substring. Metadata clipping must end at the original string
boundary. The reader preserves unknown continuations and rejects candidate
fields, unsupported categories, altered strings and unlocated uncertainty.

Versions `source-native-boundaries/9` and `source-native-boundaries/10` retain
each original observation and failed validator beside its independently checked
continuation. Version 10 covers additional partitions with separate observations
and validators. Replay reconstructs every actual request, checks all native
pixels and phase requirements, and verifies the complete final source decision.
Text locations grant no editor correction, candidate transformation, stage
exception or publication approval. Source admission, corpus validation and exact
receipt deployment remain separate requirements.
