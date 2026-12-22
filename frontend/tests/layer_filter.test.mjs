import test from 'node:test'
import assert from 'node:assert/strict'
import { filterAndRank, passLayers, normalizeText } from '../src/layerFilter.js'

const run = (items, rules, options) => filterAndRank(items, rules, options)
const titles = (result) => result.items.map((x) => x.title)

test('1. 原有包含规则保持子串匹配', () => {
  const items = [{ title: '可爱猫咪', url: 'https://x/a.jpg' }, { title: '风景', url: 'https://x/b.jpg' }]
  const r = run(items, [{ field: 'title', mode: 'include', words: '猫,狗' }])
  assert.deepEqual(titles(r), ['可爱猫咪'])
})

test('2. 原有排除规则保持命中即剔除', () => {
  const items = [{ title: 'logo 猫咪' }, { title: '纯猫咪' }]
  const r = run(items, [{ field: 'all', mode: 'exclude', words: 'logo' }])
  assert.deepEqual(titles(r), ['纯猫咪'])
  assert.equal(r.stats.excludeFiltered, 1)
})

test('3. 多层规则取 AND', () => {
  const items = [
    { title: '银发少女', url: 'https://x/a.jpg' },
    { title: '银发少女', url: 'https://x/a.png' },
    { title: '金发少女', url: 'https://x/b.jpg' }
  ]
  const r = run(items, [
    { field: 'title', mode: 'include', words: '银发' },
    { field: 'url', mode: 'include', words: 'jpg' }
  ])
  assert.deepEqual(titles(r), ['银发少女'])
  assert.equal(r.stats.includeFiltered, 2)
})

test('4. 层内关键词取 OR', () => {
  const items = [{ title: '银发' }, { title: '金发' }, { title: '黑发' }]
  const r = run(items, [{ field: 'title', mode: 'include', words: '银发,金发' }])
  assert.deepEqual(titles(r), ['银发', '金发'])
})

test('5. 空规则忽略', () => {
  const items = [{ title: '任意' }]
  const r = run(items, [{ field: 'title', mode: 'include', words: '  ,， 、' }])
  assert.deepEqual(titles(r), ['任意'])
  assert.equal(passLayers({ title: '任意' }, [{ mode: 'exclude', words: '' }]), true)
})

test('6. 优先匹配提升排名且不删除其他候选', () => {
  const items = [{ title: '普通候选' }, { title: '银发少女' }]
  const r = run(items, [{ field: 'title', mode: 'boost', words: '银发', weight: 10 }], { advanced: true, resourceType: 'image' })
  assert.deepEqual(titles(r), ['银发少女', '普通候选'])
  assert.equal(r.items.length, 2)
  assert.equal(r.items[0]._filterReason.textMatchScore, 10)
})

test('7. 降低优先级降低排名且不删除', () => {
  const items = [{ title: '广告候选' }, { title: '正常候选' }]
  const r = run(items, [{ field: 'title', mode: 'demote', words: '广告', weight: 10 }], { advanced: true, resourceType: 'image' })
  assert.deepEqual(titles(r), ['正常候选', '广告候选'])
  assert.equal(r.items[1]._filterReason.textMatchScore, -10)
})

test('8. 同义词可开关，且只在开启时匹配', () => {
  const items = [{ title: '蓝眸少女' }]
  const rules = [{ field: 'title', mode: 'include', words: '蓝眼睛' }]
  assert.equal(run(items, rules, { advanced: true, synonyms: true, resourceType: 'image' }).items.length, 1)
  assert.equal(run(items, rules, { advanced: true, synonyms: false, resourceType: 'image' }).items.length, 0)
  const strict = run([{ title: '银白发少女' }], [{ field: 'title', mode: 'boost', words: '银发', weight: 10 }], { advanced: true, synonyms: true, resourceType: 'image' })
  const near = run([{ title: '银白长发少女' }], [{ field: 'title', mode: 'boost', words: '银发', weight: 10 }], { advanced: true, synonyms: true, resourceType: 'image' })
  assert.equal(strict.items[0]._filterReason.textMatchScore, 7)
  assert.equal(near.items[0]._filterReason.textMatchScore, 4)
  assert.deepEqual(strict.items[0]._filterReason.synonymTerms, ['银发'])
  assert.deepEqual(near.items[0]._filterReason.nearTerms, ['银发'])
})

