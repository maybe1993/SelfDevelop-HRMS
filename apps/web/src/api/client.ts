/**
 * 后端 API 客户端。
 *
 * 关键约定（见 docs/design/frontend-page-design.md）：
 * 1. CSRF 双提交：自动从 cookie 读取 csrf_token 并放入请求头
 * 2. 错误文案统一处理：把后端 code 映射为可读中文，绝不直接抛"系统异常"
 * 3. 会话失效（401）统一跳转登录，而不是各处自行判断
 * 4. 敏感数据不由前端持久化（不写 localStorage）
 */

import { errorText } from '../utils/user-text'

export interface ApiErrorBody {
  code: string
  message: string
  permission?: string
  errors?: { field: string; message: string }[]
}

export class ApiError extends Error {
  status: number
  code: string
  fieldErrors: Record<string, string>
  rawMessage: string

  constructor(status: number, body: ApiErrorBody) {
    super(errorText(status, body.message))
    this.rawMessage = body.message || ''
    this.status = status
    this.code = body.code || 'UNKNOWN'
    this.fieldErrors = {}
    for (const e of Array.isArray(body.errors) ? body.errors : []) {
      this.fieldErrors[e.field] = errorText(status, e.message)
    }
  }
}

export function isWriteResultUnconfirmed(error: unknown): boolean {
  return error instanceof ApiError &&
    (error.status === 0 || error.status === 408 || error.status >= 500 || error.code === 'INCOMPLETE_RESPONSE')
}

/** 读取 CSRF cookie（非 HttpOnly，供双提交）。 */
export function getCookie(name: string): string | null {
  const match = document.cookie.match(new RegExp(`(^|;\\s*)${name}=([^;]*)`))
  return match ? decodeURIComponent(match[2]) : null
}

const BASE = '/api'

type Listener = () => void
const unauthorizedListeners = new Set<Listener>()
const passwordRequiredListeners = new Set<Listener>()
export function onPasswordChangeRequired(fn: Listener): () => void {
  passwordRequiredListeners.add(fn)
  return () => passwordRequiredListeners.delete(fn)
}

/** 会话失效时通知（由路由层注册跳转登录）。 */
export function onUnauthorized(fn: Listener): () => void {
  unauthorizedListeners.add(fn)
  return () => unauthorizedListeners.delete(fn)
}

// 同一浏览器的标签页共享登录。只在当前页面内比较每次登录更新的标记，不写入持久存储。
let pageSession: { token: string | null } | undefined

function sessionMatchesPage() {
  if (!pageSession || pageSession.token === getCookie('csrf_token')) return true
  unauthorizedListeners.forEach(fn => fn())
  return false
}

export function watchPageSession(): () => void {
  const page = { token: getCookie('csrf_token') }
  pageSession = page
  const check = () => { if (pageSession === page) sessionMatchesPage() }
  window.addEventListener('focus', check)
  window.addEventListener('pageshow', check)
  document.addEventListener('visibilitychange', check)
  return () => {
    if (pageSession === page) pageSession = undefined
    window.removeEventListener('focus', check)
    window.removeEventListener('pageshow', check)
    document.removeEventListener('visibilitychange', check)
  }
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  options: { skipCsrf?: boolean; formData?: FormData; download?: boolean } = {}
): Promise<T> {
  const loggingIn = path === '/v1/auth/login'
  const endsSession = path === '/v1/auth/logout' || path === '/v1/auth/change-password'
  const token = getCookie('csrf_token')
  const changed = () => new ApiError(409, {
    code: 'LOGIN_CHANGED', message: '登录账号已变更，请刷新页面并核对当前账号。',
  })
  if (!loggingIn && !sessionMatchesPage()) throw changed()
  // 旧账号迟到的结果不得显示，也不能让新账号退出或被要求改密。
  const checkReply = () => {
    if (loggingIn || token === getCookie('csrf_token')) return
    sessionMatchesPage()
    throw changed()
  }
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'

  // 非 GET 才需要 CSRF；登录接口由后端豁免
  if (method !== 'GET' && !options.skipCsrf) {
    if (token) headers['X-CSRF-Token'] = token
  }

  const unconfirmedWrite = '暂时无法确认操作结果。请先刷新并查看记录，确认操作尚未完成后再试。'
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, {
    method,
    headers,
    // 会话走 Cookie
    credentials: 'same-origin',
    body: options.formData ?? (body === undefined ? undefined : JSON.stringify(body)),
    ...(options.formData || options.download ? { cache: 'no-store' as const } : {}),
    })
  } catch {
    throw new ApiError(0, { code: 'NETWORK_UNAVAILABLE', message: method === 'GET' ? '' : unconfirmedWrite })
  }

  if (!endsSession || !response.ok) checkReply()
  if (response.status === 401 && !loggingIn) {
    unauthorizedListeners.forEach((fn) => fn())
    throw new ApiError(401, {
      code: 'UNAUTHENTICATED',
      message: '登录状态已失效，请重新登录',
    })
  }

  if (!response.ok) {
    let payload: ApiErrorBody = { code: 'UNKNOWN', message: '请求失败，请稍后重试' }
    try {
      const parsed = await response.json()
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) payload = parsed
    } catch {
      // 非 JSON 响应（如网关 502 HTML）：给出可行动提示而非"系统异常"
      if (response.status === 502 || response.status === 503 || response.status === 504) {
        payload = {
          code: 'SERVICE_UNAVAILABLE',
          message: '服务暂时不可用，请刷新页面重试。若持续失败请联系管理员。',
        }
      }
    }
    checkReply()
    if (payload.code === 'PASSWORD_CHANGE_REQUIRED') passwordRequiredListeners.forEach((fn) => fn())
    // 后端返回的 code 优先：给可读文案，前端不显示裸 code
    if (payload.code === 'CSRF_FORBIDDEN' || payload.code === 'CSRF_INVALID') {
      payload = { ...payload, message: '安全校验未通过，请刷新页面后重试' }
    } else if (payload.code === 'CSRF_TOKEN_MISMATCH') {
      payload = { ...payload, message: '页面会话已过期，请刷新页面后重试' }
    }
    throw new ApiError(response.status, payload)
  }

  if (response.status === 204) return undefined as T
  let result: T
  try {
    result = options.download
      ? { blob: await response.blob(), contentType: response.headers.get('Content-Type') ?? '',
          disposition: response.headers.get('Content-Disposition') ?? '' } as unknown as T
      : await response.json() as T
  } catch {
    const message = method === 'GET' ? '没有收到完整内容，请刷新后再试。' : unconfirmedWrite
    throw new ApiError(response.status, { code: 'INCOMPLETE_RESPONSE', message })
  }
  if (!endsSession) checkReply()
  return result
}

