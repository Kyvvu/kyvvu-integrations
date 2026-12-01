"""Hook cache bookkeeping must retain the platform's trace privacy choice."""
from kyvvu_claude import policy_cache
from kyvvu_engine.io.disk_cache import PolicyCacheEnvelope, read_policy_cache, write_policy_cache


def test_hook_fetch_bookkeeping_keeps_payload_default(tmp_path):
    path = policy_cache.cache_path(tmp_path)
    write_policy_cache(str(path), PolicyCacheEnvelope(
        policies=[], agent_id='agent_privacy_test', agent_key='privacy-test',
        log_payloads='metadata_only',
    ))
    assert policy_cache.record_fetch_outcome(policy_cache.FetchOutcome.success, tmp_path, agent_id='agent_privacy_test')
    cached = read_policy_cache(str(path))
    assert cached is not None
    assert cached.log_payloads == 'metadata_only'
