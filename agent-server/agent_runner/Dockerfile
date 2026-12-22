# 개발 에이전트 실행 이미지: OpenCode(대표가 쓰는 데스크톱 앱과 같은 2.5.1)를 로컬 LM Studio 모델에 붙여,
# 작업 폴더 사본에서 파일을 읽고·고치고·명령을 돌리게 한다. 맥의 파일·토큰과 떨어진 컨테이너 안에서만 돈다
FROM node:22-bookworm
# Java(Spring Boot) 프로젝트를 고치고 검사하려고 JDK 21을 공식 Temurin 이미지에서 가져온다 (v4.1.0, Gradle·Maven은 저장소의 wrapper를 쓴다)
COPY --from=eclipse-temurin:21-jdk /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk
ENV PATH="/opt/java/openjdk/bin:${PATH}"
# 패키지 매니저 bun을 공식 이미지에서 버전을 고정해 가져온다 (bun 저장소의 개발·푸시 전 검사용)
COPY --from=oven/bun:1.5.0 /usr/local/bin/bun /usr/local/bin/bun
RUN ln -s bun /usr/local/bin/bunx \
    && npm install -g @opencode/cli@2.5.1 \
    && corepack enable \
    && git config --system user.name "pixelcorp-agent" \
    && git config --system user.email "agent@localhost"
# Playwright 브라우저(Chromium)와 시스템 라이브러리를 미리 넣는다: 작업마다 내려받느라 시간이 걸렸다(wavve-copy-5 #9).
# 저장소의 Playwright 버전이 같으면 `playwright install`이 바로 끝난다 (디자이너 이미지 v1.66.0보다 새 버전에 맞춘다)
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN npx -y playwright@1.66.1 install --with-deps chromium \
    && chmod -R a+rX /ms-playwright
WORKDIR /app
