# 디자이너 에이전트 실행 이미지: gemma(이미지를 볼 수 있는 모델)가 OpenCode + 브라우저(Playwright MCP)로
# 디자인 레퍼런스와 완성 화면을 직접 열어 캡처하고 본다. 브라우저가 든 Playwright 이미지 위에 OpenCode를 얹는다
FROM mcr.microsoft.com/playwright:v1.66.0-noble
# Java(Spring Boot) 프로젝트를 고치고 검사하려고 JDK 21을 공식 Temurin 이미지에서 가져온다 (v4.1.0, Gradle·Maven은 저장소의 wrapper를 쓴다)
COPY --from=eclipse-temurin:21-jdk /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk
ENV PATH="/opt/java/openjdk/bin:${PATH}"
# 패키지 매니저 bun을 공식 이미지에서 버전을 고정해 가져온다 (bun 저장소의 화면 작업용)
COPY --from=oven/bun:1.5.0 /usr/local/bin/bun /usr/local/bin/bun
RUN ln -s bun /usr/local/bin/bunx \
    && npm install -g @opencode/cli@2.5.1 @playwright/mcp@latest pnpm \
    && git config --system user.name "pixelcorp-agent" \
    && git config --system user.email "agent@localhost"
WORKDIR /app
