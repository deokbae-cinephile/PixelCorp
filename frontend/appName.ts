// 회사명·서비스명 (빌드 시점에 정한다. 서버의 agent-server/app_name.py와 같은 규칙)
// APP_NAME 환경변수 → agent-server/.env의 APP_NAME → 프로젝트 폴더 이름 순서. 소스를 넘겨받은 사람이 폴더 이름만 바꿔도 바뀐다
import { existsSync, readFileSync } from 'node:fs'
import { basename, dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const defaultProjectDir = resolve(dirname(fileURLToPath(import.meta.url)), '..')

// 줄바꿈·연속 공백은 한 칸으로 (서버와 같게)
const tidy = (value: string): string => value.split(/\s+/).filter(Boolean).join(' ')

// .env 한 줄에서 APP_NAME 값을 python-dotenv와 같은 방식으로 읽는다 (공백, 따옴표, 줄 끝 주석)
export function readEnvName(text: string): string {
  const line = text.match(/^[ \t]*(?:export[ \t]+)?APP_NAME[ \t]*=[ \t]*(.*)$/m)?.[1] ?? ''
  const quoted = line.match(/^(["'])(.*?)\1/)
  if (quoted) return quoted[2]
  // 따옴표가 없으면 ' #' 뒤는 주석이다
  return line.replace(/\s+#.*$/, '').trim()
}

export function appName(projectDir: string = defaultProjectDir): string {
  // 실행할 때 정한 값이 있으면 빈 값이라도 .env를 보지 않는다 (서버의 load_dotenv도 이미 있는 환경변수를 덮어쓰지 않는다)
  if (process.env.APP_NAME !== undefined) return tidy(process.env.APP_NAME) || basename(projectDir)
  const envFile = resolve(projectDir, 'agent-server', '.env')
  const fromFile = existsSync(envFile) ? tidy(readEnvName(readFileSync(envFile, 'utf-8'))) : ''
  return fromFile || basename(projectDir)
}
