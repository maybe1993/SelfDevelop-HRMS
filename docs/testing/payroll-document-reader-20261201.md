# 工资Excel和CSV原文件读取准备

基于 `05897cb` 的独立分支，只补文件读取及其回归材料。本批不修改0059、角色接口、原工资、原税费、来源确认和保存规则。未运行本地或服务器代码、构建、测试或Safari。

## 调用方式

`app.services.payroll_document_reader.inspect_document(filename: str, content: bytes)` 只接原字节，返回可JSON化摘要：`format` 为 `xlsx`、`xls` 或 `csv`，含原字节大小、SHA256、工作表顺序/名称/隐藏状态、实际非空数据范围、非空行/单元格数、公式数、合并区域、格式和核对状态。不会把姓名、工资内容写入摘要单元格清单或日志；工作表原名称仍保留供定位，调用端应按工资权限保护整个返回值。

非空范围按实际有内容的单元格核对，不采用Excel声明的最大行列。0、False、空白字符和无缓存公式保留；仅有格式的空格不算有数据。隐藏表同样列出，图表/宏等非普通数据表标记 `UNSUPPORTED_SHEET`，不能当空工资表采用。原文件、读取顺序和原位置不改。

`read_document_rows(filename, content, *, sheet_index, start_row, end_row, encoding=None)` 使用摘要里的0起工作表序号和1起原行号，范围包含两端，每次最多500行；空行保留，返回每格原坐标、类型和原值。CSV的原行号是CSV记录序号，另外返回 `line_start/line_end` 指明带换行字段实际占据的物理行；不把字段中的换行错算为另一员工。按行读取每次重新解析相同原字节，返回原SHA供后续调用核对，不从另一文件套用位置。

所有值均为未核对，`verified=False`；全文件和工作表均 `review_status=NEEDS_REVIEW`、`layout_status=UNMAPPED`、`employee_scope=None`、`scope_complete=False`。这里的 `READABLE` 只表示能够读取，不表示可信工资或全员资料。后续服务须明确核对表头、人员、月份、项目和完整原范围，不能从文件行数自行补齐工资。

## 格式与公式

- `.xlsx`：按标准OOXML关系和实际单元格读取，保留数字原十进制字符串、日期类型和原格式；长编号不转数字，精度不经float改写。公式保留原文、属性和单独的缓存，`value=None`、`formula_evaluated=False`，不计算、不访问外链。
- `.xls`：读取普通BIFF5/8的OLE工作簿、原格式/类型、日期和隐藏表。通过只读BIFF记录位置识别公式，包括缓存为空的公式；不反编译或执行公式token，`formula=None`、`value=None`，缓存单列且记录原公式记录摘要。需要公式原文时仍须核对原Excel，不能把缓存当确定工资。更旧版本明确提示另存为普通.xlsx，原文件保留。
- CSV：UTF-8（含BOM）、有BOM的UTF-16、GB18030（包含常用GBK）和Big5。中文旧编码即使能解码仍显示待核对，提供候选编码；按行读取可明确选择候选中的编码。逗号、分号、制表符用于分隔识别，不推断工资表头；所有字段保留文本、前导0、长编号、原小数和空行。`= + - @` 开头标作类似公式的文字，不执行；负数仍保留原文，不能据此自动认定是公式或工资扣款。

## 原件和边界

存储层另行原样保存bytes、负责20MiB上传上限与下载前原件核对；本模块不访问传入filename路径、不写公共目录、不解压落盘、不执行宏。扩展名与实际内容不符、损坏、保护文件及无法完整读取时报通俗中文ValueError，不返回部分成功。组件缺失给明确RuntimeError，不能冒充原件损坏。第三方异常原文不转发，以免包含原单元格内容。

解析资源限制为解压后96MiB、100000个单元格/相关记录及256张表，超过则整份提示拆分重试，不静默截断。`.xlsx` 带宏或外部工作表关系拒绝；`.xls` 宏工作表只列类型、不执行。未纳入支持的是加密文件、更早BIFF、xlsb和任意其他报表格式，不能通过改扩展名绕过。

## 服务器依赖与待跑材料

现有后台没有Excel读取库。本分支不改共享 `requirements.txt` / `constraints.txt`，由主任务在服务器安装核对后统一更新：

| 包 | 版本 | 用途 |
| --- | --- | --- |
| openpyxl | 3.1.5 | 读取xlsx类型和原格式 |
| et_xmlfile | 2.0.0 | openpyxl的配套依赖，建议同时固定 |
| xlrd | 2.0.2 | 读取xls原数据和格式 |
| olefile | 0.47 | 只读访问xls的OLE Workbook流 |
| defusedxml | 0.7.1 | 拒绝XML外部实体等不安全结构 |
| xlwt | 1.3.0 | 仅测试生成合成的真实OLE/BIFF8 .xls原件，应用不引用 |

读取参数依据：[openpyxl读取说明](https://openpyxl.readthedocs.io/en/stable/api/openpyxl.reader.excel.html)、[xlrd公开接口](https://xlrd.readthedocs.io/en/latest/api.html)、[olefile只读接口](https://olefile.readthedocs.io/en/latest/olefile.html)。公式记录和工作表位置依据：[Microsoft Formula](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/8e3c6978-6c9f-4915-a826-07613204b244)、[Microsoft BoundSheet8](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/b9ec509a-235d-424e-871d-f8e721106501)。

新增 `tests/test_payroll_document_reader.py`，覆盖合成真实xlsx/OLE-xls、虚大声明范围、隐藏表/行列、格式空格、跨行CSV、长编号、0和False、日期、精确小数、公式/空缓存、中文编码、分隔符、未知布局、错误格式、损坏、外链/宏/XML实体/巨型合并区域、原字节保持和不落盘/不输出工资内容。本批只有静态检查，无实际通过结论；由主任务统一安排服务器两种设置验证。文件存储、可信来源核对、角色和上传/下载接口仍按完整范围后续衔接，不因读取层完成而关闭PAY-02。
