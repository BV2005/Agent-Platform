# ADR 0002 - Stateless JWT access tokens with a revocation list

**Status:** accepted

**Context.** AUTH-05 requires JWT access tokens; AUTH-07 requires logout "with an appropriate
invalidation strategy". Pure JWTs cannot be revoked.

**Decision.**
* Short-lived (default 30 min) HS256 tokens with `sub`, `jti`, `iat`, `exp`, `tv`; `exp/iat/sub/jti` are required on decode and the algorithm is pinned.
* **Logout** inserts the token's `jti` into `revoked_tokens` (kept only until the token's natural expiry; purged on later logouts).
* **Password change** increments `users.token_version`, instantly invalidating *every* token issued earlier.
* A deleted user's tokens fail because the user row no longer exists.
* Passwords use Argon2id (via `argon2-cffi`), run in a thread pool. Unknown e-mails still verify a dummy hash so login timing does not reveal valid accounts.

**Consequences.** One indexed lookup per request for revocation plus the user load that is needed anyway.
No refresh tokens in Phase 1 (clients log in again after expiry). Rate limiting / lockout is a recommended
follow-up and is not part of this phase.
