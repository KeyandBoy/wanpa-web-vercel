<template>
  <details v-if="stats" class="filter-stats">
    <summary>
      筛选统计：返回 {{ stats.searchReturned ?? 0 }} → 去重 {{ stats.deduped ?? stats.afterDedup ?? 0 }}
      → 最终 {{ stats.finalCount ?? 0 }}
    </summary>
    <div class="fs-grid">
      <span>搜索源返回 <b>{{ stats.searchReturned ?? 0 }}</b></span>
      <span>去重后 <b>{{ stats.deduped ?? stats.afterDedup ?? 0 }}</b></span>
      <span>尺寸过滤 <b>{{ stats.sizeFiltered ?? 0 }}</b></span>
      <span>水印过滤 <b>{{ stats.watermarkFiltered ?? 0 }}</b></span>
      <span v-if="stats.durationFiltered != null">时长过滤 <b>{{ stats.durationFiltered }}</b></span>
      <span>包含规则剔除 <b>{{ stats.includeFiltered ?? 0 }}</b></span>
      <span>排除规则剔除 <b>{{ stats.excludeFiltered ?? 0 }}</b></span>
      <span>参与文字排序 <b>{{ stats.rankedCount ?? 0 }}</b></span>
      <span>最终返回 <b>{{ stats.finalCount ?? 0 }}</b></span>
      <span v-if="stats.downloadCandidates != null">进入下载队列 <b>{{ stats.downloadCandidates }}</b></span>
    </div>
    <div v-if="stats.sources && stats.sources.length" class="fs-sources">
      <div v-for="s in stats.sources" :key="s.source" class="fs-source-row">
        <span class="fs-source-name">{{ s.source }}</span>
        <span>返回 {{ s.searchReturned }}</span>
        <span>去重 {{ s.deduped }}</span>
        <span>包含 -{{ s.includeFiltered }}</span>
        <span>排除 -{{ s.excludeFiltered }}</span>
        <span>排序 {{ s.rankedCount }}</span>
        <span>最终 {{ s.finalCount }}</span>
      </div>
    </div>
  </details>
</template>

<script setup>
defineProps({
  stats: { type: Object, default: null }
})
</script>

<style scoped>
.filter-stats {
  margin-top: 8px;
  padding: 8px 10px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  background: var(--el-fill-color-lighter);
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.filter-stats summary {
  cursor: pointer;
  color: var(--el-text-color-primary);
  font-weight: 600;
}
.fs-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-top: 8px;
  line-height: 1.6;
}
.fs-grid b {
  color: var(--el-text-color-primary);
}
.fs-sources {
  margin-top: 6px;
  border-top: 1px dashed var(--el-border-color);
  padding-top: 6px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.fs-source-row {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  line-height: 1.5;
}
.fs-source-name {
  min-width: 66px;
  color: var(--el-text-color-primary);
  font-weight: 600;
}
</style>
