import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { IssueModal } from '../components/IssueModal';

// API 클라이언트 목킹 — getRepos(저장소 목록)와 createIssue(이슈 생성)만 필요
// vi.mock은 최상위로 호이스팅되므로 getter로 참조를 지연시킨다 (TDZ 방지)
const mockGetRepos = vi.fn();
const mockCreateIssue = vi.fn();
const mockCreateProject = vi.fn();

vi.mock('../services/api', () => ({
  PRIORITIES: ['높음', '보통', '낮음'],
  api: {
    get getRepos() {
      return mockGetRepos;
    },
    get createIssue() {
      return mockCreateIssue;
    },
    get createProject() {
      return mockCreateProject;
    }
  }
}));

// '함께 넣는 도구' 목록에 보이는 도구 이름(굵게 표시한 부분)
const toolNames = () =>
  within(screen.getByRole('list', { name: '함께 넣는 도구' }))
    .getAllByRole('listitem')
    .map(item => item.querySelector('strong')?.textContent);

const MOCK_REPOS = [
  { name: 'PixelCorp', full_name: 'deokbae-cinephile/PixelCorp', private: false },
  { name: 'other-repo', full_name: 'deokbae-cinephile/other-repo', private: true }
];

describe('IssueModal', () => {
  beforeEach(() => {
    mockGetRepos.mockReset().mockResolvedValue(MOCK_REPOS);
    mockCreateIssue.mockReset().mockResolvedValue({ number: 1, title: '테스트', body: '' });
  });

  it('저장소 → 제목 → 내용 순서로 입력 필드가 표시된다', () => {
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);

    const repoSelect = screen.getByLabelText('저장소');
    const titleInput = screen.getByLabelText('제목');
    const descTextarea = screen.getByLabelText('내용');

    expect(repoSelect).toBeInTheDocument();
    expect(titleInput).toBeInTheDocument();
    expect(descTextarea).toBeInTheDocument();

    // DOM 순서가 저장소 → 제목 → 내용인지 확인
    const fields = [repoSelect, titleInput, descTextarea];
    for (let i = 0; i < fields.length - 1; i++) {
      expect(fields[i].compareDocumentPosition(fields[i + 1])).toBe(
        Node.DOCUMENT_POSITION_FOLLOWING
      );
    }
  });

  it('저장소 셀렉터에 getRepos 응답이 표시된다', async () => {
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);

    // getRepos가 호출될 때까지 대기
    const select = await screen.findByRole('combobox');
    expect(mockGetRepos).toHaveBeenCalledTimes(1);

    // 옵션이 렌더링될 때까지 대기 (저장소가 로드되면 "불러오는 중" 옵션은 사라짐)
    // 옵션 표시 텍스트는 name만 사용 (deokbae-cinephile/ 제거)
    await screen.findByText('PixelCorp');
    const options = select.querySelectorAll('option');
    expect(options.length).toBe(2); // 목킹된 저장소 2개
  });

  it('등록 버튼으로 제출하면 createIssue가 선택한 저장소·제목·내용으로 호출된다', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<IssueModal isOpen={true} onClose={onClose} />);

    // 저장소 선택 (두 번째 옵션)
    const select = await screen.findByRole('combobox');
    await user.selectOptions(select, 'deokbae-cinephile/other-repo');

    // 제목과 내용 입력
    await user.type(screen.getByLabelText('제목'), '새 기능 추가');
    await user.type(screen.getByLabelText('내용'), '설명 텍스트');

    // 등록 버튼 클릭
    await user.click(screen.getByRole('button', { name: '등록' }));

    // createIssue가 올바른 인자로 호출되었는지 확인 (저장소, 제목, 내용, 우선순위)
    expect(mockCreateIssue).toHaveBeenCalledWith(
      'deokbae-cinephile/other-repo',
      '새 기능 추가',
      '설명 텍스트',
      '보통'
    );
    // 제출 성공 시 onClose 호출
    expect(onClose).toHaveBeenCalled();
  });

  it('아는 저장소면 프로젝트 설정 양식이 보이지 않는다', async () => {
    mockGetRepos.mockResolvedValue(MOCK_REPOS.map(r => ({ ...r, known: true })));
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await screen.findByRole('option', { name: 'PixelCorp' });
    expect(screen.queryByRole('group', { name: '레파지토리 설정' })).not.toBeInTheDocument();
  });

  it('처음 보는 저장소면 프로젝트 설정 양식을 받아 함께 보낸다', async () => {
    const user = userEvent.setup();
    mockGetRepos.mockResolvedValue([{ name: 'movie', full_name: 'deokbae-cinephile/movie', private: false, known: false }]);
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);

    const form = await screen.findByRole('group', { name: '레파지토리 설정' });
    expect(form).toBeInTheDocument();
    await user.type(screen.getByLabelText('제목'), '프로젝트 시작');
    await user.type(screen.getByLabelText('서비스 개요'), '영화 OTT');
    await user.click(screen.getByRole('radio', { name: 'React' }));
    await user.click(screen.getByRole('radio', { name: 'Tailwind CSS' }));
    await user.click(screen.getByRole('radio', { name: 'TanStack Query' }));
    await user.click(screen.getByRole('radio', { name: 'Supabase' }));
    await user.click(screen.getByRole('radio', { name: 'pnpm' }));
    await user.type(screen.getByLabelText('기타 스택 (쉼표로 구분)'), 'Three.js, GSAP');
    await user.type(screen.getByLabelText('디자인 레퍼런스 (한 줄에 하나, 주소나 설명)'), 'https://example.com');
    await user.click(screen.getByRole('button', { name: '등록' }));

    expect(mockCreateIssue).toHaveBeenCalledWith('deokbae-cinephile/movie', '프로젝트 시작', '', '보통', {
      overview: '영화 OTT',
      stack: ['Three.js', 'GSAP'],
      package_manager: 'pnpm',
      features: '',
      design_refs: 'https://example.com',
      apis: '',
      project_type: 'frontend',
      target: 'responsive',
      frontend: 'React',
      style: 'Tailwind CSS',
      state: 'TanStack Query',
      baas: 'Supabase',
      // Storybook은 고르지 않으면 넣지 않는다
      component_docs: '넣지 않음'
    });
  });

  it('닫기(✕) 버튼으로 모달을 닫을 수 있다', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<IssueModal isOpen={true} onClose={onClose} />);

    await user.click(screen.getByRole('button', { name: '닫기' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('취소 버튼으로 모달을 닫을 수 있다', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<IssueModal isOpen={true} onClose={onClose} />);

    await user.click(screen.getByRole('button', { name: '취소' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('제목이 없으면 등록 버튼이 비활성화된다', async () => {
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);

    // 저장소는 선택하되 제목이 없는 상태
    const select = await screen.findByRole('combobox');
    await userEvent.setup().selectOptions(select, 'deokbae-cinephile/PixelCorp');

    const submitBtn = screen.getByRole('button', { name: '등록' });
    expect(submitBtn).toBeDisabled();
  });

  it('isOpen이 false면 아무것도 렌더링하지 않는다', () => {
    const { container } = render(<IssueModal isOpen={false} onClose={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('Escape 키로 닫힌다', async () => {
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<IssueModal isOpen onClose={onClose} />);
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalled();
  });

  it('열리면 모달 안으로 포커스가 이동하고 Tab이 밖으로 나가지 않는다', async () => {
    const user = userEvent.setup();
    render(
      <>
        <button type="button">바깥 버튼</button>
        <IssueModal isOpen onClose={() => {}} />
      </>
    );
    const dialog = screen.getByRole('dialog');
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    for (let i = 0; i < 12; i++) await user.tab();
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
  });

  it('닫으면 열기 전 포커스 위치로 돌아간다', async () => {
    const { rerender } = render(
      <>
        <button type="button">열기</button>
        <IssueModal isOpen={false} onClose={() => {}} />
      </>
    );
    const trigger = screen.getByRole('button', { name: '열기' });
    trigger.focus();
    rerender(
      <>
        <button type="button">열기</button>
        <IssueModal isOpen onClose={() => {}} />
      </>
    );
    rerender(
      <>
        <button type="button">열기</button>
        <IssueModal isOpen={false} onClose={() => {}} />
      </>
    );
    expect(trigger).toHaveFocus();
  });

  it('저장소 목록을 불러오지 못하면 오류를 알린다', async () => {
    mockGetRepos.mockReset().mockRejectedValue(new Error('fail'));
    render(<IssueModal isOpen onClose={() => {}} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('저장소 목록을 불러오지 못했습니다');
  });

  it('중요도 버튼 묶음에 높음이 가장 먼저 시작된다는 안내가 연결돼 있다', () => {
    render(<IssueModal isOpen onClose={() => {}} />);
    expect(screen.getByRole('group', { name: '중요도' })).toHaveAccessibleDescription(/급한 일은 높음.*가장 먼저 시작/);
  });

  it('레파지토리 탭은 설명 문구 없이 바로 프로젝트 설정 칸을 보여 준다', async () => {
    const user = userEvent.setup();
    render(<IssueModal isOpen onClose={() => {}} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    expect(screen.getByRole('group', { name: '레파지토리 설정' })).toBeInTheDocument();
    expect(screen.queryByText(/고른 기술 스택으로/)).not.toBeInTheDocument();
    expect(screen.queryByText(/저장소를 새로 만들고/)).not.toBeInTheDocument();
  });

  it('우선순위 버튼이 선택 상태를 알린다', async () => {
    const user = userEvent.setup();
    render(<IssueModal isOpen onClose={() => {}} />);
    await user.click(screen.getByRole('button', { name: '높음' }));
    expect(screen.getByRole('button', { name: '높음' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: '보통' })).toHaveAttribute('aria-pressed', 'false');
  });

  it('레파지토리 탭에서 저장소 이름이 규칙에 맞지 않으면 그 칸에 사유를 연결하고 초점을 옮긴다', async () => {
    const user = userEvent.setup();
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    expect(screen.getByRole('tab', { name: '레파지토리' })).toHaveAttribute('aria-selected', 'true');

    const name = screen.getByLabelText('저장소 이름');
    await user.type(name, '나쁜 이름');
    await user.click(screen.getByRole('button', { name: '레파지토리 만들기' }));
    expect(name).toHaveAttribute('aria-invalid', 'true');
    expect(name).toHaveAccessibleDescription(/영문·숫자/);
    expect(name).toHaveFocus();
    expect(mockCreateProject).not.toHaveBeenCalled();
  });

  it('레파지토리 탭에서 만들면 기본은 공개로, 고른 스택·디자인 레퍼런스와 함께 보낸다', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    mockCreateProject.mockReset().mockResolvedValue({ repo: 'deokbae-cinephile/movie', issue: { number: 1, title: '', body: '' } });
    render(<IssueModal isOpen={true} onClose={onClose} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));

    await user.type(screen.getByLabelText('저장소 이름'), 'movie');
    await user.type(screen.getByLabelText('서비스 개요'), '영화 앱');
    await user.click(screen.getByRole('radio', { name: 'PC Only' }));
    await user.click(screen.getByRole('radio', { name: 'Vue' }));
    await user.click(screen.getByRole('radio', { name: 'Sass' }));
    await user.click(screen.getByRole('radio', { name: 'Pinia' }));
    await user.click(screen.getByRole('radio', { name: '목 데이터(MSW)' }));
    await user.type(screen.getByLabelText(/디자인 레퍼런스/), 'https://ref.example');
    await user.click(screen.getByRole('button', { name: '레파지토리 만들기' }));

    const [name, isPrivate, project] = mockCreateProject.mock.calls[0];
    expect([name, isPrivate]).toEqual(['movie', false]);
    expect(project.frontend).toBe('Vue');
    expect(project.target).toBe('pc');
    expect(project.overview).toBe('영화 앱');
    expect(project.design_refs).toBe('https://ref.example');
    expect(onClose).toHaveBeenCalled();
  });

  it('레파지토리 탭에서 유형을 고르면 맞는 스택만 보이고, 호환 도구와 외부 API(키 없이)를 함께 보낸다', async () => {
    const user = userEvent.setup();
    mockCreateProject.mockReset().mockResolvedValue({ repo: 'deokbae-cinephile/movie', issue: { number: 1, title: '', body: '' } });
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));

    await user.type(screen.getByLabelText('저장소 이름'), 'movie');
    // 프론트엔드에는 백엔드 프레임워크 칸이 없다
    expect(screen.queryByRole('group', { name: '백엔드 프레임워크' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: '풀스택' }));
    await user.click(screen.getByRole('radio', { name: 'Next.js' }));
    await user.click(screen.getByRole('radio', { name: 'Tailwind CSS' }));
    await user.click(screen.getByRole('radio', { name: 'Zustand' }));
    await user.click(screen.getByRole('radio', { name: 'NestJS' }));
    // ORM은 DB를 고른 뒤에 보인다
    expect(screen.queryByRole('group', { name: 'ORM / 데이터 접근' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'PostgreSQL' }));
    await user.click(screen.getByRole('radio', { name: 'Prisma' }));
    // Storybook은 컴포넌트 문서 칸에서 고를 때만 넣는다 (기본은 넣지 않음)
    expect(screen.getByRole('radio', { name: '넣지 않음' })).toBeChecked();
    expect(toolNames()).toEqual(['Vitest', 'Playwright', 'Auth.js']);
    await user.click(screen.getByRole('radio', { name: 'Storybook' }));
    expect(toolNames()).toEqual(['Vitest', 'Playwright', 'Storybook', 'Auth.js']);
    const apis = screen.getByRole('textbox', { name: /외부 API/ });
    // 키를 적지 말라는 안내가 입력칸 설명으로 연결된다
    expect(apis).toHaveAccessibleDescription(/API 키는 적지 마세요/);
    await user.type(apis, 'TMDB https://developer.themoviedb.org');
    await user.click(screen.getByRole('button', { name: '레파지토리 만들기' }));

    const project = mockCreateProject.mock.calls[0][2];
    expect(project).toMatchObject({ project_type: 'fullstack', frontend: 'Next.js', backend_framework: 'NestJS', db: 'PostgreSQL', orm: 'Prisma', component_docs: 'Storybook' });
    expect(project.apis).toBe('TMDB https://developer.themoviedb.org');
  });

  it('레파지토리 양식은 대표가 정한 순서로 칸을 보인다 (풀스택·모노레포)', async () => {
    const user = userEvent.setup();
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    const order = () => within(screen.getByRole('group', { name: '레파지토리 설정' })).getAllByRole('group').map(g => g.querySelector('legend')?.textContent);
    await user.click(screen.getByRole('radio', { name: '풀스택' }));
    await user.click(screen.getByRole('radio', { name: 'Vue' }));
    await user.click(screen.getByRole('radio', { name: 'Spring Boot' }));
    await user.click(screen.getByRole('radio', { name: 'PostgreSQL' }));
    // 백엔드가 있는 풀스택은 BaaS를 묻지 않는다
    expect(order()).toEqual([
      '프로젝트 유형', '화면 대상', '프론트엔드 프레임워크', '스타일', '상태 관리', '컴포넌트 문서',
      '백엔드 프레임워크', 'DB', 'ORM / 데이터 접근', 'Java 빌드 도구', '패키지 매니저'
    ]);
    // 프론트엔드 유형은 컴포넌트 문서 뒤, 패키지 매니저 앞에 BaaS를 묻는다
    await user.click(screen.getByRole('radio', { name: '프론트엔드' }));
    await user.click(screen.getByRole('radio', { name: 'Vue' }));
    expect(order()).toEqual([
      '프로젝트 유형', '화면 대상', '프론트엔드 프레임워크', '스타일', '상태 관리', '컴포넌트 문서', 'BaaS / 간이 서버', '패키지 매니저'
    ]);
    // 모노레포는 유형 바로 다음에 모노레포 도구를 묻는다
    await user.click(screen.getByRole('radio', { name: '모노레포' }));
    await user.click(screen.getByRole('radio', { name: 'Turborepo' }));
    expect(order().slice(0, 4)).toEqual(['프로젝트 유형', '모노레포 도구', '화면 대상', '프론트엔드 프레임워크']);
  });

  it('Vue를 고르면 컴포넌트 문서에 Histoire가 보이고, React에서는 보이지 않는다', async () => {
    const user = userEvent.setup();
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    await user.click(screen.getByRole('radio', { name: 'React' }));
    expect(screen.queryByRole('radio', { name: 'Histoire' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Vue' }));
    await user.click(screen.getByRole('radio', { name: 'Histoire' }));
    expect(toolNames()).toEqual(['Vitest', 'Playwright', 'Histoire']);
    // 제목 하나 아래 목록으로, 도구 이름 뒤에 왜 넣는지 보인다 (요약 줄을 따로 두지 않는다)
    const items = within(screen.getByRole('list', { name: '함께 넣는 도구' })).getAllByRole('listitem');
    expect(items[0]).toHaveTextContent('Vitest: 함수·컴포넌트를 빠르게 검사하는 단위 테스트');
    expect(items[2]).toHaveTextContent('Histoire: Vue 컴포넌트를 따로 띄워 보고 문서로 남김');
    expect(screen.queryByText(/함께 넣는 도구:/)).not.toBeInTheDocument();
  });

  it('Spring Boot를 고르면 Java 빌드 도구를 따로 고르고 그대로 만든다', async () => {
    const user = userEvent.setup();
    mockCreateProject.mockReset().mockResolvedValue({ repo: 'deokbae-cinephile/api', issue: { number: 1, title: '', body: '' } });
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    await user.type(screen.getByLabelText('저장소 이름'), 'api');
    await user.click(screen.getByRole('radio', { name: '백엔드' }));
    // 백엔드는 화면 대상을 묻지 않는다
    expect(screen.queryByRole('group', { name: '화면 대상' })).not.toBeInTheDocument();
    // 백엔드 프레임워크는 Spring Boot가 기본이다
    expect(screen.getByRole('radio', { name: 'Spring Boot' })).toBeChecked();
    // Java만인 백엔드는 JS 패키지 매니저를 묻지 않고, 빌드 도구는 Gradle이 기본이다
    expect(screen.queryByRole('group', { name: '패키지 매니저' })).not.toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Gradle' })).toBeChecked();
    await user.click(screen.getByRole('radio', { name: 'Maven' }));
    await user.click(screen.getByRole('radio', { name: 'PostgreSQL' }));
    await user.click(screen.getByRole('radio', { name: 'Spring Data JPA' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '레파지토리 만들기' }));
    expect(mockCreateProject.mock.calls[0][2]).toMatchObject({ project_type: 'backend', backend_framework: 'Spring Boot', build_tool: 'Maven' });
  });

  it('풀스택에서 Spring Boot를 고르면 패키지 매니저와 Java 빌드 도구를 모두 고른다', async () => {
    const user = userEvent.setup();
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    await user.click(screen.getByRole('radio', { name: '풀스택' }));
    await user.click(screen.getByRole('radio', { name: 'React' }));
    await user.click(screen.getByRole('radio', { name: 'Spring Boot' }));
    expect(screen.getByRole('group', { name: '패키지 매니저' })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Java 빌드 도구' })).toBeInTheDocument();
    // NestJS로 바꾸면 빌드 도구 칸은 사라진다
    await user.click(screen.getByRole('radio', { name: 'NestJS' }));
    expect(screen.queryByRole('group', { name: 'Java 빌드 도구' })).not.toBeInTheDocument();
  });

  it('레파지토리 양식은 앞에서 고른 값에 따라 다음 칸을 보인다', async () => {
    const user = userEvent.setup();
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    const group = (name: string) => screen.queryByRole('group', { name });
    // 프론트엔드: 프레임워크를 고르기 전에는 스타일·상태 관리·BaaS·패키지 매니저가 없다
    for (const name of ['스타일', '상태 관리', 'BaaS / 간이 서버', '패키지 매니저']) expect(group(name)).not.toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'React' }));
    for (const name of ['스타일', '상태 관리', 'BaaS / 간이 서버', '패키지 매니저']) expect(group(name)).toBeInTheDocument();
    // 백엔드: Spring Boot가 기본이라 패키지 매니저 대신 Java 빌드 도구와 DB가 보이고, NestJS면 패키지 매니저가 보인다
    await user.click(screen.getByRole('radio', { name: '백엔드' }));
    expect(screen.getByRole('radio', { name: 'Spring Boot' })).toBeChecked();
    // 화면이 없는 백엔드는 디자인 레퍼런스를 묻지 않는다
    expect(screen.queryByLabelText(/디자인 레퍼런스/)).not.toBeInTheDocument();
    expect(group('패키지 매니저')).not.toBeInTheDocument();
    expect(group('Java 빌드 도구')).toBeInTheDocument();
    expect(group('DB')).toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'NestJS' }));
    expect(group('패키지 매니저')).toBeInTheDocument();
    expect(group('Java 빌드 도구')).not.toBeInTheDocument();
    // 풀스택: 프론트엔드 프레임워크를 고른 뒤 백엔드 프레임워크가 보이고, 그때도 Spring Boot가 기본이다
    await user.click(screen.getByRole('radio', { name: '풀스택' }));
    await user.click(screen.getByRole('radio', { name: '모노레포' }));
    await user.click(screen.getByRole('radio', { name: '풀스택' }));
    expect(group('백엔드 프레임워크')).not.toBeInTheDocument();
    expect(group('패키지 매니저')).not.toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Vue' }));
    expect(group('패키지 매니저')).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Spring Boot' })).toBeChecked();
    // 모노레포: 모노레포 도구를 고른 뒤 프론트엔드 프레임워크가 보인다
    await user.click(screen.getByRole('radio', { name: '모노레포' }));
    expect(group('프론트엔드 프레임워크')).not.toBeInTheDocument();
    expect(group('패키지 매니저')).not.toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'Turborepo' }));
    expect(group('프론트엔드 프레임워크')).toBeInTheDocument();
    expect(group('패키지 매니저')).not.toBeInTheDocument();
  });

  it('레파지토리 탭에서 필수 칸을 고르지 않고 만들면 그 칸마다 오류를 연결하고 첫 오류 칸으로 초점을 옮긴다', async () => {
    const user = userEvent.setup();
    mockCreateProject.mockReset().mockResolvedValue({ repo: 'deokbae-cinephile/movie', issue: { number: 1, title: '', body: '' } });
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    await user.type(screen.getByLabelText('저장소 이름'), 'movie');
    await user.click(screen.getByRole('radio', { name: 'React' }));
    await user.click(screen.getByRole('radio', { name: 'Zustand' }));
    await user.click(screen.getByRole('button', { name: '레파지토리 만들기' }));

    expect(mockCreateProject).not.toHaveBeenCalled();
    const style = screen.getByRole('group', { name: '스타일' });
    expect(style).toHaveAccessibleDescription('스타일을 골라 주세요.');
    expect(screen.getByRole('group', { name: 'BaaS / 간이 서버' })).toHaveAccessibleDescription(/골라 주세요/);
    // 고른 칸과 기본값이 있는 컴포넌트 문서에는 오류가 없다
    expect(screen.getByRole('group', { name: '상태 관리' })).not.toHaveAccessibleDescription();
    expect(screen.getByRole('group', { name: '컴포넌트 문서' })).not.toHaveAccessibleDescription();
    for (const radio of within(style).getAllByRole('radio')) expect(radio).toHaveAttribute('aria-invalid', 'true');
    expect(within(style).getByRole('radio', { name: 'Tailwind CSS' })).toHaveFocus();

    // 고르면 그 칸의 오류가 사라지고, 모두 고르면 만든다
    await user.click(screen.getByRole('radio', { name: 'Sass' }));
    expect(screen.getByRole('group', { name: '스타일' })).not.toHaveAccessibleDescription();
    await user.click(screen.getByRole('radio', { name: 'Supabase' }));
    await user.click(screen.getByRole('button', { name: '레파지토리 만들기' }));
    expect(mockCreateProject).toHaveBeenCalledTimes(1);
  });

  it('처음 보는 저장소의 이슈도 필수 칸을 고르지 않으면 등록하지 않고 그 칸으로 초점을 옮긴다', async () => {
    const user = userEvent.setup();
    mockGetRepos.mockResolvedValue([{ name: 'movie', full_name: 'deokbae-cinephile/movie', private: false, known: false }]);
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await screen.findByRole('group', { name: '레파지토리 설정' });
    await user.type(screen.getByLabelText('제목'), '프로젝트 시작');
    await user.click(screen.getByRole('button', { name: '등록' }));

    expect(mockCreateIssue).not.toHaveBeenCalled();
    const front = screen.getByRole('group', { name: '프론트엔드 프레임워크' });
    expect(front).toHaveAccessibleDescription('프론트엔드 프레임워크를 골라 주세요.');
    expect(within(front).getByRole('radio', { name: 'React' })).toHaveFocus();
  });

  it('프레임워크·DB에 맞지 않는 상태 관리·ORM은 보이지 않는다', async () => {
    const user = userEvent.setup();
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    const options = (name: string) => within(screen.getByRole('group', { name })).getAllByRole('radio').map(r => r.getAttribute('aria-label') ?? r.parentElement?.textContent);
    // Zustand·Jotai는 React 전용, Pinia는 Vue 전용
    await user.click(screen.getByRole('radio', { name: 'Vue' }));
    expect(options('상태 관리')).toEqual(['TanStack Query', 'Pinia']);
    await user.click(screen.getByRole('radio', { name: 'React' }));
    expect(options('상태 관리')).toEqual(['TanStack Query', 'Zustand', 'Jotai']);
    // MongoDB: Spring Boot는 Spring Data MongoDB를 넣어 ORM을 묻지 않고, NestJS는 Prisma만
    await user.click(screen.getByRole('radio', { name: '백엔드' }));
    await user.click(screen.getByRole('radio', { name: 'MongoDB' }));
    expect(screen.queryByRole('group', { name: 'ORM / 데이터 접근' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('radio', { name: 'NestJS' }));
    expect(options('ORM / 데이터 접근')).toEqual(['Prisma']);
  });

  it('등록 종류 탭은 좌우 화살표로 옮긴다', async () => {
    const user = userEvent.setup();
    render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    screen.getByRole('tab', { name: '이슈' }).focus();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('tab', { name: '레파지토리' })).toHaveFocus();
    expect(screen.getByRole('tabpanel', { name: '레파지토리' })).toBeInTheDocument();
  });

  it('뒤로가기(모바일 뒤로가기 버튼)를 누르면 창이 닫힌다', async () => {
    const onClose = vi.fn();
    render(<IssueModal isOpen={true} onClose={onClose} />);
    window.history.back();
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it('X로 닫으면 열 때 넣은 방문 기록을 빼서, 다음 뒤로가기가 한 번에 동작한다', async () => {
    const before = window.history.state?.popup;
    const { rerender } = render(<IssueModal isOpen={true} onClose={vi.fn()} />);
    // 열면 같은 주소로 새 팝업 표식이 붙은 기록이 하나 쌓인다
    const opened = window.history.state?.popup;
    expect(opened).toBeDefined();
    expect(opened).not.toBe(before);

    // X를 누르면 부모가 isOpen을 false로 바꾼다 → 열기 전 기록으로 돌아간다
    rerender(<IssueModal isOpen={false} onClose={vi.fn()} />);
    await waitFor(() => expect(window.history.state?.popup).toBe(before));
  });
});

describe('IssueModal 스크롤 잠금', () => {
  it('팝업이 열린 동안 뒤 화면이 스크롤되지 않고, 닫으면 원래대로 돌아온다', () => {
    document.documentElement.style.overflow = '';
    const { rerender } = render(<IssueModal isOpen onClose={() => {}} />);
    expect(document.documentElement.style.overflow).toBe('hidden');
    rerender(<IssueModal isOpen={false} onClose={() => {}} />);
    expect(document.documentElement.style.overflow).toBe('');
  });
});

describe('IssueModal 다시 열기와 탭 이동', () => {
  beforeEach(() => {
    mockGetRepos.mockReset().mockResolvedValue(MOCK_REPOS);
  });

  it('등록 실패 안내는 창을 다시 열면 사라지고, 적던 제목은 남는다', async () => {
    vi.spyOn(console, 'error').mockImplementationOnce(() => {});
    mockCreateIssue.mockReset().mockRejectedValue(new Error('이슈 생성 실패'));
    const user = userEvent.setup();
    const { rerender } = render(<IssueModal isOpen onClose={vi.fn()} />);
    await screen.findByRole('option', { name: 'PixelCorp' });
    await user.type(screen.getByLabelText('제목'), '검색');
    await user.click(screen.getByRole('button', { name: '등록' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('이슈 생성 실패');
    rerender(<IssueModal isOpen={false} onClose={vi.fn()} />);
    rerender(<IssueModal isOpen onClose={vi.fn()} />);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByLabelText('제목')).toHaveValue('검색');
  });

  it('탭을 오가도 레파지토리 양식에 적은 값이 남는다', async () => {
    const user = userEvent.setup();
    render(<IssueModal isOpen onClose={vi.fn()} />);
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    await user.type(screen.getByLabelText('저장소 이름'), 'movie');
    await user.type(screen.getByLabelText('서비스 개요'), '영화 앱');
    await user.click(screen.getByRole('tab', { name: '이슈' }));
    await user.click(screen.getByRole('tab', { name: '레파지토리' }));
    expect(screen.getByLabelText('저장소 이름')).toHaveValue('movie');
    expect(screen.getByLabelText('서비스 개요')).toHaveValue('영화 앱');
  });

  it('저장소가 하나도 없으면 불러오는 중으로 남지 않고 없다고 알린다', async () => {
    mockGetRepos.mockReset().mockResolvedValue([]);
    render(<IssueModal isOpen onClose={vi.fn()} />);
    expect(await screen.findByRole('option', { name: '저장소가 없습니다' })).toBeInTheDocument();
  });
});
