;(() => {
  const ROOTS = ['/mail', '/calendar']
  let last = null
  const check = () => {
    const path = location.pathname
    if (path === last) return
    last = path
    if (!ROOTS.some((root) => path === root || path.startsWith(root + '/'))) return
    fetch('/api/method/suite_usage.pages.seen?path=' + encodeURIComponent(path), {
      credentials: 'same-origin',
    }).catch(() => {})
  }
  setInterval(check, 1000)
})()
