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

  const MORE = '.lucide-sliders-horizontal'
  const GUESTS = '.lucide-users'
  const quick = (choice, box) =>
    fetch('/api/method/suite_usage.pages.quick_create?choice=' + choice + '&kind=' + (box.querySelector(GUESTS) ? 'event' : 'time_off'), {
      credentials: 'same-origin',
    }).catch(() => {})
  const popover = (target) => {
    if (!(target instanceof Element) || !location.pathname.startsWith('/calendar')) return null
    const box = target.closest('[data-reka-popper-content-wrapper]')
    const more = box && box.querySelector(MORE)
    return more ? { box, more: more.closest('button') } : null
  }
  document.addEventListener(
    'click',
    (event) => {
      const found = popover(event.target)
      const button = found && event.target.closest('button')
      if (!button || !found.more) return
      if (button === found.more) quick('more', found.box)
      else if (button.parentElement === found.more.parentElement) quick('create', found.box)
    },
    true,
  )
  document.addEventListener(
    'keydown',
    (event) => {
      if (event.key !== 'Enter' || event.isComposing) return
      const found = popover(event.target)
      if (found && event.target === found.box.querySelector('input')) quick('create', found.box)
    },
    true,
  )
})()
