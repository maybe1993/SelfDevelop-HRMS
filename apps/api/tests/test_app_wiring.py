"""应用可导入性与路由注册测试。

服务器实测教训：把 import 放在使用点之后，语法检查照样通过，
但运行时报 NameError → 容器崩溃 → 502。
因此必须**真实导入** app 来验证，而非只做静态检查。
"""
import pytest


def test_app_imports_without_nameerror():
    """导入 app.main。若存在"定义在使用之后"的 NameError，此处即失败。"""
    from app.main import app  # noqa: F401

    assert app is not None


class TestNoDuplicateTables:
    """同一张表不能在两个模块里重复定义。

    服务器实测教训：W3 新建 hr.py 时又定义了一次 Position，
    而 position 已在 system.py 中定义过。导入时 SQLAlchemy 抛
    "Table 'position' is already defined for this MetaData instance"，
    整个 app 起不来——静态检查完全发现不了。
    """

    def test_no_duplicate_tablenames(self):
        from app.models.base import Base
        # 触发所有模型导入
        import app.models  # noqa: F401

        names = list(Base.metadata.tables.keys())
        assert len(names) == len(set(names)), f"存在重复表定义：{names}"

    def test_position_defined_once(self):
        from app.models.base import Base
        from app.models.system import Position

        import app.models  # noqa: F401

        assert Position.__tablename__ in Base.metadata.tables

    def test_expected_tables_present(self):
        from app.models.base import Base

        import app.models  # noqa: F401

        for t in (
            "employee", "department", "position",
            "contract", "lifecycle_event", "salary_profile",
            "punch_record", "daily_attendance",
            "salary_scheme", "salary_item", "payroll_task",
            "payroll_detail", "tax_ledger", "payroll_adjustment",
        ):
            assert t in Base.metadata.tables, f"缺少表 {t}"


def test_app_title_set():
    from app.main import app

    assert app.title


class TestRoutesRegistered:
    def test_healthz(self):
        from app.main import app

        assert "/healthz" in _paths(app)

    def test_readyz(self):
        from app.main import app

        assert "/readyz" in _paths(app)

    def test_version(self):
        from app.main import app

        assert any(p.startswith("/api/version") for p in _paths(app))

    @pytest.mark.parametrize(
        "path",
        [
            "/api/v1/auth/login",
            "/api/v1/auth/logout",
            "/api/v1/auth/change-password",
            "/api/v1/auth/me",
        ],
    )
    def test_auth_routes(self, path):
        from app.main import app

        assert path in _paths(app)

    @pytest.mark.parametrize("path", ["/api/v1/departments", "/api/v1/employees"])
    def test_org_routes(self, path):
        from app.main import app

        assert path in _paths(app)


class TestExceptionHandlers:
    def test_api_error_handler_registered(self):
        """ApiError 必须有处理器，否则错误会以 HTTP 200 返回。"""
        from app.main import app

        from app.api.auth import ApiError

        assert ApiError in app.exception_handlers

    @pytest.mark.parametrize("exc_name", ["Unauthenticated", "Forbidden", "NotFound"])
    def test_security_exception_handlers_registered(self, exc_name):
        """认证/授权/404 处理器必须注册，否则权限判定会以 500 暴露。"""
        from app.main import app
        import app.api.deps as deps

        assert getattr(deps, exc_name) in app.exception_handlers


def _paths(app) -> list[str]:
    return [getattr(r, "path", "") for r in app.routes]