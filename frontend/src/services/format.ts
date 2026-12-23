// 화면에 보여 줄 저장소 이름: 한 계정의 저장소만 다루므로 계정 이름(owner/)은 뺀다 (어느 계정으로 써도 같게, v3.1.0)
export const displayRepo = (repo: string) => repo.slice(repo.indexOf('/') + 1);

// 이슈를 가리키는 이름: "저장소#번호" (예: PixelCorp#91). 저장소가 달라도 번호가 겹치지 않게 한다
export const issueRef = (repo: string, id: number) => `${displayRepo(repo)}#${id}`;

// 현황판·지금 하는 일을 누르면 이동할 화면 위치의 id (저장소 이름의 / 는 id에 쓰지 않도록 --로 바꾼다)
export const issueAnchor = (repo: string, id: number) => `issue-${repo.replace('/', '--')}-${id}`;
export const repoAnchor = (repo: string) => `repo-${repo.replace('/', '--')}`;
export const KICKOFF_ANCHOR = 'kickoff-panel';

// 서버·GitHub 시각(UTC)을 한국 시간 "YYYY-MM-DD HH:mm"로 바꾼다 (브라우저 시간대와 상관없이 KST로 고정)
const KST_PARTS = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
export const formatKst = (iso: string) => {
  const p = Object.fromEntries(KST_PARTS.formatToParts(new Date(iso)).map(x => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;
};

// 마크다운 코드 표시용 백틱(`)은 화면에서 보이지 않게 지운다 (v4.0.0 대표 결정, 글자는 그대로 둔다)
export const stripBackticks = (text: string) => text.replace(/`+/g, '');

// 서버가 이슈·코멘트에 넣는 숨은 표식(<!-- ... -->)은 GitHub처럼 화면에서도 감추고, 백틱도 지운다
export const stripMarkers = (text: string) => stripBackticks(text.replace(/<!--[\s\S]*?-->/g, '')).trim();

// 코멘트의 첫 줄만 제목처럼 보인다 (마크다운 머리 기호 #·굵게 ** 는 뺀다)
export const summaryLine = (text: string) => {
  const first = stripMarkers(text).split('\n').find(line => line.trim()) ?? '';
  return first.replace(/^#+\s*/, '').replace(/\*\*/g, '').trim();
};

// 보드 칸(대기·착수·개발·QA·종료)의 앵커 id. 현황판 칸을 누르면 여기로 이동한다
export const stageAnchor = (stage: string) => `stage-${stage}`;

// 걸린 시간(초)을 "1시간 5분", "12분 30초", "40초"처럼 적는다 (서버의 종료 코멘트와 같은 형식)
export const formatDuration = (seconds: number) => {
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) return `${hours}시간 ${minutes}분`;
  if (minutes > 0) return secs > 0 ? `${minutes}분 ${secs}초` : `${minutes}분`;
  return `${secs}초`;
};
