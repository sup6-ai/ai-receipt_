# Module-level docstring and entry point for role-based access control (RBAC) permissions and SQL scope filtering.
# Why this module exists: Centralizes additive role-to-permission resolution and database row-level scoping so reporting roles cannot escalate into admin privileges.
"""Permissions are additive. Reporting scope never grants account administration."""

# Import HTTPException to return HTTP 403/422 authorization and validation failures directly from guard helpers.
from fastapi import HTTPException
# Import SQLAlchemy's `and_` to combine multiple column filter predicates into a single WHERE clause expression.
from sqlalchemy import and_
# Import the `users` and `findings` SQLAlchemy tables so scope filter builders can reference their columns.
from store import users, findings

# Define the additive permission sets granted by each user role; `"member"` is the baseline and higher/specialized roles add capabilities without granting unrelated admin actions.
GRANTS = {
    # Baseline permissions granted to every authenticated user for personal usage tracking, device pairing, and optimisation features.
    "member": {"usage.personal", "devices.use", "optimisation.use"},
    # Team lead permissions adding team-level usage visibility and team-scoped member management.
    "team_lead": {"usage.team", "members.team"},
    # Department head permissions adding department-wide usage visibility and department-scoped member management.
    "department_head": {"usage.department", "members.department"},
    # Finance viewer permission granting org-wide usage reporting without member, budget, or policy write access.
    "finance": {"usage.organisation"},
    # Finance manager permissions adding budget configuration management on top of org-wide usage reporting.
    "finance_manager": {"usage.organisation", "budget.manage"},
    # Administrator permissions granting org-wide usage, org-wide member management, budget management, and policy management.
    "admin": {
        "usage.organisation",
        "members.organisation",
        "budget.manage",
        "policy.manage",
    },
    # Owner permissions adding admin management and ownership transfer on top of all administrative capabilities.
    "owner": {
        "usage.organisation",
        "members.organisation",
        "budget.manage",
        "policy.manage",
        "admins.manage",
        "ownership.transfer",
    },
}


# Why we need it: Users have a primary `role` and may also carry additive `extra_roles` (such as `finance`); downstream permission checks need the full unified set.
# What it does: Combines `u["role"]` and any `extra_roles` entries from the user dict into a single set of role names.
def roles(u):
    # Build and return a set containing the primary role plus any optional extra roles (defaulting to an empty list when `extra_roles` is None/missing).
    return {u["role"], *(u.get("extra_roles") or [])}


# Why we need it: Endpoint guards and scope checks need a single resolved set of effective permission strings rather than inspecting individual role names.
# What it does: Starts with baseline `"member"` grants and unions in the grants for every role held by user `u`.
def permissions(u):
    # Copy the baseline `"member"` permission set so mutations do not alter `GRANTS["member"]`.
    result = GRANTS["member"].copy()
    # Iterate over every primary and extra role assigned to the user.
    for role in roles(u):
        # Merge the role's permission set into `result`, ignoring any unknown role name via an empty fallback set.
        result.update(GRANTS.get(role, set()))
    # Return the complete set of effective permissions for `u`.
    return result


# Why we need it: Protected endpoints need a concise, uniform way to enforce a specific capability check and fail closed with HTTP 403.
# What it does: Verifies that `permission` is in user `u`'s effective permissions and raises `HTTPException(403)` if missing.
def require(u, permission):
    # Check whether the requested permission string is absent from the user's resolved permission set.
    if permission not in permissions(u):
        # Abort the request with HTTP 403 Forbidden when the user lacks the required permission.
        raise HTTPException(403, "Permission denied")


# Why we need it: Reporting and member-management endpoints support hierarchical visibility levels (organisation > department > team > personal) determined by additive grants.
# What it does: Resolves the broadest granted scope level for `action` (default `"usage"`), falling back to `"personal"`.
def scope(u, action="usage"):
    # Compute the user's effective permission set once before checking scope tiers.
    grants = permissions(u)
    # Check scope tiers in descending breadth so the widest granted scope takes precedence.
    for level in ("organisation", "department", "team"):
        # Return the first scope level for which `<action>.<level>` is present in `grants`.
        if action + "." + level in grants:
            return level
    # Fall back to `"personal"` scope when no broader team, department, or organisation grant exists.
    return "personal"


