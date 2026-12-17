;(() => {
  const ROOTS = ['/mail', '/calendar']
  const VIEW = /^\/calendar\/account\/[^/]+\/[a-z]+/
  let last = null
  let root = null
  let entering = false
  const check = () => {
    const path = location.pathname
    if (path === last) return
    last = path
    const now = ROOTS.find((r) => path === r || path.startsWith(r + '/')) || null
    if (now !== root) entering = true
    root = now
    if (!now) return
    const query = 'path=' + encodeURIComponent(path) + (entering ? '&entered=1' : '')
    if (now !== '/calendar' || VIEW.test(path)) entering = false
    fetch('/api/method/suite_usage.pages.seen?' + query, { credentials: 'same-origin' }).catch(() => {})
  }
  setInterval(check, 1000)
})()
