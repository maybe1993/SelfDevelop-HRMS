import { useEffect, useState } from 'react'
import { Alert, Button, Select } from 'antd'
import { api } from '../api/client'

const cities: Record<string, string> = {
  'Asia/Shanghai': '北京、上海', 'Asia/Tokyo': '东京', 'Asia/Singapore': '新加坡',
  'Asia/Kolkata': '印度加尔各答', 'Asia/Dubai': '迪拜', 'Asia/Bangkok': '曼谷',
  'Europe/London': '伦敦', 'Europe/Berlin': '柏林', 'Europe/Paris': '巴黎',
  'America/New_York': '纽约', 'America/Chicago': '芝加哥', 'America/Los_Angeles': '洛杉矶',
  'America/Toronto': '多伦多', 'Australia/Sydney': '悉尼', 'Pacific/Auckland': '奥克兰',
}
const fixed = ['UTC+8', 'UTC+9', 'UTC+7', 'UTC+0', 'UTC-5', 'UTC-8']

export function GroupTimezoneSelect({ value, onChange, id }: {
  value?: string; onChange?: (zone: string) => void; id?: string
}) {
  const [regions, setRegions] = useState<string[]>([])
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let active = true
    setFailed(false)
    api.get<{regions: string[]}>('/v1/attendance/settings/group-timezones').then(result => {
      if (!Array.isArray(result.regions) || !result.regions.length) throw new Error()
      if (active) setRegions(result.regions)
    }).catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [attempt])
  const choices = [...new Set([...(value ? [value] : []), ...fixed, ...regions])]
  return <>
    <Select id={id} value={value} onChange={onChange} showSearch optionFilterProp="label"
      placeholder="搜索城市或时区名称" options={choices.map(zone => ({
        value: zone, label: cities[zone] ? cities[zone] + '（' + zone + '）'
          : fixed.includes(zone) ? '固定时差 ' + zone : zone,
      }))} />
    {failed && <Alert type="warning" message="地区列表未能加载，当前选择已保留。"
      action={<Button size="small" onClick={() => setAttempt(attempt + 1)}>重新读取</Button>} />}
  </>
}
