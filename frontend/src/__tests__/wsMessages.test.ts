import { describe, it, expect } from 'vitest';
import { applyWsMessage, isAboutIssue, needsIssueReload } from '../services/wsMessages';
import type { ApiIssue } from '../services/api';

const issues: ApiIssue[] = [
  { id: 1, title: 'a', stage: 'development', repo: 'o/a', labels: [], priority: '보통' },
  { id: 1, title: 'b', stage: 'qa', repo: 'o/b', labels: [], priority: '보통' }
];

describe('applyWsMessage', () => {
  it('단계 변경 알림을 같은 저장소의 이슈에만 적용한다', () => {
    const next = applyWsMessage(issues, { type: 'issue_updated', issue_id: 1, repo: 'o/a', new_stage: 'kickoff' });
    expect(next.map(i => i.stage)).toEqual(['kickoff', 'qa']);
  });

  it('옛 단계는 지금 칸으로(옛 기획 및 디자인 → 착수, 디자인 → 개발, 배포 → QA), 모르는 단계는 대기로 보인다', () => {
    expect(applyWsMessage(issues, { type: 'issue_updated', issue_id: 1, repo: 'o/a', new_stage: 'planning' })[0].stage).toBe('kickoff');
    expect(applyWsMessage(issues, { type: 'issue_updated', issue_id: 1, repo: 'o/a', new_stage: 'deploy' })[0].stage).toBe('qa');
    expect(applyWsMessage(issues, { type: 'issue_updated', issue_id: 1, repo: 'o/a', new_stage: 'design' })[0].stage).toBe('development');
    expect(applyWsMessage(issues, { type: 'issue_updated', issue_id: 1, repo: 'o/a', new_stage: 'mystery' })[0].stage).toBe('pending');
  });

  it('우선순위 변경 알림을 적용한다', () => {
    const next = applyWsMessage(issues, { type: 'priority_updated', issue_id: 1, repo: 'o/b', priority: '높음' });
    expect(next.map(i => i.priority)).toEqual(['보통', '높음']);
  });

  it('알 수 없거나 형식이 틀린 알림은 무시한다', () => {
    expect(applyWsMessage(issues, { type: 'agent_started' })).toBe(issues);
    expect(applyWsMessage(issues, { type: 'priority_updated', issue_id: 1, repo: 'o/a', priority: '긴급' })).toBe(issues);
    expect(applyWsMessage(issues, null)).toBe(issues);
  });
});

describe('needsIssueReload', () => {
  it('이슈가 생기거나 단계가 바뀔 수 있는 알림에서만 목록을 다시 읽는다', () => {
    for (const type of ['issue_created', 'issue_updated', 'agent_finished']) {
      expect(needsIssueReload({ type })).toBe(true);
    }
    for (const type of ['delivery_update', 'agent_started', 'priority_updated', 'pong']) {
      expect(needsIssueReload({ type })).toBe(false);
    }
    expect(needsIssueReload(null)).toBe(false);
    expect(needsIssueReload('issue_created')).toBe(false);
  });
});


describe('isAboutIssue', () => {
  it('저장소와 번호가 모두 같은 알림만 그 이슈의 것으로 본다 (번호는 issue 또는 issue_id로 온다)', () => {
    expect(isAboutIssue({ type: 'delivery_update', issue: 1, repo: 'o/a' }, 'o/a', 1)).toBe(true);
    expect(isAboutIssue({ type: 'issue_updated', issue_id: 1, repo: 'o/a' }, 'o/a', 1)).toBe(true);
    expect(isAboutIssue({ type: 'delivery_update', issue: 1, repo: 'o/b' }, 'o/a', 1)).toBe(false);
    expect(isAboutIssue(null, 'o/a', 1)).toBe(false);
  });
});
