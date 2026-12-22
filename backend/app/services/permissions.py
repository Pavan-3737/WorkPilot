from enum import StrEnum


class BusinessRole(StrEnum):
    OWNER = "owner"
    MANAGER = "manager"
    STAFF = "staff"


ROLE_PERMISSIONS = {
    BusinessRole.OWNER: {
        "view_business",
        "manage_services",
        "manage_products",
        "manage_customers",
        "manage_requests",
        "manage_team",
        "manage_business_settings",
    },
    BusinessRole.MANAGER: {
        "view_business",
        "manage_services",
        "manage_products",
        "manage_customers",
        "manage_requests",
    },
    BusinessRole.STAFF: {
        "view_business",
    },
}


def has_permission(role: str, permission: str) -> bool:
    try:
        business_role = BusinessRole(role)
    except ValueError:
        return False

    return permission in ROLE_PERMISSIONS[business_role]


def require_permission(role: str, permission: str) -> None:
    if not has_permission(role, permission):
        raise PermissionError(
            f"Role '{role}' does not have permission '{permission}'."
        )
