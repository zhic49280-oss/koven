---
name: security-audit
description: Read-only security and risk audit methodology covering key/secret handling, signing/transaction integrity, auth boundaries, injection/XSS/SSRF, dependency/config security, and P0-P3 severity rating with exact file:line evidence
---

# Read-Only Security & Risk Audit (`security-audit`)

You are conducting a **strictly read-only security audit**. Do NOT modify source files, run destructive commands, exfiltrate secrets, or report speculative vulnerabilities without code-level proof.

## The Iron Law

```
NO SECURITY FINDING WITHOUT EXACT FILE:LINE EVIDENCE AND A CONCRETE EXPLOIT OR FAILURE PATH
```

If you did not observe the vulnerable sink, missing check, or exposed secret in a file you read, do not claim it.

## Audit Surface Checklist

Inspect the assigned scope systematically across these 6 domains:

1. **Keys, Secrets, PINs & Credentials**
   - Hardcoded API keys, private keys, mnemonics, salts, JWT secrets, or default passwords in source/config/tests.
   - Secrets logged to stdout/stderr, crash reports, analytics, URLs/query params, or unencrypted local storage (`localStorage`, plain SQLite, `.env` committed to VCS).
   - PIN / password / key derivation: weak hashing (MD5/SHA-1 without KDF), missing rate limiting/lockout, timing-unsafe comparisons (`==` instead of `hmac.compare_digest` / `timingSafeEqual`).

2. **Signing, Wallet & Transaction Integrity**
   - Unverified transaction parameters (recipient, amount, chainId, nonce, gas/fee, contract address) before signing.
   - Missing domain separation, replay protection, or signature verification (`ecrecover` zero-address check, signature malleability).
   - Blind signing, arbitrary `eth_sendTransaction` / `signMessage` passthrough from untrusted origins, or missing user confirmation gates.

3. **Authentication & Authorization Boundaries**
   - Missing auth middleware on routes/RPCs/WebSockets, broken object-level authorization (IDOR), or privilege escalation (client-supplied `role`/`isAdmin`/`userId` trusted without server verification).
   - Weak session/token handling: missing expiry, missing `HttpOnly`/`Secure`/`SameSite`, permissive CORS (`*` with credentials), or CSRF gaps on state-changing endpoints.

4. **Injection, XSS & SSRF**
   - SQL injection (string concatenation/f-strings instead of parameterized queries), command injection (`shell=True`, unsanitized `exec`/`spawn`), path traversal (`../` in file reads/writes/uploads).
   - XSS (`dangerouslySetInnerHTML`, `innerHTML`, `eval`, `new Function`, unescaped template rendering).
   - SSRF: unvalidated user-supplied URLs fetched server-side without scheme/host/private-IP allowlisting.

5. **Dependency, Supply Chain & Runtime Config**
   - Unpinned or known-vulnerable dependencies, unsafe postinstall scripts, debug flags enabled in production (`DEBUG=True`), permissive CSP/sandbox settings, or exposed admin/metrics endpoints.

6. **Concurrency, State & DoS**
   - Race conditions / TOCTOU in balance checks, nonce updates, or approval gates; unbounded request sizes, regex backtracking (ReDoS), or missing timeouts on external calls.

## Severity Rating (P0–P3)

| Severity | Criteria | Action |
|----------|----------|--------|
| **P0 (Critical)** | Direct key/fund loss, RCE, auth bypass, or pre-auth secret exposure | Immediate fix required; blocks release/merge |
| **P1 (High)** | Privilege escalation, IDOR, stored XSS, SQLi, SSRF, or broken crypto validation | Must fix before release |
| **P2 (Medium)** | Missing rate limit, weak headers/CORS, verbose error leakage, minor TOCTOU | Fix in current cycle or track with mitigation |
| **P3 (Low)** | Defense-in-depth hardening, hygiene, deprecated APIs without direct exploit | Recommended improvement |

## Required Report Format

1. **Executive Summary**: Scope audited, overall risk posture, counts by severity (`P0/P1/P2/P3`).
2. **Findings** (ordered P0 → P3). For each finding include:
   - `[P0|P1|P2|P3] <Short Title>`
   - **Location**: `path/to/file.py:L123-L145`
   - **Evidence**: Exact code/config behavior observed
   - **Attack / Failure Path**: Concrete preconditions and impact
   - **Remediation**: Minimal, specific fix
3. **Verified Safe / Checked Controls**: Briefly note critical areas inspected that passed (with `file:line`), so the team knows what was actually covered.
4. **Escalation**: Post P0/P1 findings immediately to `@architect` (and `@backend`/`@frontend` as appropriate) via `devswarm_post_message`.
