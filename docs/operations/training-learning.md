# 培训学习任务与绩效读取

培训管理员在现有计划的报名名单中选择员工分配学习任务，写入分配日、截止日期和目标学习分钟。同一报名只有一项明确分配的任务，原报名和原考试成绩保留。任务按分配时计划是否已关联试卷记录考试要求。

员工在培训工作台查看自己的任务和课件，可以按实际学习日期申报学习分钟。培训管理员复核后，有效分钟才进入培训记录。退回原因和历史申报保留，员工可以重新提交同日资料。一个任务的一天最多有一条待复核或已确认记录，重复提交相同内容返回原记录。签到和证书按业务确认的流程办理。

## 绩效读取契约

后台调用 `app.services.training_learning.training_learning_facts(db, employee_ids, start, end)` 前先应用当前角色的人员范围。参数 `start`、`end` 为上海当地日期，首尾均包含。年度读取可传该年 1 月 1 日至 12 月 31 日。员工编号去重后只返回此期间明确分配的任务，一条结果对应一个 `assignment_id`。期间没有任务时返回空，调用方可以免考核培训项。

| 字段 | 来源 |
| --- | --- |
| `employee_id`、`assignment_id`、`plan_id`、`assigned_on` | 绑定的正式报名和任务分配单。 |
| `completed` | 培训管理员确认完成的时间，以考核截止日回读。 |
| `exam_required` | 分配时已关联试卷。 |
| `exam_attempted`、`exam_passed` | 本人同计划自分配日至考核截止日的实际交卷。使用交卷时保留的及格线，取是否存在符合的结果。无需考试时两项为 `null`。 |
| `target_minutes` | 分配时登记的目标分钟。 |
| `effective_minutes` | 经培训管理员确认的学习分钟，学习日期及复核日期均须在截止日或此前。每项任务每天只计入一条已确认记录。 |

成绩、课时和签到分别留存。登录、打开课件、接到报名通知或仅提交学习分钟都会在对应入口显示，绩效只按上表读取事实。

## 独立组件嵌入

- 管理端报名详情使用 `TrainingLearningEnrollmentPanel({ enrollmentId })`，由现有 `RoleAccessProvider` 提供培训权限。
- 管理端课程详情使用 `TrainingLearningCourseResources({ courseId })`。
- 员工中心培训工作台使用 `TrainingLearningPortalPanel({ user })`。
