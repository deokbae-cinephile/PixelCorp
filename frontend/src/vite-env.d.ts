/// <reference types="vite/client" />

// vite.config.ts의 define으로 주입되는 빌드 시점 버전 문자열
declare const __APP_VERSION__: string
// 앱 이름(.env의 APP_NAME, 없으면 프로젝트 폴더 이름)
declare const __APP_NAME__: string
