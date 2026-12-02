/** 画布上的位置由分支和相邻步骤确定；不同分支的下标互不通用。 */
export type BranchKey = number | 'else' | 'true' | 'false'
export interface Lane { owner: string; key: BranchKey }
export interface CanvasPlace { lane: Lane | null; before: string | null }
export interface CanvasStep {
  id: string
  type: string
  name: string
  condition?: { expr?: string }
  branches?: {
    cases?: { expr: string; targets: string[] }[]
    else?: string[]
    true?: string[]
    false?: string[]
    parallel?: boolean
  }
}

export function lanesOf(step: CanvasStep) {
  if (step.type !== 'condition') return []
  const b = step.branches ?? {}
  const lane = (key: BranchKey, label: string, ids: string[]) => ({
    lane: { owner: step.id, key }, label, ids,
  })
  if (Array.isArray(b.cases) || b.else !== undefined) {
    return [
      ...(b.cases ?? []).map((item, index) => lane(index, item.expr || '待填写条件', item.targets ?? [])),
      lane('else', '其他情况', b.else ?? []),
    ]
  }
  return [
    lane('true', step.condition?.expr || '满足条件', b.true ?? []),
    lane('false', '不满足条件', b.false ?? []),
  ]
}

export function mainSteps(steps: CanvasStep[]) {
  const routed = new Set(steps.flatMap(step => lanesOf(step).flatMap(col => col.ids)))
  return steps.filter(step => !routed.has(step.id)).map(step => step.id)
}

function updateLane<T extends CanvasStep>(steps: T[], lane: Lane, ids: string[]): T[] {
  return steps.map(step => {
    if (step.id !== lane.owner) return step
    const branches = { ...step.branches }
    if (typeof lane.key === 'number') {
      branches.cases = (branches.cases ?? []).map((item, index) =>
        index === lane.key ? { ...item, targets: ids } : item)
    } else {
      branches[lane.key] = ids
    }
    return { ...step, branches }
  })
}

function laneSteps(steps: CanvasStep[], lane: Lane | null) {
  if (!lane) return mainSteps(steps)
  const owner = steps.find(step => step.id === lane.owner)
  return owner && lanesOf(owner).find(col => col.lane.key === lane.key)?.ids
}

function withChildren(steps: CanvasStep[], id: string) {
  const result = new Set<string>()
  const visit = (key: string) => {
    if (result.has(key)) return
    result.add(key)
    const item = steps.find(step => step.id === key)
    if (item) lanesOf(item).forEach(branch => branch.ids.forEach(visit))
  }
  visit(id)
  return result
}

export function insertStep<T extends CanvasStep>(steps: T[], place: CanvasPlace, item: T, legacy = false): T[] {
  const ids = legacy && !place.lane ? steps.map(step => step.id) : laneSteps(steps, place.lane)
  if (!ids) return steps
  const offset = place.before === null ? ids.length : ids.indexOf(place.before)
  if (offset < 0) return steps
  let index = steps.length
  if (place.before !== null) {
    index = steps.findIndex(step => step.id === place.before)
    if (index < 0) return steps
  } else if (place.lane) {
    const prev = ids.at(-1)
    const group = prev ? withChildren(steps, prev) : new Set([place.lane.owner])
    index = steps.reduce((last, step, i) => group.has(step.id) ? i + 1 : last, 0)
  }
  const next = [...steps.slice(0, index), item, ...steps.slice(index)]
  return place.lane ? updateLane(next, place.lane, [...ids.slice(0, offset), item.id, ...ids.slice(offset)]) : next
}

export function moveStep<T extends CanvasStep>(steps: T[], lane: Lane | null, id: string, delta: -1 | 1, legacy = false): T[] {
  const ids = legacy && !lane ? steps.map(step => step.id) : laneSteps(steps, lane)
  if (!ids) return steps
  const pos = ids.indexOf(id)
  const neighbor = ids[pos + delta]
  if (pos < 0 || !neighbor) return steps
  if (lane) {
    const changed = [...ids]
    changed[pos] = neighbor
    changed[pos + delta] = id
    return updateLane(steps, lane, changed)
  }
  const earlier = delta < 0 ? neighbor : id
  const later = delta < 0 ? id : neighbor
  const group = legacy ? new Set([later]) : withChildren(steps, later)
  const moved = steps.filter(step => group.has(step.id))
  const rest = steps.filter(step => !group.has(step.id))
  const at = rest.findIndex(step => step.id === earlier)
  return at < 0 ? steps : [...rest.slice(0, at), ...moved, ...rest.slice(at)]
}

export function removeStep<T extends CanvasStep>(steps: T[], id: string): T[] {
  let next = steps.filter(step => step.id !== id)
  for (const step of next) {
    for (const col of lanesOf(step)) {
      if (col.ids.includes(id)) next = updateLane(next, col.lane, col.ids.filter(key => key !== id))
    }
  }
  return next
}
