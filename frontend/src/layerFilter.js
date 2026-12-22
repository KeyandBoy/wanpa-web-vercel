// 通用多层筛选核心：基础模式保持旧语义，高级模式提供可解释排序。
const WORD_SPLIT = /[,，、\s]+/
const ALL_TEXT_FIELDS = ['title', 'url', 'desc', 'tags', 'category', 'album', 'author']
const EXTRA_FIELD_KEYS = {
  desc: ['desc', 'description', 'summary', 'intro'],
  tags: ['tags', 'tag', 'keywords'],
  category: ['category', 'categories', 'cat', 'genre'],
  album: ['album', 'albumName', 'album_name', 'albumTitle', 'collection', 'groupName'],
  author: ['author', 'uploader', 'artist', 'creator', 'owner']
}

export const DEFAULT_WEIGHTS = {
  include: 4,
  exclude: 0,
  boost: 10,
  demote: 10
}

export const MODE_OPTIONS = [
  { value: 'include', label: '包含', basic: true },
  { value: 'exclude', label: '排除', basic: true },
  { value: 'boost', label: '优先匹配', basic: false },
  { value: 'demote', label: '降低优先级', basic: false }
]

export const BASIC_FIELD_OPTIONS = [
  { value: 'all', label: '全部(标题+网址)' },
  { value: 'title', label: '标题' },
  { value: 'url', label: '网址' }
]

// “全部”始终只代表标题+网址；需要匹配所有文字字段时使用 text。
export const FIELD_OPTIONS = {
  image: [
    { value: 'all', label: '全部(标题+网址)' },
    { value: 'title', label: '标题' },
    { value: 'url', label: '网址' },
    { value: 'desc', label: '描述' },
    { value: 'tags', label: '标签' },
    { value: 'category', label: '分类' },
    { value: 'album', label: '图集名称' },
    { value: 'author', label: '作者' },
    { value: 'text', label: '全部文字字段' }
  ],
  video: [
    { value: 'all', label: '全部(标题+网址)' },
    { value: 'title', label: '标题' },
    { value: 'url', label: '网址' },
    { value: 'text', label: '全部文字字段' }
  ],
  novel: [
    { value: 'all', label: '全部(标题+网址)' },
    { value: 'title', label: '标题' },
    { value: 'url', label: '网址' },
    { value: 'desc', label: '简介' },
    { value: 'author', label: '作者' },
    { value: 'text', label: '全部文字字段' }
  ],
  comic: [
    { value: 'all', label: '全部(标题+网址)' },
    { value: 'title', label: '标题' },
    { value: 'url', label: '网址' },
    { value: 'text', label: '全部文字字段' }
  ]
}

const FIELD_LABELS = {
  title: '标题',
  url: '网址',
  desc: '描述',
  tags: '标签',
  category: '分类',
  album: '图集名称',
  author: '作者'
}

// 图片人物特征专用词表，不应用视频/小说/漫画。
// strict=严格同义词，near=近似表达（命中权重更低，避免过度泛化）。
// 银发/白发/金发等不同颜色不混为一组；长裙/短裙/连衣裙不视为完全相同。
const IMAGE_SYNONYM_GROUPS = [
  { kind: 'strict', words: ['银发', '银白发', '银白色头发', '银色头发'] },
  { kind: 'near', words: ['银发', '银白长发', '银色长发'] },
  { kind: 'strict', words: ['白发', '白色头发', '白头发'] },
  { kind: 'strict', words: ['金发', '金色头发', '金头发'] },
  { kind: 'near', words: ['金发', '金色卷发', '金色长发', '卷曲金发'] },
  { kind: 'strict', words: ['黑发', '黑色头发', '黑头发'] },
  { kind: 'strict', words: ['红发', '红色头发', '红头发'] },
  { kind: 'strict', words: ['蓝发', '蓝色头发', '蓝头发'] },
  { kind: 'strict', words: ['长发', '长头发'] },
  { kind: 'strict', words: ['短发', '短头发'] },
  { kind: 'strict', words: ['卷发', '卷头发'] },
  { kind: 'strict', words: ['蓝瞳', '蓝眸', '蓝眼', '蓝眼睛', '蓝色眼睛', '蓝色眼眸'] },
  { kind: 'strict', words: ['红瞳', '红眸', '红眼', '红眼睛', '红色眼睛', '红色眼眸'] },
  { kind: 'strict', words: ['绿瞳', '绿眸', '绿眼', '绿眼睛', '绿色眼睛', '绿色眼眸'] },
  { kind: 'strict', words: ['紫瞳', '紫眸', '紫眼', '紫眼睛', '紫色眼睛', '紫色眼眸'] },
  { kind: 'strict', words: ['银瞳', '银眸', '银眼', '银眼睛', '银色眼睛', '银色眼眸'] },
  { kind: 'strict', words: ['黑色长裙', '黑色长连衣裙'] },
  { kind: 'strict', words: ['白色长裙', '白色长连衣裙'] },
  { kind: 'strict', words: ['圆框眼镜', '圆形眼镜', '圆眼镜'] },
  { kind: 'strict', words: ['女性', '女性角色', '女生', '女人'] },
  { kind: 'near', words: ['女性', '少女', '女孩子'] },
  { kind: 'strict', words: ['男性', '男性角色', '男生', '男人'] }
]

