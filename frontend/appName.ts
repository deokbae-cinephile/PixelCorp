// 회사명·서비스명 (빌드 시점에 정한다. 서버의 agent-server/app_name.py와 같은 규칙)
// APP_NAME 환경변수 → agent-server/.env의 APP_NAME → 프로젝트 폴더 이름 순서. 소스를 넘겨받은 사람이 폴더 이름만 바꿔도 바뀐다
import { existsSync, readFileSync } from 'node:fs'
import { basename, dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const projectDir = resolve(dirname(fileURLToPath(import.meta.url)), '..')

export function appName(): string {
  const fromProcess = process.env.APP_NAME?.trim()
  if (fromProcess) return fromProcess
  const envFile = resolve(projectDir, 'agent-server', '.env')
  if (existsSync(envFile)) {
    // 따옴표로 감싼 값도 받는다 (APP_NAME="Acme AI")
    const line = readFileSync(envFile, 'utf-8').match(/^APP_NAME=(.*)$/m)
    const value = line?.[1].trim().replace(/^["']|["']$/g, '').trim()
    if (value) return value
  }
  return basename(projectDir)
}
