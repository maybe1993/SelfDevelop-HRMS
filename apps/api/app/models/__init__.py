"""模型注册：导入即注册到 Base.metadata，供 Alembic autogenerate 使用。"""
from app.models.attendance import (  # noqa: F401
    AttendanceImportBatch,
    AttendanceRule,
    AttendanceShift,
    AttendanceSpecial,
    DailyAttendance,
    LeaveType,
    PunchRecord,
)
from app.models.payroll import (  # noqa: F401
    PayrollAdjustment,
    PayrollDetail,
    PayrollDetailItem,
    PayrollTask,
    PayslipIssue,
    SalaryItem,
    SalaryScheme,
    TaxLedger,
)
from app.models.hr import (  # noqa: F401
    Contract,
    LifecycleEvent,
    PersonnelProfile,
    SalaryProfile,
    TransferRecord,
)
from app.models.insurance import (  # noqa: F401
    EmployeeInsurance,
    SiPolicy,
    SiPolicyRate,
)
from app.models.training import (  # noqa: F401
    ExamPaper,
    ExamQuestion,
    TrainingCourse,
    TrainingEnrollment,
    TrainingPlan,
)
