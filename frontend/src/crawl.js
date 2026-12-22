import { api } from './api'
import { filterAndRank } from './layerFilter'

export { passLayers } from './layerFilter'

const WATERMARK_MARKS = ['watermark', 'shuiyin', 'logo', 'mark', 'sign']

export function nowTime() {
  const d = new Date()
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

export function fmtSize(bytes) {
  if (bytes == null || isNaN(bytes)) return ''
  if (bytes < 1024) return `${bytes}B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)}KB`
  return `${(bytes / 1024 / 1024).toFixed(2)}MB`
}

export function formatReport(keyword, type, ok, fail) {
  const lines = []
  lines.push(`========== 下载记录 | 任务: ${keyword} | 类型: ${type} ==========`)
  lines.push(`时间: ${nowTime()}`)
  lines.push('')
  lines.push(`【成功文件】 ${ok.length} 个`)
  ok.forEach((r, i) => {
    const spec = r.width && r.height ? `${r.width}x${r.height}` : r.spec || ''
    lines.push(
      `#${i + 1}  时间=${r.time}  数据源=${r.source || ''}  网址=${r.url || ''}  标题=${r.title || ''}  规格=${spec}  大小=${fmtSize(r.size)}  文件=${r.path || ''}`
    )
  })
  lines.push('')
  lines.push(`【失败记录】 ${fail.length} 个`)
  fail.forEach((r, i) => {
    lines.push(`#${i + 1}  时间=${r.time}  数据源=${r.source || ''}  网址=${r.url || ''}  失败原因=${r.error || ''}`)
  })
  return lines.join('\n') + '\n'
}

export const canPickFolder = () =>
  typeof window !== 'undefined' && typeof window.showDirectoryPicker === 'function'

function sleep(ms, signal) {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms)
    if (!signal) return
    if (signal.aborted) {
      clearTimeout(timer)
      resolve()
      return
    }
    signal.addEventListener(
      'abort',
      () => {
        clearTimeout(timer)
        resolve()
      },
      { once: true }
    )
  })
}

async function md5Hex(blob) {
  const buf = await blob.arrayBuffer()
  const d = await crypto.subtle.digest('SHA-256', buf)
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, '0')).join('')
}

async function inspectQuality(blob, seenPHash) {
  const bitmap = await createImageBitmap(blob)
  try {
    const { width, height } = bitmap
    if (!width || !height || Math.max(width / height, height / width) > 6) {
      return { ok: false, reason: '尺寸比例异常' }
    }
    if (Math.min(width, height) < 100) return { ok: false, reason: '图片尺寸过小' }
    const canvas = document.createElement('canvas')
    canvas.width = 40
    canvas.height = 40
    const ctx = canvas.getContext('2d', { willReadFrequently: true })
    ctx.drawImage(bitmap, 0, 0, 40, 40)
    const pixels = ctx.getImageData(0, 0, 40, 40).data
    const gray = new Float32Array(1600)
    for (let i = 0; i < gray.length; i++) {
      const p = i * 4
      gray[i] = 0.299 * pixels[p] + 0.587 * pixels[p + 1] + 0.114 * pixels[p + 2]
    }
    let sharp = 0
    let n = 0
    for (let y = 1; y < 39; y++) {
      for (let x = 1; x < 39; x++) {
        const i = y * 40 + x
        const lap = 4 * gray[i] - gray[i - 1] - gray[i + 1] - gray[i - 40] - gray[i + 40]
        sharp += lap * lap
        n++
      }
    }
    if (sharp / n < 14) return { ok: false, reason: '画面疑似模糊' }
    const samples = []
    for (let gy = 0; gy < 8; gy++) {
      for (let gx = 0; gx < 9; gx++) {
        let sum = 0
        for (let y = gy * 5; y < gy * 5 + 5; y++) {
          for (let x = gx * 4; x < gx * 4 + 4; x++) sum += gray[y * 40 + x]
        }
        samples.push(sum / 20)
      }
    }
    let hash = ''
    for (let y = 0; y < 8; y++) {
      for (let x = 0; x < 8; x++) hash += samples[y * 9 + x] > samples[y * 9 + x + 1] ? '1' : '0'
    }
    for (const prev of seenPHash) {
      let distance = 0
      for (let i = 0; i < hash.length; i++) if (hash[i] !== prev[i]) distance++
      if (distance <= 5) return { ok: false, reason: '与已保存图片近似重复' }
    }
    seenPHash.push(hash)
    return { ok: true, width, height }
  } finally {
    bitmap.close()
  }
}

