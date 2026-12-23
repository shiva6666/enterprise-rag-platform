import pytest

from rag_contracts import TenantContext


def test_tenant_context_requires_tenant_id() -> None:
    with pytest.raises(ValueError, match="tenant_id"):
        TenantContext(tenant_id="", user_id="user-1")


def test_tenant_context_requires_user_id() -> None:
    with pytest.raises(ValueError, match="user_id"):
        TenantContext(tenant_id="tenant-a", user_id="")


def test_tenant_context_is_immutable_and_normalizes_groups() -> None:
    context = TenantContext(
        tenant_id=" tenant-a ",
        user_id=" user-1 ",
        groups=("grp:eng", "grp:eng", "grp:finance"),
    )

    assert context.tenant_id == "tenant-a"
    assert context.user_id == "user-1"
    assert context.groups == ("grp:eng", "grp:finance")

    with pytest.raises(AttributeError):
        context.tenant_id = "tenant-b"
