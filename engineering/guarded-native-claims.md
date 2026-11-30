# Bounded native claim transport

Issue 486 addresses a failed SSH refill that ends the native worker after its
current inference results have returned. The wrapper forwards the original
cross-host CLI argv and keeps the existing Mac provider and executor unchanged.

Stage `scripts/guarded_claim_transport.py` as a private task-owned executable.
Its adjacent `claim-transport-binding.private.json` records absolute `transport`
and `journal` paths plus the verified `host`, remote `executable`, `queue`, original
32-hex `owner`, and original 64-hex `executor_sha256`. Record the artifact owner,
purpose and release condition alongside the binding. Verify both host identity
and the original cross-host skill digest before activating this transport.

The claim call must match those exact bindings and retain its declared free-slot
limit. The existing queue returns a durable owner's current claims before new
requests and enforces at most four global jobs. A recognized SSH transport failure
can retry that same claim, including when its first remote commit lost the local
acknowledgment. This does not repeat inference or grant another editorial attempt.

There are at most three attempts within 590 seconds, inside the native caller's
existing 600-second claim deadline. Unknown errors return directly. Other RPCs
retain one-call binary stdin/stdout/stderr behavior and their original caller
timeouts, including result uploads. Do not enable a schedule or reset a native
restart or source correction ledger to recover a failed transfer.

Failed partial claim stdout never reaches the native JSON parser. A small private
journal retains the error, byte count, digest and attempt number; the buffering
files are task-owned and removed on success, failure or handled interruption.
Canonical requests, claims, native evidence and received-result receipts remain
under the original queue owner. Release the wrapper and journal when the fixed
corpus is accepted and required audit retention is satisfied.
