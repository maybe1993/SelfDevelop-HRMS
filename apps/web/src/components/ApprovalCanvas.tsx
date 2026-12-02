import { Fragment, useLayoutEffect, useRef, useState } from 'react'
import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined, ApartmentOutlined, BellOutlined, CheckCircleOutlined, FileTextOutlined, MailOutlined, UserOutlined, SwapOutlined, FormOutlined, AimOutlined } from '@ant-design/icons'
import { RoleButton, useRoleAccess } from './RoleAccess'
import { lanesOf, mainSteps, type CanvasPlace, type CanvasStep, type Lane } from '../utils/flow-canvas'
import './approval-canvas.css'

interface Props<T extends CanvasStep> {
  selectedId?: string
  legacy?: boolean
  nodes: T[]
  typeName: (step: T) => string
  describe: (step: T) => string[]
  onEdit: (step: T) => void
  onDelete: (id: string) => void
  onMove: (lane: Lane | null, id: string, delta: -1 | 1) => void
  onInsert: (place: CanvasPlace) => void
}

const words: Record<string, string> = {
  days: '请假天数', leave_days: '请假天数', hours: '小时数', amount: '金额', new_amount: '调整后金额', note: '说明文字',
  and: '且', or: '或', true: '成立', false: '不成立', '>=': '不少于', '<=': '不超过',
  '==': '等于', '!=': '不等于', '>': '大于', '<': '小于',
}

function kindIcon(kind: string) {
  switch (kind) {
    case 'end': return <CheckCircleOutlined />
    case 'condition': return <ApartmentOutlined />
    case 'notify': return <BellOutlined />
    case 'cc_or': return <MailOutlined />
    case 'fill': return <FormOutlined />
    case 'transfer': return <SwapOutlined />
    default: return <FileTextOutlined />
  }
}

function conditionLabel(text: string) {
  return text.replace(/\((days|hours|new_amount) \+ 0\)/g, '$1').replace(/"[^"]*"|'[^']*'|[a-zA-Z_][a-zA-Z_0-9]*|>=|<=|==|!=|>|</g, part => words[part] ?? part)
}

