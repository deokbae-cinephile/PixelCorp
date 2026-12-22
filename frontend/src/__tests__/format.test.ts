import { describe, expect, it } from 'vitest';
import { displayRepo, formatKst, issueRef, stripMarkers, summaryLine } from '../services/format';

describe('formatKst', () => {
  it('GitHub UTC 시각을 한국 시간으로 보여 준다', () => {
    expect(formatKst('2026-12-15T09:50:41+00:00')).toBe('2026-12-15 18:50');
  });

  it('날짜가 넘어가는 시각도 한국 날짜로 바꾼다', () => {
    expect(formatKst('2026-12-15T20:05:00Z')).toBe('2026-12-16 05:05');
  });
});

describe('stripMarkers', () => {
  it('서버가 넣은 숨은 표식(여러 줄 포함)을 지우고 본문만 남긴다', () => {
    const body = '<!-- project-plan -->\n<!-- project-form: {"stack": ["Next.js"]} -->\n새 프로젝트입니다.';
    expect(stripMarkers(body)).toBe('새 프로젝트입니다.');
    expect(stripMarkers('<!-- a\nb -->')).toBe('');
  });
});

describe('summaryLine', () => {
  it('표식과 빈 줄을 건너뛰고 첫 줄을 제목 기호 없이 돌려준다', () => {
    expect(summaryLine('<!-- x -->\n\n## 🎨 디자인 문서\n\n긴 본문')).toBe('🎨 디자인 문서');
    expect(summaryLine('🏗️ **개발 뼈대**: PR #2')).toBe('🏗️ 개발 뼈대: PR #2');
  });
});

describe('displayRepo', () => {
  it('어느 계정이든 계정 이름을 빼고 저장소 이름만 보여 준다', () => {
    expect(displayRepo('deokbae-cinephile/PixelCorp')).toBe('PixelCorp');
    expect(displayRepo('someone/my-app')).toBe('my-app');
    expect(issueRef('someone/my-app', 7)).toBe('my-app#7');
  });

  it('계정 이름이 없으면 그대로 보여 준다', () => {
    expect(displayRepo('my-app')).toBe('my-app');
  });
});
