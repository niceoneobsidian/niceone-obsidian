"""P3 controlled runtime injection and bounded cache."""
from __future__ import annotations
import os,subprocess,time
from dataclasses import dataclass
@dataclass(slots=True)
class CachedSecret: value:str; expires_at:float
class SecretRuntime:
    def __init__(self, broker, cache_ttl_seconds=300):
        if cache_ttl_seconds <= 0:
            raise ValueError("cache_ttl_seconds must be positive")
        self.broker = broker
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache = {}

    @staticmethod
    def _cache_key(metadata, context):
        """Bind cached material to every authorization-relevant AccessContext field."""
        return (
            metadata.id,
            getattr(context, "subject_id", None),
            getattr(context, "environment", None),
            tuple(sorted(getattr(context, "scopes", ()) or ())),
            getattr(context, "network", None),
            getattr(context, "trusted", None),
            getattr(context, "device_id", None),
            getattr(context, "workload_id", None),
            getattr(context, "agent_id", None),
        )

    def resolve(self, metadata, context):
        cache_key = self._cache_key(metadata, context)
        cached = self._cache.get(cache_key)
        if cached and cached.expires_at > time.monotonic():
            return cached.value
        value = self.broker.get(metadata, context)
        self._cache[cache_key] = CachedSecret(
            value, time.monotonic() + self.cache_ttl_seconds
        )
        return value

    def inject(self, metadata, env_name, context, environ=None):
        env = dict(os.environ if environ is None else environ)
        env[env_name] = self.resolve(metadata, context)
        return env

    def run(self, command, secrets):
        if not command:
            raise ValueError("command required")
        env = dict(os.environ)
        for name, (metadata, context) in secrets.items():
            env[name] = self.resolve(metadata, context)
        return subprocess.run(command, env=env, check=False).returncode

    def invalidate(self, secret_id):
        """Invalidate every cached authorization context for this secret."""
        for cache_key in tuple(self._cache):
            if cache_key[0] == secret_id:
                self._cache.pop(cache_key, None)