function extFromType(type) {
  const t = (type || '').split('/')[1] || ''
  if (['png', 'gif', 'webp'].includes(t)) return t
  return 'jpg'
}

function passFilter(item, { minWidth, minHeight, noWatermark }) {
  if (minWidth > 0 && item.width && item.width < minWidth) return false
  if (minHeight > 0 && item.height && item.height < minHeight) return false
  if (!noWatermark) {
    const text = `${item.url} ${item.title || ''}`.toLowerCase()
    if (WATERMARK_MARKS.some((m) => text.includes(m))) return false
  }
  return true
}

function friendlyFetchError(e) {
  const msg = e?.message || String(e)
  if (/did not match the expected pattern/i.test(msg)) return '请求被系统中断(iOS 网络错误)'
  if (msg === 'Load failed') return '网络加载失败(连接被重置或超时)'
  return msg
}

async function fetchImage(url, signal) {
  let lastErr
  for (let i = 0; i < 2; i++) {
    if (signal?.aborted) throw new DOMException('已停止', 'AbortError')
    try {
      const ctrl = new AbortController()
      const timer = setTimeout(() => ctrl.abort(), 45000)
      const relay = () => ctrl.abort()
      signal?.addEventListener('abort', relay, { once: true })
      let res
      try {
        res = await fetch(api.proxyUrl(url), { signal: ctrl.signal })
      } finally {
        clearTimeout(timer)
        signal?.removeEventListener('abort', relay)
      }
      if (signal?.aborted) throw new DOMException('已停止', 'AbortError')
      if (!res.ok) {
        let detail = ''
        try {
          const j = await res.json()
          if (j && j.error) detail = `: ${String(j.error).slice(0, 90)}`
        } catch {
          /* 非 JSON 响应，只报状态码 */
        }
        if (detail.includes('HTTP ')) throw new Error(detail.slice(2))
        throw new Error(`HTTP ${res.status}${detail}`)
      }
      return await res.blob()
    } catch (e) {
      if (signal?.aborted) throw new DOMException('已停止', 'AbortError')
      const timedOut = e?.name === 'AbortError'
      lastErr = timedOut ? new Error('下载超时(45秒)') : new Error(friendlyFetchError(e))
      if (i === 0) await sleep(500)
      else throw lastErr
    }
  }
  throw lastErr
}

async function collectItems(keyword, source, target, filters, signal, onLog) {
  const items = []
  const seenUrls = new Set()
  const stats = {
    searchReturned: 0,
    sizeFiltered: 0,
    watermarkFiltered: 0,
    deduped: 0
  }
  let page = 1
  let hasMore = true
  while (items.length < target * 3 && hasMore && page <= 10 && !signal?.aborted) {
    const r = await api.search({ keyword, source, page }, signal)
    if (signal?.aborted) break
    const rawItems = r.items || []
    stats.searchReturned += rawItems.length
    for (const item of rawItems) {
      const sizeFailed =
        (filters.minWidth > 0 && item.width && item.width < filters.minWidth) ||
        (filters.minHeight > 0 && item.height && item.height < filters.minHeight)
      if (sizeFailed) {
        stats.sizeFiltered += 1
        continue
      }
      if (!filters.noWatermark) {
        const text = `${item.url || ''} ${item.title || ''}`.toLowerCase()
        if (WATERMARK_MARKS.some((m) => text.includes(m))) {
          stats.watermarkFiltered += 1
          continue
        }
      }
      if (seenUrls.has(item.url)) continue
      seenUrls.add(item.url)
      items.push(item)
    }
    hasMore = r.has_more !== false
    page += 1
    await sleep(300, signal)
  }
  stats.deduped = items.length
  if (signal?.aborted) return { items, stats }
  onLog?.(
    items.length
      ? `${source}: 解析到 ${items.length} 张候选(已翻 ${page - 1} 页)`
      : `${source}: 解析到 0 张候选(已翻 ${page - 1} 页)——源站无结果、改版或被拦截`
  )
  return { items, stats }
}

