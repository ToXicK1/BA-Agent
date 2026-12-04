from dataclasses import dataclass, field

from app.core.errors import Forbidden

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "viewer": {"read"},
    "editor": {"read", "write", "run_agents", "submit"},
    "approver": {"read", "write", "run_agents", "submit", "approve"},
    "owner": {"read", "write", "run_agents", "submit", "approve", "manage"},
}


@dataclass(frozen=True)
class Principal:
    """Who is acting. Agents get their own kind and can never satisfy `require_human`."""

    kind: str  # user | api_token | agent | system
    id: str
    name: str
    is_admin: bool = False
    memberships: dict[str, str] = field(default_factory=dict)  # project_id -> role

    def can(self, project_id: str, permission: str) -> bool:
        return permission in ROLE_PERMISSIONS.get(self.memberships.get(project_id, ""), set())

    def require_human(self, what: str) -> None:
        if self.kind != "user":
            raise Forbidden(f"{what} needs a signed-in person. Agents and API tokens cannot do this.")


def agent_principal(agent_key: str) -> Principal:
    return Principal(kind="agent", id=agent_key, name=agent_key)


SYSTEM = Principal(kind="system", id="system", name="system")
