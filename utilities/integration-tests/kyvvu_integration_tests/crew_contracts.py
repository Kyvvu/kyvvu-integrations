"""Reviewed fixture/host sequence incompatibilities, never inferred from verdicts.

Each entry pins the entire upstream fixture. Changed fixtures fail for review;
new fixtures run normally. Native acceptance tests still execute every excluded
fixture and assert the precise host prefix, enforcement and export evidence.
See host_contracts.md for the rationale and investigation record.
"""
from hashlib import sha256
from pathlib import Path


# case -> (reviewed file SHA-256, host-surface reason)
SEQUENCE_EXCLUSIONS: dict[str, tuple[str, str]] = {
    'any_of/decisions.yaml': (
        'b88ef6cfab832d8f6c316fed4b9ef59fb5dd9dd88f69cd7ddcabbce9cc70ba05',
        'Crew kickoff requires task.start before the model; this policy permits only model or gate actions.',
    ),
    'current_is/decisions.yaml': (
        'f3687a089d3362496c8e51433d04d9f2bdc24940fd574abfd28342b8505a6a3d',
        'Crew kickoff requires task.start before the model; this policy permits only model actions.',
    ),
    'current_is/source-unavailable-closed.yaml': (
        'c2c0efb202d393903a6c68bcb963284578b3e9c82e36b6d2c426a419a93e48ff',
        'Crew kickoff receives user_input before the model; unavailable closed policy blocks that message first.',
    ),
    'execution_max_steps/scenario-03-bulk-email.yaml': (
        '19cd059685d4cba13ec188ecc6f05cf896b7656b8a1123eb4f4111f7a8d4d543',
        'Crew kickoff receives user_input; the kind-only message budget counts it and blocks send three, not four.',
    ),
    'field_in_list/decisions.yaml': (
        '5aabc1f2602d9d7388715001afc76ad53b195f0a00a53251c244db9bceda7554',
        'Crew kickoff requires task.start named crew; this policy permits only the step name lookup.',
    ),
    'field_matches_regex/decisions.yaml': (
        'efbf6e3634f254b2f962430c9ba7128741bbc08c7869e48e4fc12441bcac2aba',
        'Crew kickoff requires task.start named crew; this policy requires every step name to match ^lookup$.',
    ),
    'not/decisions.yaml': (
        '95d0f441b2f23e906bb696651336ec5c59f7027b3208c3efa2a899b2d613fa5b',
        'CrewAI must call its model to select the first tool; this policy forbids models before that tool can run.',
    ),
    'step_name_in_allowlist/decisions.yaml': (
        '4b6c976f019431be36b1d6806d30c52510faac421ce23ed3bdcfa2ca56fb2d48',
        'Crew kickoff requires task.start named crew; the case allowlist contains only lookup.',
    ),
}


def sequence_exclusion(path: Path) -> str | None:
    reviewed = SEQUENCE_EXCLUSIONS.get(f'{path.parent.name}/{path.name}')
    if reviewed is None:
        return None
    digest, reason = reviewed
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f'CrewAI host sequence exclusion requires review: {path.parent.name}/{path.name}')
    return reason
