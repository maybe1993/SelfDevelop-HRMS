"""模型注册：导入即注册到 Base.metadata，供 Alembic autogenerate 使用。"""
from app.models.attendance import (  # noqa: F401
    AttendanceExempt,
    AttendanceGroup,
    AttendanceImportBatch,
    AttendanceMonthSummary,
    AttendancePeriod,
    AttendanceRule,
    AttendanceShift,
    AttendanceSpecial,
    DailyAttendance,
    ExceptionAlertRule,
    LeaveQuota,
    LeaveType,
    MakeupRule,
    OvertimeRule,
    PunchMethod,
    PunchRecord,
    ScheduleCompliance,
    WorkCalendar,
)
from app.models.payroll import (  # noqa: F401
    PayrollAdjustment,
    PayrollCurrentDetail,
    PayrollDetail,
    PayrollDetailItem,
    PayrollMonthStart,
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
    PlanExamPaper,
    TrainingCourse,
    TrainingEnrollment,
    TrainingReservation,
    TrainingExamAttempt,
    TrainingPlan,
    TrainingPlanCourse,
)
from app.models.training_learning import (  # noqa: F401
    TrainingCertificate, TrainingCheckIn, TrainingCourseResource,
    TrainingLearningAssignment, TrainingLearningPlanPolicy, TrainingLearningRecord,
)

from app.models.rule_version import AttendanceRuleVersion, OvertimeExecutionEvent  # noqa: F401

from app.models.day_policy import AttendanceDayPlan,AttendanceDayVersion,AttendanceDayEvent

from app.models.attendance_lock import AttendanceLock, AttendanceLockEvent

from app.models.schedule_overlap import ScheduleOverlapVersion, ScheduleOverlapEvent

from app.models.schedule_edit import ScheduleEditVersion, ScheduleEditEvent

from .schedule_week import ScheduleWeekVersion, ScheduleWeekEvent

from .schedule_period import SchedulePeriodVersion, SchedulePeriodEvent

from .schedule_calendar import ScheduleCalendarVersion, ScheduleCalendarEvent

from .overtime_cap import OvertimeCapVersion, OvertimeCapEvent
from .public_outing_version import PublicOutingRuleVersion

from .outing_execution import OutingExecutionVersion, OutingExecutionEvent

from .trip_execution import TripExecutionVersion, TripExecutionEvent

from .exempt_version import AttendanceExemptVersion

from .exempt_execution import ExemptExecutionVersion,ExemptExecutionEvent
from .payroll_tax_config import PayrollTaxPolicy, PayrollTaxInput
from .public_attendance import PublicAttendanceVersion, PublicAttendanceEvent
from .piecework import PieceworkSheet, PieceworkVersion, PieceworkReview
from .annual_payment import AnnualPaymentPlan, AnnualPayrollRecord, AnnualBalanceEvent
from .annual_recovery import AnnualRecoveryRegistration, AnnualRecoveryEvent
from .legacy_payroll import (LegacyPayrollEmployee, LegacyPayrollEmployeeVersion,
    LegacyPayrollWage, LegacyPayrollWageVersion)

from .annual_opening_review import AnnualOpeningReview
from .training_performance import PerformancePeriod, PerformanceOtherScore
from .payroll_declaration import PayrollDeclarationExport
from .payroll_bank import PayrollBankAccount, PayrollBankExport, PayrollBankExportLine
from .payroll_reopen import PayrollReopenRevision
from .payroll_reopen_trial import PayrollReopenTrial
from .payroll_tax_generation import PayrollTaxGeneration
from .payroll_source_document import PayrollSourceBlob, PayrollSourceDocument
from .legacy_payroll_document import LegacyPayrollDocumentLink, LegacyPayrollDocumentCell
from .personnel_effect import PersonnelApprovalEffect
from .contract_effect import ContractApprovalEffect
from .salary_adjust_effect import SalaryAdjustApprovalEffect
from .salary_contract_basis import SalaryContractBasis
from .insurance_change import InsuranceMonthlyChange, InsuranceMonthlyComponent
from .comp_credit import OvertimeLeaveCredit
from .leave_proof import LeaveProof, LeaveProofDownload
from app.models.payroll_attendance_period import PayrollAttendancePeriod
from .contract_reminder import ContractReminder, ContractReminderEvent, ContractReminderSetting
from .employee_reminder import EmployeeReminder
from .contract_attachment import ContractAttachment, ContractAttachmentDownload
from .personnel_attachment import PersonnelAttachment, PersonnelAttachmentDownload
from .secondment import EmployeeSecondment, SecondmentPayrollAllocation

from app.models.schedule_change import ScheduleChangeVersion, ScheduleChangeEvent, ScheduleChangeRequest

from .comprehensive_hours import ComprehensiveHoursSettlement
from .attendance_period_review import AttendancePeriodDecision, AttendancePeriodResponse, AttendancePeriodReview, AttendancePeriodRevision

from .password_policy import PasswordPolicy
from .group_timezone_history import AttendanceGroupTimezoneHistory
from .punch_source_time import PunchSourceTimeVersion
from .attendance_punch_tolerance import AttendancePunchTolerance, AttendancePunchToleranceEmployee

from .sick_leave_pay import SickLeavePayAssessment, SickLeavePayBand, SickLeavePayRule
from .sick_leave_payroll_review import SickLeavePayrollReview
