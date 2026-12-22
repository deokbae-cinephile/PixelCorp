"""
PixelCorp 구조화된 로깅
JSON 형식 로그, 에이전트 실행 결과 추적
"""

import os
import json
from datetime import datetime, timezone
from typing import Dict, Any
from enum import Enum


class LogLevel(str, Enum):
    """로그 레벨"""
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class StructuredLogger:
    """구조화된 로거 (JSON 형식)"""
    
    def __init__(self, name: str):
        self.name = name
        self.log_file = os.getenv("LOG_FILE", "logs/agent_server.log")
        # 이 크기를 넘으면 지금 파일을 .1로 넘기고 새로 쓴다 (직전 파일 하나만 남겨 디스크가 계속 차지 않게)
        self.max_bytes = int(os.getenv("LOG_MAX_BYTES", str(5 * 1024 * 1024)))
        
        # 로그 디렉토리 생성
        os.makedirs(os.path.dirname(self.log_file), exist_ok=True)
    
    def _log(self, level: LogLevel, message: str, **kwargs):
        """내부 로깅 메서드"""
        log_entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": level.value,
            "logger": self.name,
            "message": message,
            **kwargs
        }
        
        self._rotate_if_large()
        # JSON 형식으로 파일에 저장
        with open(self.log_file, 'a', encoding='utf-8') as f:
            f.write(json.dumps(log_entry, ensure_ascii=False) + '\n')
        
        # 콘솔에도 출력 (개발용)
        context = " ".join(f"{k}={v}" for k, v in kwargs.items())
        # flush=True: nohup으로 파일에 리다이렉트하면 출력이 버퍼에 쌓여 로그가 몇 분 늦게 보이므로 바로 내보낸다
        print(f"[{level.value}] {message} {context}".rstrip(), flush=True)
    
    def _rotate_if_large(self):
        """파일이 max_bytes를 넘었으면 .1로 넘긴다 (이전 .1은 덮어쓴다)"""
        try:
            if os.path.getsize(self.log_file) >= self.max_bytes:
                os.replace(self.log_file, self.log_file + ".1")
        except OSError:
            # 파일이 아직 없거나 다른 로거가 방금 넘긴 경우
            pass

    def debug(self, message: str, **kwargs):
        """DEBUG 레벨 로깅"""
        self._log(LogLevel.DEBUG, message, **kwargs)
    
    def info(self, message: str, **kwargs):
        """INFO 레벨 로깅"""
        self._log(LogLevel.INFO, message, **kwargs)
    
    def warning(self, message: str, **kwargs):
        """WARNING 레벨 로깅"""
        self._log(LogLevel.WARNING, message, **kwargs)
    
    def error(self, message: str, **kwargs):
        """ERROR 레벨 로깅"""
        self._log(LogLevel.ERROR, message, **kwargs)
    
    def critical(self, message: str, **kwargs):
        """CRITICAL 레벨 로깅"""
        self._log(LogLevel.CRITICAL, message, **kwargs)
    
    def log_agent_action(self, agent_name: str, action: str, status: str, **kwargs):
        """에이전트 작업 로깅"""
        self._log(
            LogLevel.INFO,
            f"Agent {agent_name} {action}",
            agent=agent_name,
            action=action,
            status=status,
            **kwargs
        )
    
    def log_agent_error(self, agent_name: str, error: str, **kwargs):
        """에이전트 오류 로깅"""
        self._log(
            LogLevel.ERROR,
            f"Agent {agent_name} 오류: {error}",
            agent=agent_name,
            error=error,
            **kwargs
        )
    
    def log_agent_result(self, agent_name: str, result: Dict[str, Any], success: bool, **kwargs):
        """에이전트 실행 결과 로깅"""
        level = LogLevel.INFO if success else LogLevel.ERROR
        self._log(
            level,
            f"Agent {agent_name} 실행 {'성공' if success else '실패'}",
            agent=agent_name,
            result=result,
            success=success,
            **kwargs
        )
    
    def log_task_created(self, task_id: str, agent_name: str, **kwargs):
        """작업 생성 로깅"""
        self._log(
            LogLevel.INFO,
            f"작업 생성: {task_id}",
            task_id=task_id,
            agent=agent_name,
            **kwargs
        )
    
    def log_task_completed(self, task_id: str, agent_name: str, result: Any, **kwargs):
        """작업 완료 로깅"""
        self._log(
            LogLevel.INFO,
            f"작업 완료: {task_id}",
            task_id=task_id,
            agent=agent_name,
            result=result,
            **kwargs
        )
    
    def log_error(self, error: Exception, context: Dict[str, Any], **kwargs):
        """예외 로깅"""
        self._log(
            LogLevel.ERROR,
            f"예외 발생: {str(error)}",
            error_type=type(error).__name__,
            error_message=str(error),
            context=context,
            **kwargs
        )


# 전역 로거 인스턴스
logger = StructuredLogger("pixelcorp.agent_server")


def get_logger(name: str) -> StructuredLogger:
    """로거 인스턴스 반환"""
    return StructuredLogger(name)
