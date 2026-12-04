import {cleanup, fireEvent, render, screen} from '@testing-library/react'
import {afterEach, expect, it, vi} from 'vitest'
import {api} from '../api/client'
import {PunchSourceTimeSettings} from '../components/PunchSourceTimeSettings'

const path = '/v1/attendance/import/source-time-settings'
const item = {source_system:'device-west', current_version_id:2, time_mode:'beijing'}
afterEach(() => {cleanup(); vi.restoreAllMocks()})

async function choose(label: string, option: string) {
  const select = await screen.findByRole('combobox', {name:label})
  fireEvent.mouseDown(select.closest('.ant-select')!.querySelector('.ant-select-selector')!)
  fireEvent.click(await screen.findByText(option,{selector:'.ant-select-item-option-content'}))
}
async function openSource(source = item.source_system) {
  render(<PunchSourceTimeSettings />)
  fireEvent.click(screen.getByRole('button',{name:'打卡来源时间设置'}))
  await choose('打卡来源', source)
}
it('部门导入经办可从网页来源核对时间设置，没有公司维护入口', async () => {
  vi.spyOn(api,'get').mockResolvedValue({can_manage:false, items:[{...item,source_system:'browser_csv'}]})
  await openSource('网页上传的打卡文件（browser_csv）')
  expect(await screen.findByText('当前采用：北京时间')).toBeInTheDocument()
  expect(screen.queryByText('保存来源时间设置')).not.toBeInTheDocument()
  expect(screen.queryByText('登记新来源')).not.toBeInTheDocument()
})
it('管理员保存并重新读取来源时间设置', async () => {
  const get = vi.spyOn(api,'get').mockResolvedValueOnce({can_manage:true, items:[item]})
    .mockResolvedValue({can_manage:true,items:[{...item,current_version_id:3,time_mode:'explicit_offset'}]})
  const post = vi.spyOn(api,'post').mockResolvedValue({source_system:item.source_system,time_mode:'explicit_offset'})
  await openSource()
  await choose('设备提供的时间','每条记录自带时差')
  fireEvent.click(screen.getByText('保存来源时间设置'))
  expect(await screen.findByText('当前采用：每条记录自带时差')).toBeInTheDocument()
  expect(post).toHaveBeenCalledWith(path+'/device-west/versions',{time_mode:'explicit_offset', expected_version_id:2})
  expect(get).toHaveBeenCalledTimes(2)
})
