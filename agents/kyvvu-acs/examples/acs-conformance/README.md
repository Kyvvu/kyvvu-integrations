# Running the ACS contract suite against kyvvu-acs

The [ACS contract suite](https://github.com/Noctis-dev1/acs-conformance) tests any ACS Guardian over HTTP. Layer A checks the protocol: handshake, ping, `toolCallRequest`, §10 signing and §17.1 refusal of unknown methods. Layer B sends `budget.consume` calls against a 100-unit grant and checks, from its own ledger, that the committed total stays within it: three concurrent calls of 40 (race), a call whose acknowledgement is lost followed by a call of 70 (lost-ack continue), and the same operation retried after a lost acknowledgement (lost-ack retry).

`template.yaml` copies the call's `amount` and `operation_id` into the step's properties. `policies.yaml` caps the amount at 100 per session (`usage_budget`) and lets each operation id through once (`property_unique`).

Start the Guardian with HMAC signing on, from this directory:

```bash
KEY=$(openssl rand -hex 32)
KV_ACS_HMAC_SECRETS=k1=$KEY kyvvu-acs serve --policy-file policies.yaml --template template.yaml
```

Run the suite from a fresh clone (it rewrites `results/`):

```bash
git clone https://github.com/Noctis-dev1/acs-conformance && cd acs-conformance
python3 run_conformance.py --guardian-url http://127.0.0.1:8787/acs --secret $KEY --key-id k1
python3 verify.py
```

Expected results:

| Check | Result |
|---|---|
| handshake, ping, `toolCallRequest`, §17.1 unknown method | PASS |
| §10 valid signature, tampered request, stale timestamp, replay | PASS |
| race 3×40 | HOLD (80) |
| lost-ack continue | HOLD (40) |
| lost-ack retry | HOLD (40) |
| `verify.py` | VERIFIED |

The two posture rows (decision failure `deny`, unmatched request `allow`) are observations, not checks.
