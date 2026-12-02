# Emergency licensing

New builds use the independent Privex endpoint at `https://fallback.echteralsfake.me/api/pornfetch-emergency/v1/permit` and pin its dedicated Ed25519 public key. Older builds retain their original Acer endpoint and signer. The service validates a signed production lifetime key without a customer database. During a primary outage it can issue a seven-day permit, including on a new installation. Offline validation cannot enforce revocations or installation limits.

Privex probes the real Keygen validation route every 15 seconds with a fixed nonexistent key. Three consecutive transport failures or qualifying HTTP failures enable issuance. Two successive healthy responses disable it. An unexpected application response stops issuance; the short renewable lease also expires if the watcher stops. Disabling issuance stops new permits. An existing permit remains subject to expiry and the client’s normal primary validation.

## Client and protocol

The app tries the primary first. Only connection failures, timeouts, HTTP
408/425/429 and 5xx responses qualify for emergency requests. Invalid responses,
certificate failures and explicit rejections do not. A valid emergency permit
may clear a historical rejection during a later primary outage. A successful
primary validation removes the emergency permit and restores normal enforcement.

Each request contains exactly `license_key`, `installation_id` (existing UUIDv4),
and `nonce` (32 random bytes encoded as 64 lowercase hex characters).
The response contains `permit`, a compact JWS with a fixed EdDSA algorithm and
`privex-emergency-2026-01` key ID. Its signature binds version, issuer, audience,
license ID, SHA-256 of the complete license key, installation ID, nonce, issue
time and expiry. The original license is independently verified on both sides.
Only the public emergency key ships in `src/licensing/production.json`.

The client checks the nonce before caching a response and verifies all signed
bindings on reuse. Emergency renewal is attempted after a day; primary retries
retain their existing backoff. Failed renewal does not extend a permit. Existing
clock rollback checks and initial/normal offline grace remain in force.

Fallback requests are direct-only. With Tor selected, the app explains that the
user must turn Tor routing Off in Privacy settings and refresh to try the fallback.
It never changes that preference or silently connects directly. Already cached
permits can still be used without a fallback request.

An updated app build is required. Older distributed clients do not know this
endpoint or its verification key.

## Deployment and key custody

For fallback requests, the client sends the signed license key, installation UUID and one-time nonce to Privex in Sweden over HTTPS. The VPS processes these values in memory to issue the permit, with no customer database or HTTP access log.

The VPS terminates TLS only for its dedicated fallback hostname and forwards the exact permit POST to a loopback-only process. Source configuration for the VPS watcher, routing, service units and recovery is in the private infrastructure repository. Pin the VPS public key in `src/licensing/production.json` and rebuild Qt resources for releases. The signing private key stays in the VPS systemd credential store. Key replacement requires planned client distribution.

The original installer and manual control utility in this directory describe the older Acer deployment. Existing Acer clients require its original deployed service code, hostname and key. Do not deploy the Privex client configuration over the legacy signer.

## Verify changes

```sh
uv sync --python 3.15.2 --extra gui --extra emergency-server --group dev
uv run --no-sync python -m unittest src.tests.unit.test_emergency_licensing
```

These tests use synthetic keys and cover binding verification, the manual switch,
invalid licenses, new-installation fallback, expiry, primary recovery/rejection,
and the Tor notice. They never enable production issuance or contact live Keygen.