async function pool(items, workers, fn) {
  let i = 0
  const run = async () => {
    while (i < items.length) {
      const idx = i++
      await fn(items[idx], idx)
    }
  }
  await Promise.all(
    Array.from({ length: Math.min(Math.max(workers, 1), items.length || 1) }, run)
  )
}

function balanceGroups(items, target) {
  if (!items.length || !items.some((i) => i.group)) return items
  const groups = new Map()
  for (const it of items) {
    const g = it.group || '_other'
    if (!groups.has(g)) groups.set(g, [])
    groups.get(g).push(it)
  }
  if (groups.size <= 1) return items
  const per = Math.ceil(target / groups.size)
  const out = []
  for (const arr of groups.values()) {
    out.push(...arr.slice(0, per))
  }
  return out
}

export async function runCrawl({
  keyword,
  sources,
  count,
  minWidth = 0,
  minHeight = 0,
  noWatermark = false,
  workers = 4,
  qualityGate = true,
  allowRandom = false,
  aiFilter = false,
  aiStrictness = 'standard',
  customUrls = '',
  layers = [],
  filterOptions = {},
  sink,
  onProgress,
  onLog,
  signal,
}) {
  const meta = []
  const failures = []
  const filterStatsBySource = []
  let downloaded = 0
  let dup = 0
  let failed = 0
  let skipped = 0
  const seenHashes = new Set()
  const seenPHashes = []
  const emit = () =>
    onProgress?.({ downloaded, dup, failed, skipped, total: count * sources.length, images: meta.length })

  for (const source of sources) {
    if (signal?.aborted) break
    const sourceStat = {
      source,
      searchReturned: 0,
      deduped: 0,
      sizeFiltered: 0,
      watermarkFiltered: 0,
      includeFiltered: 0,
      excludeFiltered: 0,
      rankedCount: 0,
      finalCount: 0,
      downloadCandidates: 0
    }
    if (!allowRandom && ['dogceo', 'catapi', 'bingwp', 'bingbg', 'picsum'].includes(source)) {
      onLog?.(`${source}: 随机图源与关键词无关，已跳过（可开启「随机源」）`)
      skipped += 1
      emit()
      continue
    }
    onLog?.(`数据源: ${source}`)
    let items = []
    try {
      if (source === 'custom') {
        const urls = customUrls
          .split('\n')
          .map((s) => s.trim())
          .filter(Boolean)
        if (!urls.length) {
          throw new Error('未填写自定义网址')
        }
        for (const u of urls) {
          if (signal?.aborted) break
          const r = await api.pageImages(u, signal)
          items.push(...(r.items || []).map((i) => ({ ...i, sourceUrl: u })))
          onLog?.(`自定义网址: ${u} → 提取 ${(r.items || []).length} 张`)
        }
        sourceStat.searchReturned = items.length
        const seenUrls = new Set()
        items = items.filter((i) => {
          if (seenUrls.has(i.url)) return false
          seenUrls.add(i.url)
          return true
        })
        if (!items.length) {
          throw new Error('这些网址中没有提取到图片')
        }
        onLog?.(`自定义网址: 共 ${items.length} 张候选(去重后)`)
      } else {
        const collected = await collectItems(
          keyword,
          source,
          count,
          { minWidth, minHeight, noWatermark },
          signal,
          onLog
        )
        items = collected.items
        Object.assign(sourceStat, {
          searchReturned: collected.stats.searchReturned,
          sizeFiltered: collected.stats.sizeFiltered,
          watermarkFiltered: collected.stats.watermarkFiltered,
          deduped: collected.stats.deduped
        })
      }
      if (items.length && source !== 'custom') {
        try {
          const beforeRank = items.length
          const ranked = await api.imageRank({ keyword, items }, signal)
          if (Array.isArray(ranked.items)) items = ranked.items
          sourceStat.deduped = items.length
          if (items.length !== beforeRank) {
            onLog?.(`${source}: 相关性排序/URL 去重 ${beforeRank} → ${items.length} 条`)
          }
        } catch (e) {
          onLog?.(`${source}: 排序跳过（${e.message}）`)
        }
      }
      if (source === 'custom') sourceStat.deduped = items.length
      if (aiFilter && items.length && source !== 'custom') {
        try {
          const filtered = await api.imageFilter(
            { keyword, items: items.slice(0, 80), strictness: aiStrictness },
            signal
          )
          if (Array.isArray(filtered.items)) items = filtered.items
          onLog?.(`${source}: AI 精筛后 ${items.length} 条（调用 ${filtered.stats?.sent || 0} 条）`)
        } catch (e) {
          onLog?.(`${source}: AI 精筛失败，保留原候选（${e.message}）`)
        }
      }
      const before = items.length
      const filtered = filterAndRank(items, layers, { ...filterOptions, resourceType: 'image' })
      items = filtered.items
      Object.assign(sourceStat, {
        includeFiltered: filtered.stats.includeFiltered,
        excludeFiltered: filtered.stats.excludeFiltered,
        rankedCount: filtered.stats.ranked,
        finalCount: filtered.stats.finalCount
      })
      if (items.length !== before) {
        onLog?.(
          `${source}: 多层筛选 ${before} → ${items.length} 条` +
            (filtered.stats.includeFiltered ? ` | 包含剔除 ${filtered.stats.includeFiltered}` : '') +
            (filtered.stats.excludeFiltered ? ` | 排除剔除 ${filtered.stats.excludeFiltered}` : '')
        )
      }
      filterStatsBySource.push(sourceStat)
      if (!items.length) {
        onLog?.(`${source}: 筛选后无匹配结果，跳过该源`)
        skipped += 1
        emit()
        continue
      }
      const beforeBalance = items.length
      items = balanceGroups(items, count)
      sourceStat.downloadCandidates = items.length
      if (items.length !== beforeBalance) {
        onLog?.(`${source}: 按图集均分 ${beforeBalance} → ${items.length} 张`)
      }
    } catch (e) {
      if (e.name === 'AbortError') break
      const etype = e.errorType || ''
      const typeLabel = etype === 'timeout' ? '(超时)' : etype === 'connection_error' ? '(连接失败)' : etype === 'source_blocked' ? '(源站拦截)' : etype === 'ssl_error' ? '(SSL错误)' : ''
      onLog?.(`${source}: 搜索失败${typeLabel} ${e.message}`)
      failed += 1
      emit()
      continue
    }
    let srcDownloaded = 0
    let srcFailed = 0
    let srcDup = 0
    let srcTried = 0
    let srcLogged = 0
    let srcLastErr = ''
    let seq = 0
    await pool(items, source === 'wikimedia' ? Math.min(workers, 2) : workers, async (item) => {
      if (signal?.aborted) return
      if (srcDownloaded >= count) return
      if (!srcDownloaded && srcFailed >= 5) return
      srcTried += 1
      try {
        const blob = await fetchImage(item.url, signal)
        if (signal?.aborted) return
        if (qualityGate) {
          try {
            const q = await inspectQuality(blob, seenPHashes)
            if (!q.ok) {
              onLog?.(`${source}: 质量门剔除（${q.reason}）`)
              return
            }
            item.width = q.width
            item.height = q.height
          } catch {
            // 图片格式/浏览器解码异常时不阻断下载。
          }
        }
        const digest = await md5Hex(blob)
        if (seenHashes.has(digest)) {
          dup += 1
          srcDup += 1
          emit()
          return
        }
        seenHashes.add(digest)
        seq += 1
        const ext = extFromType(blob.type)
        const path = `${keyword}/图片/${keyword}_${source}_${String(seq).padStart(3, '0')}.${ext}`
        const saved = await sink.save({ path, seq, blob, item, source })
        meta.push({
          time: nowTime(),
          keyword,
          source,
          title: item.title ?? '',
          url: item.url,
          path,
          width: item.width ?? null,
          height: item.height ?? null,
          size_bytes: blob.size,
          hash: digest,
          remote_url: saved?.remoteUrl ?? null,
        })
        downloaded += 1
        srcDownloaded += 1
        onProgress?.({
          type: 'image',
          path,
          previewUrl: saved?.previewUrl,
          filterReason: item._filterReasonText || ''
        })
        emit()
      } catch (e) {
        if (e.name === 'AbortError') return
        failed += 1
        srcFailed += 1
        srcLastErr = e.message
        failures.push({ time: nowTime(), source, url: item.url, error: e.message })
        if (srcLogged < 5) {
          srcLogged += 1
          onLog?.(`${source}: 下载失败: ${e.message} | ${item.url.slice(0, 100)}`)
        }
        emit()
      }
    })
    if (signal?.aborted) break
    if (!srcDownloaded && srcFailed >= 5) {
      onLog?.(
        `${source}: 连续 ${srcFailed} 张全部失败(${srcLastErr.slice(0, 60)})，图床疑似拒绝本站出口，跳过剩余 ${Math.max(items.length - srcTried, 0)} 张`
      )
    }
    const srcMeta = meta.filter((m) => m.source === source)
    if (srcMeta.length) {
      try {
        await sink.writeMetadata(
          `${keyword}/图片/metadata.json`,
          srcMeta.map(({ remote_url, ...rest }) => rest)
        )
      } catch (e) {
        onLog?.(`${source}: 写入 metadata 失败(不影响主任务): ${e.message}`)
      }
    }
    onLog?.(`${source}: 下载 ${srcDownloaded} | 去重跳过 ${srcDup} | 失败 ${srcFailed}`)
  }

  const all = meta.map(({ remote_url, ...rest }) => rest)
  if (all.length) {
    try {
      await sink.writeMetadata(`${keyword}/图片/metadata.json`, all)
    } catch (e) {
      onLog?.(`写入 metadata 失败(不影响主任务): ${e.message}`)
    }
  }
  if (sink && typeof sink.appendReport === 'function') {
    try {
      const ok = all.map((m) => ({
        time: m.time,
        source: m.source,
        url: m.url,
        title: m.title,
        width: m.width,
        height: m.height,
        size: m.size_bytes,
        path: m.path,
      }))
      await sink.appendReport(`${keyword}/图片/下载信息.txt`, formatReport(keyword, '图片', ok, failures))
    } catch {
      /* ignore */
    }
  }
  onLog?.(`任务结束: 共下载 ${downloaded} 张 | 去重 ${dup} | 失败 ${failed}`)
  const total = (key) => filterStatsBySource.reduce((sum, s) => sum + (s[key] || 0), 0)
  const filterStats = {
    searchReturned: total('searchReturned'),
    deduped: total('deduped'),
    sizeFiltered: total('sizeFiltered'),
    watermarkFiltered: total('watermarkFiltered'),
    includeFiltered: total('includeFiltered'),
    excludeFiltered: total('excludeFiltered'),
    rankedCount: total('rankedCount'),
    finalCount: total('finalCount'),
    downloadCandidates: total('downloadCandidates'),
    sources: filterStatsBySource
  }
  return { meta, filterStats }
}

