# W18 考勤设置实测验证计划与用例

> 日期：2026-10-09 ｜ 环境：http://47.103.70.98:8080（生产容器，测试数据隔离）
> 依据：commit fdb6039（迁移 0016）+ 实读代码（attendance_rules.py / attendance_calc.py / scheduling.py / attendance_settings.py）
> 目标：用**真实数据操作**验证 W18 考勤设置已实现——每条用例给出输入数据、期望值、实际值、结论；区分「计算联动」与「配置持久化」两类，不混淆、不虚报。

## 0. 系统现状（盘点于 2026-10-09）

| 项 | 现状 |
|---|---|
| 班次 | STD 标准班 09:00-18:00（午休 12:00-13:00，容忍迟到/早退各 10 分钟）；NIGHT13 夜班 22:00-06:00（end_day_offset=1 跨日） |
| 员工 | TEST001 测试员工（id=1，无任何打卡记录）※ 测试主角；E001 张伟/E002 李娜（有 10 月真实打卡 68 条）※ 员工端验证用 |
| 日历 | holiday_calendar 已有 2026-10-01/02/03 国庆(holiday)、10-10 周六调休补班(workday) |
| W18 演示数据 | 综合工时「W18测试综合工时」（3月/固定540h）、公出规则「W18测试外出规则」（步长30分）、打卡地点方案、周期「自然月周期」、补卡规则、分组「总部标准组」 |
| 计算入口 | POST /api/v1/attendance/import/punches（打卡导入）→ POST /api/v1/attendance/recalc（重算）→ daily_attendance |

## 1. 两条验证线

**A 线（计算联动，数值断言）**：设置 → 引擎 → daily_attendance 数值逐字段比对。
**B 线（设置语义，行为断言）**：W18 新增设置项的 API 行为 + 前端渲染。

## 2. A 线用例（考勤计算，全部用 TEST001，窗口 2026-10 与 2026-11）

前提：TEST001 在 10/11 月无打卡、无请假（干净基线）；每次导入打卡后调用 recalc 重算该员工区间，再查 daily_attendance 断言。

| # | 用例 | 输入数据（打卡 punch_minute 相对当日 00:00） | 期望结果（daily_attendance 字段） | 验证的设置 |
|---|---|---|---|---|
| A1 | 标准出勤 | 10-26 周一 09:00(540)/18:00(1080) | standard=480, actual=480, late=0, OT三分=0 | 班次+午休扣除（540min 跨度−60min 午休） |
| A2 | 迟到容忍内 | 10-27 09:06(546)/18:00 | late=0（容忍 10 分钟） | 班次 late_tolerance_minutes=10 |
| A3 | 迟到超容忍 | 10-28 09:16(556)/18:00 | late=6（556−540−10） | 同上，边界外判定 |
| A4 | 早退容忍内 | 10-29 09:00/17:54(1074) | early=0 | early_tolerance_minutes=10 |
| A5 | 早退超容忍 | 10-30 09:00/17:44(1064) | early=6（1080−1064−10） | 同上 |
| A6 | 工作日加班（扣午休不封顶） | 11-02 周一 09:00/19:00(1140) | actual=540, workday_ot=60 | 午休扣除+超出标准计 OT |
| A7 | 缺上班卡 | 11-03 只打 18:00 下班卡 | missing_punch=1 且 absent=1（**引擎现状语义**，iHR360 语义为仅缺卡异常；如实记录） | 缺卡判定 |
| A8 | 全天旷工 | 11-04 无任何卡、无请假 | absent=1, actual=0 | 旷工判定 |
| A9 | 批准请假抵消旷工 | 11-05 sick 请假 1 天（数据准备：直接落 approved leave_record，审批流已 W16 独立验证）无打卡 | absent=0, leave_minutes=480 | 请假参与考勤 |
| A10 | 休息日加班 | 11-07 周六 10:00(600)/14:00(840) | restday_ot=240, actual=240 | 周末推断为 rest |
| A11 | 法定节假日加班 | 10-01 国庆 10:00/14:00 | holiday_ot=240 | holiday_calendar(kind=holiday) 优先于周末/班次 |
| A12 | 调休补班日按工作日 | 10-10 周六（补班 workday）09:00/18:00 | actual=480, OT三分=0（按工作日不记 OT） | holiday_calendar(kind=workday) |
| A13 | 跨日夜班 | 11-09 排班 NIGHT13，打 22:00(1320)/次日06:00(1800) | actual=480, late=0, early=0 | 跨日班次 end_day_offset=1 语义 |
| A14 | 加班费换算（纯函数层） | 用 A6 的 60min OT + TEST001 假定时薪 50.00 | workday OT 金额=60/60×1.5×50=75.00 | 1.5/2/3 倍率换算（容器内跑 overtime_hours） |
| A15 | 重算幂等 | A6 连续重算 2 次 | 数值不变（不累加） | ON CONFLICT 幂等 |

