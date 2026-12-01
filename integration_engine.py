"""Provider-neutral capability boundary for connected agents.
Adapters must implement actual provider transport; no credentials handled here.
"""
from dataclasses import dataclass
from typing import Callable, Mapping, Any

@dataclass(frozen=True)
class Capability:
    provider: str
    name: str
    required_scopes: frozenset[str]
    mutates: bool
    execute: Callable[[str, str, Mapping[str, Any]], Any]

@dataclass(frozen=True)
class Connection:
    tenant: str
    identifier: str
    provider: str
    scopes: frozenset[str]
    active: bool

class IntegrationEngine:
    def __init__(self, resolve_connection, audit):
        self._resolve = resolve_connection
        self._audit = audit
        self._capabilities = {}

    def register(self, capability):
        key = (capability.provider, capability.name)
        if key in self._capabilities:
            raise ValueError("Duplicate capability")
        self._capabilities[key] = capability

    def _connection(self, tenant, identifier):
        connection = self._resolve(tenant, identifier)
        if not connection or connection.tenant != tenant or connection.identifier != identifier or not connection.active:
            raise PermissionError("Connection unavailable")
        return connection

    def discover(self, tenant, identifier):
        connection = self._connection(tenant, identifier)
        return [{"name": c.name, "mutates": c.mutates}
                for c in self._capabilities.values()
                if c.provider == connection.provider and c.required_scopes <= connection.scopes]

    def read(self, tenant, identifier, name, arguments):
        connection = self._connection(tenant, identifier)
        capability = self._capabilities.get((connection.provider, name))
        if not capability or capability.mutates or not capability.required_scopes <= connection.scopes:
            raise PermissionError("Capability not authorized for read")
        self._audit(tenant, identifier, name, "attempt")
        try:
            result = capability.execute(tenant, identifier, arguments)
        except Exception:
            self._audit(tenant, identifier, name, "failed")
            raise
        self._audit(tenant, identifier, name, "completed")
        return result
