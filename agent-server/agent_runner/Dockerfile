# 개발 에이전트 실행 이미지: OpenCode(대표가 쓰는 데스크톱 앱과 같은 2.5.1)를 로컬 LM Studio 모델에 붙여,
# 작업 폴더 사본에서 파일을 읽고·고치고·명령을 돌리게 한다. 맥의 파일·토큰과 떨어진 컨테이너 안에서만 돈다
FROM node:22-bookworm
# Java(Spring Boot) 프로젝트를 고치고 검사하려고 JDK 21을 공식 Temurin 이미지에서 가져온다 (v4.1.0, Gradle·Maven은 저장소의 wrapper를 쓴다)
COPY --from=eclipse-temurin:21-jdk /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk
ENV PATH="/opt/java/openjdk/bin:${PATH}"
RUN npm install -g @opencode/cli@2.5.1 \
    && corepack enable \
    && git config --system user.name "pixelcorp-agent" \
    && git config --system user.email "agent@localhost"
WORKDIR /app
