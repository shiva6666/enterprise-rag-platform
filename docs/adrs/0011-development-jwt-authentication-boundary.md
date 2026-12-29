# ADR-0011: Development JWT Authentication Boundary

- **Status**: Accepted
- **Date**: 2026-12-30
- **Owners**: Platform Team (Staff Lead)
- **Diagram Reference**: Diagram 2/3, Sections A & B; Diagram 3/3, Sections A & B

## Context
The Phase 1 UI needs switchable test users and groups to exercise authorization end to end. Accepting identity fields from request bodies or headers would bypass authentication and teach an unsafe application contract. Full enterprise identity-provider integration is outside the Phase 1 scope.

## Options Considered
1. **Short-lived signed HS256 development JWTs with production-shaped claims (chosen for Phase 1)**: Tests the same bearer-token-to-`TenantContext` boundary without a live identity provider.
2. **Trust `tenant_id`, groups, or user ID from request fields/headers**: Easy for local demos, but callers can impersonate users or cross tenant boundaries.
3. **Require OIDC/JWKS integration in Phase 1**: Closest to production identity, but adds provider setup and delays proving the platform's authorization path.

## Decision
Authenticate API requests from a verified bearer JWT and construct immutable `TenantContext` only from verified claims (`sub`, `tenant_id`, groups, roles, and maximum classification). The Phase 1 developer-token endpoint mints HS256 tokens for local personas and is controlled by `ALLOW_DEV_TOKEN_ENDPOINT` (currently enabled by the local settings default). Production deployments must explicitly disable the endpoint. Missing, malformed, invalid, or expired tokens fail closed; identity fields in ordinary request bodies or headers are never authoritative.

The HS256 dev signer is a local-development mechanism, not a production identity provider. Phase 4 replaces verification with OIDC/JWKS validation while preserving the claim-to-context boundary.

## Consequences & Risks
- **Positive outcomes**: End-to-end tests exercise authentication and authorization using production-shaped claims; request callers cannot set identity by supplying arbitrary headers or body fields.
- **Accepted trade-offs / failure modes**: A shared HMAC secret and dev token issuer are unsuitable for production; a deployment that leaves the dev endpoint enabled exposes an identity-minting capability.
- **Mitigations**: Explicitly set `ALLOW_DEV_TOKEN_ENDPOINT=false` in production, use a dedicated non-production secret, and do not expose the dev issuer in production deployments.
- **Security and tenancy invariants**: Tenant and principal identity come only from verified claims; all downstream tenant access receives a `TenantContext`; invalid authentication returns `401`.
- **Quality and cost impact**: Enables local multi-persona testing without IdP setup, with no production identity assurance beyond signature and expiry checks.
- **Rollback / migration plan**: Replace the token verifier with the selected IdP's JWKS-backed verifier and map validated claims into the existing `TenantContext`; remove the dev issuer from production configurations.

## Revisit Trigger
- Before any production deployment or onboarding real users; Phase 4 identity integration must replace the development verifier with the selected OIDC/JWKS provider.
