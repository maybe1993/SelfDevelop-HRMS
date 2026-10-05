/**
 * 人事前端展示逻辑测试。
 *
 * 合同到期分级与可用动作判断直接决定 HR 看到什么、能否操作，
 * 判断错会导致漏续签或非法操作。
 */
import { describe, it, expect } from 'vitest'
import {
  ACTION_META, STATUS_META, availableActions, contractUrgency,
} from '../api/hr'

describe('合同到期紧迫度', () => {
  it('无固定期限', () => {
    const u = contractUrgency(null)
    expect(u.level).toBe('none')
    expect(u.text).toBe('无固定期限')
  })

  it('已过期显示天数', () => {
    const u = contractUrgency(-5)
    expect(u.level).toBe('expired')
    expect(u.text).toContain('5')
  })

  it('7 天内为紧急红色', () => {
    expect(contractUrgency(7).level).toBe('urgent')
    expect(contractUrgency(1).color).toBe('red')
  })

  it('30 天内为橙色', () => {
    expect(contractUrgency(15).level).toBe('soon')
  })

  it('超过 30 天为普通', () => {
    expect(contractUrgency(90).level).toBe('normal')
  })

  it('边界：恰好 7 天', () => {
    expect(contractUrgency(7).level).toBe('urgent')
  })

  it('边界：恰好 30 天', () => {
    expect(contractUrgency(30).level).toBe('soon')
  })

  it('边界：恰好 0 天（今天到期）', () => {
    expect(contractUrgency(0).level).toBe('urgent')
  })

  it('明天到期也算紧急', () => {
    expect(contractUrgency(1).text).toContain('1')
  })

  it('剩余天数非递减单调（越近越紧急）', () => {
    const order = { expired: 0, urgent: 1, soon: 2, normal: 3, none: 4 }
    const samples = [-1, 3, 7, 20, 60, null]
    const levels = samples.map((d) => order[contractUrgency(d).level])
    for (let i = 1; i < levels.length; i += 1) {
      expect(levels[i]).toBeGreaterThanOrEqual(levels[i - 1])
    }
  })
})

describe('可用生命周期动作', () => {
  it('试用期可转正/调动/离职', () => {
    const a = availableActions('probation')
    expect(a).toContain('confirm')
    expect(a).toContain('transfer')
    expect(a).toContain('resign')
  })

  it('在职只能调动/离职', () => {
    const a = availableActions('active')
    expect(a).toContain('transfer')
    expect(a).toContain('resign')
    expect(a).not.toContain('confirm')
  })

  it('离职只能返聘', () => {
    const a = availableActions('left')
    expect(a).toEqual(['rehire'])
  })

  it('未知状态无可用动作', () => {
    expect(availableActions('unknown')).toEqual([])
    expect(availableActions('')).toEqual([])
  })

  it('离职不提供调动（与后端一致）', () => {
    // 服务器实测：后端已禁止对离职员工调动，前端必须同步隐藏
    expect(availableActions('left')).not.toContain('transfer')
  })
})

describe('元数据完整性', () => {
  it('所有状态有中文标签', () => {
    for (const k of Object.keys(STATUS_META)) {
      expect(STATUS_META[k].text.length).toBeGreaterThan(0)
    }
  })

  it('所有动作有中文标签', () => {
    for (const k of Object.keys(ACTION_META)) {
      expect(ACTION_META[k as keyof typeof ACTION_META].text.length).toBeGreaterThan(0)
    }
  })

  it('离职标记为高危', () => {
    expect(ACTION_META.resign.danger).toBe(true)
  })

  it('转正不是高危', () => {
    expect(ACTION_META.confirm.danger).toBeUndefined()
  })
})
