# ADR 0001: Opaque session tokens sent as bearer tokens

- Status: Accepted
- Date: 2026-11-08
- Decisions: 10 (authentication) and 18 (cross-origin design) in [implementation-plan.md](../implementation-plan.md)

## Context

The frontend will be hosted on Vercel and the API on our own infrastructure (decision 5). Unless a domain is bought (decision 24, optional), they live on different sites, for example `northwind.vercel.app` and an API host on another domain. Browsers increasingly block cookies sent between different sites, so a cookie session would only work reliably with a shared custom domain.

Two kinds of user log in: demo customers, who get an anonymous sandbox account with no credentials, and operators, who log in with an email and password. Sessions must expire, and must be revocable at logout or after a suspected leak.

Answers will stream over Server-Sent Events (SSE) from milestone 6.

## Options considered

1. **Signed JWTs (JSON Web Tokens).** The server signs a token holding the user and expiry; any instance verifies it without a database lookup. A JWT cannot be revoked before it expires without adding a server-side denylist, which brings back the database lookup.
2. **Opaque session tokens.** A random token that means nothing by itself; the server looks up its session row on every request. Revocation and expiry are one row update. Costs one indexed query per request.
3. **Cookie sessions.** The browser stores and sends the token automatically, and JavaScript can be denied access (`HttpOnly`). This needs same-site hosting to work reliably, and CSRF protection.
4. **Bearer tokens in the `Authorization` header.** The client sends the token explicitly. Works the same with or without a shared domain. The token is reachable by the frontend's JavaScript.

## Decision

Opaque session tokens (option 2), sent as bearer tokens (option 4).

- The API generates the token with `secrets.token_urlsafe(32)` (256 random bits) and returns it once, when the session is created. Only its SHA-256 hash is stored, with the user and the expiry, so a leaked database contains no usable tokens. A fast hash is sufficient because the token is random, not chosen by a person; operator passwords, which are chosen by people, use Argon2id.
- Demo sessions last 2 hours and operator sessions 8 hours by default (`DEMO_SESSION_TTL_SECONDS`, `OPERATOR_SESSION_TTL_SECONDS`). Expiry is checked on every request against the database clock. Logout sets `revoked_at`, and the token stops working immediately.
- CORS allows only the origins listed in `CORS_ALLOWED_ORIGINS`, never a wildcard, and does not enable credentials mode, because no cookies are used.

## Consequences

- One indexed database lookup per authenticated request. That is not a concern at this scale. If measurements show the need, lookups can be cached in Redis later, at the cost of revocation taking effect only after the cache entry expires.
- A token readable by JavaScript is exposed if the frontend ever has a cross-site scripting (XSS) vulnerability. To limit the damage: tokens are short-lived, revocable, and the frontend keeps them in memory or session storage, never local storage.
- The browser's built-in `EventSource` API cannot send an `Authorization` header. In milestone 6 the frontend will consume the SSE stream through `fetch` with a streaming response body instead. That also allows sending `Last-Event-ID` for resume.
- If a custom domain is bought later, a switch to `HttpOnly` cookies remains possible. The server-side session table stays the same; only how the token travels changes.