export function ApprovalCanvas<T extends CanvasStep>({ selectedId, legacy = false, nodes, typeName, describe, onEdit, onDelete, onMove, onInsert }: Props<T>) {
  const access = useRoleAccess()
  const [zoom, setZoom] = useState(100)
  const scroll = useRef<HTMLDivElement>(null)
  const start = useRef<HTMLDivElement>(null)
  function centerStart() {
    if (!scroll.current || !start.current) return
    const viewport = scroll.current
    const origin = start.current.getBoundingClientRect()
    viewport.scrollLeft += origin.left + origin.width / 2 - viewport.getBoundingClientRect().left - viewport.clientWidth / 2
    viewport.scrollTop = 0
  }
  useLayoutEffect(() => { centerStart() }, [])
  const byId = new Map(nodes.map(step => [step.id, step]))
  const visited = new Set<string>()

  function connector(lane: Lane | null, before: string | null, label: string) {
    return <div className="flow-wire"><RoleButton shape="circle" size="small" aria-label={label}
      title={label} icon={<PlusOutlined />} onClick={() => onInsert({ lane, before })} /></div>
  }

  function sequence(ids: string[], lane: Lane | null, label: string) {
    const endsHere = !lane && byId.get(ids[ids.length - 1])?.type === 'end'
    return <div className="flow-path">
      {ids.map((id, index) => {
        const step = byId.get(id)
        if (!step) return <span key={id} className="flow-problem">此步骤已找不到，请重新选择分支去向</span>
        if (visited.has(id)) return <p key={id} className="flow-link">接到已有步骤「{step.name}」</p>
        visited.add(id)
        const cols = lanesOf(step)
        return <Fragment key={id}>
          {connector(lane, id, '在「' + step.name + '」前添加步骤')}
          <article className="flow-step" data-kind={step.type} data-selected={selectedId === id} aria-label={step.name}>
            <header>
              <span className="flow-kind">{kindIcon(step.type)} {typeName(step)}</span>
              {access.can() && <div className="flow-actions">
                <RoleButton type="text" size="small" title="上移" aria-label={'上移' + step.name} disabled={index === 0} icon={<ArrowUpOutlined />} onClick={() => onMove(lane, id, -1)} />
                <RoleButton type="text" size="small" title="下移" aria-label={'下移' + step.name} disabled={index === ids.length - 1} icon={<ArrowDownOutlined />} onClick={() => onMove(lane, id, 1)} />
                <RoleButton danger type="text" size="small" title="删除" aria-label={'删除' + step.name} icon={<DeleteOutlined />} onClick={() => onDelete(id)} />
              </div>}
            </header>
            <div className="flow-card-body">
              <strong>{step.name}</strong>
              {describe(step).map(line => <div key={line} className="flow-note">{line}</div>)}
            </div>
            {access.can() && <button type="button" className="flow-card-open" aria-label={'编辑' + step.name}
              title={'设置' + step.name} onClick={() => onEdit(step)} />}
          </article>
          {cols.length > 0 && <div className="flow-fork" data-legacy={legacy}>
            {cols.map((col, i) => {
              const title = typeof col.lane.key === 'number' ? '条件 ' + (i + 1) : col.lane.key === 'true' ? '满足条件' : '其他情况'
              return <section key={col.lane.key} className="flow-lane" aria-label={step.name + ' · ' + title}>
                <div className="flow-lane-head"><strong>{title}</strong>
                  {col.label !== title && <span>{conditionLabel(col.label)}</span>}</div>
                {legacy
                  ? <p className="flow-link">{col.ids.length ? '跳到「' + (byId.get(col.ids[0])?.name ?? '未找到的步骤') + '」' : '结束办理'}</p>
                  : sequence(col.ids, col.lane, step.name + '的' + title)}
              </section>
            })}
          </div>}
        </Fragment>
      })}
      {!endsHere && connector(lane, null, '在' + label + '末尾添加步骤')}
    </div>
  }

  const main = legacy ? nodes.map(n => n.id) : mainSteps(nodes)
  const hasEndStep = byId.get(main[main.length - 1])?.type === 'end'
  const diagram = sequence(main, null, '主流程')
  const detached = nodes.filter(step => !visited.has(step.id))
  return <section className="approval-canvas" aria-label="审批流程画布">
    <div className="flow-bar"><strong><ApartmentOutlined /> 流程图</strong>
      {!access.can() && <span className="flow-note">仅供查看审批步骤</span>}
      <div className="flow-zoom" aria-label="画布大小">
        <button type="button" title="回到发起位置" aria-label="回到发起位置" onClick={centerStart}><AimOutlined /></button>
        <button type="button" disabled={zoom <= 50} aria-label="缩小画布" onClick={() => setZoom(zoom - 25)}>−</button>
        <button type="button" title="恢复原大小" onClick={() => setZoom(100)}>{zoom}%</button>
        <button type="button" disabled={zoom >= 150} aria-label="放大画布" onClick={() => setZoom(zoom + 25)}>＋</button>
      </div>
    </div>
    <div ref={scroll} className="flow-scroll" tabIndex={0} aria-label="流程图，可横向滚动">
      <div className="flow-paper" style={{ zoom: zoom / 100 }}>
        <div ref={start} className="flow-terminal flow-start"><UserOutlined /> 发起申请</div>{diagram}{!hasEndStep && <div className="flow-terminal"><CheckCircleOutlined /> 流程结束</div>}
        {detached.length > 0 && <aside className="flow-problem">以下步骤的连线需要核对：
          {detached.map(step => <div key={step.id}>{step.name} <RoleButton size="small" onClick={() => onEdit(step)}>编辑</RoleButton></div>)}
        </aside>}
      </div>
    </div>
  </section>
}
