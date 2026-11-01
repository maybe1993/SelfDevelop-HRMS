"""当前发布版本实际接入的考勤能力；页面与系统提示共用，不参与算薪。"""
from copy import deepcopy


def _item(key, name, detail, *, partial=False):
    return {'key': key, 'name': name,
            'status': 'partial' if partial else 'storage_only',
            'label': '部分参与计算' if partial else '仅保存设置', 'detail': detail}


_ITEMS = [
    _item('shift', '班次', '固定班、休息班及有效的跨夜班段共用校验与计算时段。班次须当天开始、24小时内结束；弹性、不定时、可选打卡及其他日期归属暂不能保存、排班或计算。修改后需重算，旧结果不会自动改写。', partial=True),
    _item('holiday', '节假日性质', '具体日期的假日或补班性质已用于重算。工作日历自动排休和地区节假日同步尚未接入。', partial=True),
    _item('leaveType', '假别', '普通请假的时长、额度和部分申请限制已接入；证明、人员限制、到期和特殊来源等未支持的组合会暂停自动处理。带薪标记不代表已自动调整工资。', partial=True),
    _item('attendanceRule', '考勤参数', '这组参数尚未用于选择计算规则，保存后不会自动改变考勤或工资。'),
    _item('overtime', '加班规则', '时长、倍率、范围、补偿和生效日期等设置尚未接入日报重算。保存或设为启用不会让这些规则自动参与考勤、工资或调休计算。'),
    _item('calendar', '工作日历', '休息日、特殊日期和节假日同步设置尚未自动生成排班。所有员工每天仍需明确安排工作班或休息班。'),
    _item('punch', '打卡方式', '地点、WiFi、拍照等限制尚未接入当前导入检查。保存后不代表打卡资料已经按这些条件核验。'),
    _item('group', '排班分组', '分组范围、默认班次、自动班次和时区等尚未用于选班或计算。请继续按员工和日期明确排班。'),
    _item('makeup', '补卡规则', '补卡次数、期限和归属等设置尚未参与处理。补卡申请批准后也不会自动改正考勤；请联系HR核对打卡资料，并重新计算考勤。'),
    _item('period', '考勤周期', '目前只保存周期和锁定标记，尚未据此限制申请、排班、导入或重算，也不会自动通知。报表和工资仍按自然月处理。'),
    _item('alert', '异常提醒', '提醒时间、范围和渠道尚未接入通知任务。保存后不会自动向员工或负责人发送提醒。'),
    _item('compliance', '排班合规', '连续排班、工时上限、编辑期限和审批等设置尚未用于阻止或提醒排班。请先人工核对。'),
    _item('exempt', '考勤豁免', '人员或部门豁免尚未接入日报计算。保存后不会自动免除缺卡、旷工或改变工资依据。'),
    _item('comprehensiveHours', '综合工时', '范围、生效月、超欠工时及结转方式尚未用于实际结算。保存或设为启用不会自动形成薪资、调休或挂账记录。'),
    _item('outing', '公出规则', '出差、外出的起算、步长、上限和打卡要求尚未接入日报计算。保存后不会自动改变出勤结果。'),
]


def capabilities():
    return {'version': 1, 'items': deepcopy(_ITEMS)}


def notice(key):
    item = next(x for x in _ITEMS if x['key'] == key)
    return f"{item['name']}：{item['label']}。{item['detail']}"
