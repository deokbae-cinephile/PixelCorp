// @vitest-environment node
// 앱 이름 규칙: APP_NAME 환경변수 → agent-server/.env의 APP_NAME → 프로젝트 폴더 이름 (서버 app_name.py와 같은 규칙)
import { existsSync, readFileSync } from 'node:fs';
import { basename, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { appName } from './appName.ts';

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('appName', () => {
  it('APP_NAME을 적으면 그 값을 쓴다(앞뒤 공백은 지운다)', () => {
    vi.stubEnv('APP_NAME', '  Acme AI ');
    expect(appName()).toBe('Acme AI');
  });

  it('APP_NAME이 없으면 프로젝트 폴더 이름을 쓴다', () => {
    vi.stubEnv('APP_NAME', '');
    const projectDir = resolve(dirname(fileURLToPath(import.meta.url)), '..');
    const envFile = resolve(projectDir, 'agent-server', '.env');
    // .env에 APP_NAME을 적어 둔 기기에서는 그 값이 먼저라 이 확인을 건너뛴다
    const fromEnvFile = existsSync(envFile) && /^APP_NAME=\S/m.test(readFileSync(envFile, 'utf-8'));
    if (!fromEnvFile) expect(appName()).toBe(basename(projectDir));
  });
});