请假/日历辅助数据：11-05 请假（A9）为一次性数据，验证后删除；11 月不造节假日行（A10 用周末推断即可）。

## 3. B 线用例（W18 设置项语义）

| # | 用例 | 操作 | 期望 |
|---|---|---|---|
| B1 | 周期起止不可改（对标 iHR360） | PUT /attendance/settings/periods/1 改 start_day | 404 + 可读提示「起止时间不可修改」 |
| B2 | 周期锁定/解锁幂等 | lock×2 → unlock → GET | locked=true→true→false；消息正确 |
| B3 | 综合工时 CRUD 回读 | PUT 改 standard_hours=520 → GET | 回显 520.0；enable 端点幂等 |
| B4 | 公出规则字段回读 | PUT step_minutes=45 → GET | 回显 45 |
| B5 | 补卡规则新字段 | PUT monthly_limit=2, monthly_limit_start_day=26, deadline_mode=current_period, hint_mode/recent_days → GET | 全部回显 |
| B6 | 分组新字段（16 字段） | GET 现有分组 + PUT 补 timezone 等字段 → GET | 新字段持久化回显 |
| B7 | 打卡方式两类型 | 创建 kind=wifi 方案 → GET | 回显（location 方案 W18 已建） |
| B8 | 前端 10 Tab 渲染 | 浏览器 admin → /attendance/settings | 10 个 Tab 全渲染，含新「综合工时/公出规则」 |
| B9 | 前端周期锁定操作 | 浏览器点锁定 → 解锁 | 状态徽标/消息变化，列表刷新 |
| B10 | 考勤日报页展示 | 浏览器 admin → /attendance/records 查 TEST001 | A 线计算结果在页面可见（late=6 等） |
| B11 | 员工端我的考勤 | 浏览器 emp01（张伟）→ /portal 考勤 | 10 月汇总数值与后端 daily_attendance 一致（worked_days/late/OT） |

## 4. 已知边界（如实报告项）

1. **缺卡 vs 旷工**：引擎现状「只打一张卡」同时记 missing_punch + absent（代码 attendance_rules.py:197-252）；iHR360 语义缺卡不等旷工。用例 A7 记录现状。
2. **W18 新表（综合工时/公出）尚无计算消费者**：重算路径（scheduling.py:447-505）不读 comprehensive_hours_rule/outing_rule，为配置持久化层；报告中如实标注。
3. **周期排除员工**：exclude_employee_ids 落库但 recalc 未过滤（scheduling.py:441-444 仅 status!=left）；B 线不为其设数值用例，仅在报告边界节说明。
4. 测试窗口 11 月数据仅 TEST001；10 月节假日用例（A11/A12）重算会刷新 TEST001 的 10 月行（无卡→absent，幂等无净变化），不触碰张伟/李娜数据。

## 5. 执行方式

1. 准备脚本：容器内 Python（httpx ASGITransport 同源模式），base64 上传 docker cp 执行；断言逐条打印 PASS/FAIL。
2. 浏览器：Chrome 登录 admin + emp01 双账号（交付门槛）。
3. 收尾：删除一次性数据（A9 请假行、B7 WiFi 方案如无引用），导出结果表写入本目录 w18-attendance-settings-test-report.md。