# Why we need it: Member directory and user-scoped queries must restrict returned rows to the caller's organisation and authorised hierarchy slice.
# What it does: Builds a SQLAlchemy `and_` predicate on `users` columns matching `u`'s `org_id` and effective scope for `action`.
def user_filter(u, action="usage"):
    # Resolve the caller's broadest scope level (`"organisation"`, `"department"`, `"team"`, or `"personal"`) for `action`.
    level = scope(u, action)
    # Always constrain queries to the caller's organisation so cross-tenant data is never exposed.
    rules = [users.c.org_id == u["org_id"]]
    # When scope is `"personal"`, restrict rows to the caller's own user ID.
    if level == "personal":
        # Match only the caller's row in `ar_users`.
        rules.append(users.c.id == u["id"])
    # When scope is `"department"` or `"team"`, constrain rows to the caller's department.
    if level in ("department", "team"):
        # Match users belonging to the same department as the caller.
        rules.append(users.c.department == u["department"])
    # When scope is `"team"`, additionally narrow rows to the caller's specific team.
    if level == "team":
        # Match users belonging to the same team as the caller.
        rules.append(users.c.team == u["team"])
    # Combine all accumulated column predicates into a single SQLAlchemy conjunction.
    return and_(*rules)


# Why we need it: Event and finding queries must enforce row-level access control aligned with the caller's usage scope while keeping `findings` strictly personal.
# What it does: Returns a SQLAlchemy `and_` filter on `table` scoped by `org_id` and either `user_id` (personal/findings) or historical `dept`/`team` columns.
def scope_clause(table, u):
    # Group usage follows the event's original department and team.
    # Always require matching `org_id` to isolate tenants at the database query level.
    rules = [table.c.org_id == u["org_id"]]
    # Determine the caller's `"usage"` scope level to decide whether to filter by user, department, team, or whole org.
    level = scope(u)
    # Keep `findings` strictly personal even for higher-scope roles, and filter personal-scope callers to their own `user_id`.
    if table is findings or level == "personal":
        # Restrict rows to those belonging to the caller's user ID.
        rules.append(table.c.user_id == u["id"])
    # For `"department"` or `"team"` scope on non-`findings` tables, filter by the event's recorded `dept` (and `team` if team-scoped).
    elif level in ("department", "team"):
        # Restrict rows to the caller's department using the table's `dept` column.
        rules.append(table.c.dept == u["department"])
        # Narrow further to the caller's team when the scope level is `"team"`.
        if level == "team":
            # Restrict rows to the caller's team using the table's `team` column.
            rules.append(table.c.team == u["team"])
    # Combine all accumulated filter rules into a single SQLAlchemy `and_` expression.
    return and_(*rules)


# Why we need it: Inviting or moving a user into a department/team must fail if the target strings are blank or outside the caller's `members` scope.
# What it does: Validates non-empty `department`/`team` fields on `d` and enforces that `u` has permission to place members into that destination.
def check_destination(u, d):
    # Resolve the caller's `"members"` management scope (`"organisation"`, `"department"`, `"team"`, or `"personal"`).
    level = scope(u, "members")
    # Reject empty or whitespace-only department or team destinations before checking permissions.
    if not d.department.strip() or not d.team.strip():
        # Return HTTP 422 Unprocessable Entity when either destination field is blank.
        raise HTTPException(422, "Department and team are required")
    # Block personal-scope users entirely, block non-org managers from targeting another department, and block team managers from targeting another team.
    if (
        level == "personal"
        or (level != "organisation" and d.department != u["department"])
        or (level == "team" and d.team != u["team"])
    ):
        # Return HTTP 403 Forbidden when the target department/team falls outside the caller's membership scope.
        raise HTTPException(403, "Outside your membership scope")
