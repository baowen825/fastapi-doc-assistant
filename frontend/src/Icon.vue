<script setup>
defineProps({ name: String })
const lines = {
  plug: 'M9 2v6M15 2v6M6 8h12v4a6 6 0 0 1-12 0V8M12 18v4M4 8h16',
  history: 'M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v5l3 2',
  beaker: 'M8 3h8M10 3v6L4 19q-1 2 2 2h12q3 0 2-2L14 9V3M8 14h8',
  scan: 'M3 8V4a1 1 0 0 1 1-1h4m8 0h4a1 1 0 0 1 1 1v4M3 16v4a1 1 0 0 0 1 1h4m8 0h4a1 1 0 0 0 1-1v-4M2 12h20M8 8h8M8 16h4',
  code: 'm7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16',
  docs: 'M3 4h5c2 0 4 2 4 3 0-1 2-3 4-3h5v15h-5a5 5 0 0 0-4 2 5 5 0 0 0-4-2H3V4M12 7v14',
  send: 'm4 3 17 9-17 9 3-9-3-9Zm3 9h14',
  reset: 'M3 12a9 9 0 1 1 3 7M3 5v7h7',
  link: 'M5 19 19 5M7 5h12v12',
  arrow: 'M3 12h17m-6-6 6 6-6 6',
  check: 'm5 12 4 4L19 6',
  shield: 'M12 2 4 5v6q0 7 8 11 8-4 8-11V5L12 2Zm-4 9 3 3 5-5',
  edit: 'm14 5 5 5M3 21l5-1L21 7a1 1 0 0 0 0-1l-3-3a1 1 0 0 0-1 0L4 16l-1 5Z',
  file: 'M14 3H5v18h14V8l-5-5Zm0 0v5h5M9 12h6m-6 4h4',
  pulse: 'M2 12h5l3-9 4 18 3-9h5',
}
</script>
<template>
  <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path :d="lines[name]" />
  </svg>
</template>
