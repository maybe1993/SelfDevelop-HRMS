import { api } from './client'

export interface LeaveProof {
  id: string
  filename: string
  media_type: string
  size_bytes: number
}

const maxBytes = 5 * 1024 * 1024

export const leaveProofApi = {
  async upload(file: File, employeeId?: number) {
    if (!/\.(pdf|jpe?g|png)$/i.test(file.name) || file.size < 1 || file.size > maxBytes) {
      throw new Error('请选择一份非空的 PDF、JPG 或 PNG 文件，最大为 5 MB。')
    }
    const body = new FormData()
    body.append('file', file)
    if (employeeId != null) body.append('employee_id', String(employeeId))
    const proof = await api.upload<LeaveProof>('/v1/leave-proofs', body)
    if (!proof?.id || !proof.filename || proof.size_bytes !== file.size) {
      throw new Error('证明未上传完整，请重新选择文件。')
    }
    return proof
  },
  async download(proof: LeaveProof) {
    const file = await api.download('/v1/leave-proofs/' + encodeURIComponent(proof.id) + '/download')
    if (!file.blob.size || file.blob.size !== proof.size_bytes) throw new Error('证明未下载完整，请重试。')
    return file.blob
  },
}
