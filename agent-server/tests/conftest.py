"""테스트 공통 설정: 테스트가 실제 GitHub·LLM에 접속하지 않도록 막는다.

모듈을 import하기 전에 토큰을 빈 값으로 정해 둔다(load_dotenv는 이미 정해진 환경변수를 덮어쓰지 않는다).
그러면 GitHubClient.client가 None이 되어, 모킹을 빠뜨린 테스트는 진짜 저장소를 건드리는 대신 오류로 실패한다.
"""
import os
import tempfile

import pytest

os.environ["GITHUB_TOKEN"] = ""
# 앱 이름은 폴더 이름을 따르므로(작업용 worktree는 폴더 이름이 다르다) 테스트에서는 고정한다 (폴더 이름 동작은 test_app_name에서 따로 본다)
os.environ["APP_NAME"] = "PixelCorp"
# 이 맥의 LM Studio preset에 기대지 않게 빈 폴더로 고정한다 (CI에는 preset이 없다. 필요한 테스트는 직접 만든다)
os.environ["LMSTUDIO_PRESETS_DIR"] = tempfile.mkdtemp(prefix="presets-")
# 기존 테스트가 새 저장소 온보딩 이슈에 영향받지 않도록 자동 온보딩은 끄고, 해당 테스트만 켠다
os.environ["ONBOARDING_AUTO"] = "0"
# 테스트 중에는 Docker로 푸시 전 검사를 돌리지 않는다 (검사 자체는 local_check 테스트에서 따로 본다)
os.environ["LOCAL_CHECK"] = "0"
# 테스트 중에는 맥 알림을 띄우지 않는다
os.environ["MAC_NOTIFY"] = "0"
# 테스트 중에는 OpenCode 에이전트 컨테이너를 돌리지 않는다 (실행기는 test_agent_runner에서 따로 본다)
os.environ["AGENT_RUNNER"] = "0"
# 테스트가 실제 LM Studio 모델을 내리지 않게 한다
os.environ["LLM_FREE_OTHER_MODELS"] = "0"
# 테스트가 실제 LM Studio 모델을 다시 올리지 않게 한다 (다시 올리기는 test_llm_client에서 따로 본다)
os.environ["MODEL_RELOAD_HOURS"] = "0"
# 테스트가 커밋 작성자를 알아내려고 GitHub에 계정을 묻지 않게 한다 (계정에서 읽는 동작은 test_workspace에서 따로 본다)
os.environ.setdefault("AGENT_GIT_NAME", "test-agent")
os.environ.setdefault("AGENT_GIT_EMAIL", "test-agent@users.noreply.github.com")
# 테스트가 실제 LM Studio 설정(모델 기본 preset)을 읽지 않게 한다 (preset 확인은 test_llm_client에서 가짜 설정으로 본다)
os.environ["LLM_REQUIRED_PRESET"] = ""
# 테스트가 실제 승인 DB(approval_queue.db)에 가짜 요청을 남기지 않도록 임시 파일을 쓴다
os.environ["APPROVAL_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="ihd-approval-"), "approval_queue.db")
# 오케스트레이터를 만드는 테스트가 실제 에이전트 결과 DB를 열거나 옮기지 않도록 임시 파일을 쓴다
os.environ["AGENT_RESULTS_DB"] = os.path.join(tempfile.mkdtemp(prefix="ihd-results-"), "agent_results.db")

# 개발자 기기의 .env에 적힌 모델 이름이 테스트 결과에 영향을 주지 않도록 비워 둔다
# (빈 값이면 "지정 안 됨"으로 취급되고, load_dotenv도 덮어쓰지 않는다. 필요한 테스트는 monkeypatch로 지정한다)
for _name in ("AGENT_MODEL", "DEVELOPMENT_MODEL", "DEFAULT_MODEL", "LLM_REQUIRED_PRESET"):
    os.environ[_name] = ""

# 이슈 등록 테스트가 진짜 known_repos.json에 저장소를 남기지 않도록 임시 파일을 쓴다
# 이 기기의 설정 창에서 고른 모델·preset(settings.json)도 읽지 않게 임시 파일을 쓴다
os.environ["SETTINGS_FILE"] = os.path.join(tempfile.mkdtemp(prefix="ihd-settings-"), "settings.json")

# 푸시 키·구독도 임시 폴더에 쓴다
os.environ["PUSH_DIR"] = tempfile.mkdtemp(prefix="ihd-push-")
os.environ["KNOWN_REPOS_FILE"] = os.path.join(tempfile.mkdtemp(prefix="ihd-test-"), "known_repos.json")

# 개발 에이전트가 만드는 작업 폴더(저장소 클론)도 실제 workspaces/ 대신 임시 폴더에 둔다
os.environ["AGENT_WORKSPACE_ROOT"] = tempfile.mkdtemp(prefix="ihd-workspaces-")

# 이슈 목록 캐시는 테스트마다 다른 가짜 응답을 쓰므로 끈다 (캐시 동작은 해당 테스트에서 켠다)
os.environ["ISSUES_CACHE_SECONDS"] = "0"

# 테스트 로그(가짜 저장소 o/r 등)가 실제 서버 로그(logs/agent_server.log)에 섞이지 않도록 임시 파일에 쓴다
os.environ["LOG_FILE"] = os.path.join(tempfile.mkdtemp(prefix="ihd-logs-"), "agent_server.log")
# 읽지 못한 모델 응답 기록도 임시 폴더에 둔다
os.environ["LLM_TRACE_DIR"] = tempfile.mkdtemp(prefix="ihd-llm-trace-")
# 보안 업데이트를 켠 시각 기록도 임시 파일에 둔다
os.environ["SECURITY_ENABLED_FILE"] = os.path.join(tempfile.mkdtemp(prefix="ihd-security-"), "security_updates_enabled.json")


@pytest.fixture(autouse=True)
def _no_retry_wait(monkeypatch):
    """GitHub 조회를 다시 시도하는 횟수는 그대로 두고 기다리지만 않는다"""
    import orchestrator
    monkeypatch.setattr(orchestrator, "RETRY_WAITS", (0,) * len(orchestrator.RETRY_WAITS))


@pytest.fixture(autouse=True)
def _no_container_guard(monkeypatch, request):
    """테스트가 실제 Docker 네트워크와 Colima 방화벽을 건드리지 않게 한다 (규칙 자체는 test_container_guard에서 본다)"""
    if "container_guard" not in request.module.__name__:
        monkeypatch.setattr("container_guard.network_args", lambda: ["--network", "pixelcorp"])

# 테스트 클라이언트가 쓰는 주소(testserver·t)를 이 맥의 이름으로 본다 (접속 주소 확인은 test_same_site에서 따로 본다)
import auth  # noqa: E402

auth.LOCAL_NAMES.update({"testserver", "t"})
