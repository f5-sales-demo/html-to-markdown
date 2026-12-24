# One frozen corpus refresh

The controller finishes a manually initiated fixed inventory under issue 155.
It does not discover new URLs, assemble publication after each batch, or start
recurring collection. Source worklist completion and publication acceptance are
separate states. The orchestration script stays outside the installed processor
package so the existing independently verified source/model executor keeps its
complete controller digest. The script itself is independently digest-pinned.

Run `python scripts/finite_source_review.py` on Ubuntu with absolute
`--worker-root`, `--queue-root`, `--inference-queue`, and `--output` paths.
Supply exactly four `--cohort capture-.../source-id` values identifying existing
worker-exported captures. `--freeze-only` pins these inventories without changing
source review state. The source review context, current curation/API/model policy digests, controller bytes, complete
candidate identities, and collector binding digests remain fixed on restart.
No copies of source captures or model journals are needed. Optional
`--priority-input` and `--priority-sha256` reuse the existing bounded priority
format, pin scheduling to the fixed inputs, and let protected regression articles
advance first without changing admission or granting another attempt.

The controller acquires both its own lock and the original worker lock before
preparation and requires the existing confirmed Mac/Ubuntu policy cohort
and current protected-main policy/code verification. A busy owner exits with status 75. `--wait-for-owner` waits up to
`--owner-wait-seconds` (1800 seconds by default) without signaling the owner.
The existing 40 GiB `/data` capacity command gates a new run. Keep Ubuntu timers
and the Mac inference agent in manual mode. Explicitly run the existing Mac
inference worker; the controller never changes its provider or native executor.

Each source uses the original `prepare_reviews`, `seed_review_batch`, and
bounded `run_reviews` interfaces. Eight selected identities enter a durable
pending-batch checkpoint before inference. Completed exact decisions survive
interrupted returns. The original model retries, privacy correction ledgers,
media evidence and cross-queue custody remain authoritative. A fixed visit
ledger prevents another unchanged review after the batch returns. Exhausted or
ambiguous candidates remain exceptions. A failed independent source seal also
remains an exception; it cannot grant inclusion or block other source worklists.

At the end of a source worklist, seal and independently return passing evidence
using the existing source receipt and local immutable-file transport. Remove
successful task-owned staging after the verified canonical return. Failure
staging remains private failure evidence. Retain the frozen manifest, one current
state file, per-source dispositions, original review journals and receipts until
exact-receipt publication acceptance and required audit retention are satisfied.
Do not delete shared originals, source changes, Git metadata or live work.

All candidate dispositions are explicit. `included` and
`independently_justified_exclusion` require an independently verified source
seal. Capture/access failures and unresolved review exceptions stay distinct.
`publication_complete` remains false: complete source review does not establish
policy packaging, technical preservation, deterministic build, immutable release,
deployment, or live route/search/media acceptance. Run those gates once against
this fixed corpus and report dated eligible baseline fallbacks separately.

## Screen stale instructions before publication

With the frozen manifest and completed per-source disposition reports in the
refresh output directory, run the private offline age and discrepancy screen.

```bash
umask 077
uv run python scripts/screen_retirement_risk.py \
  --refresh-root /path/to/fixed-refresh \
  --frozen-sha256 "$FROZEN_SHA256" \
  --findings-index /path/to/verified-discrepancies.private.json \
  --findings-sha256 "$FINDINGS_SHA256" \
  --as-of 2026-12-24 > retirement-screen.private.json
```

Use a fixed evaluation date. The publisher's original publication date receives
one point if it is strictly before the four-calendar-year cutoff. A verified
substantive instructional discrepancy receives one point only for the exact
article identity and source binding. A score of two identifies a retirement
candidate. Older articles without a verified discrepancy, independently
documented findings for a superseded binding, and missing, invalid or future
dates go to review. Capture dates and file timestamps cannot supply a missing
publication date.

Prepare the private findings index from independently completed evidence. Its
JSON object contains `schema_version: 1`, `disposition_sha256` (a map from the
four source IDs to the exact disposition report SHA-256 values), and
`findings` (a list of objects with `identity`, `binding_sha256`, and
`receipt_sha256`). Include a finding only when its receipt covers an
instructional contradiction, such as conflicting configuration steps between
the text and screenshot. The command checks index integrity and article and
binding equality. The independent review upstream establishes the finding.
Use an empty list to screen on dates while findings are still being verified.

Review candidates through the existing governed exclusion path. Preserve raw
source evidence and prove the final candidate cannot restore the retired route
from an older baseline. Replace its protected retrieval question or source
only with separately verified current authority. The screen starts no crawl or
inference and does not change admission or publication state.

### Prioritize publisher replacements and retired dependencies

Use `schema_version: 2` in the findings index to enable two optional lists.
Keep the same `findings` and `disposition_sha256` fields. Version-one inputs
still produce the original report.

- `publisher_replacements` rows include `identity`, `binding_sha256`,
  `receipt_sha256`, `replacement_identity`, and
  `replacement_binding_sha256`. The independent receipt must establish a
  publisher-designated successor and verify that it covers the usable
  instructions. The screen also requires the distinct successor to be
  independently included at the exact reviewed binding in the frozen
  dispositions. Missing, held, or changed successors need review.
- `retired_dependencies` rows include `identity`, `binding_sha256`,
  `receipt_sha256`, and a `dependency_id`. Include a row when independent
  review confirms the obsolete feature, API, or tool is a required part of
  the procedure. A historical mention or a separable optional step is
  insufficient.

Each list holds at most one evidence row per article. The report records
priority signals and their status separately from the original two-point score.
They can flag newer articles for review. Stale source bindings earn no priority
and are surfaced for evidence renewal. Verify the final replacement and its
redirect or canonical alias through the normal governed retirement path.