const KIND_RANK = { strict: 0, near: 1 }

function buildSynonymIndex(groups) {
  const adjacency = new Map()
  const addEdge = (a, b, kind) => {
    if (!adjacency.has(a)) adjacency.set(a, new Map())
    const edges = adjacency.get(a)
    const prev = edges.get(b)
    if (!prev || KIND_RANK[kind] < KIND_RANK[prev]) edges.set(b, kind)
  }
  for (const group of groups) {
    const aliases = group.words.map(normalizeText).filter(Boolean)
    for (const a of aliases) {
      for (const b of aliases) addEdge(a, b, group.kind)
    }
  }
  // 通过重叠别名传递关联（如“银发”同时连接严格组与近似组）。
  const index = new Map()
  for (const source of adjacency.keys()) {
    const best = new Map([[source, 'exact']])
    const queue = [source]
    while (queue.length) {
      const current = queue.shift()
      const currentKind = best.get(current)
      for (const [next, edgeKind] of adjacency.get(current) || []) {
        const pathKind = currentKind === 'exact'
          ? edgeKind
          : KIND_RANK[edgeKind] > KIND_RANK[currentKind] ? edgeKind : currentKind
        const prev = best.get(next)
        if (!prev || (prev !== 'exact' && KIND_RANK[pathKind] < KIND_RANK[prev])) {
          best.set(next, pathKind)
          queue.push(next)
        }
      }
    }
    index.set(source, best)
  }
  return index
}

const IMAGE_SYNONYM_INDEX = buildSynonymIndex(IMAGE_SYNONYM_GROUPS)

export function splitWords(text) {
  return String(text || '')
    .split(WORD_SPLIT)
    .map((w) => w.trim())
    .filter(Boolean)
}

