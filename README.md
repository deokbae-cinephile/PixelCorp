# PixelCorp

이슈를 등록하면 AI 개발자가 코드를 만들고, 검사와 리뷰를 거쳐 GitHub에 합쳐 주는 자동 개발 도구예요. AI 모델은 내 맥에서 돌아요.

![PixelCorp 대시보드: 대기, 착수, 개발, QA, 종료 다섯 칸에 이슈 카드가 놓여 있다](docs/images/dashboard.png)

## 이렇게 일해요

| 단계 | 하는 일 |
|---|---|
| **대기** | 등록한 순서대로 차례를 기다려요. 중요도 높음은 맨 앞에 서요 |
| **착수** | 개발자가 이슈를 읽고, 꼭 필요한 것만 객관식으로 물어요 |
| **개발** | 코드를 만들고 검사를 통과시켜 PR을 올려요 |
| **QA** | CI와 CodeRabbit 리뷰를 보고 고쳐요. 화면 작업은 디자인 레퍼런스와도 비교해요 |
| **종료** | QA를 통과하면 병합하고 이슈를 닫아요 |

사람은 **이슈를 등록하고, 질문에 답하고, 멈춘 일만 확인**하면 돼요.

- **새 프로젝트**: 양식을 채우면 저장소와 작업 계획까지 만들고, 계획한 작업을 하나씩 이어서 개발해요. 이 작업들은 이미 계획이 있어 착수를 건너뛰어요.
- **알아서 하는 관리**: 끊긴 작업을 10분마다 다시 잇고, 저장소 상태를 30분마다 점검해요.

## 시작하기

맥(macOS)에서만 돌아가고, 처음 설치에는 1시간쯤 걸려요.

1. 맥에 기본 프로그램과 Docker를 설치해요.
2. LM Studio로 AI 모델을 받아요.
3. GitHub 토큰을 만들고 CodeRabbit을 설치해요.
4. 이 저장소를 받아 `./scripts/setup.sh`를 실행하고, 설정 파일에 토큰과 모델 이름을 적어요.
5. `pixelcorp on`으로 켜고 대시보드에서 첫 이슈를 등록해요.

붙여 넣을 명령과 확인 방법은 **[설치 안내](docs/SETUP.md)**에 차례로 있어요. 개발을 몰라도 따라 할 수 있어요.

## 문서

| 하고 싶은 일 | 문서 |
|---|---|
| 설치하고 설정하기 | [SETUP.md](docs/SETUP.md) |
| 화면 사용법 알아보기 | [USER-GUIDE.md](docs/USER-GUIDE.md) |
| 단계마다 정확한 규칙 보기 | [WORKFLOW.md](docs/WORKFLOW.md) |
| 코드 구조 이해하기 | [ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| API 확인하기 | [API.md](docs/API.md) |
| 개발하고 운영하기 | [DEVELOPMENT.md](docs/DEVELOPMENT.md) |
| 바뀐 내용 보기 | [CHANGELOG.md](CHANGELOG.md) |

## 기술 스택

- **화면**: React 19, TypeScript, Vite, Tailwind CSS
- **서버**: Python, FastAPI, SQLite
- **AI**: LM Studio(로컬 모델), OpenCode(Docker 안에서 실행)
- **검사**: Vitest, Playwright, axe, pytest, GitHub Actions

## 라이선스

[MIT](LICENSE). 누구나 쓰고, 고치고, 나눠 줄 수 있어요. 함께 든 글꼴은 [SIL Open Font License](frontend/public/fonts/OFL.txt)를 따라요.
