import { describe, it, expect, vi } from 'vitest'
import { newRequestId } from '../utils/request-id'
describe('申请标识', () => {
  it('没有randomUUID的HTTP环境仍可生成不同的UUID', () => {
    let sequence = 0
    vi.stubGlobal('crypto', {
      getRandomValues: (a: Uint8Array) => {
        for (let i = 0; i < a.length; i++) a[i] = (sequence + i) % 256
        sequence++
        return a
      },
    })
    try {
      const ids = Array.from({ length: 50 }, () => newRequestId())
      expect(new Set(ids).size).toBe(50)
      for (const id of ids) expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
    } finally { vi.unstubAllGlobals() }
  })
})
