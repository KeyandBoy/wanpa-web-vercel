<template>
  <div class="layer-filter">
    <div class="layer-filter-head">
      <span class="layer-filter-label">多层筛选</span>
      <el-tag v-if="!plus" size="small" type="warning" effect="plain">高级 Plus</el-tag>
      <el-button type="primary" link size="small" @click="addLayer">+ 添加一层</el-button>
      <span class="layer-filter-spacer" />
      <el-tooltip
        :content="plus
          ? '基础模式已含规范化、否定识别、同义词（可选）、扩展字段和文字相关度排序；高级模式额外启用优先匹配、降低优先级和权重'
          : '基础模式已含规范化、否定识别、同义词（可选）、扩展字段和文字相关度排序；高级规则为 Plus 专属'"
        placement="top"
      >
        <span class="layer-mode-toggle">
          <span>高级</span>
          <el-switch
            size="small"
            :disabled="!plus"
            :model-value="plus && advanced"
            @update:model-value="(v) => emit('update:advanced', Boolean(v))"
          />
        </span>
      </el-tooltip>
    </div>
    <div v-if="resourceType === 'image'" class="layer-advanced-bar">
      <el-checkbox
        :model-value="synonyms"
        @update:model-value="(v) => emit('update:synonyms', Boolean(v))"
      >
        同义词匹配
      </el-checkbox>
      <span class="layer-advanced-hint">仅使用图片人物特征词表</span>
    </div>
    <div v-if="!modelValue.length" class="layer-filter-empty">
      未启用。添加规则后，对搜索结果逐层过滤（层间取交集，层内关键词取并集）。
    </div>
    <div v-for="(rule, i) in modelValue" :key="i" class="layer-row">
      <el-select v-model="rule.field" size="small" style="width: 122px">
        <el-option v-for="opt in fieldOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
      </el-select>
      <el-select
        :model-value="rule.mode || 'include'"
        size="small"
        style="width: 100px"
        @update:model-value="(v) => changeMode(i, v)"
      >
        <el-option v-for="opt in modeOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
      </el-select>
      <el-input
        v-model="rule.words"
        size="small"
        placeholder="关键词，逗号分隔"
        clearable
      />
      <el-input-number
        v-if="advancedEnabled && (rule.mode === 'boost' || rule.mode === 'demote')"
        :model-value="weightOf(rule)"
        size="small"
        :min="1"
        :max="100"
        :step="1"
        controls-position="right"
        style="width: 82px"
        @update:model-value="(v) => setWeight(i, v)"
      />
      <el-button link size="small" type="danger" title="删除本层" @click="removeLayer(i)">
        <el-icon><CircleClose /></el-icon>
      </el-button>
    </div>
    <div v-if="modelValue.length" class="layer-advanced-hint">
      {{ advancedEnabled
        ? '高级模式排序依据只表示文字规则匹配程度，不代表图片识别概率。'
        : '基础模式已启用规范化、否定识别、扩展字段、可选同义词和文字相关度排序。' }}
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { CircleClose } from '@element-plus/icons-vue'
import { defaultWeight, getFieldOptions, getModeOptions } from '../layerFilter'

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  advanced: { type: Boolean, default: false },
  synonyms: { type: Boolean, default: false },
  resourceType: { type: String, default: 'image' },
  plus: { type: Boolean, default: false }
})

const emit = defineEmits(['update:modelValue', 'update:advanced', 'update:synonyms'])

const advancedEnabled = computed(() => props.plus && props.advanced)
const fieldOptions = computed(() => getFieldOptions(props.resourceType))
const modeOptions = computed(() => getModeOptions(advancedEnabled.value))

function addLayer() {
  emit('update:modelValue', [
    ...props.modelValue,
    { field: 'all', mode: 'include', words: '', weight: defaultWeight('include') }
  ])
}

function removeLayer(i) {
  const next = props.modelValue.slice()
  next.splice(i, 1)
  emit('update:modelValue', next)
}

function changeMode(i, mode) {
  const next = props.modelValue.slice()
  next[i] = { ...next[i], mode, weight: defaultWeight(mode) }
  emit('update:modelValue', next)
}

function weightOf(rule) {
  const w = Number(rule.weight)
  return Number.isFinite(w) && w > 0 ? w : defaultWeight(rule.mode || 'include')
}

function setWeight(i, value) {
  const next = props.modelValue.slice()
  next[i] = { ...next[i], weight: value || defaultWeight(next[i].mode || 'include') }
  emit('update:modelValue', next)
}
</script>

<style scoped>
.layer-filter {
  display: flex;
  flex-direction: column;
  gap: 6px;
  width: 100%;
}
.layer-filter-head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.layer-filter-spacer {
  flex: 1;
}
.layer-filter-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.layer-mode-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.layer-advanced-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.layer-filter-empty {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 1.5;
}
.layer-advanced-hint {
  font-size: 11px;
  color: var(--el-text-color-secondary);
  line-height: 1.45;
}
.layer-row {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}
.layer-row .el-input {
  flex: 1;
}
</style>
