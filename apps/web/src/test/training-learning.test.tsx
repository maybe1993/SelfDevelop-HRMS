import { App, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import type { CurrentUser } from '../api/client'
import { trainingLearningApi, type LearningDetail, type LearningPlanPolicy } from '../api/training-learning'
import { RoleAccessProvider } from '../components/RoleAccess'
import {
  TrainingLearningCourseResources, TrainingLearningEnrollmentPanel, TrainingLearningPlanPolicyPanel, TrainingLearningPortalPanel,
} from '../components/TrainingLearningPanels'

const noPolicy: LearningPlanPolicy = {
  check_in_starts_at: null, check_in_ends_at: null, certificate_enabled: false,
  certificate_requires_minutes: false, certificate_requires_check_in: false, certificate_requires_exam: false,
}

const detail = (changes: Partial<LearningDetail> = {}): LearningDetail => ({
  assignment: null,
  plan_title: '合成培训计划',
  training_date: '2026-12-03',
  plan_status: 'published',
  policy: noPolicy,
  progress: null,
  records: [],
  materials: [],
  check_in: null,
  certificate: null,
  ...changes,
})

function account(permissions: string[]): CurrentUser {
  return { user_id: 1, employee_id: 1, username: '合成用户', roles: ['training'], permissions }
}

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('员工可为正式报名但未分配任务的计划本人签到并查阅证书', async () => {
  const settings = {
    ...noPolicy, check_in_starts_at: '2026-12-03T09:00:00+08:00', check_in_ends_at: '2026-12-03T10:00:00+08:00',
    certificate_enabled: true, certificate_requires_check_in: true,
  }
  const signed = detail({
    policy: settings,
    check_in: { source: 'employee', attendance_on: '2026-12-03', recorded_at: '2026-12-03T09:05:00+08:00' },
    certificate: {
      number: 'TRN-DEMO', training_title: '合成培训计划', employee_name: '合成用户', effective_minutes: 0,
      issued_at: '2026-12-03T09:05:00+08:00', issued_on: '2026-12-03',
    },
  })
  vi.spyOn(trainingLearningApi, 'ownTasks').mockResolvedValue([{
    enrollment_id: 9, plan_title: '合成培训计划', assigned_on: null, due_on: null, completed_at: null, plan_status: 'published',
  }])
  vi.spyOn(trainingLearningApi, 'ownDetail').mockResolvedValueOnce(detail({ policy: settings })).mockResolvedValue(signed)
  vi.spyOn(trainingLearningApi, 'checkIn').mockResolvedValue(signed)

  render(<ConfigProvider locale={zhCN}><App>
    <TrainingLearningPortalPanel user={account(['portal:access'])} />
  </App></ConfigProvider>)
  fireEvent.click(await screen.findByRole('button', { name: '本人签到' }))
  expect(await screen.findByText('TRN-DEMO')).toBeInTheDocument()
  expect(trainingLearningApi.checkIn).toHaveBeenCalledWith(9)
  expect(screen.queryByRole('button', { name: '本人签到' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '提交学习记录' })).not.toBeInTheDocument()
})

it('只读培训管理员看得到补登操作人和理由，没有写入入口', async () => {
  vi.spyOn(trainingLearningApi, 'adminDetail').mockResolvedValue(detail({
    check_in: {
      source: 'administrator', attendance_on: '2026-12-03', recorded_at: '2026-12-04T10:00:00+08:00',
      note: '核对签到表', recorded_by: '合成操作人',
    },
  }))
  render(<ConfigProvider locale={zhCN}>
    <RoleAccessProvider user={account(['training:read'])} permission="training:write" read="training:read">
      <TrainingLearningEnrollmentPanel enrollmentId={9} />
    </RoleAccessProvider>
  </ConfigProvider>)
  expect(await screen.findByText('核对签到表')).toBeInTheDocument()
  expect(screen.getByText('合成操作人')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '补登签到' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '分配学习任务' })).not.toBeInTheDocument()
})

it('计划只勾选考试通过发证时，按所选条件提交且不捏造签到时段', async () => {
  vi.spyOn(trainingLearningApi, 'planPolicy').mockResolvedValue({ ...noPolicy, can_configure: true })
  vi.spyOn(trainingLearningApi, 'savePlanPolicy').mockResolvedValue({
    ...noPolicy, certificate_enabled: true, certificate_requires_exam: true, can_configure: true,
  })
  render(<ConfigProvider locale={zhCN}>
    <RoleAccessProvider user={account(['training:read', 'training:write'])} permission="training:write" read="training:read">
      <TrainingLearningPlanPolicyPanel planId={7} />
    </RoleAccessProvider>
  </ConfigProvider>)
  fireEvent.click(await screen.findByRole('checkbox', { name: '达到所选条件后自动发证' }))
  fireEvent.click(screen.getByRole('checkbox', { name: '已通过本计划考试' }))
  fireEvent.click(screen.getByRole('button', { name: '保存签到与发证设置' }))
  await waitFor(() => expect(trainingLearningApi.savePlanPolicy).toHaveBeenCalledWith(7, {
    ...noPolicy, certificate_enabled: true, certificate_requires_exam: true,
  }))
})

it('只读培训账号能下载已有课件，不能上传、改名或撤下', async () => {
  vi.spyOn(trainingLearningApi, 'courseResources').mockResolvedValue([{
    id: 1, course_id: 4, title: '课前阅读', filename: '说明.pdf', url: '/api/v1/training/courses/4/learning-resources/1/file',
  }])
  render(<RoleAccessProvider user={account(['training:read'])} permission="training:write" read="training:read">
    <TrainingLearningCourseResources courseId={4} />
  </RoleAccessProvider>)
  expect(await screen.findByRole('link', { name: /课前阅读/ })).toHaveAttribute('download', '说明.pdf')
  expect(screen.queryByText('上传文件')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /改\s*名/ })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /撤\s*下/ })).not.toBeInTheDocument()
})

it('培训管理员选定课件并填写名称后才能上传', async () => {
  vi.spyOn(trainingLearningApi, 'courseResources').mockResolvedValue([])
  const upload = vi.spyOn(trainingLearningApi, 'uploadResource').mockResolvedValue({
    id: 3, course_id: 4, title: '读前须知', filename: '课程.txt', url: '/api/v1/training/courses/4/learning-resources/3/file',
  })
  render(<RoleAccessProvider user={account(['training:read', 'training:write'])} permission="training:write" read="training:read">
    <TrainingLearningCourseResources courseId={4} />
  </RoleAccessProvider>)
  fireEvent.click(await screen.findByRole('radio', { name: '上传文件' }))
  fireEvent.change(screen.getByLabelText('课件名称'), { target: { value: '读前须知' } })
  const file = new File(['学习资料'], '课程.txt', { type: 'text/plain' })
  fireEvent.change(screen.getByLabelText('选择课件文件'), { target: { files: [file] } })
  fireEvent.click(screen.getByRole('button', { name: '添加课件' }))
  await waitFor(() => expect(upload).toHaveBeenCalledWith(4, '读前须知', file), { timeout: 15000 })
})
