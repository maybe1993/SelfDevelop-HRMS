import { Table, type TableProps } from 'antd'
import type { TableRef } from 'antd/es/table'
import { useEffect, useRef, type KeyboardEvent, type UIEvent } from 'react'

type Props<Row extends object> = Omit<TableProps<Row>, 'virtual'> & {
  scrollLabel: string
  viewport: { x: number; y: number }
}

export function VirtualizedTable<Row extends object>({ scrollLabel, viewport, ...props }: Props<Row>) {
  const table = useRef<TableRef>(null)
  const scrollTop = useRef(0)
  const count = props.dataSource?.length ?? 0
  const virtual = count > 20

  useEffect(() => {
    scrollTop.current = 0
    if (virtual) table.current?.scrollTo({ top: 0 })
  }, [props.dataSource, virtual])

  function scroll(event: UIEvent<HTMLDivElement>) {
    scrollTop.current = event.currentTarget.scrollTop
    props.onScroll?.(event)
  }

  function scrollWithKeyboard(event: KeyboardEvent<HTMLDivElement>) {
    if (event.target !== event.currentTarget || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
    if (event.key === 'End') {
      event.preventDefault()
      table.current?.scrollTo({ index: count - 1 })
      return
    }
    const offsets = new Map([
      ['ArrowDown', 40], ['ArrowUp', -40], ['PageDown', viewport.y], ['PageUp', -viewport.y], ['Home', -scrollTop.current],
    ])
    const offset = offsets.get(event.key)
    if (offset === undefined) return
    event.preventDefault()
    table.current?.scrollTo({ top: Math.max(0, scrollTop.current + offset) })
  }

  return <div role={virtual ? 'region' : undefined} aria-label={virtual ? scrollLabel : undefined}
    tabIndex={virtual ? 0 : undefined} onKeyDown={virtual ? scrollWithKeyboard : undefined}>
    <Table ref={table} {...props} virtual={virtual}
      scroll={virtual ? { ...props.scroll, ...viewport, scrollToFirstRowOnChange: true } : props.scroll}
      onScroll={virtual ? scroll : props.onScroll} />
  </div>
}
