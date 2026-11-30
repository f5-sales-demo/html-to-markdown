# Qualified source checkpoint handoff

A frozen review pins its complete source inventories, policies, controller script and
review context. Installing new software does not change the running owner. The
qualified v1.14.59 to v1.14.60 and v1.14.60 to v1.14.61 handoffs permit only
the explicitly qualified review-context change; all other frozen fields and the complete scheduling ledger remain intact.

The coordinator waits for a fully saved batch, then takes the existing inference
orchestrator lock. It never signals a source or native worker. The predecessor's
next model client refuses the occupied lock before creating model futures. Any
locally prepared next batch remains pending, with its original evidence and
allowances. The coordinator waits for the old process to exit and requires exclusive
controller and worker ownership before committing the transition.

The original frozen manifest is losslessly reconstructable from the new canonical
manifest, the recorded prior context and its digest. A durable intent supports
recovery before or after the atomic manifest replacement. Recovery cannot start
another owner while the controller or worker locks are held.

Run the coordinator with the installed, independently verified successor Python:

    /path/to/v1.14.60/venv/bin/python -B scripts/checkpoint_source_handoff.py \
      --output /private/frozen-review \
      --old-pid 1234 \
      --old-unit original-manual-source.service \
      --release-receipt /private/v60/release-receipt.private.json \
      --previous-release-receipt /private/v59/release-receipt.private.json \
      --installation-cohort /private/both-host-installation.private.json \
      --qualify-only

Remove the qualification-only flag only after the source delivery and live pin
qualification checks pass. Run the coordinator as one manual transient service
with automatic restart disabled. It replaces its own process with the original
finite-controller arguments and the installed successor Python. It preserves
the original source paths and visits; there is no source rediscovery or additional
review allowance.

The installation cohort requires the exact release version, source commit,
controller digest, native executor digest and both-host installation verification.
Captured bytes, model responses, privacy corrections and original histories remain
unchanged. The native executor and model-permission contract must be identical.
The eight-article batch limit, four-job concurrency limit, disabled schedules and
40 GiB capacity guard remain in force.

A transfer receipt proves ownership and metadata continuity. It does not establish
content admission, actual history-caller behavior, publication or deployment.
Verify the successor's actual executable, completed native and caller receipts,
history reuse, pending exceptions and independent source returns afterward.

The qualification scratch directory is removed on success or failure. Retain the
single canonical manifest, transition intent and receipts, and original failures
until operational and corpus acceptance plus required audit retention. Remove the
delivered worktree and other disposable qualification outputs after delivery.

The explicit qualified release pairs are v1.14.59 to v1.14.60 and v1.14.60 to
v1.14.61. Each pair requires its matching installed successor, unique previous
controller entry, immutable wheel and source receipts, and both-host installation
cohort. Skipped releases and unlisted successors cannot take ownership.

Before a qualified, intent or committed receipt is replaced, its exact original
bytes remain privately under executor-transition-history, named by SHA-256.
Identical retries reuse that one historical copy. Changed or linked historical
custody, or failed history storage, stops before replacing the current receipt.
These receipts remain until corpus acceptance and required audit retention are
satisfied; source worklists, model attempts and original allowances are preserved.