export function normalizeText(value) {
  if (value == null) return ''
  return String(value)
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[，。！？；：、（）【】《》“”‘’]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

function pickText(item, keys) {
  for (const key of keys) {
    const value = item?.[key]
    if (Array.isArray(value)) {
      const text = value.filter((v) => v != null).join(' ')
      if (text.trim()) return text
    } else if (value != null && String(value).trim()) {
      return String(value)
    }
  }
  return null
}

export function getFieldText(item, field) {
  if (field === 'title') {
    const values = ['title', 'title_zh', 'name']
      .map((key) => item?.[key])
      .filter((v) => v != null && String(v).trim())
      .map((v) => String(v))
    const unique = [...new Set(values)]
    return unique.length ? unique.join(' ') : null
  }
  if (field === 'url') return pickText(item, ['url'])
  const keys = EXTRA_FIELD_KEYS[field]
  if (!keys) return null
  return pickText(item, keys)
}

export function getFieldOptions(resourceType = 'image') {
  return FIELD_OPTIONS[resourceType] || FIELD_OPTIONS.image
}

export function getModeOptions(advanced = false) {
  return MODE_OPTIONS.filter((m) => advanced || m.basic)
}

export function defaultWeight(mode) {
  return DEFAULT_WEIGHTS[mode] ?? 4
}

function resolveWeight(rule, mode) {
  const raw = Number(rule?.weight)
  if (Number.isFinite(raw) && raw > 0) return raw
  return defaultWeight(mode)
}

function fieldKeysFor(field, advanced) {
  if (!advanced) {
    if (field === 'title') return ['title']
    if (field === 'url') return ['url']
    return ['title', 'url']
  }
  if (field === 'all' || !field) return ['title', 'url']
  if (field === 'text') return ALL_TEXT_FIELDS
  if (field === 'title' || field === 'url' || ALL_TEXT_FIELDS.includes(field)) return [field]
  return ['title', 'url']
}

function escapeRegex(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function termPattern(term) {
  let source = escapeRegex(term).replace(/\s+/g, '\\s+')
  if (/^[a-z0-9]/i.test(term)) source = '(?<![a-z0-9])' + source
  if (/[a-z0-9]$/i.test(term)) source = source + '(?![a-z0-9])'
  return source
}

function isNegated(text, index) {
  const prefix = text.slice(Math.max(0, index - 8), index).trimEnd()
  if (!prefix) return false
  if (/(?:没有|没|无|非|不是|并非|未|不)(?:穿|戴|带|用|有|是|着)?$/.test(prefix)) return true
  if (/(?:^|[^a-z])(?:no|not|without)$/.test(prefix)) return true
  return false
}

function findOccurrences(text, term) {
  if (!text || !term) return []
  let re
  try {
    re = new RegExp(termPattern(term), 'g')
  } catch {
    const pieces = []
    let from = 0
    while (true) {
      const idx = text.indexOf(term, from)
      if (idx < 0) break
      pieces.push(idx)
      from = idx + Math.max(term.length, 1)
    }
    return pieces.map((index) => ({ index, negated: isNegated(text, index) }))
  }
  const out = []
  let match
  while ((match = re.exec(text))) {
    out.push({ index: match.index, negated: isNegated(text, match.index) })
    if (match[0].length === 0) re.lastIndex += 1
  }
  return out
}

function variantsFor(term, resourceType, synonyms) {
  const normalized = normalizeText(term)
  if (!normalized) return []
  if (!synonyms || resourceType !== 'image') {
    return [{ text: normalized, isSynonym: false, kind: 'exact' }]
  }
  const linked = IMAGE_SYNONYM_INDEX.get(normalized)
  if (!linked) return [{ text: normalized, isSynonym: false, kind: 'exact' }]
  return [...linked.entries()].map(([alias, kind]) => ({
    text: alias,
    isSynonym: alias !== normalized,
    kind: alias === normalized ? 'exact' : kind
  }))
}

function partialMatch(term, fields, values) {
  const tokens = term.split(/\s+/).filter(Boolean)
  if (tokens.length < 2) return { partial: false, conflicting: false, fields: [] }
  let hitCount = 0
  let conflictCount = 0
  const matchedFields = []
  for (const field of fields) {
    const raw = values[field]
    if (raw == null) continue
    const text = normalizeText(raw)
    if (!text) continue
    for (const token of tokens) {
      const occ = findOccurrences(text, token)
      if (occ.some((o) => !o.negated)) {
        hitCount += 1
        if (!matchedFields.includes(field)) matchedFields.push(field)
      } else if (occ.some((o) => o.negated)) {
        conflictCount += 1
      }
    }
  }
  const partial = hitCount > 0 && hitCount < tokens.length
  return { partial, conflicting: !partial && hitCount === 0 && conflictCount > 0, fields: matchedFields }
}

function evaluateRule(item, rule, options) {
  const mode = rule.mode || 'include'
  const field = rule.field || 'all'
  const words = splitWords(rule.words)
  const fields = fieldKeysFor(field, true)
  const values = {}
  for (const key of fields) values[key] = getFieldText(item, key)
  const availableFields = fields.filter((key) => values[key] != null && normalizeText(values[key]) !== '')
  const result = {
    mode,
    weight: resolveWeight(rule, mode),
    words,
    hit: false,
    synonymOnly: false,
    synonymKind: '',
    partial: false,
    conflict: false,
    hasField: availableFields.length > 0,
    matchedTerms: [],
    synonymTerms: [],
    nearTerms: [],
    partialTerms: [],
    conflictingTerms: [],
    unknownTerms: [],
    matchedFields: []
  }
  if (!words.length) return result

  let exactHit = false
  let synonymHit = false
  let nearHit = false
  for (const word of words) {
    const term = normalizeText(word)
    if (!term) continue
    const variants = variantsFor(word, options.resourceType, options.synonyms)
    let termExact = false
    let termSynonym = false
    let termNear = false
    let termConflict = false
    const termFields = []
    for (const key of availableFields) {
      const text = normalizeText(values[key])
      for (let i = 0; i < variants.length; i++) {
        const occ = findOccurrences(text, variants[i].text)
        if (occ.some((o) => !o.negated)) {
          if (variants[i].kind === 'exact') termExact = true
          else if (variants[i].kind === 'near') termNear = true
          else termSynonym = true
          if (!termFields.includes(key)) termFields.push(key)
        } else if (occ.some((o) => o.negated)) {
          termConflict = true
        }
      }
    }
    if (termExact || termSynonym || termNear) {
      if (termExact) exactHit = true
      else if (termNear) nearHit = true
      else if (termSynonym) synonymHit = true
      if (!result.matchedTerms.includes(word)) result.matchedTerms.push(word)
      if (!termExact && termNear) {
        if (!result.nearTerms.includes(word)) result.nearTerms.push(word)
      } else if (!termExact && termSynonym) {
        if (!result.synonymTerms.includes(word)) result.synonymTerms.push(word)
      }
      for (const f of termFields) if (!result.matchedFields.includes(f)) result.matchedFields.push(f)
      continue
    }
    const part = partialMatch(term, availableFields, values)
    if (part.partial) {
      result.partial = true
      if (!result.partialTerms.includes(word)) result.partialTerms.push(word)
      for (const f of part.fields) if (!result.matchedFields.includes(f)) result.matchedFields.push(f)
    } else if (termConflict || part.conflicting) {
      result.conflict = true
      if (!result.conflictingTerms.includes(word)) result.conflictingTerms.push(word)
    } else if (!result.unknownTerms.includes(word)) {
      result.unknownTerms.push(word)
    }
  }
  result.hit = exactHit || synonymHit || nearHit
  result.synonymOnly = synonymHit && !exactHit
  result.synonymKind = nearHit && !exactHit ? 'near' : synonymHit && !exactHit ? 'strict' : ''
  return result
}

function ruleDelta(evalResult, mode, weight) {
  const w = Math.abs(weight)
  if (evalResult.hit) {
    const factor = evalResult.synonymKind === 'near' ? 0.4 : evalResult.synonymKind === 'strict' ? 0.7 : 1
    if (mode === 'boost') return w * factor
    if (mode === 'demote') return -w * factor
    if (mode === 'include') return Math.max(w, 0) * factor
    return 0
  }
  if (evalResult.partial) {
    const factor = 0.3
    if (mode === 'boost') return w * factor
    if (mode === 'demote') return -w * factor
    return 0
  }
  if (evalResult.conflict) {
    if (mode === 'boost' || mode === 'demote' || mode === 'include') return -0.5 * w
  }
  return 0
}

function uniquePush(target, values) {
  for (const value of values) if (!target.includes(value)) target.push(value)
}

function mergeReason(evals) {
  const reason = {
    textMatchScore: 0,
    matchedTerms: [],
    conflictingTerms: [],
    unknownTerms: [],
    matchedFields: [],
    synonymTerms: [],
    nearTerms: [],
    partialTerms: [],
    ruleHits: []
  }
  for (const ev of evals) {
    if (ev.mode === 'exclude') continue
    const delta = ruleDelta(ev, ev.mode, ev.weight)
    reason.textMatchScore += delta
    uniquePush(reason.matchedTerms, ev.matchedTerms)
    uniquePush(reason.conflictingTerms, ev.conflictingTerms)
    uniquePush(reason.unknownTerms, ev.unknownTerms)
    uniquePush(reason.matchedFields, ev.matchedFields)
    uniquePush(reason.synonymTerms, ev.synonymTerms)
    uniquePush(reason.nearTerms, ev.nearTerms)
    uniquePush(reason.partialTerms, ev.partialTerms)
    if (delta !== 0 || ev.hit || ev.partial || ev.conflict) {
      reason.ruleHits.push({
        mode: ev.mode,
        weight: ev.weight,
        delta: Math.round(delta * 100) / 100,
        matched: ev.matchedTerms.slice(),
        synonym: ev.synonymTerms.slice(),
        near: ev.nearTerms.slice(),
        partial: ev.partialTerms.slice(),
        conflict: ev.conflictingTerms.slice()
      })
    }
  }
  reason.textMatchScore = Math.round(reason.textMatchScore * 100) / 100
  return reason
}

export function formatFilterReason(reason) {
  if (!reason) return ''
  const parts = []
  const matched = reason.matchedTerms || []
  if (matched.length) parts.push(`匹配：${matched.join('、')}`)
  if (reason.synonymTerms?.length) parts.push(`同义：${reason.synonymTerms.join('、')}`)
  if (reason.nearTerms?.length) parts.push(`近似：${reason.nearTerms.join('、')}`)
  if (reason.partialTerms?.length) parts.push(`部分匹配：${reason.partialTerms.join('、')}`)
  if (reason.conflictingTerms?.length) parts.push(`冲突：${reason.conflictingTerms.join('、')}`)
  if (reason.unknownTerms?.length) parts.push(`未知：${reason.unknownTerms.join('、')}`)
  if (reason.matchedFields?.length) {
    parts.push(`字段：${reason.matchedFields.map((f) => FIELD_LABELS[f] || f).join('、')}`)
  }
  parts.push(`文字相关度：${reason.textMatchScore ?? 0}`)
  return parts.join('；')
}

function legacyPass(item, activeRules) {
  for (const rule of activeRules) {
    // 基础模式保持简单子串语义，但统一做大小写/全角半角/空白/常见标点规范化。
    const words = splitWords(rule.words).map((w) => normalizeText(w)).filter(Boolean)
    if (!words.length) continue
    const hay = normalizeText(
      rule.field === 'title'
        ? item?.title || ''
        : rule.field === 'url'
          ? item?.url || ''
          : `${item?.title || ''} ${item?.url || ''}`
    )
    const hit = words.some((w) => hay.includes(w))
    const mode = rule.mode || 'include'
    if (mode === 'exclude' && hit) return 'exclude'
    if (mode === 'include' && !hit) return 'include'
  }
  return ''
}

export function filterAndRank(items, rules, options = {}) {
  const list = Array.isArray(items) ? items : []
  const activeRules = (Array.isArray(rules) ? rules : []).filter((r) => splitWords(r?.words).length > 0)
  const stats = {
    input: list.length,
    afterDedup: list.length,
    includeFiltered: 0,
    excludeFiltered: 0,
    hardPassed: 0,
    ranked: 0,
    finalCount: list.length
  }
  if (!activeRules.length) {
    stats.hardPassed = list.length
    stats.ranked = list.length
    return { items: list.slice(), stats }
  }

  const advanced = Boolean(options.advanced)
  const enhanced = advanced || Boolean(options.enhanced)
  if (!enhanced) {
    const kept = []
    for (const item of list) {
      const failed = legacyPass(item, activeRules)
      if (failed === 'include') stats.includeFiltered += 1
      else if (failed === 'exclude') stats.excludeFiltered += 1
      else kept.push(item)
    }
    stats.hardPassed = kept.length
    stats.ranked = kept.length
    stats.finalCount = kept.length
    return { items: kept, stats }
  }

  const resourceType = options.resourceType || 'image'
  const evalOptions = {
    resourceType,
    synonyms: Boolean(options.synonyms)
  }
  const decorated = []
  for (let order = 0; order < list.length; order++) {
    const item = list[order]
    const evals = activeRules.map((rule) => evaluateRule(item, rule, evalOptions))
    let failedMode = ''
    for (let i = 0; i < activeRules.length; i++) {
      const rule = activeRules[i]
      const mode = rule.mode || 'include'
      const ev = evals[i]
      // 字段完全缺失视为未知，不因缺少描述直接删除候选。
      if (mode === 'include' && !ev.hit && ev.hasField) {
        failedMode = 'include'
        break
      }
      if (mode === 'exclude' && ev.hit) {
        failedMode = 'exclude'
        break
      }
    }
    if (failedMode === 'include') {
      stats.includeFiltered += 1
      continue
    }
    if (failedMode === 'exclude') {
      stats.excludeFiltered += 1
      continue
    }
    // 基础增强模式只启用包含/排除规则；优先匹配和降权属于 Plus 高级模式。
    const scoredEvals = advanced
      ? evals
      : evals.filter((ev) => (ev.mode || 'include') === 'include' || ev.mode === 'exclude')
    const reason = mergeReason(scoredEvals)
    decorated.push({
      item: {
        ...item,
        _filterReason: reason,
        _filterReasonText: formatFilterReason(reason)
      },
      score: reason.textMatchScore,
      order
    })
  }
  decorated.sort((a, b) => (b.score - a.score) || (a.order - b.order))
  const kept = decorated.map((d) => d.item)
  stats.hardPassed = kept.length
  stats.ranked = kept.length
  stats.finalCount = kept.length
  return { items: kept, stats }
}

export function passLayers(item, rules, options = {}) {
  return filterAndRank([item], rules, options).items.length > 0
}
