<script setup>
import AppShell from '../layouts/AppShell.vue'
import McpSettingsCard from '../components/mcp/McpSettingsCard.vue'
</script>

<template>
  <AppShell>
    <main class="ui-page">
      <!-- Header -->
      <header class="flex flex-wrap items-end justify-between gap-x-4 gap-y-2">
        <div class="min-w-0">
          <h1 class="ui-page-title">MCP (Jarvis)</h1>
          <p class="ui-page-sub">
            Let Jarvis and other AI apps use IntelliStock through the MCP server. Changes here need no redeploy
          </p>
        </div>
      </header>

      <div class="mt-8">
        <McpSettingsCard />
      </div>
    </main>
  </AppShell>
</template>
