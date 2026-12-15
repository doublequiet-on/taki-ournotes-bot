// Local trusted template bundle only. The caller supplies JSON and previously resolved images.
'use strict'
const fs = require('node:fs')
const path = require('node:path')
const { once } = require('node:events')
const net = require('node:net')
const { chromium } = require('playwright-core')
const ORIGIN = 'https://taki.invalid'
const VERSION = 1
const ROOT = path.join(__dirname, 'templates')
const ART = path.join(__dirname, 'assets')
const mime = new Map(Object.entries({
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json', '.ttf': 'font/ttf', '.woff': 'font/woff',
  '.woff2': 'font/woff2', '.otf': 'font/otf', '.svg': 'image/svg+xml',
  '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp',
}))
const restricted = "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'"
function check(value, label) {
  if (!value) throw new Error(label)
}
function raster(bytes) {
  if (bytes.length < 12) return null
  if (bytes.readUInt32BE(0) === 0x89504e47) return 'image/png'
  if (bytes.readUInt16BE(0) === 0xffd8) return 'image/jpeg'
  if (bytes.toString('ascii', 0, 4) === 'RIFF' && bytes.toString('ascii', 8, 12) === 'WEBP') return 'image/webp'
  return null
}
async function readRequest(socket) {
  const chunks = socket.iterator({ destroyOnReturn: false })
  let tail = Buffer.alloc(0)
  async function read(n) {
    const data = Buffer.allocUnsafe(n)
    let at = 0
    while (at < n) {
      if (!tail.length) {
        const next = await chunks.next()
        check(!next.done, 'short-request')
        tail = next.value
      }
      const count = tail.copy(data, at, 0, Math.min(tail.length, n - at))
      tail = tail.subarray(count)
      at += count
    }
    return data
  }
  const size = (await read(4)).readUInt32BE()
  check(size > 0 && size <= 16_000_000, 'header')
  const {protocol, template, model, width, scale, media} = JSON.parse((await read(size)).toString('utf8'))
  check(protocol === VERSION && typeof template === 'string' && /^[a-z][a-z0-9-]{0,60}$/.test(template), 'template')
  check(Number.isInteger(width) && width >= 100 && width <= 32768 && Number.isFinite(scale) && scale >= 0.25 && scale <= 4, 'viewport')
  check(Array.isArray(media) && media.length <= 4096 && model && typeof model === 'object', 'media')
  const pictures = new Map()
  let total = 0
  for (const [key, length] of media) {
    check(typeof key === 'string' && /^\/live\/[a-zA-Z0-9_.-]{1,200}$/.test(key) && !pictures.has(key), 'asset-name')
    check(Number.isInteger(length) && length > 0 && (total += length) <= 96_000_000, 'asset-size')
    const body = await read(length)
    const contentType = raster(body)
    check(contentType, 'asset-type')
    pictures.set(key, { body, contentType })
  }
  return { template, model, width, scale, pictures }
}
async function writeFrame(socket, buffer) {
  check(!socket.destroyed, 'disconnected')
  check(buffer.length > 0 && buffer.length <= 32_000_000, 'response-size')
  const length = Buffer.allocUnsafe(4)
  length.writeUInt32BE(buffer.length)
  socket.write(length)
  if (!socket.write(buffer)) await once(socket, 'drain')
}
async function localFile(route, sheet, failed) {
  const request = route.request()
  const url = new URL(request.url())
  const name = decodeURIComponent(url.pathname)
  if (url.origin !== ORIGIN || request.method() !== 'GET') return route.abort()
  const picture = sheet.pictures.get(name)
  if (picture) return route.fulfill({ ...picture, headers: { 'Cache-Control': 'no-store' } })
  if (!name.startsWith('/' + sheet.template + '/') || name.includes('\\') ||
      name.includes('\0') || name.split('/').some(x => x === '..' || x === '.')) return route.abort()
  const ext = path.extname(name).toLowerCase()
  const contentType = mime.get(ext)
  if (!contentType) return route.abort()
  for (const root of [ROOT, ART]) {
    const file = path.join(root, name)
    if (!file.startsWith(root + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) continue
    return route.fulfill({path: file, contentType, headers: {
      'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
      ...(ext === '.html' ? {'Content-Security-Policy':restricted} : {}),
    }})
  }
  failed.add(ext)
  return route.fulfill({status:404, body:''})
}

function viewportHeight(sheet) {
  return Math.max(120, Math.min(900, Math.floor(3_200_000 / (sheet.width * sheet.scale ** 2))))
}

async function capture(context, sheet, socket) {
  const failed = new Set()
  await context.route('**/*', route => localFile(route, sheet, failed))
  const page = await context.newPage()
  page.setDefaultTimeout(28000)
  page.on('pageerror', () => failed.add('script'))
  page.on('dialog', dialog => dialog.dismiss())
  await page.addInitScript(value => { window.__TAKI__ = value }, sheet.model)
  await page.goto(ORIGIN + '/' + sheet.template + '/index.html', {waitUntil: 'load'})
  const box = await page.evaluate(async () => {
    await window.takiReady
    const roots = document.querySelectorAll('[data-taki-root]')
    if (roots.length !== 1) throw new Error('missing sheet root')
    const root = roots[0]
    const images = [...root.querySelectorAll('img')]
    await Promise.all(images.map(img => { img.loading = 'eager'; return img.decode() }))
    await document.fonts.ready
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
    const {left, top, right, bottom} = root.getBoundingClientRect()
    return {x: Math.round(left + scrollX), y: Math.round(top + scrollY),
            w: Math.ceil(right - left), h: Math.ceil(bottom - top)}
  })
  check(!failed.size, 'missing-resource')
  check(box.x >= 0 && box.y >= 0 && box.w > 0 && box.h > 0, 'layout')
  const cdp = await context.newCDPSession(page)
  // Choose an exact binary scale for oversized sheets; tile boundaries stay on device pixels.
  const ceiling = Math.min(49152 / Math.max(box.w, box.h), Math.sqrt(128_000_000 / (box.w * box.h)))
  const dpr = Math.floor(Math.min(ceiling, sheet.scale) * 64) / 64
  check(dpr >= 1 / 16, 'sheet-size')
  // CDP screenshot scaling belongs to this session even when page.devicePixelRatio already matches.
  await cdp.send('Emulation.setDeviceMetricsOverride',
    {width:sheet.width, height:viewportHeight(sheet), deviceScaleFactor:dpr, mobile:false})
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  const width = Math.round(box.w * dpr), height = Math.round(box.h * dpr)
  const stride = pixels => Math.max(64, Math.floor(pixels / dpr / 64) * 64)
  const dx = Math.min(box.w, stride(6144))
  const dy = Math.min(box.h, stride(4_200_000 / Math.ceil(dx * dpr)))
  const tileWidth = Math.round(dx * dpr), tileHeight = Math.round(dy * dpr)
  check(width * height <= 128_000_000 && width > 0 && height > 0 && tileWidth * tileHeight <= 8_000_000, 'budget')
  check(Math.ceil(box.w / dx) * Math.ceil(box.h / dy) <= 512, 'tile-limit')
  // Only the large-sheet path always recompresses the lossless tiles as JPEG.
  // Smaller sheets may send a PNG or select the codec from the tile byte count.
  const optimizeForSpeed = width * height >= 32_000_000
  await writeFrame(socket, Buffer.from(JSON.stringify({protocol: VERSION, ok:true, width, height, tileWidth, tileHeight})))
  for (let y = 0; y < box.h; y += dy) {
    for (let x = 0; x < box.w; x += dx) {
      check(!socket.destroyed, 'disconnected')
      const w = Math.min(dx,box.w - x), h = Math.min(dy,box.h - y)
      if (sheet.template === 'chart') {
        await page.evaluate(tile => window.takiPaint(tile), {x, y, w, h})
      }
      const { data } = await cdp.send('Page.captureScreenshot', {
        format:'png', captureBeyondViewport:true, fromSurface:true, optimizeForSpeed,
        clip: {x:box.x + x, y:box.y + y, width:w, height:h, scale:1},
      })
      const bytes = Buffer.from(data, 'base64')
      check(bytes.readUInt32BE(16) === Math.round(w*dpr) && bytes.readUInt32BE(20) === Math.round(h*dpr), 'tile')
      await writeFrame(socket, bytes)
    }
  }
}

function listen(browser, endpoint) {
  let tail = Promise.resolve()
  const server = net.createServer(socket => {
    socket.on('error', () => socket.destroy())
    // Serial paints bound the peak browser working set and the time spent queued.
    tail = tail.then(async () => {
      let context
      const timeout = setTimeout(() => {
        socket.destroy()
        if (context) context.close().catch(() => {})
      }, 85000)
      try {
        if (socket.destroyed) return
        const sheet = await readRequest(socket)
        context = await browser.newContext({viewport: {width:sheet.width, height:viewportHeight(sheet)},
          deviceScaleFactor:sheet.scale, serviceWorkers:'block', acceptDownloads:false,
          timezoneId:'UTC', locale:'zh-CN', reducedMotion:'reduce'})
        await capture(context, sheet, socket)
        socket.end()
      } catch (error) {
        // Do not log payloads, URLs, card details, or player names.
        const code = /^(?:short-request|header|template|viewport|media|asset-name|asset-size|asset-type|missing-resource|layout|sheet-size|budget|tile-limit|tile|response-size|disconnected)$/.test(error.message) ? error.message : 'capture'
        console.error('render failure:', code)
        if (!socket.destroyed) {
          if (!socket.bytesWritten) await writeFrame(socket, Buffer.from(JSON.stringify({protocol:VERSION, ok:false})))
          socket.end()
        }
      } finally {
        clearTimeout(timeout)
        if (context) await context.close()
      }
    }).catch(() => socket.destroy())
  })
  server.maxConnections = 2
  server.listen(endpoint, () => {
    if (typeof endpoint === 'string' && process.platform !== 'win32') fs.chmodSync(endpoint, 0o660)
    console.log('ready', VERSION)
  })
  const stop = () => server.close(() => browser.close())
  process.once('SIGTERM', stop)
  process.once('SIGINT', stop)
  return server
}

async function start() {
  const endpoint = '/run/taki-render/render.sock'
  const current = fs.lstatSync(endpoint, {throwIfNoEntry: false})
  if (current?.isSocket()) fs.unlinkSync(endpoint)
  const browser = await chromium.launch({headless:true, args:[
    '--disable-gpu', '--disable-accelerated-2d-canvas', '--disable-partial-raster',
    '--disable-background-networking', '--force-color-profile=srgb',
  ]})
  const server = listen(browser, endpoint)
  browser.on('disconnected', () => { if (server.listening) process.exit(1) })
}
if (require.main === module) start().catch(() => {console.error('renderer unavailable'); process.exitCode = 1})
module.exports = { listen }
