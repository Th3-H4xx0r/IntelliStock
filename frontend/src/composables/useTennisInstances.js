// Tennis instances for the Tennis page: the list, the selected instance's book,
// its value history and its linked Kalshi demo account, plus the actions on them.
// Fetching only; what the screen shows is worked out in utils/tennisTrading.js.
import { computed, ref } from 'vue'
import { getToken } from '../utils/auth.js'
import { demoAccounts } from '../utils/tennisTrading.js'

const API_BASE = import.meta.env.DEV ? '/api' : (import.meta.env.VITE_API_URL || '/api')

async function call(path, method = 'GET', body) {
  const token = getToken()
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  })
  const raw = await res.text()
  let data = null
  try { data = raw ? JSON.parse(raw) : null } catch { data = raw }
  if (!res.ok) throw new Error((data && (data.detail || data.error)) || `HTTP ${res.status}`)
  return data
}

export function useTennisInstances() {
  const instances = ref([])
  const presets = ref([])
  const defaults = ref(null)
  const accounts = ref([])
  const selectedId = ref('')
  const book = ref(null)            // GET /tennis/instances/{id}/trades
  const equity = ref(null)          // GET /tennis/instances/{id}/equity (null until the route exists)
  const demo = ref(null)            // { portfolio, positions, error } of the linked Kalshi demo account
  const loaded = ref(false)
  const error = ref('')
  const busy = ref(false)
  let generation = 0

  const selected = computed(() => instances.value.find((i) => i.id === selectedId.value) || null)
  const summary = computed(() => book.value?.summary || selected.value?.summary || null)

  async function load() {
    const mine = ++generation
    try {
      const list = (await call('/tennis/instances')).instances || []
      if (mine !== generation) return
      instances.value = list
      if (!list.some((i) => i.id === selectedId.value)) selectedId.value = list[0]?.id || ''
      const inst = list.find((i) => i.id === selectedId.value)
      if (!inst) {
        book.value = null; equity.value = null; demo.value = null; error.value = ''
        return
      }
      const id = encodeURIComponent(inst.id)
      const acct = inst.account?.id ? encodeURIComponent(inst.account.id) : ''
      const [trades, history, portfolio, positions] = await Promise.allSettled([
        call(`/tennis/instances/${id}/trades?limit=200`),
        call(`/tennis/instances/${id}/equity`),
        acct ? call(`/brokerages/${acct}/kalshi/portfolio`) : Promise.resolve(null),
        acct ? call(`/brokerages/${acct}/kalshi/positions`) : Promise.resolve(null),
      ])
      if (mine !== generation) return
      if (trades.status === 'rejected') throw trades.reason
      book.value = trades.value
      equity.value = history.status === 'fulfilled' ? history.value : null
      demo.value = acct ? {
        portfolio: portfolio.status === 'fulfilled' ? portfolio.value : null,
        positions: positions.status === 'fulfilled' ? positions.value : null,
        error: portfolio.status === 'rejected' ? (portfolio.reason?.message || 'Could not reach the demo account') : '',
      } : null
      error.value = ''
    } catch (err) {
      if (mine === generation) error.value = err.message || 'Could not load tennis instances'
    } finally {
      if (mine === generation) loaded.value = true
    }
  }

  async function loadSetup() {
    try {
      const s = await call('/tennis/strategies')
      presets.value = s.presets
      defaults.value = s.defaults
      accounts.value = demoAccounts((await call('/brokerages')).accounts)
    } catch (err) { error.value = err.message }
  }

  async function act(fn) {
    if (busy.value) return false
    busy.value = true
    try { await fn(); await load(); return true } catch (err) { error.value = err.message; return false } finally { busy.value = false }
  }

  function select(id) {
    if (id === selectedId.value) return
    selectedId.value = id
    book.value = null; equity.value = null; demo.value = null
    load()
  }

  /** Create (editingId 'new') or update an instance; resolves true when saved. */
  function save(editingId, body) {
    return act(async () => {
      if (editingId === 'new') selectedId.value = (await call('/tennis/instances', 'POST', body)).id
      else await call(`/tennis/instances/${encodeURIComponent(editingId)}`, 'PATCH', body)
    })
  }

  const startStop = (inst) => act(() => call(`/instances/${encodeURIComponent(inst.id)}/${inst.running ? 'stop' : 'start'}`, 'POST'))

  function remove(inst) {
    if (!confirm(`Delete instance "${inst.name}"? Its bets stay in the record but the instance is removed.`)) return
    act(() => call(`/instances/${encodeURIComponent(inst.id)}?force=true`, 'DELETE'))
  }

  return { instances, presets, defaults, accounts, selectedId, selected, summary, book, equity, demo, loaded, error, busy,
    load, loadSetup, select, save, startStop, remove }
}