export function createFolderSink() {
  return {
    dirHandle: null,
    async init() {
      this.dirHandle = await window.showDirectoryPicker({ id: 'getphoto' })
      return this.dirHandle
    },
    async prepare(subdirs) {
      const perm = await this.dirHandle.requestPermission({ mode: 'readwrite' })
      if (perm !== 'granted') throw new Error('文件夹写入权限被拒绝')
      for (const d of subdirs) {
        let dir = this.dirHandle
        for (const p of d.split('/')) {
          dir = await dir.getDirectoryHandle(p, { create: true })
        }
      }
    },
    async save({ path, blob }) {
      const parts = path.split('/')
      let dir = this.dirHandle
      for (const p of parts.slice(0, -1)) {
        dir = await dir.getDirectoryHandle(p, { create: true })
      }
      const fh = await dir.getFileHandle(parts[parts.length - 1], { create: true })
      const w = await fh.createWritable()
      await w.write(blob)
      await w.close()
      const file = await fh.getFile()
      return { previewUrl: URL.createObjectURL(file) }
    },
    async saveStream(path, res) {
      const parts = path.split('/')
      let dir = this.dirHandle
      for (const p of parts.slice(0, -1)) {
        dir = await dir.getDirectoryHandle(p, { create: true })
      }
      const fh = await dir.getFileHandle(parts[parts.length - 1], { create: true })
      const w = await fh.createWritable()
      const reader = res.body.getReader()
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        await w.write(value)
      }
      await w.close()
    },
    async saveStreamProgress(path, res, onProgress) {
      const parts = path.split('/')
      let dir = this.dirHandle
      for (const p of parts.slice(0, -1)) {
        dir = await dir.getDirectoryHandle(p, { create: true })
      }
      const fh = await dir.getFileHandle(parts[parts.length - 1], { create: true })
      const w = await fh.createWritable()
      const reader = res.body.getReader()
      let dl = 0
      try {
        while (true) {
          const { done, value } = await reader.read()
          if (done) break
          await w.write(value)
          dl += value.length
          onProgress?.(dl)
        }
        await w.close()
      } catch (e) {
        try {
          await w.abort()
        } catch {
          /* ignore */
        }
        throw e
      }
    },
    async writeMetadata(path, meta) {
      if (!meta.length) return
      const parts = path.split('/')
      let dir = this.dirHandle
      for (const p of parts.slice(0, -1)) {
        dir = await dir.getDirectoryHandle(p, { create: true })
      }
      const fh = await dir.getFileHandle(parts[parts.length - 1], { create: true })
      const w = await fh.createWritable()
      await w.write(JSON.stringify(meta, null, 2))
      await w.close()
    },
    async appendReport(path, text) {
      const parts = path.split('/')
      let dir = this.dirHandle
      for (const p of parts.slice(0, -1)) {
        dir = await dir.getDirectoryHandle(p, { create: true })
      }
      let existing = ''
      try {
        const fh = await dir.getFileHandle(parts[parts.length - 1])
        const file = await fh.getFile()
        existing = await file.text()
      } catch {
        /* 文件不存在则新建 */
      }
      const blob = new Blob([existing, text], { type: 'text/plain;charset=utf-8' })
      const fh = await dir.getFileHandle(parts[parts.length - 1], { create: true })
      const w = await fh.createWritable()
      await w.write(blob)
      await w.close()
    },
  }
}

