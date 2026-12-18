// Whether the Tennis page should appear in the sidebar. The API only has the
// /tennis routes when TENNIS_ENABLED=1, so one probe per page load answers it:
// 200 shows the link, anything else (404 when off) hides it.
import { ref } from 'vue'
import { getToken } from '../utils/auth.js'

const API_BASE = import.meta.env.DEV ? '/api' : (import.meta.env.VITE_API_URL || '/api')

export const tennisOn = ref(false)
let asked = false

export function probeTennis() {
  if (asked) return
  asked = true
  const token = getToken()
  fetch(`${API_BASE}/tennis/health`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
    .then((res) => { tennisOn.value = res.ok })
    .catch(() => { tennisOn.value = false })
}
