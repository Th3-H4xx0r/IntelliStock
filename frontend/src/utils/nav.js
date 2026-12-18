// The sidebar's groups. Sports holds the prediction-market desk (Kalshi) and
// the tennis forecasts; Tennis shows only while the API serves it
// (TENNIS_ENABLED=1, see composables/useTennisSwitch.js).
const TENNIS = { label: 'Tennis', icon: 'sports_tennis', to: '/tennis' }

export function navGroupsFor(tennisOn) {
  return [
    { label: 'Trading', items: [
      { label: 'Dashboard',  icon: 'dashboard',       to: '/dashboard'   },
      { label: 'AI Analysis', icon: 'insights',       to: '/analysis'    },
      { label: 'Crypto',     icon: 'currency_bitcoin', to: '/crypto'      },
      { label: 'Brokerages', icon: 'account_balance',  to: '/brokerages'  },
      { label: 'Instances',  icon: 'memory',           to: '/instances'   },
    ] },
    { label: 'Sports', items: [
      { label: 'Kalshi', icon: 'sports_soccer', to: '/kalshi' },
      ...(tennisOn ? [TENNIS] : []),
    ] },
    { label: 'Research', items: [
      { label: 'Backtests',   icon: 'analytics',       to: '/backtests'   },
      { label: 'Agent runs',  icon: 'smart_toy',       to: '/agent-runs'  },
      { label: 'Nexus graph', icon: 'hub',             to: '/nexus'       },
      { label: 'Learning',    icon: 'lightbulb',       to: '/learning'    },
      { label: 'Strategies',  icon: 'schema',          to: '/strategies'  },
    ] },
    { label: 'Settings', items: [
      { label: 'Models',        icon: 'psychology',    to: '/models'      },
      { label: 'Token usage',   icon: 'payments',      to: '/token-usage' },
      { label: 'Notifications', icon: 'notifications', to: '/notification-settings' },
      { label: 'Users',         icon: 'group',         to: '/users'       },
      { label: 'MCP server',    icon: 'cable',         to: '/mcp'         },
    ] },
  ]
}