export function createMemorySink() {
  const files = []
  return {
    async save({ path, blob }) {
      files.push({ path, blob })
      return { previewUrl: URL.createObjectURL(blob) }
    },
    async writeMetadata(path, meta) {
      if (meta.length) {
        files.push({
          path,
          blob: new Blob([JSON.stringify(meta, null, 2)], { type: 'application/json' }),
        })
      }
    },
    async appendReport(path, text) {
      files.push({
        path,
        blob: new Blob([text], { type: 'text/plain;charset=utf-8' }),
      })
    },
    getFiles: () => files,
  }
}

export function createBlobSink(taskId) {
  const urls = []
  const reports = []
  return {
    async save({ path, seq, blob, source }) {
      const ext = extFromType(blob.type)
      const key = source ? `${source}_${seq}` : `${seq}`
      const preview = URL.createObjectURL(blob)
      try {
        const r = await api.uploadBlob(taskId, key, ext, blob)
        urls.push(r.url)
        return { previewUrl: preview, remoteUrl: r.url }
      } catch (e) {
        URL.revokeObjectURL(preview)
        throw e
      }
    },
    async writeMetadata(path, meta) {
      if (meta.length) {
        const blob = new Blob([JSON.stringify(meta, null, 2)], { type: 'application/json' })
        const r = await api.uploadBlob(taskId, `meta_${meta.length}_${Date.now()}`, 'json', blob)
        urls.push(r.url)
      }
    },
    async appendReport(path, text) {
      reports.push({
        path,
        blob: new Blob([text], { type: 'text/plain;charset=utf-8' }),
      })
    },
    getReportFiles: () => reports,
    getUrls: () => urls,
    async cleanup() {
      return api.cleanupBlob(`crawl/${taskId}`)
    },
  }
}

export async function downloadZip(files, zipName, onProgress) {
  const { default: JSZip } = await import('jszip')
  const zip = new JSZip()
  for (const f of files) zip.file(f.path, f.blob)
  const blob = await zip.generateAsync({ type: 'blob' }, (m) => onProgress?.(m.percent))
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = zipName
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 10000)
}

export function sanitizeName(name) {
  return name
    .replace(/[\\/:*?"<>|\r\n\t]+/g, '_')
    .replace(/\.+$/, '')
    .trim()
    .slice(0, 120) || 'video'
}

export function formatDur(sec) {
  if (!sec && sec !== 0) return ''
  const m = Math.floor(sec / 60)
  const s = Math.floor(sec % 60)
  if (m >= 60) return `${Math.floor(m / 60)}小时${m % 60}分`
  return m ? `${m}分${s}秒` : `${s}秒`
}

export function durationPass(sec, type) {
  if (type === 'any') return true
  if (!sec && sec !== 0) return false
  if (type === 'short') return sec < 600
  if (type === 'medium') return sec >= 600 && sec < 3600
  if (type === 'long') return sec >= 3600
  return true
}
