"""Permissions are additive. Reporting scope never grants account administration."""

from fastapi import HTTPException
from sqlalchemy import and_
from store import users, findings

GRANTS = {
    "member": {"usage.personal", "devices.use", "optimisation.use"},
    "team_lead": {"usage.team", "members.team"},
    "department_head": {"usage.department", "members.department"},
    "finance": {"usage.organisation"},
    "finance_manager": {"usage.organisation", "budget.manage"},
    "admin": {
        "usage.organisation",
        "members.organisation",
        "budget.manage",
        "policy.manage",
    },
    "owner": {
        "usage.organisation",
        "members.organisation",
        "budget.manage",
        "policy.manage",
        "admins.manage",
        "ownership.transfer",
    },
}


def roles(u):
    return {u["role"], *(u.get("extra_roles") or [])}


def permissions(u):
    result = GRANTS["member"].copy()
    for role in roles(u):
        result.update(GRANTS.get(role, set()))
    return result


def require(u, permission):
    if permission not in permissions(u):
        raise HTTPException(403, "Permission denied")


def scope(u, action="usage"):
    grants = permissions(u)
    for level in ("organisation", "department", "team"):
        if action + "." + level in grants:
            return level
    return "personal"


def user_filter(u, action="usage"):
    level = scope(u, action)
    rules = [users.c.org_id == u["org_id"]]
    if level == "personal":
        rules.append(users.c.id == u["id"])
    if level in ("department", "team"):
        rules.append(users.c.department == u["department"])
    if level == "team":
        rules.append(users.c.team == u["team"])
    return and_(*rules)


def scope_clause(table, u):
    # Group usage follows the event's original department and team.
    rules = [table.c.org_id == u["org_id"]]
    level = scope(u)
    if table is findings or level == "personal":
        rules.append(table.c.user_id == u["id"])
    elif level in ("department", "team"):
        rules.append(table.c.dept == u["department"])
        if level == "team":
            rules.append(table.c.team == u["team"])
    return and_(*rules)


def check_destination(u, d):
    level = scope(u, "members")
    if not d.department.strip() or not d.team.strip():
        raise HTTPException(422, "Department and team are required")
    if (
        level == "personal"
        or (level != "organisation" and d.department != u["department"])
        or (level == "team" and d.team != u["team"])
    ):
        raise HTTPException(403, "Outside your membership scope")
