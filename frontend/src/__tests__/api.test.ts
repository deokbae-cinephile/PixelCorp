import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../services/api';

// fetch 응답을 만들어 주는 도우미
function mockFetch(body: unknown, init: { ok?: boolean; status?: number } = {}) {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: init.ok ?? true,
    status: init.status ?? 200,
    statusText: 'x',
    json: () => Promise.resolve(body)
  }));
}

describe('api 응답 검증', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('올바른 이슈 목록을 그대로 돌려준다', async () => {
    mockFetch({ issues: [{ id: 1, title: 't', stage: 'qa', repo: 'o/r', labels: [], priority: '높음' }] });
    const { issues } = await api.getIssues();
    expect(issues[0]).toMatchObject({ id: 1, priority: '높음' });
  });

  it('우선순위가 없거나 이상하면 보통으로 처리한다', async () => {
    mockFetch({ issues: [
      { id: 1, title: 'a', stage: 'qa', repo: 'o/r', labels: [] },
      { id: 2, title: 'b', stage: 'qa', repo: 'o/r', labels: [], priority: '긴급' }
    ] });
    const { issues } = await api.getIssues();
    expect(issues.map(i => i.priority)).toEqual(['보통', '보통']);
  });

  it('형식이 틀린 응답은 오류로 막는다', async () => {
    mockFetch({ issues: [{ id: 'x' }] });
    await expect(api.getIssues()).rejects.toThrow('API 응답 형식 오류');
  });

  it('이슈 하나만 형식이 틀리면 나머지는 보이고, 그 저장소를 다 읽지 못한 것으로 알린다', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const good = { id: 1, title: 'a', stage: 'qa', repo: 'o/r', labels: [], priority: '보통' };
    mockFetch({ issues: [good, { ...good, id: 2, repo: 'o/x', body: null }], failed_repos: ['o/y'] });
    const { issues, failedRepos } = await api.getIssues();
    expect(issues.map(i => i.id)).toEqual([1]);
    expect(failedRepos).toEqual(['o/y', 'o/x']);
  });

  it('점검 결과에 화면이 모르는 칸(head_sha 등)이 늘어도 받는다', async () => {
    const repo = { repo: 'o/r', url: '', version: null, release: null, open_pull_count: 0, latest_pull: null, ci: null, level: '정상', findings: [], head_sha: 'abc123' };
    mockFetch({ checked_at: '', repos: [repo] });
    expect((await api.getRepoHealth()).repos[0].repo).toBe('o/r');
  });

  it('서버 오류 사유(detail)를 메시지에 담는다', async () => {
    mockFetch({ detail: '유효하지 않은 우선순위입니다' }, { ok: false, status: 400 });
    await expect(api.updatePriority('o/r', 1, '높음')).rejects.toThrow('유효하지 않은 우선순위입니다');
  });

  it('착수 질문은 보기가 2개 이상인 객관식만 받는다', async () => {
    const question = { question: '어떻게 나눌까요?', options: ['페이지 번호', '더 보기'], recommended: 1 };
    mockFetch({ questions: [{ repo: 'o/r', issue_number: 1, requested_at: 'x', questions: [question] }] });
    const list = await api.getKickoffQuestions();
    expect(list[0].questions[0].options).toEqual(['페이지 번호', '더 보기']);

    mockFetch({ questions: [{ repo: 'o/r', issue_number: 1, questions: [{ ...question, options: ['하나뿐'] }] }] });
    await expect(api.getKickoffQuestions()).rejects.toThrow();
  });
});
