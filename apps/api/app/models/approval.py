"""审批流持久化模型。

对应 docs/design/approval-engine.md §2。

关键约束：
- INV-030：流程实例必须绑定模板**版本**，模板改版不影响运行中实例
- INV-032：审批动作日志不可修改（只追加）
- INV-033：节点实例同一时刻对同一审批人只产生一条待办
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

# --- 节点类型 ---
NODE_APPROVAL = "approval"
NODE_CONDITION = "condition"
NODE_CC_OR = "cc_or"
NODE_NOTIFY = "notify"
NODE_TRANSFER = "transfer"
NODE_END = "end"
NODE_FILL = "fill"   # W16：填写节点（对标明道云「填写」——被通知人补录信息后流程继续）

NODE_TYPES = frozenset(
    {NODE_APPROVAL, NODE_CONDITION, NODE_CC_OR, NODE_NOTIFY, NODE_TRANSFER,
     NODE_END, NODE_FILL}
)

# --- 业务类型（IDEA.md 要求覆盖 10 类场景）---
BUSINESS_TYPES = (
    "leave",        # 请假
    "overtime",     # 加班
    "makeup",       # 补卡
    "business_trip",  # 出差（W13 反馈⑧）
    "outing",         # 外出（W13 反馈⑧）
    "compensatory",   # 调休（W13 反馈⑧）
    "regular",      # 转正
    "transfer",     # 调动
    "resign",       # 离职
    "contract",     # 合同
    "salary_adjust",  # 薪资调整
    "si_change",    # 社保变更
    "training",     # 培训报名
    "schedule_change",  # 已有排班的班次变更
)


class FlowTemplate(Base, TimestampMixin):
    """流程模板（业务类型 + 当前发布版本指针）。"""

    __tablename__ = "flow_template"
    __table_args__ = (UniqueConstraint("business_type", name="uq_flow_template_business_type"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_type: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    current_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("flow_template_version.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft",
        comment="draft/published/disabled",
    )


class FlowTemplateVersion(Base, TimestampMixin):
    """模板版本。发布后**不可修改**（保证运行中实例可复现，INV-030）。"""

    __tablename__ = "flow_template_version"
    __table_args__ = (
        UniqueConstraint("template_id", "version", name="uq_flow_template_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    template_id: Mapped[int] = mapped_column(
        ForeignKey("flow_template.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    # 完整节点定义（JSON），发布时冻结
    definition: Mapped[dict] = mapped_column(JSON, nullable=False)
    variables: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    published: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    published_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class FlowNodeDef(Base):
    """节点定义（从模板 JSON 展开，便于按节点查询与统计）。"""

    __tablename__ = "flow_node_def"
    __table_args__ = (
        UniqueConstraint("version_id", "node_key", name="uq_flow_node_def_version_key"),
        Index("ix_flow_node_def_version_id", "version_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_id: Mapped[int] = mapped_column(
        ForeignKey("flow_template_version.id", ondelete="CASCADE"), nullable=False
    )
    node_key: Mapped[str] = mapped_column(String(64), nullable=False)
    node_type: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    sort_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class FlowInstance(Base, TimestampMixin):
    """流程实例。

    template_version_id 冗余存储，确保即使模板版本被删除，
    也能追溯当时用的是哪一版（INV-030）。
    """

    __tablename__ = "flow_instance"
    __table_args__ = (
        Index("ix_flow_instance_business_type_status", "business_type", "status"),
        Index("ix_flow_instance_applicant_id", "applicant_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_type: Mapped[str] = mapped_column(String(32), nullable=False)
    business_id: Mapped[str] = mapped_column(String(64), nullable=False, comment="业务单据ID")
    template_version_id: Mapped[int] = mapped_column(
        ForeignKey("flow_template_version.id", ondelete="RESTRICT"), nullable=False
    )
    applicant_id: Mapped[int] = mapped_column(Integer, nullable=False, comment="发起人 user_id")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    current_node_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 业务数据快照：审批时展示的表单内容，保证历史可解释
    form_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    canvas_progress: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # 幂等键：防止同一单据重复发起
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    action_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    reject_strategy: Mapped[str] = mapped_column(
        String(32), nullable=False, default="to_previous", server_default="to_previous"
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ApprovalBusinessEffect(Base, TimestampMixin):
    """审批生效凭据：同一实例仅写入一份业务资料。"""
    __tablename__ = "approval_business_effect"
    instance_id: Mapped[int] = mapped_column(ForeignKey("flow_instance.id", ondelete="RESTRICT"), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    leave_record_id: Mapped[int] = mapped_column(ForeignKey("leave_record.id", ondelete="RESTRICT"), nullable=False, unique=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class FlowNodeInstance(Base, TimestampMixin):
    """节点实例（一条待办）。"""

    __tablename__ = "flow_node_instance"
    __table_args__ = (
        Index("ix_flow_node_instance_assignee_status", "assignee_id", "status"),
        Index("ix_flow_node_instance_instance_id", "instance_id"),
        CheckConstraint('due_reminders_sent >= 0', name='flow_due_reminders_sent_nonnegative'),
        Index('ix_flow_due_pending', 'due_reminder_at', 'instance_id',
              postgresql_where=text("status = 'pending' AND due_reminder_at IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    instance_id: Mapped[int] = mapped_column(
        ForeignKey("flow_instance.id", ondelete="CASCADE"), nullable=False
    )
    node_key: Mapped[str] = mapped_column(String(64), nullable=False)
    node_type: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    assignee_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    handling_plan: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    due_reminder: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    due_reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_reminders_sent: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    # all / any / count
    need_all_or: Mapped[str] = mapped_column(String(8), nullable=False, default="all", server_default="all")
    min_approvals: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending",
        comment="pending/approved/rejected/skipped/cancelled",
    )
    approved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    rejected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # 同一节点同一审批人的去重依据（INV-031）
    dedup_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)


class FlowActionLog(Base):
    """审批动作日志。**只追加，不可修改**（INV-032）。

    没有 updated_at，也没有删除路径；权限上仅授予 INSERT/SELECT。
    """

    __tablename__ = "flow_action_log"
    __table_args__ = (
        Index("ix_flow_action_log_instance_id", "instance_id"),
        Index("ix_flow_action_log_actor_id", "actor_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    instance_id: Mapped[int] = mapped_column(
        ForeignKey("flow_instance.id", ondelete="CASCADE"), nullable=False
    )
    node_instance_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    node_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_id: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 动作发生时的表单快照与模板版本，保证事后可复现
    form_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    template_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class FlowCC(Base):
    """抄送记录。"""

    __tablename__ = "flow_cc"
    __table_args__ = (
        Index("ix_flow_cc_receiver_id", "receiver_id"),
        UniqueConstraint("instance_id", "node_key", "receiver_id", "dispatch_round", name="uq_flow_cc_delivery"),
        UniqueConstraint('reminder_task_id', 'dispatch_round', name='uq_flow_cc_reminder_task_round'),
        CheckConstraint('reminder_task_id IS NULL OR dispatch_round > 0 AND dispatch_round IS NOT NULL',
                        name='flow_due_receipt_round'),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    instance_id: Mapped[int] = mapped_column(
        ForeignKey("flow_instance.id", ondelete="CASCADE"), nullable=False
    )
    receiver_id: Mapped[int] = mapped_column(Integer, nullable=False)
    node_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0")
    dispatch_round: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reminder_task_id: Mapped[int | None] = mapped_column(
        ForeignKey('flow_node_instance.id', name='fk_flow_cc_reminder_task', ondelete='CASCADE'), nullable=True)
    content_snapshot: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OvertimeApprovalEffect(Base, TimestampMixin):
    """加班审批来源凭据；原申请快照不覆盖，取消信息单独保留。"""
    __tablename__ = 'overtime_approval_effect'
    instance_id: Mapped[int] = mapped_column(ForeignKey('flow_instance.id', ondelete='RESTRICT'), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    special_record_id: Mapped[int] = mapped_column(ForeignKey('attendance_special.id', ondelete='RESTRICT'), nullable=False, unique=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, nullable=False)
    cancelled_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)


class PublicOutingApprovalEffect(Base, TimestampMixin):
    """外出、出差的唯一批准来源；取消只追加状态信息，原申请保留。"""
    __tablename__ = 'public_outing_approval_effect'
    instance_id: Mapped[int] = mapped_column(ForeignKey('flow_instance.id', ondelete='RESTRICT'), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    special_record_id: Mapped[int] = mapped_column(ForeignKey('attendance_special.id', ondelete='RESTRICT'), nullable=False, unique=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, nullable=False)
    cancelled_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
