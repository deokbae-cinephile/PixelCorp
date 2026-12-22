"""v4.1.0 Java(Spring Boot) 지원: 양식·뼈대·CI·푸시 전 검사"""

import io
import zipfile
from pathlib import Path

import pytest

import local_check
import scaffold
from project_setup import ProjectForm, render_agents_md


def _java_backend(**extra) -> ProjectForm:
    return ProjectForm.parse({"project_type": "backend", "backend_framework": "Spring Boot", "db": "PostgreSQL",
                              "orm": "Spring Data JPA", **extra})


# --- 양식 ---
def test_Spring_Boot면_빌드_도구는_기본_Gradle이고_TypeScript를_넣지_않는다():
    form = _java_backend()
    assert form.choices["build_tool"] == "Gradle"
    assert "Java" in form.stack and "TypeScript" not in form.stack


def test_옛_양식의_패키지_매니저_Gradle_Maven은_빌드_도구로_옮긴다():
    form = _java_backend(package_manager="Maven")
    assert form.choices["build_tool"] == "Maven" and form.package_manager == "npm"


def test_Spring_Boot가_아니면_빌드_도구를_버린다():
    form = ProjectForm.parse({"project_type": "backend", "backend_framework": "NestJS", "build_tool": "Maven"})
    assert "build_tool" not in form.choices


def test_풀스택_Spring_Boot는_TypeScript와_Java를_모두_쓴다():
    form = ProjectForm.parse({"project_type": "fullstack", "frontend": "React", "backend_framework": "Spring Boot",
                              "build_tool": "Maven", "package_manager": "pnpm"})
    assert {"TypeScript", "Java"} <= set(form.stack) and form.package_manager == "pnpm"


def test_AGENTS_md의_검사_명령이_Java_빌드_도구를_따른다():
    backend = render_agents_md("o/r", _java_backend())
    assert "`./gradlew test`" in backend and "`./gradlew build`" in backend and "npm run lint" not in backend
    full = render_agents_md("o/r", ProjectForm.parse({"project_type": "fullstack", "frontend": "React",
                                                      "backend_framework": "Spring Boot", "build_tool": "Maven"}))
    assert "`cd server && ./mvnw verify`" in full and "npm run lint" in full


# --- 뼈대 ---
def test_Initializr_주소에_빌드_도구_Java_21_의존성을_싣는다():
    url = scaffold.initializr_url(_java_backend())
    assert url.startswith("https://start.spring.io/starter.zip?")
    for part in ("type=gradle-project", "javaVersion=21", "web", "security", "validation", "data-jpa", "postgresql", "h2"):
        assert part in url
    maven_mongo = scaffold.initializr_url(ProjectForm.parse({"project_type": "backend", "backend_framework": "Spring Boot",
                                                              "build_tool": "Maven", "db": "MongoDB"}))
    assert "type=maven-project" in maven_mongo and "data-mongodb" in maven_mongo and "h2" not in maven_mongo


def test_Java_자리는_백엔드면_맨_위_풀스택이면_server():
    assert scaffold.java_dir(_java_backend()) == ""
    assert scaffold.java_dir(ProjectForm.parse({"project_type": "monorepo", "frontend": "React", "backend_framework": "Spring Boot"})) == "server"
    assert scaffold.java_dir(ProjectForm.parse({"project_type": "fullstack", "frontend": "React", "backend_framework": "NestJS"})) is None


def _starter_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("gradlew", "#!/bin/sh\necho gradle\n")
        z.writestr("build.gradle", "plugins {}\n")
        z.writestr(".gitignore", "build/\n")
        z.writestr("src/main/java/App.java", "class App {}\n")
    return buf.getvalue()


def test_백엔드_Spring_Boot_뼈대는_맨_위에_만들고_wrapper를_실행_가능하게_둔다(tmp_path, monkeypatch):
    monkeypatch.setattr(scaffold, "_download", lambda url: _starter_zip())
    monkeypatch.setattr(scaffold, "_run", lambda *a, **k: pytest.fail("Java만인 백엔드는 JS 생성 도구를 돌리지 않는다"))
    written = scaffold.build_scaffold(tmp_path, _java_backend())
    assert (tmp_path / "build.gradle").exists() and (tmp_path / "gradlew").stat().st_mode & 0o111
    ci = (tmp_path / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "actions/setup-java@v4" in ci and "./gradlew build" in ci and "setup-node" not in ci
    bot = (tmp_path / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    assert '"gradle"' in bot and '"npm"' not in bot
    assert "node_modules" not in (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert "build.gradle" in written


def test_Java_CI는_server_폴더에서_빌드한다():
    ci = scaffold.ci_workflow("pnpm", ["lint", "build"], "10.0.0", java=("server", "Maven"))
    assert "setup-node" in ci and "pnpm lint" in ci
    assert "working-directory: server" in ci and "./mvnw -B verify" in ci and "cache: maven" in ci


def test_dependabot은_고른_생태계만_넣는다():
    both = scaffold.dependabot_yml(npm=True, java=("server", "Gradle"))
    assert '"npm"' in both and '"gradle"' in both and 'directory: "/server"' in both
    assert '"maven"' in scaffold.dependabot_yml(npm=False, java=("", "Maven"))


def test_build_gradle이나_pom_xml이_있으면_뼈대가_있다고_본다():
    assert scaffold.SCAFFOLD_FILES[0] == "package.json"
    assert {"build.gradle", "build.gradle.kts", "pom.xml"} <= set(scaffold.SCAFFOLD_FILES)


# --- 푸시 전 검사 ---
def test_Java_저장소는_JDK_이미지에서_빌드를_돌린다(tmp_path: Path):
    (tmp_path / "server").mkdir()
    (tmp_path / "server" / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"scripts": {"lint": "x"}}', encoding="utf-8")
    script = local_check.check_script(tmp_path)
    assert "npm run lint" in script and "cd /app/server && sh ./gradlew build --no-daemon" in script
    assert local_check.image_for(tmp_path) == local_check.JAVA_IMAGE


def test_Java만_있는_저장소도_검사한다(tmp_path: Path):
    (tmp_path / "mvnw").write_text("#!/bin/sh\n", encoding="utf-8")
    script = local_check.check_script(tmp_path)
    assert "sh ./mvnw -B verify" in script and "npm" not in script
    assert local_check.has_project(tmp_path)


def test_JS만_있으면_Node_이미지를_쓴다(tmp_path: Path):
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert local_check.image_for(tmp_path) == local_check.IMAGE


def test_기본_Boot_버전과_맞지_않는_의존성이면_정식_버전을_최신부터_차례로_시도한다(monkeypatch):
    import urllib.error
    tried = []

    def download(url):
        tried.append(url)
        if "bootVersion=4.1.4" not in url:
            raise urllib.error.HTTPError(url, 400, "Bad Request", None, None)
        return _starter_zip()

    monkeypatch.setattr(scaffold, "_download", download)
    monkeypatch.setattr(scaffold, "_boot_versions", lambda: ["4.2.2-SNAPSHOT", "4.2.1", "4.1.4", "4.0.11"])
    assert scaffold.starter_zip(_java_backend(orm="MyBatis")) == _starter_zip()
    assert "bootVersion" not in tried[0] and "bootVersion=4.2.1" in tried[1] and "SNAPSHOT" not in "".join(tried)
