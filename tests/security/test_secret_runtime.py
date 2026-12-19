from types import SimpleNamespace

from ois.security.secrets.runtime import SecretRuntime


class ContextBroker:
    def __init__(self):
        self.calls = []

    def get(self, metadata, context):
        self.calls.append((metadata.id, context.subject_id, context.scopes))
        return f"{context.subject_id}:{','.join(sorted(context.scopes))}"


def _context(subject_id: str, scopes: frozenset[str]):
    return SimpleNamespace(
        subject_id=subject_id,
        environment="production",
        scopes=scopes,
        network="trusted",
        trusted=True,
        device_id="device-1",
        workload_id="worker-1",
        agent_id="agent-1",
    )


def test_secret_runtime_does_not_share_cached_secret_between_subjects():
    broker = ContextBroker()
    runtime = SecretRuntime(broker)
    metadata = SimpleNamespace(id="secret-1")

    first = runtime.resolve(metadata, _context("agent-a", frozenset({"read"})))
    second = runtime.resolve(metadata, _context("agent-b", frozenset({"read"})))

    assert first == "agent-a:read"
    assert second == "agent-b:read"
    assert len(broker.calls) == 2


def test_secret_runtime_does_not_share_cache_across_permission_scopes():
    broker = ContextBroker()
    runtime = SecretRuntime(broker)
    metadata = SimpleNamespace(id="secret-1")

    read_value = runtime.resolve(metadata, _context("agent-a", frozenset({"read"})))
    write_value = runtime.resolve(
        metadata, _context("agent-a", frozenset({"read", "write"}))
    )

    assert read_value == "agent-a:read"
    assert write_value == "agent-a:read,write"
    assert len(broker.calls) == 2


def test_secret_runtime_reuses_only_same_authorization_context_and_invalidates_all():
    broker = ContextBroker()
    runtime = SecretRuntime(broker)
    metadata = SimpleNamespace(id="secret-1")
    context = _context("agent-a", frozenset({"read"}))

    assert runtime.resolve(metadata, context) == runtime.resolve(metadata, context)
    assert len(broker.calls) == 1

    runtime.invalidate("secret-1")
    runtime.resolve(metadata, context)
    assert len(broker.calls) == 2