export interface DownloadResponse { blob: Blob; contentType: string; disposition: string }

export const api = {
  get: <T>(path: string) => request<T>('GET', path),
  post: <T>(path: string, body?: unknown, opts?: { skipCsrf?: boolean }) =>
    request<T>('POST', path, body, opts),
  put: <T>(path: string, body?: unknown) => request<T>('PUT', path, body),
  patch: <T>(path: string, body?: unknown) => request<T>('PATCH', path, body),
  delete: <T>(path: string) => request<T>('DELETE', path),
  // 文件只走相同会话和错误处理；multipart边界由浏览器填写。
  upload: <T>(path: string, formData: FormData) => request<T>('POST', path, undefined, { formData }),
  postDownload: (path: string, body?: unknown) => request<DownloadResponse>('POST', path, body, { download: true }),
  download: (path: string) => request<DownloadResponse>('GET', path, undefined, { download: true }),
}

/* ---------------- 认证 ---------------- */

export interface LoginResult {
  message: string
  must_change_password: boolean
  csrf_token: string
  user: { id: number; username: string; employee_id: number | null }
}

export interface CurrentUser {
  field_visibility?: Record<string, Record<string, 'hidden' | 'masked' | 'visible'>>
  is_super?: boolean
  data_scope_unrestricted?: boolean
  must_change_password?: boolean
  user_id: number
  username: string
  employee_id: number | null
  permissions: string[]
  roles: string[]
}

export interface PasswordPolicy {
  enabled: boolean
  min_length: number
  min_types: number
  version: number
}

export const authApi = {
  /** 登录。skipCsrf：此时还没有 csrf_token cookie。 */
  login: (username: string, password: string) =>
    api.post<LoginResult>('/v1/auth/login', { username, password }, { skipCsrf: true }),
  logout: () => api.post<{ message: string }>('/v1/auth/logout'),
  me: () => api.get<CurrentUser>('/v1/auth/me'),
  passwordPolicy: () => api.get<PasswordPolicy>('/v1/auth/password-policy'),
  changePassword: (old_password: string, new_password: string) =>
    api.post<{ message: string }>('/v1/auth/change-password', { old_password, new_password }),
}

/* ---------------- 组织架构 ---------------- */

export interface Department {
  leader_id?: number | null
  leader_name?: string | null
  has_leader?: boolean
  leader_can_receive?: boolean | null
  id: number
  code: string
  name: string
  parent_id: number | null
  level: number
  status: string
  sort_no: number
}

export interface Employee {
  id: number
  employee_no: string
  name: string
  department_id: number | null
  position_id: number | null
  manager_id: number | null
  status: string
  hire_date: string | null
  /** 无权限查看金额时后端返回 '***' */
  base_salary?: number | string
}

export interface Page<T> {
  total: number
  items: T[]
}

export const orgApi = {
  setDepartmentLeader: (id: number, leader: number | null, previous: number | null) =>
    api.patch<{ message: string }>(`/v1/departments/${id}/leader`, { leader_employee_id: leader, expected_leader_id: previous }),
  listDepartments: () => api.get<Department[]>('/v1/departments'),
  createDepartment: (body: { code: string; name: string; parent_id?: number | null }) =>
    api.post<Department>('/v1/departments', body),
  updateDepartment: (
    id: number,
    body: { name?: string; parent_id?: number | null; status?: string },
  ) => api.patch<Department>(`/v1/departments/${id}`, body),
  listEmployees: (params: {
    keyword?: string
    department_id?: number
    status?: string
    page?: number
    page_size?: number
  }) => {
    const qs = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    }
    return api.get<Page<Employee>>(`/v1/employees?${qs.toString()}`)
  },
  getEmployee: (id: number) => api.get<Employee>(`/v1/employees/${id}`),
}