test('9. 同一规则命中多个同义词只计一次', () => {
  const items = [{ title: '银发 银白发 少女' }]
  const r = run(items, [{ field: 'title', mode: 'boost', words: '银发,银白发', weight: 10 }], { advanced: true, resourceType: 'image' })
  assert.equal(r.items[0]._filterReason.textMatchScore, 10)
})

test('10. 字段缺失按未知处理，不因缺少描述删除候选', () => {
  const items = [{ title: '少女', url: 'https://x/a.jpg' }]
  const rules = [{ field: 'desc', mode: 'include', words: '黑色长裙' }]
  const r = run(items, rules, { advanced: true, resourceType: 'image' })
  assert.equal(r.items.length, 1)
  assert.deepEqual(r.items[0]._filterReason.unknownTerms, ['黑色长裙'])
  assert.equal(r.items[0]._filterReason.conflictingTerms.length, 0)
})

test('11. 否定表达不作为正向匹配证据', () => {
  const rules = [{ field: 'title', mode: 'include', words: '蓝眼睛' }]
  const negated = run([
    { title: '没有蓝眼睛的少女' },
    { title: '非蓝眼角色' }
  ], rules, { advanced: true, synonyms: true, resourceType: 'image' })
  assert.equal(negated.items.length, 0)
  const positive = run([{ title: '蓝眼睛少女' }], rules, { advanced: true, resourceType: 'image' })
  assert.equal(positive.items.length, 1)
})

test('12. 英文使用单词边界，避免子串误匹配', () => {
  const rules = [{ field: 'title', mode: 'include', words: 'cat' }]
  const r = run([{ title: 'category page' }, { title: 'a cat photo' }], rules, { advanced: true, resourceType: 'video' })
  assert.deepEqual(titles(r), ['a cat photo'])
})

test('13. 中英文混合、大小写和全角规范化', () => {
  assert.equal(normalizeText('ＢＬＵＥ　ＥＹＥＳ'), 'blue eyes')
  const r = run([
    { title: '银发 BLUE EYES 少女' },
    { title: '银发 blue eyes 少女' }
  ], [{ field: 'title', mode: 'include', words: 'blue eyes' }], { advanced: true, resourceType: 'image' })
  assert.equal(r.items.length, 2)
  const mixed = run([{ title: '银发少女 blue eyes' }], [
    { field: 'title', mode: 'include', words: '银发,blue eyes' }
  ], { advanced: true, resourceType: 'image' })
  assert.equal(mixed.items.length, 1)
})

test('14. 同分保持原始顺序', () => {
  const items = [{ title: 'A 银发' }, { title: 'B 银发' }, { title: 'C 银发' }]
  const r = run(items, [{ field: 'title', mode: 'boost', words: '银发', weight: 10 }], { advanced: true, resourceType: 'image' })
  assert.deepEqual(titles(r), ['A 银发', 'B 银发', 'C 银发'])
})

test('15. 旧配置兼容：缺省字段/模式/权重按旧语义', () => {
  const items = [{ title: '猫猫', url: 'https://x/a.jpg' }, { title: '狗狗', url: 'https://x/b.jpg' }]
  const rules = [{ words: '猫' }]
  const r = run(items, rules)
  assert.deepEqual(titles(r), ['猫猫'])
  assert.equal(r.items[0]._filterReason, undefined)
  const boosted = run(items, [{ mode: 'boost', words: '猫' }])
  assert.deepEqual(titles(boosted), ['猫猫', '狗狗'])
})

