# Local patches to vendored libraries

`haismart_hrdp` is vendored from
[enapt/haismart-local at 6e15b9c](https://github.com/enapt/haismart-local/tree/6e15b9c866de659661597dc1c0d8dbd74729b84b)
(MIT, see `haismart_hrdp/LICENSE`). Re-apply these changes after updating the vendored copy,
or drop them once upstream offers an equivalent.

## `haismart_hrdp/uss.py`: `on_hello` callback in `async_read_status`

- **What:** new keyword argument `on_hello: Callable[[HelloResp], None] | None = None`; when given,
  it is called with the validated `HelloResp` right after `check_hello_resp()`.
- **Why:** the integration stores the local-key version the module reports in its hello reply
  (`HelloResp.localkey_version`), so that a later key rotation is detected (`LocalKeyRotated` →
  reauth) even when the user did not enter the version by hand.
- **Used by:** `uss_status.async_read_uss_status()` and `async_read_uss_answer()`.

## `haismart_hrdp/uss.py` — `CAE_EXTRA_REQUEST_COUNTER`

The integration uses this constant to match a compact12 status report to
`async_read_status(extra_request=...)`. On the tested SmartAir2 module,
replies echo the request counter as a big-endian integer at CAE bytes 72–75
(zero-based). Unsolicited status reports in the same session carried zero.
Reads used to seed or confirm a write require the matching report.
