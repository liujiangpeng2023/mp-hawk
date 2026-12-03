<template>
  <div class="skel-card" aria-busy="true" aria-label="加载中">
    <div v-for="i in rows" :key="i" class="skel-row">
      <div class="skel s-a" /><div class="skel s-b" /><div class="skel s-c" /><div class="skel s-d" />
    </div>
  </div>
</template>

<script setup lang="ts">
withDefaults(defineProps<{ rows?: number }>(), { rows: 8 })
</script>
