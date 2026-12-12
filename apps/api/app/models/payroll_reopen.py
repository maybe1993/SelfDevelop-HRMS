"""逐人修订档案与原工资明细的历史关联。"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PayrollReopenRevision(Base):
    """每个原锁定明细同一时间只有一条待处理修订，已取消的记录继续保留。"""

    __tablename__ = 'payroll_reopen_revision'
    __table_args__ = (
        Index('uq_payroll_reopen_active_original', 'original_detail_id', unique=True,
              postgresql_where=text("review_status = 'pending_review'")),
        UniqueConstraint('replacement_detail_id', name='uq_payroll_reopen_replacement_detail'),
        UniqueConstraint('actor_user_id', 'request_key', name='uq_payroll_reopen_actor_request'),
        CheckConstraint('revision_no >= 2', name='revision_number'),
        UniqueConstraint('locked_by_user_id', 'lock_request_key', name='uq_payroll_relock_actor_key'),
        ForeignKeyConstraint(['id', 'saved_trial_id'], ['payroll_reopen_trial.revision_id', 'payroll_reopen_trial.id'],
                             name='fk_relock_own_trial', deferrable=True, initially='DEFERRED', use_alter=True),
        CheckConstraint("""(review_status IN ('pending_review','cancelled') AND replacement_detail_id IS NULL
            AND saved_trial_id IS NULL AND locked_at IS NULL AND locked_by_user_id IS NULL
            AND locked_by_login IS NULL AND lock_request_key IS NULL)
        OR (review_status = 'locked' AND replacement_detail_id IS NOT NULL
            AND original_detail_id <> replacement_detail_id AND saved_trial_id IS NOT NULL
            AND locked_at IS NOT NULL AND locked_by_user_id IS NOT NULL AND locked_by_login IS NOT NULL
            AND lock_request_key IS NOT NULL AND btrim(lock_request_key) <> '')""", name='lock_audit'),
        CheckConstraint("(review_status IN ('pending_review','locked') AND cancelled_at IS NULL AND cancel_reason IS NULL "
                        "AND cancelled_by_user_id IS NULL AND cancelled_by_login IS NULL) OR "
                        "(review_status = 'cancelled' AND cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL "
                        "AND btrim(cancel_reason) <> '' AND cancelled_by_user_id IS NOT NULL "
                        "AND cancelled_by_login IS NOT NULL)", name='cancel_audit'),
        CheckConstraint("btrim(reason) <> '' AND btrim(request_key) <> ''", name='nonempty_request'),
    )

    # 重新锁定时 id 也参与草稿归属校验，新增修订仍由数据库生成编号。
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement='ignore_fk')
    original_detail_id: Mapped[int] = mapped_column(
        ForeignKey('payroll_detail.id', name='fk_payroll_reopen_original_detail', ondelete='RESTRICT'),
    )
    replacement_detail_id: Mapped[int | None] = mapped_column(
        ForeignKey('payroll_detail.id', name='fk_payroll_reopen_replacement_detail', ondelete='RESTRICT'),
    )
    revision_no: Mapped[int] = mapped_column()
    review_status: Mapped[str] = mapped_column(String(24), server_default='pending_review')
    request_key: Mapped[str] = mapped_column(String(160))
    reason: Mapped[str] = mapped_column(String(300))
    actor_user_id: Mapped[int] = mapped_column()
    actor_login: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(300))
    cancelled_by_user_id: Mapped[int | None] = mapped_column()
    cancelled_by_login: Mapped[str | None] = mapped_column(String(64))
    saved_trial_id: Mapped[int | None] = mapped_column()
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by_user_id: Mapped[int | None] = mapped_column()
    locked_by_login: Mapped[str | None] = mapped_column(String(64))
    lock_request_key: Mapped[str | None] = mapped_column(String(160))
