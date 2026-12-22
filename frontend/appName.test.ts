// @vitest-environment node
// 앱 이름 규칙: APP_NAME 환경변수 → agent-server/.env의 APP_NAME → 프로젝트 폴더 이름 (서버 app_name.py와 같은 규칙)
// 실제 .env에 기대지 않게 임시 폴더로 확인한다
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { appName, readEnvName } from './appName.ts';

function project(env?: string): string {
  const dir = join(mkdtempSync(join(tmpdir(), 'appname-')), 'AcmeFolder');
  mkdirSync(join(dir, 'agent-server'), { recursive: true });
  if (env !== undefined) writeFileSync(join(dir, 'agent-server', '.env'), env);
  return dir;
}

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('appName', () => {
  it('APP_NAME 환경변수가 먼저이고 줄바꿈·공백은 한 칸으로 합친다', () => {
    vi.stubEnv('APP_NAME', '  Acme\n  AI ');
    expect(appName(project('APP_NAME=다른 이름'))).toBe('Acme AI');
  });

  it('환경변수가 빈 값이면 .env를 보지 않고 폴더 이름을 쓴다(서버와 같게)', () => {
    vi.stubEnv('APP_NAME', '');
    expect(appName(project('APP_NAME=다른 이름'))).toBe('AcmeFolder');
  });

  it('환경변수가 없으면 .env, 그것도 없으면 폴더 이름을 쓴다', () => {
    vi.stubEnv('APP_NAME', undefined);
    expect(appName(project('APP_NAME="Acme AI" # 보이는 이름'))).toBe('Acme AI');
    expect(appName(project())).toBe('AcmeFolder');
  });
});

describe('readEnvName', () => {
  it.each([
    ['APP_NAME=Acme', 'Acme'],
    ['APP_NAME = Acme AI', 'Acme AI'],
    ["APP_NAME='Acme # 1'", 'Acme # 1'],
    ['APP_NAME=Acme # 주석', 'Acme'],
    ['export APP_NAME=Acme', 'Acme'],
    ['OTHER=1', ''],
  ])('%s → %s', (line, name) => {
    expect(readEnvName(line)).toBe(name);
  });
});
