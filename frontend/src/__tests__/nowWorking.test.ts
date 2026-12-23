import { describe, expect, it } from 'vitest';
import type { ServerStatus } from '../services/api';
import { describeWork } from '../services/nowWorking';

const base: ServerStatus = { llm: 'healthy', current: null, queued: [], deliveries: [], fixing: [] };
const cur = (issue: number, stage: string, step?: string) => ({
  ...base,
  current: { repo: 'deokbae-cinephile/CineHouse', issue, stage, started_at: 0, step }
});

describe('describeWork', () => {
  it('착수와 개발 모두 개발자가 맡는다고 말한다', () => {
    expect(describeWork(cur(10, 'kickoff')).text).toBe('지금은 개발자가 CineHouse#10을 착수 검토 중입니다.');
    expect(describeWork(cur(11, 'development')).text).toBe('지금은 개발자가 CineHouse#11을 작업 중입니다.');
    expect(describeWork(cur(11, 'development')).target).toEqual({ repo: 'deokbae-cinephile/CineHouse', id: 11 });
  });

  it('모델 작업이 없으면 PR 수정은 개발자, CI·리뷰 대기는 개발자의 기다림으로 말한다', () => {
    expect(describeWork({ ...base, fixing: ['deokbae-cinephile/CineHouse#7'], deliveries: ['deokbae-cinephile/CineHouse#7'] }).text).toBe(
      '지금은 개발자가 CineHouse#7을 작업 중입니다.'
    );
    expect(describeWork({ ...base, deliveries: ['deokbae-cinephile/CineHouse#7'] }).text).toBe(
      '지금은 개발자가 CineHouse#7의 CI와 리뷰 결과를 기다리는 중입니다.'
    );
    // 병합 뒤 확인 단계는 없앴다: 옛 서버가 verifying을 보내도 따로 말하지 않는다
    expect(
      describeWork({ ...base, deliveries: ['deokbae-cinephile/CineHouse#32'], verifying: ['deokbae-cinephile/CineHouse#32'] }).text
    ).toBe('지금은 개발자가 CineHouse#32의 CI와 리뷰 결과를 기다리는 중입니다.');
  });

  it('아무 일도 없으면 쉬고 있다고 하고 이동할 이슈가 없다', () => {
    expect(describeWork(base)).toEqual({ text: '지금은 쉬고 있습니다.', target: null });
  });

  it('새 프로젝트를 준비하는 동안은 PR 대기가 아니라 개발자의 준비로 말한다 (test-4: 디자인 기준 작성 중 PR 감시로 보였다)', () => {
    const status = { ...base, deliveries: ['deokbae-cinephile/test-4#1'], preparing: ['deokbae-cinephile/test-4#1'] };
    expect(describeWork(status).text).toBe('지금은 개발자가 새 프로젝트 test-4를 준비하는 중입니다.');
    expect(describeWork(status).target).toEqual({ repo: 'deokbae-cinephile/test-4', id: 1 });
  });

  it('새 프로젝트의 디자인 기준을 쓰는 동안은 개발자의 디자인 기준 작성으로 말한다', () => {
    const key = 'deokbae-cinephile/test-4#1';
    const status = { ...base, deliveries: [key], preparing: [key], designing: [key] };
    expect(describeWork(status).text).toBe('지금은 개발자가 test-4의 디자인 기준을 정하는 중입니다.');
    expect(describeWork(status).target).toEqual({ repo: 'deokbae-cinephile/test-4', id: 1 });
  });

  it('봇 PR은 보드에 카드가 없으므로 이동할 이슈를 담지 않는다', () => {
    const status = { ...base, deliveries: ['bot:deokbae-cinephile/CineHouse#33'] };
    expect(describeWork(status)).toEqual({ text: '지금은 개발자가 CineHouse#33의 CI와 리뷰 결과를 기다리는 중입니다.', target: null });
    expect(describeWork({ ...status, fixing: ['deokbae-cinephile/CineHouse#33'] })).toEqual({ text: '지금은 개발자가 CineHouse#33을 작업 중입니다.', target: null });
  });
});
