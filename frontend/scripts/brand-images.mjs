// 앱 이름으로 파비콘·로고·공유 이미지를 다시 그린다 (setup.sh와 서버 시작 때 자동 실행, 이름이 바뀌었을 때만)
// 사용법: node scripts/brand-images.mjs [--force] [--out 폴더]
//   마지막으로 그린 이름은 public/.brand-name에 남긴다. 이름이 같으면 아무것도 하지 않는다
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { appName } from '../appName.ts'

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const args = process.argv.slice(2)
const force = args.includes('--force')
const out = args.includes('--out') ? resolve(args[args.indexOf('--out') + 1]) : resolve(frontend, 'public')
const stamp = resolve(out, '.brand-name')
const name = appName()

if (!force && existsSync(stamp) && readFileSync(stamp, 'utf-8').trim() === name) {
  console.log(`그림이 이미 '${name}' 이름이에요`)
  process.exit(0)
}

// 그림 종류: 파일 이름, 크기, 바탕·글자 색, 글자가 차지할 최대 폭 비율 (지금 그림과 같은 비율)
const IMAGES = [
  { file: 'favicon.png', width: 512, height: 512, bg: '#000', fg: '#fff', fill: 0.8 },
  { file: 'logo-512-dark.png', width: 512, height: 512, bg: '#000', fg: '#fff', fill: 0.7 },
  { file: 'logo-512-light.png', width: 512, height: 512, bg: '#fff', fg: '#000', fill: 0.7 },
  { file: 'og-image.png', width: 1200, height: 630, bg: '#fff', fg: '#000', fill: 0.3 },
]

// Teko는 라틴 글자만 있어, 한글 이름은 Galmuri로 그린다
const font = (file) => `data:font/woff2;base64,${readFileSync(resolve(frontend, 'public/fonts', file)).toString('base64')}`
const css = `
  @font-face { font-family: Teko; font-weight: 700; src: url(${font('teko-700-latin.woff2')}) format('woff2'); }
  @font-face { font-family: Galmuri; src: url(${font('galmuri11-ko.woff2')}) format('woff2'); }
  html, body { margin: 0; }
  body { display: flex; align-items: center; justify-content: center; overflow: hidden; }
  span { font-family: Teko, Galmuri, sans-serif; font-weight: 700; white-space: nowrap; line-height: 1; }
`

let chromium
try {
  ;({ chromium } = await import('@playwright/test'))
} catch {
  console.error('Playwright가 없어 그림을 그리지 못했어요 (frontend에서 npm install)')
  process.exit(1)
}

let browser
try {
  browser = await chromium.launch()
} catch {
  console.error('브라우저가 없어 그림을 그리지 못했어요: cd frontend && npx playwright install chromium')
  process.exit(1)
}
const page = await browser.newPage()
for (const img of IMAGES) {
  await page.setViewportSize({ width: img.width, height: img.height })
  await page.setContent(`<style>${css} body { width: ${img.width}px; height: ${img.height}px; background: ${img.bg}; color: ${img.fg}; }</style><span></span>`)
  // 이름은 글자로만 넣는다 (HTML로 해석하지 않게)
  await page.locator('span').evaluate((el, text) => { el.textContent = text }, name)
  // 글꼴을 직접 불러온다 (document.fonts.ready만으로는 아직 쓰이지 않은 글꼴을 기다리지 않아 다른 글꼴로 그려졌다)
  await page.evaluate(async (text) => {
    await Promise.all([document.fonts.load('700 100px Teko', text), document.fonts.load('100px Galmuri', text)])
  }, name)
  // 글자 폭이 그림 폭의 fill 비율이 되게 크기를 맞춘다 (긴 이름은 작게, 짧은 이름은 높이 40%까지)
  await page.locator('span').evaluate((el, { width, height, fill }) => {
    el.style.fontSize = '100px'
    const size = Math.min((100 * width * fill) / el.getBoundingClientRect().width, height * 0.4)
    el.style.fontSize = `${size}px`
  }, img)
  await page.screenshot({ path: resolve(out, img.file) })
}
await browser.close()
writeFileSync(stamp, name + '\n')
console.log(`'${name}' 이름으로 그림 ${IMAGES.length}개를 그렸어요`)
