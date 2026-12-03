import { api } from './client'

export interface LearningTask {
  enrollment_id: number
  plan_title: string
  assigned_on: string
  due_on: string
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
}

export interface LearningProgress {
  completed: boolean
  exam_required: boolean
  exam_attempted: boolean | null
  exam_passed: boolean | null
  target_minutes: number
  effective_minutes: number
}

export type LearningDetail =
  | { assignment: null; plan_status: string }
  | {
      assignment: LearningAssignment
      plan_title: string
      training_date: string
      plan_status: string
      progress: LearningProgress
      records: LearningRecord[]
      materials: CourseResource[]
      check_in: { attendance_on: string; source: 'employee' | 'administrator' } | null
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
  courseResources: (courseId: number) => api.get<CourseResource[]>(resourcesPath(courseId)),
  addResource: (courseId: number, payload: { title: string; url: string }) =>
    api.post<CourseResource>(resourcesPath(courseId), payload),
}
