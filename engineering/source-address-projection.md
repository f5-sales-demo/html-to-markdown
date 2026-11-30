# Exact source address projection

After the existing source-input projection, requests that still exceed the 1 MiB
limit may use source-address-projection/1. Complete field values remain supplied.
The native guard table groups field/start/end entries and supplies their unchanged
SHA-256 literals once; it preserves original field and guard order. Models copy
the supplied hash through its index rather than calculate a digest.

Repeated structural text and a duplicate body reference exact Unicode character
slices of the supplied field, with source digests. Every structural address,
source address, text value, guard, schema and media frame remains unchanged after
reconstruction. Source data and reference contents remain untrusted.

The native evidence records the actual request and response. Nested projection
proofs independently reconstruct the original logical request; historical source
projection behavior remains unchanged. Unknown versions, changed fields/hashes,
indices/order/slices and missing proof coverage fail closed. The existing input
limit, editor allowances, credential checks and independent source validation
remain unchanged.

Keep original oversized requests and failure receipts private. Retain one current
qualification receipt until compatible adoption, corpus acceptance and required
audit retention. Remove successful task-owned test/build expansions immediately.
