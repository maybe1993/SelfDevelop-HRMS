"""模型注册：导入即注册到 Base.metadata，供 Alembic autogenerate 使用。"""
from app.models.attendance import (  # noqa: F401
    AttendanceImportBatch,
    AttendanceRule,
    AttendanceShift,
    DailyAttendance,
    PunchRecord,
)
from app.models.hr import (  # noqa: F401
    Contract,
    LifecycleEvent,
    PersonnelProfile,
    Position,
    SalaryProfile,
    TransferRecord,
)
