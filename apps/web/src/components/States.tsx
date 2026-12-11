/**
 * 通用界面组件：落实易用性规范中的强制项。
 * 见 docs/design/frontend-page-design.md §2.2、§5、§7。
 */
import { useState } from 'react'
import { Alert, Button, Empty, Result, Skeleton, Space, Typography } from 'antd'
import { ApiError } from '../api/client'
import { permissionText } from '../utils/user-text'

const { Text, Title } = Typography

/**
 * 空状态四态之一：首次无数据。
 * 与"筛选无结果"严格区分——用户据此判断是"没有"还是"没找到"。
 */
export function FirstRunEmpty({
  title = '还没有数据',
  description,
  actionText,
  onAction,
}: {
  title?: string
  description?: string
  actionText?: string
  onAction?: () => void
}) {
  return (
    <Empty
      image={Empty.PRESENTED_IMAGE_SIMPLE}
      description={
        <Space direction="vertical" size={4}>
          <Text strong>{title}</Text>
          {description && <Text type="secondary">{description}</Text>}
        </Space>
      }
    >
      {actionText && onAction && (
        <Button type="primary" onClick={onAction}>
          {actionText}
        </Button>
      )}
    </Empty>
  )
}

/** 空状态四态之一：筛选无结果。必须提供"清空筛选"出口。 */
export function NoResultEmpty({ keyword, onReset }: { keyword?: string; onReset?: () => void }) {
  return (
    <Empty
      image={Empty.PRESENTED_IMAGE_SIMPLE}
      description={
        keyword
          ? `未找到匹配「${keyword}」的结果，请尝试其他关键词`
          : '当前筛选条件下没有记录'
      }
    >
      {onReset && (
        <Button onClick={onReset} data-testid="reset-filter">
          清空筛选
        </Button>
      )}
    </Empty>
  )
}

/** 空状态四态之一：加载中。用骨架屏而非整页转圈。 */
export function LoadingSkeleton({ rows = 5 }: { rows?: number }) {
  return <Skeleton active paragraph={{ rows }} data-testid="loading-skeleton" />
}

/** 空状态四态之一：出错。必须给出原因与下一步。 */
export function ErrorState({
  error, onRetry, title = '加载失败', fallbackMessage = '加载失败，请检查网络后重试',
}: { error: unknown; onRetry?: () => void; title?: string; fallbackMessage?: string }) {
  const message = error instanceof ApiError ? error.message : fallbackMessage
  // 同上：AntD Result 不透传 data-testid，用 wrapper 承载
  return (
    <div data-testid="error-state">
      <Result
        status="warning"
        title={title}
        subTitle={message}
        extra={
          onRetry && (
            <Button type="primary" onClick={onRetry}>
              重试
            </Button>
          )
        }
      />
    </div>
  )
}

/**
 * 无权限引导（规范 §5）。
 * 关键：不显示裸 403 页面，而是说明缺什么权限、找谁开通，
 * 并提供"复制申请说明"降低求助成本——同时不泄露任何业务信息。
 */
export function ForbiddenState({ permission }: { permission?: string }) {
  const applyText = permission
    ? `你好，我需要使用${permissionText(permission)}，请协助核对并开通。`
    : '你好，我需要开通额外的系统权限，请协助处理。'

  const [copyResult, setCopyResult] = useState<{ text: string; copied: boolean }>()
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(applyText)
      setCopyResult({ text: applyText, copied: true })
    } catch {
      setCopyResult({ text: applyText, copied: false })
    }
  }

  // 注意：AntD 的 Result 组件不透传 data-testid 到 DOM，
  // 因此用外层 wrapper 承载 testid（已在服务端实测中验证）。
  return (
    <div data-testid="forbidden-state">
      <Result
        status="warning"
        title="无权访问该功能"
        subTitle="该功能需要相应的系统权限。请联系系统管理员为你开通，开通后即可正常使用。"
      extra={[
        <Button key="copy" onClick={copy}>
          复制申请说明
        </Button>,
        <Button key="back" type="primary" href="/">
          返回工作台
        </Button>,
      ]}
    >
        {copyResult?.text === applyText && <div role="status">
          {copyResult.copied ? '已复制，可粘贴给系统管理员。' : <>
            <p>请选中下方文字，复制给系统管理员。</p>
            <textarea aria-label="权限申请说明" readOnly rows={3} value={applyText}
              onFocus={event => event.currentTarget.select()} style={{width:'100%', maxWidth:480}} />
          </>}
        </div>}
        {permission && (
          <Alert
            type="info"
            showIcon
            message={`需要开通：${permissionText(permission)}`}
            description="若你认为应当拥有该权限，请联系管理员。"
            style={{ maxWidth: 480, margin: '0 auto' }}
          />
        )}
      </Result>
    </div>
  )
}

/** 只读角色标识：避免用户反复点击才发现不能编辑。 */
export function ReadOnlyBadge() {
  return (
    <Alert
      type="info"
      showIcon
      banner
      message="当前为只读模式，暂不可修改"
      data-testid="readonly-badge"
    />
  )
}

/**
 * 危险操作二次确认（规范 §6）。
 * 必须明确写出后果，而不是泛泛地问"确定吗"。
 */
export function confirmDanger({
  title,
  content,
  okText,
}: {
  title: string
  content: string
  okText: string
}) {
  return {
    title,
    content,
    okText,
    okButtonProps: { danger: true },
    cancelText: '取消',
  }
}

/** 统一页面标题区。 */
export function PageHeader({
  title,
  description,
  extra,
}: {
  title: string
  description?: string
  extra?: React.ReactNode
}) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 16 }}>
      <div>
        <Title level={4} style={{ margin: 0 }}>
          {title}
        </Title>
        {description && (
          <Text type="secondary" style={{ fontSize: 13 }}>
            {description}
          </Text>
        )}
      </div>
      {extra}
    </div>
  )
}
