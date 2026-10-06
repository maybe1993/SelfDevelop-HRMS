# 表达式引擎黄金用例（Golden Cases）

> **用途**：任何计算引擎（薪资公式、审批条件、考勤工时）改动后，
> 必须跑通本文件中的数值。**数值变了就是回归**，不论代码是否"看起来更合理"。
>
> **为什么存在**：W2 实测中，手写递归下降解析器连续出现 4 个缺陷
> （`or` 求值、`not` 优先级、运算符右结合、COALESCE 失效），
> **全部通过了语法检查与类型检查**。只有比对真实数值才能拦住它们。

---

## 1. 运算符优先级与结合性

| 表达式 | 期望 | 说明 |
|---|---|---|
| `2 + 3 * 4` | 14 | 乘法优先 |
| `(2 + 3) * 4` | 20 | 括号 |
| `100 - 10 - 5` | 85 | **左结合**（非 95） |
| `100 / 10 / 2` | 5 | **左结合**（非 20） |
| `21750 / 21.75 / 8` | 125.0000 | **左结合**（右结合会得 8000） |
| `5 > 3 and 2 < 4` | True | |
| `1 > 2 or 2 < 4` | True | **`or` 不得当 `and`** |
| `1 > 2 and 3 > 2` | False | |
| `not 1 > 2` | True | `not` 作用于整个比较式 |
| `not 5 > 3` | False | |

---

## 2. 薪资计算（用户确认口径）

### 2.1 时薪（21.75 月工作日，2026-10-06 起单基数）

```
输入：base_salary=21750, workdays=21.75, daily_hours=8
公式：ROUND(base_salary / workdays / daily_hours, 2)
期望：125.00
```

### 2.2 日薪

```
输入：base_salary=21750
公式：ROUND(base_salary / workdays, 2)
期望：1000.00
```

### 2.3 加班费（1.5 / 2 / 3 倍）

```
输入：ot_hours=8, hourly_rate=125, multiplier=1.5  → 1500.00
输入：ot_hours=8, hourly_rate=125, multiplier=2    → 2000.00
输入：ot_hours=8, hourly_rate=125, multiplier=3    → 3000.00
公式：ROUND(ot_hours * hourly_rate * multiplier, 2)
```

### 2.4 年薪折算日薪（逐人不同）

```
输入：annual_salary=240000, proration=0.5  → 459.77
输入：annual_salary=360000, proration=0.5  → 689.66
公式：ROUND(annual_salary * proration / 12 / workdays, 2)
两者必须不同——这是"年薪逐人可配"的验证点。
```

### 2.5 社保基数上下限

```
输入：declared=50000, si_min=4492, si_max=19827
公式：CLAMP(declared, si_min, si_max)
期望：19827

输入：declared=100    → 4492
输入：declared=10000  → 10000
```

---

## 3. 个税累计预扣（区间判断）

```
公式：
IF(cumulative_taxable <= 3000,  cumulative_taxable * 0.03,
IF(cumulative_taxable <= 12000, cumulative_taxable * 0.1 - 210,
IF(cumulative_taxable <= 25000, cumulative_taxable * 0.2 - 1410, 0)))

输入：10000  → 790.00
输入：3000   → 90.00
输入：20000  → 2590.00
```

---

## 4. 审批条件分支（W2）

| 表达式 | 变量 | 期望 |
|---|---|---|
| `leave_days > 3` | leave_days=5 | True（走高管节点） |
| `leave_days > 3` | leave_days=1 | False |
| `amount > 10000 and dept == "IT"` | 见用例 | 见用例 |
| `IF(leave_days > 3, "mgr", "hr")` | leave_days=5 | mgr |

---

## 5. 安全边界（必须抛错或 fail-closed）

| 输入 | 期望行为 |
|---|---|
| `__import__('os')` | 抛 ExpressionError |
| `eval('1')` | 抛 ExpressionError |
| `BADFUNC(1)` | 抛 ExpressionError（非白名单函数） |
| `1 / 0` | 抛 ExpressionError（**不得返回 0**，会算错工资） |
| `salary.__class__` | 抛 ExpressionError |
| `1;2` / `` 1+`x` `` | 抛 ExpressionError |
| 长度 > 2000 | 抛 ExpressionError |
| 嵌套 > 20 层 | 抛 ExpressionError |

### fail-closed（条件求值）

以下表达式求值失败时，条件必须为 **False**（不得放行审批）：

```
undefined_var > 1
1 / 0 > 1
BADFUNC(1)
1 +
```

---

## 6. 执行方式

```bash
# 服务器容器内（项目要求：测试在服务器跑）
cd /opt/hrms
bash infra/scripts/run-tests.sh

# 单独跑黄金用例
docker compose -f infra/docker-compose.yml --env-file .env run --rm \
  --entrypoint pytest hrms-api:latest /app/tests/test_expr.py -q
```

**通过标准**：全部通过，且 §1–§3 的数值**逐一比对**，不得只看"测试通过"四个字。