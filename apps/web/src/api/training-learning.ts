import { api } from './client'

export interface LearningTask {
  enrollment_id: number
  plan_title: string
  assigned_on: string | null
  due_on: string | null
  completed_at: string | null
  plan_status: string
}

export interface LearningRecord {
  id: number
  study_on: string
  reported_minutes: number
  detail: string
  status: 'pending' | 'confirmed' | 'rejected'
  effective_minutes: number | null
  review_note: string | null
}

export interface CourseResource {
  id: number
  course_id: number
  title: string
  url: string
  filename?: string
}

export interface LearningAssignment {
  id: number
  assigned_on: string
  due_on: string
  requires_attendance: boolean
  completed_at: string | null
}

export interface LearningCertificate {
  number: string
  training_title: string
  employee_name: string
  effective_minutes: number
  issued_at: string
  issued_on: string
}

export interface LearningProgress {
  completed: boolean
  exam_required: boolean
  exam_attempted: boolean | null
  exam_passed: boolean | null
  target_minutes: number
  effective_minutes: number
}

export interface LearningPlanPolicy {
  check_in_starts_at: string | null
  check_in_ends_at: string | null
  certificate_enabled: boolean
  certificate_requires_minutes: boolean
  certificate_requires_check_in: boolean
  certificate_requires_exam: boolean
}

export interface LearningDetail {
  assignment: LearningAssignment | null
  plan_title: string
  training_date: string
  plan_status: string
  policy: LearningPlanPolicy
  progress: LearningProgress | null
  records: LearningRecord[]
  materials: CourseResource[]
  check_in: {
    attendance_on: string
    source: 'employee' | 'administrator'
    recorded_at: string
    note?: string
    recorded_by?: string
  } | null
  certificate: LearningCertificate | null
}

function adminPath(enrollmentId: number) {
  return `/v1/training/enrollments/${enrollmentId}/learning`
}

function ownPath(enrollmentId: number) {
  return `/v1/my/training/learning/${enrollmentId}`
}

function resourcesPath(courseId: number) {
  return `/v1/training/courses/${courseId}/learning-resources`
}

export const trainingLearningApi = {
  ownTasks: () => api.get<LearningTask[]>('/v1/my/training/learning'),
  ownDetail: (enrollmentId: number) => api.get<LearningDetail>(ownPath(enrollmentId)),
  adminDetail: (enrollmentId: number) => api.get<LearningDetail>(adminPath(enrollmentId)),
  assign: (enrollmentId: number, payload: { target_minutes: number; due_on: string; requires_attendance: boolean }) =>
    api.put<LearningDetail>(adminPath(enrollmentId), payload),
  report: (enrollmentId: number, payload: { study_on: string; minutes: number; detail: string }) =>
    api.post<LearningRecord>(`${ownPath(enrollmentId)}/records`, payload),
  review: (enrollmentId: number, recordId: number, payload: { effective_minutes: number | null; note: string }) =>
    api.post<LearningRecord>(`${adminPath(enrollmentId)}/records/${recordId}/review`, payload),
  complete: (enrollmentId: number) =>
    api.post<LearningDetail>(`${adminPath(enrollmentId)}/complete`),
  checkIn: (enrollmentId: number) =>
    api.post<LearningDetail>(`${ownPath(enrollmentId)}/check-in`),
  correctCheckIn: (enrollmentId: number, values: { attendance_on: string; note: string }) =>
    api.post<LearningDetail>(`${adminPath(enrollmentId)}/check-in-correction`, values),
  planPolicy: (planId: number) =>
    api.get<LearningPlanPolicy & { can_configure: boolean }>(`/v1/training/plans/${planId}/learning-policy`),
  savePlanPolicy: (planId: number, policy: LearningPlanPolicy) =>
    api.put<LearningPlanPolicy & { can_configure: boolean }>(`/v1/training/plans/${planId}/learning-policy`, policy),
  courseResources: (courseId: number) => api.get<CourseResource[]>(resourcesPath(courseId)),
  uploadResource: (courseId: number, title: string, file: File) => {
    const data = new FormData()
    data.append('title', title)
    data.append('file', file)
    return api.upload<CourseResource>(resourcesPath(courseId) + '/files', data)
  },
  renameResource: (courseId: number, id: number, title: string) =>
    api.patch<CourseResource>(resourcesPath(courseId) + '/' + id, { title }),
  withdrawResource: (courseId: number, id: number) =>
    api.delete<void>(resourcesPath(courseId) + '/' + id),
  addResource: (courseId: number, payload: { title: string; url: string }) =>
    api.post<CourseResource>(resourcesPath(courseId), payload),
}
