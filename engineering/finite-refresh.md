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
