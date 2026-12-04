import { useEffect, useState } from 'react'
import { authApi, type PasswordPolicy } from '../api/client'

export function usePasswordRequirements(active: boolean) {
  const [policy, setPolicy] = useState<PasswordPolicy | null>(null)
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    if (!active) {
      setPolicy(null)
      return
    }
    let current = true
    void authApi.passwordPolicy().then(
      result => { if (current) setPolicy(result) },
      () => { if (current) setPolicy(null) },
    )
    return () => { current = false }
  }, [active, revision])

  return { policy, refresh: () => setRevision(value => value + 1) }
}

export function passwordRequirementsText(policy: PasswordPolicy | null, minimum: number) {
  if (policy?.enabled) {
    return `至少 ${policy.min_length} 位，数字、大写字母、小写字母、符号至少包含 ${policy.min_types} 类。`
  }
  return policy ? `至少 ${minimum} 位。` : '提交时会核对当前密码要求。'
}
