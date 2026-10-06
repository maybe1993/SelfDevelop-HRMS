/**
 * 培训管理 API（契约对齐 app/api/training.py）。
 */

import { api } from './client'

export interface TrainingCourse {
  id: number
  code: string
  name: string
  category: string
  duration_hours: string
  status: string
  description: string | null
}

export interface TrainingPlan {
  id: number
  course_id: number
  title: string
  training_date: string
  location: string | null
  capacity: number
  status: string
}

export interface TrainingEnrollment {
  enrollment_id: number
  employee_id: number
  employee_no: string
  employee_name: string
  status: string
  score: number | null
}

export interface ExamQuestionItem {
  id: number
  course_id: number | null
  question_type: string
  stem: string
  options: string[] | null
  difficulty: number
}

export interface GeneratedPaper {
  paper_id: number
  seed: number
  question_count: number
  question_ids: number[]
  message: string
}

export const trainingApi = {
  listCourses: () => api.get<TrainingCourse[]>('/v1/training/courses'),
  createCourse: (body: {
    code: string
    name: string
    category?: string
    description?: string
    duration_hours?: number
  }) => api.post<{ course_id: number; message: string }>('/v1/training/courses', body),
  publishCourse: (courseId: number) =>
    api.post<{ message: string; idempotent: boolean }>(
      `/v1/training/courses/${courseId}/publish`,
    ),

  createPlan: (body: {
    course_id: number
    title: string
    training_date: string
    location?: string
    capacity?: number
  }) => api.post<{ plan_id: number; message: string }>('/v1/training/plans', body),
  publishPlan: (planId: number) =>
    api.post<{ message: string; idempotent: boolean }>(
      `/v1/training/plans/${planId}/publish`,
    ),
  enroll: (planId: number, employeeId: number) =>
    api.post<{ enrollment_id: number; message: string; idempotent?: boolean }>(
      `/v1/training/plans/${planId}/enroll?employee_id=${employeeId}`,
    ),
  listEnrollments: (planId: number) =>
    api.get<TrainingEnrollment[]>(`/v1/training/plans/${planId}/enrollments`),
  recordResult: (enrollmentId: number, status: string, score?: number) => {
    const qs = score !== undefined ? `&score=${score}` : ''
    return api.post<{ message: string }>(
      `/v1/training/enrollments/${enrollmentId}/record?status=${status}${qs}`,
    )
  },

  createQuestion: (body: {
    course_id?: number | null
    question_type: string
    stem: string
    options?: string[]
    answer: string
    difficulty: number
  }) => api.post<{ question_id: number; message: string }>('/v1/training/questions', body),
  listQuestions: (courseId?: number) => {
    const qs = courseId ? `?course_id=${courseId}` : ''
    return api.get<ExamQuestionItem[]>(`/v1/training/questions${qs}`)
  },

  generatePaper: (body: {
    course_id: number
    title: string
    quotas: Record<string, Record<string, number>>
    seed?: number
  }) => api.post<GeneratedPaper>('/v1/training/papers/generate', body),
  getPaper: (paperId: number) =>
    api.get<{
      paper_id: number
      title: string
      seed: number
      question_count: number
      questions: ExamQuestionItem[]
    }>(`/v1/training/papers/${paperId}`),
}

export const QUESTION_TYPE_LABEL: Record<string, string> = {
  single: '单选题',
  multi: '多选题',
  true_false: '判断题',
}

export const ENROLL_STATUS_LABEL: Record<string, { text: string; color: string }> = {
  enrolled: { text: '已报名', color: 'blue' },
  attended: { text: '已出勤', color: 'cyan' },
  completed: { text: '已完成', color: 'green' },
  absent: { text: '缺勤', color: 'red' },
}