test('15b. 基础模式支持规范化、统计、同义词、排序、否定识别和扩展字段', () => {
  const base = { enhanced: true, resourceType: 'image', synonyms: false }
  const r = run([
    { title: 'ＢＬＵＥ　ＥＹＥＳ 少女' },
    { title: '蓝眸少女' }
  ], [{ field: 'title', mode: 'include', words: 'blue eyes' }], base)
  assert.deepEqual(titles(r), ['ＢＬＵＥ　ＥＹＥＳ 少女'])
  assert.equal(r.stats.input, 2)
  assert.equal(r.stats.includeFiltered, 1)
  assert.equal(r.stats.finalCount, 1)

  const punctuation = run([{ title: '银发，蓝眼睛　少女' }], [
    { field: 'title', mode: 'include', words: '蓝眼睛' }
  ], base)
  assert.equal(punctuation.items.length, 1)

  // 同义词可开关
  assert.equal(run([{ title: '蓝眸少女' }], [
    { field: 'title', mode: 'include', words: '蓝眼睛' }
  ], base).items.length, 0)
  assert.equal(run([{ title: '蓝眸少女' }], [
    { field: 'title', mode: 'include', words: '蓝眼睛' }
  ], { ...base, synonyms: true }).items.length, 1)

  // 否定识别
  assert.equal(run([{ title: '没有蓝眼睛的少女' }], [
    { field: 'title', mode: 'include', words: '蓝眼睛' }
  ], base).items.length, 0)

  // 扩展字段
  assert.equal(run([{ title: '少女', desc: '银白色头发' }], [
    { field: 'desc', mode: 'include', words: '银发' }
  ], { ...base, synonyms: true }).items.length, 1)

  // 文字相关度排序：明确匹配优先于同义词匹配
  const ranked = run([{ title: '银白发少女' }, { title: '银发少女' }], [
    { field: 'title', mode: 'include', words: '银发' }
  ], { ...base, synonyms: true })
  assert.deepEqual(titles(ranked), ['银发少女', '银白发少女'])

  // 基础模式仍不执行 Plus 的优先/降低权重规则
  const noBoost = run([{ title: '普通' }, { title: '银发' }], [
    { field: 'title', mode: 'boost', words: '银发', weight: 10 }
  ], base)
  assert.deepEqual(titles(noBoost), ['普通', '银发'])
})

test('16. 图片/视频/小说/漫画字段与词表隔离回归', () => {
  const image = run([{ title: '少女', desc: '银白色头发' }], [
    { field: 'desc', mode: 'include', words: '银发' }
  ], { advanced: true, synonyms: true, resourceType: 'image' })
  assert.equal(image.items.length, 1)

  const novel = run([
    { title: '长篇', author: '银发作者', description: '简介内容' },
    { title: '短篇', author: '其他作者', description: '无关' }
  ], [{ field: 'author', mode: 'include', words: '银发' }], { advanced: true, resourceType: 'novel' })
  assert.deepEqual(titles(novel), ['长篇'])

  const video = run([
    { title: '银发 视频', url: 'https://v/a.mp4', duration: 100 },
    { title: '风景 视频', url: 'https://v/b.mp4', duration: 100 }
  ], [{ field: 'all', mode: 'include', words: '银发' }], { advanced: true, resourceType: 'video' })
  assert.deepEqual(titles(video), ['银发 视频'])

  const comic = run([
    { title: '作品 A', url: 'https://c/a' },
    { title: '作品 B', url: 'https://c/b' }
  ], [{ field: 'url', mode: 'include', words: '/a' }], { advanced: true, resourceType: 'comic' })
  assert.deepEqual(titles(comic), ['作品 A'])

  // 图片人物词表不强行应用到小说
  const isolated = run([{ title: '蓝眸少女', author: '' }], [
    { field: 'title', mode: 'include', words: '蓝眼睛' }
  ], { advanced: true, synonyms: true, resourceType: 'novel' })
  assert.equal(isolated.items.length, 0)
})

test('18. 高级模式关闭时行为不变', () => {
  const items = [{ title: '没有蓝眼睛的少女' }, { title: '猫猫' }]
  const basic = run(items, [{ field: 'title', mode: 'include', words: '蓝眼睛' }])
  assert.deepEqual(titles(basic), ['没有蓝眼睛的少女'])
  const advanced = run(items, [{ field: 'title', mode: 'include', words: '蓝眼睛' }], { advanced: true, resourceType: 'image' })
  assert.equal(advanced.items.length, 0)
  assert.equal(basic.items[0]._filterReason, undefined)
})
