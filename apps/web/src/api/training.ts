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
  /** W13 反馈⑬：讲师与内容大纲 */
  lecturer?: string | null
  content_outline?: string | null
}

export interface TrainingPlan {
  id: number
  course_id: number
  title: string
  training_date: string
  location: string | null
  capacity: number
  approval_required: boolean
  status: string
}

/** W11：管理端计划列表行（带课程名与报名数） */
export interface TrainingPlanList {
  id: number
  course_id: number
  course_name: string
  /** W13 反馈⑫：计划包含的全部课程名 */
  courses?: string[]
  title: string
  training_date: string
  location: string | null
  capacity: number
  enrolled: number
  approval_required: boolean
  /** 只统计当前办理人可见人员，不能用于推算全计划剩余名额。 */
  reserved_count: number
  status: string
  /** W13 反馈⑫：挂接的考试试卷 */
  exam_paper_id?: number | null
  /** W14 反馈⑩：允许考试次数（0=不限） */
  passing_score?: number
  show_question_results?: boolean
  max_exam_attempts?: number
  /** W14：挂接试卷明细 */
  exam_paper?: { paper_id: number; paper_title: string; question_count: number } | null
}

export interface TrainingExamResult {
  attempt_id: number
  score: number
  correct_count: number
  total_questions: number
  passed: boolean | null
  passing_score: number | null
  question_results: { question_id: number; correct: boolean }[] | null
  submitted_at: string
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
  course_name?: string | null
  question_type: string
  stem: string
  options: string[] | null
  difficulty: number
  answer?: string
}

export interface GeneratedPaper {
  paper_id: number
  seed: number
  question_count: number
  question_ids: number[]
  message: string
}

/** W12 用户反馈④：试卷列表行 */
export interface PaperListItem {
  id: number
  title: string
  course_id: number
  course_name: string | null
  question_count: number
  seed: number
  /** W14 反馈⑧：manual 手动创建 / random 随机组卷（两者都可编辑） */
  source?: string
  created_at: string | null
}

export const trainingApi = {
  listCourses: () => api.get<TrainingCourse[]>('/v1/training/courses'),
  createCourse: (body: {
    code: string
    name: string
    category?: string
    description?: string
    duration_hours?: number
    lecturer?: string
    content_outline?: string
  }) => api.post<{ course_id: number; message: string }>('/v1/training/courses', body),
  publishCourse: (courseId: number) =>
    api.post<{ message: string; idempotent: boolean }>(
      `/v1/training/courses/${courseId}/publish`,
    ),
  /** W11：修改课程 */
  updateCourse: (
    courseId: number,
    body: {
      name?: string
      category?: string
      description?: string
      duration_hours?: number
      lecturer?: string
      content_outline?: string
    },
  ) => api.put<{ course_id: number; message: string }>(`/v1/training/courses/${courseId}`, body),
  /** W11：删除/归档课程 */
  deleteCourse: (courseId: number) =>
    api.delete<{ message: string }>(`/v1/training/courses/${courseId}`),

  createPlan: (body: {
    course_id: number
    course_ids?: number[]
    title: string
    training_date: string
    location?: string
    capacity?: number
    passing_score?: number
  show_question_results?: boolean
  max_exam_attempts?: number
    approval_required: boolean
  }) => api.post<{ plan_id: number; message: string }>('/v1/training/plans', body),
  /** W11：修改培训计划 */
  updatePlan: (
    planId: number,
    body: {
      title?: string
      training_date?: string
      location?: string
      capacity?: number
      passing_score?: number
  show_question_results?: boolean
  max_exam_attempts?: number
      approval_required: boolean
    },
  ) => api.put<{ plan_id: number; message: string }>(`/v1/training/plans/${planId}`, body),
  /** W11：删除/取消培训计划 */
  deletePlan: (planId: number) =>
    api.delete<{ message: string }>(`/v1/training/plans/${planId}`),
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
  examHistory: (id: number) => api.get<{ attempts: TrainingExamResult[]; exam_passed: boolean; attempts_left: number | null }>(
    `/v1/training/enrollments/${id}/exam-history`),
  addExamRetry: (id: number, attempt_id: number, reason: string) => api.post<{ message: string }>(
    `/v1/training/enrollments/${id}/exam-retry`, { attempt_id, reason }),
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
  /** W11：修改题目 */
  updateQuestion: (
    questionId: number,
    body: {
      course_id?: number | null
      question_type?: string
      stem?: string
      options?: string[]
      answer?: string
      difficulty?: number
    },
  ) => api.put<{ question_id: number; message: string }>(`/v1/training/questions/${questionId}`, body),
  /** W11：停用题目 */
  deleteQuestion: (questionId: number) =>
    api.delete<{ message: string }>(`/v1/training/questions/${questionId}`),
  listQuestions: (courseId?: number) => {
    const qs = courseId ? `?course_id=${courseId}` : ''
    return api.get<ExamQuestionItem[]>(`/v1/training/questions${qs}`)
  },

  /** W11：培训计划列表（管理端） */
  listPlans: () =>
    api.get<TrainingPlanList[]>('/v1/training/plans'),

  generatePaper: (body: {
    course_id: number
    title: string
    quotas: Record<string, Record<string, number>>
    seed?: number
  }) => api.post<GeneratedPaper>('/v1/training/papers/generate', body),
  /* W12 用户反馈④：试卷列表 */
  listPapers: () => api.get<PaperListItem[]>('/v1/training/papers'),

  /* ---- W14 反馈⑧：手动创建固定试卷 + 编辑试卷（题单/标题） ---- */
  createPaperManual: (body: { course_id: number; title: string; question_ids: number[] }) =>
    api.post<{ paper_id: number; question_count: number; message: string }>(
      '/v1/training/papers/manual', body,
    ),
  updatePaper: (paperId: number, body: { title?: string; question_ids?: number[] }) =>
    api.put<{ paper_id: number; question_count: number; message: string }>(
      `/v1/training/papers/${paperId}`, body,
    ),

  /* ---- W13 反馈⑫：计划挂接考试试卷 ---- */
  setPlanPaper: (planId: number, paperId: number) =>
    api.put<{ plan_id: number; paper_id: number; message: string }>(
      `/v1/training/plans/${planId}/paper`,
      { paper_id: paperId },
    ),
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
