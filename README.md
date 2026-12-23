# PixelCorp
![대시보드](docs/images/dashboard.png)

**이슈 기반 자동 개발 파이프라인**이에요. 이슈를 등록하면 내 맥에서 도는 AI 개발자가 질문·개발·QA를 거쳐 GitHub에 병합까지 해요.

## 목차
- [한눈에 보기](#한눈에-보기)
- [기술 스택](#기술-스택)
- [프로젝트 구조](#프로젝트-구조)
- [시작하기](#시작하기)
- [관련 문서](#관련-문서)
- [라이선스](#라이선스)

## 한눈에 보기
사람은 일을 맡기고, 질문에 답하고, 멈춘 이슈만 확인하면 돼요.

**누가 일하나요**
- **대표(사람)**: 이슈를 등록하고, 개발자가 묻는 객관식 질문에 답해요
- **개발자(AI)**: 꼭 필요한 것만 묻고, 코드를 만들어 PR을 올리고, CI 실패와 리뷰 지적을 고쳐요
- **서버**: 순서를 정하고, QA를 통과한 PR을 병합하고 릴리스해요

**이슈가 지나가는 길** (5단계 칸반 보드, 카드를 끌어 옮기면 그 단계가 실행돼요)
1. **대기**: 등록순으로 줄을 서요. 중요도 높음만 맨 앞에 서요
2. **착수**: 개발자가 이슈를 확인하고 필요하면 물어요(이슈마다 한 번, 10문항까지)
3. **개발**: Docker 안에서 코드를 고치고 검사를 통과시켜 PR을 올려요
4. **QA**: CI와 CodeRabbit 리뷰를 보고 고쳐요(최대 3번). 화면 작업은 디자인 레퍼런스와도 비교해요. 통과하면 병합해요
5. **종료**: 이슈가 닫히고 단계별 소요 시간이 남아요

서버가 스스로 넘기지 못한 이슈만 **멈춤**으로 표시하고 알려요. 상세보기의 **다시 진행**으로 이어 가요.

**새 레파지토리도 한 번에**: 레파지토리 탭 양식([사용 가이드](./docs/USER-GUIDE.md#새-레파지토리-만들기))을 채우면 저장소 생성 → 개발 뼈대·CI → `AGENTS.md` → 기본 문서 → 디자인 기준 → ROADMAP까지 만들고, 1단계 작업부터 하나씩 끝낸 뒤 다음 단계로 이어 가요. 이미 계획한 작업이라 착수는 건너뛰어요.

**사람이 없어도 도는 것**: 10분마다 끊긴 작업을 다시 잇는 복구 순찰, 30분마다 저장소 상태(CI·보안 경고·릴리스)를 점검해 이슈로 올리는 자동 점검, 지금 봐야 할 것을 알려 주는 비서가 있어요. 자세한 규칙은 [WORKFLOW.md](docs/WORKFLOW.md)에 있어요.

## 기술 스택
- **프론트엔드:** React 19, Vite, TypeScript, Tailwind CSS, `@dnd-kit/react`, Zod
- **에이전트 서버:** Python 3.11+, FastAPI, PyGithub, SQLite
- **LLM:** LM Studio(OpenAI 호환 API, 로컬 모델), OpenCode(Docker 안에서 실행)
- **테스트:** Vitest, Testing Library, axe, Playwright, pytest
- **배포:** GitHub Actions(CI), Caddy + Tailscale Serve(tailnet 전용)

## 프로젝트 구조
```
frontend/       React 대시보드
agent-server/   FastAPI 에이전트 서버(오케스트레이터·에이전트·PR 감시)
scripts/        설치·실행·자동 시작·병합·릴리스 스크립트
templates/      새 프로젝트에 넣는 AGENTS.md·ROADMAP·기본 문서 틀
docs/           설치·사용·흐름·구조·API·개발 문서
```
파일별 역할은 [ARCHITECTURE.md](docs/ARCHITECTURE.md)에 있어요.

## 시작하기
처음이라면 **[설치 안내(SETUP.md)](./docs/SETUP.md)를 위에서부터 차례로** 따라 하세요. 개발을 몰라도 단계마다 붙여 넣을 명령과 "이렇게 되면 성공" 확인이 있어요(처음 약 1시간).

큰 흐름은 이래요.
1. 맥에 기본 프로그램과 Docker를 설치해요
2. LM Studio로 AI 모델을 받아요
3. GitHub 토큰을 만들고 CodeRabbit을 설치해요
4. 이 저장소를 받아 `./scripts/setup.sh`를 실행하고, 설정 파일에 토큰과 모델 이름 두 줄을 적어요
5. `pixelcorp on`으로 켜고 대시보드에서 첫 프로젝트를 만들어요

화면에 보이는 이름은 **프로젝트 폴더 이름**을 따라요. 폴더 이름만 바꾸고 다시 켜면 로고·파비콘까지 바뀌어요([이름 바꾸기](./docs/SETUP.md#이름-바꾸기-회사명서비스명)).

개발자용 검사 명령은 [DEVELOPMENT.md](./docs/DEVELOPMENT.md#3-테스트)에 있어요.

## 관련 문서
처음이라면 위에서부터 차례로 읽으면 돼요.

1. [설치 안내 (SETUP.md)](./docs/SETUP.md): 준비물, 설정, 모델 바꾸기, 문제 해결, 설정 값 모음
2. [사용 가이드 (USER-GUIDE.md)](./docs/USER-GUIDE.md): 각 단계의 의미, 이슈 등록·착수 질문·다시 진행 등 화면 사용법, 점검·비서 기준
3. [워크플로우 (WORKFLOW.md)](./docs/WORKFLOW.md): 단계마다 서버와 에이전트가 하는 일, 새 프로젝트 자동 진행, 복구 순찰·자동 점검
4. [아키텍처 (ARCHITECTURE.md)](./docs/ARCHITECTURE.md): 구성, 코드 구조, 데이터 흐름, 보안
5. [API (API.md)](./docs/API.md): 엔드포인트, WebSocket 메시지
6. [개발·운영 가이드 (DEVELOPMENT.md)](./docs/DEVELOPMENT.md): 개발 환경, 테스트, 릴리스, 서버 실행·로그·자동 시작·롤백
7. [변경 기록 (CHANGELOG.md)](./CHANGELOG.md)

## 라이선스
[MIT](LICENSE)예요. 누구나 쓰고, 고치고, 나눠 줄 수 있어요. 함께 든 글꼴은 [SIL Open Font License](frontend/public/fonts/OFL.txt)를 따라요.
