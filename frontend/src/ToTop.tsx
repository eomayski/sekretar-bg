import { useEffect, useState, type RefObject } from 'react'

/** Плаващ бутон за връщане в началото на колоната; появява се след превъртане. */
export function ToTop({ pane }: { pane: RefObject<HTMLElement | null> }) {
  const [shown, setShown] = useState(false)
  useEffect(() => {
    const element = pane.current
    if (!element) return
    const onScroll = () => setShown(element.scrollTop > element.clientHeight / 2)
    onScroll()
    element.addEventListener('scroll', onScroll, { passive: true })
    return () => element.removeEventListener('scroll', onScroll)
  }, [pane])
  if (!shown) return null
  return (
    <div className="to-top">
      {/* Без плавно движение: през стотици изказвания е бавно. */}
      <button onClick={() => pane.current?.scrollTo({ top: 0 })} title="Към началото на колоната" aria-label="Към началото на колоната">
        <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
          <path d="M5 15.5 12 8.5 19 15.5" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
    </div>
  )
}
